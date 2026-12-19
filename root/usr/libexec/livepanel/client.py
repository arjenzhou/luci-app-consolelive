"""Small rpcd / uhttpd adapters. The entry point fixes the channel."""
import json
import os
from pathlib import Path
import re
import socket
import sys

SOCKET = "/var/run/livepanel/control.sock"
LIMIT = 16384


def unpack(raw):
    if not raw or len(raw) > LIMIT:
        raise ValueError()
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError()
    return data


def talk(packet):
    wire = json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode()
    if len(wire) > 24576:
        raise ValueError()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(2.0)
        sock.connect(SOCKET)
        sock.sendall(wire + b"\n")
        with sock.makefile("rb") as stream:
            line = stream.readline(65537)
            if not line.endswith(b"\n") or len(line) > 65536:
                raise ValueError()
            return json.loads(line)


def request(channel, env, stream):
    if channel in ("status", "control"):
        rpc = unpack(stream.readline(LIMIT + 1))
        if channel == "status":
            return {"channel": "admin", "action": "status", "input": {}}
        fields = unpack(rpc.get("input", "{}"))
        return {"channel": "admin", "action": rpc.get("action"), "input": fields}
    if channel not in ("display", "douyin"):
        raise ValueError()
    if (env.get("HTTPS") != "on" or env.get("REQUEST_METHOD") != "POST"
            or env.get("QUERY_STRING") or env.get("PATH_INFO")
            or env.get("CONTENT_TYPE", "").split(";")[0].strip().lower() != "application/json"
            or env.get("HTTP_X_FORWARDED_FOR") or env.get("HTTP_FORWARDED")):
        raise PermissionError()
    origin = env.get("HTTP_ORIGIN")
    if origin and origin != "https://" + env.get("HTTP_HOST", ""):
        raise PermissionError()
    if env.get("HTTP_SEC_FETCH_SITE", "same-origin") != "same-origin":
        raise PermissionError()
    n = int(env.get("CONTENT_LENGTH", 0))
    if not 0 < n <= 4096:
        raise ValueError()
    body = stream.read(n)
    if len(body) != n:
        raise ValueError()
    return {"channel": channel, "ip": env["REMOTE_ADDR"], "host": env["SERVER_ADDR"],
            "input": unpack(body)}


def dispatch(packet):
    if packet["channel"] == "admin" and packet.get("action") == "display_qr":
        # Only the public viewer URL goes into the local encoder. Never include
        # a PIN, token, query string or a fragment in a scannable link.
        address = packet["input"].get("url")
        if not isinstance(address, str) or not re.fullmatch(
                r"https://[a-zA-Z0-9.-]{1,253}(:[0-9]{1,5})?/livepanel/", address):
            raise ValueError()
        from consolelive_ctl import qr
        return {"ok": True, "qr": qr(address)}
    return talk(packet)


def main(channel):
    web = channel in ("display", "douyin")
    try:
        response = dispatch(request(channel, os.environ, sys.stdin.buffer))
    except PermissionError:
        response = {"ok": False, "error": "denied"}
    except (OSError, TimeoutError):
        response = {"ok": False, "error": "stopped"}
    except Exception:
        response = {"ok": False, "error": "invalid"}
    if web:
        if not response.get("ok"):
            print("Status: 403 Forbidden\r")
        print("Content-Type: application/json; charset=utf-8\r")
        print("Cache-Control: private, no-store, max-age=0\r")
        print("Pragma: no-cache\r")
        print("Content-Security-Policy: default-src 'none'; frame-ancestors 'none'\r")
        print("Referrer-Policy: no-referrer\r")
        print("X-Content-Type-Options: nosniff\r")
        print("Cross-Origin-Resource-Policy: same-origin\r\n\r")
    print(json.dumps(response, separators=(",", ":")))


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    main(sys.argv[1])
