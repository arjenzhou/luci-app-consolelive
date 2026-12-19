"""Admin-only login service. No packet capture, video output or public listener."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import signal
import sys
import time

from consolelive_ctl import exchange
from consolelive_platforms import (Bilibili, CallbackService, DouyinWeb, PROFILE,
                                   Problem, compact, config)

WORK = Path("/var/run/consolelive")
UCI = Path("/etc/config/consolelive")
TTL = 300


def revision():
    return secrets.token_hex(12)


def text(value, length=64):
    if not isinstance(value, str):
        return ""
    return "".join(ch for ch in value if ch.isprintable())[:length]


def prune(work, settings):
    """An old profile name must not bring back a removed owner's grant."""
    for path in work.glob("oauth-*.json"):
        name = path.stem[6:]
        if not PROFILE.fullmatch(name) or (work / ("owned-" + name + ".json")).exists():
            continue
        entry = settings.get(name, {})
        try:
            keep = (entry.get(".type") == "target" and entry.get("kind") == "bili"
                    and Bilibili(work, name, entry).session())
        except Problem:
            keep = False
        if not keep:
            path.unlink(missing_ok=True)
    main = settings["main"]
    try:
        keep = DouyinWeb(work, main).session()
    except Problem:
        keep = False
    if not keep:
        (work / "douyin-web.json").unlink(missing_ok=True)


class Login:
    """One explicit, cancellable web grant or mobile sign-in confirmation."""
    def __init__(self, work, name, kind, options):
        self.work, self.name, self.kind = work, name, kind
        self.label = text(options.get("label")) or name
        self.rev = revision()
        self.identity = {}
        self.provider = self.broker = self.problem = None
        self.challenge = self.task = None
        self.wake = asyncio.Event()
        self.state = "idle"
        self.seen = self.confirmed = None
        self.supports_login = False
        try:
            if kind == "bili":
                self.provider = Bilibili(work, name, options)
            if kind == "douyin_web":
                self.provider = DouyinWeb(work, options)
                options = {"broker": options.get("dy_broker"), "broker_key": options.get("dy_broker_key")}
            if kind == "douyin" or options.get("broker") or options.get("broker_key"):
                self.broker = CallbackService(options)
        except Problem as err:
            self.problem = err
            self.state = "invalid"

    @property
    def locked(self):
        return self.kind in ("bili", "douyin") and (self.work / ("owned-" + self.name + ".json")).exists()

    def summary(self):
        row = {"kind": self.kind, "revision": self.rev, "state": self.state,
               "locked": self.locked, "automatic": bool(self.broker)}
        if self.provider:
            stored = self.provider._stored()
            row.update(authorized=stored.get("expires", 0) > time.time(), expires=stored.get("expires", 0),
                       nickname=text(stored.get("nickname"), 48))
            if stored and stored["session"] == self.identity.get("session"):
                row.update({k: v for k, v in self.identity.items() if k != "session"})
        else:
            if self.seen is not None:
                row.update(device_age=max(0, int(time.monotonic() - self.seen)),
                           supports_login=self.supports_login)
            if self.confirmed:
                row["confirmed_at"] = self.confirmed
        if self.challenge:
            row["seconds"] = self.remaining()
        if self.problem:
            row.update(error=self.problem.kind, code=self.problem.code)
        return row

    def remaining(self):
        return max(0, int(self.challenge["until"] - time.monotonic()))

    def command(self, action, value):
        if self.locked:
            raise Problem("owned")
        if self.state == "invalid":
            raise self.problem
        if action in ("show", "submit", "cancel"):
            c = self.challenge
            if not c or self.state != "pending" or not self.remaining() or c["reply"]:
                raise Problem("expired")
            if action == "show":
                return {"kind": self.kind, "link": c["link"], "desktop": c["desktop"],
                        "seconds": self.remaining(), "automatic": bool(self.broker)}
            if action == "submit":
                if not self.provider or not isinstance(value, str):
                    raise Problem("action")
                try:
                    c["reply"] = self.provider.callback(value, c["id"])
                except Problem as err:
                    if err.kind != "denied":
                        raise
                    c["cancelled"] = True
                    self.problem = err
                self.state = "authorizing"
            else:
                c["cancelled"] = True
                self.state = "cancelling"
            self.wake.set()
            return {}
        if action not in ("login", "inspect", "forget"):
            raise Problem("action")
        if self.task and not self.task.done():
            raise Problem("busy")
        self.rev = revision()
        self.state, self.problem = "checking", None
        self.task = asyncio.create_task(self.perform(action))
        return {}

    async def perform(self, action):
        try:
            if action == "forget":
                if self.provider:
                    await asyncio.to_thread(self.provider.token, logout=True)
                self.confirmed, self.seen, self.identity = None, None, {}
                self.supports_login = False
            elif action == "inspect":
                await self.inspect()
            else:
                await self.login()
        except Problem as err:
            self.problem = err
        except Exception:
            self.problem = Problem("internal")
        finally:
            self.state = "idle"
            self.challenge = None

    async def inspect(self):
        if self.kind == "douyin":
            result = await asyncio.to_thread(self.broker.request, "device", secrets.token_hex(24))
            if result.get("state") != "available":
                raise Problem("broker_version")
            seen = result.get("seen")
            self.seen = time.monotonic() - seen if type(seen) is int and seen >= 0 else None
            self.supports_login = result.get("supports_login") is True
            if self.seen is None or result["seen"] >= 30:
                raise Problem("device_offline")
            if not self.supports_login:
                raise Problem("broker_version")
            return
        self.identity = {}
        if self.kind == "douyin_web":
            await asyncio.to_thread(self.provider.identify)
        else:
            if not self.provider._stored().get("nickname"):
                await asyncio.to_thread(self.provider.identify)
            room = await asyncio.to_thread(self.provider.room)
            self.identity.update(room=str(room["room_id"]), room_title=text(room.get("title")),
                                 platform="live" if room["is_streaming"] else "offline")
            if room["is_banned"]:
                raise Problem("banned")
        self.identity["session"] = self.provider.session()

    async def login(self):
        self.confirmed = None
        uid = secrets.token_hex(24)
        kind = {"bili": "oauth", "douyin_web": "douyin_web", "douyin": "device_login"}[self.kind]
        links = self.provider.login_urls(uid) if self.provider else ("", "")
        if self.broker:
            details = {"label": self.label} if not self.provider else {}
            opened = await asyncio.to_thread(self.broker.request, "open", uid, kind=kind, **details)
            if opened.get("state") != "waiting":
                raise Problem("broker")
        self.wake.clear()
        c = self.challenge = {"id": uid, "link": links[0], "desktop": links[1],
                              "until": time.monotonic() + TTL, "reply": None, "cancelled": False}
        self.state = "pending"
        try:
            while True:
                if c["cancelled"]:
                    return
                if not self.remaining():
                    raise Problem("expired")
                if c["reply"]:
                    break
                if self.broker:
                    try:
                        answer = await asyncio.to_thread(self.broker.request, "poll", uid)
                    except Problem as err:
                        if c["cancelled"] or c["reply"]:
                            continue
                        if err.kind != "network":
                            raise
                        self.problem = err
                    else:
                        if c["cancelled"] or c["reply"]:
                            continue
                        if not self.remaining():
                            raise Problem("expired")
                        self.problem = None
                        state = answer.get("state")
                        if state == "ready":
                            reply = answer.get("result")
                            if self.provider:
                                c["reply"] = self.provider.callback(reply, uid)
                            elif isinstance(reply, dict) and reply.get("authorized") is True:
                                self.confirmed, self.seen = int(time.time()), time.monotonic()
                                self.supports_login = True
                                return
                            else:
                                raise Problem("response")
                            break
                        if state != "waiting":
                            raise Problem(state if state in ("expired", "denied") else "broker")
                try:
                    await asyncio.wait_for(self.wake.wait(), 3 if self.broker else self.remaining())
                except asyncio.TimeoutError:
                    pass
                self.wake.clear()
            if self.locked:
                raise Problem("owned")
            self.state, self.problem = "authorizing", None
            await asyncio.to_thread(self.provider.sign_in, c["reply"])
            self.identity = {}
        finally:
            self.challenge = None
            self.state = "finishing"
            if self.broker:
                try:
                    await asyncio.to_thread(self.broker.request, "discard", uid)
                except Problem:
                    pass



