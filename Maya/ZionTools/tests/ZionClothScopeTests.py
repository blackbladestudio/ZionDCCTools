# -*- coding: utf-8 -*-
"""范围、体检、返修回归。mayapy -B ZionClothScopeTests.py --maya-smoke 启用临时 Maya 场景往返。"""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from Rigging import ZionChaosClothUsdExporter as exp


class ScopeTests(unittest.TestCase):
	def test_mixed_sim_mask_and_standard_weights_keep_authored_values(self):
		# 第 6 号点为第一个区块沿 UV 缝拆开的副本。
		mesh = exp.ZionClothMeshData(
			"SimMesh", [(0, 0, 0)] * 7, [3, 3, 3], [0, 1, 2, 6, 2, 1, 3, 4, 5], [],
			patterns=[exp.ZionClothPatternSubset("Front", [0, 1]), exp.ZionClothPatternSubset("Back", [2])],
			weight_maps={"SimMask": [.3, .2, .1, 1, 1, 1, .3], "MaxDistance": [1, 1, 1, .6, .7, .8, 1]},
			weight_map_authored_blocks={"SimMask": ["Front"], "MaxDistance": ["Back"]})
		for _ in range(2):
			exp.apply_weight_map_aliases(mesh)
			self.assertEqual(mesh.weight_maps["MaxDistance"], [.3, .2, .1, .6, .7, .8, .3])
			self.assertEqual(set(mesh.weight_map_authored_blocks["MaxDistance"]), {"Front", "Back"})
			self.assertIn("MaxDistance", mesh.patterns[0].authored_weight_maps)

	def test_unresolved_bindings_are_never_pass(self):
		scan = dict(scene_unit="m", sim_entries=[("Cape", "|Sim_Cape")], render_entries=[("Body", "|Body")])
		rows = exp.build_cloth_check_rows(scan, skm_mode=True)
		self.assertTrue(all(row["status"] == "ERROR" for row in rows))
		self.assertIn("渲染分区与配对", [row["item"] for row in rows])

	def test_each_issue_has_its_own_selectable_row(self):
		scan = dict(scene_unit="cm", sim_entries=[("Cape", "|Sim_Cape")], render_entries=[("Body", "|Body")])
		bad = [exp.ZionClothValidationIssue("ERROR", "BINDING_CONFLICT", "冲突", ["|Body.vtx[%d]" % i]) for i in (2, 6)]
		rows = exp.build_cloth_check_rows(scan, skm_mode=True, issues=bad)
		self.assertEqual([r["components"] for r in rows if r["fix"] == "binding"], [["|Body.vtx[2]"], ["|Body.vtx[6]"]])


