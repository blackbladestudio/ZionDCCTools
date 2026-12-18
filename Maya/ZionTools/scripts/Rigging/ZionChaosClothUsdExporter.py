# -*- coding: utf-8 -*-
###ZSI{"name":"角色分块布料USD导出工具"}

import json
import math
import os
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager

ZionMenuName = u"角色分块布料USD导出工具"
ZionMenuOrder = 32


STANDARD_WEIGHT_MAP_ALIASES = {
	"SimMask": "MaxDistance"
}

STANDARD_WEIGHT_MAP_PRESETS = [
	"MaxDistance",
	"BackstopDistance",
	"BackstopRadius",
	"Density",
	"InpaintMask"
]


class ZionClothSelectionSubset(object):
	"""承载单个导出至 USD GeomSubset (familyName='chaosSelection') 的点集或面集。"""

	def __init__(self, name, element_type, indices):
		self.name = str(name)
		self.element_type = str(element_type)  # "point" 或 "face"
		self.indices = sorted(set(int(i) for i in indices))


class ZionClothMaterialSubset(object):
	"""承载单个导出至 USD GeomSubset (familyName='materialBind') 的材质分区面集。"""

	def __init__(self, material_name, face_indices, unreal_material_path=None):
		self.material_name = str(material_name)
		self.face_indices = sorted(set(int(i) for i in face_indices))
		self.unreal_material_path = str(unreal_material_path) if unreal_material_path else ""


class ZionClothPatternSubset(object):
	"""承载单个模拟或渲染布料区块的子集范围与显式驱动目标。"""

	def __init__(self, block_name, face_indices, explicit_sim_targets=None, authored_weight_maps=None):
		self.block_name = str(block_name)
		self.face_indices = sorted(set(int(i) for i in face_indices))
		self.explicit_sim_targets = list(explicit_sim_targets) if explicit_sim_targets else []
		self.authored_weight_maps = sorted(set(str(w) for w in authored_weight_maps)) if authored_weight_maps else []


class ZionClothMeshData(object):
	"""
	与具体 DCC API 解耦的布料网格中间表达，便于在 Maya 环境与离线自动化测试中复用同一套拓扑体检和 USD 写出逻辑。
	- SimMesh 要求每个 3D 顶点拥有唯一 2D UV（uv_interpolation='vertex'），以满足 UE 5.8 SimMeshDataAPI 板片展开约束。
	- RenderMesh 允许 faceVarying 或 vertex UV。
	"""

	def __init__(
		self,
		prim_name,
		points,
		face_vertex_counts,
		face_vertex_indices,
		uvs,
		uv_interpolation="vertex",
		face_uv_indices=None,
		patterns=None,
		selections=None,
		weight_maps=None,
		source_block_vertex_ranges=None,
		weight_map_authored_blocks=None,
		sewings=None,
		material_subsets=None,
		skin_joints=None,
		skin_vertex_influences=None,
		skin_max_influences=8
	):
		self.prim_name = str(prim_name)
		self.points = [tuple(float(c) for c in pt) for pt in points]
		self.face_vertex_counts = [int(c) for c in face_vertex_counts]
		self.face_vertex_indices = [int(i) for i in face_vertex_indices]
		self.uvs = [tuple(float(c) for c in uv) for uv in uvs]
		self.uv_interpolation = str(uv_interpolation)
		self.face_uv_indices = [int(i) for i in face_uv_indices] if face_uv_indices is not None else None
		self.patterns = list(patterns) if patterns else []
		self.selections = list(selections) if selections else []
		self.weight_maps = dict(weight_maps) if weight_maps else {}
		self.source_block_vertex_ranges = dict(source_block_vertex_ranges) if source_block_vertex_ranges else {}
		self.sewings = {
			str(k): [(int(pair[0]), int(pair[1])) for pair in v]
			for k, v in (sewings or {}).items()
			if v
		}
		self.material_subsets = list(material_subsets) if material_subsets else []
		self.skin_joints = [str(j) for j in skin_joints] if skin_joints else []
		self.skin_vertex_influences = [list(infs) for infs in skin_vertex_influences] if skin_vertex_influences is not None else []
		self.skin_max_influences = max(1, int(skin_max_influences))
		if weight_map_authored_blocks is not None:
			self.weight_map_authored_blocks = {
				str(k): list(dict.fromkeys(str(b) for b in v))
				for k, v in weight_map_authored_blocks.items()
			}
			for pat in self.patterns:
				pat_maps = [k for k, blocks in self.weight_map_authored_blocks.items() if pat.block_name in blocks]
				if pat_maps:
					pat.authored_weight_maps = sorted(set(pat.authored_weight_maps) | set(pat_maps))
		else:
			aggregated_blocks = {}
			if any(getattr(pat, "authored_weight_maps", None) for pat in self.patterns):
				for pat in self.patterns:
					for w_name in pat.authored_weight_maps:
						aggregated_blocks.setdefault(w_name, [])
						if pat.block_name not in aggregated_blocks[w_name]:
							aggregated_blocks[w_name].append(pat.block_name)
				for w_name in self.weight_maps.keys():
					aggregated_blocks.setdefault(w_name, [])
			self.weight_map_authored_blocks = aggregated_blocks


class ZionClothValidationIssue(object):
	"""单条导出前拓扑或配对检查结果。"""

	def __init__(self, severity, code, message, components=None):
		self.severity = str(severity)  # "ERROR" 或 "WARNING"
		self.code = str(code)
		self.message = str(message)
		self.components = list(components) if components else []

	def __repr__(self):
		return "[%s][%s] %s" % (self.severity, self.code, self.message)


def _clamp01(value):
	val = float(value)
	if val < 0.0:
		return 0.0
	if val > 1.0:
		return 1.0
	return val


def _vec3_sub(a, b):
	return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _vec3_cross_len(a, b):
	cx = a[1] * b[2] - a[2] * b[1]
	cy = a[2] * b[0] - a[0] * b[2]
	cz = a[0] * b[1] - a[1] * b[0]
	return math.sqrt(cx * cx + cy * cy + cz * cz)


def detect_welded_uv_seam_vertices(points, face_vertex_counts, face_vertex_indices, uvs, face_uv_indices, uv_epsilon=1e-4):
	"""
	检测单个 3D 顶点在相邻面拐角上拥有多个不连续 2D UV 坐标的跨缝焊接点。
	UE 5.8 USD 布料导入器要求未显式配置 SewingAPI 的模拟代理区块必须沿 UV 缝切开，保证 3D 点与 2D 板片点一一对应。
	"""
	if not face_uv_indices or len(face_uv_indices) != len(face_vertex_indices):
		return []

	vertex_ref_uv = {}
	welded_seam_vertices = set()
	for corner_idx, vtx_idx in enumerate(face_vertex_indices):
		uv_idx = face_uv_indices[corner_idx]
		if uv_idx < 0 or uv_idx >= len(uvs):
			continue
		cur_uv = uvs[uv_idx]
		prev_uv = vertex_ref_uv.get(vtx_idx)
		if prev_uv is None:
			vertex_ref_uv[vtx_idx] = cur_uv
		else:
			if abs(cur_uv[0] - prev_uv[0]) > uv_epsilon or abs(cur_uv[1] - prev_uv[1]) > uv_epsilon:
				welded_seam_vertices.add(vtx_idx)

	return sorted(welded_seam_vertices)


def unweld_sim_mesh_along_uv_seams(points, face_vertex_indices, uvs, face_uv_indices, uv_epsilon=1e-4):
	"""
	在不改动 DCC 源拓扑的前提下，仅对导出缓冲中的 SimMesh 按 UV 边界拆开跨缝焊接顶点，
	保持首副本原始索引不变、新增副本追加在顶点数组末尾，并输出 SewingAPI 缝合点对以保留闭合筒状物理连续性。
	"""
	if not face_uv_indices or not uvs or len(face_uv_indices) != len(face_vertex_indices):
		return {
			"points": list(points),
			"face_vertex_indices": list(face_vertex_indices),
			"vertex_uvs": list(uvs) if len(uvs) == len(points) else [(0.0, 0.0)] * len(points),
			"new_to_orig": list(range(len(points))),
			"stitches": []
		}

	new_points = list(points)
	vertex_uvs = [(0.0, 0.0)] * len(points)
	new_to_orig = list(range(len(points)))
	orig_to_replicas = {}
	new_face_vertex_indices = []
	stitches = []

	for corner_idx, orig_vtx in enumerate(face_vertex_indices):
		uv_idx = face_uv_indices[corner_idx]
		uv = (float(uvs[uv_idx][0]), float(uvs[uv_idx][1])) if (0 <= uv_idx < len(uvs)) else (0.0, 0.0)
		replicas = orig_to_replicas.setdefault(orig_vtx, [])

		matched_idx = None
		for rep_idx, rep_uv in replicas:
			if abs(rep_uv[0] - uv[0]) <= uv_epsilon and abs(rep_uv[1] - uv[1]) <= uv_epsilon:
				matched_idx = rep_idx
				break

		if matched_idx is None:
			if not replicas:
				matched_idx = orig_vtx
				vertex_uvs[matched_idx] = uv
			else:
				matched_idx = len(new_points)
				new_points.append(points[orig_vtx])
				vertex_uvs.append(uv)
				new_to_orig.append(orig_vtx)
				stitches.append((replicas[0][0], matched_idx))
			replicas.append((matched_idx, uv))

		new_face_vertex_indices.append(matched_idx)

	return {
		"points": new_points,
		"face_vertex_indices": new_face_vertex_indices,
		"vertex_uvs": vertex_uvs,
		"new_to_orig": new_to_orig,
		"stitches": stitches
	}


