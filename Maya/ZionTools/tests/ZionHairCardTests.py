# -*- coding: utf-8 -*-
"""
ZionHairCardTool 离线与无头 Maya 2027 自动化测试套件（需通过 mayapy 运行）。
覆盖：
1. 纯数学核心引擎：规范配置、抽稀去重、K-Means Clump 聚类、曲率自适应采样、RMF 防翻转标架、4 种截面、MetaHuman 双 UV 与 RGBA 顶点色
2. Maya 2027 真实无头场景集成：OpenMaya 2.0 建网、法线传递与锁定、非破坏性重建、HairGrabber 选根梢/改 UV、Alembic 提取、LOD0/1/2 生成、MetaHuman 体检与双模式 UE5 FBX 导出
3. PySide6 UI 冒烟测试
"""

import os
import shutil
import sys
import tempfile
import unittest
import numpy as np

SCRIPTS_DIR = os.path.normpath(
	os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
)
if SCRIPTS_DIR not in sys.path:
	sys.path.insert(0, SCRIPTS_DIR)

from Modeling import ZionHairCardCore as core


class TestZionHairCardCore(unittest.TestCase):
	def test_spec_presets(self):
		spec = core.load_spec()
		self.assertEqual(spec["default_export_mode"], "both")
		self.assertIn("LOD0", spec["lod_presets"])
		self.assertIn("LOD1", spec["lod_presets"])
		self.assertIn("LOD2", spec["lod_presets"])
		self.assertEqual(len(spec["default_uv_slots"]), 6)
		self.assertEqual(len(spec["default_layers"]), 4)
		self.assertIn("MetaHuman_Standard", spec["vertex_color_presets"])

	def test_filter_and_thin_strands(self):
		strands = [
			core.StrandInput(points=np.array([[0.0, 10.0, 0.0]])),  # 单点退化
			core.StrandInput(points=np.array([[0.0, 10.0, 0.0], [0.0, 10.0, 0.0]])),  # 零长度
		]
		for i in range(20):
			# 前 10 根发根非常接近（间距 0.1 cm），后 10 根间隔 2.0 cm
			x = (i * 0.1) if i < 10 else (10.0 + (i - 10) * 2.0)
			pts = np.array([[x, 10.0, 0.0], [x, 5.0, 0.0], [x, 0.0, 0.0]])
			strands.append(core.StrandInput(points=pts))

		kept = core.filter_and_thin_strands(strands, sample_ratio=1.0, max_strands=50, min_root_spacing_cm=0.5, seed=7)
		self.assertGreaterEqual(len(kept), 10)
		self.assertLess(len(kept), 20)

	def test_cluster_strands_to_clumps(self):
		strands = []
		rng = np.random.default_rng(123)
		for g in range(6):
			cx = float(g) * 4.0
			for _ in range(10):
				jx, jz = rng.uniform(-0.3, 0.3, size=2)
				pts = np.array([
					[cx + jx, 10.0, jz],
					[cx + jx, 5.0, jz + 0.2],
					[cx + jx, 0.0, jz + 0.4],
				])
				strands.append(core.StrandInput(points=pts, root_uv=(0.1 * g, 0.5)))
		clumps = core.cluster_strands_to_clumps(strands, clump_count=6, seed=42)
		self.assertEqual(len(clumps), 6)
		for cl in clumps:
			self.assertIsNotNone(cl.width_hint)
			self.assertGreater(cl.width_hint, 0.0)
			self.assertIsNotNone(cl.root_uv)

	def test_curvature_adaptive_resampling(self):
		# 构造 L 形急转折曲线：前段长直，后段在 (0, 5, 0) 处拐弯
		pts = np.array([
			[0.0, 15.0, 0.0],
			[0.0, 10.0, 0.0],
			[0.0, 5.5, 0.0],
			[0.0, 5.0, 0.0],
			[0.5, 5.0, 0.0],
			[5.0, 5.0, 0.0],
		])
		uni = core.resample_curve_curvature_adaptive(pts, 8, bend_bias=0.0)
		adap = core.resample_curve_curvature_adaptive(pts, 8, bend_bias=0.8)
		self.assertTrue(np.allclose(adap[0], pts[0]))
		self.assertTrue(np.allclose(adap[-1], pts[-1]))
		# 检查拐点附近 (y < 7 且 x < 2) 的点数，曲率自适应应多于纯均匀采样
		bend_corner = np.array([0.0, 5.0, 0.0])
		uni_near = np.sum(np.linalg.norm(uni - bend_corner, axis=1) < 2.5)
		adap_near = np.sum(np.linalg.norm(adap - bend_corner, axis=1) < 2.5)
		self.assertGreaterEqual(adap_near, uni_near)

	def test_rmf_no_inflection_flip(self):
		# S 形拐点曲线：Frenet 标架会在拐点处翻转 180°，RMF 应保持连续平滑
		t = np.linspace(0.0, 2.0 * np.pi, 40)
		pts = np.column_stack([np.sin(t) * 2.0, 15.0 - t * 2.0, np.zeros_like(t)])
		_, normals, _ = core.solve_rmf_frames(pts, scalp_normals=None, scalp_blend=0.0)
		dots = np.sum(normals[:-1] * normals[1:], axis=1)
		self.assertTrue(np.all(dots > 0.85), f"RMF 法线出现翻转，最小点积={dots.min():.3f}")

	def test_build_cards_profiles_uv_and_vcolors(self):
		spec = core.load_spec()
		slots = [core.UVSlot.from_dict(s) for s in spec["default_uv_slots"]]
		strand = core.StrandInput(
			points=np.array([[0.0, 10.0, 0.0], [0.0, 5.0, 0.5], [0.0, 0.0, 0.2]]),
			root_uv=(0.25, 0.75),
		)

		expected_verts = {"flat": 10, "v_arc": 15, "u_arc": 20, "cross": 20}
		expected_faces = {"flat": 4, "v_arc": 8, "u_arc": 12, "cross": 8}

		for prof in ("flat", "v_arc", "u_arc", "cross"):
			cfg = core.CardLayerConfig(
				name="Test",
				role="Mid",
				layer_depth=0.4,
				length_segments=4,
				profile=prof,
				root_at_top_maya=True,
			)
			data = core.build_cards_mesh_data([strand], cfg, slots)
			self.assertEqual(data.stats["vertices"], expected_verts[prof])
			self.assertEqual(data.stats["faces"], expected_faces[prof])
			# 验证 UV0 Root 在顶 (V_max > V_min)
			self.assertGreater(data.uv0[0, 1], data.uv0[data.stats["vertices"] - 1, 1])
			# 验证 UV1 (rootUV)
			self.assertTrue(np.allclose(data.uv1[:, 0], 0.25))
			self.assertTrue(np.allclose(data.uv1[:, 1], 0.75))
			# 验证 RGBA 顶点色: R 通道根部为 0，发梢为 1；B 通道 = layer_depth (0.4)
			self.assertAlmostEqual(float(data.vertex_colors[0, 0]), 0.0, places=4)
			self.assertAlmostEqual(float(data.vertex_colors[-1, 0]), 1.0, places=4)
			self.assertAlmostEqual(float(data.vertex_colors[0, 2]), 0.4, places=4)

	def test_detect_uv_shells_from_alpha(self):
		# 构造 256x256 合成发片 Alpha 图：4 条发束（第 2 条含 1px 细缝由膨胀粘合）+ 1 个噪点
		alpha = np.zeros((256, 256), dtype=np.float32)
		alpha[10:240, 12:52] = 0.9     # Shell 1 (宽 40)
		alpha[16:236, 76:90] = 0.85    # Shell 2 左半
		alpha[16:236, 92:108] = 0.85   # Shell 2 右半（间隔 2px，dilate_px=2 应合并）
		alpha[20:230, 140:166] = 0.8   # Shell 3 (宽 26)
		alpha[30:220, 200:216] = 0.75  # Shell 4 (宽 16)
		alpha[2:4, 248:250] = 1.0      # 极小噪点，应被过滤

		slots = core.detect_uv_shells_from_alpha(
			alpha,
			alpha_threshold=0.05,
			dilate_px=2,
			min_area_ratio=0.0015,
			padding_px=1.0,
			base_width_cm=2.0,
		)
		self.assertEqual(len(slots), 4)
		# 验证从左到右有序且宽条带 width_hint 大于细条带
		for i in range(len(slots) - 1):
			self.assertLess(slots[i].u_min, slots[i + 1].u_min)
		self.assertGreater(slots[0].width_hint, slots[3].width_hint)
		for sl in slots:
			self.assertGreaterEqual(sl.u_min, 0.0)
			self.assertLessEqual(sl.u_max, 1.0)
			self.assertGreater(sl.v_max, sl.v_min)

	def test_segment_merge_and_density_preserving_randomize(self):
		base = [
			core.UVSlot(name="S1", u_min=0.0, v_min=0.0, u_max=0.2, v_max=1.0),
			core.UVSlot(name="S2", u_min=0.25, v_min=0.0, u_max=0.45, v_max=1.0),
			core.UVSlot(name="S3", u_min=0.55, v_min=0.0, u_max=0.8, v_max=1.0),
		]
		self.assertTrue(core.segment_intersects_rect((0.1, 0.5), (0.35, 0.5), (0.0, 0.0, 0.2, 1.0)))
		self.assertFalse(core.segment_intersects_rect((0.1, 0.5), (0.35, 0.5), (0.55, 0.0, 0.8, 1.0)))

		merged, groups = core.rebuild_merged_uv_slots(base, [{0, 1}])
		self.assertEqual(len(merged), 2)
		self.assertAlmostEqual(merged[0].u_min, 0.0, places=4)
		self.assertAlmostEqual(merged[0].u_max, 0.45, places=4)
		self.assertEqual(groups[0], [0, 1])

		# 保持分布随机化：原分布 2:18 必须严格保留
		src_assign = [0] * 2 + [1] * 18
		shuf = core.randomize_card_uv_assignments(src_assign, [0, 1, 2], preserve_density=True, seed=99)
		self.assertEqual(shuf.count(0), 2)
		self.assertEqual(shuf.count(1), 18)
		self.assertEqual(shuf.count(2), 0)

		uni = core.randomize_card_uv_assignments(src_assign, [0, 1, 2], preserve_density=False, seed=99)
		self.assertEqual(len(uni), 20)
		self.assertTrue(set(uni).issubset({0, 1, 2}))

	def test_external_cards_enrichment_detects_inverted_v_and_extracts_centerlines(self):
		# 两张独立发片网格：Card 0 发根在 v_max=1.0（规范），Card 1 发根在 v_min=0.0（反向）
		verts = np.array([
			# Card 0: Root at y=10 (v=1.0), Tip at y=0 (v=0.0)
			[-0.5, 10.0, 0.0], [0.5, 10.0, 0.0],
			[-0.5, 5.0, 0.0], [0.5, 5.0, 0.0],
			[-0.5, 0.0, 0.0], [0.5, 0.0, 0.0],
			# Card 1: Root at y=10 (v=0.0 -> 反向!), Tip at y=0 (v=1.0)
			[3.5, 10.0, 0.0], [4.5, 10.0, 0.0],
			[3.5, 5.0, 0.0], [4.5, 5.0, 0.0],
			[3.5, 0.0, 0.0], [4.5, 0.0, 0.0],
		], dtype=np.float64)
		poly_counts = np.array([4, 4, 4, 4], dtype=np.int32)
		poly_connects = np.array([
			0, 2, 3, 1,
			2, 4, 5, 3,
			6, 8, 9, 7,
			8, 10, 11, 9,
		], dtype=np.int32)
		uv0 = np.array([
			[0.0, 1.0], [0.4, 1.0], [0.0, 0.5], [0.4, 0.5], [0.0, 0.0], [0.4, 0.0],
			[0.5, 0.0], [0.9, 0.0], [0.5, 0.5], [0.9, 0.5], [0.5, 1.0], [0.9, 1.0],
		], dtype=np.float64)
		# 头皮在 y=10 平面
		scalp_pts = verts.copy()
		scalp_pts[:, 1] = 10.0
		scalp_uvs = np.tile(np.array([[0.3, 0.7]], dtype=np.float64), (len(verts), 1))

		res = core.compute_external_cards_enrichment(
			verts,
			poly_counts,
			poly_connects,
			uv0,
			scalp_closest_points=scalp_pts,
			scalp_closest_uvs=scalp_uvs,
			layer_depth=0.25,
			root_at_top_maya=True,
			uv1_mode="root_point",
			seed=7,
		)
		self.assertEqual(res["stats"]["cards"], 2)
		self.assertEqual(res["inverted_v_shell_indices"], [1])
		self.assertAlmostEqual(res["stats"]["root_top_ratio"], 0.5, places=4)
		# 验证两张卡的物理发根 (y=10) 处 R 通道 (root_to_tip) 均为 0.0，发梢 (y=0) 均为 1.0
		self.assertAlmostEqual(float(res["vertex_colors"][0, 0]), 0.0, places=4)
		self.assertAlmostEqual(float(res["vertex_colors"][4, 0]), 1.0, places=4)
		self.assertAlmostEqual(float(res["vertex_colors"][6, 0]), 0.0, places=4)
		self.assertAlmostEqual(float(res["vertex_colors"][10, 0]), 1.0, places=4)
		self.assertTrue(np.allclose(res["uv1"][:, 0], 0.3))
		self.assertEqual(len(res["centerline_strands"]), 2)
		# 中心线首点在 y=10 附近，末点在 y=0 附近
		self.assertGreater(res["centerline_strands"][0].points[0, 1], res["centerline_strands"][0].points[-1, 1])
		self.assertGreater(res["centerline_strands"][1].points[0, 1], res["centerline_strands"][1].points[-1, 1])

	def test_phase2_single_card_override_and_deterministic_parity(self):
		spec = core.load_spec()
		slots = [core.UVSlot.from_dict(s) for s in spec["default_uv_slots"]]
		strands = [
			core.StrandInput(points=np.array([[float(i) * 2.0, 10.0, 0.0], [float(i) * 2.0, 5.0, 0.4], [float(i) * 2.0, 0.0, 0.2]]))
			for i in range(4)
		]
		cfg = core.CardLayerConfig(name="P2", length_segments=4, profile="v_arc", width_cm=1.5, seed=77)
		full = core.build_cards_mesh_data(strands, cfg, slots)
		vs, ve = full.card_vertex_ranges[2]
		single = core.build_single_card_geometry(strands[2], 2, cfg, slots)
		# 全量构建与单卡局部切片构建必须比特级一致
		self.assertTrue(np.allclose(full.vertices[vs:ve], single["vertices"]))
		self.assertTrue(np.allclose(full.normals[vs:ve], single["normals"]))
		self.assertTrue(np.allclose(full.uv0[vs:ve], single["uv0"]))

		# 施加单卡覆写：宽 2x + 指定槽位 3
		strands[2].overrides = {"width_scale": 2.0, "twist_offset_deg": 45.0, "uv_slot_index": 3, "flip_u": True}
		ov_card = core.build_single_card_geometry(strands[2], 2, cfg, slots)
		orig_w = float(np.linalg.norm(single["vertices"][2] - single["vertices"][0]))
		new_w = float(np.linalg.norm(ov_card["vertices"][2] - ov_card["vertices"][0]))
		self.assertAlmostEqual(new_w / orig_w, 2.0, places=3)
		self.assertEqual(ov_card["slot_index"], 3)
		self.assertGreaterEqual(float(ov_card["uv0"][:, 0].min()), slots[3].u_min - 1e-4)
		self.assertLessEqual(float(ov_card["uv0"][:, 0].max()), slots[3].u_max + 1e-4)

	def test_phase2_fill_collision_and_curve_ops(self):
		g0 = core.StrandInput(
			points=np.array([[0.0, 10.0, 0.0], [0.0, 5.0, 0.0], [0.0, 0.0, 0.0]]),
			overrides={"width_scale": 1.0, "twist_offset_deg": 0.0},
		)
		g1 = core.StrandInput(
			points=np.array([[4.0, 10.0, 0.0], [4.0, 5.0, 0.0], [4.0, 0.0, 0.0]]),
			overrides={"width_scale": 2.0, "twist_offset_deg": 40.0},
		)
		chain = core.interpolate_fill_strands([g0, g1], fill_count=3, mode="chain", blend_overrides=True)
		self.assertEqual(len(chain), 3)
		self.assertAlmostEqual(float(chain[1].points[0, 0]), 2.0, places=4)
		self.assertAlmostEqual(float(chain[1].overrides["width_scale"]), 1.5, places=3)
		self.assertAlmostEqual(float(chain[1].overrides["twist_offset_deg"]), 20.0, places=3)

		g2 = core.StrandInput(points=np.array([[2.0, 10.0, 4.0], [2.0, 5.0, 4.0], [2.0, 0.0, 4.0]]))
		g3 = core.StrandInput(points=np.array([[6.0, 10.0, 4.0], [6.0, 5.0, 4.0], [6.0, 0.0, 4.0]]))
		vol = core.interpolate_fill_strands([g0, g1, g2, g3], fill_count=5, mode="volume", seed=11)
		self.assertEqual(len(vol), 5)

		# 头皮防穿插外推
		pts_in = np.array([[0.0, -1.0, 0.0], [0.0, 0.5, 0.0]], dtype=np.float64)
		cps = np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]], dtype=np.float64)
		cns = np.array([[0.0, 1.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
		pushed = core.project_points_outside_surface(pts_in, cps, cns, offset_cm=0.2)
		self.assertAlmostEqual(float(pushed[0, 1]), 0.2, places=4)
		self.assertAlmostEqual(float(pushed[1, 1]), 0.5, places=4)

		# 延长 / 缩短 / 锁根平滑 / X 镜像 / 最优扭转角
		line = np.array([[1.0, 10.0, 0.0], [1.0, 7.0, 0.0], [1.5, 4.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float64)
		orig_len = float(np.linalg.norm(np.diff(line, axis=0), axis=1).sum())
		ext = core.extend_or_reduce_curve_points(line, factor=0.25)
		red = core.extend_or_reduce_curve_points(line, factor=-0.25)
		self.assertEqual(len(ext), len(line))
		self.assertGreater(float(np.linalg.norm(np.diff(ext, axis=0), axis=1).sum()), orig_len * 1.15)
		self.assertLess(float(np.linalg.norm(np.diff(red, axis=0), axis=1).sum()), orig_len * 0.85)

		sm = core.smooth_curve_points(line, iterations=3, strength=0.6, pin_root_count=2, pin_tip_count=0)
		self.assertTrue(np.allclose(sm[0], line[0]))
		self.assertTrue(np.allclose(sm[1], line[1]))
		self.assertLess(abs(float(sm[2, 0]) - 1.0), abs(float(line[2, 0]) - 1.0))

		mir_pts, mir_ov = core.mirror_curve_points_x(line, {"twist_offset_deg": 25.0, "flip_u": False})
		self.assertAlmostEqual(float(mir_pts[0, 0]), -1.0, places=4)
		self.assertAlmostEqual(float(mir_ov["twist_offset_deg"]), -25.0, places=4)
		self.assertTrue(mir_ov["flip_u"])

		cfg_ori = core.CardLayerConfig(length_segments=4, scalp_normal_blend=0.0, twist_deg=0.0)
		sn = np.tile(np.array([[0.0, 0.0, 1.0]]), (4, 1))
		opt = core.compute_optimal_scalp_twist_offset(line, sn, cfg_ori, base_twist_deg=60.0)
		self.assertAlmostEqual(abs(opt), 60.0, delta=6.0)

	def test_phase3_sculpt_brush_weights_lock_length_and_stroke_resample(self):
		cvs = np.array([
			[0.0, 10.0, 0.0],
			[0.0, 8.0, 0.0],
			[0.0, 6.0, 0.0],
			[0.0, 4.0, 0.0],
			[0.0, 2.0, 0.0],
			[0.0, 0.0, 0.0],
		], dtype=np.float64)
		scr = np.array([
			[100.0, 200.0],
			[100.0, 160.0],
			[100.0, 120.0],
			[100.0, 80.0],
			[100.0, 40.0],
			[100.0, 0.0],
		], dtype=np.float64)
		orig_lens = core.compute_curve_segment_lengths(cvs)
		new_cvs, weights, touched = core.apply_sculpt_brush_stroke(
			cvs,
			scr,
			cursor_xy=(100.0, 120.0),
			radius_px=90.0,
			delta_world=np.array([2.0, 0.0, 0.5]),
			strength=1.0,
			freeze_root_count=1,
			freeze_tip_count=1,
			lock_length=True,
			target_seg_lengths=orig_lens,
		)
		self.assertTrue(touched)
		self.assertAlmostEqual(float(weights[0]), 0.0, places=5)
		self.assertAlmostEqual(float(weights[-1]), 0.0, places=5)
		self.assertGreater(float(weights[2]), 0.99)
		# 发根严格固定，各段弧长严格锁定
		self.assertTrue(np.allclose(new_cvs[0], cvs[0]))
		new_lens = core.compute_curve_segment_lengths(new_cvs)
		self.assertTrue(np.allclose(new_lens, orig_lens, atol=1e-5))
		self.assertGreater(float(new_cvs[2, 0]), 0.5)

		# 头皮直绘轨迹去噪重采样
		raw_stroke = np.array([[0.0, 15.0 - i * 0.4, 0.05 * (i % 2)] for i in range(25)], dtype=np.float64)
		simp = core.simplify_and_resample_stroke(raw_stroke, num_cvs=6, min_step_cm=0.15)
		self.assertIsNotNone(simp)
		self.assertEqual(simp.shape, (6, 3))
		self.assertTrue(np.allclose(simp[0], raw_stroke[0]))
		self.assertTrue(np.allclose(simp[-1], raw_stroke[-1]))

	def test_phase4_tube_braid_custom_dynamic_divs_twist_ramp_and_curvature(self):
		spec = core.load_spec()
		slots = [core.UVSlot.from_dict(s) for s in spec["default_uv_slots"]]
		strand = core.StrandInput(points=np.array([[0.0, 12.0, 0.0], [0.0, 6.0, 0.5], [0.0, 0.0, 0.2]]))

		# 1. Tube 4 边 (5 列含 UV 接缝)
		cfg_tube = core.CardLayerConfig(length_segments=4, profile="tube", tube_sides=4, width_cm=1.0)
		d_tube = core.build_cards_mesh_data([strand], cfg_tube, slots)
		self.assertEqual(d_tube.stats["vertices"], 5 * 5)
		self.assertEqual(d_tube.stats["faces"], 4 * 4)

		# 2. Braid 三股麻花辫
		cfg_braid = core.CardLayerConfig(length_segments=6, profile="braid", braid_turns=3.0, braid_strands=3, width_cm=1.5)
		d_braid = core.build_cards_mesh_data([strand], cfg_braid, slots)
		self.assertGreater(d_braid.stats["faces"], 40)

		# 3. Custom 多元素截面 (Dual_V_Volume: 2 元素 × 3 列)
		dual_v = spec["custom_profile_presets"]["Dual_V_Volume"]["elements"]
		cfg_cust = core.CardLayerConfig(length_segments=4, profile="custom", custom_profile_elements=dual_v)
		d_cust = core.build_cards_mesh_data([strand], cfg_cust, slots)
		self.assertEqual(d_cust.stats["vertices"], 2 * 3 * 5)
		self.assertEqual(d_cust.stats["faces"], 2 * 2 * 4)

		# 4. 动态长度分段：短发少段、长发多段
		short_st = core.StrandInput(points=np.array([[0.0, 4.0, 0.0], [0.0, 0.0, 0.0]]))
		long_st = core.StrandInput(points=np.array([[0.0, 24.0, 0.0], [0.0, 0.0, 0.0]]))
		cfg_dyn = core.CardLayerConfig(dynamic_divisions=True, target_segment_cm=2.0, min_length_segments=2, max_length_segments=14)
		d_dyn = core.build_cards_mesh_data([short_st, long_st], cfg_dyn, slots)
		self.assertEqual(d_dyn.card_length_segments, [2, 12])

		# 5. 曲率防自交校正：急 U 形发夹弯处内侧宽度应被安全内收防折
		ang = np.linspace(0.0, np.pi, 11)
		hairpin = core.StrandInput(points=np.column_stack([np.cos(ang) * 0.8, np.sin(ang) * 0.8, np.zeros_like(ang)]))
		cfg_no_corr = core.CardLayerConfig(length_segments=10, bend_bias=0.0, profile="flat", width_cm=3.0, curvature_correction=False, scalp_normal_blend=0.0)
		cfg_corr = core.CardLayerConfig(length_segments=10, bend_bias=0.0, profile="flat", width_cm=3.0, curvature_correction=True, curvature_strength=0.8, scalp_normal_blend=0.0)
		c_off = core.build_single_card_geometry(hairpin, 0, cfg_no_corr, slots)
		c_on = core.build_single_card_geometry(hairpin, 0, cfg_corr, slots)
		mid_row = 5
		w_off = float(np.linalg.norm(c_off["vertices"][mid_row * 2 + 1] - c_off["vertices"][mid_row * 2]))
		w_on = float(np.linalg.norm(c_on["vertices"][mid_row * 2 + 1] - c_on["vertices"][mid_row * 2]))
		self.assertLess(w_on, w_off)

		# 6. 非线性 Twist Ramp：前半段保持 0 扭转，末段施加 90° 扭转
		straight = np.array([[0.0, 10.0, 0.0], [0.0, 5.0, 0.0], [0.0, 0.0, 0.0]], dtype=np.float64)
		_, n_tr, _ = core.solve_rmf_frames(straight, scalp_blend=0.0, twist_deg=0.0, twist_tip_deg=90.0, twist_ramp=[[0.0, 0.0], [0.5, 0.0], [1.0, 1.0]])
		self.assertGreater(float(np.dot(n_tr[0], n_tr[1])), 0.99)
		self.assertLess(abs(float(np.dot(n_tr[0], n_tr[2]))), 0.1)



	def test_advanced_udim_rotation(self):
		slot = core.UVSlot.from_dict(core.UVSlot(udim=1013, rotation=90).to_dict())
		np.testing.assert_allclose(slot.map_uv(.2, .7), (2.3, 1.2))
		cfg = core.CardLayerConfig(profile="flat", flip_u_prob=0.)
		strand = core.StrandInput(points=np.array([[0., 0., 0.], [1., 1., 0.]]))
		card = core.build_single_card_geometry(strand, 0, cfg, [slot])
		np.testing.assert_allclose(card["uv0"][:2], [[2., 1.], [2., 2.]])
		np.testing.assert_allclose(card["uv1"], .5)

	def test_advanced_shell_uv_solidify_and_spacing(self):
		cfg = core.CardLayerConfig(profile="cross", length_segments=4, shell_slots=[0, 1],
			shell_flips=[False, True], flip_u_prob=0., uv_spacing=[[0., 0.], [.5, .2], [1., 1.]], thickness_cm=.1)
		cfg = core.CardLayerConfig.from_dict(cfg.to_dict())
		slots = [core.UVSlot(u_max=.3), core.UVSlot(u_min=.7)]
		strand = core.StrandInput(points=np.array([[0., 0., 0.], [0., 10., 0.]]))
		card = core.build_single_card_geometry(strand, 0, cfg, slots)
		self.assertEqual(len(card["vertices"]), 40)
		np.testing.assert_allclose(card["uv0"][[0, 4, 20]], [[0., 1.], [0., .8], [1., 1.]])
		edges = {}
		for quad in card["poly_connects"].reshape(-1, 4):
			for i, j in zip(quad, np.roll(quad, -1)):
				edges[i, j] = edges.get((i, j), 0) + 1
		self.assertTrue(all(n == 1 and edges.get((j, i)) == 1 for (i, j), n in edges.items()))
		cfg.uv_spacing = [[0., 0.], [.5, 0.], [1., 1.]]
		with self.assertRaises(ValueError):
			core.build_single_card_geometry(strand, 0, cfg, slots)

	def test_advanced_sculpt_modes(self):
		pts = np.array([[0., 0., 0.], [1., 1., 0.], [0., 2., 0.]])
		for mode in ("smooth", "move", "scale", "extend", "cut"):
			result, _, touched = core.apply_sculpt_brush_stroke(pts, pts[:, :2], (1,1), 20, (.2, 0, 0),
				mode=mode, drag_amount=.1, lock_length=False)
			self.assertTrue(touched)
			np.testing.assert_allclose(pts[0], result[0])
			self.assertFalse(np.allclose(pts, result))
			if mode == "smooth":
				self.assertLess(result[1, 0], 1.)
			if mode == "cut":
				self.assertLess(result[-1, 1], 2.)


class TestZionHairCardMayaIntegration(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		import maya.standalone
		maya.standalone.initialize(name="python")
		import maya.cmds as cmds
		cmds.file(new=True, force=True)

	def setUp(self):
		import maya.cmds as cmds
		cmds.file(new=True, force=True)
		self.tmp_dir = tempfile.mkdtemp(prefix="zion_hc_maya_")
		self.spec = core.load_spec()
		self.slots = [core.UVSlot.from_dict(s) for s in self.spec["default_uv_slots"]]

		# 创建测试头皮球 & 代理头壳
		self.scalp = cmds.polySphere(name="TestScalp", radius=10.0, sx=16, sy=12)[0]
		cmds.move(0.0, 150.0, 0.0, self.scalp)
		self.proxy = cmds.polySphere(name="TestProxyDome", radius=11.0, sx=16, sy=12)[0]
		cmds.move(0.0, 150.0, 0.0, self.proxy)

		# 创建 12 根弯曲发丝 NURBS 曲线
		self.curve_grp = cmds.group(empty=True, name="TestHairCurves")
		for i in range(12):
			ang = (float(i) / 12.0) * 2.0 * np.pi
			rx = np.cos(ang) * 9.8
			rz = np.sin(ang) * 9.8
			pts = [
				(rx, 154.0, rz),
				(rx * 1.1, 149.0, rz * 1.1),
				(rx * 1.15, 143.0, rz * 1.15),
				(rx * 1.1, 137.0, rz * 1.1),
			]
			crv = cmds.curve(d=3, p=pts, name=f"hair_crv_{i:02d}")
			cmds.parent(crv, self.curve_grp)

	def tearDown(self):
		shutil.rmtree(self.tmp_dir, ignore_errors=True)

	def _advanced_setup(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as scene
		src = cmds.listRelatives(self.curve_grp, children=True, fullPath=True)[:3]
		cfg = core.CardLayerConfig(name="Hero", profile="cross")
		result, = scene.create_editable_layers(cfg, self.slots, "nurbsCurve", nodes=src)
		return cfg, result["mesh"], cmds.listRelatives(result["curves_group"], children=True, fullPath=True)

	def test_advanced_curve_warp_and_bake(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardEdit as edit
		obj = cmds.polyCube(w=5, h=.2, d=.2, sx=6, ch=False)[0]
		path = cmds.curve(p=[(0,0,0), (0,4,0), (3,5,0), (6,6,0)], degree=3)
		warped = edit.warp_mesh_copy([obj, path], axis=2)
		static = edit.bake_warp_copy()
		def points(name):
			return np.asarray(cmds.xform(name + ".vtx[*]", q=True, t=True, ws=True)).reshape(-1, 3)
		self.assertFalse(np.allclose(points(obj), points(warped)))
		np.testing.assert_allclose(points(warped), points(static), atol=1e-5)
		cmds.move(2, 0, 0, path, r=True)
		np.testing.assert_allclose(points(warped), points(static) + [2, 0, 0], atol=1e-5)
		self.assertFalse(cmds.listHistory(static, pruneDagObjects=True))

	def test_advanced_reopen_bundle_and_uv(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardEdit as edit, ZionHairCardMaya as scene
		cfg, mesh, guides = self._advanced_setup()
		ctrl = edit.bind_guides(guides[:2])
		scene.randomize_cards_uv_slots([mesh], self.slots, allowed_indices=[4], preserve_density=False)
		cmds.file(rename=os.path.join(self.tmp_dir, "bundle.ma"))
		filepath = cmds.file(save=True, type="mayaAscii", force=True)
		cmds.file(new=True, force=True)
		cmds.file(filepath, open=True, force=True)
		sync = scene.LiveCurveSyncController(lambda: None)
		try:
			self.assertEqual(sync.start(cfg.name), 3)
			cmds.move(1, 0, 0, ctrl + ".cv[2]", relative=True)
			self.assertEqual(sync.consume_dirty_indices(), [0, 1])
			mesh, _ = scene.build_or_rebuild_layer(cfg, scene.load_scene_atlas())
			self.assertEqual(scene._get_card_meta(mesh)["card_slot_indices"], [4, 4, 4])
		finally:
			sync.stop()

	def test_advanced_viewport_ray_and_drag(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as scene
		_, plugin = scene.ensure_phase3_plugins_loaded()
		class View:
			def viewToWorld(self, x, y, origin, direction):
				origin.x, origin.y, origin.z = x, y, 30.
				direction.x, direction.y, direction.z = 0., 0., -1.
				return self

			def getCamera(self):
				return scene._get_dag_path("frontShape")

		hit = plugin._raycast_scalp(View(), 0, 150, self.scalp, offset_cm=0.)
		self.assertIsNotNone(hit)
		np.testing.assert_allclose(hit, [0, 150, 10], atol=1e-4)
		np.testing.assert_allclose(plugin._world_delta_from_screen_drag(View(), hit, 0, 150, 1, 151),
			[1, 1, 0], atol=1e-4)

	def test_advanced_copy_layer(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardEdit as edit, ZionHairCardMaya as scene
		cfg, mesh, guides = self._advanced_setup()
		source, = scene.list_scene_layers()
		copy = edit.duplicate_layer(source, "CopyLayer", self.slots)
		cmds.delete(source["group"])
		new_mesh, stats = scene.build_or_rebuild_layer(copy, self.slots)
		self.assertEqual(stats["cards"], 3)
		self.assertTrue(cmds.objExists(new_mesh))

	def test_advanced_bundle_release_and_restore(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardEdit as edit
		cfg, mesh, guides = self._advanced_setup()
		original = [edit._points(g) for g in guides]
		for restore in (True, False):
			ctrl = edit.bind_guides(guides[:2], count=5)
			for g, pts in zip(guides, original):
				np.testing.assert_allclose(edit._points(g), pts, atol=2e-5)
			cmds.move(2, 0, 0, ctrl, relative=True)
			for i in range(3):
				np.testing.assert_allclose(edit._points(guides[i]), original[i] + [2 if i < 2 else 0, 0, 0], atol=2e-5)
			edit.release_bundle(restore, nodes=[ctrl])
			self.assertFalse(cmds.ls("zionBundle_*"))
			np.testing.assert_allclose(edit._points(guides[0]), original[0] + [0 if restore else 2, 0, 0], atol=2e-5)

	def test_advanced_duplicate_rebuild_random_combine_heal(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardEdit as edit, ZionHairCardMaya as scene
		cfg, mesh, guides = self._advanced_setup()
		copy, = edit.edit_guides("duplicate", self.slots, nodes=[guides[1]])
		verts = np.asarray(cmds.xform(mesh + ".vtx[*]", q=True, ws=True, t=True)).reshape(4, -1, 3)
		np.testing.assert_allclose(verts[1], verts[3], atol=1e-5)
		edit.edit_guides("rebuild", self.slots, nodes=[copy], count=8)
		before = edit._points(copy)
		self.assertEqual(len(before), 8)
		edit.edit_guides("random", self.slots, nodes=[copy], jitter=.15, pin_tip=True)
		np.testing.assert_allclose(edit._points(copy)[[0, -1]], before[[0, -1]])
		self.assertFalse(np.allclose(edit._points(copy), before))
		edit.edit_guides("freeze", self.slots, nodes=[copy])
		self.assertFalse(edit.edit_guides("reverse", self.slots, nodes=[copy]))
		group = edit.extract_guides([copy])
		self.assertTrue(cmds.objExists(group))
		cmds.delete(mesh)
		with self.assertRaises(RuntimeError):
			edit.combine_layers(scene.list_scene_layers())
		edit.heal_layer(cfg.name, self.slots)
		self.assertTrue(cmds.objExists(mesh))
		scene.create_editable_layers(cfg, self.slots, "nurbsCurve", nodes=[group])
		layers = scene.list_scene_layers()
		baked = edit.combine_layers(layers)
		self.assertEqual(cmds.polyEvaluate(baked, face=True), sum(cmds.polyEvaluate(l["mesh"], face=True) for l in layers))

	def test_advanced_contact_and_atlas(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as scene
		cfg, mesh, guides = self._advanced_setup()
		cfg.root_contact = 1.
		cfg.root_embed_cm = 0.
		self.slots[0].name = "CustomAtlasSlot"
		mesh, _ = scene.build_or_rebuild_layer(cfg, self.slots, scalp_mesh=self.scalp)
		self.assertEqual(scene.load_scene_atlas()[0].name, "CustomAtlasSlot")
		self.assertEqual(scene.update_cards_inplace(cfg.name, [0], cfg, self.slots, scalp_mesh=self.scalp), 1)
		fn, _ = scene._get_mesh_fn(self.scalp)
		mesh_fn, _ = scene._get_mesh_fn(mesh)
		for p in mesh_fn.getPoints(scene.om2.MSpace.kWorld)[:2]:
			self.assertLess(p.distanceTo(fn.getClosestPoint(p, scene.om2.MSpace.kWorld)[0]), 1e-4)

	def test_native_guides_keep_order_and_source_after_rebuild(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as mayaio

		cfg = core.CardLayerConfig(name="Native", profile="flat", root_embed_cm=0.0)
		cmds.move(2, 0, 0, self.curve_grp, relative=True)
		sources = cmds.listRelatives(self.curve_grp, children=True, fullPath=True)
		result, = mayaio.create_editable_layers(
			cfg, self.slots, "nurbsCurve", nodes=[self.curve_grp, sources[0]],
		)
		self.assertEqual(result["stats"]["cards"], 12)
		guides = cmds.listRelatives(result["curves_group"], children=True, fullPath=True)
		self.assertEqual(len(guides), len(sources))
		for guide, src in zip(guides, sources):
			np.testing.assert_allclose(cmds.xform(guide + ".cv[*]", q=True, ws=True, t=True),
				cmds.xform(src + ".cv[*]", q=True, ws=True, t=True), atol=1e-5)
		cmds.delete(self.curve_grp)
		mesh, _ = mayaio.build_or_rebuild_layer(cfg, self.slots)
		def points():
			return np.array(cmds.xform(mesh + ".vtx[*]", q=True, ws=True, t=True)).reshape(-1, 3)
		before = points()
		ranges = mayaio._get_card_meta(mesh)["card_vertex_ranges"]
		for guide, (start, end) in zip(guides, ranges):
			np.testing.assert_allclose(before[start:start + 2].mean(axis=0),
				cmds.pointPosition(guide + ".cv[0]", world=True), atol=1e-5)
		cmds.move(2, 0, 0, guides[4], relative=True)
		self.assertEqual(mayaio.update_cards_inplace(cfg.name, [4], cfg, self.slots), 1)
		start, end = ranges[4]
		before[start:end, 0] += 2
		np.testing.assert_allclose(points(), before, atol=1e-5)

	def test_native_mesh_groups_and_safe_repeated_create(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as mayaio

		cfg = core.CardLayerConfig(name="fromMesh", width_cm=2.0, profile="flat", root_embed_cm=0)
		cards = [cmds.polyPlane(w=w, h=8, sx=1, sy=4, axis=(0, 0, 1), ch=False)[0] for w in (1, 3)]
		groups = [cmds.group(card, name=f"Group{i}") for i, card in enumerate(cards)]
		cmds.move(5, 0, 0, groups[1], relative=True)
		results = mayaio.create_editable_layers(cfg, self.slots, "mesh", nodes=groups, separate=True)
		self.assertEqual([r["config"].name for r in results], ["Hair_Group0", "Hair_Group1"])
		for i, r in enumerate(results):
			crv, = cmds.listRelatives(r["curves_group"], children=True, fullPath=True)
			self.assertAlmostEqual(mayaio.get_curve_card_override(crv)["width_scale"], (0.5, 1.5)[i])
			self.assertEqual(r["stats"]["cards"], 1)
			self.assertEqual(cmds.polyUVSet(cards[i], q=True, allUVSets=True), ["map1"])
			self.assertIn("rootUV", cmds.polyUVSet(r["mesh"], q=True, allUVSets=True))
			self.assertEqual(mayaio.apply_override_to_selected_cards({"width_scale": 1.1}, self.slots, nodes=[crv]), 1)
		second, = mayaio.create_editable_layers(
			cfg, self.slots, "mesh", nodes=[groups[0], self.scalp, self.proxy, results[1]["mesh"]],
			separate=True, scalp_mesh=self.scalp, proxy_mesh=self.proxy,
		)
		self.assertEqual(second["config"].name, "Hair_Group0_02")
		self.assertEqual(second["stats"]["cards"], 1)
		self.assertEqual(len(mayaio.list_scene_layers()), 3)
		self.assertTrue(all(cmds.objExists(n) for n in groups + cards))

	def test_native_scene_round_trip_without_original_mesh(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as mayaio

		src = cmds.polyPlane(w=1.5, h=8, sx=1, sy=4, axis=(1, 0, 0), ch=False)[0]
		cfg = core.CardLayerConfig(name="RoundTrip", profile="flat", width_cm=1.5)
		result, = mayaio.create_editable_layers(cfg, self.slots, "mesh", nodes=[src])
		cmds.delete(src)
		mayaio.assign_preview_shader([result["mesh"]])
		cmds.file(rename=os.path.join(self.tmp_dir, "native.ma"))
		path = cmds.file(save=True, type="mayaAscii", force=True)
		cmds.file(new=True, force=True)
		cmds.file(path, open=True, force=True)
		layer, = mayaio.list_scene_layers()
		self.assertFalse(layer["preserve_mesh"])
		mesh, stats = mayaio.build_or_rebuild_layer(layer["config"], self.slots)
		self.assertEqual(stats["cards"], 1)
		self.assertEqual(mayaio._get_mesh_shading_group(mesh), "ZionHairCard_PreviewSG")
		self.assertTrue(mayaio.update_cards_inplace(cfg.name, [0], layer["config"], self.slots))
		lods = mayaio.generate_lod_meshes(lod_presets=self.spec["lod_presets"], uv_slots=self.slots)
		self.assertEqual(set(lods), {"LOD0", "LOD1", "LOD2"})

	def test_native_guide_direction_and_failed_batch(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as mayaio

		cfg = core.CardLayerConfig(name="Editable")
		src = cmds.curve(d=1, p=[(0, 170, 0), (0, 160, 0)])
		closed = cmds.circle(ch=False)[0]
		with self.assertRaises(RuntimeError):
			mayaio.create_editable_layers(cfg, self.slots, "nurbsCurve", nodes=[src, closed], separate=True)
		self.assertFalse(mayaio.list_scene_layers())
		result, = mayaio.create_editable_layers(cfg, self.slots, "nurbsCurve", nodes=[src], scalp_mesh=self.scalp)
		guide, = cmds.listRelatives(result["curves_group"], children=True, fullPath=True)
		self.assertAlmostEqual(cmds.pointPosition(guide + ".cv[0]", world=True)[1], 160.0)
		self.assertAlmostEqual(cmds.pointPosition(src + ".cv[0]", world=True)[1], 170.0)

	def test_full_maya_pipeline_lods_validation_and_dual_fbx_export(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as mayaio

		strands = mayaio.extract_strands_from_maya_selection([self.curve_grp])
		self.assertEqual(len(strands), 12)

		cfg_base = core.CardLayerConfig.from_dict(self.spec["default_layers"][0])
		cfg_fly = core.CardLayerConfig.from_dict(self.spec["default_layers"][3])

		mesh_base, st_base = mayaio.build_or_rebuild_layer(
			cfg_base, self.slots, strands=strands, scalp_mesh=self.scalp, proxy_mesh=self.proxy, proxy_normal_blend=0.85
		)
		mesh_fly, st_fly = mayaio.build_or_rebuild_layer(
			cfg_fly, self.slots, strands=strands, scalp_mesh=self.scalp, proxy_mesh=self.proxy, proxy_normal_blend=0.85
		)
		self.assertTrue(cmds.objExists(mesh_base))
		self.assertGreater(st_base["triangles"], 0)
		self.assertGreater(st_fly["triangles"], 0)

		# 场景层读取与非破坏性无损重建
		layers = mayaio.list_scene_layers()
		self.assertEqual(len(layers), 2)
		_, st_rebuilt = mayaio.build_or_rebuild_layer(
			cfg_base, self.slots, strands=None, scalp_mesh=self.scalp, proxy_mesh=self.proxy, proxy_normal_blend=0.85
		)
		self.assertEqual(st_rebuilt["triangles"], st_base["triangles"])

		# HairGrabber 辅助：选发根顶点 & 重映射 UV 槽位
		picked_roots = mayaio.select_card_roots_or_tips([mesh_base], mode="roots")
		self.assertGreater(len(picked_roots), 0)
		cmds.select(f"{mesh_base}.f[0:3]", replace=True)
		updated_uvs = mayaio.reassign_selected_faces_uv_slot(self.slots[2])
		self.assertGreater(updated_uvs, 0)

		# 生成 LOD0 / LOD1 / LOD2
		lods = mayaio.generate_lod_meshes(
			scalp_mesh=self.scalp,
			proxy_mesh=self.proxy,
			proxy_normal_blend=0.85,
			lod_presets=self.spec["lod_presets"],
			uv_slots=self.slots,
		)
		self.assertIn("LOD0", lods)
		self.assertIn("LOD1", lods)
		self.assertIn("LOD2", lods)
		self.assertGreater(lods["LOD0"]["triangles"], lods["LOD1"]["triangles"])
		self.assertGreater(lods["LOD1"]["triangles"], lods["LOD2"]["triangles"])

		# MetaHuman 规范体检
		report = mayaio.validate_maya_hair_cards([mesh_base, mesh_fly], self.spec, export_mode="both", lod_name="LOD0")
		self.assertTrue(report["passed"], f"MetaHuman 体检未通过: {report['items']}")

		# Option C 双模式 UE5 FBX 导出
		out_fbx = os.path.join(self.tmp_dir, "HeroHair.fbx")
		exported = mayaio.export_ue5_fbx(
			[mesh_base, mesh_fly],
			out_fbx,
			export_mode="both",
			z_up=True,
			lod_meshes=lods,
		)
		self.assertIn("standalone_mesh", exported)
		self.assertIn("groom_cards", exported)
		self.assertTrue(os.path.isfile(exported["standalone_mesh"]))
		self.assertTrue(os.path.isfile(exported["groom_cards"]))
		self.assertGreater(os.path.getsize(exported["standalone_mesh"]), 1000)
		self.assertGreater(os.path.getsize(exported["groom_cards"]), 1000)

	def test_extract_from_synthetic_abc(self):
		import alembic.Abc as abc
		import alembic.AbcGeom as abcg
		import imath
		from Modeling import ZionHairCardMaya as mayaio

		abc_path = os.path.join(self.tmp_dir, "sample_xgen.abc")

		def _write_abc(path):
			ar = abc.OArchive(path, True)
			xf = abcg.OXform(ar.getTop(), "Hair_Grp")
			oc = abcg.OCurves(xf, "Splines")
			sch = oc.getSchema()
			pts = np.array([[0, 10, 0], [0, 5, 0], [0, 0, 0], [2, 10, 0], [2, 5, 0], [2, 0, 0]], dtype=np.float32)
			nv = np.array([3, 3], dtype=np.int32)
			samp = abcg.OCurvesSchemaSample(
				imath.V3fArrayFromBuffer(np.ascontiguousarray(pts)),
				imath.IntArrayFromBuffer(np.ascontiguousarray(nv)),
				abcg.CurveType.kLinear,
				abcg.CurvePeriodicity.kNonPeriodic,
			)
			samp.setBasis(abcg.BasisType.kNoBasis)
			sch.set(samp)

		_write_abc(abc_path)
		strands = mayaio.extract_strands_from_maya_selection(abc_path=abc_path)
		self.assertEqual(len(strands), 2)

	def test_extract_abc_uvs_param_and_group_filter(self):
		import alembic.Abc as abc
		import alembic.AbcGeom as abcg
		import imath
		from Modeling import ZionHairCardMaya as mayaio

		abc_path = os.path.join(self.tmp_dir, "sample_ue_groom.abc")

		def _write_groom_abc(path):
			ar = abc.OArchive(path, True)
			top = ar.getTop()
			for grp_name, u_val in (("Top", 0.25), ("Front", 0.75)):
				oc = abcg.OCurves(top, f"{grp_name}_Curves")
				sch = oc.getSchema()
				pts = np.array([[0, 10, 0], [0, 5, 0], [0, 0, 0]], dtype=np.float32)
				nv = np.array([3], dtype=np.int32)
				samp = abcg.OCurvesSchemaSample(
					imath.V3fArrayFromBuffer(np.ascontiguousarray(pts)),
					imath.IntArrayFromBuffer(np.ascontiguousarray(nv)),
					abcg.CurveType.kLinear,
					abcg.CurvePeriodicity.kNonPeriodic,
				)
				samp.setBasis(abcg.BasisType.kNoBasis)
				uv_arr = imath.V2fArray(1)
				uv_arr[0] = imath.V2f(u_val, 0.6)
				samp.setUVs(abcg.OV2fGeomParamSample(uv_arr, abcg.GeometryScope.kUniformScope))
				arb = sch.getArbGeomParams()
				gp = abcg.OStringGeomParam(arb, "groom_group_name", False, abcg.GeometryScope.kConstantScope, 1)
				garr = imath.StringArray(1)
				garr[0] = grp_name
				gp.set(abcg.OStringGeomParamSample(garr, abcg.GeometryScope.kConstantScope))
				sch.set(samp)

		_write_groom_abc(abc_path)
		front_only = mayaio.extract_strands_from_abc(abc_path, group_filter=["Front"])
		self.assertEqual(len(front_only), 1)
		self.assertEqual(front_only[0].group_name, "Front")
		self.assertAlmostEqual(front_only[0].root_uv[0], 0.75, places=4)
		self.assertAlmostEqual(front_only[0].root_uv[1], 0.60, places=4)

	def test_phase0_external_ingest_auto_flip_lods_and_reverse_handoff(self):
		import maya.api.OpenMaya as om2
		import maya.cmds as cmds
		from Modeling import ZionHairCardAdapters as adapters
		from Modeling import ZionHairCardMaya as mayaio

		# 1. 插件探测在无商业插件环境下必须安全返回结构化字典
		plugs = adapters.detect_installed_plugins()
		self.assertIn("gs_curvetools", plugs)
		self.assertIn("haircard_creator", plugs)

		# 2. 创建模拟外部精修发片：1 张 GS 命名卡片 + 1 张 UV 反向手工卡片
		gs_card = cmds.polyPlane(name="CT_Bangs_curveCard01", width=2.0, height=12.0, sx=2, sy=6, axis=(0, 0, 1))[0]
		cmds.move(0.0, 154.0, 10.2, gs_card)
		cmds.addAttr(gs_card, longName="gs_width", attributeType="double", defaultValue=2.0)

		manual_card = cmds.polyPlane(name="HandSculpt_Strand01", width=1.8, height=12.0, sx=2, sy=6, axis=(0, 0, 1))[0]
		cmds.move(3.0, 154.0, 10.2, manual_card)
		# 故意垂直翻转 manual_card 的 UV0 V 坐标，模拟发根在 V=0 的外部资产
		fn_m, _ = mayaio._get_mesh_fn(manual_card)
		u_m, v_m = fn_m.getUVs("map1")
		fn_m.setUVs(u_m, om2.MFloatArray([1.0 - float(v) for v in v_m]), "map1")
		fn_m.updateSurface()

		# 检查来源分类
		insp = adapters.inspect_scene_external_sources(nodes=[gs_card, manual_card], exclude_meshes=[self.scalp, self.proxy])
		self.assertEqual(len(insp["gs_curvetools"]["meshes"]), 1)
		self.assertEqual(len(insp["manual_meshes"]), 1)

		# 3. 保真接管网格 + 自动修正反向 UV + 提取中心线
		cfg_gs = core.CardLayerConfig(name="Hero_GS_Bangs", role="Base", layer_depth=0.0, length_segments=6)
		res_gs = adapters.ingest_from_external_source(
			cfg_gs,
			source_kind="gs_curvetools",
			mode="preserve_mesh",
			nodes=[gs_card],
			scalp_mesh=self.scalp,
			proxy_mesh=self.proxy,
			proxy_normal_blend=0.85,
			auto_fix_uv_root_top=True,
			extract_curves=True,
		)
		self.assertEqual(res_gs["stats"]["cards"], 1)
		self.assertTrue(cmds.objExists(gs_card))  # 原网格非破坏保留

		cfg_man = core.CardLayerConfig(name="Hero_Manual", role="Mid", layer_depth=0.4, length_segments=6)
		res_man = adapters.ingest_from_external_source(
			cfg_man,
			source_kind="manual_mesh",
			mode="preserve_mesh",
			nodes=[manual_card],
			scalp_mesh=self.scalp,
			proxy_mesh=self.proxy,
			proxy_normal_blend=0.85,
			auto_fix_uv_root_top=True,
			extract_curves=True,
		)
		self.assertEqual(res_man["stats"]["cards"], 1)
		self.assertAlmostEqual(res_man["stats"]["root_top_ratio"], 1.0, places=4)

		# 4. MetaHuman 规范体检应全部通过
		report = mayaio.validate_maya_hair_cards([res_gs["mesh"], res_man["mesh"]], self.spec, export_mode="both", lod_name="LOD0")
		self.assertTrue(report["passed"], f"外部接管发片体检未通过: {report['items']}")

		# 5. 生成多级 LOD（LOD0 保留外部原模，LOD1/LOD2 由提取的中心线降面生成）
		lods = mayaio.generate_lod_meshes(
			scalp_mesh=self.scalp,
			proxy_mesh=self.proxy,
			proxy_normal_blend=0.85,
			lod_presets=self.spec["lod_presets"],
			uv_slots=self.slots,
			preserve_external_lod0=True,
		)
		self.assertIn("LOD0", lods)
		self.assertIn("LOD1", lods)
		self.assertIn("LOD2", lods)
		self.assertGreater(lods["LOD0"]["triangles"], lods["LOD2"]["triangles"])

		# 6. 就地刷新外部层 MetaHuman 通道 & 刷新顶点色
		_, ref_st = mayaio.refresh_external_layer_metahuman_data("Hero_GS_Bangs", cfg_gs, scalp_mesh=self.scalp, proxy_mesh=self.proxy)
		self.assertEqual(ref_st["cards"], 1)
		mayaio.refresh_vertex_colors(res_gs["mesh"], cfg_gs)

		# 7. 反向送出曲线供外部精修
		exp_grp, exp_crvs = adapters.export_layer_curves_for_external("Hero_GS_Bangs", scalp_mesh=self.scalp)
		self.assertTrue(cmds.objExists(exp_grp))
		self.assertEqual(len(exp_crvs), 1)

		# 8. 验证批量导入 HairCardCreator 多集合路径（使用真实 Maya 网格模拟两个 HCC Collection）
		from unittest.mock import patch
		hcc_col_a = cmds.polyPlane(name="HCC_ColA_Card01", width=2.0, height=10.0, sx=2, sy=5, axis=(0, 0, 1))[0]
		cmds.move(-3.0, 154.0, 10.2, hcc_col_a)
		hcc_col_b = cmds.polyPlane(name="HCC_ColB_Card01", width=1.2, height=8.0, sx=2, sy=4, axis=(0, 0, 1))[0]
		cmds.move(5.0, 154.0, 10.2, hcc_col_b)
		mock_cols = [
			{"name": "HCC_Base", "node": "HC_ColA", "meshes": [hcc_col_a], "curves": []},
			{"name": "HCC_Top", "node": "HC_ColB", "meshes": [hcc_col_b], "curves": []},
		]
		with patch.object(adapters, "list_hcc_collections", return_value=mock_cols):
			batch_res = adapters.ingest_all_hcc_collections(
				scalp_mesh=self.scalp,
				proxy_mesh=self.proxy,
				proxy_normal_blend=0.85,
				auto_fix_uv_root_top=True,
			)
		self.assertEqual(len(batch_res), 2)
		self.assertEqual(batch_res[0]["name"], "HCC_Base")
		self.assertEqual(batch_res[1]["name"], "HCC_Top")

	def test_phase0_precise_single_card_curve_select_and_uv_randomize(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as mayaio

		strands = mayaio.extract_strands_from_maya_selection([self.curve_grp])
		cfg = core.CardLayerConfig.from_dict(self.spec["default_layers"][0])
		mesh_path, _ = mayaio.build_or_rebuild_layer(
			cfg, self.slots, strands=strands, scalp_mesh=self.scalp, proxy_mesh=self.proxy
		)
		# 验证标准 Transform 层级：list_scene_layers 必须能准确扫描到 *_Cards 网格
		scene_layers = mayaio.list_scene_layers()
		self.assertEqual(len(scene_layers), 1)
		self.assertEqual(scene_layers[0]["mesh"], mesh_path)
		self.assertTrue(mesh_path.endswith("Base_Dense_Cards"))

		meta = mayaio._get_json_attr(mesh_path, mayaio.CARD_META_ATTR)
		f_start, f_end = meta["card_face_ranges"][3]
		cmds.select(f"{mesh_path}.f[{f_start}]", replace=True)
		picked = mayaio.select_source_curves_from_selection()
		# 精准反选：只应选中第 3 张发片对应的 1 根源曲线
		self.assertEqual(len(picked), 1)
		self.assertIn("0003", picked[0])

		# 保持密度随机化 UV
		updated = mayaio.randomize_cards_uv_slots([mesh_path], self.slots, allowed_indices=[0, 1, 2], preserve_density=True, seed=12)
		self.assertEqual(updated, 12)

	def test_phase2_inplace_hot_update_live_sync_orient_fill_mirror_and_edge(self):
		import maya.api.OpenMaya as om2
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as mayaio

		strands = mayaio.extract_strands_from_maya_selection([self.curve_grp])[:4]
		cfg = core.CardLayerConfig.from_dict(self.spec["default_layers"][0])
		mesh_path, _ = mayaio.build_or_rebuild_layer(
			cfg, self.slots, strands=strands, scalp_mesh=self.scalp, proxy_mesh=self.proxy, proxy_normal_blend=0.0
		)
		meta = mayaio._get_json_attr(mesh_path, mayaio.CARD_META_ATTR)
		v0_s, v0_e = meta["card_vertex_ranges"][0]
		v2_s, v2_e = meta["card_vertex_ranges"][2]

		fn_m, _ = mayaio._get_mesh_fn(mesh_path)
		pts_before = np.array([[p.x, p.y, p.z] for p in fn_m.getPoints(om2.MSpace.kWorld)], dtype=np.float64)

		# 1. 仅选中第 2 张卡的面，应用宽度 2x + UV 槽位 4 的单卡覆写并原地热更新
		f2_s, _ = meta["card_face_ranges"][2]
		cmds.select(f"{mesh_path}.f[{f2_s}]", replace=True)
		upd = mayaio.apply_override_to_selected_cards(
			{"width_scale": 2.0, "uv_slot_index": 4},
			self.slots,
			scalp_mesh=self.scalp,
			proxy_mesh=self.proxy,
			proxy_normal_blend=0.0,
		)
		self.assertEqual(upd, 1)

		pts_after = np.array([[p.x, p.y, p.z] for p in fn_m.getPoints(om2.MSpace.kWorld)], dtype=np.float64)
		# 第 0 张卡顶点必须完全未动，第 2 张卡宽度应变为约 2 倍
		self.assertTrue(np.allclose(pts_before[v0_s:v0_e], pts_after[v0_s:v0_e], atol=1e-5))
		w_before = float(np.linalg.norm(pts_before[v2_s + 2] - pts_before[v2_s]))
		w_after = float(np.linalg.norm(pts_after[v2_s + 2] - pts_after[v2_s]))
		self.assertAlmostEqual(w_after / w_before, 2.0, places=2)

		# 2. LiveCurveSyncController 监听真实视口曲线 CV 移动并原地热更新
		flushed = []
		live = mayaio.LiveCurveSyncController(lambda: flushed.append(True))
		try:
			watched = live.start(cfg.name)
			self.assertEqual(watched, 4)
			layers = mayaio.list_scene_layers()
			cgrp = mayaio._get_layer_curves_group(layers[0]["group"])
			crvs = cmds.listRelatives(cgrp, children=True, fullPath=True)
			cmds.move(0.0, 0.0, 2.5, f"{crvs[1]}.cv[2]", relative=True, worldSpace=True)
			dirty = live.consume_dirty_indices()
			self.assertIn(1, dirty)
			u_cnt = mayaio.update_cards_inplace(cfg.name, dirty, cfg, self.slots, scalp_mesh=self.scalp)
			self.assertEqual(u_cnt, 1)
		finally:
			live.stop()

		# 3. 一键对齐头皮法线
		cmds.select(crvs[2], replace=True)
		ori_cnt = mayaio.orient_selected_cards_to_scalp_normal(self.scalp, self.slots)
		self.assertEqual(ori_cnt, 1)

		# 4. 曲线间插值补片 (Fill + 实时替换更新)
		fill1 = mayaio.fill_cards_between_selected_curves(
			cfg.name, cfg, self.slots, fill_count=3, mode="chain", collide_scalp=True,
			scalp_mesh=self.scalp, proxy_mesh=self.proxy, guide_curves=[crvs[0], crvs[1]]
		)
		self.assertEqual(len(fill1["created_curves"]), 3)
		self.assertEqual(fill1["stats"]["cards"], 7)

		fill2 = mayaio.fill_cards_between_selected_curves(
			cfg.name, cfg, self.slots, fill_count=2, mode="chain", collide_scalp=True,
			scalp_mesh=self.scalp, proxy_mesh=self.proxy, guide_curves=[crvs[0], crvs[1]],
			replace_curves=fill1["created_curves"]
		)
		self.assertEqual(len(fill2["created_curves"]), 2)
		self.assertEqual(fill2["stats"]["cards"], 6)

		# 5. X 轴镜像复制 & 曲线延长/缩短/平滑
		cmds.select(crvs[0], replace=True)
		mir = mayaio.mirror_selected_curves_in_layer(self.slots, scalp_mesh=self.scalp, proxy_mesh=self.proxy)
		self.assertEqual(len(mir), 1)
		self.assertEqual(mayaio.list_scene_layers()[0]["stats"]["cards"], 7)

		cmds.select(mir[0], replace=True)
		self.assertEqual(mayaio.modify_selected_curves_shape("extend", self.slots, factor=0.15, scalp_mesh=self.scalp), 1)
		self.assertEqual(mayaio.modify_selected_curves_shape("reduce", self.slots, factor=0.15, scalp_mesh=self.scalp), 1)
		self.assertEqual(mayaio.modify_selected_curves_shape("smooth", self.slots, pin_root_count=1, scalp_mesh=self.scalp), 1)

		# 6. 多边形边转曲线发片
		strip = cmds.polyPlane(name="EdgeSrcPlane", width=2.0, height=10.0, sx=1, sy=4, axis=(0, 0, 1))[0]
		cmds.move(0.0, 152.0, 10.5, strip)
		cmds.select([f"{strip}.e[1]", f"{strip}.e[4]", f"{strip}.e[7]", f"{strip}.e[10]"], replace=True)
		e_crvs, _, e_stats = mayaio.convert_selected_edges_to_layer_curves(cfg, self.slots, scalp_mesh=self.scalp, proxy_mesh=self.proxy)
		self.assertGreaterEqual(len(e_crvs), 1)
		self.assertGreaterEqual(e_stats["cards"], 8)

	def test_phase3_plugins_xray_overlay_contexts_and_place_commit(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as mayaio

		# 1. 加载两个纯 Python Phase 3 插件并验证节点/上下文注册
		ov_mod, ctx_mod = mayaio.ensure_phase3_plugins_loaded()
		self.assertTrue(cmds.pluginInfo("ZionHairCardOverlay", q=True, loaded=True) or cmds.pluginInfo("ZionHairCardOverlay.py", q=True, loaded=True))
		self.assertTrue(cmds.pluginInfo("ZionHairCardContexts", q=True, loaded=True) or cmds.pluginInfo("ZionHairCardContexts.py", q=True, loaded=True))

		strands = mayaio.extract_strands_from_maya_selection([self.curve_grp])[:4]
		cfg = core.CardLayerConfig.from_dict(self.spec["default_layers"][0])
		mayaio.build_or_rebuild_layer(cfg, self.slots, strands=strands, scalp_mesh=self.scalp, proxy_mesh=self.proxy)

		# 2. 开启 VP2 X-Ray 曲线叠加
		xray_cnt = mayaio.refresh_xray_overlay_for_layer(cfg.name, enabled=True)
		self.assertEqual(xray_cnt, 4)
		self.assertTrue(cmds.objExists(ov_mod.OVERLAY_NODE_NAME))
		self.assertEqual(len(ov_mod.get_overlay_state()["xray_curves"]), 4)

		# 3. 验证三大交互 Context 命令注册与会话切换
		for mode, expected_cmd, expected_ctx in (
			("place", ctx_mod.PLACE_CTX_CMD, ctx_mod.PLACE_CTX_NAME),
			("sculpt", ctx_mod.SCULPT_CTX_CMD, ctx_mod.SCULPT_CTX_NAME),
			("twist_width", ctx_mod.TWIST_CTX_CMD, ctx_mod.TWIST_CTX_NAME),
		):
			self.assertTrue(hasattr(cmds, expected_cmd))
			ctx_name = mayaio.activate_interactive_brush(
				mode, cfg.name, cfg, self.slots, scalp_mesh=self.scalp, proxy_mesh=self.proxy
			)
			self.assertEqual(ctx_name, expected_ctx)
			if not cmds.about(batch=True):
				self.assertTrue(cmds.contextInfo(ctx_name, exists=True))
		# 校验 Context 类本身可安全构造
		self.assertIsNotNone(ctx_mod.ZionHCPlaceContext())
		self.assertIsNotNone(ctx_mod.ZionHCSculptContext())
		self.assertIsNotNone(ctx_mod.ZionHCTwistWidthContext())

		# 4. 模拟头皮直绘笔划提交：应新增第 5 条曲线并重建发片层
		raw_stroke = [(0.0, 158.0, 10.2), (0.0, 154.0, 10.5), (0.0, 149.0, 10.6), (0.0, 144.0, 10.4)]
		new_crv = ctx_mod.commit_placed_stroke_to_layer(raw_stroke)
		self.assertIsNotNone(new_crv)
		self.assertTrue(cmds.objExists(new_crv))
		self.assertEqual(mayaio.list_scene_layers()[0]["stats"]["cards"], 5)

		# 新图层的第一笔必须落到指定层，不能回落到已存在的第一层。
		new_cfg = core.CardLayerConfig(name="NewPaintLayer")
		mayaio.activate_interactive_brush("place", new_cfg.name, new_cfg, self.slots, scalp_mesh=self.scalp)
		ctx_mod.commit_placed_stroke_to_layer(raw_stroke)
		counts = {l["config"].name: l["stats"]["cards"] for l in mayaio.list_scene_layers()}
		self.assertEqual(counts, {cfg.name: 5, new_cfg.name: 1})

		# 5. 清理叠加状态与退出笔刷
		mayaio.refresh_xray_overlay_for_layer(cfg.name, enabled=False)
		self.assertFalse(ov_mod.get_overlay_state()["xray_enabled"])
		mayaio.activate_interactive_brush("select", cfg.name, cfg, self.slots)

	def test_phase4_message_rename_resilience_display_color_mode_and_transparency(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as mayaio

		strands = mayaio.extract_strands_from_maya_selection([self.curve_grp])[:4]
		cfg = core.CardLayerConfig.from_dict(self.spec["default_layers"][0])
		cfg.dynamic_divisions = True
		cfg.target_segment_cm = 3.0
		mesh_path, _ = mayaio.build_or_rebuild_layer(
			cfg, self.slots, strands=strands, scalp_mesh=self.scalp, proxy_mesh=self.proxy
		)

		# 1. Message 绑定自动还原头皮与代理头壳路径
		bound_scalp, bound_proxy = mayaio.get_scene_bound_scalp_and_proxy()
		self.assertTrue(bound_scalp and bound_scalp.endswith(self.scalp))
		self.assertTrue(bound_proxy and bound_proxy.endswith(self.proxy))

		# 2. 即使美术在大纲中重命名了网格与曲线组，Message 连接仍可准确解析并热更新/重建
		layer_info = mayaio.list_scene_layers()[0]
		cgrp = mayaio._get_layer_curves_group(layer_info["group"])
		renamed_mesh = cmds.rename(mesh_path, "ArtistCustom_HairMesh")
		renamed_cgrp = cmds.rename(cgrp, "ArtistCustom_Guides")
		refetched = mayaio.list_scene_layers()[0]
		self.assertTrue(refetched["mesh"].endswith("ArtistCustom_HairMesh"))
		self.assertTrue(mayaio._get_layer_curves_group(refetched["group"]).endswith("ArtistCustom_Guides"))
		# 动态分段层原地热更新也应正常工作
		self.assertEqual(mayaio.update_cards_inplace(cfg.name, [0], cfg, self.slots, scalp_mesh=self.scalp), 1)
		self.assertTrue(cmds.objExists(renamed_mesh))
		self.assertTrue(cmds.objExists(renamed_cgrp))

		# 3. 图层显隐与冻结控制
		self.assertTrue(mayaio.set_layer_display_state(cfg.name, show_cards=False, show_curves=True, frozen=True))
		self.assertFalse(bool(cmds.getAttr(f"{refetched['mesh']}.visibility")))
		self.assertTrue(bool(cmds.getAttr(f"{mayaio._get_layer_curves_group(refetched['group'])}.visibility")))
		self.assertEqual(int(cmds.getAttr(f"{refetched['mesh']}.overrideDisplayType")), 2)

		# 4. 可逆 Layer Color Mode：开启着色 -> 关闭完美还原原预览材质
		mayaio.assign_preview_shader([refetched["mesh"]])
		orig_sg = mayaio._get_mesh_shading_group(refetched["mesh"])
		self.assertEqual(orig_sg, "ZionHairCard_PreviewSG")
		self.assertEqual(mayaio.toggle_layer_color_mode(True), 1)
		self.assertTrue(mayaio._get_mesh_shading_group(refetched["mesh"]).startswith("ZionHC_ColorModeSG_"))
		self.assertEqual(mayaio.toggle_layer_color_mode(False), 1)
		self.assertEqual(mayaio._get_mesh_shading_group(refetched["mesh"]), "ZionHairCard_PreviewSG")

		# 5. 视口透明质量预设
		mode, val = mayaio.set_viewport_transparency_mode("depth_peeling")
		self.assertEqual(mode, "depth_peeling")
		self.assertEqual(val, 5)
		if cmds.objExists("hardwareRenderingGlobals"):
			self.assertEqual(int(cmds.getAttr("hardwareRenderingGlobals.transparencyAlgorithm")), 5)

	def test_legacy_direct_shape_layer_compatibility(self):
		"""兼容旧版本直接把发片 Mesh Shape 挂在图层组下且元数据位于 Shape 上的历史场景（如 PJZ_HairCards_Scene.ma）。"""
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as mayaio

		strands = mayaio.extract_strands_from_maya_selection([self.curve_grp])[:3]
		cfg = core.CardLayerConfig.from_dict(self.spec["default_layers"][0])
		mesh_path, _ = mayaio.build_or_rebuild_layer(
			cfg, self.slots, strands=strands, scalp_mesh=self.scalp, proxy_mesh=self.proxy
		)

		# 模拟旧场景结构：移除 message 连接，将 Shape 直接挂到图层组下并把 zionHairCardMeta 迁到 Shape
		linfo = mayaio.list_scene_layers()[0]
		layer_grp = linfo["group"]
		meta = mayaio._get_card_meta(mesh_path)
		orig_shape = cmds.listRelatives(mesh_path, shapes=True, type="mesh", fullPath=True)[0]
		cmds.parent(orig_shape, layer_grp, shape=True, relative=True)
		cmds.delete(mesh_path)
		if cmds.attributeQuery(mayaio.MSG_ATTR_CARDS, node=layer_grp, exists=True):
			cmds.deleteAttr(f"{layer_grp}.{mayaio.MSG_ATTR_CARDS}")
		legacy_shape = cmds.listRelatives(layer_grp, shapes=True, type="mesh", fullPath=True)[0]
		mayaio._set_json_attr(legacy_shape, mayaio.CARD_META_ATTR, meta)

		# 1. list_scene_layers 应自动识别旧场景图层及正确统计
		legacy_layers = mayaio.list_scene_layers()
		self.assertEqual(len(legacy_layers), 1)
		self.assertEqual(legacy_layers[0]["mesh"], legacy_shape)
		self.assertEqual(legacy_layers[0]["stats"]["cards"], 3)

		# 2. 单卡热更新、显隐隔离、图层着色与校验均应正常工作
		cmds.select(f"{layer_grp}.f[0]", replace=True)
		self.assertEqual(len(mayaio.select_source_curves_from_selection()), 1)
		cmds.select(f"{layer_grp}.f[0]", replace=True)
		self.assertEqual(
			mayaio.apply_override_to_selected_cards(
				{"width_scale": 1.4}, self.slots, scalp_mesh=self.scalp, proxy_mesh=self.proxy
			),
			1,
		)
		self.assertTrue(mayaio.set_layer_display_state(cfg.name, show_cards=False, show_curves=True))
		self.assertFalse(bool(cmds.getAttr(f"{legacy_shape}.visibility")))
		self.assertTrue(bool(cmds.getAttr(f"{mayaio._get_layer_curves_group(layer_grp)}.visibility")))
		self.assertEqual(mayaio.toggle_layer_color_mode(True), 1)
		self.assertEqual(mayaio.toggle_layer_color_mode(False), 1)

		# 3. 重建后应自动迁移为独立 *_Cards 子 Transform，且无遗留直接 Shape
		new_mesh, new_stats = mayaio.build_or_rebuild_layer(
			cfg, self.slots, strands=None, scalp_mesh=self.scalp, proxy_mesh=self.proxy
		)
		self.assertTrue(new_mesh.endswith(f"|{cfg.name}_Cards"))
		self.assertEqual(new_stats["cards"], 3)
		self.assertEqual(cmds.listRelatives(layer_grp, shapes=True, type="mesh") or [], [])


class TestZionHairCardUI(unittest.TestCase):
	def test_advanced_ui_template_and_uv_box(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardTool as tool
		cmds.file(new=True, force=True)
		win = tool.ZionHairCardWindow()
		try:
			for button in tool._HOTKEYS.values():
				if button.startswith("btn_"):
					self.assertTrue(hasattr(win, button))
			win.cmb_templates.setEditText("Braids")
			win.sp_thickness.setValue(.025)
			win.shell_controls[1][0].setValue(3)
			win._shape_template(True)
			canvas = win.uv_canvas
			box = canvas._edit_box("draw", 6, (.6, .6), (.2, .1))
			canvas._finish_box(box, 6)
			self.assertEqual(len(win.uv_slots), 7)
			canvas.restore_edit()
			self.assertEqual(len(win.uv_slots), 6)
			canvas.restore_edit(redo=True)
			self.assertEqual(len(win.uv_slots), 7)
			self.assertEqual(win.uv_slots[-1].v_min, .1)
		finally:
			win.close()
		win = tool.ZionHairCardWindow()
		try:
			self.assertEqual(len(win.uv_slots), 7)
			win._shape_template(False)
			self.assertAlmostEqual(win.sp_thickness.value(), .025)
			self.assertEqual(win.shell_controls[1][0].value(), 3)
		finally:
			win.close()

	def test_native_ui_without_adapter(self):
		import maya.cmds as cmds
		from unittest.mock import patch
		from PySide6 import QtWidgets
		from Modeling import ZionHairCardTool as tool

		cmds.file(new=True, force=True)
		src = cmds.curve(d=1, p=[(0, 0, 0), (0, 6, 0)])
		cmds.select(src, replace=True)
		with patch.dict(sys.modules, {"Modeling.ZionHairCardAdapters": None}), \
				patch.object(QtWidgets.QMessageBox, "warning") as warn:
			win = tool.ZionHairCardWindow()
			try:
				self.assertFalse(win.btn_legacy_import.isChecked())
				win.btn_native_curves.click()
				warn.assert_not_called()
				self.assertTrue(win._live_sync.active)
				self.assertEqual(win.tabs.currentIndex(), 1)
				self.assertEqual(win._live_sync.layer_name, win._current_layer().name)
				guide, = cmds.ls(selection=True, long=True)
				self.assertNotEqual(guide, "|" + src)
				cmds.move(1, 0, 0, guide + ".cv[1]", relative=True)
				self.assertEqual(win._live_sync.consume_dirty_indices(), [0])
				win._assign_uv_slot(3)
				win._on_rebuild_current_from_curves()
				layer, = tool.mayaio.list_scene_layers()
				self.assertEqual(tool.mayaio._get_card_meta(layer["mesh"])["card_slot_indices"], [3])
				cmds.select(src, replace=True)
				win.btn_native_curves.click()
				self.assertEqual(win._current_layer().name, "Base_Dense_02")
				win.lst_layers.setCurrentRow(0)
				self.assertEqual(win._live_sync.layer_name, "Base_Dense")
				warn.assert_not_called()
			finally:
				win.close()

	def test_ui_smoke_and_alpha_uv_workflow(self):
		from PySide6 import QtCore, QtGui, QtWidgets
		from Modeling import ZionHairCardTool as tool

		app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
		win = tool.ZionHairCardWindow(parent=None)
		self.assertTrue(bool(win.windowFlags() & QtCore.Qt.WindowCloseButtonHint))
		self.assertFalse(bool(win.windowFlags() & QtCore.Qt.WindowContextHelpButtonHint))
		self.assertEqual(win.tabs.count(), 4)
		for i in range(4):
			win.tabs.setCurrentIndex(i)
			app.processEvents()

		# 合成 3 束发片 RGBA PNG 测试图，验证端到端 Alpha 自动识别 + 划线合并/重置
		tmp_dir = tempfile.mkdtemp(prefix="zion_hc_ui_")
		try:
			png_path = os.path.join(tmp_dir, "hair_atlas_test.png")
			img = QtGui.QImage(128, 128, QtGui.QImage.Format_RGBA8888)
			img.fill(QtGui.QColor(0, 0, 0, 0))
			painter = QtGui.QPainter(img)
			painter.fillRect(8, 8, 28, 112, QtGui.QColor(180, 140, 100, 255))
			painter.fillRect(50, 8, 28, 112, QtGui.QColor(180, 140, 100, 255))
			painter.fillRect(92, 8, 26, 112, QtGui.QColor(180, 140, 100, 255))
			painter.end()
			self.assertTrue(img.save(png_path))

			win.uv_canvas.load_texture(png_path)
			win._on_detect_uv_shells_from_alpha()
			self.assertEqual(len(win.uv_slots), 3)

			# 划线合并前 2 个壳
			win.uv_canvas._apply_line_merge_or_unmerge((0.15, 0.5), (0.5, 0.5), unmerge=False)
			self.assertEqual(len(win.uv_slots), 2)

			# 重置合并恢复 3 个壳
			win.uv_canvas.reset_merges()
			self.assertEqual(len(win.uv_slots), 3)

			win._on_uv_view_mode("alpha")
			self.assertTrue(win.btn_uv_mode_alpha.isChecked())
			win._on_quick_split_uv(4)
			self.assertEqual(len(win.uv_slots), 4)

			# Phase 2, 3 & 4 UI 冒烟：单卡精修子页签 + 笔刷 + 7 截面 + 双 Ramp + CustomProfileDialog + Color Mode + FillCountPopup
			self.assertEqual(win.sub_tabs_geo.count(), 4)
			self.assertEqual(win.cmb_ov_uv_slot.count(), 5)  # 跟随图层 + 4 个槽位
			self.assertEqual(win.cmb_profile.count(), 7)
			self.assertTrue(hasattr(win, "btn_brush_sculpt"))
			self.assertTrue(hasattr(win, "btn_xray_toggle"))
			self.assertTrue(hasattr(win, "ramp_twist"))
			self.assertTrue(hasattr(win, "btn_color_mode"))
			self.assertTrue(hasattr(win, "btn_dock_workspace"))
			self.assertAlmostEqual(win.sp_brush_radius.value(), 70.0)

			prof_dlg = tool.CustomProfileDialog(None, win.spec_data.get("custom_profile_presets", {}), parent=win)
			prof_dlg._on_load_preset()
			self.assertGreaterEqual(len(prof_dlg.result_elements()), 1)
			prof_dlg.close()
			applied_counts = []
			popup = tool.FillCountPopup(
				3, "chain", True, 0.15,
				apply_callback=lambda c, m, col, off: (applied_counts.append(c), f"{c}")[1],
				cancel_callback=lambda: None,
				parent=win,
			)
			popup.sp_count.setValue(5)
			app.processEvents()
			self.assertIn(5, applied_counts)
			popup._on_confirm()
			app.processEvents()
		finally:
			win.close()
			app.processEvents()
			shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
	from PySide6 import QtWidgets
	_app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
	suite = unittest.TestSuite()
	loader = unittest.defaultTestLoader
	suite.addTests(loader.loadTestsFromTestCase(TestZionHairCardCore))
	suite.addTests(loader.loadTestsFromTestCase(TestZionHairCardMayaIntegration))
	suite.addTests(loader.loadTestsFromTestCase(TestZionHairCardUI))
	result = unittest.TextTestRunner(verbosity=2, stream=sys.stdout).run(suite)
	import maya.standalone
	maya.standalone.uninitialize()
	sys.stdout.flush()
	sys.stderr.flush()
	os._exit(0 if result.wasSuccessful() else 1)
