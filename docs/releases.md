# 发布 OpenWrt 安装包

首个稳定版使用 `1.0.0-r1`。每次发布前按[源码构建说明](../README.md#开发者与源码构建)生成本地测试包。发布附件包括独立 APK、签名公钥、完整安装包和两份 SHA-256 校验文件。首次安装按[安装说明](../README.md#2-安装软件包)操作。

完整安装包内使用 `ucode ./install.uc`。验证包内公钥来源后再安装。离线且依赖已齐全时使用 `ucode ./install.uc --offline`，公钥仅用于这次安装。构建检查对照 Makefile、软件包元数据和实际安装树，参见 [ucode 安装与回归验证](ucode.md)。

### 修复已安装的版本

直接从 APK 文件安装后，按名称运行 `apk fix` 可能提示 `APK unavailable, skipped` 并返回成功。请检查所需的文件是否真的恢复。重装前用 `apk add --help` 确认支持 `--force-reinstall`，结束直播，再在同版本的完整安装包目录执行 `ucode ./install.uc --reinstall`。安装器先校验文件和签名，确认本机安装的版本一致，再离线重装指定的 APK。此操作不向系统写入公钥。测试环境和结果见[首版分发验证](ucode.md#首版分发验证)。

## 只验证构建

在 GitHub Actions 选择 **OpenWrt release → Run workflow → main**。也可以运行 `gh workflow run release.yml --ref main`。手动运行使用临时密钥，验证发布文件并预览说明，不访问正式密钥或写入 Release。

## 发布新版本

在 Makefile 更新 `PKG_VERSION` 和 `PKG_RELEASE`，首版 `1.0.0` 和 `1` 对应 `v1.0.0-r1`。仅重打同一版时增加 `PKG_RELEASE`。完成[推送前自查](compliance.md#推送前自查)，确认已获发布授权，先推送并核对 main 的目标提交。然后只需推送一个新的轻量标签。

```sh
tag=$(sh scripts/release.sh tag) &&
sh scripts/release.sh check "$tag" &&
git tag "$tag" HEAD &&
git push origin "refs/tags/$tag"
```

流水线要求标签与 Makefile 一致，提交已经进入 main。它先检查完整历史、运行离线测试并试打包，再在独立的受限环境签名、核对附件、创建 Release 并回下载比对。已有标签或已发布的同名文件不会被覆盖。若已有 Release 而回下载失败，先核对现有附件。修复已发布的软件包时增加版本，保留旧版本供回滚。

## 签名维护

- 在 GitHub 环境 `openwrt-release` 设置仅允许标签 `v*.*.*-r*` 部署。严格控制有权创建发布标签的账户。保持环境限制独立于仓库内的脚本。
- 环境密钥 `APK_SIGN_KEY_B64` 存放 OpenSSL RSA 私钥 PEM 的单行 Base64，由受限签名步骤读取。工作流会核对导出的公钥文件 SHA-256。备份应加密并将恢复口令分开保管。禁止把私钥、口令、调试日志或本地配置放进代码或附件。
- 轮换时同步更新工作流和两份 README 中的公钥摘要，并在发布说明提醒现有用户核验新公钥。独立测试构建使用临时密钥，不能交给用户作为正式包。
- 构建使用固定版本的 Alpine x86_64 工具和 LuCI 源码中的 po2lmo，下载后先校验摘要。更新时同时核对来源和摘要，重跑手动验证。路由器端仍使用 OpenWrt 软件源提供的依赖。
