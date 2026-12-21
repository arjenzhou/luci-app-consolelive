include $(TOPDIR)/rules.mk

PKG_VERSION:=0.3.7
PKG_RELEASE:=1
PKG_LICENSE:=Apache-2.0
PKG_MAINTAINER:=Zhou Yang <github@arjenzhou.com>
LUCI_MAINTAINER:=Zhou Yang <github@arjenzhou.com>

LUCI_TITLE:=ConsoleLive LAN video relay, local chat and live dashboard
LUCI_DESCRIPTION:=Receive PS5 native broadcasts or LAN RTMP streams on the router, distribute them via HTTP-FLV, UDP or RTMP/RTMPS, and display authorized chat locally.
LUCI_DEPENDS:=+luci-base +firewall4 +ffmpeg +libffmpeg-full +ca-bundle +python3 +python3-websockets +qrencode +rpcd +uhttpd
LUCI_PKGARCH:=all
# csstidy drops the container queries used by the responsive relay controls.
LUCI_MINIFY_CSS:=0

define Build/Prepare/luci-app-consolelive
	chmod 0600 $(PKG_BUILD_DIR)/root/etc/config/consolelive $(PKG_BUILD_DIR)/root/etc/config/livepanel
	python3 -IB ./viewer_i18n.py ./po $(PKG_BUILD_DIR)/htdocs/livepanel/screen.js
endef

define Package/luci-app-consolelive/conffiles
/etc/config/consolelive
/etc/config/livepanel
endef

define Package/luci-app-consolelive/postinst
#!/bin/sh
[ -n "$${IPKG_INSTROOT}" ] || {
	/etc/init.d/consolelive stop 2>/dev/null || :
	/etc/init.d/livepanel stop 2>/dev/null || :
	for table in consolelive_chat consolelive; do
		if nft list table ip "$$table" >/dev/null 2>&1; then
			nft delete table ip "$$table"
		fi
	done
	work=/var/run/consolelive
	rm -f "$$work"/twitch-oauth.json "$$work"/twitch "$$work"/twitch.sock "$$work"/sources \
		"$$work"/comments "$$work"/comments.new "$$work"/chat "$$work"/chat_pid "$$work"/irc "$$work"/ps5.sock
	if ! uci -q get consolelive.main.approved >/dev/null; then
		uci set consolelive.main.enabled=0
		uci set consolelive.main.approved=0
		uci set consolelive.main.bili_chat=0
	fi
	for field in ps5 chat source room bili_method douyin_method socket socket_key chat_output \
		route_irc show_names twitch_auth client_id token sender_id broadcaster_id; do
		if uci -q get "consolelive.main.$$field" >/dev/null; then
			uci delete "consolelive.main.$$field"
		fi
	done
	uci commit consolelive
	chmod 600 /etc/config/consolelive
	[ ! -f /etc/config/livepanel ] || chmod 600 /etc/config/livepanel
	/etc/init.d/consolelive enable 2>/dev/null || :
	/etc/init.d/consolelive start 2>/dev/null || :
	/etc/init.d/livepanel enable 2>/dev/null || :
	/etc/init.d/livepanel start 2>/dev/null || :
	rm -f /tmp/luci-indexcache.*
	rm -rf /tmp/luci-modulecache/
	/etc/init.d/rpcd reload 2>/dev/null || :
	exit 0
}
endef

define Package/luci-app-consolelive/prerm
#!/bin/sh
[ -n "$${IPKG_INSTROOT}" ] || {
	/etc/init.d/consolelive stop 2>/dev/null || :
	/etc/init.d/consolelive disable 2>/dev/null || :
	/etc/init.d/livepanel stop 2>/dev/null || :
	/etc/init.d/livepanel disable 2>/dev/null || :
}
exit 0
endef

define Package/luci-app-consolelive/postrm
#!/bin/sh
[ -n "$${IPKG_INSTROOT}" ] || [ "$${PKG_UPGRADE}" = 1 ] || {
	rm -f /var/run/consolelive/oauth-*.json /var/run/consolelive/douyin-web.json \
		/var/run/consolelive/*.lock
	rm -f /tmp/luci-indexcache.*
	rm -rf /tmp/luci-modulecache/
}
exit 0
endef

include ../../luci.mk

# call BuildPackage - OpenWrt buildroot signature
