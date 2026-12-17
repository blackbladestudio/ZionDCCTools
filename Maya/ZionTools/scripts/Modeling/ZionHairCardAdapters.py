# -*- coding: utf-8 -*-
"""
Zion 插片毛发外部插件无侵入桥接层（Phase 0: GS CurveTools / HairCardCreator / 手工发片）。

设计原则：
- 零第三方闭源二进制入库，完全遵守商业插件 EULA 合规边界；
- 仅通过 Maya 标准 DG 图、公开节点/属性与公开启动入口实现自动探测与双向互通；
- 打通“商业插件手工精修 (GS CurveTools / HairCardCreator) <-> Zion UE5 MetaHuman 规范后处理与导出管线”。
"""

import importlib
import importlib.util
import os
import re

import maya.api.OpenMaya as om2
import maya.cmds as cmds
import numpy as np

from Modeling import ZionHairCardCore as core
from Modeling import ZionHairCardMaya as mayaio


HCC_COLLECTION_NODE_TYPES = ("HC_CollectionManager",)
HCC_SWEEP_NODE_TYPES = ("hcCardMeshNode", "hcSweepNode")
GS_NODE_PREFIXES = ("gsct", "gs_", "gsCurve", "gsMesh", "gsCard", "gsTube", "gsBraid")
GS_NAME_HINT_RE = re.compile(r"(?:^|_|\|)(?:CT_|curveCard|curveTube|gs_?curve|gsBraid|bindGrp)", re.IGNORECASE)


def _safe_module_path(module_name):
	try:
		path = cmds.getModulePath(moduleName=module_name)
		return str(path or "")
	except Exception:
		return ""


def _safe_plugin_loaded(plugin_names):
	for pname in plugin_names:
		try:
			if cmds.pluginInfo(pname, q=True, loaded=True):
				return True
		except Exception:
			pass
	return False


def _safe_plugin_registered(plugin_names):
	try:
		all_loaded = set(cmds.pluginInfo(q=True, listPlugins=True) or [])
	except Exception:
		all_loaded = set()
	for pname in plugin_names:
		if pname in all_loaded:
			return True
	return False


def _find_python_spec(module_name):
	try:
		return importlib.util.find_spec(module_name) is not None
	except Exception:
		return False


def detect_installed_plugins():
	"""
	运行时探测本机 Maya 环境中是否已安装/加载 GS CurveTools 与 HairCardCreator。
	不导入任何商业插件私有模块，未安装时安全返回 False。
	"""
	gs_mod_path = _safe_module_path("gs_curvetools")
	gs_loaded = _safe_plugin_loaded((
		"gs_curvetools_v2_init",
		"gs_curvetools_v2_init.py",
		"gsct_mesh_nodes",
		"gsct_commands",
		"gsct_manip",
	))
	gs_installed = bool(gs_loaded or gs_mod_path or _find_python_spec("gs_curvetools"))

	hcc_mod_path = _safe_module_path("HairCardCreator")
	hcc_loaded = _safe_plugin_loaded((
		"hc_card_mesh_node",
		"hc_sweep_node",
		"hc_collection_manager",
		"hc_collection_manager.py",
	)) or _safe_plugin_registered(("hc_card_mesh_node", "hc_sweep_node"))
	hcc_installed = bool(hcc_loaded or hcc_mod_path or _find_python_spec("haircard_creator"))

	return {
		"gs_curvetools": {
			"key": "gs_curvetools",
			"label": "GS CurveTools",
			"installed": gs_installed,
			"loaded": gs_loaded,
			"module_path": gs_mod_path,
		},
		"haircard_creator": {
			"key": "haircard_creator",
			"label": "HairCardCreator",
			"installed": hcc_installed,
			"loaded": hcc_loaded,
			"module_path": hcc_mod_path,
		},
	}


