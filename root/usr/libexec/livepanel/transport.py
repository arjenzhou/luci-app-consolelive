"""Copy one explicitly published FLV stream with FFmpeg AVIO.
The URL arrives through stdin. No shell, decoder probe or transcoding.
"""
import ctypes as ct
import json
import os
import sys
import time
from urllib.parse import urlsplit

Ptr, Int, CString = ct.c_void_p, ct.c_int, ct.c_char_p


class ContextPrefix(ct.Structure):
    # Public AVIOContext through error, checked against FFmpeg 6.1 and 9.1.
    # Its size and allocation belong to libavformat.
    _fields_ = [("av_class", Ptr), ("buffer", Ptr), ("buffer_size", Int),
                ("buf_ptr", Ptr), ("buf_end", Ptr), ("opaque", Ptr),
                ("read_packet", Ptr), ("write_packet", Ptr), ("seek", Ptr),
                ("pos", ct.c_int64), ("eof_reached", Int), ("error", Int)]


def ensure(condition):
    if not condition:
        raise RuntimeError()


def load_format():
    for major in (63, 60):
        try:
            lib = ct.CDLL("libavformat.so.%d" % major)
        except OSError:
            continue
        lib.avformat_version.restype = ct.c_uint
        lib.avformat_version.argtypes = []
        ensure(lib.avformat_version() >> 16 == major)
        return lib
    raise RuntimeError()


def destination(url, tls_port):
    parts = urlsplit(url)
    ensure(parts.scheme in ("rtmp", "rtmps") and parts.hostname and parts.username is None)
    if parts.scheme == "rtmp":
        ensure(tls_port is None)
        return url, {}
    # The supervisor owns the verified TLS socket. Keep the original app,
    # playpath and query, and advertise the remote tcUrl to the RTMP server.
    ensure(type(tls_port) is int and 1024 <= tls_port <= 65535)
    path = parts.path.lstrip("/")
    app, _, rest = path.partition("/")
    if app != "ondemand" and "/" in rest and ":" not in rest.partition("/")[0]:
        app += "/" + rest.partition("/")[0]
    local = parts._replace(scheme="rtmp", netloc="127.0.0.1:%d" % tls_port)
    return local.geturl(), {"rtmp_tcurl": "rtmps://%s/%s" % (parts.netloc, app)}


class Transport:
    def __init__(self):
        self.lib = load_format()

        def bind(name, result, *args):
            method = getattr(self.lib, name)
            method.restype, method.argtypes = result, args
            return method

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
            for key in ("listen", "rtmp_tcurl"):
                if key in options:
                    ensure(not self.get(settings, key.encode(), None, 0))
            return stream
        except Exception:
            if stream:
                self.close(ct.byref(stream))
            raise
        finally:
            self.free(ct.byref(settings))

    def run(self, port, url, tls_port):
        ensure(type(port) is int and 1024 <= port <= 65535)
        url, options = destination(url, tls_port)
        options["rw_timeout"] = "15000000"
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
                ensure(ContextPrefix.from_address(sink.value).error == 0)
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
        Transport().run(values["port"], values["url"], values["tls_port"])
    except Exception:
        sys.exit(1)
