"""Privileged rpcd bridge. Request values never appear in process arguments."""
import fcntl
import json
import re
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory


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


def set_volume(data, work=Path("/var/run/consolelive"), rpc=Path("/var/run/rpcd")):
    from consolelive_audio import saved_volume, valid_volume

    level = data.get("level") if isinstance(data, dict) else None
    if not valid_volume(level):
        return {"ok": False, "error": "invalid"}
    work.mkdir(mode=0o700, exist_ok=True)
    # Share the configuration lock with chat pairing. Never apply the rest of
    # the form, restart procd or commit a pending change from another client.
    with (work / "chat-pair.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (subprocess.run(["uci", "changes", "consolelive"], capture_output=True,
                           check=True, timeout=3).stdout.strip() or any(
                p.stat().st_size for p in rpc.glob("uci-*/consolelive"))):
            return {"ok": False, "error": "pending"}
        if saved_volume() != level:
            script = f"set consolelive.main.volume='{level}'\ncommit consolelive\n"
            with TemporaryDirectory(dir=work) as delta:
                subprocess.run(["uci", "-t", delta, "-q", "batch"], input=script.encode(),
                               capture_output=True, check=True, timeout=3)
            if saved_volume() != level:
                return {"ok": False, "error": "save"}
        return {"ok": True, "level": level}


def pair_chat(data):
    """PS5 chat only. No media edits, source replacement or global apply."""
    if (not isinstance(data, dict) or data.get("approved") is not True
            or not isinstance(data.get("ref"), str) or not re.fullmatch("[a-f0-9]{24}", data["ref"])
            or not isinstance(data.get("key"), str) or not re.fullmatch("[A-Za-z0-9._~-]{32,256}", data["key"])):
        return {"ok": False, "error": "invalid"}

    def run(*args, body=None):
        return subprocess.run(args, input=body, check=True, capture_output=True, timeout=10).stdout

    # Serialize concurrent requests, including two open browser tabs.
    with open("/var/run/consolelive/chat-pair.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if run("uci", "changes", "consolelive").strip() or any(
                p.stat().st_size for p in Path("/var/run/rpcd").glob("uci-*/consolelive")):
            return {"ok": False, "error": "pending"}

        def get(name):
            r = subprocess.run(["uci", "-q", "get", "consolelive.main." + name],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3)
            if r.returncode not in (0, 1):
                raise OSError("configuration unavailable")
            return r.stdout.decode().strip()
        if any(get(k) != "1" for k in ("enabled", "approved", "ps5_redirect")):
            return {"ok": False, "error": "disabled"}
        ref, key = get("ext_chat_ref"), get("ext_chat_key")
        if (ref and ref != data["ref"]) or (key and key != data["key"]):
            return {"ok": False, "error": "conflict"}
        settings = {"ext_chat_key": data["key"], "ext_chat_ref": data["ref"],
                    "ext_chat": "1", "ps5_chat": "1"}
        if not ref or not key:
            settings["ps5_names"] = "0"
        script = "".join(f"set consolelive.main.{k}='{v}'\n" for k, v in settings.items())
        run("uci", "-q", "batch", body=(script + "commit consolelive\n").encode())
        if not all(get(k) == v for k, v in settings.items()):
            return {"ok": False, "error": "save"}
        run("/etc/init.d/consolelive", "reload")
        return {"ok": True}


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
        raw = sys.stdin.buffer.readline(32768)
        reply = (set_volume(json.loads(raw)) if sys.argv[1:] == ["volume"]
                 else pair_chat(json.loads(raw)) if sys.argv[1:] == ["pair_chat"]
                 else call(raw, accounts=sys.argv[1:] == ["accounts"]))
    except (OSError, TypeError, AttributeError, ValueError, RecursionError, subprocess.SubprocessError):
        reply = {"ok": False, "error": "unavailable"}
    print(json.dumps(reply, ensure_ascii=False))