def validate_cloth_export_bundle(sim_mesh, render_mesh, scene_unit="cm", skm_bindings=None):
	"""
	在写出 USD 前对模拟代理网格、渲染高模及区块配对关系做阻断级体检。
	返回 ZionClothValidationIssue 列表；包含任意 ERROR 时导出器应阻断导出。
	"""
	issues = []

	if scene_unit and scene_unit != "cm":
		issues.append(ZionClothValidationIssue(
			"ERROR",
			"UNIT_MISMATCH",
			u"当前场景线性单位为 '%s'，请切换为 cm 并核对模拟网格与角色骨架的尺寸。" % scene_unit
		))

	if not sim_mesh or not sim_mesh.points or not sim_mesh.face_vertex_counts:
		issues.append(ZionClothValidationIssue("ERROR", "EMPTY_SIM_MESH", u"模拟代理网格 (SimMesh) 为空。"))
		return issues

	if skm_bindings is not None:
		if render_mesh is not None or not skm_bindings:
			issues.append(ZionClothValidationIssue("ERROR", "INVALID_SKM_BUNDLE", u"仅模拟模式需要非空面集映射，USD 不应包含渲染几何。"))
			return issues
	elif not render_mesh or not render_mesh.points or not render_mesh.face_vertex_counts:
		issues.append(ZionClothValidationIssue("ERROR", "EMPTY_RENDER_MESH", u"渲染高模网格 (RenderMesh) 为空。"))
		return issues

	# 1. SimMesh 必须已三角化且具备有效 2D 板片 UV
	non_tri_faces = [idx for idx, cnt in enumerate(sim_mesh.face_vertex_counts) if cnt != 3]
	if non_tri_faces:
		issues.append(ZionClothValidationIssue(
			"ERROR",
			"SIM_NOT_TRIANGULATED",
			u"SimMesh 存在 %d 个非三角面（导出器应在后台克隆并三角化后再组装）。" % len(non_tri_faces)
		))

	if not sim_mesh.uvs:
		issues.append(ZionClothValidationIssue(
			"ERROR",
			"SIM_MISSING_UV",
			u"SimMesh 缺少 2D 板片 UV (primvars:st)，UE 5.8 SimMeshDataAPI 无法构建 SimVertices2D。"
		))
	else:
		if sim_mesh.face_uv_indices is not None:
			welded_vtx = detect_welded_uv_seam_vertices(
				sim_mesh.points,
				sim_mesh.face_vertex_counts,
				sim_mesh.face_vertex_indices,
				sim_mesh.uvs,
				sim_mesh.face_uv_indices
			)
			if welded_vtx:
				issues.append(ZionClothValidationIssue(
					"ERROR",
					"SIM_WELDED_ACROSS_UV_SEAM",
					u"SimMesh 检测到 %d 个跨 UV 接缝闭合焊接的 3D 顶点（数据未经导出器自动拆缝），无法直接满足 1:1 2D/3D 展开约定。" % len(welded_vtx),
					components=welded_vtx
				))
		elif sim_mesh.uv_interpolation == "vertex" and len(sim_mesh.uvs) != len(sim_mesh.points):
			issues.append(ZionClothValidationIssue(
				"ERROR",
				"SIM_UV_COUNT_MISMATCH",
				u"SimMesh vertex 插值 UV 数量 (%d) 与 3D 顶点数 (%d) 不一致。" % (len(sim_mesh.uvs), len(sim_mesh.points))
			))

	# 2. SimMesh 非流形边与退化零面积面检测
	edge_face_use = {}
	degenerate_faces = []
	cursor = 0
	for face_idx, cnt in enumerate(sim_mesh.face_vertex_counts):
		face_verts = sim_mesh.face_vertex_indices[cursor:cursor + cnt]
		cursor += cnt
		if len(set(face_verts)) < cnt:
			degenerate_faces.append(face_idx)
			continue
		if cnt == 3:
			p0 = sim_mesh.points[face_verts[0]]
			p1 = sim_mesh.points[face_verts[1]]
			p2 = sim_mesh.points[face_verts[2]]
			area2 = _vec3_cross_len(_vec3_sub(p1, p0), _vec3_sub(p2, p0))
			if area2 < 1e-5:
				degenerate_faces.append(face_idx)
		for i in range(cnt):
			v0 = face_verts[i]
			v1 = face_verts[(i + 1) % cnt]
			edge_key = (v0, v1) if v0 < v1 else (v1, v0)
			edge_face_use[edge_key] = edge_face_use.get(edge_key, 0) + 1

	non_manifold_edges = [edge for edge, count in edge_face_use.items() if count > 2]
	if non_manifold_edges:
		issues.append(ZionClothValidationIssue(
			"ERROR",
			"SIM_NON_MANIFOLD_EDGE",
			u"SimMesh 存在 %d 条共享面数 > 2 的非流形边，会导致布料物理网格拓扑损坏。" % len(non_manifold_edges)
		))

	if degenerate_faces:
		issues.append(ZionClothValidationIssue(
			"WARNING",
			"SIM_DEGENERATE_FACES",
			u"SimMesh 存在 %d 个面积趋近于 0 的退化三角形，建议在 Maya 中执行 Cleanup。" % len(degenerate_faces),
			components=degenerate_faces
		))

	# 2.5 SewingAPI 缝合点对有效性及开放边界未缝合裂口检测
	num_sim_pts = len(sim_mesh.points)
	uf_parent = list(range(num_sim_pts))

	def uf_find(x):
		while uf_parent[x] != x:
			uf_parent[x] = uf_parent[uf_parent[x]]
			x = uf_parent[x]
		return x

	def uf_union(a, b):
		ra = uf_find(a)
		rb = uf_find(b)
		if ra != rb:
			uf_parent[rb] = ra

	invalid_sewing_pairs = []
	for sew_name, pairs in sorted(getattr(sim_mesh, "sewings", {}).items()):
		for pair in pairs:
			if len(pair) != 2:
				invalid_sewing_pairs.append((sew_name, pair))
				continue
			a, b = int(pair[0]), int(pair[1])
			if a < 0 or a >= num_sim_pts or b < 0 or b >= num_sim_pts or a == b:
				invalid_sewing_pairs.append((sew_name, pair))
				continue
			pa = sim_mesh.points[a]
			pb = sim_mesh.points[b]
			delta = _vec3_sub(pa, pb)
			dist = math.sqrt(delta[0] * delta[0] + delta[1] * delta[1] + delta[2] * delta[2])
			if dist > 1e-3:
				invalid_sewing_pairs.append((sew_name, pair))
				continue
			uf_union(a, b)

	if invalid_sewing_pairs:
		issues.append(ZionClothValidationIssue(
			"ERROR",
			"SIM_INVALID_SEWING",
			u"SimMesh 存在 %d 对无效 SewingAPI 缝合点对（越界、自缝或 3D 距离超过 1e-3）。" % len(invalid_sewing_pairs)
		))

	# 检测同一 Sim 区块内部是否存在位置重合但未被 SewingAPI 关联的开放自由边，防范旧版手动切缝或遗漏缝合导致物理裂口
	face_vert_ranges = []
	cursor_f = 0
	for cnt in sim_mesh.face_vertex_counts:
		face_vert_ranges.append(sim_mesh.face_vertex_indices[cursor_f:cursor_f + cnt])
		cursor_f += cnt

	pattern_face_groups = [pat.face_indices for pat in sim_mesh.patterns] if sim_mesh.patterns else [list(range(len(face_vert_ranges)))]
	unsewn_open_seam_verts = set()
	for pat_faces in pattern_face_groups:
		boundary_verts = set()
		for fid in pat_faces:
			if fid < 0 or fid >= len(face_vert_ranges):
				continue
			f_verts = face_vert_ranges[fid]
			cnt = len(f_verts)
			for i in range(cnt):
				v0 = f_verts[i]
				v1 = f_verts[(i + 1) % cnt]
				e_key = (v0, v1) if v0 < v1 else (v1, v0)
				if edge_face_use.get(e_key, 0) == 1:
					boundary_verts.add(v0)
					boundary_verts.add(v1)
		pos_buckets = {}
		for vid in boundary_verts:
			if 0 <= vid < num_sim_pts:
				pt = sim_mesh.points[vid]
				q_key = (int(round(pt[0] / 1e-3)), int(round(pt[1] / 1e-3)), int(round(pt[2] / 1e-3)))
				pos_buckets.setdefault(q_key, []).append(vid)
		for bucket_vids in pos_buckets.values():
			if len(bucket_vids) > 1:
				roots = set(uf_find(v) for v in bucket_vids)
				if len(roots) > 1:
					unsewn_open_seam_verts.update(bucket_vids)

	if unsewn_open_seam_verts:
		issues.append(ZionClothValidationIssue(
			"WARNING",
			"SIM_OPEN_SEAM_WITHOUT_SEWING",
			u"SimMesh 检测到 %d 个同一区块内 3D 位置重合但缺少 SewingAPI 缝合的开放边界顶点（多为旧版手动沿 UV 切缝造成，模拟时会沿接缝张开；建议在 Maya 中合并重合顶点后重导由工具自动拆缝并生成缝合关系，若是刻意设计的开衩可忽略）。"
			% len(unsewn_open_seam_verts),
			components=sorted(unsewn_open_seam_verts)
		))

	# 3. 规范化 USD Prim 与权重属性命名唯一性校验（按 UE FName 不区分大小写规则阻断 Duplicate prim / 重名覆写）
	root_id = _sanitize_usd_identifier(getattr(sim_mesh, "root_prim_name", None) or "ClothRoot")
	sim_prim_id = _sanitize_usd_identifier(sim_mesh.prim_name or "SimMesh")
	render_prim_id = _sanitize_usd_identifier(render_mesh.prim_name or "RenderMesh") if render_mesh else "ClothBindings"
	if sim_prim_id.lower() == render_prim_id.lower():
		issues.append(ZionClothValidationIssue(
			"ERROR",
			"DUPLICATE_USD_PRIM_PATH",
			u"SimMesh ('%s') 与 RenderMesh ('%s') 规范化后在 UE FName 不区分大小写规则下存在命名冲突。" % (sim_prim_id, render_prim_id)
		))

	for role_label, mesh_data, prim_id in (("SimMesh", sim_mesh, sim_prim_id), ("RenderMesh", render_mesh, render_prim_id)):
		if mesh_data is None:
			continue
		seen_subsets = {}
		for pat in mesh_data.patterns:
			norm_name = _sanitize_usd_identifier(pat.block_name)
			norm_key = norm_name.lower()
			if norm_key in seen_subsets:
				issues.append(ZionClothValidationIssue(
					"ERROR",
					"DUPLICATE_USD_PRIM_PATH",
					u"%s 下存在重复区块或仅大小写不同的重名 USD GeomSubset 路径 '/%s/%s/%s'（冲突来源: '%s' 与 '%s'，UE FName 不区分大小写会导致选区覆盖）。"
					% (role_label, root_id, prim_id, norm_name, seen_subsets[norm_key], pat.block_name)
				))
			else:
				seen_subsets[norm_key] = pat.block_name

		for sel in mesh_data.selections:
			norm_sel = _sanitize_usd_identifier(sel.name)
			norm_sel_key = norm_sel.lower()
			if norm_sel_key in seen_subsets:
				issues.append(ZionClothValidationIssue(
					"ERROR",
					"DUPLICATE_USD_PRIM_PATH",
					u"%s 下选区 '%s' 与已有子集 '%s' 规范化后在 UE FName 不区分大小写规则下冲突（同为 '/%s/%s/%s'）。"
					% (role_label, sel.name, seen_subsets[norm_sel_key], root_id, prim_id, norm_sel)
				))
			else:
				seen_subsets[norm_sel_key] = sel.name

		if role_label == "SimMesh":
			for sew_name, sew_pairs in sorted(getattr(mesh_data, "sewings", {}).items()):
				if not sew_pairs:
					continue
				norm_sew = _sanitize_usd_identifier(sew_name)
				norm_sew_key = norm_sew.lower()
				if norm_sew_key in seen_subsets:
					issues.append(ZionClothValidationIssue(
						"ERROR",
						"DUPLICATE_USD_PRIM_PATH",
						u"%s 下缝合子集 '%s' 与已有子集 '%s' 规范化后在 UE FName 不区分大小写规则下冲突（同为 '/%s/%s/%s'）。"
						% (role_label, sew_name, seen_subsets[norm_sew_key], root_id, prim_id, norm_sew)
					))
				else:
					seen_subsets[norm_sew_key] = sew_name

		seen_weight_names = {}
		for map_name in sorted(mesh_data.weight_maps.keys()):
			norm_map = _sanitize_usd_identifier(map_name)
			norm_map_key = norm_map.lower()
			if norm_map_key in seen_weight_names:
				issues.append(ZionClothValidationIssue(
					"ERROR",
					"DUPLICATE_WEIGHT_PRIMVAR_NAME",
					u"%s 下权重图 '%s' 与 '%s' 规范化后在 UE FName 不区分大小写规则下同为 '%s'。"
					% (role_label, map_name, seen_weight_names[norm_map_key], norm_map)
				))
			else:
				seen_weight_names[norm_map_key] = map_name

	# 4. 区块配对完整性校验
	sim_pattern_names = set(p.block_name for p in sim_mesh.patterns)
	referenced_sim_patterns = set()
	if skm_bindings is not None:
		seen_keys = set()
		for name in skm_bindings:
			if not name or name != _sanitize_usd_identifier(name) or name.lower() in seen_keys or name.lower() == "none":
				issues.append(ZionClothValidationIssue("ERROR", "INVALID_SKM_BLOCK", u"无效或重名的 SKM 区块 %s" % name))
			seen_keys.add(name.lower())
		pairs = skm_bindings.items()
	else:
		pairs = [(p.block_name, p.explicit_sim_targets) for p in render_mesh.patterns]
	for block_name, targets in pairs:
		if targets:
			for target_name in targets:
				if target_name not in sim_pattern_names:
					issues.append(ZionClothValidationIssue(
						"ERROR",
						"MISSING_EXPLICIT_SIM_TARGET",
						u"渲染区块 '%s' 显式指向了不存在的模拟区块 '%s'。" % (block_name, target_name)
					))
				else:
					referenced_sim_patterns.add(target_name)
		elif skm_bindings is not None:
			# 显式空关系只保留骨骼蒙皮，即使存在同名模拟区块。
			continue
		elif block_name in sim_pattern_names:
			referenced_sim_patterns.add(block_name)
		else:
			issues.append(ZionClothValidationIssue(
				"ERROR",
				"UNPAIRED_RENDER_BLOCK",
				u"渲染区块 '%s' 未找到同名模拟区块，也未配置 1:N 显式驱动目标。" % block_name
			))

	unused_sim_patterns = sorted(sim_pattern_names - referenced_sim_patterns)
	if unused_sim_patterns:
		issues.append(ZionClothValidationIssue(
			"WARNING",
			"UNUSED_SIM_BLOCKS",
			u"以下模拟区块未被任何渲染区块匹配或引用: %s" % ", ".join(unused_sim_patterns)
		))

	# 5. RenderMesh 材质分区与默认材质检查（非阻断告警）
	render_mat_subsets = getattr(render_mesh, "material_subsets", None) or []
	if render_mat_subsets:
		default_mat_names = {"lambert1", "standardSurface1", "initialShadingGroup"}
		assigned_mat_faces = set()
		for mat_sub in render_mat_subsets:
			if mat_sub.material_name in default_mat_names:
				issues.append(ZionClothValidationIssue(
					"WARNING",
					"RENDER_DEFAULT_MATERIAL",
					u"RenderMesh 使用了 Maya 默认材质 '%s'，建议在 DCC 中替换为正式材质名以便 UE 匹配。" % mat_sub.material_name
				))
			assigned_mat_faces.update(mat_sub.face_indices)
		total_render_faces = len(render_mesh.face_vertex_counts)
		if len(assigned_mat_faces) < total_render_faces:
			issues.append(ZionClothValidationIssue(
				"WARNING",
				"RENDER_UNASSIGNED_MATERIAL_FACES",
				u"RenderMesh 存在 %d 个未归入任何材质分区的三角面。" % (total_render_faces - len(assigned_mat_faces))
			))

	# 6. UsdSkel 蒙皮数据一致性校验
	for role_label, mesh_data in (("SimMesh", sim_mesh), ("RenderMesh", render_mesh)):
		if mesh_data is None:
			continue
		skin_joints = getattr(mesh_data, "skin_joints", None) or []
		skin_infs = getattr(mesh_data, "skin_vertex_influences", None) or []
		if skin_infs:
			if len(skin_infs) != len(mesh_data.points):
				issues.append(ZionClothValidationIssue(
					"ERROR",
					"SKIN_VERTEX_COUNT_MISMATCH",
					u"%s 蒙皮顶点数量 (%d) 与网格顶点数 (%d) 不一致。" % (role_label, len(skin_infs), len(mesh_data.points))
				))
			else:
				num_joints = len(skin_joints)
				bad_joint_verts = 0
				for v_infs in skin_infs:
					for j_idx, w in v_infs:
						if j_idx < 0 or j_idx >= num_joints or float(w) < 0.0:
							bad_joint_verts += 1
							break
				if bad_joint_verts:
					issues.append(ZionClothValidationIssue(
						"ERROR",
						"SKIN_INVALID_JOINT_INDEX",
						u"%s 存在 %d 个包含越界骨骼索引或负权重的蒙皮顶点。" % (role_label, bad_joint_verts)
					))

	return issues


def _sanitize_usd_identifier(raw_name):
	cleaned = re.sub(r"[^A-Za-z0-9_]", "_", str(raw_name))
	if not cleaned or cleaned[0].isdigit():
		cleaned = "_" + cleaned
	return cleaned


def _format_usda_float(val):
	text = ("%.6f" % float(val)).rstrip("0").rstrip(".")
	if "." not in text:
		text += ".0"
	return text


def _normalize_joint_leaf_name(raw_joint_name):
	"""剥离 Maya DAG 路径与命名空间前缀，保留 UE Skeleton 可识别的短骨骼名。"""
	leaf = str(raw_joint_name).split("|")[-1]
	if ":" in leaf:
		leaf = leaf.rsplit(":", 1)[-1]
	return leaf


