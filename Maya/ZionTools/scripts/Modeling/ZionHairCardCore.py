# -*- coding: utf-8 -*-
"""
Zion 插片毛发核心算法引擎（纯 NumPy / 标准库，不依赖 Maya GUI）。

覆盖：
- 规范配置读写 (ZionHairCardSpec.json)
- 发丝过滤、空间去重与 K-Means Clump 聚类
- 曲率自适应重采样 (BendBias)
- RMF 平行传输防翻转标架 + 头皮法线融合
- 7 种截面 (flat / v_arc / u_arc / cross / tube / braid / custom) 批量发片网格生成、曲率防自交校正与动态长度细分
- 单卡级参数覆写、局部单卡切片构建 (支持 60fps 局部热更新)、链式/体积 Fill 插值补片、头皮碰撞外推与曲线精修算法
- 视口雕刻笔刷衰减与锁弧长求解、头皮直绘笔划简化重采样
- Alpha 通道自动 UV Shell 检测、划线合并与密度保持 UV 随机化
- 外部发片网格 (GS CurveTools / HairCardCreator / 手工面片) Shell 拆分、MetaHuman 通道推算与中心线逆向提取
- UE5 MetaHuman UV0 (Root at top) + UV1 (rootUV) + RGBA 顶点色 + LOD 生成与规范校验
"""

from collections import deque
from dataclasses import dataclass, field
import json
import math
import os
import numpy as np

TOOL_VERSION = "1.4.0"

SPEC_PATH = os.path.normpath(
	os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "presets", "ZionHairCardSpec.json")
)


def load_spec(path=None):
	"""读取项目 Hair Card 规范 JSON 配置。"""
	target = path or SPEC_PATH
	with open(target, "r", encoding="utf-8") as f:
		return json.load(f)


def save_spec(spec_data, path=None):
	"""保存项目 Hair Card 规范 JSON 配置。"""
	target = path or SPEC_PATH
	os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
	with open(target, "w", encoding="utf-8") as f:
		json.dump(spec_data, f, ensure_ascii=False, indent="\t")


@dataclass
class UVSlot:
	"""发片图集单个条带槽位定义（Maya UV 空间 [0, 1]）。"""
	name: str = "Slot"
	u_min: float = 0.0
	v_min: float = 0.0
	u_max: float = 1.0
	v_max: float = 1.0
	weight: float = 1.0
	width_hint: float = 1.0

	def to_dict(self):
		return {
			"name": self.name,
			"u_min": float(self.u_min),
			"v_min": float(self.v_min),
			"u_max": float(self.u_max),
			"v_max": float(self.v_max),
			"weight": float(self.weight),
			"width_hint": float(self.width_hint),
		}

	@classmethod
	def from_dict(cls, data):
		return cls(
			name=str(data.get("name", "Slot")),
			u_min=float(data.get("u_min", 0.0)),
			v_min=float(data.get("v_min", 0.0)),
			u_max=float(data.get("u_max", 1.0)),
			v_max=float(data.get("v_max", 1.0)),
			weight=float(data.get("weight", 1.0)),
			width_hint=float(data.get("width_hint", 1.0)),
		)


@dataclass
class StrandInput:
	"""标准化单根输入发丝（支持单卡级覆写字典 overrides）。"""
	points: np.ndarray
	root_uv: tuple = None
	width_hint: float = None
	clump_id: int = 0
	group_name: str = ""
	overrides: dict = None


DEFAULT_CARD_OVERRIDE = {
	"width_scale": 1.0,
	"twist_offset_deg": 0.0,
	"twist_tip_offset_deg": 0.0,
	"tilt_offset_deg": 0.0,
	"arch_scale": 1.0,
	"uv_slot_index": None,
	"flip_u": None,
	"frozen": False,
}


def normalize_card_override(data):
	"""规范化单卡覆写参数字典，安全钳位数值并保留 None 语义（跟随图层）。"""
	out = dict(DEFAULT_CARD_OVERRIDE)
	if not isinstance(data, dict):
		return out
	if data.get("width_scale") is not None:
		out["width_scale"] = max(0.05, min(5.0, float(data["width_scale"])))
	if data.get("twist_offset_deg") is not None:
		out["twist_offset_deg"] = max(-360.0, min(360.0, float(data["twist_offset_deg"])))
	if data.get("twist_tip_offset_deg") is not None:
		out["twist_tip_offset_deg"] = max(-360.0, min(360.0, float(data["twist_tip_offset_deg"])))
	if data.get("tilt_offset_deg") is not None:
		out["tilt_offset_deg"] = max(-80.0, min(80.0, float(data["tilt_offset_deg"])))
	if data.get("arch_scale") is not None:
		out["arch_scale"] = max(0.0, min(5.0, float(data["arch_scale"])))
	uv_idx = data.get("uv_slot_index")
	if uv_idx is not None and int(uv_idx) >= 0:
		out["uv_slot_index"] = int(uv_idx)
	else:
		out["uv_slot_index"] = None
	flip_u = data.get("flip_u")
	out["flip_u"] = None if flip_u is None else bool(flip_u)
	out["frozen"] = bool(data.get("frozen", False))
	return out


@dataclass
class CardLayerConfig:
	"""单个发片层的完整生成配置（支持 JSON 序列化挂接在 Maya 节点上）。"""
	name: str = "Base_Dense"
	role: str = "Base"
	layer_depth: float = 0.0
	sample_ratio: float = 1.0
	max_strands: int = 1200
	min_root_spacing_cm: float = 0.0
	enable_clumping: bool = False
	clump_count: int = 64
	length_segments: int = 8
	bend_bias: float = 0.65
	profile: str = "v_arc"
	arch_depth: float = 0.15
	width_cm: float = 1.5
	width_ramp: list = field(default_factory=lambda: [[0.0, 1.0], [0.5, 0.9], [1.0, 0.2]])
	width_random: float = 0.15
	root_embed_cm: float = 0.1
	scalp_normal_blend: float = 0.8
	twist_deg: float = 0.0
	twist_tip_deg: float = 0.0
	twist_random_deg: float = 10.0
	tilt_deg: float = 0.0
	uv_assign_mode: str = "weighted_random"
	uv_slot_indices: list = field(default_factory=lambda: [0, 1])
	flip_u_prob: float = 0.5
	root_at_top_maya: bool = True
	uv1_mode: str = "root_point"
	vertex_color_map: dict = field(default_factory=lambda: {
		"r": "root_to_tip",
		"g": "random_card_id",
		"b": "layer_depth",
		"a": "mobility",
	})
	seed: int = 101
	source_kind: str = "procedural"
	# Phase 4 扩展参数（均带向后兼容默认值）
	twist_ramp: list = field(default_factory=lambda: [[0.0, 0.0], [1.0, 1.0]])
	curvature_correction: bool = True
	curvature_strength: float = 0.65
	dynamic_divisions: bool = False
	target_segment_cm: float = 2.0
	min_length_segments: int = 2
	max_length_segments: int = 16
	tube_sides: int = 4
	braid_turns: float = 3.0
	braid_strands: int = 3
	custom_profile_elements: list = field(default_factory=lambda: [
		[[-0.5, 0.0, 0.0], [-0.25, 0.16, 0.25], [0.0, 0.03, 0.5], [0.25, 0.16, 0.75], [0.5, 0.0, 1.0]]
	])

	def to_dict(self):
		return {
			"name": self.name,
			"role": self.role,
			"layer_depth": float(self.layer_depth),
			"sample_ratio": float(self.sample_ratio),
			"max_strands": int(self.max_strands),
			"min_root_spacing_cm": float(self.min_root_spacing_cm),
			"enable_clumping": bool(self.enable_clumping),
			"clump_count": int(self.clump_count),
			"length_segments": int(self.length_segments),
			"bend_bias": float(self.bend_bias),
			"profile": str(self.profile),
			"arch_depth": float(self.arch_depth),
			"width_cm": float(self.width_cm),
			"width_ramp": [[float(t), float(v)] for t, v in self.width_ramp],
			"width_random": float(self.width_random),
			"root_embed_cm": float(self.root_embed_cm),
			"scalp_normal_blend": float(self.scalp_normal_blend),
			"twist_deg": float(self.twist_deg),
			"twist_tip_deg": float(self.twist_tip_deg),
			"twist_random_deg": float(self.twist_random_deg),
			"tilt_deg": float(self.tilt_deg),
			"uv_assign_mode": str(self.uv_assign_mode),
			"uv_slot_indices": [int(i) for i in self.uv_slot_indices],
			"flip_u_prob": float(self.flip_u_prob),
			"root_at_top_maya": bool(self.root_at_top_maya),
			"uv1_mode": str(self.uv1_mode),
			"vertex_color_map": dict(self.vertex_color_map),
			"seed": int(self.seed),
			"source_kind": str(self.source_kind),
			"twist_ramp": [[float(t), float(v)] for t, v in self.twist_ramp],
			"curvature_correction": bool(self.curvature_correction),
			"curvature_strength": float(self.curvature_strength),
			"dynamic_divisions": bool(self.dynamic_divisions),
			"target_segment_cm": float(self.target_segment_cm),
			"min_length_segments": int(self.min_length_segments),
			"max_length_segments": int(self.max_length_segments),
			"tube_sides": int(self.tube_sides),
			"braid_turns": float(self.braid_turns),
			"braid_strands": int(self.braid_strands),
			"custom_profile_elements": [
				[[float(p[0]), float(p[1]), float(p[2])] for p in elem]
				for elem in (self.custom_profile_elements or [])
			],
		}

	@classmethod
	def from_dict(cls, data):
		default = cls()
		return cls(
			name=str(data.get("name", default.name)),
			role=str(data.get("role", default.role)),
			layer_depth=float(data.get("layer_depth", default.layer_depth)),
			sample_ratio=float(data.get("sample_ratio", default.sample_ratio)),
			max_strands=int(data.get("max_strands", default.max_strands)),
			min_root_spacing_cm=float(data.get("min_root_spacing_cm", default.min_root_spacing_cm)),
			enable_clumping=bool(data.get("enable_clumping", default.enable_clumping)),
			clump_count=int(data.get("clump_count", default.clump_count)),
			length_segments=int(data.get("length_segments", default.length_segments)),
			bend_bias=float(data.get("bend_bias", default.bend_bias)),
			profile=str(data.get("profile", default.profile)),
			arch_depth=float(data.get("arch_depth", default.arch_depth)),
			width_cm=float(data.get("width_cm", default.width_cm)),
			width_ramp=list(data.get("width_ramp", default.width_ramp)),
			width_random=float(data.get("width_random", default.width_random)),
			root_embed_cm=float(data.get("root_embed_cm", default.root_embed_cm)),
			scalp_normal_blend=float(data.get("scalp_normal_blend", default.scalp_normal_blend)),
			twist_deg=float(data.get("twist_deg", default.twist_deg)),
			twist_tip_deg=float(data.get("twist_tip_deg", default.twist_tip_deg)),
			twist_random_deg=float(data.get("twist_random_deg", default.twist_random_deg)),
			tilt_deg=float(data.get("tilt_deg", default.tilt_deg)),
			uv_assign_mode=str(data.get("uv_assign_mode", default.uv_assign_mode)),
			uv_slot_indices=list(data.get("uv_slot_indices", default.uv_slot_indices)),
			flip_u_prob=float(data.get("flip_u_prob", default.flip_u_prob)),
			root_at_top_maya=bool(data.get("root_at_top_maya", default.root_at_top_maya)),
			uv1_mode=str(data.get("uv1_mode", default.uv1_mode)),
			vertex_color_map=dict(data.get("vertex_color_map", default.vertex_color_map)),
			seed=int(data.get("seed", default.seed)),
			source_kind=str(data.get("source_kind", default.source_kind)),
			twist_ramp=list(data.get("twist_ramp", default.twist_ramp)),
			curvature_correction=bool(data.get("curvature_correction", default.curvature_correction)),
			curvature_strength=float(data.get("curvature_strength", default.curvature_strength)),
			dynamic_divisions=bool(data.get("dynamic_divisions", default.dynamic_divisions)),
			target_segment_cm=float(data.get("target_segment_cm", default.target_segment_cm)),
			min_length_segments=int(data.get("min_length_segments", default.min_length_segments)),
			max_length_segments=int(data.get("max_length_segments", default.max_length_segments)),
			tube_sides=int(data.get("tube_sides", default.tube_sides)),
			braid_turns=float(data.get("braid_turns", default.braid_turns)),
			braid_strands=int(data.get("braid_strands", default.braid_strands)),
			custom_profile_elements=list(data.get("custom_profile_elements", default.custom_profile_elements)),
		)


