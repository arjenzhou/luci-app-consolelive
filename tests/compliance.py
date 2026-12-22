"""Only temporary local repositories. No GitHub login, remote service or deployment."""
from contextlib import chdir
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT), str(ROOT / "root/usr/libexec")]
from scripts import compliance
from consolelive_ingest import check_network


class SourceChecks(unittest.TestCase):
    def test_reviewed_media_are_bound_to_path_and_content(self):
        for name in compliance.REVIEWED_MEDIA:
            with self.subTest(name=name):
                path = ROOT / name
                size = path.stat().st_size
                compliance.check_source(name, size, path.read_bytes)
                with self.assertRaisesRegex(compliance.Denied, "unreviewed demo"):
                    compliance.check_source(name, size, lambda: bytes(size))
                with self.assertRaisesRegex(compliance.Denied, "oversize"):
                    compliance.check_source("other.mp4", size, path.read_bytes)
                self.assertNotIn(path, compliance.package_files().values())

    def test_local_hosts_only(self):
        check_network("192.168.10.1", "192.168.10.1/24", "192.168.10.2", "192.168.10.3")
        for source in ("", "192.168.10.0", "192.168.10.1", "192.168.10.255", "10.0.0.1",
                       "203.0.113.24", "192.168.10.2\n", "127.0.0.1", "::1"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                check_network("192.168.10.1", "192.168.10.0/24", source)
        for peer in ("192.168.10.1", "192.168.0.2", "203.0.113.7"):
            with self.assertRaises(ValueError):
                check_network("192.168.10.1", "192.168.10.0/24", "192.168.10.2", peer)
        with self.assertRaises(ValueError):
            check_network("203.0.113.1", "203.0.113.0/24", "203.0.113.2")

    def test_regression_signatures(self):
        for marker in ("official permission", "local text"):
            compliance.check_text("example", marker.encode())
        for marker in ("dnat" + " to :" + "1", "redirect" + " to :" + "1935", "nf_" + "queue",
                       "webcast" + "ChatMessage", "helix/chat/" + "messages",
                       "api.live." + "bilibili.com/room/v1/Room/startLive",
                       "passport." + "bilibili.com/x/passport-login/web/qrcode/generate",
                       "live." + "douyin.com/webcast/room/create",
                       "DYLive" + "Broadcast",
                       "/" + "srv/projects/example",
                       "/" + "home/dev/work",
                       "SESS" + "DATA=" + "X" * 12,
                       "-----BEGIN " + "PRIVATE KEY-----", "\0"):
            with self.subTest(marker=marker[:3]), self.assertRaises(compliance.Denied):
                compliance.check_text("example", marker.encode())

    def test_no_unlisted_files_in_installation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "extra").write_text("unexpected")
            with self.assertRaises(compliance.Denied):
                compliance.installed(root)

    def test_inactive_default_and_explicit_listener(self):
        base = ROOT / "root"
        default = (base / "etc/config/consolelive").read_text()
        for name in ("enabled", "approved", "ps5_redirect", "bili_chat", "ps5_chat"):
            self.assertIn("option " + name + " '0'", default)
        script = (base / "usr/libexec/consolelive").read_text()
        self.assertIn('ip saddr $publisher ct status != dnat counter accept', script)
        self.assertIn('ip daddr $router tcp dport 11935 drop', script)
        self.assertNotIn("option http_scope 'subnet'", default)
        self.assertIn('config_get http_scope main http_scope device', script)
        self.assertIn('config_get http_limit main http_limit 8', script)
        self.assertIn('ip saddr $viewers ct status != dnat accept', script)
        self.assertIn('ip daddr $router tcp dport 18080 drop', script)
        self.assertIn('config_get_bool ps5_redirect main ps5_redirect 0', script)
        self.assertIn('chain redirect_ps5', script)
        self.assertIn('ip saddr $publisher tcp dport 1935 redirect to :11935', script)
        self.assertIn('chain block_forward', script)
        self.assertIn('ip saddr $publisher tcp dport 1935 reject with tcp reset', script)
        self.assertIn('config_get_bool ps5_chat main ps5_chat 0', script)
        self.assertIn('set ps5_chat_ports { type inet_service; $chat_ports }', script)
        self.assertIn('elements = { 6667 }', script)
        self.assertIn('ip saddr $publisher tcp dport @ps5_chat_ports redirect to :6667', script)
        self.assertIn('ip saddr $publisher tcp dport @ps5_chat_ports reject with tcp reset', script)
        self.assertIn('ip daddr $router tcp dport @ps5_chat_ports drop', script)
        init = (base / "etc/init.d/consolelive").read_text()
        self.assertIn('sync_ps5_chat "$ps5_chat"', init)
        self.assertIn('flush set ip consolelive ps5_chat_ports', init)
        self.assertIn('add element ip consolelive ps5_chat_ports { 6667 }', init)
        self.assertRegex(init, r'chat_digest=\$\(settings_digest .* ps5_chat ')
        self.assertNotRegex(init, r'media_digest=\$\(settings_digest .* ps5_chat ')
        self.assertIn('type nat hook prerouting', script)
        self.assertLess(script.index('consolelive_ingest.py'), script.index('nft -f'))
        self.assertIn('config_get publisher main publisher', script)
        self.assertIn('config_get_bool approved main approved 0', script)


class HistoryChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.client = self.tmp / "client"
        self.server = self.tmp / "remote.git"
        self.client.mkdir()
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.tmp), "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_ALLOW_PROTOCOL": "file", "LC_ALL": "C"}
        self.run_git("init", "-q", "-b", "main")
        self.run_git("config", "user.name", "Offline review")
        self.run_git("config", "user.email", "review@example.invalid")
        self.run_git("init", "-q", "--bare", "-b", "main", str(self.server))
        hooks = str(ROOT / ".githooks")
        self.run_git("--git-dir", str(self.server), "config", "core.hooksPath", hooks)
        self.run_git("remote", "add", "test", str(self.server))

    def run_git(self, *args, fail=False):
        proc = subprocess.run(["git", *args], env=self.env, cwd=self.client, capture_output=True,
                              timeout=10, text=True)
        if fail:
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
            self.assertIn("ConsoleLive rejected", proc.stderr)
        else:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    def record(self, text, name="file.md", message="test"):
        (self.client / name).write_text(text)
        self.run_git("add", "--all")
        self.run_git("commit", "-qm", message)
        return self.run_git("rev-parse", "HEAD")

    def history_scan(self, repo=None):
        return subprocess.run([sys.executable, "-IB", str(ROOT / "scripts/compliance.py"), "--history"],
                              env=self.env, cwd=repo or self.client, capture_output=True, timeout=10, text=True)

    def test_clean_history_needs_no_approval_files(self):
        first = self.record("first version")
        self.run_git("push", "test", "main")
        self.assertEqual(self.run_git("--git-dir", str(self.server), "rev-parse", "main"), first)
        for repo in (self.client / ".git", self.server):
            self.assertFalse((repo / "consolelive-reviewed").exists())
        # An older checkout may still contain a list that predates the new commit.
        (self.client / ".git" / "consolelive-reviewed").write_text(first + "\n")
        second = self.record("changed")
        scan = self.history_scan()
        self.assertEqual(scan.returncode, 0, scan.stderr)
        self.run_git("push", "test", "main")
        self.assertEqual(self.run_git("--git-dir", str(self.server), "rev-parse", "main"), second)
        self.assertEqual((self.client / ".git" / "consolelive-reviewed").read_text(), first + "\n")

    def test_shallow_history_is_rejected(self):
        self.record("first")
        self.record("second")
        clone = self.tmp / "shallow"
        self.run_git("clone", "-q", "--depth=1", self.client.as_uri(), str(clone))
        result = self.history_scan(clone)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("complete history", result.stderr)

    def test_reviewed_preview_cannot_be_reused_under_another_path(self):
        path = self.client / "docs/media/ConsoleLive-preview.webp"
        path.parent.mkdir(parents=True)
        path.write_bytes((ROOT / "docs/media/ConsoleLive-preview.webp").read_bytes())
        self.record("demo")
        self.assertEqual(self.history_scan().returncode, 0)
        (self.client / "other.webp").write_bytes(path.read_bytes())
        self.record("copied")
        self.run_git("push", "test", "main", fail=True)

    def test_retired_media_is_only_accepted_in_ancestors(self):
        name = "docs/media/ConsoleLive-demo.mp4"
        path = self.client / name
        path.parent.mkdir(parents=True)
        path.write_bytes((ROOT / "docs/media/ConsoleLive-preview.webp").read_bytes())
        old = self.record("old demo")
        path.unlink()
        current = self.record("retired demo")
        preview = compliance.REVIEWED_MEDIA["docs/media/ConsoleLive-preview.webp"]
        with patch.dict(compliance.HISTORICAL_MEDIA, {name: preview}), chdir(self.client):
            compliance.check_history({current})
            with self.assertRaises(compliance.Denied):
                compliance.check_history({old, current})

    def test_intermediate_unsafe_commit_even_when_tip_is_clean(self):
        self.record("webcast" + "ChatMessage")
        self.record("fixed")
        scan = self.history_scan()
        self.assertNotEqual(scan.returncode, 0)
        self.assertIn("non-public collection", scan.stderr)
        self.run_git("push", "test", "HEAD:refs/heads/next", fail=True)
        self.run_git("push", "test", "HEAD:refs/tags/example", fail=True)
        self.assertEqual(self.run_git("--git-dir", str(self.server), "for-each-ref"), "")

    def test_rejected_blob_and_message(self):
        self.record("fake", name="data.apk")
        self.run_git("push", "test", "main", fail=True)
        self.run_git("rm", "-q", "data.apk")
        (self.client / "file.md").write_text("clean")
        self.run_git("add", "file.md")
        self.run_git("commit", "-q", "--amend", "-m", "user:write:" + "chat")
        self.run_git("push", "test", "main", fail=True)

    def test_mixed_push_checks_every_ref(self):
        self.record("clean")
        self.run_git("switch", "-qc", "other")
        self.record("binary\0payload")
        self.run_git("switch", "-q", "main")
        self.run_git("push", "test", "main", "other", fail=True)
        self.assertEqual(self.run_git("--git-dir", str(self.server), "for-each-ref"), "")

    def test_symlink_rejected_on_client_and_server(self):
        self.record("clean")
        (self.client / "link").symlink_to("file.md")
        self.run_git("add", "link")
        self.run_git("commit", "-qm", "link")
        self.assertNotEqual(self.history_scan().returncode, 0)
        self.run_git("push", "test", "main", fail=True)

    def test_noncommit_tag_and_unexpected_reference(self):
        self.record("clean")
        self.run_git("tag", "-a", "annotated", "-m", "tag message")
        self.run_git("push", "test", "refs/tags/annotated", fail=True)
        self.run_git("push", "test", "HEAD:refs/other/test", fail=True)


if __name__ == "__main__":
    unittest.main()
