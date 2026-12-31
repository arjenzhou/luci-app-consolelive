#!/bin/sh
# GitHub's Ubuntu x86_64 runner. Keep build dependencies outside the checkout.
set -eu
# This pin identifies the CI test fixture only, never the router firmware.
read -r rootfs_sha rootfs < "$(dirname "$0")/../tests/openwrt-rootfs.sha256"
release_version=${rootfs#openwrt-}
release_version=${release_version%-x86-64-rootfs.tar.gz}
[ "$rootfs" = "openwrt-$release_version-x86-64-rootfs.tar.gz" ]
printf '%s\n' "$release_version" | grep -Eq '^[0-9]+(\.[0-9]+)+$'
printf '%s\n' "$rootfs_sha" | grep -Eq '^[0-9a-f]{64}$'
tools="$RUNNER_TEMP/consolelive-tools"
mkdir -p "$tools/alpine" "$tools/luci"
cd "$tools"

download() {
	curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 --max-time 120 -o "$1" "$2"
	printf '%s  %s\n' "$3" "$1" | sha256sum -c -
}

# The versioned Alpine rootfs keeps apk and its musl libraries together.
download alpine.tar.gz \
	https://dl-cdn.alpinelinux.org/alpine/v3.25/releases/x86_64/alpine-minirootfs-3.25.1-x86_64.tar.gz \
	b1382140c8e6c1b83d2aa7a1e2f1ea96d049110e9e75f79ea64af63ec0fa5a53
tar -xzf alpine.tar.gz -C alpine ./usr/lib/ ./lib/ ./sbin/apk
cat > apk <<'WRAPPER'
#!/bin/sh
d=$(dirname "$0")/alpine
exec "$d/lib/ld-musl-x86_64.so.1" --library-path "$d/usr/lib:$d/lib" "$d/sbin/apk" "$@"
WRAPPER
chmod 755 apk
"$tools/apk" --version

commit=2d044eff70dc4928aff87be0010454b1a8c496f8
download luci.tar.gz "https://codeload.github.com/openwrt/luci/tar.gz/$commit" \
	0c3018c2c611d91ff1c8b602e76f3bc0e35c218882f53277c4843f4cd3cb47cd
tar -xzf luci.tar.gz -C luci --strip-components=4 "luci-$commit/modules/luci-base/src"
make -C luci po2lmo
printf 'APK=%s/apk\nPO2LMO=%s/luci/po2lmo\n' "$tools" "$tools" >> "$GITHUB_ENV"

# Test against the target's ucode, libuci and LuCI modules. Keep the target
# rootfs off PATH, including when build.sh runs under sudo.
release="https://downloads.openwrt.org/releases/$release_version"
base="$release/packages/x86_64/base"
mkdir -p openwrt bin
download openwrt.tar.gz "$release/targets/x86/64/$rootfs" "$rootfs_sha"
tar -xzf openwrt.tar.gz -C openwrt
# The base feed index is signed by OpenWrt and updated independently of
# the rootfs. Verify it before selecting the matching native modules.
curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 --max-time 120 \
	-o packages.adb "$base/packages.adb"
keys="$tools/openwrt/etc/apk/keys"
"$tools/apk" --keys-dir "$keys" verify packages.adb
set -- ucode-mod-socket ucode-mod-digest ucode-mod-io ucode-mod-struct ucode-mod-zlib
for pkg do
	version=$("$tools/apk" adbdump packages.adb | awk -v p="$pkg" '$1=="-" && $2=="name:" && $3==p {getline; print $2}')
	case "$version" in ''|*[!a-zA-Z0-9._~-]*) exit 1 ;; esac
	module="$pkg-$version.apk"
	curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 --max-time 120 \
		-o "$module" "$base/$module"
done
"$tools/apk" --root "$tools/openwrt" --arch x86_64 --no-network --no-scripts \
	--repositories-file /dev/null --repository "$tools/packages.adb" --keys-dir "$keys" \
	--usermode add "$@"
cat > bin/ucode <<'WRAPPER'
#!/bin/sh
r=$(dirname "$0")/../openwrt
exec "$r/lib/ld-musl-x86_64.so.1" --library-path "$r/lib:$r/usr/lib" \
	"$r/usr/bin/ucode" -L "$r/usr/lib/ucode/*.so" "$@"
WRAPPER
chmod 755 bin/ucode
"$tools/bin/ucode" -e "import 'fs'; import 'socket'; import 'ubus'; import 'uloop'; import 'uci'; import 'luci.core'; import 'digest'; import 'io'; import 'struct'; import 'zlib'; import 'math';"
printf '%s/bin\n' "$tools" >> "$GITHUB_PATH"
printf 'OPENWRT_ROOTFS=%s/openwrt\n' "$tools" >> "$GITHUB_ENV"
