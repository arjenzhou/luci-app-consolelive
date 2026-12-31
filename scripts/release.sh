#!/bin/sh
# Prepare the public files from a freshly verified build. Never upload dist/ wholesale.
set -eu
cd "$(dirname "$0")/.."
version=$(sed -n 's/^PKG_VERSION:=//p' Makefile)-r$(sed -n 's/^PKG_RELEASE:=//p' Makefile)
printf '%s\n' "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+-r[0-9]+$'
tag="v$version"
case "$1" in
	tag) printf '%s\n' "$tag"; exit 0 ;;
	notes)
		base="https://github.com/$2"
		url="$base/releases/download/$tag"
		cat <<END
**[下载完整安装包]($url/consolelive-$version.tar.gz)**　[下载 OpenWrt APK]($url/luci-app-consolelive-$version.apk)　[安装说明]($base/blob/$tag/README.md#2-安装软件包)　[English]($base/blob/$tag/README.en.md#2-install-the-package)

ConsoleLive 在路由器上接收 PS5 原生播送或局域网 RTMP 输入，支持局域网观看、向已授权目标转推和本地弹幕看板。[中文主页](https://arjenzhou.com/consolelive/) · [English website](https://arjenzhou.com/consolelive/en/)

- 适用于使用 APK 包管理器且满足依赖的 OpenWrt 系统。全新安装后接收和看板默认关闭。
- 本版使用新的[签名公钥]($url/consolelive.pem)，不迁移早期测试配置。首次安装请按安装说明核对完整包和公钥的 SHA-256，再运行 \`ucode ./install.uc\`。在线安装会写入该公钥并安装依赖。
- 路由器已信任本版公钥时，可直接在「系统 → 软件包 → 上传软件包」选择 APK。
- 安装后打开「服务 → ConsoleLive → 直播管理」。平台转推和弹幕接入分别需要授权。

[APK 校验文件]($url/luci-app-consolelive-$version.apk.sha256)　[完整包校验文件]($url/consolelive-$version.tar.gz.sha256)
END
		exit 0 ;;
	check)
		[ "$2" = "$tag" ] || { echo "Expected $tag from Makefile" >&2; exit 1; }
		git merge-base --is-ancestor HEAD refs/remotes/origin/main ||
			{ echo 'Only publish commits on main' >&2; exit 1; }
		exit 0 ;;
	bundle) ;;
	*) echo 'usage: release.sh tag | check TAG | bundle OUTPUT | notes OWNER/REPO' >&2; exit 2 ;;
esac

pkg="luci-app-consolelive-$version.apk"
folder="consolelive-$version"
out=$2
mkdir "$out"
out=$(cd "$out" && pwd)
d="$PWD/dist/bundle"
cmp scripts/install.uc "$d/install.uc"
openssl pkey -pubin -in "$d/keys/consolelive.pem" -pubcheck -noout
"${APK:-apk}" --keys-dir "$d/keys" verify "$d/$pkg"
cp "$d/$pkg" "$d/keys/consolelive.pem" "$out/"
(cd "$out" && sha256sum "$pkg" > "$pkg.sha256")
cmp "$d/$pkg.sha256" "$out/$pkg.sha256"

tar --format=ustar --owner=0 --group=0 --numeric-owner --mtime="@$(git show -s --format=%ct HEAD)" \
	-C "$d" --transform="s,^,$folder/," -cf "$out/$folder.tar" \
	install.uc keys/consolelive.pem "$pkg" "$pkg.sha256"
gzip -n -9 "$out/$folder.tar"
cd "$out"
sha256sum "$folder.tar.gz" > "$folder.tar.gz.sha256"
sha256sum -c "$pkg.sha256" "$folder.tar.gz.sha256"
tar -tzf "$folder.tar.gz"
