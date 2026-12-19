"""Copy one explicitly published FLV stream with FFmpeg 6 AVIO.
The URL arrives through stdin. No shell, decoder probe or transcoding.
"""
import ctypes as ct
import json
import os
import sys
import time
from urllib.parse import urlsplit

Ptr, Int, CString = ct.c_void_p, ct.c_int, ct.c_char_p


class Context60(ct.Structure):
    # Read only the documented leading members of the public FFmpeg 6 AVIOContext.
    # Its size and allocation belong to libavformat. Refuse other ABI versions.
    _fields_ = [("av_class", Ptr), ("buffer", Ptr), ("buffer_size", Int),
                ("buf_ptr", Ptr), ("buf_end", Ptr), ("opaque", Ptr),
                ("read_packet", Ptr), ("write_packet", Ptr), ("seek", Ptr),
                ("pos", ct.c_int64), ("eof_reached", Int), ("error", Int)]


def ensure(condition):
    if not condition:
        raise RuntimeError()


class Transport:
    def __init__(self):
        self.lib = ct.CDLL("libavformat.so.60")

        def bind(name, result, *args):
            method = getattr(self.lib, name)
            method.restype, method.argtypes = result, args
            return method

        ensure(bind("avformat_version", ct.c_uint)() >> 16 == 60)
        bind("av_log_set_level", None, Int)(-8)
        ensure(bind("avformat_network_init", Int)() == 0)
        ref = ct.POINTER(Ptr)
        self.set = bind("av_dict_set", Int, ref, CString, CString, Int)
        self.get = bind("av_dict_get", Ptr, Ptr, CString, Ptr, Int)
        self.free = bind("av_dict_free", None, ref)
        self.connect = bind("avio_open2", Int, ref, CString, Int, Ptr, ref)
        self.read = bind("avio_read_partial", Int, Ptr, Ptr, Int)
        self.write = bind("avio_write", None, Ptr, Ptr, Int)
        self.flush = bind("avio_flush", None, Ptr)
        self.close = bind("avio_closep", Int, ref)

    def open(self, url, flags, options):
        settings, stream = Ptr(), Ptr()
        try:
            for k, v in options.items():
                ensure(self.set(ct.byref(settings), k.encode(), v.encode(), 0) == 0)
            ensure(self.connect(ct.byref(stream), url.encode(), flags, None, ct.byref(settings)) == 0)
            for key in ("listen", "tls_verify", "ca_file", "verifyhost"):
                if key in options:
                    ensure(not self.get(settings, key.encode(), None, 0))
            return stream
        except Exception:
            if stream:
                self.close(ct.byref(stream))
            raise
        finally:
            self.free(ct.byref(settings))

    def run(self, port, url, ca):
        dest = urlsplit(url)
        ensure(type(port) is int and 1024 <= port <= 65535)
        ensure(dest.scheme in ("rtmp", "rtmps") and dest.hostname and dest.username is None)
        options = {"rw_timeout": "15000000"}
        if dest.scheme == "rtmps":
            options.update(tls_verify="1", ca_file=ca, verifyhost=dest.hostname)
        address = "rtmp://127.0.0.1:%d/livepanel/game" % port
        source = self.open(address, 1, {"listen": "1", "rw_timeout": "15000000"})
        sink = None
        total, notify = 0, 0
        buf = ct.create_string_buffer(65536)
        try:
            while True:
                count = self.read(source, buf, len(buf))
                if count <= 0:
                    ensure(total > 0)
                    break
                if not sink:
                    # The protocol handler produces a complete FLV byte stream.
                    ensure(count >= 4 and buf[:4] == b"FLV\x01")
                    sink = self.open(url, 2, options)
                self.write(sink, buf, count)
                self.flush(sink)
                ensure(Context60.from_address(sink.value).error == 0)
                total += count
                now = time.monotonic()
                if total > 1024 and now >= notify:
                    print("total_size=%d" % total, flush=True)
                    notify = now + 1
            print("total_size=%d" % total, flush=True)
        finally:
            if sink:
                self.close(ct.byref(sink))
            self.close(ct.byref(source))


if __name__ == "__main__":
    try:
        ensure(os.geteuid() != 0)
        values = json.loads(sys.stdin.buffer.readline(12288))
        sys.stdin.close()
        Transport().run(values["port"], values["url"], values["ca"])
    except Exception:
        sys.exit(1)
