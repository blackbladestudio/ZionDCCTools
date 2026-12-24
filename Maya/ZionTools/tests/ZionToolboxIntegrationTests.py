# -*- coding: utf-8 -*-
"""ZionTools P4 只读集成离线验证（使用真实 PySide2/PySide6 与内存 Maya API 替身）。"""
import os
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

_TESTS_DIR = Path(__file__).resolve().parent
_SCRIPTS_DIR = _TESTS_DIR.parent / "scripts"


def _make_fake_maya(user_app_dir):
	menus = set()
	menu_items = []
	controls = {"statusFieldButton": "StatusLineLayout"}
	warnings = []

	try:
		import PySide6  # noqa: F401
		_qt_ver_str, _maya_ver_str = "6.8.3", "2027"
	except ImportError:
		_qt_ver_str, _maya_ver_str = "5.15.2", "2024"

	cmds = types.ModuleType("maya.cmds")
	cmds.about = lambda **k: _qt_ver_str if k.get("qtVersion") else (_maya_ver_str if k.get("version") else False)
	cmds.internalVar = lambda **k: str(user_app_dir) + os.sep
	cmds.warning = lambda msg: warnings.append(str(msg))
	cmds.inViewMessage = lambda **k: None
	cmds.window = lambda name, **k: name == "MayaWindow"

	def menu(*args, **k):
		name = args[0] if args else "menu"
		if k.get("exists"):
			return name in menus
		menus.add(name)
		return name

	def menuItem(*args, **k):
		name = args[0] if args else k.get("label", "divider")
		if k.get("exists"):
			return False
		menu_items.append({"name": name, "label": k.get("label"), "parent": k.get("parent"), "command": k.get("command")})
		return name

	def iconTextButton(*args, **k):
		name = args[0] if args else "btn"
		if k.get("exists"):
			return name in controls
		if k.get("query") and k.get("parent"):
			return controls[name]
		controls[name] = k.get("parent", "")
		return name

	def control(name, **k):
		return name in controls if k.get("exists") else name

	def deleteUI(name, **k):
		menus.discard(name)
		controls.pop(name, None)

	cmds.menu = menu
	cmds.menuItem = menuItem
	cmds.iconTextButton = iconTextButton
	cmds.control = control
	cmds.deleteUI = deleteUI
	cmds.setParent = lambda *a, **k: None
	cmds.file = lambda **k: ""
	cmds.ls = lambda *a, **k: []
	jobs = {}
	cmds.scriptJob = lambda **k: (
		list(jobs.values()) if k.get("listJobs")
		else (k["exists"] in jobs if "exists" in k
			else (jobs.pop(k["kill"], None) if "kill" in k
				else jobs.setdefault(len(jobs) + 1, str(k.get("event")))))
	)
	cmds.playbackOptions = lambda **k: 0.0
	cmds.upAxis = lambda **k: "y"

	mel = types.ModuleType("maya.mel")
	mel.eval = lambda expr: "MayaWindow" if "gMainWindow" in expr else None

	omui = types.ModuleType("maya.OpenMayaUI")
	omui.MQtUtil = types.SimpleNamespace(mainWindow=lambda: 0, findControl=lambda name: 0)

	maya = types.ModuleType("maya")
	maya.cmds = cmds
	maya.mel = mel
	maya.OpenMayaUI = omui

	class _FakeMTime(object):
		kSeconds = 1

		def __init__(self, v, u):
			pass

		@staticmethod
		def uiUnit():
			return 1

		def asUnits(self, u):
			return 30.0

	maya_api = types.ModuleType("maya.api")
	maya_api.OpenMaya = types.SimpleNamespace(MTime=_FakeMTime)
	maya_api.OpenMayaAnim = types.ModuleType("maya.api.OpenMayaAnim")
	return {
		"maya": maya,
		"maya.cmds": cmds,
		"maya.mel": mel,
		"maya.OpenMayaUI": omui,
		"maya.api": maya_api,
		"maya.api.OpenMaya": maya_api.OpenMaya,
		"maya.api.OpenMayaAnim": maya_api.OpenMayaAnim,
	}, menus, menu_items, controls, warnings


