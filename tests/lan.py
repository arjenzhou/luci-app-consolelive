"""Exercise the packaged RTMP listener and HTTP-FLV relay on an isolated Linux LAN.

Only OpenWrt configuration/device lookup is stubbed. No physical interface, platform,
account or console is involved. Run with python3 -B tests/lan.py after building.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import signal
import socket
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
ROUTER = "192.168.77.1"
PUBLISHER = "192.168.77.2"
VIEWERS = [f"192.168.77.{n}" for n in range(3, 12)]
OUTSIDE = "192.168.77.17"
PS5 = "192.168.77.14"
FF = ["ffmpeg", "-nostdin", "-loglevel", "error", "-xerror"]
RUNTIME = Path("run")


def run(*args, data=None):
    return sp.run(args, input=data, stdout=sp.PIPE, check=True, timeout=10).stdout


def wait_for(condition, label):
    end = time.monotonic() + 6
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(.02)
    raise TimeoutError(label)


def network():
    # Only possible as init of a freshly created PID and network namespace.
    if os.getpid() != 1 or socket.if_nameindex() != [(1, "lo")]:
        sys.exit("test needs an isolated network and PID namespace")
    run("ip", "link", "set", "lo", "up")
    for host in [ROUTER, PUBLISHER, *VIEWERS, OUTSIDE]:
        run("ip", "address", "add", host + "/32", "dev", "lo")
    run("ip", "route", "change", "table", "local", "local", ROUTER, "dev", "lo",
        "scope", "host", "src", PUBLISHER)
    # Allow only conversations with the ports under test. Count any other
    # traffic, including attempts to contact the retained dummy output below.
    run("nft", "-f", "-", data=b"""
table inet test_lan {
    chain check {
        type filter hook output priority 0; policy drop;
        ip daddr 192.168.77.1 tcp dport { 11935, 18080 } accept
        ip saddr 192.168.77.1 tcp sport { 6667, 11935, 18080 } accept
        ip daddr 192.168.77.17 tcp dport 1935 accept
        meta nfproto ipv4 counter drop
    }
}
""")


def unpack():
    bundle = ROOT / "dist/bundle"
    package, = bundle.glob("*.apk")
    apk = [os.environ.get("APK", "apk"), "--keys-dir", bundle / "keys"]
    run(*apk, "verify", package)
    Path("tree").mkdir()
    run(*apk, "extract", "--destination", "tree", package)
    run(sys.executable, "-IB", ROOT / "scripts/compliance.py", "--installed", "tree")


@contextmanager
def ps5_host():
    # A separate network namespace sends incoming LAN packets through the
    # router's prerouting hook. Loopback traffic would bypass that hook.
    child = sp.Popen(["unshare", "-n", "sleep", "60"])
    try:
        wait_for(lambda: Path(f"/proc/{child.pid}/ns/net").exists(), "publisher namespace")
        run("ip", "link", "add", "veth0", "type", "veth", "peer", "name", "veth1")
        run("ip", "link", "set", "veth1", "netns", str(child.pid))
        for args in (["ip", "link", "set", "lo", "up"],
                     ["ip", "link", "set", "veth1", "up"],
                     ["ip", "address", "add", f"{PS5}/24", "dev", "veth1"],
                     ["ip", "route", "add", "default", "via", ROUTER, "dev", "veth1"]):
            run("nsenter", "-t", str(child.pid), "-n", *args)
        run("ip", "link", "set", "veth0", "up")
        run("ip", "address", "add", f"{ROUTER}/24", "dev", "veth0")
        yield child.pid
    finally:
        child.terminate()
        try:
            child.wait(timeout=3)
        except sp.TimeoutExpired:
            child.kill()
            child.wait()
        sp.run(["ip", "link", "del", "veth0"], stdout=sp.DEVNULL, stderr=sp.DEVNULL)


@contextmanager
def service(redirect=False, device="lo", publisher=PUBLISHER, chat=False):
    script = Path("tree/usr/libexec/consolelive").read_text()
    redirect = 1 if redirect else 0
    chat = 1 if chat else 0
    config = f"""
