# -*- coding: utf-8 -*-
"""普通 Python 运行离线验证。使用 mayapy 执行本文件并附加 --maya-smoke 可验证 USD 和 FBX 往返。"""

import importlib.util
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch


EXPORTER_PATH = Path(__file__).resolve().parents[1] / "scripts/Rigging/ZionChaosClothUsdExporter.py"
EXPORTER_SPEC = importlib.util.spec_from_file_location("ZionChaosClothUsdExporter", EXPORTER_PATH)
EXPORTER = importlib.util.module_from_spec(EXPORTER_SPEC)
EXPORTER_SPEC.loader.exec_module(EXPORTER)

try:
	import PySide6.QtCore, PySide6.QtGui, PySide6.QtWidgets, shiboken6  # noqa: F401
except ImportError:
	pass


class ZionChaosClothNamespaceTests(unittest.TestCase):

	def setUp(self):
		"""提供两个三角形网格及独立的集合存储，记录所有临时节点以验证清理。"""
		self.transforms = ["|Hero:Sim_Cape", "|Enemy:Sim_Skirt"]
		self.members = {}
		self.temporary = set()
		self.mc = MagicMock(spec=[
			"ls", "listRelatives", "nodeType", "polyColorSet", "currentUnit", "objExists",
			"sets", "duplicate", "polyTriangulate", "upAxis", "delete",
			"attributeQuery", "getAttr", "polyListComponentConversion"
		])
		self.mc.ls.side_effect = self._ls
		self.mc.listRelatives.side_effect = lambda node, **kwargs: [node + "Shape"] if kwargs.get("shapes") else []
		self.mc.nodeType.side_effect = lambda node: "mesh" if node.endswith("Shape") else "objectSet"
		self.mc.polyColorSet.return_value = []
		self.mc.currentUnit.return_value = "cm"
		self.mc.upAxis.return_value = "z"
		self.mc.objExists.side_effect = lambda node: node in self.members or node in self.temporary
		self.mc.sets.side_effect = self._sets
		self.mc.duplicate.side_effect = self._duplicate
		self.mc.delete.side_effect = self._delete

		mesh = MagicMock()
		mesh.numPolygons = 1
		mesh.getPoints.return_value = [
			SimpleNamespace(x=0, y=0, z=0),
			SimpleNamespace(x=1, y=0, z=0),
			SimpleNamespace(x=0, y=0, z=1)
		]
		mesh.getUVSetNames.return_value = ["map1"]
		mesh.getUVs.return_value = ([0, 1, 0], [0, 0, 1])
		mesh.getPolygonVertices.return_value = [0, 1, 2]
		mesh.getAssignedUVs.return_value = ([3], [0, 1, 2])
		mesh.getColorSetNames.return_value = []
		om2 = ModuleType("maya.api.OpenMaya")
		om2.MSelectionList = MagicMock()
		om2.MFnMesh = MagicMock(return_value=mesh)
		om2.MSpace = SimpleNamespace(kWorld=0)
		maya = ModuleType("maya")
		maya.cmds = self.mc
		maya.api = ModuleType("maya.api")
		maya.api.OpenMaya = om2
		module_patch = patch.dict(sys.modules, {
			"maya": maya, "maya.cmds": self.mc, "maya.api": maya.api, "maya.api.OpenMaya": om2
		})
		module_patch.start()
		self.addCleanup(module_patch.stop)

	def _ls(self, nodes=None, **kwargs):
		if kwargs.get("type") == "transform":
			return self.transforms
		if kwargs.get("type") == "objectSet":
			return list(self.members)
		return [nodes] if isinstance(nodes, str) else list(nodes or [])

	def _sets(self, nodes, **kwargs):
		if kwargs.get("query"):
			return list(self.members[nodes])
		name = kwargs["name"]
		if ":" in name:
			raise RuntimeError("临时集合不能依赖源集合的命名空间")
		unique_name = name
		suffix = 1
		while unique_name in self.members:
			unique_name = name + str(suffix)
			suffix += 1
		self.members[unique_name] = list(nodes)
		self.temporary.add(unique_name)
		return unique_name

	def _duplicate(self, node, **kwargs):
		duplicate = node + "Copy"
		self.temporary.add(duplicate)
		return [duplicate]

	def _delete(self, node):
		self.temporary.remove(node)
		self.members.pop(node, None)

	def _extract(self, set_names):
		return EXPORTER._extract_maya_combined_mesh(
			[("Cape", self.transforms[0]), ("Skirt", self.transforms[1])],
			prim_name="SimMesh", is_sim=True, selection_sets=set_names
		)

	def test_scan_recognizes_short_names_and_preserves_full_names(self):
		"""普通、单层和嵌套命名空间采用相同前缀规则，材质集合及无关集合不进入导出。"""
		expected = [
			"Pin_Waist", "Hero:Pin_Waist", "Enemy:Pin_Waist",
			"Sel_Hem", "Hero:Sel_Hem", "Shot:Hero:Sel_Hem",
			"Chaos_Cape", "Hero:Chaos_Cape", "Shot:Hero:chaos_Cape"
		]
		self.members = {name: [] for name in expected + [
			"defaultObjectSet", "Hero:Other", "Hero:Pin_Material"
		]}
		self.mc.nodeType.side_effect = lambda node: (
			"shadingEngine" if node == "Hero:Pin_Material" else
			"mesh" if node.endswith("Shape") else "objectSet"
		)
		scan = EXPORTER.scan_maya_cloth_scene()
		self.assertEqual(scan["selection_sets"], sorted(expected))
		self.assertEqual(scan["sim_entries"], [("Cape", self.transforms[0]), ("Skirt", self.transforms[1])])

	def test_point_sets_with_same_short_name_keep_separate_members(self):
		"""同短名点集仍按完整集合名查询，并保留各网格合并后的顶点偏移。"""
		self.members = {
			"Hero:Pin_Waist": [self.transforms[0] + ".vtx[0]"],
			"Enemy:Pin_Waist": [self.transforms[1] + ".vtx[2]"]
		}
		mesh = self._extract(list(self.members))
		self.assertEqual({s.name: (s.element_type, s.indices) for s in mesh.selections}, {
			"Hero:Pin_Waist": ("point", [0]), "Enemy:Pin_Waist": ("point", [5])
		})
		self.assertFalse(self.temporary)

	def test_face_sets_use_independent_temporary_names(self):
		"""命名空间面集可在同一副本中并存，临时集合清理后源集合及成员保持不变。"""
		original_members = {
			"Hero:Sel_Hem": [self.transforms[0] + ".f[0]"],
			"Shot:Hero:Sel_Hem": [self.transforms[0] + ".f[0]", self.transforms[1] + ".f[0]"]
		}
		self.members = dict(original_members)
		mesh = self._extract(list(original_members))
		self.assertEqual({s.name: (s.element_type, s.indices) for s in mesh.selections}, {
			"Hero:Sel_Hem": ("face", [0]), "Shot:Hero:Sel_Hem": ("face", [0, 1])
		})
		for name, members in original_members.items():
			self.mc.sets.assert_any_call(name, query=True)
			self.assertEqual(self.members[name], members)
		self.assertEqual(self.mc.delete.call_count, 5)
		self.assertFalse(self.temporary)
		self.assertEqual(self.members, original_members)

	def _face_scene(self, common_vertex=False):
		mesh = "|Render_Cape"
		self.transforms = [mesh, "|Sim_Cape", "|Sim_Trim"]
		self.members = {"Left": [mesh + ".f[0]"], "Right": [mesh + ".f[1]"], "Pin_Waist": [mesh + ".f[0]"]}
		self.targets = {"Left": "Cape", "Right": ""}
		self.mc.getAttr.side_effect = lambda attr: self.targets[attr.split(".")[0]]
		self.mc.attributeQuery.side_effect = lambda attr, node, **kwargs: node in self.targets
		self.mc.ls.side_effect = lambda nodes=None, **kwargs: (
			[mesh + ".f[%d]" % i for i in range(3)] if nodes == mesh + ".f[*]" else self._ls(nodes, **kwargs)
		)
		self.mc.polyListComponentConversion.side_effect = lambda faces, **kwargs: (
			[mesh + ".vtx[5]"] if common_vertex and mesh + ".f[2]" not in faces else
			[f.replace(".f[", ".vtx[") for f in faces]
		)
		return EXPORTER.scan_maya_cloth_scene(skm_mode=True)

	def test_face_set_overrides_mesh_and_excludes_brushes(self):
		"""普通笔刷不参与绑定，剩余面继承同名区块，显式空值为静态。"""
		bindings, faces = EXPORTER._collect_skm_blocks(self._face_scene())
		self.assertEqual(bindings, {"Left": ["Cape"], "Right": [], "Cape": ["Cape"]})
		self.assertEqual(faces["Cape"], ["|Render_Cape.f[2]"])

	def test_render_face_sets_follow_scan_scope(self):
		"""未命名高模的首次绑定可选，模拟网格笔刷、点集和未扫描角色不出现在面集列表。"""
		self._face_scene()
		self.transforms.append("|Helmet")
		self.members.update({
			"Armor": ["|Helmet.f[0]"], "SimBrush": ["|Sim_Cape.f[0]"],
			"Other": ["|Other.f[0]"], "Pin_Vertex": ["|Helmet.vtx[2]"]
		})
		scan = EXPORTER.scan_maya_cloth_scene(skm_mode=True)
		self.assertEqual(scan["render_face_sets"], ["Armor", "Left", "Pin_Waist", "Right"])
		self.assertEqual(set(scan["binding_sets"]), {"Left", "Right"})

	def test_binding_input_checks_targets_before_write(self):
		"""禁止多个目标，拼错名称或只输入分隔符不能覆盖现有绑定。"""
		keys = ["Cape", "Trim"]
		self.assertEqual(EXPORTER._binding_input(" Trim ", keys), "Trim")
		self.assertEqual(EXPORTER._binding_input("  ", keys), "")
		for value in ("Sim_Cape", "Cape,Missing", "， ,", "Trim，Cape"):
			with self.subTest(value=value), self.assertRaises(ValueError):
				EXPORTER._binding_input(value, keys)

	def test_binding_panel_and_bundled_guide(self):
		"""使用 Maya 自带 Qt 检查写入前提示、纯蒙皮/取消绑定状态，以及随包指南。"""
		try:
			_, widgets, _, _ = EXPORTER._get_qt_modules()
			scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
			if scripts_dir not in sys.path:
				sys.path.insert(0, scripts_dir)
			from Rigging import ZionChaosClothUI as _preload_ui  # noqa: F401
		except ImportError:
			self.skipTest("需要 Maya 自带的 PySide")
		app = widgets.QApplication.instance() or widgets.QApplication([])
		self._face_scene()
		self.mc.polyEvaluate = MagicMock(return_value=1)
		self.mc.file = MagicMock(return_value="")
		self.mc.listHistory = MagicMock(return_value=[])
		ui = ModuleType("maya.OpenMayaUI")
		ui.MQtUtil = SimpleNamespace(mainWindow=lambda: None)
		sys.modules["maya"].OpenMayaUI = ui
		sys.modules["maya.api.OpenMaya"].MGlobal = MagicMock()
		self.mc.undoInfo = MagicMock()
		self.mc.objExists.side_effect = lambda attr: attr.split(".")[0] in self.targets or attr.split(".")[0] in self.members
		self.mc.setAttr = lambda attr, value, **kwargs: self.targets.update({attr.split(".")[0]: value})
		self.mc.deleteAttr = lambda attr: self.targets.pop(attr.split(".")[0], None)
		with patch.dict(sys.modules, {"maya.OpenMayaUI": ui}), \
				patch.object(EXPORTER, "_extract_maya_combined_mesh", return_value=MagicMock(sewings={}, skin_joints=[])), \
				patch.object(EXPORTER, "validate_cloth_export_bundle", return_value=[]):
			dialog = EXPORTER.ZionToolMain()
			self.addCleanup(dialog.close)
			dialog.card_mode_b.click()
			dialog.cmb_face_set.setCurrentText("Right")
			self.assertIn("纯蒙皮", dialog.lbl_binding_state.text())
			dialog.cmb_sim_target.setCurrentText("Trim")
			dialog.btn_add_target.click()
			self.assertEqual(dialog.le_sim_targets.text(), "Trim")
			self.assertEqual(self.targets["Right"], "")
			dialog.btn_export.click()
			self.assertIn("尚未写入", dialog.lbl_status.text())
			dialog.btn_save_binding.click()
			self.assertEqual(self.targets["Right"], "Trim")
			dialog.le_sim_targets.setText("Missing")
			dialog.btn_save_binding.click()
			self.assertIn("未写入绑定", dialog.lbl_status.text())
			self.assertEqual(self.targets["Right"], "Trim")
			dialog.btn_static_binding.click()
			self.assertIn("纯蒙皮", dialog.lbl_binding_state.text())
			dialog.btn_remove_binding.click()
			self.assertNotIn("Right", self.targets)
			self.assertIn("默认规则", dialog.lbl_binding_state.text())
			dialog.btn_guide.click()
			app.processEvents()
			guide = dialog.findChild(widgets.QTextBrowser).toPlainText()
			for phrase in ("独立 CA", "仅模拟 CA", "Apply Clothing Data", "共享顶点", "Cloth_Up_Sleeve"):
				self.assertIn(phrase, guide)

	def test_shared_vertex_rejects_different_targets(self):
		"""动态与静态交界的归属冲突必须报告发源网格、顶点和两个面集。"""
		scan = self._face_scene(common_vertex=True)
		with self.assertRaisesRegex(ValueError, r"Render_Cape.vtx\[5\].*Left.*Right"):
			EXPORTER._collect_skm_blocks(scan)
		self.targets["Right"] = "Trim, Cape"
		with self.assertRaisesRegex(ValueError, "多个代理"):
			EXPORTER._collect_skm_blocks(scan)
		self.targets["Right"] = "Cape"
		bindings, _ = EXPORTER._collect_skm_blocks(scan)
		self.assertEqual(set(bindings["Right"]), set(bindings["Left"]))

	def test_overlapping_faces_are_rejected(self):
		scan = self._face_scene()
		scan["binding_sets"]["Right"] = scan["binding_sets"]["Left"]
		with self.assertRaisesRegex(ValueError, r"f\[0\].*Left.*Right"):
			EXPORTER._collect_skm_blocks(scan)

	def test_suggest_cloth_export_names_matches_project_convention(self):
		render_entries = [(
			"SK_M01_Light005_Shang_PriestIntern1_upbody01",
			"|SK_M01_Light005_Shang_PriestIntern1|LOD0|SK_M01_Light005_Shang_PriestIntern1_upbody_LOD0|SK_M01_Light005_Shang_PriestIntern1_upbody01"
		)]
		ca_name, skm_name = EXPORTER.suggest_cloth_export_names(render_entries, r"D:\Test\M01_Light005_Shang_PriestIntern1.ma")
		self.assertEqual(ca_name, "CA_M01_Light005_Shang_PriestIntern1_Upbody")
		self.assertEqual(skm_name, "SK_M01_Light005_Shang_PriestIntern1_upbody_LOD0")
		ca_fallback, skm_fallback = EXPORTER.suggest_cloth_export_names([], r"D:\Art\M01_Hero_Armor.ma")
		self.assertEqual(ca_fallback, "CA_M01_Hero_Armor")
		self.assertEqual(skm_fallback, "SK_M01_Hero_Armor")

	def test_build_cloth_check_rows_covers_pass_warn_and_error(self):
		scan = {
			"scene_unit": "cm",
			"sim_entries": [("Cape", "|Sim_Cape")],
			"render_entries": [("Cape", "|Render_Cape")],
			"sim_group_by_parent": {},
		}
		sim_mesh = EXPORTER.ZionClothMeshData(
			prim_name="SimMesh",
			points=[(0, 0, 0), (1, 0, 0), (0, 1, 0)],
			face_vertex_counts=[3],
			face_vertex_indices=[0, 1, 2],
			uvs=[(0, 0), (1, 0), (0, 1)],
			skin_joints=["root"],
		)
		rows_ok = EXPORTER.build_cloth_check_rows(scan, sim_data=sim_mesh, issues=[], skm_mode=False)
		self.assertTrue(all(r["status"] == "PASS" for r in rows_ok))

		issues = [
			EXPORTER.ZionClothValidationIssue("WARNING", "SIM_DEGENERATE_FACES", "存在 2 个退化三角形"),
			EXPORTER.ZionClothValidationIssue("ERROR", "UNIT_NOT_CM", "当前单位不是 cm"),
		]
		rows_bad = EXPORTER.build_cloth_check_rows(
			dict(scan, scene_unit="m"), sim_data=sim_mesh, bindings={"Cloth_Cape": ["Cape"]}, issues=issues, skm_mode=True
		)
		statuses = {r["item"]: r["status"] for r in rows_bad}
		self.assertEqual(statuses["场景单位"], "ERROR")
		self.assertEqual(statuses["代理拓扑与拆缝"], "WARN")

	def test_ui_window_offscreen_layout_and_mode_switch(self):
		import os
		os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
		try:
			from PySide6 import QtWidgets
		except ImportError:
			try:
				from PySide2 import QtWidgets
			except ImportError:
				self.skipTest("Qt binding is not installed in this Python environment")
		ui_mod = sys.modules.get("ZionChaosClothUI")
		if ui_mod is None:
			scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
			if scripts_dir not in sys.path:
				sys.path.insert(0, scripts_dir)
			from Rigging import ZionChaosClothUI as ui_mod

		app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
		win = ui_mod.ZionChaosClothWindow(EXPORTER, auto_scan=False)
		try:
			self.assertEqual(win.tabs.count(), 5)
			self.assertFalse(win._skm_mode)
			self.assertFalse(win.grp_standalone_pairs.isHidden())
			win._set_mode(True, rescan=False)
			self.assertTrue(win._skm_mode)
			self.assertEqual(win.btn_export.text(), "一键导出 USD + SKM FBX")
			win.chk_export_fbx.setChecked(False)
			self.assertEqual(win.btn_export.text(), "仅导出 OpenUSD")

			# 验证宽/窄窗口自适应抽屉切换与 CheckReport 填充
			win.resize(500, 640)
			win._arrange_workspace()
			app.processEvents()
			self.assertFalse(win.btn_drawer.isHidden())
			win.tbl_report.populate([{"status": "PASS", "item": "场景单位", "actual": "cm", "rule": "cm", "advice": "-"}])
			self.assertEqual(win.tbl_report.rowCount(), 1)
		finally:
			win.close()


