"""Offline account flows. All platform responses and SDK decisions are simulated."""
import asyncio
import http.client
import json
from pathlib import Path
import stat
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT / "root/usr/libexec"), str(ROOT)]

from companion.server import Handler, Jobs, Refused, Server
import consolelive_accounts as auth
from consolelive_ctl import call, exchange
from consolelive_platforms import Bilibili, DouyinWeb, Problem, atomic, compact, OAUTH, MEMBER, ROOM
from consolelive_sources import official_account, SourceError
from consolelive_studio import Studio
from consolelive_targets import Target


BILI = {".type": "target", "kind": "bili", "enabled": "0", "bili_client": "example",
        "bili_secret": "app_secret", "redirect": "https://account.example/bili/oauth"}
MOBILE = {".type": "target", "kind": "douyin", "label": "手机端", "broker": "https://account.example",
          "broker_key": "router-key-" * 4}
WEB = {"dy_client": "website", "dy_secret": "web_secret", "dy_redirect": "https://account.example/douyin/oauth"}
LIVE = {"open_id": "user-1", "room_id": 331, "title": "房间", "is_streaming": False, "is_banned": False}
ACCESS = {"access_token": "access-secret", "refresh_token": "refresh-secret", "expires_in": 7200}
WEB_TOKEN = {**ACCESS, "open_id": "subject-1", "scope": "user_info", "expires_in": "7200", "error_code": "0"}


def assert_problem(case, kind, function, *args):
    with case.assertRaises(Problem) as result:
        function(*args)
    case.assertEqual(result.exception.kind, kind)


async def until(test):
    async def check():
        while not test():
            await asyncio.sleep(.005)
    await asyncio.wait_for(check(), timeout=2)


