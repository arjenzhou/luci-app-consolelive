"""ABI and destination checks without opening a socket."""
from pathlib import Path
import sys
from unittest import TestCase, mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "root/usr/libexec/livepanel"))
import transport


class Transport(TestCase):
    def test_loads_only_matching_abi(self):
        for major in (63, 60):
            lib = mock.Mock()
            lib.avformat_version.return_value = (major << 16) + 1
            libs = [lib] if major == 63 else [OSError(), lib]
            with mock.patch.object(transport.ct, "CDLL", side_effect=libs) as load:
                self.assertIs(transport.load_format(), lib)
                self.assertEqual(load.call_args, mock.call("libavformat.so.%d" % major))
        lib.avformat_version.return_value = 62 << 16
        for values in ([lib], [OSError(), OSError()]):
            with mock.patch.object(transport.ct, "CDLL", side_effect=values), self.assertRaises(RuntimeError):
                transport.load_format()

    def test_tunnel_required_and_original_application_preserved(self):
        plain = "rtmp://stream.example/live/key"
        self.assertEqual(transport.destination(plain, None), (plain, {}))
        for path, app in (("live/key", "live"), ("live/sub/key", "live/sub"),
                          ("ondemand/folder/item", "ondemand")):
            url = "rtmps://stream.example:9443/" + path + "?token=sample"
            local, options = transport.destination(url, 22345)
            self.assertEqual(local, "rtmp://127.0.0.1:22345/" + path + "?token=sample")
            self.assertEqual(options, {"rtmp_tcurl": "rtmps://stream.example:9443/" + app})
        for address, port in ((plain, 22345), (url, None), (url, 0), (url, True),
                              (url, 65536), ("https://stream.example/live/test", 22345)):
            with self.assertRaises(RuntimeError):
                transport.destination(address, port)
