import asyncio
import hashlib
import hmac
import io
import json
from pathlib import Path
import sys
import time
from unittest import IsolatedAsyncioTestCase, TestCase, mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "root/usr/libexec/livepanel"))
sys.path.insert(0, str(REPO))
from common import Network, Refused, Settings, network
from panel import Panel
import client
import video
from companion.douyin import LiveCompanion

ADDR = "192.168.88."
NET = Network.from_status({"l3_device": "br-lan", "up": True,
                           "ipv4-address": [{"address": ADDR + "1", "mask": 24}]})
TV, HOST = ADDR + "8", ADDR + "9"


def make():
    return Panel(Settings("lan", 32, 90, ("ignore",)), NET)


def signed(key, event):
    body = json.dumps(event, separators=(",", ":"))
    return {"body": body, "mac": hmac.new(key.encode(), body.encode(), hashlib.sha256).hexdigest()}


def event(seq=1, kind="heartbeat", **kw):
    return dict(room="115", kind=kind, seq=seq, ts=int(time.time()), **kw)


def msg(seq=2):
    return event(seq, "live_comment", id="504", text="测试评论")


class Sessions(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.p = make()
        self.addAsyncCleanup(self.p.shutdown)

    async def call(self, action, **kw):
        return await self.p.route({"channel": "admin", "action": action, "input": kw})

    async def read(self, action="feed", ip=TV, **kw):
        return await self.p.route({"channel": "display", "ip": ip, "host": NET.host,
                                  "input": dict(action=action, **kw)})

    async def pin(self):
        return (await self.call("pair", peer=TV, approved=True))["pin"]

    async def bridge(self, op, **kw):
        return await self.p.route({"channel": "bridge", "input": dict(op=op, **kw)})

    async def test_bridge_end_expiry_stop_and_lost_end_revoke_old_display(self):
        for reason in ("end", "expiry", "stop", "lost"):
            await self.bridge("comment", id="same", text="第一场", series="one")
            token = (await self.read("pair", code=await self.pin()))["token"]
            self.assertEqual((await self.read(token=token))["sources"], ["ext"])
            if reason == "end":
                await self.bridge("end", series="one")
            elif reason == "expiry":
                with mock.patch("panel.time.monotonic", return_value=time.monotonic() + 91):
                    self.p.tick()
            elif reason == "stop":
                await self.call("stop")
            await self.bridge("comment", id="same", text="第二场", series="two")
            with self.assertRaises(Refused):
                await self.read(token=token)
            await self.bridge("end", series="one")
            self.assertEqual([r["text"] for r in self.p.feed()["rows"]], ["第二场"])
            old_pin = await self.pin()
            await self.bridge("end", series="two")
            self.assertFalse(self.p.active())
            self.assertFalse(self.p.lines)
            with self.assertRaises(Refused):
                await self.read("pair", code=old_pin)

    async def test_bridge_sources_and_demo_are_isolated(self):
        await self.bridge("comment", id="1", text="来源甲", origin="account")
        await self.bridge("comment", id="1", text="来源乙")
        with self.assertRaises(Refused):
            await self.call("demo")
        token = (await self.read("pair", code=await self.pin()))["token"]
        await self.bridge("end")
        result = await self.read(token=token)
        self.assertEqual([(r["source"], r["text"]) for r in result["rows"]], [("ext", "来源甲")])
        self.assertEqual((await self.call("status"))["states"]["ext"], "live")
        await self.bridge("end", origin="account")
        with self.assertRaises(Refused):
            await self.read(token=token)
        await self.call("demo")
        with self.assertRaises(Refused):
            await self.bridge("comment", text="不进入演示")
        self.assertTrue(all(r["source"] == "demo" for r in self.p.feed()["rows"]))

    async def test_bridge_new_origin_or_series_requires_new_grant(self):
        await self.bridge("comment", text="原有来源", origin="account", series="a")
        for series in ("b", "c"):
            token = (await self.read("pair", code=await self.pin()))["token"]
            await self.bridge("comment", text=series, series=series)
            with self.assertRaises(Refused):
                await self.read(token=token)
            self.assertEqual([r["text"] for r in self.p.feed()["rows"]], ["原有来源", series])
            token = (await self.read("pair", code=await self.pin()))["token"]
            await self.bridge("heartbeat", series=series)
            self.assertEqual(len((await self.read(token=token))["rows"]), 2)

    async def dy(self):
        return (await self.call("dy_start", peer=HOST, approved=True, room="115"))["secret"]

    async def test_demo_pair_and_end(self):
        self.assertEqual(await self.read("identify"), {"ip": TV})
        with self.assertRaises(Refused):
            await self.pin()
        await self.call("demo")
        code = await self.pin()
        self.assertEqual(len(code), 8)
        for ip in (HOST, "198.51.100.2", NET.host):
            with self.assertRaises(Refused):
                await self.read("pair", ip=ip, code=code)
        with self.assertRaises(Refused):
            await self.read("stop")
        paired = await self.read("pair", code=code)
        self.assertTrue(paired["demo"])
        self.assertEqual(len(paired["rows"]), 1)
        self.assertEqual(paired["rows"][0]["sample"], 0)
        self.assertEqual(paired["rows"][0]["text"], "画面和声音都很清楚")
        with self.assertRaises(Refused):
            await self.read("pair", code=code)
        token = paired["token"]
        status = await self.call("status")
        for text in (code, token, TV, "rows"):
            self.assertNotIn(text, json.dumps(status))
        with self.assertRaises(Refused):
            await self.read(token=token, ip=HOST)
        with self.assertRaises(Refused):
            await self.dy()
        self.assertNotIn("host", await self.read(token=token))
        self.p.demo_until = time.monotonic() - 1
        with self.assertRaises(Refused):
            await self.read(token=token)
        self.assertFalse(self.p.lines)

    async def test_request_only_shares_the_actual_peer_with_admin(self):
        with self.assertRaises(Refused):
            await self.read("request")
        await self.call("demo")
        with self.assertRaises(Refused):
            await self.read("request", peer=HOST)
        with self.assertRaises(Refused):
            await self.read("request", ip="192.168.89.9")
        self.assertEqual(await self.read("identify"), {"ip": TV})
        self.assertEqual((await self.call("preview"))["requests"], [])
        for _ in range(2):
            self.assertEqual(await self.read("request"), {"ip": TV})
        preview = await self.call("preview")
        self.assertEqual(preview["requests"], [TV])
        self.assertEqual(preview["pair"], "off")
        for data in (await self.call("status"), await self.read("identify", ip=HOST), self.p.feed()):
            for private in (TV, "requests", "revision", preview["revision"]):
                self.assertNotIn(private, json.dumps(data))
        with self.assertRaises(Refused):
            await self.read("feed")
        confirm = dict(peer=TV, requested=True, revision=preview["revision"])
        with self.assertRaisesRegex(Refused, "permission"):
            await self.call("pair", **confirm)
        with self.assertRaisesRegex(Refused, "changed"):
            await self.call("pair", **dict(confirm, peer=HOST, approved=True))
        answer = await self.call("pair", **confirm, approved=True)
        self.assertNotEqual(answer["revision"], preview["revision"])
        self.assertEqual((await self.call("preview"))["requests"], [])
        with self.assertRaises(Refused):
            await self.read("request", ip=HOST)
        with self.assertRaises(Refused):
            await self.read("pair", ip=HOST, code=answer["pin"])
        view = await self.read("pair", code=answer["pin"])
        self.assertLessEqual(view["remain"], 300)
        self.assertLessEqual((await self.call("status"))["remain"], 300)
        with self.assertRaises(Refused):
            await self.call("pair", **confirm, approved=True)
        with self.assertRaisesRegex(Refused, "changed"):
            await self.call("revoke", revision=preview["revision"])
        self.assertTrue((await self.read(token=view["token"]))["demo"])
        await self.call("revoke", revision=answer["revision"])
        with self.assertRaises(Refused):
            await self.read(token=view["token"])

    async def test_request_limit_expiry_and_scope_change(self):
        await self.bridge("heartbeat", series="one")
        for suffix in range(8, 12):
            await self.read("request", ip=ADDR + str(suffix))
        with self.assertRaises(Refused):
            await self.read("request", ip=ADDR + "12")
        revision = (await self.call("preview"))["revision"]
        self.p.requests[TV] = time.monotonic() - 1
        with self.assertRaisesRegex(Refused, "changed"):
            await self.call("pair", requested=True, peer=TV, revision=revision, approved=True)
        await self.read("request")
        await self.bridge("heartbeat", origin="account", series="two")
        self.assertEqual((await self.call("preview"))["requests"], [])
        await self.read("request")
        with self.assertRaisesRegex(Refused, "changed"):
            await self.call("pair", requested=True, peer=TV, revision=revision, approved=True)
        with self.assertRaisesRegex(Refused, "changed"):
            await self.call("pair", peer=TV, revision=revision, approved=True)
        self.p.update_network(None)
        self.assertFalse(self.p.requests)
        self.assertIsNone(self.p.pin)

    async def test_fail_limit_expire_rotate_and_network(self):
        await self.call("demo")
        code = await self.pin()
        for _ in range(5):
            with self.assertRaises(Refused):
                await self.read("pair", code="invalid")
        self.assertIsNone(self.p.pin)
        with self.assertRaises(Refused):
            await self.read("pair", code=code)
        code = await self.pin()
        self.p.pair_deadline = time.monotonic() - .1
        with self.assertRaises(Refused):
            await self.read("pair", code=code)
        token = (await self.read("pair", code=await self.pin()))["token"]
        await self.pin()
        with self.assertRaises(Refused):
            await self.read(token=token)
        token = (await self.read("pair", code=await self.pin()))["token"]
        await self.call("revoke")
        with self.assertRaises(Refused):
            await self.read(token=token)
        token = (await self.read("pair", code=await self.pin()))["token"]
        await self.read("leave", token=token)
        self.assertIsNone(self.p.viewer)
        self.p.update_network(None)
        self.assertFalse(self.p.lines)
        with self.assertRaises(Refused):
            await self.pin()

    async def test_minimal_feed_retention_filter(self):
        self.p.publish("bili", "IＧNORE 123")
        self.p.publish("bili", "  ")
        self.assertFalse(self.p.lines)
        for i in range(34):
            self.p.publish("bili", "T" + str(i), str(i))
        self.p.publish("bili", "duplicate", "32")
        self.p.publish("douyin", "a\u202e b\n" + "x"*500)
        rows = self.p.feed()["rows"]
        self.assertEqual(len(rows), 30)
        self.assertEqual(rows[0]["text"], "T5")
        self.assertEqual(len(rows[-1]["text"]), 160)
        self.assertNotIn("\u202e", rows[-1]["text"])
        self.assertEqual(set(rows[-1]), {"at", "text", "source", "id"})
        with mock.patch("time.monotonic", return_value=time.monotonic() + 91):
            self.p.tick()
        self.assertFalse(self.p.lines)

    async def test_explicit_consent(self):
        for action in ("bili_login", "dy_start", "video_start"):
            with self.assertRaisesRegex(Refused, "permission"):
                await self.call(action)
        await self.call("demo")
        with self.assertRaises(Refused):
            await self.call("pair", peer=TV, approved="true")

    async def test_douyin_auth_replay_revoke(self):
        key = await self.dy()
        receive = self.p.receive
        self.assertNotIn(key, json.dumps(await self.call("preview")))
        for peer, body in [(TV, signed(key, event())), (HOST, signed("bad", event())),
                           (HOST, signed(key, msg())), (HOST, signed(key, dict(event(), room="2"))),
                           (HOST, signed(key, dict(event(), ts=0)))]:
            with self.assertRaises(Refused):
                receive(peer, body)
        receive(HOST, signed(key, event()))
        receive(HOST, signed(key, msg()))
        with self.assertRaises(Refused):
            receive(HOST, signed(key, msg()))
        receive(HOST, signed(key, msg(3)))
        with self.assertRaises(Refused):
            receive(HOST, signed(key, dict(msg(4), nickname="hidden")))
        self.assertEqual(len(self.p.lines), 1)
        self.assertEqual(self.p.feed()["sources"], ["douyin"])
        self.p.publish("bili", "B")
        receive(HOST, signed(key, event(4, "end")))
        self.assertEqual([r["text"] for r in self.p.feed()["rows"]], ["B"])
        with self.assertRaises(Refused):
            receive(HOST, signed(key, event(5)))
        self.assertNotEqual(key, await self.dy())
        self.p.dy.until = time.monotonic() - 1
        self.p.tick()
        self.assertIsNone(self.p.dy)

    async def test_official_event_minimization(self):
        link = LiveCompanion(NET.host, 443, "115", await self.dy())
        payload = {"msg_id": "11", "msg_type": 2, "msg_type_str": "live_comment",
                   "content": "演示文字", "nickname": "excluded", "avatar_url": "excluded"}
        with self.assertRaises(RuntimeError):
            link.on_interaction(payload)
        with mock.patch("http.client.HTTPSConnection") as con:
            obj = con.return_value
            obj.getresponse.return_value.status = 200
            obj.getresponse.return_value.read.return_value = b'{"ok":true}'
            def deliver(_, path, raw, __):
                self.assertEqual(path, "/cgi-bin/livepanel-feed")
                self.assertNotIn(b"excluded", raw)
                self.p.receive(HOST, json.loads(raw))
            obj.request.side_effect = deliver
            link.heartbeat()
            self.assertFalse(link.on_interaction(dict(payload, msg_type_str="live_like")))
            self.assertTrue(link.on_interaction(payload))
            self.assertEqual(self.p.feed()["rows"][0]["text"], "演示文字")
            link.end()
            self.assertFalse(self.p.lines)
            self.assertIsNone(link.key)

    async def test_new_source_requires_new_display_grant(self):
        task = asyncio.create_task(asyncio.sleep(30))
        self.p.bili = task
        self.p.bili_limit = time.monotonic()+300
        self.p.track(task)
        token = (await self.read("pair", code=await self.pin()))["token"]
        await self.dy()
        with self.assertRaises(Refused):
            await self.read(token=token)

    async def test_scope_channel_separation(self):
        for channel in ("display", "douyin", "other"):
            with self.assertRaises(Refused):
                await self.p.route(dict(channel=channel, action="demo", host=NET.host,
                                        ip=TV, input=dict(channel="admin", action="demo")))
        self.assertFalse(self.p.active())
        with self.assertRaises(Refused):
            await self.p.route(dict(channel="display", host=HOST, ip=TV, input=dict(action="identify")))


class Inputs(TestCase):
    def test_viewer_qr_is_admin_only_and_never_carries_credentials(self):
        def encode(url, channel="admin"):
            return client.dispatch({"channel":channel, "action":"display_qr", "input":{"url":url}})
        link = "https://router.lan:8443/livepanel/"
        with mock.patch.dict(sys.modules, {"consolelive_ctl": mock.Mock()}), mock.patch("client.talk") as talk:
            qr = sys.modules["consolelive_ctl"].qr
            qr.return_value = []
            self.assertEqual(encode(link), {"ok":True, "qr":[]})
            for url in [link+"?code=12345678", link+"#private", link.replace("https:", "http:"),
                        link.replace("router", "admin@router"), "https://router.lan/cgi-bin/luci", None]:
                with self.assertRaises(ValueError):
                    encode(url)
            encode(link, "display")
            talk.assert_called_once()
            qr.assert_called_once_with(link)

    def test_private_network(self):
        self.assertEqual(NET.peer(TV), TV)
        for arg in [None, 12345, NET.host, ADDR + "0", ADDR + "255", "::1", "127.0.0.1", "192.168.89.1"]:
            with self.assertRaises(Refused):
                NET.peer(arg)
        for arg in ["wan", "wan6", "loopback", "bad.name", "-interface"]:
            with self.assertRaises(Refused):
                network(arg)
        with self.assertRaises(Refused):
            Network.from_status({"l3_device":"eth0", "up":True,
                                 "ipv4-address":[{"address":"198.51.100.1","mask":24}]})

    def test_https_cgi(self):
        raw = b'{"action":"identify","channel":"admin","ip":"spoofed"}'
        env = dict(REQUEST_METHOD="POST", CONTENT_TYPE="application/json", CONTENT_LENGTH=str(len(raw)),
                   HTTPS="on", HTTP_ORIGIN="https://lan.invalid", HTTP_HOST="lan.invalid",
                   REMOTE_ADDR=TV, SERVER_ADDR=NET.host)
        def req(**kw):
            return client.request("display", dict(env, **kw), io.BytesIO(raw))
        result = req()
        self.assertEqual(result["channel"], "display")
        self.assertEqual(result["ip"], TV)
        for change in [dict(HTTPS="off"), dict(REQUEST_METHOD="GET"), dict(CONTENT_TYPE="text/plain"),
                       dict(HTTP_ORIGIN="https://external.invalid"), dict(CONTENT_LENGTH="99999"),
                       dict(HTTP_X_FORWARDED_FOR=TV), dict(QUERY_STRING="secret")]:
            with self.assertRaises((ValueError, PermissionError)):
                req(**change)
        packet = client.request("status", {}, io.BytesIO(b'{"action":"demo"}\n'))
        self.assertEqual(packet["action"], "status")

    def test_output_url(self):
        valid = {"url":"rtmps://live.example.org/app", "key":"key"}
        self.assertEqual(video.target(valid), "rtmps://live.example.org/app/key")
        for address in ("rtmp://live.example.org/app/key", "udp://224.0.0.1/app", "file:///file",
                        "rtmps://user:pass@host/path", "rtmps://host/path#fragment",
                        "rtmps://host/path?sig=invalid", "rtmps://host/path\nbad"):
            with self.assertRaises(Refused):
                video.target(dict(valid, url=address))
        self.assertEqual(video.target(dict(url="rtmp://live.example.org/live/k", plain=True)),
                         "rtmp://live.example.org/live/k")
