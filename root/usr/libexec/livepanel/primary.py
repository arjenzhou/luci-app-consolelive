"""Bind dashboard actions to the current broadcast without controlling the relay."""
import asyncio
import hashlib
import json
import re
import socket
import subprocess
import time

from common import Refused, check

SESSION = re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}")
PS5_SOCKET = "/var/run/consolelive/ps5.sock"


def fingerprint(session):
    if not isinstance(session, str) or not SESSION.fullmatch(session):
        return None
    return hashlib.sha256(session.encode("ascii")).digest()


def current(ps5=False):
    try:
        result = subprocess.run(["ubus", "-t", "1", "call", "consolelive", "status"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=1.3, check=True)
        record = json.loads(result.stdout)
        if (isinstance(record, dict) and record.get("enabled") is True
                and record.get("state") == "streaming"):
            if ps5 and not (record.get("ps5_redirect") is True and record.get("ps5_chat") is True
                            and record.get("irc") == "ready" and type(record.get("irc_clients")) is int
                            and record["irc_clients"] > 0):
                return None
            return fingerprint(record.get("session"))
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        pass
    return None


class Follow:
    def __init__(self, session):
        self.identity = session
        self.valid_until = time.monotonic() + 6

    @classmethod
    async def start(cls, session):
        expected = fingerprint(session)
        check(expected and await asyncio.to_thread(current) == expected, "main_offline")
        return cls(expected)

    async def watch(self, panel):
        while panel.follow is self:
            await asyncio.sleep(2)
            result = await asyncio.to_thread(current)
            async with panel.lock:
                if panel.follow is not self:
                    return
                now = time.monotonic()
                if result != self.identity or now >= self.valid_until:
                    panel.end_linked()
                    return
                self.valid_until = now + 6


class ConsoleOutput:
    """Forward only new messages from the sources approved for this broadcast."""

    def __init__(self, identity, sources):
        self.identity = identity
        self.sources = tuple(sources)
        self.valid_until = time.monotonic() + 6
        self.watcher = None
        # Stay bound to this chat process. A replaced socket at the same path
        # must not inherit consent from before a restart or a settings change.
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            self.sock.setblocking(False)
            self.sock.connect(PS5_SOCKET)
        except OSError:
            self.sock.close()
            raise

    @classmethod
    async def start(cls, session, sources):
        expected = fingerprint(session)
        check(expected and await asyncio.to_thread(current, True) == expected, "ps5_offline")
        try:
            return cls(expected, sources)
        except OSError:
            raise Refused("ps5_offline") from None

    def close(self):
        self.sock.close()
        if self.watcher and self.watcher is not asyncio.current_task():
            self.watcher.cancel()

    async def watch(self, panel):
        while panel.console is self:
            await asyncio.sleep(2)
            if panel.console is not self:
                return
            result = await asyncio.to_thread(current, True)
            async with panel.lock:
                if panel.console is not self:
                    return
                now = time.monotonic()
                if result != self.identity or now >= self.valid_until:
                    panel.stop_console(interrupted=True)
                    return
                self.valid_until = now + 6

    def send(self, source, text):
        if source not in self.sources or time.monotonic() >= self.valid_until:
            return False
        payload = json.dumps({"session": self.identity.hex(), "source": source, "text": text},
                             ensure_ascii=False).encode()
        try:
            self.sock.send(payload)
            return True
        except OSError:
            return False
