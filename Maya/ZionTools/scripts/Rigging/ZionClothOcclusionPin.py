# -*- coding: utf-8 -*-
"""外层遮挡与层级约束固定工具。

通过从模拟代理向角色外侧发射多向锥形射线并与非布料蒙皮网格做近距外侧接触检测，
自动识别被腰带、护甲、外套、兜帽等蒙皮驱动网格挡住的区域，并生成 Pin_* 选区与
MaxDistance 平滑过渡权重。所有写入均复用 ZionClothWeights，保留 Undo 与 skinCluster。
"""
from collections import deque
import math
import re

if __package__:
	from . import ZionClothWeights as weights
else:
	import ZionClothWeights as weights


def _mesh_fn(node):
	import maya.cmds as mc
	import maya.api.OpenMaya as om
	shapes = mc.listRelatives(node, shapes=True, fullPath=True, noIntermediate=True, type="mesh") or []
	if not shapes:
		raise ValueError("未找到可见网格 Shape：%s" % node)
	sel = om.MSelectionList()
	sel.add(shapes[0])
	dag = sel.getDagPath(0)
	return om.MFnMesh(dag)


def _is_non_lod0(node):
	for part in node.split("|"):
		if re.search(r"(?:^|_)lod[1-9]\d*(?:$|_)", part.rsplit(":", 1)[-1], re.I):
			return True
	return False


def _is_sim_mesh(node):
	short = node.rsplit("|", 1)[-1].rsplit(":", 1)[-1]
	return bool(re.match(r"^(?:.+_)?Sim_.+$", short, re.I)) and not bool(re.match(r"^(?:.+_)?Render_.+$", short, re.I))


def _is_visible_in_hierarchy(node):
	import maya.cmds as mc
	cur = node
	while cur:
		if mc.attributeQuery("visibility", node=cur, exists=True) and not mc.getAttr(cur + ".visibility"):
			return False
		parents = mc.listRelatives(cur, parent=True, fullPath=True) or []
		cur = parents[0] if parents else ""
	return True


def _collect_cloth_face_map(mc):
	"""收集所有带 zionSimTargets 属性的 objectSet 所占用的面（映射为 transform -> set(suffix)）。"""
	cloth_faces = {}
	builtin = {"defaultLightSet", "defaultObjectSet", "initialParticleSE", "initialShadingGroup"}
	for sname in mc.ls(type="objectSet") or []:
		if sname in builtin or mc.nodeType(sname) != "objectSet":
			continue
		if not mc.attributeQuery("zionSimTargets", node=sname, exists=True):
			continue
		members = mc.sets(sname, query=True) or []
		if not members:
			continue
		for comp in mc.ls(members, long=True, flatten=True) or []:
			owner, sep, suffix = comp.partition(".")
			if not sep or not suffix.startswith("f["):
				continue
			if mc.nodeType(owner) == "mesh":
				parents = mc.listRelatives(owner, parent=True, fullPath=True) or []
				if not parents:
					continue
				owner = parents[0]
			cloth_faces.setdefault(owner, set()).add(suffix)
	return cloth_faces


def collect_static_occluders(sim_node, root=None, exclude_cloth_sets=True):
	"""收集角色根组下的非布料蒙皮网格临时副本（用于遮挡检测）。

	调用方必须在 finally 块中删除返回的临时节点列表。
	"""
	import maya.cmds as mc
	if __package__:
		from . import ZionChaosClothUsdExporter as exp
	else:
		import ZionChaosClothUsdExporter as exp

	sim_node, _ = weights._mesh(sim_node)
	if not root:
		root = exp._cloth_root(sim_node)
	if not root or not mc.objExists(root):
		raise ValueError("无法定位角色根组，请显式传入 root 或 occluder_meshes。")

	descendants = mc.listRelatives(root, allDescendents=True, type="transform", fullPath=True) or []
	candidates = sorted(set(descendants))
	cloth_faces = _collect_cloth_face_map(mc) if exclude_cloth_sets else {}

	temp_occluders = []
	try:
		for node in candidates:
			if re.match(r"^\|(?:ZionClothAux|zionClothOverlay\d*)(?:\||$)", node):
				continue
			if _is_sim_mesh(node) or _is_non_lod0(node):
				continue
			shapes = mc.listRelatives(node, shapes=True, fullPath=True, noIntermediate=True, type="mesh") or []
			if not shapes:
				continue
			if not _is_visible_in_hierarchy(node):
				continue
			total_faces = mc.polyEvaluate(node, face=True) or 0
			if total_faces <= 0:
				continue
			excluded = cloth_faces.get(node, set())
			if exclude_cloth_sets and len(excluded) >= total_faces:
				# 整块网格均为布料渲染面（如裙摆主体），跳过
				continue

			dup_name = "tmp_zion_occ_" + re.sub(r"[^A-Za-z0-9_]", "_", node.rsplit("|", 1)[-1])
			dup = mc.duplicate(node, name=dup_name, returnRootsOnly=True)[0]
			dup = mc.ls(dup, long=True)[0]
			# 若处于父组下，移到世界空间避免误删或受层级显隐干扰
			if mc.listRelatives(dup, parent=True):
				dup = mc.parent(dup, world=True)[0]
				dup = mc.ls(dup, long=True)[0]
			if excluded:
				to_delete = ["%s.%s" % (dup, suffix) for suffix in sorted(excluded)]
				mc.delete(to_delete)
			mc.delete(dup, constructionHistory=True)
			remaining = mc.polyEvaluate(dup, face=True) or 0
			if remaining <= 0:
				mc.delete(dup)
				continue
			temp_occluders.append(dup)
	except Exception:
		if temp_occluders:
			existing = [n for n in temp_occluders if mc.objExists(n)]
			if existing:
				mc.delete(existing)
		raise

	if not temp_occluders:
		raise ValueError("角色根组 %s 下未找到有效的非布料遮挡网格。" % root)
	return temp_occluders


