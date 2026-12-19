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
python3 -IB "$root/scripts/compliance.py"
[ ! -L "$dest" ] || { echo "refusing a symlink package directory" >&2; exit 1; }
mkdir -p "$dest"
stage=$(mktemp -d "$dest/.sync.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
umask 022
install -m 0644 "$root/Makefile" "$stage/Makefile"
install -m 0644 "$root/viewer_i18n.py" "$stage/viewer_i18n.py"
while IFS= read -r path; do
	case "$path" in
		htdocs/cgi-bin/*|root/etc/init.d/*|root/usr/libexec/consolelive|root/usr/libexec/rpcd/*) mode=0755 ;;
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
for part in Makefile viewer_i18n.py htdocs root; do
	rm -rf "$dest/$part"
	mv "$stage/$part" "$dest/$part"
done
