"""Single active encoder, no firewall changes. Start the receiver after peer validation."""
import asyncio
import errno
import json
import os
from pathlib import Path
import re
import socket
import ssl
import sys
import time
from urllib.parse import urlsplit

from common import ascii_field, check

PORT = 11945
BINARY = sys.executable
WORKER = str(Path(__file__).resolve().with_name("transport.py"))
CA = "/etc/ssl/certs/ca-certificates.crt"


def target(fields):
    url = ascii_field(fields.get("url"), 4096)
    key = fields.get("key")
    if key:
        check("?" not in url)
        url = url.rstrip("/") + "/" + ascii_field(key, 2048).lstrip("/")
    check(url.startswith(("rtmp://", "rtmps://")) and "\\" not in url and "#" not in url)
    parts = urlsplit(url)
    check(parts.hostname and re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]+)?", parts.netloc)
          and parts.port != 0 and parts.path.strip("/") and parts.hostname != "localhost"
          and not parts.hostname.startswith("127.") and parts.port != PORT)
    check(parts.scheme == "rtmps" or fields.get("plain") is True, "plaintext")
    return url


def direct_destination(writer, host):
    """Reject traffic translated to the listener by a local destination NAT rule."""
    if writer.get_extra_info("sockname") != (host, PORT):
        return False
    sock = writer.get_extra_info("socket")
    if sock is None:
        return False
    try:
        # Linux netfilter_ipv4.h, SO_ORIGINAL_DST, IPv4 sockaddr_in.
        original = sock.getsockopt(socket.SOL_IP, 80, 16)
    except OSError as error:
        # A local loopback test has no tracked flow. Production selects RFC1918 only.
        return host == "127.0.0.1" and error.errno in (errno.ENOENT, errno.ENOPROTOOPT)
    return (len(original) == 16 and int.from_bytes(original[:2], sys.byteorder) == socket.AF_INET
            and int.from_bytes(original[2:4], "big") == PORT and socket.inet_ntoa(original[4:8]) == host)


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def pump(reader, writer, timeout):
    while True:
        block = await asyncio.wait_for(reader.read(65536), timeout)
        if not block:
            return
        writer.write(block)
        await asyncio.wait_for(writer.drain(), 12)


async def tunnel(listener, host, port):
    """Accept one local AVIO connection. Authenticate the actual media socket.

    Some FFmpeg TLS backends accept verifyhost without checking the hostname.
    Never send a handshake or a stream key until both TLS checks succeed.
    """
    conn, _ = await asyncio.get_running_loop().sock_accept(listener)
    local = remote = None
    jobs = []
    try:
        source, local = await asyncio.open_connection(sock=conn)
        context = ssl.create_default_context(cafile=CA)
        target, remote = await asyncio.wait_for(asyncio.open_connection(
            host, port, ssl=context, server_hostname=host), 15)
        jobs = [asyncio.create_task(pump(source, remote, 30)),
                asyncio.create_task(pump(target, local, None))]
        done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
        for job in done:
            job.result()
    finally:
        for job in jobs:
            job.cancel()
        if remote:
            remote.close()
        if local:
            local.close()
        else:
            conn.close()
        await asyncio.gather(*jobs, return_exceptions=True)


async def terminate(proc):
    if proc.returncode is None:
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), 1.5)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        except ProcessLookupError:
            pass
    await proc.wait()


class Relay:
    """One session. Accept only a direct connection from the selected LAN sender."""
    def __init__(self, net, peer, url, notify):
        self.net, self.peer, self.url = net, peer, url
        self.notify = notify
        self.started = 0
        self.bytes_out = 0
        self.listener = None
        self.connection = None
        self.worker = None
        self.task = None
        self.active = True

    async def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, self.net.device.encode() + b"\0")
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.net.host, PORT))
            sock.setblocking(False)
            self.listener = await asyncio.start_server(self.accept, sock=sock, backlog=3, limit=65536)
        except BaseException:
            sock.close()
            raise
        self.notify("waiting")
        self.task = asyncio.create_task(self.run())

    def accept(self, reader, writer):
        who = writer.get_extra_info("peername")
        if (not self.active or self.connection or not who or who[0] != self.peer
                or not direct_destination(writer, self.net.host)):
            writer.close()
            return
        self.connection = reader, writer
        self.listener.close()
        self.notify("starting")

    async def progress(self, proc):
        while True:
            line = await proc.stdout.readline()
            if not line:
                return
            if line.startswith(b"total_size=") and line[11:].strip().isdigit():
                total = int(line[11:])
                if total > self.bytes_out:
                    self.bytes_out = total
                    if not self.started:
                        self.started = time.monotonic()
                    self.notify("sending")

    async def transfer(self):
        dest = urlsplit(self.url)
        if dest.scheme != "rtmps":
            return await self.copy(None)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen(1)
            sock.setblocking(False)
            task = asyncio.create_task(tunnel(sock, dest.hostname, dest.port or 443))
            try:
                result = await self.copy(sock.getsockname()[1])
                if result == "ended":
                    # Let the last buffered media bytes reach the TLS socket.
                    await asyncio.wait_for(task, 3)
                elif task.done():
                    task.result()
                return result
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def copy(self, tls_port):
        incoming, outgoing = self.connection
        port = free_port()
        args = [BINARY, "-I", "-B", WORKER]
        drop = {"user": 65534, "group": 65534, "extra_groups": []} if os.geteuid() == 0 else {}
        launch = asyncio.create_task(asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin", "HOME": "/"}, **drop))
        try:
            proc = await asyncio.shield(launch)
        except asyncio.CancelledError:
            await terminate(await launch)
            raise
        self.worker = proc
        local = None
        jobs = []
        try:
            proc.stdin.write(json.dumps({"port": port, "url": self.url, "tls_port": tls_port}).encode() + b"\n")
            await proc.stdin.drain()
            proc.stdin.close()
            self.url = ""
            for _ in range(100):
                check(proc.returncode is None, "ffmpeg")
                try:
                    output, local = await asyncio.open_connection("127.0.0.1", port)
                    break
                except ConnectionRefusedError:
                    await asyncio.sleep(.04)
            check(local is not None, "ffmpeg")
            jobs = [asyncio.create_task(pump(incoming, local, 25)),
                    asyncio.create_task(pump(output, outgoing, None)),
                    asyncio.create_task(self.progress(proc))]
            done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            for job in done:
                job.result()
            if jobs[0] in done and local.can_write_eof():
                local.write_eof()
                try:
                    await asyncio.wait_for(proc.wait(), 3)
                except asyncio.TimeoutError:
                    pass
            return "ended" if self.bytes_out and jobs[0] in done else "ffmpeg"
        finally:
            for job in jobs:
                job.cancel()
            if local:
                local.close()
            await asyncio.gather(*jobs, return_exceptions=True)
            await terminate(proc)
            self.worker = None

    async def run(self):
        status = "ended"
        try:
            async with asyncio.timeout(300):
                while self.active and not self.connection:
                    await asyncio.sleep(.05)
            if self.active:
                status = await asyncio.wait_for(self.transfer(), 4 * 3600)
        except asyncio.CancelledError:
            status = "off"
        except asyncio.TimeoutError:
            status = "timeout"
        except Exception:
            status = "ffmpeg"
        finally:
            self.close()
            self.notify(status)

    def close(self):
        self.active = False
        self.url = ""
        if self.listener:
            self.listener.close()
        if self.connection:
            self.connection[1].close()

    def stop(self):
        self.close()
        if self.task and not self.task.done():
            self.task.cancel()
