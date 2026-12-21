"""One independently controlled publishing destination and its platform session."""
import asyncio
import hashlib
import json
import re
import secrets
import time
import uuid

from consolelive_platforms import (
    Bilibili, CallbackService, Problem, atomic, compact, destination, plain,
)
from consolelive_publish import Output

CHALLENGE_SECONDS = 300
STAGE_SECONDS = 600
NO_OUTPUT_LIMIT = 120


class Interrupted(Exception):
    """The user has stopped this output or the input has gone away."""


def clean(text, length=80):
    if not isinstance(text, str):
        return ""
    return "".join(c for c in text if c.isprintable())[:length].strip()


class Target:
    def __init__(self, studio, name, options):
        self.studio, self.name, self.options = studio, name, options
        self.kind = options.get("kind", "rtmp")
        self.service_ref = options.get("service_ref", "") if self.kind == "external" else ""
        self.label = clean(options.get("label"), 48) or name
        self.title = clean(options.get("title"))
        self.area = clean(options.get("area"), 32)
        self.wanted = options.get("enabled") == "1"
        self.generation = 0
        self.wake = asyncio.Event()
        self.retiring = self.end_requested = False
        self.login_requested = self.logout_requested = False
        self.login_revision = secrets.token_hex(8)
        self.inspect_requested = False
        self.account = self.broker = self.challenge = self.output = None
        self.temp = self.live_url = None
        self.temp_until = self.hold_until = self.keep_at = 0
        self.failure = self.setup_error = self.health_error = None
        self.blocked = False
        self.state = "waiting"
        self.attempts = self.consecutive = self.retry_at = 0
        self.account_title = self.room = ""
        self.owned = None
        self.pending_start = False
        self.journal = studio.work / ("owned-" + name + ".json")
        self.last_contact = self.next_close = self.renew_at = 0
        self.last_output = 0
        self.in_close = False
        self.cause = None
        self.platform = "unknown"
        try:
            if self.service_ref and (not isinstance(self.service_ref, str) or
                                     not re.fullmatch("[a-f0-9]{24}", self.service_ref)):
                raise Problem("config")
            if self.kind == "bili":
                self.account = Bilibili(studio.work, name, options)
            elif self.kind == "rtmp":
                self.address = destination(options.get("url"), options.get("key", ""))
            elif self.kind not in ("douyin", "external", "temporary"):
                raise Problem("config")
            if self.kind in ("douyin", "external") or (self.account and options.get("broker")):
                self.broker = CallbackService(options)
                if self.service_ref and not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", self.broker.endpoint):
                    raise Problem("broker_config")
            identity = [self.kind, self.name, self.account.binding if self.account else "",
                        options.get("biz_code", ""), options.get("broker", "")]
            if self.service_ref:
                identity.append(self.service_ref)
            self.binding = hashlib.sha256(compact(identity).encode()).hexdigest()
            if self.journal.exists():
                self.recover(json.loads(self.journal.read_text()))
        except Problem as err:
            self.setup_error = err
        except (OSError, ValueError, TypeError):
            self.setup_error = Problem("orphan")

    def recover(self, saved):
        # Never turn a request whose result was lost into ownership of a room.
        if (not isinstance(saved, dict) or saved.get("binding") != self.binding
                or self.kind not in ("bili", "douyin", "external")
                or not isinstance(saved.get("id"), str)
                or not isinstance(saved.get("room_id"), str)
                or str(uuid.UUID(saved["id"], version=4)) != saved["id"]):
            raise Problem("orphan")
        if self.kind == "bili":
            for field in ("room_id", "open_id"):
                plain(saved.get(field), 256, "orphan")
            if saved.get("pending") is True:
                self.room = saved["room_id"]
                self.blocked = self.pending_start = True
                self.failure = Problem("unknown_start")
                self.state = "error"
                return
            plain(saved.get("live_key"), 2048, "orphan")
        self.room = saved["room_id"]
        self.owned = saved
        self.end_requested = True

    @property
    def sending(self):
        return (self.wanted and not self.retiring and not self.end_requested
                and not self.blocked and self.studio.online)

    def view(self):
        now = time.monotonic()
        error = self.setup_error or self.failure or self.health_error
        info = {"id": self.name, "label": self.label, "kind": self.kind, "enabled": self.wanted,
                "state": self.state, "title": self.title, "area": self.area,
                "room": self.room if self.kind == "bili" else "", "room_title": self.account_title,
                "platform": self.platform,
                "authorized": bool(self.account and self.account.authorized()),
                "challenge": self.challenge["kind"] if self.challenge else "",
                "owned": bool(self.owned), "pending_start": self.pending_start,
                "staged": bool(self.temp), "retries": self.attempts,
                "retry_in": max(0, int(self.retry_at - now)),
                "hold": max(0, int(self.hold_until - now)),
                "expires": max(0, int(self.temp_until - now))}
        if self.service_ref and not self.setup_error and self.broker:
            info["service_ref"] = self.service_ref
        if self.account:
            info["login_revision"] = self.login_revision
            if self.challenge and self.challenge["kind"] == "oauth":
                info["login_seconds"] = max(0, int(self.challenge["until"] - now))
        if self.output and self.output.first:
            info.update(bitrate=self.output.rate, duration=self.output.duration,
                        sent_kib=self.output.total, age=int(now - self.output.last))
        if error:
            info.update(error=error.kind)
            if error.code is not None:
                info["code"] = error.code
        return info

    def signal(self):
        self.generation += 1
        self.wake.set()

    def pause(self):
        self.wanted = self.login_requested = self.inspect_requested = False
        self.temp = None
        self.temp_until = self.retry_at = self.hold_until = 0
        self.end_requested = True
        if not self.owned and self.failure and self.failure.kind != "unknown_start":
            self.failure, self.blocked = None, False
        self.signal()

    def retire(self):
        self.retiring = True
        self.pause()

    def on_lost_input(self):
        if self.temp and not self.temp_until:
            self.temp = None
        self.retry_at = self.consecutive = 0
        if self.owned or self.live_url:
            if self.live_url and self.wanted and not self.end_requested and self.studio.grace:
                self.hold_until = time.monotonic() + self.studio.grace
            else:
                self.end_requested = True
        if not self.login_requested:
            self.signal()
        else:
            self.wake.set()

    def on_new_input(self):
        self.attempts = self.consecutive = self.retry_at = 0
        if self.temp_until:
            if self.temp_until <= time.monotonic():
                self.temp = None
            # The first publisher consumes the reservation even if it leaves
            # before the next output worker tick.
            self.temp_until = 0
        if self.hold_until:
            if time.monotonic() >= self.hold_until:
                self.end_requested = True
            self.hold_until = 0
            self.last_output = time.monotonic()
        if (self.failure and not self.owned and not self.pending_start
                and self.failure.kind not in ("unknown_start", "orphan")):
            self.failure, self.blocked = None, False
        self.wake.set()

    def on_progress(self):
        self.failure = None
        self.studio.on_live(self)

    def challenge_value(self, value):
        c = self.challenge
        if not c or c["until"] <= time.monotonic() or c["reply"]:
            raise Problem("expired")
        if c["kind"] == "oauth":
            return self.account.callback(value, c["id"])
        if c["kind"] == "grant":
            return self.account.grant_callback(value, c["id"], c["open_id"])
        raise Problem("action")

    def command(self, action, value=""):
        if self.retiring:
            raise Problem("busy")
        if action == "stop":
            self.pause()
            return {}
        if action in ("show_login", "submit_login"):
            # A stale account dialog must never display or accept a live grant.
            if not self.challenge or self.challenge["kind"] != "oauth":
                raise Problem("expired")
            action = action[:-6]
        if action == "cancel_login":
            if (not self.challenge or self.challenge["kind"] != "oauth"
                    or self.challenge["reply"] or self.owned or self.pending_start):
                raise Problem("expired")
            # Do not let the next publisher tick immediately request login again.
            self.pause()
            return {}
        if self.pending_start and action not in ("ack", "inspect"):
            raise Problem("unknown_start")
        if action == "forget":
            if not self.account or self.owned or self.challenge or self.state in ("starting", "authorizing"):
                raise Problem("busy")
            self.pause()
            self.logout_requested = True
            return {}
        if action == "show":
            c = self.challenge
            if not c or c["until"] <= time.monotonic() or not c["link"]:
                raise Problem("expired")
            return {"kind": c["kind"], "link": c["link"], "desktop": c["desktop"],
                    "seconds": int(c["until"] - time.monotonic()), "automatic": bool(self.broker)}
        if action == "submit":
            reply = self.challenge_value(value)
            self.challenge["reply"] = reply
            self.wake.set()
            return {}
        if action == "ack":
            # A lost response cannot prove that the room is still running.
            # Only the admin can explicitly acknowledge an external stop.
            if self.pending_start:
                self.journal.unlink(missing_ok=True)
                self.pending_start = self.blocked = False
                self.failure = self.cause = None
                self.platform = "manual"
                self.pause()
                return {}
            if self.setup_error and self.setup_error.kind == "orphan" and self.journal.exists():
                self.journal.unlink()
                self.setup_error = None
                self.platform = "manual"
                self.pause()
                return {}
            if (not self.owned or self.live_url or self.in_close or not self.end_requested
                    or not self.failure or self.failure.kind not in ("close_failed", "unknown_start")):
                raise Problem("busy")
            self.journal.unlink(missing_ok=True)
            self.owned, self.failure, self.blocked = None, None, False
            self.cause = None
            self.next_close = 0
            self.platform = "manual"
            self.pause()
            return {}
        if action == "retry" and self.owned and self.end_requested:
            self.next_close = 0
            self.wake.set()
            return {}
        if self.setup_error:
            raise self.setup_error
        if self.end_requested or self.logout_requested or self.state == "starting":
            raise Problem("busy")
        if action == "inspect":
            if not self.account or self.owned or self.challenge or self.login_requested:
                raise Problem("busy")
            self.inspect_requested = True
            self.wake.set()
            return {}
        if self.failure and self.failure.kind == "unknown_start" and action != "retry":
            raise self.failure
        if action == "login":
            if not self.account or self.owned or self.challenge:
                raise Problem("busy")
            self.login_requested = True
        elif action == "stage" and self.kind == "temporary":
            self.temp = destination(value)
            self.temp_until = 0 if self.studio.online else time.monotonic() + STAGE_SECONDS
            self.wanted = True
        elif action in ("start", "retry", "only"):
            if self.challenge:
                raise Problem("busy")
            if action == "only" and not self.studio.online:
                raise Problem("no_input")
            if action == "only" and self.kind == "temporary" and not self.temp:
                raise Problem("no_address")
            self.wanted = True
        else:
            raise Problem("action")
        self.failure, self.cause, self.blocked = None, None, False
        self.consecutive = self.retry_at = 0
        self.signal()
        return {}

    async def wait(self, seconds=1):
        try:
            await asyncio.wait_for(self.wake.wait(), seconds)
        except asyncio.TimeoutError:
            pass
        self.wake.clear()

    def check(self, generation, login=False):
        if (self.retiring or generation != self.generation or self.end_requested
                or not (self.login_requested if login else self.sending)):
            raise Interrupted()

    async def broker_call(self, op, uid, **fields):
        return await asyncio.to_thread(self.broker.request, op, uid, **fields)

    async def confirm(self, kind, uid, generation, link="", desktop="", **params):
        login = kind == "oauth"
        self.check(generation, login)
        if self.broker:
            try:
                if kind == "external" and self.service_ref:
                    params["service_ref"] = self.service_ref
                opened = await self.broker_call("open", uid, kind=kind, **params)
            except Problem as err:
                if kind in ("douyin", "external") and err.kind == "http" and err.code in (400, 403, 404, 409, 429, 503):
                    self.journal.unlink(missing_ok=True)
                    self.owned = None
                raise
            if opened.get("state") != "waiting":
                raise Problem("broker")
        expires = time.monotonic() + CHALLENGE_SECONDS
        c = {"kind": kind, "id": uid, "link": link, "desktop": desktop,
             "until": expires, "reply": None, **params}
        self.challenge = c
        if login:
            self.login_revision = secrets.token_hex(8)
        self.state = kind
        try:
            while time.monotonic() < expires:
                self.check(generation, login)
                if c["reply"]:
                    return c["reply"]
                if self.broker:
                    try:
                        response = await self.broker_call("poll", uid)
                    except Problem as err:
                        if err.kind != "network":
                            raise
                        self.failure = err
                    else:
                        self.check(generation, login)
                        if time.monotonic() >= expires:
                            raise Problem("expired")
                        if c["reply"]:
                            return c["reply"]
                        if response.get("state") == "uncertain":
                            raise Problem("unknown_start")
                        if response.get("state") in ("denied", "ended", "closing", "expired"):
                            raise Problem("denied")
                        if response.get("state") == "ready":
                            if kind in ("douyin", "external"):
                                return response.get("result")
                            return self.challenge_value(response.get("result"))
                        self.failure = None
                await self.wait(2)
            raise Problem("expired")
        finally:
            self.challenge = None
            if self.broker and kind not in ("douyin", "external"):
                try:
                    await self.broker_call("discard", uid)
                except Problem:
                    pass

    async def login(self):
        self.login_requested = True
        generation = self.generation
        state = secrets.token_hex(24)
        try:
            code = await self.confirm("oauth", state, generation, *self.account.login_urls(state))
            self.check(generation, True)
            self.state = "authorizing"
            await asyncio.to_thread(self.account.sign_in, code)
            self.check(generation, True)
            self.room = self.account_title = ""
            self.failure = self.health_error = None
            self.platform = "unknown"
            self.inspect_requested = not self.sending
        finally:
            self.login_requested = False

    def record(self, **fields):
        self.owned = {"binding": self.binding, **fields}
        atomic(self.journal, compact(self.owned))

    def update_room(self, data):
        self.room = str(data["room_id"])
        self.account_title = clean(data.get("title"))
        self.platform = "live" if data["is_streaming"] else "offline"
        self.health_error = None

    async def inspect_room(self):
        self.inspect_requested = False
        self.state = "checking"
        try:
            data = await asyncio.to_thread(self.account.room)
            self.update_room(data)
            self.health_error = Problem("banned") if data["is_banned"] else None
        except Problem as error:
            # The account may have message access but no one-click live scope.
            self.health_error = error
            self.platform = "unknown"

    async def bili_start(self):
        generation = self.generation
        self.state = "checking"
        room = await asyncio.to_thread(self.account.room)
        self.check(generation)
        self.update_room(room)
        if room["is_banned"]:
            raise Problem("banned")
        if room["is_streaming"]:
            raise Problem("already_live")
        uid = str(uuid.uuid4())
        open_id = room["open_id"]
        link = await asyncio.to_thread(self.account.grant, uid, open_id)
        token = await self.confirm("grant", uid, generation, link, link,
                                   open_id=open_id, biz_code=self.account.biz)
        self.check(generation)
        latest = await asyncio.to_thread(self.account.room)
        self.check(generation)
        if (latest["open_id"] != open_id or latest["room_id"] != room["room_id"]
                or latest["is_banned"] or latest["is_streaming"]):
            raise Problem("changed")
        if any(other is not self and other.kind == "bili" and other.room == self.room
               and (other.owned or other.pending_start or other.state == "starting")
               for other in self.studio.targets.values()):
            raise Problem("duplicate")
        self.state = "starting"
        atomic(self.journal, compact({"binding": self.binding, "id": uid,
                                     "open_id": open_id, "room_id": self.room, "pending": True}))
        try:
            data = await asyncio.to_thread(self.account.start, open_id, token)
            key = plain(data.get("live_key"))
        except Exception as err:
            if isinstance(err, Problem) and err.kind in ("platform", "oauth"):
                # A definitive rejection did not create this broadcast.
                self.journal.unlink(missing_ok=True)
                raise
            self.pending_start = True
            raise Problem("unknown_start", getattr(err, "code", None)) from None
        # Register ownership before processing the URL, including when a stop
        # command arrived while startLive was in flight.
        self.record(id=uid, open_id=open_id, room_id=self.room, live_key=key)
        self.platform = "started"
        self.check(generation)
        self.live_url = destination(data.get("push_url"))
        self.last_output = time.monotonic()
        self.keep_at = self.last_output + 30

    async def douyin_start(self):
        generation = self.generation
        uid = str(uuid.uuid4())
        self.state = "checking"
        # Record the request before sending it. The companion can race a local
        # cancellation while its private SDK is showing a confirmation dialog.
        try:
            self.record(id=uid, room_id="")
        except OSError:
            # No open was sent. Do not try to close a job that never existed.
            self.owned = None
            raise Problem("storage") from None
        result = await self.confirm(self.kind, uid, generation, title=self.title, area=self.area,
                                    label=self.label)
        self.check(generation)
        if not isinstance(result, dict):
            raise Problem("response")
        self.room = plain(result.get("room_id"), 256)
        self.record(id=uid, room_id=self.room)
        self.last_output = time.monotonic()
        self.keep_at = self.last_output + 15
        self.live_url = destination(result.get("push_url"))
        await self.maintain()

    async def maintain(self):
        now = time.monotonic()
        record = self.owned
        if self.kind in ("douyin", "external"):
            state = await self.broker_call("keep", record["id"], room_id=self.room)
            if self.owned is not record or self.end_requested:
                return
            if state.get("state") != "live":
                raise Problem("ended")
            self.keep_at = now + 15
            self.platform = "device_offline" if state.get("device_age", 0) > 45 else "started"
        else:
            room = await asyncio.to_thread(self.account.room)
            if self.owned is not record or self.end_requested:
                return
            if str(room["room_id"]) != record["room_id"] or room["open_id"] != record["open_id"]:
                raise Problem("changed")
            self.update_room(room)
            if not room["is_streaming"] or room["is_banned"]:
                raise Problem("ended")
            self.keep_at = now + 45
        self.last_contact = time.monotonic()
        self.health_error = None

    async def watchdog(self):
        # The encoder must keep draining while platform health calls are in flight.
        while not self.retiring:
            await asyncio.sleep(1)
            if (self.account and not self.owned and not self.login_requested
                    and not self.logout_requested and time.monotonic() >= self.renew_at):
                self.renew_at = time.monotonic() + 120
                try:
                    await asyncio.to_thread(self.account.refresh_if_due)
                except (Problem, OSError):
                    self.renew_at = time.monotonic() + 60
            if not self.live_url or not self.owned or self.end_requested:
                continue
            if not self.hold_until and time.monotonic() - self.last_output > NO_OUTPUT_LIMIT:
                self.block(Problem("no_progress"))
                continue
            if self.keep_at > time.monotonic():
                continue
            record = self.owned
            try:
                await self.maintain()
            except Exception as exc:
                if self.owned is not record or self.end_requested:
                    continue
                err = exc if isinstance(exc, Problem) else Problem("network")
                self.platform = "unknown"
                if err.kind in ("ended", "changed") or (
                        self.kind in ("douyin", "external") and time.monotonic() - self.last_contact >= 55):
                    self.block(err)
                else:
                    self.keep_at = time.monotonic() + 10
                    self.health_error = err

    async def end_bili(self):
        try:
            await asyncio.to_thread(self.account.end, self.owned)
        except Problem:
            # If a previous request succeeded but its acknowledgement was
            # lost, a matching offline room also proves that we are done.
            room = await asyncio.to_thread(self.account.room)
            if (room["is_streaming"] or str(room["room_id"]) != self.owned["room_id"]
                    or room["open_id"] != self.owned["open_id"]):
                raise

    async def close(self):
        self.live_url = None
        self.health_error = None
        self.hold_until = 0
        if self.owned:
            self.state = "closing"
            if time.monotonic() < self.next_close and not self.retiring:
                return False
            self.in_close = True
            try:
                if self.kind == "bili":
                    await self.end_bili()
                else:
                    result = await self.broker_call("close", self.owned["id"], room_id=self.owned["room_id"])
                    if result.get("state") == "uncertain" and not self.owned["room_id"]:
                        self.failure = Problem("unknown_start")
                        self.next_close = time.monotonic() + 60
                        return False
                    if result.get("state") == "closing" and not self.next_close:
                        self.next_close = time.monotonic() + 4
                        return False
                    # Denial can cancel an outstanding start, never a known live room.
                    if result.get("state") != "ended" and not (
                            result.get("state") == "denied" and not self.owned["room_id"]):
                        raise Problem("closing")
                self.journal.unlink(missing_ok=True)
            except Exception as err:
                self.failure = Problem("close_failed", getattr(err, "code", None))
                self.next_close = time.monotonic() + (3 if self.kind in ("douyin", "external") else 20)
                return False
            finally:
                self.in_close = False
            self.owned = None
            self.platform = "ended" if self.room else "unknown"
            self.next_close = 0
            if self.failure and self.failure.kind == "close_failed":
                self.failure = self.cause if self.blocked else None
        self.end_requested = False
        return True

    def block(self, error):
        self.failure, self.blocked = error, True
        self.cause = error
        self.state = "error"
        if self.owned:
            self.end_requested = True
        if self.studio.exclusive == self.name:
            self.studio.exclusive = None
        self.signal()

    async def publish(self, source, address):
        if any(other is not self and other.output and other.output.address == address
               for other in self.studio.targets.values()):
            raise Problem("duplicate")
        self.state = "connecting"
        attempt = self.output = Output(self, source, address)
        try:
            await attempt.run()
        except (OSError, Problem) as err:
            if not attempt.current():
                return
            self.failure = err if isinstance(err, Problem) else Problem("ffmpeg")
            if self.failure.kind in ("ffmpeg", "codec", "rejected"):
                self.block(self.failure)
                return
            if attempt.first and time.monotonic() - attempt.first > 30:
                self.consecutive = 0
            self.attempts += 1
            self.consecutive += 1
            self.retry_at = time.monotonic() + min(60, 2 ** min(self.consecutive, 6))
            self.state = "retry"
        finally:
            self.output = None
            if self.state in ("connecting", "sending"):
                if self.owned and self.end_requested:
                    self.state = "closing"
                elif self.hold_until:
                    self.state = "grace"
                else:
                    self.state = "waiting" if self.wanted else "paused"

    async def step(self):
        now = time.monotonic()
        if self.temp_until and now >= self.temp_until:
            self.temp, self.temp_until = None, 0
            self.block(Problem("expired"))
        if self.hold_until and now >= self.hold_until:
            self.end_requested = True
        if self.end_requested and not await self.close():
            return
        if self.logout_requested:
            self.logout_requested = False
            await asyncio.to_thread(self.account.token, logout=True)
            self.room = self.account_title = ""
            self.platform = "unknown"
            self.failure, self.blocked = None, False
        if self.inspect_requested and self.account and not self.live_url:
            await self.inspect_room()
            return
        if self.setup_error or self.blocked:
            self.state = "error"
        elif self.login_requested:
            await self.login()
        elif not self.wanted:
            self.state = "paused"
        elif self.hold_until:
            self.state = "grace"
        elif not self.studio.online:
            self.state = "waiting"
        elif self.retry_at > now:
            self.state = "retry"
        elif self.kind == "bili" and not self.live_url:
            if not self.account.authorized():
                await self.login()
            else:
                await self.bili_start()
        elif self.kind in ("douyin", "external") and not self.live_url:
            await self.douyin_start()
        elif self.kind == "temporary" and not self.temp:
            self.state = "no_address"
        else:
            self.temp_until = 0
            address = self.address if self.kind == "rtmp" else (self.temp or self.live_url)
            if not address:
                raise Problem("address")
            await self.publish(self.studio.source, address)

    async def run(self):
        watchdog = asyncio.create_task(self.watchdog())
        try:
            while not self.retiring:
                try:
                    await self.step()
                except Interrupted:
                    if self.owned:
                        self.end_requested = True
                except Problem as err:
                    self.block(err)
                except Exception:
                    self.block(Problem("internal"))
                if not self.retiring:
                    await self.wait(0.5)
        finally:
            watchdog.cancel()
            await asyncio.gather(watchdog, return_exceptions=True)
            await self.close()
