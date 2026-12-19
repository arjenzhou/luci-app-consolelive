"""Synthetic console and dashboard. No PS5, platform or external network."""
import asyncio
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
from unittest import IsolatedAsyncioTestCase, TestCase, mock

from test_primary import A, B
from test_sessions import HOST, NET, REPO, TV, event, make, signed
from common import Refused
import primary

LIBEXEC = REPO / "root/usr/libexec"
sys.path.insert(0, str(LIBEXEC))
from consolelive_irc import LocalIrc
chat = runpy.run_path(str(LIBEXEC / "consolelive-chat.py"))


class ConsoleStatus(TestCase):
    def test_only_a_joined_console_in_this_broadcast_is_eligible(self):
        def status(**changes):
            state = dict(state="streaming", enabled=True, session=A, ps5_redirect=True,
                         ps5_chat=True, irc="ready", irc_clients=1)
            state.update(changes)
            response = subprocess.CompletedProcess([], 0, json.dumps(state).encode())
            with mock.patch("primary.subprocess.run", return_value=response):
                return primary.current(ps5=True)

        self.assertEqual(status(), primary.fingerprint(A))
        for bad in (dict(ps5_redirect=False), dict(ps5_chat=False), dict(irc="rules"),
                    dict(irc_clients=0), dict(irc_clients=True), dict(state="stalled"),
                    dict(enabled=False), dict(session="stale")):
            with self.subTest(bad=bad):
                self.assertIsNone(status(**bad))


class ConsoleDisplay(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        (self.work / "worker").write_text(str(os.getpid()))
        (self.work / "session").write_text(A)
        (self.work / "progress").write_text("progress=continue")
        self.sock = self.work / "ps5.sock"
        self.enterContext(mock.patch("primary.PS5_SOCKET", str(self.sock)))
        self.host = self.enterContext(mock.patch("primary.current", return_value=primary.fingerprint(A)))
        self.irc = await LocalIrc(peer="127.0.0.1").start("127.0.0.1", 0)
        self.addAsyncCleanup(self.irc.close)
        self.mirror = mock.Mock()
        self.bridge = chat["Bridge"](self.work, self.irc, bili_enabled=False, ext_enabled=False,
                                     mirror=self.mirror, blocked="spam")
        self.bridge.reset(A)
        self.bridge.report()
        self.transport = await chat["PanelInput"](self.bridge).start(self.sock)
        self.addCleanup(self.transport.close)
        self.assertEqual(self.sock.stat().st_mode & 0o777, 0o600)
        self.panel = make()
        self.addAsyncCleanup(self.panel.shutdown)
        self.key = (await self.admin("dy_start", peer=HOST, room="115", approved=True))["secret"]
        self.panel.receive(HOST, signed(self.key, event()))
        self.reader, self.writer = await asyncio.open_connection(*self.irc.server.sockets[0].getsockname())
        self.addAsyncCleanup(self.writer.wait_closed)
        self.addCleanup(self.writer.close)
        self.writer.write(b"NICK console\r\nJOIN #local\r\n")
        await self.writer.drain()
        await asyncio.wait_for(self.reader.readuntil(b"USERSTATE #local\r\n"), 2)

    async def admin(self, action, **data):
        return await self.panel.route(dict(channel="admin", action=action, input=data))

    async def start(self, **overrides):
        args = dict(approved=True, session=A, sources=["douyin"], revision=self.panel.revision)
        return await self.admin("ps5_start", **{**args, **overrides})

    async def read(self):
        return (await asyncio.wait_for(self.reader.readline(), 2)).decode()

    async def assert_silent(self):
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(self.reader.readline(), .05)

    async def test_no_second_screen_or_primary_source_required(self):
        self.panel.publish("douyin", "earlier")
        await self.start()
        self.host.assert_called_with(True)
        self.assertEqual(self.panel.status()["pair"], "off")
        self.assertTrue((await self.admin("preview"))["ps5_forwarding"])
        self.assertNotIn("ps5_forwarding", self.panel.status())
        self.assertNotIn(A, json.dumps(self.panel.feed()))
        for source in ("ext", "account", "demo"):
            self.panel.publish(source, "no echo")
        self.panel.publish("douyin", "ignore this")
        self.panel.publish("douyin", "ＳＰＡＭ")
        await self.assert_silent()
        self.assertFalse(self.bridge.ps5_sent)
        self.panel.receive(HOST, signed(self.key, event(2, "live_comment", id="753", text="收到新弹幕")))
        self.assertIn("PRIVMSG #local :收到新弹幕", await self.read())
        self.panel.publish("douyin", "duplicate", "753")
        await self.assert_silent()
        self.mirror.assert_not_called()
        self.assertEqual((self.work / "chat").read_text().split()[-1], "1")
        self.assertFalse((self.work / "comments").exists())
        await self.admin("ps5_stop")
        self.panel.publish("douyin", "stopped")
        await self.assert_silent()
        self.assertTrue(self.panel.dy)
        self.assertEqual(self.irc.count(), 1)

    async def test_reject_stale_scope_and_non_admin_requests(self):
        for bad in (dict(approved=False), dict(approved=1), dict(session=B),
                    dict(sources=["ext"]), dict(revision="other-tab")):
            with self.subTest(bad=bad), self.assertRaises(Refused):
                await self.start(**bad)
        with self.assertRaises(Refused):
            await self.panel.route(dict(channel="display", host=NET.host, ip=TV,
                                        input=dict(action="ps5_start", approved=True, session=A)))
        await self.admin("dy_stop")
        with self.assertRaises(Refused):
            await self.start()
        await self.admin("demo")
        with self.assertRaises(Refused):
            await self.start()
        self.assertIsNone(self.panel.console)

    async def test_session_change_blocks_queued_messages_and_preserves_separate_screen(self):
        code = (await self.admin("pair", peer=TV, approved=True))["pin"]
        token = self.panel.pair(TV, code)["token"]
        await self.start()
        self.panel.publish("douyin", "in transit")
        (self.work / "session").write_text(B)
        await self.assert_silent()
        self.bridge.reset(B)
        self.panel.publish("douyin", "old session")
        await self.assert_silent()
        self.assertFalse(self.bridge.ps5_sent)
        self.host.return_value = primary.fingerprint(B)
        async with asyncio.timeout(4):
            while self.panel.console:
                await asyncio.sleep(.02)
        self.assertTrue((await self.admin("preview"))["ps5_interrupted"])
        self.assertTrue(self.panel.display(TV, dict(action="feed", token=token))["rows"])
        await self.start(session=B)
        self.panel.publish("douyin", "current")
        self.assertIn("PRIVMSG #local :current", await self.read())

    async def test_changes_timeouts_and_service_restarts_end_grant(self):
        await self.start()
        self.panel.states["bili"] = "live"
        self.panel.publish("bili", "new source")
        self.assertIsNone(self.panel.console)
        await self.start(sources=["bili", "douyin"])
        self.panel.publish("bili", "accepted")
        self.assertIn("PRIVMSG #local :accepted", await self.read())
        await self.admin("bili_stop")
        self.assertIsNone(self.panel.console)
        await self.start()
        self.panel.console.valid_until = time.monotonic() - 1
        self.panel.publish("douyin", "expired")
        self.assertIsNone(self.panel.console)
        await self.start()
        self.transport.close()
        await asyncio.sleep(0)
        replacement = await chat["PanelInput"](self.bridge).start(self.sock)
        self.addCleanup(replacement.close)
        self.panel.publish("douyin", "old grant")
        self.assertIsNone(self.panel.console)
        await self.assert_silent()
