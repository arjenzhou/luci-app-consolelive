"""Transient local display for authorized Bilibili accounts and local external comment ingest."""
import asyncio
from collections import deque
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import sys
import time
import unicodedata

from consolelive_irc import LocalIrc
from consolelive_platforms import atomic
from consolelive_sources import SourceError, official_bili

EXT_PORT = 18086
EXT_LEASE = 90
KEY_RE = re.compile(r"^[A-Za-z0-9._~-]{32,256}$")
LIVEPANEL_SOCKET = "/var/run/livepanel/control.sock"


def option(name):
    return subprocess.run(["uci", "-q", "get", "consolelive.main." + name],
                          stdout=subprocess.PIPE, text=True).stdout.strip()


def folded(text):
    return unicodedata.normalize("NFKC", text).casefold()


def push_livepanel(payload):
    """Best-effort mirror of sanitized comments to local livepanel (LAN screen & Android TV)."""
    try:
        wire = json.dumps({"channel": "bridge", "input": payload},
                          ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.4)
            sock.connect(LIVEPANEL_SOCKET)
            sock.sendall(wire)
            sock.recv(1024)
    except OSError:
        pass


class Feed:
    def __init__(self, blocked):
        self.blocked = [folded(word.strip()) for word in re.split("[,，]", blocked[:512]) if word.strip()]
        self.rows = deque(maxlen=30)
        self.seen = {}
        self.filtered = self.count = 0

    def add(self, text, event_id):
        now = time.monotonic()
        text = " ".join("".join(ch if ch.isprintable() else " " for ch in text[:1200]).split())[:300]
        # Neither the sender nor the platform identifier goes into the display cache.
        key = hashlib.sha256(("id:" + event_id if event_id else "text:" + text).encode()).digest()
        if self.seen.get(key, 0) > now:
            return None
        if len(self.seen) >= 512:
            self.seen.pop(next(iter(self.seen)))
        self.seen[key] = now + (120 if event_id else 3)
        normalized = folded(text)
        if not text or any(word in normalized for word in self.blocked):
            self.filtered += 1
            return None
        self.count += 1
        self.rows.append(dict(at=int(time.time()), text=text))
        return text


def publisher(work):
    try:
        pid = int((work / "worker").read_text())
        if pid <= 1:
            return None
        os.kill(pid, 0)
        session = (work / "session").read_text().strip()
        info = (work / "progress").stat()
        if (re.fullmatch(r"[0-9a-f-]{36}", session) and info.st_size
                and 0 <= time.time() - info.st_mtime <= 20):
            return session
    except (OSError, ValueError, OverflowError):
        pass
    return None


class ExternalIngest:
    """Loopback-only HTTP server (`127.0.0.1:18086`) for authorized external comment feeds."""

    def __init__(self, key, on_event):
        self.key = key
        self.on_event = on_event
        self.server = None

    async def start(self, host="127.0.0.1", port=EXT_PORT):
        self.server = await asyncio.start_server(self._handle, host, port, limit=16384)
        return self

    async def close(self):
        srv, self.server = self.server, None
        if srv is not None:
            srv.close()
            try:
                await srv.wait_closed()
            except OSError:
                pass

    @staticmethod
    async def _send(writer, status, body):
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        reason = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
                  405: "Method Not Allowed", 413: "Payload Too Large", 415: "Unsupported Media Type"}.get(status, "Error")
        head = (
            f"HTTP/1.1 {status} {reason}\r\n"
            f"Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(raw)}\r\n"
            f"Cache-Control: no-store\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(head + raw)
        await writer.drain()

    async def _handle(self, reader, writer):
        try:
            line = await asyncio.wait_for(reader.readline(), 3.0)
            parts = line.decode("ascii", "replace").strip().split()
            if len(parts) != 3:
                await self._send(writer, 400, {"ok": False})
                return
            method, path, _ = parts
            headers = {}
            for _ in range(32):
                hline = await asyncio.wait_for(reader.readline(), 3.0)
                if hline in (b"\r\n", b"\n", b""):
                    break
                if b":" in hline:
                    k, v = hline.decode("latin-1", "replace").split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            if path != "/v1/comments":
                await self._send(writer, 404, {"ok": False})
                return
            if method != "POST":
                await self._send(writer, 405, {"ok": False})
                return
            auth = headers.get("authorization", "")
            if not hmac.compare_digest(auth, "Bearer " + self.key):
                await self._send(writer, 403, {"ok": False})
                return
            ctype = headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype != "application/json":
                await self._send(writer, 415, {"ok": False})
                return
            length = int(headers.get("content-length") or "0")
            if not 0 < length <= 8192:
                await self._send(writer, 413, {"ok": False})
                return
            raw = await asyncio.wait_for(reader.readexactly(length), 3.0)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                await self._send(writer, 400, {"ok": False})
                return
            ok, reply = self.on_event(data)
            await self._send(writer, 200 if ok else 400, reply)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError, OSError):
            try:
                await self._send(writer, 400, {"ok": False})
            except OSError:
                pass
        finally:
            writer.close()