class ZionChaosClothMaterialAndSkelTests(unittest.TestCase):

	def _build_two_tri_bundle(self):
		sim_pts = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 0.0, 10.0), (0.0, 0.0, 10.0)]
		sim_counts = [3, 3]
		sim_indices = [0, 1, 2, 0, 2, 3]
		sim_uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
		sim_mesh = EXPORTER.ZionClothMeshData(
			prim_name="SimMesh",
			points=sim_pts,
			face_vertex_counts=sim_counts,
			face_vertex_indices=sim_indices,
			uvs=sim_uvs,
			uv_interpolation="vertex",
			patterns=[EXPORTER.ZionClothPatternSubset("UpperBody", [0, 1], proxy_id="2312355f3fed41c5b07bcf719a5fa246")],
			weight_maps={"SimMask": [0.0, 0.5, 1.0, 0.25]},
			skin_joints=["pelvis", "spine_01"],
			skin_vertex_influences=[[(0, 0.8), (1, 0.2)], [(0, 1.0)], [(1, 1.0)], [(0, 0.5), (1, 0.5)]]
		)
		ren_mesh = EXPORTER.ZionClothMeshData(
			prim_name="RenderMesh",
			points=sim_pts,
			face_vertex_counts=sim_counts,
			face_vertex_indices=sim_indices,
			uvs=sim_uvs,
			uv_interpolation="vertex",
			patterns=[EXPORTER.ZionClothPatternSubset("UpperBody", [0, 1])],
			material_subsets=[
				EXPORTER.ZionClothMaterialSubset("MI_ClothA", [0]),
				EXPORTER.ZionClothMaterialSubset("MI_ClothB", [1], unreal_material_path="/Game/Test/MI_ClothB")
			],
			skin_joints=["pelvis", "spine_01"],
			skin_vertex_influences=[[(0, 1.0)], [(0, 0.5), (1, 0.5)], [(1, 1.0)], [(0, 0.25), (1, 0.75)]]
		)
		return sim_mesh, ren_mesh

	def test_ascii_export_emits_material_bind_and_usd_skel_without_breaking_cloth_root(self):
		"""ASCII USD 同时写出 Materials/materialBind 与 Skeleton/SkelBindingAPI，且根仍保持 Scope + ClothRootAPI。"""
		sim_mesh, ren_mesh = self._build_two_tri_bundle()
		with tempfile.TemporaryDirectory() as tmpdir:
			out_usda = Path(tmpdir) / "test_bundle.usda"
			issues = EXPORTER.export_cloth_bundle_to_usd(
				str(out_usda),
				"CA_TestCloth",
				sim_mesh,
				ren_mesh,
				prefer_pxr=False
			)
			self.assertFalse([i for i in issues if i.severity == "ERROR"])
			text = out_usda.read_text(encoding="utf-8")

		self.assertIn('def Scope "CA_TestCloth"', text)
		self.assertIn('rel simPattern = [</CA_TestCloth/SimMesh/UpperBody>]', text)
		self.assertIn('prepend apiSchemas = ["ClothRootAPI"]', text)
		self.assertNotIn("SkelRoot", text)
		self.assertIn('def Scope "Materials"', text)
		self.assertIn('def Material "MI_ClothA"', text)
		self.assertIn('def Material "MI_ClothB"', text)
		self.assertIn('asset info:unreal:sourceAsset = @/Game/Test/MI_ClothB@', text)
		self.assertIn('uniform token familyName = "materialBind"', text)
		self.assertIn('def GeomSubset "Mat_MI_ClothA"', text)
		self.assertIn('def GeomSubset "Mat_MI_ClothB"', text)
		self.assertIn('def Skeleton "Skeleton"', text)
		self.assertIn('uniform token[] joints = ["pelvis", "spine_01"]', text)
		self.assertIn('"SkelBindingAPI"', text)
		self.assertIn('int[] primvars:skel:jointIndices', text)
		self.assertIn('float[] primvars:skel:jointWeights', text)
		self.assertIn('elementSize = 2', text)
		# SimMask 应自动映射为 MaxDistance
		self.assertIn('float[] primvars:chaos:weightMap:MaxDistance', text)
		self.assertNotIn('primvars:chaos:weightMap:SimMask', text)

	def test_source_point_membership_ignores_face_order_and_winding(self):
		encode = EXPORTER._encode_point_bindings
		points = encode(4, [0, 1, 2, 1, 2, 3], ["Left", "Trim"])
		self.assertEqual(points, encode(4, [3, 2, 1, 2, 0, 1], ["Trim", "Left"]))
		self.assertTrue(points.endswith(";1:Left;2:Left|Trim;1:Trim"), points)
		self.assertNotEqual(points.split(";")[2], encode(4, [0, 1, 3, 0, 2, 3], ["Left", "Trim"]).split(";")[2])
		for corners, names in (([0, 1, 2], [None]), ([1, 2, 4], ["R"]), ([0, 0, 1], ["R"])):
			with self.assertRaises(ValueError):
				encode(4, corners, names)

	def test_missing_skin_does_not_inherit_first_joint(self):
		sim, render = self._build_two_tri_bundle()
		for mesh in (sim, render):
			mesh.skin_vertex_influences = [[(0, 1.0)], [], [(1, 1.0)], []]
			_, width, indices, weights = EXPORTER._build_packed_skin_primvars(mesh)
			self.assertEqual(width, 1)
			self.assertEqual(indices, [0, 0, 1, 0])
			self.assertEqual(weights, [1.0, 0.0, 1.0, 0.0])
			mesh.skin_vertex_influences = [[], [], [], []]
			self.assertIsNone(EXPORTER._build_packed_skin_primvars(mesh))

	def test_identity_and_real_white_survive_alias_and_repeat_export(self):
		sim, render = self._build_two_tri_bundle()
		sim.patterns[0].proxy_id = "402DD79E-54D0-40A6-8118-618E459CD8BE"
		sim.missing_weight_vertices = {"SimMask": {3}}
		sim.weight_maps["SimMask"][3] = 1.0
		render.patterns[0].explicit_sim_targets = ["UpperBody"]
		with tempfile.TemporaryDirectory() as folder:
			path = Path(folder) / "sample.usda"
			for _ in range(2):
				EXPORTER.export_cloth_bundle_to_usd(str(path), "CA_Test", sim, render, prefer_pxr=False)
				text = path.read_text(encoding="utf-8")
				self.assertIn('zion:proxyId = "402DD79E-54D0-40A6-8118-618E459CD8BE"', text)
				self.assertIn('rel simPattern = [</CA_Test/SimMesh/UpperBody>]', text)
				self.assertEqual(text.count('def GeomSubset "ZionMissing_MaxDistance"'), 1)
				self.assertIn('indices = [3]', text.split('def GeomSubset "ZionMissing_MaxDistance"')[1])
				self.assertEqual(sim.selections, [])

	def test_default_material_and_unassigned_faces_emit_warnings_only(self):
		"""默认材质与未分配材质面仅产生 WARNING，不阻断导出。"""
		sim_mesh, ren_mesh = self._build_two_tri_bundle()
		ren_mesh.material_subsets = [EXPORTER.ZionClothMaterialSubset("lambert1", [0])]
		issues = EXPORTER.validate_cloth_export_bundle(sim_mesh, ren_mesh)
		codes = {i.code: i.severity for i in issues}
		self.assertEqual(codes.get("RENDER_DEFAULT_MATERIAL"), "WARNING")
		self.assertEqual(codes.get("RENDER_UNASSIGNED_MATERIAL_FACES"), "WARNING")