config_load() {{ :; }}
config_get() {{
    case "$1" in
        publisher) publisher={publisher} ;;
        interface) interface=lan ;;
        mode) mode=http ;;
        http_scope) http_scope=subnet ;;
        http_limit) http_limit=8 ;;
        url) url=rtmp://{OUTSIDE}:19998/unused ;;
        key) key=unused ;;
        *) exit 2 ;;
    esac
}}
config_get_bool() {{
    case "$1" in
        approved) approved=1 ;;
        preview) preview=0 ;;
        reuse_link) reuse_link=1 ;;
        ps5_redirect) ps5_redirect={redirect} ;;
        bili_chat) bili_chat=0 ;;
        ps5_chat) ps5_chat={chat} ;;
    esac
}}
network_get_device() {{ device={device}; }}
network_get_ipaddr() {{ router={ROUTER}; }}
network_get_subnet() {{ subnet={ROUTER}/28; }}
"""
    script = script.replace(". /lib/functions.sh", config).replace(". /lib/functions/network.sh", ":")
    script = script.replace("/usr/libexec/", "./tree/usr/libexec/").replace("/var/run/consolelive", "run")
    with sp.Popen(["busybox", "ash", "-c", script]) as proc:
        try:
            yield
        finally:
            proc.terminate()
            proc.wait(timeout=8)
    assert not list(RUNTIME.iterdir()), "session files survived a stop"
    assert b"table ip consolelive" not in run("nft", "list", "tables")


def status():
    return (RUNTIME / "http").read_text().split()


def ready():
    # Never probe the single-use publisher socket just to check readiness.
    return (RUNTIME / "http").exists() and b":2E9F 00000000:0000 0A" in Path("/proc/net/tcp").read_bytes()


def crash_playback():
    # PID 1 in the private test namespace adopts the listener on parent death.
    # Target only our launcher's child, never look up processes by name globally.
    def child(parent, prefix):
        children = Path(f"/proc/{parent}/task/{parent}/children").read_text().split()
        match, = (int(pid) for pid in children
                  if Path(f"/proc/{pid}/comm").read_text().startswith(prefix))
        return match

    worker = int((RUNTIME / "worker").read_text())
    assert os.getpid() == 1 and str(worker) in Path("/proc/1/task/1/children").read_text().split()
    player = child(worker, "python")
    receiver = child(player, "ffmpeg")
    print("Simulating a playback crash while waiting for a publisher", flush=True)
    os.kill(player, signal.SIGKILL)
    wait_for(lambda: (RUNTIME / "last_error").exists(), "lost playback process")
    wait_for(lambda: os.waitpid(receiver, os.WNOHANG)[0] == receiver, "old listener still running")
    wait_for(ready, "listener restart")
    assert child(child(worker, "python"), "ffmpeg") != receiver


def blocked(peer, port):
    try:
        with socket.create_connection((ROUTER, port), timeout=.25, source_address=(peer, 0)):
            raise AssertionError("unexpectedly accepted source")
    except TimeoutError:
        pass


def request(stack, peer, path, expected, console=None):
    client = HTTPConnection(ROUTER, 18080, timeout=5, source_address=(PS5 if console else peer, 0))
    stack.callback(client.close)
    if console:
        # Only sockets opened on the simulated LAN traverse the selected
        # interface. Return to the router namespace before touching its rules.
        with open("/proc/self/ns/net") as router, open(f"/proc/{console}/ns/net") as lan:
            os.setns(lan.fileno())
            try:
                client.connect()
            finally:
                os.setns(router.fileno())
    client.request("GET", path)
    response = stack.enter_context(client.getresponse())
    assert response.status == expected, (response.status, expected)
    return response


def sample(frequency):
    if "--hd" in sys.argv:
        source = "testsrc2=size=1920x1080:rate=60"
        encoding = ["-t", "5", "-g", "60", "-threads", "5", "-b:v", "6000k", "-maxrate", "6000k",
                    "-bufsize", "6000k", "-ac", "2", "-b:a", "128k"]
    else:
        source = "testsrc2=size=320x180:rate=25"
        encoding = ["-t", "4", "-g", "20", "-threads", "1"]
    return run(*FF, "-f", "lavfi", "-i", source, "-f", "lavfi",
               "-i", f"sine=frequency={frequency}:sample_rate=48000", *encoding,
               "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
               "-c:a", "aac", "-metadata", "title=private-marker", "-flvflags", "no_duration_filesize",
               "-f", "flv", "pipe:1")


def video_frames(stream):
    """Locate complete AVC frames in our synthetic FLV, ignoring headers and metadata."""
    assert stream.startswith(b"FLV")
    pos = int.from_bytes(stream[5:9], "big") + 4
    while pos < len(stream):
        end = pos + 11 + int.from_bytes(stream[pos + 1:pos + 4], "big")
        assert end + 4 <= len(stream), "truncated FLV tag"
        assert int.from_bytes(stream[end:end + 4], "big") == end - pos
        if stream[pos] == 9 and stream[pos + 12] == 1:
            yield pos, stream[pos + 11:end]
        pos = end + 4


def broadcast(path, frequency, console=None):
    stream = sample(frequency)
    assert b"private-marker" in stream
    frames = list(video_frames(stream))
    # The progress file confirms the first keyframe, not that the relay has
    # drained its input. Keep the second keyframe out of the pipe until every
    # viewer has joined. Splitting by byte count let new viewers race a GOP.
    first, split, *_ = [pos for pos, frame in frames if frame.startswith(b"\x17\x01")]
    assert first == frames[0][0]
    with ExitStack() as stack:
        request(stack, VIEWERS[0], path, 503, console)
        request(stack, VIEWERS[0], "/live/not-the-link.flv", 404, console)
        ns = ["nsenter", "-t", str(console), "-n"] if console else []
        endpoint = "203.0.113.7:1935" if console else f"{ROUTER}:11935"
        sender = stack.enter_context(sp.Popen(
            [*ns, *FF, "-analyzeduration", "100000", "-probesize", "32768", "-f", "flv", "-i", "pipe:0",
             "-c", "copy", "-flush_packets", "1", "-f", "flv", f"rtmp://{endpoint}/app/consolelive"],
            stdin=sp.PIPE))
        sender.stdin.write(stream[:split])
        sender.stdin.flush()
        wait_for(lambda: (RUNTIME / "progress").exists(), "first keyframe")
        session = (RUNTIME / "session").read_text()
        viewers = [request(stack, peer, path, 200, console) for peer in VIEWERS[:8]]
        # The response can arrive just before the status file is replaced.
        wait_for(lambda: status()[1:] == ["8", "subnet", "8"], "viewer count")
        request(stack, VIEWERS[8], path, 503, console)
        if console:
            toggle_chat(ns)
            assert (RUNTIME / "session").read_text() == session
        with ThreadPoolExecutor(max_workers=len(viewers)) as clients:
            reads = [clients.submit(viewer.read) for viewer in viewers]
            sender.stdin.write(stream[split:])
            sender.stdin.close()
            assert sender.wait(timeout=5) == 0
            received = [job.result(timeout=6) for job in reads]
        assert len(set(received)) == 1, "viewers received different media"
        media = received[0]
        assert media.startswith(b"FLV") and b"private-marker" not in media
        expected = [frame for pos, frame in frames if pos >= split]
        assert [frame for _, frame in video_frames(media)] == expected, "missing or altered video frames"
        hashes = run(*FF, "-f", "flv", "-i", "pipe:0", "-map", "0:v", "-map", "0:a",
                     "-f", "streamhash", "-hash", "sha256", "-", data=media).splitlines()
        assert len(hashes) == 2
        wait_for(lambda: not (RUNTIME / "session").exists(), "viewer shutdown")
        assert not (RUNTIME / "progress").exists()
        print(f"8 viewers received the same {len(media)} bytes of decodable video and audio")
        return session, hashes


def toggle_chat(ns):
    init = Path("tree/etc/init.d/consolelive").read_text()
    worker = (RUNTIME / "worker").read_text()
    check_port = ("nft", "get", "element", "ip", "consolelive", "ps5_chat_ports", "{ 6667 }")
    run(*check_port)
    for enabled in (0, 1, 1):
        run("busybox", "ash", "-c", init + f"\nsync_ps5_chat {enabled}")
        present = sp.run(check_port, capture_output=True, timeout=3).returncode == 0
        assert present == bool(enabled), "PS5 chat rule did not follow the saved setting"
        assert (RUNTIME / "worker").read_text() == worker
    console_chat(ns)
    print("PS5 chat toggled and received during playback with eight connected viewers")


def console_chat(ns):
    # Use the installed worker with no Live Management source and no viewer.
    # The mock has only non-sensitive, local console settings.
    uci = Path("uci")
    uci.write_text(f"""#!/bin/sh