class Bridge:
    def __init__(self, work, irc=None, *, bili_enabled=True, ext_enabled=False, mirror=push_livepanel, blocked=None):
        self.work = work
        self.irc = irc
        self.mirror = mirror
        self.bili_enabled = bool(bili_enabled)
        self.ext_enabled = bool(ext_enabled)
        self.profile = option("bili_profile") if self.bili_enabled else ""
        self.blocked = option("blocked") if blocked is None else blocked
        self.ext_until = 0.0
        self.reset(None)

    def reset(self, session):
        self.session = session
        if session:
            self.state = "connecting" if self.bili_enabled else ("ready" if self.ext_until > time.monotonic() else "waiting")
        else:
            self.state = "waiting"
        self.feed_id = secrets.token_hex(8)
        self.feed = Feed(self.blocked)
        self.previous = None
        (self.work / "comments").unlink(missing_ok=True)

    def _fanout(self, text, event_id=""):
        if self.irc:
            self.irc.publish(text)
        if self.mirror:
            self.mirror({"op": "comment", "id": event_id, "text": text})

    def ingest_external(self, data):
        op = data.get("op")
        now = time.monotonic()
        if op == "heartbeat":
            self.ext_until = now + EXT_LEASE
            if not self.bili_enabled:
                self.state = "ready"
                self.report()
            if self.mirror:
                self.mirror({"op": "heartbeat"})
            return True, {"ok": True, "state": "ready"}
        if op == "end":
            self.ext_until = 0.0
            if not self.bili_enabled:
                self.state = "waiting"
                self.report()
            if self.mirror:
                self.mirror({"op": "end"})
            return True, {"ok": True, "state": "ended"}
        if op == "comment":
            text = data.get("text")
            if not isinstance(text, str) or not 0 < len(text) <= 1200:
                return False, {"ok": False, "error": "invalid"}
            raw_id = data.get("id")
            event_id = str(raw_id)[:128] if raw_id else ""
            self.ext_until = now + EXT_LEASE
            if not self.bili_enabled:
                self.state = "ready"
            accepted = self.feed.add(text, event_id)
            if accepted is not None:
                self._fanout(accepted, event_id)
            self.report()
            return True, {"ok": True, "accepted": accepted is not None}
        return False, {"ok": False, "error": "invalid"}

    def report(self):
        data = (self.state, self.feed.count, self.feed.filtered, self.session or "-", self.feed_id)
        if self.previous == data:
            return
        if self.session and self.state == "ready":
            rows = {"session": self.session, "feed": self.feed_id, "rows": list(self.feed.rows)}
            atomic(self.work / "comments", json.dumps(rows, ensure_ascii=False))
        atomic(self.work / "chat", " ".join(map(str, data)) + "\n")
        self.previous = data

    def notify(self, state):
        if state != "ready" and self.state == "ready":
            self.reset(self.session)
        self.state = state
        self.report()

    async def collect(self):
        if not self.bili_enabled:
            return
        if not re.fullmatch(r"[A-Za-z0-9_]{1,48}", self.profile):
            self.notify("config")
            return
        while True:
            self.notify("connecting")
            try:
                stream = official_bili(self.work, self.profile, lambda: self.notify("ready"), self.notify)
                try:
                    async for event in stream:
                        if publisher(self.work) != self.session:
                            self.notify("waiting")
                            return
                        if self.state == "ready":
                            accepted = self.feed.add(*event)
                            if accepted is not None:
                                self._fanout(accepted, event[1] or "")
                finally:
                    await stream.aclose()
            except SourceError as error:
                self.notify(error.state)
            except ImportError:
                self.notify("missing")
            except Exception as error:
                print("ConsoleLive chat:", type(error).__name__, file=sys.stderr)
                self.notify("reconnect")
            if self.state in ("config", "permission", "missing", "restricted", "wrong_room"):
                return
            if self.state in ("ready", "connecting"):
                self.notify("reconnect")
            await asyncio.sleep(15 if self.state in ("login", "reconnect") else 45)

    async def run(self):
        job = None
        try:
            while True:
                current = publisher(self.work)
                if current != self.session:
                    if job:
                        job.cancel()
                        await asyncio.gather(job, return_exceptions=True)
                        job = None
                    self.reset(publisher(self.work))
                    if self.session and self.bili_enabled:
                        job = asyncio.create_task(self.collect())
                if not self.bili_enabled and self.ext_enabled:
                    now = time.monotonic()
                    if self.ext_until and now >= self.ext_until:
                        self.ext_until = 0.0
                        self.state = "waiting"
                if job and job.done():
                    job.result()
                    job = None
                self.report()
                await asyncio.sleep(1)
        finally:
            if job:
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)


