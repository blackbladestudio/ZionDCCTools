# -*- coding: utf-8 -*-
"""可直接用 mayapy 运行。加 --benchmark 单独测量 NumPy 生成时间，不计 Maya 读写和视口。"""
import os
import sys
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts")))
from Modeling import ZionHairCardCore as core


class TestHairCardBatch(unittest.TestCase):
	def test_original_geometry_and_random_stream(self):
		# 旧版逐卡求值基准，覆盖头皮插值、扭转、纵倾、曲率校正、加权槽位、Flip U、随机色。
		cfg = core.CardLayerConfig(seed=117, profile="v_arc", length_segments=4, width_cm=.8,
								   width_random=.45, twist_random_deg=10., twist_deg=31., twist_tip_deg=-76.,
								   tilt_deg=18., arch_depth=.17, bend_bias=.65, curvature_strength=.6,
								   scalp_normal_blend=.75, uv_slot_indices=[0,1])
		strand = core.StrandInput(points=np.array([[1.,0.,0.],[1.,-1.,2.],[1.2,0.,1.7],[1.,-1.,3.5]]))
		slots = [core.UVSlot(u_max=.2),core.UVSlot(u_min=.5, udim=1012, rotation=90)]
		scalp = [[1.,0.,0.],[1.,0.,.2],[.7,.3,.1]]
		mesh = core.build_single_card_geometry(strand, 247, cfg, slots, scalp)
		samples = [0, 4, 8, 12]
		np.testing.assert_allclose(mesh["vertices"][samples], [
			[1.280238335, -.421106113, -.210553057],
			[1.146558248, -.852637408, 1.750795605],
			[1.199839724, -.474068524, 1.350039507],
			[.953083028, -1.085333876, 3.449752748],
		], atol=1e-6)
		np.testing.assert_allclose(mesh["normals"][samples], [
			[.893175471, .432213801, -.124212756],
			[.907481415, .291958933, -.302055398],
			[.862582865, -.505789037, .011324823],
			[.796685198, -.385081237, -.465838100],
		], atol=1e-6)
		np.testing.assert_allclose(mesh["uv0"][samples], [[1.5, 2.], [1.625, 1.5], [1.75, 1.], [2., 2.]])
		np.testing.assert_allclose(mesh["vertex_colors"][:, 1], .169129685)

	def assert_same_card(self, full, i, partial, j):
		self.assertEqual(full.card_slot_indices[i], partial.card_slot_indices[j])
		self.assertEqual(full.card_length_segments[i], partial.card_length_segments[j])
		a, b = full.card_vertex_ranges[i]
		c, d = partial.card_vertex_ranges[j]
		for attr in ("vertices", "normals", "uv0", "uv1", "vertex_colors"):
			np.testing.assert_allclose(getattr(full, attr)[a:b], getattr(partial, attr)[c:d], atol=1e-10)
		f, g = full.card_face_ranges[i]
		h, k = partial.card_face_ranges[j]
		np.testing.assert_array_equal(full.poly_counts[f:g], partial.poly_counts[h:k])
		np.testing.assert_array_equal(full.poly_connects[4*f:4*g] - a, partial.poly_connects[4*h:4*k] - c)

	def test_sparse_mixed_groups(self):
		rng = np.random.default_rng(42)
		strands, normals, roots, uvs = [], [], [], []
		for i in range(32):
			size = 8 if i % 3 else 22
			override = dict(random_index=777, flip_u=True, uv_slot_index=1) if i % 5 == 0 else {}
			points = rng.normal(size=(size, 3)).cumsum(axis=0)
			strands.append(core.StrandInput(points=points, root_uv=(.01*i, .3), overrides=override))
			normals.append(None if i % 4 == 0 else rng.normal(size=(size, 3)))
			roots.append(rng.random(2) if i % 2 else None)
			uvs.append(rng.random((4, 2)) if i % 3 else None)
		slots = [core.UVSlot(rotation=k*90, udim=1011+k, weight=k+1) for k in range(4)]
		cfg = core.CardLayerConfig(uv1_mode="per_vertex", dynamic_divisions=True, thickness_cm=.04,
								 shell_slots=[-1, 2], shell_flips=[True], root_contact=.8,
								 custom_profile_elements=[[(-.3,.3),(.3,.4)],[(-.3,-.3),(.0,.0),(.2,.0)]])
		indices = [13, 0, 15, 27, 12, 22, 31, 7, 3, 1]

		def project(pos, offset):
			return .5 * pos + offset

		for profile in ("flat", "v_arc", "u_arc", "cross", "braid", "tube", "custom"):
			with self.subTest(profile=profile):
				cfg.profile = profile
				cfg.dynamic_divisions = True
				full = core.build_cards_mesh_data(strands, cfg, slots, normals, roots, uvs, project)
				# 局部刷新沿用已有网格的分段数，不再根据引导线长度估算。
				cfg.dynamic_divisions = False
				cfg.length_segments = 1
				partial = core.build_cards_mesh_data(
					[strands[i] for i in indices], cfg, slots, [normals[i] for i in indices],
					[roots[i] for i in indices], [uvs[i] for i in indices], project,
					card_indices=indices, fixed_length_segments=[full.card_length_segments[i] for i in indices],
				)
				for j, i in enumerate(indices):
					self.assert_same_card(full, i, partial, j)

	def test_large_batch_with_degenerate_curves(self):
		rng = np.random.default_rng(17)
		raw = rng.normal(size=(1030, 6, 3)).cumsum(axis=1)
		raw[0] = raw[0, 0]
		raw[514, 3] = raw[514, 2]
		strands = [core.StrandInput(points=p) for p in raw]
		cfg = core.CardLayerConfig()
		full = core.build_cards_mesh_data(strands, cfg, [])
		self.assertTrue(np.isfinite(full.normals).all())
		for i in (0, 2, 511, 512, 514, 1029):
			one = core.build_cards_mesh_data([strands[i]], cfg, [], card_indices=[i])
			self.assert_same_card(full, i, one, 0)
		# 原始样本缓存不应污染后续几何、槽位或随机值。
		full.vertices.fill(0.)
		full.poly_connects.fill(0)
		cfg.width_cm *= 2.
		again = core.build_cards_mesh_data([strands[i]], cfg, [], card_indices=[i])
		np.testing.assert_array_equal(one.poly_connects, again.poly_connects)
		np.testing.assert_array_equal(one.vertex_colors, again.vertex_colors)
		self.assertFalse(np.allclose(one.vertices, again.vertices))

	def test_sparse_metadata_size(self):
		strand = core.StrandInput(points=np.zeros((2, 3)))
		for key in ("card_indices", "fixed_length_segments"):
			with self.assertRaises(ValueError):
				core.build_cards_mesh_data([strand], core.CardLayerConfig(), [], **{key: [1, 2]})


def benchmark():
	cfg = core.CardLayerConfig()
	slots = [core.UVSlot.from_dict(slot) for slot in core.load_spec()["default_uv_slots"]]
	rng = np.random.default_rng(42)
	t = np.linspace(0., 1., 24)
	points = rng.normal(size=(1000, 1, 3)) + np.stack([2*t*t, -6*t, np.sin(4*t)], axis=1)
	strands = [core.StrandInput(points=p) for p in points]
	normals = core._normalize_rows(rng.normal(size=(24000, 3))).reshape(1000, 24, 3)
	for count, repeats in [(1, 50), (16, 12), (128, 5), (1000, 3)]:
		times = []
		for _ in range(repeats + 1):
			start = time.perf_counter()
			core.build_cards_mesh_data(strands[:count], cfg, slots, normals[:count])
			times.append((time.perf_counter()-start)*1000.)
		print(f"{count:4d} cards    median {np.median(times[1:]):8.3f} ms")


if __name__ == "__main__":
	if "--benchmark" in sys.argv:
		benchmark()
	else:
		unittest.main()