def launch_external_plugin(plugin_key):
	"""按公开入口启动本机已安装的 GS CurveTools 或 HairCardCreator UI。"""
	status = detect_installed_plugins()
	info = status.get(plugin_key)
	if not info or not info["installed"]:
		label = info["label"] if info else str(plugin_key)
		raise RuntimeError(
			f"当前 Maya 未检测到已安装的 {label}。\n"
			f"请先在本地 Maya modules 目录安装正版授权插件并重启 Maya，或直接使用 Zion 内置插片引擎。"
		)

	if plugin_key == "gs_curvetools":
		if not _safe_plugin_loaded(("gs_curvetools_v2_init", "gs_curvetools_v2_init.py")):
			for pname in ("gs_curvetools_v2_init.py", "gs_curvetools_v2_init"):
				try:
					cmds.loadPlugin(pname, quiet=True)
					break
				except Exception:
					continue
		gs_main = importlib.import_module("gs_curvetools.main")
		if hasattr(gs_main, "main_v2"):
			return gs_main.main_v2()
		if hasattr(gs_main, "main"):
			return gs_main.main()
		raise RuntimeError("已加载 gs_curvetools，但未找到公开启动入口 main_v2()。")

	if plugin_key == "haircard_creator":
		hc_plugin = importlib.import_module("haircard_creator.plugin")
		if hasattr(hc_plugin, "startup"):
			hc_plugin.startup()
		if hasattr(hc_plugin, "show_ui"):
			return hc_plugin.show_ui()
		raise RuntimeError("已加载 haircard_creator，但未找到公开启动入口 show_ui()。")

	raise ValueError(f"不支持的外部插件标识: {plugin_key}")


# ---------------------------------------------------------------------------
# 场景节点识别：HairCardCreator / GS CurveTools / 手工发片网格
# ---------------------------------------------------------------------------

def _is_under_root(node_path, excluded_roots):
	for root in excluded_roots:
		if not root:
			continue
		if node_path == root or node_path.startswith(root + "|"):
			return True
	return False


def _trace_hcc_sweep_nodes_from_selection(sel_nodes):
	"""从选区或全场景查找 HairCardCreator 的 hcCardMeshNode / hcSweepNode 及其关联网格与曲线。"""
	sweep_nodes = set()
	if sel_nodes:
		for n in sel_nodes:
			if not cmds.objExists(n):
				continue
			nt = cmds.nodeType(n)
			if nt in HCC_SWEEP_NODE_TYPES:
				sweep_nodes.add(n)
				continue
			# 查上游（选到发片网格）与下游（选到引导线曲线）
			for h in (cmds.listHistory(n, pruneDagObjects=False) or []):
				if cmds.objExists(h) and cmds.nodeType(h) in HCC_SWEEP_NODE_TYPES:
					sweep_nodes.add(h)
			for f in (cmds.listHistory(n, future=True, pruneDagObjects=False) or []):
				if cmds.objExists(f) and cmds.nodeType(f) in HCC_SWEEP_NODE_TYPES:
					sweep_nodes.add(f)
			# 若选到集合组，展开后代查找
			for desc in (cmds.listRelatives(n, allDescendents=True, fullPath=True) or []):
				for h in (cmds.listHistory(desc, pruneDagObjects=False) or []):
					if cmds.objExists(h) and cmds.nodeType(h) in HCC_SWEEP_NODE_TYPES:
						sweep_nodes.add(h)
	else:
		for stype in HCC_SWEEP_NODE_TYPES:
			try:
				sweep_nodes.update(cmds.ls(type=stype) or [])
			except Exception:
				pass

	meshes = []
	curves = []
	seen_m = set()
	seen_c = set()
	for snode in sorted(sweep_nodes):
		if not cmds.objExists(snode):
			continue
		# outMesh -> mesh shape -> transform
		if cmds.attributeQuery("outMesh", node=snode, exists=True):
			out_conns = cmds.listConnections(f"{snode}.outMesh", source=False, destination=True, shapes=True) or []
			for dst in out_conns:
				for t in mayaio._collect_mesh_transforms([dst]):
					if t not in seen_m:
						seen_m.add(t)
						meshes.append(t)
		# inputCurve -> nurbsCurve shape -> transform
		if cmds.attributeQuery("inputCurve", node=snode, exists=True):
			in_conns = cmds.listConnections(f"{snode}.inputCurve", source=True, destination=False, shapes=True) or []
			for src in in_conns:
				if cmds.objExists(src):
					p = cmds.listRelatives(src, parent=True, fullPath=True) if cmds.nodeType(src) == "nurbsCurve" else (cmds.ls(src, long=True) or [src])
					if p and p[0] not in seen_c:
						seen_c.add(p[0])
						curves.append(p[0])

	return sorted(sweep_nodes), meshes, curves