@dataclass
class CardMeshData:
	"""批量发片网格数据容器（可直接喂给 OpenMaya MFnMesh.create）。"""
	vertices: np.ndarray
	poly_counts: np.ndarray
	poly_connects: np.ndarray
	normals: np.ndarray
	uv0: np.ndarray
	uv1: np.ndarray
	vertex_colors: np.ndarray
	card_vertex_ranges: list = field(default_factory=list)
	card_face_ranges: list = field(default_factory=list)
	card_slot_indices: list = field(default_factory=list)
	card_length_segments: list = field(default_factory=list)
	stats: dict = field(default_factory=dict)


def _normalize(v, fallback=None):
	"""安全单位化单向量。"""
	norm = float(np.linalg.norm(v))
	if norm > 1e-8:
		return v / norm
	if fallback is not None:
		return np.array(fallback, dtype=np.float64)
	return np.array([0.0, 1.0, 0.0], dtype=np.float64)


def _normalize_rows(arr, fallback=(0.0, 1.0, 0.0)):
	"""按行批量单位化向量数组。"""
	norms = np.linalg.norm(arr, axis=1, keepdims=True)
	out = np.empty_like(arr, dtype=np.float64)
	valid = norms[:, 0] > 1e-8
	out[valid] = arr[valid] / norms[valid]
	if not np.all(valid):
		fb = np.array(fallback, dtype=np.float64)
		out[~valid] = fb
	return out


def filter_and_thin_strands(strands, sample_ratio=1.0, max_strands=2000, min_root_spacing_cm=0.0, seed=42):
	"""过滤退化发丝，按空间发根最小间距去重并随机抽稀至目标上限。"""
	valid = []
	for st in strands:
		pts = np.asarray(st.points, dtype=np.float64)
		if pts.ndim != 2 or pts.shape[0] < 2 or pts.shape[1] != 3:
			continue
		if np.isnan(pts).any() or np.isinf(pts).any():
			continue
		arc = float(np.linalg.norm(np.diff(pts, axis=0), axis=1).sum())
		if arc < 1e-4:
			continue
		valid.append(StrandInput(
			points=pts,
			root_uv=st.root_uv,
			width_hint=st.width_hint,
			clump_id=st.clump_id,
			group_name=st.group_name,
			overrides=dict(st.overrides) if isinstance(st.overrides, dict) else None,
		))

	if not valid:
		return []

	rng = np.random.default_rng(int(seed))
	order = rng.permutation(len(valid))
	ordered = [valid[int(idx)] for idx in order]

	if min_root_spacing_cm > 1e-6:
		cell_size = float(min_root_spacing_cm)
		min_dist_sq = cell_size * cell_size
		grid = {}
		kept = []
		for st in ordered:
			root = st.points[0]
			gx = int(math.floor(root[0] / cell_size))
			gy = int(math.floor(root[1] / cell_size))
			gz = int(math.floor(root[2] / cell_size))
			too_close = False
			for dx in (-1, 0, 1):
				for dy in (-1, 0, 1):
					for dz in (-1, 0, 1):
						bucket = grid.get((gx + dx, gy + dy, gz + dz))
						if not bucket:
							continue
						for existing_root in bucket:
							diff = root - existing_root
							if float(np.dot(diff, diff)) < min_dist_sq:
								too_close = True
								break
						if too_close:
							break
					if too_close:
						break
				if too_close:
					break
			if not too_close:
				grid.setdefault((gx, gy, gz), []).append(root)
				kept.append(st)
		ordered = kept

	ratio = max(0.0, min(1.0, float(sample_ratio)))
	target_count = int(math.ceil(len(ordered) * ratio)) if ratio > 0.0 else 0
	if max_strands is not None and int(max_strands) > 0:
		target_count = min(target_count, int(max_strands))
	if target_count <= 0:
		return []
	return ordered[:target_count]


def _resample_uniform(points, count):
	"""等弧长重采样为固定点数，保留首尾端点。"""
	pts = np.asarray(points, dtype=np.float64)
	if len(pts) == count:
		return pts.copy()
	diffs = np.diff(pts, axis=0)
	seg_lens = np.linalg.norm(diffs, axis=1)
	cum = np.concatenate(([0.0], np.cumsum(seg_lens)))
	total = float(cum[-1])
	if total < 1e-8:
		return np.repeat(pts[:1], count, axis=0)
	s_targets = np.linspace(0.0, total, count)
	out = np.empty((count, 3), dtype=np.float64)
	for axis in range(3):
		out[:, axis] = np.interp(s_targets, cum, pts[:, axis])
	out[0] = pts[0]
	out[-1] = pts[-1]
	return out


def cluster_strands_to_clumps(strands, clump_count, seed=42, max_iter=15):
	"""将密集发丝通过 15D K-Means++ 聚类合并为代表性发束中心线，并估算簇宽。"""
	if not strands:
		return []
	k = max(1, min(int(clump_count), len(strands)))
	if k >= len(strands):
		return list(strands)

	n = len(strands)
	# 采样 5 个特征点 (root, 0.25, 0.5, 0.75, tip) -> 15 维特征
	features = np.empty((n, 15), dtype=np.float64)
	resampled = np.empty((n, 8, 3), dtype=np.float64)
	for i, st in enumerate(strands):
		r5 = _resample_uniform(st.points, 5)
		features[i] = r5.reshape(-1)
		resampled[i] = _resample_uniform(st.points, 8)

	rng = np.random.default_rng(int(seed))
	centers = np.empty((k, 15), dtype=np.float64)
	first_idx = int(rng.integers(0, n))
	centers[0] = features[first_idx]
	dist_sq = np.sum((features - centers[0]) ** 2, axis=1)
	for c_idx in range(1, k):
		total = float(dist_sq.sum())
		if total <= 1e-12:
			pick = int(rng.integers(0, n))
		else:
			probs = dist_sq / total
			pick = int(rng.choice(n, p=probs))
		centers[c_idx] = features[pick]
		new_d2 = np.sum((features - centers[c_idx]) ** 2, axis=1)
		dist_sq = np.minimum(dist_sq, new_d2)

	labels = np.zeros(n, dtype=np.int32)
	for _ in range(int(max_iter)):
		# [n, k] squared Euclidean distance
		d2 = np.sum((features[:, None, :] - centers[None, :, :]) ** 2, axis=2)
		new_labels = np.argmin(d2, axis=1)
		if np.array_equal(new_labels, labels):
			break
		labels = new_labels
		for c_idx in range(k):
			mask = labels == c_idx
			if np.any(mask):
				centers[c_idx] = features[mask].mean(axis=0)
			else:
				centers[c_idx] = features[int(rng.integers(0, n))]

	clumps = []
	for c_idx in range(k):
		mask = labels == c_idx
		if not np.any(mask):
			continue
		member_indices = np.where(mask)[0]
		center_pts = resampled[member_indices].mean(axis=0)

		# 估算簇的横向覆盖直径作为参考宽度
		if len(member_indices) > 1:
			mid_pts = resampled[member_indices, 4, :]
			spread = float(np.linalg.norm(mid_pts - mid_pts.mean(axis=0), axis=1).mean())
			width_hint = max(0.3, min(8.0, spread * 2.2))
		else:
			width_hint = strands[int(member_indices[0])].width_hint

		ruvs = [strands[int(idx)].root_uv for idx in member_indices if strands[int(idx)].root_uv is not None]
		avg_ruv = None
		if ruvs:
			arr_ruv = np.asarray(ruvs, dtype=np.float64)
			avg_ruv = (float(arr_ruv[:, 0].mean()), float(arr_ruv[:, 1].mean()))

		clumps.append(StrandInput(
			points=center_pts,
			root_uv=avg_ruv,
			width_hint=width_hint,
			clump_id=c_idx,
			group_name=strands[int(member_indices[0])].group_name,
		))
	return clumps


def resample_curve_curvature_adaptive(points, num_segments, bend_bias=0.65):
	"""
	按曲率自适应重采样为 num_segments 段（共 num_segments + 1 个点）。
	bend_bias=0 为纯等弧长均匀分段；bend_bias 越大，转折高曲率区域分段越密集。
	"""
	pts = np.asarray(points, dtype=np.float64)
	seg_count = max(1, int(num_segments))
	target_pts = seg_count + 1
	if len(pts) < 2:
		return np.repeat(pts[:1], target_pts, axis=0)

	# 先对过稀疏曲线做一次细分，确保离散曲率能正确采样
	if len(pts) < max(target_pts * 2, 16):
		pts = _resample_uniform(pts, max(target_pts * 2, 16))

	diffs = np.diff(pts, axis=0)
	seg_lens = np.linalg.norm(diffs, axis=1)
	cum_s = np.concatenate(([0.0], np.cumsum(seg_lens)))
	total_len = float(cum_s[-1])
	if total_len < 1e-8:
		return np.repeat(pts[:1], target_pts, axis=0)

	alpha = max(0.0, min(0.95, float(bend_bias)))
	if alpha <= 1e-5 or len(pts) < 3:
		return _resample_uniform(pts, target_pts)

	# 计算各段方向与顶点离散转角曲率
	dirs = _normalize_rows(diffs, fallback=(0.0, -1.0, 0.0))
	dots = np.clip(np.sum(dirs[:-1] * dirs[1:], axis=1), -1.0, 1.0)
	angles = np.arccos(dots)  # len = len(pts) - 2

	vert_curv = np.zeros(len(pts), dtype=np.float64)
	vert_curv[1:-1] = angles
	vert_curv[0] = angles[0] * 0.5
	vert_curv[-1] = angles[-1] * 0.5

	seg_curv = 0.5 * (vert_curv[:-1] + vert_curv[1:])
	max_c = float(seg_curv.max())
	if max_c > 1e-6:
		norm_curv = seg_curv / max_c
	else:
		norm_curv = np.zeros_like(seg_curv)

	# 局部密度函数：(1 - alpha) * 均匀密度 + alpha * 归一化曲率密度
	local_density = (1.0 - alpha) + alpha * (norm_curv * 4.0)
	seg_weights = seg_lens * local_density
	cum_w = np.concatenate(([0.0], np.cumsum(seg_weights)))
	total_w = float(cum_w[-1])
	if total_w < 1e-8:
		return _resample_uniform(pts, target_pts)

	w_targets = np.linspace(0.0, total_w, target_pts)
	s_targets = np.interp(w_targets, cum_w, cum_s)

	out = np.empty((target_pts, 3), dtype=np.float64)
	for axis in range(3):
		out[:, axis] = np.interp(s_targets, cum_s, pts[:, axis])
	out[0] = pts[0]
	out[-1] = pts[-1]
	return out


def evaluate_ramp(ramp_points, t_values):
	"""求值 1D Ramp 控制曲线 [(t, value), ...]。"""
	t_arr = np.asarray(t_values, dtype=np.float64)
	if not ramp_points:
		return np.ones_like(t_arr, dtype=np.float64)
	pts = sorted([(float(p[0]), float(p[1])) for p in ramp_points], key=lambda x: x[0])
	xs = np.array([p[0] for p in pts], dtype=np.float64)
	ys = np.array([p[1] for p in pts], dtype=np.float64)
	return np.interp(np.clip(t_arr, 0.0, 1.0), xs, ys)


def _rodrigues_rotate(vec, axis, angle):
	"""绕单位轴旋转向量。"""
	if abs(angle) < 1e-8:
		return vec
	c = math.cos(angle)
	s = math.sin(angle)
	return vec * c + np.cross(axis, vec) * s + axis * (float(np.dot(axis, vec)) * (1.0 - c))


