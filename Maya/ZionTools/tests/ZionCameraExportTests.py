# -*- coding: utf-8 -*-
"""ZionCameraExportCore 单元测试（不依赖 Maya GUI，可直接用 mayapy / Python 运行）。"""
import importlib.util
import os
import unittest

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_CORE_PATH = os.path.normpath(
	os.path.join(_THIS_DIR, "..", "scripts", "Animation", "ZionCameraExportCore.py")
)
_CORE_SPEC = importlib.util.spec_from_file_location("ZionCameraExportCore", _CORE_PATH)
core = importlib.util.module_from_spec(_CORE_SPEC)
_CORE_SPEC.loader.exec_module(core)


class ZionCameraExportCoreTests(unittest.TestCase):
	def test_suggest_output_filename_yongniao_example(self):
		name = core.suggest_output_filename(r"C:\Users\demo\Downloads\AS_Yongniao_Skill_Grab_01.ma", 180.0)
		self.assertEqual(name, "CS_Yongniao_Show_Grab_01_Y180.fbx")

	def test_suggest_output_filename_zero_yaw(self):
		name = core.suggest_output_filename("AS_Yongniao_Skill_Grab_01.ma", 0.0)
		self.assertEqual(name, "CS_Yongniao_Show_Grab_01.fbx")

	def test_suggest_output_filename_other_names(self):
		self.assertEqual(
			core.suggest_output_filename("CS_Boss_Show_Intro_01_Y90.ma", 180.0),
			"CS_Boss_Show_Intro_01_Y180.fbx",
		)
		self.assertEqual(
			core.suggest_output_filename("Boss_Finisher_02.mb", -90.0),
			"CS_Boss_Finisher_02_Y-90.fbx",
		)
		self.assertEqual(
			core.suggest_output_filename("", 180.0),
			"CS_Camera_Y180.fbx",
		)

	def test_update_filename_yaw_suffix(self):
		p = r"E:\Out\CS_Yongniao_Show_Grab_01_Y180.fbx"
		self.assertEqual(
			core.update_filename_yaw_suffix(p, 0.0),
			os.path.join(r"E:\Out", "CS_Yongniao_Show_Grab_01.fbx"),
		)
		self.assertEqual(
			core.update_filename_yaw_suffix(p, -90.0),
			os.path.join(r"E:\Out", "CS_Yongniao_Show_Grab_01_Y-90.fbx"),
		)
		p_no_suffix = r"E:\Out\CS_Yongniao_Show_Grab_01.fbx"
		self.assertEqual(
			core.update_filename_yaw_suffix(p_no_suffix, 180.0),
			os.path.join(r"E:\Out", "CS_Yongniao_Show_Grab_01_Y180.fbx"),
		)

	def test_rank_cameras_prefers_animated_perspective_camera(self):
		candidates = [
			{"path": "|left", "display": "left", "is_startup": False, "is_ortho": True, "is_animated": False},
			{"path": "|persp1", "display": "persp1", "is_startup": False, "is_ortho": False, "is_animated": False},
			{"path": "|camera1", "display": "camera1", "is_startup": False, "is_ortho": False, "is_animated": True},
			{"path": "|back", "display": "back", "is_startup": False, "is_ortho": True, "is_animated": False},
		]
		ranked = core.rank_camera_candidates(candidates)
		self.assertEqual(ranked[0]["display"], "camera1")
		self.assertEqual(ranked[1]["display"], "persp1")

	def test_rank_roots_prefers_human_root_over_monster_root(self):
		candidates = [
			{
				"path": "|SK_YongNiao:root",
				"display": "SK_YongNiao:root",
				"node_type": "joint",
				"is_top_joint": True,
			},
			{
				"path": "|SK_YongNiao:Group|SK_YongNiao:MotionSystem|SK_YongNiao:root_ctrl",
				"display": "SK_YongNiao:root_ctrl",
				"node_type": "transform",
				"is_top_joint": False,
			},
			{
				"path": "|AS_Yongniao_Grab_Success_boy2_Retarget:SK_Male01_block:root",
				"display": "AS_Yongniao_Grab_Success_boy2_Retarget:SK_Male01_block:root",
				"node_type": "joint",
				"is_top_joint": True,
			},
			{
				"path": "|AS_Yongniao_Grab_Success_boy2_Retarget:SK_Male01_block:Group|AS_Yongniao_Grab_Success_boy2_Retarget:SK_Male01_block:MotionSystem|AS_Yongniao_Grab_Success_boy2_Retarget:SK_Male01_block:root_ctrl",
				"display": "AS_Yongniao_Grab_Success_boy2_Retarget:SK_Male01_block:root_ctrl",
				"node_type": "transform",
				"is_top_joint": False,
			},
		]
		ranked = core.rank_root_candidates(candidates)
		self.assertEqual(
			ranked[0]["display"],
			"AS_Yongniao_Grab_Success_boy2_Retarget:SK_Male01_block:root",
		)
		self.assertEqual(
			ranked[1]["display"],
			"AS_Yongniao_Grab_Success_boy2_Retarget:SK_Male01_block:root_ctrl",
		)

	def test_is_internal_rig_path(self):
		self.assertTrue(core.is_internal_rig_path("|SK_YongNiao:Group|SK_YongNiao:FitSkeleton|SK_YongNiao:Root"))
		self.assertFalse(core.is_internal_rig_path("|SK_YongNiao:root"))

	def test_detect_axis_compensation(self):
		# 标准 Maya Y-Up 节点（单位矩阵）不需要补偿
		ident = [
			1, 0, 0, 0,
			0, 1, 0, 0,
			0, 0, 1, 0,
			0, 0, 0, 1,
		]
		self.assertEqual(core.detect_axis_compensation(ident, "y"), (0.0, 0.0, 0.0))

		# Z-Up 节点（root 骨骼 jointOrient=-90,0,0 或 root_ctrl 父级 rootSDK_grp.r=-90,0,0）
		# 无论角色绕世界 Y 转向多少度，局部 +Z 轴都指向世界 +Y (m[9] = 1)
		z_up_yaw37 = [
			0.7986, 0.0, -0.6018, 0.0,
			-0.6018, 0.0, -0.7986, 0.0,
			0.0, 1.0, 0.0, 0.0,
			-37.645, 0.0, 461.682, 1.0,
		]
		self.assertEqual(core.detect_axis_compensation(z_up_yaw37, "y"), (-90.0, 0.0, 0.0))

	def test_normalize_euler_xyz_upright(self):
		rx = [176.985, 201.868, 176.985]
		ry = [0.0, -28.751, 0.0]
		rz = [180.0, 146.314, 180.0]
		nx, ny, nz = core.normalize_euler_xyz_upright(rx, ry, rz, prefer_positive_yaw=True)
		for got, exp in zip(nx, [-3.015, 21.868, -3.015]):
			self.assertAlmostEqual(got, exp, places=6)
		for got, exp in zip(ny, [180.0, 208.751, 180.0]):
			self.assertAlmostEqual(got, exp, places=6)
		for got, exp in zip(nz, [0.0, -33.686, 0.0]):
			self.assertAlmostEqual(got, exp, places=6)

		# 已在正立分支上的曲线保持原值不变
		sx, sy, sz = core.normalize_euler_xyz_upright([-3.015], [180.0], [0.0], prefer_positive_yaw=True)
		self.assertAlmostEqual(sx[0], -3.015, places=6)
		self.assertAlmostEqual(sy[0], 180.0, places=6)
		self.assertAlmostEqual(sz[0], 0.0, places=6)

	def test_validate_config(self):
		valid = core.ExportConfig(
			source_camera="|camera1",
			reference_root="|SK_Male01_block:root",
			output_path=r"C:\Temp\CS_Test_Y180.fbx",
			start_frame=0,
			end_frame=421,
			yaw_offset_deg=180.0,
			focal_length_mode=core.FOCAL_MODE_FIXED,
			focal_length=18.0,
			focus_distance=10000.0,
		)
		self.assertEqual(core.validate_config(valid), [])

		bad = core.ExportConfig(
			source_camera="|camera1",
			reference_root="|camera1",
			output_path=r"C:\Temp\CS_Test.ma",
			start_frame=10,
			end_frame=5,
			focal_length=0.0,
			focus_distance=-1.0,
		)
		errors = core.validate_config(bad)
		self.assertGreaterEqual(len(errors), 5)


if __name__ == "__main__":
	unittest.main()