case "$3" in
    consolelive.main.publisher) echo {PS5} ;;
    consolelive.main.enabled|consolelive.main.approved|consolelive.main.ps5_redirect|consolelive.main.ps5_chat) echo 1 ;;
    *) exit 1 ;;
esac
""")
    uci.chmod(0o700)
    env = dict(os.environ, PATH=str(Path.cwd()) + ":" + os.environ["PATH"],
               CONSOLELIVE_NETWORK=ROUTER + "/28", CONSOLELIVE_ADDRESS=ROUTER)
    probe = r"""
import socket
with socket.create_connection(("203.0.113.7", 6667), timeout=3) as sock:
    sock.sendall(b"NICK console\r\nJOIN #local\r\n")
    with sock.makefile("rb") as stream:
        for line in stream:
            if b" PRIVMSG " in line:
                print(line.decode().strip(), flush=True)
                break
"""
    sys.path.insert(0, str(Path("tree/usr/libexec/livepanel").resolve()))
    import primary
    primary.PS5_SOCKET = str(RUNTIME / "ps5.sock")
    with sp.Popen([sys.executable, "-B", "tree/usr/libexec/consolelive-chat.py", RUNTIME], env=env) as chat:
        try:
            ready_file = RUNTIME / "irc"
            wait_for(lambda: ready_file.exists() and ready_file.read_text() == "ready 0\n",
                     "packaged PS5 chat listener")
            with sp.Popen([*ns, sys.executable, "-c", probe], stdout=sp.PIPE) as console:
                wait_for(lambda: ready_file.read_text() == "ready 1\n", "simulated console join")
                identity = primary.fingerprint((RUNTIME / "session").read_text().strip())
                assert identity
                output = primary.ConsoleOutput(identity, ["bili"])
                try:
                    assert output.send("bili", "local test")
                finally:
                    output.close()
                line, _ = console.communicate(timeout=4)
                assert b" PRIVMSG #local :local test" in line
                wait_for(lambda: ready_file.read_text() == "ready 0\n", "simulated console leave")
                assert (RUNTIME / "chat").read_text().split()[-1] == "0"
                assert not (RUNTIME / "comments").exists()
        finally:
            chat.terminate()
            chat.wait(timeout=5)
    assert not (RUNTIME / "ps5.sock").exists()


def check():
    network()
    unpack()
    with service():
        wait_for(ready, "listener")
        link = urlsplit(status()[0])
        assert link.hostname == ROUTER and link.port == 18080
        blocked(VIEWERS[0], 11935)
        blocked(OUTSIDE, 18080)
        first, first_hashes = broadcast(link.path, 760)
        wait_for(ready, "reconnect")
        crash_playback()
        assert status() == [link.geturl(), "0", "subnet", "8"]
        second, second_hashes = broadcast(link.path, 990)
        assert first != second and first_hashes[1] != second_hashes[1]
        wait_for(ready, "restart after second session")
    with ps5_host() as pid, service(redirect=True, device="veth0", publisher=PS5, chat=True):
        wait_for(ready, "listener with PS5 redirect")
        rules = run("nft", "list", "chain", "ip", "consolelive", "redirect_ps5").decode()
        assert 'iifname "veth0"' in rules and "ip saddr " + PS5 in rules
        assert "tcp dport 1935" in rules and "redirect to :11935" in rules
        assert "tcp dport @ps5_chat_ports" in rules and "redirect to :6667" in rules
        fwd = run("nft", "list", "chain", "ip", "consolelive", "block_forward").decode()
        assert 'iifname "veth0"' in fwd and "ip saddr " + PS5 in fwd
        assert "tcp dport 1935" in fwd and "reject with tcp reset" in fwd
        assert "tcp dport @ps5_chat_ports" in fwd and "reject with tcp reset" in fwd
        protect = run("nft", "list", "chain", "ip", "consolelive", "protect").decode()
        assert "tcp dport @ps5_chat_ports" in protect and "drop" in protect
        broadcast(urlsplit(status()[0]).path, 680, console=pid)
        assert run("nft", "list", "chain", "ip", "consolelive", "redirect_ps5").decode() == rules
        wait_for(ready, "listener after PS5 redirect probe")
    rules = json.loads(run("nft", "-j", "list", "chain", "inet", "test_lan", "check"))["nftables"]
    counts = [expr["counter"]["packets"] for item in rules
              for expr in item.get("rule", {}).get("expr", []) if "counter" in expr]
    assert counts == [0], f"unexpected traffic outside the two test services: {counts}"
    print("LAN isolation, access, capacity, link reuse, session cleanup and restart passed")


if __name__ == "__main__":
    if sys.flags.optimize:
        sys.exit("run without -O")
    os.environ["PATH"] += ":/usr/sbin:/sbin"
    if sys.argv[1:] in ([], ["--hd"]):
        os.execvp("unshare", ["unshare", "-Urnmpf", "--mount-proc", "--kill-child",
                                sys.executable, "-B", str(Path(__file__).resolve()), "--isolated", *sys.argv[1:]])
    if sys.argv[1:] not in (["--isolated"], ["--isolated", "--hd"]):
        sys.exit("usage: python3 -B tests/lan.py [--hd]")
    with tempfile.TemporaryDirectory() as folder:
        os.chdir(folder)
        check()