def solve_rmf_frames(points, scalp_normals=None, scalp_blend=0.75, twist_deg=0.0, twist_tip_deg=0.0, tilt_deg=0.0, twist_ramp=None):
	"""
	平行传输防翻转标架 (Rotation Minimizing Frame) + 头皮法线权重融合。
	返回 (T, N, B)：T 为沿发丝切向，N 为面片正面法线，B 为发片横向宽度轴。
	"""
	pts = np.asarray(points, dtype=np.float64)
	m = len(pts)
	tangents = np.empty((m, 3), dtype=np.float64)
	if m == 2:
		d = _normalize(pts[1] - pts[0], fallback=(0.0, -1.0, 0.0))
		tangents[0] = d
		tangents[1] = d
	else:
		tangents[0] = _normalize(pts[1] - pts[0], fallback=(0.0, -1.0, 0.0))
		for i in range(1, m - 1):
			tangents[i] = _normalize(pts[i + 1] - pts[i - 1], fallback=tangents[i - 1])
		tangents[-1] = _normalize(pts[-1] - pts[-2], fallback=tangents[-2])

	# 确定根部初始法线 N0
	if scalp_normals is not None and len(scalp_normals) == m:
		n0_cand = np.asarray(scalp_normals[0], dtype=np.float64)
	else:
		# 选取与 T0 最不平行的坐标轴作为参考法线
		t0 = tangents[0]
		ref_axes = (
			np.array([0.0, 1.0, 0.0]),
			np.array([0.0, 0.0, 1.0]),
			np.array([1.0, 0.0, 0.0]),
		)
		n0_cand = min(ref_axes, key=lambda ax: abs(float(np.dot(ax, t0))))

	n0 = n0_cand - tangents[0] * float(np.dot(n0_cand, tangents[0]))
	if float(np.linalg.norm(n0)) < 1e-6:
		for ax in (np.array([0.0, 0.0, 1.0]), np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])):
			cand = ax - tangents[0] * float(np.dot(ax, tangents[0]))
			if float(np.linalg.norm(cand)) >= 1e-6:
				n0 = cand
				break
	n0 = _normalize(n0)

	normals = np.empty((m, 3), dtype=np.float64)
	normals[0] = n0

	# RMF 平行传输递推
	for i in range(1, m):
		t_prev = tangents[i - 1]
		t_cur = tangents[i]
		cross_t = np.cross(t_prev, t_cur)
		sin_a = float(np.linalg.norm(cross_t))
		if sin_a > 1e-7:
			axis = cross_t / sin_a
			cos_a = max(-1.0, min(1.0, float(np.dot(t_prev, t_cur))))
			angle = math.atan2(sin_a, cos_a)
			n_rmf = _rodrigues_rotate(normals[i - 1], axis, angle)
		else:
			n_rmf = normals[i - 1].copy()

		# 正交化防浮点漂移
		n_rmf = n_rmf - t_cur * float(np.dot(n_rmf, t_cur))
		n_rmf = _normalize(n_rmf, fallback=normals[i - 1])

		# 与头皮最近法线融合
		w = max(0.0, min(1.0, float(scalp_blend)))
		if scalp_normals is not None and len(scalp_normals) == m and w > 1e-5:
			sn = np.asarray(scalp_normals[i], dtype=np.float64)
			sn_proj = sn - t_cur * float(np.dot(sn, t_cur))
			if float(np.linalg.norm(sn_proj)) > 1e-6:
				sn_proj = _normalize(sn_proj)
				# 避免与当前法线反平行导致插值抵消
				if float(np.dot(n_rmf, sn_proj)) < -0.95:
					blended = n_rmf
				else:
					blended = _normalize((1.0 - w) * n_rmf + w * sn_proj, fallback=n_rmf)
				n_rmf = blended

		normals[i] = n_rmf

	# 施加扭转 (Twist + 可选 Twist Ramp) 与纵倾 (Tilt)
	t_params = np.linspace(0.0, 1.0, m)
	twist_curve = evaluate_ramp(twist_ramp, t_params) if twist_ramp else t_params
	binormals = np.empty((m, 3), dtype=np.float64)
	for i in range(m):
		ti = tangents[i]
		ni = normals[i]
		bi = _normalize(np.cross(ti, ni))

		tw_rad = math.radians(float(twist_deg) + float(twist_tip_deg) * float(twist_curve[i]))
		if abs(tw_rad) > 1e-6:
			c = math.cos(tw_rad)
			s = math.sin(tw_rad)
			ni_rot = ni * c + bi * s
			bi_rot = -ni * s + bi * c
			ni = _normalize(ni_rot)
			bi = _normalize(bi_rot)

		tilt_rad = math.radians(float(tilt_deg))
		if abs(tilt_rad) > 1e-6:
			ni = _normalize(_rodrigues_rotate(ni, bi, tilt_rad))

		normals[i] = ni
		binormals[i] = _normalize(np.cross(ti, ni))

	return tangents, normals, binormals


def allocate_uv_slot(width_cm, uv_slots, allowed_indices, mode="weighted_random", rng=None):
	"""根据策略为单张发片分配 UV 图集槽位索引。"""
	if not uv_slots:
		return 0, UVSlot()
	valid_indices = [int(i) for i in (allowed_indices or []) if 0 <= int(i) < len(uv_slots)]
	if not valid_indices:
		valid_indices = list(range(len(uv_slots)))

	if mode == "single" or len(valid_indices) == 1:
		idx = valid_indices[0]
		return idx, uv_slots[idx]

	if mode == "width_match":
		best_idx = min(valid_indices, key=lambda idx: abs(float(uv_slots[idx].width_hint) - float(width_cm)))
		return best_idx, uv_slots[best_idx]

	# weighted_random
	weights = np.array([max(1e-4, float(uv_slots[i].weight)) for i in valid_indices], dtype=np.float64)
	probs = weights / weights.sum()
	if rng is None:
		rng = np.random.default_rng(0)
	chosen = int(rng.choice(valid_indices, p=probs))
	return chosen, uv_slots[chosen]


def _resolve_channel_value(semantic, t_len, u_frac, card_rand, layer_depth):
	"""解析单通道顶点色语义值。"""
	if semantic == "root_to_tip":
		return float(t_len)
	if semantic == "random_card_id":
		return float(card_rand)
	if semantic == "layer_depth":
		return float(layer_depth)
	if semantic == "edge_falloff":
		return max(0.0, 1.0 - abs(2.0 * float(u_frac) - 1.0))
	if semantic == "mobility":
		# 发根固定 0.0 -> 发梢柔和增至 1.0
		return float(t_len) ** 1.35
	if semantic == "constant_1":
		return 1.0
	if semantic == "constant_0":
		return 0.0
	return float(t_len)


def resolve_card_length_segments(points, config):
	"""
	计算单张发片的长度分段数：
	- dynamic_divisions=False: 使用固定 config.length_segments；
	- dynamic_divisions=True:  按曲线实际弧长 / target_segment_cm 自适应分段（短发少面、长发保弧度）。
	"""
	if not getattr(config, "dynamic_divisions", False):
		return max(1, int(config.length_segments))
	pts = np.asarray(points, dtype=np.float64)
	if len(pts) < 2:
		return max(1, int(getattr(config, "min_length_segments", 2)))
	arc = float(np.linalg.norm(np.diff(pts, axis=0), axis=1).sum())
	step = max(0.1, float(getattr(config, "target_segment_cm", 2.0)))
	min_s = max(1, int(getattr(config, "min_length_segments", 2)))
	max_s = max(min_s, int(getattr(config, "max_length_segments", 16)))
	est = int(round(arc / step))
	return max(min_s, min(max_s, est))


def _compute_discrete_curvature_vectors(pts):
	"""估算曲线各采样点的离散曲率向量 k_vec (指向弯曲内侧，模长约等于 1/R)。"""
	m = len(pts)
	k_vecs = np.zeros((m, 3), dtype=np.float64)
	if m < 3:
		return k_vecs
	for i in range(1, m - 1):
		v1 = pts[i] - pts[i - 1]
		v2 = pts[i + 1] - pts[i]
		l1 = float(np.linalg.norm(v1))
		l2 = float(np.linalg.norm(v2))
		if l1 < 1e-6 or l2 < 1e-6:
			continue
		t1 = v1 / l1
		t2 = v2 / l2
		ds = max(1e-6, 0.5 * (l1 + l2))
		k_vecs[i] = (t2 - t1) / ds
	k_vecs[0] = k_vecs[1] * 0.5
	k_vecs[-1] = k_vecs[-2] * 0.5
	return k_vecs


def _smoothstep(edge0, edge1, x):
	if edge1 <= edge0:
		return 1.0 if x >= edge1 else 0.0
	t = max(0.0, min(1.0, (float(x) - float(edge0)) / (float(edge1) - float(edge0))))
	return t * t * (3.0 - 2.0 * t)


def _profile_template(profile, arch_depth, tube_sides=4, custom_profile_elements=None):
	"""
	返回截面元素模板列表：
	每个元素为 dict: {"u_fracs", "lat_offsets", "arch_offsets", "extra_rot", "is_tube", "tube_normals"}。
	"""
	p = str(profile).lower()
	arch = float(arch_depth)
	if p == "flat":
		return [{"u_fracs": [0.0, 1.0], "lat_offsets": [-0.5, 0.5], "arch_offsets": [0.0, 0.0], "extra_rot": 0.0, "is_tube": False}]
	if p == "u_arc":
		return [{"u_fracs": [0.0, 1.0 / 3.0, 2.0 / 3.0, 1.0], "lat_offsets": [-0.5, -1.0 / 6.0, 1.0 / 6.0, 0.5], "arch_offsets": [0.0, arch, arch, 0.0], "extra_rot": 0.0, "is_tube": False}]
	if p == "cross":
		return [
			{"u_fracs": [0.0, 1.0], "lat_offsets": [-0.5, 0.5], "arch_offsets": [0.0, 0.0], "extra_rot": math.radians(45.0), "is_tube": False},
			{"u_fracs": [0.0, 1.0], "lat_offsets": [-0.5, 0.5], "arch_offsets": [0.0, 0.0], "extra_rot": math.radians(-45.0), "is_tube": False},
		]
	if p == "tube":
		sides = max(3, min(12, int(tube_sides)))
		u_fracs = [float(i) / float(sides) for i in range(sides + 1)]
		lats = []
		archs = []
		t_norms = []
		for i in range(sides + 1):
			ang = (float(i % sides) / float(sides)) * 2.0 * math.pi
			lx = 0.5 * math.cos(ang)
			ly = 0.5 * math.sin(ang)
			lats.append(lx)
			archs.append(ly)
			t_norms.append((math.cos(ang), math.sin(ang)))
		return [{"u_fracs": u_fracs, "lat_offsets": lats, "arch_offsets": archs, "extra_rot": 0.0, "is_tube": True, "tube_normals": t_norms}]
	if p == "custom" and custom_profile_elements:
		elems = []
		for raw_el in custom_profile_elements:
			if not raw_el or len(raw_el) < 2:
				continue
			lats = [float(pt[0]) for pt in raw_el]
			archs = [float(pt[1]) for pt in raw_el]
			us = [float(pt[2]) if len(pt) >= 3 else (float(i) / float(len(raw_el) - 1)) for i, pt in enumerate(raw_el)]
			elems.append({"u_fracs": us, "lat_offsets": lats, "arch_offsets": archs, "extra_rot": 0.0, "is_tube": False})
		if elems:
			return elems
	# 默认 v_arc (MetaHuman 推荐：3 列 2 宽段折弧)
	return [{"u_fracs": [0.0, 0.5, 1.0], "lat_offsets": [-0.5, 0.0, 0.5], "arch_offsets": [0.0, arch, 0.0], "extra_rot": 0.0, "is_tube": False}]


def _build_braid_strand_specs(pts, T, N, B, card_width, width_curve, config):
	"""生成多股麻花辫（默认 3 股交织）每条发束的局部中心轨迹列表。"""
	n_strands = max(2, min(5, int(getattr(config, "braid_strands", 3))))
	turns = max(0.5, float(getattr(config, "braid_turns", 3.0)))
	rows = len(pts)
	t_vals = np.linspace(0.0, 1.0, rows)
	strand_paths = []
	for s_i in range(n_strands):
		phase = (2.0 * math.pi * float(s_i)) / float(n_strands)
		s_pts = np.empty((rows, 3), dtype=np.float64)
		for r in range(rows):
			t = float(t_vals[r])
			amp = 0.32 * card_width * float(width_curve[r])
			phi = 2.0 * math.pi * turns * t + phase
			# 经典 3 股辫李萨如交织轨道：横向 sin(phi)，法向 0.45*sin(2*phi)
			off_b = amp * math.sin(phi)
			off_n = 0.45 * amp * math.sin(2.0 * phi)
			s_pts[r] = pts[r] + B[r] * off_b + N[r] * off_n
		strand_paths.append(s_pts)
	return strand_paths


