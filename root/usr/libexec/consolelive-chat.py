"""Transient local display for authorized Bilibili accounts and local external comment ingest."""
import asyncio
from collections import Counter, deque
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

from consolelive_ingest import check_network
from consolelive_irc import LocalIrc, clean_text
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
        self._rows = deque(maxlen=30)
        self.seen = {}
        self._filtered = Counter()
        self._accepted = Counter()

    @property
    def rows(self):
        return [row for _, row in self._rows]

    @property
    def count(self):
        return self._accepted.total()

    @property
    def filtered(self):
        return self._filtered.total()

    def clear(self, source):
        self._rows = deque((item for item in self._rows if item[0] != source), maxlen=30)
        self.seen = {key: expiry for key, expiry in self.seen.items() if key[0] != source}
        self._accepted.pop(source, None)
        self._filtered.pop(source, None)

    def add(self, text, event_id, source="account"):
        now = time.monotonic()
        text = " ".join("".join(ch if ch.isprintable() else " " for ch in text[:1200]).split())[:300]
        # Neither the sender nor the platform identifier goes into the display cache.
        key = source, hashlib.sha256(("id:" + event_id if event_id else "text:" + text).encode()).digest()
        if self.seen.get(key, 0) > now:
            return None
        if len(self.seen) >= 512:
            self.seen.pop(next(iter(self.seen)))
        self.seen[key] = now + (120 if event_id else 3)
        normalized = folded(text)
        if not text or any(word in normalized for word in self.blocked):
            self._filtered[source] += 1
            return None
        self._accepted[source] += 1
        self._rows.append((source, dict(at=int(time.time()), text=text)))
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
    def __init__(self, work, irc=None, *, bili_enabled=True, ext_enabled=False, ps5_names=False, mirror=push_livepanel, blocked=None):
        self.work = work
        self.irc = irc
        self.mirror = mirror
        self.bili_enabled = bool(bili_enabled)
        self.ext_enabled = bool(ext_enabled)
        self.ps5_names = bool(irc and ext_enabled and ps5_names)
        self.profile = option("bili_profile") if self.bili_enabled else ""
        self.blocked = option("blocked") if blocked is None else blocked
        self.origins = {}
        self.reset(None)

    @property
    def state(self):
        if not (self.bili_enabled or self.ext_enabled):
            return "off"
        return "ready" if self.ext_until else self.account_state

    def reset(self, session):
        for source in list(self.origins):
            self._end(source)
        self.session = session
        self.ps5_sent = False
        self.account_state = "connecting" if session and self.bili_enabled else "waiting"
        self.account_due = 0.0
        self.ext_until = 0.0
        self.feed_id = secrets.token_hex(8)
        self.feed = Feed(self.blocked)
        self.previous = None
        (self.work / "comments").unlink(missing_ok=True)

    def _send(self, source, op, **fields):
        if self.mirror:
            if source not in self.origins:
                self.origins[source] = secrets.token_hex(8)
            self.mirror(dict(op=op, origin=source, series=self.origins[source], **fields))

    def _end(self, source):
        if source == "ext":
            self.ext_until = 0.0
        self.feed.clear(source)
        self.feed_id = secrets.token_hex(8)
        if source in self.origins:
            self._send(source, "end")
            self.origins.pop(source)

    def expire(self, now):
        if self.ext_until and now >= self.ext_until:
            self._end("ext")
            self.report()

    def keep_account(self, now):
        # A connected room may legitimately have no comments for several minutes.
        if self.session and self.account_state == "ready" and now >= self.account_due:
            self._send("account", "heartbeat")
            self.account_due = now + 30

    def _to_console(self, text, name=""):
        if self.irc and (self.irc.publish(text, name) if name else self.irc.publish(text)):
            self.ps5_sent = True

    def _fanout(self, text, event_id="", source="account", name=""):
        self._to_console(text, name)
        self._send(source, "comment", id=event_id, text=text)

    def from_panel(self, data):
        # Never feed the dashboard's own messages back through its mirror.
        if (not self.session or not self.irc or not isinstance(data, dict)
                or data.get("source") not in ("bili", "douyin")
                or data.get("session") != hashlib.sha256(self.session.encode()).hexdigest()
                or publisher(self.work) != self.session):
            return
        text = data.get("text")
        if not isinstance(text, str) or not 0 < len(text) <= 160:
            return
        text = clean_text(text)
        normalized = folded(text)
        if not text or any(word in normalized for word in self.feed.blocked):
            return
        self._to_console(text)
        self.report()

    def ingest_external(self, data):
        op = data.get("op")
        if not self.ext_enabled or op not in ("heartbeat", "comment", "end"):
            return False, {"ok": False, "error": "invalid"}
        text = data.get("text")
        if op == "comment" and (not isinstance(text, str) or not 0 < len(text) <= 1200):
            return False, {"ok": False, "error": "invalid"}
        now = time.monotonic()
        self.expire(now)
        if op == "end":
            if self.ext_until:
                self._end("ext")
                self.report()
            return True, {"ok": True, "state": "ended"}
        # Check here as well as in the one-second monitor. A comment may
        # arrive between the publisher going away and the next monitor tick.
        if not self.session or publisher(self.work) != self.session:
            if self.session:
                self.reset(None)
                self.report()
            return True, {"ok": True, "state": "waiting", "accepted": False}
        self.ext_until = now + EXT_LEASE
        if op == "heartbeat":
            self._send("ext", "heartbeat")
            self.report()
            return True, {"ok": True, "state": "ready", **({"ps5_names": True} if self.ps5_names else {})}
        raw_id = data.get("id")
        event_id = str(raw_id)[:128] if raw_id else ""
        accepted = self.feed.add(text, event_id, "ext")
        if accepted is not None:
            name = clean_text(data.get("display_name"))[:32] if self.ps5_names else ""
            if any(word in folded(name) for word in self.feed.blocked):
                name = ""
            self._fanout(accepted, event_id, "ext", name)
        self.report()
        return True, {"ok": True, "accepted": accepted is not None}

    def report(self):
        data = (self.state, self.feed.count, self.feed.filtered, self.session or "-", self.feed_id,
                int(self.ps5_sent))
        if self.previous == data:
            return
        if self.session and self.state == "ready" and self.feed.rows:
            rows = {"session": self.session, "feed": self.feed_id, "rows": self.feed.rows}
            atomic(self.work / "comments", json.dumps(rows, ensure_ascii=False))
        else:
            (self.work / "comments").unlink(missing_ok=True)
        atomic(self.work / "chat", " ".join(map(str, data)) + "\n")
        self.previous = data

    def notify(self, state):
        if state != "ready" and self.account_state == "ready":
            self._end("account")
            self.account_due = 0.0
        self.account_state = state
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
                        if not self.session or publisher(self.work) != self.session:
                            self.notify("waiting")
                            return
                        if self.account_state == "ready":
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
            if self.account_state in ("config", "permission", "missing", "restricted", "wrong_room"):
                return
            if self.account_state in ("ready", "connecting"):
                self.notify("reconnect")
            await asyncio.sleep(15 if self.account_state in ("login", "reconnect") else 45)

    async def run(self):
        job = None
        try:
            while True:
                current = publisher(self.work)
                if current != self.session or (job and not current):
                    if job:
                        job.cancel()
                        await asyncio.gather(job, return_exceptions=True)
                        job = None
                    self.reset(publisher(self.work))
                    if self.session and self.bili_enabled:
                        job = asyncio.create_task(self.collect())
                now = time.monotonic()
                self.expire(now)
                self.keep_account(now)
                if job and job.done():
                    job.result()
                    job = None
                self.report()
                await asyncio.sleep(1)
        finally:
            if job:
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)
            self.reset(None)