def list_hcc_collections():
	"""
	扫描场景中的 HairCardCreator 集合（通过 HC_CollectionManager 节点的 cards[] / guides[] 消息连接，
	或按名称/父组回退聚合 hcCardMeshNode）。
	返回: list[dict]，每项 {"name", "node", "meshes", "curves"}。
	"""
	collections = []
	mgr_nodes = []
	for mtype in HCC_COLLECTION_NODE_TYPES:
		try:
			mgr_nodes.extend(cmds.ls(type=mtype) or [])
		except Exception:
			pass

	for mgr in sorted(set(mgr_nodes)):
		if not cmds.objExists(mgr):
			continue
		raw_cards = []
		raw_guides = []
		if cmds.attributeQuery("cards", node=mgr, exists=True):
			raw_cards = cmds.listConnections(f"{mgr}.cards", source=True, destination=False) or []
		if cmds.attributeQuery("guides", node=mgr, exists=True):
			raw_guides = cmds.listConnections(f"{mgr}.guides", source=True, destination=False) or []

		# cards[] 可能直接连网格，也可能连到 hcCardMeshNode
		card_meshes = []
		seen_m = set()
		for c in raw_cards:
			if not cmds.objExists(c):
				continue
			if cmds.nodeType(c) in HCC_SWEEP_NODE_TYPES:
				_, sub_m, _ = _trace_hcc_sweep_nodes_from_selection([c])
				for m in sub_m:
					if m not in seen_m:
						seen_m.add(m)
						card_meshes.append(m)
			else:
				for m in mayaio._collect_mesh_transforms([c]):
					if m not in seen_m:
						seen_m.add(m)
						card_meshes.append(m)

		guide_curves = []
		seen_c = set()
		for g in raw_guides:
			if not cmds.objExists(g):
				continue
			gl = (cmds.ls(g, long=True) or [g])[0]
			if gl not in seen_c:
				seen_c.add(gl)
				guide_curves.append(gl)

		clean_name = re.sub(r"[^A-Za-z0-9_]+", "_", mgr.split("|")[-1]).strip("_") or "HCC_Collection"
		if card_meshes or guide_curves:
			collections.append({
				"name": clean_name,
				"node": mgr,
				"meshes": card_meshes,
				"curves": guide_curves,
			})

	if collections:
		return collections

	# 若场景没有加载 HC_CollectionManager 节点，按 hcCardMeshNode 统一回退为一个集合
	sweep_nodes, meshes, curves = _trace_hcc_sweep_nodes_from_selection(None)
	if meshes or curves:
		collections.append({
			"name": "HCC_Cards",
			"node": sweep_nodes[0] if sweep_nodes else "",
			"meshes": meshes,
			"curves": curves,
		})
	return collections