def build_single_card_geometry(
	strand,
	card_index,
	config,
	uv_slots,
	scalp_normals=None,
	root_uv=None,
	vertex_scalp_uvs=None,
	fixed_length_segments=None,
):
	"""
	构建单张发片的顶点、法线、UV0、UV1、RGBA 顶点色与拓扑（供全量构建与局部 60fps 热更新共用）。
	支持：
	- 7 种截面 (flat / v_arc / u_arc / cross / tube / braid / custom)
	- 动态长度分段 (dynamic_divisions) 与曲率防自交校正 (curvature_correction)
	- Width Ramp & Twist Ramp 与确定性单卡 RNG
	"""
	raw_pts = np.asarray(strand.points, dtype=np.float64)
	if fixed_length_segments is not None:
		seg_len = max(1, int(fixed_length_segments))
	else:
		seg_len = resolve_card_length_segments(raw_pts, config)
	is_braid = (str(config.profile).lower() == "braid")
	if is_braid and fixed_length_segments is None:
		# 麻花辫需要足够纵向段数以展现流畅交织波形
		min_braid_segs = max(seg_len, int(round(max(1.0, float(getattr(config, "braid_turns", 3.0))) * 4.0)))
		seg_len = min(32, min_braid_segs)

	rows = seg_len + 1
	t_vals = np.linspace(0.0, 1.0, rows)
	width_curve = evaluate_ramp(config.width_ramp, t_vals)
	ov = normalize_card_override(strand.overrides)

	pts = resample_curve_curvature_adaptive(raw_pts, seg_len, config.bend_bias)

	scalp_n_resampled = None
	if scalp_normals is not None:
		raw_sn = np.asarray(scalp_normals, dtype=np.float64)
		if len(raw_sn) == len(pts):
			scalp_n_resampled = raw_sn
		elif len(raw_sn) >= 2:
			t_src = np.linspace(0.0, 1.0, len(raw_sn))
			interp_sn = np.empty((rows, 3), dtype=np.float64)
			for ax in range(3):
				interp_sn[:, ax] = np.interp(t_vals, t_src, raw_sn[:, ax])
			scalp_n_resampled = _normalize_rows(interp_sn)

	card_rng = np.random.default_rng([int(config.seed) & 0xFFFFFFFF, int(card_index) & 0xFFFFFFFF])
	w_rand = 1.0 + float(card_rng.uniform(-config.width_random, config.width_random))
	base_w = float(strand.width_hint) if (strand.width_hint is not None and config.enable_clumping) else float(config.width_cm)
	card_width = max(0.02, base_w * w_rand * float(ov["width_scale"]))
	twist_rand = float(card_rng.uniform(-config.twist_random_deg, config.twist_random_deg))

	T, N, B = solve_rmf_frames(
		pts,
		scalp_normals=scalp_n_resampled,
		scalp_blend=config.scalp_normal_blend,
		twist_deg=float(config.twist_deg) + twist_rand + float(ov["twist_offset_deg"]),
		twist_tip_deg=float(config.twist_tip_deg) + float(ov["twist_tip_offset_deg"]),
		tilt_deg=float(config.tilt_deg) + float(ov["tilt_offset_deg"]),
		twist_ramp=getattr(config, "twist_ramp", None),
	)

	if ov["uv_slot_index"] is not None and uv_slots and 0 <= int(ov["uv_slot_index"]) < len(uv_slots):
		slot_idx = int(ov["uv_slot_index"])
		slot = uv_slots[slot_idx]
	else:
		slot_idx, slot = allocate_uv_slot(
			card_width,
			uv_slots,
			config.uv_slot_indices,
			mode=config.uv_assign_mode,
			rng=card_rng,
		)
	default_flip_u = bool(card_rng.random() < float(config.flip_u_prob))
	flip_u = default_flip_u if ov["flip_u"] is None else bool(ov["flip_u"])
	card_rand = float(card_rng.random())

	ruv = (0.5, 0.5)
	if root_uv is not None:
		ruv = (float(root_uv[0]), float(root_uv[1]))
	elif strand.root_uv is not None:
		ruv = (float(strand.root_uv[0]), float(strand.root_uv[1]))

	v_scalp_uv = None
	if config.uv1_mode == "per_vertex" and vertex_scalp_uvs is not None:
		raw_vuv = np.asarray(vertex_scalp_uvs, dtype=np.float64)
		if len(raw_vuv) >= 2:
			t_src = np.linspace(0.0, 1.0, len(raw_vuv))
			v_scalp_uv = np.column_stack([
				np.interp(t_vals, t_src, raw_vuv[:, 0]),
				np.interp(t_vals, t_src, raw_vuv[:, 1]),
			])

	vmap = config.vertex_color_map or {}
	sem_r = vmap.get("r", "root_to_tip")
	sem_g = vmap.get("g", "random_card_id")
	sem_b = vmap.get("b", "layer_depth")
	sem_a = vmap.get("a", "mobility")

	use_curv_corr = bool(getattr(config, "curvature_correction", True))
	curv_strength = max(0.0, min(1.0, float(getattr(config, "curvature_strength", 0.65))))
	k_vecs = _compute_discrete_curvature_vectors(pts) if use_curv_corr else None

	# 组装待扫掠的 (center_pts, N_frames, B_frames, ribbon_width, spec) 列表
	sweep_jobs = []
	if is_braid:
		sub_paths = _build_braid_strand_specs(pts, T, N, B, card_width, width_curve, config)
		sub_spec = _profile_template("v_arc", float(config.arch_depth) * float(ov["arch_scale"]) * 0.7)[0]
		sub_w = card_width * 0.52
		for sp in sub_paths:
			sweep_jobs.append((sp, N, B, sub_w, sub_spec, None))
	else:
		ribbons_spec = _profile_template(
			config.profile,
			float(config.arch_depth) * float(ov["arch_scale"]),
			tube_sides=getattr(config, "tube_sides", 4),
			custom_profile_elements=getattr(config, "custom_profile_elements", None),
		)
		for spec_item in ribbons_spec:
			sweep_jobs.append((pts, N, B, card_width, spec_item, k_vecs))

	verts = []
	normals = []
	uv0 = []
	uv1 = []
	vcolors = []
	poly_counts = []
	poly_connects = []
	local_v = 0

	for job_pts, job_N, job_B, job_width, spec_item, job_k in sweep_jobs:
		u_fracs = spec_item["u_fracs"]
		lat_offsets = spec_item["lat_offsets"]
		arch_offsets = spec_item["arch_offsets"]
		extra_rot = float(spec_item.get("extra_rot", 0.0))
		is_tube = bool(spec_item.get("is_tube", False))
		tube_normals = spec_item.get("tube_normals")
		cols = len(u_fracs)
		ribbon_v_start = local_v
		cos_r = math.cos(extra_rot)
		sin_r = math.sin(extra_rot)

		for r in range(rows):
			t_len = float(t_vals[r])
			w_row = job_width * float(width_curve[r])
			arch_scale = max(0.1, float(width_curve[r]))
			ni = job_N[r]
			bi = job_B[r]
			if abs(extra_rot) > 1e-6:
				ni_r = ni * cos_r + bi * sin_r
				bi_r = -ni * sin_r + bi * cos_r
			else:
				ni_r = ni
				bi_r = bi

			k_lat = 0.0
			k_norm = 0.0
			if job_k is not None and curv_strength > 1e-4:
				kv = job_k[r]
				k_lat = float(np.dot(kv, bi_r))
				k_norm = float(np.dot(kv, ni_r))

			if config.root_at_top_maya:
				v_uv0 = slot.v_max - t_len * (slot.v_max - slot.v_min)
			else:
				v_uv0 = slot.v_min + t_len * (slot.v_max - slot.v_min)

			uv1_u, uv1_v = (float(v_scalp_uv[r, 0]), float(v_scalp_uv[r, 1])) if v_scalp_uv is not None else ruv

			for c in range(cols):
				lat = float(lat_offsets[c]) * w_row
				arch = float(arch_offsets[c]) * (w_row if is_tube else arch_scale)

				# 曲率防自交校正：当急弯内侧顶点逼近曲率中心 (ratio -> 1.0) 时平滑内收防翻折穿插
				if job_k is not None and curv_strength > 1e-4:
					inward_ratio = lat * k_lat + arch * k_norm
					if inward_ratio > 0.35:
						danger = _smoothstep(0.35, 1.15, inward_ratio)
						shrink = 1.0 - curv_strength * danger * 0.58
						lat *= shrink
						arch *= shrink

				pos = job_pts[r] + bi_r * lat + ni_r * arch
				verts.append(pos)

				if is_tube and tube_normals is not None:
					tx, ty = tube_normals[c]
					v_norm = _normalize(bi_r * tx + ni_r * ty)
				elif abs(arch) > 1e-6 or cols > 2:
					slope = float(lat_offsets[c]) * 0.35
					v_norm = _normalize(ni_r + bi_r * slope)
				else:
					v_norm = ni_r
				normals.append(v_norm)

				uf = float(u_fracs[c])
				if flip_u:
					uf = 1.0 - uf
				u_uv0 = slot.u_min + uf * (slot.u_max - slot.u_min)
				uv0.append((u_uv0, v_uv0))
				uv1.append((uv1_u, uv1_v))

				cr = _resolve_channel_value(sem_r, t_len, float(u_fracs[c]), card_rand, config.layer_depth)
				cg = _resolve_channel_value(sem_g, t_len, float(u_fracs[c]), card_rand, config.layer_depth)
				cb = _resolve_channel_value(sem_b, t_len, float(u_fracs[c]), card_rand, config.layer_depth)
				ca = _resolve_channel_value(sem_a, t_len, float(u_fracs[c]), card_rand, config.layer_depth)
				vcolors.append((cr, cg, cb, ca))
				local_v += 1

		for r in range(rows - 1):
			for c in range(cols - 1):
				i0 = ribbon_v_start + r * cols + c
				i1 = i0 + 1
				i2 = i0 + cols + 1
				i3 = i0 + cols
				poly_counts.append(4)
				poly_connects.extend((i0, i3, i2, i1))

	return {
		"vertices": np.asarray(verts, dtype=np.float64),
		"normals": _normalize_rows(np.asarray(normals, dtype=np.float64)),
		"uv0": np.asarray(uv0, dtype=np.float64),
		"uv1": np.asarray(uv1, dtype=np.float64),
		"vertex_colors": np.asarray(vcolors, dtype=np.float32),
		"poly_counts": np.asarray(poly_counts, dtype=np.int32),
		"poly_connects": np.asarray(poly_connects, dtype=np.int32),
		"slot_index": slot_idx,
		"length_segments": seg_len,
	}


def build_cards_mesh_data(
	strands,
	config,
	uv_slots,
	scalp_normals_per_strand=None,
	root_uvs_per_strand=None,
	vertex_scalp_uvs_per_strand=None,
):
	"""
	根据输入发丝、LayerConfig 与 UVSlot 列表，批量生成扁平化的 CardMeshData。
	严格遵守 UE5 MetaHuman 规范：
	- UV0 (map1): Root 在 Maya V_max (对应 UE V=0)，Tip 在 Maya V_min (对应 UE V=1)
	- UV1 (rootUV): 记录头皮发根坐标
	- Vertex Color (RGBA): 按 config.vertex_color_map 写入
	"""
	if not strands:
		return CardMeshData(
			vertices=np.zeros((0, 3), dtype=np.float64),
			poly_counts=np.zeros((0,), dtype=np.int32),
			poly_connects=np.zeros((0,), dtype=np.int32),
			normals=np.zeros((0, 3), dtype=np.float64),
			uv0=np.zeros((0, 2), dtype=np.float64),
			uv1=np.zeros((0, 2), dtype=np.float64),
			vertex_colors=np.zeros((0, 4), dtype=np.float32),
			stats={"cards": 0, "vertices": 0, "faces": 0, "triangles": 0},
		)

	vert_chunks = []
	norm_chunks = []
	uv0_chunks = []
	uv1_chunks = []
	vcol_chunks = []
	count_chunks = []
	connect_chunks = []
	card_vertex_ranges = []
	card_face_ranges = []
	card_slot_indices = []
	card_length_segments = []

	v_offset = 0
	f_offset = 0
	total_tris = 0

	for s_idx, st in enumerate(strands):
		sn = scalp_normals_per_strand[s_idx] if (scalp_normals_per_strand is not None and s_idx < len(scalp_normals_per_strand)) else None
		ruv = root_uvs_per_strand[s_idx] if (root_uvs_per_strand is not None and s_idx < len(root_uvs_per_strand)) else None
		vuv = vertex_scalp_uvs_per_strand[s_idx] if (vertex_scalp_uvs_per_strand is not None and s_idx < len(vertex_scalp_uvs_per_strand)) else None

		card = build_single_card_geometry(
			st,
			s_idx,
			config,
			uv_slots,
			scalp_normals=sn,
			root_uv=ruv,
			vertex_scalp_uvs=vuv,
		)
		nv = len(card["vertices"])
		nf = len(card["poly_counts"])

		vert_chunks.append(card["vertices"])
		norm_chunks.append(card["normals"])
		uv0_chunks.append(card["uv0"])
		uv1_chunks.append(card["uv1"])
		vcol_chunks.append(card["vertex_colors"])
		count_chunks.append(card["poly_counts"])
		connect_chunks.append(card["poly_connects"] + v_offset)

		card_vertex_ranges.append((v_offset, v_offset + nv))
		card_face_ranges.append((f_offset, f_offset + nf))
		card_slot_indices.append(int(card["slot_index"]))
		card_length_segments.append(int(card["length_segments"]))

		v_offset += nv
		f_offset += nf
		total_tris += nf * 2

	return CardMeshData(
		vertices=np.vstack(vert_chunks),
		poly_counts=np.concatenate(count_chunks),
		poly_connects=np.concatenate(connect_chunks),
		normals=_normalize_rows(np.vstack(norm_chunks)),
		uv0=np.vstack(uv0_chunks),
		uv1=np.vstack(uv1_chunks),
		vertex_colors=np.vstack(vcol_chunks),
		card_vertex_ranges=card_vertex_ranges,
		card_face_ranges=card_face_ranges,
		card_slot_indices=card_slot_indices,
		card_length_segments=card_length_segments,
		stats={
			"cards": len(strands),
			"vertices": int(v_offset),
			"faces": int(f_offset),
			"triangles": int(total_tris),
		},
	)


