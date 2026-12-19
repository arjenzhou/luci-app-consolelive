"""Privileged rpcd bridge. Request values never appear in process arguments."""
import json
from pathlib import Path
import socket
import subprocess
import sys


def qr(link):
    try:
        raw = subprocess.run(["qrencode", "-t", "ASCII", "-m", "4", "-o", "-"], check=True,
                             input=link.encode(), stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=2).stdout
        rows = [row[::2].decode("ascii") for row in raw.splitlines()]
        if 29 <= len(rows) <= 185 and all(len(row) == len(rows) for row in rows):
            return rows
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return []


def exchange(path, request):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(2)
        sock.connect(str(path))
        sock.sendall(json.dumps(request, ensure_ascii=False).encode() + b"\n")
        with sock.makefile("rb") as src:
            return json.loads(src.readline(32768))


def call(raw, *, accounts=False, work=Path("/var/run/consolelive")):
    data = json.loads(raw)
    request = {k: data.get(k, "") for k in ("action", "profile", "revision", "value")}
    name = "accounts.sock" if accounts else "control.sock"
    path = work / name
    if accounts and not path.is_socket() and request["action"] == "list":
        return {"ok": True, "running": False, "accounts": []}
    result = exchange(path, request)
    if request["action"] == "show" and result.get("ok") and result.get("link"):
        result["qr"] = qr(result["link"])
    return result


if __name__ == "__main__":
    try:
        reply = call(sys.stdin.buffer.readline(32768), accounts=sys.argv[1:] == ["accounts"])
    except (OSError, TypeError, AttributeError, ValueError, RecursionError):
        reply = {"ok": False, "error": "unavailable"}
    print(json.dumps(reply, ensure_ascii=False))