class ZionChaosClothExtensionTests(unittest.TestCase):

	def test_compact_index_and_face_ranges(self):
		self.assertEqual(
			EXPORTER._compact_index_ranges("|Body", [0, 1, 2, 5, 7, 8, 5]),
			["|Body.f[0:2]", "|Body.f[5]", "|Body.f[7:8]"],
		)
		self.assertEqual(EXPORTER._compact_index_ranges("|Body", []), [])
		self.assertEqual(
			EXPORTER._compact_face_ranges(["|B.f[2]", "|A.f[1]", "|A.f[0]", "|B.f[3]", "|Other"]),
			["|Other", "|A.f[0:1]", "|B.f[2:3]"],
		)

	def test_mesh_history_reads_shape_when_transform_empty(self):
		mc = MagicMock()
		mc.listRelatives.return_value = ["|Mesh|MeshShape"]
		mc.listHistory.side_effect = lambda target, **kwargs: ["skinCluster1"] if target == "|Mesh|MeshShape" else []
		self.assertEqual(EXPORTER._mesh_history("|Mesh", mc), ["skinCluster1"])

	def test_active_sim_blocks_validation_and_filtering(self):
		mc = MagicMock()
		mc.undoInfo.return_value = False
		om2 = ModuleType("maya.api.OpenMaya")
		om2.MGlobal = MagicMock()
		maya = ModuleType("maya")
		maya.cmds = mc
		maya.api = ModuleType("maya.api")
		maya.api.OpenMaya = om2
		base_scan = {
			"scope_issues": [],
			"selection_sets": [],
			"weight_color_sets": [],
			"sim_entries": [("Skirt", "|Sim_Skirt"), ("Cape", "|Sim_Cape")],
			"render_entries": [("Body", "|Body")],
			"scene_unit": "cm",
		}
		with patch.dict(sys.modules, {
			"maya": maya, "maya.cmds": mc, "maya.api": maya.api, "maya.api.OpenMaya": om2
		}):
			# 非模式 B 阻断
			rep_a = EXPORTER.inspect_cloth_scene(base_scan, skm_mode=False, active_sim_blocks=["Cape"])
			self.assertIn("ACTIVE_SIM_BLOCKS_MODE", {i.code for i in rep_a["issues"] if i.severity == "ERROR"})

			# 未知区块阻断
			rep_missing = EXPORTER.inspect_cloth_scene(base_scan, skm_mode=True, active_sim_blocks=["Missing"])
			self.assertIn("UNKNOWN_ACTIVE_SIM_BLOCK", {i.code for i in rep_missing["issues"] if i.severity == "ERROR"})

			# 仅保留 Skirt，非激活区块写显式空目标（纯蒙皮）
			dummy_sim = EXPORTER.ZionClothMeshData(
				prim_name="SimMesh",
				points=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)],
				face_vertex_counts=[3],
				face_vertex_indices=[0, 1, 2],
				uvs=[(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)],
				uv_interpolation="vertex",
				patterns=[EXPORTER.ZionClothPatternSubset("Skirt", [0])],
			)
			fake_bindings = {"Cloth_Skirt": ["Skirt"], "Cloth_Cape": ["Cape"]}
			fake_faces = {"Cloth_Skirt": ["|Body.f[0]"], "Cloth_Cape": ["|Body.f[1]"]}
			with patch.object(EXPORTER, "_sim_source_issues", return_value=[]), \
				 patch.object(EXPORTER, "_extract_maya_combined_mesh", return_value=dummy_sim) as extract_mock, \
				 patch.object(EXPORTER, "_collect_skm_blocks", return_value=(fake_bindings, fake_faces)), \
				 patch.object(EXPORTER, "validate_cloth_export_bundle", return_value=[]), \
				 patch.object(EXPORTER, "_fbx_fingerprint", return_value=("fp", [])), \
				 patch.object(EXPORTER, "_locate_issues"), \
				 patch.object(EXPORTER, "build_cloth_check_rows", return_value=[]):
				rep = EXPORTER.inspect_cloth_scene(base_scan, skm_mode=True, active_sim_blocks=["Skirt"])
		extract_mock.assert_called_once()
		self.assertEqual(extract_mock.call_args[0][0], [("Skirt", "|Sim_Skirt")])
		self.assertEqual(rep["bindings"], {"Cloth_Skirt": ["Skirt"], "Cloth_Cape": []})
		self.assertFalse([i for i in rep["issues"] if i.severity == "ERROR"])


