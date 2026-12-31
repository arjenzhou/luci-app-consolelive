# 界面语言与分发

## 分发方式

在主仓库维护一份 [Makefile](../Makefile)、[安装清单](../scripts/package-files)、网页和路由器源码。修改功能后重新导出，避免在渠道目录单独修改功能。导出和投稿分开进行。

| 渠道 | 产物 | 简体中文 |
| --- | --- | --- |
| 独立 APK | `./build.sh` 在 `dist/bundle/` 生成单包和安装文件 | 主包内置 |
| OpenWrt LuCI | `sh scripts/openwrt-sync.sh "$LUCI"` 导出到 `applications/luci-app-consolelive/` | 首次提供未翻译的语言文件，之后由 Weblate 维护 |
| iStore | [导出工具](../scripts/istore-sync.uc) 在临时目录生成 `apps/consolelive/` | 完整导出时由 LuCI 构建系统从本地译文生成独立语言包 |

两个管理页底部的项目主页跟随 LuCI 的页面语言。中文打开[中文主页](https://arjenzhou.com/consolelive/)，其他语言打开[英文主页](https://arjenzhou.com/consolelive/en/)。软件包与商店各使用一个固定网址，取自 `LUCI_URL`。更新网址时同步修改 [projectLink](../htdocs/luci-static/resources/consolelive/setup.js)、中英文自述和测试。维护者显示名取自 `PKG_MAINTAINER`，投稿签署另按上游要求办理。

## 安装后怎样选择语言

管理页和菜单跟随 LuCI。使用本地单包时，安装包已包含 ConsoleLive 的简体中文译文。如果 LuCI 语言列表里没有简体中文，先安装 `luci-i18n-base-zh-cn`。副屏浏览器和 Android 电视各自选择语言，不需要修改路由器设置。缺少对应语言时显示英文。

独立 APK 与 LuCI 或 iStore 的中文语言包写入同一路径。请选择一种安装来源，避免混装。

## 本地单包

- 管理页以英文写入 `_('…')`，菜单和权限说明同样使用英文。动态值使用 `.format()`，中文保留相同的占位符类型与顺序。只传入静态、无标记的界面文案。
- `locales/zh_Hans/consolelive.po` 是本地单包的简体中文译文。`build.sh` 用 LuCI 的 `po2lmo` 编译得到 `/usr/lib/lua/luci/i18n/consolelive.zh-cn.lmo`。工具只在构建和解包核验时使用。
- 副屏需要在配对前显示说明。`viewer_i18n.uc` 在构建时从同一份语言文件提取 `screen.js` 使用的词条，写入安装树里的静态脚本。它只读取单数、无上下文、已经确认的译文。用单引号字面量标记副屏词条，避免动态查找。无需额外接口、外部翻译服务或 LuCI 管理会话。
- 只有内置演示消息携带 `sample` 编号。管理页、浏览器副屏和电视按编号显示本地示例。编号未知时显示服务端的英文正文。真实消息保持原文。

## 导出到 LuCI

在本仓库根目录运行 `sh scripts/openwrt-sync.sh "$LUCI"`，其中 `LUCI` 指向已检出的 LuCI 源码目录。脚本替换该应用的 Makefile、构建辅助文件、网页和路由器文件，更新模板，保留目标目录已有的语言文件。使用单独的工作区，先检查有没有需要保留的本地修改。

首次导出只包含 `po/templates/consolelive.pot` 和一个没有译文的 `po/zh_Hans/consolelive.po`。本地译文目录、编译后的语言文件、移动端代码和构建产物不随投稿导出。按 [LuCI 的翻译说明](https://github.com/openwrt/luci/blob/master/CONTRIBUTING.md#translations)，上游译文由 Weblate 管理。没有可用译文时，上游版保持英文。

检查模板时，在 LuCI 源码根目录运行以下命令。请使用 LuCI 自带的扫描器，保留相对于该仓库的行号和路径。

```sh
app=applications/luci-app-consolelive
./build/i18n-scan.pl "$app" > "$app/po/templates/consolelive.pot"
```

更新包源码时，将新模板同步回本地仓库，保持本地初始语言文件与模板词条一致且未翻译。独立 APK 和 iStore 的简体中文译文统一维护在 `locales/zh_Hans/consolelive.po`。不要在上游工作区批量改写现有的 `.po` 文件。

## 导出到 iStore

目标环境为使用 APK、提供 LuCI 且依赖齐全的 iStoreOS。按 [App Hub 目录约定](https://github.com/istoreos/istoreos-app-hub/blob/main/docs/app-template.md)在仓库外准备新目录。每次导出都检查源码并拒绝覆盖已有的 `apps/consolelive/`。

```sh
stage=$(mktemp -d)
ucode -S scripts/istore-sync.uc "$stage"
```

- `luci-app-consolelive/` 复用 LuCI 导出结果，只在副本中将构建入口改为 `$(TOPDIR)/feeds/luci/luci.mk`，并放入简体中文译文。LuCI 构建系统生成主包和 `luci-i18n-consolelive-zh-cn`，语言包沿用 LuCI 的版本规则。
- `app-meta-consolelive/` 只有根据[模板](../istore/Makefile.in)生成的 Makefile 和商店图标。作者、官网、版本取自主包。按 [iStore 元数据约定](https://github.com/istoreos/openwrt-app-meta#makefile书写约定)，依赖列表只列主包及其专属语言包，公共依赖交给主包。商店通过「打开」进入 LuCI，不自动启动接收或看板。

按 [iStore 收包原则](https://github.com/istoreos/istore-repo#原则)，投稿前先核对目标版本和架构的官方软件源。如果已提供主包和中文语言包，只导出商店描述与图标。若只提供了主包，先核对语言包供应情况，避免重复提交主包或留下无法安装的依赖。

```sh
stage=$(mktemp -d)
ucode -S scripts/istore-sync.uc --meta-only "$stage"
```

导出结果不含 SDK 或商店构建框架。投稿前按目标仓库的同步说明预演映射，分别用 LuCI 和 iStore 构建环境复核包内容、签名、依赖和全新安装。导出工具不提交或上传文件。

## 回归检查

在本仓库运行 `ucode -S tests/i18n.uc`、`node tests/luci.js`、`ucode -S tests/install.uc`、`ucode -S tests/istore.uc` 和 `ucode -S scripts/compliance.uc`。导出测试逐项比对两种渠道的文件、权限和内容。用 `./build.sh` 打包后复查签名、解包内容与权限。检查中英文管理页各配对另一种语言的副屏，核对倒计时、授权、断开与清屏。电视和手机宿主的语言资源另见[配套服务说明](../companion/README.md)。
