# 界面语言和 LuCI 导出

## 安装后怎样选择语言

管理页和菜单跟随 LuCI。使用本地单包时，安装包已包含 ConsoleLive 的简体中文译文。如果 LuCI 语言列表里没有简体中文，先安装 `luci-i18n-base-zh-cn`。副屏浏览器和 Android 电视各自选择语言，不需要修改路由器设置。缺少对应语言时显示英文。

本地单包和 LuCI feed 的语言包可能安装到同一路径。请勿把两种发行方式的中文语言包混装。

## 本地单包

- 管理页以英文写入 `_('…')`，菜单和权限说明同样使用英文。动态值使用 `.format()`，中文保留相同的占位符类型与顺序。只传入静态、无标记的界面文案。
- `locales/zh_Hans/consolelive.po` 是本地单包的简体中文译文。`build.sh` 用 LuCI 的 `po2lmo` 编译得到 `/usr/lib/lua/luci/i18n/consolelive.zh-cn.lmo`。工具只在构建和解包核验时使用。
- 副屏需要在配对前显示说明。`viewer_i18n.py` 在构建时从同一份语言文件提取 `screen.js` 使用的词条，写入安装树里的静态脚本。它只读取单数、无上下文、已经确认的译文。用单引号字面量标记副屏词条，避免动态查找。无需额外接口、外部翻译服务或 LuCI 管理会话。
- 只有内置演示消息携带 `sample` 编号。管理页、浏览器副屏和电视按编号显示本地示例，未知编号或旧消息继续使用原正文。真实消息不会当成翻译键。

## 导出到 LuCI

在本仓库根目录运行 `sh scripts/openwrt-sync.sh "$LUCI"`，其中 `LUCI` 指向已检出的 LuCI 源码目录。脚本替换该应用的 Makefile、构建辅助文件、网页和路由器文件，更新模板，保留目标目录已有的语言文件。使用单独的工作区，先检查有没有需要保留的本地修改。

首次导出只包含 `po/templates/consolelive.pot` 和一个没有译文的 `po/zh_Hans/consolelive.po`。本地译文目录、编译后的语言文件、移动端代码和构建产物不随投稿导出。按 [LuCI 的翻译说明](https://github.com/openwrt/luci/blob/master/CONTRIBUTING.md#translations)，上游译文由 Weblate 管理。没有可用译文时，上游版保持英文。

检查模板时，在 LuCI 源码根目录运行以下命令。请使用 LuCI 自带的扫描器，保留相对于该仓库的行号和路径。

```sh
app=applications/luci-app-consolelive
./build/i18n-scan.pl "$app" > "$app/po/templates/consolelive.pot"
```

更新包源码时，将新模板同步回本地仓库，保持本地初始语言文件与模板词条一致且未翻译。维护 `locales/zh_Hans/consolelive.po` 时只修改本地单包的译文。不要在上游工作区批量改写现有的 `.po` 文件。

## 回归检查

在本仓库运行 `python3 -B tests/i18n.py`、`node tests/luci.js`、`python3 -B tests/install.py` 和 `python3 -IB scripts/compliance.py`。用 `./build.sh` 打包后复查签名、解包内容与权限。检查中英文管理页各配对另一种语言的副屏，核对倒计时、授权、断开与清屏。电视和手机宿主的语言资源另见[配套服务说明](../companion/README.md)。
