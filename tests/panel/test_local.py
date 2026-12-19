"""Loopback only. No calls to router services or public hosts."""
import asyncio
import io
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import struct
import subprocess
import tempfile
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, mock

from test_sessions import NET, TV, make
import client
import daemon
import video


async def until(predicate, timeout=5):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(.025)


class Local(IsolatedAsyncioTestCase):
    async def test_rpc_to_cgi(self):
        with tempfile.TemporaryDirectory() as temporary, mock.patch("daemon.get_network", return_value=NET):
            p = make()
            path = Path(temporary) / "run/control.sock"
            stop = asyncio.Event()
            work = asyncio.create_task(daemon.serve(p, stop, str(path)))
            try:
                await until(path.is_socket)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                with mock.patch.object(client, "SOCKET", str(path)):
                    async def api(channel, data):
                        raw = json.dumps(data).encode()
                        env = dict(REQUEST_METHOD="POST", HTTPS="on", REMOTE_ADDR=TV,
                                   SERVER_ADDR=NET.host, CONTENT_LENGTH=str(len(raw)),
                                   CONTENT_TYPE="application/json")
                        packet = client.request(channel, env, io.BytesIO(raw))
                        return await asyncio.to_thread(client.dispatch, packet)
                    self.assertTrue((await api("control", {"action": "demo"}))["ok"])
                    self.assertEqual(await api("display", {"action": "request"}), {"ok": True, "ip": TV})
                    self.assertNotIn("requests", await api("status", {}))
                    preview = await api("control", {"action": "preview"})
                    self.assertEqual(preview["requests"], [TV])
                    approval = {"peer": TV, "approved": True, "requested": True, "revision": preview["revision"]}
                    pin = await api("control", {"action": "pair", "input": json.dumps(approval)})
                    view = await api("display", {"action":"pair","code":pin["pin"]})
                    self.assertTrue(view["demo"])
                    self.assertNotIn("token", await api("status", {}))
                    self.assertFalse((await api("display", {"action":"control", "token":view["token"]}))["ok"])
                    self.assertTrue((await api("control", {"action": "stop"}))["ok"])
                    self.assertFalse((await api("display", {"action":"feed","token":view["token"]}))["ok"])
            finally:
                stop.set()
                await work
            self.assertFalse(path.exists())

    async def test_only_direct_encoder_destination(self):
        sock, writer = mock.Mock(), mock.Mock()
        writer.get_extra_info.side_effect = {
            "peername": (TV,50001), "sockname": (NET.host,video.PORT), "socket":sock
        }.get
        relay = video.Relay(NET,TV,"rtmps://example.invalid/live/game",mock.Mock())
        relay.listener = mock.Mock()
        for address, port in (("192.0.2.15",video.PORT), (NET.host,1935), ("192.0.2.15",1935)):
            sock.getsockopt.return_value = (struct.pack("=H",socket.AF_INET)+struct.pack("!H",port)
                                           +socket.inet_aton(address)+bytes(8))
            relay.accept(None,writer)
            self.assertIsNone(relay.connection)
        sock.getsockopt.side_effect=OSError(2, "No connection tracking")
        relay.accept(None,writer)
        self.assertEqual(writer.close.call_count,4)
        sock.getsockopt.side_effect=None
        sock.getsockopt.return_value=(struct.pack("=H",socket.AF_INET)+struct.pack("!H",video.PORT)
                                     +socket.inet_aton(NET.host)+bytes(8))
        relay.accept(None,writer)
        self.assertEqual(relay.connection,(None,writer))
        relay.listener.close.assert_called_once()

    async def test_wrong_sender_and_stop(self):
        test = SimpleNamespace(host="127.0.0.1", device="lo")
        events = []
        with mock.patch.object(video, "PORT", video.free_port()):
            relay = video.Relay(test, "127.0.0.2", "rtmp://127.0.0.1:1/no/target", events.append)
            await relay.start()
            reader, writer = await asyncio.open_connection(test.host, video.PORT)
            try:
                self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"")
                self.assertFalse(relay.connection)
                self.assertIsNone(relay.worker)
            finally:
                writer.close()
                relay.stop()
                await asyncio.gather(relay.task, return_exceptions=True)
            self.assertFalse(relay.active)
            self.assertFalse(relay.url)
            self.assertFalse(relay.listener.is_serving())

    async def test_ffmpeg_copy(self):
        await self.transfer(False)

    async def test_ffmpeg_rtmps(self):
        await self.transfer(True)

    async def transfer(self, secure):
        ff = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
        if not ff:
            self.skipTest("set FFMPEG for video loopback")
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(video, "BINARY", os.environ.get("AVIO_PYTHON", video.BINARY)), \
             mock.patch.object(video, "PORT", video.free_port()):
            test = SimpleNamespace(host="127.0.0.1", device="lo")
            out = "rtmp://127.0.0.1:%d/app/game" % video.free_port()
            stream = "rtmp://127.0.0.1:%d/livepanel/game" % video.PORT
            dest = Path(temporary) / "stream.flv"
            events = []
            relay = video.Relay(test, test.host, out, events.append)
            procs = []
            tls = None
            copies = set()

            async def forward(reader, writer):
                task = asyncio.current_task()
                copies.add(task)
                media, sink = await asyncio.open_connection("127.0.0.1", int(out.split(":")[2].split("/")[0]))
                streams = [asyncio.create_task(video.pump(reader, sink, 16)),
                           asyncio.create_task(video.pump(media, writer, 16))]
                try:
                    await asyncio.wait(streams, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    sink.close()
                    writer.close()
                    for job in streams:
                        job.cancel()
                    await asyncio.gather(*streams, return_exceptions=True)
                    copies.discard(task)

            if secure:
                cert, key = Path(temporary) / "local.crt", Path(temporary) / "local.key"
                subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                                "-subj","/CN=localhost","-addext","subjectAltName=DNS:localhost,IP:127.0.0.1",
                                "-keyout",str(key),"-out",str(cert)],check=True,stderr=subprocess.DEVNULL)
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(cert,key)
                tls = await asyncio.start_server(forward,"127.0.0.1",0,ssl=context)
                relay.url = "rtmps://localhost:%d/app/game" % tls.sockets[0].getsockname()[1]
                patch = mock.patch.object(video, "CA", str(cert))
                patch.start()
                self.addCleanup(patch.stop)

            async def run(*args):
                proc = await asyncio.create_subprocess_exec(ff, "-nostdin", "-hide_banner", "-loglevel",
                                                           "error", *args, stderr=asyncio.subprocess.PIPE)
                procs.append(proc)
                return proc
            try:
                sink = await run("-listen", "1", "-f", "flv", "-i", out, "-c", "copy", str(dest))
                await relay.start()
                sender = await run("-re", "-f", "lavfi", "-i", "testsrc2=s=256x144:r=24",
                                   "-f", "lavfi", "-i", "sine=frequency=480:sample_rate=44100",
                                   "-t", "8", "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast",
                                   "-tune", "zerolatency", "-g", "24", "-c:a", "aac", "-f", "flv", stream)
                await until(lambda: relay.worker is not None or not relay.active)
                self.assertIsNotNone(relay.worker)
                procdir = Path("/proc") / str(relay.worker.pid)
                if procdir.exists() and os.geteuid() != 0:
                    for file in ("cmdline", "environ"):
                        raw = (procdir / file).read_bytes()
                        self.assertNotIn(b"/app/game", raw)
                        self.assertNotIn(b"rtmp://", raw)
                        self.assertNotIn(b"rtmps://", raw)
                _, log = await asyncio.wait_for(sender.communicate(), 19)
                self.assertEqual(sender.returncode, 0, (log, events))
                await asyncio.wait_for(asyncio.shield(relay.task), 10)
                self.assertIn("sending", events)
                self.assertGreater(relay.bytes_out, 100000)
                self.assertEqual(events[-1], "ended")
                _, log = await asyncio.wait_for(sink.communicate(), 5)
                self.assertTrue(dest.exists() and dest.stat().st_size > 10000, log)
                verify = await run("-xerror", "-i", str(dest), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-")
                _, log = await asyncio.wait_for(verify.communicate(), 4)
                self.assertEqual(verify.returncode, 0, log)
                self.assertIsNone(relay.worker)
                self.assertEqual(relay.url, "")
            finally:
                relay.stop()
                if relay.task:
                    await asyncio.gather(relay.task, return_exceptions=True)
                if tls:
                    tls.close()
                    await tls.wait_closed()
                    for job in list(copies):
                        job.cancel()
                    await asyncio.gather(*copies,return_exceptions=True)
                for proc in procs:
                    await video.terminate(proc)

    async def test_tls_fails_closed(self):
        ff = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
        if not ff:
            self.skipTest("set FFMPEG for video loopback")
        with tempfile.TemporaryDirectory() as temporary, mock.patch.object(video, "BINARY", os.environ.get("AVIO_PYTHON", video.BINARY)):
            test = SimpleNamespace(host="127.0.0.1", device="lo")
            def issue(name, host):
                cert, key = Path(temporary)/(name+".crt"), Path(temporary)/(name+".key")
                subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                                "-subj","/CN="+host,"-addext","subjectAltName=DNS:"+host,
                                "-keyout",str(key),"-out",str(cert)],check=True,stderr=subprocess.DEVNULL)
                return cert, key
            good, key = issue("right","localhost")
            wrong, bad_key = issue("wrong","unrelated.invalid")
            for cert, private_key, ca in [(good,key,wrong), (wrong,bad_key,wrong)]:
                received, events, hello = [], [], []
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(cert, private_key)
                context.set_servername_callback(lambda obj, name, ctx: hello.append(name))
                async def check_for_payload(reader, writer):
                    try:
                        data = await reader.read(10)
                        if data:
                            received.append(data)
                    except OSError:
                        pass
                    finally:
                        writer.close()
                server = await asyncio.start_server(check_for_payload,"127.0.0.1",0,ssl=context)
                out = "rtmps://localhost:%d/app/game" % server.sockets[0].getsockname()[1]
                with mock.patch.object(video, "CA", str(ca)), mock.patch.object(video, "PORT", video.free_port()):
                    relay = video.Relay(test, test.host, out, events.append)
                    await relay.start()
                    stream = "rtmp://127.0.0.1:%d/livepanel/game" % video.PORT
                    sender = await asyncio.create_subprocess_exec(
                        ff, "-nostdin","-loglevel","quiet","-re","-f","lavfi","-i","testsrc2=s=160x96:r=12",
                        "-t","1.5","-c:v","libx264","-threads","1","-preset","ultrafast","-f","flv",stream)
                    try:
                        await asyncio.wait_for(asyncio.shield(relay.task), 7)
                        self.assertTrue(hello)
                        self.assertNotIn("sending",events)
                        self.assertEqual(events[-1],"ffmpeg")
                        self.assertEqual(received,[])
                    finally:
                        server.close()
                        await server.wait_closed()
                        relay.stop()
                        await asyncio.gather(relay.task,return_exceptions=True)
                        await video.terminate(sender)

    async def test_abort_during_handshake(self):
        test = SimpleNamespace(host="127.0.0.1", device="lo")
        with mock.patch.object(video, "BINARY", os.environ.get("AVIO_PYTHON", video.BINARY)), \
             mock.patch.object(video, "PORT", video.free_port()):
            relay = video.Relay(test,test.host,"rtmp://127.0.0.1:1/no-target/game",lambda s:None)
            await relay.start()
            reader,writer = await asyncio.open_connection(test.host,video.PORT)
            try:
                await until(lambda: relay.worker and not relay.url)
                proc = relay.worker
                relay.stop()
                await asyncio.wait_for(asyncio.shield(relay.task),4)
                self.assertIsNotNone(proc.returncode)
                self.assertFalse(relay.listener.is_serving())
                self.assertFalse(relay.worker)
                self.assertEqual(await reader.read(), b"")
            finally:
                writer.close()
                if relay.active:
                    relay.stop()
