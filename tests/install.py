"""Run the package lifecycle and status reads with mock UCI, nft and init services."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RPC = ROOT / "root/usr/libexec/rpcd/consolelive"
POST = ROOT / "scripts/post-install"
INSTALL = ROOT / "scripts/install.sh"


class Migration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.calls = self.base / "calls"
        self.state = self.base / "settings"
        self.state.mkdir()
        self.work = self.base / "run"
        self.work.mkdir()
        self.cfg = self.base / "config"
        self.cfg.touch()
        self.panel_cfg = self.base / "panel-config"
        self.panel_cfg.touch()
        # No system UCI, init, firewall or OpenWrt paths are used.
        self.script = POST.read_text().replace("/etc/init.d/consolelive", "mock_service")
        self.script = self.script.replace("/etc/init.d/livepanel", "mock_panel")
        self.script = self.script.replace("/etc/init.d/rpcd", "mock_rpc")
        self.script = self.script.replace("/var/run/consolelive", "./run")
        self.script = self.script.replace("/tmp/luci-indexcache*", "./cache-*")
        self.script = self.script.replace("/etc/config/consolelive", "./config")
        self.script = self.script.replace("/etc/config/livepanel", "./panel-config")
        self.assertFalse(any(token in self.script for token in ("/etc/", "/tmp/", "/var/")))
        self.stubs = """
mock_service() { echo service "$@" >> calls; }
mock_panel() { echo panel "$@" >> calls; }
mock_rpc() { echo rpc "$@" >> calls; }
nft() { echo nft "$@" >> calls; }
uci() {
    if [ "$1" = "-q" ]; then shift; fi
    case "$1" in
        get) test -f "settings/$2" ;;
        delete) rm -f "settings/$2" ;;
        set) printf '%s' "${2#*=}" > "settings/${2%=*}" ;;
        commit) echo commit "$2" >> calls ;;
        *) return 1 ;;
    esac
}
"""

    def execute(self, **env):
        subprocess.run(["sh", "-c", self.stubs + self.script], cwd=self.base,
                       check=True, env={"PATH": os.environ["PATH"], **env})

    def test_upgrading_stops_old_rules_and_forgets_deprecated_secrets(self):
        for name in ("enabled", "ps5", "chat", "client_id", "token", "socket_key", "route_irc", "key"):
            (self.state / ("consolelive.main." + name)).write_text("legacy")
        (self.work / "twitch-oauth.json").touch()
        (self.work / "comments").touch()
        (self.work / "irc").touch()
        (self.work / "ps5.sock").touch()
        (self.work / "owned-target.json").touch()
        self.execute()
        values = {f.name: f.read_text() for f in self.state.iterdir()}
        self.assertEqual(values, {"consolelive.main.enabled": "0", "consolelive.main.approved": "0",
                                  "consolelive.main.bili_chat": "0", "consolelive.main.key": "legacy"})
        self.assertEqual([f.name for f in self.work.iterdir()], ["owned-target.json"])
        calls = self.calls.read_text().splitlines()
        self.assertEqual(calls[0], "service stop")
        self.assertIn("nft delete table ip consolelive_chat", calls)
        self.assertIn("nft delete table ip consolelive", calls)
        self.assertLess(calls.index("commit consolelive"), calls.index("service start"))
        self.assertEqual(self.cfg.stat().st_mode & 0o777, 0o600)

    def test_reinstall_preserves_explicit_configuration(self):
        for name in ("enabled", "bili_chat", "approved", "ps5_chat"):
            (self.state / ("consolelive.main." + name)).write_text("1")
        self.execute()
        self.assertEqual(len(list(self.state.iterdir())), 4)
        self.assertTrue(all(f.read_text() == "1" for f in self.state.iterdir()))

    def test_image_build_never_changes_host(self):
        self.execute(IPKG_INSTROOT="/image")
        self.assertFalse(self.calls.exists())
        self.assertFalse(list(self.state.iterdir()))


class MediaStartup(unittest.TestCase):
    def test_ps5_chat_does_not_depend_on_a_primary_source_or_restart_video(self):
        script = (ROOT / "root/etc/init.d/consolelive").read_text()
        script = script.replace(". /lib/functions/network.sh", ":")
        script = script.replace("/usr/libexec/", "./root/usr/libexec/")
        stubs = """