class ZionChaosClothSimOnlyTests(unittest.TestCase):

	def setUp(self):
		"""共用测试网格，以便比较同一组板片在两条导出路径下的结果。"""
		self.folder = tempfile.TemporaryDirectory()
		self.addCleanup(self.folder.cleanup)
		self.path = Path(self.folder.name) / "Cloth.usda"
		self.sim = EXPORTER.ZionClothMeshData(
			"SimMesh", [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)], [3, 3], [0, 1, 2, 2, 1, 3],
			[(0, 0), (1, 0), (0, 1), (1, 1)],
			patterns=[EXPORTER.ZionClothPatternSubset("L", [0], proxy_id="497216ca0def40a0834cc145db9bfbe4"),
				EXPORTER.ZionClothPatternSubset("R", [1], proxy_id="be06fbfed4a8458caff537fd09c287a1")],
			weight_maps={"MaxDistance": [0, 1, 0, 1]}
		)

	def test_old_mode_still_requires_render_mesh(self):
		with self.assertRaisesRegex(ValueError, "EMPTY_RENDER_MESH"):
			EXPORTER.export_cloth_bundle_to_usd(self.path, "Cloth", self.sim, None, prefer_pxr=False)
		render = EXPORTER.ZionClothMeshData("RenderMesh", self.sim.points, [3, 3],
			self.sim.face_vertex_indices, self.sim.uvs, patterns=self.sim.patterns)
		EXPORTER.export_cloth_bundle_to_usd(self.path, "Cloth", self.sim, render, prefer_pxr=False)
		usd = self.path.read_text(encoding="utf-8")
		self.assertIn('def Mesh "RenderMesh"', usd)
		self.assertIn('zion:clothMode = "Standalone"', usd)
		self.assertNotIn('def Scope "ClothBindings"', usd)

	def test_ascii_exports_only_sim_and_relationships(self):
		self.sim.skin_joints = ["root"]
		self.sim.skin_vertex_influences = [[(0, 1.0)]] * 4
		EXPORTER.export_cloth_bundle_to_usd(self.path, "Cloth", self.sim, None,
			prefer_pxr=False, skm_bindings={"Outer": ["L"], "L": []})
		usd = self.path.read_text(encoding="utf-8")
		self.assertNotIn("RenderMesh", usd)
		self.assertIn('zion:clothMode = "SimOnly"', usd)
		self.assertIn('def Scope "ClothBindings"', usd)
		self.assertIn('rel chaos:simTarget = [</Cloth/SimMesh/L>]', usd)
		self.assertIn('rel chaos:simTarget = []', usd)
		self.assertIn('primvars:chaos:weightMap:MaxDistance', usd)
		self.assertIn('primvars:skel:jointIndices = [0, 0, 0, 0]', usd)

	def test_sim_only_respects_weight_alias_options(self):
		"""仅模拟导出与独立 CA 使用同一套权重改名配置。"""
		self.sim.weight_maps["SimMask"] = self.sim.weight_maps.pop("MaxDistance")
		for enabled, renames, expected in ((False, None, "SimMask"), (True, {"SimMask": "Custom"}, "Custom"), (True, None, "MaxDistance")):
			with self.subTest(expected=expected):
				EXPORTER.export_cloth_bundle_to_usd(self.path, "Cloth", self.sim, None,
					prefer_pxr=False, skm_bindings={"Outer": ["L"]},
					apply_standard_weight_aliases=enabled, weight_map_renames=renames)
				self.assertIn("primvars:chaos:weightMap:" + expected, self.path.read_text(encoding="utf-8"))
				self.sim.weight_maps["SimMask"] = self.sim.weight_maps.pop(expected)

	def test_invalid_proxy_and_partition_stop_before_writing(self):
		for identity, faces, code in (
			(None, [1], "INVALID_PROXY_ID"),
			("497216CA-0DEF-40A0-834C-C145DB9BFBE4", [1], "DUPLICATE_PROXY_ID"),
			("be06fbfed4a8458caff537fd09c287a1", [0], "INVALID_SIM_PATTERN"),
			("be06fbfed4a8458caff537fd09c287a1", [2], "INVALID_SIM_PATTERN"),
		):
			self.sim.patterns[1].proxy_id = identity
			self.sim.patterns[1].face_indices = faces
			with self.subTest(code=code), self.assertRaisesRegex(ValueError, code):
				EXPORTER.export_cloth_bundle_to_usd(self.path, "Cloth", self.sim, None,
					prefer_pxr=False, skm_bindings={"Outer": ["L"]})
			self.assertFalse(self.path.exists())
		self.sim.patterns.pop()
		with self.assertRaisesRegex(ValueError, "INCOMPLETE_SIM_PATTERNS"):
			EXPORTER.export_cloth_bundle_to_usd(self.path, "Cloth", self.sim, None,
				prefer_pxr=False, skm_bindings={"Outer": ["L"]})

	def test_invalid_bindings_block_export(self):
		for bindings in ({}, {"Left": []}, {"Left": ["Missing"]}, {"B": ["L"], "b": ["R"]}, {"None": []}):
			with self.subTest(bindings=bindings), self.assertRaises(ValueError):
				EXPORTER.export_cloth_bundle_to_usd(self.path, "Cloth", self.sim, None,
					prefer_pxr=False, skm_bindings=bindings)
			self.assertFalse(self.path.exists())

	def test_failed_usd_publish_restores_old_fbx(self):
		fbx = self.path.with_suffix(".fbx")
		previous = b"old"
		fbx.write_bytes(previous)
		staged = fbx.with_name("new.fbx")
		staged.write_bytes(b"new")
		with self.assertRaises(OSError):
			EXPORTER._publish_pair(str(self.path), str(self.path), str(staged), str(fbx))
		self.assertEqual(fbx.read_bytes(), previous)


