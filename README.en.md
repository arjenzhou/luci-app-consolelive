# ConsoleLive

[简体中文](README.md) | English | [Project website](https://arjenzhou.com/consolelive/en/)

**No capture card and no console modifications** — receive **PS5 native broadcasts** directly on an OpenWrt router (OBS and other LAN streaming software are supported too), distribute the stream to LAN devices, or relay it to third-party platforms you are authorized to stream to.

**Independent project** — ConsoleLive is independent of Sony Group Corporation and Sony Interactive Entertainment. Neither company sponsors, certifies, or endorses this project. PlayStation and PS5 are [trademarks or registered trademarks](https://www.playstation.com/en-us/legal/copyright-and-trademark-notice/) of Sony Interactive Entertainment Inc. and are used here only to describe compatibility.

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/consolelive-demo.svg">
    <img src="docs/media/ConsoleLive-preview.en.webp" alt="41-second silent ConsoleLive demo showing native PS5 broadcast capture, LAN viewing with IINA and OBS, bitrate monitoring, PS5 chat, and Live Dashboard">
  </picture>
</p>

Follow the full flow from selecting your PS5 in LuCI and pressing Go Live on the console to LAN viewing in IINA and OBS, multi-platform bitrate monitoring, and reading live chat on PS5 and companion screens. Gameplay uses CC BY 3.0 footage; UI state and chat are simulated.

**Two ways to start a one-click broadcast on Bilibili**

- **With a compatible add-on.** Go live on Bilibili in one click and stream your PS5 gameplay directly to your channel without entering a streaming URL.
- **With the open-source package alone (no add-on).** Follow the [setup guide](docs/studio.md#开放平台网页授权开播) to configure an app approved by Bilibili’s Open Platform with permission to start broadcasts. After authorizing the account, the broadcaster must still confirm each session.

## What It Does

- **Native PS5 broadcast capture** uses local routing for TCP 1935 media connections from the configured PS5 and blocks direct forwarding on that port. Verify the [actual media path](docs/platform-research.md#ps5-原生播送) on your console and router.
- **Watch from multiple LAN devices**: generate one LAN playback link for computers, phones, tablets, and TVs (up to 32 concurrent viewers). The video is copied without transcoding.
- **Stream from a PC** using a platform-approved desktop app that accepts an HTTP-FLV network source. Start the broadcast in that app with an eligible account.
- **Multi-platform relay and official chat**: direct single-platform RTMP/RTMPS relay, management of up to 8 multi-platform/temporary destinations, and local display of authorized Bilibili chat and messages from a local service.
- **Read chat on PS5**. Check the PS5 chat connection in Live Dashboard. If you can already see chat during Remote Play, there is no need to pair another device. A separate screen is optional. [Setup guide in Chinese](docs/panel.md)
- **Local extension protocols**: loopback-only external broadcast broker and external chat injection endpoints with independent bearer keys, for connecting authorized local streaming or chat tools on the router.

## How It Works

**PS5 broadcasting works without a PC or OBS.** Once configured, start the broadcast on your PS5. The router can share the video on your LAN or relay it directly to an authorized streaming platform.

<p align="center">
  <img src="docs/media/flow.en.svg" alt="The PS5 sends video to the router for LAN viewing, optional PC streaming with OBS, or direct relay to an authorized platform.">
</p>

**Want to stream from a PC?** Add the router’s LAN playback link as a network video source in OBS and start streaming from OBS.

<details>
<summary>Ports, forwarding and alternative video sources</summary>

The router redirects the configured PS5’s TCP 1935 media connection to local port 11935 and blocks direct outbound connections from that PS5 to port 1935. It forwards video without re-encoding. You can adjust the broadcast volume for HTTP-FLV and platform streams, or use UDP for direct playback on one PC.

**Other video sources.** If you want to send video from OBS or a hardware encoder instead of a PS5, select RTMP input and stream to port 11935 on the router.

</details>

## Screenshots

These screenshots show the ConsoleLive interface with simulated addresses, broadcast activity and chat. Select an image to enlarge it.

**LAN playback and Live Dashboard** — Copy the playback link for devices at home, then check recent messages and whether they were sent to your PS5.

<p align="center">
  <a href="docs/screenshots/lan.en.png"><img width="49%" src="docs/screenshots/lan.en.png" alt="Select PS5 broadcast, copy the LAN playback link and choose who can watch"></a>
  <a href="docs/screenshots/panel.en.png"><img width="49%" src="docs/screenshots/panel.en.png" alt="Live Dashboard showing the four latest messages and the Chat sent to PS5 status"></a>
</p>

**With a compatible add-on** — Monitor the Bilibili stream and bitrate in Live Management. Under Chat display, turn on Show chat on PS5.

<p align="center">
  <a href="docs/screenshots/studio.en.png"><img width="49%" src="docs/screenshots/studio.en.png" alt="Bilibili relay through an external broadcast service with a live bitrate graph and a button to end the broadcast"></a>
  <a href="docs/screenshots/chat.en.png"><img width="49%" src="docs/screenshots/chat.en.png" alt="Chat from a local service with PS5 chat enabled and viewer names hidden"></a>
</p>

## Quick Start

### 1. Prerequisites

- Check that you can sign in to LuCI. On a minimal image without LuCI, install `luci-ssl` from the official feeds first.
- A router using the **APK package manager**. OpenWrt switched to `apk` with the [25.12 stable release](https://github.com/openwrt/openwrt/releases/tag/v25.12.0). On later releases or derivatives, check that `apk --version` works and that the feeds provide `ffmpeg`, `libffmpeg-full`, `ucode` and its modules, `openssl-util`, `qrencode` and the other dependencies. Online installation resolves them automatically. Systems with only `opkg` cannot install this APK.
- Assign a **fixed LAN IP** to the **PS5 or streaming device** in your router's DHCP settings so rules do not break when the address changes after a reboot.

### 2. Install the Package

For a fresh installation, download the [ConsoleLive 1.0.0-r1 bundle](https://github.com/arjenzhou/luci-app-consolelive/releases/download/v1.0.0-r1/consolelive-1.0.0-r1.tar.gz) and its [checksum](https://github.com/arjenzhou/luci-app-consolelive/releases/download/v1.0.0-r1/consolelive-1.0.0-r1.tar.gz.sha256). Put both files in the same empty directory on the router. This release uses a new signing key and does not migrate settings from earlier test builds.

Run these commands in that directory. They check the SHA-256 digests of the archive and public key. The installer verifies the APK digest and signature before adding the public key and installing dependencies from the OpenWrt repositories. The commands stop on failure. Video reception and the dashboard are off by default.

```sh
sha256sum -c consolelive-1.0.0-r1.tar.gz.sha256 &&
tar -xzf consolelive-1.0.0-r1.tar.gz &&
cd consolelive-1.0.0-r1 &&
echo '9586df19210b2cdc64a430013e6b4d32adeb41eb99d867d995059fb1897b948a  keys/consolelive.pem' | sha256sum -c - &&
ucode ./install.uc
```

If you [build from source](#development-and-source-builds), upload the entire `dist/bundle/` directory to the router, verify your own public key and run `ucode ./install.uc` in that directory.

> **Manual installation**
> ```sh
> sha256sum -c luci-app-consolelive-*.apk.sha256 &&
> apk --keys-dir "$PWD/keys" verify ./luci-app-consolelive-*.apk &&
> cp keys/consolelive.pem /etc/apk/keys/consolelive.pem &&
> apk update && apk add ./luci-app-consolelive-*.apk
> ```
> Install the public key by copying it to `/etc/apk/keys/`. **Do not** replace the system key directory with `apk --keys-dir` while online, otherwise OpenWrt repository packages cannot be verified and dependencies will not resolve. If the router is fully offline and dependencies are already installed, run `ucode ./install.uc --offline`.

To restore missing files, end the broadcast and run `ucode ./install.uc --reinstall` in the matching bundle. This preserves the configuration and each boot preference. Only services enabled at boot restart. It requires an `apk add` version with `--force-reinstall` support.

After installation, open **Services → ConsoleLive** in LuCI to access **Live Management** and **Live Dashboard** (see the [dashboard guide](docs/panel.md), in Chinese).

The local bundle includes Simplified Chinese. The management pages follow LuCI. If Chinese is missing from the language menu, install `luci-i18n-base-zh-cn` and select it in LuCI. The standalone display and TV follow their own device language. English is the fallback.

### 3. Configure and Go Live in LuCI

If an authorized local service opens a connection request, choose automatic video relay, chat, or both. Select **Review settings**, check the channel, device and permissions, then **Save & Apply**. The puzzle icon marks settings supplied by the service. You can skip entering a streaming URL or registering another app for the same channel.

1. Open **Services → ConsoleLive → Live Management → Video relay**.
2. Under **Receive video**, select **PS5 broadcast** and enter the **PS5's fixed LAN IP**. Open **Network settings** only to change the LAN.
   - For OBS or other streaming software, choose **OBS or similar (RTMP)**. After saving and applying, copy the server address from **Receive video**. Use `consolelive` as the stream key. Keep the platform key out of this field.
3. Choose where to send the video.
   - **Watch on your LAN** provides a playback link for a player or streaming software on the selected device. To share the link with multiple devices, change **Who can watch** to **Entire selected LAN**.
   - With **Stream to one platform**, enter the RTMP/RTMPS address and stream key issued by the platform.
   - **Multiple platforms or temporary URLs** lets you manage up to 8 destinations, single-session URLs and authorized broadcasts.
4. Select **Enable video relay**, confirm your permissions and click **Save & Apply**.
5. With the PS5 address and routing verified, wait for **Waiting for PS5 broadcast** before selecting **Broadcast → Twitch**. For software input, start the encoder instead. **Receiving video** confirms router input only. Check the picture and sound at your intended destination.

### Adjust broadcast volume

With the relay enabled, open **Services → ConsoleLive → Live Management → Video relay**. Find **Broadcast volume** below the destination choices. If the stream sounds quiet, try moving the slider from 100% to **150%**. Allow for playback delay before adjusting again. Changes are saved automatically and take effect during the broadcast without reconnecting. Select **Reset to 100%** to restore the original audio.

- One level from 50% to 300% applies to all platforms and LAN playback links. Game and microphone audio from the PS5 share the same mix. The console headset volume stays unchanged.
- At 100%, audio passes through unchanged. Other levels re-encode audio and limit peaks, adding some latency and CPU load. Mono and stereo AAC-LC at 44.1 or 48 kHz are supported. Unsupported audio or processing failures leave the original sound in place and show a notice.
- Direct UDP playback and the dashboard’s separate temporary relay are unaffected.

## Watching on the LAN

Under **Watch on your LAN → HTTP-FLV playback link**, select **Copy link**. Open this HTTP-FLV stream as a network URL in a compatible player. Most browsers cannot play it directly.

- **macOS**: [IINA](https://iina.io/), `mpv`, VLC. If playback keeps loading on macOS, check **System Settings → Privacy & Security → Local Network** and allow the player.
- **Windows / Linux**: PotPlayer, `mpv`, VLC, `ffplay`
- **Mobile / tablet / TV**: VLC for Mobile, `mpv-android`
- **Streaming software**: add a **Media Source / Network Video Source** in the official desktop streaming software or OBS and enter the link.

> The playback link is randomized for each broadcast by default and becomes invalid when the broadcast ends. Enable **Reuse this link for future broadcasts** under **Advanced settings** to copy it in advance. Restarting the relay invalidates the link. The link is plaintext on the LAN; do not share it with untrusted people or expose it to the internet.

To send directly to one computer, open **Watch on your LAN → Advanced settings**, enable **Send directly to one computer (UDP)**, enter its LAN IP and save and apply. Open `udp://@:12340` in VLC on that computer. This option sends to that device only and disables the link.

## Read chat on your PS5

1. Check the source in **Live Management → Chat display**. A puzzle icon identifies settings supplied by a service. If your source is already listed, skip the app setup for that channel.
2. Turn on **Show chat on PS5** on the same page and select **Save & Apply**. **Live Dashboard** shows the connection status over HTTPS. Chat from Live Management works with the dashboard service disabled and no paired device.
3. Once you have checked the media path and started broadcasting on the PS5, open **Control Center → Broadcast card → Display Chat**.

**Chat sent to PS5** confirms that the router sent a message. Check your console or Remote Play client to see whether it displays the overlay. The router does not post to Twitch chat or render chat into the HTTP-FLV or UDP video.

## Optional second screen

1. In **Live Dashboard → Extra sources and second screen settings**, select **Enable dashboard service**, choose the trusted LAN and select **Save & Apply**.
2. Expand **Read chat on a separate phone or TV (optional)**. Select **Try sample chat** for a five-minute demo without a platform account or a live broadcast.
3. On the same LAN, scan the QR code with your phone or open the dashboard URL in your TV browser. Select **Request connection**.
4. Check that the address on the management page matches your device, then select **Allow and generate code**. Enter the 8 digits on the device and select **Connect to dashboard**.
5. Select **End demo** to disconnect. For live chat, set up an authorized source in **Live Management → Chat display** and pair again. Real messages retain their original text.

Bilibili chat requires an approved app and permission to receive messages. Broadcast permission is separate. Douyin website authorization only checks a nickname. Broadcasting requires an approved mobile integration or a streaming URL issued by the platform.

## FAQ

**Will the image quality degrade? Can the router handle it?**  
The router always copies video without transcoding. Only volume changes require audio encoding. CPU usage depends on the hardware, bitrate and number of connections. Image quality depends on the PS5 broadcast settings or encoder bitrate; more concurrent viewers increase LAN outbound bandwidth (for example, a 6 Mb/s stream watched by 3 devices uses about 18 Mb/s).

**Could the stream accidentally be sent to Twitch?**  
The rules cover only the configured source, interface and port. Do not select Twitch on the console if you use software input, the PS5 address has changed or you cannot verify the media path. Successful LAN playback alone cannot establish whether Twitch received any video.

**Does a transparent proxy on the router interfere?**  
Stop broadcasting and check proxy and firewall rules if another service captures TCP 1935 first. **Diagnostics** only reports the packets received locally on port 11935.

**Why does the picture take a second or two to appear?**  
Newly joined players and relay targets wait for the next video keyframe before outputting. This usually takes 1–3 seconds and is expected.

## Advanced Documentation

- [Multi-platform streaming and temporary addresses](docs/studio.md) (Chinese)
- [Open-platform account authorization and local chat](docs/accounts.md) (Chinese)
- [PS5 chat and optional second screen](docs/panel.md) (Chinese)
- [Companion HTTPS callback service and mobile host integration](companion/README.md)
- [Platform integration notes and acceptance checks](docs/platform-research.md) (Chinese)
- [Interface review and verification scope](docs/interaction-review.md) (Chinese)
- [Compliance and privacy review record](docs/compliance.md) (Chinese)

## Development and Source Builds

The standalone APK, LuCI feed and iStore use the same application sources. The [Makefile](Makefile) defines the version, maintainer and homepage. For an iStore source preview, run `ucode -S scripts/istore-sync.uc "$(mktemp -d)"`. Once the target feed provides both the app and its Chinese language package, use `--meta-only` before the directory argument. Both modes stage files locally. See the [distribution guide](docs/translations.md#分发方式) (in Chinese).

See the [release guide](docs/releases.md) for tag naming and a build-only rehearsal.

<details>
<summary>Repository layout, local build, and offline test commands</summary>

```text
.
├── Makefile          # Standard OpenWrt / LuCI package definition (luci-app-consolelive)
├── LICENSE           # Apache-2.0 license
├── build.sh          # Local APK packaging and signature verification
├── po/               # LuCI message template and untranslated seed
├── locales/          # Simplified Chinese for standalone and iStore builds
├── istore/           # Store metadata template and icon
├── viewer_i18n.uc    # Build-time translations for the standalone viewer
├── postrm.uc         # Refresh the LuCI menu and RPC registrations after removal
├── htdocs/           # LuCI frontend, dashboard pages, and CGI (/www)
├── root/             # Router backend services, init scripts, and rpcd (/)
├── companion/        # Companion HTTPS callback service, mobile host protocol, and Android TV client
├── docs/             # Usage and compliance documentation
├── scripts/          # Package manifest, APK lifecycle hooks, and compliance checks
└── tests/            # Offline unit tests, LuCI contract tests, and isolated network loopback tests
```

Building and running the full test suite requires Linux, the matching OpenWrt `ucode` runtime and native modules, OpenSSL, Node.js, FFmpeg with `libx264`, BusyBox, iproute2, nftables and apk-tools with `mkpkg`, `verify`, `adbdump` and `extract`. Set `APK` to the executable path and `APK_SIGN_KEY` to a signing key outside the repository. The version comes from the Makefile. When the version changes, the previous bundle and its public key move to `dist/previous.*/bundle/`.

For local packages, `build.sh` uses Node.js to run the [interaction tests](tests/luci.js) on the staged LuCI scripts. A failure stops the build before it produces a new package. This check adds no Node.js requirement to the router or the LuCI feed build.

Both services use OpenWrt's `rc.common` and `procd`. CI uses a [pinned test image](tests/openwrt-rootfs.sha256). To test another OpenWrt x86-64 root filesystem locally, set `OPENWRT_ROOTFS` to its extracted directory. See the [service lifecycle guide](docs/ucode.md#服务启停) (in Chinese).

Use OpenWrt `ucode` with the `fs`, `uci`, `ubus`, `uloop`, `socket`, `io`, `digest`, `struct`, `zlib` and `luci.core` modules. The audio tests also need `math` (`ucode-mod-math`). Install `timeout`, `unshare` and `nsenter` for the isolation tests. See the [ucode and VM test guide](docs/ucode.md) (in Chinese). Local packaging also uses the LuCI host tool `po2lmo`. Use an SDK-built copy or run `make -C modules/luci-base/src po2lmo` in a LuCI checkout. Add the tool to `PATH` or set `PO2LMO` to its executable. The translation tests and scanner use GNU gettext. The [translation guide](docs/translations.md) explains how the local bundle and LuCI export use separate catalogs.

```sh
ucode -S scripts/compliance.uc
ucode -S tests/compliance.uc
ucode -S tests/install.uc
ucode -S tests/i18n.uc
ucode -S tests/istore.uc
ucode -S tests/playback.uc
ucode -S tests/audio.uc
node tests/luci.js
ucode -S tests/accounts.uc
ucode -S tests/studio.uc
ucode -S tests/chat.uc
ucode -S tests/irc.uc
ucode -S tests/companion.uc
for t in tests/panel/test_*.uc; do ucode -S "$t"; done
sh tests/relay.sh
./build.sh
ucode -S tests/lan.uc
```

</details>

## Usage Notice and License

Use ConsoleLive only on devices and networks you are authorized to manage. Before broadcasting, relaying, or displaying content, check your permissions and comply with applicable laws, platform terms, and content licenses. The software grants no broadcast or redistribution rights. You are responsible for your actions and the content you share under applicable law.

The software is provided as is. Console firmware or service changes may affect compatibility. The warranty disclaimer and limits of liability in [sections 7 and 8 of the Apache License 2.0](LICENSE) apply subject to any liability that applicable law does not allow to be excluded or limited.

Licensed under the [Apache License 2.0](LICENSE). The [Unicode character data](root/usr/share/ucode/consolelive/unicode.txt) includes its own license notice.
