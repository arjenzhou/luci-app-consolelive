"""Optional one-session link to ConsoleLive. Only the status method is used."""
import asyncio
import hashlib
import json
import re
import subprocess
import time

from common import check

SESSION = re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}")


def fingerprint(session):
    if not isinstance(session, str) or not SESSION.fullmatch(session):
        return None
    return hashlib.sha256(session.encode("ascii")).digest()


def current():
    try:
        result = subprocess.run(["ubus", "-t", "1", "call", "consolelive", "status"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=1.3, check=True)
        record = json.loads(result.stdout)
        if (isinstance(record, dict) and record.get("enabled") is True
                and record.get("state") == "streaming"):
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