def _maya_multi_part_sample(folder):
	"""合并同骨架网格时，源点按部件编号。交替的同目标面集覆盖共享边界和长字符串。"""
	from maya import cmds as mc
	mc.file(new=True, force=True)
	root = mc.joint(name="root")
	child = mc.joint(name="arm", position=(1, 0, 0))
	for node, sx, sy in (("Coat", 128, 4), ("Body", 8, 4), ("Sim_Front", 4, 3)):
		mc.polyPlane(name=node, sx=sx, sy=sy, ch=False)
		skin = mc.skinCluster([root, child], node, tsb=True)[0]
		mc.skinPercent(skin, node + ".vtx[*]", transformValue=[(root, .75), (child, .25)])
	mc.group("Body", "Coat", name="SK_Hero_LOD0")
	for index in range(8):
		mc.select(["Coat.f[%d]" % face for face in range(index, 512, 8)], replace=True)
		EXPORTER.create_quick_render_face_set("Panel_%02d" % index, "Front", ["Front"])
	path = Path(folder) / "CA_Multi.usda"
	EXPORTER.export_maya_cloth_to_usd(str(path), "CA_Multi", skm_mode=True,
		scope={"root": "|SK_Hero_LOD0", "nodes": ["|Sim_Front"]})
	for node in ("Coat", "Body"):
		assert not mc.attributeQuery(EXPORTER._POINT_BINDING_ATTR, node=node, exists=True)
	mc.file(new=True, force=True)
	mc.file(path.with_suffix(".fbx").as_posix(), i=True, type="FBX", prompt=False)
	for node, count in (("Coat", 645), ("Body", 45)):
		fn, _ = EXPORTER._mesh_fn(node)
		assert fn.numVertices == count
		labels = [None] * fn.numPolygons
		for name in mc.ls("ZionCloth_*", type="objectSet"):
			for item in mc.ls(mc.sets(name, query=True), flatten=True):
				if item.startswith(node + ".f["):
					labels[int(item.split("[")[-1][:-1])] = name[len("ZionCloth_"):]
		text = mc.getAttr(node + "." + EXPORTER._POINT_BINDING_ATTR)
		assert text == EXPORTER._encode_point_bindings(count, list(fn.getVertices()[1]), labels)
		if node == "Coat":
			assert len(text) > 4096 and "|" in text
		else:
			assert text.endswith(";45:Body")
	return path