start_accounts() { :; }
config_load() { :; }
config_get_bool() {
    case "$1" in
        enabled) enabled=1 ;;
        approved) approved=1 ;;
        ps5_redirect) ps5_redirect=$PS5 ;;
        ps5_chat) ps5_chat=$DISPLAY_CHAT ;;
        chat) chat=0 ;;
        ext_chat) ext_chat=0 ;;
    esac
}
config_get() {
    case "$1" in
        publisher) publisher=192.168.50.66 ;;
        interface) interface=lan ;;
        mode) mode=http ;;
        value) case "$3" in ps5_chat) value=$DISPLAY_CHAT ;; *) value= ;; esac ;;
    esac
}
network_get_device() { device=br-lan; }
network_get_ipaddr() { router=192.168.50.1; }
network_get_subnet() { subnet=192.168.50.1/24; }
procd_open_instance() { instance=$1; }
procd_set_param() {
    if [ "$1" = env ]; then printf '%s %s %s\n' "$instance" "$2" "$4"; fi
}
procd_close_instance() { :; }
nft() { return 1; }
start_service
"""
        with tempfile.TemporaryDirectory() as work:
            script = script.replace("/var/run/consolelive", work)

            def instances(ps5, chat):
                return subprocess.check_output(
                    ["sh", "-c", script + stubs], cwd=ROOT, text=True, timeout=3,
                    env={"PS5": ps5, "DISPLAY_CHAT": chat}).splitlines()

            media, = instances("1", "0")
            active, comments = instances("1", "1")
            self.assertEqual(media, active)
            self.assertTrue(comments.startswith("comments CONSOLELIVE_CONFIG="))
            self.assertIn("CONSOLELIVE_NETWORK=192.168.50.1/24", comments)
            self.assertEqual(len(instances("0", "1")), 1)

    def test_output_must_be_explicit_before_starting_media(self):
        # Stop at the first network lookup, before procd or runtime files.
        init = (ROOT / "root/etc/init.d/consolelive").read_text()
        init = init.replace(". /lib/functions/network.sh", ":")
        init = init.replace("/usr/libexec/", "./root/usr/libexec/")
        stubs = """
start_accounts() { :; }
config_load() { :; }
config_get_bool() { enabled=1; approved=1; }
config_get() {
    case "$1" in
        publisher) publisher=192.168.50.66 ;;
        interface) interface=lan ;;
        mode) mode=${TEST_MODE:-$4} ;;
    esac
}
logger() { :; }
network_get_device() { echo media; return 1; }
start_service
"""
        for mode in ("", "other", "rtmp http", "http", "lan", "rtmp", "studio"):
            with self.subTest(mode=mode):
                result = subprocess.check_output(
                    ["sh", "-c", init + stubs], cwd=ROOT, env={"TEST_MODE": mode}, text=True, timeout=3)
                self.assertEqual(result, "media\n" if mode in ("http", "lan", "rtmp", "studio") else "")


class Rpc(unittest.TestCase):
    def test_connection_status_has_only_selected_public_references(self):
        script = RPC.read_text().replace(". /usr/share/libubox/jshn.sh", ":").replace(". /lib/functions.sh", ":")
        stubs = """
