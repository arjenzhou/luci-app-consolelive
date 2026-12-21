"""Offline specifications for input, target switching, platform sessions and callbacks."""
import asyncio
import hashlib
import hmac
import io
import json
from pathlib import Path
import secrets
import sys
import time
import unittest
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import parse_qs, urlsplit
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT / "root/usr/libexec"), str(ROOT)]
from consolelive_flv import MAX_PENDING, Relay
from consolelive_platforms import Bilibili, Problem, destination, signed_headers
from consolelive_publish import Output, classify
from consolelive_studio import Studio, Source
from consolelive_targets import Interrupted, Target
from companion.server import Handler, Jobs, Refused

APP = dict(kind="bili", enabled="1", bili_client="app", bili_secret="private",
           redirect="https://callback.example/bili/oauth", biz_code="game", area="9")
ROOM = {"room_id": 123, "open_id": "receiver", "is_streaming": False, "is_banned": False}


def tag(kind, payload, timestamp):
    stamp = timestamp.to_bytes(4, "big")
    return (bytes([kind]) + len(payload).to_bytes(3, "big") + stamp[1:] + stamp[:1] +
            bytes(3) + payload + (len(payload) + 11).to_bytes(4, "big"))


class Sink:
    def __init__(self, pending=0):
        self.pending, self.transport = pending, self
        self.parts = []
        self.closed = False

    def write(self, data):
        self.parts.append(data)

    def is_closing(self):
        return self.closed

    def get_write_buffer_size(self):
        return self.pending

    def abort(self):
        self.closed = True


