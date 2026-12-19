# 直播看板与电视端

ConsoleLive 在 **服务 → ConsoleLive → 直播看板** 内置局域网直播看板，用于在副屏浏览器或电视上临时显示授权的直播间消息，并支持单场临时转推。看板服务默认关闭（`/etc/config/livepanel`），不启用时不运行常驻进程。

## 功能概览

- **浏览器看板**：通过路由器 HTTPS 页面提供全屏、纯黑背景、字号调节、浏览器画中画（Document Picture-in-Picture）与可选本机朗读。
- **局域网设备配对**：由管理员在 LuCI 核对设备局域网 IP 后生成 8 位一次性配对码（2 分钟有效，单次仅配对一台设备，最长 2 小时），显示端无需登录 LuCI。
- **官方消息源与演示模式**：支持内置 5 分钟合成消息演示、开放平台互动项目长连、开放平台网页 OAuth 长连以及 `companion/` 中的获批本地宿主评论适配器。所有来源均只显示本房间文字正文、去除观众标识、不落盘并在结束或断开时清空。
- **场次联动**：可随当前正在进行的直播场次自动结束；当前直播停止或切换时自动清空看板并撤销配对。
- **单场临时转推**：支持限定单一局域网发送端 IP 在端口 11945 直连原样转推至明确授权的 RTMP/RTMPS 目标（优先 RTMPS）。
- **Android TV 客户端**：源码位于 `companion/tv/`，支持局域网 HTTPS 证书指纹核对、一次性配对码、独立看板与可选悬浮窗模式。

## 离线测试

```sh
python3 -B -m unittest discover -s tests/panel -v
```

> `tests/panel/test_local.py` 中涉及 `libavformat` 回环的测试需要运行环境具备 `libavformat.so.60` 共享库与带 `libx264` 的 FFmpeg；Android TV 客户端构建需要 JDK 17、Gradle 8.11 与 Android SDK 35（详见 `companion/tv/build.sh`）。
