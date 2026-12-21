"""Check the final release attachments without installing or publishing them."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import tarfile

root = Path(__file__).resolve().parents[1]


def release(*args):
    return subprocess.run(["sh", "scripts/release.sh", *args], cwd=root,
                          capture_output=True, text=True)


def check(directory):
    tag = release("tag")
    tag.check_returncode()
    version = tag.stdout.strip().removeprefix("v")
    for invalid in (version, "v" + version + "-test", "v" + version + "0"):
        assert release("check", invalid).returncode != 0
    pkg = f"luci-app-consolelive-{version}.apk"
    folder = f"consolelive-{version}"
    archive = folder + ".tar.gz"
    assets = {pkg, pkg + ".sha256", archive, archive + ".sha256", "consolelive.pem"}
    assert {p.name for p in directory.iterdir()} == assets
    notes = release("notes", "example/repo")
    notes.check_returncode()
    for name in assets:
        path = directory / name
        assert path.is_file() and not path.is_symlink()
        assert f"/releases/download/v{version}/{name})" in notes.stdout
    for name in (pkg, archive):
        digest = sha256((directory / name).read_bytes()).hexdigest()
        assert (directory / (name + ".sha256")).read_text() == f"{digest}  {name}\n"
    expected = {"install.sh": root / "scripts/install.sh", pkg: directory / pkg,
                pkg + ".sha256": directory / (pkg + ".sha256"),
                "keys/consolelive.pem": directory / "consolelive.pem"}
    with tarfile.open(directory / archive, "r:gz") as tar:
        assert sorted(tar.getnames()) == sorted(f"{folder}/{key}" for key in expected)
        for name, path in expected.items():
            item = tar.getmember(f"{folder}/{name}")
            assert item.isfile() and item.uid == item.gid == 0
            assert item.mode == (0o755 if name == "install.sh" else 0o644)
            assert tar.extractfile(item).read() == path.read_bytes()
    print("Verified APK, public key, archive, both checksums and release links")


if __name__ == "__main__":
    if sys.flags.optimize:
        sys.exit("run without -O")
    check(Path(sys.argv[1]))