def blend_proxy_normals(geo_normals, proxy_normals, blend_weight=0.85):
	"""将原始发片法线与平滑代理头壳法线混合并单位化。"""
	g = np.asarray(geo_normals, dtype=np.float64)
	p = np.asarray(proxy_normals, dtype=np.float64)
	w = max(0.0, min(1.0, float(blend_weight)))
	if len(g) == 0:
		return g
	blended = (1.0 - w) * g + w * p
	return _normalize_rows(blended, fallback=(0.0, 1.0, 0.0))


def generate_lod_layer_configs(layer_configs, lod_preset):
	"""根据 LOD 预设生成降面、剔除与宽度补偿后的 LayerConfig 列表。"""
	exclude_roles = set(lod_preset.get("exclude_roles", []))
	width_scale = float(lod_preset.get("width_scale", 1.0))
	target_segs = int(lod_preset.get("length_segments", 6))
	target_bias = float(lod_preset.get("bend_bias", 0.6))
	target_profile = lod_preset.get("profile")

	out = []
	for cfg in layer_configs:
		if cfg.role in exclude_roles:
			continue
		cloned = CardLayerConfig.from_dict(cfg.to_dict())
		cloned.width_cm = max(0.05, float(cfg.width_cm) * width_scale)
		cloned.length_segments = min(int(cfg.length_segments), target_segs)
		cloned.bend_bias = target_bias
		if target_profile == "flat":
			cloned.profile = "flat"
			cloned.arch_depth = 0.0
		out.append(cloned)
	return out


def validate_card_metrics(metrics, budget_tris_max=25000, export_mode="standalone_mesh"):
	"""
	按 UE5 MetaHuman 插片毛发规范校验网格指标字典。
	返回：{"passed": bool, "summary": dict, "items": [{"level", "item", "actual", "rule", "suggestion"}]}
	"""
	items = []
	tris = int(metrics.get("triangles", 0))
	if tris == 0:
		items.append({
			"level": "FAIL",
			"item": "发片三角面数",
			"actual": "0 Tris",
			"rule": "至少包含 1 个有效发片网格",
			"suggestion": "请先生成发片层或选中有效发片模型",
		})
	elif tris > int(budget_tris_max):
		items.append({
			"level": "WARN",
			"item": "发片三角面数",
			"actual": f"{tris:,} Tris",
			"rule": f"<= {int(budget_tris_max):,} Tris",
			"suggestion": "可降低采样比例、开启 Clump 聚类或减少分段数/使用 LOD1+",
		})
	else:
		items.append({
			"level": "PASS",
			"item": "发片三角面数",
			"actual": f"{tris:,} Tris",
			"rule": f"<= {int(budget_tris_max):,} Tris",
			"suggestion": "面数在目标 LOD 预算内",
		})

	# UV0 检查
	uv0_exists = bool(metrics.get("uv0_exists", False))
	uv0_oob = int(metrics.get("uv0_out_of_bounds", 0))
	uv0_root_top = float(metrics.get("uv0_root_top_ratio", 1.0))
	if not uv0_exists:
		items.append({
			"level": "FAIL",
			"item": "UV0 (map1 图集坐标)",
			"actual": "缺失",
			"rule": "必须存在有效 UV0",
			"suggestion": "重新生成发片或确认 UV 集名称为 map1",
		})
	elif uv0_oob > 0:
		items.append({
			"level": "WARN",
			"item": "UV0 (map1 图集坐标)",
			"actual": f"{uv0_oob} 个顶点越出 [0, 1]",
			"rule": "严格位于 [0, 1] 图集空间",
			"suggestion": "检查 UV 槽位范围并在 UV 图集页签重新分配",
		})
	elif uv0_root_top < 0.85:
		items.append({
			"level": "WARN",
			"item": "UV0 Root-at-Top 方向",
			"actual": f"朝上匹配率 {uv0_root_top * 100:.0f}%",
			"rule": "UE5 规范：发根应在纹理顶部 (Maya V_max)",
			"suggestion": "确认勾选了「Root 在顶 (MetaHuman 规范)」并重建",
		})
	else:
		items.append({
			"level": "PASS",
			"item": "UV0 (map1 图集坐标)",
			"actual": "完整且 Root 在顶",
			"rule": "[0, 1] 且 Root=V_max (UE V=0)",
			"suggestion": "符合 UE5 Hair Shader 采样方向",
		})

	# UV1 (rootUV) 检查
	uv1_exists = bool(metrics.get("uv1_exists", False))
	uv1_cov = float(metrics.get("uv1_coverage_ratio", 0.0))
	if not uv1_exists or uv1_cov < 0.99:
		items.append({
			"level": "FAIL" if export_mode in ("groom_cards", "both") else "WARN",
			"item": "UV1 (rootUV 头皮坐标)",
			"actual": "缺失" if not uv1_exists else f"覆盖率 {uv1_cov * 100:.0f}%",
			"rule": "MetaHuman 需包含 UV1 rootUV",
			"suggestion": "绑定头皮模型后重建发片以自动采样头皮发根 UV",
		})
	else:
		items.append({
			"level": "PASS",
			"item": "UV1 (rootUV 头皮坐标)",
			"actual": "已完整写入",
			"rule": "UV1 覆盖 100% 发片顶点",
			"suggestion": "可直接对接 UE5 Hair Attributes / RootFade",
		})

	# 锁定法线检查
	locked_ratio = float(metrics.get("locked_normal_ratio", 0.0))
	if locked_ratio < 0.99:
		items.append({
			"level": "WARN",
			"item": "发片顶点法线锁定",
			"actual": f"已锁定 {locked_ratio * 100:.0f}%",
			"rule": "建议传递头壳法线并 100% 锁定",
			"suggestion": "在「后处理」页签点击「一键法线传递并锁法线」",
		})
	else:
		items.append({
			"level": "PASS",
			"item": "发片顶点法线锁定",
			"actual": "100% 已锁定",
			"rule": "防止导入 UE5 或绑定时法线重置",
			"suggestion": "导出 FBX 时保持 Smoothing Groups 开启",
		})

	# 顶点色检查
	has_vcol = bool(metrics.get("has_vertex_colors", False))
	if not has_vcol:
		items.append({
			"level": "WARN",
			"item": "RGBA 顶点色数据",
			"actual": "无 ColorSet",
			"rule": "建议写入 Root-Tip / RandomID / Mobility",
			"suggestion": "在「后处理」页签点击「一键刷新顶点色」",
		})
	else:
		items.append({
			"level": "PASS",
			"item": "RGBA 顶点色数据",
			"actual": "ColorSet 已就绪",
			"rule": "RGBA 通道对齐 MetaHuman 规范",
			"suggestion": "可直接驱动根部 AO、随机色差与风场权重",
		})

	# 拓扑健康检查
	zero_faces = int(metrics.get("zero_area_faces", 0))
	non_manifold = int(metrics.get("non_manifold_edges", 0))
	if zero_faces > 0 or non_manifold > 0:
		items.append({
			"level": "FAIL",
			"item": "网格拓扑健康度",
			"actual": f"零面积面 {zero_faces}, 非流形边 {non_manifold}",
			"rule": "零面积面 = 0 且非流形边 = 0",
			"suggestion": "检查输入曲线是否存在重合点或宽度设为 0",
		})
	else:
		items.append({
			"level": "PASS",
			"item": "网格拓扑健康度",
			"actual": "无退化面与非流形边",
			"rule": "干净四边形拓扑",
			"suggestion": "可安全导入 UE5",
		})

	# 变换与历史检查
	unfrozen = int(metrics.get("unfrozen_transforms", 0))
	has_hist = bool(metrics.get("has_history", False))
	if unfrozen > 0 or has_hist:
		items.append({
			"level": "WARN",
			"item": "变换冻结与构建历史",
			"actual": f"未冻结节点 {unfrozen}, 含历史={has_hist}",
			"rule": "导出前应 Freeze Transform & Delete History",
			"suggestion": "使用一键导出 FBX 时工具会在副本上自动清理",
		})
	else:
		items.append({
			"level": "PASS",
			"item": "变换冻结与构建历史",
			"actual": "已冻结且无历史",
			"rule": "干净资产节点",
			"suggestion": "无须额外处理",
		})

	passed = not any(x["level"] == "FAIL" for x in items)
	return {"passed": passed, "summary": dict(metrics), "items": items}


# ---------------------------------------------------------------------------
# Phase 1: Alpha 通道自动 UV Shell 检测、合并与密度保持随机化
# ---------------------------------------------------------------------------

def _downsample_max_pool_2d(arr, max_work_size=512):
	"""用块最大值池化降采样 2D 灰度/Alpha 图，保留极细发丝不丢失。"""
	h, w = arr.shape
	longest = max(h, w)
	if longest <= max_work_size:
		return arr, 1.0, 1.0
	factor = int(math.ceil(float(longest) / float(max_work_size)))
	new_h = int(math.ceil(float(h) / float(factor)))
	new_w = int(math.ceil(float(w) / float(factor)))
	pad_h = new_h * factor - h
	pad_w = new_w * factor - w
	if pad_h > 0 or pad_w > 0:
		padded = np.pad(arr, ((0, pad_h), (0, pad_w)), mode="constant", constant_values=0.0)
	else:
		padded = arr
	pooled = padded.reshape(new_h, factor, new_w, factor).max(axis=(1, 3))
	scale_x = float(w) / float(new_w)
	scale_y = float(h) / float(new_h)
	return pooled, scale_x, scale_y


def _binary_dilate_box(mask, radius):
	"""纯 NumPy 可分离方形膨胀（8 邻域），用于聚合单束发片边缘细碎毛丝。"""
	r = int(radius)
	if r <= 0:
		return mask.copy()
	h, w = mask.shape
	# 水平膨胀
	horiz = mask.copy()
	for dx in range(1, r + 1):
		if dx < w:
			horiz[:, dx:] |= mask[:, :-dx]
			horiz[:, :-dx] |= mask[:, dx:]
	# 垂直膨胀
	out = horiz.copy()
	for dy in range(1, r + 1):
		if dy < h:
			out[dy:, :] |= horiz[:-dy, :]
			out[:-dy, :] |= horiz[dy:, :]
	return out


def _connected_components_scanline(mask):
	"""
	基于扫描线游程 (Run-Length) + 并查集的 8 邻域快速连通域标注。
	返回: (labels_2d, component_bboxes)
	其中 component_bboxes 为 {root_id: [x0, y0, x1, y1, pixel_count]}（x1/y1 为闭区间像素索引）。
	"""
	h, w = mask.shape
	if h == 0 or w == 0 or not np.any(mask):
		return np.zeros((h, w), dtype=np.int32), {}

	# 每行提取连续 True 段 [(start, end_exclusive, run_id), ...]
	parent = [0]  # 1-based run IDs
	row_runs = []
	next_id = 1
	padded = np.pad(mask.astype(np.int8), ((0, 0), (1, 1)), mode="constant", constant_values=0)
	diffs = np.diff(padded, axis=1)

	def _find(x):
		while parent[x] != x:
			parent[x] = parent[parent[x]]
			x = parent[x]
		return x

	def _union(a, b):
		ra, rb = _find(a), _find(b)
		if ra != rb:
			if ra < rb:
				parent[rb] = ra
			else:
				parent[ra] = rb

	for y in range(h):
		row_d = diffs[y]
		starts = np.where(row_d == 1)[0]
		ends = np.where(row_d == -1)[0]
		cur_runs = []
		for s, e in zip(starts, ends):
			rid = next_id
			next_id += 1
			parent.append(rid)
			cur_runs.append((int(s), int(e), rid))
		row_runs.append(cur_runs)

		if y > 0 and cur_runs and row_runs[y - 1]:
			prev_runs = row_runs[y - 1]
			pi = 0
			pn = len(prev_runs)
			for cs, ce, crid in cur_runs:
				# 8 邻域连通条件：prev_end >= cs (即 prev_end - 1 >= cs - 1) 且 prev_start <= ce
				while pi < pn and prev_runs[pi][1] < cs:
					pi += 1
				pj = pi
				while pj < pn and prev_runs[pj][0] <= ce:
					_union(crid, prev_runs[pj][2])
					pj += 1

	labels = np.zeros((h, w), dtype=np.int32)
	bboxes = {}
	for y, cur_runs in enumerate(row_runs):
		for s, e, rid in cur_runs:
			root = _find(rid)
			labels[y, s:e] = root
			cnt = e - s
			box = bboxes.get(root)
			if box is None:
				bboxes[root] = [s, y, e - 1, y, cnt]
			else:
				if s < box[0]:
					box[0] = s
				if (e - 1) > box[2]:
					box[2] = e - 1
				if y > box[3]:
					box[3] = y
				box[4] += cnt

	return labels, bboxes