json_init() { :; }
json_add_string() { printf '%s=%s\n' "$1" "$2"; }
json_add_int() { json_add_string "$@"; }
json_add_boolean() { json_add_string "$@"; }
json_add_array() { printf 'array=%s\n' "$1"; }
json_close_array() { :; }
json_dump() { :; }
uci() {
    case "$3" in
        consolelive.main.mode) echo studio ;;
        consolelive.main.ext_chat) echo "$CHAT" ;;
        consolelive.main.ext_chat_ref) echo "$REF" ;;
        *key*) echo secret ;;
        *) echo 0 ;;
    esac
}
config_load() { [ "$1" = consolelive ]; }
config_foreach() { for s in selected paused bad direct; do "$1" "$s"; done; }
config_get() {
    case "$2:$3" in
        direct:kind) kind=rtmp ;;
        *:kind) kind=external ;;
        paused:enabled) enabled=0 ;;
        *:enabled) enabled=1 ;;
        selected:service_ref) ref=aaaaaaaaaaaaaaaaaaaaaaaa ;;
        bad:service_ref) ref=nonpublic ;;
        *:service_ref) ref=bbbbbbbbbbbbbbbbbbbbbbbb ;;
        *) echo secret ;;
    esac
}
"""
        with tempfile.TemporaryDirectory() as name:
            for enabled, ref, shown in (("0", "c" * 24, False), ("1", "bad", False), ("1", "c" * 24, True)):
                result = subprocess.check_output(
                    ["sh", "-c", stubs + script.replace("/var/run/consolelive", name),
                     "rpc", "call", "status"], env={"CHAT": enabled, "REF": ref}, input="{}\n", text=True, timeout=3)
                self.assertIn("connection_version=1", result)
                self.assertIn("array=saved_services", result)
                self.assertIn("=" + "a" * 24, result)
                self.assertNotIn("b" * 24, result)
                self.assertNotIn("nonpublic", result)
                self.assertNotIn("secret", result)
                self.assertEqual("ext_chat_ref=" in result, shown)

    def test_console_reports_delivery_only_for_a_joined_current_session(self):
        script = RPC.read_text().replace(". /usr/share/libubox/jshn.sh", ":")
        stubs = """
json_init() { :; }
json_add_string() { printf '%s=%s\n' "$1" "$2"; }
json_add_int() { json_add_string "$@"; }
json_add_boolean() { json_add_string "$@"; }
json_dump() { :; }
uci() {
    case "$3" in
        consolelive.main.enabled|consolelive.main.ps5_redirect|consolelive.main.ps5_chat) echo 1 ;;
        *) echo 0 ;;
    esac
}
nft() { [ "$*" = "get element ip consolelive ps5_chat_ports { 6667 }" ] && [ "$RULE" = 1 ]; }
"""
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            for path in ("worker", "chat_pid"):
                (work / path).write_text(str(os.getpid()) + "\n")
            (work / "session").write_text("current\n")
            (work / "progress").write_text("frame=5\naudio_volume=150\n")
            for rule, epoch, clients, sent, expected in (
                ("1", "current", 1, 1, "1"), ("1", "previous", 1, 1, "0"),
                ("1", "current", 0, 1, "0"), ("1", "current", 1, 0, "0"),
                ("0", "current", 1, 1, "0")
            ):
                (work / "irc").write_text(f"ready {clients}\n")
                (work / "chat").write_text(f"off 0 0 {epoch} feed {sent}\n")
                result = subprocess.check_output(
                    ["sh", "-c", stubs + script.replace("/var/run/consolelive", name),
                     "rpc", "call", "status"], env={"RULE": rule}, input="{}\n", text=True, timeout=3)
                data = dict(line.split("=", 1) for line in result.splitlines())
                self.assertEqual(data["chat_sources"], "0")
                self.assertEqual(data["volume"], "100")
                self.assertEqual(data["audio_volume"], "150")
                self.assertEqual(data["ps5_sent"], expected)
                self.assertEqual(data["irc"], "ready" if rule == "1" else "rules")
                self.assertEqual(data["irc_clients"], str(clients) if rule == "1" else "0")

    def test_diagnostics_do_not_invent_an_output(self):
        script = RPC.read_text().replace(". /usr/share/libubox/jshn.sh", ":")
        stubs = """