class ZionToolboxIntegrationTests(unittest.TestCase):
	def test_horse_adv_batch_and_bake_guards(self):
		with tempfile.TemporaryDirectory() as tmp:
			base = Path(tmp)
			mods, *_ = _make_fake_maya(base)
			with patch.dict(sys.modules, mods), patch.object(sys, "path", [str(_SCRIPTS_DIR)] + sys.path):
				from Animation import ZionHorseADV as horse
				rig, clip, other = base / "horse.ma", base / "walk.fbx", base / "walk.ma"
				for path in (rig, clip, other):
					path.touch()
				out = base / "out"
				out.mkdir()
				self.assertEqual(horse._plan(rig, [clip], out, ".ma"), [(clip, out / "walk.ma")])
				with self.assertRaises(ValueError):
					horse._plan(rig, [clip, other], out, ".ma")
				with self.assertRaises(ValueError):
					horse._plan(rig, [clip], base, ".fbx")
				ctrl = horse._horse_controls()
				self.assertEqual(ctrl["tail_06"], "FKTail5_M")
				self.assertEqual(ctrl["toe_l"], "FKToes3_L")
				horse.cmds.keyframe = lambda *a, **k: [0, 1, 2]
				horse._check_horse_bake(["ctrl.rx"], (0, 2))
				with self.assertRaises(ValueError):
					horse._check_horse_bake(["ctrl.rx"], (0, 3))

	def test_horse_adv_launcher_and_output_preflight(self):
		with tempfile.TemporaryDirectory() as tmp:
			base = Path(tmp)
			mods, _, _, _, warnings = _make_fake_maya(base)
			with patch.dict(sys.modules, mods), patch.object(sys, "path", [str(_SCRIPTS_DIR)] + sys.path):
				from Animation import ZionHorseADV as horse
				self.assertIn("FemaleBase", horse.getData()["rigFile_path"])
				cmds = horse.cmds
				cmds.pluginInfo = lambda *a, **k: False
				events = []
				cmds.loadPlugin = lambda name, **k: events.append(name)
				with patch.object(horse, "_win", side_effect=lambda: events.append("window")):
					horse.main()
				self.assertEqual(events, ["fbxmaya", "window"])

				out = base / "out"
				out.mkdir()
				rig, clip = base / "horse.ma", base / "walk.v2.FbX"
				rig.touch()
				clip.touch()
				(out / "walk.v2.ma").touch()
				fields = {"fbxPath_tfb": base, "rigFile_path_tfb": rig, "animExport_tfb": out}
				cmds.textFieldButtonGrp = lambda key, **k: str(fields[key])
				cmds.radioCollection = lambda key, **k: "batch_rb" if key == "proceModule_rc" else "mayaFile_rb"
				cmds.optionMenu = lambda *a, **k: "Keep"
				cmds.textScrollList = lambda *a, **k: [clip.name]
				self.assertEqual(horse.exportFileName(clip.name), "walk.v2.ma")
				with patch.object(cmds, "file", create=True) as scene:
					horse.TransferAnim({}, [], [], [], {}, retarget_options={})
					scene.assert_not_called()
				self.assertIn("避免覆盖", warnings[-1])

	def test_horse_ma_clip_and_mode(self):
		with tempfile.TemporaryDirectory() as tmp:
			base = Path(tmp)
			mods, _, _, _, warnings = _make_fake_maya(base)
			with patch.dict(sys.modules, mods), patch.object(sys, "path", [str(_SCRIPTS_DIR)] + sys.path):
				from Animation import ZionHorseADV as horse
				clip_path = base / "walk.MA"
				source = (
					'currentUnit -l m -a deg -t ntscf;\n'
					'createNode transform -n "source:Foot";\n'
					'setAttr ".FKIKBlend" 0;\n'
					'createNode animCurveTL -n "walk_tx";\n'
					'setAttr -s 2 ".ktv[0:1]" 0 1 20 3;\n'
					'connectAttr "walk_tx.o" "source:Foot.tx";\n'
				)
				clip_path.write_text(source, encoding="utf-8")
				clip = horse._ma.read_clip(clip_path)
				self.assertEqual(clip.unit, "ntscf")
				self.assertEqual(clip.switches, {"Foot.FKIKBlend": 0.0})
				self.assertEqual(clip.curves["Foot.tx"].times, [0, 20])
				self.assertEqual(clip.curves["Foot.tx"].values, [100, 300])
				clip_path.write_text(source.replace("20 3", "0 3"), encoding="utf-8")
				with self.assertRaisesRegex(ValueError, "时间重复"):
					horse._ma.read_clip(clip_path)

				(base / "idle.fbx").touch()
				(base / "rig.mb").touch()
				(base / "skip.txt").touch()
				horse.cmds.optionMenu = lambda *a, **kw: True if kw.get("exists") else 2
				with patch.object(horse.cmds, "textScrollList", create=True) as files:
					horse._ma.populate(tmp)
					self.assertEqual(files.call_args.kwargs["append"], ["walk.MA"])
					horse.cmds.optionMenu = lambda *a, **kw: 1
					horse._ma.populate(tmp)
					self.assertEqual(files.call_args.kwargs["append"], ["idle.fbx", "rig.mb", "walk.MA"])
				horse.cmds.optionMenu = lambda *a, **kw: True if kw.get("exists") else 2
				with patch.object(horse, "TransferAnim") as convert:
					horse.transferFrame()
					convert.assert_not_called()
				self.assertIn("Import", warnings[-1])

	def test_bootstrap_catalog_panel_and_menu(self):
		try:
			from PySide2 import QtWidgets
		except ImportError:
			from PySide6 import QtWidgets

		app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
		with tempfile.TemporaryDirectory() as tmp:
			user_app = Path(tmp) / "maya"
			user_app.mkdir()
			fake_mods, menus, menu_items, controls, warnings = _make_fake_maya(user_app)
			fake_mods["numpy"] = types.ModuleType("numpy")

			saved_path = list(sys.path)
			sys.path.insert(0, str(_SCRIPTS_DIR))
			try:
				with patch.dict(sys.modules, fake_mods):
					import Zion_ToolsMenu
					import ZionInitMenu
					from Other import ZionAssetHive
					from Modeling import ZionGroomExporter

					# 1. 运行数据与 AssetHive 配置必须落入用户可写目录，而非 P4 源码树
					fw_root = Zion_ToolsMenu.find_hh()
					# Windows 临时路径可能使用短文件名或不同大小写。
					user_data = (user_app / "ZionTools_UserData").resolve()
					self.assertIn(user_data, fw_root.resolve().parents)
					self.assertIn(user_data, Path(ZionAssetHive._config_path()).resolve().parents)
					self.assertTrue(Path(ZionGroomExporter.SPEC_PATH).is_file())
					self.assertIsInstance(ZionGroomExporter.load_spec(), dict)

					# 2. 全部工具均以 Zion 前缀命名并展开在主分类目录下
					count = Zion_ToolsMenu.sync_hh(fw_root)
					self.assertEqual(count, 30)
					for key in Zion_ToolsMenu.LABELS:
						self.assertTrue(key.startswith("Zion") and "_" not in key, key)
					group_map = {folder: dict(tools) for folder, _, tools in Zion_ToolsMenu.GROUPS}
					self.assertIn("ZionGroomExporter", group_map["Model"])
					self.assertIn("ZionHairCardTool", group_map["Model"])
					self.assertIn("ZionCameraExportTool", group_map["Animation"])
					self.assertEqual(group_map["Animation"]["ZionHorseADV"], "四足迁移ADV")
					self.assertIn("ZionChaosClothUsdExporter", group_map["Rigging"])
					self.assertEqual(group_map["Rigging"]["ZionKawaiiBones"], "Kawaii 动态骨骼工具")
					bones = Zion_ToolsMenu.load_tool("ZionKawaiiBones")
					self.assertEqual(bones.__name__, "Rigging.ZionKawaiiBones")
					self.assertTrue(callable(bones.main))
					for script in ("Start_KawaiiBones.py", "Stop_KawaiiBones.py", "maya_kawaii_bones.py"):
						self.assertTrue((Path(bones.receiver_dir()) / script).is_file(), script)
					with patch.object(bones.cmds, "optionVar", return_value=False, create=True):
						self.assertEqual(bones.project_path(), "")
						with self.assertRaisesRegex(ValueError, "选择 UE 工程"):
							bones.inbox_path()
					self.assertEqual(bones.mesh_package("SkeletalMesh'/Game/Test/SK_A.SK_A'"), "/Game/Test/SK_A")
					for key, expected_mod in (
						("ZionHorseADV", "Animation.ZionHorseADV"),
						("ZionRenameTool", "Modeling.ZionRenameTool"),
						("ZionTransformMaterials", "Render.ZionTransformMaterials"),
						("ZionDuplicateSectionMaterials", "Render.ZionDuplicateSectionMaterials"),
						("ZionClearUnknown", "Other.ZionClearUnknown"),
						("ZionOptimizeScene", "Other.ZionOptimizeScene"),
						("ZionScenePreview", "Other.ZionScenePreview"),
						("ZionBatchExportFbx", "Rigging.ZionBatchExportFbx"),
						("ZionElbowTwistControls", "Rigging.ZionElbowTwistControls"),
						("ZionSkirtWeightBalancer", "Rigging.ZionSkirtWeightBalancer"),
					):
						mod = Zion_ToolsMenu.load_tool(key)
						self.assertEqual(mod.__name__, expected_mod)
						self.assertTrue(callable(getattr(mod, "main", None)))

					# 3. 二次同步幂等、保留用户收藏与自定义脚本，并清理旧前缀包装脚本及残留图标
					from Zion_HH import MARKER, _uuid
					stale_help = fw_root / "tools/Others/Zion - Z10 帮助文档.py"
					stale_help.write_text("# -*- coding: utf-8 -*-\n" + MARKER + "Z10_HelpLine\n", encoding="utf-8")
					stale_hive = fw_root / "tools/Others/Zion - Z03 Asset Hive.py"
					stale_hive.write_text("# -*- coding: utf-8 -*-\n" + MARKER + "Z03_AssetHive\n", encoding="utf-8")
					stale_hive_icon = fw_root / "tools/Others/Zion-Z03_AssetHive.png"
					stale_hive_icon.write_bytes(b"old")
					stale_team = fw_root / "tools/Rigging/Zion - TEAM FBX 批量导出.py"
					stale_team.write_text("# -*- coding: utf-8 -*-\n" + MARKER + "TEAM_0000000000000000\n", encoding="utf-8")
					renamed_old = fw_root / "tools/Others/ZionClearVirus 检查可疑脚本（只读）.py"
					renamed_old.write_text("# -*- coding: utf-8 -*-\n" + MARKER + "ZionClearVirus\n", encoding="utf-8")
					custom_tool = fw_root / "tools/Others/MyCustomTool.py"
					custom_tool.write_text("# user script\n", encoding="utf-8")

					db_path = fw_root / "files/deploy/database.db"
					conn = sqlite3.connect(str(db_path))
					try:
						conn.execute("UPDATE PlugIn_Info SET favorites=1 WHERE objectName LIKE '%相机相对运动导出%'")
						others_type = conn.execute("SELECT uuid FROM ToolBox_Info WHERE objectName='其他'").fetchone()[0]
						conn.execute(
							"INSERT INTO PlugIn_Info(uuid,objectName,filePath,iconsFile,colour,favorites,type,help) VALUES(?,?,?,?,?,?,?,?)",
							(_uuid("Z10_HelpLine"), "Zion · 帮助文档", "tools/Others/Zion - Z10 帮助文档.py", "", "", 0, others_type, "ZionTools | 帮助文档"),
						)
						conn.execute(
							"INSERT INTO PlugIn_Info(uuid,objectName,filePath,iconsFile,colour,favorites,type,help) VALUES(?,?,?,?,?,?,?,?)",
							("CUSTOM-UUID-0001", "MyCustomTool", "tools/Others/MyCustomTool.py", "", "", 0, others_type, "custom"),
						)
						conn.commit()
					finally:
						conn.close()
					self.assertEqual(Zion_ToolsMenu.sync_hh(fw_root), 30)
					self.assertFalse(stale_help.exists())
					self.assertFalse(stale_hive.exists())
					self.assertFalse(stale_hive_icon.exists())
					self.assertFalse(stale_team.exists())
					self.assertFalse(renamed_old.exists())
					self.assertTrue((fw_root / "tools/Others/ZionClearVirus Maya 病毒扫描与清理.py").is_file())
					self.assertTrue(custom_tool.is_file())
					conn = sqlite3.connect(str(db_path))
					try:
						fav = conn.execute(
							"SELECT favorites FROM PlugIn_Info WHERE objectName LIKE '%相机相对运动导出%'"
						).fetchone()[0]
						help_rows = conn.execute(
							"SELECT count(*) FROM PlugIn_Info WHERE uuid=?", (_uuid("Z10_HelpLine"),)
						).fetchone()[0]
						custom_rows = conn.execute(
							"SELECT count(*) FROM PlugIn_Info WHERE uuid='CUSTOM-UUID-0001'"
						).fetchone()[0]
					finally:
						conn.close()
					self.assertEqual(fav, 1)
					self.assertEqual(help_rows, 0)
					self.assertEqual(custom_rows, 1)

					# 4. 打开纯 Python 兼容面板并应用 Maya 深色皮肤，确认默认尺寸、深色主题标签与关闭图标正常
					panel = Zion_ToolsMenu.open_hh()
					self.assertIsNotNone(panel)
					self.assertEqual((panel.width(), panel.height()), (830, 440))
					self.assertIn("/* ZionTools:MayaDark */", panel.styleSheet())
					grip = panel.findChild(QtWidgets.QSizeGrip, "ZionSizeGrip")
					self.assertIsNotNone(grip)
					# 验证四边拖拽缩放与最小尺寸钳制（左/上边缩至极限时不推移对侧边）
					drag = panel._zion_header_drag
					panel.setGeometry(100, 100, 830, 440)
					origin = panel.geometry()
					drag.edges = "BR"
					drag.press_geo = origin
					drag.press_global = origin.bottomRight()
					drag._apply_resize(origin.bottomRight() + (origin.topRight() - origin.topLeft()).__class__(120, 80))
					self.assertEqual((panel.width(), panel.height()), (950, 520))
					drag.edges = "TL"
					drag.press_geo = panel.geometry()
					anchored_br = drag.press_geo.bottomRight()
					drag.press_global = drag.press_geo.topLeft()
					drag._apply_resize(drag.press_global + anchored_br.__class__(900, 900))
					self.assertEqual((panel.width(), panel.height()), (340, 420))
					self.assertEqual(panel.geometry().bottomRight(), anchored_br)
					drag.edges = ""
					self.assertTrue((Zion_ToolsMenu.ROOT / "icons/ZionClose.svg").is_file())
					close_btn = panel.findChild(QtWidgets.QToolButton, "ZionHeaderClose")
					self.assertIsNotNone(close_btn)
					self.assertFalse(close_btn.icon().isNull())
					settings_menu = panel.findChild(QtWidgets.QMenu, "menu_settings")
					action_texts = [a.text() for a in settings_menu.actions() if a.text()]
					self.assertIn("刷新工具清单", action_texts)
					self.assertIn("连接已有工具库…", action_texts)
					self.assertIn("恢复内置默认工具库", action_texts)
					self.assertNotIn("立即同步团队工具", action_texts)

					# 5. 通过生成的用户包装脚本触发相机导出工具
					cam_wrapper = fw_root / "tools/Animation/ZionCameraExportTool 相机相对运动导出 (FBX).py"
					self.assertTrue(cam_wrapper.is_file())
					runpy.run_path(str(cam_wrapper), run_name="__main__")
					from Animation import ZionCameraExportTool as cam_tool
					self.assertIsNotNone(cam_tool._window)
					cam_tool._window.close()
					panel.close()
					from Zion_HHPanel import unwatch
					unwatch()

					# 6. 顶部统一 ZionTools 菜单、状态栏 22x22 图标按钮与自动病毒守护挂载（隔离宿主磁盘扫描）
					with patch("Other.ZionClearVirus.scan_disk", return_value=[]):
						ZionInitMenu.init_zion_tool_menu()
					self.assertIn("ZionTools", menus)
					self.assertIn("ZionToolsIconButton", controls)
					top_labels = [item["label"] for item in menu_items if item["parent"] == "ZionTools" and item["label"]]
					self.assertIn("打开 ZionTools 面板", top_labels)
					self.assertNotIn("相机相对运动导出 (FBX)", top_labels)
					self.assertNotIn("角色分块布料USD导出工具", top_labels)
					self.assertNotIn("Groom规范体检与导出工具", top_labels)
					self.assertIn("全部工具分类", top_labels)
					self.assertEqual(warnings, [])
					app.processEvents()
			finally:
				sys.path[:] = saved_path

	def test_foreign_package_shadowing_does_not_break_tools(self):
		"""外部插件预先占位 Animation / ScriptPackages 或排在 sys.path 前面时，工具仍可加载且不覆盖外部模块。"""
		try:
			from PySide2 import QtWidgets
		except ImportError:
			from PySide6 import QtWidgets

		app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
		with tempfile.TemporaryDirectory() as tmp:
			base = Path(tmp)
			user_app = base / "maya"
			foreign_root = base / "foreign_plugin"
			(foreign_root / "Animation").mkdir(parents=True)
			(foreign_root / "Animation" / "__init__.py").write_text("# foreign\n", encoding="utf-8")
			user_app.mkdir()

			foreign_anim = types.ModuleType("Animation")
			foreign_anim.__file__ = str(foreign_root / "Animation" / "__init__.py")
			foreign_sub = types.ModuleType("Animation.ForeignTool")
			foreign_sub.__file__ = str(foreign_root / "Animation" / "ForeignTool.py")
			foreign_ns = types.ModuleType("ScriptPackages")
			foreign_ns.__file__ = None

			fake_mods, _, _, _, warnings = _make_fake_maya(user_app)
			fake_mods["Animation"] = foreign_anim
			fake_mods["Animation.ForeignTool"] = foreign_sub
			fake_mods["ScriptPackages"] = foreign_ns

			saved_path = list(sys.path)
			sys.path.insert(0, str(_SCRIPTS_DIR))
			sys.path.insert(0, str(foreign_root))
			try:
				with patch.dict(sys.modules, fake_mods):
					for name in list(sys.modules):
						if name.startswith(("Animation.", "ScriptPackages.")) and name != "Animation.ForeignTool":
							sys.modules.pop(name, None)
					import Zion_ToolsMenu
					Zion_ToolsMenu._ZION_MODULE_CACHE.clear()
					panel = Zion_ToolsMenu.open_hh()
					panel.toolbox.setCurrentIndex(3)
					app.processEvents()
					cam_btn = next(b for b in panel.toolbox.widget(3).findChildren(QtWidgets.QPushButton) if "相机相对运动导出" in b.text())
					cam_btn.click()
					cam_btn.click()
					app.processEvents()

					self.assertIs(sys.modules.get("Animation"), foreign_anim)
					self.assertIs(sys.modules.get("Animation.ForeignTool"), foreign_sub)
					self.assertIs(sys.modules.get("ScriptPackages"), foreign_ns)
					cam_mod = Zion_ToolsMenu._ZION_MODULE_CACHE["Animation.ZionCameraExportTool"]
					self.assertIsNotNone(cam_mod._window)
					self.assertTrue(cam_mod._window.isVisible())
					cam_mod._window.close()

					ikfk_mod = Zion_ToolsMenu.load_tool("ZionSwitchIKFK")
					self.assertTrue(str(Path(ikfk_mod.__file__).resolve()).startswith(str(_SCRIPTS_DIR.resolve())))
					self.assertIs(sys.modules.get("Animation"), foreign_anim)
					self.assertIs(sys.modules.get("ScriptPackages"), foreign_ns)
					self.assertEqual(warnings, [])
					panel.close()
					from Zion_HHPanel import unwatch
					unwatch()
					app.processEvents()
			finally:
				sys.path[:] = saved_path


if __name__ == "__main__":
	unittest.main()
