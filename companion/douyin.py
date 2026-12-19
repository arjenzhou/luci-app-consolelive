"""For the approved host application only. Never put the per-session key on a command line."""
import hashlib
import hmac
import http.client
import ipaddress
import json
import re
import ssl
import threading
import time


class LiveCompanion:
    """Call heartbeat once on authorized start and every 10s while still authorized.
    Call end on live end or revocation. Use the IP and port displayed by LuCI.
    """
    def __init__(self, host, port, room, secret, *, cafile=None, source_ip=None):
        addr = ipaddress.IPv4Address(host)
        if not any(addr in ipaddress.ip_network(net) for net in
                   ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
            raise ValueError("LAN IPv4 required")
        if not re.fullmatch(r"[1-9][0-9]{0,19}", room) or not re.fullmatch(r"[\w-]{43}", secret, re.ASCII):
            raise ValueError("check room and one-time secret")
        self.address = (str(addr), int(port))
        self.source = (str(ipaddress.IPv4Address(source_ip)), 0) if source_ip else None
        self.context = ssl.create_default_context(cafile=cafile)
        self.guard = threading.Lock()
        self.key = secret.encode()
        self.room = room
        self.seq = 0
        self.last = 0

    def _post(self, kind, **values):
        with self.guard:
            if not self.key or (kind == "live_comment" and
                                (not self.last or time.monotonic() - self.last > 25)):
                raise RuntimeError("no active grant heartbeat")
            self.seq += 1
            event = dict(values, room=self.room, kind=kind, ts=int(time.time()), seq=self.seq)
            body = json.dumps(event, separators=(",", ":"), ensure_ascii=False)
            mac = hmac.new(self.key, body.encode(), hashlib.sha256).hexdigest()
            request = json.dumps({"body": body, "mac": mac}, ensure_ascii=False).encode()
            con = http.client.HTTPSConnection(*self.address, timeout=3, context=self.context,
                                              source_address=self.source)
            try:
                con.request("POST", "/cgi-bin/livepanel-feed", request,
                            {"Content-Type": "application/json"})
                response = con.getresponse()
                if response.status != 200 or json.loads(response.read(512)).get("ok") is not True:
                    raise RuntimeError("handoff rejected")
                if kind == "heartbeat":
                    self.last = time.monotonic()
            except Exception:
                self.last = 0
                raise
            finally:
                if kind == "end":
                    self.key = None
                    self.last = 0
                con.close()

    def heartbeat(self):
        self._post("heartbeat")

    def on_interaction(self, payload):
        # Only call this for a single authorized room after checking the host event.
        if (not isinstance(payload, dict) or payload.get("msg_type_str") != "live_comment"
                or payload.get("msg_type") != 2):
            return False
        mid, content = payload.get("msg_id"), payload.get("content")
        if not re.fullmatch("[0-9]{1,40}", str(mid)) or not isinstance(content, str) or not content:
            return False
        self._post("live_comment", id=str(mid), text=content[:240])
        return True

    def end(self):
        self._post("end")
