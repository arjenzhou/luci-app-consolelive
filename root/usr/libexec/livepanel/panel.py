"""In-memory, per-source session and a separate short-lived read-only display grant."""
import asyncio
from collections import deque
import hashlib
import re
import secrets
import time
import unicodedata

import bilibili
from common import check, Refused, display_fingerprint
import douyin
from primary import ConsoleOutput, Follow
import video

SAMPLES = ("画面和声音都很清楚", "刚才那个转身太漂亮了！", "再来一局吧", "这段可以慢一点吗？",
           "想看下一关", "耳机里的环境音很有感觉", "今天用的是什么路线？", "手柄的震动反馈怎么样？")
MAX_LIVE = 4 * 3600
PAIR_WINDOW = 120


def clean(value):
    value = unicodedata.normalize("NFC", value[:1024])
    return " ".join("".join(c for c in value if c.isprintable() or c.isspace()).split())[:160]


class Panel:
    def __init__(self, settings, net):
        self.settings, self.net = settings, net
        self.lines = deque(maxlen=30)
        self.seen = {name: deque(maxlen=256) for name in ("bili", "douyin", "ext", "account")}
        self.bridges = {}
        self.cursor = 0
        self.states = dict(bili="off", douyin="off", video="off")
        self.demo_until = self.sample_due = self.sample_count = 0
        self.pending = self.bili = self.dy = self.video = None
        self.bili_limit = self.dy_limit = 0
        self.project = None
        self.follow = None
        self.link_ended = False
        self.console = None
        self.console_interrupted = False
        self.workers = set()
        self.lock = asyncio.Lock()
        self.revoke()

    def track(self, task):
        self.workers.add(task)
        task.add_done_callback(self.workers.discard)

    def revoke(self):
        self.pin, self.viewer, self.viewer_ip = None, None, None
        self.pair_deadline = self.tries = 0
        self.requests = {}
        # Reject stale approvals from an older source, network or admin tab.
        self.revision = secrets.token_hex(12)

    def grant(self, peer):
        self.revoke()
        self.viewer_ip = peer
        self.pin = "%08d" % secrets.randbelow(100000000)
        self.pair_deadline = time.monotonic() + PAIR_WINDOW
        return {"pin": self.pin}

    def pair(self, peer, code):
        check(self.pin and peer == self.viewer_ip, "denied")
        if (not isinstance(code, str) or not re.fullmatch("[0-9]{8}", code)
                or not secrets.compare_digest(code, self.pin)):
            self.tries += 1
            if self.tries >= 5:
                self.revoke()
            raise Refused("denied")
        self.pin = None
        token = secrets.token_urlsafe(32)
        self.viewer = hashlib.sha256(token.encode()).digest()
        self.pair_deadline = time.monotonic() + 7200
        return {"token": token, **self.feed()}

    def display(self, peer, data):
        action = data.get("action")
        if action == "identify":
            return {"ip": peer}
        if action == "request":
            # Only an explicit request shares this connection's address with
            # the admin. Never trust a client-provided address or grant access.
            check(set(data) == {"action"} and self.active() and not self.viewer_ip, "denied")
            check(peer in self.requests or len(self.requests) < 4, "denied")
            self.requests[peer] = time.monotonic() + PAIR_WINDOW
            return {"ip": peer}
        if action == "pair":
            return self.pair(peer, data.get("code"))
        token = data.get("token")
        check(self.viewer and peer == self.viewer_ip and isinstance(token, str)
              and secrets.compare_digest(hashlib.sha256(token.encode()).digest(), self.viewer), "denied")
        if action == "leave":
            self.revoke()
            return {}
        check(action == "feed", "denied")
        return self.feed()

    def publish(self, source, text, mid="", *, sample=None):
        text = clean(text)
        folded = unicodedata.normalize("NFKC", text).casefold()
        if not text or any(w in folded for w in self.settings.words):
            return
        if mid:
            hashed = hashlib.sha256(mid.encode()).digest()
            if hashed in self.seen[source]:
                return
            self.seen[source].append(hashed)
        self.cursor += 1
        row = {"id": self.cursor, "at": int(time.time()), "source": source, "text": text}
        if source == "demo" and sample is not None:
            # Keep the original text for older clients. Only built-in samples have a locale key.
            row["sample"] = sample
        self.lines.append((time.monotonic(), row))
        # "account" and "ext" are already sent by the primary chat service.
        # Never forward them, previous rows, or the built-in demo.
        if self.console and source in ("bili", "douyin"):
            if self.console.sources != self.direct_sources() or not self.console.send(source, text):
                self.stop_console(interrupted=True)

    def direct_sources(self):
        return tuple(name for name in ("bili", "douyin") if self.states[name] == "live")

    def stop_console(self, interrupted=False):
        if self.console:
            self.console.close()
        self.console = None
        self.console_interrupted = interrupted

    def clear(self, source=None):
        self.lines = deque((item for item in self.lines if source and item[1]["source"] != source),
                           maxlen=30)
        if source in self.seen:
            self.seen[source].clear()

    def active(self):
        return bool(self.demo_until or self.bili or self.dy or self.bridges)

    def end_linked(self):
        # Never operate on the host service or launch another session.
        self.stop()
        self.link_ended = True

    def unlink_when_idle(self):
        if not self.active() and not self.pending:
            self.follow = None

    def stop_demo(self):
        if self.demo_until:
            self.demo_until = 0
            self.clear("demo")
            self.revoke()
            self.unlink_when_idle()

    def stop_bili(self, status="off"):
        if self.console and "bili" in self.console.sources:
            self.stop_console()
        self.pending = None
        if self.bili and self.bili != asyncio.current_task():
            self.bili.cancel()
        self.bili = None
        self.states["bili"] = status
        self.clear("bili")
        if not self.active():
            self.revoke()
        self.unlink_when_idle()

    def stop_dy(self, status="off"):
        if self.console and "douyin" in self.console.sources:
            self.stop_console()
        self.dy = None
        self.states["douyin"] = status
        self.clear("douyin")
        if not self.active():
            self.revoke()
        self.unlink_when_idle()

    def stop_bridge(self, origin):
        self.bridges.pop(origin, None)
        self.clear(origin)
        if not self.active():
            self.revoke()
        self.unlink_when_idle()

    def bridge(self, data):
        origin = data.get("origin", "ext")
        series = data.get("series", "")
        check(origin in ("ext", "account") and isinstance(series, str) and len(series) <= 64)
        op = data.get("op")
        previous = self.bridges.get(origin)
        if op == "end":
            if previous and previous[0] == series:
                self.stop_bridge(origin)
            return {}
        check(op in ("comment", "heartbeat") and not self.demo_until)
        if op == "comment":
            text = data.get("text")
            check(isinstance(text, str) and 0 < len(text) <= 300)
        # A missed end notification must not let a viewer follow a new session.
        if not previous or previous[0] != series:
            if previous:
                self.stop_bridge(origin)
            self.revoke()
        self.bridges[origin] = (series, time.monotonic() + 90)
        if op == "comment":
            mid = data.get("id")
            self.publish(origin, text, str(mid)[:128] if mid else "")
        return {}

    def stop_video(self, status="off"):
        current, self.video = self.video, None
        if current:
            current.stop()
        self.states["video"] = status

    def stop(self):
        self.follow = None
        self.link_ended = False
        self.stop_console()
        self.stop_demo()
        self.stop_bili()
        self.stop_dy()
        for origin in list(self.bridges):
            self.stop_bridge(origin)
        self.stop_video()
        self.clear()
        self.revoke()

    async def shutdown(self):
        self.stop()
        await asyncio.gather(*self.workers, return_exceptions=True)

    def update_network(self, net):
        if net != self.net:
            self.stop()
            self.net = net

    def tick(self):
        now = time.monotonic()
        if self.console and (now >= self.console.valid_until or self.direct_sources() != self.console.sources):
            self.stop_console(interrupted=True)
        if self.follow and now >= self.follow.valid_until:
            self.end_linked()
        if self.viewer_ip and now >= self.pair_deadline:
            self.revoke()
        for peer, until in list(self.requests.items()):
            if now >= until:
                del self.requests[peer]
        if self.demo_until:
            if now >= self.demo_until:
                self.stop_demo()
            elif now >= self.sample_due:
                sample = self.sample_count % len(SAMPLES)
                self.publish("demo", SAMPLES[sample], sample=sample)
                self.sample_count += 1
                self.sample_due = now + 3.5
        if (self.pending and now >= self.pending.pending) or (self.bili and now >= self.bili_limit):
            self.stop_bili("expired")
        if self.dy and now >= min(self.dy.until, self.dy_limit):
            self.stop_dy("timeout")
        for origin, (_, until) in list(self.bridges.items()):
            if now >= until:
                self.stop_bridge(origin)
        while self.lines and now - self.lines[0][0] >= self.settings.retention:
            self.lines.popleft()

    def remaining(self):
        deadline = min(self.pair_deadline, self.demo_until) if self.demo_until else self.pair_deadline
        return max(0, int(deadline - time.monotonic()))

    def feed(self):
        sources = [s for s in ("bili", "douyin") if self.states[s] == "live"]
        if self.bridges:
            sources.append("ext")
        return {"rows": [dict(row, source="ext") if row["source"] == "account" else row
                         for _, row in self.lines],
                "size": self.settings.size, "demo": bool(self.demo_until),
                "sources": sources,
                "remain": self.remaining() if self.viewer else 0}

    def status(self):
        return {"states": dict(self.states, ext="live" if self.bridges else "off"), "host": self.net.host if self.net else "",
                "subnet": str(self.net.subnet) if self.net else "", "count": len(self.lines),
                "demo": bool(self.demo_until), "pair": "paired" if self.viewer else "pending" if self.pin else "off",
                "remain": self.remaining(),
                "demo_seconds": max(0, int(self.demo_until - time.monotonic())),
                "linked": bool(self.follow), "link_ended": self.link_ended,
                "bytes_out": self.video.bytes_out if self.video else 0,
                "seconds": int(time.monotonic() - self.video.started) if self.video and self.video.started else 0}

    async def connect_bili(self, grant, code):
        current = asyncio.current_task()

        def state(value):
            if self.bili is current:
                self.states["bili"] = value

        def publish(text, mid):
            if self.bili is current:
                self.publish("bili", text, mid)

        result = "ended"
        try:
            await bilibili.listen(grant, code, state, publish)
        except Refused as error:
            result = str(error)
        except ImportError:
            result = "missing"
        except asyncio.CancelledError:
            result = "off"
        except Exception:
            result = "upstream"
        finally:
            if self.bili is current:
                self.stop_bili(result)

            if isinstance(grant, bilibili.Project):
                try:
                    await asyncio.to_thread(grant.end)
                except Exception:
                    if not self.bili and not self.pending:
                        self.states["bili"] = "close_failed"
                finally:
                    if self.project is current:
                        self.project = None

    def start_bili(self, grant, code=None):
        self.states["bili"] = "connecting"
        self.link_ended = False
        self.revoke()
        self.bili_limit = time.monotonic() + MAX_LIVE
        self.bili = asyncio.create_task(self.connect_bili(grant, code))
        if isinstance(grant, bilibili.Project):
            self.project = self.bili
        self.track(self.bili)

    def receive(self, peer, data):
        check(self.dy, "denied")
        event = self.dy.accept(peer, data)
        if event["kind"] == "end":
            self.stop_dy("ended")
        elif event["kind"] == "heartbeat":
            self.states["douyin"] = "live"
        else:
            self.publish("douyin", event["text"], event["id"])
        return {}

    async def start_video(self, data):
        check(not self.video and not self.follow, "busy")
        peer = self.net.peer(data.get("peer"))
        url = video.target(data)
        check(not any(isinstance(job, asyncio.Task) and job.cancelling() for job in self.workers), "busy")

        def changed(value):
            if self.video is relay:
                self.states["video"] = value
                if not relay.active:
                    self.video = None

        relay = self.video = video.Relay(self.net, peer, url, changed)
        try:
            await relay.start()
            self.track(relay.task)
        except OSError:
            self.stop_video("port")
            raise Refused("port") from None
        return {}

    async def admin(self, action, data):
        if action == "status":
            return self.status()
        if action == "tv_identity":
            return {"fingerprint": display_fingerprint()}
        if action == "preview":
            return {**self.feed(), **self.status(),
                    "ps5_forwarding": bool(self.console), "ps5_interrupted": self.console_interrupted,
                    "requests": list(self.requests), "revision": self.revision,
                    "viewer": self.viewer_ip or ""}
        if action == "ps5_stop":
            self.stop_console()
            return {}
        if action == "ps5_start":
            check(data.get("approved") is True, "permission")
            check(self.net and not self.demo_until and not self.console, "busy")
            sources = self.direct_sources()
            check(sources and data.get("revision") == self.revision
                  and data.get("sources") == list(sources), "ps5_changed")
            binding = await ConsoleOutput.start(data.get("session"), sources)
            self.tick()
            if data["revision"] != self.revision or sources != self.direct_sources():
                binding.close()
                raise Refused("ps5_changed")
            self.console = binding
            self.console_interrupted = False
            binding.watcher = asyncio.create_task(binding.watch(self))
            self.track(binding.watcher)
            return {}
        if action in ("stop", "revoke", "clear", "bili_stop", "dy_stop", "video_stop", "demo_stop"):
            if action == "revoke" and "revision" in data:
                check(data["revision"] == self.revision, "changed")
            {"stop": self.stop, "revoke": self.revoke, "clear": self.clear, "bili_stop": self.stop_bili,
             "dy_stop": self.stop_dy, "video_stop": self.stop_video, "demo_stop": self.stop_demo}[action]()
            return {}
        if action == "unlink":
            self.follow = None
            self.link_ended = False
            return {}
        if action == "follow":
            check(not self.video and not self.follow, "busy")
            check(self.active() or self.pending, "no_source")
            binding = await Follow.start(data.get("session"))
            self.tick()
            check(self.active() or self.pending, "no_source")
            self.follow = binding
            self.link_ended = False
            self.track(asyncio.create_task(binding.watch(self)))
            return {}
        if action == "demo":
            check(not (self.bili or self.pending or self.dy or self.video or self.bridges), "busy")
            self.stop_demo()
            self.states.update(bili="off", douyin="off", video="off")
            self.link_ended = False
            self.demo_until = time.monotonic() + 300
            self.sample_due = 0
            self.sample_count = 0
            self.tick()
            return {}
        check(self.net, "network")
        if action == "pair":
            check(self.active(), "no_source")
            check(data.get("approved") is True, "permission")
            peer = self.net.peer(data.get("peer"))
            if "revision" in data or data.get("requested"):
                check(data.get("revision") == self.revision and not self.viewer_ip, "changed")
            if data.get("requested"):
                check(peer in self.requests, "changed")
            grant = self.grant(peer)
            return {**grant, "revision": self.revision}
        if action == "bili_finish":
            check(self.pending, "expired")
            code = self.pending.callback(data.get("callback"))
            grant, self.pending = self.pending, None
            self.start_bili(grant, code)
            return {}
        check(data.get("approved") is True, "permission")
        check(not self.demo_until, "demo_busy")
        if action in ("bili_login", "bili_project"):
            check(not (self.bili or self.pending or (self.project and not self.project.done())), "busy")
            if action == "bili_project":
                self.start_bili(bilibili.Project(data))
                return {}
            self.pending = bilibili.Grant(data)
            self.link_ended = False
            self.states["bili"] = "pending"
            return {"login": self.pending.login()}
        if action == "dy_start":
            check(not self.dy, "busy")
            self.dy = douyin.Link(self.net.peer(data.get("peer")), data.get("room"))
            self.link_ended = False
            self.revoke()
            self.dy_limit = time.monotonic() + MAX_LIVE
            self.states["douyin"] = "waiting"
            return {"secret": self.dy.secret}
        if action == "video_start":
            return await self.start_video(data)
        raise Refused("invalid")

    async def route(self, packet):
        async with self.lock:
            self.tick()
            data = packet["input"]
            check(isinstance(data, dict))
            if packet["channel"] == "admin":
                return await self.admin(packet.get("action"), data)
            if packet["channel"] == "bridge":
                return self.bridge(data)
            check(self.net and packet.get("host") == self.net.host, "denied")
            peer = self.net.peer(packet.get("ip"))
            if packet["channel"] == "display":
                return self.display(peer, data)
            if packet["channel"] == "douyin":
                return self.receive(peer, data)
            raise Refused("denied")
