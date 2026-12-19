"""Single-session LAN handoff from an approved application, not a platform login."""
import hashlib
import hmac
import json
import re
import secrets
import time

from common import check, number


class Link:
    def __init__(self, peer, room):
        self.peer = peer
        self.room = number(room)
        self.secret = secrets.token_urlsafe(32)
        self.until = time.monotonic() + 120
        self.last = 0
        self.ready = False

    def accept(self, peer, packet):
        check(self.peer == peer and time.monotonic() < self.until, "denied")
        body, mac = packet.get("body"), packet.get("mac")
        check(set(packet) == {"body", "mac"} and isinstance(body, str) and len(body) <= 3072
              and isinstance(mac, str) and re.fullmatch("[a-f0-9]{64}", mac)
              and hmac.compare_digest(mac, hmac.new(self.secret.encode(), body.encode(),
                                                    hashlib.sha256).hexdigest()), "denied")
        event = json.loads(body)
        check(isinstance(event, dict) and event.get("room") == self.room, "denied")
        ts, seq, kind = event.get("ts"), event.get("seq"), event.get("kind")
        check(type(ts) is int and abs(ts - int(time.time())) <= 15
              and type(seq) is int and self.last < seq < 2**53, "expired")
        keys = {"ts", "seq", "kind", "room"}
        if kind in ("heartbeat", "end"):
            check(set(event) == keys)
            if kind == "heartbeat":
                self.ready = True
                self.until = time.monotonic() + 35
        else:
            check(kind == "live_comment" and self.ready and set(event) == keys | {"id", "text"}
                  and isinstance(event["id"], str) and re.fullmatch(r"[0-9]{1,40}", event["id"])
                  and isinstance(event["text"], str) and 0 < len(event["text"]) <= 240)
        self.last = seq
        return event