def _y_range(pts, indices):
	if not indices:
		return None
	ys = [pts[i].y for i in indices]
	return (round(min(ys), 2), round(max(ys), 2))


def detect_occluded_vertices(
	sim_node,
	occluder_meshes,
	max_distance=10.0,
	cone_angle_deg=15.0,
	contact_tolerance=0.4,
	spine_y_cap_ratio=0.84,
	fill_trapped_pockets=True,
	min_free_ratio=0.12,
	pin_top_boundary=False,
):
	"""检测 sim_node 上被 occluder_meshes 从外侧遮挡或夹紧的顶点集合。"""
	import maya.api.OpenMaya as om

	node, shape = weights._mesh(sim_node)
	if not occluder_meshes:
		raise ValueError("请提供至少一个遮挡网格。")

	fn = weights._fn(shape)
	pts = fn.getPoints(om.MSpace.kWorld)
	nrms = fn.getVertexNormals(True, om.MSpace.kWorld)
	n_verts = len(pts)
	if n_verts == 0:
		raise ValueError("模拟代理不包含顶点：%s" % node)

	occ_fns = []
	xmin = ymin = zmin = float("inf")
	xmax = ymax = zmax = float("-inf")
	for occ in occluder_meshes:
		occ_fn = _mesh_fn(occ)
		occ_pts = occ_fn.getPoints(om.MSpace.kWorld)
		if not occ_pts:
			continue
		accel = occ_fn.autoUniformGridParams()
		occ_fns.append((occ_fn, accel))
		for p in occ_pts:
			if p.x < xmin: xmin = p.x
			if p.y < ymin: ymin = p.y
			if p.z < zmin: zmin = p.z
			if p.x > xmax: xmax = p.x
			if p.y > ymax: ymax = p.y
			if p.z > zmax: zmax = p.z

	if not occ_fns:
		raise ValueError("遮挡网格不包含有效顶点。")

	cx = 0.5 * (xmin + xmax)
	cz = 0.5 * (zmin + zmax)
	y_cap = ymin + (ymax - ymin) * float(spine_y_cap_ratio)

	sin_a = math.sin(math.radians(float(cone_angle_deg)))
	cos_a = math.cos(math.radians(float(cone_angle_deg)))
	max_dist = float(max_distance)
	contact_tol = float(contact_tolerance)

	occluded = set()
	ray_hits = 0
	contact_hits = 0

	for i in range(n_verts):
		pt = pts[i]
		radial = om.MVector(pt.x - cx, max(0.0, pt.y - y_cap), pt.z - cz)
		if radial.length() < 1e-4:
			radial = om.MVector(0.0, 1.0, 0.0)
		else:
			radial.normalize()

		n = om.MVector(nrms[i])
		if n.length() < 1e-5:
			n = radial
		else:
			n.normalize()
		if (n * radial) < 0.0:
			n = -n

		if abs(n * radial) < 0.35:
			out_dir = n * 0.4 + radial * 0.6
			if out_dir.length() < 1e-5:
				out_dir = radial
			else:
				out_dir.normalize()
		else:
			out_dir = n

		ref = om.MVector(0.0, 1.0, 0.0) if abs(out_dir.y) < 0.9 else om.MVector(1.0, 0.0, 0.0)
		t1 = (out_dir ^ ref).normalize()
		t2 = (out_dir ^ t1).normalize()
		dirs = [
			out_dir,
			(out_dir * cos_a + t1 * sin_a).normalize(),
			(out_dir * cos_a - t1 * sin_a).normalize(),
			(out_dir * cos_a + t2 * sin_a).normalize(),
			(out_dir * cos_a - t2 * sin_a).normalize(),
		]

		# 5 向锥形射线：中心命中或 >= 3/5 命中即判为外侧遮挡
		hit_count = 0
		center_hit = False
		for d_idx, d in enumerate(dirs):
			origin = om.MFloatPoint(pt.x + d.x * 0.15, pt.y + d.y * 0.15, pt.z + d.z * 0.15)
			rdir = om.MFloatVector(d.x, d.y, d.z)
			hit_any = False
			for occ_fn, accel in occ_fns:
				res = occ_fn.closestIntersection(origin, rdir, om.MSpace.kWorld, max_dist, False, accelParams=accel)
				if res and res[0] is not None and float(res[1]) > 0.0:
					hit_any = True
					break
			if hit_any:
				hit_count += 1
				if d_idx == 0:
					center_hit = True
		if center_hit or hit_count >= 3:
			occluded.add(i)
			ray_hits += 1
			continue

		# 外侧极近距离接触检测（腰带/领口夹紧区域）
		if contact_tol > 0.0:
			for occ_fn, _ in occ_fns:
				cp, _ = occ_fn.getClosestPoint(pt, om.MSpace.kWorld)
				dist = pt.distanceTo(cp)
				if dist <= contact_tol:
					to_cp = om.MVector(cp.x - pt.x, cp.y - pt.y, cp.z - pt.z)
					if (to_cp * radial) >= -0.05:
						occluded.add(i)
						contact_hits += 1
						break

	proxy_ys = [pt.y for pt in pts]
	py_min, py_max = min(proxy_ys), max(proxy_ys)
	py_span = max(py_max - py_min, 1e-4)

	top_boundary_hits = 0
	if pin_top_boundary:
		edge_faces = {}
		for fid in range(fn.numPolygons):
			fverts = list(fn.getPolygonVertices(fid))
			cnt = len(fverts)
			for k in range(cnt):
				a, b = fverts[k], fverts[(k + 1) % cnt]
				key = (a, b) if a < b else (b, a)
				edge_faces[key] = edge_faces.get(key, 0) + 1
		boundary_verts = {v for (a, b), count in edge_faces.items() if count == 1 for v in (a, b)}
		y_thresh = py_max - 0.05 * py_span
		for v in boundary_verts:
			if pts[v].y >= y_thresh and v not in occluded:
				occluded.add(v)
				top_boundary_hits += 1

	neighbors = weights._neighbors(fn)
	pinned = set(occluded)
	pocket_hits = 0

	if fill_trapped_pockets:
		free_candidates = set(range(n_verts)) - pinned
		visited = set()
		min_size = max(8, int(n_verts * float(min_free_ratio)))
		hem_y_thresh = py_min + 0.15 * py_span
		for start in free_candidates:
			if start in visited:
				continue
			comp = []
			q = deque([start])
			visited.add(start)
			while q:
				cur = q.popleft()
				comp.append(cur)
				for nxt in neighbors[cur]:
					if nxt in free_candidates and nxt not in visited:
						visited.add(nxt)
						q.append(nxt)
			is_hem = any(pts[v].y <= hem_y_thresh for v in comp)
			if len(comp) < min_size and not is_hem:
				pinned.update(comp)
				pocket_hits += len(comp)

	free = set(range(n_verts)) - pinned
	stats = {
		"total_verts": n_verts,
		"ray_hits": ray_hits,
		"contact_hits": contact_hits,
		"top_boundary_hits": top_boundary_hits,
		"pocket_hits": pocket_hits,
		"occluded_count": len(occluded),
		"pinned_count": len(pinned),
		"free_count": len(free),
		"proxy_y_range": (round(py_min, 2), round(py_max, 2)),
		"pinned_y_range": _y_range(pts, pinned),
		"free_y_range": _y_range(pts, free),
	}
	return {
		"occluded": occluded,
		"pinned": pinned,
		"free": free,
		"stats": stats,
	}


