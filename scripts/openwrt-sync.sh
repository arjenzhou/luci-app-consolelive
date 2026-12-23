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
ucode -S "$root/scripts/compliance.uc"
[ ! -L "$dest" ] || { echo "refusing a symlink package directory" >&2; exit 1; }
mkdir -p "$dest"
# Refuse unmanaged files instead of silently including them in the PR.
for path in "$dest"/* "$dest"/.[!.]* "$dest"/..?*; do
	[ -e "$path" ] || [ -L "$path" ] || continue
	case "${path##*/}" in
		Makefile|viewer_i18n.uc|postrm.uc|root|htdocs|po) ;;
		*) echo "unexpected file in LuCI package directory: $path" >&2; exit 1 ;;
	esac
done
if [ -d "$dest/po" ] && find "$dest/po" ! -type d \( ! -type f -o ! \( -name '*.po' -o -name '*.pot' \) \) -print | grep -q .; then
	echo "unexpected file in translation directory" >&2
	exit 1
fi
stage=$(mktemp -d "$dest/.sync.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
umask 022
install -m 0644 "$root/Makefile" "$stage/Makefile"
install -m 0644 "$root/viewer_i18n.uc" "$stage/viewer_i18n.uc"
install -m 0644 "$root/postrm.uc" "$stage/postrm.uc"
while IFS= read -r path; do
	case "$path" in
		htdocs/cgi-bin/*|root/etc/init.d/*|root/usr/libexec/*) mode=0755 ;;
		*) mode=0644 ;;
	esac
	install -D -m "$mode" "$root/$path" "$stage/$path"
done < "$root/scripts/package-files"
# Translations in an existing LuCI checkout belong to Weblate. Only seed
# an untranslated catalog for a new application.
if [ -L "$dest/po" ] || [ -L "$dest/po/templates" ] || [ -L "$dest/po/zh_Hans" ]; then
	echo "refusing a symlink translation directory" >&2
	exit 1
fi
mkdir -p "$dest/po/templates"
install -m 0644 "$root/po/templates/consolelive.pot" "$stage/consolelive.pot"
mv -f "$stage/consolelive.pot" "$dest/po/templates/consolelive.pot"
if ! find "$dest/po" -name '*.po' -print | grep -q .; then
	install -D -m 0644 "$root/po/zh_Hans/consolelive.po" "$dest/po/zh_Hans/consolelive.po"
fi
for part in Makefile viewer_i18n.uc postrm.uc htdocs root; do
	rm -rf "$dest/$part"
	mv "$stage/$part" "$dest/$part"
done
