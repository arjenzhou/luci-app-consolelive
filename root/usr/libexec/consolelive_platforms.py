"""Official Bilibili OAuth and live APIs, plus the optional device callback service.

All networking here is synchronous. The media and chat loops call it in worker
threads. Neither remote error messages nor complete URLs belong in status/logs.
"""
import fcntl
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
import urllib.error
from urllib.parse import parse_qs, urlencode, urlsplit
import urllib.request
import uuid

ROOM = "/arcopen/fn/live/room/"
LIVE = "/liveopen/fn/live/thirdPartyLive/"
MEMBER = "https://member.bilibili.com"
OAUTH = "https://api.bilibili.com/x/account-oauth2/v1/"
FORM = "application/x-www-form-urlencoded"
JSON = "application/json"
MAX_RESPONSE = 256 * 1024
PROFILE = re.compile(r"[a-zA-Z0-9_]{1,48}\Z")


class Problem(Exception):
    """Stable public category, with an optional numeric platform error."""
    def __init__(self, kind, code=None):
        super().__init__(kind)
        self.kind = kind
        self.code = code if type(code) is int and abs(code) < 2**31 else None


def config():
    try:
        result = subprocess.run(["ubus", "call", "uci", "get", '{"config":"consolelive"}'],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                check=True, timeout=3)
        values = json.loads(result.stdout)["values"]
        if not isinstance(values, dict) or "main" not in values:
            raise ValueError()
        return values
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError):
        raise Problem("uci") from None


def compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def atomic(path, value):
    tmp = path.with_name(path.name + "." + secrets.token_hex(5))
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(value)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def plain(value, limit=2048, error="response"):
    if (not isinstance(value, str) or not 0 < len(value) <= limit or not value.isascii()
            or not value.isprintable() or " " in value):
        raise Problem(error)
    return value


def url(value, schemes, *, where="address"):
    try:
        if (not isinstance(value, str) or len(value) > 4096 or "\\" in value or "#" in value
                or any(c.isspace() or not c.isprintable() for c in value)):
            raise ValueError()
        parts = urlsplit(value)
        if (parts.scheme not in schemes or not parts.hostname or parts.username is not None
                or parts.port == 0 or parts.netloc.endswith(":")):
            raise ValueError()
        return parts
    except (ValueError, UnicodeError):
        raise Problem(where) from None


def destination(address, key=""):
    if key:
        if not isinstance(key, str) or not isinstance(address, str) or "?" in address:
            raise Problem("address")
        address = address.rstrip("/") + "/" + key.lstrip("/")
    parts = url(address, ("rtmp", "rtmps"))
    if not parts.path.strip("/") or not address.startswith(("rtmp://", "rtmps://")):
        raise Problem("address")
    return address


