# Zion 发片工具功能对照与验收

对照日期为 2026-12-17。根据 [GS CurveTools v2 文档](https://gs-curvetools.readthedocs.io/en/latest/) 和 [Hexa Studio HairCardCreator 1.2.5 产品页及更新记录](https://hexastudio.art/market/haircardcreator/) 核对公开功能。对照以制作任务为单位，未对两款商业插件做安装实测、性能跑分或输出逐点比对。

## 制作任务对照

「可用」表示 Zion 有对应制作路径。「部分」表示有入口但适用范围或交互方式受限。「待补」表示当前没有对应流程。参考栏标注这次核对功能的来源，未标注的产品不代表不支持。

| 制作任务 | 参考 | Zion 状态与入口 |
| --- | --- | --- |
| 头皮直绘、已有曲线建片、发片网格反提取 | [GS 创建](https://gs-curvetools.readthedocs.io/en/latest/main-menu.html)、[HCC](https://hexastudio.art/market/haircardcreator/) | 可用。首页可按 Maya 组分别建层。网格转换是拟合，保真交付用兼容区。 |
| 复制、CV 数量重建、根梢反向、局部 CV 选择 | [GS 工具](https://gs-curvetools.readthedocs.io/en/latest/utility.html)、[HCC](https://hexastudio.art/market/haircardcreator/) | 可用。「精修 → 引导线与绑定」。复制继承宽度、扭转、槽位和随机索引，默认原位重叠，可指定 X 偏移。 |
| 随机变化与随机筛选 | [GS 工具](https://gs-curvetools.readthedocs.io/en/latest/utility.html) | 部分。种子控制 CV 抖动、宽度、扭转、长度、拱高、绕发根的 XYZ 旋转和选区比例，可固定发梢。尚未提供拖动预览。 |
| 曲线间补片、头皮避碰 | [GS](https://gs-curvetools.readthedocs.io/en/latest/main-menu.html)、[HCC](https://hexastudio.art/market/haircardcreator/) | 部分。支持链式和空间插值、交互计数与头皮避碰。多碰撞体和绑定组之间的补片仍有差异。 |
| 视口梳理、移动、平滑、刷选、缩放、伸缩、剪短、推拉 | [GS 笔刷](https://gs-curvetools.readthedocs.io/en/latest/controls.html) | 部分。在「精修 → 单卡与笔刷」选模式后启动雕刻。刷选用 Ctrl 减选，推拉沿相机射线。剪短按水平拖动量收梢，未做按落笔位置裁切。 |
| 视口旋转、宽度、对齐头皮法线 | [HCC](https://hexastudio.art/market/haircardcreator/)、[GS](https://gs-curvetools.readthedocs.io/en/latest/controls.html) | 可用。左右拖改扭转，Shift 调宽度，Ctrl 调梢部扭转。 |
| 根部锁定、冻结、镜像 | [HCC](https://hexastudio.art/market/haircardcreator/) | 部分。单卡锁根影响工具笔刷、根梢反转和新建主控绑定。冻结阻止工具内的常规形态编辑，仍可在 Maya 直接编辑 CV。镜像以世界 X=0 为基准。 |
| 主控曲线绑定、解绑、解包 | [GS 绑定](https://gs-curvetools.readthedocs.io/en/latest/bind-unbind.html) | 可用。同层主控、引导线与卡面可混选绑定，支持多级嵌套。沿切线传递弯曲，父级旋转和缩放传给子束。支持上级、顶层、下级和整束选择。逐级恢复或保留变形解包。未逐点复刻原插件的扭转算法。 |
| 普通网格沿曲线变形 | [GS 绑定](https://gs-curvetools.readthedocs.io/en/latest/bind-unbind.html) | 可用。选一个网格和一条曲线，在副本上使用 Maya 自带的 curveWarp，支持自动长轴、XYZ、反向和烘焙。烘焙结果是独立网格。 |
| 形态模板、按类别传递覆写 | [GS 属性](https://gs-curvetools.readthedocs.io/en/latest/attributes.html) | 部分。场景保存命名模板，载入不改目标层名、角色和深度。可只粘贴 UV、宽度与拱高、扭转与倾角。暂未做模板排序和缩略图库。 |
| 交叉片、管状、编发、多截面，按数或按距分段 | [HCC](https://hexastudio.art/market/haircardcreator/) | 可用。「精修」页可选截面、2–5 股编发、固定纵向段数或按弧长细分。固定段数为内部截面数加一，编发为保证交织有最低段数。 |
| 根部接触修正 | [HCC](https://hexastudio.art/market/haircardcreator/) | 部分。按头皮最近点和内嵌量对各截面顶点投射，沿发长衰减。没有专门的剪切和缩放限制器，细小截面应检查根部压扁。 |
| 厚度 | [GS 属性](https://gs-curvetools.readthedocs.io/en/latest/attributes.html) | 部分。非 Tube 向背面加厚并封边，支持局部刷新和 LOD。侧壁复用边缘 UV，尚无独立侧壁展开、厚度细分和硬边控制。 |
| Alpha 切槽、UV 槽位画框与修改 | [HCC](https://hexastudio.art/market/haircardcreator/)、[GS 文档](https://gs-curvetools.readthedocs.io/en/latest/) | 部分。画框、平移、最近角缩放，框编辑支持 40 步撤销和重做。表格可填 U/V、90° 倍数旋转和 UDIM。预览使用单张底图，暂不拼接多瓦片或任意角旋转。 |
| 纵向 UV 间距、独立分壳 UV | [HCC](https://hexastudio.art/market/haircardcreator/) | 可用。「精修 → 贴合与分壳」，覆盖 Cross、Braid 和 Custom 前 10 个元素。在图层基础 UV 上可按壳反向 U。 |
| 图层与集合 | [GS 图层](https://gs-curvetools.readthedocs.io/en/latest/layers.html)、[HCC](https://hexastudio.art/market/haircardcreator/) | 部分。可按组建层、复制完整程序层、显隐、冻结、图层着色、逐层独立引导线配色与还原。复制绑定层取当前形状。尚缺跨集合迁移和嵌套集合。 |
| 合并、引导线提取、修复 | [HCC](https://hexastudio.art/market/haircardcreator/)、[作者教程](https://www.youtube.com/watch?v=nHQk6swg1uU) | 部分。独立曲线提取、当前层或全层合并，检查面数、UV 和颜色。可从现存引导线与配置修复程序网格，无法从缺失的原始数据恢复。 |
| 快捷键、标记菜单 | [GS](https://gs-curvetools.readthedocs.io/en/latest/controls.html)、[HCC](https://hexastudio.art/market/haircardcreator/) | 部分。可以注册 10 个命令，按键由用户分配。未覆盖原插件的径向菜单和组合手势。 |
| 面板关闭时自动求值 | [GS 更新记录](https://gs-curvetools.readthedocs.io/en/latest/changelog.html)、[HCC](https://hexastudio.art/market/haircardcreator/) | 可用。ZionTools 启动时安装一次场景监听，跨层跟随 CV、主控和变换，支持暂停、撤销、重开和保存前完成待更新卡。保真层不重算。 |
| 密集发片交互 | Zion 内置实现 | 批量计算受影响的卡，动态分批写回，复用头皮及代理空间索引，笔刷按屏幕范围筛选引导线。新建及重建的层按 UUID 匹配卡号。 |
| 专有节点与旧场景 | [GS](https://gs-curvetools.readthedocs.io/en/latest/)、[HCC](https://hexastudio.art/market/haircardcreator/) | 部分。可接管已解析的曲线与网格。未实现第三方专有求值节点，也未验证缺少原插件时能否恢复其专有数据。 |

## Maya 2027 局部更新计时

同一台 Windows 工作站，Maya 2027 mayapy 独立进程，1,200 张 V-Arc 发片，纵向 8 段，每条引导线 6 个 CV。对均匀分散的卡移动第 3 个 CV，每档预热一次后取 7 次中位数。对照为本次优化前保存的 Zion 脚本。带头皮场景使用 32 × 24 球体，代理法线按头皮包围盒计算，混合权重 0.85。

| 场景 | 更新 1 张 | 更新 16 张 | 更新 64 张 | 更新 256 张 | 从面反查单卡 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 无头皮，优化前 | 40.4 ms | 62.2 ms | 121.7 ms | 336.5 ms | 16.3 ms |
| 无头皮，优化后 | 9.3 ms | 10.9 ms | 14.3 ms | 30.2 ms | 7.5 ms |
| 带头皮，优化前 | 45.1 ms | 81.2 ms | 223.9 ms | 675.0 ms | 16.4 ms |
| 带头皮，优化后 | 12.9 ms | 13.8 ms | 23.2 ms | 64.3 ms | 5.4 ms |

- 表中计时包含引导线采样、几何与法线计算、Maya 网格写回。移动命令、Qt 排队和视口重绘未计入。Maya 的合并网格仍需整体提交点数组，耗时会随总顶点数增长。
- 将 1,200 根引导线同时平移，连续调用场景服务的分批处理。无头皮用 12 批，单批中位数 20.9 ms，累计约 245 ms。带头皮用 29 批，单批中位数 22.8 ms，累计约 657 ms。此项为一次整层操作的 CPU 计时。实际等待还受曲线层级、细分、视口刷新及其他工具影响。
- 在同一层放置 4,000 张带头皮发片，单卡更新中位数约 31 ms，64 张约 51 ms，均预热后测 5 次。整层同时移动时，只按单批耗时缩小批次会反复提交整层数组，曾耗时 23.7 秒。计入固定提交成本后为 36 批，单批中位数 66.8 ms，累计约 2.4 秒。需要精细拖动时按发区分层，减少单个合并网格的顶点数。
- 复测时从 `Maya/ZionTools` 运行 `mayapy tests/ZionHairCardBenchmark.py --live`，再加 `--scalp` 测头皮。大场景加 `--scalp --cards 4000 --repeat 5`。可用 `--dense-scalp --cards 16` 单独检查高密头皮缓存。文件路径校验会拦截意外导入其他安装目录的情况。
- 额外回归脚本为 `tests/ZionHairCardBundleTests.py`、`tests/ZionHairCardSyncTests.py`、`tests/ZionHairCardBrushTests.py`、`tests/ZionHairCardPerfCoreTests.py` 和 `tests/ZionHairCardRuntimeTests.py`。界面和工作流由 `tests/ZionHairCardLayoutTests.py`、`tests/ZionHairCardFlowTests.py` 和 `tests/ZionHairCardFillFlowTests.py` 覆盖。分别用 mayapy 在独立进程运行，避免前一组测试的 Maya 回调或场景状态干扰下一组。

## 实机复核建议

1. 新建场景，拾取头皮，直绘三张卡。切到另一空层再画一笔，检查两层数量分别为 3 和 1。切回原层，试用八种雕刻模式和 B 键调径。
2. 选择同层两张卡，绑定主控曲线。先移动黄色曲线 CV 并解绑，再绑定一次、调整后解包。前者应恢复原形，后者保留变形。再与同层其他主控嵌套绑定。关闭面板、保存并重开场景，直接拖动顶层主控，检查其余卡保持原位。
3. 选 Cross，给两壳不同槽位和 U 方向，拖动 UV 间距曲线中点。重建后移动 CV，再生成 LOD，检查受影响的卡。MetaHuman 交付优先保持 1001 瓦片和 0°。
4. 拾取头皮，把根部贴合从 0 缓慢调高。先用很小的厚度，检查根部折叠、遮罩边缘及面数增长。尝试复制图层和合并副本，确认源层仍可编辑。
5. 选择一条普通曲线和一个沿长轴有足够分段的网格，绑定副本再烘焙。移动源曲线时只有变形副本应跟随，烘焙副本和原模应保持原样。