def _is_gs_curvetools_node(node_path):
	"""基于公开 Maya 历史节点类型前缀、自定义属性及通用命名特征识别 GS CurveTools 节点。"""
	if not cmds.objExists(node_path):
		return False
	short_name = node_path.rsplit("|", 1)[-1]
	if GS_NAME_HINT_RE.search(short_name):
		return True

	# 检查节点或其历史节点类型是否包含 gsct* / gs_* 插件节点
	try:
		hist = cmds.listHistory(node_path, pruneDagObjects=False) or []
	except Exception:
		hist = []
	for h in hist:
		try:
			nt = cmds.nodeType(h)
			if any(nt.lower().startswith(pref.lower()) for pref in GS_NODE_PREFIXES):
				return True
		except Exception:
			pass

	# 检查典型 GS CurveTools 曲线持久化自定义属性（如 keepCurveAttributes / warp 节点属性）
	try:
		user_attrs = cmds.listAttr(node_path, userDefined=True) or []
		for ua in user_attrs:
			low = ua.lower()
			if low.startswith("gs_") or low.startswith("gsct") or low in ("gswidth", "gstwist", "gstaper", "gscurvetype"):
				return True
	except Exception:
		pass
	return False


def _trace_gs_objects_from_selection(sel_nodes):
	"""从选区中收集 GS CurveTools 相关的发片网格与关联 NURBS 曲线。"""
	meshes = []
	curves = []
	seen_m = set()
	seen_c = set()

	for n in sel_nodes or []:
		if not cmds.objExists(n):
			continue
		candidates = [n] + (cmds.listRelatives(n, allDescendents=True, fullPath=True) or [])
		group_is_gs = _is_gs_curvetools_node(n)

		# 若用户直接选中了 GS 曲线，反向沿下游历史找关联发片网格
		for item in candidates:
			if not cmds.objExists(item):
				continue
			nt = cmds.nodeType(item)
			is_gs = group_is_gs or _is_gs_curvetools_node(item)
			if nt == "nurbsCurve" and not cmds.getAttr(f"{item}.intermediateObject"):
				parents = cmds.listRelatives(item, parent=True, fullPath=True) or [item]
				cp = parents[0]
				if is_gs or _is_gs_curvetools_node(cp):
					if cp not in seen_c:
						seen_c.add(cp)
						curves.append(cp)
					# 顺下游找相连的网格
					for fut in (cmds.listHistory(item, future=True, pruneDagObjects=False) or []):
						if cmds.objExists(fut) and cmds.nodeType(fut) == "mesh" and not cmds.getAttr(f"{fut}.intermediateObject"):
							for m in mayaio._collect_mesh_transforms([fut]):
								if m not in seen_m:
									seen_m.add(m)
									meshes.append(m)
			elif nt == "mesh" and not cmds.getAttr(f"{item}.intermediateObject"):
				parents = cmds.listRelatives(item, parent=True, fullPath=True) or [item]
				mp = parents[0]
				if is_gs or _is_gs_curvetools_node(mp):
					if mp not in seen_m:
						seen_m.add(mp)
						meshes.append(mp)
					# 顺上游找驱动该卡片的 NURBS 曲线
					for hist in (cmds.listHistory(item, pruneDagObjects=False) or []):
						if cmds.objExists(hist) and cmds.nodeType(hist) == "nurbsCurve" and not cmds.getAttr(f"{hist}.intermediateObject"):
							cp = (cmds.listRelatives(hist, parent=True, fullPath=True) or [hist])[0]
							if cp not in seen_c:
								seen_c.add(cp)
								curves.append(cp)

	return meshes, curves


