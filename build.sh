#!/bin/sh
# Local packaging only. No deployment, git operations or remote release.
set -eu
cd "$(dirname "$0")"
case "$#:${1:-}" in
    0:|1:--bundle) ;;
    *) echo "usage: ./build.sh [--bundle]" >&2; exit 2 ;;
esac
[ "$(id -u)" = 0 ] || exec unshare -Ur sh ./build.sh "$@"
umask 022
apk=${APK:-apk}
version=$(sed -n 's/^PKG_VERSION:=//p' Makefile)-r$(sed -n 's/^PKG_RELEASE:=//p' Makefile)
printf '%s\n' "$version" | grep -Eq '^[0-9]+(\.[0-9]+)+-r[0-9]+$' || exit 1
output=dist/bundle
file="luci-app-consolelive-$version.apk"

# Never copy a directory recursively into the APK. Locally generated files
# and private signing material must not be part of the installed tree.
ucode -S scripts/compliance.uc
depends=$(sed -n 's/^LUCI_DEPENDS:=//p' Makefile | tr -d '+')
maintainer=$(sed -n 's/^PKG_MAINTAINER:=//p' Makefile)
url=$(sed -n 's/^LUCI_URL:=//p' Makefile)
[ -n "$depends" ] && [ -n "$maintainer" ] && [ -n "$url" ] || exit 1

mkdir -p "$output"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/tree" "$tmp/keys"
while IFS= read -r source; do
    case "$source" in
        htdocs/*) dest="www/${source#htdocs/}" ;;
        root/*) dest="${source#root/}" ;;
        *) echo "unexpected manifest entry: $source" >&2; exit 1 ;;
    esac
    case "$dest" in
        etc/config/consolelive|etc/config/livepanel) mode=0600 ;;
        etc/init.d/*|usr/libexec/*|www/cgi-bin/*) mode=0755 ;;
        *) mode=0644 ;;
    esac
    install -D -m "$mode" "$source" "$tmp/tree/$dest"
done < scripts/package-files

# Compile the runtime scripts and package hooks with their packaged imports.
lib="$tmp/tree/usr/share/ucode"
for entry in scripts/post-install scripts/pre-deinstall postrm.uc scripts/install.uc \
    "$lib/consolelive/guard.uc" "$lib/consolelive/init.uc" "$lib/consolelive/media.uc" "$lib/consolelive/worker.uc" \
    "$tmp/tree/usr/libexec/"* "$tmp/tree/usr/libexec/rpcd/"* "$tmp/tree/www/cgi-bin/"*; do
    [ -f "$entry" ] || continue
    ucode -S -L "$lib" -c -o "$tmp/entry.ucb" "$entry"
done

# Exercise the LuCI files actually selected for this local package.
node tests/luci.js "$tmp/tree/www/luci-static/resources"

# Use LuCI's native compiler for the single-package distribution. The LuCI
# feed builds its own separate language packages from Weblate instead.
ucode viewer_i18n.uc locales "$tmp/tree/www/livepanel/screen.js"
install -d -m 0755 "$tmp/tree/usr/lib/lua/luci/i18n"
"${PO2LMO:-po2lmo}" locales/zh_Hans/consolelive.po "$tmp/tree/usr/lib/lua/luci/i18n/consolelive.zh-cn.lmo"

key=${APK_SIGN_KEY:-}
if [ -z "$key" ]; then
    key="$tmp/signing-key.pem"
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out "$key" 2>"$tmp/openssl.log" ||
        { echo "could not create temporary development key" >&2; exit 1; }
    echo "Using an ephemeral development key. Check the new public key before installation."
fi
openssl pkey -in "$key" -pubout -out "$tmp/keys/consolelive.pem"

"$apk" mkpkg --info name:luci-app-consolelive --info "version:$version" \
    --info arch:noarch --info "description:ConsoleLive authorized LAN video relay, local chat and live dashboard" \
    --info "maintainer:$maintainer" --info "url:$url" \
    --info "license:Apache-2.0 AND Unicode-DFS-2016" --info "depends:$depends" \
    --script post-install:scripts/post-install --script pre-deinstall:scripts/pre-deinstall \
    --script post-upgrade:scripts/post-install --script post-deinstall:postrm.uc \
    --sign-key "$key" --files "$tmp/tree" --output "$tmp/$file"

"$apk" --keys-dir "$tmp/keys" verify "$tmp/$file"
"$apk" --keys-dir "$tmp/keys" adbdump "$tmp/$file" > "$tmp/metadata"
ucode -S scripts/compliance.uc --metadata < "$tmp/metadata"
mkdir "$tmp/verify"
"$apk" --keys-dir "$tmp/keys" extract --destination "$tmp/verify" "$tmp/$file"
ucode -S scripts/compliance.uc --installed "$tmp/verify"
# Preserve earlier packages with their original signing key. The installer
# accepts exactly one package per bundle.
for old in "$output"/luci-app-consolelive-*.apk; do
    if [ -f "$old" ] && [ "$old" != "$output/$file" ]; then
        previous=$(mktemp -d dist/previous.XXXXXXXX)
        mv "$output" "$previous/bundle"
        echo "Previous bundle saved in $previous/bundle"
        break
    fi
done
mkdir -p "$output/keys"
install -m 644 "$tmp/keys/consolelive.pem" "$output/keys/consolelive.pem"
install -m 644 "$tmp/$file" "$output/$file"
install -m 755 scripts/install.uc "$output/install.uc"
(cd "$output" && sha256sum "$file" > "$file.sha256" && sha256sum -c "$file.sha256")
