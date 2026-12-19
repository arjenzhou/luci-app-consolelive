"""Check an explicit local publishing endpoint before opening the listener."""
import ipaddress
import sys

from consolelive_flv import client_limit, private_subnet
from consolelive_platforms import destination, Problem


def check_network(router, subnet, publisher, receiver=""):
    network = private_subnet(router, subnet)
    for value in (publisher, receiver) if receiver else (publisher,):
        address = ipaddress.IPv4Address(value)
        if address not in network or address in (network.network_address, network.broadcast_address):
            raise ValueError("local host required")
    if router in (publisher, receiver):
        raise ValueError("invalid host")
    return network


def playback_source(router, subnet, publisher, receiver, output, scope, limit):
    """Only an explicit HTTP choice can turn the interface subnet into a viewer range."""
    if output == "http" and scope == "subnet":
        client_limit(limit)
        return str(check_network(router, subnet, publisher))
    if scope != "device" or output not in ("rtmp", "studio", "http", "lan"):
        raise ValueError("invalid output or playback scope")
    if output in ("http", "lan") and not receiver:
        raise ValueError("missing receiver")
    check_network(router, subnet, publisher, receiver)
    return receiver if output == "http" else ""


if __name__ == "__main__":
    try:
        router, subnet, publisher, receiver, output, scope, limit = sys.argv[1:]
        source = playback_source(router, subnet, publisher, receiver, output, scope, limit)
        if output == "rtmp":
            destination(sys.stdin.read(4097))
        if source:
            print(source)
    except (ValueError, IndexError, Problem):
        sys.exit(1)
