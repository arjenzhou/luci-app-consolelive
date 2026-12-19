#!/bin/sh
# Verify and install ConsoleLive on OpenWrt 25.12+ (apk-tools 3) with automatic dependency resolution.
set -eu

offline=0
pkg=
for arg in "$@"; do
	case "$arg" in
		--offline) offline=1 ;;
		-h|--help)
			echo "usage: sh ./install.sh [--offline] [luci-app-consolelive-*.apk]"
			exit 0
			;;
		-*)
			echo "unknown option: $arg" >&2
			exit 2
			;;
		*)
			[ -z "$pkg" ] || { echo "specify only one .apk file" >&2; exit 2; }
			pkg="$arg"
			;;
	esac
done

dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
apk_bin=${APK:-apk}
keys_dest=${APK_KEYS_DIR:-/etc/apk/keys}
key_src="$dir/keys/consolelive.pem"

command -v "$apk_bin" >/dev/null 2>&1 || {
	echo "ConsoleLive requires OpenWrt 25.12+ with apk." >&2
	exit 1
}
[ -f "$key_src" ] || {
	echo "missing signing public key: $key_src" >&2
	exit 1
}

if [ -z "$pkg" ]; then
	found=0
	for candidate in "$dir"/luci-app-consolelive-*.apk; do
		[ -f "$candidate" ] || continue
		found=$((found + 1))
		pkg="$candidate"
	done
	if [ "$found" -eq 0 ]; then
		echo "no luci-app-consolelive-*.apk found in $dir" >&2
		exit 1
	fi
	if [ "$found" -gt 1 ]; then
		echo "multiple .apk files found in $dir; pass one explicitly" >&2
		exit 1
	fi
fi

[ -f "$pkg" ] || { echo "package not found: $pkg" >&2; exit 1; }
pkg_dir=$(CDPATH= cd -- "$(dirname -- "$pkg")" && pwd)
pkg_name=$(basename -- "$pkg")
pkg="$pkg_dir/$pkg_name"
sha="$pkg.sha256"
[ -f "$sha" ] || { echo "missing checksum file: $sha" >&2; exit 1; }

(cd "$pkg_dir" && sha256sum -c "$pkg_name.sha256")
"$apk_bin" --keys-dir "$dir/keys" verify "$pkg"

if [ "$offline" = 1 ]; then
	"$apk_bin" --keys-dir "$dir/keys" add --no-network "$pkg"
else
	mkdir -p "$keys_dest"
	cp "$key_src" "$keys_dest/consolelive.pem"
	chmod 644 "$keys_dest/consolelive.pem"
	"$apk_bin" update || {
		echo "apk update failed. If dependencies are already installed offline, run: sh ./install.sh --offline" >&2
		exit 1
	}
	"$apk_bin" add "$pkg"
fi
