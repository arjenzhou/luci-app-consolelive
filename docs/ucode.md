# ucode 安装与回归验证

## 安装范围

首版 `1.0.0-r1` 使用单一 `luci-app-consolelive` 软件包，按全新安装初始化。接收与看板默认关闭，不导入预发布配置，不接管或清理旧入口。路由器和开发机共用 OpenWrt ucode 运行时与原生模块。LuCI 与浏览器界面使用 JavaScript。

独立安装包面向使用 APK 的 OpenWrt 及兼容固件。安装器依靠 `apk` 验签并解析包依赖，不读取或比较固件发行号。构建主机需要能创建和检查 APK 的工具，路由器只需要安装、验签等客户端功能。

| 职责 | 入口与主要模块 | 核对内容 |
| --- | --- | --- |
| 系统服务 | `root/etc/init.d/`、`init.uc`、`service.uc` | 启停顺序、procd 监控、接口与配置变更、重装和卸载 |
| 直播输入 | `root/usr/libexec/consolelive`、`ingest.uc`、`media.uc` | 固定来源、转发限制、监听器恢复和会话切换 |
| 局域网与转推 | `flv.uc`、`audio.uc`、`publish.uc`、`studio.uc`、`target.uc` | 音量、播放链接、UDP、单场与多平台输出、重试和关播归属 |
| 平台授权 | `consolelive-accounts`、`accounts.uc`、`platforms.uc`、`challenge.uc` | 授权、回调、刷新、取消、过期及退出 |
| 弹幕 | `consolelive-chat`、`chat.uc`、`comments.uc`、`bili.uc`、`irc.uc` | 官方来源、回环接入、过滤、昵称和主机显示 |
| 直播看板 | `livepanel-service`、`panel.uc`、`primary.uc`、`room.uc`、`video.uc`、`rtmp.uc` | 演示、配对、只读展示、跟随本场、转推与撤销 |
| 管理与副屏 | `root/usr/libexec/rpcd/`、`htdocs/cgi-bin/`、`viewer_i18n.uc` | 授权范围、请求来源、长度、私密字段和构建时翻译 |

