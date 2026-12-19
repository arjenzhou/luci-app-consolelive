"""Tie media processes to their direct parent on Linux, including across exec."""
import os
import signal
import sys


def follow_parent(expected):
    import ctypes

    # A pipe alone cannot wake an idle FFmpeg blocked inside accept(). Check
    # the parent again after arming the signal to cover death during startup.
    pr_set_pdeathsig = 1
    if (ctypes.CDLL(None).prctl(pr_set_pdeathsig, signal.SIGKILL, 0, 0, 0) != 0
            or expected <= 1 or os.getppid() != expected):
        raise RuntimeError("media supervisor unavailable")


def ffmpeg(*args):
    # Run the setup in a fresh interpreter, never in a preexec_fn in the
    # threaded studio. exec replaces it, so there is no additional worker.
    return (sys.executable, "-IBS", __file__, str(os.getpid()), *args)


if __name__ == "__main__":
    try:
        follow_parent(int(sys.argv[1]))
        os.execvp("ffmpeg", ["ffmpeg", *sys.argv[2:]])
    except Exception:
        sys.exit("ConsoleLive: cannot start supervised FFmpeg")