def detect_uv_shells_from_alpha(
	alpha_2d,
	alpha_threshold=0.05,
	dilate_px=2,
	min_area_ratio=0.0015,
	padding_px=1.0,
	max_work_size=512,
	base_width_cm=2.2,
):
	"""
	从发片贴图 Alpha（或灰度）二维矩阵自动检测每个独立发束岛的 UV 槽位。
	约定：行索引 0 对应图像顶部 (Maya V=1.0)，行索引 H-1 对应图像底部 (Maya V=0.0)。
	返回: list[UVSlot]，已按行带与从左到右自然排序。
	"""
	arr = np.asarray(alpha_2d, dtype=np.float32)
	if arr.ndim == 3:
		arr = arr[..., -1]
	if arr.ndim != 2 or arr.size == 0:
		return []

	src_h, src_w = arr.shape
	if float(arr.max()) > 1.5:
		arr = arr / 255.0
	arr = np.clip(arr, 0.0, 1.0)

	work, scale_x, scale_y = _downsample_max_pool_2d(arr, max_work_size=int(max_work_size))
	wh, ww = work.shape
	raw_mask = work >= float(alpha_threshold)
	if not np.any(raw_mask):
		return []

	grouped_mask = _binary_dilate_box(raw_mask, int(dilate_px)) if int(dilate_px) > 0 else raw_mask
	labels, bboxes = _connected_components_scanline(grouped_mask)

	total_work_pixels = float(wh * ww)
	min_pixels = max(4, int(round(total_work_pixels * float(min_area_ratio))))
	pad_px = max(0.0, float(padding_px))

	candidates = []
	for root_id, box in bboxes.items():
		bx0, by0, bx1, by1, _ = box
		# 在连通域内回扣未膨胀的原始 Alpha 像素，避免膨胀半径导致 UV 框虚胖
		sub_lbl = labels[by0:by1 + 1, bx0:bx1 + 1] == root_id
		sub_raw = raw_mask[by0:by1 + 1, bx0:bx1 + 1] & sub_lbl
		raw_count = int(sub_raw.sum())
		if raw_count < min_pixels:
			continue

		ys, xs = np.where(sub_raw)
		if len(xs) == 0:
			continue
		tx0 = int(bx0 + xs.min())
		tx1 = int(bx0 + xs.max()) + 1
		ty0 = int(by0 + ys.min())
		ty1 = int(by0 + ys.max()) + 1
		if (tx1 - tx0) < 2 or (ty1 - ty0) < 2:
			continue

		# 映射回原图像素坐标并施加 padding
		px0 = max(0.0, tx0 * scale_x - pad_px)
		px1 = min(float(src_w), tx1 * scale_x + pad_px)
		py0 = max(0.0, ty0 * scale_y - pad_px)
		py1 = min(float(src_h), ty1 * scale_y + pad_px)

		u_min = max(0.0, min(1.0, px0 / float(src_w)))
		u_max = max(u_min + 1e-4, min(1.0, px1 / float(src_w)))
		# 图像 y 向下 -> Maya V 向上
		v_max = max(0.0, min(1.0, 1.0 - py0 / float(src_h)))
		v_min = max(0.0, min(v_max - 1e-4, 1.0 - py1 / float(src_h)))

		candidates.append({
			"u_min": u_min,
			"v_min": v_min,
			"u_max": u_max,
			"v_max": v_max,
			"u_span": u_max - u_min,
			"v_center": 0.5 * (v_min + v_max),
		})

	if not candidates:
		return []

	# 支持单行条带与多行网格图集：按 V 中心分带（高 V 在前），同带内按 u_min 从左到右
	avg_v_height = float(np.mean([c["v_max"] - c["v_min"] for c in candidates]))
	band_tol = max(0.08, avg_v_height * 0.45)
	candidates.sort(key=lambda c: (-c["v_center"], c["u_min"]))
	bands = []
	for c in candidates:
		placed = False
		for band in bands:
			if abs(c["v_center"] - band["v_ref"]) <= band_tol:
				band["items"].append(c)
				placed = True
				break
		if not placed:
			bands.append({"v_ref": c["v_center"], "items": [c]})

	ordered = []
	for band in bands:
		band["items"].sort(key=lambda c: c["u_min"])
		ordered.extend(band["items"])

	max_u_span = max(c["u_span"] for c in ordered)
	slots = []
	for i, c in enumerate(ordered):
		rel_w = float(c["u_span"]) / max(1e-4, float(max_u_span))
		w_hint = round(max(0.3, float(base_width_cm) * rel_w), 3)
		slots.append(UVSlot(
			name=f"Shell_{i + 1:02d}",
			u_min=round(float(c["u_min"]), 5),
			v_min=round(float(c["v_min"]), 5),
			u_max=round(float(c["u_max"]), 5),
			v_max=round(float(c["v_max"]), 5),
			weight=1.0,
			width_hint=w_hint,
		))
	return slots


def segment_intersects_rect(p0, p1, rect):
	"""
	判断 2D 线段 p0->p1 是否与矩形 rect=(u_min, v_min, u_max, v_max) 相交（Liang-Barsky 算法）。
	用于交互式 UV 画布中“跨壳划线合并 / 拆分”。
	"""
	x0, y0 = float(p0[0]), float(p0[1])
	x1, y1 = float(p1[0]), float(p1[1])
	xmin, ymin, xmax, ymax = float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])

	dx = x1 - x0
	dy = y1 - y0
	t0, t1 = 0.0, 1.0
	for p, q in (
		(-dx, x0 - xmin),
		(dx, xmax - x0),
		(-dy, y0 - ymin),
		(dy, ymax - y0),
	):
		if abs(p) <= 1e-12:
			if q < 0.0:
				return False
		else:
			t = q / p
			if p < 0.0:
				if t > t1:
					return False
				if t > t0:
					t0 = t
			else:
				if t < t0:
					return False
				if t < t1:
					t1 = t
	return t0 <= t1


def rebuild_merged_uv_slots(base_slots, merge_groups, base_width_cm=2.2):
	"""
	根据原始基础壳列表与合并分组 [{idx0, idx1}, ...] 生成合并后的有效 UVSlot 列表。
	返回: (effective_slots, source_index_groups)
	"""
	if not base_slots:
		return [], []

	used = set()
	items = []
	for grp in merge_groups or []:
		valid_members = sorted(i for i in grp if 0 <= int(i) < len(base_slots))
		if not valid_members:
			continue
		used.update(valid_members)
		u_min = min(base_slots[i].u_min for i in valid_members)
		v_min = min(base_slots[i].v_min for i in valid_members)
		u_max = max(base_slots[i].u_max for i in valid_members)
		v_max = max(base_slots[i].v_max for i in valid_members)
		name = base_slots[valid_members[0]].name if len(valid_members) == 1 else f"Merged_{valid_members[0] + 1:02d}"
		items.append({
			"slot": UVSlot(
				name=name,
				u_min=round(float(u_min), 5),
				v_min=round(float(v_min), 5),
				u_max=round(float(u_max), 5),
				v_max=round(float(v_max), 5),
				weight=float(sum(base_slots[i].weight for i in valid_members) / len(valid_members)),
				width_hint=round(max(0.3, float(base_width_cm) * (u_max - u_min)), 3),
			),
			"sources": valid_members,
		})

	for idx, sl in enumerate(base_slots):
		if idx in used:
			continue
		items.append({
			"slot": UVSlot.from_dict(sl.to_dict()),
			"sources": [idx],
		})

	items.sort(key=lambda it: (-0.5 * (it["slot"].v_min + it["slot"].v_max), it["slot"].u_min))
	max_span = max(max(1e-4, it["slot"].u_max - it["slot"].u_min) for it in items)
	for idx, it in enumerate(items):
		span = it["slot"].u_max - it["slot"].u_min
		it["slot"].width_hint = round(max(0.3, float(base_width_cm) * (span / max_span)), 3)
		if len(it["sources"]) > 1:
			it["slot"].name = f"Merged_{idx + 1:02d}"

	return [it["slot"] for it in items], [it["sources"] for it in items]


def randomize_card_uv_assignments(current_slot_indices, allowed_indices, preserve_density=True, seed=None):
	"""
	为多张发片重新随机化 UV 槽位分配（借鉴 GS CurveTools）：
	- preserve_density=True：保持现有槽位数量分布比例，仅随机重排归属卡片；
	- preserve_density=False：在可用槽位中均匀随机分配。
	"""
	n = len(current_slot_indices)
	if n == 0:
		return []
	rng = np.random.default_rng(int(seed) if seed is not None else None)
	valid_allowed = [int(i) for i in (allowed_indices or [])]

	if preserve_density:
		pool = [int(i) for i in current_slot_indices]
		if valid_allowed:
			# 若现有索引中存在无效值，回退到 valid_allowed
			allowed_set = set(valid_allowed)
			pool = [i if i in allowed_set else valid_allowed[k % len(valid_allowed)] for k, i in enumerate(pool)]
		perm = rng.permutation(n)
		return [pool[int(idx)] for idx in perm]

	if not valid_allowed:
		valid_allowed = sorted(set(int(i) for i in current_slot_indices))
	if not valid_allowed:
		return [0] * n
	chosen = rng.choice(valid_allowed, size=n, replace=True)
	return [int(x) for x in chosen]


# ---------------------------------------------------------------------------
# Phase 0: 外部发片网格 (GS / HCC / 手工面片) Shell 拆分、MetaHuman 补全与中心线提取
# ---------------------------------------------------------------------------

def split_mesh_shells(num_vertices, poly_counts, poly_connects):
	"""
	基于面连接拓扑将任意发片网格拆分为独立发片连通壳 (Shell)。
	返回: list[dict]，每项包含 {"vertices": sorted_list, "faces": sorted_list}。
	"""
	n_verts = int(num_vertices)
	if n_verts <= 0 or len(poly_counts) == 0:
		return []

	adj = [[] for _ in range(n_verts)]
	v_to_faces = [[] for _ in range(n_verts)]
	cursor = 0
	for f_idx, cnt in enumerate(poly_counts):
		c = int(cnt)
		f_verts = [int(poly_connects[cursor + k]) for k in range(c)]
		cursor += c
		for k, vid in enumerate(f_verts):
			v_to_faces[vid].append(f_idx)
			nxt = f_verts[(k + 1) % c]
			adj[vid].append(nxt)
			adj[nxt].append(vid)

	visited = [False] * n_verts
	shells = []
	for start in range(n_verts):
		if visited[start] or not v_to_faces[start]:
			continue
		q = deque([start])
		visited[start] = True
		shell_verts = []
		shell_faces = set()
		while q:
			u = q.popleft()
			shell_verts.append(u)
			for fi in v_to_faces[u]:
				shell_faces.add(fi)
			for nb in adj[u]:
				if not visited[nb]:
					visited[nb] = True
					q.append(nb)
		shell_verts.sort()
		shells.append({
			"vertices": shell_verts,
			"faces": sorted(shell_faces),
		})
	return shells