async def main():
    os.umask(0o077)
    work = Path(sys.argv[1])
    task = asyncio.current_task()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, task.cancel)
    bili_on = option("bili_chat") == "1"
    ext_on = option("ext_chat") == "1"
    ext_key = option("ext_chat_key") if ext_on else ""
    irc = None
    irc_task = None
    ext_server = None
    try:
        atomic(work / "chat_pid", f"{os.getpid()}\n")
        if (option("ps5_chat") == "1" and (bili_on or ext_on)
                and option("ps5_redirect") == "1"):
            def change(state, clients):
                try:
                    atomic(work / "irc", f"{state} {clients}\n")
                except OSError:
                    pass
            irc = LocalIrc(change)
            address = os.environ.get("CONSOLELIVE_ADDRESS", "")
            if not re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", address):
                address = "0.0.0.0"

            async def serve_irc():
                while True:
                    try:
                        await irc.start(address, 6667)
                        return
                    except OSError as error:
                        change("error", 0)
                        print("ConsoleLive chat:", type(error).__name__, file=sys.stderr)
                        await asyncio.sleep(5)

            irc_task = asyncio.create_task(serve_irc())
        bridge = Bridge(work, irc, bili_enabled=bili_on, ext_enabled=ext_on)
        if ext_on and KEY_RE.fullmatch(ext_key):
            ext_server = await ExternalIngest(ext_key, bridge.ingest_external).start()
        elif ext_on and not bili_on:
            bridge.notify("config")
        await bridge.run()
    finally:
        if ext_server:
            await ext_server.close()
        if irc_task:
            irc_task.cancel()
            await asyncio.gather(irc_task, return_exceptions=True)
        if irc:
            await irc.close()
        for name in ("chat_pid", "chat", "comments", "irc"):
            (work / name).unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except asyncio.CancelledError:
        pass
    except Exception as error:
        print("ConsoleLive chat:", type(error).__name__, file=sys.stderr)
        sys.exit(1)
