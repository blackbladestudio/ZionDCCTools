# -*- coding: utf-8 -*-
###ZSI{"name":"角色分块布料USD导出工具"}

import math
import os
import re
import sys

ZionMenuName = u"角色分块布料USD导出工具"
ZionMenuOrder = 32


class ZionClothSelectionSubset(object):
	"""承载单个导出至 USD GeomSubset (familyName='chaosSelection') 的点集或面集。"""

	def __init__(self, name, element_type, indices):
		self.name = str(name)
		self.element_type = str(element_type)  # "point" 或 "face"
		self.indices = sorted(set(int(i) for i in indices))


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
		sewings=None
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


def validate_cloth_export_bundle(sim_mesh, render_mesh, scene_unit="cm"):
	"""
	在写出 USD 前对模拟代理网格、渲染高模及区块配对关系做阻断级体检。
	返回 ZionClothValidationIssue 列表；包含任意 ERROR 时导出器应阻断导出。
	"""
	issues = []

	if scene_unit and scene_unit != "cm":
		issues.append(ZionClothValidationIssue(
			"ERROR",
			"UNIT_MISMATCH",
			u"当前场景线性单位为 '%s'，必须切换为 'cm' 以确保与 *_NonCloth.fbx 骨骼空间一致。" % scene_unit
		))

	if not sim_mesh or not sim_mesh.points or not sim_mesh.face_vertex_counts:
		issues.append(ZionClothValidationIssue("ERROR", "EMPTY_SIM_MESH", u"模拟代理网格 (SimMesh) 为空。"))
		return issues

	if not render_mesh or not render_mesh.points or not render_mesh.face_vertex_counts:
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
	render_prim_id = _sanitize_usd_identifier(render_mesh.prim_name or "RenderMesh")
	if sim_prim_id.lower() == render_prim_id.lower():
		issues.append(ZionClothValidationIssue(
			"ERROR",
			"DUPLICATE_USD_PRIM_PATH",
			u"SimMesh ('%s') 与 RenderMesh ('%s') 规范化后在 UE FName 不区分大小写规则下存在命名冲突。" % (sim_prim_id, render_prim_id)
		))

	for role_label, mesh_data, prim_id in (("SimMesh", sim_mesh, sim_prim_id), ("RenderMesh", render_mesh, render_prim_id)):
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
	for r_pat in render_mesh.patterns:
		if r_pat.explicit_sim_targets:
			for target_name in r_pat.explicit_sim_targets:
				if target_name not in sim_pattern_names:
					issues.append(ZionClothValidationIssue(
						"ERROR",
						"MISSING_EXPLICIT_SIM_TARGET",
						u"渲染区块 '%s' 显式指向了不存在的模拟区块 '%s'。" % (r_pat.block_name, target_name)
					))
				else:
					referenced_sim_patterns.add(target_name)
		elif r_pat.block_name in sim_pattern_names:
			referenced_sim_patterns.add(r_pat.block_name)
		else:
			issues.append(ZionClothValidationIssue(
				"ERROR",
				"UNPAIRED_RENDER_BLOCK",
				u"渲染区块 '%s' 未找到同名模拟区块，也未配置 1:N 显式驱动目标。" % r_pat.block_name
			))

	unused_sim_patterns = sorted(sim_pattern_names - referenced_sim_patterns)
	if unused_sim_patterns:
		issues.append(ZionClothValidationIssue(
			"WARNING",
			"UNUSED_SIM_BLOCKS",
			u"以下模拟区块未被任何渲染区块匹配或引用: %s" % ", ".join(unused_sim_patterns)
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


def _write_cloth_bundle_usda_ascii(output_path, root_prim_name, sim_mesh, render_mesh, up_axis="Z", meters_per_unit=0.01):
	"""纯 Python 标准 OpenUSD ASCII (.usda) 写出后端，不依赖 mayaUsd / pxr 二进制库即可产出 UE 5.8 直导文件。"""
	root_name = _sanitize_usd_identifier(root_prim_name)
	sim_prim_name = _sanitize_usd_identifier(sim_mesh.prim_name or "SimMesh")
	render_prim_name = _sanitize_usd_identifier(render_mesh.prim_name or "RenderMesh")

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

	def emit_mesh_block(mesh_data, prim_name, is_sim):
		if is_sim:
			lines.append('    def Mesh "%s" (' % prim_name)
			lines.append('        prepend apiSchemas = ["SimMeshDataAPI"]')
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

		pattern_api = "SimPatternAPI" if is_sim else "RenderPatternAPI"
		for pat in mesh_data.patterns:
			pat_name = _sanitize_usd_identifier(pat.block_name)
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
			elem_type = "point" if sel.element_type == "point" else "face"
			sel_indices = ", ".join(str(i) for i in sel.indices)
			lines.append("")
			lines.append('        def GeomSubset "%s"' % sel_name)
			lines.append("        {")
			lines.append('            uniform token elementType = "%s"' % elem_type)
			lines.append('            uniform token familyName = "chaosSelection"')
			lines.append("            int[] indices = [%s]" % sel_indices)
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

	emit_mesh_block(sim_mesh, sim_prim_name, is_sim=True)
	lines.append("")
	emit_mesh_block(render_mesh, render_prim_name, is_sim=False)
	lines.append("}")
	lines.append("")

	out_dir = os.path.dirname(os.path.abspath(output_path))
	if out_dir and not os.path.exists(out_dir):
		os.makedirs(out_dir)

	with open(output_path, "w", encoding="utf-8", newline="\n") as fp:
		fp.write("\n".join(lines))


def _try_write_cloth_bundle_with_pxr(output_path, root_prim_name, sim_mesh, render_mesh, up_axis="Z", meters_per_unit=0.01):
	"""当 Maya Python 环境已加载 pxr (OpenUSD C++ 绑定) 时，直接支持二进制 .usdc / .usd Crate 与 .usda 写出。"""
	try:
		from pxr import Gf, Sdf, Usd, UsdGeom, Vt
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
	render_prim_name = _sanitize_usd_identifier(render_mesh.prim_name or "RenderMesh")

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

	def author_usd_mesh(mesh_data, prim_name, is_sim):
		mesh_path = root_path.AppendChild(prim_name)
		usd_mesh = UsdGeom.Mesh.Define(stage, mesh_path)
		prim = usd_mesh.GetPrim()
		if is_sim:
			prepend_api_schema(prim, "SimMeshDataAPI")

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

		pattern_api = "SimPatternAPI" if is_sim else "RenderPatternAPI"
		for pat in mesh_data.patterns:
			pat_name = _sanitize_usd_identifier(pat.block_name)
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
			subset = UsdGeom.Subset.Define(stage, mesh_path.AppendChild(sel_name))
			elem_token = UsdGeom.Tokens.point if sel.element_type == "point" else UsdGeom.Tokens.face
			subset.CreateElementTypeAttr().Set(elem_token)
			subset.CreateFamilyNameAttr().Set("chaosSelection")
			subset.CreateIndicesAttr().Set(Vt.IntArray(sel.indices))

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

	author_usd_mesh(sim_mesh, sim_prim_name, is_sim=True)
	author_usd_mesh(render_mesh, render_prim_name, is_sim=False)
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
	prefer_pxr=True
):
	"""
	执行导出前体检并写出符合 UE 5.8 Interchange OpenUSD 契约的布料资产文件。
	若体检存在 ERROR，抛出 ValueError 并附带全部错误明细。
	"""
	issues = validate_cloth_export_bundle(sim_mesh, render_mesh, scene_unit=scene_unit)
	errors = [item for item in issues if item.severity == "ERROR"]
	if errors:
		err_text = "\n".join(str(e) for e in errors)
		raise ValueError(u"布料拓扑或配对体检未通过，已阻断导出:\n" + err_text)

	ext = os.path.splitext(output_path)[1].lower()
	if prefer_pxr and ext in (".usd", ".usdc", ".usda"):
		if _try_write_cloth_bundle_with_pxr(output_path, root_prim_name, sim_mesh, render_mesh, up_axis=up_axis, meters_per_unit=meters_per_unit):
			return issues

	# pxr 未安装时：.usdc 自动改写为标准 ASCII OpenUSD（.usd 扩展名在 OpenUSD 中原生兼容 ASCII 头 #usda 1.0）
	if ext == ".usdc":
		raise RuntimeError(u"当前 Python 环境未加载 pxr (mayaUsd)，无法写出二进制 .usdc，请改存为 .usd 或 .usda。")

	_write_cloth_bundle_usda_ascii(output_path, root_prim_name, sim_mesh, render_mesh, up_axis=up_axis, meters_per_unit=meters_per_unit)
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


def _extract_maya_combined_mesh(
	mesh_entries,
	prim_name,
	is_sim,
	selection_sets=None,
	color_set_weight_names=None,
	sim_group_by_parent=None,
	up_axis="Z"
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

	temp_nodes_to_cleanup = []
	try:
		for block_name, src_transform in mesh_entries:
			src_long = mc.ls(src_transform, long=True)[0]
			dup_nodes = mc.duplicate(src_long, returnRootsOnly=True)
			work_transform = mc.ls(dup_nodes[0], long=True)[0]
			temp_nodes_to_cleanup.append(work_transform)

			# 在三角化前将命中原节点的面选区同步到克隆副本的临时 Set，利用 polyTriangulate 自动维护拆分后的全部子三角面索引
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

			uv_set_names = fn_mesh.getUVSetNames() or []
			active_uv_set = uv_set_names[0] if uv_set_names else None
			if active_uv_set:
				u_arr, v_arr = fn_mesh.getUVs(active_uv_set)
				for u_val, v_val in zip(u_arr, v_arr):
					combined_uvs.append((float(u_val), float(v_val)))

			block_face_indices = []
			for poly_idx in range(num_local_polys):
				poly_verts = fn_mesh.getPolygonVertices(poly_idx)
				combined_counts.append(len(poly_verts))
				for lv in poly_verts:
					combined_indices.append(vtx_offset + int(lv))
				if active_uv_set:
					for corner_i in range(len(poly_verts)):
						uv_id = fn_mesh.getPolygonUVid(poly_idx, corner_i, active_uv_set)
						combined_face_uv_indices.append(uv_offset + int(uv_id))
				block_face_indices.append(face_offset + poly_idx)

			explicit_targets = []
			if not is_sim:
				if mc.attributeQuery("zionSimTargets", node=src_long, exists=True):
					attr_val = mc.getAttr(src_long + ".zionSimTargets") or ""
					explicit_targets = [t.strip() for t in attr_val.split(",") if t.strip()]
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
			sewings=sewings
		)
	finally:
		for tmp in temp_nodes_to_cleanup:
			if mc.objExists(tmp):
				mc.delete(tmp)


def scan_maya_cloth_scene(only_selected=False):
	"""扫描当前 Maya 场景中符合 Render_<Block> / Sim_<Block> 命名的网格节点、自定义 Sets 及顶点颜色权重层。"""
	import maya.cmds as mc

	candidates = mc.ls(selection=True, long=True) if only_selected else mc.ls(type="transform", long=True)
	render_entries = []
	sim_entries = []
	sim_group_by_parent = {}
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
		if role == "render":
			render_entries.append((block_name, node))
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
		"selection_sets": sorted(user_sets),
		"weight_color_sets": sorted(color_sets),
		"skipped_non_lod0": sorted(skipped_non_lod0),
		"scene_unit": mc.currentUnit(query=True, linear=True)
	}