def compute_external_cards_enrichment(
	vertices,
	poly_counts,
	poly_connects,
	uv0_per_vertex,
	scalp_closest_points=None,
	scalp_closest_uvs=None,
	vertex_color_map=None,
	layer_depth=0.0,
	root_at_top_maya=True,
	uv1_mode="root_point",
	seed=101,
):
	"""
	对外部制作插件 (GS CurveTools / HairCardCreator / 手工面片) 的发片网格推算 MetaHuman 规范数据：
	- 按拓扑连通域自动识别每一张发片 Shell
	- 自动判定每张发片的 Root->Tip 方向（有头皮时按到头皮距离实测判定，并检测是否需要翻转 V）
	- 生成 UV1 (rootUV)、RGBA 顶点色与单卡中心线数据
	"""
	verts = np.asarray(vertices, dtype=np.float64)
	n_verts = len(verts)
	uv0 = np.asarray(uv0_per_vertex, dtype=np.float64) if uv0_per_vertex is not None and len(uv0_per_vertex) == n_verts else np.zeros((n_verts, 2), dtype=np.float64)

	shells = split_mesh_shells(n_verts, poly_counts, poly_connects)
	uv1 = np.full((n_verts, 2), 0.5, dtype=np.float64)
	vcolors = np.zeros((n_verts, 4), dtype=np.float32)

	vmap = vertex_color_map or {
		"r": "root_to_tip",
		"g": "random_card_id",
		"b": "layer_depth",
		"a": "mobility",
	}
	sem_r = vmap.get("r", "root_to_tip")
	sem_g = vmap.get("g", "random_card_id")
	sem_b = vmap.get("b", "layer_depth")
	sem_a = vmap.get("a", "mobility")

	has_scalp_pts = scalp_closest_points is not None and len(scalp_closest_points) == n_verts
	has_scalp_uvs = scalp_closest_uvs is not None and len(scalp_closest_uvs) == n_verts
	scalp_pts = np.asarray(scalp_closest_points, dtype=np.float64) if has_scalp_pts else None
	scalp_uvs = np.asarray(scalp_closest_uvs, dtype=np.float64) if has_scalp_uvs else None

	rng = np.random.default_rng(int(seed))
	card_vertex_lists = []
	card_face_lists = []
	shell_root_at_vmax = []
	inverted_v_shell_indices = []
	centerline_strands = []

	total_tris = int(sum(max(0, int(c) - 2) for c in poly_counts))

	for s_idx, sh in enumerate(shells):
		v_ids = sh["vertices"]
		f_ids = sh["faces"]
		card_vertex_lists.append(v_ids)
		card_face_lists.append(f_ids)

		sh_pts = verts[v_ids]
		sh_uv0 = uv0[v_ids]
		u_vals = sh_uv0[:, 0]
		v_vals = sh_uv0[:, 1]
		u_min, u_max = float(u_vals.min()), float(u_vals.max())
		v_min, v_max = float(v_vals.min()), float(v_vals.max())
		du = u_max - u_min
		dv = v_max - v_min

		# 计算归一化 [0, 1] 纵横坐标；若 UV 退化则回退到世界空间主轴投影
		if dv > 1e-5:
			v_norm = (v_vals - v_min) / dv
			u_norm = (u_vals - u_min) / du if du > 1e-5 else np.full(len(v_ids), 0.5, dtype=np.float64)
			# 判定发根在 v_max 还是 v_min
			if has_scalp_pts:
				dists = np.linalg.norm(sh_pts - scalp_pts[v_ids], axis=1)
				top_mask = v_norm >= 0.85
				bot_mask = v_norm <= 0.15
				if not np.any(top_mask):
					top_mask = v_norm >= float(np.median(v_norm))
				if not np.any(bot_mask):
					bot_mask = v_norm <= float(np.median(v_norm))
				root_is_vmax = float(dists[top_mask].mean()) <= float(dists[bot_mask].mean())
			else:
				root_is_vmax = bool(root_at_top_maya)

			t_len = (1.0 - v_norm) if root_is_vmax else v_norm
			if bool(root_at_top_maya) != bool(root_is_vmax):
				inverted_v_shell_indices.append(s_idx)
		else:
			# UV 缺失或退化时按 Y 轴（或距头皮远近）估计
			centered = sh_pts - sh_pts.mean(axis=0)
			_, _, vt = np.linalg.svd(centered, full_matrices=False)
			axis0 = vt[0]
			proj = centered @ axis0
			p_min, p_max = float(proj.min()), float(proj.max())
			dp = max(1e-6, p_max - p_min)
			p_norm = (proj - p_min) / dp
			if has_scalp_pts:
				dists = np.linalg.norm(sh_pts - scalp_pts[v_ids], axis=1)
				hi_d = float(dists[p_norm >= 0.8].mean()) if np.any(p_norm >= 0.8) else float(dists.mean())
				lo_d = float(dists[p_norm <= 0.2].mean()) if np.any(p_norm <= 0.2) else float(dists.mean())
				root_is_vmax = hi_d <= lo_d
			else:
				# 默认世界 Y 较高端为发根
				hi_y = float(sh_pts[p_norm >= 0.8, 1].mean()) if np.any(p_norm >= 0.8) else 0.0
				lo_y = float(sh_pts[p_norm <= 0.2, 1].mean()) if np.any(p_norm <= 0.2) else 0.0
				root_is_vmax = hi_y >= lo_y
			t_len = (1.0 - p_norm) if root_is_vmax else p_norm
			u_norm = np.full(len(v_ids), 0.5, dtype=np.float64)

		shell_root_at_vmax.append(bool(root_is_vmax))

		# UV1 (rootUV) 计算
		root_mask = t_len <= 0.12
		if not np.any(root_mask):
			root_mask = t_len == float(t_len.min())
		if has_scalp_uvs:
			sh_scalp_uv = scalp_uvs[v_ids]
			root_uv = (
				float(sh_scalp_uv[root_mask, 0].mean()),
				float(sh_scalp_uv[root_mask, 1].mean()),
			)
			if uv1_mode == "per_vertex":
				for local_i, vid in enumerate(v_ids):
					uv1[vid] = sh_scalp_uv[local_i]
			else:
				for vid in v_ids:
					uv1[vid] = root_uv
		else:
			root_uv = (0.5, 0.5)

		# RGBA 顶点色计算
		card_rand = float(rng.random())
		for local_i, vid in enumerate(v_ids):
			tl = float(t_len[local_i])
			uf = float(u_norm[local_i])
			vcolors[vid, 0] = _resolve_channel_value(sem_r, tl, uf, card_rand, layer_depth)
			vcolors[vid, 1] = _resolve_channel_value(sem_g, tl, uf, card_rand, layer_depth)
			vcolors[vid, 2] = _resolve_channel_value(sem_b, tl, uf, card_rand, layer_depth)
			vcolors[vid, 3] = _resolve_channel_value(sem_a, tl, uf, card_rand, layer_depth)

		# 逆向提取发片中心线（用于为外部精修发片自动生成 LOD1 / LOD2）
		center_pts, width_est = _extract_single_shell_centerline(sh_pts, t_len, num_samples=9)
		if center_pts is not None:
			centerline_strands.append(StrandInput(
				points=center_pts,
				root_uv=root_uv,
				width_hint=width_est,
				clump_id=s_idx,
			))

	root_top_ratio = (
		float(len(shells) - len(inverted_v_shell_indices)) / float(len(shells))
		if shells else 1.0
	)
	return {
		"shells": shells,
		"card_vertex_lists": card_vertex_lists,
		"card_face_lists": card_face_lists,
		"uv1": uv1,
		"vertex_colors": vcolors,
		"inverted_v_shell_indices": inverted_v_shell_indices,
		"shell_root_at_vmax": shell_root_at_vmax,
		"centerline_strands": centerline_strands,
		"stats": {
			"cards": len(shells),
			"vertices": int(n_verts),
			"faces": int(len(poly_counts)),
			"triangles": int(total_tris),
			"root_top_ratio": root_top_ratio,
		},
	}


def _extract_single_shell_centerline(shell_pts, t_len, num_samples=9):
	"""沿 t_len (0=Root -> 1=Tip) 对单张发片网格切片求中心点与平均宽度，得到可重建曲线。"""
	if len(shell_pts) < 2:
		return None, None

	# 按 t_len 聚簇行（先尝试按唯一行级分组，避免离散行稀疏造成空桶）
	order = np.argsort(t_len)
	sorted_t = t_len[order]
	sorted_pts = shell_pts[order]

	row_centers = []
	row_t = []
	row_widths = []
	tol = 0.03
	start = 0
	n = len(sorted_t)
	while start < n:
		end = start + 1
		while end < n and (sorted_t[end] - sorted_t[start]) <= tol:
			end += 1
		group_pts = sorted_pts[start:end]
		row_centers.append(group_pts.mean(axis=0))
		row_t.append(float(sorted_t[start:end].mean()))
		if len(group_pts) >= 2:
			# 估算横向跨度：组内最远两点距离
			diffs = group_pts[:, None, :] - group_pts[None, :, :]
			d_mat = np.linalg.norm(diffs, axis=2)
			row_widths.append(float(d_mat.max()))
		start = end

	if len(row_centers) < 2:
		return None, None

	pts_arr = np.asarray(row_centers, dtype=np.float64)
	arc = float(np.linalg.norm(np.diff(pts_arr, axis=0), axis=1).sum())
	if arc < 1e-4:
		return None, None

	resampled = _resample_uniform(pts_arr, max(3, int(num_samples)))
	width_hint = float(np.median(row_widths)) if row_widths else None
	if width_hint is not None:
		width_hint = max(0.05, min(20.0, width_hint))
	return resampled, width_hint


# ---------------------------------------------------------------------------
# Phase 2: 曲线间插值补片 (Fill / Fill Plus)、头皮防穿插与高频曲线精修算法
# ---------------------------------------------------------------------------

def _blend_overrides(ov_a, ov_b, w_b):
	"""按权重 w_b ∈ [0, 1] 混合两条引导线的单卡覆写数值。"""
	a = normalize_card_override(ov_a)
	b = normalize_card_override(ov_b)
	w_a = 1.0 - float(w_b)
	out = dict(DEFAULT_CARD_OVERRIDE)
	for key in ("width_scale", "twist_offset_deg", "twist_tip_offset_deg", "tilt_offset_deg", "arch_scale"):
		out[key] = round(a[key] * w_a + b[key] * float(w_b), 4)
	out["uv_slot_index"] = a["uv_slot_index"] if w_b < 0.5 else b["uv_slot_index"]
	out["flip_u"] = a["flip_u"] if w_b < 0.5 else b["flip_u"]
	out["frozen"] = False
	return out


def interpolate_fill_strands(
	guide_strands,
	fill_count=3,
	mode="chain",
	blend_overrides=True,
	sample_points=12,
	seed=42,
):
	"""
	在 2 条及以上引导线之间生成插值发丝（借鉴 GS CurveTools Fill/Fill Plus 与 HairCardCreator Fill）：
	- mode="chain"：按选择顺序在相邻引导线对之间均匀插值（每段插入 fill_count 条，保持弧长平滑过渡）；
	- mode="volume"：不依赖选择顺序，按质心最近邻构边/三角面，在空间体积范围内生成总共 fill_count 条插值曲线。
	"""
	guides = [g for g in (guide_strands or []) if g is not None and len(g.points) >= 2]
	k = len(guides)
	cnt = max(1, int(fill_count))
	if k < 2:
		return []

	n_pts = max(4, int(sample_points))
	resampled = [_resample_uniform(g.points, n_pts) for g in guides]
	results = []

	if mode == "volume" and k >= 3:
		# 空间体积插值（不要求选择顺序）：按曲线中点构建 k-NN 邻接三角面并均匀重心采样
		centroids = np.array([pts.mean(axis=0) for pts in resampled], dtype=np.float64)
		rng = np.random.default_rng(int(seed))
		triangles = []
		seen_tri = set()
		for i in range(k):
			dists = np.linalg.norm(centroids - centroids[i], axis=1)
			order = np.argsort(dists)
			nbrs = [int(idx) for idx in order[1:min(k, 4)]]
			for a_i in range(len(nbrs)):
				for b_i in range(a_i + 1, len(nbrs)):
					tri = tuple(sorted((i, nbrs[a_i], nbrs[b_i])))
					if tri not in seen_tri:
						seen_tri.add(tri)
						triangles.append(tri)

		if not triangles:
			triangles = [(0, 1, 2)]

		for idx in range(cnt):
			i0, i1, i2 = triangles[idx % len(triangles)]
			# 避开极端顶点重合，保持重心权重落于内部区间
			r1 = float(rng.uniform(0.12, 0.88))
			r2 = float(rng.uniform(0.12, 0.88))
			sq = math.sqrt(r1)
			w0 = 1.0 - sq
			w1 = sq * (1.0 - r2)
			w2 = sq * r2
			pts_new = w0 * resampled[i0] + w1 * resampled[i1] + w2 * resampled[i2]

			ov = None
			if blend_overrides:
				tmp_ov = _blend_overrides(guides[i0].overrides, guides[i1].overrides, w1 / max(1e-6, w0 + w1))
				ov = _blend_overrides(tmp_ov, guides[i2].overrides, w2)

			results.append(StrandInput(
				points=pts_new,
				overrides=ov,
				group_name=guides[i0].group_name,
			))
		return results

	# 默认 mode="chain"：在相邻引导线之间按均匀参数插入 cnt 条曲线
	for seg_i in range(k - 1):
		p_a = resampled[seg_i]
		p_b = resampled[seg_i + 1]
		p_prev = resampled[max(0, seg_i - 1)]
		p_next = resampled[min(k - 1, seg_i + 2)]
		use_catmull = (k >= 3)

		for j in range(1, cnt + 1):
			t = float(j) / float(cnt + 1)
			if use_catmull:
				t2 = t * t
				t3 = t2 * t
				pts_new = 0.5 * (
					(2.0 * p_a)
					+ (-p_prev + p_b) * t
					+ (2.0 * p_prev - 5.0 * p_a + 4.0 * p_b - p_next) * t2
					+ (-p_prev + 3.0 * p_a - 3.0 * p_b + p_next) * t3
				)
			else:
				pts_new = (1.0 - t) * p_a + t * p_b

			ov = _blend_overrides(guides[seg_i].overrides, guides[seg_i + 1].overrides, t) if blend_overrides else None
			results.append(StrandInput(
				points=pts_new,
				overrides=ov,
				group_name=guides[seg_i].group_name,
			))
	return results


