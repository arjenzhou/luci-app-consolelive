import asyncio
import hashlib
import hmac
import json
import struct
import time
import zlib
from unittest import IsolatedAsyncioTestCase, TestCase, mock
from urllib.parse import parse_qs, urlsplit

from test_sessions import make
from common import Refused
import bilibili as b

FIELDS = dict(client="fixture-app", secret="fixture-secret", redirect="https://example.org/finish",
              room="115", approved=True)
ROOM = dict(is_streaming=True, is_banned=False, room_id=115)
WS = dict(conn_id="test-conn", websocket_info=dict(wss_link=["wss://test.bilibili.com/sub"], auth_body="fixture"))


def grant():
    g = b.Grant(FIELDS)
    g.token = "token"
    g.expires = time.time() + 2000
    return g


def body(item):
    return json.dumps(item).encode()


def msg(room=115, kind="OPEN_LIVEROOM_DM", **values):
    return dict(cmd=kind, data=dict(room_id=room, msg_id="4", msg="继续加油！", **values))


class BiliAPI(TestCase):
    def test_redirect_and_state_bound_to_one_grant(self):
        g = grant()
        link = urlsplit(g.login())
        self.assertEqual(link.hostname, "account.bilibili.com")
        self.assertNotIn(FIELDS["secret"], link.query)
        state = parse_qs(link.query)["state"][0]
        good = FIELDS["redirect"] + "?code=example&state=" + state
        for invalid in (good + "&state=x", good + "&code=x", good + "&error=1",
                        good.replace("https:", "http:"), good.replace("org/", "org.evil/"), good + "#x",
                        good.replace("finish", "other"), good[:-3], good.replace("org", "org@other.org")):
            with self.assertRaises(Refused):
                g.callback(invalid)
        self.assertEqual(g.callback(good), "example")
        with self.assertRaises(Refused):
            g.callback(good)
        g = grant()
        g.pending = time.monotonic() - 1
        with self.assertRaises(Refused):
            g.callback(g.redirect + "?code=example&state=" + g.state)

    def test_api_signatures_and_expiry(self):
        g = grant()
        with mock.patch("bilibili.https", return_value={}) as call:
            g.api("ws-heartbeat", {"conn_id":"one two"})
            host, path, data, headers = call.call_args.args
            self.assertEqual(path, b.ROOM+"ws-heartbeat")
            self.assertEqual(host, "member.bilibili.com")
            self.assertEqual(data, b"conn_id=one+two")
            self.assertEqual(headers["Access-Token"], g.token)
            self.assertEqual(headers["x-bili-content-md5"], hashlib.md5(data,usedforsecurity=False).hexdigest())
            canonical = "\n".join(k+":"+v for k, v in sorted(headers.items()) if k.startswith("x-bili-"))
            self.assertEqual(headers["Authorization"], hmac.new(
                g.secret.encode(), canonical.encode(), hashlib.sha256).hexdigest())
            g.form = False
            g.api("ws-heartbeat", {"conn_id":"check"})
            self.assertEqual(json.loads(call.call_args.args[2]), {"conn_id":"check"})
            g.expires = time.time() - 1
            with self.assertRaisesRegex(Refused, "expired"):
                g.api("info")
        with mock.patch("bilibili.https", return_value={"access_token":"valid","expires_in":360}):
            g.exchange("test")
            self.assertGreater(g.expires, time.time())
        with mock.patch("bilibili.https", return_value={"access_token":"invalid","expires_in":0}):
            with self.assertRaisesRegex(Refused,"permission"):
                g.exchange("test")

    def test_room_and_host_checks(self):
        g = grant()
        for info in [dict(ROOM, room_id=77),dict(ROOM, is_banned=True),dict(ROOM,is_streaming=False)]:
            with mock.patch("bilibili.https", return_value=info) as call, self.assertRaises(Refused):
                g.begin()
            self.assertEqual(call.call_count, 1)
        for loc in ("ws://test.bilibili.com/sub","wss://notbilibili.com/sub",
                    "wss://test.bilibili.com:9443/sub","wss://u@test.bilibili.com/sub"):
            ticket = dict(WS, websocket_info=dict(auth_body="x", wss_link=[loc]))
            with mock.patch("bilibili.https", side_effect=[ROOM,ticket]), self.assertRaises(Refused):
                g.begin()

    def test_packets(self):
        first = b.packet(8, b'{"code":0}')
        second = b.packet(5, body(msg()))
        def compressed(raw):
            z = zlib.compress(raw)
            return b.HEADER.pack(len(z)+16,16,2,5,1)+z
        self.assertEqual([x[0] for x in b.packets(compressed(first+second))],[8,5])
        for invalid in (first[:8],first[:-1],compressed(compressed(second)),compressed(b"!"*(b.MAX+1)),
                        struct.pack(">IHHII",0,16,0,5,0), b"text"):
            with self.assertRaises(Refused):
                list(b.packets(invalid))
        self.assertEqual(b.comment(msg(nickname="skipped"),"115","c"),("继续加油！","4"))
        self.assertIsNone(b.comment(msg(room=7),"115","c"))
        self.assertIsNone(b.comment(msg(kind="OPEN_LIVEROOM_GIFT"),"115","c"))
        with self.assertRaises(Refused):
            b.comment(msg(kind="OPEN_LIVEROOM_INTERACTION_END", conn_id="c"),"115","c")

    def test_no_http_follow(self):
        with mock.patch("http.client.HTTPSConnection") as con:
            resp = con.return_value.getresponse.return_value
            resp.status = 302
            with self.assertRaises(Refused):
                b.https("test.invalid","/test",None,{})
            self.assertEqual(con.call_count,1)
            con.return_value.close.assert_called_once()

    def test_no_ws_follow(self):
        try:
            import websockets.legacy.client
        except ImportError:
            self.skipTest("optional websockets dependency missing")
        async def check():
            with self.assertRaises(Refused):
                b.direct("wss://test.invalid/ws").handle_redirect("wss://evil.invalid/ws")
        asyncio.run(check())


