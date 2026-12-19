"""Offline HTTP-FLV access checks. The peer addresses and TCP writers are synthetic."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "root/usr/libexec")]
from consolelive_ingest import playback_source
from consolelive_child import ffmpeg
from consolelive_flv import Relay, client_limit
from consolelive_platforms import Problem
from consolelive_publish import Direct, publisher_command
from consolelive_studio import Source, Studio

ROUTER, SUBNET, PUBLISHER = "192.168.50.65", "192.168.50.65/26", "192.168.50.66"
FIRST, SECOND, LAST = "192.168.50.67", "192.168.50.68", "192.168.50.126"
CIDR = "192.168.50.64/26"


def source(scope="device", receiver="", output="http", limit="8"):
    return playback_source(ROUTER, SUBNET, PUBLISHER, receiver, output, scope, limit)


class Access(unittest.TestCase):
    def test_changed_parent_stops_before_running_ffmpeg(self):
        # Simulate a parent that died before the new interpreter started.
        args = list(ffmpeg("-version"))
        self.assertEqual(args[-2], str(os.getpid()))
        args[-2] = str(os.getpid() + 1)
        result = subprocess.run(args, capture_output=True, timeout=3)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"cannot start supervised FFmpeg", result.stderr)

    def launch_config(self, mode, url="rtmps://example.invalid/live", key="example"):
        # Exercise only the launcher's configuration step. Never open a socket
        # or touch the host's network, firewall or UCI settings.
        launcher = (ROOT / "root/usr/libexec/consolelive").read_text()
        config, end, _ = launcher.partition("viewers=$(printf")
        self.assertTrue(end)
        config = config[config.index("fail() {"):]
        config = config.replace("/usr/libexec/", "./root/usr/libexec/")
        stubs = f"""
