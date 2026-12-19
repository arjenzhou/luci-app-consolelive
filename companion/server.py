"""Optional, single-owner callback service. Run behind an HTTPS reverse proxy.

Router and device identities have separate bearer secrets. All jobs and callback
data are memory-only. There is no upload, proxy, or endpoint to fetch a URL.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

PENDING = 320
LEASE = 90
RETAIN = 900
MAX_JOBS = 64
WEB_GRANTS = ("oauth", "douyin_web")
ID = re.compile(r"[a-f0-9]{48}|[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}")
SECRET = re.compile(r"[A-Za-z0-9._~-]{32,256}")


class Refused(Exception):
    def __init__(self, status=400):
        self.status = status


def need(ok, status=400):
    if not ok:
        raise Refused(status)


def text(data, key, maximum=256, *, optional=False, ascii_only=True):
    value = data.get(key, "")
    need(isinstance(value, str) and (optional or value) and len(value) <= maximum)
    if value:
        need(value.isprintable())
        if ascii_only:
            need(value.isascii() and " " not in value)
    return value


def push_url(data):
    value = text(data, "push_url", 4096, ascii_only=False)
    parsed = urlsplit(value)
    need(parsed.scheme in ("rtmp", "rtmps") and parsed.hostname and parsed.username is None
         and parsed.path.strip("/") and not parsed.fragment and parsed.port != 0
         and not any(ch.isspace() or ch in "#\\" for ch in value))
    return value


def same(a, b):
    return isinstance(a, str) and isinstance(b, str) and hmac.compare_digest(a.encode(), b.encode())


def finish(job, state, now):
    job["state"] = state
    job.pop("result", None)
    job["expires"] = now + RETAIN


class Jobs:
    # A lock serializes state transitions across worker threads. Do not run
    # multiple processes against this in-memory store.
    def __init__(self, mobile=True):
        self.jobs = {}
        self.mobile = mobile
        self.last_device = self.last_login_client = None
        self._lock = threading.RLock()

    def sweep(self):
        with self._lock:
            now = time.monotonic()
            for uid, job in list(self.jobs.items()):
                if now < job["expires"]:
                    continue
                if job["kind"] == "douyin" and job["state"] in ("claimed", "ready", "live"):
                    finish(job, "closing", now)
                else:
                    del self.jobs[uid]

    def router(self, data):
        with self._lock:
            return self._router(data)

    def _router(self, data):
        self.sweep()
        op, uid = data.get("op"), text(data, "id")
        need(ID.fullmatch(uid))
        job, now = self.jobs.get(uid), time.monotonic()
        response = {"ok": True, "id": uid}
        if op == "device":
            # Presence is not authorization. Only the approved app can
            # acknowledge a specific short-lived account sign-in request.
            need(self.mobile, 503)
            return {**response, "state": "available",
                    "seen": None if self.last_device is None else int(now - self.last_device),
                    "supports_login": self.last_login_client is not None and now - self.last_login_client < 30}
        if op == "open":
            kind = data.get("kind")
            need(kind in (*WEB_GRANTS, "douyin", "device_login", "grant") and not job, 409)
            need(len(self.jobs) < MAX_JOBS, 429)
            job = {"kind": kind, "id": uid, "expires": now + PENDING, "state": "waiting"}
            if kind == "grant":
                job["open_id"] = text(data, "open_id")
                job["biz_code"] = text(data, "biz_code")
            if kind == "douyin":
                need(self.mobile, 503)
                job["details"] = {k: text(data, k, 80, optional=True, ascii_only=False)
                                  for k in ("label", "title", "area")}
            if kind == "device_login":
                need(self.mobile, 503)
                need(not any(j["kind"] == kind and j["state"] == "waiting"
                             for j in self.jobs.values()), 409)
                job["label"] = text(data, "label", 80, optional=True, ascii_only=False)
            self.jobs[uid] = job
        elif not job:
            return {**response, "state": "expired"}
        elif op == "discard":
            need(job["kind"] in (*WEB_GRANTS, "grant", "device_login"))
            del self.jobs[uid]
            return {**response, "state": "ended"}
        elif op == "poll":
            if job["state"] == "ready":
                response["result"] = job["result"]
        elif op in ("keep", "close"):
            need(job["kind"] == "douyin")
            room_id = text(data, "room_id", optional=True)
            if room_id:
                need(job.get("room_id") == room_id, 409)
            if op == "keep":
                need(room_id)
                if job["state"] in ("ready", "live"):
                    job.update(state="live", expires=now + LEASE)
                    job.pop("result", None)
                    response["device_age"] = int(max(0, now - job["device_at"]))
            elif job["state"] == "waiting":
                finish(job, "ended", now)
            elif job["state"] in ("claimed", "ready", "live"):
                finish(job, "closing", now)
        else:
            raise Refused()
        return {**response, "state": job["state"]}

    def oauth(self, query, kind="oauth"):
        with self._lock:
            return self._oauth(query, kind)

    def _oauth(self, query, kind="oauth"):
        self.sweep()
        params = parse_qs(query, keep_blank_values=True, max_num_fields=10)
        need(kind in WEB_GRANTS and all(len(v) == 1 for v in params.values()))
        data = {k: v[0] for k, v in params.items()}
        uid = text(data, "state")
        job = self.jobs.get(uid)
        need(job and job["kind"] == kind and job["state"] == "waiting", 409)
        if "error" in data:
            finish(job, "denied", time.monotonic())
            return
        job.update(state="ready", result={"state": uid, "code": text(data, "code", 1024)})

    def grant(self, data):
        with self._lock:
            return self._grant(data)

    def _grant(self, data):
        self.sweep()
        need(isinstance(data, dict))
        uid = text(data, "third_live_uuid")
        job = self.jobs.get(uid)
        need(job and job["kind"] == "grant", 409)
        need(same(text(data, "open_id"), job["open_id"]), 403)
        need(same(data.get("biz_code", job["biz_code"]), job["biz_code"]), 403)
        token = text(data, "live_token", 2048)
        if job["state"] == "ready":
            need(same(token, job["result"]["live_token"]), 409)
        else:
            job.update(state="ready", result=dict(third_live_uuid=uid, live_token=token,
                                                 open_id=job["open_id"], biz_code=job["biz_code"]))
        return {"ok": True, "code": 0}

    def app(self, data):
        with self._lock:
            return self._app(data)

    def _app(self, data):
        self.sweep()
        need(self.mobile, 403)
        op, now = data.get("op"), time.monotonic()
        self.last_device = now
        if op == "list":
            items = [{"id": j["id"], **j["details"], "seconds": max(0, int(j["expires"] - now))}
                     for j in self.jobs.values() if j["kind"] == "douyin" and j["state"] == "waiting"]
            result = {"ok": True, "jobs": items}
            # Never send sign-in requests through the broadcast queue. An
            # older mobile host would interpret every item as a live request.
            if data.get("can_login") is True:
                self.last_login_client = now
                result["logins"] = [{"id": j["id"], "label": j["label"]}
                                    for j in self.jobs.values()
                                    if j["kind"] == "device_login" and j["state"] == "waiting"]
            return result
        uid = text(data, "id")
        need(ID.fullmatch(uid))
        job = self.jobs.get(uid)
        response = {"ok": True, "id": uid}
        if not job:
            return {**response, "state": "expired"}
        if op == "login_result":
            need(job["kind"] == "device_login", 403)
            need(type(data.get("authorized")) is bool and job["state"] == "waiting", 409)
            if data["authorized"]:
                job.update(state="ready", result={"authorized": True})
            else:
                finish(job, "denied", now)
            return {**response, "state": job["state"]}
        need(job["kind"] == "douyin", 403)
        claim = text(data, "claim")
        need(SECRET.fullmatch(claim))
        if op == "claim" and job["state"] == "waiting":
            need(not any(other["kind"] == "douyin" and other["state"] in
                         ("claimed", "ready", "live", "closing") for other in self.jobs.values()), 409)
            job.update(state="claimed", claim=claim, device_at=now)
        elif op == "reject" and job["state"] == "waiting":
            job["claim"] = claim
            finish(job, "denied", now)
        else:
            need(same(claim, job.get("claim")), 403)
            job["device_at"] = now
            if op == "started":
                room_id = text(data, "room_id")
                if job["state"] == "claimed":
                    job.update(room_id=room_id, state="ready", expires=now + LEASE,
                               result={"room_id": room_id, "push_url": push_url(data)})
                elif job["state"] in ("ready", "live"):
                    need(room_id == job["room_id"], 409)
            elif op == "ended":
                if job.get("room_id"):
                    need(text(data, "room_id") == job["room_id"], 409)
                finish(job, "ended", now)
            elif op == "uncertain":
                need(not job.get("room_id") and job["state"] in ("claimed", "closing", "uncertain"), 409)
                finish(job, "uncertain", now)
            elif op == "reject" and job["state"] == "claimed":
                finish(job, "denied", now)
            else:
                need(op in ("status", "claim", "reject"))
        return {**response, "state": job["state"]}


def callback_page(languages):
    """Select static copy without reflecting any request or authorization data."""
    chosen, best = "en", 0.0
    for item in languages.lower().split(","):
        match = re.fullmatch(r"\s*(en|zh)(?:-[a-z0-9]+)*(?:\s*;\s*q=(0(?:\.\d{0,3})?|1(?:\.0{0,3})?))?\s*", item)
        if match:
            weight = float(match[2] or 1)
            if weight > best:
                chosen, best = match[1], weight
    if chosen == "zh":
        lang = "zh-Hans"
        message = "已收到授权回调，可关闭此页。请回到路由器确认授权状态。"
    else:
        lang = "en"
        message = ("Authorization response received. You can close this page. "
                   "Return to the router to check authorization status.")
    return (f'<!doctype html><html lang="{lang}"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>ConsoleLive</title><p>{message}</p></html>')


class Handler(BaseHTTPRequestHandler):
    server_version = "ConsoleLive"
    sys_version = ""

    def log_message(self, *args):
        # OAuth return URLs contain a single-use authorization code.
        pass

    def reply(self, status, data, *, html=False):
        payload = (data if html else json.dumps(data, separators=(",", ":"))).encode()
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store, private")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path in ("/bili/done", "/douyin/done"):
            self.reply(200, callback_page(self.headers.get("Accept-Language", "")), html=True)
            return
        try:
            parsed = urlsplit(self.path)
            paths = {"/bili/oauth": "oauth", "/douyin/oauth": "douyin_web"}
            need(parsed.path in paths and not parsed.netloc and not parsed.scheme and not parsed.fragment, 404)
            self.server.jobs.oauth(parsed.query, paths[parsed.path])
        except (ValueError, Refused):
            self.reply(400, {"ok": False})
        else:
            # Avoid keeping the code in the address bar and never link elsewhere.
            self.send_response(303)
            self.send_header("Location", parsed.path.replace("/oauth", "/done"))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", "0")
            self.end_headers()

    def authorize(self, key):
        token = self.server.auth.get(key)
        need(token and same(self.headers.get("Authorization"), "Bearer " + token), 403)

    def post(self):
        path = self.path
        need(path in ("/v1/router", "/v1/app", "/v1/grant", "/bili/live"), 404)
        if path != "/bili/live":
            self.authorize(path)
        need(self.headers.get_content_type() == "application/json", 415)
        size = int(self.headers.get("Content-Length", "0"))
        need(0 < size <= 16384 and not self.headers.get("Transfer-Encoding"), 413)
        raw = self.rfile.read(size)
        need(len(raw) == size)
        if path == "/bili/live":
            secret = self.server.auth.get(path)
            need(secret and same(self.headers.get("x-bilibili-signature"),
                                 hashlib.sha1(secret.encode() + raw).hexdigest()), 403)
        body = json.loads(raw)
        need(isinstance(body, dict))
        if path == "/v1/router":
            return self.server.jobs.router(body)
        if path == "/v1/app":
            return self.server.jobs.app(body)
        if path == "/v1/grant":
            return self.server.jobs.grant(body)
        data = body.get("content", body)
        if body.get("event") == "verify_webhooks":
            need(isinstance(data, dict) and type(data.get("data")) is int)
            return {"data": data["data"]}
        return self.server.jobs.grant(data)

    def do_POST(self):
        try:
            result = self.post()
        except Refused as err:
            self.reply(err.status, {"ok": False})
        except (ValueError, TypeError, RecursionError):
            self.reply(400, {"ok": False})
        else:
            self.reply(200, result)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def get_request(self):
        sock, peer = super().get_request()
        sock.settimeout(4)
        return sock, peer

    def service_actions(self):
        self.jobs.sweep()

    def handle_error(self, request, address):
        # Do not log request bodies or callback values on disconnect.
        pass


def main():
    auth = {"/v1/router": os.getenv("ROUTER_KEY"), "/v1/app": os.getenv("APP_KEY"),
            "/v1/grant": os.getenv("GRANT_KEY"), "/bili/live": os.getenv("BILI_SECRET")}
    keys = [v for v in auth.values() if v]
    if (not auth["/v1/router"] or len(set(keys)) != len(keys)
            or any(v and not SECRET.fullmatch(v) for k, v in auth.items() if k.startswith("/v1/"))):
        raise SystemExit("Use independent random keys. ROUTER_KEY is required.")
    with Server(("127.0.0.1", int(os.getenv("PORT", "17866"))), Handler) as server:
        server.jobs, server.auth = Jobs(bool(auth["/v1/app"])), auth
        server.serve_forever()


if __name__ == "__main__":
    main()