def _build_packed_skin_primvars(mesh_data):
	"""
	将每顶点变长骨骼影响列表规整为 OpenUSD SkelBindingAPI 所需的定宽扁平数组：
	返回 (joints, element_size, flat_indices, flat_weights)；无蒙皮时返回 None。
	"""
	joints = list(getattr(mesh_data, "skin_joints", None) or [])
	vertex_infs = getattr(mesh_data, "skin_vertex_influences", None) or []
	if not joints or not vertex_infs or len(vertex_infs) != len(mesh_data.points):
		return None

	max_cap = max(1, int(getattr(mesh_data, "skin_max_influences", 8)))
	normalized_per_vert = []
	element_size = 1
	for infs in vertex_infs:
		merged = {}
		for j_idx, weight in infs:
			w = float(weight)
			if w > 1e-6 and 0 <= int(j_idx) < len(joints):
				merged[int(j_idx)] = merged.get(int(j_idx), 0.0) + w
		sorted_infs = sorted(merged.items(), key=lambda item: (-item[1], item[0]))[:max_cap]
		total_w = sum(w for _, w in sorted_infs)
		if total_w > 1e-6:
			sorted_infs = [(j_idx, w / total_w) for j_idx, w in sorted_infs]
		else:
			sorted_infs = [(0, 1.0)]
		element_size = max(element_size, len(sorted_infs))
		normalized_per_vert.append(sorted_infs)

	flat_indices = []
	flat_weights = []
	for infs in normalized_per_vert:
		for slot in range(element_size):
			if slot < len(infs):
				flat_indices.append(int(infs[slot][0]))
				flat_weights.append(float(infs[slot][1]))
			else:
				flat_indices.append(0)
				flat_weights.append(0.0)

	return joints, element_size, flat_indices, flat_weights


def apply_weight_map_aliases(mesh_data, weight_map_renames=None):
	"""
	按映射表原地重命名网格的权重图层与 authored_blocks（例如将旧版 SimMask 映射为 UE 模板默认的 MaxDistance）。
	若目标名称已存在则保留原目标层不覆盖。
	"""
	if not mesh_data or not getattr(mesh_data, "weight_maps", None):
		return
	aliases = dict(STANDARD_WEIGHT_MAP_ALIASES)
	if weight_map_renames:
		aliases.update(weight_map_renames)
	for src_name, dst_name in aliases.items():
		if src_name in mesh_data.weight_maps and dst_name and dst_name not in mesh_data.weight_maps:
			mesh_data.weight_maps[dst_name] = mesh_data.weight_maps.pop(src_name)
			if src_name in mesh_data.weight_map_authored_blocks:
				mesh_data.weight_map_authored_blocks[dst_name] = mesh_data.weight_map_authored_blocks.pop(src_name)
			for pat in mesh_data.patterns:
				if src_name in pat.authored_weight_maps:
					pat.authored_weight_maps = sorted(
						(set(pat.authored_weight_maps) - {src_name}) | {dst_name}
					)


def _write_cloth_bundle_usda_ascii(output_path, root_prim_name, sim_mesh, render_mesh, up_axis="Z", meters_per_unit=0.01, skm_bindings=None):
	"""纯 Python 标准 OpenUSD ASCII (.usda) 写出后端，不依赖 mayaUsd / pxr 二进制库即可产出 UE 5.8 直导文件。"""
	root_name = _sanitize_usd_identifier(root_prim_name)
	sim_prim_name = _sanitize_usd_identifier(sim_mesh.prim_name or "SimMesh")

	lines = [
		"#usda 1.0",
		"(",
		'    defaultPrim = "%s"' % root_name,
		"    metersPerUnit = %s" % _format_usda_float(meters_per_unit),
		'    upAxis = "%s"' % up_axis,
		")",
		"",
		'def Scope "%s" (' % root_name,
		'    prepend apiSchemas = ["ClothRootAPI"]',
		")",
		"{"
	]

	sim_skin = _build_packed_skin_primvars(sim_mesh)
	render_skin = _build_packed_skin_primvars(render_mesh)
	all_skeleton_joints = []
	for skin_pack in (sim_skin, render_skin):
		if skin_pack:
			for jname in skin_pack[0]:
				if jname not in all_skeleton_joints:
					all_skeleton_joints.append(jname)

	render_materials_unique = []
	seen_mat_ids = set()
	for mat_sub in (getattr(render_mesh, "material_subsets", None) or []):
		mat_id = _sanitize_usd_identifier(mat_sub.material_name)
		if mat_id not in seen_mat_ids:
			seen_mat_ids.add(mat_id)
			render_materials_unique.append((mat_id, mat_sub))

	def emit_mesh_block(mesh_data, prim_name, is_sim, skin_pack):
		api_schemas = []
		if is_sim:
			api_schemas.append("SimMeshDataAPI")
		elif render_materials_unique:
			api_schemas.append("MaterialBindingAPI")
		if skin_pack is not None:
			api_schemas.append("SkelBindingAPI")

		if api_schemas:
			schemas_str = ", ".join('"%s"' % s for s in api_schemas)
			lines.append('    def Mesh "%s" (' % prim_name)
			lines.append('        prepend apiSchemas = [%s]' % schemas_str)
			lines.append("    )")
		else:
			lines.append('    def Mesh "%s"' % prim_name)
		lines.append("    {")

		counts_str = ", ".join(str(c) for c in mesh_data.face_vertex_counts)
		indices_str = ", ".join(str(i) for i in mesh_data.face_vertex_indices)
		points_str = ", ".join(
			"(%s, %s, %s)" % (_format_usda_float(p[0]), _format_usda_float(p[1]), _format_usda_float(p[2]))
			for p in mesh_data.points
		)
		lines.append("        int[] faceVertexCounts = [%s]" % counts_str)
		lines.append("        int[] faceVertexIndices = [%s]" % indices_str)
		lines.append("        point3f[] points = [%s]" % points_str)

		if mesh_data.uvs:
			if mesh_data.uv_interpolation == "faceVarying" and mesh_data.face_uv_indices:
				expanded_uvs = [mesh_data.uvs[idx] for idx in mesh_data.face_uv_indices]
				uv_interp = "faceVarying"
			else:
				expanded_uvs = mesh_data.uvs
				uv_interp = mesh_data.uv_interpolation or "vertex"

			uvs_str = ", ".join(
				"(%s, %s)" % (_format_usda_float(uv[0]), _format_usda_float(uv[1]))
				for uv in expanded_uvs
			)
			lines.append("        texCoord2f[] primvars:st = [%s] (" % uvs_str)
			lines.append('            interpolation = "%s"' % uv_interp)
			lines.append("        )")

		for map_name in sorted(mesh_data.weight_maps.keys()):
			clean_map_name = _sanitize_usd_identifier(map_name)
			weights = [_clamp01(w) for w in mesh_data.weight_maps[map_name]]
			weights_str = ", ".join(_format_usda_float(w) for w in weights)
			lines.append("        float[] primvars:chaos:weightMap:%s = [%s] (" % (clean_map_name, weights_str))
			lines.append('            interpolation = "vertex"')
			lines.append("        )")
			if map_name in mesh_data.weight_map_authored_blocks:
				authored_tokens = [_sanitize_usd_identifier(b) for b in mesh_data.weight_map_authored_blocks[map_name]]
				tokens_str = ", ".join('"%s"' % tok for tok in authored_tokens)
				lines.append("        uniform token[] chaos:weightMapAuthoredBlocks:%s = [%s]" % (clean_map_name, tokens_str))

		if skin_pack is not None:
			s_joints, s_elem_size, s_indices, s_weights = skin_pack
			joints_str = ", ".join('"%s"' % j for j in s_joints)
			indices_str_sk = ", ".join(str(i) for i in s_indices)
			weights_str_sk = ", ".join(_format_usda_float(w) for w in s_weights)
			lines.append("        uniform token[] skel:joints = [%s]" % joints_str)
			if all_skeleton_joints:
				lines.append("        rel skel:skeleton = </%s/Skeleton>" % root_name)
			lines.append("        int[] primvars:skel:jointIndices = [%s] (" % indices_str_sk)
			lines.append("            elementSize = %d" % s_elem_size)
			lines.append('            interpolation = "vertex"')
			lines.append("        )")
			lines.append("        float[] primvars:skel:jointWeights = [%s] (" % weights_str_sk)
			lines.append("            elementSize = %d" % s_elem_size)
			lines.append('            interpolation = "vertex"')
			lines.append("        )")

		used_child_subset_names = set()
		pattern_api = "SimPatternAPI" if is_sim else "RenderPatternAPI"
		for pat in mesh_data.patterns:
			pat_name = _sanitize_usd_identifier(pat.block_name)
			used_child_subset_names.add(pat_name)
			pat_indices = ", ".join(str(i) for i in pat.face_indices)
			lines.append("")
			lines.append('        def GeomSubset "%s" (' % pat_name)
			lines.append('            prepend apiSchemas = ["%s"]' % pattern_api)
			lines.append("        )")
			lines.append("        {")
			lines.append('            uniform token elementType = "face"')
			lines.append('            uniform token familyName = "pattern"')
			lines.append("            int[] indices = [%s]" % pat_indices)
			if not is_sim and pat.explicit_sim_targets:
				target_paths = [
					"</%s/%s/%s>" % (root_name, sim_prim_name, _sanitize_usd_identifier(t))
					for t in pat.explicit_sim_targets
				]
				lines.append("            rel chaos:simTarget = [%s]" % ", ".join(target_paths))
			lines.append("        }")

		for sel in mesh_data.selections:
			sel_name = _sanitize_usd_identifier(sel.name)
			used_child_subset_names.add(sel_name)
			elem_type = "point" if sel.element_type == "point" else "face"
			sel_indices = ", ".join(str(i) for i in sel.indices)
			lines.append("")
			lines.append('        def GeomSubset "%s"' % sel_name)
			lines.append("        {")
			lines.append('            uniform token elementType = "%s"' % elem_type)
			lines.append('            uniform token familyName = "chaosSelection"')
			lines.append("            int[] indices = [%s]" % sel_indices)
			lines.append("        }")

		if not is_sim and render_materials_unique:
			for mat_sub in (getattr(mesh_data, "material_subsets", None) or []):
				if not mat_sub.face_indices:
					continue
				mat_id = _sanitize_usd_identifier(mat_sub.material_name)
				base_sub_name = "Mat_" + mat_id
				sub_name = base_sub_name
				suffix_idx = 1
				while sub_name in used_child_subset_names:
					sub_name = "%s_%d" % (base_sub_name, suffix_idx)
					suffix_idx += 1
				used_child_subset_names.add(sub_name)
				mat_indices_str = ", ".join(str(i) for i in mat_sub.face_indices)
				lines.append("")
				lines.append('        def GeomSubset "%s" (' % sub_name)
				lines.append('            prepend apiSchemas = ["MaterialBindingAPI"]')
				lines.append("        )")
				lines.append("        {")
				lines.append('            uniform token elementType = "face"')
				lines.append('            uniform token familyName = "materialBind"')
				lines.append("            int[] indices = [%s]" % mat_indices_str)
				lines.append("            rel material:binding = </%s/Materials/%s>" % (root_name, mat_id))
				lines.append("        }")

		if is_sim:
			for sew_name, sew_pairs in sorted(mesh_data.sewings.items()):
				if not sew_pairs:
					continue
				sew_prim_name = _sanitize_usd_identifier(sew_name)
				flat_sew_indices = []
				for a, b in sew_pairs:
					flat_sew_indices.append(str(int(a)))
					flat_sew_indices.append(str(int(b)))
				lines.append("")
				lines.append('        def GeomSubset "%s" (' % sew_prim_name)
				lines.append('            prepend apiSchemas = ["SewingAPI"]')
				lines.append("        )")
				lines.append("        {")
				lines.append('            uniform token elementType = "edge"')
				lines.append('            uniform token familyName = "sewing"')
				lines.append("            int[] indices = [%s]" % ", ".join(flat_sew_indices))
				lines.append("        }")

		lines.append("    }")

	emit_mesh_block(sim_mesh, sim_prim_name, is_sim=True, skin_pack=sim_skin)
	lines.append("")
	if skm_bindings is None:
		emit_mesh_block(render_mesh, _sanitize_usd_identifier(render_mesh.prim_name or "RenderMesh"), is_sim=False, skin_pack=render_skin)
	else:
		lines.extend(['    def Scope "ClothBindings"', '    {'])
		for name, targets in sorted(skm_bindings.items()):
			paths = ["</%s/%s/%s>" % (root_name, sim_prim_name, _sanitize_usd_identifier(t)) for t in targets]
			lines.extend(['        def Scope "%s"' % name, '        {',
				'            rel chaos:simTarget = [%s]' % ", ".join(paths), '        }'])
		lines.append('    }')

	if render_materials_unique:
		lines.append("")
		lines.append('    def Scope "Materials"')
		lines.append("    {")
		for mat_id, mat_sub in render_materials_unique:
			lines.append('        def Material "%s"' % mat_id)
			lines.append("        {")
			lines.append('            custom string zion:slotName = "%s"' % mat_sub.material_name.replace('"', '\\"'))
			lines.append("            token outputs:surface.connect = </%s/Materials/%s/PreviewSurface.outputs:surface>" % (root_name, mat_id))
			if mat_sub.unreal_material_path:
				lines.append("            token outputs:unreal:surface.connect = </%s/Materials/%s/UnrealShader.outputs:surface>" % (root_name, mat_id))
			lines.append("")
			lines.append('            def Shader "PreviewSurface"')
			lines.append("            {")
			lines.append('                uniform token info:id = "UsdPreviewSurface"')
			lines.append("                color3f inputs:diffuseColor = (0.5, 0.5, 0.5)")
			lines.append("                token outputs:surface")
			lines.append("            }")
			if mat_sub.unreal_material_path:
				lines.append("")
				lines.append('            def Shader "UnrealShader"')
				lines.append("            {")
				lines.append('                uniform token info:implementationSource = "sourceAsset"')
				lines.append('                asset info:unreal:sourceAsset = @%s@' % mat_sub.unreal_material_path)
				lines.append("                token outputs:surface")
				lines.append("            }")
			lines.append("        }")
		lines.append("    }")

	if all_skeleton_joints:
		skel_joints_str = ", ".join('"%s"' % j for j in all_skeleton_joints)
		lines.append("")
		lines.append('    def Skeleton "Skeleton"')
		lines.append("    {")
		lines.append("        uniform token[] joints = [%s]" % skel_joints_str)
		lines.append("    }")

	lines.append("}")
	lines.append("")

	out_dir = os.path.dirname(os.path.abspath(output_path))
	if out_dir and not os.path.exists(out_dir):
		os.makedirs(out_dir)

	with open(output_path, "w", encoding="utf-8", newline="\n") as fp:
		fp.write("\n".join(lines))


