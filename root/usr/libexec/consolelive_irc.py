"""Local IRCv3 endpoint for the configured PS5 broadcast overlay.

Only the configured PS5 source reaches this listener through the firewall
redirect. Authentication lines sent by the console are ignored and never
logged or stored. The bridge only pushes authorized danmaku text to the
console display and never connects to a third-party chat service.
"""
import asyncio
import secrets
import time

MAX_LINE = 8192
MAX_BUFFER = 65536
MAX_TEXT = 300
CAPABILITIES = ("twitch.tv/tags", "twitch.tv/commands", "twitch.tv/membership")


def clean_text(value):
    if not isinstance(value, str):
        return ""
    text = "".join(ch if ch.isprintable() else " " for ch in value[:1200])
    return " ".join(text.split())[:MAX_TEXT]


def escape_tag(value):
    return (str(value).replace("\\", "\\\\").replace(";", "\\:")
            .replace(" ", "\\s").replace("\r", "").replace("\n", ""))


def parse_line(line):
    if line.startswith("@"):
        _, _, line = line.partition(" ")
    if line.startswith(":"):
        _, _, line = line.partition(" ")
    line = line.rstrip("\r\n")
    if not line:
        return "", [], None
    command, _, rest = line.partition(" ")
    rest = rest.lstrip(" ")
    if rest.startswith(":"):
        return command.upper(), [], rest[1:]
    if " :" in rest:
        head, trailing = rest.split(" :", 1)
        return command.upper(), head.split() if head else [], trailing
    return command.upper(), rest.split() if rest else [], None


class Client:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.nick = "viewer"
        self.channel = None
        self.joined = False
        self.welcomed = False
        self.closed = False

    def send(self, line):
        if self.closed:
            return
        data = (line + "\r\n").encode("utf-8", "replace")
        try:
            transport = getattr(self.writer, "transport", None)
            if transport is not None and transport.get_write_buffer_size() > MAX_BUFFER:
                self.close()
                return
            self.writer.write(data)
        except (OSError, RuntimeError):
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.joined = False
        try:
            self.writer.close()
        except (OSError, RuntimeError):
            pass


