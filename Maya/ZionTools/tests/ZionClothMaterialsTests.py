# -*- coding: utf-8 -*-
"""离线用例和 Maya 2027 的实际场景、ASCII、Crate 往返。"""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from Rigging import ZionClothMaterials as mat, ZionChaosClothUsdExporter as exporter

MAYA = "--maya-smoke" in sys.argv and Path(sys.executable).stem.lower() == "mayapy"
CAT = mat.load_catalog()
BASE = CAT["V2_Woven_Chiffon_1"]
EDGE = CAT["V2_Animal_Alternatives_VeganLeather_1"]


class MaterialTests(unittest.TestCase):
	def test_catalog(self):
		self.assertEqual(len(CAT), 90)
		self.assertEqual(sum(p["source"] == "native" for p in CAT.values()), 72)
		self.assertEqual(sum(bool(p["review"]) for p in CAT.values()), 28)
		for p in CAT.values():
			row = mat.new_row(p)
			self.assertEqual(mat.effective(row), p["corrected"])
			self.assertAlmostEqual(row["base"]["Density"], p["gsm"]/1000, places=5)
		canvas = CAT["V2_Woven_Canvas_1"]["base"]
		self.assertAlmostEqual(canvas["Density"], .34)
		self.assertAlmostEqual(canvas["globalDamping"], .567354)

	def test_artist_categories(self):
		source = Path(__file__).resolve().parents[1] / "presets" / "ZionClothMaterials.json"
		groups = json.loads(source.read_text(encoding="utf8"))["categories"]
		self.assertEqual(len(groups), 8)
		self.assertCountEqual([key for keys in groups.values() for key in keys], list(CAT))
		self.assertEqual(BASE["category"], "薄纱与蕾丝")
		self.assertEqual(EDGE["category"], "皮革与皮草")
		self.assertEqual(CAT["V2_Leather_Full_Grain"]["category"], EDGE["category"])
		self.assertEqual(BASE["group"], "梭织")
		self.assertNotIn("category", mat.new_row(BASE))

	def test_knobs_and_exact_values(self):
		row = mat.new_row(BASE)
		row["knobs"]["轻重"] = 1.25
		row["overrides"]["Friction"] = 0.3
		mat.choose(row, EDGE)
		self.assertAlmostEqual(mat.effective(row)["Density"], EDGE["corrected"]["Density"] * 1.25)
		self.assertEqual(mat.effective(row)["Friction"], 0.3)
		self.assertNotIn("regionByFace", mat.pack(row))
		self.assertNotIn("presetVersion", row)

	def test_native_units_and_fallbacks(self):
		for p in CAT.values():
			data = mat.pack(mat.new_row(p))
			fabric = mat.clo_fabric(data)
			v = p["corrected"]
			self.assertAlmostEqual(fabric["density"] * 1000, v["Density"])
			self.assertAlmostEqual(fabric["thickness"] * .1, v["Thickness"])
			self.assertAlmostEqual(fabric["internalDamping"], v["StretchDamping"])
			self.assertAlmostEqual(fabric["friction"], v["Friction"])
			fields = mat.fabric_fields([exporter.ZionClothPatternSubset("P", [0], physics=data)])
			self.assertNotIn("globalDamping", fields)
			for s in ("Warp", "Weft", "BiasLeft", "BiasRight"):
				d = "Bias" if s.startswith("Bias") else s
				stretch = "shear" + s[4:] if d == "Bias" else "stretch" + d
				self.assertAlmostEqual(fabric[stretch] * .001, v["StretchStiffness" + d])
				bend = fabric["bending" + s] * .00001
				self.assertAlmostEqual(bend, v["BendingStiffness" + d])
				self.assertEqual(fabric["bucklingRatio" + s], v["BucklingRatio"])
				if v["BucklingRatio"] > 1.e-8:
					self.assertAlmostEqual(bend * fabric["bucklingStiffness" + s], v["BucklingStiffness" + d])
				else:
					self.assertNotIn("BucklingStiffness" + d, fields)

	def test_native_whole_panels_and_seams(self):
		rows = [mat.new_row(BASE), mat.new_row(EDGE)]
		def pattern(i):
			data = mat.pack(rows[i])
			return exporter.ZionClothPatternSubset("p%d" % i, [i], physics=data)
		mesh = exporter.ZionClothMeshData("SimMesh",
			[(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 0), (0, 1, 0), (-2, 0, 0)],
			[3, 3], list(range(6)), [(0, 0)] * 6, patterns=[pattern(0), pattern(1)])
		maps = mat.bake(mesh)
		self.assertEqual(list(maps), ["ZionMaterial_globalDamping"])
		rows[1]["overrides"] = {"BucklingRatio": 0, "BendingDamping": 0.01}
		mesh.patterns[1] = pattern(1)
		maps = mat.bake(mesh)
		self.assertIn("ZionMaterial_BucklingStiffnessWarp", maps)
		self.assertIn("ZionMaterial_BendingDamping", maps)
		self.assertNotIn("ZionMaterial_StretchDamping", maps)
		mesh.sewings = {"uv": [(0, 3), (2, 4)]}
		maps = mat.bake(mesh)
		for values in maps.values():
			self.assertEqual(values[0], values[3])
			self.assertEqual(values[2], values[4])
		self.assertFalse(mesh.weight_maps)

	@unittest.skipUnless(MAYA, "需要独立 Maya")
	def test_maya(self):
		from Rigging import ZionChaosClothUI as ui
		self.app = ui.QtWidgets.QApplication.instance() or ui.QtWidgets.QApplication([])
		import maya.standalone
		maya.standalone.initialize(name="python")
		self.addCleanup(maya.standalone.uninitialize)
		import maya.cmds as mc
		mc.loadPlugin("mayaUsdPlugin")
		from pxr import Usd, UsdGeom
		mc.file(new=True, force=True)
		mc.undoInfo(state=True)
		sim = mc.polyPlane(name="Sim_Skirt", w=60, h=80, sx=4, sy=6, axis=(0, 0, 1), ch=False)[0]
		mc.polyPlane(name="Render_Skirt", w=60, h=80, sx=4, sy=6, axis=(0, 0, 1), ch=False)
		node = mc.ls(sim, long=True)[0]
		from Rigging import ZionClothWeights as weights
		mc.select(node + ".vtx[30:34]")
		weights.create_pin(node, "Pin_Waist", rings=2)
		window = ui.ZionChaosClothWindow(exporter, auto_scan=False)
		self.addCleanup(window.close)
		window._active = node
		window._goto(window.material_tab)
		page = window.materials
		page.refresh()
		self.assertEqual(page.category.count(), 9)
		self.assertEqual(page.presets.count(), 90)
		for i in range(1, page.category.count()):
			page.category.setCurrentIndex(i)
			expected = [key for key, value in CAT.items() if value["category"] == page.category.currentData()]
			self.assertCountEqual([page.presets.itemData(j) for j in range(page.presets.count())], expected)
		page.category.setCurrentIndex(page.category.findData(BASE["category"]))
		page.search.setText(" 雪纺 ")
		self.assertEqual(page.presets.count(), 2)
		page.presets.setCurrentIndex(page.presets.findData(BASE["preset"]))
		page.change("choose", None)
		initial = mat.read_state(node)
		page.search.setText("人造皮革")
		self.assertEqual(page.presets.count(), 0)
		self.assertFalse(page.apply_preset.isEnabled())
		page.category.setCurrentIndex(0)
		self.assertEqual(page.presets.count(), 1)
		page.category.setCurrentIndex(page.category.findData(EDGE["category"]))
		mc.select(node + ".f[0:3]")
		page.refresh()
		self.assertEqual(page.presets.currentData(), EDGE["preset"])
		self.assertEqual(mat.read_state(node), initial)
		page.change("choose", None)
		page.knobs["挺度"][1].setValue(1.25)
		page.advanced["BendingStiffnessWarp"][0].click()
		page.advanced["BendingStiffnessWarp"][1].setValue(1.2)
		state = mat.read_state(node)
		self.assertEqual(state["knobs"]["挺度"], 1.25)
		self.assertEqual(mat.effective(state)["BendingStiffnessWarp"], 1.2)
		self.assertCountEqual(json.loads(mc.getAttr(node + "." + mat.STATE)), ["preset", "knobs", "overrides"])
		mc.polyTriangulate(node, constructionHistory=False)
		self.assertEqual(state, mat.read_state(node))
		part = exporter._extract_maya_combined_mesh([("Skirt", node)], "SimMesh", True)
		self.assertEqual(part.patterns[0].physics, mat.pack(state))
		with tempfile.TemporaryDirectory() as folder:
			for ext in ("usda", "usdc"):
				path = str(Path(folder) / ("Fabric." + ext))
				for preset in CAT.values():
					part.patterns[0].physics = mat.pack(mat.new_row(preset))
					exporter.export_cloth_bundle_to_usd(path, "Cloth", part, None,
						skm_bindings={"Panel": ["Skirt"]}, prefer_pxr=ext == "usdc")
					stage = Usd.Stage.Open(path)
					subset = stage.GetPrimAtPath("/Cloth/SimMesh/Skirt")
					self.assertEqual(subset.GetAttribute("zion:cloth:preset").Get(), preset["preset"])
					for k, value in preset["corrected"].items():
						actual = subset.GetAttribute("zion:cloth:values:" + k).Get()[0]
						self.assertAlmostEqual(actual, value, delta=max(abs(value)*1e-6, 1e-9))
					del subset, stage


if __name__ == "__main__":
	unittest.main(argv=[sys.argv[0]])
