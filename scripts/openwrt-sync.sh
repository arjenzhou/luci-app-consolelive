#!/bin/sh
# Copy the package source files into an OpenWrt LuCI checkout.
set -eu
[ "$#" -eq 1 ] || {
	echo "usage: $0 /path/to/openwrt-luci" >&2
	exit 2
}
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
[ -d "$1/applications" ] || {
	echo "not an OpenWrt LuCI checkout: $1" >&2
	exit 1
}
dest="$1/applications/luci-app-consolelive"
mkdir -p "$dest"
rm -rf "$dest/htdocs" "$dest/root" "$dest/po"
cp -p "$root/Makefile" "$dest/Makefile"
cp -Rp "$root/htdocs" "$dest/htdocs"
cp -Rp "$root/root" "$dest/root"
cp -Rp "$root/po" "$dest/po"
chmod -R u+rwX,go+rX "$dest"
