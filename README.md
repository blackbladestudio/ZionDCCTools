# ZionDCCTools

BlackBlade Studio 内部 DCC 工具集（建议设为 **Private** 仓库，通过 **GitHub Releases + BlackBladeHub** 分发更新）。

## 四足迁移ADV

在 Maya 中打开 **ZionTools → 全部工具分类 → 动画 → 四足迁移ADV**。适用于与源动画骨架匹配的 ADV 马匹绑定，按 60 fps 烘焙前后腿、躯干、颈部和尾部的 FK 控制器。

1. **先保存场景**。转换会新建场景。加载默认姿势的马匹绑定（`.ma` 或 `.mb`），再选择源动画目录（`.fbx`、`.ma` 或 `.mb`）。
2. 用「单选预览」检查动作。默认 Keep 保持绑定根部，Copy 会传递源 root 运动。
3. 用「多选导出」处理选中项，或用「批量导出」处理目录内全部动画。选择单独的输出目录，导出 Maya ASCII 或 FBX。发现同名文件时会停止，避免覆盖。

## 角色布料导出

在 Maya 中打开 **ZionTools → 全部工具分类 → 绑定 → 角色分块布料USD导出工具**。查看 [美术速查卡](Maya/ZionTools/docs/ZionClothGuide.md)，也可在导出窗口内直接打开。速查卡随核心包分发。

- 默认保留独立 CA，按网格配对，USD 包含模拟与渲染几何、材质分区和可用的 UsdSkel 蒙皮。
- 1.4.0 支持仅模拟 CA + 完整 SKM。导出配套 USD 和 FBX，在包含 CL 20759 的工程中通过 SKM 的 Clothing 面板应用。可在同一材质 Section 内用多个 Maya 面集指定目标。

## 插片毛发工具 (HairCard)

在 Maya 中打开 **ZionTools → 全部工具分类 → 模型 → 插片毛发工具 (HairCard)**。查看 [插片毛发速查与测试指南](Maya/ZionTools/docs/ZionHairCardGuide.md) 和 [GS CurveTools、HairCardCreator 功能对照](Maya/ZionTools/docs/ZionHairCardComparison.md)。

- **内置建片与精修**。直接在头皮上绘制，或选择 Maya 曲线、发片网格按组建层。建片后可拖动引导线 CV、雕刻和调整单卡，无需安装 GS CurveTools 或 HairCardCreator。旧场景可在「建片」页展开「保真导入与旧场景交换」。
- **Alpha 自动 UV 识别与交互画布**：纯 NumPy 自动切分发片贴图 Alpha 发束槽位，支持缩放平移、RGB/Alpha 切换、单击赋选中发片、`Shift`/`Ctrl` 划线合并与拆分、保持分布随机化 UV。
- **多级主控和场景联动**。同层发片可与主控混选继续成束，支持逐级选择、恢复原形和保留变形解包。关闭面板后，所有可编辑层仍跟随引导线和主控更新。暂停状态和待处理的修改随场景保存。
- **批量更新和视口笔刷**。局部重算使用 NumPy 批处理、头皮空间索引和分帧提交。雕刻笔刷按屏幕范围筛选附近的引导线，支持 `B` 键调径、锁弧长、头皮避碰和拖动调整扭转与宽度。内置画片、插值补片和 VP2 曲线置顶。
- **UE5 MetaHuman 全链路交付**：支持 7 种截面（含 `Tube` / `Braid` / 自定义 2D 截面）、曲率防自交校正、按弧长动态分段、多点 Width/Twist Ramp、Maya `message` 防重命名绑定、可逆图层着色模式、LOD0/1/2 生成、7 项规范体检与双模式 UE5 FBX 导出（`*_Mesh.fbx` + `*_GroomCards.fbx`）。

## 目录结构

