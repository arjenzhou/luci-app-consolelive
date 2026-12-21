"""Offline checks. No UCI reads, platform requests, network listeners or firewall changes."""
import asyncio
import json
from pathlib import Path
import runpy
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from types import ModuleType
import os
import zlib

LIBEXEC = Path(__file__).resolve().parents[1] / "root/usr/libexec"
sys.dont_write_bytecode = True
sys.path[:0] = [str(LIBEXEC)]
from consolelive_sources import MAX_MESSAGE, bili_end, packet, packets, parse_bili
from consolelive_sources import official_bili, official_account, SourceError
from consolelive_platforms import ROOM, Problem

chat = runpy.run_path(str(LIBEXEC / "consolelive-chat.py"))
scope = chat["Bridge"].__init__.__globals__


class Sources(unittest.TestCase):
    def test_bili_end_only_affects_matching_room_or_connection(self):
        event = dict(cmd="OPEN_LIVEROOM_LIVE_END", data=dict(room_id=123))
        self.assertIsNone(bili_end(event, "124", "conn"))
        self.assertEqual(bili_end(event, "123", "conn"), "ended")
        event = dict(cmd="OPEN_LIVEROOM_INTERACTION_END", data=dict(conn_id="old"))
        self.assertIsNone(bili_end(event, "123", "new"))
        self.assertEqual(bili_end(event, "123", "old"), "connection_ended")

    def test_bili_compressed_batch(self):
        payload = json.dumps({"cmd": "OPEN_LIVEROOM_DM",
                              "data": dict(room_id=123, uname="乙", msg="新", msg_id="abc")}).encode()
        group = packet(5, payload) + packet(3)
        def compressed(data):
            body = zlib.compress(data)
            return struct.pack(">IHHII", len(body) + 16, 16, 2, 5, 1) + body
        self.assertEqual(list(packets(compressed(group))), [(5, payload), (3, b"")])
        self.assertEqual(parse_bili(json.loads(payload), "123"), ("新", "abc"))
        self.assertIsNone(parse_bili(json.loads(payload), "999"))
        for raw in (group[:-1], compressed(compressed(group)), compressed(bytes(MAX_MESSAGE + 1))):
            with self.assertRaises(ValueError):
                list(packets(raw))

    def test_filter_and_size_without_sender_fields(self):
        feed = chat["Feed"]("spam，禁词")
        feed.add("ＳＰＡＭ", "f1")
        feed.add("含有禁词", "f2")
        feed.add("消息", "m1")
        feed.add("消息", "m1")
        feed.add("重 复", None)
        feed.add("重\n复", None)
        self.assertEqual((feed.filtered, feed.count), (2, 2))
        for i in range(600):
            feed.add(str(i), str(i))
        self.assertEqual(len(feed.rows), 30)
        self.assertEqual(len(feed.seen), 512)
        self.assertEqual(set(feed.rows[-1]), {"at", "text"})

    def test_explicit_account_and_consent(self):
        main = {"enabled": "1", "approved": "1", "publisher": "192.168.1.20",
                "bili_chat": "1", "bili_profile": "test"}
        with patch("consolelive_platforms.config") as read, patch("consolelive_platforms.Bilibili") as ctor:
            for missing in main:
                read.return_value = {"main": {k: v for k, v in main.items() if k != missing},
                                     "test": {".type": "target", "kind": "bili"}}
                with self.assertRaises(SourceError):
                    official_account(None, "test")
            ctor.assert_not_called()
            read.return_value = {"main": main, "test": {".type": "target", "kind": "bili"}}
            ctor.return_value.authorized.return_value = False
            with self.assertRaisesRegex(SourceError, "login"):
                official_account(None, "test")
            ctor.return_value.api.assert_not_called()

    def test_stale_publisher(self):
        with TemporaryDirectory() as path:
            work = Path(path)
            (work / "worker").write_text(str(os.getpid()))
            (work / "session").write_text("a" * 36)
            self.assertIsNone(chat["publisher"](work))
            (work / "progress").write_text("frame=1")
            self.assertEqual(chat["publisher"](work), "a" * 36)
            os.utime(work / "progress", (1, 1))
            self.assertIsNone(chat["publisher"](work))


class BridgeChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        with patch.dict(scope, option=lambda k: {"bili_profile": "test"}.get(k, "")):
            self.bridge = chat["Bridge"](self.work)
        self.bridge.reset("b" * 36)

    def live_bridge(self, account=False):
        for name, value in dict(worker=str(os.getpid()), session="b" * 36, progress="frame=1").items():
            (self.work / name).write_text(value)
        with patch.dict(scope, option=lambda _: "test"):
            bridge = chat["Bridge"](self.work, Mock(), bili_enabled=account, ext_enabled=True,
                                    mirror=Mock(), blocked="spam")
        bridge.reset("b" * 36)
        return bridge

    async def test_name_is_opt_in_and_transient_only(self):
        bridge = self.live_bridge()
        msg = dict(op="comment", text="hello", display_name="观众乙", id="a")
        bridge.ingest_external(msg)
        bridge.irc.publish.assert_called_once_with("hello")
        bridge.ps5_names = True
        self.assertTrue(bridge.ingest_external(dict(op="heartbeat"))[1]["ps5_names"])
        bridge.ingest_external(dict(msg, id="b"))
        bridge.irc.publish.assert_called_with("hello", "观众乙")
        self.assertNotIn("观众乙", str(bridge.mirror.call_args_list))
        self.assertNotIn("观众乙", str(bridge.feed.rows))
        self.assertNotIn("观众乙", (self.work / "comments").read_text())
        bridge.ingest_external(dict(msg, id="c", display_name="spam"))
        bridge.irc.publish.assert_called_with("hello")
        bridge.ingest_external(dict(msg, id="d", display_name=123))
        bridge.irc.publish.assert_called_with("hello")

    def test_pair_chat_never_changes_video(self):
        import consolelive_ctl as ctl
        import subprocess
        fields = dict(enabled="1", approved="1", ps5_redirect="1")
        offer = dict(approved=True, ref="a"*24, key="x"*64)
        calls = []
        def fake(args, **kwargs):
            calls.append(args)
            out = b""
            if "get" in args:
                out = fields.get(args[-1].split(".")[-1], "").encode()
            if "batch" in args:
                for line in kwargs["input"].decode().splitlines()[:-1]:
                    key, value = line.split("=")
                    fields[key.split(".")[-1]] = value.strip("'")
            return subprocess.CompletedProcess(args, 0, out)
        lock = self.work/"lock"
        with patch.object(ctl, "open", side_effect=lambda *a: lock.open("a"), create=True), \
                patch.object(ctl.subprocess, "run", side_effect=fake), patch.object(ctl.Path, "glob", return_value=[]):
            self.assertFalse(ctl.pair_chat(dict(offer, approved=False))["ok"])
            self.assertFalse(ctl.pair_chat(dict(offer, key="x"*40+" '"))["ok"])
            self.assertTrue(ctl.pair_chat(offer)["ok"])
            self.assertNotIn(offer["key"], str(calls))
            self.assertEqual(set(fields)-{"enabled","approved","ps5_redirect"},
                             {"ext_chat","ext_chat_ref","ext_chat_key","ps5_chat","ps5_names"})
            self.assertEqual(fields["ps5_names"], "0")
            self.assertEqual(ctl.pair_chat(dict(offer, ref="b"*24))["error"], "conflict")
            self.assertEqual(fields["ext_chat_ref"], offer["ref"])

    async def test_end_expiry_and_restart_isolate_cache_and_dedup(self):
        bridge = self.live_bridge()
        path = self.work / "comments"
        for reason in ("end", "expiry", "late_heartbeat"):
            comment = dict(op="comment", text="正文", id="same")
            self.assertTrue(bridge.ingest_external(comment)[1]["accepted"])
            self.assertFalse(bridge.ingest_external(comment)[1]["accepted"])
            self.assertTrue(path.exists())
            old = bridge.feed_id
            if reason == "end":
                bridge.ingest_external(dict(op="end"))
            elif reason == "expiry":
                bridge.expire(bridge.ext_until)
            else:
                bridge.ext_until = 1
            bridge.ingest_external(dict(op="heartbeat"))
            self.assertNotEqual(bridge.feed_id, old)
            self.assertFalse(path.exists())
            self.assertFalse(bridge.feed.rows or bridge.feed.seen or bridge.feed.count)
            self.assertEqual(bridge.mirror.call_args_list[-2].args[0]["op"], "end")

    async def test_sources_end_independently(self):
        bridge = self.live_bridge(account=True)
        bridge.notify("ready")
        bridge.feed.add("官方", "one")
        ext = dict(op="comment", id="one", text="外部")
        self.assertTrue(bridge.ingest_external(ext)[1]["accepted"])
        path = self.work / "comments"
        self.assertEqual([r["text"] for r in json.loads(path.read_text())["rows"]], ["官方", "外部"])
        bridge.expire(bridge.ext_until)
        self.assertEqual([r["text"] for r in json.loads(path.read_text())["rows"]], ["官方"])
        bridge.ingest_external(ext)
        bridge.notify("permission")
        self.assertEqual([r["text"] for r in json.loads(path.read_text())["rows"]], ["外部"])
        self.assertEqual(bridge.state, "ready")
        bridge.ingest_external(dict(op="end"))
        self.assertEqual(bridge.state, "permission")
        self.assertFalse(path.exists())

    async def test_quiet_account_renews_only_its_own_display_lease(self):
        bridge = self.live_bridge(account=True)
        bridge.notify("ready")
        for now in (1, 2, 31, 61, 91):
            bridge.keep_account(now)
        messages = [call.args[0] for call in bridge.mirror.call_args_list]
        self.assertEqual(len(messages), 4)
        self.assertEqual(len({m["series"] for m in messages}), 1)
        self.assertTrue(all(m["origin"] == "account" and m["op"] == "heartbeat" for m in messages))
        self.assertFalse(bridge.ext_until)
        bridge.notify("permission")
        bridge.keep_account(121)
        self.assertEqual(bridge.mirror.call_args.args[0]["op"], "end")
        bridge.notify("ready")
        bridge.keep_account(122)
        self.assertNotEqual(bridge.mirror.call_args.args[0]["series"], messages[0]["series"])

    async def test_offline_or_replaced_publisher_never_receives_injection(self):
        bridge = self.live_bridge()
        event = dict(op="comment", text="正文")
        self.assertTrue(bridge.ingest_external(event)[1]["accepted"])
        (self.work / "session").write_text("c" * 36)
        self.assertFalse(bridge.ingest_external(event)[1]["accepted"])
        self.assertFalse(bridge.feed.rows)
        self.assertEqual(bridge.mirror.call_args.args[0]["op"], "end")
        bridge.reset("c" * 36)
        (self.work / "progress").unlink()
        for data in (event, dict(op="heartbeat")):
            self.assertEqual(bridge.ingest_external(data)[1]["state"], "waiting")
        self.assertFalse((self.work / "comments").exists())
        bridge.irc.publish.assert_called_once_with("正文")
        self.assertEqual(bridge.mirror.call_count, 2)

    async def test_no_data_survives_disconnect(self):
        for reason in ("login", "permission", "restricted", "offline", "reconnect", "ended", "wrong_room"):
            self.bridge.notify("ready")
            self.bridge.feed.add("正文", "opaque-event-id")
            self.bridge.report()
            path = self.work / "comments"
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertIn("正文", path.read_text())
            self.assertNotIn("opaque-event-id", path.read_text())
            before = self.bridge.feed_id
            self.bridge.notify(reason)
            self.assertFalse(path.exists())
            self.assertFalse(self.bridge.feed.rows)
            self.assertNotEqual(self.bridge.feed_id, before)

    async def test_no_fallback_when_permission_missing(self):
        async def denied(*_):
            raise SourceError("permission")
            yield
        with patch.dict(scope, official_bili=denied):
            await asyncio.wait_for(self.bridge.collect(), 1)
        self.assertEqual(self.bridge.state, "permission")
        self.assertFalse((self.work / "comments").exists())

    async def test_old_session_cannot_receive_new_comments(self):
        async def events(work, profile, ready, notify):
            ready()
            yield "unrelated", "e"
        with patch.dict(scope, official_bili=events, publisher=lambda _: "another"):
            await asyncio.wait_for(self.bridge.collect(), 1)
        self.assertEqual(self.bridge.state, "waiting")
        self.assertFalse(self.bridge.feed.rows)

    async def test_ready_event_publishes_cleaned_text(self):
        published = []

        class Sink:
            def publish(self, text):
                published.append(text)
                return 1

        async def events(work, profile, ready, notify):
            ready()
            yield "正文\n换行", "opaque"
            yield "含禁词", "blocked"
            await asyncio.Event().wait()

        self.bridge.irc = Sink()
        self.bridge.feed = chat["Feed"]("禁词")
        with patch.dict(scope, official_bili=events, publisher=lambda _: "b" * 36):
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(self.bridge.collect(), 0.2)
        self.assertEqual(published, ["正文 换行"])

    async def test_official_grant_and_revocation(self):
        event = dict(cmd="OPEN_LIVEROOM_DM",
                     data=dict(room_id=1, uname="private", msg="正文", msg_id="event"))
        client = ModuleType("websockets.legacy.client")
        sent = []
        received = [packet(8, b'{"code":0}'), packet(5, json.dumps(event).encode())]

        class Stub:
            def __init__(self, where, **kwargs):
                self.where = where

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def send(self, value):
                sent.append(value)

            async def recv(self):
                return received.pop(0)

        client.Connect = Stub
        account = Mock()
        account.session.return_value = "bound"
        account.authorized.return_value = True
        account.room.return_value = dict(room_id=1, is_banned=False, is_streaming=True)
        grant = {"auth_body": "approved", "wss_link": ["wss://broadcast.example.bilibili.com/sub"]}
        account.api.return_value = {"conn_id": "test", "websocket_info": grant}
        ready = Mock()
        with patch.dict(sys.modules, {client.__name__: client}), \
                patch("consolelive_sources.official_account", return_value=account):
            stream = official_bili(self.work, "test", ready, Mock())
            self.assertEqual(await anext(stream), ("正文", "event"))
            ready.assert_called_once()
            account.api.assert_called_once_with(ROOM + "ws-start", empty_post=True)
            self.assertEqual(sent, [packet(7, b"approved")])
            account.authorized.return_value = False
            with self.assertRaisesRegex(SourceError, "login"):
                await anext(stream)
            account.authorized.return_value = True
            grant["wss_link"] = ["wss://other.example/sub"]
            with self.assertRaisesRegex(SourceError, "permission"):
                await anext(official_bili(self.work, "test", ready, Mock()))
            self.assertEqual(len(sent), 1)
            account.api.side_effect = Problem("http", 403)
            with self.assertRaisesRegex(SourceError, "permission"):
                await anext(official_bili(self.work, "test", ready, Mock()))

    async def test_external_ingest_and_loopback_broker_policy(self):
        import http.client
        import socket
        from consolelive_platforms import CallbackService

        # CallbackService accepts loopback HTTP and rejects non-loopback HTTP.
        key = "k" * 40
        cb = CallbackService({"broker": "http://127.0.0.1:18087", "broker_key": key})
        self.assertEqual(cb.endpoint, "http://127.0.0.1:18087")
        with self.assertRaises(Problem):
            CallbackService({"broker": "http://192.168.1.2:18087", "broker_key": key})

        # ExternalIngest validates Bearer token and fans out to IRC + mirror + feed.
        bridge = self.live_bridge()

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]

        srv = await chat["ExternalIngest"](key, bridge.ingest_external).start("127.0.0.1", port)
        try:
            def post(auth, payload):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                try:
                    conn.request("POST", "/v1/comments", body=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": auth})
                    r = conn.getresponse()
                    return r.status, json.loads(r.read().decode())
                finally:
                    conn.close()

            st_bad, _ = await asyncio.to_thread(post, "Bearer wrong", {"op": "heartbeat"})
            self.assertEqual(st_bad, 403)
            st_ok, body_ok = await asyncio.to_thread(
                post, "Bearer " + key, {"op": "comment", "id": "e1", "text": "欢迎来到直播间"}
            )
            self.assertEqual(st_ok, 200)
            self.assertTrue(body_ok["accepted"])
            bridge.irc.publish.assert_called_once_with("欢迎来到直播间")
            self.assertEqual(bridge.mirror.call_args.args[0]["text"], "欢迎来到直播间")
            # Blocked keyword dropped
            st_drop, body_drop = await asyncio.to_thread(
                post, "Bearer " + key, {"op": "comment", "id": "e2", "text": "this is SPAM"}
            )
            self.assertEqual(st_drop, 200)
            self.assertFalse(body_drop["accepted"])
        finally:
            await srv.close()


if __name__ == "__main__":
    unittest.main()
