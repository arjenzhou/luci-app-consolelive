"""Offline protocol checks for the local PS5 broadcast chat display endpoint."""
import asyncio
from pathlib import Path
import sys
import unittest

LIBEXEC = Path(__file__).resolve().parents[1] / "root/usr/libexec"
sys.dont_write_bytecode = True
sys.path[:0] = [str(LIBEXEC)]
from consolelive_irc import LocalIrc, clean_text, parse_line


async def read_until(reader, marker, timeout=2):
    lines = []
    while True:
        raw = await asyncio.wait_for(reader.readline(), timeout)
        if not raw:
            return lines
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        lines.append(line)
        if marker in line:
            return lines


class ParseChecks(unittest.TestCase):
    def test_parse_and_text_sanitizing(self):
        self.assertEqual(parse_line("CAP REQ :twitch.tv/tags twitch.tv/commands"),
                         ("CAP", ["REQ"], "twitch.tv/tags twitch.tv/commands"))
        self.assertEqual(parse_line("PING :tmi.twitch.tv"), ("PING", [], "tmi.twitch.tv"))
        self.assertEqual(parse_line("JOIN #room"), ("JOIN", ["#room"], None))
        self.assertEqual(parse_line(""), ("", [], None))
        self.assertEqual(clean_text("a\r\nb\x00c"), "a b c")
        self.assertEqual(len(clean_text("x" * 500)), 300)
        self.assertEqual(clean_text(None), "")
        self.assertEqual(clean_text(" \r\n "), "")


class LocalIrcChecks(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.changes = []
        self.irc = LocalIrc(lambda state, clients: self.changes.append((state, clients)))
        await self.irc.start("127.0.0.1", 0)
        self.port = self.irc.server.sockets[0].getsockname()[1]
        self.addAsyncCleanup(self.irc.close)

    async def test_only_the_configured_console_can_join(self):
        self.irc.peer = "127.0.0.2"
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        try:
            self.assertEqual(await asyncio.wait_for(reader.read(), 2), b"")
            self.assertEqual(self.irc.count(), 0)
            self.assertEqual(self.irc.publish("not for this client"), 0)
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_ps5_handshake_and_message_push(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        try:
            writer.write(b"CAP REQ :twitch.tv/tags twitch.tv/commands\r\n"
                         b"PASS oauth:local-secret-token\r\n"
                         b"NICK ps5\r\n"
                         b"JOIN #myroom\r\n")
            await writer.drain()
            lines = await read_until(reader, "ROOMSTATE #myroom")
            joined = await read_until(reader, "USERSTATE #myroom")
            output = "\n".join(lines + joined)
            self.assertIn("CAP * ACK :twitch.tv/tags twitch.tv/commands", output)
            self.assertIn(" 001 ps5 :Welcome", output)
            self.assertIn("JOIN #myroom", output)
            self.assertIn(" 353 ps5 = #myroom :ps5", output)
            self.assertIn(" 366 ps5 #myroom", output)
            self.assertFalse(any("local-secret-token" in line for line in lines + joined))
            self.assertEqual(self.irc.count(), 1)
            self.assertEqual(self.irc.publish("你\n好"), 1)
            line = (await asyncio.wait_for(reader.readline(), 2)).decode("utf-8")
            self.assertIn("PRIVMSG #myroom :你 好", line)
            self.assertIn("display-name=", line)
            self.assertNotIn("local-secret-token", line)
            self.assertIn("display-name=Viewer;", line)
            self.assertEqual(self.irc.publish("你好", "春 风;bad=1!@\\\r\n"), 1)
            sample = (await asyncio.wait_for(reader.readline(), 2)).decode("utf-8")
            self.assertIn(r"display-name=春\s风\:bad=1!@\\;", sample)
            self.assertIn(" :春风bad1!viewer@", sample)
            self.assertTrue(sample.endswith("PRIVMSG #myroom :你好\r\n"))
            self.assertEqual(sample.count("\n"), 1)
            writer.write(b"PING :tmi.twitch.tv\r\n")
            await writer.drain()
            pong = (await asyncio.wait_for(reader.readline(), 2)).decode("utf-8")
            self.assertIn("PONG", pong)
        finally:
            writer.close()
            await writer.wait_closed()
        for _ in range(20):
            if self.irc.count() == 0:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(self.irc.count(), 0)

    async def test_only_joined_clients_receive_clean_messages(self):
        self.assertEqual(self.irc.publish("ignored"), 0)
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        try:
            writer.write(b"NICK early\r\n")
            await writer.drain()
            await read_until(reader, "GLOBALUSERSTATE")
            self.assertEqual(self.irc.publish("before join"), 0)
            writer.write(b"JOIN #room\r\n")
            await writer.drain()
            await read_until(reader, "USERSTATE #room")
            self.assertEqual(self.irc.publish(" \r\n "), 0)
            self.assertEqual(self.irc.publish("a\r\nb"), 1)
            line = (await asyncio.wait_for(reader.readline(), 2)).decode("utf-8")
            self.assertIn("PRIVMSG #room :a b", line)
            writer.write(b"QUIT\r\n")
            await writer.drain()
            self.assertIn("Closing Link", (await reader.readline()).decode())
        finally:
            writer.close()
            await writer.wait_closed()
        self.assertEqual(self.irc.clients, set())


if __name__ == "__main__":
    unittest.main()
