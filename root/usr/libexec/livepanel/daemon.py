"""Runtime owned by procd. One private control socket, no public control listener."""
import asyncio
import json
import logging
import os
from pathlib import Path
import signal
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import client
from common import network, Refused, Settings
from panel import Panel


async def respond(panel, reader, writer):
    try:
        try:
            wire = await asyncio.wait_for(reader.readline(), 1)
            if not wire.endswith(b"\n") or len(wire) > 24576:
                raise ValueError()
            answer = {"ok": True, **await panel.route(json.loads(wire))}
            encoded = json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode()
        except Refused as err:
            encoded = json.dumps({"ok": False, "error": str(err)}).encode()
        except Exception:
            encoded = b'{"ok":false,"error":"invalid"}'
        writer.write(encoded + b"\n")
        await asyncio.wait_for(writer.drain(), 1)
    except (OSError, asyncio.TimeoutError):
        pass
    finally:
        writer.close()


def get_network(name):
    try:
        return network(name)
    except Exception:
        return None


async def keep(panel, signal_stop):
    next_check = 0
    while not signal_stop.is_set():
        panel.tick()
        now = asyncio.get_running_loop().time()
        if now >= next_check:
            now_net = await asyncio.to_thread(get_network, panel.settings.name)
            async with panel.lock:
                panel.update_network(now_net)
            next_check = now + 5
        await asyncio.sleep(.5)


async def serve(panel, signal_stop, path):
    address = Path(path)
    address.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = address.parent.lstat()
    if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.geteuid() or mode.st_mode & 0o077:
        raise PermissionError("runtime")
    if address.is_socket():
        address.unlink()
    server = await asyncio.start_unix_server(lambda r, w: respond(panel, r, w), path=path, limit=24576)
    os.chmod(address, 0o600)
    monitor = asyncio.create_task(keep(panel, signal_stop))
    stop = asyncio.create_task(signal_stop.wait())
    try:
        async with server:
            await asyncio.wait({monitor, stop}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        monitor.cancel()
        stop.cancel()
        await asyncio.gather(stop, monitor, return_exceptions=True)
        address.unlink(missing_ok=True)
        async with panel.lock:
            await panel.shutdown()
        try:
            address.parent.rmdir()
        except OSError:
            pass


async def main():
    signal_stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, signal_stop.set)
    settings = Settings.load()
    await serve(Panel(settings, get_network(settings.name)), signal_stop, client.SOCKET)


if __name__ == "__main__":
    os.umask(0o077)
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(main())
    except Exception:
        sys.exit(1)
