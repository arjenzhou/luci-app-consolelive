"""Bilibili Web OAuth and Open Live projects, with separate credentials and commands."""
import asyncio
import hashlib
import hmac
import http.client
import json
import re
import secrets
import struct
import time
import uuid
import zlib
from urllib.parse import parse_qs, urlencode, urlsplit

from common import Refused, ascii_field, check, number

JSON = "application/json"
FORM = "application/x-www-form-urlencoded"
ROOM = "/arcopen/fn/live/room/"
HEADER = struct.Struct(">IHHII")
MAX = 1024 * 1024


def https(host, path, body, headers):
    connection = http.client.HTTPSConnection(host, timeout=6)
    try:
        connection.request("GET" if body is None else "POST", path, body=body, headers=headers)
        reply = connection.getresponse()
        check(reply.status == 200, "permission" if reply.status in (401, 403) else "upstream")
        raw = reply.read(262145)
        check(len(raw) <= 262144, "upstream")
        payload = json.loads(raw)
        check(isinstance(payload, dict) and type(payload.get("code")) is int
              and payload["code"] == 0, "permission")
        result = payload.get("data")
        if host == "live-open.biliapi.com" and result is None and path in ("/v2/app/heartbeat", "/v2/app/end"):
            return {}
        check(isinstance(result, dict), "upstream")
        return result
    finally:
        connection.close()


def weburl(link, scheme="https"):
    ascii_field(link, 4096)
    check("\\" not in link and "#" not in link)
    url = urlsplit(link)
    check(url.scheme == scheme and url.hostname and url.username is None and url.port in (None, 443)
          and re.fullmatch(r"[A-Za-z0-9.-]+(?::443)?", url.netloc) and url.path.startswith("/"))
    return url


def signed(client, secret, body, version):
    headers = {
        "x-bili-accesskeyid": client,
        "x-bili-content-md5": hashlib.md5(body or b"", usedforsecurity=False).hexdigest(),
        "x-bili-signature-method": "HMAC-SHA256",
        "x-bili-signature-nonce": str(uuid.uuid4()),
        "x-bili-signature-version": version,
        "x-bili-timestamp": str(int(time.time()))
    }
    canonical = "\n".join(k + ":" + headers[k] for k in sorted(headers))
    sig = hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    headers.update({"Authorization": sig, "Content-Type": JSON, "Accept": JSON})
    return headers


class Grant:
    def __init__(self, fields):
        self.client = ascii_field(fields.get("client"), 128)
        self.secret = ascii_field(fields.get("secret"), 512)
        self.room = number(fields.get("room"))
        self.redirect = fields.get("redirect")
        weburl(self.redirect)
        check("?" not in self.redirect)
        self.form = fields.get("encoding", "form") == "form"
        self.state = secrets.token_urlsafe(32)
        self.pending = time.monotonic() + 300
        self.token = None
        self.expires = 0

    def login(self):
        query = urlencode({"client_id": self.client, "gourl": self.redirect, "state": self.state})
        return "https://account.bilibili.com/pc/account-pc/auth/oauth?" + query

    def callback(self, link):
        parts = weburl(link)
        params = parse_qs(parts.query, keep_blank_values=True, max_num_fields=8)
        check(self.state and time.monotonic() < self.pending and link.partition("?")[0] == self.redirect
              and "error" not in params and all(len(v) == 1 for v in params.values())
              and secrets.compare_digest(ascii_field(params.get("state", [""])[0], 128), self.state),
              "callback")
        code = ascii_field(params.get("code", [""])[0], 1024)
        self.state = None
        return code

    def exchange(self, code):
        query = urlencode({"client_id": self.client, "client_secret": self.secret,
                           "grant_type": "authorization_code", "code": code})
        result = https("api.bilibili.com", "/x/account-oauth2/v1/token?" + query, b"",
                       {"Accept": JSON, "Content-Type": FORM})
        token = ascii_field(result.get("access_token"), 2048)
        ttl = result.get("expires_in")
        check(type(ttl) is int and ttl > 0, "permission")
        expires = ttl if ttl >= 365 * 86400 else time.time() + ttl
        check(expires > time.time(), "expired")
        self.token, self.expires = token, expires

    def valid(self):
        check(self.token and self.expires > time.time(), "expired")

    def api(self, path, values=None):
        self.valid()
        check(path in ("info", "ws-start", "ws-heartbeat"))
        body = None if path == "info" else b""
        content_type = JSON
        if values is not None:
            if self.form:
                content_type = FORM
                body = urlencode(values).encode()
            else:
                body = json.dumps(values, separators=(",", ":")).encode()
        headers = signed(self.client, self.secret, body, "2.0")
        headers.update({"Content-Type": content_type, "Access-Token": self.token})
        return https("member.bilibili.com", ROOM + path, body, headers)

    def verify_room(self):
        info = self.api("info")
        check(str(info.get("room_id")) == self.room, "wrong_room")
        check(info.get("is_banned") is False and info.get("is_streaming") is True, "offline")

    def begin(self):
        self.verify_room()
        ticket = self.api("ws-start")
        conn = ascii_field(ticket.get("conn_id"), 512)
        info = ticket["websocket_info"]
        auth, urls = info.get("auth_body"), info.get("wss_link")
        check(isinstance(auth, str) and 0 < len(auth) <= 16384 and isinstance(urls, list)
              and urls and weburl(urls[0], "wss").hostname.endswith(".bilibili.com"), "permission")
        return conn, auth.encode(), urls[0]


    def heartbeat(self, conn):
        self.api("ws-heartbeat", {"conn_id": conn})
        self.verify_room()


