"""Read only authorized Bilibili room messages over the official connection."""
import asyncio
import json
import struct
import time
import zlib

MAX_MESSAGE = 1024 * 1024
HEADER = struct.Struct(">IHHII")


def packet(op, body=b""):
    return HEADER.pack(16 + len(body), 16, 0, op, 1) + body


def packets(raw, *, nested=False):
    """Bilibili's 16-byte big-endian envelope, including compressed batches."""
    if not isinstance(raw, bytes) or len(raw) > MAX_MESSAGE:
        raise ValueError("message size")
    pos = 0
    budget = MAX_MESSAGE
    while pos < len(raw):
        if len(raw) - pos < 16:
            raise ValueError("short packet")
        size, header, version, op, _ = HEADER.unpack_from(raw, pos)
        if header != 16 or size < 16 or pos + size > len(raw):
            raise ValueError("packet size")
        payload = raw[pos+16:pos+size]
        pos += size
        if version == 2:
            if nested:
                raise ValueError("nested compression")
            inflater = zlib.decompressobj()
            unpacked = inflater.decompress(payload, budget + 1)
            if len(unpacked) > budget or not inflater.eof or inflater.unused_data:
                raise ValueError("compressed packet")
            budget -= len(unpacked)
            yield from packets(unpacked, nested=True)
        elif version in (0, 1):
            yield op, payload
        else:
            raise ValueError("unsupported message version")


def parse_bili(data, room_id):
    if not isinstance(data, dict) or data.get("cmd") != "OPEN_LIVEROOM_DM":
        return None
    item = data.get("data")
    if not isinstance(item, dict) or str(item.get("room_id")) != room_id:
        return None
    if isinstance(item.get("msg"), str):
        mid = item.get("msg_id")
        return item["msg"], str(mid)[:128] if mid else None


def bili_end(event, room_id, conn):
    if not isinstance(event, dict) or not isinstance(event.get("data"), dict):
        return None
    kind, details = event.get("cmd"), event["data"]
    if (kind in ("OPEN_LIVEROOM_LIVE_END", "OPEN_PLATFORM_LIVE_END")
            and str(details.get("room_id")) == room_id):
        return "ended"
    if kind == "OPEN_LIVEROOM_INTERACTION_END" and details.get("conn_id") == conn:
        return "connection_ended"


class SourceError(Exception):
    def __init__(self, state):
        super().__init__(state)
        self.state = state


def official_account(work, name):
    from consolelive_platforms import Bilibili, config, Problem, PROFILE
    try:
        values = config()
        settings = values.get(name, {})
        main = values["main"]
        if (not PROFILE.fullmatch(name) or main.get("bili_chat") != "1"
                or main.get("bili_profile") != name or main.get("enabled") != "1"
                or main.get("approved") != "1" or not main.get("publisher")
                or settings.get(".type") != "target" or settings.get("kind") != "bili"):
            raise SourceError("config")
        api = Bilibili(work, name, settings)
        if not api.authorized():
            raise SourceError("login")
        return api
    except Problem as error:
        raise SourceError("config") from error


async def official_bili(work, name, ready, notify):
    from consolelive_platforms import ROOM, Problem, plain, url
    account = await asyncio.to_thread(official_account, work, name)
    from websockets.legacy.client import Connect

    class Direct(Connect):
        def handle_redirect(self, uri):
            raise ValueError("unexpected redirect")

    try:
        session = account.session()
        if not session:
            raise SourceError("login")
        info = await asyncio.to_thread(account.room)
        if info["is_banned"] or not info["is_streaming"]:
            notify("restricted" if info["is_banned"] else "offline")
            return
        room_id = str(info["room_id"])
        data = await asyncio.to_thread(account.api, ROOM + "ws-start", empty_post=True)
        conn = plain(data.get("conn_id"), 512)
        options = data["websocket_info"]
        auth, links = options.get("auth_body"), options.get("wss_link")
        if (not isinstance(auth, str) or not 0 < len(auth) <= 16384
                or not isinstance(links, list) or not links):
            raise SourceError("permission")
        where = links[0]
        server = url(where, ("wss",))
        if (not server.hostname.endswith(".bilibili.com") or server.port not in (443, None)
                or not account.authorized() or account.session() != session):
            raise SourceError("permission")
        async with Direct(where, open_timeout=8, close_timeout=1, max_size=MAX_MESSAGE,
                          max_queue=8, compression=None) as ws:
            await ws.send(packet(7, auth.encode()))
            connected = False
            next_beat = time.monotonic() + 30
            deadline = time.monotonic() + 10
            while True:
                now = time.monotonic()
                if not account.authorized() or account.session() != session:
                    raise SourceError("login")
                if now >= deadline:
                    raise asyncio.TimeoutError()
                if connected and now >= next_beat:
                    current = await asyncio.to_thread(official_account, work, name)
                    if current.expected_room and current.expected_room != room_id:
                        raise SourceError("wrong_room")
                    if current.binding != account.binding or current.session() != session:
                        raise SourceError("login")
                    await ws.send(packet(2))
                    await asyncio.to_thread(account.api, ROOM + "ws-heartbeat",
                                            fields={"conn_id": conn}, as_json=True)
                    next_beat = now + 30
                    continue
                try:
                    raw = await asyncio.wait_for(ws.recv(), min(1.0, min(next_beat, deadline) - now))
                except asyncio.TimeoutError:
                    continue
                for op, body in packets(raw):
                    if op == 8:
                        if json.loads(body).get("code") != 0:
                            raise SourceError("permission")
                        connected = True
                        deadline = time.monotonic() + 75
                        ready()
                    elif connected and op == 3:
                        deadline = time.monotonic() + 75
                    elif connected and op == 5:
                        event = json.loads(body)
                        end = bili_end(event, room_id, conn)
                        if end:
                            notify(end)
                            return
                        parsed = parse_bili(event, room_id)
                        if parsed:
                            if not account.authorized() or account.session() != session:
                                raise SourceError("login")
                            yield parsed
    except Problem as error:
        if error.kind == "wrong_room":
            raise SourceError("wrong_room") from error
        if error.kind == "http" and error.code in (401, 403):
            raise SourceError("permission") from error
        if error.kind in ("oauth", "platform", "response", "address"):
            raise SourceError("login" if error.kind == "oauth" else "permission") from error
        raise