def bili_link(value):
    host = url(value, ("https",), where="response").hostname
    if host != "bilibili.com" and not host.endswith(".bilibili.com"):
        raise Problem("response")
    return value


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(location, headers, body=None):
    try:
        req = urllib.request.Request(location, data=body, headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(req, timeout=6) as response:
            data = response.read(MAX_RESPONSE + 1)
        if len(data) > MAX_RESPONSE:
            raise Problem("response")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise Problem("response")
        return result
    except urllib.error.HTTPError as exc:
        exc.close()
        raise Problem("http", exc.code) from None
    except (OSError, urllib.error.URLError, http.client.HTTPException):
        raise Problem("network") from None
    except (TypeError, ValueError, RecursionError):
        raise Problem("response") from None


def bili_data(response, error="platform"):
    if type(response.get("code")) is not int:
        raise Problem("response")
    if response.get("code") != 0:
        raise Problem(error, response.get("code"))
    data = response.get("data")
    if not isinstance(data, dict):
        raise Problem("response")
    return data


def signed_headers(client, secret, token, body, content_type=JSON):
    signed = {
        "x-bili-accesskeyid": client,
        "x-bili-content-md5": hashlib.md5(body or b"", usedforsecurity=False).hexdigest(),
        "x-bili-signature-method": "HMAC-SHA256",
        "x-bili-signature-nonce": str(uuid.uuid4()),
        "x-bili-signature-version": "2.0",
        "x-bili-timestamp": str(int(time.time()))
    }
    canonical = "\n".join(k + ":" + signed[k] for k in sorted(signed))
    signature = hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    return {**signed, "Authorization": signature, "Accept": JSON, "Content-Type": content_type,
            "Access-Token": token}


class WebAccount:
    """Grant bound to one application and callback. No secrets in UI status."""
    refresh_after_expiry = False

    def __init__(self, path, client, secret, redirect):
        self.client = plain(client, 128, "config")
        self.secret = plain(secret, 512, "config")
        self.redirect = redirect
        parts = url(self.redirect, ("https",), where="config")
        if parts.query or "?" in self.redirect or not parts.path:
            raise Problem("config")
        self.path = path
        self.binding = hashlib.sha256(compact([self.client, self.secret, self.redirect]).encode()).hexdigest()

    def callback(self, value, state):
        if isinstance(value, str):
            parts = url(value, ("https",), where="callback")
            if parts._replace(query="").geturl() != self.redirect:
                raise Problem("callback")
            try:
                params = parse_qs(parts.query, max_num_fields=8, keep_blank_values=True)
            except ValueError:
                raise Problem("callback") from None
            if any(len(v) != 1 for v in params.values()):
                raise Problem("callback")
            value = {k: v[0] for k, v in params.items()}
        if (not isinstance(value, dict)
                or not secrets.compare_digest(plain(value.get("state"), 128, "callback"), state)):
            raise Problem("callback")
        if "error" in value:
            raise Problem("denied")
        return plain(value.get("code"), 1024, "callback")

    def _stored(self):
        try:
            result = json.loads(self.path.read_text())
            if (result.get("binding") == self.binding
                    and type(result.get("expires")) is int
                    and all(isinstance(result.get(k), str) and result[k]
                            for k in ("session", "access_token", "refresh_token"))):
                return result
        except (OSError, ValueError, AttributeError):
            pass
        return {}

    def authorized(self):
        data = self._stored()
        return bool(data.get("access_token")) and data.get("expires", 0) > time.time()

    def session(self):
        return self._stored().get("session")

    def refresh_if_due(self):
        remaining = self._stored().get("expires", 0) - time.time()
        if 0 < remaining < 600:
            self.token()

    def identify(self):
        """Cache a verified display name alongside the matching runtime grant."""
        session = self.session()
        if not session:
            raise Problem("oauth")
        try:
            name = self.identity()
        except Problem as err:
            if err.kind == "changed":
                # Never keep a grant that resolved to another subject. A
                # concurrent re-login may already have installed a newer one.
                with self.path.with_suffix(".lock").open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    if self.session() == session:
                        self.path.unlink(missing_ok=True)
            raise
        if not isinstance(name, str):
            raise Problem("response")
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            saved = self._stored()
            if saved.get("session") != session:
                raise Problem("changed")
            saved["nickname"] = "".join(c for c in name if c.isprintable())[:48]
            atomic(self.path, compact(saved))

    def sign_in(self, code):
        self.token(code)
        self.identify()

    def token(self, code=None, *, logout=False):
        # Chat and media can request the same one-use refresh token concurrently.
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if logout:
                self.path.unlink(missing_ok=True)
                return
            if code is not None:
                return self._exchange("authorization_code", code)
            saved = self._stored()
            remaining = saved.get("expires", 0) - time.time()
            if not saved or (remaining <= 0 and not self.refresh_after_expiry):
                raise Problem("oauth")
            if remaining < 600:
                return self._exchange("refresh_token", saved["refresh_token"])
            return plain(saved.get("access_token"))


class Bilibili(WebAccount):
    def __init__(self, work, name, options):
        if not PROFILE.fullmatch(name):
            raise Problem("config")
        super().__init__(Path(work) / ("oauth-" + name + ".json"), options.get("bili_client"),
                         options.get("bili_secret"), options.get("redirect"))
        self.biz = options.get("biz_code", "")
        self.area = options.get("area", "")
        self.expected_room = options.get("expected_room", "")
        if not isinstance(self.expected_room, str) or (
                self.expected_room and not re.fullmatch("[1-9][0-9]{0,19}", self.expected_room)):
            raise Problem("config")
        self.form = options.get("encoding", "form") != "json"

    def login_urls(self, state):
        params = urlencode({"client_id": self.client, "gourl": self.redirect, "state": state})
        root = "https://account.bilibili.com/"
        return (root + "h5/account-h5/auth/oauth?navhide=1&callback=skip&" + params,
                root + "pc/account-pc/auth/oauth?" + params)

    def grant_callback(self, data, uid, open_id):
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (ValueError, RecursionError):
                raise Problem("callback") from None
        if (not isinstance(data, dict) or data.get("third_live_uuid") != uid
                or data.get("open_id") != open_id or data.get("biz_code", self.biz) != self.biz):
            raise Problem("callback")
        return plain(data.get("live_token"), 2048, "callback")

    def _exchange(self, kind, value):
        refresh = kind == "refresh_token"
        query = urlencode({"client_id": self.client, "client_secret": self.secret, "grant_type": kind,
                           "refresh_token" if refresh else "code": value})
        endpoint = OAUTH + ("refresh_token" if refresh else "token")
        data = bili_data(fetch(endpoint + "?" + query, {"Content-Type": FORM, "Accept": JSON}, b""), "oauth")
        expires = data.get("expires_in")
        if type(expires) is not int or expires < 1:
            raise Problem("oauth")
        if expires < 365 * 86400:
            expires += int(time.time())
        if expires <= time.time():
            raise Problem("oauth")
        previous = self._stored() if refresh else {}
        account = {"access_token": plain(data.get("access_token")),
                   "refresh_token": plain(data.get("refresh_token")), "expires": expires,
                   "binding": self.binding,
                   "session": previous.get("session") or secrets.token_hex(16),
                   "nickname": previous.get("nickname", "")}
        atomic(self.path, compact(account))
        return account["access_token"]

    def api(self, path, *, query=None, fields=None, empty_post=False, as_json=None):
        endpoint = MEMBER + path
        body, content_type = None, JSON
        if query:
            endpoint += "?" + urlencode(query)
        if fields is not None:
            use_form = self.form if as_json is None else not as_json
            if use_form:
                content_type = FORM
                body = urlencode(fields).encode()
            else:
                body = compact(fields).encode()
        elif empty_post:
            body = b""
        headers = signed_headers(self.client, self.secret, self.token(), body, content_type)
        return bili_data(fetch(endpoint, headers, body))

    def room(self):
        data = self.api(ROOM + "info")
        plain(data.get("open_id"), 256)
        if (not re.fullmatch(r"[1-9][0-9]{0,19}", str(data.get("room_id")))
                or type(data.get("is_streaming")) is not bool or type(data.get("is_banned")) is not bool):
            raise Problem("response")
        if self.expected_room and self.expected_room != str(data["room_id"]):
            raise Problem("wrong_room")
        return data

    def identity(self):
        data = self.api("/arcopen/fn/user/account/info")
        plain(data.get("openid"), 256)
        return data.get("name")

    def identify(self):
        # Public profile and live/chat permissions may be granted separately.
        try:
            super().identify()
        except Problem:
            pass

    def grant(self, uid, open_id):
        if not re.fullmatch("[1-9][0-9]{0,9}", self.area):
            raise Problem("area")
        fields = {"biz_code": plain(self.biz, 256, "config"), "open_id": open_id,
                  "live_area_id": self.area, "third_live_uuid": uid}
        return bili_link(self.api(LIVE + "grantUrl", query=fields).get("grant_url"))

    def start(self, open_id, live_token):
        # This call must not be retried on timeout. Its result owns the stop key.
        return self.api(LIVE + "startLive", fields={
            "biz_code": self.biz, "open_id": open_id, "live_token": live_token})

    def end(self, record):
        data = self.api(LIVE + "endLive", fields={
            "biz_code": self.biz, "open_id": record["open_id"],
            "live_key": record["live_key"], "third_live_uuid": record["id"]})
        if data.get("open_id") != record["open_id"]:
            raise Problem("response")


class DouyinWeb(WebAccount):
    """The website scope only identifies a user. It cannot start a broadcast."""
    refresh_after_expiry = True
    root = "https://open.douyin.com/"

    def __init__(self, work, options):
        super().__init__(Path(work) / "douyin-web.json", options.get("dy_client"),
                         options.get("dy_secret"), options.get("dy_redirect"))

    def login_urls(self, state):
        query = urlencode({"client_key": self.client, "response_type": "code", "scope": "user_info",
                           "redirect_uri": self.redirect, "state": state})
        link = self.root + "platform/oauth/connect?" + query
        return link, link

    def post(self, path, params):
        raw = fetch(self.root + "oauth/" + path + "/", {"Content-Type": FORM, "Accept": JSON},
                    urlencode(params).encode())
        data = raw.get("data")
        if not isinstance(data, dict) or not str(data.get("error_code", "")).isdigit():
            raise Problem("response")
        code = int(data["error_code"])
        if code:
            raise Problem("oauth", code)
        return data

    def _exchange(self, kind, value):
        refresh = kind == "refresh_token"
        params = {"client_key": self.client, "grant_type": kind}
        if refresh:
            params["refresh_token"] = value
        else:
            params.update(client_secret=self.secret, code=value)
        data = self.post("refresh_token" if refresh else "access_token", params)
        current = self._stored() if refresh else {}
        subject = plain(data.get("open_id"), 256, "oauth")
        if refresh and current.get("open_id") != subject:
            raise Problem("changed")
        if "user_info" not in str(data.get("scope", "")).split(","):
            raise Problem("permission")
        lifetime = str(data.get("expires_in", ""))
        if not lifetime.isdigit() or not 1 <= int(lifetime) <= 365 * 86400:
            raise Problem("response")
        account = {"access_token": plain(data.get("access_token")), "open_id": subject,
                   "refresh_token": plain(data.get("refresh_token", current.get("refresh_token"))),
                   "expires": int(time.time()) + int(lifetime), "binding": self.binding,
                   "session": current.get("session") or secrets.token_hex(16),
                   "nickname": current.get("nickname", "")}
        atomic(self.path, compact(account))
        return account["access_token"]

    def identity(self):
        token = self.token()
        subject = plain(self._stored().get("open_id"), 256, "oauth")
        data = self.post("userinfo", {"access_token": token, "open_id": subject})
        if data.get("open_id") != subject:
            raise Problem("changed")
        return data.get("nickname")


class CallbackService:
    """Outbound HTTPS, or loopback-only HTTP (127.0.0.1) for local broker services."""
    def __init__(self, options):
        self.endpoint = plain(options.get("broker"), 2048, "broker_config").rstrip("/")
        parts = url(self.endpoint, ("https", "http"), where="broker_config")
        if parts.scheme == "http" and parts.hostname != "127.0.0.1":
            raise Problem("broker_config")
        self.key = plain(options.get("broker_key"), 256, "broker_config")
        if len(self.key) < 32 or parts.query or "?" in self.endpoint:
            raise Problem("broker_config")

    def request(self, op, uid, **values):
        data = compact({"op": op, "id": uid, **values}).encode()
        headers = {"Authorization": "Bearer " + self.key, "Content-Type": JSON, "Accept": JSON}
        result = fetch(self.endpoint + "/v1/router", headers, data)
        if result.get("id") != uid or result.get("ok") is not True:
            raise Problem("broker")
        return result