def apply_occlusion_pin(
	sim_node,
	occluder_meshes=None,
	set_name=None,
	max_distance=10.0,
	cone_angle_deg=15.0,
	contact_tolerance=0.4,
	close_rings=1,
	margin_rings=1,
	transition_rings=8,
	curve=None,
	curve_name="平滑",
	smooth_iterations=8,
	smooth_strength=0.6,
	fill_trapped_pockets=True,
	pin_top_boundary=False,
	replace_existing_set=True,
	spine_y_cap_ratio=0.84,
	min_free_ratio=0.12,
):
	"""检测遮挡区域并写入 Pin_* 集合与 MaxDistance 权重渐变。"""
	import maya.cmds as mc
	import maya.api.OpenMaya as om

	node, shape = weights._mesh(sim_node)
	created_temp = []
	try:
		if occluder_meshes is None:
			created_temp = collect_static_occluders(node)
			occluders = created_temp
		else:
			occluders = list(occluder_meshes)

		result = detect_occluded_vertices(
			node,
			occluders,
			max_distance=max_distance,
			cone_angle_deg=cone_angle_deg,
			contact_tolerance=contact_tolerance,
			spine_y_cap_ratio=spine_y_cap_ratio,
			fill_trapped_pockets=fill_trapped_pockets,
			min_free_ratio=min_free_ratio,
			pin_top_boundary=pin_top_boundary,
		)
	finally:
		if created_temp:
			existing = [n for n in created_temp if mc.objExists(n)]
			if existing:
				mc.delete(existing)

	fn = weights._fn(shape)
	neighbors = weights._neighbors(fn)
	base_pinned = set(result["pinned"])
	pinned = set(base_pinned)

	# 形态学闭运算：先膨胀再腐蚀，并保留全部原始遮挡点，消除锯齿狭缝且不缩减遮挡区
	c_rings = max(0, int(close_rings))
	if c_rings > 0:
		for _ in range(c_rings):
			expanded = set(pinned)
			for v in pinned:
				expanded.update(neighbors[v])
			pinned = expanded
		for _ in range(c_rings):
			eroded = {v for v in pinned if all(nxt in pinned for nxt in neighbors[v])}
			pinned = eroded | base_pinned

	for _ in range(max(0, int(margin_rings))):
		expanded = set(pinned)
		for v in pinned:
			expanded.update(neighbors[v])
		pinned = expanded

	if not pinned:
		raise ValueError("未检测到被外层网格遮挡的顶点：%s" % node.rsplit("|", 1)[-1])

	locked = weights._locks(node, fn, weights._DEFAULT)
	if pinned & locked:
		raise ValueError("检测到的固定区域包含锁定点，请先解锁。")

	if not set_name:
		short = node.rsplit("|", 1)[-1].rsplit(":", 1)[-1]
		set_name = "Pin_" + re.sub(r"^(?:.+_)?Sim_", "", short, flags=re.I)
	if not re.match(r"^Pin_[A-Za-z0-9_]+$", set_name):
		raise ValueError("固定选区名必须符合 Pin_* 命名规范：%s" % set_name)

	curve_vals = list(curve) if curve is not None else list(weights._CURVES.get(curve_name, weights._CURVES["平滑"]))
	gradient = weights._gradient(neighbors, pinned, int(transition_rings), curve_vals)

	# 整张权重图初始化为 1.0（自由），固定点及过渡环按渐变覆盖
	values = {i: 1.0 for i in range(fn.numVertices)}
	values.update(gradient)

	# 对非固定、非锁定顶点做拉普拉斯平滑，消除等值线棱角与锯齿跳变，同时严格保持固定区为 0
	s_iters = max(0, int(smooth_iterations))
	s_str = max(0.0, min(1.0, float(smooth_strength)))
	if s_iters > 0 and s_str > 0.0:
		editable = set(range(fn.numVertices)) - pinned - locked
		if editable:
			values_list = [values[i] for i in range(fn.numVertices)]
			smoothed = weights._smooth(neighbors, values_list, editable, s_iters, s_str)
			for i, val in smoothed.items():
				values[i] = weights._clamp(val)

	members = weights._components(node, pinned)
	with weights._undo("OcclusionPin"):
		if mc.objExists(set_name):
			if not replace_existing_set:
				raise ValueError("选区已存在：%s" % set_name)
			mc.sets(clear=set_name)
			mc.sets(members, add=set_name)
		else:
			mc.sets(members, name=set_name)
		weights._write(node, shape, weights._DEFAULT, values, locked)

	pts = fn.getPoints(om.MSpace.kWorld)
	pinned_count = sum(1 for v in values.values() if v <= 1e-6)
	free_count = sum(1 for v in values.values() if v >= 1.0 - 1e-6)
	transition_count = len(values) - pinned_count - free_count
	free_indices = [i for i, v in values.items() if v >= 1.0 - 1e-6]

	return {
		"node": node,
		"set_name": set_name,
		"total_verts": fn.numVertices,
		"pinned_count": pinned_count,
		"transition_count": transition_count,
		"free_count": free_count,
		"pinned_y_range": _y_range(pts, pinned),
		"free_y_range": _y_range(pts, free_indices),
		"detect_stats": result["stats"],
	}
