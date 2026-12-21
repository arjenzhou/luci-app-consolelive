"""Start a single platform relay, private HTTP output or multi-destination studio."""
import asyncio
import os
from pathlib import Path
import signal
import sys

from consolelive_child import follow_parent
from consolelive_flv import Relay, client_limit


async def main():
    os.umask(0o077)
    router, viewers, work, mode, limit, owner = sys.argv[1:]
    follow_parent(int(owner))
    args = (router, viewers, Path(work), client_limit(limit))
    if mode == "studio" or (mode == "http" and viewers and os.environ.get("CONSOLELIVE_PS5") == "1"):
        from consolelive_studio import Studio
        service = Studio(*args, local_only=mode == "http", ps5=os.environ.get("CONSOLELIVE_PS5") == "1")
    elif mode == "http" and viewers:
        service = Relay(*args)
    elif mode == "rtmp" and not viewers:
        from consolelive_publish import Direct
        service = Direct(router, Path(work), sys.stdin.read(4097))
    else:
        raise ValueError("invalid media mode")
    task = asyncio.current_task()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, task.cancel)
    await service.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except asyncio.CancelledError:
        pass
    except Exception as exc:
        print("ConsoleLive media:", type(exc).__name__, file=sys.stderr)
        sys.exit(1)
