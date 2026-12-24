# ZionDCCTools

BlackBlade Studio 的 DCC 工具集。GitHub Releases 仅分发 Maya 核心包，工作室成员可在 BlackBlade Hub 中安装和更新。

## Kawaii 动态骨骼工具

在 Maya 中打开 **ZionTools → 全部工具分类 → 绑定 → Kawaii 动态骨骼工具**。支持 Maya 2022 / 2024（Python 3），配套 UE 5.8、Kawaii Physics 1.21.0。需在 UE 工程中启用 Kawaii Physics、Python Editor Script Plugin、Editor Scripting Utilities 和 Geometry Script。本工具不包含这些插件。

1. 在面板点「打开 UE 脚本目录」，在 UE「工具 → 执行 Python 脚本」运行其中的 `Start_KawaiiBones.py`。三个脚本请保留在同一目录。每次启动 UE 后需手动运行一次；启动时会检查最新一份配置。运行 `Stop_KawaiiBones.py` 可停止接收。
2. 点「选择 UE 工程」指定本机 `.uproject`，粘贴 UE 中目标骨骼网格的复制引用。勾选骨链的固定根并调参，子孙关节随链导出。七节示意链仅供对比，不代表 UE 模拟结果。
3. 点「导出 Kawaii 配置 JSON」，保存到工程的 `Saved/KawaiiBones/`。另存至其他目录仅作备份。工具不导入网格或修改蒙皮，目标网格必须已有对应骨链。
4. 在 UE 核对目标网格、碰撞和蓝图路径，确认后才会创建并保存新蓝图。结果位于 `/Game/Developers/<用户名>/KawaiiBones/`，不会自动绑定到网格。回执显示在 Maya 面板；未收到回执时请检查 UE 输出日志和工程路径。在测试网格副本上指定 Post Process Anim Blueprint 后再验证动画与碰撞。

## 四足迁移ADV

在 Maya 中打开 **ZionTools → 全部工具分类 → 动画 → 四足迁移ADV**。窗口左上角可切换「FBX 路径」和「MA 动画」。两种模式分别记住目录和选择。

### MA 动画

1. 选择「MA 动画」，打开动画目录并单选一个 `.ma` 文件。已有目标绑定时可直接使用，否则点「加载」在 Reference Editor 中添加引用。
2. 点 **Refresh**，选择目标命名空间，再点 **Import**。导入按源帧号写入曲线，应用文件中明确记录的 IK/FK 开关。已有动画、锁定、驱动或无法唯一匹配的通道会阻止导入。
3. **导入会改变整个场景的帧率和播放范围**。其他动画按秒保留时间位置，显示帧号可能变化。需要保留旧动画时请先另存场景。
4. **DeleteKey** 经确认会删除所选目标的全部直接时间曲线，包含手动关键帧。工具会恢复导入前的通道值及未另行改动的 IK/FK 开关，保留当前帧率。导入或删除均可用一次 Ctrl+Z 撤销。

适用于单角色、同名控制器和直接时间曲线。支持引用占位连接。混合多角色、动画层或依赖约束求值的动画请先按角色烘焙。

### FBX 路径

工具会根据绑定控制器自动识别马匹，以 60 fps 烘焙前后腿、躯干、颈部和尾部的 FK 控制器。马匹转换会跳过人形 IK、防滑和鞋底修正。

1. **先保存场景**。转换会新建场景。在「FBX 路径」选择动画目录（支持 `.fbx`、`.ma`、`.mb`），再在「绑定文件」加载与源骨架匹配的默认姿势 ADV 马匹绑定（`.ma` 或 `.mb`）。无需选择马匹预设。
2. 选择「单选」预览一段动画。Keep 保持绑定根部，Copy 传递源 root 运动。
3. 选择「多选」或「批量」，另选导出目录并指定 MAYA 或 FBX。马匹不支持 Max 输出。若存在同名输出，工具会在转换前停止。

## 角色布料代理与导出

在 Maya 中打开 **ZionTools → 全部工具分类 → 绑定 → 角色分块布料USD导出工具**。用右上角「速查卡」查看随核心包分发的[美术操作指南](Maya/ZionTools/docs/ZionClothGuide.md)。