class Grants(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.web = DouyinWeb(self.work, WEB)
        self.bili = Bilibili(self.work, "bili", BILI)

    def test_web_login_uses_identity_scope_and_protects_state(self):
        link, desktop = self.web.login_urls("one-time")
        self.assertEqual(link, desktop)
        self.assertEqual(urlsplit(link).hostname, "open.douyin.com")
        self.assertEqual(parse_qs(urlsplit(link).query), dict(
            client_key=["website"], redirect_uri=[WEB["dy_redirect"]], response_type=["code"],
            scope=["user_info"], state=["one-time"]))
        self.assertNotIn(WEB["dy_secret"], link)
        for api in self.web, self.bili:
            base = api.redirect + "?state=one-time&code=opaque"
            self.assertEqual(api.callback(base, "one-time"), "opaque")
            for url in (base + "&state=one-time", base + "&code=again", base + "#fragment",
                        base.replace("one-time", "another"), base.replace("account.", "evil."),
                        base.replace("https:", "http:"), base.replace("/oauth", "/other"),
                        base.replace("one-time", "%E4%B8%AD")):
                assert_problem(self, "callback", api.callback, url, "one-time")
            assert_problem(self, "denied", api.callback, api.redirect + "?state=one-time&error=denied", "one-time")

    @patch("consolelive_platforms.fetch")
    def test_douyin_code_and_refresh_use_form_body(self, fetch):
        fetch.side_effect = [{"data": WEB_TOKEN}, {"data": dict(error_code=0, open_id="subject-1", nickname="昵称\n")},
                             {"data": dict(WEB_TOKEN, access_token="second")}]
        self.web.sign_in("one-off")
        self.assertTrue(self.web.authorized())
        session = self.web.session()
        saved = self.web._stored()
        self.assertEqual(saved["nickname"], "昵称")
        self.assertEqual(stat.S_IMODE(self.web.path.stat().st_mode), 0o600)
        self.assertFalse(DouyinWeb(self.work, dict(WEB, dy_client="another")).authorized())
        atomic(self.web.path, compact(dict(saved, expires=1)))
        self.assertEqual(self.web.token(), "second")
        self.assertEqual(self.web.session(), session)
        self.assertEqual(self.web._stored()["nickname"], "昵称")
        for call, (path, fields) in zip(fetch.call_args_list, [
            ("access_token", dict(client_key="website", client_secret="web_secret",
                                  grant_type="authorization_code", code="one-off")),
            ("userinfo", dict(access_token="access-secret", open_id="subject-1")),
            ("refresh_token", dict(client_key="website", grant_type="refresh_token", refresh_token="refresh-secret"))
        ], strict=True):
            url, headers, body = call.args
            self.assertEqual(url, "https://open.douyin.com/oauth/" + path + "/")
            self.assertEqual(headers["Content-Type"], "application/x-www-form-urlencoded")
            self.assertEqual(parse_qs(body.decode()), {k: [v] for k, v in fields.items()})

    @patch("consolelive_platforms.fetch")
    def test_douyin_checks_scope_expiry_and_subject(self, fetch):
        for fields, kind in [({"scope": "other"}, "permission"), ({"error_code": 2190008}, "oauth"),
                             ({"expires_in": "-5"}, "response"), ({"open_id": ""}, "oauth")]:
            fetch.return_value = {"data": {**WEB_TOKEN, **fields}}
            assert_problem(self, kind, self.web.token, "mock")
            self.assertFalse(self.web.authorized())
        fetch.return_value = {"data": WEB_TOKEN}
        self.web.token("mock")
        fetch.return_value = {"data": dict(WEB_TOKEN, open_id="wrong", nickname="wrong")}
        assert_problem(self, "changed", self.web.identify)
        self.assertFalse(self.web.path.exists())
        fetch.return_value = {"data": WEB_TOKEN}
        self.web.token("mock")
        fetch.return_value = {"data": dict(WEB_TOKEN, open_id="wrong")}
        atomic(self.web.path, compact(dict(self.web._stored(), expires=1)))
        assert_problem(self, "changed", self.web.token)
        self.assertEqual(self.web._stored()["open_id"], "subject-1")

    @patch("consolelive_platforms.fetch")
    def test_bili_profile_is_optional_and_bound_to_one_session(self, fetch):
        fetch.side_effect = [{"code": 0, "data": ACCESS}, {"code": 0, "data": dict(openid="opaque", name="主播")},
                             {"code": 0, "data": ACCESS}, {"code": -403}]
        self.bili.sign_in("mock")
        self.assertEqual(self.bili._stored()["nickname"], "主播")
        self.assertEqual(fetch.call_args_list[1].args[0], MEMBER + "/arcopen/fn/user/account/info")
        session = self.bili.session()
        self.bili.sign_in("next")
        self.assertTrue(self.bili.authorized())
        self.assertNotEqual(self.bili.session(), session)
        self.assertFalse(self.bili._stored()["nickname"])

    @patch("consolelive_platforms.fetch")
    def test_profile_removal_prunes_grants_but_protects_owned_session(self, fetch):
        fetch.side_effect = [{"code": 0, "data": ACCESS}, {"data": WEB_TOKEN}]
        self.bili.token("b")
        self.web.token("d")
        settings = {"main": dict(WEB), "bili": BILI}
        auth.prune(self.work, settings)
        self.assertTrue(all(path.exists() for path in (self.web.path, self.bili.path)))
        journal = self.work / "owned-bili.json"
        atomic(journal, "{}")
        auth.prune(self.work, {"main": dict(WEB, dy_secret="changed")})
        self.assertFalse(self.web.path.exists())
        self.assertTrue(self.bili.path.exists())
        journal.unlink()
        auth.prune(self.work, {"main": {}, "bili": dict(BILI, redirect="https://b.example/app")})
        self.assertFalse(self.bili.path.exists())

    @patch("consolelive_platforms.config")
    @patch("consolelive_platforms.fetch")
    def test_official_bili_chat_can_use_the_account_in_pc_mode(self, fetch, config):
        fetch.return_value = {"code": 0, "data": ACCESS}
        self.bili.token("mock")
        config.return_value = {"main": {"mode": "http", "enabled": "1", "approved": "1",
                                       "publisher": "192.168.1.12", "bili_chat": "1",
                                       "bili_profile": "bili"}, "bili": BILI}
        self.assertEqual(official_account(self.work, "bili").session(), self.bili.session())
        self.bili.token(logout=True)
        with self.assertRaises(SourceError):
            official_account(self.work, "bili")


class Companion(unittest.TestCase):
    def test_callback_paths_redirect_without_leaking_codes_or_accepting_wrong_provider(self):
        server = Server(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        server.auth = {"/v1/router": "router-only", "/v1/app": "app-only"}
        server.jobs = Jobs()
        thread = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(server.shutdown)

        def request(path, op=None, key="router-only", language=""):
            client = http.client.HTTPConnection(*server.server_address, timeout=2)
            try:
                headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
                if language:
                    headers["Accept-Language"] = language
                client.request("POST" if op else "GET", path, compact(op) if op else None, headers)
                reply = client.getresponse()
                return reply.status, dict(reply.getheaders()), reply.read().decode()
            finally:
                client.close()

        for app, kind, char in [("douyin", "douyin_web", "a"), ("bili", "oauth", "b")]:
            uid = char * 48
            data = dict(op="open", id=uid, kind=kind)
            self.assertEqual(request("/v1/router", data, "app-only")[0], 403)
            self.assertEqual(request("/v1/router", data)[0], 200)
            query = "/oauth?state=" + uid + "&code=private_code"
            other = "douyin" if app == "bili" else "bili"
            self.assertEqual(request("/" + other + query)[0], 400)
            status, headers, body = request("/" + app + query)
            self.assertEqual(status, 303)
            self.assertEqual(headers["Location"], "/" + app + "/done")
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertNotIn("private_code", body + str(headers))
            self.assertEqual(request("/" + app + query)[0], 400)
            for language, expected in [("", "en"), ("en-US, zh-CN;q=0.8", "en"),
                                       ("fr, zh-CN;q=0.9, en;q=0.5", "zh-Hans"),
                                       ("zh-Hans", "zh-Hans"), ("zh;q=0", "en"),
                                       ("zh-BAD<script>", "en")]:
                done, info, content = request(headers["Location"], language=language)
                self.assertEqual(done, 200)
                self.assertIn(f'lang="{expected}"', content)
                self.assertIn("no-store", info["Cache-Control"])
                self.assertNotIn("private_code", content)
                self.assertNotIn("<script>", content)
                self.assertNotIn(uid, content)
            self.assertEqual(request("/v1/app", {"op": "list"})[0], 403)

    def test_providers_and_one_time_callbacks(self):
        jobs = Jobs(mobile=False)
        uid = "1" * 48
        job = dict(id=uid, kind="douyin_web")
        jobs.router(dict(job, op="open"))
        query = "code=mock&state=" + uid
        for value, kind in [(query, "oauth"), (query + "&code=duplicate", "douyin_web"),
                            (query + "&state=" + uid, "douyin_web")]:
            with self.assertRaises(Refused):
                jobs.oauth(value, kind)
        jobs.oauth(query, "douyin_web")
        with self.assertRaises(Refused):
            jobs.oauth(query, "douyin_web")
        self.assertEqual(jobs.router(dict(job, op="poll"))["result"], {"state": uid, "code": "mock"})
        jobs.router(dict(job, op="discard"))
        jobs.router(dict(job, op="open"))
        jobs.oauth("state=" + uid + "&error=access_denied", "douyin_web")
        self.assertEqual(jobs.router(dict(job, op="poll"))["state"], "denied")

    def test_mobile_login_is_not_a_broadcast_job(self):
        jobs = Jobs()
        uid, live = "a" * 48, "b" * 48
        jobs.router(dict(op="open", id=uid, kind="device_login", label="手机"))
        self.assertEqual(jobs.app({"op": "list"}), {"ok": True, "jobs": []})
        self.assertFalse(jobs.router(dict(op="device", id=uid))["supports_login"])
        jobs.router(dict(op="open", id=live, kind="douyin"))
        result = jobs.app(dict(op="list", can_login=True))
        self.assertEqual(result["logins"], [dict(id=uid, label="手机")])
        self.assertEqual([item["id"] for item in result["jobs"]], [live])
        self.assertTrue(jobs.router(dict(op="device", id=uid))["supports_login"])
        for attempt in [dict(op="claim", id=uid, claim="a" * 32),
                        dict(op="login_result", id=live, authorized=True),
                        dict(op="login_result", id=uid, authorized=1)]:
            with self.assertRaises(Refused):
                jobs.app(attempt)
        reply = dict(op="login_result", id=uid, authorized=True)
        jobs.app(reply)
        with self.assertRaises(Refused):
            jobs.app(reply)
        self.assertEqual(jobs.router(dict(op="poll", id=uid))["result"], {"authorized": True})
        self.assertEqual(jobs.router(dict(op="poll", id=live))["state"], "waiting")

    def test_disabled_or_stale_device_cannot_confirm_login(self):
        uid = "a" * 48
        with self.assertRaises(Refused):
            Jobs(mobile=False).router(dict(op="open", id=uid, kind="device_login"))
        jobs = Jobs()
        jobs.router(dict(op="open", id=uid, kind="device_login"))
        jobs.jobs[uid]["expires"] = 0
        reply = jobs.app(dict(op="login_result", id=uid, authorized=True))
        self.assertEqual(reply["state"], "expired")
        self.assertFalse(jobs.jobs)


class Accounts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.settings = {"main": {"enabled": "0", **WEB}, "bili": BILI, "mobile": MOBILE}
        self.service = auth.Accounts(self.work, self.settings)
        self.addAsyncCleanup(self.service.close)
        self.bili = self.service.local["target:bili"]
        self.web = self.service.local["douyin_web"]
        self.phone = self.service.local["target:mobile"]

    async def test_only_local_admin_socket_no_automatic_requests(self):
        stop = asyncio.Event()
        current = True
        service = auth.Accounts(self.work, {**self.settings, "main": dict(WEB)})
        path = self.work / "accounts.sock"
        with patch("consolelive_platforms.fetch") as fetch:
            task = asyncio.create_task(auth.serve(service, stop, lambda: current))
            try:
                await until(path.is_socket)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                result = await asyncio.to_thread(exchange, path, {"action": "list"})
                self.assertTrue(result["ok"])
                self.assertEqual(len(result["accounts"]), 3)
                for secret in ("web_secret", "app_secret", "router-key", "https://", "access_token", "refresh_token"):
                    self.assertNotIn(secret, compact(result))
                self.assertFalse(fetch.called)
                for invalid in ([], {"action": "start"}, {"action": 42}, {"action": "list", "value": []},
                                {"action": "login", "profile": "target:bili", "revision": "old"}):
                    self.assertFalse((await asyncio.to_thread(exchange, path, invalid))["ok"])
                row = next(i for i in result["accounts"] if i["profile"] == "target:bili")
                payload = {**row, "action": "login"}
                self.assertTrue((await asyncio.to_thread(exchange, path, payload))["ok"])
                self.assertEqual((await asyncio.to_thread(exchange, path, payload))["error"], "stale")
                current = False
                self.assertEqual((await asyncio.to_thread(exchange, path, {"action": "list"}))["error"], "stale")
            finally:
                stop.set()
                await task
        self.assertFalse(list(self.work.iterdir()))

    @patch("consolelive_platforms.fetch")
    async def test_bili_manual_callback_login_room_then_forget(self, fetch):
        fetch.side_effect = [{"code": 0, "data": ACCESS},
                             {"code": 0, "data": dict(openid="opaque", name="主播")},
                             {"code": 0, "data": LIVE}]
        login = self.bili
        login.command("login", "")
        await until(lambda: login.state == "pending")
        info = login.command("show", "")
        uid = parse_qs(urlsplit(info["link"]).query)["state"][0]
        self.assertEqual(len(uid), 48)
        self.assertNotIn(uid, compact(await self.service.rows()))
        self.assertNotIn("app_secret", compact(info))
        self.assertFalse(info["automatic"])
        self.assertFalse(fetch.called)
        assert_problem(self, "callback", login.command, "submit", "code=opaque")
        assert_problem(self, "busy", login.command, "login", "")
        url = BILI["redirect"] + "?code=opaque&state=" + uid
        login.command("submit", url)
        assert_problem(self, "expired", login.command, "submit", url)
        await login.task
        self.assertTrue(login.summary()["authorized"])
        self.assertEqual(login.summary()["nickname"], "主播")
        self.assertNotIn("room", login.summary())
        self.assertEqual(fetch.call_count, 2)
        self.assertTrue(fetch.call_args_list[0].args[0].startswith(OAUTH + "token?"))
        login.command("inspect", "")
        await login.task
        self.assertEqual(fetch.call_args.args[0], MEMBER + ROOM + "info")
        self.assertEqual(login.summary()["room"], "331")
        self.assertNotIn("user-1", compact(await self.service.rows()))
        self.assertNotIn("secret", compact(await self.service.rows()))
        login.command("forget", "")
        await login.task
        self.assertFalse(login.summary()["authorized"])
        self.assertNotIn("主播", compact(login.summary()))
        self.assertNotIn("room", login.summary())
        self.assertFalse(login.provider.path.exists())

    async def test_cancel_expire_and_refuse_broadcast_actions(self):
        login = self.bili
        login.command("login", "")
        await until(lambda: login.state == "pending")
        old = login.rev
        login.command("cancel", "")
        await login.task
        self.assertFalse(login.summary()["authorized"])
        self.assertIsNone(login.problem)
        login.command("login", "")
        await until(lambda: login.state == "pending")
        self.assertNotEqual(old, login.rev)
        login.challenge["until"] = time.monotonic() - 1
        login.wake.set()
        await login.task
        self.assertEqual(login.summary()["error"], "expired")
        for action in ("start", "stop", "only", "stage", "ack", "retry", "submit_login"):
            with self.assertRaises(Problem):
                await self.service.command(dict(profile="target:bili", revision=login.rev, action=action))
        atomic(self.work / "owned-bili.json", "{}")
        for action in ("login", "inspect", "forget"):
            assert_problem(self, "owned", login.command, action, "")
        invalid = auth.Login(self.work, "invalid", "douyin_web", {**WEB, "dy_broker_key": "a" * 32})
        self.assertEqual(invalid.summary()["error"], "broker_config")

    @patch("consolelive_platforms.fetch")
    async def test_web_broker_round_trip_and_denial(self, fetch):
        jobs = Jobs()
        operations = []

        def send(url, headers, body):
            if url == "https://account.example/v1/router":
                data = json.loads(body)
                self.assertEqual(headers["Authorization"], "Bearer " + MOBILE["broker_key"])
                operations.append(data["op"])
                return jobs.router(data)
            if url == "https://open.douyin.com/oauth/access_token/":
                return {"data": WEB_TOKEN}
            if url == "https://open.douyin.com/oauth/userinfo/":
                return {"data": {"open_id": "subject-1", "nickname": "<用户>", "error_code": 0}}
            raise AssertionError()

        fetch.side_effect = send
        login = auth.Login(self.work, "douyin_web", "douyin_web",
                           {**WEB, "dy_broker": MOBILE["broker"], "dy_broker_key": MOBILE["broker_key"]})
        self.service.local["douyin_web"] = login
        for reply in ("error=access_denied", "code=opaque"):
            login.command("login", "")
            await until(lambda: login.state == "pending")
            self.assertTrue(login.command("show", "")["automatic"])
            uid = login.challenge["id"]
            jobs.oauth(reply + "&state=" + uid, "douyin_web")
            login.wake.set()
            await asyncio.wait_for(login.task, 2)
            self.assertFalse(jobs.jobs)
            if reply.startswith("error"):
                self.assertEqual(login.problem.kind, "denied")
        self.assertEqual(login.summary()["nickname"], "<用户>")
        self.assertTrue(login.summary()["authorized"])
        self.assertEqual(operations.count("discard"), 2)
        self.assertNotIn("opaque", compact(login.summary()))
        self.assertNotIn("secret", compact(login.summary()))

    async def test_device_presence_confirmation_and_denial(self):
        jobs = Jobs()
        self.phone.broker.request = lambda op, uid, **kw: jobs.router(dict(id=uid, op=op, **kw))
        phone = self.phone
        for expected in ("device_offline", "broker_version", None):
            if expected != "device_offline":
                jobs.app({"op": "list", "can_login": expected is None})
            phone.command("inspect", "")
            await phone.task
            self.assertEqual(phone.summary().get("error"), expected)
            self.assertNotIn("confirmed_at", phone.summary())
        for approved in (False, True):
            phone.command("login", "")
            await until(lambda: phone.state == "pending")
            assert_problem(self, "action", phone.command, "submit", "anything")
            self.assertFalse(phone.command("show", "")["link"])
            request = jobs.app(dict(op="list", can_login=True))["logins"][0]
            jobs.app(dict(op="login_result", id=request["id"], authorized=approved))
            phone.wake.set()
            await asyncio.wait_for(phone.task, 2)
            self.assertFalse(jobs.jobs)
            self.assertEqual("confirmed_at" in phone.summary(), approved)
            self.assertFalse(list(self.work.iterdir()))
        phone.command("forget", "")
        await phone.task
        self.assertNotIn("confirmed_at", phone.summary())

    async def test_active_studio_proxies_login_and_rejects_live_grants(self):
        service = auth.Accounts(self.work, {"main": {"mode": "studio", "enabled": "1", "approved": "1", "publisher": "192.168.1.12"}, "bili": BILI})
        self.assertNotIn("target:bili", service.local)
        self.assertEqual((await service.rows())[0]["state"], "invalid")
        studio = Studio("127.0.0.1", "", self.work)
        target = Target(studio, "bili", BILI)
        studio.targets["bili"] = target
        studio.revisions["bili"] = "current"
        server = await asyncio.start_unix_server(studio.handle, str(studio.socket))
        try:
            def report():
                atomic(self.work / "studio", compact({"active": True, "updated": int(time.time()),
                       "targets": [dict(target.view(), revision="current")]}))
            report()
            row = (await service.rows())[0]
            self.assertTrue((await service.command({**row, "action": "login"}))["ok"])
            job = asyncio.create_task(target.login())
            await until(lambda: target.challenge)
            report()
            with self.assertRaises(Problem):
                await service.command({**row, "action": "show"})
            waiting = (await service.rows())[0]
            self.assertEqual(waiting["state"], "pending")
            self.assertEqual((await service.command({**waiting, "action": "show"}))["kind"], "oauth")
            self.assertTrue((await service.command({**waiting, "action": "cancel"}))["ok"])
            await asyncio.gather(job, return_exceptions=True)
            self.assertFalse(target.wanted)
            target.state = "grant"
            target.challenge = {"kind": "grant", "link": "https://live.bilibili.com/grant",
                                "until": time.monotonic() + 30, "reply": None}
            # A login modal with a slightly old status snapshot cannot
            # accidentally read, submit or cancel a new broadcast approval.
            for action in ("show", "submit", "cancel"):
                result = await service.command({**waiting, "action": action, "value": "dummy"})
                self.assertFalse(result["ok"])
                self.assertNotIn("link", result)
            report()
            self.assertTrue((await service.rows())[0]["locked"])
            with self.assertRaises(Problem):
                await service.command({**waiting, "action": "forget"})
            # Expired tokens in studio mode still report expiry and nickname.
            target.state, target.challenge = "paused", None
            account = Bilibili(self.work, "bili", BILI)
            atomic(account.path, compact({"access_token": "a", "refresh_token": "r", "expires": 1,
                                          "binding": account.binding, "session": "s1", "nickname": "测试主播"}))
            report()
            expired = (await service.rows())[0]
            self.assertFalse(expired["authorized"])
            self.assertEqual(expired["expires"], 1)
            self.assertEqual(expired["nickname"], "测试主播")
        finally:
            server.close()
            await server.wait_closed()

    async def test_rpc_bridge_builds_qr_locally_only_on_show(self):
        def request(action, **fields):
            raw = compact(dict(action=action, profile="target:bili", revision=self.bili.rev, **fields))
            return call(raw, accounts=True, work=self.work)

        self.assertFalse(request("list")["running"])
        stop = asyncio.Event()
        task = asyncio.create_task(auth.serve(self.service, stop, lambda: True))
        try:
            await until((self.work / "accounts.sock").is_socket)
            with patch("consolelive_ctl.qr", return_value=["local"]) as qr:
                self.assertTrue((await asyncio.to_thread(request, "login"))["ok"])
                await until(lambda: self.bili.state == "pending")
                visible = await asyncio.to_thread(request, "list")
                self.assertNotIn("link", compact(visible))
                qr.assert_not_called()
                result = await asyncio.to_thread(request, "show")
                self.assertEqual(result["qr"], ["local"])
                qr.assert_called_once_with(result["link"])
                denied = BILI["redirect"] + "?state=" + self.bili.challenge["id"] + "&error=denied"
                self.assertTrue((await asyncio.to_thread(request, "submit", value=denied))["ok"])
                await self.bili.task
                self.assertEqual(self.bili.summary()["error"], "denied")
                self.assertFalse(self.bili.provider.path.exists())
        finally:
            stop.set()
            await task

if __name__ == "__main__":
    unittest.main()
