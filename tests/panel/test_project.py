import asyncio
import hashlib
import hmac
import json
import ssl
import subprocess
import tempfile
import threading
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, TestCase, mock

from test_sessions import make, TV
from test_bili import Socket, msg, FIELDS
import bilibili as b
from common import display_fingerprint, Refused

INPUT = dict(app_id="9123400012345678900",access_key="key-id-fixture",access_secret="secret-fixture",
             identity="TEST-CODE",room="115",approved=True)
START = dict(game_info=dict(game_id="test-game"), anchor_info=dict(room_id=115),
             websocket_info=dict(auth_body="auth-fixture",wss_link=["wss://live.bilibili.com/sub"]))


class Auth(TestCase):
    def test_project_headers_use_correct_version(self):
        project=b.Project(INPUT)
        with mock.patch("bilibili.https",side_effect=[START,{},{}]) as api:
            conn, auth, urls=project.begin()
            self.assertEqual((conn,auth,urls),("test-game",b"auth-fixture",["wss://live.bilibili.com/sub"]))
            with self.assertRaises(Refused):
                project.begin()
            with self.assertRaises(Refused):
                project.heartbeat("wrong")
            project.heartbeat(conn)
            project.end()
            project.end()
            self.assertIsNone(project.secret)
            self.assertIsNone(project.code)
            self.assertEqual(len(api.call_args_list),3)
            for call,operation in zip(api.call_args_list,["start","heartbeat","end"]):
                host,path,body,headers=call.args
                self.assertEqual(host,"live-open.biliapi.com")
                self.assertEqual(path,"/v2/app/"+operation)
                self.assertEqual(headers["x-bili-signature-version"],"1.0")
                self.assertNotIn("Access-Token",headers)
                canonical="\n".join(k+":"+v for k,v in sorted(headers.items()) if k.startswith("x-bili-"))
                sig=hmac.new(INPUT["access_secret"].encode(),canonical.encode(),hashlib.sha256).hexdigest()
                self.assertEqual(headers["Authorization"],sig)
                self.assertEqual(headers["x-bili-content-md5"],hashlib.md5(body,usedforsecurity=False).hexdigest())
                expected={"code":INPUT["identity"]} if operation=="start" else {"game_id":conn}
                if operation!="heartbeat":
                    expected["app_id"]=int(INPUT["app_id"])
                self.assertEqual(json.loads(body),expected)

    def test_project_fields_and_fixed_origins(self):
        for bad in [dict(app_id=123),dict(app_id="9223372036854775808"),dict(identity=""),
                    dict(access_key="bad\r\n"),dict(access_secret="  "),dict(room="0001")]:
            with self.assertRaises(Refused):
                b.Project(dict(INPUT,**bad))
        for addr in ("ws://hello.bilibili.com/sub","wss://bad.example.com/sub",
                     "wss://x.biliapi.com@example.org/sub","wss://x.bilibili.com:12345/x",
                     "wss://notbilibili.com/sub"):
            bad=dict(START,websocket_info=dict(auth_body="x",wss_link=[addr]))
            with mock.patch("bilibili.https",return_value=bad), self.assertRaises(Refused):
                b.Project(INPUT).begin()

    def test_cert_pin_only_and_no_symlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            cert, private = root/"c",root/"p"
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                            "-subj","/CN=local.invalid","-keyout",str(private),"-out",str(cert)],
                           check=True,stderr=subprocess.DEVNULL)
            data=ssl.PEM_cert_to_DER_cert(cert.read_text())
            digest=hashlib.sha256(data).hexdigest()[:32].upper()
            self.assertEqual(display_fingerprint(cert).replace(" ",""),digest)
            cert.write_bytes(data)
            self.assertEqual(display_fingerprint(cert).replace(" ",""),digest)
            link=root/"alias"
            link.symlink_to(cert)
            for file in (link,private,root/"missing"):
                with self.assertRaisesRegex(Refused,"certificate"):
                    display_fingerprint(file)