class LocalIrc:
    """Minimal IRCv3 server for the PS5 system broadcast comment overlay."""

    def __init__(self, on_change=None, *, peer=None):
        self.server = None
        self.clients = set()
        self.on_change = on_change
        self.peer = peer

    def count(self):
        return sum(1 for client in self.clients if client.joined and not client.closed)

    def notify(self):
        if not self.on_change:
            return
        try:
            self.on_change("ready" if self.server is not None else "off", self.count())
        except OSError:
            pass

    async def start(self, host, port=6667):
        self.server = await asyncio.start_server(self._accept, host, port, limit=MAX_LINE)
        self.notify()
        return self

    async def close(self):
        server, self.server = self.server, None
        if server is not None:
            server.close()
            try:
                await server.wait_closed()
            except OSError:
                pass
        for client in list(self.clients):
            client.close()
        self.clients.clear()
        self.notify()

    async def _accept(self, reader, writer):
        address = writer.get_extra_info("peername")
        if self.peer is not None and (not address or address[0] != self.peer):
            writer.close()
            return
        client = Client(reader, writer)
        self.clients.add(client)
        self.notify()
        try:
            while not client.closed:
                try:
                    raw = await asyncio.wait_for(reader.readline(), 60)
                except asyncio.TimeoutError:
                    client.send("PING :tmi.twitch.tv")
                    continue
                except (OSError, ValueError):
                    break
                if not raw or len(raw) > MAX_LINE:
                    break
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if not self._dispatch(client, line):
                    break
        finally:
            client.close()
            self.clients.discard(client)
            try:
                await writer.wait_closed()
            except (OSError, RuntimeError):
                pass
            self.notify()

    def _dispatch(self, client, line):
        command, args, trailing = parse_line(line)
        if not command:
            return True
        if command == "CAP":
            sub = args[0].upper() if args else ""
            if sub == "REQ":
                requested = trailing if trailing is not None else " ".join(args[1:])
                supported = [cap for cap in requested.split() if cap in CAPABILITIES]
                if supported:
                    client.send(":tmi.twitch.tv CAP * ACK :" + " ".join(supported))
            elif sub == "LS":
                client.send(":tmi.twitch.tv CAP * LS :twitch.tv/tags twitch.tv/commands")
            elif sub == "LIST":
                client.send(":tmi.twitch.tv CAP * ACK :twitch.tv/tags twitch.tv/commands")
            return True
        if command == "PASS":
            # The console sends its linked OAuth token on this local socket.
            # Ignore it completely: never log, forward or persist it.
            return True
        if command == "NICK":
            nick = trailing if trailing is not None else (args[0] if args else "")
            if nick:
                clean = "".join(ch for ch in nick if ch.isalnum() or ch in "_-")[:32]
                if clean:
                    client.nick = clean
            if not client.welcomed:
                self._welcome(client)
            return True
        if command == "JOIN":
            target = trailing if trailing is not None else (args[0] if args else "")
            channel = target.split(",")[0].strip() if target else ""
            if channel and not channel.startswith("#"):
                channel = "#" + channel
            if (channel and len(channel) <= 128
                    and all(ch.isalnum() or ch in "#_-" for ch in channel)):
                client.channel = channel
                client.joined = True
                self._joined(client)
                self.notify()
            return True
        if command == "PART":
            client.joined = False
            if client.channel:
                client.send(":%s!%s@%s.tmi.twitch.tv PART %s" %
                            (client.nick, client.nick, client.nick, client.channel))
            client.channel = None
            self.notify()
            return True
        if command == "PING":
            token = trailing if trailing is not None else " ".join(args)
            client.send(":tmi.twitch.tv PONG tmi.twitch.tv :" + (token or "tmi.twitch.tv"))
            return True
        if command == "QUIT":
            client.send(":tmi.twitch.tv ERROR :Closing Link: " + client.nick)
            return False
        # PONG and any client chat/state commands are intentionally ignored.
        return True

    def _welcome(self, client):
        nick = client.nick
        client.welcomed = True
        now = str(int(time.time() * 1000))
        for line in (
            ":tmi.twitch.tv 001 %s :Welcome, GLHF!" % nick,
            ":tmi.twitch.tv 002 %s :Your host is tmi.twitch.tv" % nick,
            ":tmi.twitch.tv 003 %s :This server is rather new" % nick,
            ":tmi.twitch.tv 004 %s :-" % nick,
            ":tmi.twitch.tv 375 %s :-" % nick,
            ":tmi.twitch.tv 372 %s :You are in a maze of twisty passages, all alike." % nick,
            ":tmi.twitch.tv 376 %s :>" % nick,
        ):
            client.send(line)
        client.send("@badges=;color=;display-name=" + escape_tag(nick) +
                    ";emotes=;id=;mod=0;room-id=0;subscriber=0;tmi-sent-ts=" + now +
                    ";turbo=0;user-id=0;user-type= :tmi.twitch.tv GLOBALUSERSTATE")

    def _joined(self, client):
        nick, channel = client.nick, client.channel
        now = str(int(time.time() * 1000))
        client.send(":%s!%s@%s.tmi.twitch.tv JOIN %s" % (nick, nick, nick, channel))
        client.send(":tmi.twitch.tv 353 %s = %s :%s" % (nick, channel, nick))
        client.send(":tmi.twitch.tv 366 %s %s :End of /NAMES list" % (nick, channel))
        client.send("@emote-only=0;followers-only=-1;r9k=0;rituals=0;room-id=0;"
                    "slow=0;subs-only=0 :tmi.twitch.tv ROOMSTATE " + channel)
        client.send("@badges=;color=;display-name=" + escape_tag(nick) +
                    ";emotes=;id=;mod=0;room-id=0;subscriber=0;tmi-sent-ts=" + now +
                    ";turbo=0;user-id=0;user-type= :tmi.twitch.tv USERSTATE " + channel)

    def publish(self, text, display_name=""):
        clean = clean_text(text)
        if not clean:
            return 0
        now = str(int(time.time() * 1000))
        ident = secrets.token_hex(8)
        name = clean_text(display_name)[:32]
        # Some clients read the nickname instead of the IRCv3 display tag.
        # Never let the sender supply prefix separators, commands or an ID.
        nick = "".join(c for c in name if c.isalnum() or c in "_-") or "viewer"
        tags = ";".join((
            "badges=", "color=#1E90FF", "display-name=" + escape_tag(name or "Viewer"),
            "emotes=", "id=" + ident, "mod=0", "room-id=0", "subscriber=0",
            "tmi-sent-ts=" + now, "turbo=0", "user-id=0", "user-type=",
        ))
        count = 0
        for client in list(self.clients):
            if not client.joined or client.closed or not client.channel:
                continue
            client.send("@%s :%s!viewer@viewer.tmi.twitch.tv PRIVMSG %s :%s" %
                        (tags, nick, client.channel, clean))
            if not client.closed:
                count += 1
        return count
