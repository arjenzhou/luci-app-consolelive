"""Adjust AAC-LC once per input. Never send video or destinations to the encoder."""
import asyncio
from collections import deque
from pathlib import Path
import subprocess
import time

from consolelive_child import ffmpeg

SETTINGS = Path("/etc/config/consolelive")
MAX_BUFFER = 2 << 20
AUDIO_HEADER = b"FLV\x01\x04\0\0\0\x09\0\0\0\0"


def valid_volume(value):
    return type(value) is int and 50 <= value <= 300 and value % 10 == 0


def saved_volume():
    result = subprocess.run(["uci", "-q", "get", "consolelive.main.volume"],
                            capture_output=True, timeout=2)
    raw = result.stdout.strip()
    if result.returncode == 1:
        return 100  # Upgrades from versions without a volume setting.
    if result.returncode:
        raise OSError("volume unavailable")
    value = int(raw) if raw.isdigit() and len(raw) <= 3 else 100
    return value if valid_volume(value) else 100


def layout(tag):
    # Only AAC-LC with one 1024-sample frame per packet. Preserve the original
    # AudioSpecificConfig for the whole session, including switches to passthrough.
    if len(tag) < 19 or tag[11] >> 4 != 10 or tag[12] != 0:
        return None
    bits = int.from_bytes(tag[13:15], "big")
    rate, channels = (bits >> 7) & 15, (bits >> 3) & 15
    if bits >> 11 != 2 or rate not in (3, 4) or channels not in (1, 2) or bits & 7:
        return None
    return rate, channels


class AudioGain:
    def __init__(self):
        self.volume = 100
        self.applied = 0
        self.checked = 0
        self.revision = None
        self.config = self.proc = None
        self.pending = deque()
        self.size = self.frames = 0
        self.failed = False
        self.priming = True
        self.last_audio = 0

    def status(self, now):
        return self.applied if now - self.last_audio <= 3 else 0

    async def requested(self):
        now = time.monotonic()
        if now >= self.checked:
            self.checked = now + 0.5
            try:
                info = SETTINGS.stat()
                rev = (info.st_ino, info.st_mtime_ns)
                if rev != self.revision:
                    level = await asyncio.to_thread(saved_volume)
                    self.revision = rev
                    return level
            except (OSError, subprocess.SubprocessError):
                pass
        return self.volume

    async def start(self):
        # Input is an audio-only FLV pipe. This also works on systems without
        # an H.264 parser. Disable auto-level so quiet settings stay quiet.
        self.proc = await asyncio.create_subprocess_exec(
            *ffmpeg("-nostdin", "-loglevel", "error", "-xerror", "-probesize", "32", "-analyzeduration", "1",
                    "-f", "flv", "-i", "pipe:0", "-map", "0:a:0", "-af",
                    f"volume={self.volume / 100:.2f},alimiter=limit=0.90:level=0:latency=1",
                    "-c:a", "aac", "-b:a", "160k", "-flush_packets", "1", "-f", "adts", "pipe:1"),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
        self.priming = True
        self.proc.stdin.write(AUDIO_HEADER + self.config)

    async def packet(self):
        while True:
            head = await self.proc.stdout.readexactly(7)
            size = (int.from_bytes(head[3:6], "big") >> 5) & 8191
            fmt = ((head[2] >> 2) & 15, ((head[2] & 1) << 2) | (head[3] >> 6))
            if (head[0] != 255 or head[1] & 0xf7 != 0xf1 or head[2] >> 6 != 1 or
                    fmt != layout(self.config) or size <= 7 or head[6] & 3):
                raise ValueError("unexpected AAC frame")
            raw = await self.proc.stdout.readexactly(size - 7)
            # The native AAC encoder inserts one frame of encoder delay.
            if not self.priming:
                return raw
            self.priming = False

    async def pop(self):
        tag = self.pending[0]
        if tag[0] == 8:
            raw = await asyncio.wait_for(self.packet(), 0.8)
            size = len(raw) + 2
            adjusted = (tag[:1] + size.to_bytes(3, "big") + tag[4:13] + raw
                        + (size + 11).to_bytes(4, "big"))
            self.frames -= 1
            self.applied = self.volume
        else:
            adjusted = tag
        self.size -= len(tag)
        self.pending.popleft()
        return adjusted

    async def close(self):
        proc, self.proc = self.proc, None
        if proc is not None:
            proc.stdin.close()
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.communicate()

    async def flush(self, ready):
        if self.proc:
            self.proc.stdin.close()
            while self.pending:
                ready.append(await self.pop())
            await self.close()

    async def finish(self):
        ready = []
        try:
            await self.flush(ready)
        except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            ready.extend(await self.bypass())
        return ready

    async def push(self, tag):
        audio = tag[0] == 8
        config = audio and len(tag) >= 17 and tag[11] >> 4 == 10 and tag[12] == 0
        ready = []
        queued = False
        try:
            if audio:
                self.last_audio = time.monotonic()
                level = await self.requested()
                if level != self.volume or config:
                    await self.flush(ready)
                    self.volume, self.failed = level, False
                if config:
                    self.config = tag if layout(tag) and len(tag) <= 128 else None
                    self.applied = 0
                elif not (self.config and len(tag) > 17 and tag[11] >> 4 == 10 and tag[12] == 1):
                    await self.flush(ready)
                    self.config = None
                if not config and self.volume != 100 and self.config and not self.failed:
                    if not self.proc:
                        await self.start()
                    self.proc.stdin.write(tag)
                elif not config:
                    self.applied = 100 if self.volume == 100 else -1
            elif self.proc and time.monotonic() - self.last_audio > 0.3:
                await self.flush(ready)
            if not self.proc:
                return ready + [tag]
            # Keep the original interleaving and timestamps, including B-frames.
            # Bound lookahead even if the encoder stalls or the audio disappears.
            self.pending.append(tag)
            queued = True
            self.frames += int(audio)
            self.size += len(tag)
            if self.size > MAX_BUFFER or len(self.pending) > 128:
                raise ValueError("audio buffer full")
            while self.pending and (self.frames >= 6 or self.pending[0][0] != 8):
                ready.append(await self.pop())
            return ready
        except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            return ready + await self.bypass() + ([] if queued else [tag])

    async def bypass(self):
        self.failed = True
        self.applied = -1
        await self.close()
        original = list(self.pending)
        self.pending.clear()
        self.frames = self.size = 0
        return original