config_load() {{ :; }}
config_get() {{
    case "$1" in
        publisher) publisher=192.168.50.66 ;;
        interface) interface=lan ;;
        mode) mode=${{TEST_MODE:-$4}} ;;
        pc) pc=192.168.50.67 ;;
        http_scope) http_scope=subnet ;;
        http_limit) http_limit=8 ;;
        url) url='{url}'; echo url ;;
        key) key='{key}'; echo key ;;
    esac
}}
config_get_bool() {{ approved=1; preview=0; reuse_link=0; }}
network_get_device() {{ device=lo; }}
network_get_ipaddr() {{ router=192.168.50.65; }}
network_get_subnet() {{ subnet=192.168.50.65/26; }}
"""
        return subprocess.run(
            ["sh", "-c", stubs + config + 'printf "%s|%s" "$output" "$url"'],
            cwd=ROOT, env={"TEST_MODE": mode}, text=True, capture_output=True, timeout=3)

    def test_rtmp_rejects_query_url_with_separate_key(self):
        result = self.launch_config("rtmp", url="rtmps://example.invalid/live?auth=1", key="secret")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid target", result.stderr)
        ok = self.launch_config("rtmp", url="rtmps://example.invalid/live?auth=1", key="")
        self.assertEqual(ok.returncode, 0, ok.stderr)

    def test_local_mode_does_not_use_saved_platform_destination(self):
        for mode, expected in (("http", "http|"), ("studio", "studio|"),
                               ("lan", "lan|udp://192.168.50.67:12340?pkt_size=1316"),
                               ("rtmp", "url\nkey\nrtmp|rtmps://example.invalid/live/example")):
            with self.subTest(mode=mode):
                result = self.launch_config(mode)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)

    def test_missing_output_never_loads_saved_platform_destination(self):
        for mode in ("", "unknown", " ", "rtmp http"):
            with self.subTest(mode=mode):
                result = self.launch_config(mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("invalid mode", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_scope_only_from_interface(self):
        self.assertEqual(source("subnet"), CIDR)
        self.assertEqual(source("subnet", receiver="10.0.0.9"), CIDR)
        self.assertEqual(source(receiver=FIRST), FIRST)
        self.assertEqual(source(output="studio"), "")
        self.assertEqual(source(output="lan", receiver=FIRST), "")
        for scope in ("", "all", "0.0.0.0/0", "1", "subnet\n"):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                source(scope, FIRST)
        for target in ("", ROUTER, CIDR, "192.168.50.129", "0.0.0.0/0", FIRST + "/24"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                source(receiver=target)
        for output in ("lan", "studio", "rtmp", "unknown"):
            with self.subTest(output=output), self.assertRaises(ValueError):
                source("subnet", FIRST, output)
        for publisher in ("", ROUTER, CIDR, "192.168.50.150"):
            with self.subTest(publisher=publisher), self.assertRaises(ValueError):
                playback_source(ROUTER, SUBNET, publisher, "", "http", "subnet", "8")

    def test_limits(self):
        for n in ("1", "8", 32):
            self.assertEqual(client_limit(n), int(n))
        for limit in ("0", "33", "01", "-1", "+2", "1.2", "1\n", "", "1e2"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                source("subnet", limit=limit)

    def test_never_use_a_public_or_unrelated_prefix(self):
        for net in ("0.0.0.0/0", "192.168.50.0/26", "192.168.50.64/31",
                    "192.168.50.65/32", "192.168.0.0/15", "::/0"):
            with self.subTest(net=net), self.assertRaises(ValueError):
                Relay(ROUTER, net, Path("."))


def writer(peer):
    conn = Mock()
    conn.get_extra_info.return_value = (peer, 10001) if peer else None
    conn.drain = AsyncMock()
    conn.is_closing.return_value = False
    conn.transport.get_write_buffer_size.return_value = 0
    return conn


HEADER = b"FLV\x01\x05\0\0\0\x09\0\0\0\0"


def tag(kind, body):
    return (bytes([kind]) + len(body).to_bytes(3, "big") + bytes(7) +
            body + (len(body) + 11).to_bytes(4, "big"))


class SingleTarget(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.relay = Direct(ROUTER, Path(work.name), "rtmps://example.invalid/live/sample")
        self.addCleanup(self.relay.disconnect)
        self.audio = tag(8, b"\xaf\x00aac") + tag(8, b"\xaf\x01sound")
        self.config = tag(9, b"\x17\x00\0\0\0\1avc")
        self.frame = tag(9, b"\x17\x01\0\0\0video")
        self.script = tag(18, b"private")

    def stream(self, data):
        stream = asyncio.StreamReader()
        stream.feed_data(HEADER + data)
        stream.feed_eof()
        return stream

    def test_tls_verification_for_each_publisher(self):
        for monitor in (True, False):
            cmd = publisher_command(self.relay.address, monitor=monitor)
            self.assertEqual(cmd[cmd.index("-tls_verify") + 1], "1")
            self.assertEqual(cmd[cmd.index("-ca_file") + 1], "/etc/ssl/certs/ca-certificates.crt")
            self.assertEqual(cmd[-3:], ("-f", "data", self.relay.address))

    async def test_no_target_without_video(self):
        with patch("asyncio.create_subprocess_exec") as spawn:
            for data in (self.script, self.audio, self.frame, self.config + self.audio,
                         self.config + tag(9, b"\x17\x01"), tag(9, b"\x10")):
                with self.subTest(length=len(data)), self.assertRaises(asyncio.IncompleteReadError):
                    await self.relay.consume(self.stream(data))
                self.assertFalse(self.relay.online)
            spawn.assert_not_awaited()

    async def test_bounded_prefix(self):
        with patch("asyncio.create_subprocess_exec") as spawn, patch("consolelive_publish.MAX_TAG", 50):
            with self.assertRaises(Problem):
                await self.relay.consume(self.stream(self.audio * 2))
            spawn.assert_not_awaited()

    async def test_complete_tags_and_early_sound_but_no_scripts(self):
        process = Mock(stdin=writer(FIRST), wait=AsyncMock(return_value=0),
                       returncode=0, communicate=AsyncMock())
        data = self.script + self.audio + self.config + self.frame + self.script + self.audio
        with patch("asyncio.create_subprocess_exec", return_value=process) as spawn:
            await self.relay.consume(self.stream(data))
            spawn.assert_awaited_once()
            self.assertEqual(spawn.call_args.args[-1], self.relay.address)
        sent = b"".join(call.args[0] for call in process.stdin.write.call_args_list)
        self.assertEqual(sent, HEADER + self.audio + self.config + self.frame + self.audio)
        process.stdin.close.assert_called_once()
        process.wait.assert_awaited_once()
        self.assertTrue(self.relay.online)
        self.assertFalse((self.relay.work / "http").exists())


class Playback(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.relay = Relay(ROUTER, source("subnet"), self.work, 2)
        self.addCleanup(self.relay.disconnect)
        self.relay.header = b"FLV"
        self.relay.started = self.relay.last_video = time.monotonic()

    def request(self, peer, method="GET", url=None):
        reader = asyncio.StreamReader()
        reader.feed_data(f"{method} {url or self.relay.path} HTTP/1.1\r\nHost: test\r\n\r\n".encode())
        conn = writer(peer)
        return reader, conn

    async def test_device_only_and_off(self):
        for allowed, expected in ((FIRST, True), ("", False)):
            relay = Relay(ROUTER, allowed, self.work)
            self.assertEqual(relay.permits(FIRST), expected)
            self.assertFalse(relay.permits(SECOND))
            relay.publish_status()
            if allowed:
                self.assertEqual((self.work / "http").read_text().split()[1:], ["0", "device", "4"])
            else:
                self.assertFalse((self.work / "http").exists())
            relay.disconnect()

    async def test_preallocated_link_does_not_imply_media_or_external_output(self):
        (self.work / "preview-id").write_text("a" * 32)
        relay = Relay(ROUTER, CIDR, self.work)
        server = Mock(wait_closed=AsyncMock())
        proc = Mock(stdout=asyncio.StreamReader(), returncode=1, communicate=AsyncMock())
        proc.stdout.feed_eof()

        async def start(*args, **kwargs):
            self.assertIn(relay.path, (self.work / "http").read_text())
            self.assertFalse(relay.online)
            self.assertFalse((self.work / "progress").exists())
            self.assertFalse((self.work / "session").exists())
            self.assertEqual([v for v in args if "://" in v], [f"rtmp://{ROUTER}:11935/app"])
            self.assertEqual(args[args.index("-listen") + 1], "1")
            self.assertEqual(args[-1], "pipe:1")
            return proc

        with patch.object(relay, "listen_http", return_value=server), \
                patch("asyncio.create_subprocess_exec", side_effect=start) as spawn:
            with self.assertRaisesRegex(RuntimeError, "no stream"):
                await relay.run()
            spawn.assert_awaited_once()
        self.assertFalse((self.work / "http").exists())
        server.close.assert_called_once()

    async def test_video_progress_and_no_publisher_script_tags(self):
        relay = Relay(ROUTER, CIDR, self.work)
        self.addCleanup(relay.disconnect)
        stream = asyncio.StreamReader()
        video = tag(9, b"\x17\x00avc")
        audio = tag(8, b"\xaf\x00aac")
        keyframe = tag(9, b"\x17\x01frame")
        metadata = tag(18, b"example publisher data")
        stream.feed_data(HEADER + metadata + audio + video)
        stream.feed_eof()
        with self.assertRaises(asyncio.IncompleteReadError):
            await relay.consume(stream)
        self.assertFalse(relay.online)
        for state in ("http", "session", "progress"):
            self.assertFalse((self.work / state).exists())
        relay.distribute(keyframe)
        self.assertTrue(relay.online)
        self.assertIn("frame=1\n", (self.work / "progress").read_text())
        self.assertEqual((self.work / "session").read_text().strip(), relay.session)
        self.assertIn(relay.path, (self.work / "http").read_text())
        viewer = writer(FIRST)
        relay.clients[viewer] = None
        relay.distribute(metadata)
        relay.distribute(keyframe)
        relay.distribute(metadata)
        self.assertEqual([call.args[0] for call in viewer.write.call_args_list], [audio, video, keyframe])
        relay.disconnect()
        for state in ("http", "session", "progress"):
            self.assertFalse((self.work / state).exists())

    async def test_invalid_or_oversize_flv_has_no_playback(self):
        for data in (b"X" + HEADER[1:], HEADER + tag(9, b"\x17\x00data")[:-1] + b"\xff",
                     HEADER + b"\x09\x40\x00\x01" + bytes(7)):
            stream = asyncio.StreamReader()
            stream.feed_data(data)
            stream.feed_eof()
            relay = Relay(ROUTER, CIDR, self.work)
            with self.assertRaises(ValueError):
                await relay.consume(stream)
            self.assertFalse(relay.online)
            self.assertFalse((self.work / "http").exists())

    async def test_metadata_and_disconnect_are_per_output(self):
        first, second, viewer = writer(FIRST), writer(SECOND), writer(LAST)
        self.relay.header = HEADER
        self.relay.subscribe(first, "独立标题")
        self.relay.subscribe(second)
        self.relay.clients[viewer] = None
        metadata = first.write.call_args.args[0][len(HEADER):]
        self.assertEqual(metadata[0], 18)
        self.assertEqual(int.from_bytes(metadata[1:4], "big"), len(metadata) - 15)
        self.assertEqual(int.from_bytes(metadata[-4:], "big"), len(metadata) - 4)
        self.assertIn(b"\x00\x05title\x02\x00\x0c" + "独立标题".encode(), metadata)
        self.assertEqual(second.write.call_args.args[0], HEADER)
        viewer.write.assert_not_called()
        self.relay.disconnect()
        first.is_closing.return_value = True
        self.relay.unsubscribe(first)
        first.transport.abort.assert_called_once()

    async def test_excludes_outside_network_and_reserved_ips(self):
        self.assertTrue(self.relay.permits(LAST))
        self.assertTrue(self.relay.permits(PUBLISHER))
        for peer in (None, "", ROUTER, "192.168.50.64", "192.168.50.127", "192.168.50.128",
                     "192.168.50.1", "10.0.0.3", "127.0.0.1", "::1", "::ffff:" + FIRST, "invalid"):
            with self.subTest(peer=peer):
                reader, conn = self.request(peer)
                reader.feed_eof()
                await self.relay.handle(reader, conn)
                conn.write.assert_not_called()
                conn.close.assert_called_once()
        self.assertFalse(self.relay.clients)

    async def test_link_still_required_and_head_is_not_a_viewer(self):
        for method, path, status in (("GET", "/live/test.flv", 404), ("POST", None, 404),
                                     ("HEAD", None, 200)):
            reader, conn = self.request(FIRST, method, path)
            reader.feed_eof()
            await self.relay.handle(reader, conn)
            self.assertIn(str(status).encode(), conn.write.call_args.args[0])
            self.assertEqual(conn.write.call_count, 1)
            self.assertFalse(self.relay.clients)
        self.relay.header = None
        await self.unavailable()

    async def unavailable(self):
        reader, conn = self.request(LAST)
        reader.feed_eof()
        await self.relay.handle(reader, conn)
        self.assertIn(b"503", conn.write.call_args.args[0])

    async def test_concurrent_viewing_disconnect_and_capacity(self):
        a, b = self.request(FIRST), self.request(SECOND)
        jobs = [asyncio.create_task(self.relay.handle(*item)) for item in (a, b)]
        try:
            async with asyncio.timeout(1):
                while len(self.relay.clients) < 2:
                    await asyncio.sleep(.001)
            for _, conn in (a, b):
                self.assertIn(b"200 OK", conn.write.call_args_list[0].args[0])
                self.assertEqual(conn.write.call_args.args[0], b"FLV")
            parts = (self.work / "http").read_text().split()
            self.assertEqual(parts[1:], ["2", "subnet", "2"])
            self.assertNotIn(FIRST, " ".join(parts))
            await self.unavailable()
            a[0].feed_eof()
            await jobs[0]
            self.assertEqual((self.work / "http").read_text().split()[1], "1")
            reader, conn = self.request(LAST)
            reader.feed_eof()
            await self.relay.handle(reader, conn)
            self.assertEqual(conn.write.call_args.args[0], b"FLV")
            self.relay.disconnect()
            b[1].transport.abort.assert_called_once()
            self.assertFalse((self.work / "http").exists())
        finally:
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)

    async def test_studio_reconnect_and_disabled_preview(self):
        studio = Studio(ROUTER, CIDR, self.work, 12)
        current = Source(studio)
        self.assertTrue(current.permits(FIRST))
        self.assertEqual(current.max_clients, 12)
        self.assertNotEqual(current.path, Source(studio).path)
        with patch.object(Relay, "listen_http", side_effect=OSError()):
            self.assertIsNone(await current.listen_http())
        self.assertTrue(studio.http_error)
        self.assertFalse(current.permits(FIRST))
        self.assertTrue(Source(studio).permits(FIRST))
        self.assertFalse(Source(Studio(ROUTER, "", self.work)).permits(FIRST))


if __name__ == "__main__":
    unittest.main()