class Format(unittest.TestCase):
    def test_fanout(self):
        with TemporaryDirectory() as folder:
            stream = Relay("127.0.0.1", "", Path(folder))
            stream.header = b"FLV"
            config = tag(9, b"\x17\x00avc", 0)
            stream.distribute(config)
            a, b = Sink(), Sink(MAX_PENDING + 1)
            stream.subscribe(a)
            stream.subscribe(b)
            stream.distribute(tag(9, b"\x27\x01p", 1999))
            self.assertEqual(a.parts, [b"FLV"])
            self.assertTrue(b.closed)
            self.assertTrue(stream.distribute(tag(9, b"\x17\x01i", 2000)))
            stream.distribute(tag(9, b"\x27\x01p", 2040))
            self.assertEqual(a.parts, [b"FLV", config, tag(9, b"\x17\x01i", 0), tag(9, b"\x27\x01p", 40)])
            stream.disconnect()
            self.assertTrue(a.closed)
            self.assertFalse(stream.outputs or stream.config)

    def test_source_starts_only_at_keyframe(self):
        with TemporaryDirectory() as folder:
            work = Path(folder)
            app = Studio("127.0.0.1", "", work)
            src = app.source = Source(app)
            src.header = b"FLV"
            src.distribute(tag(9, b"\x17\x01i", 100))
            self.assertFalse(app.online)
            src.distribute(tag(9, b"\x17\x00avc", 100))
            src.distribute(tag(9, b"\x17\x01i", 200))
            self.assertTrue(app.online)
            self.assertEqual((work / "session").read_text().strip(), src.session)
            self.assertIn("frame=1", (work / "progress").read_text())
            src.disconnect()
            self.assertFalse((work / "progress").exists() or (work / "session").exists())

    def test_preview_lifetime(self):
        with TemporaryDirectory() as folder:
            work = Path(folder)
            args = ("192.168.1.1", "192.168.1.2", work)
            self.assertNotEqual(Relay(*args).path, Relay(*args).path)
            (work / "preview-id").write_text(str(uuid.uuid4()))
            self.assertEqual(Relay(*args).path, Relay(*args).path)

    def test_url_validation(self):
        self.assertEqual(destination("rtmps://relay.example/live/", "/abc?x=1"),
                         "rtmps://relay.example/live/abc?x=1")
        for address in ["file:///tmp/abc", "rtmp://example", "rtmp://x@127.0.0.1/app",
                        "https://example/a", "rtmp://example:999999/live", "rtmp://x/\ny"]:
            with self.assertRaises(Problem):
                destination(address)
        self.assertEqual(classify(b"rtmp://example/redacted Connection refused"), "refused")
        self.assertEqual(classify(b"rtmps://example/redacted TLS handshake failure"), "tls")

    def test_signature_and_account_state(self):
        with patch("consolelive_platforms.uuid.uuid4", return_value="nonce"), patch(
                "consolelive_platforms.time.time", return_value=123456):
            headers = signed_headers("app", "private", "access", b"{}")
        digest = hashlib.md5(b"{}", usedforsecurity=False).hexdigest()
        canonical = "\n".join(["x-bili-accesskeyid:app", "x-bili-content-md5:" + digest,
            "x-bili-signature-method:HMAC-SHA256", "x-bili-signature-nonce:nonce",
            "x-bili-signature-version:2.0", "x-bili-timestamp:123456"])
        self.assertEqual(headers["Authorization"], hmac.new(b"private", canonical.encode(), hashlib.sha256).hexdigest())
        self.assertEqual(headers["Access-Token"], "access")
        with TemporaryDirectory() as folder:
            account = Bilibili(folder, "one", APP)
            phone, desktop = account.login_urls("random")
            self.assertEqual(parse_qs(urlsplit(phone).query)["gourl"], [APP["redirect"]])
            self.assertIn("state=random", desktop)
            link = APP["redirect"] + "?state=random&code=opaque"
            self.assertEqual(account.callback(link, "random"), "opaque")
            for invalid in (link.replace("example", "invalid"), link + "&code=extra", link.replace("random", "wrong")):
                with self.assertRaises(Problem):
                    account.callback(invalid, "random")
            with self.assertRaises(Problem):
                account.grant_callback(dict(third_live_uuid="other", live_token="tok", open_id="receiver"),
                                       "expected", "receiver")

    @patch("consolelive_platforms.fetch", return_value={"code": 0, "data": {}})
    def test_bili_api_json_override_for_heartbeat(self, fetch):
        with TemporaryDirectory() as folder:
            api = Bilibili(Path(folder), "bili", APP)
            api.token = Mock(return_value="access")
            api.api("/arcopen/fn/live/room/ws-heartbeat", fields={"conn_id": "c1"}, as_json=True)
            _, headers, body = fetch.call_args.args
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertEqual(json.loads(body), {"conn_id": "c1"})

    def test_output_waits_for_stderr_classification_on_exit(self):
        async def check():
            source = SimpleNamespace(online=True, subscribe=Mock(), unsubscribe=Mock(), output_bytes={})
            target = SimpleNamespace(generation=1, sending=True, title="", studio=SimpleNamespace(source=source))
            output = Output(target, source, "rtmp://example/live/key")
            stdout = asyncio.StreamReader()
            stderr = asyncio.StreamReader()
            stdout.feed_eof()

            async def delayed_err():
                await asyncio.sleep(0.05)
                stderr.feed_data(b"rtmp://example/live/key: Server error: Access denied\n")
                stderr.feed_eof()

            proc = SimpleNamespace(stdin=Sink(), stdout=stdout, stderr=stderr, returncode=1)
            with patch("consolelive_publish.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)), \
                    patch("consolelive_publish.stop_process", AsyncMock()):
                feeder = asyncio.create_task(delayed_err())
                with self.assertRaises(Problem) as err:
                    await output.run()
                await feeder
            self.assertEqual(err.exception.kind, "rejected")

        asyncio.run(check())

    def test_refresh_rotation_is_scoped(self):
        with TemporaryDirectory() as folder:
            account = Bilibili(folder, "one", APP)
            answers = [{"code": 0, "data": {"access_token": "access" + n, "refresh_token": "refresh" + n,
                                             "expires_in": seconds}} for n, seconds in [("1", 60), ("2", 3600)]]
            with patch("consolelive_platforms.fetch", side_effect=answers) as fetch:
                self.assertEqual(account.token("first"), "access1")
                sid = account.session()
                self.assertEqual(account.token(), "access2")
                self.assertEqual(account.session(), sid)
                self.assertIn("refresh_token=refresh1", fetch.call_args.args[0])
                self.assertEqual(account.token(), "access2")
                self.assertEqual(fetch.call_count, 2)
            self.assertEqual(account.path.stat().st_mode & 0o777, 0o600)
            self.assertFalse(Bilibili(folder, "one", dict(APP, bili_client="new")).authorized())
            account.token(logout=True)
            self.assertFalse(account.authorized())

    def test_expected_room_pins_authorized_account(self):
        with TemporaryDirectory() as folder:
            account = Bilibili(folder, "one", dict(APP, expected_room="123"))
            account.api = Mock(return_value=ROOM)
            self.assertEqual(account.room()["room_id"], 123)
            account.api.return_value = dict(ROOM, room_id=124)
            with self.assertRaisesRegex(Problem, "wrong_room"):
                account.room()


class Destinations(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tempdir = TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.work = Path(self.tempdir.name)
        self.studio = Studio("127.0.0.1", "", self.work)
        self.studio.source = SimpleNamespace(online=True, output_bytes={})

    def target(self, name="one", settings=None):
        t = Target(self.studio, name, APP if settings is None else settings)
        self.studio.targets[name] = t
        self.studio.revisions[name] = "current"
        return t

    async def test_session_broadcast(self):
        studio = self.studio
        src = studio.source
        src.session, src.rate = str(uuid.uuid4()), 0
        ref, key = secrets.token_hex(12), secrets.token_hex(32)
        data = dict(action="broadcast", profile=ref, revision=src.session,
                    value=json.dumps(dict(approved=True, port=18087, key=key)))
        with self.assertRaises(Problem):
            studio.command(data)
        studio.ps5 = studio.local_only = True
        for change in [dict(revision="old"), dict(profile="../"), dict(value="{}"),
                       dict(value=json.dumps(dict(approved=False, port=18087, key=key)))]:
            with self.assertRaises(Problem):
                studio.command({**data, **change})
        result = studio.command(data)
        target = studio.targets[studio.once]
        target.broker_call = AsyncMock()
        with self.assertRaises(Problem):
            studio.command(data)
        with self.assertRaises(Problem):
            studio.command(dict(data, action="end_broadcast", revision="old"))
        studio.report()
        info = (self.work / "studio").read_text()
        self.assertNotIn(key, info)
        self.assertFalse(json.loads(info)["active"])
        self.assertEqual(json.loads(info)["once"]["revision"], result["revision"])
        studio.command(dict(data, action="end_broadcast", **result))
        studio.lost_input()
        studio.new_input()
        self.assertFalse(target.wanted)
        target.retire()
        await studio.tasks[studio.once]
        target.broker_call.assert_not_called()

    async def test_full_runtime_recovers_but_does_not_open_untracked_jobs(self):
        import errno
        relay = Relay("127.0.0.1", "127.0.0.2", self.work)
        relay.header = b"FLV"
        full = OSError(errno.ENOSPC, "no space")
        with patch("consolelive_flv.atomic", side_effect=full):
            relay.track(b"video", True, True)
            self.assertTrue(relay.online and relay.http_dirty and relay.session_dirty)
        relay.sample_time -= 3
        relay.track(b"video", False, True)
        for name in ("http", "session", "progress"):
            self.assertTrue((self.work / name).is_file())
        relay.disconnect()
        target = self.target(settings=dict(kind="external", broker="http://127.0.0.1:18087",
                                           broker_key=secrets.token_hex(32), enabled="1"))
        target.broker_call = AsyncMock()
        with patch("consolelive_targets.atomic", side_effect=full), self.assertRaises(Problem):
            await target.step()
        self.assertIsNone(target.owned)
        target.broker_call.assert_not_called()

    def fake_bili(self):
        t = self.target()
        t.account.room = Mock(return_value=ROOM)
        t.account.grant = Mock(return_value="https://live.bilibili.com/approve")
        t.account.start = Mock(return_value={"live_key": "stop-only", "push_url": "rtmp://x/live/secret"})
        t.account.end = Mock()
        t.confirm = AsyncMock(return_value="ticket")
        return t

    async def test_foreign_room_untouched(self):
        t = self.fake_bili()
        t.account.room.return_value = dict(ROOM, is_streaming=True)
        with self.assertRaisesRegex(Problem, "already_live"):
            await t.bili_start()
        await t.close()
        t.account.start.assert_not_called()
        t.account.end.assert_not_called()

    async def test_recheck_after_confirmation(self):
        t = self.fake_bili()
        t.account.room.side_effect = [ROOM, dict(ROOM, open_id="other")]
        with self.assertRaisesRegex(Problem, "changed"):
            await t.bili_start()
        t.account.start.assert_not_called()
        t.account.end.assert_not_called()

    async def test_stop_response_lost(self):
        t = self.fake_bili()
        await t.bili_start()
        t.account.end.side_effect = Problem("network")
        t.account.room.return_value = dict(ROOM, is_streaming=True)
        t.pause()
        self.assertFalse(await t.close())
        self.assertTrue(t.journal.exists())
        t.account.room.return_value = ROOM
        t.command("retry")
        self.assertTrue(await t.close())
        self.assertFalse(t.journal.exists())

    async def test_failed_start_never_guesses_ownership(self):
        t = self.fake_bili()
        t.account.start.side_effect = Problem("network")
        with self.assertRaisesRegex(Problem, "unknown_start") as error:
            await t.bili_start()
        t.block(error.exception)
        self.studio.new_input()
        await t.step()
        t.account.start.assert_called_once()
        self.assertFalse(t.owned)
        t.account.end.assert_not_called()
        self.assertTrue(t.pending_start)
        self.assertNotIn("ticket", t.journal.read_text())
        recovered = Target(self.studio, "one", APP)
        self.assertTrue(recovered.view()["pending_start"])
        recovered.account.end = Mock()
        await recovered.step()
        with self.assertRaisesRegex(Problem, "unknown_start"):
            recovered.command("retry")
        recovered.command("ack")
        await recovered.step()
        self.assertFalse(t.journal.exists() or recovered.wanted)
        recovered.account.end.assert_not_called()

    async def test_definitive_start_rejection_does_not_claim_room(self):
        t = self.fake_bili()
        t.account.start.side_effect = Problem("platform", 400)
        with self.assertRaisesRegex(Problem, "platform"):
            await t.bili_start()
        self.assertFalse(t.owned or t.pending_start or t.journal.exists())
        t.account.end.assert_not_called()

    async def test_simultaneous_same_room(self):
        t = self.fake_bili()
        other = self.target("other")
        other.state, other.room = "starting", str(ROOM["room_id"])
        with self.assertRaisesRegex(Problem, "duplicate"):
            await t.bili_start()
        t.account.start.assert_not_called()

    async def test_profile_edit_does_not_restart_sibling(self):
        self.studio.source.online = False
        options = {".type": "target", "kind": "temporary"}
        settings = {"main": {"mode": "studio", "enabled": "1", "approved": "1", "publisher": "192.168.1.12"}, "one": options, "two": dict(options)}
        try:
            await self.studio.reconcile(settings)
            before = self.studio.targets.copy()
            settings["one"] = dict(options, label="changed")
            await self.studio.reconcile(settings)
            self.assertIsNot(self.studio.targets["one"], before["one"])
            self.assertIs(self.studio.targets["two"], before["two"])
            self.studio.report()
            snapshot = json.loads((self.work / "studio").read_text())
            self.assertEqual(len(snapshot["targets"]), 2)
            self.assertTrue(snapshot["events"])
        finally:
            await self.studio.reconcile({"main": {"enabled": "0"}})

    async def test_ownership_and_privacy(self):
        t = self.fake_bili()
        await t.bili_start()
        self.assertEqual(t.live_url, "rtmp://x/live/secret")
        self.assertNotIn("stop-only", json.dumps(t.view()))
        self.assertNotIn("secret", t.journal.read_text())
        self.assertNotIn("secret", json.dumps(t.view()))
        self.studio.lost_input()
        self.assertGreater(t.hold_until, time.monotonic())
        self.studio.new_input()
        self.assertFalse(t.end_requested)
        t.pause()
        await t.step()
        self.assertFalse(t.journal.exists())
        self.assertEqual(t.account.end.call_args.args[0]["live_key"], "stop-only")
        await t.close()
        self.assertEqual(t.account.end.call_count, 1)

    async def test_stop_during_start(self):
        t = self.fake_bili()
        start_result = t.account.start.return_value
        async def call(fn, *args, **kwargs):
            if fn is t.account.start:
                t.pause()
                return start_result
            return fn(*args, **kwargs)
        with patch("consolelive_targets.asyncio.to_thread", side_effect=call):
            with self.assertRaises(Interrupted):
                await t.bili_start()
        self.assertFalse(t.live_url)
        await t.close()
        t.account.end.assert_called_once()

    async def test_orphan_recovery(self):
        t = self.fake_bili()
        await t.bili_start()
        foreign = Target(self.studio, "one", dict(APP, bili_client="different"))
        self.assertEqual(foreign.setup_error.kind, "orphan")
        self.assertIsNone(foreign.owned)
        recovered = Target(self.studio, "one", APP)
        self.assertTrue(recovered.end_requested)
        recovered.account.end = Mock()
        await recovered.close()
        recovered.account.end.assert_called_once()
        self.assertFalse(t.journal.exists())

    async def test_confirmation_and_stop_before_accept(self):
        t = self.target()
        task = asyncio.create_task(t.confirm("grant", "id", 0, "https://live.bilibili.com/ok", open_id="one"))
        await asyncio.sleep(0)
        try:
            self.assertNotIn("bilibili.com", json.dumps(t.view()))
            self.assertEqual(t.command("show")["kind"], "grant")
            with self.assertRaisesRegex(Problem, "callback"):
                t.command("submit", '{"open_id":"wrong","third_live_uuid":"id","live_token":"x"}')
            valid = '{"open_id":"one","third_live_uuid":"id","live_token":"x"}'
            t.command("submit", valid)
            with self.assertRaisesRegex(Problem, "expired"):
                t.command("submit", valid)
            t.pause()
            with self.assertRaises(Interrupted):
                await task
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_switch_waits_for_progress(self):
        settings = dict(kind="rtmp", url="rtmp://target/live/key", enabled="1")
        old, candidate = self.target("old", settings), self.target("next", dict(settings, enabled="0"))
        call = dict(profile="next", action="only", revision="stale")
        with self.assertRaisesRegex(Problem, "stale"):
            self.studio.command(call)
        self.studio.command(dict(call, revision="current"))
        self.assertTrue(old.wanted and candidate.wanted)
        output = Output(candidate, self.studio.source, candidate.address)
        header = asyncio.StreamReader()
        header.feed_data(b"out_time_us=0\nframe=0\ntotal_size=340\nprogress=continue\n")
        header.feed_eof()
        await output.monitor(header, Sink())
        self.assertTrue(old.wanted)
        self.assertFalse(output.first)
        data = asyncio.StreamReader()
        data.feed_data(b"out_time_us=3000000\ntotal_size=2048\nbitrate=1000.1kbits/s\nprogress=continue\n")
        data.feed_eof()
        await output.monitor(data, Sink())
        self.assertFalse(old.wanted)
        self.assertEqual((candidate.state, output.rate, output.duration), ("sending", 1000, 3))

    async def test_staged_address_is_consumed_by_short_input(self):
        t = self.target(settings=dict(kind="temporary"))
        self.studio.source.online = False
        t.command("stage", "rtmps://target/live/private")
        self.studio.new_input()
        self.studio.lost_input()
        self.assertIsNone(t.temp)

    async def test_temporary_address_not_reused(self):
        t = self.target(settings=dict(kind="temporary"))
        self.studio.source.online = False
        t.command("stage", "rtmps://target/live/private")
        self.assertNotIn("private", json.dumps(t.view()))
        t.temp_until = time.monotonic() - 1
        await t.step()
        self.assertIsNone(t.temp)
        self.studio.source.online = True
        t.command("stage", "rtmp://target/live/other")
        self.studio.lost_input()
        self.assertIsNone(t.temp)
        self.assertFalse(t.owned)

    async def test_service_reference_is_local_and_scoped_to_open(self):
        settings = dict(kind="external", broker="http://127.0.0.1:18087",
                        broker_key="k" * 48, enabled="1")
        for ref in ("", "a" * 24):
            target = self.target(settings=dict(settings, service_ref=ref))
            report = target.view()
            self.assertNotIn(settings["broker_key"], json.dumps(report))
            self.assertEqual(report.get("service_ref", ""), ref)
            uid = str(uuid.uuid4())
            target.broker_call = AsyncMock(side_effect=[{"state": "waiting"},
                                                       {"state": "ready", "result": {"room_id": "own"}}])
            await target.confirm("external", uid, target.generation)
            first, second = target.broker_call.await_args_list
            self.assertEqual(first.args, ("open", uid))
            self.assertEqual(first.kwargs, {"kind": "external", **({"service_ref": ref} if ref else {})})
            self.assertEqual(second.args, ("poll", uid))
            self.assertFalse(second.kwargs)
        for opts in ({"service_ref": "broken"}, {"service_ref": ["x"]},
                     {"service_ref": "a" * 24, "broker": "https://callbacks.example"}):
            target = self.target(settings={**settings, **opts})
            self.assertTrue(target.setup_error)
            self.assertNotIn("service_ref", target.view())

    async def test_unconfirmed_external_close_keeps_ownership(self):
        target = self.target(settings=dict(kind="external", broker="http://127.0.0.1:18087",
                                           broker_key="k" * 48, enabled="1"))
        uid = str(uuid.uuid4())
        target.record(id=uid, room_id="own")
        for state in ("uncertain", "denied", "expired", "live"):
            target.next_close = 0
            target.broker_call = AsyncMock(return_value={"state": state})
            self.assertFalse(await target.close())
            self.assertEqual(target.failure.kind, "close_failed")
            self.assertEqual(target.owned["id"], uid)
            self.assertEqual(json.loads(target.journal.read_text())["id"], uid)
        target.next_close = 0
        target.broker_call = AsyncMock(return_value={"state": "ended"})
        self.assertTrue(await target.close())
        self.assertFalse(target.journal.exists())
        self.assertIsNone(target.owned)

    async def test_douyin_confirmation_and_close(self):
        jobs = Jobs()
        target = self.target(settings=dict(kind="douyin", broker="https://callbacks.example",
                                          broker_key="k" * 48, enabled="1"))
        claim = "c" * 48
        async def serve(op, uid, **kw):
            if op == "poll":
                jobs.app(dict(op="claim", id=uid, claim=claim))
                jobs.app(dict(op="started", id=uid, claim=claim, room_id="own",
                              push_url="rtmp://target/live/single"))
            return jobs.router(dict(op=op, id=uid, **kw))
        target.broker_call = serve
        await target.douyin_start()
        uid = target.owned["id"]
        self.assertEqual(jobs.jobs[uid]["state"], "live")
        self.assertNotIn("result", jobs.jobs[uid])
        target.pause()
        self.assertFalse(await target.close())
        self.assertTrue(target.journal.exists())
        self.assertEqual(jobs.app(dict(op="status", id=uid, claim=claim))["state"], "closing")
        jobs.app(dict(op="ended", id=uid, claim=claim, room_id="own"))
        target.command("retry")
        self.assertTrue(await target.close())
        self.assertFalse(target.journal.exists())


class Companion(unittest.TestCase):
    def setUp(self):
        self.jobs, self.uid = Jobs(), str(uuid.uuid4())
        self.claim = secrets.token_hex(24)

    def router(self, op, **kw):
        return self.jobs.router(dict(id=self.uid, op=op, **kw))

    def app(self, op, **kw):
        return self.jobs.app(dict(id=self.uid, op=op, claim=self.claim, **kw))

    def test_grant_must_match_room_and_job(self):
        self.router("open", kind="grant", open_id="one", biz_code="game")
        data = dict(third_live_uuid=self.uid, open_id="one", live_token="temp")
        with self.assertRaises(Refused):
            self.jobs.grant(dict(data, open_id="other"))
        self.jobs.grant(data)
        self.jobs.grant(data)  # idempotent webhook retry
        with self.assertRaises(Refused):
            self.jobs.grant(dict(data, live_token="replacement"))
        self.assertEqual(self.router("poll")["result"]["live_token"], "temp")
        self.router("discard")
        self.assertEqual(self.router("poll")["state"], "expired")

    def test_signed_grant_uses_original_bytes(self):
        self.router("open", kind="grant", open_id="one", biz_code="game")
        body = json.dumps(dict(content=dict(third_live_uuid=self.uid, live_token="token",
                                          open_id="one"))).encode()
        handler = object.__new__(Handler)
        handler.path = "/bili/live"
        handler.server = SimpleNamespace(auth={"/bili/live": "secret"}, jobs=self.jobs)
        signature = hashlib.sha1(b"secret" + body).hexdigest()
        handler.headers = Mock()
        handler.headers.get_content_type.return_value = "application/json"
        handler.headers.get.side_effect = {"x-bilibili-signature": signature,
                                           "Content-Length": str(len(body))}.get
        handler.rfile = io.BytesIO(body.replace(b"token", b"other"))
        with self.assertRaises(Refused):
            handler.post()
        handler.rfile = io.BytesIO(body)
        self.assertTrue(handler.post()["ok"])
        self.assertEqual(self.router("poll")["state"], "ready")

    def test_device_unknown_start_is_not_an_end_acknowledgement(self):
        self.router("open", kind="douyin")
        self.app("claim")
        self.app("uncertain")
        self.assertEqual(self.router("poll")["state"], "uncertain")
        self.assertEqual(self.router("close")["state"], "uncertain")

    def test_oauth_is_one_use(self):
        self.uid = secrets.token_hex(24)
        self.router("open", kind="oauth")
        self.jobs.oauth("state=" + self.uid + "&code=from-platform")
        self.assertEqual(self.router("poll")["result"]["code"], "from-platform")
        with self.assertRaises(Refused):
            self.jobs.oauth("state=" + self.uid + "&code=second")

    def test_douyin_late_approval_and_claim_scope(self):
        self.router("open", kind="douyin", title="game")
        self.app("claim")
        with self.assertRaises(Refused):
            self.jobs.app(dict(op="claim", claim="a" * 40, id=self.uid))
        self.router("close")
        self.assertEqual(self.app("started", room_id="one", push_url="rtmp://example/live/key")["state"], "closing")
        self.assertNotIn("result", self.router("poll"))
        self.app("ended", room_id="one")
        self.assertEqual(self.router("close")["state"], "ended")

    def test_expired_lease_instructs_device_to_close(self):
        self.router("open", kind="douyin")
        self.app("claim")
        self.app("started", room_id="one", push_url="rtmp://example/live/key")
        with self.assertRaises(Refused):
            self.router("keep", room_id="other")
        self.router("keep", room_id="one")
        self.jobs.jobs[self.uid]["expires"] = time.monotonic() - 1
        self.assertEqual(self.app("status")["state"], "closing")
        with self.assertRaises(Refused):
            self.app("ended", room_id="other")


if __name__ == "__main__":
    unittest.main()