def inspect_scene_external_sources(nodes=None, exclude_meshes=None):
	"""
	检测当前选区（未传 nodes 时取当前 Maya 选择）的外部发片来源分类：
	- haircard_creator: 检测到的 HCC 发片网格与引导线
	- gs_curvetools: 检测到的 GS CurveTools 发片网格与曲线
	- manual_meshes: 其它普通手工多边形发片网格（自动排除头皮、代理头壳与 Zion 输出组）
	- nurbs_curves: 普通 NURBS 曲线
	"""
	sel = list(nodes) if nodes is not None else (cmds.ls(selection=True, long=True) or [])
	excluded_roots = [
		(cmds.ls(mayaio.ROOT_GROUP_NAME, long=True) or [None])[0],
		(cmds.ls(mayaio.LOD_GROUP_NAME, long=True) or [None])[0],
	]
	for em in (exclude_meshes or []):
		if em and cmds.objExists(em):
			excluded_roots.extend(cmds.ls(em, long=True) or [])

	# 1. HairCardCreator
	hcc_sweeps, hcc_meshes, hcc_curves = _trace_hcc_sweep_nodes_from_selection(sel)
	hcc_meshes = [m for m in hcc_meshes if not _is_under_root(m, excluded_roots)]

	# 2. GS CurveTools
	gs_meshes, gs_curves = _trace_gs_objects_from_selection(sel)
	gs_meshes = [m for m in gs_meshes if m not in hcc_meshes and not _is_under_root(m, excluded_roots)]

	# 3. 通用手工网格与 NURBS 曲线
	all_meshes = [
		m for m in mayaio._collect_mesh_transforms(sel)
		if not _is_under_root(m, excluded_roots)
	]
	manual_meshes = [m for m in all_meshes if m not in hcc_meshes and m not in gs_meshes]

	nurbs_curves = []
	seen_nc = set()
	for n in sel:
		if not cmds.objExists(n) or _is_under_root(n, excluded_roots):
			continue
		if cmds.nodeType(n) == "nurbsCurve" and not cmds.getAttr(f"{n}.intermediateObject"):
			p = (cmds.listRelatives(n, parent=True, fullPath=True) or [n])[0]
			if p not in seen_nc:
				seen_nc.add(p)
				nurbs_curves.append(p)
		else:
			for sh in (cmds.listRelatives(n, allDescendents=True, type="nurbsCurve", fullPath=True) or []):
				if cmds.getAttr(f"{sh}.intermediateObject"):
					continue
				p = (cmds.listRelatives(sh, parent=True, fullPath=True) or [sh])[0]
				if p not in seen_nc:
					seen_nc.add(p)
					nurbs_curves.append(p)

	return {
		"haircard_creator": {
			"sweep_nodes": hcc_sweeps,
			"meshes": hcc_meshes,
			"curves": hcc_curves,
		},
		"gs_curvetools": {
			"meshes": gs_meshes,
			"curves": gs_curves,
		},
		"manual_meshes": manual_meshes,
		"nurbs_curves": nurbs_curves,
	}