class PanelInput(asyncio.DatagramProtocol):
    """Private, one-way display input. No TCP listener or user credentials."""

    def __init__(self, bridge):
        self.bridge = bridge

    def datagram_received(self, raw, addr):
        if len(raw) > 2048:
            return
        try:
            self.bridge.from_panel(json.loads(raw))
        except (ValueError, OSError, RecursionError):
            pass

    async def start(self, path):
        path.unlink(missing_ok=True)
        transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: self, family=socket.AF_UNIX, local_addr=str(path))
        try:
            path.chmod(0o600)
        except OSError:
            transport.close()
            path.unlink(missing_ok=True)
            raise
        return transport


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
    panel_input = None
    panel_path = work / "ps5.sock"
    bridge = None
    try:
        atomic(work / "chat_pid", f"{os.getpid()}\n")
        if (option("ps5_chat") == "1" and option("ps5_redirect") == "1"
                and option("enabled") == "1" and option("approved") == "1"):
            def change(state, clients):
                try:
                    atomic(work / "irc", f"{state} {clients}\n")
                    if not clients and bridge and bridge.ps5_sent:
                        bridge.ps5_sent = False
                        bridge.report()
                except OSError:
                    pass
            peer = option("publisher")
            address = os.environ.get("CONSOLELIVE_ADDRESS", "")
            check_network(address, os.environ.get("CONSOLELIVE_NETWORK", ""), peer)
            irc = LocalIrc(change, peer=peer)

            async def serve_irc():
                while True:
                    try:
                        await irc.start(address, 6667)
                        return
                    except OSError as error:
                        change("error", 0)
                        print("ConsoleLive chat:", type(error).__name__, file=sys.stderr)
                        await asyncio.sleep(5)

        bridge = Bridge(work, irc, bili_enabled=bili_on, ext_enabled=ext_on,
                        ps5_names=ext_on and option("ps5_names") == "1")
        if irc:
            try:
                panel_input = await PanelInput(bridge).start(panel_path)
            except OSError as error:
                print("ConsoleLive dashboard input:", type(error).__name__, file=sys.stderr)
            irc_task = asyncio.create_task(serve_irc())
        if ext_on and KEY_RE.fullmatch(ext_key):
            ext_server = await ExternalIngest(ext_key, bridge.ingest_external).start()
        elif ext_on and not bili_on:
            bridge.notify("config")
        await bridge.run()
    finally:
        if panel_input:
            panel_input.close()
            panel_path.unlink(missing_ok=True)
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