表中的模块位于 [ucode 源码目录](../root/usr/share/ucode/consolelive/)。定时器和套接字交给 uloop。外部工具接收参数数组，二维码输入通过管道传递。FFmpeg 处理音视频，OpenSSL 校验证书，nft 管理本机规则。看板的 RTMP 链路不再加载特定版本的 FFmpeg 共享库。主转推使用 FFmpeg 命令行，路由器管理员仍可能从进程参数看到目标，详见[隐私边界](compliance.md#账号与隐私)。

[本地安装清单](../scripts/package-files)只收录要安装的文件。独立 APK 的安装、重装和卸载入口以及完整安装包中的 `install.uc` 都使用 ucode。LuCI 构建沿用 OpenWrt 标准安装与卸载前流程。两种包共用 [postrm.uc](../postrm.uc)，在删除文件后清除 LuCI 索引缓存并重载 rpcd，移除失效的 RPC 注册。

[scripts/openwrt-sync.sh](../scripts/openwrt-sync.sh) 导出 Makefile、`viewer_i18n.uc`、`postrm.uc`、网页、路由器文件和 LuCI 语言目录。开发机构建、发布检查、自动化测试、配套客户端不进入导出目录。字符过滤数据固定为 Unicode 15.1.0，自带[许可声明](../root/usr/share/ucode/consolelive/unicode.txt)。要复建数据，从 [UCD 15.1.0](https://www.unicode.org/Public/15.1.0/ucd/) 取得 `UnicodeData.txt`、`CaseFolding.txt` 和 `CompositionExclusions.txt`，放在同一目录。运行 `ucode -S scripts/unicode-data.uc <目录>`。生成器核对三份 SHA-256 摘要、许可声明、625 个分页和 1530 条大小写折叠记录，最后原子写入。也可以设置 `UCD_15_1` 为数据目录，再运行 `ucode -S tests/i18n.uc` 在临时副本中逐字节验证。

[scripts/istore-sync.uc](../scripts/istore-sync.uc) 复用 LuCI 导出清单，在新的暂存目录生成商店描述，按需带上主包源码和本地译文。详见[分发方式](translations.md#分发方式)。

## 服务启停

LuCI 导出目录中仅 [consolelive](../root/etc/init.d/consolelive) 和 [livepanel](../root/etc/init.d/livepanel) 两个入口使用 Shell。两者都通过 `rc.common` 管理开机链接、启停命令和服务锁，通过 `procd` 注册独立进程和重载触发器。接收服务的启动和关停顺序是 `S95`、`K10`，看板是 `S97`、`K08`。开机链接与功能开关相互独立，全新安装后只注册触发器。

LuCI 包重装时，[OpenWrt 主线的 `default_postinst`](https://github.com/openwrt/openwrt/blob/60bf4f5a2905269513e433552f2cf7498f274857/package/base-files/files/lib/functions.sh#L405-L415) 跳过已禁用开机启动的服务，[25.12.5](https://github.com/openwrt/openwrt/blob/v25.12.5/package/base-files/files/lib/functions.sh#L401-L409) 仍会对它们调用 `start`。两个入口仅在收到带 `PKG_UPGRADE=1` 的 `start` 时检查各自的开机链接。已启用的服务执行 `restart`，确保进程参数没变时也会加载新代码。已禁用的服务执行 `stop`，避免重装时意外启动或留下旧进程。手动启动不受开机链接限制。

[init.uc](../root/usr/share/ucode/consolelive/init.uc) 读取配置，向启动入口返回开关、校验过的网络参数和变更摘要。只改音量不会重启收流进程。停止时先记录进程号，再由 `procd` 请求退出。ucode 确认旧进程已退出且服务已注销后才清理套接字和规则。重启和接口暂时离线期间保留 PS5 出站阻断规则。

修改入口后，复核改动并更新 [合规检查](../scripts/compliance_lib.uc) 中对应的 SHA-256。运行 `ucode -S tests/install.uc` 时，测试会从运行 ucode 的 x86-64 OpenWrt 根文件系统加载真实的 `rc.common`、`procd.sh`、BusyBox 和 `jshn`。也可将 `OPENWRT_ROOTFS` 指向其他解压后的 OpenWrt x86-64 根目录。测试在临时目录中使用模拟的 ubus 和 nft，不操作宿主机服务。

CI 的[测试镜像清单](../tests/openwrt-rootfs.sha256)只固定回归环境。更新时先核验 OpenWrt 官方发布清单的签名，再一起更新文件名和 SHA-256。测试工具按文件名选择同一版本的软件源并验证索引签名。

## 虚拟机回归流程

准备目标版本的 OpenWrt x86/64 一次性 QEMU 磁盘。使用隔离网络和回环端口转发，关闭外网访问。核对测试包和离线软件源的签名、摘要及文件清单。仅用合成音视频、虚构消息、临时密钥和自建接收端。不要把生产配置或账号放入虚拟机。

1. 分别安装独立包与 LuCI SDK 构建的包。检查默认不开启转推和看板，两个配置文件权限均为 `0600`。不安装 Python，检查两个服务的启动顺序和 `ubus -v list` 返回的 10 个方法。
2. 将 [tests/ucode](../tests/ucode/) 复制到虚拟机临时目录，进入该目录执行 `ucode -S guest.uc`。测试直接导入已安装模块，覆盖账号、开播状态机、弹幕长连、项目会话和外部命令参数。测试结束后丢弃临时磁盘。这些测试不访问真实平台。
3. 登录虚拟机 LuCI，检查直播管理和看板的宽屏、窄屏、深浅色显示。分别使用匿名、只读及管理员会话验证权限。检查二维码、申请、配对、撤销和证书指纹。拒绝跨来源请求、过期会话和无权修改配置的操作。
4. 启用模拟主机重定向和 HTTP-FLV。向 TCP 1935 发布合成 H.264 和 AAC，核对 11935 接收、播放端解码和直播中调音。用虚构弹幕核对本机评论连接与只读 RPC。在不中断视频的情况下切换弹幕，终止测试接收进程，确认转发阻断规则保留且 procd 能恢复接收。
5. 关闭主机重定向，从 11935 直接推流。依次验证单路 RTMP、两路同时转推和 UDP。分别解码音频、视频，核对 MPEG-TS 每 188 字节的同步标记。单独检查看板转推时的来源与转发限制，停用后核对规则清理。
6. 用 [broker.uc](../tests/ucode/broker.uc) 在虚拟机回环地址模拟单场开播服务。它只返回本机接收端。检查开播、轮询、保活、结束和主画面不中断。用签名的虚构消息检查主机显示、抗重放和跟随本场自动停止。
7. 保留一个开机启动的服务，将另一个服务停止并禁用开机启动。在两种安装包上分别测试同版本重装。核对配置、引导链接、运行中的进程和真实安装日志，确认重装步骤未被跳过。再次启用后验证启动与停止。
8. 使用签名的本地软件源同版本重装。直接安装文件的场景单独执行 [离线重装](releases.md#修复已安装的版本)。移走一个模块后确认实际恢复且摘要一致。停止并卸载，核对进程、引导链接、套接字、规则和包文件。确认 `ubus list` 不再列出 `consolelive` 和 `livepanel`。依赖齐全时测试 `ucode ./install.uc --offline`，核对没有写入系统公钥。

## 补充验证

### 首版分发验证

以下为 `1.0.0-r1` 的 x86/64 测试记录。其他固件可用同样的流程复测。安装时由 APK 解析依赖，无需指定 OpenWrt 发行号。

| 测试环境 | 验证结果 |
| --- | --- |
| OpenWrt [CI 测试镜像](../tests/openwrt-rootfs.sha256) | 使用镜像中的 ucode 和原生模块运行离线测试，核对独立 APK 的签名、元数据、权限与安装包摘要。 |
| iStoreOS 25.12.7 虚拟机 | 使用本地软件源安装主包、简体中文语言包和商店描述包。重启后复核安装文件、商店入口、作者、官网及[中英文页面](interaction-review.md#项目主页)。 |
| OpenWrt SNAPSHOT `r39946-396cb9911d` 虚拟机 | 使用独立 APK 离线首装、同版重装和重启。核对 30 项已安装模块测试、10 个 RPC 方法、配置权限、开关和系统公钥。 |

在该 SNAPSHOT 上，软件源中的 `libffmpeg` 声明提供 `libffmpeg-full`，APK 能直接满足主包的依赖。用 FFmpeg 9.1 处理合成 H.264/AAC 流，音量设为 150% 后，音频有效值约为输入的 1.5 倍，采样数和视频数据摘要保持不变。

### 复测注意事项

复核 LuCI 主分支时，在独立的 x86/64 快照 SDK 中加载配套软件源，确认应用的 `download`、`check`、`compile` 均成功。用同一快照的空白虚拟机安装，分别检查配置权限、启动顺序和 RPC 注册。精简镜像需要先准备完整 LuCI 界面。单看包管理器的退出码无法确认每个服务都成功建立了启动链接。

离线音频测试单独使用 `ucode-mod-math`。在开发机上使用 OpenWrt 的 FFmpeg 验证路由端处理时，可将 `FFMPEG` 设为带 `lavfi` 和 `libx264` 的开发机程序，供 `tests/panel/test_local.uc` 模拟收发端。普通播放测试使用突发输入，高清测试按直播速率发送。逐帧核对视频，连接重置导致的缺帧也算失败。

按 [README](../README.md#开发者与源码构建) 运行开发机测试。`ucode -S tests/lan.uc --hd` 使用隔离网络验证 1080p60 合成输入、8 路并发、来源限制、断流恢复、链接复用和出站计数。`tests/relay.sh` 核对转推前后的音视频散列。HTTPS、WebSocket 和 RTMPS 回环使用临时证书，验证有效连接、错误主机名及未知签发方。

虚拟机测试仅说明上述模拟条件下的结果。实体主机的实际流量去向、真实平台授权、开播和设备性能须分别验证。
