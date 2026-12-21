# 发布 OpenWrt 安装包

[最新版本](https://github.com/arjenzhou/luci-app-consolelive/releases/latest)提供独立 APK、签名公钥、完整安装包和两份 SHA-256 校验文件。首次安装请按 [安装说明](../README.md#2-安装软件包)操作。首发版 0.3.8-r2 使用单独的公钥。

## 只验证构建

在 GitHub Actions 选择 **OpenWrt release → Run workflow → main**。也可以运行 `gh workflow run release.yml --ref main`。手动运行使用临时密钥，验证发布文件并预览说明，不访问正式密钥或写入 Release。

## 发布新版本

在 Makefile 更新 `PKG_VERSION` 和 `PKG_RELEASE`，例如 `0.3.9` 和 `1` 对应 `v0.3.9-r1`。仅重打同一版时增加 `PKG_RELEASE`。完成[推送前自查](compliance.md#推送前自查)，确认已获发布授权，先推送并核对 main 的目标提交。然后只需推送一个新的轻量标签。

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
- 轮换时同步更新工作流内的公钥摘要，并在发布说明提醒现有用户重新安装完整包以信任新公钥。
- 构建使用固定版本的 Alpine x86_64 工具和 LuCI 源码中的 po2lmo，下载后先校验摘要。更新时同时核对来源和摘要，重跑手动验证。路由器端仍使用 OpenWrt 软件源提供的依赖。