class Accounts:
    """Only one process owns a given grant, including when streaming is active."""
    def __init__(self, work, settings):
        self.work, self.settings = work, settings
        self.local, self.active, self.labels = {}, {}, {}
        self.tasks = []
        main = settings["main"]
        enabled = main.get("enabled") == "1" and main.get("approved") == "1" and bool(main.get("publisher"))
        if main.get("dy_client"):
            self.local["douyin_web"] = Login(work, "douyin_web", "douyin_web", main)
        for name, options in settings.items():
            if not isinstance(options, dict) or options.get(".type") != "target" or not PROFILE.fullmatch(name):
                continue
            kind = options.get("kind")
            if kind not in ("bili", "douyin") or len(self.labels) >= 8:
                continue
            profile = "target:" + name
            self.labels[profile] = text(options.get("label")) or name
            if kind == "bili" and enabled and main.get("mode") == "studio":
                self.active[profile] = name
            else:
                self.local[profile] = Login(work, name, kind, options)

    def studio_rows(self):
        if not self.active:
            return {}
        try:
            panel = json.loads((self.work / "studio").read_text())
            if (not (self.work / "control.sock").is_socket() or not panel.get("active")
                    or abs(time.time() - panel["updated"]) > 12):
                return {}
            return {v["id"]: v for v in panel["targets"] if v.get("kind") == "bili"}
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            return {}

    @staticmethod
    def live_summary(row):
        # Never expose a broadcast approval challenge through the login API.
        if not row or not row.get("login_revision"):
            return {"kind": "bili", "state": "invalid", "error": row.get("error", "unavailable")}
        data = {key: row[key] for key in ("kind", "authorized", "room", "room_title", "platform",
                                          "error", "code") if key in row}
        state = row.get("state")
        locked = bool(row.get("owned") or row.get("pending_start") or state in ("grant", "starting", "closing"))
        if row.get("challenge") == "oauth":
            data.update(state="pending", seconds=row.get("login_seconds", 0))
        else:
            data["state"] = state if state in ("checking", "authorizing") else "idle"
        data.update(locked=locked, revision=row["revision"] + "." + row["login_revision"], active=True)
        return data

    async def rows(self):
        result = []
        studio = self.studio_rows()
        for profile, label in self.labels.items():
            if profile in self.active:
                name = self.active[profile]
                data = self.live_summary(studio.get(name, {}))
                if name in self.settings:
                    try:
                        stored = Bilibili(self.work, name, self.settings[name])._stored()
                        data.update(nickname=text(stored.get("nickname"), 48), expires=stored.get("expires", 0))
                    except Problem:
                        pass
            else:
                data = self.local[profile].summary()
            result.append(dict(data, profile=profile, label=label))
        if "douyin_web" in self.local:
            result.append(dict(self.local["douyin_web"].summary(), profile="douyin_web"))
        return result

    async def command(self, data):
        if not isinstance(data, dict):
            raise Problem("action")
        action, profile, rev, value = (data.get(k, "") for k in ("action", "profile", "revision", "value"))
        if not all(isinstance(v, str) for v in (action, profile, rev, value)) or len(value) > 8192:
            raise Problem("action")
        if action == "list":
            return {"ok": True, "running": True, "accounts": await self.rows()}
        if action not in ("login", "inspect", "forget", "show", "submit", "cancel"):
            raise Problem("action")
        if not rev:
            raise Problem("stale")
        if profile in self.active:
            name = self.active[profile]
            row = self.studio_rows().get(name, {})
            summary = self.live_summary(row)
            if summary.get("revision") != rev:
                raise Problem("stale")
            if summary.get("locked"):
                raise Problem("owned")
            if action in ("show", "submit", "cancel"):
                action += "_login"
            return await asyncio.to_thread(exchange, self.work / "control.sock",
                                           {"action": action, "profile": name, "value": value,
                                            "revision": row["revision"], "login_revision": row["login_revision"]})
        login = self.local.get(profile)
        if not login or login.rev != rev:
            raise Problem("stale")
        return {"ok": True, **login.command(action, value)}

    async def refresh(self):
        # Bilibili refresh must occur before the access token expires. The file
        # lock in WebAccount also covers the official chat reader.
        while True:
            for login in self.local.values():
                if (login.kind == "bili" and login.provider and login.state == "idle"
                        and not login.locked and login.provider.authorized()):
                    try:
                        await asyncio.to_thread(login.provider.refresh_if_due)
                    except (Problem, OSError):
                        pass
            await asyncio.sleep(120)

    def start(self):
        if any(login.kind == "bili" for login in self.local.values()):
            self.tasks.append(asyncio.create_task(self.refresh()))

    async def close(self):
        jobs = self.tasks + [item.task for item in self.local.values() if item.task]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)