class Socket:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.sent = []
    async def __aenter__(self):
        return self
    async def __aexit__(self,*args):
        pass
    async def send(self, payload):
        self.sent.extend(b.packets(payload))
    async def recv(self):
        return await self.queue.get()
    def emit(self, op, value):
        self.queue.put_nowait(b.packet(op, body(value)))


class BiliFlow(IsolatedAsyncioTestCase):
    async def test_signed_connection_and_live_end(self):
        panel = make()
        self.addAsyncCleanup(panel.shutdown)
        out = await panel.admin("bili_login", FIELDS)
        self.assertEqual(panel.states["bili"],"pending")
        state = parse_qs(urlsplit(out["login"]).query)["state"][0]
        callback = FIELDS["redirect"]+"?code=example&state="+state
        ws = Socket()
        with mock.patch("bilibili.https", side_effect=[dict(access_token="test",expires_in=450),ROOM,WS]), \
             mock.patch("bilibili.direct", return_value=ws):
            await panel.admin("bili_finish", dict(callback=callback))
            ws.emit(5,msg())
            ws.emit(8,dict(code=0))
            ws.emit(5,msg(room=991))
            ws.emit(5,msg(nickname="excluded"))
            ws.emit(5,msg())
            async with asyncio.timeout(3):
                while not panel.lines:
                    await asyncio.sleep(.005)
            self.assertEqual(ws.sent,[(7,b"fixture")])
            self.assertEqual(len(panel.lines),1)
            result = await panel.admin("preview",{})
            self.assertEqual(result["sources"],["bili"])
            self.assertEqual(result["rows"][0]["text"],"继续加油！")
            for field in ["excluded",FIELDS["secret"],state,callback,"token"]:
                self.assertNotIn(field, json.dumps(result))
            task = panel.bili
            ws.emit(5,msg(kind="OPEN_LIVEROOM_LIVE_END"))
            await asyncio.wait_for(task,1)
            self.assertFalse(panel.lines)
            self.assertEqual(panel.states["bili"],"ended")

    async def test_auth_refusal(self):
        g = grant()
        ws = Socket()
        ws.emit(8,dict(code=403))
        with mock.patch.object(g,"exchange"), mock.patch.object(g,"begin",return_value=("c",b"t","wss://test.invalid/")), \
             mock.patch("bilibili.direct",return_value=ws), self.assertRaisesRegex(Refused,"permission"):
            await b.listen(g,"fake",self.fail,self.fail)
