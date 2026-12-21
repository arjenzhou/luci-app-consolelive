"""Persistent studio. A new publisher has a new ID and fresh decoder state."""
import asyncio
from collections import deque
import json
import os
from pathlib import Path
import re
import secrets
import time

from consolelive_flv import MAX_CLIENTS, Relay, telemetry
from consolelive_platforms import PROFILE, Problem, compact, config
from consolelive_targets import Target

MAX_PROFILES = 8
UCI_FILE = Path("/etc/config/consolelive")


class Source(Relay):
    def __init__(self, studio):
        super().__init__(studio.router, studio.viewers, studio.work, studio.max_clients)
        self.studio = studio

    async def listen_http(self):
        try:
            server = await super().listen_http()
            self.studio.http_error = False
            return server
        except OSError:
            # A busy preview port must not interrupt other destinations.
            self.viewers = None
            self.studio.http_error = True
            return None

    def start_session(self):
        super().start_session()
        self.studio.new_input()

    def end_session(self):
        super().end_session()
        self.studio.lost_input()


class Studio:
    def __init__(self, router, viewers, work, max_clients=MAX_CLIENTS, *, local_only=False, ps5=False):
        self.local_only, self.ps5 = local_only, ps5
        self.once = None
        self.last_once = {}
        self.router, self.viewers, self.work = router, viewers, work
        self.max_clients = max_clients
        self.socket = work / "control.sock"
        self.targets = {}
        self.tasks = {}
        self.revisions = {}
        self.source = self.exclusive = None
        self.grace = 15
        self.uci_error = self.input_error = ""
        self.http_error = self.closing = False
        self.sessions = 0
        self.events = deque(maxlen=20)
        self.previous = {}

    def event(self, state, profile="", error=""):
        self.events.appendleft({"at": int(time.time()), "id": profile, "state": state, "error": error})

    @property
    def online(self):
        return bool(self.source and self.source.online)

    def new_input(self):
        self.sessions += 1
        self.last_once = {}
        self.input_error = ""
        self.event("input_started")
        for target in self.targets.values():
            target.on_new_input()

    def lost_input(self):
        self.exclusive = None
        self.event("input_lost")
        for target in self.targets.values():
            if target.name == self.once:
                target.pause()
            target.on_lost_input()

    def on_live(self, target):
        if self.exclusive == target.name:
            self.exclusive = None
            for peer in self.targets.values():
                if peer is not target and peer.wanted:
                    peer.pause()

    async def reconcile(self, settings):
        main = settings["main"]
        configured = settings
        if (main.get("mode") != "studio" or main.get("enabled") != "1"
                or main.get("approved") != "1" or not main.get("publisher")):
            # Also safe when the configuration was committed without procd reload.
            settings = {}
        try:
            self.grace = min(90, max(0, int(main.get("grace", "15"))))
        except (ValueError, TypeError):
            self.grace = 15
        profiles = {k: v for k, v in settings.items()
                    if isinstance(v, dict) and v.get(".type") == "target"}
        self.uci_error = ""
        if len(profiles) > MAX_PROFILES or any(not PROFILE.fullmatch(k) for k in profiles):
            self.uci_error = "profiles"
        valid = {name: {k: v for k, v in item.items() if not k.startswith(".")}
                 for name, item in profiles.items() if PROFILE.fullmatch(name)}
        selected = dict(list(valid.items())[:MAX_PROFILES])
        old = [name for name, target in self.targets.items() if name != self.once and selected.get(name) != target.options]
        for name in old:
            if name == self.exclusive:
                self.exclusive = None
            self.targets[name].retire()
        if old:
            await asyncio.gather(*(asyncio.shield(self.tasks[name]) for name in old), return_exceptions=True)
            for name in old:
                target, incoming = self.targets[name], configured.get(name, {})
                if (target.account and not target.owned and not target.journal.exists()
                        and (incoming.get("kind") != "bili" or any(
                            incoming.get(k) != target.options.get(k)
                            for k in ("bili_client", "bili_secret", "redirect")))):
                    await asyncio.to_thread(target.account.token, logout=True)
                self.previous.pop(name, None)
                del self.tasks[name], self.targets[name], self.revisions[name]
        for name, opts in selected.items():
            if name in self.targets:
                continue
            target = self.targets[name] = Target(self, name, opts)
            self.revisions[name] = secrets.token_hex(8)
            self.tasks[name] = asyncio.create_task(target.run())

    async def reload(self):
        previous = None
        while True:
            try:
                stamp = UCI_FILE.stat()
                marker = (stamp.st_ino, stamp.st_mtime_ns, stamp.st_size)
                if marker != previous:
                    await self.reconcile(await asyncio.to_thread(config))
                    previous = marker
            except (OSError, Problem, KeyError, TypeError, ValueError):
                self.uci_error = "uci"
            await asyncio.sleep(2)

    def report(self):
        rows = []
        once = self.last_once
        for name, target in self.targets.items():
            row = target.view()
            row["revision"] = self.revisions[name]
            if self.tasks[name].done() and not target.retiring:
                row["state"], row["error"] = "error", "internal"
            if name == self.once:
                if target.retiring:
                    continue
                once = {k: row[k] for k in ("service_ref", "revision", "state", "error") if k in row}
                if target.end_requested:
                    once["state"] = "closing"
                if not target.owned and not target.end_requested and row["state"] in ("error", "paused"):
                    self.last_once = once = once if row["state"] == "error" else {}
                    target.retire()
                continue
            marker = (row["state"], row.get("error", ""))
            if self.previous.get(name) != marker:
                self.event(marker[0], name, marker[1])
                self.previous[name] = marker
            rows.append(row)
        if self.once and self.tasks[self.once].done():
            name, self.once = self.once, None
            del self.tasks[name], self.targets[name], self.revisions[name]
        if self.local_only and not once:
            (self.work / "studio").unlink(missing_ok=True)
            return
        orphans = [p.stem[6:] for p in self.work.glob("owned-*.json")
                   if p.stem[6:] not in self.targets and PROFILE.fullmatch(p.stem[6:])]
        data = {"active": not self.local_only, "once": once, "input": self.online, "sessions": self.sessions,
                "http_error": self.http_error, "input_error": self.input_error,
                "error": self.uci_error, "targets": rows, "closing": orphans,
                "switch": self.exclusive or "", "updated": int(time.time()),
                "events": list(self.events), "input_kbps": self.source.rate if self.online else 0,
                "publisher": self.source.session if self.online else ""}
        telemetry(self.work / "studio", compact(data))

    def broadcast(self, ref, revision, value):
        if not self.ps5 or not self.online or self.source.session != revision:
            raise Problem("stale")
        if self.once or self.exclusive or self.uci_error or len(self.targets) >= MAX_PROFILES or any(
                t.service_ref == ref and (t.wanted or t.owned) for t in self.targets.values()):
            raise Problem("busy")
        try:
            request = json.loads(value)
        except ValueError:
            raise Problem("config") from None
        if (not re.fullmatch("[0-9a-f]{24}", ref) or not isinstance(request, dict)
                or set(request) != {"port", "key", "approved"} or request["approved"] is not True
                or type(request["port"]) is not int or not 1024 <= request["port"] <= 65535):
            raise Problem("config")
        # The hyphen is outside PROFILE, so a saved destination cannot share this slot.
        name = "once-" + ref
        target = Target(self, name, {"kind": "external", "enabled": "1", "service_ref": ref,
                                    "broker": "http://127.0.0.1:" + str(request["port"]),
                                    "broker_key": request["key"]})
        if target.setup_error:
            raise target.setup_error
        self.last_once = {}
        self.once = name
        self.targets[name] = target
        self.revisions[name] = secrets.token_hex(8)
        self.tasks[name] = asyncio.create_task(target.run())
        self.report()
        return {"revision": self.revisions[name]}

    def command(self, data):
        if not isinstance(data, dict) or self.closing:
            raise Problem("busy")
        name, action = data.get("profile"), data.get("action")
        value = data.get("value", "")
        if (not isinstance(name, str) or not isinstance(action, str)
                or not isinstance(value, str) or len(value) > 8192):
            raise Problem("action")
        if action == "broadcast":
            return self.broadcast(name, data.get("revision"), value)
        if action == "end_broadcast":
            if self.once != "once-" + name or self.revisions[self.once] != data.get("revision"):
                raise Problem("stale")
            self.targets[self.once].pause()
            self.report()
            return {}
        if name == self.once or name not in self.targets or self.revisions[name] != data.get("revision"):
            raise Problem("stale")
        target = self.targets[name]
        if "login_revision" in data and target.login_revision != data["login_revision"]:
            raise Problem("stale")
        if (action == "only" and target.state == "sending" and target.output
                and target.output.current() and time.monotonic() - target.output.last < 6):
            self.exclusive = name
            self.on_live(target)
            return {}
        result = target.command(action, value)
        if action == "only":
            self.exclusive = name
        elif action in ("stop", "start", "stage", "retry"):
            self.exclusive = None
        return result

    async def handle(self, reader, writer):
        try:
            try:
                raw = await asyncio.wait_for(reader.readline(), 2)
                result = {"ok": True, **self.command(json.loads(raw))}
            except Problem as err:
                result = {"ok": False, "error": err.kind}
            except (ValueError, TypeError, RecursionError, asyncio.TimeoutError):
                result = {"ok": False, "error": "action"}
            writer.write((compact(result) + "\n").encode())
            await writer.drain()
        except (OSError, ConnectionError):
            pass
        finally:
            writer.close()

    async def input_loop(self):
        while True:
            self.source = Source(self)
            try:
                await self.source.run()
            except Exception as err:
                self.input_error = err.kind if isinstance(err, Problem) else (
                    "timeout" if isinstance(err, asyncio.TimeoutError) else "input")
                if not self.events or self.events[0]["error"] != self.input_error:
                    self.event("input_error", error=self.input_error)
                telemetry(self.work / "last_error", str(int(time.time())) + "\n")
            finally:
                self.source = None
            await asyncio.sleep(2)

    async def run(self):
        self.socket.unlink(missing_ok=True)
        server = await asyncio.start_unix_server(self.handle, str(self.socket), limit=32768)
        os.chmod(self.socket, 0o600)
        workers = [asyncio.create_task(self.input_loop())]
        if not self.local_only:
            workers.append(asyncio.create_task(self.reload()))
        try:
            while True:
                for job in workers:
                    if job.done():
                        await job
                        raise RuntimeError("worker stopped")
                self.report()
                await asyncio.sleep(1)
        finally:
            self.closing = True
            server.close()
            self.socket.unlink(missing_ok=True)
            for job in workers:
                job.cancel()
            for target in self.targets.values():
                target.retire()
            await server.wait_closed()
            await asyncio.gather(*workers, *self.tasks.values(), return_exceptions=True)
            for path in ("studio", "session", "progress", "http"):
                (self.work / path).unlink(missing_ok=True)