def project_points_outside_surface(points, closest_points, closest_normals, offset_cm=0.15, pin_root=False):
	"""
	头皮/头模表面防穿插外推（借鉴 GS Fill Plus Collide 与 HairCardCreator Backstop）：
	若曲线点相对表面法线的有符号距离小于 offset_cm，则将其沿法线安全外推至表面外侧 offset_cm 处。
	"""
	pts = np.asarray(points, dtype=np.float64).copy()
	cps = np.asarray(closest_points, dtype=np.float64)
	cns = _normalize_rows(np.asarray(closest_normals, dtype=np.float64))
	if len(pts) == 0 or len(pts) != len(cps) or len(pts) != len(cns):
		return pts

	off = float(offset_cm)
	start_idx = 1 if pin_root else 0
	for i in range(start_idx, len(pts)):
		signed_dist = float(np.dot(pts[i] - cps[i], cns[i]))
		if signed_dist < off:
			pts[i] = cps[i] + cns[i] * off
	return pts


def extend_or_reduce_curve_points(points, factor=0.15, from_root=False):
	"""
	沿切线平滑延长 (factor > 0) 或缩短 (factor < 0) 曲线，保持原 CV 点数不变。
	"""
	pts = np.asarray(points, dtype=np.float64)
	n = len(pts)
	if n < 2 or abs(float(factor)) < 1e-6:
		return pts.copy()

	diffs = np.diff(pts, axis=0)
	seg_lens = np.linalg.norm(diffs, axis=1)
	cum = np.concatenate(([0.0], np.cumsum(seg_lens)))
	total = float(cum[-1])
	if total < 1e-6:
		return pts.copy()

	f = float(factor)
	if f > 0.0:
		extra = total * min(2.0, f)
		if from_root:
			tan_root = _normalize(pts[0] - pts[1], fallback=(0.0, 1.0, 0.0))
			new_end = pts[0] + tan_root * extra
			extended = np.vstack([new_end[None, :], pts])
		else:
			tan_tip = _normalize(pts[-1] - pts[-2], fallback=(0.0, -1.0, 0.0))
			new_end = pts[-1] + tan_tip * extra
			extended = np.vstack([pts, new_end[None, :]])
		return _resample_uniform(extended, n)

	# 缩短（保留至少 15% 弧长防止退化）
	trim = total * min(0.85, abs(f))
	if from_root:
		s_targets = np.linspace(trim, total, n)
	else:
		s_targets = np.linspace(0.0, total - trim, n)
	out = np.empty((n, 3), dtype=np.float64)
	for axis in range(3):
		out[:, axis] = np.interp(s_targets, cum, pts[:, axis])
	return out


def smooth_curve_points(points, iterations=2, strength=0.5, pin_root_count=1, pin_tip_count=0):
	"""
	阻尼拉普拉斯曲线平滑，支持首尾 CV 冻结（借鉴 GS CurveTools FreezeStart/End），防止发根脱离头皮。
	"""
	pts = np.asarray(points, dtype=np.float64).copy()
	n = len(pts)
	if n < 3:
		return pts

	alpha = max(0.0, min(1.0, float(strength)))
	pin_r = max(0, min(n - 1, int(pin_root_count)))
	pin_t = max(0, min(n - 1 - pin_r, int(pin_tip_count)))
	start_i = max(1, pin_r)
	end_i = min(n - 1, n - pin_t)
	if start_i >= end_i:
		return pts

	for _ in range(max(1, int(iterations))):
		nxt = pts.copy()
		for i in range(start_i, end_i):
			avg = 0.5 * (pts[i - 1] + pts[i + 1])
			nxt[i] = pts[i] + (avg - pts[i]) * alpha
		pts = nxt
	return pts


def mirror_curve_points_x(points, overrides=None):
	"""沿世界 X=0 对称面对曲线点列与单卡扭转覆写做镜像。"""
	pts = np.asarray(points, dtype=np.float64).copy()
	pts[:, 0] = -pts[:, 0]
	mirrored_ov = None
	if isinstance(overrides, dict):
		mirrored_ov = normalize_card_override(overrides)
		mirrored_ov["twist_offset_deg"] = -float(mirrored_ov["twist_offset_deg"])
		mirrored_ov["twist_tip_offset_deg"] = -float(mirrored_ov["twist_tip_offset_deg"])
		if mirrored_ov["flip_u"] is not None:
			mirrored_ov["flip_u"] = not bool(mirrored_ov["flip_u"])
	return pts, mirrored_ov


def compute_optimal_scalp_twist_offset(points, scalp_normals, config, base_twist_deg=0.0):
	"""
	计算使发片正面法线最贴合头皮表面法线的最优单卡扭转偏移角 (度, [-180, 180])。
	借鉴 GS CurveTools Orient to Normals 与 HairCardCreator Rotate to Normal。
	"""
	pts = np.asarray(points, dtype=np.float64)
	sn = np.asarray(scalp_normals, dtype=np.float64)
	if len(pts) < 2 or len(sn) < 2:
		return 0.0

	seg_len = max(1, int(config.length_segments))
	sampled_pts = resample_curve_curvature_adaptive(pts, seg_len, config.bend_bias)
	rows = len(sampled_pts)
	t_vals = np.linspace(0.0, 1.0, rows)
	if len(sn) != rows:
		t_src = np.linspace(0.0, 1.0, len(sn))
		sn_rs = np.empty((rows, 3), dtype=np.float64)
		for ax in range(3):
			sn_rs[:, ax] = np.interp(t_vals, t_src, sn[:, ax])
		sn_rs = _normalize_rows(sn_rs)
	else:
		sn_rs = _normalize_rows(sn)

	# 先以零单卡覆写求解基准标架（仅保留图层基底扭转与头皮融合）
	T, N, B = solve_rmf_frames(
		sampled_pts,
		scalp_normals=sn_rs,
		scalp_blend=config.scalp_normal_blend,
		twist_deg=float(base_twist_deg),
		twist_tip_deg=float(config.twist_tip_deg),
		tilt_deg=float(config.tilt_deg),
	)

	sin_sum = 0.0
	cos_sum = 0.0
	for i in range(rows):
		ti = T[i]
		ni = N[i]
		bi = B[i]
		target_proj = sn_rs[i] - ti * float(np.dot(sn_rs[i], ti))
		if float(np.linalg.norm(target_proj)) < 1e-6:
			continue
		target_proj = _normalize(target_proj)
		# 发根与中段权重稍高，确保发片主体紧贴头型
		w = 1.2 - 0.5 * float(t_vals[i])
		cos_sum += w * float(np.dot(target_proj, ni))
		sin_sum += w * float(np.dot(target_proj, bi))

	if abs(cos_sum) < 1e-8 and abs(sin_sum) < 1e-8:
		return 0.0
	return round(math.degrees(math.atan2(sin_sum, cos_sum)), 3)


def get_card_base_twist_deg(config, card_index):
	"""返回单卡未加覆写前的基准扭转角 (config.twist_deg + 确定性单卡随机扭转)。"""
	card_rng = np.random.default_rng([int(config.seed) & 0xFFFFFFFF, int(card_index) & 0xFFFFFFFF])
	_ = card_rng.uniform(-config.width_random, config.width_random)
	twist_rand = float(card_rng.uniform(-config.twist_random_deg, config.twist_random_deg))
	return float(config.twist_deg) + twist_rand


# ---------------------------------------------------------------------------
# Phase 3: 视口雕刻笔刷衰减求解、锁弧长约束与头皮直绘笔划重采样
# ---------------------------------------------------------------------------

def compute_curve_segment_lengths(points):
	"""返回曲线各相邻 CV 段长数组 (N-1,)。"""
	pts = np.asarray(points, dtype=np.float64)
	if len(pts) < 2:
		return np.zeros((0,), dtype=np.float64)
	return np.linalg.norm(np.diff(pts, axis=0), axis=1)


def enforce_curve_segment_lengths(points, target_seg_lengths, pin_root_count=1):
	"""
	从发根到发梢执行前向链长度约束（借鉴 HairCardCreator LockLength & GS PreserveLength），
	保持被锁定的发根 CV 不动，同时确保每段弧长恒定不拉伸变形。
	"""
	pts = np.asarray(points, dtype=np.float64).copy()
	n = len(pts)
	if n < 2 or target_seg_lengths is None or len(target_seg_lengths) < n - 1:
		return pts

	start_i = max(1, min(n - 1, int(pin_root_count)))
	for i in range(start_i, n):
		target_len = float(target_seg_lengths[i - 1])
		if target_len <= 1e-8:
			continue
		vec = pts[i] - pts[i - 1]
		cur_len = float(np.linalg.norm(vec))
		if cur_len > 1e-8:
			pts[i] = pts[i - 1] + (vec / cur_len) * target_len
	return pts


def compute_sculpt_brush_weights(
	cvs_screen_xy,
	cursor_xy,
	radius_px,
	freeze_root_count=1,
	freeze_tip_count=0,
):
	"""
	计算单条曲线所有 CV 在屏幕空间笔刷圆内的平滑余弦衰减权重 [0, 1]，
	自动将首尾冻结的 CV 权重置零（借鉴 GS FreezeStart1..3 / FreezeEnd1..3）。
	"""
	scr = np.asarray(cvs_screen_xy, dtype=np.float64)
	n = len(scr)
	if n == 0 or float(radius_px) <= 1e-3:
		return np.zeros((n,), dtype=np.float64)

	cx, cy = float(cursor_xy[0]), float(cursor_xy[1])
	r = float(radius_px)
	dx = scr[:, 0] - cx
	dy = scr[:, 1] - cy
	dists = np.sqrt(dx * dx + dy * dy)

	weights = np.zeros((n,), dtype=np.float64)
	inside = dists < r
	if np.any(inside):
		u = np.clip(dists[inside] / r, 0.0, 1.0)
		weights[inside] = 0.5 * (1.0 + np.cos(math.pi * u))

	fr = max(0, min(n, int(freeze_root_count)))
	ft = max(0, min(n - fr, int(freeze_tip_count)))
	if fr > 0:
		weights[:fr] = 0.0
	if ft > 0:
		weights[n - ft:] = 0.0
	return weights


def apply_sculpt_brush_stroke(
	cvs_world,
	cvs_screen_xy,
	cursor_xy,
	radius_px,
	delta_world,
	strength=1.0,
	freeze_root_count=1,
	freeze_tip_count=0,
	lock_length=True,
	target_seg_lengths=None,
):
	"""
	对单条发丝 CV 施加一步视口软选择雕刻位移，可选锁弧长约束。
	返回: (new_cvs_world, weights, touched_bool)
	"""
	pts = np.asarray(cvs_world, dtype=np.float64).copy()
	weights = compute_sculpt_brush_weights(
		cvs_screen_xy,
		cursor_xy,
		radius_px,
		freeze_root_count=freeze_root_count,
		freeze_tip_count=freeze_tip_count,
	)
	if len(pts) == 0 or not np.any(weights > 1e-6):
		return pts, weights, False

	seg_lens = target_seg_lengths if target_seg_lengths is not None else compute_curve_segment_lengths(pts)
	delta = np.asarray(delta_world, dtype=np.float64)
	s = max(0.0, min(2.0, float(strength)))
	pts += (weights * s)[:, None] * delta[None, :]

	if lock_length:
		pts = enforce_curve_segment_lengths(pts, seg_lens, pin_root_count=max(1, int(freeze_root_count)))
	return pts, weights, True


def simplify_and_resample_stroke(raw_world_points, num_cvs=6, min_step_cm=0.15):
	"""
	将头皮表面鼠标拖拽采样到的原始 3D 轨迹去噪、轻度平滑并重采样为干净均匀的 NURBS CV 点列。
	"""
	raw = np.asarray(raw_world_points, dtype=np.float64)
	if raw.ndim != 2 or len(raw) < 2 or raw.shape[1] != 3:
		return None

	filtered = [raw[0]]
	min_d = max(1e-4, float(min_step_cm))
	for i in range(1, len(raw) - 1):
		if float(np.linalg.norm(raw[i] - filtered[-1])) >= min_d:
			filtered.append(raw[i])
	if float(np.linalg.norm(raw[-1] - filtered[-1])) >= 1e-4:
		filtered.append(raw[-1])

	if len(filtered) < 2:
		return None

	arr = np.asarray(filtered, dtype=np.float64)
	total_len = float(np.linalg.norm(np.diff(arr, axis=0), axis=1).sum())
	if total_len < 1e-3:
		return None

	if len(arr) >= 4:
		arr = smooth_curve_points(arr, iterations=1, strength=0.35, pin_root_count=1, pin_tip_count=1)
	return _resample_uniform(arr, max(3, int(num_cvs)))
