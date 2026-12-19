"""Small, validated configuration and network boundary."""
import hashlib
import ipaddress
import os
import ssl
import stat
import json
import re
import subprocess
import unicodedata
from dataclasses import dataclass

PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


class Refused(Exception):
    pass


def check(ok, code="invalid"):
    if not ok:
        raise Refused(code)


def ascii_field(value, limit):
    check(isinstance(value, str) and 0 < len(value) <= limit and value.isascii()
          and value.isprintable() and " " not in value)
    return value


def number(value):
    check(isinstance(value, str) and re.fullmatch("[1-9][0-9]{0,19}", value))
    return value


def ubus(obj, method, data):
    run = subprocess.run(["ubus", "call", obj, method, json.dumps(data)],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         timeout=3, check=True)
    return json.loads(run.stdout)


@dataclass(frozen=True)
class Network:
    device: str
    host: str
    subnet: ipaddress.IPv4Network

    @classmethod
    def from_status(cls, data):
        device = data.get("l3_device", "")
        check(data.get("up") is True and re.fullmatch("[a-zA-Z0-9_.-]{1,15}", device), "network")
        for item in data.get("ipv4-address", ()):
            iface = ipaddress.IPv4Interface((item["address"], item["mask"]))
            net = iface.network
            if (any(net.subnet_of(block) for block in PRIVATE) and net.prefixlen <= 30
                    and iface.ip not in (net.network_address, net.broadcast_address)):
                return cls(device, str(iface.ip), net)
        raise Refused("network")

    def peer(self, value):
        try:
            check(isinstance(value, str), "peer")
            ip = ipaddress.IPv4Address(value)
            check(ip in self.subnet and str(ip) != self.host
                  and ip not in (self.subnet.network_address, self.subnet.broadcast_address), "peer")
            return str(ip)
        except ValueError:
            raise Refused("peer") from None


def network(name):
    check(isinstance(name, str) and re.fullmatch("[a-zA-Z0-9_]{1,32}", name)
          and name.lower() not in ("loopback", "wan", "wan6"), "network")
    return Network.from_status(ubus("network.interface." + name, "status", {}))


@dataclass(frozen=True)
class Settings:
    name: str
    size: int
    retention: int
    words: tuple

    @classmethod
    def load(cls):
        data = ubus("uci", "get", {"config": "livepanel", "section": "main"})["values"]
        check(data.get("enabled") == "1", "stopped")
        size, ttl = int(data.get("size", 32)), int(data.get("retention", 90))
        check(size in (24, 32, 40, 52, 64) and ttl in (30, 60, 90, 180))
        words = data.get("blocked", [])
        if isinstance(words, str):
            words = [words]
        check(isinstance(words, list) and len(words) <= 30
              and all(isinstance(w, str) and len(w) <= 32 for w in words))
        return cls(data.get("network", "lan"), size, ttl,
                   tuple(unicodedata.normalize("NFKC", w.strip()).casefold() for w in words if w.strip()))


def display_fingerprint(path="/etc/uhttpd.crt"):
    """Short display code of the default uHTTPd public leaf, never a client-provided file."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            check(stat.S_ISREG(os.fstat(fd).st_mode), "certificate")
            body = stream.read(65537)
        check(128 <= len(body) <= 65536, "certificate")
        if body.startswith(b"-----BEGIN CERTIFICATE-----"):
            end = b"-----END CERTIFICATE-----"
            data, sep, _ = body.partition(end)
            check(sep, "certificate")
            body = ssl.PEM_cert_to_DER_cert((data + sep).decode("ascii"))
        check(body[:1] == b"0", "certificate")
        ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(cadata=body)
        digest = hashlib.sha256(body).hexdigest()[:32].upper()
        return " ".join(digest[i:i+4] for i in range(0, 32, 4))
    except (OSError, ValueError, TypeError):
        raise Refused("certificate") from None