def ingest_from_external_source(
	layer_config,
	source_kind="auto",
	mode="preserve_mesh",
	nodes=None,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.85,
	uv_slots=None,
	auto_fix_uv_root_top=False,
	extract_curves=True,
	root_group=mayaio.ROOT_GROUP_NAME,
):
	"""
	统一外部发片接入入口（支持 GS CurveTools / HairCardCreator / 手工多边形网格）：
	- mode="preserve_mesh"：保留外部精修造型与 UV0，自动补全 UV1(rootUV) + RGBA 顶点色 + Proxy 锁法线（推荐）；
	- mode="curves_to_zion"：提取源曲线（或逆向中心线）交由 Zion 程序化生成。
	返回: {"source_kind", "mode", "mesh", "stats"}
	"""
	inspected = inspect_scene_external_sources(
		nodes=nodes,
		exclude_meshes=[scalp_mesh, proxy_mesh],
	)

	resolved_kind = source_kind
	target_meshes = []
	target_curves = []

	if source_kind == "auto":
		if inspected["haircard_creator"]["meshes"] or inspected["haircard_creator"]["curves"]:
			resolved_kind = "haircard_creator"
		elif inspected["gs_curvetools"]["meshes"] or inspected["gs_curvetools"]["curves"]:
			resolved_kind = "gs_curvetools"
		elif inspected["manual_meshes"]:
			resolved_kind = "manual_mesh"
		elif inspected["nurbs_curves"]:
			resolved_kind = "nurbs_curves"
		else:
			raise RuntimeError("请先在场景中选中 GS CurveTools 发片、HairCardCreator 发片或手工多边形发片网格。")

	if resolved_kind == "haircard_creator":
		target_meshes = inspected["haircard_creator"]["meshes"]
		target_curves = inspected["haircard_creator"]["curves"]
	elif resolved_kind == "gs_curvetools":
		target_meshes = inspected["gs_curvetools"]["meshes"]
		target_curves = inspected["gs_curvetools"]["curves"]
	elif resolved_kind == "manual_mesh":
		target_meshes = inspected["manual_meshes"]
	elif resolved_kind == "nurbs_curves":
		target_curves = inspected["nurbs_curves"]
	else:
		raise ValueError(f"未知的外部来源类型: {resolved_kind}")

	if mode == "preserve_mesh":
		if not target_meshes:
			raise RuntimeError(f"在选中对象中未找到可保真接管的 {resolved_kind} 发片网格。")
		mesh_path, stats = mayaio.ingest_external_card_meshes(
			target_meshes,
			layer_config,
			scalp_mesh=scalp_mesh,
			proxy_mesh=proxy_mesh,
			proxy_normal_blend=proxy_normal_blend,
			auto_fix_uv_root_top=auto_fix_uv_root_top,
			extract_curves=extract_curves,
			root_group=root_group,
			source_kind=resolved_kind,
		)
		return {
			"source_kind": resolved_kind,
			"mode": mode,
			"mesh": mesh_path,
			"stats": stats,
		}

	# mode == "curves_to_zion"
	strands = []
	if target_curves:
		strands = mayaio.extract_strands_from_nurbs_curves(target_curves, sample_points=max(16, layer_config.length_segments * 3))
	elif target_meshes:
		# 没有原始曲线时，直接从手工发片网格逆向提取中心线
		for m in target_meshes:
			fn_m, _ = mayaio._get_mesh_fn(m)
			pts = fn_m.getPoints(om2.MSpace.kWorld)
			if len(pts) == 0:
				continue
			verts_np = np.array([[p.x, p.y, p.z] for p in pts], dtype=np.float64)
			pc_m, pi_m = fn_m.getVertices()
			uv0_v, _ = mayaio._read_mesh_uv0_per_vertex(fn_m)
			enr = core.compute_external_cards_enrichment(
				verts_np,
				[int(c) for c in pc_m],
				[int(i) for i in pi_m],
				uv0_v,
				root_at_top_maya=layer_config.root_at_top_maya,
			)
			strands.extend(enr["centerline_strands"])

	if not strands:
		raise RuntimeError(f"无法从 {resolved_kind} 选中对象提取有效引导线曲线。")

	mesh_path, stats = mayaio.build_or_rebuild_layer(
		layer_config,
		uv_slots or [],
		strands=strands,
		scalp_mesh=scalp_mesh,
		proxy_mesh=proxy_mesh,
		proxy_normal_blend=proxy_normal_blend,
		root_group=root_group,
		store_curves=True,
	)
	return {
		"source_kind": resolved_kind,
		"mode": mode,
		"mesh": mesh_path,
		"stats": stats,
	}