def _try_write_cloth_bundle_with_pxr(output_path, root_prim_name, sim_mesh, render_mesh, up_axis="Z", meters_per_unit=0.01, skm_bindings=None):
	"""当 Maya Python 环境已加载 pxr (OpenUSD C++ 绑定) 时，直接支持二进制 .usdc / .usd Crate 与 .usda 写出。"""
	try:
		from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, UsdSkel, Vt
	except ImportError:
		return False

	out_dir = os.path.dirname(os.path.abspath(output_path))
	if out_dir and not os.path.exists(out_dir):
		os.makedirs(out_dir)
	if os.path.exists(output_path):
		os.remove(output_path)

	stage = Usd.Stage.CreateNew(output_path)
	UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z if up_axis.upper() == "Z" else UsdGeom.Tokens.y)
	UsdGeom.SetStageMetersPerUnit(stage, float(meters_per_unit))

	root_name = _sanitize_usd_identifier(root_prim_name)
	sim_prim_name = _sanitize_usd_identifier(sim_mesh.prim_name or "SimMesh")

	sim_skin = _build_packed_skin_primvars(sim_mesh)
	render_skin = _build_packed_skin_primvars(render_mesh)
	all_skeleton_joints = []
	for skin_pack in (sim_skin, render_skin):
		if skin_pack:
			for jname in skin_pack[0]:
				if jname not in all_skeleton_joints:
					all_skeleton_joints.append(jname)

	render_materials_unique = []
	seen_mat_ids = set()
	for mat_sub in (getattr(render_mesh, "material_subsets", None) or []):
		mat_id = _sanitize_usd_identifier(mat_sub.material_name)
		if mat_id not in seen_mat_ids:
			seen_mat_ids.add(mat_id)
			render_materials_unique.append((mat_id, mat_sub))

	def prepend_api_schema(prim, schema_name):
		# ChaosCloth 自定义 API Schema 未注册在 DCC 侧 pxr Schema Registry，直接写入 apiSchemas TokenListOp 元数据。
		existing = prim.GetMetadata("apiSchemas")
		items = list(existing.prependedItems) if existing else []
		if schema_name not in items:
			items.append(schema_name)
		list_op = Sdf.TokenListOp()
		list_op.prependedItems = items
		prim.SetMetadata("apiSchemas", list_op)

	root_path = Sdf.Path("/" + root_name)
	root_scope = UsdGeom.Scope.Define(stage, root_path)
	root_prim = root_scope.GetPrim()
	stage.SetDefaultPrim(root_prim)
	prepend_api_schema(root_prim, "ClothRootAPI")

	mat_scope_path = root_path.AppendChild("Materials")
	if render_materials_unique:
		UsdGeom.Scope.Define(stage, mat_scope_path)
		for mat_id, mat_sub in render_materials_unique:
			mat_path = mat_scope_path.AppendChild(mat_id)
			mat_prim = UsdShade.Material.Define(stage, mat_path)
			mat_prim.GetPrim().CreateAttribute("zion:slotName", Sdf.ValueTypeNames.String, True).Set(mat_sub.material_name)
			preview_shader = UsdShade.Shader.Define(stage, mat_path.AppendChild("PreviewSurface"))
			preview_shader.CreateIdAttr("UsdPreviewSurface")
			preview_shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0.5, 0.5, 0.5))
			mat_prim.CreateSurfaceOutput().ConnectToSource(preview_shader.ConnectableAPI(), "surface")
			if mat_sub.unreal_material_path:
				ue_shader = UsdShade.Shader.Define(stage, mat_path.AppendChild("UnrealShader"))
				ue_shader.SetSourceAsset(Sdf.AssetPath(mat_sub.unreal_material_path), "unreal")
				ue_shader.CreateOutput("surface", Sdf.ValueTypeNames.Token)
				mat_prim.CreateSurfaceOutput("unreal").ConnectToSource(ue_shader.ConnectableAPI(), "surface")

	skeleton_path = root_path.AppendChild("Skeleton")
	if all_skeleton_joints:
		skel_prim = UsdSkel.Skeleton.Define(stage, skeleton_path)
		skel_prim.CreateJointsAttr().Set(Vt.TokenArray(all_skeleton_joints))

	def author_usd_mesh(mesh_data, prim_name, is_sim, skin_pack):
		mesh_path = root_path.AppendChild(prim_name)
		usd_mesh = UsdGeom.Mesh.Define(stage, mesh_path)
		prim = usd_mesh.GetPrim()
		if is_sim:
			prepend_api_schema(prim, "SimMeshDataAPI")
		elif render_materials_unique:
			UsdShade.MaterialBindingAPI.Apply(prim)

		usd_mesh.CreateFaceVertexCountsAttr().Set(Vt.IntArray(mesh_data.face_vertex_counts))
		usd_mesh.CreateFaceVertexIndicesAttr().Set(Vt.IntArray(mesh_data.face_vertex_indices))
		usd_mesh.CreatePointsAttr().Set(Vt.Vec3fArray([Gf.Vec3f(*pt) for pt in mesh_data.points]))

		primvars_api = UsdGeom.PrimvarsAPI(usd_mesh)
		if mesh_data.uvs:
			if mesh_data.uv_interpolation == "faceVarying" and mesh_data.face_uv_indices:
				expanded_uvs = [Gf.Vec2f(*mesh_data.uvs[idx]) for idx in mesh_data.face_uv_indices]
				st_primvar = primvars_api.CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.faceVarying)
				st_primvar.Set(Vt.Vec2fArray(expanded_uvs))
			else:
				interp_token = UsdGeom.Tokens.faceVarying if mesh_data.uv_interpolation == "faceVarying" else UsdGeom.Tokens.vertex
				st_primvar = primvars_api.CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, interp_token)
				st_primvar.Set(Vt.Vec2fArray([Gf.Vec2f(*uv) for uv in mesh_data.uvs]))

		for map_name in sorted(mesh_data.weight_maps.keys()):
			clean_map_name = _sanitize_usd_identifier(map_name)
			weights = [_clamp01(w) for w in mesh_data.weight_maps[map_name]]
			w_primvar = primvars_api.CreatePrimvar(
				"chaos:weightMap:" + clean_map_name,
				Sdf.ValueTypeNames.FloatArray,
				UsdGeom.Tokens.vertex
			)
			w_primvar.Set(Vt.FloatArray(weights))
			if map_name in mesh_data.weight_map_authored_blocks:
				authored_tokens = [_sanitize_usd_identifier(b) for b in mesh_data.weight_map_authored_blocks[map_name]]
				scope_attr = prim.CreateAttribute(
					"chaos:weightMapAuthoredBlocks:" + clean_map_name,
					Sdf.ValueTypeNames.TokenArray,
					True,
					UsdGeom.Sdf.VariabilityUniform if hasattr(UsdGeom, "Sdf") else Sdf.VariabilityUniform
				)
				scope_attr.Set(Vt.TokenArray(authored_tokens))

		if skin_pack is not None:
			s_joints, s_elem_size, s_indices, s_weights = skin_pack
			skel_binding = UsdSkel.BindingAPI.Apply(prim)
			skel_binding.CreateJointsAttr().Set(Vt.TokenArray(s_joints))
			if all_skeleton_joints:
				skel_binding.CreateSkeletonRel().AddTarget(skeleton_path)
			j_idx_pv = primvars_api.CreatePrimvar(
				"skel:jointIndices",
				Sdf.ValueTypeNames.IntArray,
				UsdGeom.Tokens.vertex,
				s_elem_size
			)
			j_idx_pv.Set(Vt.IntArray(s_indices))
			j_wt_pv = primvars_api.CreatePrimvar(
				"skel:jointWeights",
				Sdf.ValueTypeNames.FloatArray,
				UsdGeom.Tokens.vertex,
				s_elem_size
			)
			j_wt_pv.Set(Vt.FloatArray(s_weights))

		used_child_subset_names = set()
		pattern_api = "SimPatternAPI" if is_sim else "RenderPatternAPI"
		for pat in mesh_data.patterns:
			pat_name = _sanitize_usd_identifier(pat.block_name)
			used_child_subset_names.add(pat_name)
			subset = UsdGeom.Subset.Define(stage, mesh_path.AppendChild(pat_name))
			subset.CreateElementTypeAttr().Set(UsdGeom.Tokens.face)
			subset.CreateFamilyNameAttr().Set("pattern")
			subset.CreateIndicesAttr().Set(Vt.IntArray(pat.face_indices))
			prepend_api_schema(subset.GetPrim(), pattern_api)

			if not is_sim and pat.explicit_sim_targets:
				rel = subset.GetPrim().CreateRelationship("chaos:simTarget", custom=True)
				for target_block in pat.explicit_sim_targets:
					rel.AddTarget(root_path.AppendChild(sim_prim_name).AppendChild(_sanitize_usd_identifier(target_block)))

		for sel in mesh_data.selections:
			sel_name = _sanitize_usd_identifier(sel.name)
			used_child_subset_names.add(sel_name)
			subset = UsdGeom.Subset.Define(stage, mesh_path.AppendChild(sel_name))
			elem_token = UsdGeom.Tokens.point if sel.element_type == "point" else UsdGeom.Tokens.face
			subset.CreateElementTypeAttr().Set(elem_token)
			subset.CreateFamilyNameAttr().Set("chaosSelection")
			subset.CreateIndicesAttr().Set(Vt.IntArray(sel.indices))

		if not is_sim and render_materials_unique:
			for mat_sub in (getattr(mesh_data, "material_subsets", None) or []):
				if not mat_sub.face_indices:
					continue
				mat_id = _sanitize_usd_identifier(mat_sub.material_name)
				base_sub_name = "Mat_" + mat_id
				sub_name = base_sub_name
				suffix_idx = 1
				while sub_name in used_child_subset_names:
					sub_name = "%s_%d" % (base_sub_name, suffix_idx)
					suffix_idx += 1
				used_child_subset_names.add(sub_name)
				subset = UsdGeom.Subset.Define(stage, mesh_path.AppendChild(sub_name))
				subset.CreateElementTypeAttr().Set(UsdGeom.Tokens.face)
				subset.CreateFamilyNameAttr().Set("materialBind")
				subset.CreateIndicesAttr().Set(Vt.IntArray(mat_sub.face_indices))
				mat_binding = UsdShade.MaterialBindingAPI.Apply(subset.GetPrim())
				mat_binding.Bind(UsdShade.Material.Get(stage, mat_scope_path.AppendChild(mat_id)))

		if is_sim:
			for sew_name, sew_pairs in sorted(mesh_data.sewings.items()):
				if not sew_pairs:
					continue
				sew_prim_name = _sanitize_usd_identifier(sew_name)
				subset = UsdGeom.Subset.Define(stage, mesh_path.AppendChild(sew_prim_name))
				subset.CreateElementTypeAttr().Set("edge")
				subset.CreateFamilyNameAttr().Set("sewing")
				flat_sew_indices = []
				for a, b in sew_pairs:
					flat_sew_indices.append(int(a))
					flat_sew_indices.append(int(b))
				subset.CreateIndicesAttr().Set(Vt.IntArray(flat_sew_indices))
				prepend_api_schema(subset.GetPrim(), "SewingAPI")

	author_usd_mesh(sim_mesh, sim_prim_name, is_sim=True, skin_pack=sim_skin)
	if skm_bindings is None:
		author_usd_mesh(render_mesh, _sanitize_usd_identifier(render_mesh.prim_name or "RenderMesh"), is_sim=False, skin_pack=render_skin)
	else:
		bindings_path = root_path.AppendChild("ClothBindings")
		UsdGeom.Scope.Define(stage, bindings_path)
		for name, targets in sorted(skm_bindings.items()):
			block = UsdGeom.Scope.Define(stage, bindings_path.AppendChild(name)).GetPrim()
			block.CreateRelationship("chaos:simTarget", custom=True).SetTargets([
				root_path.AppendChild(sim_prim_name).AppendChild(_sanitize_usd_identifier(t)) for t in targets
			])
	stage.GetRootLayer().Save()
	return True


def export_cloth_bundle_to_usd(
	output_path,
	root_prim_name,
	sim_mesh,
	render_mesh,
	up_axis="Z",
	meters_per_unit=0.01,
	scene_unit="cm",
	prefer_pxr=True,
	apply_standard_weight_aliases=True,
	weight_map_renames=None,
	skm_bindings=None
):
	"""
	执行导出前体检并写出符合 UE 5.8 Interchange OpenUSD 契约的布料资产文件。
	若体检存在 ERROR，抛出 ValueError 并附带全部错误明细。
	"""
	if apply_standard_weight_aliases:
		apply_weight_map_aliases(sim_mesh, weight_map_renames=weight_map_renames)
		apply_weight_map_aliases(render_mesh, weight_map_renames=weight_map_renames)

	issues = validate_cloth_export_bundle(sim_mesh, render_mesh, scene_unit=scene_unit, skm_bindings=skm_bindings)
	errors = [item for item in issues if item.severity == "ERROR"]
	if errors:
		err_text = "\n".join(str(e) for e in errors)
		raise ValueError(u"布料拓扑或配对体检未通过，已阻断导出:\n" + err_text)

	ext = os.path.splitext(output_path)[1].lower()
	if prefer_pxr and ext in (".usd", ".usdc", ".usda"):
		if _try_write_cloth_bundle_with_pxr(output_path, root_prim_name, sim_mesh, render_mesh, up_axis=up_axis, meters_per_unit=meters_per_unit, skm_bindings=skm_bindings):
			return issues

	# pxr 未安装时：.usdc 自动改写为标准 ASCII OpenUSD（.usd 扩展名在 OpenUSD 中原生兼容 ASCII 头 #usda 1.0）
	if ext == ".usdc":
		raise RuntimeError(u"当前 Python 环境未加载 pxr (mayaUsd)，无法写出二进制 .usdc，请改存为 .usd 或 .usda。")

	_write_cloth_bundle_usda_ascii(output_path, root_prim_name, sim_mesh, render_mesh, up_axis=up_axis, meters_per_unit=meters_per_unit, skm_bindings=skm_bindings)
	return issues


