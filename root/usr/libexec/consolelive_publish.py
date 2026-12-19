"""Fan one local FLV stream out to independent copy-only FFmpeg processes."""
import asyncio
import math
import time

from consolelive_child import ffmpeg
from consolelive_flv import MAX_TAG, Relay, stop_process
from consolelive_platforms import Problem, destination


def publisher_command(address, *, monitor=False):
    # Both routes already hold FLV tags. Remuxing would require the H.264
    # parser, which the OpenWrt build may omit even with libffmpeg-full.
    tls = ()
    if address.startswith("rtmps://"):
        tls = ("-tls_verify", "1", "-ca_file", "/etc/ssl/certs/ca-certificates.crt")
    report = ("-stats_period", "2", "-progress", "pipe:1") if monitor else ()
    return ffmpeg("-nostdin", "-hide_banner", "-loglevel", "error" if monitor else "quiet", "-nostats",
                  *report, "-f", "data", "-i", "pipe:0", "-map", "0:0", "-c", "copy",
                  *tls, "-rw_timeout", "15000000" if monitor else "45000000",
                  "-flush_packets", "1", "-f", "data", address)


class Direct(Relay):
    """Forward complete media tags to one explicit destination, preserving timestamps."""

    def __init__(self, router, work, address):
        super().__init__(router, "", work)
        self.address = destination(address)

    async def consume(self, stream):
        sink = None
        prefix = bytearray()
        configured = False
        try:
            async for tag in self.tags(stream):
                if tag[0] not in (8, 9) or len(tag) <= 15:
                    self.track(tag, False)
                    continue
                video = tag[0] == 9
                codec = tag[11] & 15 if video else 0
                # AVC needs a packet type, composition time and media bytes.
                avc = codec == 7 and len(tag) > 20
                config = avc and tag[12] == 0
                if config:
                    configured = True
                picture = 1 <= codec <= 6 or (avc and configured and tag[12] == 1)
                keyframe = picture and tag[11] >> 4 == 1
                self.track(tag, keyframe, picture)
                if sink is None:
                    # Do not contact a destination for empty, audio-only or
                    # metadata-only inputs. Keep early audio and codec setup.
                    if not keyframe:
                        if not video or config:
                            if len(prefix) + len(tag) > MAX_TAG:
                                raise Problem("codec")
                            prefix.extend(tag)
                        continue
                    sink = await asyncio.create_subprocess_exec(
                        *publisher_command(self.address), stdin=asyncio.subprocess.PIPE)
                    sink.stdin.write(self.header)
                    sink.stdin.write(prefix)
                    prefix = None
                sink.stdin.write(tag)
                await asyncio.wait_for(sink.stdin.drain(), 15)
        except asyncio.IncompleteReadError:
            if sink is None:
                raise
            # A normal RTMP disconnect produces EOF. Flush the final video and
            # audio packets before stopping the output process.
            sink.stdin.close()
            if await asyncio.wait_for(sink.wait(), 10):
                raise Problem("disconnect") from None
        finally:
            if sink is not None:
                await stop_process(sink)


def classify(raw):
    # Only a fixed category crosses the process boundary. FFmpeg often embeds
    # the full stream URL in errors, including those unrelated to authentication.
    line = raw.lower()
    if any(word in line for word in (b"denied", b"unauthorized", b"forbidden", b"badname",
                                     b"bad name", b"authentication", b"not permitted")):
        return "rejected"
    if b"resolve" in line or b"getaddrinfo" in line:
        return "dns"
    if b"certificate" in line or b"tls" in line or b"ssl" in line:
        return "tls"
    if b"timed out" in line:
        return "timeout"
    if b"connection refused" in line:
        return "refused"
    if b"unknown protocol" in line or b"protocol not found" in line or b"unrecognized option" in line:
        return "ffmpeg"
    if b"codec" in line or b"invalid data" in line or b"not compatible" in line:
        return "codec"
    return None


def number(value, scale=1):
    try:
        result = float(value) / scale
        if math.isfinite(result) and 0 < result < 2**31:
            return int(result)
    except (TypeError, ValueError, OverflowError):
        pass
    return 0


class Output:
    def __init__(self, target, source, address):
        self.target, self.source, self.address = target, source, address
        self.generation = target.generation
        self.last = time.monotonic()
        self.first = 0
        self.duration = self.rate = self.total = 0
        self.progress = {}
        self.error = None

    def current(self):
        return (self.target.generation == self.generation and self.target.sending
                and self.target.studio.source is self.source and self.source.online)

    async def errors(self, reader):
        while True:
            line = await reader.readline()
            if not line:
                return
            self.error = classify(line) or self.error

    def advanced(self, data):
        # A muxer may report a nonzero size just for writing the FLV header.
        # Switching away from an existing destination requires a real frame,
        # forward time, or two successive increasing byte counts.
        moved = False
        for key in (b"frame", b"out_time_us", b"total_size"):
            raw = data.get(key, b"")
            if len(raw) > 20 or not raw.isdigit():
                continue
            value = int(raw)
            if not value:
                continue
            previous = self.progress.get(key)
            if value > (previous or 0) and (previous is not None or key != b"total_size"):
                moved = True
            self.progress[key] = max(previous or 0, value)
        return moved

    async def monitor(self, reader, writer):
        data = {}
        last_size = 0
        while True:
            line = await reader.readline()
            if not line:
                return
            key, _, value = line.strip().partition(b"=")
            if key in (b"out_time_us", b"total_size", b"frame", b"bitrate"):
                data[key] = value.strip()
            elif key == b"progress":
                if self.advanced(data):
                    stamp = time.monotonic()
                    delta = stamp - self.last
                    self.last = stamp
                    self.duration = number(self.progress.get(b"out_time_us"), 1000000)
                    if not self.duration and self.first:
                        self.duration = int(stamp - self.first)
                    self.rate = number(data.get(b"bitrate", b"").split(b"k")[0])
                    self.total = number(self.progress.get(b"total_size"), 1024)
                    # Some RTMP muxers cannot report a byte position. In this
                    # case use local FLV input bytes for a rate estimate.
                    amount = self.source.output_bytes.get(writer, 0)
                    if not self.rate and delta > 0.25:
                        self.rate = max(0, int(8 * (amount - last_size) / 1000 / delta))
                    if not self.total:
                        self.total = amount // 1024
                    last_size = amount
                    if self.current():
                        self.target.last_output = self.last
                        if not self.first:
                            self.first = self.last
                            self.target.on_progress()
                        self.target.state = "sending"
                data.clear()

    async def run(self):
        proc = await asyncio.create_subprocess_exec(
            *publisher_command(self.address, monitor=True),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, limit=32768)
        monitor = asyncio.create_task(self.monitor(proc.stdout, proc.stdin))
        errors = asyncio.create_task(self.errors(proc.stderr))
        try:
            if not self.current():
                return
            self.source.subscribe(proc.stdin, self.target.title)
            while self.current():
                if monitor.done() or proc.returncode is not None:
                    if not errors.done():
                        try:
                            await asyncio.wait_for(asyncio.shield(errors), 0.5)
                        except (asyncio.TimeoutError, Exception):
                            pass
                    raise Problem(self.error or "disconnect")
                if proc.stdin.is_closing():
                    raise Problem(self.error or "slow")
                if time.monotonic() - self.last > (20 if self.first else 30):
                    raise Problem("timeout")
                await asyncio.sleep(0.4)
        finally:
            self.source.unsubscribe(proc.stdin)
            monitor.cancel()
            errors.cancel()
            await asyncio.gather(monitor, errors, return_exceptions=True)
            await stop_process(proc)