def _maya_smoke(samples_dir=None):
	"""在独立 Maya 进程创建临时蒙皮模型，验证同材质四组面集和重叠源点、两种 USD 后端和 FBX 回读。"""
	from maya import cmds as mc
	mc.loadPlugin("fbxmaya")
	mc.loadPlugin("mayaUsdPlugin")
	from pxr import Usd

	panels = []
	for offset in (0, 2, 4, 6):
		panel = mc.polyPlane(sx=1, sy=1, ch=False, cuv=0)[0]
		mc.move(offset, 0, 0, panel)
		panels.append(panel)
	mesh = mc.polyUnite(*panels, ch=False, name="Render_Cape")[0]
	sim_l = mc.polyPlane(name="Sim_L", sx=1, sy=1, ch=False)[0]
	sim_r = mc.polyPlane(name="Sim_R", sx=1, sy=1, ch=False)[0]
	mc.move(2, 0, 0, sim_r)
	mc.select(clear=True)
	root = mc.joint(name="root")
	child = mc.joint(name="child", p=(1, 0, 0))
	for node in (mesh, sim_l, sim_r):
		mc.skinCluster([root, child], node, tsb=True)
	mc.polyColorSet(sim_l, create=True, colorSet="SimMask", representation="RGB")
	mc.polyColorSet(sim_l, currentColorSet=True, colorSet="SimMask")
	mc.polyColorPerVertex(sim_l + ".vtx[*]", rgb=(0.5, 0.5, 0.5))
	bindings = {"Sel_Left": ["L"], "Sel_Trim": ["R"], "Sel_Static": [], "Sel_Right": ["R"]}
	for index, (name, targets) in enumerate(bindings.items()):
		mc.sets(mesh + ".f[%d]" % index, name=name)
		mc.addAttr(name, longName="zionSimTargets", dataType="string")
		mc.setAttr(name + ".zionSimTargets", ",".join(targets), type="string")

	with tempfile.TemporaryDirectory() as folder:
		path = Path(folder) / "CA_Sample.usda"
		mc.select(mesh, sim_l, sim_r, replace=True)
		EXPORTER.export_maya_cloth_to_usd(str(path), "CA_Test", only_selected=True, skm_mode=True)
		assert mc.ls(selection=True) == [mesh, sim_l, sim_r]
		assert mc.polyEvaluate(mesh, face=True) == 4
		assert not mc.attributeQuery(EXPORTER._POINT_BINDING_ATTR, node=mesh, exists=True)
		scan = EXPORTER.scan_maya_cloth_scene(skm_mode=True)
		assert scan["render_face_sets"] == sorted(bindings), scan["render_face_sets"]
		sim = EXPORTER._extract_maya_combined_mesh(scan["sim_entries"], "SimMesh", True,
			color_set_weight_names=scan["weight_color_sets"], check_sim_skin=True)
		# 缺失行必须和真正的首骨骼满权重分开编码。
		sim.skin_vertex_influences[0] = []
		sim.skin_vertex_influences[1] = [(0, 1.0)]
		ascii_path = str(Path(folder) / "CA_Ascii.usda")
		EXPORTER.export_cloth_bundle_to_usd(ascii_path, "CA_Test", sim, None, skm_bindings=bindings, prefer_pxr=False)
		binary = str(Path(folder) / "CA_Binary.usdc")
		EXPORTER.export_cloth_bundle_to_usd(binary, "CA_Test", sim, None, skm_bindings=bindings)
		assert Path(binary).read_bytes()[:8] == b"PXR-USDC"
		for usd in (str(path), ascii_path, binary):
			stage = Usd.Stage.Open(usd)
			cloth = stage.GetDefaultPrim()
			assert cloth.GetAttribute("zion:clothMode").Get() == "SimOnly"
			assert not cloth.GetChild("RenderMesh")
			assert not cloth.GetChild("Materials")
			geo = cloth.GetChild("SimMesh")
			assert "SimMeshDataAPI" in str(geo.GetMetadata("apiSchemas"))
			assert list(geo.GetChild("ZionMissing_MaxDistance").GetAttribute("indices").Get()) == [4, 5, 6, 7]
			for key, node in (("L", sim_l), ("R", sim_r)):
				assert geo.GetChild(key).GetAttribute("zion:proxyId").Get() == mc.ls(node, uuid=True)[0]
			weights = geo.GetAttribute("primvars:skel:jointWeights").Get()
			assert len(weights) == 16
			if usd != str(path):
				assert list(weights[:4]) == [0.0, 0.0, 1.0, 0.0], weights
				assert geo.GetAttribute("primvars:skel:jointIndices").Get()[2] == 0
			assert list(cloth.GetChild("SimMesh").GetAttribute("primvars:chaos:weightMap:MaxDistance").Get()) == [0.5] * 4 + [1.0] * 4
			for name, targets in bindings.items():
				rel = cloth.GetChild("ClothBindings").GetChild(name).GetRelationship("chaos:simTarget")
				assert rel and list(map(str, rel.GetTargets())) == ["/CA_Test/SimMesh/" + t for t in targets]

		# 在同一场景切回独立 CA，面集属性不应取代原有的网格配对和材质分区。
		mc.addAttr(mesh, longName="zionSimTargets", dataType="string")
		mc.setAttr(mesh + ".zionSimTargets", "L", type="string")
		for name, components in (("ClothA", ".f[0:1]"), ("ClothB", ".f[2:3]")):
			shader = mc.shadingNode("lambert", asShader=True, name=name)
			group = mc.sets(renderable=True, noSurfaceShader=True, empty=True, name=name + "SG")
			mc.connectAttr(shader + ".outColor", group + ".surfaceShader")
			mc.sets(mesh + components, edit=True, forceElement=group)
		standalone = Path(folder) / "CA_Standalone.usda"
		mc.select(mesh, sim_l, sim_r, replace=True)
		EXPORTER.export_maya_cloth_to_usd(str(standalone), "CA_Test", only_selected=True)
		assert not standalone.with_suffix(".fbx").exists()
		stage = Usd.Stage.Open(str(standalone))
		cloth = stage.GetDefaultPrim()
		assert cloth.GetAttribute("zion:clothMode").Get() == "Standalone"
		assert not cloth.GetChild("ClothBindings")
		render = cloth.GetChild("RenderMesh")
		assert not render.GetAttribute("primvars:st")
		assert render.GetChild("Cape").GetRelationship("simPattern").GetTargets() == render.GetChild("Cape").GetRelationship("chaos:simTarget").GetTargets()
		assert len(render.GetAttribute("primvars:skel:jointWeights").Get()) == 32
		assert len(cloth.GetChild("SimMesh").GetAttribute("primvars:skel:jointWeights").Get()) == 16
		assert [str(t) for t in render.GetChild("Cape").GetRelationship("chaos:simTarget").GetTargets()] == [
			"/CA_Test/SimMesh/L"]
		for name, indices in (("ClothA", [0, 1, 2, 3]), ("ClothB", [4, 5, 6, 7])):
			subset = render.GetChild("Mat_" + name)
			assert list(subset.GetAttribute("indices").Get()) == indices
			assert list(map(str, subset.GetRelationship("material:binding").GetTargets())) == ["/CA_Test/Materials/" + name]

		# 仅高模有同名图时，代理保留原始缺失标记。
		mc.polyColorSet(mesh, create=True, colorSet="MaxDistance", representation="RGB")
		mc.polyColorSet(mesh, currentColorSet=True, colorSet="MaxDistance")
		mc.polyColorPerVertex(mesh + ".vtx[*]", rgb=(0, 0, 0))
		mc.polyColorPerVertex(mesh + ".vtx[4:7]", rgb=(.75, .75, .75))
		report = EXPORTER.inspect_cloth_scene(EXPORTER.scan_maya_cloth_scene(skm_mode=True), skm_mode=True)
		assert not [str(i) for i in report["issues"] if i.severity == "ERROR"], report["log"]
		baked = report["sim_data"]
		assert baked.weight_maps["MaxDistance"] == [.5] * 4 + [1.] * 4, baked.weight_maps
		assert set(baked.missing_weight_vertices["MaxDistance"]) == {4, 5, 6, 7}
		before = mc.ls(sim_l, uuid=True)[0]
		renamed = mc.rename(sim_l, "Sim_NewName")
		duplicate = mc.duplicate(renamed, name="Sim_Copy")[0]
		changed = EXPORTER._extract_maya_combined_mesh([("NewName", renamed), ("Copy", duplicate)], "SimMesh", True)
		assert changed.patterns[0].proxy_id == before and changed.patterns[1].proxy_id != before
		# 两个四边面沿 UV 分开。共享边上一个点手绘白色，另一个点未绘制。
		seam = mc.polyPlane(name="Sim_Seam", sx=2, sy=1, ch=False)[0]
		fn, _ = EXPORTER._mesh_fn(seam)
		fn.clearUVs()
		fn.setUVs([0, .4, .4, 0, .6, 1, 1, .6], [0, 0, 1, 1] * 2)
		fn.assignUVs([4, 4], list(range(8)))
		mc.polyColorSet(seam, create=True, colorSet="MaxDistance", representation="RGB")
		mc.polyColorSet(seam, currentColorSet=True, colorSet="MaxDistance")
		mc.polyColorPerVertex(seam + ".vtx[1]", rgb=(1, 1, 1))
		mc.skinCluster([root, child], seam, tsb=True)
		unwelded = EXPORTER._extract_maya_combined_mesh([("Seam", seam)], "SimMesh", True,
			color_set_weight_names=["MaxDistance"])
		pairs = unwelded.sewings["UVSeams"]
		assert len(pairs) == 2 and len(unwelded.points) == 8, pairs
		missing = unwelded.missing_weight_vertices["MaxDistance"]
		assert {a for a, b in pairs} == {1, 4}, pairs
		for a, b in pairs:
			assert (a in missing) == (b in missing) == (a == 4), missing
			assert unwelded.skin_vertex_influences[a] == unwelded.skin_vertex_influences[b]
		sewn = Path(folder) / "CA_Seam.usdc"
		EXPORTER.export_cloth_bundle_to_usd(str(sewn), "CA_Seam", unwelded, None, skm_bindings={"Sleeve": ["Seam"]})
		stage = Usd.Stage.Open(str(sewn))
		subset = stage.GetDefaultPrim().GetChild("SimMesh").GetChild("ZionMissing_MaxDistance")
		assert set(subset.GetAttribute("indices").Get()) == missing
		del subset, stage
		mc.file(new=True, force=True)
		mc.file(path.with_suffix(".fbx").as_posix(), i=True, type="FBX", prompt=False)
		assert len(mc.ls(type="skinCluster")) == 1
		assert set(mc.ls(type="joint")) == {"root", "child"}
		assert mc.polyEvaluate(mesh, vertex=True) == 16
		attr = mc.getAttr(mesh + "." + EXPORTER._POINT_BINDING_ATTR)
		fn, _ = EXPORTER._mesh_fn(mesh)
		blocks = [key for key in bindings for _ in range(2)]
		assert attr == EXPORTER._encode_point_bindings(16, list(fn.getVertices()[1]), blocks), attr
		assert mc.pointPosition(mesh + ".vtx[0]", world=True) != mc.pointPosition(mesh + ".vtx[12]", world=True)
		assert mc.polyEvaluate(mesh, face=True) == 8 and mc.polyEvaluate(mesh, uvcoord=True) == 0
		assert not mc.polyColorSet(mesh, query=True, allColorSets=True)
		for index, name in enumerate(bindings):
			members = mc.sets("ZionCloth_" + name, query=True)
			assert mc.ls(members, flatten=True) == [mesh + ".f[%d]" % i for i in (index * 2, index * 2 + 1)]
		multi = _maya_multi_part_sample(folder)
		if samples_dir:
			# 只在回读成功后保存整套样本，避免覆盖其他角色的源文件。
			import shutil
			destination = Path(samples_dir)
			destination.mkdir(parents=True, exist_ok=False)
			for source in (standalone, path, path.with_suffix(".fbx"), multi, multi.with_suffix(".fbx"), Path(ascii_path), Path(binary)):
				shutil.copyfile(source, destination / source.name)
	print("Maya standalone CA and Sim Only USD + FBX smoke OK")


if __name__ == "__main__":
	if sys.argv[1:2] == ["--maya-smoke"] and Path(sys.executable).stem.lower() == "mayapy":
		import argparse
		parser = argparse.ArgumentParser()
		parser.add_argument("--samples-dir", help="新建目录以保留供 UE 的 -ZionClothSamples 使用的样本")
		args = parser.parse_args(sys.argv[2:])
		import maya.standalone
		maya.standalone.initialize(name="python")
		try:
			_maya_smoke(args.samples_dir)
		finally:
			maya.standalone.uninitialize()
	else:
		unittest.main()