```text
ZionDCCTools/
├── .github/workflows/release.yml    # 离线测试、打包与正式发布
├── VERSION                          # 本地打包未指定 -Version 时的默认值
├── docs/
│   └── 框架来源说明.txt              # HH_TOOLS V1.61 原始署名与来源记录
├── Maya/
│   ├── InstallZionTools.bat         # 双击或 /nopause 静默注册 ZionTools.mod
│   ├── UninstallZionTools.bat       # 注销 ZionTools.mod（保留用户数据与 LegacyHH）
│   ├── Install_ZionTools.py         # 支持拖入 Windows Maya 2022+ (Py3) 视口安装
│   └── ZionTools/                   # Maya 工具主模块（纯源码/图标/预设/单测）
├── scripts/
│   ├── ci_maya.py                   # 从 Git 标签计算版本、校验包并生成发布说明
│   ├── requirements-ci.txt           # 离线测试依赖
│   └── package_maya_release.ps1     # 打包 Release ZIP + .sha256 + release.json
└── hub/
    └── install_zion_dcc_tools.ps1   # 供 BlackBladeHub 集成的私有 Release 安装模板
```

> 大体积第三方旧库 `LegacyHH`（约 824 MB，压缩后约 405 MB）及 `dist/` 打包产物均已加入 `.gitignore`，不提交到 Git 历史，仅通过 GitHub Release 附件分发。

## 自动发布

向 `main` 推送代码或合并 PR 后，[Maya CI and Release](https://github.com/blackbladestudio/ZionDCCTools/actions/workflows/release.yml) 在 Windows 上执行 Python 语法检查、离线测试和打包校验。其他分支的推送和指向 `main` 的 PR 只检查，不发布。

- 每次推送产生一个版本。按数值取最高的 `vX.Y.Z` 标签并递增 Patch，例如 `v1.4.9 → v1.4.10`。请让工作流创建正式标签，避免提前手动打标签。
- 要指定更高版本，在 Actions 中选择 **Maya CI and Release → Run workflow → main**，填写 `1.5.0` 这样的三段数字。留空仍自动递增。已发布的提交默认跳过，指定更高版本可以在同一提交上发布新版本。
- 正式版本以 [Releases](https://github.com/blackbladestudio/ZionDCCTools/releases/latest) 和标签为准。包内 `VERSION`、文件名和 `release.json` 使用同一版号。工作流不回写源码，不需要配置个人 Token。
- 主分支任务串行运行。旧提交重跑不会把 Latest 降级。失败时先查看 Actions 日志，代码修复后正常推送即可。遇到临时故障可选择 **Re-run all jobs**。如果附件上传中断，应先检查对应版本是否留下了未发布的草稿。
- 日常发布只包含核心包、配对的 SHA-256 校验文件及清单。首次安装需要旧工具库时，可从 [v1.3.0](https://github.com/blackbladestudio/ZionDCCTools/releases/tag/v1.3.0) 单独获取 LegacyHH 1.0.1。

离线测试覆盖相机、布料、病毒清理、工具箱以及 HairCard 核心算法。真实 Maya 场景、Groom、HairCard 界面与导出往返测试需在安装 Maya 的环境中另行运行。

## 本地打包

仅打包轻量的 Maya 核心包（日常更新推荐，约 1 MB 内）：

```powershell
pwsh -NoProfile -File .\scripts\package_maya_release.ps1 -Version 1.4.1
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

## BlackBladeHub 接入说明

- 复用 `hub/install_zion_dcc_tools.ps1` 合入 `blackbladestudio/blackblade_hub` 仓库。
- 由于本仓库为 **Private**，Hub 调用时需通过 `-Token` 或环境变量 `BLACKBLADE_GITHUB_TOKEN` 传入最小权限 Fine-grained PAT（仅 `Contents: Read-only`）。
- 用户个人数据（`database.db`、收藏、热键、`LegacyHH`）均存放在 `Documents\maya\ZionTools_UserData\`，后续升级覆盖安装目录 `%LOCALAPPDATA%\BlackBlade\ZionDCCTools\Maya` 时不会被清空。
- 日常更新仅拉取新的 `ZionDCCTools-Maya-<Version>-win64.zip`；若本机已存在 `LegacyHH`，脚本会自动跳过大包下载（需要刷新旧库时传 `-ForceLegacyHH`）。
