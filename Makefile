include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-consolelive
PKG_VERSION:=0.3.0
PKG_RELEASE:=1
PKG_LICENSE:=Apache-2.0
PKG_LICENSE_FILES:=LICENSE

LUCI_TITLE:=ConsoleLive LAN Video Relay, Local Chat and Live Dashboard
LUCI_DEPENDS:=+luci-base +firewall4 +ffmpeg +libffmpeg-full +ca-bundle +python3 +python3-websockets +qrencode +rpcd +uhttpd
LUCI_PKGARCH:=all

include $(TOPDIR)/feeds/luci/luci.mk

# call BuildPackage - OpenWrt buildroot signature