@unittest.skipUnless("--maya-smoke" in sys.argv and Path(sys.executable).stem.lower() == "mayapy", "需要独立 Maya")
class ScopeMayaTests(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		import maya.standalone as standalone
		standalone.initialize(name="python")
		from maya import cmds
		cls.cmd = cmds
		cls.standalone = standalone

	@classmethod
	def tearDownClass(cls):
		cls.standalone.uninitialize()

	def setUp(self):
		mc = self.cmd
		mc.file(new=True, force=True)
		mc.undoInfo(state=True)
		mc.select(clear=True)
		mc.joint(name="root")
		mc.joint(name="tip", position=(0, 1, 0))
		for name in ("Coat", "Body", "Sim_Front"):
			mc.polyPlane(name=name, sx=2, sy=1, ch=False)
			mc.skinCluster(["root", "tip"], name, tsb=True)
		mc.polyPlane(name="Body_LOD1", sx=1, sy=1, ch=False)
		mc.group("Coat", "Body", "Body_LOD1", name="SK_Hero_LOD0")
		mc.select("Coat.f[*]", r=True)
		exp.create_quick_render_face_set("Cloth_Front", "Front", ["Front"])
		self.scope = {"root": "|SK_Hero_LOD0", "nodes": ["|Sim_Front"]}

	def _inspect(self, scope=None):
		return exp.inspect_cloth_scene(exp.scan_maya_cloth_scene(skm_mode=True, scope=scope), skm_mode=True)

	def test_skm_complete_roundtrip_and_scope(self):
		mc = self.cmd
		mc.loadPlugin("fbxmaya", quiet=True)
		for aux in ("ZionClothAux", "zionClothOverlay4"):
			temp = mc.polyPlane(name="Sim_Temporary", sx=1, sy=1, ch=False)[0]
			mc.group(temp, name=aux)
		mc.select("Sim_Front.vtx[0]", r=True)
		for scope in (None, self.scope, {"nodes": ["|SK_Hero_LOD0", "|Sim_Front"]}):
			report = self._inspect(scope)
			self.assertFalse([r for r in report["rows"] if r["status"] == "ERROR"], report["log"])
			self.assertTrue(report["fingerprint"], report["log"])
			self.assertEqual(report["bindings"], {"Cloth_Front": ["Front"], "Body": []})
			self.assertEqual(report["joints"], ["|root", "|root|tip"])
			self.assertEqual(mc.ls(sl=True), ["Sim_Front.vtx[0]"])
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "CA_Hero.usda"
			exp.export_maya_cloth_to_usd(str(path), "CA_Hero", skm_mode=True, scope=self.scope)
			self.assertEqual(mc.ls(sl=True), ["Sim_Front.vtx[0]"])
			mc.file(new=True, force=True)
			mc.file(path.with_suffix(".fbx").as_posix(), i=True, type="FBX", prompt=False)
			self.assertEqual(set(mc.ls(type="mesh", noIntermediate=True)), {"CoatShape", "BodyShape"})
			self.assertTrue(mc.sets("ZionCloth_Body", query=True))
			self.assertEqual(len(mc.ls(type="skinCluster")), 2)
			for name, owner in (("Coat", "Cloth_Front"), ("Body", "Body")):
				fn, _ = exp._mesh_fn(name)
				value = exp._encode_point_bindings(fn.numVertices, list(fn.getVertices()[1]), [owner] * fn.numPolygons)
				self.assertEqual(mc.getAttr(name + "." + exp._POINT_BINDING_ATTR), value)

	def test_missing_scope_and_multiple_characters_are_blocked(self):
		mc = self.cmd
		mc.group(mc.polyPlane(name="Other")[0], name="SK_Enemy_LOD0")
		report = self._inspect()
		self.assertIn("AMBIGUOUS_SCOPE", [it.code for it in report["issues"]])
		self.assertFalse([r for r in self._inspect(self.scope)["rows"] if r["status"] == "ERROR"])
		mc.rename("SK_Hero_LOD0", "NewName")
		self.assertIn("INVALID_SCOPE", [it.code for it in self._inspect(self.scope)["issues"]])

	def test_conflicts_have_actual_component_ids_and_block_export(self):
		self.cmd.sets("Coat.f[1]", remove="Cloth_Front")
		report = self._inspect()
		row = next(r for r in report["rows"] if r["fix"] == "binding" and r["status"] == "ERROR")
		self.assertEqual(len(row["components"]), 2)
		self.assertTrue(all(".vtx[" in c for c in row["components"]))
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "CA_Fail.usda"
			with self.assertRaisesRegex(ValueError, "共享顶点"):
				exp.export_maya_cloth_to_usd(str(path), "CA_Fail", skm_mode=True, export_fbx=False)
			self.assertFalse(path.exists())

	def test_uv_missing_and_failed_extraction_are_errors(self):
		with patch.object(exp, "_extract_maya_combined_mesh", side_effect=RuntimeError("failed")):
			report = self._inspect()
			self.assertTrue(any(r["status"] == "ERROR" and "failed" in r["advice"] for r in report["rows"]))
		self.cmd.polyMapDel("Sim_Front.f[1]", ch=True)
		report = self._inspect()
		self.assertIn(["|Sim_Front.f[1]"], [r["components"] for r in report["rows"] if r["status"] == "ERROR"])

	def test_duplicate_exported_joints_block_the_pair(self):
		mc = self.cmd
		mc.namespace(add="Other")
		mc.select("root", r=True)
		mc.joint(name="Other:tip", position=(1, 0, 0))
		report = self._inspect()
		self.assertTrue(any(i.code == "DUPLICATE_SKM_JOINT" and i.severity == "ERROR" for i in report["issues"]))

	def test_simulation_topology_requests_pair(self):
		before = self._inspect()["fingerprint"]
		self.cmd.polyTriangulate("Sim_Front", ch=True)
		report = self._inspect()
		self.assertTrue(report["fingerprint"], report["log"])
		self.assertNotEqual(report["fingerprint"], before)

	def test_fingerprint_ignores_weight_only_changes(self):
		mc = self.cmd
		report = self._inspect()
		initial = report["fingerprint"]
		self.assertTrue(initial, report["log"])
		self.assertIn("MISSING_MAX_DISTANCE", [i.code for i in report["issues"]])
		mc.move(0, .2, 0, "Sim_Front.vtx[0]", relative=True)
		mc.polyColorSet("Sim_Front", create=True, colorSet="SimMask", representation="RGB")
		mc.polyColorSet("Sim_Front", currentColorSet=True, colorSet="SimMask")
		mc.polyColorPerVertex("Sim_Front.vtx[*]", rgb=(.25, .25, .25))
		mc.sets("Sim_Front.vtx[0]", name="Pin_Front")
		last_undo = mc.undoInfo(q=True, undoName=True)
		report = self._inspect()
		self.assertEqual(last_undo, mc.undoInfo(q=True, undoName=True))
		self.assertEqual(initial, report["fingerprint"])
		self.assertNotIn("MISSING_MAX_DISTANCE", [i.code for i in report["issues"]])
		mc.move(.1, 0, 0, "Body.vtx[0]", relative=True)
		changed = self._inspect()["fingerprint"]
		self.assertNotEqual(initial, changed)
		mc.setAttr("Cloth_Front.zionSimTargets", "", type="string")
		self.assertNotEqual(changed, self._inspect()["fingerprint"])
		mc.setAttr("Cloth_Front.zionSimTargets", "Front", type="string")
		skin = next(n for n in mc.listHistory("Body") if mc.nodeType(n) == "skinCluster")
		mc.skinPercent(skin, "Body.vtx[0]", transformValue=[("root", 0.25), ("tip", 0.75)])
		updated = self._inspect()["fingerprint"]
		self.assertTrue(updated)
		self.assertNotEqual(changed, updated)
		mc.polyColorSet("Coat", create=True, colorSet="Color", representation="RGB")
		mc.polyColorSet("Coat", currentColorSet=True, colorSet="Color")
		mc.polyColorPerVertex("Coat.vtx[*]", rgb=(.1, .2, .3))
		report = self._inspect()
		self.assertTrue(report["fingerprint"], report["log"])
		self.assertNotEqual(updated, report["fingerprint"])


if __name__ == "__main__":
	unittest.main(argv=[arg for arg in sys.argv if arg != "--maya-smoke"])