def ingest_all_hcc_collections(
	base_layer_template=None,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.85,
	auto_fix_uv_root_top=False,
	extract_curves=True,
	root_group=mayaio.ROOT_GROUP_NAME,
):
	"""一键将场景中全部 HairCardCreator Collection 按集合分别接管为 Zion 发片层。"""
	cols = list_hcc_collections()
	if not cols:
		raise RuntimeError("当前场景中未检测到 HairCardCreator 集合（HC_CollectionManager / hcCardMeshNode）。")

	template = base_layer_template or core.CardLayerConfig()
	results = []
	count = len(cols)
	for idx, col in enumerate(cols):
		if not col["meshes"]:
			continue
		cfg = core.CardLayerConfig.from_dict(template.to_dict())
		cfg.name = col["name"]
		cfg.layer_depth = round(float(idx) / float(max(1, count - 1)), 2) if count > 1 else 0.0
		cfg.seed = int(template.seed) + idx * 31
		mesh_path, stats = mayaio.ingest_external_card_meshes(
			col["meshes"],
			cfg,
			scalp_mesh=scalp_mesh,
			proxy_mesh=proxy_mesh,
			proxy_normal_blend=proxy_normal_blend,
			auto_fix_uv_root_top=auto_fix_uv_root_top,
			extract_curves=extract_curves,
			root_group=root_group,
			source_kind="haircard_creator",
		)
		results.append({"name": cfg.name, "config": cfg, "mesh": mesh_path, "stats": stats})

	if not results:
		raise RuntimeError("检测到的 HairCardCreator 集合均不包含有效发片网格。")
	return results


def export_layer_curves_for_external(
	layer_name,
	root_group=mayaio.ROOT_GROUP_NAME,
	scalp_mesh=None,
	select_exported=True,
):
	"""
	反向送出当前层源曲线供外部插件精修（GS CurveTools -> Curve Card / HairCardCreator -> Convert Curves to Guides）：
	- 在世界层级创建可见独立副本组 ZionExportCurves_<layer_name>
	- 若绑定了头皮模型，自动校正每条曲线方向确保首 CV 为发根
	"""
	layers = mayaio.list_scene_layers(root_group)
	target = next((l for l in layers if l["config"].name == layer_name), None)
	if not target:
		raise RuntimeError(f"未在场景中找到发片层「{layer_name}」。")

	sub = cmds.listRelatives(target["group"], children=True, fullPath=True) or []
	curves_grp = next((s for s in sub if s.rsplit("|", 1)[-1].endswith("_Curves")), None)
	if not curves_grp:
		raise RuntimeError(f"发片层「{layer_name}」没有源曲线组，无法送出精修。")

	src_curves = cmds.listRelatives(curves_grp, children=True, fullPath=True) or []
	if not src_curves:
		raise RuntimeError(f"发片层「{layer_name}」源曲线组为空。")

	export_grp_name = f"ZionExportCurves_{layer_name}"
	if cmds.objExists(export_grp_name):
		cmds.delete(export_grp_name)
	export_grp = cmds.group(empty=True, name=export_grp_name)

	fn_scalp = None
	if scalp_mesh and cmds.objExists(scalp_mesh):
		fn_scalp, _ = mayaio._get_mesh_fn(scalp_mesh)

	exported_curves = []
	for idx, crv in enumerate(src_curves):
		dup = cmds.duplicate(crv, rr=True, name=f"{layer_name}_edit_crv_{idx:04d}")[0]
		dup = cmds.parent(dup, export_grp)[0]
		dup = (cmds.ls(dup, long=True) or [dup])[0]

		# 若提供头皮，确认首点比末点更靠近头皮，否则原地反转曲线方向
		if fn_scalp is not None:
			try:
				dag = mayaio._get_dag_path(dup)
				dag.extendToShape()
				fn_c = om2.MFnNurbsCurve(dag)
				u0, u1 = fn_c.knotDomain
				p0 = fn_c.getPointAtParam(u0, om2.MSpace.kWorld)
				p1 = fn_c.getPointAtParam(u1, om2.MSpace.kWorld)
				cp0, _ = fn_scalp.getClosestPoint(p0, om2.MSpace.kWorld)
				cp1, _ = fn_scalp.getClosestPoint(p1, om2.MSpace.kWorld)
				if p0.distanceTo(cp0) > p1.distanceTo(cp1):
					cmds.reverseCurve(dup, ch=False, replaceOriginal=True)
			except Exception:
				pass

		exported_curves.append(dup)

	cmds.setAttr(f"{export_grp}.visibility", True)
	if select_exported and exported_curves:
		cmds.select(exported_curves, replace=True)
	return export_grp, exported_curves
