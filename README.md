# ConsoleLive

[English](README.en.md) | 简体中文

**不用采集卡、不改主机设置**——在 OpenWrt 25.12 路由器上直接接收 **PS5 原生播送**（也支持 OBS 等局域网推流软件），原样分发到局域网设备观看，或转发到你授权的第三方直播平台。

## 它能帮你做什么

- **PS5 零改机接管播送**：在 PS5 上照常点「播送」并选择 Twitch，路由器自动把画面和声音接到本地处理，**Twitch 全程收不到你的音视频**。
- **局域网多设备一起看**：生成一个局域网播放链接，电脑、手机、平板、电视打开就能看（最多支持 32 路并发），全程不转码、几乎不占路由器 CPU。
- **没有推流码也能直播**：把局域网播放链接直接添加进电脑端的平台官方直播软件或 OBS 作为视频来源，照常开播。
- **多平台转推与官方弹幕**：支持单平台直推（RTMP/RTMPS）、最多 8 路多平台/临时地址管理，以及第三方开放平台官方弹幕的本地显示。
- **副屏与电视弹幕看板**：内置直播看板页与 Android TV 客户端源码（`companion/tv/`），通过一次性 8 位配对码即可在副屏浏览器或电视大字看弹幕。
- **本机扩展协议**：支持回环地址上的外部开播代理与外部弹幕注入接口，使用独立密钥鉴权，便于在路由器本机接入已授权的直播或弹幕工具。
- **PS5 画面原生弹幕**：在 PS5 原生播送时，可把已授权的 B 站官方弹幕同步送到 PS5 自带的播送弹幕界面；只在局域网内由路由器应答，不改主机、不向 Twitch 聊天室发送内容。

## 工作原理

```text
PS5 点「播送 → Twitch」(TCP 1935) ──[路由器转至本机 + 阻断直连 1935 出站]──┐
                                                                           ▼
OBS / 硬件编码器 (rtmp://路由器IP:11935/app) ──────────────────────► 路由器 11935（原样转发，不转码）
                                                                           │
                  ┌───────────────────────────┬────────────────────────────┤
                  ▼                           ▼                            ▼
      局域网多设备观看 (HTTP-FLV)     电脑播放器接收 (UDP)       授权第三方平台 (RTMP/RTMPS)
```

## 快速开始

### 1. 准备条件

- 运行 **OpenWrt 25.12** 且可访问官方软件源的路由器（安装时 `apk` 会按包依赖自动拉齐 `ffmpeg`、`libffmpeg-full`、`python3`、`python3-websockets`、`qrencode` 等组件，无需手动逐个安装）。
- 建议先在路由器 DHCP 中给 **PS5 或推流设备分配固定局域网 IP**，避免重启后 IP 变化导致规则失效。

### 2. 安装软件包

将发布目录中的文件（`install.sh`、`.apk`、`.sha256` 与 `keys/consolelive.pem`）上传到路由器同一目录，执行一条命令即可自动完成摘要校验、签名验证、依赖补齐与安装：

```sh
sh ./install.sh
```

> **手动执行（与脚本完全等价）**：
> ```sh
> sha256sum -c luci-app-consolelive-*.apk.sha256
> cp keys/consolelive.pem /etc/apk/keys/consolelive.pem
> apk update && apk add ./luci-app-consolelive-*.apk
> ```
> 请通过把公钥复制到 `/etc/apk/keys/` 的方式安装，**不要**在联网环境下仅用 `apk --keys-dir` 替代系统公钥目录（否则无法验签 OpenWrt 官方源，也就无法自动拉取依赖）。如果路由器完全离线且依赖已提前装好，可执行 `sh ./install.sh --offline`。

安装后在 LuCI 的 **服务 → ConsoleLive** 下即可使用「直播管理」与「直播看板」（详见 [直播看板说明](docs/panel.md)）。

### 3. 在 LuCI 配置并开播

1. 打开路由器管理页 **服务 → ConsoleLive → 直播管理 → 视频转推**。
2. 在「**接收视频**」中保持默认「**PS5 原生播送（推荐）**」，选择所在网络并填入 **PS5 的固定局域网 IP**。
   - 若改用 OBS 或其他推流软件，将视频来源切换为「自定义 RTMP 推流」，再把页面顶部显示的 `rtmp://<路由器IP>:11935/app` 填入推流软件（串流密钥填 `consolelive`，**不要填平台密钥**）。
3. 选择输出方式：
   - **局域网观看**：最简单，适合本地看画面或喂给电脑端官方直播软件；想让家里多台设备用同一链接看，把「观看范围」改为「整个所选局域网」。
   - **直接推到一个平台**：填入目标平台签发的 RTMP / RTMPS 地址和推流码。
   - **多平台或临时地址**：最多管理 8 个目标，支持单场临时地址和开放平台授权开播。
   - **发给电脑上的 VLC**：单播推送到指定电脑的 `udp://@:12340`。