# ==============================================================================
# Maya 场景扫描、临时无损三角化与 Qt 交互面板
# ==============================================================================

def _strip_lod0_affix(name_part):
	"""剥离区块名首尾可能携带的 LOD0_ 或 _LOD0 标记，归一为纯净逻辑区块名。"""
	cleaned = re.sub(r"^(?:lod0_)+", "", str(name_part), flags=re.IGNORECASE)
	cleaned = re.sub(r"(?:_lod0)+$", "", cleaned, flags=re.IGNORECASE)
	return cleaned


def _is_non_lod0_dag_path(dag_path, mc_module=None):
	"""
	判断 Maya DAG 路径是否属于非 LOD0 层级或命名（如 LOD1、LOD2、*_LOD1、LOD1_* 或 Maya lodGroup 的非 0 号子项）。
	导出源只提取基础精度 LOD0 网格，后续 LOD1/LOD2 由 UE 标准模板 Dataflow 自动派生，防止多档 LOD 混入同一 SimMesh / RenderMesh。
	"""
	segments = [seg.split(":")[-1] for seg in str(dag_path).split("|") if seg]
	for seg in segments:
		if re.search(r"(?:^|_)lod[1-9]\d*(?:$|_)", seg, flags=re.IGNORECASE):
			return True

	if mc_module is not None:
		# 检查是否挂载在 Maya lodGroup 节点的非第 0 个子槽位下
		cur = dag_path
		while True:
			parents = mc_module.listRelatives(cur, parent=True, fullPath=True) or []
			if not parents:
				break
			parent_node = parents[0]
			if mc_module.nodeType(parent_node) == "lodGroup":
				siblings = mc_module.listRelatives(parent_node, children=True, type="transform", fullPath=True) or []
				if siblings and siblings[0] != cur:
					return True
			cur = parent_node

	return False


def _parse_block_role_and_name(short_node_name):
	"""
	解析 Maya Transform 命名约定（仅接受无 LOD 后缀或显式 LOD0 网格，自动剥离 LOD0 标记）：
	- Render_<Block> / <Char>_Render_<Block> -> ("render", "<Block>", None)
	- Sim_<Block> / <Char>_Sim_<Block>       -> ("sim", "<Block>", None)
	- Sim_<ParentBlock>__<SubPart>           -> ("sim", "<ParentBlock>__<SubPart>", "<ParentBlock>") (自动归入 1:N 驱动组)
	"""
	base = short_node_name.split("|")[-1].split(":")[-1]
	if re.search(r"(?:^|_)lod[1-9]\d*(?:$|_)", base, flags=re.IGNORECASE):
		return (None, None, None)

	render_match = re.match(r"^(?:.+_)?Render_(.+)$", base, re.IGNORECASE)
	if render_match:
		clean_block = _strip_lod0_affix(render_match.group(1))
		return ("render", clean_block, None) if clean_block else (None, None, None)

	sim_match = re.match(r"^(?:.+_)?Sim_(.+)$", base, re.IGNORECASE)
	if sim_match:
		raw_sim_block = _strip_lod0_affix(sim_match.group(1))
		if not raw_sim_block:
			return (None, None, None)
		if "__" in raw_sim_block:
			parent_part, sub_part = raw_sim_block.split("__", 1)
			parent_block = _strip_lod0_affix(parent_part)
			sub_clean = _strip_lod0_affix(sub_part)
			full_sim_block = "%s__%s" % (parent_block, sub_clean)
			return ("sim", full_sim_block, parent_block)
		return ("sim", raw_sim_block, None)

	return (None, None, None)


def _extract_maya_skin_cluster_weights(src_long, num_local_verts, mc_module, check_sim_skin=False):
	"""从 Maya 源网格读取 skinCluster 骨骼路径与逐顶点 (joint_index, weight) 影响列表；无蒙皮时返回 ([], None)。"""
	if not hasattr(mc_module, "listHistory"):
		return [], None
	history = mc_module.listHistory(src_long, pdo=True) or []
	skin_clusters = [n for n in history if mc_module.nodeType(n) == "skinCluster"]
	if not skin_clusters:
		return [], None

	if check_sim_skin and len(skin_clusters) != 1:
		raise ValueError(u"模拟网格 %s 有多个 skinCluster，无法确定蒙皮来源。" % src_long)
	skin_cluster = skin_clusters[0]
	try:
		import maya.api.OpenMaya as om2
		import maya.api.OpenMayaAnim as om2_anim
		sel = om2.MSelectionList()
		sel.add(skin_cluster)
		sel.add(src_long)
		fn_skin = om2_anim.MFnSkinCluster(sel.getDependNode(0))
		dag_path = sel.getDagPath(1)
		dag_path.extendToShape()
		inf_dags = fn_skin.influenceObjects()
		joint_names = [d.fullPathName() for d in inf_dags]
		num_infs = len(joint_names)
		if num_infs <= 0:
			return [], None
		comp_fn = om2.MFnSingleIndexedComponent()
		vtx_comp = comp_fn.create(om2.MFn.kMeshVertComponent)
		comp_fn.addElements(list(range(num_local_verts)))
		weights_flat, inf_count = fn_skin.getWeights(dag_path, vtx_comp)
		if inf_count <= 0:
			return [], None
		per_vert = []
		for v_idx in range(num_local_verts):
			base = v_idx * inf_count
			v_infs = []
			for j_idx in range(min(num_infs, inf_count)):
				w = float(weights_flat[base + j_idx])
				if w > 1e-6:
					v_infs.append((j_idx, w))
			per_vert.append(v_infs)
		return joint_names, per_vert
	except Exception:
		if not (hasattr(mc_module, "skinCluster") and hasattr(mc_module, "skinPercent")):
			return [], None
		infs = mc_module.skinCluster(skin_cluster, query=True, influence=True) or []
		joint_names = [mc_module.ls(j, long=True)[0] for j in infs]
		if not joint_names:
			return [], None
		per_vert = []
		for v_idx in range(num_local_verts):
			vals = mc_module.skinPercent(skin_cluster, "%s.vtx[%d]" % (src_long, v_idx), query=True, value=True) or []
			v_infs = [(j_idx, float(w)) for j_idx, w in enumerate(vals) if float(w) > 1e-6]
			per_vert.append(v_infs)
		return joint_names, per_vert


def _extract_maya_mesh_material_face_sets(src_long, num_orig_faces, mc_module):
	"""
	查询 Maya 源网格的面级着色组分配：返回 [(mat_name, unreal_mat_path, face_id_list_or_None), ...]。
	当整个网格仅绑定单一材质时，face_id_list_or_None 为 None 表示整块全选。
	"""
	if not hasattr(mc_module, "listConnections"):
		return []
	shapes = mc_module.listRelatives(src_long, shapes=True, noIntermediate=True, fullPath=True) or []
	mesh_shapes = [s for s in shapes if mc_module.nodeType(s) == "mesh"]
	if not mesh_shapes:
		return []
	shading_engines = list(dict.fromkeys(mc_module.listConnections(mesh_shapes[0], type="shadingEngine") or []))
	if not shading_engines:
		return []

	result = []
	src_face_prefix = src_long + ".f["
	for sg in shading_engines:
		mat_name = sg.rsplit(":", 1)[-1]
		unreal_mat_path = ""
		if hasattr(mc_module, "listConnections"):
			shaders = mc_module.listConnections(sg + ".surfaceShader", source=True, destination=False) or []
			if shaders:
				shader_node = shaders[0]
				mat_name = shader_node.rsplit(":", 1)[-1]
				if hasattr(mc_module, "attributeQuery") and hasattr(mc_module, "getAttr"):
					for attr_name in ("zionUnrealMaterial", "unrealMaterial"):
						if mc_module.attributeQuery(attr_name, node=shader_node, exists=True):
							val = mc_module.getAttr(shader_node + "." + attr_name) or ""
							if val:
								unreal_mat_path = str(val).strip()
								break

		sg_members = mc_module.sets(sg, query=True) or []
		expanded = mc_module.ls(sg_members, long=True, flatten=True) or []
		matched_faces = [m for m in expanded if m.startswith(src_face_prefix)]
		if matched_faces:
			result.append((mat_name, unreal_mat_path, matched_faces))
		elif any(m == src_long or m == mesh_shapes[0] for m in expanded):
			result.append((mat_name, unreal_mat_path, None))
	return result


