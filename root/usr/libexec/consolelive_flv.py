"""Shared, bounded FLV distribution. Clients always join on a fresh AVC keyframe."""
import asyncio
import errno
import ipaddress
import secrets
import time
import uuid

from consolelive_audio import AudioGain
from consolelive_child import ffmpeg
from consolelive_platforms import Problem, atomic

PORT = 18080
MAX_TAG = 4 << 20
MAX_PENDING = 2 << 20
MAX_CLIENTS = 4
PRIVATE = tuple(ipaddress.IPv4Network(block) for block in
                ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def telemetry(path, value):
    """Missing status must not take a running media pipe down."""
    try:
        atomic(path, value)
        return True
    except OSError as exc:
        if exc.errno not in (errno.ENOSPC, errno.EDQUOT):
            raise
        return False


def private_subnet(router, subnet):
    # netifd may return an interface address with its prefix, not the network base.
    net = ipaddress.IPv4Network(subnet, strict=False)
    address = ipaddress.IPv4Address(router)
    if (not any(net.subnet_of(block) for block in PRIVATE) or address not in net
            or address in (net.network_address, net.broadcast_address)):
        raise ValueError("private LAN required")
    return net


def client_limit(value):
    limit = int(value)
    if str(limit) != str(value) or not 1 <= limit <= 32:
        raise ValueError("invalid HTTP connection limit")
    return limit


def title_tag(title):
    """FLV script tag containing only this output's configured AMF0 title."""
    value = title.encode("utf-8")
    body = (b"\x02\x00\x0aonMetaData\x08\x00\x00\x00\x01\x00\x05title\x02"
            + len(value).to_bytes(2, "big") + value + b"\x00\x00\x09")
    return (b"\x12" + len(body).to_bytes(3, "big") + bytes(7)
            + body + (len(body) + 11).to_bytes(4, "big"))


class Relay:
    def __init__(self, router, viewers, work, max_clients=MAX_CLIENTS):
        self.audio = AudioGain()
        self.router = router
        self.viewers = None
        if viewers:
            self.viewers = (private_subnet(router, viewers) if "/" in viewers
                            else ipaddress.IPv4Address(viewers))
        self.max_clients = client_limit(max_clients)
        self.work = work
        self.path = f"/live/{secrets.token_hex(16)}.flv"
        self.reuse = False
        if self.viewers and (work / "preview-id").is_file():
            identifier = uuid.UUID((work / "preview-id").read_text().strip())
            self.path = f"/live/{identifier.hex}.flv"
            self.reuse = True
        self.http_dirty = self.session_dirty = False
        self.clients = {}
        self.outputs = {}
        self.output_bytes = {}
        self.header = None
        self.config = {}
        self.session = str(uuid.uuid4())
        self.started = self.last_video = self.sample_time = self.header_at = 0
        self.count = self.previous = self.byte_count = 0
        self.fps = self.rate = 0

    @property
    def online(self):
        return bool(self.started and self.header and time.monotonic() - self.last_video <= 20)

    def permits(self, peer):
        if not self.viewers or not peer or peer == self.router:
            return False
        try:
            address = ipaddress.IPv4Address(peer)
        except ValueError:
            return False
        if isinstance(self.viewers, ipaddress.IPv4Address):
            return address == self.viewers
        return (address in self.viewers
                and address not in (self.viewers.network_address, self.viewers.broadcast_address))

    def publish_status(self):
        if not self.viewers:
            return
        scope = "subnet" if isinstance(self.viewers, ipaddress.IPv4Network) else "device"
        self.http_dirty = not telemetry(
            self.work / "http", f"http://{self.router}:{PORT}{self.path} {len(self.clients)} "
            f"{scope} {self.max_clients}\n")

    async def handle(self, reader, writer):
        try:
            peer = writer.get_extra_info("peername")
            if not peer or not self.permits(peer[0]):
                return
            request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 4)
            parts = request.split(b"\r\n", 1)[0].split()
            if (len(parts) != 3 or parts[0] not in (b"GET", b"HEAD")
                    or not secrets.compare_digest(parts[1], self.path.encode())):
                writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
            elif not self.online or len(self.clients) >= self.max_clients:
                writer.write(b"HTTP/1.1 503 Unavailable\r\nRetry-After: 2\r\nContent-Length: 0\r\n\r\n")
            else:
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: video/x-flv\r\n"
                             b"Cache-Control: no-store\r\nConnection: close\r\n\r\n")
                if parts[0] == b"GET":
                    writer.write(self.header)
                    self.clients[writer] = None
                    self.publish_status()
                    await reader.read(1)
            await writer.drain()
        except (TimeoutError, OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            if writer in self.clients:
                del self.clients[writer]
                self.publish_status()
            writer.close()

    def subscribe(self, writer, title=""):
        if not self.header:
            raise ValueError("no publisher")
        header = self.header + title_tag(title) if title else self.header
        writer.write(header)
        self.outputs[writer] = None
        self.output_bytes[writer] = len(header)

    def unsubscribe(self, writer):
        self.outputs.pop(writer, None)
        self.output_bytes.pop(writer, None)
        if not writer.is_closing():
            writer.transport.abort()

    def disconnect(self):
        for collection in (self.clients, self.outputs):
            for writer in tuple(collection):
                if not writer.is_closing():
                    writer.transport.abort()
            collection.clear()
        self.output_bytes.clear()
        self.header = None
        self.config.clear()
        (self.work / "http").unlink(missing_ok=True)
        if self.started:
            self.end_session()

    def start_session(self):
        self.session_dirty = not telemetry(self.work / "session", self.session + "\n")
        (self.work / "last_error").unlink(missing_ok=True)
        self.publish_status()

    def end_session(self):
        (self.work / "session").unlink(missing_ok=True)
        (self.work / "progress").unlink(missing_ok=True)
        self.started = 0

    def track(self, tag, keyframe, picture=False):
        # Track actual video rather than counting metadata, audio or socket writes.
        now = time.monotonic()
        if not self.started:
            if not keyframe:
                if self.header_at and now - self.header_at > 20:
                    raise Problem("codec")
                return
            self.started = self.sample_time = self.last_video = now
            self.start_session()
        self.byte_count += len(tag)
        if picture:
            self.count += 1
            self.last_video = now
        if now - self.last_video > 20:
            raise Problem("stalled")
        span = now - self.sample_time
        if self.count > self.previous and (not self.previous or span >= 2):
            if span >= 1:
                self.fps = round((self.count - self.previous) / span)
                self.rate = round(self.byte_count * 8 / 1000 / span)
            if self.session_dirty:
                self.session_dirty = not telemetry(self.work / "session", self.session + "\n")
            if self.http_dirty:
                self.publish_status()
            telemetry(self.work / "progress", (
                f"audio_volume={self.audio.status(now)}\nframe={self.count}\nfps={self.fps}\nbitrate={self.rate}\n"
                f"out_time_us={int((now - self.started) * 1000000)}\n"))
            self.sample_time = now
            self.previous = self.count
            self.byte_count = 0

    def distribute(self, tag):
        kind, payload = tag[0], tag[11:13] if len(tag) >= 17 else tag[11:-4]
        # Only pass media. Publisher-provided script tags can contain private metadata.
        if kind not in (8, 9) or not payload:
            self.track(tag, False)
            return False
        # Keep the AVC/AAC decoder configuration for clients joining mid-stream.
        config = (kind == 9 and payload.startswith(b"\x17\x00")) or (
            kind == 8 and payload[0] >> 4 == 10 and payload[1:2] == b"\x00")
        keyframe = kind == 9 and payload.startswith(b"\x17\x01") and 9 in self.config
        self.track(tag, keyframe, kind == 9 and (payload[0] & 15) == 7 and payload[1:2] == b"\x01")
        if config:
            self.config[kind] = tag[:4] + bytes(4) + tag[8:]
        timestamp = int.from_bytes(tag[4:7], "big") | tag[7] << 24
        for sinks in (self.clients, self.outputs):
            self.fanout(sinks, tag, keyframe, timestamp)
        return keyframe

    def fanout(self, sinks, tag, keyframe, timestamp):
        for writer, start in tuple(sinks.items()):
            if writer.is_closing():
                continue
            try:
                if writer.transport.get_write_buffer_size() > MAX_PENDING:
                    writer.transport.abort()
                    continue
                if start is None:
                    if not keyframe:
                        continue
                    for part in self.config.values():
                        writer.write(part)
                    sinks[writer] = start = timestamp
                relative = (timestamp - start) & 0xffffffff
                if relative > 0x7fffffff:
                    relative = 0
                stamp = relative.to_bytes(4, "big")
                writer.write(tag[:4] + stamp[1:] + stamp[:1] + tag[8:])
                if sinks is self.outputs:
                    self.output_bytes[writer] += len(tag)
            except (OSError, RuntimeError):
                # Losing a single client must not terminate the publisher connection.
                writer.transport.abort()

    async def tags(self, stream):
        try:
            async for tag in self.input_tags(stream):
                for result in await self.audio.push(tag):
                    yield result
        except asyncio.IncompleteReadError:
            for result in await self.audio.finish():
                yield result
            raise
        finally:
            await self.audio.close()

    async def input_tags(self, stream):
        header = await stream.readexactly(13)
        if header[:4] != b"FLV\x01" or header[5:] != b"\0\0\0\x09\0\0\0\0":
            raise ValueError("invalid FLV header")
        self.header = header
        self.header_at = time.monotonic()
        while True:
            head = await asyncio.wait_for(stream.readexactly(11), 30)
            size = int.from_bytes(head[1:4], "big")
            if size > MAX_TAG:
                raise ValueError("oversized FLV tag")
            body = await asyncio.wait_for(stream.readexactly(size + 4), 15)
            if int.from_bytes(body[-4:], "big") != size + 11:
                raise ValueError("invalid FLV tag length")
            yield head + body

    async def consume(self, stream):
        async for tag in self.tags(stream):
            self.distribute(tag)

    async def listen_http(self):
        return await asyncio.start_server(self.handle, self.router, PORT, limit=8192)

    async def run(self):
        server = None
        proc = None
        try:
            if self.viewers:
                server = await self.listen_http()
                if server and self.reuse:
                    self.publish_status()
            # FFmpeg's RTMP protocol already yields FLV. Copy those bytes to our
            # tag parser, including on OpenWrt builds without an H.264 parser.
            proc = await asyncio.create_subprocess_exec(
                *ffmpeg("-nostdin", "-loglevel", "quiet", "-listen", "1",
                        "-rw_timeout", "45000000", "-f", "data", "-i", f"rtmp://{self.router}:11935/app",
                        "-map", "0:0", "-c", "copy", "-flush_packets", "1", "-f", "data", "pipe:1"),
                stdout=asyncio.subprocess.PIPE)
            try:
                await self.consume(proc.stdout)
            except asyncio.IncompleteReadError:
                if not self.started:
                    raise RuntimeError("no stream") from None
        finally:
            await self.audio.close()
            if server:
                server.close()
            self.disconnect()
            if server:
                await server.wait_closed()
            if proc is not None:
                await stop_process(proc)


async def stop_process(proc):
    if proc.returncode is None:
        try:
            proc.terminate()
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(proc.communicate(), 2)
    except asyncio.TimeoutError:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.communicate()