4. 开启「**启用转推**」并勾选下方授权确认，点击「**保存并应用**」。
5. 在 PS5 上点击「**播送 → Twitch**」（或启动你的推流软件）。页面顶部变为「已收到视频」后即可观看或转发；结束时在 PS5 控制中心停止播送。

## 怎么观看局域网播放链接

选择「局域网观看」后，复制页面顶部显示的 `http://<路由器IP>:18080/live/....flv` 链接。该链接是 **HTTP-FLV 直播流，浏览器无法直接播放**，请使用以下播放器打开「网络串流 / URL」：

- **macOS**：[IINA](https://iina.io/)、`mpv`、VLC（在 macOS 上若一直加载，请检查「系统设置 → 隐私与安全性 → 本地网络」是否放行该播放器）
- **Windows / Linux**：PotPlayer、`mpv`、VLC、`ffplay`
- **手机 / 平板 / 电视**：VLC for Mobile、`mpv-android`
- **直播软件接入**：在电脑端官方直播软件或 OBS 中添加「媒体源 / 网络视频源」，填入该链接即可。

> 播放链接默认每场直播随机生成，停播即失效（可在设置里开启「下次直播沿用这个链接」以便提前复制）。链接为局域网明文传输，请勿分享给无关人员或映射到公网。

## 常见问题

**画质会变糊吗？路由器性能扛得住吗？**  
全程采用原样复制（不转码），不会额外压缩画质，也几乎不消耗路由器 CPU。画面清晰度取决于 PS5 播送设置或编码器输出码率；并发观看人数越多，占用的局域网出站带宽越高（例如 6 Mb/s 视频同时给 3 台设备看约占 18 Mb/s）。

**会不会不小心真的把画面推到 Twitch？**  
只要视频来源选为「PS5 原生播送」且填写的 IP 与 PS5 当前实际 IP 一致，路由器会把发往 TCP 1935 的连接转到本地，并阻断同来源直连 1935 的转发流量。如果切换成了**自定义 RTMP 推流**、或者 **PS5 换了新 IP**，请勿在 PS5 上点 Twitch 播送。

**路由器装了透明代理插件有影响吗？**  
如果透明代理插件抢先接管了 PS5 发往外部的 TCP 1935 流量，可能会导致本插件收不到画面。请在代理规则中将 PS5 设备或 TCP 1935 端口设为直连绕过，并点击页面右上角「故障诊断」核对 11935 计数。

**刚开播时为什么等一两秒才出画面？**  
新加入的播放器和推流目标会等待下一个视频关键帧再开始输出，属于正常现象，通常等待 1–3 秒即可出画。

## 进阶使用文档

- [多平台直播与临时地址管理](docs/studio.md)
- [开放平台账号授权与本地弹幕](docs/accounts.md)
- [副屏与电视直播看板](docs/panel.md)
- [配套 HTTPS 回调服务与移动端宿主接入](companion/README.md)
- [平台接入说明与验收条件](docs/platform-research.md)
- [合规与隐私核对记录](docs/compliance.md)

## 开发者与源码构建

<details>
<summary>展开查看仓库结构、本地构建与离线测试命令</summary>

```text
.
├── Makefile          # OpenWrt / LuCI 标准软件包定义 (luci-app-consolelive)
├── LICENSE           # Apache-2.0 开源许可证
├── build.sh          # 本地 apk-tools 3 打包与验签脚本
├── htdocs/           # LuCI 前端、看板页面与 CGI (/www)
├── root/             # 路由器后端服务、init 脚本与 rpcd (/)
├── companion/        # 配套 HTTPS 回调服务、抽象移动端宿主协议与 Android TV 端
├── docs/             # 使用说明与合规文档
├── scripts/          # 打包清单、APK 生命周期钩子与合规检查
└── tests/            # 离线单元测试、LuCI 契约测试与隔离网络回环测试
```

构建机需要 Linux、Python 3、OpenSSL、Node.js、带 `libx264` 的 FFmpeg、BusyBox、iproute2、nftables 与 `apk-tools` 3（可用 `APK` 指定可执行文件，用 `APK_SIGN_KEY` 指定仓库外的签名私钥）：

```sh
python3 -B scripts/compliance.py
python3 -B tests/compliance.py
python3 -B tests/install.py
python3 -B tests/playback.py
node tests/luci.js
python3 -B tests/accounts.py
python3 -B tests/studio.py
python3 -B tests/chat.py
python3 -B tests/irc.py
python3 -B -m unittest discover -s tests/panel -p 'test_primary.py'
sh tests/relay.sh
./build.sh
python3 -B tests/lan.py
```

</details>

## 使用须知与开源许可

本项目仅提供局域网音视频接收、转发与本地展示工具，不授予任何第三方直播平台的开播权限或第三方内容的传播权。使用者应事先取得必要授权并遵守适用法律法规及平台规则。

本项目采用 [Apache License 2.0](LICENSE) 开源许可。