def export_maya_cloth_to_usd(output_path, root_prim_name, only_selected=False, extra_sets=None, weight_color_sets=None):
	"""从当前 Maya 场景一键执行体检、后台临时三角化并写出 UE 5.8 OpenUSD 布料文件。"""
	scan = scan_maya_cloth_scene(only_selected=only_selected)
	selected_sets = extra_sets if extra_sets is not None else scan["selection_sets"]
	selected_weights = weight_color_sets if weight_color_sets is not None else scan["weight_color_sets"]

	sim_data = _extract_maya_combined_mesh(
		scan["sim_entries"],
		prim_name="SimMesh",
		is_sim=True,
		selection_sets=selected_sets,
		color_set_weight_names=selected_weights
	)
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
		scene_unit=scan["scene_unit"]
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


def ZionToolMain():
	"""Maya ZionTools 菜单入口：打开角色分块布料拓扑体检与 OpenUSD 导出窗口。"""
	import maya.cmds as mc
	import maya.OpenMayaUI as omui

	QtCore, QtWidgets, wrapInstance, ptr_cast = _get_qt_modules()
	main_win_ptr = omui.MQtUtil.mainWindow()
	parent_win = wrapInstance(ptr_cast(main_win_ptr), QtWidgets.QWidget) if main_win_ptr else None

	for child in (parent_win.children() if parent_win else []):
		if child.objectName() == "ZionChaosClothUsdExporterWin":
			child.close()
			child.deleteLater()

	dlg = QtWidgets.QDialog(parent_win)
	dlg.setObjectName("ZionChaosClothUsdExporterWin")
	dlg.setWindowTitle(u"Zion 角色分块布料 OpenUSD 导出工具 (UE 5.8 Interchange)")
	dlg.resize(620, 520)

	layout = QtWidgets.QVBoxLayout(dlg)

	form_row = QtWidgets.QHBoxLayout()
	form_row.addWidget(QtWidgets.QLabel(u"布料资产根名:"))
	root_edit = QtWidgets.QLineEdit("CA_Hero_ClothPart")
	form_row.addWidget(root_edit)
	only_sel_chk = QtWidgets.QCheckBox(u"仅扫描当前选中网格")
	form_row.addWidget(only_sel_chk)
	layout.addLayout(form_row)

	path_row = QtWidgets.QHBoxLayout()
	path_row.addWidget(QtWidgets.QLabel(u"输出 USD 路径:"))
	path_edit = QtWidgets.QLineEdit("")
	browse_btn = QtWidgets.QPushButton(u"浏览...")
	path_row.addWidget(path_edit)
	path_row.addWidget(browse_btn)
	layout.addLayout(path_row)

	log_box = QtWidgets.QPlainTextEdit()
	log_box.setReadOnly(True)
	layout.addWidget(log_box)

	btn_row = QtWidgets.QHBoxLayout()
	scan_btn = QtWidgets.QPushButton(u"1. 扫描场景与拓扑体检")
	export_btn = QtWidgets.QPushButton(u"2. 一键导出 OpenUSD (.usd / .usda)")
	btn_row.addWidget(scan_btn)
	btn_row.addWidget(export_btn)
	layout.addLayout(btn_row)

	def on_browse():
		file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
			dlg,
			u"保存 Chaos Cloth OpenUSD",
			path_edit.text() or "CA_Hero_ClothPart.usda",
			"OpenUSD Files (*.usd *.usda *.usdc)"
		)
		if file_path:
			path_edit.setText(file_path)

	def on_scan():
		scan = scan_maya_cloth_scene(only_selected=only_sel_chk.isChecked())
		report = [
			u"=== 扫描结果 (线性单位: %s | 导出源精度: LOD0，LOD1/2 由 UE 标准模板自动生成) ===" % scan["scene_unit"],
			u"渲染区块 (%d): %s" % (len(scan["render_entries"]), ", ".join(k for k, _ in scan["render_entries"]) or u"无"),
			u"模拟区块 (%d): %s" % (len(scan["sim_entries"]), ", ".join(k for k, _ in scan["sim_entries"]) or u"无"),
			u"预置选区 Sets: %s" % (", ".join(scan["selection_sets"]) or u"无 (支持 Pin_* / Sel_* / Chaos_*)"),
			u"顶点颜色权重层: %s" % (", ".join(scan["weight_color_sets"]) or u"无")
		]
		if scan.get("skipped_non_lod0"):
			report.append(u"已自动跳过非 LOD0 网格 (%d): %s" % (len(scan["skipped_non_lod0"]), ", ".join(scan["skipped_non_lod0"])))
		if scan["render_entries"] and scan["sim_entries"]:
			sim_data = _extract_maya_combined_mesh(scan["sim_entries"], "SimMesh", True, scan["selection_sets"], scan["weight_color_sets"])
			ren_data = _extract_maya_combined_mesh(scan["render_entries"], "RenderMesh", False, scan["selection_sets"], scan["weight_color_sets"], scan["sim_group_by_parent"])
			sewing_pair_count = sum(len(v) for v in sim_data.sewings.values())
			report.append(u"自动拆缝缝合对 (SewingAPI): %d" % sewing_pair_count)
			issues = validate_cloth_export_bundle(sim_data, ren_data, scene_unit=scan["scene_unit"])
			if not issues:
				report.append(u"\n[PASS] 拓扑与区块配对体检全部通过，可直接导出！")
			else:
				report.append(u"\n=== 体检告警明细 ===")
				for item in issues:
					report.append(str(item))
		log_box.setPlainText("\n".join(report))

	def on_export():
		out_file = path_edit.text().strip()
		if not out_file:
			on_browse()
			out_file = path_edit.text().strip()
		if not out_file:
			return
		try:
			issues = export_maya_cloth_to_usd(
				output_path=out_file,
				root_prim_name=root_edit.text().strip() or "CA_Hero_ClothPart",
				only_selected=only_sel_chk.isChecked()
			)
			msg = [u"[导出成功] %s" % out_file]
			for w in issues:
				msg.append(str(w))
			log_box.setPlainText("\n".join(msg))
		except Exception as exc:
			log_box.setPlainText(u"[导出失败]\n%s" % str(exc))

	browse_btn.clicked.connect(on_browse)
	scan_btn.clicked.connect(on_scan)
	export_btn.clicked.connect(on_export)

	on_scan()
	dlg.show()
	return dlg
