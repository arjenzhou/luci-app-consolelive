# 获批应用的回调和设备接入

此目录供已拥有第三方直播开放平台应用权限的开发者使用。没有这些权限的主播可直接使用 [局域网观看](../README.md#怎么在局域网观看)。固定地址和单场临时地址不需要部署本服务。

[server.uc](server.uc) 是单用户回调服务。它只保存短期任务，不处理直播音视频。OpenWrt 与移动端均主动访问 HTTPS。无需在公网暴露 OpenWrt、LuCI、SSH 或本地弹幕端口。移动端代码必须集成到已获批的宿主应用中。本项目没有随附手机开播应用或开播 SDK，任务流程只用模拟接口验证过。详见[准入与验证范围](../docs/platform-research.md#3-网站身份核对与获批硬件移动应用)。

## 运行环境

在自己控制的 HTTPS 服务器上，用普通服务账号运行 `ucode -S companion/server.uc`。请保留仓库中 `companion/` 和 `root/usr/share/ucode/consolelive/` 的相对位置，安装 `socket`、`uloop`、`digest`、`io`、`fs`、`uci` 模块。共享模块需要加载 `uci`，回调服务无需读取路由器配置。默认绑定 `127.0.0.1:17866`，可用 `PORT` 改本地端口。每个实例对应一个路由器所有者和一台获授权的设备。保持单进程，多个进程之间不会共享任务。

获批宿主如使用 `douyin.uc` 发送弹幕，还需在 Linux 上提供 `openssl`、`timeout` 和可信 CA 证书。调用 `LiveCompanion` 时填入看板显示的局域网 IPv4 和端口，并用 `cafile` 指定签发该 IP 证书的可信 CA。独立的 `feed.uc` 进程验证证书中的 IP，拒绝重定向，单次请求限时 6 秒，含清理最多 10 秒。签名请求体只经过管道，不写入磁盘。

| 环境变量 | 用途 |
| --- | --- |
| `ROUTER_KEY` | 必填，供路由器调用 `/v1/router` |
| `APP_KEY` | 使用获批硬件开播设备时提供，网站登录无需此项。供获批宿主调用 `/v1/app` |
| `GRANT_KEY` | 已有开放平台业务回调处理器时提供。供已验签的处理器调用 `/v1/grant` |
| 开放平台 WebHooks 密钥 | 仅直接处理符合通用 WebHooks 签名格式的开播回调时提供，对应 [server.uc](server.uc) 中读取的应用密钥变量 |

为每个 `*_KEY` 独立生成至少 32 字节的随机值并转成十六进制，例如使用 `openssl rand -hex 32`。不同角色不要共享密钥。服务端接受 32 至 256 个 URL 安全字符。通过受保护的服务环境注入密钥。不要写进代码、二维码、URL 或可公开下载的 App 资源。移动端通过自有的可信配对流程取得专用密钥，并使用系统的安全存储。

在已有 HTTPS 站点中，只转发 [server.uc](server.uc) 所需的 `/v1/(router|app|grant)` 及已启用的 OAuth/WebHooks 回调路径，关闭相关访问日志，限制请求体大小、请求速率和来源。不要把请求查询串、请求体或 Authorization 头写入上游日志、CDN 分析或错误跟踪系统。

```nginx
# 仅转发实际启用的路径，具体回调路径见 companion/server.uc
location ~ ^/v1/(router|app|grant)$ {
    access_log off;
    client_max_body_size 16k;
    proxy_request_buffering on;
    proxy_pass http://127.0.0.1:17866;
    proxy_read_timeout 8s;
    proxy_set_header Host $host;
    proxy_set_header Authorization $http_authorization;
}
```

路由器中填写服务根地址，例如 `https://live.example.org`，不要附加 `/v1/router`。插件验证 HTTPS 证书并拒绝 HTTP 重定向。设备端填写完整地址 `https://live.example.org/v1/app`。代理和宿主应用也必须信任该域名的证书。

## 开放平台网页授权与开播回调

**账号授权**：在开放平台登记对应的 HTTPS OAuth 回调路径。路由器先登记随机 state，再在 LuCI 提供手机二维码和电脑链接。账号授权通过后，服务接收 `code` 和 `state` 并跳转到无参数的完成页。路由器取回结果、核对 state 并向开放平台换取令牌。服务无需处理账号登录密码。

**本场开播确认**：使用另一条独立回调路径。根据实际签约文档选择以下一种接法。

1. 已有运营方分配的业务回调时，在已获批的服务端按该协议验签，拒绝无效或过期回调。将核实后的字段转换为下表格式，以 `Authorization: Bearer <GRANT_KEY>` 向 `POST /v1/grant` 提交 JSON。
2. 只有当获批回调使用开放平台通用 WebHooks 签名格式且包含所需字段时，才可直接接入服务端内置的 WebHooks 路由。实现按原始请求体和应用密钥核对签名，处理签名有效的验证事件，数据字段可在根对象或 `content` 中。具体包络以实际签约文档为准。

| 字段 | 对应内容 |
| --- | --- |
| `third_live_uuid` | 获得本场授权链接时提交的唯一 ID |
| `open_id` | 当前主播的应用开放标识 |
| `biz_code` | 当前应用业务码。若回调提供，将与登记值核对 |
| `live_token` | 仅本场可用的一次性开播凭据 |

路由器和配套服务都核对本场 ID 与用户。相同回调的重试不会重复开播。路由器取回结果后请求清除对应任务。未消费的授权请求最多保留约 320 秒。手动提交回调的流程见[直播管理说明](../docs/studio.md)。

## 网站扫码登录回调

仅维护已有的抖音网站授权时才需要此项。请在已登记的网站应用中核对 HTTPS 回调地址。在 LuCI「平台接入 → 已有的抖音网站授权 → 编辑网站设置」中核对应用凭据、回调地址、此服务的根地址和路由器密钥。配套服务只需 `ROUTER_KEY`。网站密钥和用户令牌由路由器保管。

路由器提交短期任务，用户通过官方网页扫码。服务核对回调类型，收到结果后重定向到无参数的完成页，回调地址不会在完成页显示。路由器取回结果、核对 state、交换令牌并核对昵称。不同平台的回调路径彼此隔离。拒绝、重复或过期的授权不能作为新的授权使用。未部署本服务时可[手动提交完整回调网址](../docs/accounts.md#回调地址如何填写)。

## 获批移动宿主应用接入

第三方平台的硬件开播 SDK 需先完成平台审批，使用平台发放的 SDK、注册参数、登录回调与账号权限。本仓库不含厂商二进制、闭源 SDK 头文件、App ID 或签名材料。

### 只确认登录

「检查设备」查询最近 30 秒内是否有支持单独登录的宿主联系服务。设备在线与已登录分别显示。在 LuCI 发起「请手机确认登录」后，宿主应用提示核对配置名。用户同意且 SDK 确认已登录时，只向配套服务报告确认结果。拒绝或 SDK 登录失败时报告拒绝。登录任务不会进入开播、关播和场次恢复流程，用户仍需单独确认实际开播。

### iOS

将 [英文](ios/en.lproj/ConsoleLive.strings)和[简体中文](ios/zh-Hans.lproj/ConsoleLive.strings)的 `ConsoleLive.strings` 作为同一组本地化资源加入宿主应用主包。缺少资源时显示英文。确认登录只把结果发回配对路由器。授权直播前还会显示目标、标题和分区（如有），并说明推流地址去向。

将 [ios/](ios/) 目录中的控制器头文件与实现文件加入获批宿主的 Objective-C ARC 目标。示例仅依赖 UIKit、Foundation 和 Security（使用的定时器需要 iOS 10 或以上版本），不直接引用任何闭源 SDK 头文件或方法签名。

1. 宿主按获批 SDK 文档自行初始化开播 SDK 并实现宿主协议（登录状态检查、触发登录、硬件推流开播和按房间号关播）。
2. 在主线程初始化控制器，传入完整设备端 URL、独立设备密钥、宿主协议实现对象、当前可见的 `UIViewController` 和状态回调。宿主强引用控制器并调用 `startPolling`。
3. 单独登录请求通过宿主协议核对登录状态并回传结果。收到开播请求时弹出本场确认；用户确认后检查登录、再次核对任务状态，再调用宿主的硬件开播方法取得房间号和推流地址。路由器申请关播或用户调用 `endCurrentBroadcast` 时，只对本场记录的房间号调用关播方法。
4. 离开页面或切换账号前调用 `stopPolling`，保留控制器直到收到收尾结果。不要假设 iOS 允许应用在后台持续轮询。若 App 上次异常退出，在原宿主账号和端点下重新创建控制器读取未完成记录。

### Android

提示文字通过宿主的 Android 资源配置选择中文或英文，不依赖宿主的 `R` 包名。用户填写的名称、标题与分区原样显示。回调完成页会根据浏览器语言提示用户回到路由器核对实际授权结果。

将 [ConsoleLiveDevice.java](android/ConsoleLiveDevice.java) 放入获批宿主的 `org.consolelive.bridge` 包。宿主声明网络权限并实现 `ConsoleLiveDevice.Host`。源文件不猜测非公开 SDK 的类路径、构造器或结果对象类型。

可直接继承 [ConsoleLiveConsentHost](android/ConsoleLiveConsentHost.java) 使用随附的原生确认窗口。宿主实现 `isAuthorized()` 与 `login(Activity, LoginResult)` 两个 SDK 入口，并实现下列开播、关播及状态回调。登录成功、失败和取消时都要调用 `LoginResult.complete`。页面恢复到前台后调用 `attach(activity)`，销毁前调用 `attach(null)`。没有可交互窗口时，任务留在服务端，直到用户回到前台或请求过期。

- 自定义宿主可实现 `supportsLogin()` 返回 true，并在 `confirmLogin(label, decision)` 处理单独登录。默认不接收此类请求。随附的 `ConsoleLiveConsentHost` 已实现登录确认窗口。
- 自定义窗口时，`canPrompt` 和 `confirm` 都在主线程调用。仅在可以弹出确认窗口时返回允许，显示本场请求并调用宿主已有的账号授权逻辑。用户确认且宿主 SDK 确认已登录后调用 `Decision.accept()`，拒绝或登录失败调用 `decline()`。每次请求最多接受一次决定。
- `startHardwareBroadcast` 在工作线程调用获批 SDK 的硬件推流开播方法，成功后构造 `new ConsoleLiveDevice.Broadcast(openRoomId, pushUrl)`，失败时抛出异常。标题与分区若无受支持的设置方法，仅供确认。
- `closeHardwareBroadcast` 在工作线程使用收到的 `openRoomId` 关播。失败时抛出异常以便稍后重试。禁止按「当前房间」盲目关闭账号其他直播。
- `status` 在主线程接收可显示的状态。宿主通过 `startPolling()`、`endCurrentBroadcast()` 和 `stopPolling()` 管理生命周期。请在前台保持连接，将私有偏好文件 `consolelive_owner.xml` 排除在备份之外，切换账号前先完成关播。

### 设备任务约定

所有 `/v1/*` 请求使用 HTTPS POST、JSON 和各自的 Bearer 密钥。成功响应含 `ok`，按 ID 操作还会返回同一 `id`。单独登录使用 48 位随机十六进制 ID。每个实际开播任务使用随机 UUID。移动端确认开播时再生成独立的随机 `claim` 并在后续请求中携带，防止同一任务被不同实例重复启动。

| 调用方 | 操作 | 行为 |
| --- | --- | --- |
| 路由器 | `device` | 读取最近的设备联系时间和是否支持单独确认登录 |
| 路由器 | `open`、`poll`、`discard` | `kind=device_login` 只登记配置名和一次性请求 ID，取得确认或拒绝后清除 |
| App | `list` | 携带 `"can_login":true` 才会收到独立的 `logins` 数组。未声明该能力时只返回开播任务 `jobs` |
| App | `login_result` | 携带登录任务 ID 和布尔值 `authorized`。无需发送 SDK 令牌、推流地址或房间号 |
| 路由器 | `open` | 登记任务的 ID、类别、显示名、预设标题和分区 |
| App | `list`、`claim`、`reject` | 查看等待项，确认后领取，或拒绝。单个服务同一时刻只允许一个活跃硬件开播任务 |
| App | `started` | 提交本次 SDK 返回的 `room_id`、`push_url`。任务若已被取消则立即关播 |
| 路由器 | `poll`、`keep` | 读取本次结果。首次确认房间后服务移除推流地址，随后约每 15 秒续期 |
| 路由器 | `close` | 按任务和已知房间申请关播，重复调用可查看收尾结果 |
| App | `status`、`ended` | 约每 3 秒检查任务。收到关播要求后调用 SDK，成功后确认结束 |
| App | `uncertain` | SDK 可能已创建直播但无法核实房间时报告不确定状态，申请方需亲自核实 |

控制器在调用开播 SDK 前先保存本场请求标识和领取凭据。若 App 在等待开播结果时退出，重开后会报告结果未知，避免重复申请或误关其他房间。收到有效房间号后才允许按该房间执行关播。控制器只保留收尾需要的 ID、端点、领取凭据和状态，不落盘推流地址。

服务端推流任务 90 秒未续期后要求设备关播。设备连续约 70 秒无法联系服务时也会尝试关闭自己创建的房间。宿主系统挂起、网络完全中断或 SDK 未返回房间号时，无法保证自动关播。服务重启会丢失内存任务，请到平台核实直播状态。