def _extract_maya_combined_mesh(
	mesh_entries,
	prim_name,
	is_sim,
	selection_sets=None,
	color_set_weight_names=None,
	sim_group_by_parent=None,
	up_axis="Z",
	check_sim_skin=False
):
	"""
	从一组 Maya Transform 节点无损提取合并后的 ZionClothMeshData：
	- 对 SimMesh 在后台复制临时副本并执行三角化与自动 UV 拆缝（同时输出 SewingAPI 缝合对），绝不修改美术原始四边面工程节点。
	- 自动将 Maya Quick Select Sets (点/面) 与顶点颜色通道权重重映射至合并及拆缝后的全局点/面索引。
	"""
	import maya.cmds as mc
	import maya.api.OpenMaya as om2

	selection_sets = list(selection_sets) if selection_sets else []
	color_set_weight_names = list(color_set_weight_names) if color_set_weight_names else []
	sim_group_by_parent = dict(sim_group_by_parent) if sim_group_by_parent else {}

	# 读取各 Maya Set 内的原始组件成员
	raw_set_members = {}
	for set_name in selection_sets:
		if mc.objExists(set_name) and mc.nodeType(set_name) == "objectSet":
			members = mc.sets(set_name, query=True) or []
			expanded = mc.ls(members, long=True, flatten=True) or []
			raw_set_members[set_name] = set(expanded)

	combined_points = []
	combined_counts = []
	combined_indices = []
	combined_uvs = []
	combined_face_uv_indices = []
	patterns = []
	weight_maps = {w_name: [] for w_name in color_set_weight_names}
	authored_weight_names = set()
	authored_blocks_by_weight = {}
	point_selections = {}
	face_selections = {}
	material_faces_by_name = {}
	material_unreal_paths = {}
	combined_skin_joints = []
	combined_skin_joint_to_idx = {}
	combined_skin_vertex_influences = []
	joint_sources = {}
	has_any_skin = False

	temp_nodes_to_cleanup = []
	try:
		for block_name, src_transform in mesh_entries:
			src_long = mc.ls(src_transform, long=True)[0]
			dup_nodes = mc.duplicate(src_long, returnRootsOnly=True)
			work_transform = mc.ls(dup_nodes[0], long=True)[0]
			temp_nodes_to_cleanup.append(work_transform)

			# 在三角化前将命中原节点的面选区与材质面集同步到克隆副本的临时 Set，利用 polyTriangulate 自动维护拆分后的子三角面索引
			temp_face_sets = {}
			src_face_prefix = src_long + ".f["
			for set_name, member_set in raw_set_members.items():
				matched_dup_faces = [
					work_transform + ".f[" + m[len(src_face_prefix):]
					for m in member_set
					if m.startswith(src_face_prefix)
				]
				if matched_dup_faces:
					# 源集合的命名空间只用于成员查询，临时集合使用独立名称并由 Maya 自动消歧。
					tmp_set = mc.sets(matched_dup_faces, name="zionTmpFaceSet")
					temp_nodes_to_cleanup.append(tmp_set)
					temp_face_sets[set_name] = tmp_set

			temp_mat_sets = []
			if not is_sim:
				for mat_name, unreal_path, matched_faces in _extract_maya_mesh_material_face_sets(src_long, 0, mc):
					if unreal_path and mat_name not in material_unreal_paths:
						material_unreal_paths[mat_name] = unreal_path
					if matched_faces is None:
						temp_mat_sets.append((mat_name, None))
					else:
						dup_mat_faces = [
							work_transform + ".f[" + m[len(src_face_prefix):]
							for m in matched_faces
						]
						if dup_mat_faces:
							tmp_mat_set = mc.sets(dup_mat_faces, name="zionTmpMatSet")
							temp_nodes_to_cleanup.append(tmp_mat_set)
							temp_mat_sets.append((mat_name, tmp_mat_set))

			# 在克隆副本上三角化，保证点序前 N 个顶点与原网格顶点索引完全一致（polyTriangulate 仅剖分多边面，不新增或打乱原顶点）
			mc.polyTriangulate(work_transform, constructionHistory=False)

			sel_list = om2.MSelectionList()
			sel_list.add(work_transform)
			dag_path = sel_list.getDagPath(0)
			fn_mesh = om2.MFnMesh(dag_path)

			vtx_offset = len(combined_points)
			face_offset = len(combined_counts)
			uv_offset = len(combined_uvs)

			maya_pts = fn_mesh.getPoints(om2.MSpace.kWorld)
			for pt in maya_pts:
				if up_axis.upper() == "Z" and mc.upAxis(query=True, axis=True).lower() == "y":
					# Maya 默认 Y-up 转 UE Z-up (保持右手系 USD 约定: X'=X, Y'=-Z, Z'=Y)
					combined_points.append((float(pt.x), float(-pt.z), float(pt.y)))
				else:
					combined_points.append((float(pt.x), float(pt.y), float(pt.z)))

			num_local_verts = len(maya_pts)
			num_local_polys = fn_mesh.numPolygons

			block_face_indices = []
			for poly_idx in range(num_local_polys):
				poly_verts = fn_mesh.getPolygonVertices(poly_idx)
				combined_counts.append(len(poly_verts))
				for lv in poly_verts:
					combined_indices.append(vtx_offset + int(lv))
				block_face_indices.append(face_offset + poly_idx)

			# Maya 可保留空的 map1。整组渲染网格无 UV 时省略 st，避免读取不存在的面角索引。
			uv_set_names = fn_mesh.getUVSetNames() or []
			if uv_set_names:
				active_uv_set = uv_set_names[0]
				_, uv_ids = fn_mesh.getAssignedUVs(active_uv_set)
				if len(uv_ids):
					u_arr, v_arr = fn_mesh.getUVs(active_uv_set)
					combined_uvs.extend((float(u), float(v)) for u, v in zip(u_arr, v_arr))
					combined_face_uv_indices.extend(uv_offset + int(i) for i in uv_ids)
			if combined_uvs and len(combined_face_uv_indices) != len(combined_indices):
				raise ValueError(u"%s 合并到 %s 时 UV 缺失，请检查各区块的面角 UV 是否完整。" % (src_long, prim_name))

			explicit_targets = []
			if not is_sim:
				if mc.attributeQuery("zionSimTargets", node=src_long, exists=True):
					explicit_targets = _sim_targets(src_long)
				elif block_name in sim_group_by_parent:
					explicit_targets = list(sim_group_by_parent[block_name])

			# 提取顶点颜色通道作为权重图（取 R 通道），并记录当前域真实绘制过该权重层的区块
			existing_color_sets = set(fn_mesh.getColorSetNames() or [])
			block_authored_weights = []
			for w_name in color_set_weight_names:
				if w_name in existing_color_sets:
					authored_weight_names.add(w_name)
					block_authored_weights.append(w_name)
					authored_blocks_by_weight.setdefault(w_name, [])
					if block_name not in authored_blocks_by_weight[w_name]:
						authored_blocks_by_weight[w_name].append(block_name)
					colors = fn_mesh.getVertexColors(w_name)
					for c_idx in range(num_local_verts):
						c_val = colors[c_idx].r if c_idx < len(colors) else 1.0
						weight_maps[w_name].append(_clamp01(c_val))
				else:
					weight_maps[w_name].extend([1.0] * num_local_verts)

			patterns.append(ZionClothPatternSubset(
				block_name,
				block_face_indices,
				explicit_sim_targets=explicit_targets,
				authored_weight_maps=block_authored_weights
			))

			# 提取命中原节点组件的 Maya Sets（点选区与面选区）
			for set_name, member_set in raw_set_members.items():
				for local_v in range(num_local_verts):
					comp_str = "%s.vtx[%d]" % (src_long, local_v)
					if comp_str in member_set:
						point_selections.setdefault(set_name, []).append(vtx_offset + local_v)
				# 若整个网格对象直接被放入该 Set，则将该区块全部面加入面选区
				if src_long in member_set:
					face_selections.setdefault(set_name, []).extend(block_face_indices)
				elif set_name in temp_face_sets:
					tri_members = mc.sets(temp_face_sets[set_name], query=True) or []
					for fm in mc.ls(tri_members, long=True, flatten=True) or []:
						if ".f[" in fm:
							f_idx = int(fm.split(".f[", 1)[1].rstrip("]"))
							face_selections.setdefault(set_name, []).append(face_offset + f_idx)

			if not is_sim and temp_mat_sets:
				for mat_name, tmp_mat_set in temp_mat_sets:
					if tmp_mat_set is None:
						material_faces_by_name.setdefault(mat_name, []).extend(block_face_indices)
					else:
						tri_mat_members = mc.sets(tmp_mat_set, query=True) or []
						for fm in mc.ls(tri_mat_members, long=True, flatten=True) or []:
							if ".f[" in fm:
								f_idx = int(fm.split(".f[", 1)[1].rstrip("]"))
								material_faces_by_name.setdefault(mat_name, []).append(face_offset + f_idx)

			local_joints, local_skin_infs = _extract_maya_skin_cluster_weights(src_long, num_local_verts, mc, check_sim_skin)
			if local_joints and local_skin_infs and len(local_skin_infs) == num_local_verts:
				has_any_skin = True
				local_to_global_joint = []
				for path in local_joints:
					j_name = _normalize_joint_leaf_name(path)
					# UE 按去掉命名空间的骨名匹配，跨板片的不同骨骼不能合并成同一条影响。
					if check_sim_skin and joint_sources.setdefault(j_name.lower(), path) != path:
						raise ValueError(u"模拟蒙皮骨骼去除命名空间后重名 %s" % j_name)
					g_idx = combined_skin_joint_to_idx.get(j_name)
					if g_idx is None:
						g_idx = len(combined_skin_joints)
						combined_skin_joints.append(j_name)
						combined_skin_joint_to_idx[j_name] = g_idx
					local_to_global_joint.append(g_idx)
				for v_infs in local_skin_infs:
					combined_skin_vertex_influences.append([
						(local_to_global_joint[j_idx], w)
						for j_idx, w in v_infs
					])
			else:
				combined_skin_vertex_influences.extend([[]] * num_local_verts)

		# SimMesh 在临时数据层自动按 UV 缝拆开顶点并导出 SewingAPI 缝合对；必须在生成 point selections 与校验 weight maps 前扩展副本
		uv_interp = "faceVarying"
		final_uvs = combined_uvs
		final_face_uvs = combined_face_uv_indices if combined_uvs else None
		sewings = {}
		if is_sim and combined_uvs and final_face_uvs:
			orig_count = len(combined_points)
			unwelded = unweld_sim_mesh_along_uv_seams(
				combined_points,
				combined_indices,
				combined_uvs,
				final_face_uvs
			)
			combined_points = unwelded["points"]
			combined_indices = unwelded["face_vertex_indices"]
			final_uvs = unwelded["vertex_uvs"]
			final_face_uvs = None
			uv_interp = "vertex"
			new_to_orig = unwelded["new_to_orig"]
			stitches = unwelded["stitches"]
			if stitches:
				sewings["UVSeams"] = stitches

			if len(new_to_orig) > orig_count:
				orig_to_extra = {}
				for new_idx in range(orig_count, len(new_to_orig)):
					orig_to_extra.setdefault(new_to_orig[new_idx], []).append(new_idx)
				for w_list in weight_maps.values():
					if len(w_list) == orig_count:
						for new_idx in range(orig_count, len(new_to_orig)):
							w_list.append(w_list[new_to_orig[new_idx]])
				for pts in point_selections.values():
					extra_pts = []
					for ov in pts:
						if ov in orig_to_extra:
							extra_pts.extend(orig_to_extra[ov])
					if extra_pts:
						pts.extend(extra_pts)
				if has_any_skin and len(combined_skin_vertex_influences) == orig_count:
					for new_idx in range(orig_count, len(new_to_orig)):
						combined_skin_vertex_influences.append(list(combined_skin_vertex_influences[new_to_orig[new_idx]]))

		selections = []
		point_lower_keys = set(k.lower() for k in point_selections.keys())
		face_lower_keys = set(k.lower() for k in face_selections.keys())
		both_kind_lower = point_lower_keys & face_lower_keys
		for s_name, pts in sorted(point_selections.items()):
			out_sel_name = (s_name + "_Points") if s_name.lower() in both_kind_lower else s_name
			selections.append(ZionClothSelectionSubset(out_sel_name, "point", pts))
		for s_name, faces in sorted(face_selections.items()):
			out_sel_name = (s_name + "_Faces") if s_name.lower() in both_kind_lower else s_name
			selections.append(ZionClothSelectionSubset(out_sel_name, "face", faces))

		# 仅在当前域（Sim 或 Render）至少有一个区块实际绘制过该 ColorSet 时才写出对应权重 Primvar，并附带实涂区块列表防止未涂区块全 1 遮蔽对侧投影
		non_empty_weights = {
			k: v
			for k, v in weight_maps.items()
			if k in authored_weight_names and len(v) == len(combined_points)
		}
		non_empty_authored_blocks = {
			k: authored_blocks_by_weight.get(k, [])
			for k in non_empty_weights.keys()
		}
		material_subsets = [
			ZionClothMaterialSubset(
				m_name,
				m_faces,
				unreal_material_path=material_unreal_paths.get(m_name, "")
			)
			for m_name, m_faces in sorted(material_faces_by_name.items())
			if m_faces
		]

		return ZionClothMeshData(
			prim_name=prim_name,
			points=combined_points,
			face_vertex_counts=combined_counts,
			face_vertex_indices=combined_indices,
			uvs=final_uvs,
			uv_interpolation=uv_interp,
			face_uv_indices=final_face_uvs,
			patterns=patterns,
			selections=selections,
			weight_maps=non_empty_weights,
			weight_map_authored_blocks=non_empty_authored_blocks,
			sewings=sewings,
			material_subsets=material_subsets,
			skin_joints=combined_skin_joints if has_any_skin else None,
			skin_vertex_influences=combined_skin_vertex_influences if has_any_skin else None
		)
	finally:
		for tmp in temp_nodes_to_cleanup:
			if mc.objExists(tmp):
				mc.delete(tmp)


def scan_maya_cloth_scene(only_selected=False, skm_mode=False):
	"""扫描当前 Maya 场景中符合 Render_<Block> / Sim_<Block> 命名的网格节点、自定义 Sets 及顶点颜色权重层。"""
	import maya.cmds as mc

	candidates = mc.ls(selection=True, long=True) if only_selected else mc.ls(type="transform", long=True)
	render_entries = []
	sim_entries = []
	sim_group_by_parent = {}
	# 普通笔刷选区与驱动面集可以同名匹配前缀，只有显式添加驱动属性才参与绑定。
	binding_sets = {}
	marked_meshes = set()
	face_sets = {}
	render_candidates = set()
	if skm_mode:
		for name in mc.ls(type="objectSet") or []:
			if mc.nodeType(name) != "objectSet" or name in ("defaultLightSet", "defaultObjectSet"):
				continue
			members = mc.sets(name, query=True) or []
			# 首次指定绑定时，普通命名的高模还没有驱动属性。按面所属对象筛选，避免改动其他角色或模拟网格的选区。
			owners = {member.split(".", 1)[0] for member in members if ".f[" in member}
			if owners:
				face_sets[name] = set(mc.ls(sorted(owners), long=True) or [])
			if not mc.attributeQuery("zionSimTargets", node=name, exists=True):
				continue
			binding_sets[name] = mc.ls(members, flatten=True, long=True) or []
			marked_meshes.update(m.split(".", 1)[0] for m in binding_sets[name])
	color_sets = set()
	skipped_non_lod0 = []

	for node in candidates or []:
		shapes = mc.listRelatives(node, shapes=True, noIntermediate=True, fullPath=True) or []
		mesh_shapes = [s for s in shapes if mc.nodeType(s) == "mesh"]
		if not mesh_shapes:
			continue
		if _is_non_lod0_dag_path(node, mc_module=mc):
			skipped_non_lod0.append(node.split("|")[-1])
			continue
		role, block_name, parent_block = _parse_block_role_and_name(node)
		if skm_mode and role != "sim":
			render_candidates.add(node)
			render_candidates.update(mesh_shapes)
		if role == "render":
			render_entries.append((block_name, node))
		elif not role and (node in marked_meshes or marked_meshes.intersection(mesh_shapes)):
			render_entries.append((node.rsplit("|", 1)[-1], node))
		elif role == "sim":
			sim_entries.append((block_name, node))
			if parent_block:
				sim_group_by_parent.setdefault(parent_block, []).append(block_name)

		node_csets = mc.polyColorSet(node, query=True, allColorSets=True) or []
		for cs in node_csets:
			color_sets.add(cs)

	builtin_sets = {"defaultLightSet", "defaultObjectSet", "initialParticleSE", "initialShadingGroup"}
	user_sets = []
	for obj_set in mc.ls(type="objectSet") or []:
		if obj_set in builtin_sets or mc.nodeType(obj_set) == "shadingEngine":
			continue
		short_set_name = obj_set.rsplit(":", 1)[-1]
		if re.match(r"^(Pin_|Sel_|Chaos_)", short_set_name, re.IGNORECASE):
			user_sets.append(obj_set)

	render_entries.sort(key=lambda item: item[0])
	sim_entries.sort(key=lambda item: item[0])
	return {
		"render_entries": render_entries,
		"sim_entries": sim_entries,
		"sim_group_by_parent": sim_group_by_parent,
		"binding_sets": binding_sets,
		"render_face_sets": sorted(name for name, owners in face_sets.items() if not owners.isdisjoint(render_candidates)),
		"selection_sets": sorted(user_sets),
		"weight_color_sets": sorted(color_sets),
		"skipped_non_lod0": sorted(skipped_non_lod0),
		"scene_unit": mc.currentUnit(query=True, linear=True)
	}


def _parse_sim_targets(value):
	"""两种导出模式共用区块名规则，保留首次出现的顺序。"""
	return list(dict.fromkeys(t.strip() for t in value.replace(u"，", ",").split(",") if t.strip()))


def _sim_targets(node):
	import maya.cmds as mc
	return _parse_sim_targets(mc.getAttr(node + ".zionSimTargets") or "")


def _binding_input(value, available):
	"""写入场景前校验目标，只有明确清空输入框才能指定纯蒙皮。"""
	targets = _parse_sim_targets(value)
	if value.strip() and not targets:
		raise ValueError(u"请填写模拟区块名。需要纯蒙皮时请清空输入框。")
	missing = [name for name in targets if name not in available]
	if missing:
		raise ValueError(u"未扫描到模拟区块 %s。请从列表添加目标，或检查扫描范围后重新扫描。" % ", ".join(missing))
	return ",".join(targets)