class Project:
    """One authorized Open Live project. Starting a project never starts a broadcast."""
    def __init__(self, fields):
        self.app = int(number(fields.get("app_id")))
        check(self.app <= 2**63-1)
        self.key = ascii_field(fields.get("access_key"), 128)
        self.secret = ascii_field(fields.get("access_secret"), 512)
        self.code = ascii_field(fields.get("identity"), 256)
        self.room = number(fields.get("room"))
        self.conn = None
        self.deadline = time.monotonic() + 4 * 3600

    def valid(self):
        check(time.monotonic() < self.deadline, "expired")

    def api(self, operation, values):
        check(operation in ("start", "heartbeat", "end"))
        payload = json.dumps(values, separators=(",", ":")).encode()
        return https("live-open.biliapi.com", "/v2/app/" + operation, payload,
                     signed(self.key, self.secret, payload, "1.0"))

    def begin(self):
        self.valid()
        check(self.code is not None and self.conn is None, "expired")
        code, self.code = self.code, None
        info = self.api("start", {"app_id": self.app, "code": code})
        self.conn = ascii_field(info["game_info"]["game_id"], 512)
        check(str(info["anchor_info"]["room_id"]) == self.room, "wrong_room")
        ticket = info["websocket_info"]
        auth, urls = ticket.get("auth_body"), ticket.get("wss_link")
        check(isinstance(auth, str) and 0 < len(auth) <= 16384 and isinstance(urls, list)
              and 0 < len(urls) <= 32, "upstream")
        allowed = []
        for url in urls[:3]:
            try:
                parts = weburl(url, "wss")
                if parts.hostname.endswith((".bilibili.com", ".biliapi.com")) and url not in allowed:
                    allowed.append(url)
            except (Refused, ValueError):
                continue
        check(allowed, "permission")
        return self.conn, auth.encode(), allowed

    def heartbeat(self, conn):
        check(conn and conn == self.conn, "expired")
        self.api("heartbeat", {"game_id": conn})

    def end(self):
        conn, self.conn = self.conn, None
        try:
            if conn is not None:
                self.api("end", {"app_id": self.app, "game_id": conn})
        finally:
            self.key = self.secret = self.code = None


def packet(op, body=b""):
    return HEADER.pack(16 + len(body), 16, 0, op, 1) + body


