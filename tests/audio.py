"""Offline volume changes using real AAC, synthetic pictures and mock UCI."""
import asyncio
from array import array
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "root/usr/libexec"))
import consolelive_audio as audio
from consolelive_ctl import set_volume
from consolelive_flv import Relay


def ffmpeg(*args, data=None):
    return subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-xerror", *args, "pipe:1"],
                          input=data, capture_output=True, check=True, timeout=15).stdout


def sample(rate, channels, strength):
    return ffmpeg("-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25",
                  "-f", "lavfi", "-i", f"sine=frequency=400:sample_rate={rate}",
                  "-t", "5", "-ac", str(channels), "-af", f"volume={strength}",
                  "-c:a", "aac", "-c:v", "libx264", "-f", "flv")


def pcm(data):
    return array("f", ffmpeg("-f", "flv", "-i", "pipe:0", "-ac", "1", "-f", "f32le", data=data))


def tags(data):
    pos = 13
    while pos < len(data):
        end = pos + 15 + int.from_bytes(data[pos + 1:pos + 4], "big")
        yield data[pos:end]
        pos = end


class Volume(unittest.IsolatedAsyncioTestCase):
    async def convert(self, data, levels):
        with tempfile.TemporaryDirectory() as work:
            relay = Relay("127.0.0.1", "", Path(work))
            stream = asyncio.StreamReader()
            stream.feed_data(data)
            stream.feed_eof()
            out = bytearray(data[:13])

            async def current():
                return levels[min(int(elapsed), len(levels) - 1)]

            relay.audio.requested = current
            elapsed = 0
            with self.assertRaises(asyncio.IncompleteReadError):
                async for tag in relay.tags(stream):
                    elapsed = int.from_bytes(tag[4:7], "big") / 1000
                    out.extend(tag)
            self.assertIsNone(relay.audio.proc)
            self.assertFalse(relay.audio.pending)
            return bytes(out), relay.audio.applied

    async def test_live_changes_copy_pictures_and_timestamps(self):
        data = sample(48000, 2, 1)
        changed, level = await self.convert(data, [100, 200, 100, 50, 150])
        self.assertEqual(level, 150)
        for before, after in zip(tags(data), tags(changed), strict=True):
            self.assertEqual(before[:1] + before[4:11], after[:1] + after[4:11])
            if before[0] != 8 or before[12] == 0:
                self.assertEqual(before, after)
        original, adjusted = pcm(data), pcm(changed)
        self.assertEqual(len(original), len(adjusted))
        for second, factor in enumerate((1, 2, 1, 0.5, 1.5)):
            start = 48000 * second + 18000
            window = slice(start, start + 18000)
            ratio = math.sqrt(sum(v*v for v in adjusted[window]) / sum(v*v for v in original[window]))
            self.assertAlmostEqual(ratio, factor, delta=0.04)

    async def test_loud_mono_peaks_are_limited(self):
        changed, level = await self.convert(sample(44100, 1, 6), [300])
        self.assertEqual(level, 300)
        peak = max(map(abs, pcm(changed)[44100:88200]))
        self.assertGreater(peak, 0.80)
        self.assertLess(peak, 1.0)

    async def test_bypass_at_original_level_and_on_failure(self):
        data = sample(48000, 2, 1)
        with patch.object(audio.AudioGain, "start", side_effect=OSError) as start:
            self.assertEqual(await self.convert(data, [100]), (data, 100))
            start.assert_not_called()
            self.assertEqual(await self.convert(data, [200]), (data, -1))
            start.assert_awaited_once()
        with patch.object(audio.AudioGain, "packet", side_effect=asyncio.TimeoutError):
            self.assertEqual(await self.convert(data, [150]), (data, -1))

    async def test_unknown_audio_and_no_audio(self):
        gain = audio.AudioGain()
        gain.volume = 200
        gain.checked = float("inf")
        self.assertEqual(gain.status(time.monotonic()), 0)
        other = bytes([8]) + bytes(10) + b"\x2f\x01" + bytes(10)
        self.assertEqual(await gain.push(other), [other])
        self.assertEqual(gain.status(time.monotonic()), -1)
        self.assertEqual(gain.status(time.monotonic() + 4), 0)
        self.assertIsNone(gain.proc)

    async def test_reload_only_when_settings_change(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config"
            path.touch()
            gain = audio.AudioGain()
            async def inline(fn):
                return fn()

            with (patch.object(audio, "SETTINGS", path), patch.object(asyncio, "to_thread", inline),
                  patch.object(audio, "saved_volume", side_effect=[150, 200]) as read):
                gain.volume = await gain.requested()
                self.assertEqual(gain.volume, 150)
                gain.checked = 0
                self.assertEqual(await gain.requested(), 150)
                self.assertEqual(read.call_count, 1)
                new = path.with_suffix(".new")
                new.touch()
                new.replace(path)
                gain.checked = 0
                self.assertEqual(await gain.requested(), 200)


class Settings(unittest.TestCase):
    def test_isolated_save_and_pending_changes(self):
        with tempfile.TemporaryDirectory() as name, patch("subprocess.run") as run:
            folder = Path(name)
            for level in (None, True, -1, 0, 49, 101, 301, 100.0, "150", "100; other"):
                self.assertEqual(set_volume({"level": level}, folder, folder)["error"], "invalid")
            run.assert_not_called()
            run.return_value.stdout = b""
            edit = folder / "uci-test/consolelive"
            edit.parent.mkdir()
            edit.write_text("pending")
            self.assertEqual(set_volume({"level": 150}, folder, folder)["error"], "pending")
            edit.unlink()
            with patch.object(audio, "saved_volume", side_effect=[100, 150, 150]):
                self.assertTrue(set_volume({"level": 150}, folder, folder)["ok"])
                self.assertTrue(set_volume({"level": 150}, folder, folder)["ok"])
            self.assertTrue(all(call.args[0][0] == "uci" for call in run.call_args_list))
            self.assertEqual([call.kwargs["input"] for call in run.call_args_list if "input" in call.kwargs],
                             [b"set consolelive.main.volume='150'\ncommit consolelive\n"])


if __name__ == "__main__":
    unittest.main()
