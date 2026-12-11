# -*- coding: utf-8 -*-
"""离线验证 Maya 命名空间选区；Maya API 由内存场景替身提供，不替代 Maya 实机验证。"""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch


EXPORTER_PATH = Path(__file__).resolve().parents[1] / "scripts/Rigging/ZionChaosClothUsdExporter.py"
EXPORTER_SPEC = importlib.util.spec_from_file_location("ZionChaosClothUsdExporter", EXPORTER_PATH)
EXPORTER = importlib.util.module_from_spec(EXPORTER_SPEC)
EXPORTER_SPEC.loader.exec_module(EXPORTER)


class ZionChaosClothNamespaceTests(unittest.TestCase):

	def setUp(self):
		"""提供两个三角形网格及独立的集合存储，记录所有临时节点以验证清理。"""
		self.transforms = ["|Hero:Sim_Cape", "|Enemy:Sim_Skirt"]
		self.members = {}
		self.temporary = set()
		self.mc = MagicMock(spec=[
			"ls", "listRelatives", "nodeType", "polyColorSet", "currentUnit", "objExists",
			"sets", "duplicate", "polyTriangulate", "upAxis", "delete"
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
		mesh.getPolygonUVid.side_effect = lambda face, corner, uv_set: corner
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


if __name__ == "__main__":
	unittest.main()