def packets(raw, nested=False):
    check(isinstance(raw, bytes) and 16 <= len(raw) <= MAX, "upstream")
    pos, budget = 0, MAX
    while pos < len(raw):
        check(len(raw) - pos >= 16, "upstream")
        length, offset, version, op, _ = HEADER.unpack_from(raw, pos)
        check(offset == 16 and 16 <= length <= len(raw) - pos, "upstream")
        payload = raw[pos + 16:pos + length]
        pos += length
        if version == 2:
            check(not nested, "upstream")
            decoder = zlib.decompressobj()
            block = decoder.decompress(payload, budget + 1)
            budget -= len(block)
            check(budget >= 0 and decoder.eof and not decoder.unused_data, "upstream")
            yield from packets(block, True)
        else:
            check(version in (0, 1), "upstream")
            yield op, payload


def comment(event, room, conn, project=False):
    kind, data = event.get("cmd"), event.get("data")
    if not isinstance(data, dict):
        return None
    if project:
        if kind == "LIVE_OPEN_PLATFORM_INTERACTION_END" and data.get("game_id") == conn:
            raise Refused("ended")
        if str(data.get("room_id")) != room:
            return None
        if kind == "LIVE_OPEN_PLATFORM_LIVE_END":
            raise Refused("ended")
        if (kind == "LIVE_OPEN_PLATFORM_DM" and data.get("dm_type", 0) == 0
                and isinstance(data.get("msg"), str)):
            mid = data.get("msg_id")
            return data["msg"], str(mid)[:128] if mid else ""
        return None
    if kind == "OPEN_LIVEROOM_INTERACTION_END" and data.get("conn_id") == conn:
        raise Refused("ended")
    if str(data.get("room_id")) != room:
        return None
    if kind in ("OPEN_LIVEROOM_LIVE_END", "OPEN_PLATFORM_LIVE_END"):
        raise Refused("ended")
    if kind == "OPEN_LIVEROOM_DM" and isinstance(data.get("msg"), str):
        mid = data.get("msg_id")
        return data["msg"], str(mid)[:128] if mid else ""


def direct(where):
    from websockets.legacy.client import Connect

    class NoRedirect(Connect):
        def handle_redirect(self, uri):
            raise Refused("permission")

    return NoRedirect(where, open_timeout=8, close_timeout=1, max_size=MAX, max_queue=8,
                      compression=None, ping_interval=None)


async def listen(grant, code, notify, publish):
    project = isinstance(grant, Project)
    if not project:
        await asyncio.to_thread(grant.exchange, code)
    start = asyncio.create_task(asyncio.to_thread(grant.begin))
    try:
        conn, auth, where = await asyncio.shield(start)
    except asyncio.CancelledError:
        # Retrieve the exact game_id even if Stop was pressed during the HTTPS call.
        # The caller then closes that project in its finalizer.
        await asyncio.gather(start, return_exceptions=True)
        raise
    urls = where if project else [where]
    for i, url in enumerate(urls):
        connected = False
        try:
            async with direct(url) as ws:
                connected = True
                await receive(ws, grant, conn, auth, notify, publish)
                return
        except (OSError, asyncio.TimeoutError):
            if connected or i + 1 == len(urls):
                raise


async def receive(ws, grant, conn, auth, notify, publish):
    project = isinstance(grant, Project)
    interval = 20 if project else 30
    grant.valid()
    await ws.send(packet(7, auth))
    live = False
    deadline, beat = time.monotonic() + 10, time.monotonic() + interval
    while True:
        grant.valid()
        now = time.monotonic()
        check(now < deadline, "timeout")
        if live and now >= beat:
            await ws.send(packet(2))
            await asyncio.to_thread(grant.heartbeat, conn)
            beat = now + interval
            continue
        try:
            raw = await asyncio.wait_for(ws.recv(), min(1, max(.05, beat-now)))
        except asyncio.TimeoutError:
            continue
        for op, payload in packets(raw):
            grant.valid()
            if op == 8:
                result = json.loads(payload)
                check(not live and type(result.get("code")) is int and result["code"] == 0, "permission")
                live = True
                deadline = time.monotonic() + 2*interval + 15
                notify("live")
            elif live and op == 3:
                deadline = time.monotonic() + 2*interval + 15
            elif live and op == 5:
                item = comment(json.loads(payload), grant.room, conn, project)
                if item:
                    publish(*item)
