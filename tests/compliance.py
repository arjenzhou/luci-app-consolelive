"""Only temporary local repositories. No GitHub login, remote service or deployment."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT), str(ROOT / "root/usr/libexec")]
from scripts import compliance
from consolelive_ingest import check_network


class SourceChecks(unittest.TestCase):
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
        self.assertIn('tcp dport 6667 redirect to :6667', script)
        self.assertIn('tcp dport 6667 reject with tcp reset', script)
        self.assertIn('ip daddr $router tcp dport 6667 drop', script)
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
        self.run_git("config", "core.hooksPath", hooks)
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

    def approve_fixture(self, *commits, server=True):
        for repo in ([self.client / ".git", self.server] if server else [self.client / ".git"]):
            (repo / "consolelive-reviewed").write_text("\n".join(commits) + "\n")

    def test_local_and_server_approval_independent(self):
        first = self.record("approved example")
        self.run_git("push", "test", "main", fail=True)
        self.approve_fixture(first, server=False)
        self.run_git("push", "test", "main", fail=True)
        self.approve_fixture(first)
        self.run_git("push", "test", "main")
        second = self.record("changed")
        self.run_git("push", "--no-verify", "test", "main", fail=True)
        self.assertEqual(self.run_git("--git-dir", str(self.server), "rev-parse", "main"), first)
        self.approve_fixture(first, second)
        self.run_git("push", "test", "main")
        self.assertEqual(self.run_git("--git-dir", str(self.server), "rev-parse", "main"), second)

    def test_intermediate_unsafe_commit_even_when_tip_is_clean(self):
        bad = self.record("webcast" + "ChatMessage")
        good = self.record("fixed")
        self.approve_fixture(bad, good)
        self.run_git("push", "test", "HEAD:refs/heads/next", fail=True)
        self.run_git("push", "--no-verify", "test", "HEAD:refs/tags/example", fail=True)
        self.assertEqual(self.run_git("--git-dir", str(self.server), "for-each-ref"), "")

    def test_rejected_blob_and_message(self):
        bad = self.record("fake", name="data.apk")
        self.approve_fixture(bad)
        self.run_git("push", "test", "main", fail=True)
        self.run_git("rm", "-q", "data.apk")
        (self.client / "file.md").write_text("clean")
        self.run_git("add", "file.md")
        self.run_git("commit", "-q", "--amend", "-m", "user:write:" + "chat")
        self.approve_fixture(self.run_git("rev-parse", "HEAD"))
        self.run_git("push", "--no-verify", "test", "main", fail=True)

    def test_noncommit_tag_and_unexpected_reference(self):
        first = self.record("approved")
        self.approve_fixture(first)
        self.run_git("tag", "-a", "annotated", "-m", "unreviewed message")
        self.run_git("push", "test", "refs/tags/annotated", fail=True)
        self.run_git("push", "--no-verify", "test", "HEAD:refs/other/test", fail=True)


if __name__ == "__main__":
    unittest.main()