def _collect_skm_blocks(scan):
	"""将显式面集与剩余 Transform 区域编成互斥面集，空目标表示纯蒙皮。"""
	import maya.cmds as mc
	bindings = {}
	faces = {}
	owners = {}
	vertex_owners = {}
	sources = {}
	sim_names = {name for name, _ in scan["sim_entries"]}
	meshes = {}
	for _, node in scan["render_entries"]:
		shapes = mc.listRelatives(node, shapes=True, noIntermediate=True, fullPath=True, type="mesh") or []
		if len(shapes) != 1:
			raise ValueError(u"每个渲染节点应只有一个可见网格 %s" % node)
		meshes[node] = meshes[shapes[0]] = node

	def add_faces(raw_name, source, targets, members):
		if not members:
			return
		key = _sanitize_usd_identifier(raw_name)
		if key.lower() in sources:
			raise ValueError(u"驱动区块重名 %s 和 %s" % (sources[key.lower()], source))
		for face in members:
			if face in owners:
				raise ValueError(u"%s 同时属于 %s 和 %s，多个目标请在同一面集内用逗号指定。" % (face, owners[face], source))
			owners[face] = source
		# 每个最终渲染顶点只能保留一份变形映射，不能将相邻区块的三角形搜索范围静默合并。
		components = mc.polyListComponentConversion(sorted(members), fromFace=True, toVertex=True)
		target_set = frozenset(targets)
		for vertex in mc.ls(components, long=True, flatten=True):
			other = vertex_owners.get(vertex)
			if other and other[1] != target_set:
				raise ValueError(u"共享顶点 %s 的驱动目标冲突，%s（%s）和 %s（%s）需要统一目标或在渲染网格上断开边界。" % (
					vertex, other[0], ", ".join(sorted(other[1])) or u"纯蒙皮", source, ", ".join(targets) or u"纯蒙皮"))
			vertex_owners[vertex] = (source, target_set)
		sources[key.lower()] = source
		faces[key] = sorted(members)
		bindings[key] = targets

	for name, members in sorted(scan["binding_sets"].items()):
		selected = set()
		for member in members:
			path, _, component = member.partition(".")
			if path not in meshes:
				continue
			mesh = meshes[path]
			if not component:
				selected.update(mc.ls(mesh + ".f[*]", long=True, flatten=True))
			elif component.startswith("f["):
				selected.add(mesh + "." + component)
			else:
				raise ValueError(u"驱动面集 %s 包含非面成员 %s" % (name, member))
		if selected:
			add_faces(name, name, _sim_targets(name), selected)

	for block, node in scan["render_entries"]:
		remaining = set(mc.ls(node + ".f[*]", flatten=True, long=True)).difference(owners)
		if not remaining:
			continue
		if mc.attributeQuery("zionSimTargets", node=node, exists=True):
			targets = _sim_targets(node)
		else:
			targets = scan["sim_group_by_parent"].get(block, [block] if block in sim_names else [])
		add_faces(block, node, targets, remaining)
	return bindings, faces


def _export_staged_fbx(scene_path, face_path, fbx_path):
	"""仅在独立 mayapy 的临时场景中三角化，保留原蒙皮、材质和骨骼层级。"""
	import maya.cmds as mc
	import maya.mel as mel
	mc.loadPlugin("fbxmaya", quiet=True)
	mc.file(scene_path, open=True, force=True, executeScriptNodes=False, prompt=False)
	with open(face_path, encoding="utf-8") as stream:
		faces = json.load(stream)
	mesh_nodes = sorted({face.split(".", 1)[0] for members in faces.values() for face in members})
	sets = []
	for key, members in faces.items():
		name = "ZionCloth_" + key
		if mc.objExists(name):
			raise ValueError(u"FBX 导出专用面集名被占用 %s" % name)
		sets.append(mc.sets(members, name=name))

	# FBX 插件三角化会沿用原面号，必须先在 Maya 中让集合跟随拓扑转换。
	for mesh in mesh_nodes:
		if mc.polyEvaluate(mesh, face=True) != mc.polyEvaluate(mesh, triangle=True):
			mc.polyTriangulate(mesh, constructionHistory=True)
			mc.bakePartialHistory(mesh, prePostDeformers=True)
	triangles = set(mc.ls([mesh + ".f[*]" for mesh in mesh_nodes], long=True, flatten=True))
	for name in sets:
		members = mc.ls(mc.sets(name, query=True) or [], long=True, flatten=True)
		if not members or not triangles.issuperset(members):
			raise RuntimeError(u"三角化后面集为空或重叠 %s" % name)
		triangles.difference_update(members)
	if triangles:
		raise RuntimeError(u"三角化后有 %d 个面缺少分区。" % len(triangles))

	mel.eval("FBXResetExport;")
	mel.eval('FBXProperty "Export|IncludeGrp|Geometry|SelectionSet" -v true;')
	for flag, value in (("Triangulate", False), ("IncludeChildren", False), ("InputConnections", False),
			("SmoothingGroups", True), ("Skins", True), ("Shapes", True)):
		mel.eval("FBXExport%s -v %s;" % (flag, str(value).lower()))
	# 仅导出蒙皮网格实际关联的骨骼树，避免将 ADV FitSkeleton 等辅助骨架带入 FBX 导致根骨重名。
	skin_joints = set()
	for mesh in mesh_nodes:
		for node in (mc.listHistory(mesh, pdo=True) or []):
			if mc.nodeType(node) == "skinCluster":
				for inf in (mc.skinCluster(node, query=True, influence=True) or []):
					skin_joints.update(mc.ls(inf, long=True) or [])
	root_joints = set()
	for jnt in skin_joints:
		cur = jnt
		while True:
			parents = mc.listRelatives(cur, parent=True, fullPath=True) or []
			if not parents or mc.nodeType(parents[0]) != "joint":
				break
			cur = parents[0]
		root_joints.add(cur)
	export_joints = set(root_joints)
	for rj in root_joints:
		export_joints.update(mc.listRelatives(rj, allDescendents=True, type="joint", fullPath=True) or [])
	joints_to_export = sorted(export_joints) if export_joints else (mc.ls(type="joint", long=True) or [])
	mc.select(mesh_nodes + joints_to_export, replace=True, noExpand=True)
	mel.eval('FBXExport -f "%s" -s;' % fbx_path.replace("\\", "/").replace('"', '\\"'))
	if not os.path.isfile(fbx_path) or not os.path.getsize(fbx_path):
		raise RuntimeError(u"FBX 插件未写出有效文件。")


@contextmanager
def _preserve_selection():
	import maya.api.OpenMaya as om
	selection = om.MGlobal.getActiveSelectionList()
	try:
		yield
	finally:
		om.MGlobal.setActiveSelectionList(selection)


def _write_skm_fbx(fbx_path, staging, scan, faces):
	"""只将待导出的模型及关联骨架复制到临时场景，隔离烘焙操作和 FBX 插件全局选项。"""
	import maya.cmds as mc
	scene_path = os.path.join(staging, "skm.mb")
	face_path = os.path.join(staging, "blocks.json")
	with open(face_path, "w", encoding="utf-8") as stream:
		json.dump(faces, stream)
	nodes = [node for _, node in scan["render_entries"]]
	mc.select(nodes, replace=True)
	mc.file(scene_path, type="mayaBinary", exportSelected=True, force=True, preserveReferences=False)
	mayapy = os.path.join(os.path.dirname(sys.executable), "mayapy.exe" if os.name == "nt" else "mayapy")
	result = subprocess.run(
		[mayapy, os.path.abspath(__file__), "--export-skm", scene_path, face_path, fbx_path],
		stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
		env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
	)
	if result.returncode or not os.path.isfile(fbx_path) or not os.path.getsize(fbx_path):
		raise RuntimeError(u"SKM 临时场景导出失败\n" + result.stdout.decode("utf-8", "replace")[-2400:])


def _publish_pair(usd_tmp, usd_path, fbx_tmp, fbx_path):
	"""先备份旧 FBX，若 USD 被占用或只读则恢复原匹配对，避免新旧文件混用。"""
	import shutil
	backup = None
	if os.path.exists(fbx_path):
		backup = usd_tmp + ".fbx.bak"
		shutil.copy2(fbx_path, backup)
	os.replace(fbx_tmp, fbx_path)
	try:
		os.replace(usd_tmp, usd_path)
	except OSError:
		if backup:
			os.replace(backup, fbx_path)
		else:
			os.remove(fbx_path)
		raise


def suggest_cloth_export_names(render_entries, scene_file=""):
	"""按项目 SK_* 组名或场景文件名推导标准 CA 根名与 SKM FBX 文件名。"""
	group_name = ""
	for _, node in render_entries or ():
		parts = [p.rsplit(":", 1)[-1] for p in node.split("|") if p]
		for part in reversed(parts[:-1] if len(parts) > 1 else parts):
			if re.match(r"^(?:SKM|SK)_", part, re.IGNORECASE):
				group_name = part
				break
		if group_name:
			break
	if group_name:
		skm_stem = _sanitize_usd_identifier(group_name)
		ca_body = re.sub(r"^(?:SKM|SK)_", "", group_name, flags=re.IGNORECASE)
		ca_body = re.sub(r"_LOD\d+$", "", ca_body, flags=re.IGNORECASE)
		part_map = {
			"upbody": "Upbody",
			"downbody": "Downbody",
			"arm": "Arm",
			"head": "Head",
			"hand": "Hand",
			"leg": "Leg",
			"body": "Body",
		}
		tokens = [t for t in ca_body.split("_") if t]
		if tokens and tokens[-1].lower() in part_map:
			tokens[-1] = part_map[tokens[-1].lower()]
		ca_root = _sanitize_usd_identifier("CA_" + "_".join(tokens)) if tokens else "CA_Hero_ClothPart"
		return ca_root, skm_stem
	if scene_file:
		base = os.path.splitext(os.path.basename(scene_file))[0]
		base = re.sub(r"_LOD\d+$", "", base, flags=re.IGNORECASE)
		if base:
			stem = _sanitize_usd_identifier(base)
			ca_stem = stem if stem.upper().startswith("CA_") else ("CA_" + re.sub(r"^(?:SKM|SK)_", "", stem, flags=re.IGNORECASE))
			sk_stem = stem if re.match(r"^(?:SKM|SK)_", stem, re.IGNORECASE) else ("SK_" + re.sub(r"^CA_", "", stem, flags=re.IGNORECASE))
			return ca_stem, sk_stem
	return "CA_Hero_ClothPart", "SK_Hero_ClothPart"


@_preserve_selection()
def export_maya_cloth_to_usd(
	output_path,
	root_prim_name,
	only_selected=False,
	extra_sets=None,
	weight_color_sets=None,
	apply_standard_weight_aliases=True,
	weight_map_renames=None,
	skm_mode=False,
	export_fbx=True,
	fbx_output_path=None
):
	"""从当前 Maya 场景一键执行体检、后台临时三角化并写出 UE 5.8 OpenUSD 布料文件。"""
	scan = scan_maya_cloth_scene(only_selected=only_selected, skm_mode=skm_mode)
	selected_sets = extra_sets if extra_sets is not None else scan["selection_sets"]
	selected_weights = weight_color_sets if weight_color_sets is not None else scan["weight_color_sets"]

	sim_data = _extract_maya_combined_mesh(
		scan["sim_entries"],
		prim_name="SimMesh",
		is_sim=True,
		selection_sets=selected_sets,
		color_set_weight_names=selected_weights,
		check_sim_skin=skm_mode
	)
	if skm_mode:
		bindings, faces = _collect_skm_blocks(scan)
		usd_path = os.path.abspath(output_path)
		if os.path.splitext(usd_path)[1].lower() not in (".usd", ".usda", ".usdc"):
			raise ValueError(u"请指定 .usd、.usda 或 .usdc 输出路径。")
		if not export_fbx:
			return export_cloth_bundle_to_usd(
				usd_path,
				root_prim_name,
				sim_data,
				None,
				scene_unit=scan["scene_unit"],
				skm_bindings=bindings,
				apply_standard_weight_aliases=apply_standard_weight_aliases,
				weight_map_renames=weight_map_renames
			)
		fbx_path = os.path.abspath(fbx_output_path) if fbx_output_path else (os.path.splitext(usd_path)[0] + ".fbx")
		directory = os.path.dirname(usd_path)
		fbx_dir = os.path.dirname(fbx_path)
		os.makedirs(directory, exist_ok=True)
		os.makedirs(fbx_dir, exist_ok=True)
		with tempfile.TemporaryDirectory(dir=directory) as staging:
			usd_tmp = os.path.join(staging, os.path.basename(usd_path))
			issues = export_cloth_bundle_to_usd(usd_tmp, root_prim_name, sim_data, None,
				scene_unit=scan["scene_unit"], skm_bindings=bindings,
				apply_standard_weight_aliases=apply_standard_weight_aliases, weight_map_renames=weight_map_renames)
			# FBX 材质中的相对贴图路径按文件所在目录计算，临时文件与成品必须同层。
			fd, fbx_tmp = tempfile.mkstemp(suffix=".fbx", dir=fbx_dir)
			os.close(fd)
			try:
				_write_skm_fbx(fbx_tmp, staging, scan, faces)
				_publish_pair(usd_tmp, usd_path, fbx_tmp, fbx_path)
			finally:
				if os.path.isfile(fbx_tmp):
					os.remove(fbx_tmp)
		return issues
	render_data = _extract_maya_combined_mesh(
		scan["render_entries"],
		prim_name="RenderMesh",
		is_sim=False,
		selection_sets=selected_sets,
		color_set_weight_names=selected_weights,
		sim_group_by_parent=scan["sim_group_by_parent"]
	)

	return export_cloth_bundle_to_usd(
		output_path=output_path,
		root_prim_name=root_prim_name,
		sim_mesh=sim_data,
		render_mesh=render_data,
		scene_unit=scan["scene_unit"],
		apply_standard_weight_aliases=apply_standard_weight_aliases,
		weight_map_renames=weight_map_renames
	)


def _get_qt_modules():
	try:
		from PySide2 import QtCore, QtWidgets
		from shiboken2 import wrapInstance
		return QtCore, QtWidgets, wrapInstance, int
	except ImportError:
		from PySide6 import QtCore, QtWidgets
		from shiboken6 import wrapInstance
		return QtCore, QtWidgets, wrapInstance, int


