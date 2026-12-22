#!/usr/bin/env python3
"""Offline checks for source files, package contents and reachable Git history."""
import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from viewer_i18n import localize, messages

SOURCES = ("root", "htdocs")
CATALOG = ROOT / "locales/zh_Hans/consolelive.po"
LMO = "usr/lib/lua/luci/i18n/consolelive.zh-cn.lmo"
DISPLAY = "www/livepanel/screen.js"
MAX_SIZE = 1024 * 1024
REVIEWED_MEDIA = {
    "docs/media/ConsoleLive-preview.webp": (
        4_114_040, "43b4bca0b516ba0fd3a0c4d030450ddeaabffc741d7aa326465d022d25b36cab"),
    "docs/screenshots/chat.en.png": (
        105_199, "8fb1785dab0028109539d0d9bca1b8151f99cc6d9253c6ef7f08c78a7be28444"),
    "docs/screenshots/chat.png": (
        109_160, "8c2a89a4aa8ac9f692813dad8f8b427c055091bdc6bcd9199b0542a1f2ad2e1b"),
    "docs/screenshots/lan.en.png": (
        184_451, "921681cfffbcbf8193e4b33305e5857bae9c0cacebb67c90ebe8edf75c35304f"),
    "docs/screenshots/lan.png": (
        227_234, "f878bb3bad61a59d6a8173d1c8ea6b81871078d627c81c538d7e8ce3442248b8"),
    "docs/screenshots/panel.en.png": (
        87_770, "cff7ce9cdbaa1f439680cd6924178cee3607205eb3b4be3f5bdefef3ddeebb33"),
    "docs/screenshots/panel.png": (
        80_055, "13c3143675c5c257990ebf02a30220bdfb7d22830cd3cda54f32ba065c755e2e"),
    "docs/screenshots/studio.en.png": (
        172_799, "5d8a4841cd0dbec9469c1aa3c07c233256d4cea79e73b42c505a043d05fac181"),
    "docs/screenshots/studio.png": (
        170_504, "7a15217b3ae5b3799225027a0cd5f4d36de68e7628c7445ed9b1c7e6a3abd6c0"),
}
HISTORICAL_MEDIA = {
    **REVIEWED_MEDIA,
    "docs/media/ConsoleLive-demo.mp4": (
        28_836_700, "7ffc0d34b45bfad858102b9842b148e91f64720c469ec4fb23c9c188f8ee3b76"),
}
# Match implementation and service indicators in every submitted text file,
# including documentation and commit messages. Do not print matched content.
INDICATORS = {
    "traffic interception": r"\bdnat\s+(?:ip\s+)?to\s+[:0-9$]|\bredirect\s+to\s+(?!:(?:11935|6667)\b)[:0-9$]|\b(?:t[-_]?proxy|nf[-_]?queue)\b",
    "non-public collection": r"web-room/v\d+/dM/gethistory|webcast[_-]?chat[_-]?message|douyinlive(?:-proto|/v\d)|webcast/+im/+fetch",
    "unofficial platform streaming": (
        r"api\.live\.bilibili\.com/+room/+v\d+/+Room/+(?:start|stop)Live"
        r"|api\.live\.bilibili\.com/+xlive/+(?:app|web)-blink"
        r"|passport\.bilibili\.com/+x/+passport-login/+"
        r"|live\.douyin\.com/+webcast/+room/+(?:create|start)"
        r"|webcast\.amemv\.com/+webcast/+"
    ),
    "private sdk symbol": r"\bDYLive(?:SDK|Broadcast|DouyinLogin|Launcher|AppInfoService)\b",
    "chat publication": r"helix/+chat/+messages|user:write[:_]chat",
    "session material": r"(?<!\w)(?:SESSDATA|sessionid_ss|sessionid|bili_jct)\s*=\s*[\w%+-]{6,}",
    "local workspace path": r"(?:/+srv/+projects/+|/+home/+[a-z0-9_.-]+/+|/+Users/+[a-z0-9_.-]+/+)",
    "embedded credential": r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|(?:gh[pousr]_|github_pat_)[0-9a-zA-Z_]{24,}",
}
INDICATORS = {label: re.compile(pattern, re.I) for label, pattern in INDICATORS.items()}
BLOCKED = re.compile(r"(^|/)(?:\.git|\.aws|dist|__pycache__|\.env(?:\..*)?|node_modules)(?:$|/)"
                     r"|\.(?:apk(?:\.sha256)?|pem|key|jks|p12|pfx|pcap(?:ng)?|har|log|py[co]|zip|tar|gz|so|jar|aar)$", re.I)
OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


class Denied(Exception):
    pass


def check_text(label, data):
    if len(data) > MAX_SIZE or b"\0" in data:
        raise Denied(f"{label}: binary or oversize data")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Denied(f"{label}: expected UTF-8 text") from None
    for category, pattern in INDICATORS.items():
        if pattern.search(text):
            raise Denied(f"{label}: {category}")


def check_source(name, size, read, media=REVIEWED_MEDIA):
    """Allow reviewed documentation media only outside the APK."""
    if name in media:
        expected_size, digest = media[name]
        if size != expected_size or hashlib.sha256(read()).hexdigest() != digest:
            raise Denied("unreviewed demo media")
    else:
        if size > MAX_SIZE:
            raise Denied("oversize blob")
        check_text(name, read())


def check_path(name):
    path = PurePosixPath(name)
    if (not name or name != path.as_posix() or path.is_absolute() or ".." in path.parts
            or not name.isprintable() or "\\" in name or BLOCKED.search(name)):
        raise Denied("unreviewable path, artifact, credential file or capture")
    check_text("path", name.encode())


def package_files(base=ROOT):
    manifest = {}
    for name in (base / "scripts/package-files").read_text().splitlines():
        check_path(name)
        origin, rest = name.split("/", 1)
        if origin not in SOURCES:
            raise Denied("package manifest conflict")
        dest = "www/" + rest if origin == "htdocs" else rest
        if dest in manifest:
            raise Denied("package manifest conflict")
        manifest[dest] = base / name
    actual = {file for origin in SOURCES for file in (base / origin).rglob("*")
              if file.is_symlink() or (file.is_file() and "__pycache__" not in file.parts)}
    if not manifest or actual != set(manifest.values()):
        raise Denied("package files differ from the explicit manifest")
    return manifest


def check_translations():
    template = dict(messages(ROOT / "po/templates/consolelive.pot"))
    seed = dict(messages(ROOT / "po/zh_Hans/consolelive.po"))
    local = dict(messages(CATALOG))
    if not template or template != seed or any(seed.values()):
        raise Denied("LuCI translation seed must match the untranslated template")
    if local.keys() != template.keys():
        raise Denied("local translations do not match the template")
    for key, value in local.items():
        if re.search(r"[<>]", key + value):
            raise Denied("UI labels must be plain text")
        if not value or re.findall(r"%[sd]", key) != re.findall(r"%[sd]", value):
            raise Denied("missing translation or mismatched format arguments")


def working():
    for folder, subdirs, files in os.walk(ROOT):
        base = Path(folder)
        for entry in subdirs.copy():
            if base == ROOT and entry in (".git", "dist"):
                subdirs.remove(entry)
                continue
            if (base / entry).is_symlink():
                raise Denied("unexpected source symlink")
            if entry == "__pycache__":
                subdirs.remove(entry)
        for name in files:
            path = base / name
            relative = path.relative_to(ROOT).as_posix()
            check_path(relative)
            if path.is_symlink() or not path.is_file():
                raise Denied(f"{relative}: unexpected file type")
            check_source(relative, path.stat().st_size, path.read_bytes)
    package_files()
    check_translations()


def installed(folder):
    expected = package_files()
    actual = {}
    for path in folder.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise Denied("unexpected installed file type")
        if path.is_file():
            actual[path.relative_to(folder).as_posix()] = path
    if actual.keys() != expected.keys() | {LMO}:
        raise Denied("unexpected or missing installed files")
    check_translations()
    # The only binary in the local package must match a fresh LuCI compilation.
    with tempfile.TemporaryDirectory() as tmp:
        compiled = Path(tmp) / "consolelive.lmo"
        subprocess.run([os.environ.get("PO2LMO") or "po2lmo", CATALOG, compiled], check=True)
        data = compiled.read_bytes()
        if (not data or len(data) > MAX_SIZE or actual[LMO].read_bytes() != data
                or stat.S_IMODE(actual[LMO].stat().st_mode) != 0o644):
            raise Denied("unexpected compiled translation data or permissions")
    for name, source in expected.items():
        data = actual[name].read_bytes()
        check_text(name, data)
        reviewed = source.read_bytes()
        if name == DISPLAY:
            reviewed = localize(reviewed.decode("utf-8"), ROOT / "locales").encode("utf-8")
        if data != reviewed:
            raise Denied(f"{name}: package does not match reviewed source")
        mode = stat.S_IMODE(actual[name].stat().st_mode)
        wanted = 0o600 if name in ("etc/config/consolelive", "etc/config/livepanel") else (
            0o755 if (name in ("etc/init.d/consolelive", "etc/init.d/livepanel",
                               "usr/libexec/consolelive", "usr/libexec/rpcd/consolelive",
                               "usr/libexec/rpcd/livepanel")
                      or name.startswith("www/cgi-bin/")) else 0o644)
        if mode != wanted:
            raise Denied(f"{name}: unexpected permissions")