- **代理制作**。从高模选面创建并绑定，或接入手工代理。可预览蒙皮传递、减面、重拓扑、贴合、法线偏移、距离和 UV，支持初始备份恢复。
- **分区绑定**。模式 A 使用带渲染网格和模拟代理的独立 CA。模式 B 交付纯模拟 CA 和完整 SKM。每个面集选择一个代理或纯蒙皮。配套 FBX 的 `zionClothPointsV1` 经原生源点映射支持单 Section。跨目标合点会阻止绑定。SKM 编辑器可为手工 LOD1 继承和修正分区。
- **物理材质**。从 Cloth Atlas 的 8 类 90 种预设中为整片代理选材，支持美术微调和高级精确值。项目插件将 USD 数据接入原生 Fabric 与权重图。
- **权重绘制**。固定边与拓扑渐变、外层遮挡自动固定与平滑渐变、局部编辑、镜像、跨代理插值、锁定、单/全部代理热力图和图层备份。旧版 SimMask 按代理继承。导出器为每个模拟版片写入 `zion:proxyId`，模拟权重直接在代理上制作。项目 WeightMap 节点及笔刷支持遮罩、隔离、恢复跟随 Maya 和复制 USD 值为本地覆盖。
- **体检导出**。USD 与配套 SKM FBX 共用体检逻辑，按角色和交付文件比对返修范围。导出后保存 Maya 文件，可保留本次记录。

在仓库根目录用下列命令运行真实 Maya 2027 的临时场景回归。每个用例集使用独立进程，不连接当前交互场景。需要 MayaUSD 和 FBX 插件。

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
Get-ChildItem Maya/ZionTools/tests/Zion*Cloth*Tests.py | ForEach-Object {
    & 'C:\Program Files\Autodesk\Maya2027\bin\mayapy.exe' -B $_.FullName --maya-smoke
    if ($LASTEXITCODE) { throw $_.Name }
}
```

为导出测试附加 `--samples-dir <新目录>` 可在回读通过后保留独立 CA、纯模拟 CA、重合布片和多网格的配套 FBX，供 UE 自动化的 `-ZionClothSamples` 使用。只在 `ZionChaosClothUsdExporterTests.py --maya-smoke` 上使用这个参数。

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
│   ├── UninstallZionTools.bat       # 注销 ZionTools.mod，保留用户数据
│   ├── Install_ZionTools.py         # 支持拖入 Windows Maya 2022+ (Py3) 视口安装
│   └── ZionTools/                   # Maya 工具主模块（纯源码/图标/预设/单测）
├── scripts/
│   ├── ci_maya.py                   # 从 Git 标签计算版本、校验包并生成发布说明
│   ├── requirements-ci.txt           # 离线测试依赖
│   └── package_maya_release.ps1     # 打包 Release ZIP + .sha256 + release.json
└── hub/
    └── install_zion_dcc_tools.ps1   # 供 Hub 集成的离线安装脚本
```

> 请勿提交第三方工具库、授权文件或打包产物。推送前可运行 `python scripts/ci_maya.py --check-only` 检查已跟踪的文件。CI 会再次检查仓库和安装包，阻止不合规的自动发布。

## 自动发布

向 `main` 推送代码或合并 PR 后，[Maya CI and Release](https://github.com/blackbladestudio/ZionDCCTools/actions/workflows/release.yml) 在 Windows 上执行 Python 语法检查、离线测试和打包校验。其他分支的推送和指向 `main` 的 PR 只检查，不发布。

- 每次推送产生一个版本。按数值取最高的 `vX.Y.Z` 标签并递增 Patch，例如 `v1.4.9 → v1.4.10`。请让工作流创建正式标签，避免提前手动打标签。
- 要指定更高版本，在 Actions 中选择 **Maya CI and Release → Run workflow → main**，填写 `1.5.0` 这样的三段数字。留空仍自动递增。已发布的提交默认跳过，指定更高版本可以在同一提交上发布新版本。
- 正式版本以 [Releases](https://github.com/blackbladestudio/ZionDCCTools/releases/latest) 和标签为准。包内 `VERSION`、文件名和 `release.json` 使用同一版号。工作流不回写源码，不需要配置个人 Token。
- 主分支任务串行运行。旧提交重跑不会把 Latest 降级。失败时先查看 Actions 日志，代码修复后正常推送即可。遇到临时故障可选择 **Re-run all jobs**。如果附件上传中断，应先检查对应版本是否留下了未发布的草稿。
- 每个版本仅上传核心包、SHA-256 校验文件和发布清单。配套资源由工作室内网提供。

离线测试覆盖相机、布料、病毒清理、工具箱以及 HairCard 核心算法。真实 Maya 场景、Groom、HairCard 界面与导出往返测试需在安装 Maya 的环境中另行运行。

## 本地打包

运行以下命令可在 `dist/` 中生成 Maya 核心包、校验文件和清单。

```powershell
pwsh -NoProfile -File .\scripts\package_maya_release.ps1 -Version 1.4.1
```

## BlackBlade Hub 安装与更新

连接工作室内网或 VPN，在 **Toolbox → DCC Tool** 中打开 ZionDCCTools，点击「刷新版本」。关闭 Maya 后确认安装或更新，完成后重启 Maya。Hub 无需 GitHub 令牌。

Hub 从 GitHub 最新正式版获取核心包并校验大小和 SHA-256。安装脚本和首次安装所需的资源由工作室内网提供。已有资源不会重复下载，收藏和热键等用户数据保留在 `Documents\maya\ZionTools_UserData`。