def build_cloth_check_rows(scan, sim_data=None, ren_data=None, bindings=None, issues=None, skm_mode=False):
	"""将扫描结果与体检问题整理为 5 列表格行，便于 CheckReport 展示与离线单测。"""
	rows = []
	scan = scan or {}
	issues = list(issues or [])
	issue_map = {getattr(it, "code", ""): it for it in issues if getattr(it, "code", "")}
	used_codes = set()

	def issue_status(item):
		sev = str(getattr(item, "severity", "WARNING")).upper()
		return "ERROR" if sev == "ERROR" else "WARN"

	# 1. 场景线性单位
	unit = scan.get("scene_unit", "cm")
	unit_issue = issue_map.get("UNIT_NOT_CM")
	if unit_issue:
		used_codes.add("UNIT_NOT_CM")
		rows.append({
			"status": issue_status(unit_issue),
			"item": u"场景单位",
			"actual": str(unit),
			"rule": u"cm（厘米）",
			"advice": u"在 Maya 设置 Windows → Settings/Preferences → Preferences → Working Units 为 centimeter。"
		})
	else:
		rows.append({
			"status": "PASS",
			"item": u"场景单位",
			"actual": str(unit),
			"rule": u"cm（厘米）",
			"advice": u"-"
		})

	# 2. 模拟代理与 UV
	sim_entries = scan.get("sim_entries") or []
	sim_names = ", ".join(k for k, _ in sim_entries) if sim_entries else u"无"
	uv_codes = [c for c in ("EMPTY_SIM_MESH", "SIM_MISSING_UV", "SIM_UV_COUNT_MISMATCH", "SIM_WELDED_ACROSS_UV_SEAM") if c in issue_map]
	if not sim_entries:
		rows.append({
			"status": "ERROR",
			"item": u"模拟代理",
			"actual": u"0 个",
			"rule": u"至少 1 个 Sim_<区块> 且 UV 完整",
			"advice": u"将代理网格命名为 Sim_<区块名> 并展开 2D UV。"
		})
	elif uv_codes:
		first = issue_map[uv_codes[0]]
		used_codes.update(uv_codes)
		rows.append({
			"status": issue_status(first),
			"item": u"模拟代理与 UV",
			"actual": sim_names,
			"rule": u"Sim_<区块> 具备完整 UV",
			"advice": getattr(first, "message", u"检查模拟网格 UV 展开。")
		})
	else:
		rows.append({
			"status": "PASS",
			"item": u"模拟代理与 UV",
			"actual": u"%d 块 (%s)" % (len(sim_entries), sim_names),
			"rule": u"Sim_<区块> 具备完整 UV",
			"advice": u"-"
		})

	# 3. 模拟拓扑与自动拆缝
	topo_codes = [c for c in ("SIM_NON_MANIFOLD_EDGE", "SIM_DEGENERATE_FACES", "SIM_OPEN_SEAM_WITHOUT_SEWING", "SIM_NOT_TRIANGULATED") if c in issue_map]
	sew_count = sum(len(v) for v in getattr(sim_data, "sewings", {}).values()) if sim_data else 0
	if topo_codes:
		worst = next((issue_map[c] for c in topo_codes if issue_status(issue_map[c]) == "ERROR"), issue_map[topo_codes[0]])
		used_codes.update(topo_codes)
		rows.append({
			"status": issue_status(worst),
			"item": u"代理拓扑与拆缝",
			"actual": u"%s（缝合 %d 对）" % (worst.code, sew_count),
			"rule": u"流形网格，闭合筒保持顶点焊接",
			"advice": getattr(worst, "message", u"在 Maya 执行 Mesh → Cleanup 清理。")
		})
	else:
		rows.append({
			"status": "PASS" if sim_data else "WARN",
			"item": u"代理拓扑与拆缝",
			"actual": u"自动缝合 %d 对" % sew_count if sim_data else u"待提取",
			"rule": u"流形网格，闭合筒保持顶点焊接",
			"advice": u"-" if sim_data else u"补齐渲染与模拟网格后重新扫描。"
		})

	# 4. 渲染分区与配对
	ren_entries = scan.get("render_entries") or []
	pair_codes = [c for c in ("EMPTY_RENDER_MESH", "RENDER_MISSING_SIM_TARGET", "UNMATCHED_RENDER_BLOCKS", "UNUSED_SIM_BLOCKS", "SKM_EMPTY_BINDINGS") if c in issue_map]
	if skm_mode:
		dyn_cnt = sum(1 for t in (bindings or {}).values() if t)
		static_cnt = max(0, len(bindings or {}) - dyn_cnt)
		actual_pair = u"动态 %d / 纯蒙皮 %d" % (dyn_cnt, static_cnt)
		rule_pair = u"模式 B：面集目标有效且无共享点冲突"
	else:
		actual_pair = u"渲染 %d 块 ↔ 模拟 %d 块" % (len(ren_entries), len(sim_entries))
		rule_pair = u"模式 A：Render_<区块> 同名或父子匹配 Sim_<区块>"
	if not ren_entries:
		rows.append({
			"status": "ERROR",
			"item": u"渲染分区与配对",
			"actual": u"0 个渲染网格",
			"rule": rule_pair,
			"advice": u"模式 A 需命名 Render_<区块>；模式 B 需在渲染高模建面集或检查选中范围。"
		})
	elif pair_codes:
		worst = next((issue_map[c] for c in pair_codes if issue_status(issue_map[c]) == "ERROR"), issue_map[pair_codes[0]])
		used_codes.update(pair_codes)
		rows.append({
			"status": issue_status(worst),
			"item": u"渲染分区与配对",
			"actual": actual_pair,
			"rule": rule_pair,
			"advice": getattr(worst, "message", u"核对渲染与模拟区块配对。")
		})
	else:
		rows.append({
			"status": "PASS",
			"item": u"渲染分区与配对",
			"actual": actual_pair,
			"rule": rule_pair,
			"advice": u"-"
		})

	# 5. 蒙皮骨骼
	if sim_data is not None:
		sim_j = len(getattr(sim_data, "skin_joints", []) or [])
		ren_j = len(getattr(ren_data, "skin_joints", []) or []) if ren_data else 0
		skin_text = u"Sim %d 根" % sim_j if skm_mode else u"Sim %d / Render %d 根" % (sim_j, ren_j)
		rows.append({
			"status": "PASS" if sim_j > 0 else "WARN",
			"item": u"蒙皮骨骼",
			"actual": skin_text,
			"rule": u"模拟网格建议单 skinCluster 绑定",
			"advice": u"-" if sim_j > 0 else u"若需直读 UsdSkel 蒙皮，请为模拟网格绑定蒙皮；否则在 UE Dataflow 传递。"
		})

	# 6. 其余未归类的告警/错误逐条附在后面
	for item in issues:
		code = getattr(item, "code", "")
		if code in used_codes:
			continue
		rows.append({
			"status": issue_status(item),
			"item": code or u"其他检查",
			"actual": getattr(item, "message", ""),
			"rule": u"UE 5.8 Interchange 规范",
			"advice": u"按提示修复后重新扫描体检。"
		})
	return rows


def create_quick_render_face_set(set_name, target_text="", available_targets=None):
	"""从当前视口选中的渲染面创建面集，并按需写入模拟区块绑定（支持撤销）。"""
	import maya.cmds as mc
	clean_name = _sanitize_usd_identifier(set_name)
	if not set_name or not set_name.strip():
		raise ValueError(u"请填写面集名称（如 Cloth_Up_Sleeve）。")
	if clean_name.lower().startswith("zioncloth_"):
		raise ValueError(u"面集名不能以 ZionCloth_ 开头（导出时自动保留）。")
	if mc.objExists(clean_name):
		raise ValueError(u"场景中已存在同名节点或面集：%s" % clean_name)
	sel = mc.ls(selection=True, flatten=True, long=True) or []
	faces = [m for m in sel if ".f[" in m]
	if not faces:
		raise ValueError(u"请先在视口选中至少一个渲染网格的面（Face 模式）。")
	value = None
	if target_text is not None and (target_text.strip() or available_targets is not None):
		if target_text.strip():
			value = _binding_input(target_text, list(available_targets or []))
	mc.undoInfo(openChunk=True, chunkName="ZionClothQuickFaceSet")
	try:
		created = mc.sets(faces, name=clean_name)
		if value is not None:
			mc.addAttr(created, longName="zionSimTargets", dataType="string")
			mc.setAttr(created + ".zionSimTargets", value, type="string")
		return created, len(faces)
	finally:
		mc.undoInfo(closeChunk=True)


def create_preset_selection_set(set_name):
	"""从当前视口选中的顶点或面创建 Pin_ / Sel_ / Chaos_ 预置选区（支持撤销）。"""
	import maya.cmds as mc
	name = (set_name or "").strip()
	if not re.match(r"^(Pin_|Sel_|Chaos_)", name, re.IGNORECASE):
		raise ValueError(u"预置选区名称必须以 Pin_、Sel_ 或 Chaos_ 开头（如 Pin_Waist）。")
	clean_name = _sanitize_usd_identifier(name)
	if mc.objExists(clean_name):
		raise ValueError(u"场景中已存在同名选区：%s" % clean_name)
	sel = mc.ls(selection=True, flatten=True, long=True) or []
	comps = [m for m in sel if ".vtx[" in m or ".f[" in m]
	if not comps:
		raise ValueError(u"请先在视口选中模拟或渲染网格上的顶点或面。")
	mc.undoInfo(openChunk=True, chunkName="ZionClothPresetSet")
	try:
		created = mc.sets(comps, name=clean_name)
		return created, len(comps)
	finally:
		mc.undoInfo(closeChunk=True)


def ensure_weight_color_set(nodes, color_set="MaxDistance", default_value=1.0):
	"""为指定网格补齐顶点颜色权重层并开启视口顶点色显示（支持撤销）。"""
	import maya.cmds as mc
	import maya.api.OpenMaya as om2
	val = _clamp01(default_value)
	updated = []
	mc.undoInfo(openChunk=True, chunkName="ZionClothEnsureColorSet")
	try:
		for node in nodes or ():
			if not mc.objExists(node):
				continue
			existing = mc.polyColorSet(node, query=True, allColorSets=True) or []
			if color_set not in existing:
				mc.polyColorSet(node, create=True, colorSet=color_set, clamped=True, rpt="RGBA")
				mc.polyColorSet(node, currentColorSet=True, colorSet=color_set)
				sel = om2.MSelectionList()
				sel.add(node)
				dag = sel.getDagPath(0)
				dag.extendToShape()
				fn = om2.MFnMesh(dag)
				num_v = fn.numVertices
				colors = om2.MColorArray([om2.MColor((val, val, val, 1.0))] * num_v)
				vids = om2.MIntArray(list(range(num_v)))
				fn.setVertexColors(colors, vids)
				updated.append(node.rsplit("|", 1)[-1])
			else:
				mc.polyColorSet(node, currentColorSet=True, colorSet=color_set)
			for shp in mc.listRelatives(node, shapes=True, noIntermediate=True, fullPath=True) or []:
				if mc.nodeType(shp) == "mesh":
					mc.setAttr(shp + ".displayColors", 1)
		return updated
	finally:
		mc.undoInfo(closeChunk=True)


def fill_selected_vertices_weight(value, color_set="MaxDistance"):
	"""对当前视口选中的顶点写入指定权重值（0=固定，1=自由），并开启显示。"""
	import maya.cmds as mc
	import maya.api.OpenMaya as om2
	val = _clamp01(value)
	sel = mc.ls(selection=True, long=True) or []
	verts = mc.polyListComponentConversion(sel, toVertex=True) if sel else []
	verts = mc.ls(verts, flatten=True, long=True) or []
	if not verts:
		raise ValueError(u"请先在视口选中要赋权的网格或顶点。")
	by_mesh = {}
	for v in verts:
		if ".vtx[" not in v:
			continue
		mesh_path, idx_part = v.split(".vtx[", 1)
		by_mesh.setdefault(mesh_path, []).append(int(idx_part.rstrip("]")))
	if not by_mesh:
		raise ValueError(u"当前选择不包含有效的网格顶点。")
	ensure_weight_color_set(list(by_mesh.keys()), color_set=color_set, default_value=1.0)
	mc.undoInfo(openChunk=True, chunkName="ZionClothFillVertexWeight")
	try:
		total = 0
		for mesh_path, indices in by_mesh.items():
			msel = om2.MSelectionList()
			msel.add(mesh_path)
			dag = msel.getDagPath(0)
			dag.extendToShape()
			fn = om2.MFnMesh(dag)
			colors = om2.MColorArray([om2.MColor((val, val, val, 1.0))] * len(indices))
			vids = om2.MIntArray(indices)
			fn.setVertexColors(colors, vids)
			total += len(indices)
		return total
	finally:
		mc.undoInfo(closeChunk=True)


def ZionToolMain(dockable=False):
	"""Maya ZionTools 菜单入口：打开角色分块布料面板（支持普通浮窗与停靠侧栏）。"""
	try:
		from Rigging import ZionChaosClothUI
	except Exception:
		ZionChaosClothUI = sys.modules.get("ZionChaosClothUI")
		if ZionChaosClothUI is None:
			import importlib.util
			ui_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ZionChaosClothUI.py")
			spec = importlib.util.spec_from_file_location("ZionChaosClothUI", ui_path)
			ZionChaosClothUI = importlib.util.module_from_spec(spec)
			sys.modules["ZionChaosClothUI"] = ZionChaosClothUI
			spec.loader.exec_module(ZionChaosClothUI)
	exporter_mod = sys.modules.get(__name__)
	if exporter_mod is None:
		from types import SimpleNamespace
		exporter_mod = SimpleNamespace(**globals())
	return ZionChaosClothUI.show_window(exporter_mod, dockable=dockable)


main = ZionToolMain


if __name__ == "__main__" and sys.argv[1:2] == ["--export-skm"]:
	import maya.standalone
	maya.standalone.initialize(name="python")
	try:
		_export_staged_fbx(*sys.argv[2:])
	finally:
		maya.standalone.uninitialize()