def metadata(lines):
    """APK scripts are stored in the signed metadata, outside the file tree."""
    expected = {"post-install": "post-install", "post-upgrade": "post-install",
                "pre-deinstall": "pre-deinstall"}
    scripts = {}
    active = None
    in_scripts = False
    for line in lines:
        if line.strip() == "scripts:":
            in_scripts = True
            continue
        if not in_scripts:
            continue
        if not line.startswith(" "):
            break
        if line.startswith("    ") and active:
            scripts[active] += line[4:]
            continue
        match = re.fullmatch(r"  ([a-z-]+): \|\s*", line)
        if not match or match[1] in scripts:
            raise Denied("unexpected APK metadata")
        active = match[1]
        scripts[active] = ""
    if scripts.keys() != expected.keys():
        raise Denied("unexpected APK scripts")
    for name, src in expected.items():
        script = (ROOT / "scripts" / src).read_bytes()
        check_text(src, script)
        if scripts[name].rstrip("\n").encode() != script.rstrip(b"\n"):
            raise Denied(f"unexpected APK script {name}")


def git(*args):
    return subprocess.run(["git", "--no-replace-objects", *args], check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout


def check_history(tips):
    if not tips:
        return
    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise Denied("review requires a complete history")
    for tip in tips:
        if not OID.fullmatch(tip) or git("cat-file", "-t", tip).strip() != b"commit":
            raise Denied("only commit references are accepted")
    checked = set()
    for commit in git("rev-list", *sorted(tips)).decode("ascii").splitlines():
        if not OID.fullmatch(commit):
            raise Denied("invalid commit ID in history")
        check_text(commit[:12], git("cat-file", "commit", commit))
        media = REVIEWED_MEDIA if commit in tips else HISTORICAL_MEDIA
        for entry in git("ls-tree", "-rz", "--full-tree", commit).split(b"\0"):
            if not entry:
                continue
            meta, name = entry.split(b"\t", 1)
            mode, kind, oid = meta.decode("ascii").split()
            if mode not in ("100644", "100755") or kind != "blob":
                raise Denied("links and submodules require separate review")
            path = name.decode("utf-8")
            check_path(path)
            # An approved video blob must still fail under every other path.
            key = (oid, media.get(path))
            if key in checked:
                continue
            check_source(path, int(git("cat-file", "-s", oid)), lambda: git("cat-file", "blob", oid), media)
            checked.add(key)


def hook(kind, records):
    tips = set()
    for record in records:
        if kind == "pre-push":
            _, new, ref, _ = record.split()
        else:
            _, new, ref = record.split()
        if (not ref.startswith(("refs/heads/", "refs/tags/")) or not OID.fullmatch(new)
                or not int(new, 16)):
            raise Denied("unexpected reference or deletion")
        check_text("reference", ref.encode())
        tips.add(new)
    check_history(tips)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--metadata", action="store_true")
    mode.add_argument("--installed", type=Path)
    mode.add_argument("--history", action="store_true", help="scan all commits reachable from HEAD")
    mode.add_argument("--hook", choices=["pre-push", "pre-receive"])
    args = parser.parse_args()
    if args.hook:
        hook(args.hook, sys.stdin)
    elif args.history:
        check_history({git("rev-parse", "--verify", "HEAD").decode("ascii").strip()})
    elif args.metadata:
        metadata(sys.stdin)
    elif args.installed:
        installed(args.installed)
    else:
        working()
    print("ConsoleLive checks passed")


if __name__ == "__main__":
    try:
        main()
    except Denied as exc:
        sys.exit(f"ConsoleLive rejected: {exc}")
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.exit("ConsoleLive rejected: could not verify all inputs")
