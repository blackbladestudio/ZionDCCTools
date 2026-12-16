# ZionDCCTools

BlackBlade Studio 内部 DCC 工具集（建议设为 **Private** 仓库，通过 **GitHub Releases + BlackBladeHub** 分发更新）。

## 角色布料导出

在 Maya 中打开 **ZionTools → 全部工具分类 → 绑定 → 角色分块布料USD导出工具**。查看 [美术速查卡](Maya/ZionTools/docs/ZionClothGuide.md)，也可在导出窗口内直接打开。速查卡随核心包分发。

- 默认保留独立 CA，按网格配对，USD 包含模拟与渲染几何、材质分区和可用的 UsdSkel 蒙皮。
- 1.4.0 支持仅模拟 CA + 完整 SKM。导出配套 USD 和 FBX，在包含 CL 20759 的工程中通过 SKM 的 Clothing 面板应用。可在同一材质 Section 内用多个 Maya 面集指定目标。

## 目录结构

```text
ZionDCCTools/
├── VERSION                          # Maya 核心包 SemVer 版本号
├── docs/
│   └── 框架来源说明.txt              # HH_TOOLS V1.61 原始署名与来源记录
├── Maya/
│   ├── InstallZionTools.bat         # 双击或 /nopause 静默注册 ZionTools.mod
│   ├── UninstallZionTools.bat       # 注销 ZionTools.mod（保留用户数据与 LegacyHH）
│   ├── Install_ZionTools.py         # 支持拖入 Windows Maya 2022+ (Py3) 视口安装
│   └── ZionTools/                   # Maya 工具主模块（纯源码/图标/预设/单测）
├── scripts/
│   └── package_maya_release.ps1     # 打包 Release ZIP + .sha256 + release.json
└── hub/
    └── install_zion_dcc_tools.ps1   # 供 BlackBladeHub 集成的私有 Release 安装模板
```

> 大体积第三方旧库 `LegacyHH`（约 824 MB，压缩后约 405 MB）及 `dist/` 打包产物均已加入 `.gitignore`，不提交到 Git 历史，仅通过 GitHub Release 附件分发。

## 打包 Release

仅打包轻量的 Maya 核心包（日常更新推荐，约 1 MB 内）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\package_maya_release.ps1
```

同时重打包并清理本机 MGTools 授权文件（`.mgreg` / `MG_LicenceConnector.txt`）的 `LegacyHH` 离线包：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\package_maya_release.ps1 `
  -LegacySource "C:\Users\zhouyao.yao\Downloads\ZionTools_OneClick_Py3_With_Legacy(1).zip" `
  -LegacyVersion "1.0.0"
```

输出位于 `dist/`：
- `ZionDCCTools-Maya-<Version>-win64.zip` + `.sha256`
- `ZionDCCTools-Maya-LegacyHH-<LegacyVersion>-win64.zip` + `.sha256`（传入 `-LegacySource` 时生成）
- `release.json`

## 首次推送到 GitHub（Private）

1. 在 https://github.com/blackbladestudio/ 新建 **Private** 空仓库 `ZionDCCTools`（不要勾选初始化 README / .gitignore）。
2. 在本仓库根目录推送 `main` 与首个 tag：

```powershell
git push -u origin main
git push origin v1.3.0
```

3. 在 GitHub 仓库的 **Releases → Draft a new release** 中选择 tag `v1.3.0`，上传 `dist/` 下的 `.zip`、`.sha256` 与 `release.json` 并发布为正式版（非 draft / prerelease）。

## BlackBladeHub 接入说明

- 复用 `hub/install_zion_dcc_tools.ps1` 合入 `blackbladestudio/blackblade_hub` 仓库。
- 由于本仓库为 **Private**，Hub 调用时需通过 `-Token` 或环境变量 `BLACKBLADE_GITHUB_TOKEN` 传入最小权限 Fine-grained PAT（仅 `Contents: Read-only`）。
- 用户个人数据（`database.db`、收藏、热键、`LegacyHH`）均存放在 `Documents\maya\ZionTools_UserData\`，后续升级覆盖安装目录 `%LOCALAPPDATA%\BlackBlade\ZionDCCTools\Maya` 时不会被清空。
- 日常更新仅拉取新的 `ZionDCCTools-Maya-<Version>-win64.zip`；若本机已存在 `LegacyHH`，脚本会自动跳过大包下载（需要刷新旧库时传 `-ForceLegacyHH`）。
