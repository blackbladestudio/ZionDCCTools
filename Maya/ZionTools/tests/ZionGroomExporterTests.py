# -*- coding: utf-8 -*-
"""
ZionGroomExporter 离线自动化单元测试（需通过 mayapy 运行）。
覆盖：规范配置读写、阻断/警告检测、超标 CV 降采样、Guides 自动补齐、
groom_group_id / groom_root_uv 补写、渐变 widths、UE Z-up 烘焙与原点补偿。
"""
import os
import shutil
import sys
import tempfile
import unittest
import numpy as np

SCRIPT_DIR = os.path.normpath(
	os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "Modeling")
)
if SCRIPT_DIR not in sys.path:
	sys.path.insert(0, SCRIPT_DIR)

import ZionGroomExporter as zge


def _make_synthetic_abc(path, num_strands=100, pts_per_strand=30):
	"""构造一份缺少 Guides / groom_group_id 且单根 CV 超标的原始测试 .abc。"""
	import alembic.Abc as abc
	import alembic.AbcGeom as abcg
	import imath

	ar = abc.OArchive(path, True)
	xf = abcg.OXform(ar.getTop(), "TestHair_Grp")
	oc = abcg.OCurves(xf, "SplineGrp0")
	sch = oc.getSchema()

	all_pts = []
	all_uvs = []
	n_verts = np.full(num_strands, pts_per_strand, dtype=np.int32)
	for i in range(num_strands):
		x = float(i % 10) * 5.0
		z = float(i // 10) * 5.0
		for j in range(pts_per_strand):
			y = 100.0 - float(j) * 2.0
			all_pts.append([x, y, z])
			all_uvs.append([0.1 + 0.005 * i, 0.2 + 0.005 * i])

	pts_arr = np.array(all_pts, dtype=np.float32)
	v3 = imath.V3fArrayFromBuffer(np.ascontiguousarray(pts_arr))
	nv = imath.IntArrayFromBuffer(np.ascontiguousarray(n_verts))
	samp = abcg.OCurvesSchemaSample(v3, nv, abcg.CurveType.kLinear, abcg.CurvePeriodicity.kNonPeriodic)
	samp.setBasis(abcg.BasisType.kNoBasis)

	w_arr = imath.FloatArray(1)
	w_arr[0] = 0.2
	samp.setWidths(abcg.OFloatGeomParamSample(w_arr, abcg.GeometryScope.kConstantScope))

	uv_arr = imath.V2fArray(len(all_uvs))
	for k, (u, v) in enumerate(all_uvs):
		uv_arr[k] = imath.V2f(u, v)
	samp.setUVs(abcg.OV2fGeomParamSample(uv_arr, abcg.GeometryScope.kVertexScope))

	sch.set(samp)
	del ar


class TestZionGroomExporter(unittest.TestCase):
	def setUp(self):
		self.tmp_dir = tempfile.mkdtemp(prefix="zion_groom_test_")
		self.spec = zge.load_spec()

	def tearDown(self):
		shutil.rmtree(self.tmp_dir, ignore_errors=True)

	def test_spec_presets_exist(self):
		self.assertIn("Boss_Part", self.spec["presets"])
		self.assertIn("Hero_Human", self.spec["presets"])
		self.assertIn("Monster_Accessory", self.spec["presets"])

	def test_check_and_one_click_fix_export(self):
		src_abc = os.path.join(self.tmp_dir, "raw_hair.abc")
		out_abc = os.path.join(self.tmp_dir, "fixed_hair_UE_Ready.abc")
		_make_synthetic_abc(src_abc, num_strands=200, pts_per_strand=30)

		preset = dict(self.spec["presets"]["Monster_Accessory"])
		preset["recommended_strands_min"] = 100

		# 修复前应检出 CV 超标、缺 Guides、缺 groom_group_id 阻断项
		before = zge.check_abc_file(src_abc, preset)
		self.assertFalse(before["passed"])
		fail_items = {x["item"] for x in before["items"] if x["level"] == "FAIL"}
		self.assertIn("单根控制点数 (CV)", fail_items)
		self.assertIn("物理导丝 (groom_guide)", fail_items)
		self.assertIn("分组属性 (groom_group_id)", fail_items)

		# 一键修复并导出（含降采样、补 5% Guides、渐变宽度、UE Z-up 烘焙与 Y 偏移）
		zge.process_and_export_abc(src_abc, out_abc, {
			"auto_resample_cv": True,
			"target_cv": 10,
			"auto_generate_guides": True,
			"guide_ratio_pct": 5.0,
			"write_taper_widths": True,
			"root_width_cm": 0.30,
			"tip_width_cm": 0.05,
			"bake_ue_zup": True,
			"offset_xyz_cm": (0.0, 200.0, 0.0),
		})

		after = zge.check_abc_file(out_abc, preset)
		self.assertTrue(after["passed"], f"修复后仍有阻断项: {after['items']}")
		self.assertEqual(after["summary"]["render_strands"], 200)
		self.assertEqual(after["summary"]["guide_strands"], 10)
		self.assertEqual(after["summary"]["max_cv"], 10)

		# 验证 UE Z-up 烘焙与 Y +200 偏移：原 Maya Y=100 应映射到 UE Z=100，原 Maya Z=0..95 应映射到 UE Y=200..295
		nodes = zge._extract_abc_data(out_abc)
		render_nd = [n for n in nodes if not n["is_guide"]][0]
		self.assertAlmostEqual(float(render_nd["positions"][:, 2].max()), 100.0, places=3)
		self.assertAlmostEqual(float(render_nd["positions"][:, 1].min()), 200.0, places=3)
		self.assertIsNotNone(render_nd["root_uvs"])
		self.assertEqual(len(render_nd["root_uvs"]), 200)


if __name__ == "__main__":
	suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestZionGroomExporter)
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	sys.stdout.flush()
	os._exit(0 if result.wasSuccessful() else 1)
