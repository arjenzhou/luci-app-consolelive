import asyncio
import json
import os
from pathlib import Path
import subprocess
import time
from unittest import IsolatedAsyncioTestCase, TestCase, mock

from test_sessions import NET, TV, make
from common import Refused
import primary

A = "10304328-ef50-44be-8676-305fe7bdd39e"
B = "669b97dc-7af2-4a33-98b9-56b34887a237"


class HostScope(TestCase):
    def test_project_status_only(self):
        def reply(**fields):
            return subprocess.CompletedProcess([], 0, json.dumps(fields).encode())
        with mock.patch("primary.subprocess.run",return_value=reply(
                state="streaming", enabled=True, session=A, address="never-forward", chat="off")) as cmd:
            digest = primary.current()
            self.assertEqual(digest, primary.fingerprint(A))
            self.assertNotIn(A.encode(), digest)
            self.assertEqual(cmd.call_args.args[0],["ubus","-t","1","call","consolelive","status"])
        for values in [dict(state="waiting", enabled=True, session=A),
                       dict(state="stalled",enabled=True,session=A),
                       dict(state="streaming",enabled=False,session=A),
                       dict(state="streaming",session=A),
                       dict(state="streaming",enabled=True,session="legacy"),
                       dict(state="streaming",enabled=True,session=None)]:
            with mock.patch("primary.subprocess.run",return_value=reply(**values)):
                self.assertIsNone(primary.current())
        with mock.patch("primary.subprocess.run",side_effect=subprocess.TimeoutExpired("ubus",1)):
            self.assertIsNone(primary.current())

    def test_no_overlap(self):
        manifest = (Path(__file__).resolve().parents[2] / "scripts/package-files").read_text().splitlines()
        self.assertEqual(len(manifest), len(set(manifest)))
        self.assertIn("root/usr/libexec/livepanel/daemon.py", manifest)
        self.assertIn("root/usr/libexec/consolelive", manifest)


class FollowSession(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.panel = make()
        self.addAsyncCleanup(self.panel.shutdown)

    async def request(self, action, **values):
        return await self.panel.route({"channel":"admin", "action":action, "input":values})

    async def test_requires_live_host_proof_and_active_panel(self):
        with self.assertRaisesRegex(Refused,"no_source"):
            await self.request("follow", session=A)
        await self.request("demo")
        with mock.patch("primary.current",return_value=primary.fingerprint(A)):
            for bad in (None, "", "../session",B, 10):
                with self.assertRaises(Refused):
                    await self.request("follow",session=bad)
        self.assertFalse(self.panel.follow)
        self.assertTrue(self.panel.lines)

    async def test_automatic_end_no_leak(self):
        p = self.panel
        await self.request("demo")
        code=(await self.request("pair",peer=TV,approved=True))["pin"]
        token=p.pair(TV,code)["token"]
        with mock.patch("primary.current",side_effect=[primary.fingerprint(A),primary.fingerprint(B)]):
            await self.request("follow",session=A)
            self.assertTrue(p.status()["linked"])
            for view in (p.feed(),p.status(),p.display(TV,dict(action="feed",token=token))):
                self.assertNotIn(A,json.dumps(view))
            self.assertNotIn("linked",p.feed())
            async with asyncio.timeout(4):
                while p.follow:
                    await asyncio.sleep(.02)
        self.assertTrue(p.link_ended)
        self.assertFalse(p.demo_until)
        self.assertFalse(p.viewer)
        self.assertFalse(p.lines)
        with self.assertRaises(Refused):
            p.display(TV,dict(action="feed",token=token))

    async def test_lost_host_clears_credential_and_source(self):
        p=self.panel
        await self.request("dy_start",peer=TV,room="234",approved=True)
        p.follow=primary.Follow(primary.fingerprint(A))
        p.follow.valid_until=time.monotonic()-1
        await self.request("status")
        self.assertTrue(p.link_ended)
        self.assertIsNone(p.dy)
        self.assertFalse(p.lines)

    async def test_unlink_is_immediate_and_does_not_stop_panel(self):
        await self.request("demo")
        self.panel.follow=primary.Follow(primary.fingerprint(A))
        stale=self.panel.follow
        await self.request("unlink")
        await stale.watch(self.panel)
        self.assertTrue(self.panel.lines)
        self.assertIsNone(self.panel.follow)
        self.assertFalse(self.panel.link_ended)
        with self.assertRaises(Refused):
            await self.panel.route(dict(channel="display",ip=TV,host=NET.host,input={"action":"follow","session":A}))
