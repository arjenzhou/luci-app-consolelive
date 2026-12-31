# ConsoleLive

[English](README.en.md) | 简体中文 | [项目主页](https://arjenzhou.com/consolelive/)

**不用采集卡、不改主机设置**——在 OpenWrt 路由器上直接接收 **PS5 原生播送**（也支持 OBS 等局域网推流软件），分发到局域网设备观看，或转发到你授权的第三方直播平台。

**独立项目声明**　ConsoleLive 与索尼集团及 Sony Interactive Entertainment 无隶属或合作关系，未获其赞助、认证或背书。PlayStation 和 PS5 是 Sony Interactive Entertainment Inc. 的[商标或注册商标](https://www.playstation.com/en-us/legal/copyright-and-trademark-notice/)，此处仅用于说明兼容性。

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/consolelive-demo.svg">
    <img src="docs/media/ConsoleLive-preview.webp" alt="ConsoleLive 41 秒无声演示，展示 PS5 原生播送接收、IINA 与 OBS 局域网观看、码率监控、PS5 弹幕与直播看板">
  </picture>
</p>

演示完整流程：在路由器选定 PS5 并在主机点击「直播」，用局域网链接在 IINA 与 OBS 同步观看原画，查看多平台码率监控，以及在 PS5 画面与副屏同步看弹幕。演示使用 CC BY 3.0 实机游戏片段，界面状态与弹幕均为模拟。

**B 站一键开播的两种方式**

- **使用兼容插件（Addon）**。可一键在 B 站开播，直接推送 PS5 画面，无需手填推流地址。
- **仅使用本仓库的开源版（不安装 Addon）**。直接接入 [B 站开放平台](docs/studio.md#开放平台网页授权开播)时，需要配置已获批且具备开播权限的应用。主播授权账号后，每场开播仍需单独确认。

## 它能帮你做什么

- **PS5 原生播送**。配置一次后，在主机上点「播送」即可。路由器把指定 PS5 的 TCP 1935 媒体连接转到本机并阻断同来源直连该端口。实际去向需按[实机验收条件](docs/platform-research.md#ps5-原生播送)核对。
- **局域网多设备一起看**：生成一个局域网播放链接，电脑、手机、平板、电视打开就能看（最多支持 32 路并发），画面不重新编码。
- **用电脑端软件开播**。如果平台允许你的账号用官方电脑软件开播，且软件支持 HTTP-FLV 网络视频源，可把局域网链接作为画面来源，在电脑上确认开播。
- **多平台转推与官方弹幕**：支持单平台直推（RTMP/RTMPS）、最多 8 路多平台/临时地址管理，以及已获授权的哔哩哔哩官方弹幕和本机外部弹幕。
- **在 PS5 上看弹幕**。在直播管理里选择弹幕来源和显示设备，直播看板优先显示 PS5 的连接状态和最近弹幕。需要大字显示、朗读时再连接副屏。[查看操作步骤](docs/panel.md)
- **本机扩展协议**：支持回环地址上的外部开播代理与外部弹幕注入接口，使用独立密钥鉴权，便于在路由器本机接入已授权的直播或弹幕工具。

## 工作原理

**PS5 原生播送无需电脑，也无需 OBS。** 配置好路由器后，只需在 PS5 上点「播送」。路由器可以把画面分发给局域网设备，也可以直接推送到已授权的直播平台。

<p align="center">
  <img src="docs/media/flow.svg" alt="PS5 将画面发给路由器。可选择局域网观看、用电脑上的 OBS 推流，或由路由器直推直播平台。">
</p>

**想用电脑开播？** 把路由器生成的局域网播放链接添加为 OBS 的网络视频源，再从 OBS 推流。

<details>
<summary>端口、转发方式与其他可选输入</summary>

路由器将指定 PS5 的 TCP 1935 媒体连接转到本机 11935 端口，并阻断该主机直连外部 1935 端口。视频转发时不重新编码。使用播放链接或向平台转推时可以调节直播音量，单台电脑观看还可选择 UDP 直送。

**其他画面来源**。如果画面来自电脑或硬件编码器，可单独选择 RTMP 输入，用 OBS 或编码器向路由器的 11935 端口推流。

</details>

## 界面截图

以下是 ConsoleLive 管理界面的实际截图，设备地址、直播状态和弹幕均为模拟数据。点击图片可放大。

**局域网观看与直播看板**　在家里的手机、电脑或电视上打开播放链接。直播看板会显示最近的弹幕，以及弹幕是否已发送到 PS5。

<p align="center">
  <a href="docs/screenshots/lan.png"><img width="49%" src="docs/screenshots/lan.png" alt="选择 PS5 原生播送，复制局域网播放链接并设置观看范围"></a>
  <a href="docs/screenshots/panel.png"><img width="49%" src="docs/screenshots/panel.png" alt="直播看板显示已向 PS5 发送弹幕和最近四条消息"></a>
</p>

**接入兼容插件后**　在直播管理里查看 B 站推流状态和实时码率，在「弹幕显示」里开启「在 PS5 上看弹幕」。

<p align="center">
  <a href="docs/screenshots/studio.png"><img width="49%" src="docs/screenshots/studio.png" alt="通过外部开播服务向 B 站转推，查看码率曲线和停止并关播按钮"></a>
  <a href="docs/screenshots/chat.png"><img width="49%" src="docs/screenshots/chat.png" alt="接收本机服务提供的弹幕，开启 PS5 弹幕显示，关闭观众昵称"></a>
</p>

## 快速开始

### 1. 准备条件

- 确认可以登录 LuCI 管理页。精简固件如果还没有 LuCI，可先从官方软件源安装 `luci-ssl`，再打开管理页核对。
- 路由器使用 **APK 包管理器**。OpenWrt 从 [25.12 稳定版](https://github.com/openwrt/openwrt/releases/tag/v25.12.0)起改用 `apk`。后续版本和衍生固件请确认 `apk --version` 可用，且对应软件源提供 `ffmpeg`、`libffmpeg-full`、`ucode` 及其模块、`openssl-util`、`qrencode` 等依赖。在线安装会自动解析依赖。仅有 `opkg` 的固件无法安装此 APK。
- 建议先在路由器 DHCP 中给 **PS5 或推流设备分配固定局域网 IP**，避免重启后 IP 变化导致规则失效。

### 2. 安装软件包

首次安装请下载 [ConsoleLive 1.0.0-r1 完整安装包](https://github.com/arjenzhou/luci-app-consolelive/releases/download/v1.0.0-r1/consolelive-1.0.0-r1.tar.gz)和[校验文件](https://github.com/arjenzhou/luci-app-consolelive/releases/download/v1.0.0-r1/consolelive-1.0.0-r1.tar.gz.sha256)，把两个文件放在路由器的同一空目录。本版使用新的签名公钥，按全新安装设计，不迁移早期测试配置。

在该目录运行以下命令。命令先检查归档和公钥的 SHA-256，安装器再核验 APK 摘要和签名，添加本包公钥并从 OpenWrt 软件源安装依赖。任一步失败都会停止。安装后接收与看板默认关闭。

```sh
sha256sum -c consolelive-1.0.0-r1.tar.gz.sha256 &&
tar -xzf consolelive-1.0.0-r1.tar.gz &&
cd consolelive-1.0.0-r1 &&
echo '9586df19210b2cdc64a430013e6b4d32adeb41eb99d867d995059fb1897b948a  keys/consolelive.pem' | sha256sum -c - &&
ucode ./install.uc
```

若从[源码构建](#开发者与源码构建)，请将整个 `dist/bundle/` 传到路由器，核对自己的签名公钥后，在该目录运行 `ucode ./install.uc`。

> **手动安装**
> ```sh
> sha256sum -c luci-app-consolelive-*.apk.sha256 &&
> apk --keys-dir "$PWD/keys" verify ./luci-app-consolelive-*.apk &&
> cp keys/consolelive.pem /etc/apk/keys/consolelive.pem &&
> apk update && apk add ./luci-app-consolelive-*.apk
> ```
> 请通过把公钥复制到 `/etc/apk/keys/` 的方式安装，**不要**在联网环境下仅用 `apk --keys-dir` 替代系统公钥目录（否则无法验签 OpenWrt 官方源，也就无法自动拉取依赖）。如果路由器完全离线且依赖已提前装好，可执行 `ucode ./install.uc --offline`。

修复同一版本的缺失文件时，在对应版本的完整安装包目录运行 `ucode ./install.uc --reinstall`。请先结束直播。此操作保留配置和各服务的开机启动选择，只重启已设置为开机启动的服务。要求系统的 `apk add` 支持 `--force-reinstall`。

安装后在 LuCI 的 **服务 → ConsoleLive** 下即可使用「直播管理」与「直播看板」（详见 [直播看板说明](docs/panel.md)）。

本地安装包自带简体中文。管理页跟随 LuCI 的界面语言。若设置中没有简体中文，请先安装 LuCI 基础中文语言包 `luci-i18n-base-zh-cn`，选择简体中文并刷新。副屏和电视跟随各自设备的语言，找不到匹配译文时使用英文。

### 3. 在 LuCI 配置并开播

如果从已授权的本机服务打开连接页，选择自动转推、接收弹幕或两者，点「核对设置」。确认直播间、设备和权限后「保存并应用」。拼图图标标出由服务提供的部分，同一直播间无需再填推流地址或另配平台应用。[如何核对和更换连接](docs/studio.md#外部开播服务)

1. 打开路由器管理页 **服务 → ConsoleLive → 直播管理 → 视频转推**。
2. 在「**接收视频**」选择「**PS5 原生播送**」，填入 **PS5 的固定局域网 IP**。设备在其他局域网时，再展开「网络设置」选择对应网络。
   - 若改用 OBS 或其他推流软件，将「画面来源」切换为「OBS 等推流软件（RTMP）」。保存并应用后，把「接收视频」下显示的 `rtmp://<路由器IP>:11935/app` 填入推流软件（串流密钥填 `consolelive`，**不要填平台密钥**）。
3. 选择输出方式：
   - **局域网观看** 默认提供播放链接，供指定设备上的播放器或直播软件使用。多台设备一起看时，把「谁可以观看」改为「整个所选局域网」。
   - **直接推到一个平台**：填入目标平台签发的 RTMP / RTMPS 地址和推流码。
   - **多平台或临时地址**：最多管理 8 个目标，支持单场临时地址和开放平台授权开播。
4. 开启「**启用转推**」并勾选下方授权确认，点击「**保存并应用**」。
5. 确认页面显示「等待 PS5 播送」且设备地址和规则正确，再在 PS5 上点击「**播送 → Twitch**」。使用其他推流软件时，只启动该软件推流。「已收到视频」仅表示路由器收到了画面，还需在播放器或目标平台核对音画。结束时在发送端停止。

### 直播声音太小怎么办

启用转推后，打开 **服务 → ConsoleLive → 直播管理 → 视频转推**。在画面去向下方找到 **直播音量**。声音偏小时可以先从 100% 调到 **150%**，等观众端播放到新声音后再微调。松手后自动保存，下次开播继续使用。直播中可随时调节，无需重新开播。点「恢复原声」回到 100%。

- 调节范围 50% 到 300%。所有直播平台和局域网播放链接共用同一音量。PS5 输出的游戏声和麦克风声音会一起变化，主机耳机音量不变。
- 100% 时音频原样转发。其他档位只重新编码音频并限制峰值，会增加少量延迟和路由器负载。支持 44.1 或 48 kHz 的单声道、双声道 AAC-LC。格式不支持或处理失败时保留原声，页面会提示。
- 直接发送到单台电脑的 UDP 和看板独立临时转推不经过此设置。

## 怎么在局域网观看

在「局域网观看 → HTTP-FLV 播放链接」点击「复制链接」，得到 `http://<路由器IP>:18080/live/....flv`。在以下播放器中选择「网络串流 / URL」打开，普通浏览器无法直接播放 HTTP-FLV。

- **macOS**：[IINA](https://iina.io/)、`mpv`、VLC（在 macOS 上若一直加载，请检查「系统设置 → 隐私与安全性 → 本地网络」是否放行该播放器）
- **Windows / Linux**：PotPlayer、`mpv`、VLC、`ffplay`
- **手机 / 平板 / 电视**：VLC for Mobile、`mpv-android`
- **直播软件接入**：在电脑端官方直播软件或 OBS 中添加「媒体源 / 网络视频源」，填入该链接即可。

> 播放链接默认每场直播随机生成，停播即失效（可在「高级设置」里开启「下次直播沿用这个链接」以便提前复制）。链接为局域网明文传输，请勿分享给无关人员或映射到公网。

如果一直用同一台电脑接收，可在「局域网观看 → 高级设置」开启「直接发送到指定电脑（UDP）」，填写电脑的局域网 IP，保存并应用。在该电脑用 VLC 打开 `udp://@:12340`。此时只发给这一台电脑，不生成链接。

## 在 PS5 上看弹幕

1. 在「直播管理 → 弹幕显示」核对[弹幕来源](docs/accounts.md#弹幕显示)。已经选好来源时可直接跳到下一步。
2. 在同一页打开「在 PS5 上看弹幕」并「保存并应用」。可到「直播看板」查看连接状态，无需启用看板服务或配对设备。
3. 按上文确认播送路径。在 PS5 上播送后，打开「控制中心 → 直播功能卡 → 显示聊天」。

「已向 PS5 发送弹幕」表示路由器已发送，请在游戏画面核对。Remote Play 能否看到聊天取决于实际设备和客户端。路由器不会把弹幕合成到 HTTP-FLV 或 UDP 视频里，也不会向 Twitch 聊天室发言。需要单独看时，展开「另用手机或电视看弹幕（可选）」。

## 常见问题

**画质会变糊吗？路由器性能扛得住吗？**  
视频始终原样转发，调节音量只处理音频。路由器负载取决于码率、连接数和设备性能。画面清晰度取决于 PS5 播送设置或编码器输出码率；并发观看人数越多，占用的局域网出站带宽越高（例如 6 Mb/s 视频同时给 3 台设备看约占 18 Mb/s）。

**会不会不小心真的把画面推到 Twitch？**  
本机规则只覆盖配置的设备、接口和端口。选了「OBS 等推流软件（RTMP）」、PS5 更换了 IP、规则未生效或无法确认实际去向时，请勿在 PS5 上点 Twitch 播送。局域网能播放或本机收不到视频，都无法单独证明 Twitch 未收到音视频。

**路由器装了透明代理插件有影响吗？**  
如果透明代理插件抢先接管了 PS5 发往外部的 TCP 1935 流量，可能会导致本插件收不到画面。请先停止播送，再核对路由器上的代理和防火墙规则。右上角「故障诊断」里的 11935 计数只说明本机收到的连接。

**刚开播时为什么等一两秒才出画面？**  
新加入的播放器和推流目标会等待下一个视频关键帧再开始输出，属于正常现象，通常等待 1–3 秒即可出画。

## 进阶使用文档

- [多平台直播与临时地址管理](docs/studio.md)
- [平台接入、主播授权与本地弹幕](docs/accounts.md)
- [PS5 弹幕与可选副屏](docs/panel.md)
- [配套 HTTPS 回调服务与移动端宿主接入](companion/README.md)
- [平台接入说明与验收条件](docs/platform-research.md)
- [界面复查与验证范围](docs/interaction-review.md)
- [合规与隐私核对记录](docs/compliance.md)

## 开发者与源码构建

独立 APK、LuCI 和 iStore 共用一套应用源码。由 [Makefile](Makefile) 统一维护版本、维护者和主页。参见[三种分发方式与导出步骤](docs/translations.md#分发方式)。导出目录只用于本地核对和准备投稿。

[发布流程](docs/releases.md)说明了如何从 Makefile 生成标签名，以及如何在不发布的情况下验证构建。

<details>
<summary>展开查看仓库结构、本地构建与离线测试命令</summary>

```text
.
├── Makefile          # OpenWrt / LuCI 标准软件包定义 (luci-app-consolelive)
├── LICENSE           # Apache-2.0 开源许可证
├── build.sh          # 本地 APK 打包与验签脚本
├── po/               # LuCI 词条模板和未翻译的初始语言文件
├── locales/          # 独立 APK 与 iStore 构建共用的简体中文译文
├── istore/           # 仅用于商店的描述模板和图标
├── viewer_i18n.uc    # 构建时将副屏译文写入独立看板页面
├── postrm.uc         # 卸载后刷新 LuCI 菜单和 RPC 注册
├── htdocs/           # LuCI 前端、看板页面与 CGI (/www)
├── root/             # 路由器后端服务、init 脚本与 rpcd (/)
├── companion/        # 配套 HTTPS 回调服务、抽象移动端宿主协议与 Android TV 端
├── docs/             # 使用说明与合规文档
├── scripts/          # 打包清单、APK 生命周期钩子与合规检查
└── tests/            # 离线单元测试、LuCI 契约测试与隔离网络回环测试
```

构建与完整测试需要 Linux、与 OpenWrt 一致的 `ucode` 运行时与原生模块、OpenSSL、Node.js、带 `libx264` 的 FFmpeg、BusyBox、iproute2、nftables 与支持 `mkpkg`、`verify`、`adbdump` 和 `extract` 的 `apk-tools`。可用 `APK` 指定可执行文件，用 `APK_SIGN_KEY` 指定仓库外的签名私钥。构建版本来自 Makefile，切换版本时旧安装包及公钥一同保存在 `dist/previous.*/bundle/`。

`build.sh` 在本地用 Node.js 对待打包的 LuCI 脚本运行[交互测试](tests/luci.js)。失败时停止生成新包。路由器和 LuCI feed 构建无需为此安装 Node.js。

两个系统服务通过 OpenWrt 的 `rc.common` 和 `procd` 启停。CI 使用[固定校验和的测试镜像](tests/openwrt-rootfs.sha256)，本地可用 `OPENWRT_ROOTFS` 指定其他 OpenWrt x86-64 根文件系统的解压目录。详见[服务启停](docs/ucode.md#服务启停)。

本地构建和测试使用带 `fs`、`uci`、`ubus`、`uloop`、`socket`、`io`、`digest`、`struct`、`zlib` 和 `luci.core` 模块的 OpenWrt `ucode`。音频测试另需 `math` 模块（`ucode-mod-math`），隔离测试使用 `timeout`、`unshare` 和 `nsenter`。详见 [ucode 模块和虚拟机验证](docs/ucode.md)。本地打包还需要 LuCI 的 `po2lmo`。可使用 SDK 已编译的主机工具，或在 LuCI 源码根目录运行 `make -C modules/luci-base/src po2lmo`。将工具放进 `PATH`，或用 `PO2LMO` 指向该可执行文件。翻译测试和提取需要 GNU gettext。详见[翻译和 LuCI 导出](docs/translations.md)。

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

## 使用须知与开源许可

请仅在有权管理的设备和网络上使用。开播、转发或展示内容前，请核实相关权限并遵守适用法律、平台条款及内容许可。使用本软件不授予开播或传播他人内容的权利。使用者依法对自己的操作和播出内容负责。

软件按现状提供，主机固件或平台服务变更可能影响兼容性。担保及责任限制以 [Apache License 2.0 第 7、8 条](LICENSE) 为准，不影响依法不得免除或限制的责任。

本项目采用 [Apache License 2.0](LICENSE) 开源许可。[Unicode 字符数据](root/usr/share/ucode/consolelive/unicode.txt)另附许可声明。