async def serve(accounts, stop, current):
    path = accounts.work / "accounts.sock"

    async def handle(reader, writer):
        try:
            try:
                data = json.loads(await asyncio.wait_for(reader.readline(), 2))
                if stop.is_set() or not current():
                    raise Problem("stale")
                result = await accounts.command(data)
            except Problem as err:
                result = {"ok": False, "error": err.kind, "code": err.code}
            except (ValueError, RecursionError, asyncio.TimeoutError):
                result = {"ok": False, "error": "action"}
            except OSError:
                result = {"ok": False, "error": "unavailable"}
            except Exception:
                result = {"ok": False, "error": "internal"}
            writer.write((compact(result) + "\n").encode())
            await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()

    path.unlink(missing_ok=True)
    server = await asyncio.start_unix_server(handle, str(path), limit=32768)
    os.chmod(path, 0o600)
    inode = path.stat().st_ino
    accounts.start()
    try:
        await stop.wait()
    finally:
        server.close()
        await server.wait_closed()
        if path.exists() and path.stat().st_ino == inode:
            path.unlink()
        await accounts.close()


async def main():
    os.umask(0o077)
    WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    snapshot = UCI.read_bytes()
    settings = config()
    if snapshot != UCI.read_bytes():
        raise Problem("stale")
    prune(WORK, settings)
    if sys.argv[1:] != ["--prune"]:
        await serve(Accounts(WORK, settings), stop, lambda: snapshot == UCI.read_bytes())


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (OSError, Problem):
        sys.exit(1)