json_init() { :; }
json_add_string() { if [ "$1" = mode ]; then printf '%s' "$2"; fi; }
json_add_int() { :; }
json_add_boolean() { :; }
json_dump() { :; }
uci() {
    [ "$3" = consolelive.main.mode ] && [ -n "$TEST_MODE" ] || return 1
    printf '%s' "$TEST_MODE"
}
awk() { :; }
nft() { :; }
"""
        for mode, expected in (("", ""), ("other", ""), ("http", "http"), ("rtmp", "rtmp")):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                out = subprocess.check_output(
                    ["sh", "-c", stubs + script.replace("/var/run/consolelive", directory),
                     "rpc", "call", "diagnose"], env={"TEST_MODE": mode}, input="{}\n", text=True, timeout=3)
                self.assertEqual(out, expected)

    def test_rpc_methods_match_acl(self):
        methods = subprocess.check_output(["sh", str(RPC), "list"])
        acl = json.loads((ROOT / "root/usr/share/rpcd/acl.d/luci-app-consolelive.json").read_text())
        view = acl["luci-app-consolelive"]["read"]["ubus"]["consolelive"]
        control = acl["luci-app-consolelive-admin"]["write"]["ubus"]["consolelive"]
        self.assertEqual(set(view), {"status", "diagnose", "comments", "studio"})
        self.assertEqual(set(control), {"account", "control", "pair_chat", "volume"})
        self.assertEqual(json.loads(methods)["volume"], {"level": 0})
        self.assertEqual(set(json.loads(methods)), set(view + control))

    def test_comments_only_for_live_session(self):
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            pid = str(os.getpid()) + "\n"
            for path in ("worker", "chat_pid"):
                (work / path).write_text(pid)
            (work / "session").write_text("current\n")
            (work / "progress").write_text("frame=5\n")
            (work / "comments").write_text('{"rows":[{"text":"local"}]}')
            script = RPC.read_text().replace("/var/run/consolelive", name)
            for state, epoch, expected in (("ready", "old", []), ("login", "current", []),
                                           ("ready", "current", [{"text": "local"}])):
                (work / "chat").write_text(f"{state} 1 0 {epoch} feed\n")
                out = subprocess.check_output(["sh", "-c", script, "rpc", "call", "comments"], input=b"{}\n")
                self.assertEqual(json.loads(out)["rows"], expected)


class PackagingAndInstaller(unittest.TestCase):
    def test_makefile_and_package_layout(self):
        makefile = (ROOT / "Makefile").read_text()
        self.assertIn("include ../../luci.mk", makefile)
        self.assertIn("LUCI_MINIFY_CSS:=0", makefile)
        self.assertIn("PKG_MAINTAINER:=Zhou Yang <github@arjenzhou.com>", makefile)
        self.assertIn("LUCI_MAINTAINER:=Zhou Yang <github@arjenzhou.com>", makefile)
        self.assertIn("define Package/luci-app-consolelive/conffiles", makefile)
        self.assertIn("define Build/Prepare/luci-app-consolelive", makefile)
        self.assertIn("chmod 0600 $(PKG_BUILD_DIR)/root/etc/config/consolelive "
                      "$(PKG_BUILD_DIR)/root/etc/config/livepanel", makefile)
        self.assertIn("/etc/config/consolelive", makefile)
        self.assertIn("/etc/config/livepanel", makefile)
        self.assertIn("define Package/luci-app-consolelive/postinst", makefile)
        self.assertIn("chmod 600 /etc/config/consolelive", makefile)
        self.assertIn("define Package/luci-app-consolelive/prerm", makefile)
        self.assertIn("define Package/luci-app-consolelive/postrm", makefile)
        self.assertTrue((ROOT / "po/templates/consolelive.pot").is_file())
        self.assertTrue((ROOT / "po/zh_Hans/consolelive.po").is_file())

    def test_openwrt_sync_copies_package_files_only(self):
        with tempfile.TemporaryDirectory() as name:
            luci = Path(name)
            (luci / "applications").mkdir()
            subprocess.run(["sh", str(ROOT / "scripts/openwrt-sync.sh"), str(luci)],
                           check=True, timeout=10)
            dest = luci / "applications/luci-app-consolelive"
            expected = set((ROOT / "scripts/package-files").read_text().splitlines())
            expected.update({"Makefile", "viewer_i18n.py", "po/templates/consolelive.pot", "po/zh_Hans/consolelive.po"})
            self.assertEqual({str(f.relative_to(dest)) for f in dest.rglob("*") if f.is_file()}, expected)
            for rel in expected:
                self.assertEqual((dest / rel).read_bytes(), (ROOT / rel).read_bytes())
            self.assertFalse((dest / "tests").exists())
            self.assertFalse((dest / "docs").exists())
            self.assertFalse((dest / "locales").exists())
            catalog = dest / "po/zh_Hans/consolelive.po"
            catalog.write_text("# managed by Weblate\n")
            other = dest / "po/de/consolelive.po"
            other.parent.mkdir()
            other.write_text("# other language\n")
            stale = dest / "root/stale"
            stale.write_text("old")
            subprocess.run(["sh", str(ROOT / "scripts/openwrt-sync.sh"), str(luci)],
                           check=True, timeout=10)
            self.assertFalse(stale.exists())
            self.assertEqual(catalog.read_text(), "# managed by Weblate\n")
            self.assertEqual(other.read_text(), "# other language\n")

    def test_makefile_and_build_dependencies_match(self):
        makefile = (ROOT / "Makefile").read_text()
        build = (ROOT / "build.sh").read_text()
        make_match = re.search(r"^LUCI_DEPENDS:=(.+)$", makefile, re.M)
        build_match = re.search(r'--info\s+"depends:([^"]+)"', build)
        self.assertIsNotNone(make_match)
        self.assertIsNotNone(build_match)
        make_deps = {token.lstrip("+") for token in make_match.group(1).split()}
        build_tokens = build_match.group(1).split()
        build_deps = {token for token in build_tokens if not token.startswith("!")}
        self.assertEqual(make_deps, build_deps)
        self.assertIn("libffmpeg-full", build_deps)
        self.assertIn("python3-websockets", build_deps)

    def _prepare_bundle(self, base, fail_verify=False):
        bundle = base / "bundle"
        (bundle / "keys").mkdir(parents=True)
        (bundle / "keys/consolelive.pem").write_text("PUBLIC KEY\n")
        pkg = bundle / "luci-app-consolelive-0.3.0-r1.apk"
        pkg.write_bytes(b"fake-apk-payload")
        digest = hashlib.sha256(pkg.read_bytes()).hexdigest()
        (bundle / (pkg.name + ".sha256")).write_text(f"{digest}  {pkg.name}\n")
        installer = bundle / "install.sh"
        installer.write_text(INSTALL.read_text())
        installer.chmod(0o755)

        log = base / "apk.log"
        fake_apk = base / "fake-apk"
        fail_block = 'if [ "$1" = "--keys-dir" ] && [ "$3" = "verify" ]; then exit 1; fi\n' if fail_verify else ""
        fake_apk.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "$*" >> "{log}"\n'
            f"{fail_block}"
            "exit 0\n"
        )
        fake_apk.chmod(0o755)
        keys_dest = base / "sys-keys"
        env = {"PATH": os.environ["PATH"], "APK": str(fake_apk), "APK_KEYS_DIR": str(keys_dest)}
        return bundle, pkg, log, keys_dest, env

    def test_installer_online_verifies_installs_key_and_resolves_deps(self):
        with tempfile.TemporaryDirectory() as name:
            bundle, pkg, log, keys_dest, env = self._prepare_bundle(Path(name))
            subprocess.run(["sh", str(bundle / "install.sh")], env=env, check=True)
            key_installed = keys_dest / "consolelive.pem"
            self.assertTrue(key_installed.is_file())
            self.assertEqual(key_installed.stat().st_mode & 0o777, 0o644)
            calls = log.read_text().splitlines()
            self.assertEqual(calls, [
                f"--keys-dir {bundle / 'keys'} verify {pkg}",
                "update",
                f"add {pkg}",
            ])

    def test_installer_offline_skips_system_key_and_network(self):
        with tempfile.TemporaryDirectory() as name:
            bundle, pkg, log, keys_dest, env = self._prepare_bundle(Path(name))
            subprocess.run(["sh", str(bundle / "install.sh"), "--offline"], env=env, check=True)
            self.assertFalse(keys_dest.exists())
            calls = log.read_text().splitlines()
            self.assertEqual(calls, [
                f"--keys-dir {bundle / 'keys'} verify {pkg}",
                f"--keys-dir {bundle / 'keys'} add --no-network {pkg}",
            ])

    def test_installer_stops_before_copying_key_on_bad_hash_or_signature(self):
        with tempfile.TemporaryDirectory() as name:
            bundle, pkg, log, keys_dest, env = self._prepare_bundle(Path(name))
            pkg.write_bytes(b"tampered")
            proc = subprocess.run(["sh", str(bundle / "install.sh")], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(keys_dest.exists())
            self.assertFalse(log.exists())

        with tempfile.TemporaryDirectory() as name:
            bundle, pkg, log, keys_dest, env = self._prepare_bundle(Path(name), fail_verify=True)
            proc = subprocess.run(["sh", str(bundle / "install.sh")], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(keys_dest.exists())
            self.assertEqual(log.read_text().splitlines(), [
                f"--keys-dir {bundle / 'keys'} verify {pkg}",
            ])


if __name__ == "__main__":
    unittest.main()