class ProjectFlow(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.p=make()
        self.addAsyncCleanup(self.p.shutdown)

    async def test_own_messages_and_termination(self):
        ws=Socket()
        with mock.patch("bilibili.https",side_effect=[START,{}]) as api, \
             mock.patch("bilibili.direct",return_value=ws):
            await self.p.admin("bili_project",INPUT)
            task=self.p.bili
            ws.emit(5,msg(kind="LIVE_OPEN_PLATFORM_DM",msg_id2="4"))
            ws.emit(8,dict(code=0))
            for kind,room in [("LIVE_OPEN_PLATFORM_DM_MIRROR",115),("OPEN_LIVEROOM_DM",115),
                              ("LIVE_OPEN_PLATFORM_DM",220),("LIVE_OPEN_PLATFORM_DM",115),
                              ("LIVE_OPEN_PLATFORM_DM",115)]:
                ws.emit(5,msg(kind=kind,room=room,uname="excluded",uid=347918))
            async with asyncio.timeout(2):
                while not self.p.lines or not ws.queue.empty():
                    await asyncio.sleep(.01)
            self.assertEqual(len(self.p.lines),1)
            out=await self.p.admin("preview",{})
            self.assertEqual(out["sources"],["bili"])
            for word in ("excluded","test-game","347918",INPUT["identity"],INPUT["access_secret"]):
                self.assertNotIn(word,json.dumps(out))
            pin=await self.p.admin("pair",dict(peer=TV,approved=True))
            self.p.pair(TV,pin["pin"])
            ws.emit(5,dict(cmd="LIVE_OPEN_PLATFORM_INTERACTION_END",data=dict(game_id="wrong")))
            ws.emit(5,msg(kind="LIVE_OPEN_PLATFORM_LIVE_END"))
            await asyncio.wait_for(task,2)
            self.assertFalse(self.p.lines)
            self.assertIsNone(self.p.viewer)
            self.assertEqual(self.p.states["bili"],"ended")
            self.assertEqual(api.call_args.args[1],"/v2/app/end")

    async def test_new_platform_does_not_start_without_consent(self):
        for case in (None,0,"true",False):
            with self.assertRaisesRegex(Refused,"permission"):
                await self.p.admin("bili_project",dict(INPUT,approved=case))
        await self.p.admin("bili_login",FIELDS)
        with self.assertRaisesRegex(Refused,"busy"):
            await self.p.admin("bili_project",INPUT)
        await self.p.admin("bili_stop",{})
        await self.p.admin("demo",{})
        with self.assertRaisesRegex(Refused,"demo_busy"):
            await self.p.admin("bili_project",INPUT)

    async def test_wrong_room_still_closes_owned_project(self):
        bad=dict(START,anchor_info=dict(room_id=3))
        with mock.patch("bilibili.https",side_effect=[bad,{}]) as api, mock.patch("bilibili.direct") as ws:
            await self.p.admin("bili_project",INPUT)
            await asyncio.wait_for(self.p.bili,2)
            self.assertEqual(self.p.states["bili"],"wrong_room")
            ws.assert_not_called()
            self.assertEqual(api.call_args.args[1],"/v2/app/end")

    async def test_cancel_during_start(self):
        opened,release=threading.Event(),threading.Event()
        calls=[]
        def delayed(host,path,body,headers):
            calls.append(path)
            if path.endswith("start"):
                opened.set()
                release.wait(2)
                return START
            return {}
        with mock.patch("bilibili.https",side_effect=delayed), mock.patch("bilibili.direct") as socket:
            await self.p.admin("bili_project",INPUT)
            task=self.p.bili
            self.assertTrue(await asyncio.to_thread(opened.wait,1))
            await self.p.admin("stop",{})
            self.assertIsNone(self.p.bili)
            with self.assertRaisesRegex(Refused,"busy"):
                await self.p.admin("bili_project",INPUT)
            release.set()
            await asyncio.wait_for(task,2)
            self.assertEqual(calls,["/v2/app/start","/v2/app/end"])
            socket.assert_not_called()

    async def test_expired_and_end_error(self):
        ws=Socket()
        ws.emit(8,dict(code=0))
        ws.emit(5,dict(cmd="LIVE_OPEN_PLATFORM_INTERACTION_END",data=dict(game_id="test-game")))
        with mock.patch("bilibili.https",side_effect=[START,OSError()]),mock.patch("bilibili.direct",return_value=ws):
            await self.p.admin("bili_project",INPUT)
            await asyncio.wait_for(self.p.bili,2)
            self.assertEqual(self.p.states["bili"],"close_failed")
            self.assertIsNone(self.p.viewer)
            self.assertFalse(self.p.lines)

    async def test_certificate_restricted_to_control(self):
        with mock.patch("panel.display_fingerprint",return_value="1111 2222") as get:
            for role in ("status","preview"):
                self.assertNotIn("fingerprint",await self.p.admin(role,{}))
            with self.assertRaises(Refused):
                self.p.display(TV,{"action":"tv_identity"})
            get.assert_not_called()
            self.assertEqual(await self.p.admin("tv_identity",{}),{"fingerprint":"1111 2222"})
