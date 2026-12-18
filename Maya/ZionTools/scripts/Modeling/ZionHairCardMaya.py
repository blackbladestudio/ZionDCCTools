# -*- coding: utf-8 -*-
"""
Zion 插片毛发 Maya 场景桥接模块（支持 Maya 2022–2027）。

负责：
- 从 XGen Core / XGen Interactive Groom (IGS) / NURBS Curves / Alembic (.abc) 提取标准发丝
- 无损接管外部发片网格 (GS CurveTools / HairCardCreator / 手工面片) 并自动补全 UE5 MetaHuman 通道
- 基于 OpenMaya 2.0 (MFnMesh) 高性能批量生成发片网格、UV0 (map1)、UV1 (rootUV)、RGBA 顶点色
- 头皮发根吸附与代理头壳法线传递（自动 Lock Normals）
- 发片后期微调辅助（单卡精准反选源曲线、全选发根/发梢、局部重映射与密度保持随机化 UV 槽位）
- MetaHuman 多级 LOD 生成、规范体检与双模式 UE5 FBX 导出（Standalone Mesh + Groom Cards）
"""

import gc
from bisect import bisect_right
from functools import lru_cache
from time import perf_counter
import json
import os
import re
import tempfile

import maya.api.OpenMaya as om2
import maya.cmds as cmds
import maya.mel as mel
import numpy as np

from Modeling import ZionHairCardCore as core
from Modeling import ZionHairCardSync as sync

try:
	import alembic.Abc as abc
	import alembic.AbcGeom as abcg
	HAS_ALEMBIC = True
except ImportError:
	HAS_ALEMBIC = False

ROOT_GROUP_NAME = "ZionHairCards_Root"
LOD_GROUP_NAME = "ZionHairCards_LODs"
CONFIG_ATTR = "zionHairCardConfig"
CARD_META_ATTR = "zionHairCardMeta"
CARD_OVERRIDE_ATTR = "zionCardOverride"
SAVED_SG_ATTR = "zionSavedSG"

MSG_ATTR_CARDS = "zionCardsMesh"
MSG_ATTR_CURVES = "zionCurvesGroup"
MSG_ATTR_SCALP = "zionScalpMesh"
MSG_ATTR_PROXY = "zionProxyMesh"
# 面板生成的 LOD 是快照。源层在后台改变后，导出时需要重新求值。
_layer_revision = 0


def layer_revision():
	return _layer_revision


def mark_layers_changed():
	global _layer_revision
	_layer_revision += 1


# ---------------------------------------------------------------------------
# 内部 DAG / MFnMesh 辅助
# ---------------------------------------------------------------------------

def _get_dag_path(node_name):
	sel = om2.MSelectionList()
	sel.add(node_name)
	return sel.getDagPath(0)


def _get_mesh_fn(node_name):
	dag = _get_dag_path(node_name)
	if dag.node().hasFn(om2.MFn.kTransform):
		dag.extendToShape()
	return om2.MFnMesh(dag), dag


def _ensure_string_attr(node, attr_name):
	if not cmds.attributeQuery(attr_name, node=node, exists=True):
		cmds.addAttr(node, longName=attr_name, dataType="string")


def _set_json_attr(node, attr_name, data):
	_ensure_string_attr(node, attr_name)
	cmds.setAttr(f"{node}.{attr_name}", json.dumps(data, ensure_ascii=False), type="string")


@lru_cache(maxsize=8)
def _parse_card_metadata(raw):
	"""缓存只读数组，以实际属性字符串为键，重建及撤销自动失效。"""
	return json.loads(raw)


def _get_json_attr(node, attr_name):
	if not cmds.objExists(node) or not cmds.attributeQuery(attr_name, node=node, exists=True):
		return None
	raw = cmds.getAttr(f"{node}.{attr_name}")
	if not raw:
		return None
	try:
		if attr_name == CARD_META_ATTR:
			return dict(_parse_card_metadata(raw))
		return json.loads(raw)
	except (ValueError, TypeError):
		return None


def _get_card_meta(mesh_node):
	"""读取发片网格元数据（兼容新版本挂在 *_Cards Transform 与旧场景直接挂在 Mesh Shape 上的属性）。"""
	if not mesh_node or not cmds.objExists(mesh_node):
		return None
	meta = _get_json_attr(mesh_node, CARD_META_ATTR)
	if meta is not None:
		return meta
	ntype = cmds.nodeType(mesh_node)
	if ntype == "transform":
		for sh in (cmds.listRelatives(mesh_node, shapes=True, type="mesh", noIntermediate=True, fullPath=True) or []):
			meta = _get_json_attr(sh, CARD_META_ATTR)
			if meta is not None:
				return meta
	elif ntype == "mesh":
		ps = cmds.listRelatives(mesh_node, parent=True, fullPath=True) or []
		if ps:
			return _get_json_attr(ps[0], CARD_META_ATTR)
	return None


def _set_card_meta(mesh_node, meta):
	"""写回发片网格元数据（若旧场景原属性位于 Mesh Shape 上则就地更新）。"""
	if not mesh_node or not cmds.objExists(mesh_node):
		return
	if cmds.nodeType(mesh_node) == "transform" and not cmds.attributeQuery(CARD_META_ATTR, node=mesh_node, exists=True):
		for sh in (cmds.listRelatives(mesh_node, shapes=True, type="mesh", noIntermediate=True, fullPath=True) or []):
			if cmds.attributeQuery(CARD_META_ATTR, node=sh, exists=True):
				_set_json_attr(sh, CARD_META_ATTR, meta)
				return
	_set_json_attr(mesh_node, CARD_META_ATTR, meta)


def _resolve_layer_cards_mesh(layer_grp):
	"""解析图层对应的发片网格节点（优先 message 绑定，次选 *_Cards 子节点，回退兼容旧场景直接挂在图层组下的 Mesh Shape）。"""
	if not layer_grp or not cmds.objExists(layer_grp):
		return None
	card_mesh = _resolve_message_link(layer_grp, MSG_ATTR_CARDS)
	if card_mesh and cmds.objExists(card_mesh):
		return card_mesh
	sub = cmds.listRelatives(layer_grp, children=True, fullPath=True) or []
	card_mesh = next(
		(
			s for s in sub
			if s.rsplit("|", 1)[-1].endswith("_Cards")
			and cmds.listRelatives(s, shapes=True, type="mesh", noIntermediate=True)
		),
		None,
	)
	if card_mesh:
		return card_mesh
	direct_shapes = cmds.listRelatives(layer_grp, shapes=True, type="mesh", noIntermediate=True, fullPath=True) or []
	return direct_shapes[0] if direct_shapes else None


def _delete_legacy_direct_shapes(layer_grp):
	"""清理旧版本直接挂在图层组 Transform 下的遗留 Mesh Shape，避免重建后出现双层重叠网格。"""
	if not layer_grp or not cmds.objExists(layer_grp):
		return
	direct_shapes = cmds.listRelatives(layer_grp, shapes=True, type="mesh", fullPath=True) or []
	if direct_shapes:
		cmds.delete(direct_shapes)


def _duplicate_clean_mesh(src_node, name):
	"""安全复制发片网格为干净独立 Transform（兼容旧场景传入挂在图层组下的 Mesh Shape，不携带 *_Curves 子组）。"""
	if cmds.nodeType(src_node) == "mesh":
		ps = cmds.listRelatives(src_node, parent=True, fullPath=True) or []
		if not ps:
			raise RuntimeError(f"无法复制无父节点的网格形状: {src_node}")
		dup = cmds.duplicate(ps[0], rr=True, name=name)[0]
		dup_long = (cmds.ls(dup, long=True) or [dup])[0]
		child_transforms = cmds.listRelatives(dup_long, children=True, type="transform", fullPath=True) or []
		if child_transforms:
			cmds.delete(child_transforms)
		return dup
	return cmds.duplicate(src_node, rr=True, name=name)[0]


def _ensure_message_attr(node, attr_name):
	if not cmds.attributeQuery(attr_name, node=node, exists=True):
		cmds.addAttr(node, longName=attr_name, attributeType="message")


def _connect_message_link(src_node, dst_node, attr_name):
	if not dst_node or not cmds.objExists(dst_node):
		return
	_ensure_message_attr(dst_node, attr_name)
	existing = cmds.listConnections(f"{dst_node}.{attr_name}", source=True, destination=False, plugs=True) or []
	for plug in existing:
		try:
			cmds.disconnectAttr(plug, f"{dst_node}.{attr_name}")
		except Exception:
			pass
	if src_node and cmds.objExists(src_node):
		src_long = (cmds.ls(src_node, long=True) or [src_node])[0]
		try:
			cmds.connectAttr(f"{src_long}.message", f"{dst_node}.{attr_name}", force=True)
		except Exception:
			pass


def _resolve_message_link(node, attr_name):
	if not node or not cmds.objExists(node) or not cmds.attributeQuery(attr_name, node=node, exists=True):
		return None
	conns = cmds.listConnections(f"{node}.{attr_name}", source=True, destination=False) or []
	for c in conns:
		if cmds.objExists(c):
			return (cmds.ls(c, long=True) or [c])[0]
	return None


def bind_layer_message_links(layer_grp, cards_mesh=None, curves_grp=None, scalp_mesh=None, proxy_mesh=None):
	"""用 Maya 标准 message 属性绑定图层组与网格/曲线/头皮/代理头壳（防止大纲重命名断链）。"""
	if not layer_grp or not cmds.objExists(layer_grp):
		return
	if cards_mesh is not None:
		_connect_message_link(cards_mesh, layer_grp, MSG_ATTR_CARDS)
	if curves_grp is not None:
		_connect_message_link(curves_grp, layer_grp, MSG_ATTR_CURVES)
	if scalp_mesh is not None:
		_connect_message_link(scalp_mesh, layer_grp, MSG_ATTR_SCALP)
	if proxy_mesh is not None:
		_connect_message_link(proxy_mesh, layer_grp, MSG_ATTR_PROXY)


def get_scene_bound_scalp_and_proxy(root_group=ROOT_GROUP_NAME):
	"""从已保存场景的图层 message 连接中自动还原绑定的头皮与代理头壳路径。"""
	if not cmds.objExists(root_group):
		return None, None
	scalp = None
	proxy = None
	for ch in (cmds.listRelatives(root_group, children=True, fullPath=True) or []):
		if not scalp:
			scalp = _resolve_message_link(ch, MSG_ATTR_SCALP)
		if not proxy:
			proxy = _resolve_message_link(ch, MSG_ATTR_PROXY)
		if scalp and proxy:
			break
	return scalp, proxy


def _ensure_group(name, parent=None):
	if parent and cmds.objExists(parent):
		children = cmds.listRelatives(parent, children=True, fullPath=True) or []
		for ch in children:
			if ch.rsplit("|", 1)[-1] == name:
				return ch
		return cmds.group(empty=True, name=name, parent=parent)
	if cmds.objExists(name):
		matches = cmds.ls(name, long=True) or []
		if matches:
			return matches[0]
	return cmds.group(empty=True, name=name)


# ---------------------------------------------------------------------------
# 1. 输入提取：Alembic / NURBS Curves / XGen Core / XGen IGS
# ---------------------------------------------------------------------------

def extract_strands_from_abc(abc_path, prefer_guides=False, group_filter=None):
	"""从 Alembic (.abc) 文件解析 ICurves 节点为 StrandInput 列表（兼容 groom_root_uv 与 UVsParam）。"""
	if not HAS_ALEMBIC:
		raise RuntimeError("当前 Python 环境缺少 alembic 模块，请在 Maya / mayapy 中运行。")
	if not abc_path or not os.path.isfile(abc_path):
		raise FileNotFoundError(f"未找到 Alembic 文件: {abc_path}")

	group_set = set(group_filter) if group_filter else None
	ar = abc.IArchive(abc_path)
	guide_strands = []
	render_strands = []

	def walk(obj, parent_mat=np.eye(4, dtype=np.float64)):
		md = obj.getMetaData()
		cur_mat = parent_mat.copy()
		if abcg.IXform.matches(md):
			xf = abcg.IXform(obj, abc.WrapExistingFlag.kWrapExisting)
			m = xf.getSchema().getValue().getMatrix()
			local_mat = np.array([[m[r][c] for c in range(4)] for r in range(4)], dtype=np.float64)
			cur_mat = local_mat @ parent_mat
		elif abcg.ICurves.matches(md):
			ic = abcg.ICurves(obj, abc.WrapExistingFlag.kWrapExisting)
			sch = ic.getSchema()
			samp = sch.getValue()
			n_verts = np.array(samp.getCurvesNumVertices(), dtype=np.int32)
			raw_pos = np.array([[p.x, p.y, p.z] for p in samp.getPositions()], dtype=np.float64)
			if len(raw_pos) > 0:
				ones = np.ones((len(raw_pos), 1), dtype=np.float64)
				world_pos = (np.hstack([raw_pos, ones]) @ cur_mat)[:, :3]
			else:
				world_pos = raw_pos

			is_guide = False
			root_uvs = None
			group_name = ""
			arb = sch.getArbGeomParams()
			if arb.valid():
				for i in range(arb.getNumProperties()):
					p = arb.getProperty(i)
					pname = p.getHeader().getName()
					if pname == "groom_guide":
						is_guide = True
					elif pname == "groom_group_name":
						try:
							vals = abcg.IStringGeomParam(arb, pname).getValueProperty().getValue()
							if len(vals) > 0:
								group_name = str(vals[0])
						except Exception:
							pass
					elif pname == "groom_root_uv" and p.isArray():
						try:
							arr = abc.IArrayProperty(arb, pname).getValue()
							root_uvs = [(float(u.x), float(u.y)) for u in arr]
						except Exception:
							pass

			# UE5 MetaHuman Groom Alembic 常将 RootUV 存在 UVsParam (kUniformScope 或 kVertexScope)
			if root_uvs is None:
				uvp = sch.getUVsParam()
				if uvp.valid():
					try:
						uv_scope = uvp.getScope()
						uv_vals = uvp.getValueProperty().getValue()
						if uv_scope == abcg.GeometryScope.kUniformScope and len(uv_vals) >= len(n_verts):
							root_uvs = [(float(u.x), float(u.y)) for u in uv_vals]
						elif uv_scope == abcg.GeometryScope.kVertexScope and len(uv_vals) > 0:
							root_uvs = []
							v_off = 0
							for c_nv in n_verts:
								cnt = int(c_nv)
								if v_off < len(uv_vals):
									u = uv_vals[v_off]
									root_uvs.append((float(u.x), float(u.y)))
								else:
									root_uvs.append(None)
								v_off += cnt
					except Exception:
						pass

			parent_obj = obj.getParent()
			if parent_obj is not None and not is_guide:
				p_props = parent_obj.getProperties()
				if p_props.getPropertyHeader(".geom") is None:
					for idx_p in range(p_props.getNumProperties()):
						if p_props.getPropertyHeader(idx_p).getName() == "groom_guide":
							is_guide = True

			if group_set is None or group_name in group_set:
				target_list = guide_strands if is_guide else render_strands
				offset = 0
				for idx, c_nv in enumerate(n_verts):
					cnt = int(c_nv)
					pts = world_pos[offset:offset + cnt]
					offset += cnt
					if cnt < 2:
						continue
					ruv = root_uvs[idx] if (root_uvs is not None and idx < len(root_uvs)) else None
					target_list.append(core.StrandInput(points=pts, root_uv=ruv, group_name=group_name))

		for i in range(obj.getNumChildren()):
			walk(obj.getChild(i), cur_mat)

	walk(ar.getTop())
	del ar
	gc.collect()

	if prefer_guides and guide_strands:
		return guide_strands
	return render_strands if render_strands else guide_strands


def _curve_transform_path(curve_node):
	"""返回曲线节点对应的 Transform 长路径。"""
	if not curve_node or not cmds.objExists(curve_node):
		return None
	long_n = (cmds.ls(curve_node, long=True) or [curve_node])[0]
	if cmds.nodeType(long_n) == "nurbsCurve":
		ps = cmds.listRelatives(long_n, parent=True, fullPath=True) or []
		return ps[0] if ps else long_n
	return long_n


def get_curve_card_override(curve_node):
	"""读取挂在曲线 Transform 上的单卡覆写配置（未设置时返回规范化默认值）。"""
	t_path = _curve_transform_path(curve_node)
	if not t_path:
		return core.normalize_card_override(None)
	raw = _get_json_attr(t_path, CARD_OVERRIDE_ATTR)
	return core.normalize_card_override(raw)


def set_curve_card_override(curve_node, override_dict):
	"""将规范化后的单卡覆写字典持久化到曲线 Transform 属性上（复制曲线时自动随曲线保留）。"""
	t_path = _curve_transform_path(curve_node)
	if not t_path:
		return None
	norm = core.normalize_card_override(override_dict)
	_set_json_attr(t_path, CARD_OVERRIDE_ATTR, norm)
	return norm


def reset_curve_card_overrides(curve_nodes):
	"""重置指定曲线列表的单卡覆写为跟随图层默认值。"""
	count = 0
	for n in curve_nodes or []:
		t_path = _curve_transform_path(n)
		if t_path and cmds.objExists(t_path):
			_set_json_attr(t_path, CARD_OVERRIDE_ATTR, dict(core.DEFAULT_CARD_OVERRIDE))
			count += 1
	return count


def extract_strands_from_nurbs_curves(curve_nodes, sample_points=24):
	"""从 Maya NURBS 曲线节点列表采样世界空间点阵为 StrandInput 列表（自动携带单卡覆写）。"""
	if not curve_nodes:
		return []

	shapes = []
	seen = set()
	for node in curve_nodes:
		if not cmds.objExists(node):
			continue
		ntype = cmds.nodeType(node)
		if ntype == "nurbsCurve":
			long_n = (cmds.ls(node, long=True) or [node])[0]
			if long_n not in seen:
				seen.add(long_n)
				shapes.append(long_n)
		else:
			rel = cmds.listRelatives(node, allDescendents=True, type="nurbsCurve", fullPath=True) or []
			for s in rel:
				if s not in seen and not cmds.getAttr(f"{s}.intermediateObject"):
					seen.add(s)
					shapes.append(s)

	strands = []
	for shp in shapes:
		try:
			dag = _get_dag_path(shp)
			fn_crv = om2.MFnNurbsCurve(dag)
			u_min, u_max = fn_crv.knotDomain
			cnt = max(2, int(sample_points))
			us = np.linspace(u_min, u_max, cnt)
			pts = np.empty((cnt, 3), dtype=np.float64)
			for i, u in enumerate(us):
				p = fn_crv.getPointAtParam(float(u), om2.MSpace.kWorld)
				pts[i] = (p.x, p.y, p.z)
			t_path = _curve_transform_path(shp)
			raw_ov = _get_json_attr(t_path, CARD_OVERRIDE_ATTR) if t_path else None
			strands.append(core.StrandInput(points=pts, overrides=raw_ov))
		except Exception:
			continue
	return strands


def extract_strands_from_maya_selection(nodes=None, source_mode="auto", prefer_guides=False, abc_path=None, group_filter=None):
	"""
	统一提取入口：支持 Alembic 文件、XGen Interactive Groom (IGS)、XGen Core、NURBS 曲线。
	"""
	if abc_path:
		strands = extract_strands_from_abc(abc_path, prefer_guides=prefer_guides, group_filter=group_filter)
		if not strands:
			raise RuntimeError("所选 Alembic 文件中未找到有效曲线数据。")
		return strands

	sel = list(nodes) if nodes else (cmds.ls(selection=True, long=True) or [])
	if not sel:
		raise RuntimeError("请先在 Maya 场景中选中 XGen 描述、引导线或 NURBS 曲线组。")

	# 1. 检测 XGen Interactive Groom (xgmSplineDescription)
	igs_shapes = []
	if source_mode in ("auto", "igs"):
		for n in sel:
			try:
				if cmds.nodeType(n) == "xgmSplineDescription":
					igs_shapes.append(n)
				else:
					igs_shapes.extend(cmds.listRelatives(n, allDescendents=True, type="xgmSplineDescription", fullPath=True) or [])
			except RuntimeError:
				pass

	if igs_shapes and source_mode in ("auto", "igs"):
		if not cmds.pluginInfo("AbcExport", q=True, loaded=True):
			cmds.loadPlugin("AbcExport", quiet=True)
		fd, tmp_abc = tempfile.mkstemp(prefix="zion_hc_igs_", suffix=".abc")
		os.close(fd)
		tmp_abc_posix = tmp_abc.replace("\\", "/")
		try:
			cur_frame = cmds.currentTime(q=True)
			roots = " ".join(f"-root {s}" for s in igs_shapes)
			job = f'-frameRange {cur_frame} {cur_frame} -worldSpace -attr groom_guide -attr groom_root_uv -dataFormat ogawa {roots} -file "{tmp_abc_posix}"'
			cmds.AbcExport(j=job)
			strands = extract_strands_from_abc(tmp_abc_posix, prefer_guides=prefer_guides)
			if strands:
				return strands
		finally:
			if os.path.isfile(tmp_abc_posix):
				os.remove(tmp_abc_posix)

	# 2. 检测 XGen Core (xgmPalette / xgmDescription / xgmGuide)
	xgen_guides = []
	if source_mode in ("auto", "xgen_core"):
		for n in sel:
			try:
				nt = cmds.nodeType(n)
				if nt == "xgmGuide":
					xgen_guides.append(n)
				elif nt in ("xgmPalette", "xgmDescription", "transform"):
					xgen_guides.extend(cmds.listRelatives(n, allDescendents=True, type="xgmGuide", fullPath=True) or [])
			except RuntimeError:
				pass

	if xgen_guides and source_mode in ("auto", "xgen_core"):
		before_curves = set(cmds.ls(type="nurbsCurve", long=True) or [])
		try:
			cmds.select(xgen_guides, replace=True)
			mel.eval("xgmCreateCurvesFromGuidesOption(0, 0, 1);")
		except Exception:
			try:
				mel.eval("XgGuidesToCurves;")
			except Exception:
				pass
		after_curves = set(cmds.ls(type="nurbsCurve", long=True) or [])
		new_curves = sorted(after_curves - before_curves)
		try:
			if new_curves:
				strands = extract_strands_from_nurbs_curves(new_curves)
				if strands:
					return strands
		finally:
			# 清理临时转换出来的曲线及其父变换节点
			parents_to_del = set()
			for c in new_curves:
				if cmds.objExists(c):
					p = cmds.listRelatives(c, parent=True, fullPath=True) or []
					parents_to_del.update(p)
			for p in parents_to_del:
				if cmds.objExists(p):
					cmds.delete(p)
			cmds.select(sel, replace=True)

	# 3. 检测普通 NURBS Curves
	strands = extract_strands_from_nurbs_curves(sel)
	if strands:
		return strands

	raise RuntimeError("选中对象中未检测到可提取的 XGen 描述、引导线或 NURBS 曲线。")


# ---------------------------------------------------------------------------
# 2. 头皮 & 代理头壳采样 (OM2 MFnMesh)
# ---------------------------------------------------------------------------

_SURFACE_TREES = {}


def _drop_surface(key):
	entry = _SURFACE_TREES.pop(key, None)
	if entry is not None:
		try:
			om2.MMessage.removeCallback(entry["callback"])
		except RuntimeError:
			pass


def clear_surface_caches():
	"""在场景切换和卸载时释放加速结构与 Maya 回调。"""
	for key in list(_SURFACE_TREES):
		_drop_surface(key)
	_NORMAL_MAPS.clear()
	_parse_card_metadata.cache_clear()


def _dirty_surface(node, entry):
	# Maya 并行求值也可能发出该消息。只打标记，主线程下次查询才重建。
	entry["dirty"] = True


def _surface_intersector(fn):
	"""复用未变形的头皮与代理加速结构。变换过的网格保留世界空间查询语义。"""
	dag = fn.getPath()
	if not dag.inclusiveMatrix().isEquivalent(om2.MMatrix(), 1.e-10):
		return None
	node = dag.node()
	handle = om2.MObjectHandle(node)
	key = handle.hashCode()
	entry = _SURFACE_TREES.get(key)
	if entry and (not entry["handle"].isValid() or entry["handle"].object() != node):
		_drop_surface(key)
		entry = None
	if entry and not entry["dirty"]:
		return entry["tree"]
	try:
		# 拉取几何输出，保证下一次变形能触发从 clean 到 dirty 的回调。
		fn.findPlug("outMesh", False).asMObject()
		tree = om2.MMeshIntersector()
		tree.create(node)
		if not entry:
			if len(_SURFACE_TREES) >= 4:
				_drop_surface(next(iter(_SURFACE_TREES)))
			entry = {"handle": handle, "dirty": True}
			entry["callback"] = om2.MNodeMessage.addNodeDirtyCallback(node, _dirty_surface, entry)
			_SURFACE_TREES[key] = entry
		entry.update(tree=tree, dirty=False)
		return tree
	except RuntimeError:
		return None


def _sample_surface_normals(fn, points):
	tree = _surface_intersector(fn)
	if tree is not None:
		values = [tree.getClosestPoint(p).normal for p in points]
		return core._normalize_rows(np.asarray([(n.x, n.y, n.z) for n in values]))
	values = [fn.getClosestNormal(p, om2.MSpace.kWorld)[0] for p in points]
	return np.asarray([(n.x, n.y, n.z) for n in values])


def sample_scalp_for_strands(scalp_mesh, strands, uv1_mode="root_point", root_embed_cm=0.0, uv_set="map1"):
	"""
	查询头皮网格：
	- 发根贴合与内插偏移 (root_embed_cm)
	- 沿发丝所有点的头皮最近法线
	- 采样 UV1 (rootUV)
	返回 (adjusted_strands, scalp_normals_per_strand, root_uvs, vertex_scalp_uvs)
	"""
	if not scalp_mesh or not cmds.objExists(scalp_mesh):
		return list(strands), None, [st.root_uv or (0.5, 0.5) for st in strands], None

	fn_scalp, _ = _get_mesh_fn(scalp_mesh)
	uv_sets = list(fn_scalp.getUVSetNames() or [])
	target_uv_set = uv_set if uv_set in uv_sets else (uv_sets[0] if uv_sets else None)

	adjusted_strands = []
	scalp_normals_list = []
	root_uvs = []
	vertex_uvs_list = [] if uv1_mode == "per_vertex" else None

	tree = _surface_intersector(fn_scalp)
	polygon = om2.MItMeshPolygon(fn_scalp.getPath()) if tree and vertex_uvs_list is not None else None
	embed = float(root_embed_cm)
	for st in strands:
		pts = np.asarray(st.points, dtype=np.float64).copy()
		m = len(pts)

		root_p = om2.MPoint(float(pts[0, 0]), float(pts[0, 1]), float(pts[0, 2]))
		if tree:
			root_hit = tree.getClosestPoint(root_p)
			closest_pt = om2.MPoint(root_hit.point)
			closest_n = root_hit.normal.normal()
		else:
			closest_pt, closest_n, _ = fn_scalp.getClosestPointAndNormal(root_p, om2.MSpace.kWorld)

		# 平滑根部吸附与微插（影响前 25% 点列，防止拐折突兀）
		if abs(embed) > 1e-6:
			target_root = np.asarray([closest_pt[j] - closest_n[j] * embed for j in range(3)])
			delta = target_root - pts[0]
			falloff_count = max(1, int(round(m * 0.25)))
			for k in range(falloff_count):
				w = 1.0 - float(k) / float(falloff_count)
				pts[k] += delta * w

		# 采样发根 UV1 (rootUV)
		ruv = st.root_uv
		if ruv is None:
			if target_uv_set:
				try:
					u, v, _ = fn_scalp.getUVAtPoint(closest_pt, om2.MSpace.kWorld, target_uv_set)
					ruv = (float(u), float(v))
				except Exception:
					ruv = (0.5, 0.5)
			else:
				ruv = (0.5, 0.5)
		root_uvs.append(ruv)

		# 沿发丝取贴面法线。根 UV 仍由 Maya 选择接缝侧，其余点复用命中的面。
		v_uv_arr = np.empty((m, 2), dtype=np.float64) if vertex_uvs_list is not None else None
		if tree:
			hits = [tree.getClosestPoint(om2.MPoint(*p)) for p in pts.tolist()]
			normals = [hit.normal for hit in hits]
			sn_arr = core._normalize_rows(np.asarray([(n.x, n.y, n.z) for n in normals]))
			if v_uv_arr is not None:
				v_uv_arr[:] = ruv
				if target_uv_set:
					for i, hit in enumerate(hits):
						try:
							polygon.setIndex(hit.face)
							v_uv_arr[i] = polygon.getUVAtPoint(om2.MPoint(hit.point), om2.MSpace.kObject, target_uv_set)
						except RuntimeError:
							pass
		else:
			sn_arr = np.empty((m, 3), dtype=np.float64)
			for i, point in enumerate(pts.tolist()):
				mp = om2.MPoint(*point)
				cpt, cnm, _ = fn_scalp.getClosestPointAndNormal(mp, om2.MSpace.kWorld)
				sn_arr[i] = (cnm.x, cnm.y, cnm.z)
				if v_uv_arr is not None:
					v_uv_arr[i] = ruv
					if target_uv_set:
						try:
							v_uv_arr[i] = fn_scalp.getUVAtPoint(cpt, om2.MSpace.kWorld, target_uv_set)[:2]
						except RuntimeError:
							pass

		adjusted_strands.append(core.StrandInput(
			points=pts,
			root_uv=ruv,
			width_hint=st.width_hint,
			clump_id=st.clump_id,
			group_name=st.group_name,
			overrides=dict(st.overrides) if isinstance(st.overrides, dict) else None,
		))
		scalp_normals_list.append(sn_arr)
		if vertex_uvs_list is not None:
			vertex_uvs_list.append(v_uv_arr)

	return adjusted_strands, scalp_normals_list, root_uvs, vertex_uvs_list


def sample_proxy_normals_for_mesh(mesh_name, proxy_mesh=None, scalp_mesh=None):
	"""为目标发片网格的所有顶点采样平滑代理头壳法线（无代理时按球心辐射法线估算）。"""
	fn_target, _ = _get_mesh_fn(mesh_name)
	pts = fn_target.getPoints(om2.MSpace.kWorld)
	if proxy_mesh and cmds.objExists(proxy_mesh):
		fn_proxy, _ = _get_mesh_fn(proxy_mesh)
		return _sample_surface_normals(fn_proxy, pts)

	# 无代理头壳时，以头皮包围盒中心（偏上 15% 近似颅心）做平滑外辐射法线
	if scalp_mesh and cmds.objExists(scalp_mesh):
		bb = cmds.exactWorldBoundingBox(scalp_mesh)
	else:
		bb = cmds.exactWorldBoundingBox(mesh_name)
	center = np.array([
		0.5 * (bb[0] + bb[3]),
		bb[1] + 0.45 * (bb[4] - bb[1]),
		0.5 * (bb[2] + bb[5]),
	], dtype=np.float64)

	raw_pts = np.array([[p.x, p.y, p.z] for p in pts], dtype=np.float64)
	dirs = raw_pts - center[None, :]
	return core._normalize_rows(dirs, fallback=(0.0, 1.0, 0.0))


# ---------------------------------------------------------------------------
# 3. OpenMaya 2.0 高性能发片构建与非破坏性 Layer 管理
# ---------------------------------------------------------------------------

def _set_flat_faces(fn, face_ids):
	"""使用面角法线，让封口和硬侧壁不参与正面的平滑。"""
	if not face_ids:
		return
	faces, vertices, normals = [], [], []
	for face in face_ids:
		ids = list(fn.getPolygonVertices(face))
		faces.extend([face] * len(ids))
		vertices.extend(ids)
		normals.extend([fn.getPolygonNormal(face, om2.MSpace.kWorld)] * len(ids))
	fn.setFaceVertexNormals(om2.MVectorArray(normals), om2.MIntArray(faces),
							om2.MIntArray(vertices), om2.MSpace.kWorld)
	fn.lockFaceVertexNormals(om2.MIntArray(faces), om2.MIntArray(vertices))


def create_or_replace_card_mesh(
	card_data,
	mesh_name,
	parent=None,
	uv0_name="map1",
	uv1_name="rootUV",
	color_set_name="colorSet1",
	lock_normals=True,
	guide_ids=None,
):
	"""使用 OpenMaya 2.0 一次性批量创建发片网格并写入双 UV、顶点色与锁定法线。"""
	if card_data.stats.get("vertices", 0) == 0:
		return None

	cmds.undoInfo(openChunk=True)
	try:
		if parent and cmds.objExists(parent):
			children = cmds.listRelatives(parent, children=True, fullPath=True) or []
			for ch in children:
				if ch.rsplit("|", 1)[-1] == mesh_name:
					cmds.delete(ch)
		elif cmds.objExists(mesh_name):
			cmds.delete(mesh_name)

		if parent and cmds.objExists(parent):
			card_transform = cmds.createNode("transform", name=mesh_name, parent=parent)
		else:
			card_transform = cmds.createNode("transform", name=mesh_name)
		transform_path = (cmds.ls(card_transform, long=True) or [card_transform])[0]
		transform_mobj = _get_dag_path(transform_path).node()

		verts = card_data.vertices
		m_points = om2.MPointArray([om2.MPoint(float(v[0]), float(v[1]), float(v[2])) for v in verts])
		m_counts = om2.MIntArray([int(c) for c in card_data.poly_counts])
		m_connects = om2.MIntArray([int(idx) for idx in card_data.poly_connects])

		fn_mesh = om2.MFnMesh()
		created_obj = fn_mesh.create(m_points, m_counts, m_connects, parent=transform_mobj)
		fn_shape_dag = om2.MFnDagNode(created_obj)
		fn_shape_dag.setName(f"{mesh_name}Shape")
		dag_shape = _get_dag_path(transform_path)
		dag_shape.extendToShape()
		fn_mesh = om2.MFnMesh(dag_shape)

		# UV0 (map1)
		existing_uvs = list(fn_mesh.getUVSetNames() or [])
		if uv0_name not in existing_uvs:
			fn_mesh.createUVSet(uv0_name)
		fn_mesh.setCurrentUVSetName(uv0_name)
		u0 = om2.MFloatArray([float(x) for x in card_data.uv0[:, 0]])
		v0 = om2.MFloatArray([float(x) for x in card_data.uv0[:, 1]])
		fn_mesh.setUVs(u0, v0, uv0_name)
		uv_ids = m_connects if card_data.uv0_connects is None else om2.MIntArray(card_data.uv0_connects.tolist())
		fn_mesh.assignUVs(m_counts, uv_ids, uv0_name)

		# UV1 (rootUV)
		if uv1_name not in list(fn_mesh.getUVSetNames() or []):
			fn_mesh.createUVSet(uv1_name)
		u1 = om2.MFloatArray([float(x) for x in card_data.uv1[:, 0]])
		v1 = om2.MFloatArray([float(x) for x in card_data.uv1[:, 1]])
		fn_mesh.setUVs(u1, v1, uv1_name)
		fn_mesh.assignUVs(m_counts, m_connects, uv1_name)
		fn_mesh.setCurrentUVSetName(uv0_name)

		# Vertex Colors (RGBA)
		if color_set_name not in list(fn_mesh.getColorSetNames() or []):
			fn_mesh.createColorSet(color_set_name, False)
		fn_mesh.setCurrentColorSetName(color_set_name)
		m_colors = om2.MColorArray([
			om2.MColor((float(c[0]), float(c[1]), float(c[2]), float(c[3])))
			for c in card_data.vertex_colors
		])
		v_indices = om2.MIntArray(list(range(len(verts))))
		fn_mesh.setVertexColors(m_colors, v_indices)

		# 软边 + 写入法线并锁定
		edge_ids = list(range(fn_mesh.numEdges))
		if edge_ids:
			fn_mesh.setEdgeSmoothings(edge_ids, [True] * len(edge_ids))
			# Maya 要先完成软边重算，否则下一次求值会覆盖刚写入的自定义法线。
			fn_mesh.cleanupEdgeSmoothing()
		m_normals = om2.MVectorArray([
			om2.MVector(float(n[0]), float(n[1]), float(n[2]))
			for n in card_data.normals
		])
		if lock_normals:
			fn_mesh.lockVertexNormals(v_indices)
		fn_mesh.setVertexNormals(m_normals, v_indices, om2.MSpace.kWorld)
		_set_flat_faces(fn_mesh, card_data.hard_faces)

		fn_mesh.updateSurface()

		# 保存元数据以支持 HairGrabber 类精修、局部更新与规范校验
		meta = {
			"card_vertex_ranges": card_data.card_vertex_ranges,
			"card_face_ranges": card_data.card_face_ranges,
			"card_slot_indices": card_data.card_slot_indices,
			"card_length_segments": card_data.card_length_segments,
			"stats": card_data.stats,
		}
		if card_data.hard_faces:
			# 硬侧壁可能有数十万面，仅保存连续面范围。
			spans = []
			for face in sorted(card_data.hard_faces):
				if spans and spans[-1][1] == face:
					spans[-1][1] += 1
				else:
					spans.append([face, face+1])
			meta["hard_face_ranges"] = spans
		if card_data.card_uv_ranges:
			meta["card_uv_ranges"] = card_data.card_uv_ranges
		if guide_ids:
			meta["guide_ids"] = guide_ids
		_set_json_attr(transform_path, CARD_META_ATTR, meta)
		return transform_path
	finally:
		cmds.undoInfo(closeChunk=True)


def save_strands_to_curve_group(strands, group_name, parent):
	"""将发丝点列保存为 NURBS 曲线组，便于非破坏性手动调整与重建。"""
	if not cmds.objExists(parent):
		return None
	children = cmds.listRelatives(parent, children=True, fullPath=True) or []
	for ch in children:
		if ch.rsplit("|", 1)[-1] == group_name:
			cmds.delete(ch)
	grp = cmds.group(empty=True, name=group_name, parent=parent)
	for i, st in enumerate(strands):
		pts = [(float(p[0]), float(p[1]), float(p[2])) for p in st.points]
		deg = 3 if len(pts) >= 4 else 1
		crv = cmds.curve(d=deg, p=pts, name=f"{group_name}_crv_{i:04d}")
		crv = cmds.parent(crv, grp)[0]
		if isinstance(st.overrides, dict):
			set_curve_card_override(crv, st.overrides)
		if st.root_uv is not None or st.width_hint is not None:
			_set_json_attr(crv, "zionStrandData", dict(root_uv=st.root_uv, width_hint=st.width_hint))
	cmds.setAttr(f"{grp}.visibility", False)
	return grp


def _root_projector(scalp_mesh, config):
	if not scalp_mesh or not config.root_contact:
		return None
	fn, _ = _get_mesh_fn(scalp_mesh)
	tree = _surface_intersector(fn)

	def project(point, embed):
		if tree:
			nearest = tree.getClosestPoint(om2.MPoint(*point))
			hit, normal = om2.MPoint(nearest.point), om2.MVector(nearest.normal).normal()
		else:
			hit, normal, _ = fn.getClosestPointAndNormal(om2.MPoint(*point), om2.MSpace.kWorld)
		target = hit - normal * embed
		return np.array([target.x, target.y, target.z])
	return project


def save_scene_atlas(uv_slots, root_group=ROOT_GROUP_NAME):
	if cmds.objExists(root_group) and uv_slots:
		data = [sl.to_dict() for sl in uv_slots]
		if _get_json_attr(root_group, "zionUVAtlas") != data:
			_set_json_attr(root_group, "zionUVAtlas", data)


def load_scene_atlas(root_group=ROOT_GROUP_NAME):
	return [core.UVSlot.from_dict(sl) for sl in (_get_json_attr(root_group, "zionUVAtlas") or [])]


def build_or_rebuild_layer(
	layer_config,
	uv_slots,
	strands=None,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.0,
	root_group=ROOT_GROUP_NAME,
	store_curves=True,
):
	"""创建或无损重建单个发片层。"""
	root = _ensure_group(root_group)
	layer_grp = _ensure_group(layer_config.name, parent=root)
	curves_grp_name = f"{layer_config.name}_Curves"
	mesh_name = f"{layer_config.name}_Cards"

	if strands is None:
		curves_grp = _get_layer_curves_group(layer_grp)
		if not curves_grp:
			raise RuntimeError(f"发片层「{layer_config.name}」未找到源曲线组，请先从外部发片或曲线提取生成。")
		guides = ordered_layer_guides(curves_grp, _resolve_layer_cards_mesh(layer_grp), rebuilding=True)
		strands = _sample_layer_guides(guides, max(16, layer_config.length_segments * 3))
		raw_mode = False
	else:
		raw_mode = True

	processed = core.filter_and_thin_strands(
		strands,
		sample_ratio=layer_config.sample_ratio if raw_mode else 1.0,
		max_strands=layer_config.max_strands if raw_mode else len(strands),
		min_root_spacing_cm=layer_config.min_root_spacing_cm if raw_mode else 0.0,
		seed=layer_config.seed,
	)
	if not processed:
		raise RuntimeError(f"发片层「{layer_config.name}」抽稀后没有有效发丝。")

	if not raw_mode and len(processed) != len(guides):
		raise RuntimeError(f"图层「{layer_config.name}」存在无效或零长度引导线，请修复后重建。")

	if raw_mode and layer_config.enable_clumping:
		processed = core.cluster_strands_to_clumps(processed, layer_config.clump_count, seed=layer_config.seed)

	curves_grp_path = _get_layer_curves_group(layer_grp)
	if raw_mode and store_curves:
		curves_grp_path = save_strands_to_curve_group(processed, curves_grp_name, layer_grp)
		guides = ordered_layer_guides(curves_grp_path)
		# 首建与后续拖动都按实际 NURBS 取样，避免首次编辑或撤销时折线跳变。
		sampled = _sample_layer_guides(guides, max(16, layer_config.length_segments * 3))
		if len(sampled) != len(processed):
			raise RuntimeError("保存的引导线数量与输入不一致，请检查退化曲线。")
		processed = sampled
	guide_ids = None
	if not raw_mode or store_curves:
		guide_ids = [om2.MFnDagNode(_get_dag_path(path)).uuid().asString() for path in guides]

	adj_strands, scalp_normals, root_uvs, vert_scalp_uvs = sample_scalp_for_strands(
		scalp_mesh,
		processed,
		uv1_mode=layer_config.uv1_mode,
		root_embed_cm=layer_config.root_embed_cm,
	)

	card_data = core.build_cards_mesh_data(
		adj_strands,
		layer_config,
		uv_slots,
		scalp_normals_per_strand=scalp_normals,
		root_uvs_per_strand=root_uvs,
		vertex_scalp_uvs_per_strand=vert_scalp_uvs,
		project_root=_root_projector(scalp_mesh, layer_config),
	)

	prev_linked_mesh = _resolve_message_link(layer_grp, MSG_ATTR_CARDS)
	preview_sg = _get_mesh_shading_group(prev_linked_mesh) if prev_linked_mesh else None
	if prev_linked_mesh and cmds.objExists(prev_linked_mesh) and prev_linked_mesh.rsplit("|", 1)[-1] != mesh_name:
		cmds.delete(prev_linked_mesh)
	_delete_legacy_direct_shapes(layer_grp)

	mesh_path = create_or_replace_card_mesh(card_data, mesh_name, parent=layer_grp, lock_normals=True, guide_ids=guide_ids)
	if mesh_path:
		cmds.sets(mesh_path, edit=True, forceElement=preview_sg or "initialShadingGroup")
	if mesh_path and float(proxy_normal_blend) > 1e-4:
		apply_proxy_normal_transfer([mesh_path], proxy_mesh=proxy_mesh, scalp_mesh=scalp_mesh, blend_weight=proxy_normal_blend, lock_normals=True, source_normals=card_data.normals)

	if guide_ids and mesh_path:
		# 在建层时完成面角到法线的索引，避免首次拖动时遍历整个大网格。
		fn, dag = _get_mesh_fn(mesh_path)
		_vertex_normal_ids(fn, dag)
	bind_layer_message_links(
		layer_grp,
		cards_mesh=mesh_path,
		curves_grp=curves_grp_path,
		scalp_mesh=scalp_mesh,
		proxy_mesh=proxy_mesh,
	)
	layer_config.source_kind = "procedural"
	_set_json_attr(layer_grp, CONFIG_ATTR, layer_config.to_dict())
	# 清除已取消的绑定，避免关闭面板后重新套用旧代理或头皮。
	for attr, node in ((MSG_ATTR_SCALP, scalp_mesh), (MSG_ATTR_PROXY, proxy_mesh)):
		if not node and _resolve_message_link(layer_grp, attr):
			_connect_message_link(None, layer_grp, attr)
	_set_json_attr(layer_grp, "zionProxyBlend", float(proxy_normal_blend))
	save_scene_atlas(uv_slots, root_group)
	if root_group == ROOT_GROUP_NAME:
		if raw_mode and store_curves:
			color = _get_json_attr(layer_grp, "zionGuideColor")
			if color:
				set_guide_color(layer_config.name, color)
		mark_layers_changed()
		sync.notify_topology(layer_config.name)
	return mesh_path, card_data.stats


def _iter_card_vertex_groups(meta, num_vertices):
	"""统一遍历程序化层 (card_vertex_ranges) 与外部接管层 (card_vertex_lists) 的单卡顶点列表。"""
	if not meta:
		return [list(range(int(num_vertices)))]
	if meta.get("card_vertex_lists"):
		return [list(vlist) for vlist in meta["card_vertex_lists"]]
	if meta.get("card_vertex_ranges"):
		return [list(range(int(vs), int(ve))) for vs, ve in meta["card_vertex_ranges"]]
	return [list(range(int(num_vertices)))]


def _iter_card_face_groups(meta, num_faces):
	"""统一遍历单卡面索引集合。"""
	if not meta:
		return [list(range(int(num_faces)))]
	if meta.get("card_face_lists"):
		return [list(flist) for flist in meta["card_face_lists"]]
	if meta.get("card_face_ranges"):
		return [list(range(int(fs), int(fe))) for fs, fe in meta["card_face_ranges"]]
	return [list(range(int(num_faces)))]


def _collect_mesh_transforms(nodes):
	"""从任意节点/组/形节点列表中去重收集可见多边形网格 Transform 长路径。"""
	transforms = []
	seen = set()
	for node in nodes or []:
		if not cmds.objExists(node):
			continue
		long_nodes = cmds.ls(node, long=True) or [node]
		for ln in long_nodes:
			ntype = cmds.nodeType(ln)
			if ntype == "mesh":
				if cmds.getAttr(f"{ln}.intermediateObject"):
					continue
				parents = cmds.listRelatives(ln, parent=True, fullPath=True) or []
				if parents and parents[0] not in seen:
					seen.add(parents[0])
					transforms.append(parents[0])
			else:
				shapes = cmds.listRelatives(ln, shapes=True, type="mesh", fullPath=True) or []
				valid_sh = [s for s in shapes if not cmds.getAttr(f"{s}.intermediateObject")]
				if valid_sh:
					if ln not in seen:
						seen.add(ln)
						transforms.append(ln)
				else:
					desc = cmds.listRelatives(ln, allDescendents=True, type="mesh", fullPath=True) or []
					for s in desc:
						if cmds.getAttr(f"{s}.intermediateObject"):
							continue
						parents = cmds.listRelatives(s, parent=True, fullPath=True) or []
						if parents and parents[0] not in seen:
							seen.add(parents[0])
							transforms.append(parents[0])
	return transforms


def _read_mesh_uv0_per_vertex(fn_mesh, uv0_name="map1"):
	"""读取网格每个顶点的平均 UV0 坐标 (V, 2)；缺失 UV0 时返回全零数组。"""
	n_verts = fn_mesh.numVertices
	uv_sets = list(fn_mesh.getUVSetNames() or [])
	if uv0_name not in uv_sets:
		return np.zeros((n_verts, 2), dtype=np.float64), False
	u_arr, v_arr = fn_mesh.getUVs(uv0_name)
	_, uv_ids = fn_mesh.getAssignedUVs(uv0_name)
	_, poly_connects = fn_mesh.getVertices()
	if len(u_arr) == 0 or len(uv_ids) == 0:
		return np.zeros((n_verts, 2), dtype=np.float64), False

	u_sum = np.zeros(n_verts, dtype=np.float64)
	v_sum = np.zeros(n_verts, dtype=np.float64)
	cnt = np.zeros(n_verts, dtype=np.int32)
	for vid, uvid in zip(poly_connects, uv_ids):
		if 0 <= int(vid) < n_verts and 0 <= int(uvid) < len(u_arr):
			u_sum[vid] += float(u_arr[uvid])
			v_sum[vid] += float(v_arr[uvid])
			cnt[vid] += 1
	safe_cnt = np.maximum(1, cnt)
	out = np.column_stack([u_sum / safe_cnt, v_sum / safe_cnt])
	return out, True


def _flip_uv_shells_v_inplace(fn_mesh, face_lists, shell_indices, uv0_name="map1"):
	"""在指定发片 Shell 的面 UV 上原地垂直翻转 V（保持 U 与接缝完整）。"""
	if not shell_indices:
		return 0
	if uv0_name not in list(fn_mesh.getUVSetNames() or []):
		return 0
	u_arr, v_arr = fn_mesh.getUVs(uv0_name)
	uv_counts, uv_ids = fn_mesh.getAssignedUVs(uv0_name)
	u_list = list(u_arr)
	v_list = list(v_arr)

	face_offsets = []
	cur = 0
	for c in uv_counts:
		face_offsets.append((cur, cur + int(c)))
		cur += int(c)

	flipped_shells = 0
	for s_idx in shell_indices:
		if not (0 <= int(s_idx) < len(face_lists)):
			continue
		uv_set = set()
		for fi in face_lists[s_idx]:
			if 0 <= int(fi) < len(face_offsets):
				s, e = face_offsets[fi]
				for k in range(s, e):
					uv_set.add(int(uv_ids[k]))
		if not uv_set:
			continue
		vs = [v_list[k] for k in uv_set]
		vmin, vmax = min(vs), max(vs)
		for k in uv_set:
			v_list[k] = float(vmin + vmax - v_list[k])
		flipped_shells += 1

	if flipped_shells > 0:
		fn_mesh.setUVs(om2.MFloatArray(u_list), om2.MFloatArray(v_list), uv0_name)
		fn_mesh.updateSurface()
	return flipped_shells


def _analyze_card_mesh(mesh_path, layer_config, scalp_mesh=None, uv0_name="map1"):
	"""仅读取几何与 UV，供保真接管和可编辑建片共用。"""
	fn_mesh, _ = _get_mesh_fn(mesh_path)
	pts = fn_mesh.getPoints(om2.MSpace.kWorld)
	n_verts = len(pts)
	if n_verts == 0:
		raise RuntimeError(f"网格 {mesh_path} 不包含有效顶点。")

	verts_np = np.array([[p.x, p.y, p.z] for p in pts], dtype=np.float64)
	poly_counts_m, poly_connects_m = fn_mesh.getVertices()
	poly_counts = np.array([int(c) for c in poly_counts_m], dtype=np.int32)
	poly_connects = np.array([int(i) for i in poly_connects_m], dtype=np.int32)

	uv0_per_vert, _ = _read_mesh_uv0_per_vertex(fn_mesh, uv0_name=uv0_name)

	scalp_pts = None
	scalp_uvs = None
	if scalp_mesh and cmds.objExists(scalp_mesh):
		fn_scalp, _ = _get_mesh_fn(scalp_mesh)
		s_uv_sets = list(fn_scalp.getUVSetNames() or [])
		target_scalp_uv = uv0_name if uv0_name in s_uv_sets else (s_uv_sets[0] if s_uv_sets else None)
		scalp_pts = np.empty((n_verts, 3), dtype=np.float64)
		scalp_uvs = np.full((n_verts, 2), 0.5, dtype=np.float64)
		for i, p in enumerate(pts):
			cpt, _ = fn_scalp.getClosestPoint(p, om2.MSpace.kWorld)
			scalp_pts[i] = (cpt.x, cpt.y, cpt.z)
			if target_scalp_uv:
				try:
					su, sv, _ = fn_scalp.getUVAtPoint(cpt, om2.MSpace.kWorld, target_scalp_uv)
					scalp_uvs[i] = (float(su), float(sv))
				except Exception:
					scalp_uvs[i] = (0.5, 0.5)

	return core.compute_external_cards_enrichment(
		verts_np,
		poly_counts,
		poly_connects,
		uv0_per_vert,
		scalp_closest_points=scalp_pts,
		scalp_closest_uvs=scalp_uvs,
		vertex_color_map=layer_config.vertex_color_map,
		layer_depth=layer_config.layer_depth,
		root_at_top_maya=layer_config.root_at_top_maya,
		uv1_mode=layer_config.uv1_mode,
		seed=layer_config.seed,
	)


def _copy_open_guide(shape, parent, name, scalp_fn):
	"""复制世界空间 CV 和节点矢量，不复制输入历史或第三方节点。"""
	fn = om2.MFnNurbsCurve(_get_dag_path(shape))
	if fn.form != om2.MFnNurbsCurve.kOpen or fn.length() < 1e-4:
		raise RuntimeError(f"请选择有长度的开放曲线：{shape}")
	points = fn.cvPositions(om2.MSpace.kWorld)
	guide = cmds.curve(
		name=name, degree=fn.degree, knot=list(fn.knots()),
		pointWeight=[(p.x, p.y, p.z, p.w) for p in points],
	)
	guide = cmds.parent(guide, parent)[0]
	if scalp_fn is not None:
		def distance(p):
			return p.distanceTo(scalp_fn.getClosestPoint(p, om2.MSpace.kWorld)[0])
		if distance(points[0]) > distance(points[-1]) + 1e-5:
			cmds.reverseCurve(guide, replaceOriginal=True, constructionHistory=False)
	source = _curve_transform_path(shape)
	strand_data = _get_json_attr(source, "zionStrandData")
	if strand_data:
		_set_json_attr(guide, "zionStrandData", strand_data)
	override = _get_json_attr(source, CARD_OVERRIDE_ATTR)
	if override:
		set_curve_card_override(guide, override)
	return (cmds.ls(guide, long=True) or [guide])[0]


def _mesh_guides(shapes, cfg, uv_slots, scalp_mesh):
	"""按多边形连通片提取中心线，拟合单卡覆写，保留原网格。"""
	strands = []
	cfg.width_random = cfg.twist_random_deg = 0.0
	for shape in shapes:
		data = _analyze_card_mesh(shape, cfg, scalp_mesh)
		guides = data["centerline_strands"]
		if not guides or len(guides) != data["stats"]["cards"]:
			raise RuntimeError(f"无法为每个连通片提取中心线，请检查网格与 UV：{shape}")
		adjusted, normals, _, _ = sample_scalp_for_strands(scalp_mesh, guides, root_embed_cm=cfg.root_embed_cm)
		for i, guide in enumerate(guides):
			guide.overrides = core.fit_card_override(
				adjusted[i], data["centerline_frames"][i], cfg, uv_slots,
				scalp_normals=normals[i] if normals is not None else None,
			)
			strands.append(guide)
	return strands


def create_editable_layers(
	template, uv_slots, source_type, nodes=None, separate=False, reserved_names=(),
	scalp_mesh=None, proxy_mesh=None, proxy_normal_blend=0.0, root_group=ROOT_GROUP_NAME,
):
	"""选中曲线或网格直接建片。每个输入只处理一次，已有图层和输入对象保持不动。"""
	if source_type not in ("mesh", "nurbsCurve"):
		raise ValueError(source_type)
	selected = list(nodes) if nodes is not None else (cmds.ls(selection=True, long=True) or [])
	if not selected or any("." in n for n in selected):
		raise RuntimeError("请选择完整的曲线、发片网格或它们所在的组。")
	excluded = []
	for node in (root_group, LOD_GROUP_NAME, scalp_mesh, proxy_mesh):
		if node and cmds.objExists(node):
			excluded.extend(cmds.ls(node, long=True) or [])
	seen = set()
	batches = []
	for node in selected:
		shapes = []
		for shape in cmds.ls(node, dag=True, type=source_type, long=True, noIntermediate=True) or []:
			if shape in seen or any(shape == p or shape.startswith(p + "|") for p in excluded):
				continue
			seen.add(shape)
			shapes.append(shape)
		if shapes:
			batches.append((node, shapes))
	if not batches:
		kind = "多边形发片" if source_type == "mesh" else "开放 NURBS 曲线"
		raise RuntimeError(f"请在 Zion 输出组外选择{kind}或其所在组。")
	if not separate:
		batches = [(template.name, [shape for _, shapes in batches for shape in shapes])]

	taken = set(reserved_names)
	taken.update(l["config"].name for l in list_scene_layers(root_group))
	scalp_fn = _get_mesh_fn(scalp_mesh)[0] if scalp_mesh else None
	results = []
	created = []
	root_existed = cmds.objExists(root_group)
	cmds.undoInfo(openChunk=True, chunkName="ZionCreateEditableCards")
	try:
		root = _ensure_group(root_group)
		for node, shapes in batches:
			cfg = core.CardLayerConfig.from_dict(template.to_dict())
			cfg.source_kind = "procedural"
			base = template.name
			if separate:
				label = re.sub(r"[^a-zA-Z0-9_]+", "_", node.split("|")[-1]).strip("_")
				base = "Hair_" + (label or "Group")
			cfg.name = base
			suffix = 2
			while cfg.name in taken or cmds.objExists(cfg.name):
				cfg.name = f"{base}_{suffix:02d}"
				suffix += 1
			taken.add(cfg.name)
			layer = cmds.group(empty=True, name=cfg.name, parent=root)
			created.append(layer)
			group_name = f"{cfg.name}_Curves"
			if source_type == "mesh":
				strands = _mesh_guides(shapes, cfg, uv_slots, scalp_mesh)
				group = save_strands_to_curve_group(strands, group_name, layer)
			else:
				group = cmds.group(empty=True, name=group_name, parent=layer)
				for i, shape in enumerate(shapes):
					_copy_open_guide(shape, group, f"{group_name}_crv_{i:04d}", scalp_fn)
			bind_layer_message_links(layer, curves_grp=group)
			mesh, stats = build_or_rebuild_layer(
				cfg, uv_slots, scalp_mesh=scalp_mesh, proxy_mesh=proxy_mesh,
				proxy_normal_blend=proxy_normal_blend, root_group=root_group,
			)
			cmds.setAttr(f"{group}.visibility", True)
			results.append({"config": cfg, "mesh": mesh, "stats": stats, "curves_group": group})
		return results
	except Exception:
		for layer in reversed(created):
			if cmds.objExists(layer):
				cmds.delete(layer)
		if not root_existed and cmds.objExists(root_group) and not cmds.listRelatives(root_group, children=True):
			cmds.delete(root_group)
		raise
	finally:
		cmds.undoInfo(closeChunk=True)


def _enrich_card_mesh_metahuman(
	mesh_path,
	layer_config,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.85,
	auto_fix_uv_root_top=False,
	uv0_name="map1",
	uv1_name="rootUV",
	color_set_name="colorSet1",
	source_kind="manual_mesh",
):
	"""对目标发片网格就地执行 Shell 识别、UV1(rootUV) 写入、RGBA 顶点色烘焙与头壳锁法线。"""
	fn_mesh, _ = _get_mesh_fn(mesh_path)
	n_verts = fn_mesh.numVertices
	poly_counts_m, poly_connects_m = fn_mesh.getVertices()
	enriched = _analyze_card_mesh(mesh_path, layer_config, scalp_mesh, uv0_name)

	flipped_fixed = 0
	if auto_fix_uv_root_top and enriched["inverted_v_shell_indices"]:
		flipped_fixed = _flip_uv_shells_v_inplace(
			fn_mesh,
			enriched["card_face_lists"],
			enriched["inverted_v_shell_indices"],
			uv0_name=uv0_name,
		)
		if flipped_fixed > 0:
			enriched["stats"]["root_top_ratio"] = 1.0

	# 写入 UV1 (rootUV)
	if uv1_name not in list(fn_mesh.getUVSetNames() or []):
		fn_mesh.createUVSet(uv1_name)
	u1 = om2.MFloatArray([float(x) for x in enriched["uv1"][:, 0]])
	v1 = om2.MFloatArray([float(x) for x in enriched["uv1"][:, 1]])
	fn_mesh.setUVs(u1, v1, uv1_name)
	fn_mesh.assignUVs(poly_counts_m, poly_connects_m, uv1_name)
	if uv0_name in list(fn_mesh.getUVSetNames() or []):
		fn_mesh.setCurrentUVSetName(uv0_name)

	# 写入 RGBA 顶点色
	if color_set_name not in list(fn_mesh.getColorSetNames() or []):
		fn_mesh.createColorSet(color_set_name, False)
	fn_mesh.setCurrentColorSetName(color_set_name)
	m_colors = om2.MColorArray([
		om2.MColor((float(c[0]), float(c[1]), float(c[2]), float(c[3])))
		for c in enriched["vertex_colors"]
	])
	v_indices = om2.MIntArray(list(range(n_verts)))
	fn_mesh.setVertexColors(m_colors, v_indices)
	fn_mesh.updateSurface()

	# 头壳法线传递或锁定现有法线
	if float(proxy_normal_blend) > 1e-4:
		apply_proxy_normal_transfer([mesh_path], proxy_mesh=proxy_mesh, scalp_mesh=scalp_mesh, blend_weight=proxy_normal_blend, lock_normals=True)
	else:
		fn_mesh.lockVertexNormals(v_indices)
		fn_mesh.updateSurface()

	meta = {
		"card_vertex_lists": enriched["card_vertex_lists"],
		"card_face_lists": enriched["card_face_lists"],
		"preserve_mesh": True,
		"source_kind": str(source_kind),
		"flipped_v_fixed": int(flipped_fixed),
		"stats": enriched["stats"],
	}
	_set_json_attr(mesh_path, CARD_META_ATTR, meta)
	return enriched


def ingest_external_card_meshes(
	source_meshes,
	layer_config,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.85,
	auto_fix_uv_root_top=False,
	extract_curves=True,
	root_group=ROOT_GROUP_NAME,
	source_kind="manual_mesh",
	uv0_name="map1",
	uv1_name="rootUV",
	color_set_name="colorSet1",
):
	"""
	无损接管外部发片网格 (GS CurveTools / HairCardCreator / 手工面片) 到指定发片层：
	- 完整保留原始造型与 UV0（不破坏源插件历史）
	- 自动补齐 UV1 (rootUV)、MetaHuman RGBA 顶点色、Proxy Dome 锁法线
	- 可选逆向提取发片中心线至 <Layer>_Curves，以无缝驱动多级 LOD1/LOD2 生成
	"""
	transforms = _collect_mesh_transforms(source_meshes)
	if not transforms:
		raise RuntimeError("未检测到可接管的外部多边形发片网格。")

	cmds.undoInfo(openChunk=True)
	tmp_dups = []
	try:
		root = _ensure_group(root_group)
		layer_grp = _ensure_group(layer_config.name, parent=root)
		curves_grp_name = f"{layer_config.name}_Curves"
		mesh_name = f"{layer_config.name}_Cards"

		# 清理旧目标网格（含旧场景遗留的直接挂在图层组下的 Mesh Shape）
		for ch in (cmds.listRelatives(layer_grp, children=True, fullPath=True) or []):
			if ch.rsplit("|", 1)[-1] == mesh_name:
				cmds.delete(ch)
		_delete_legacy_direct_shapes(layer_grp)

		# 非破坏性复制源网格（保留原 GS/HCC 动态节点）
		for idx, src in enumerate(transforms):
			dup = cmds.duplicate(src, rr=True, name=f"__zion_ext_dup_{idx}")[0]
			for attr in ("tx", "ty", "tz", "rx", "ry", "rz", "sx", "sy", "sz"):
				try:
					cmds.setAttr(f"{dup}.{attr}", lock=False)
				except Exception:
					pass
			if cmds.listRelatives(dup, parent=True):
				dup = cmds.parent(dup, world=True)[0]
			cmds.delete(dup, constructionHistory=True)
			tmp_dups.append(dup)

		if len(tmp_dups) > 1:
			combined = cmds.polyUnite(tmp_dups, constructionHistory=False, mergeUVSets=True, name=mesh_name)[0]
			tmp_dups = []
		else:
			combined = cmds.rename(tmp_dups[0], mesh_name)
			tmp_dups = []

		cmds.makeIdentity(combined, apply=True, translate=True, rotate=True, scale=True, normal=False)
		cmds.delete(combined, constructionHistory=True)
		mesh_path = cmds.parent(combined, layer_grp)[0]
		mesh_path = (cmds.ls(mesh_path, long=True) or [mesh_path])[0]

		enriched = _enrich_card_mesh_metahuman(
			mesh_path,
			layer_config,
			scalp_mesh=scalp_mesh,
			proxy_mesh=proxy_mesh,
			proxy_normal_blend=proxy_normal_blend,
			auto_fix_uv_root_top=auto_fix_uv_root_top,
			uv0_name=uv0_name,
			uv1_name=uv1_name,
			color_set_name=color_set_name,
			source_kind=source_kind,
		)

		curves_grp_path = _get_layer_curves_group(layer_grp)
		if extract_curves and enriched["centerline_strands"]:
			curves_grp_path = save_strands_to_curve_group(enriched["centerline_strands"], curves_grp_name, layer_grp)

		bind_layer_message_links(
			layer_grp,
			cards_mesh=mesh_path,
			curves_grp=curves_grp_path,
			scalp_mesh=scalp_mesh,
			proxy_mesh=proxy_mesh,
		)
		layer_config.source_kind = str(source_kind)
		_set_json_attr(layer_grp, CONFIG_ATTR, layer_config.to_dict())
		if root_group == ROOT_GROUP_NAME:
			mark_layers_changed()
			sync.notify_topology(layer_config.name)
		return mesh_path, enriched["stats"]
	finally:
		for n in tmp_dups:
			if cmds.objExists(n):
				cmds.delete(n)
		cmds.undoInfo(closeChunk=True)


def refresh_external_layer_metahuman_data(
	layer_name,
	layer_config,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.85,
	auto_fix_uv_root_top=False,
	root_group=ROOT_GROUP_NAME,
):
	"""就地刷新已接管外部发片层的 UV1(rootUV)、RGBA 顶点色与头壳锁法线。"""
	layers = list_scene_layers(root_group)
	target = next((l for l in layers if l["config"].name == layer_name), None)
	if not target or not target.get("mesh"):
		raise RuntimeError(f"发片层「{layer_name}」尚未生成有效发片网格。")
	enriched = _enrich_card_mesh_metahuman(
		target["mesh"],
		layer_config,
		scalp_mesh=scalp_mesh,
		proxy_mesh=proxy_mesh,
		proxy_normal_blend=proxy_normal_blend,
		auto_fix_uv_root_top=auto_fix_uv_root_top,
		source_kind=layer_config.source_kind or "manual_mesh",
	)
	_set_json_attr(target["group"], CONFIG_ATTR, layer_config.to_dict())
	return target["mesh"], enriched["stats"]


def list_scene_layers(root_group=ROOT_GROUP_NAME):
	"""扫描场景中的发片层及其配置与统计信息。"""
	if not cmds.objExists(root_group):
		return []
	children = cmds.listRelatives(root_group, children=True, fullPath=True) or []
	layers = []
	for ch in children:
		cfg_dict = _get_json_attr(ch, CONFIG_ATTR)
		if not cfg_dict:
			continue
		cfg = core.CardLayerConfig.from_dict(cfg_dict)
		card_mesh = _resolve_layer_cards_mesh(ch)
		stats = {"cards": 0, "triangles": 0}
		preserve_mesh = False
		if card_mesh:
			meta = _get_card_meta(card_mesh) or {}
			stats = meta.get("stats") or {"cards": 0, "triangles": int(cmds.polyEvaluate(card_mesh, triangle=True) or 0)}
			preserve_mesh = bool(meta.get("preserve_mesh", False))
		layers.append({
			"group": ch,
			"mesh": card_mesh,
			"config": cfg,
			"stats": stats,
			"preserve_mesh": preserve_mesh,
			"visible": bool(cmds.getAttr(f"{ch}.visibility")),
		})
	return layers


# ---------------------------------------------------------------------------
# 4. 后处理与 HairGrabber 风格微调辅助
# ---------------------------------------------------------------------------

def apply_proxy_normal_transfer(target_meshes, proxy_mesh=None, scalp_mesh=None, blend_weight=0.85, lock_normals=True, source_normals=None):
	"""将代理头壳的平滑法线混合传递到发片网格并锁定法线。"""
	for mesh in target_meshes or []:
		if not cmds.objExists(mesh):
			continue
		fn_mesh, _ = _get_mesh_fn(mesh)
		n_verts = fn_mesh.numVertices
		if n_verts == 0:
			continue
		v_indices = om2.MIntArray(list(range(n_verts)))
		fn_mesh.unlockVertexNormals(v_indices)

		cur_normals = source_normals
		if cur_normals is None:
			cur_normals = np.empty((n_verts, 3), dtype=np.float64)
			for vid in range(n_verts):
				vn = fn_mesh.getVertexNormal(vid, True, om2.MSpace.kWorld)
				cur_normals[vid] = (vn.x, vn.y, vn.z)

		proxy_normals = sample_proxy_normals_for_mesh(mesh, proxy_mesh=proxy_mesh, scalp_mesh=scalp_mesh)
		final_normals = core.blend_proxy_normals(cur_normals, proxy_normals, blend_weight=blend_weight)

		m_vec = om2.MVectorArray([om2.MVector(float(n[0]), float(n[1]), float(n[2])) for n in final_normals])
		if lock_normals:
			fn_mesh.lockVertexNormals(v_indices)
		fn_mesh.setVertexNormals(m_vec, v_indices, om2.MSpace.kWorld)
		meta = _get_card_meta(mesh) or {}
		if meta.get("hard_face_ranges") and fn_mesh.numPolygons == meta["stats"]["faces"]:
			_set_flat_faces(fn_mesh,[i for a,b in meta["hard_face_ranges"] for i in range(a,b)])
		fn_mesh.updateSurface()


def refresh_vertex_colors(mesh_name, layer_config, color_set_name="colorSet1", uv0_name="map1"):
	"""按新顶点色通道映射无损刷新已有发片网格（含外部接管发片）的 RGBA 顶点色。"""
	if not cmds.objExists(mesh_name):
		return
	meta = _get_card_meta(mesh_name)
	fn_mesh, _ = _get_mesh_fn(mesh_name)
	n_verts = fn_mesh.numVertices
	if n_verts == 0:
		return
	v_colors = np.zeros((n_verts, 4), dtype=np.float32)

	vmap = layer_config.vertex_color_map or {}
	sem_r = vmap.get("r", "root_to_tip")
	sem_g = vmap.get("g", "random_card_id")
	sem_b = vmap.get("b", "layer_depth")
	sem_a = vmap.get("a", "mobility")

	rng = np.random.default_rng(int(layer_config.seed))

	if meta and meta.get("card_vertex_ranges") and not meta.get("preserve_mesh"):
		layout = list(core.section_layout(layer_config))
		by_rows = {}
		segments = meta.get("card_length_segments") or []
		for i, (start, end) in enumerate(meta["card_vertex_ranges"]):
			rows = (segments[i] if i < len(segments) else layer_config.length_segments) + 1
			if rows not in by_rows:
				by_rows[rows] = list(core.section_indices(layout, rows))
			sections = by_rows[rows]
			if end > n_verts or end - start != sum(len(grid) for _, grid in sections):
				raise ValueError("截面与已建网格不一致，请先重建当前层。")
			card_rand = np.array([rng.random()])
			for u, grid in sections:
				stop = start + len(grid)
				colors = core._color_grid(layer_config, np.linspace(0., 1., rows), u, card_rand)
				v_colors[start:stop] = colors.reshape(-1, 4)[grid]
				start = stop
	else:
		# 外部接管或任意拓扑发片：基于 UV0 逐 Shell 重算 t_len / u_frac
		uv0_per_vert, _ = _read_mesh_uv0_per_vertex(fn_mesh, uv0_name=uv0_name)
		v_groups = _iter_card_vertex_groups(meta, n_verts)
		for v_ids in v_groups:
			if not v_ids:
				continue
			card_rand = float(rng.random())
			sh_uv = uv0_per_vert[v_ids]
			umin, umax = float(sh_uv[:, 0].min()), float(sh_uv[:, 0].max())
			vmin, vmax = float(sh_uv[:, 1].min()), float(sh_uv[:, 1].max())
			du = max(1e-6, umax - umin)
			dv = max(1e-6, vmax - vmin)
			for local_i, vid in enumerate(v_ids):
				if vid >= n_verts:
					continue
				v_norm = (float(sh_uv[local_i, 1]) - vmin) / dv
				t_len = (1.0 - v_norm) if layer_config.root_at_top_maya else v_norm
				u_frac = (float(sh_uv[local_i, 0]) - umin) / du
				v_colors[vid, 0] = core._resolve_channel_value(sem_r, t_len, u_frac, card_rand, layer_config.layer_depth)
				v_colors[vid, 1] = core._resolve_channel_value(sem_g, t_len, u_frac, card_rand, layer_config.layer_depth)
				v_colors[vid, 2] = core._resolve_channel_value(sem_b, t_len, u_frac, card_rand, layer_config.layer_depth)
				v_colors[vid, 3] = core._resolve_channel_value(sem_a, t_len, u_frac, card_rand, layer_config.layer_depth)

	if color_set_name not in list(fn_mesh.getColorSetNames() or []):
		fn_mesh.createColorSet(color_set_name, False)
	fn_mesh.setCurrentColorSetName(color_set_name)
	m_colors = om2.MColorArray([om2.MColor((float(c[0]), float(c[1]), float(c[2]), float(c[3]))) for c in v_colors])
	fn_mesh.setVertexColors(m_colors, om2.MIntArray(list(range(n_verts))))
	fn_mesh.updateSurface()


def assign_preview_shader(target_meshes, texture_path="", alpha_path="", use_embedded_alpha=True):
	"""为发片赋予双面实时预览材质（支持挂载 Color/Alpha 贴图，无独立 Alpha 图时可选复用贴图自带 Alpha）。"""
	if not target_meshes:
		return None
	shader_name = "ZionHairCard_PreviewMat"
	sg_name = "ZionHairCard_PreviewSG"
	if not cmds.objExists(shader_name):
		shader_name = cmds.shadingNode("standardSurface", asShader=True, name=shader_name)
		cmds.setAttr(f"{shader_name}.specularRoughness", 0.45)
	if not cmds.objExists(sg_name):
		sg_name = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=sg_name)
		cmds.connectAttr(f"{shader_name}.outColor", f"{sg_name}.surfaceShader", force=True)

	file_node = None
	if texture_path and os.path.isfile(texture_path):
		file_node = "ZionHairCard_ColorTex"
		if not cmds.objExists(file_node):
			file_node = cmds.shadingNode("file", asTexture=True, isColorManaged=True, name=file_node)
		tiled = core.udim_path(texture_path, "<UDIM>") != texture_path
		cmds.setAttr(f"{file_node}.uvTilingMode", 3 if tiled else 0)
		cmds.setAttr(f"{file_node}.fileTextureName", texture_path, type="string")
		if not cmds.isConnected(f"{file_node}.outColor", f"{shader_name}.baseColor"):
			cmds.connectAttr(f"{file_node}.outColor", f"{shader_name}.baseColor", force=True)

	if alpha_path and os.path.isfile(alpha_path):
		a_node = "ZionHairCard_AlphaTex"
		if not cmds.objExists(a_node):
			a_node = cmds.shadingNode("file", asTexture=True, name=a_node)
		cmds.setAttr(f"{a_node}.fileTextureName", alpha_path, type="string")
		if not cmds.isConnected(f"{a_node}.outColor", f"{shader_name}.opacity"):
			cmds.connectAttr(f"{a_node}.outColor", f"{shader_name}.opacity", force=True)
	elif use_embedded_alpha and file_node is not None:
		for ch in ("opacityR", "opacityG", "opacityB"):
			try:
				if not cmds.isConnected(f"{file_node}.outAlpha", f"{shader_name}.{ch}"):
					cmds.connectAttr(f"{file_node}.outAlpha", f"{shader_name}.{ch}", force=True)
			except Exception:
				pass

	cmds.sets(target_meshes, edit=True, forceElement=sg_name)
	return shader_name


def toggle_normal_display(target_meshes, show=True):
	for m in target_meshes or []:
		if cmds.objExists(m):
			cmds.polyOptions(m, displayNormal=bool(show), point=True, sizeNormal=0.8)


def toggle_vertex_color_display(target_meshes, show=True):
	for m in target_meshes or []:
		if cmds.objExists(m):
			cmds.polyOptions(m, colorShadedDisplay=bool(show))


def select_source_curves_from_selection(show_curves_group=True):
	"""
	根据当前选中的发片网格或局部面/顶点，精准反选对应的源曲线：
	- 若选中局部面/顶点 (.f / .vtx)：按元数据精确映射回对应的单根或多根源曲线；
	- 若选中整个发片对象：选中该层全部源曲线。
	"""
	raw_sel = cmds.ls(selection=True, flatten=True, long=True) or []
	if not raw_sel:
		return []

	comp_faces_by_mesh = {}
	comp_verts_by_mesh = {}
	whole_objs = set()
	for item in raw_sel:
		if ".f[" in item:
			m_part, idx_part = item.split(".f[", 1)
			m_long = (cmds.ls(m_part, long=True) or [m_part])[0]
			comp_faces_by_mesh.setdefault(m_long, set()).add(int(idx_part.rstrip("]")))
		elif ".vtx[" in item:
			m_part, idx_part = item.split(".vtx[", 1)
			m_long = (cmds.ls(m_part, long=True) or [m_part])[0]
			comp_verts_by_mesh.setdefault(m_long, set()).add(int(idx_part.rstrip("]")))
		else:
			# 边/UV 等其它组件统一转换为面
			if "." in item:
				f_conv = cmds.polyListComponentConversion(item, toFace=True) or []
				f_flat = cmds.filterExpand(f_conv, selectionMask=34) or []
				for fitem in f_flat:
					m_part, idx_part = fitem.split(".f[", 1)
					m_long = (cmds.ls(m_part, long=True) or [m_part])[0]
					comp_faces_by_mesh.setdefault(m_long, set()).add(int(idx_part.rstrip("]")))
			else:
				whole_objs.add(item)

	target_meshes = set(whole_objs) | set(comp_faces_by_mesh.keys()) | set(comp_verts_by_mesh.keys())
	found_curves = []
	seen_curves = set()
	for obj in sorted(target_meshes):
		if not cmds.objExists(obj):
			continue
		# 兼容选中 Shape 或 Transform（含旧场景直接挂在图层组下的 Shape）
		meta = _get_card_meta(obj)
		t_obj = obj
		if cmds.nodeType(t_obj) == "mesh":
			ps = cmds.listRelatives(t_obj, parent=True, fullPath=True) or []
			if ps:
				t_obj = ps[0]

		# 向上查找含 *_Curves 子组的发片层节点
		curves_grp = None
		probe = t_obj
		for _ in range(3):
			if not probe or not cmds.objExists(probe):
				break
			sub = cmds.listRelatives(probe, children=True, fullPath=True) or []
			found_cg = next((s for s in sub if s.rsplit("|", 1)[-1].endswith("_Curves")), None)
			if found_cg:
				curves_grp = found_cg
				break
			parents = cmds.listRelatives(probe, parent=True, fullPath=True) or []
			probe = parents[0] if parents else None

		if not curves_grp:
			continue
		crvs = ordered_layer_guides(curves_grp, obj)
		if not crvs:
			continue

		if show_curves_group:
			try:
				cmds.setAttr(f"{curves_grp}.visibility", True)
			except Exception:
				pass

		matched_indices = None
		sel_faces = comp_faces_by_mesh.get(obj) or comp_faces_by_mesh.get(t_obj)
		sel_verts = comp_verts_by_mesh.get(obj) or comp_verts_by_mesh.get(t_obj)
		if meta and (sel_faces or sel_verts):
			matched_indices = set()
			if sel_faces:
				face_groups = _iter_card_face_groups(meta, len(crvs))
				for c_idx, fg in enumerate(face_groups):
					if sel_faces.intersection(fg):
						matched_indices.add(c_idx)
			if sel_verts:
				vert_groups = _iter_card_vertex_groups(meta, len(crvs))
				for c_idx, vg in enumerate(vert_groups):
					if sel_verts.intersection(vg):
						matched_indices.add(c_idx)

		if matched_indices is not None and len(matched_indices) > 0:
			for c_idx in sorted(matched_indices):
				if 0 <= c_idx < len(crvs) and crvs[c_idx] not in seen_curves:
					seen_curves.add(crvs[c_idx])
					found_curves.append(crvs[c_idx])
		else:
			for c in crvs:
				if c not in seen_curves:
					seen_curves.add(c)
					found_curves.append(c)

	if found_curves:
		cmds.select(found_curves, replace=True)
	return found_curves


def select_card_roots_or_tips(target_meshes, mode="roots", uv0_name="map1", root_at_top_maya=True):
	"""程序发片按实际截面选根梢。外部保真网格沿用 UV0 极值。"""
	picked_verts = []
	by_shape = {_get_mesh_fn(layer["mesh"])[1].fullPathName(): layer for layer in list_scene_layers() if layer["mesh"]}
	for mesh in target_meshes or []:
		if not cmds.objExists(mesh):
			continue
		fn_mesh, dag = _get_mesh_fn(mesh)
		if uv0_name not in list(fn_mesh.getUVSetNames() or []):
			continue
		meta = _get_card_meta(mesh)
		# 多壳、旋转槽和反向 UV 的根梢不能通过整卡 V 极值判定。
		if meta and not meta.get("preserve_mesh") and meta.get("card_length_segments"):
			layer = by_shape.get(dag.fullPathName())
			if layer:
				layout = list(core.section_layout(layer["config"]))
				patterns = {}
				for (start, end), seg in zip(meta["card_vertex_ranges"], meta["card_length_segments"]):
					if seg not in patterns:
						rows = [grid // len(u) for u, grid in core.section_indices(layout, seg+1)]
						flat = np.concatenate(rows)
						patterns[seg] = len(flat), np.flatnonzero(flat == (0 if mode == "roots" else seg))
					size, picked = patterns[seg]
					if size != end-start:
						raise ValueError("请先重建与截面不一致的发片层。")
					picked_verts.extend(f"{dag.partialPathName()}.vtx[{v}]" for v in start + picked)
				continue
		v_groups = _iter_card_vertex_groups(meta, fn_mesh.numVertices)

		uv0_per_vert, has_uv0 = _read_mesh_uv0_per_vertex(fn_mesh, uv0_name=uv0_name)
		if not has_uv0:
			continue
		v_avg = uv0_per_vert[:, 1]

		short_t = dag.partialPathName()
		for v_ids in v_groups:
			if not v_ids:
				continue
			sub_v = v_avg[v_ids]
			v_max = float(sub_v.max())
			v_min = float(sub_v.min())
			target_val = v_max if ((mode == "roots") == bool(root_at_top_maya)) else v_min
			for vid, val in zip(v_ids, sub_v):
				if abs(float(val) - target_val) <= 1e-3:
					picked_verts.append(f"{short_t}.vtx[{int(vid)}]")

	if picked_verts:
		cmds.select(picked_verts, replace=True)
	return picked_verts


def _remap_faces_uv_to_slot(fn_mesh, face_indices, slot, uv0_name="map1", flip_u=False):
	"""将网格中指定面集合的 UV0 包围盒等比例映射到目标 UVSlot，返回更新的 UV 点数。"""
	if uv0_name not in list(fn_mesh.getUVSetNames() or []):
		return 0
	u_arr, v_arr = fn_mesh.getUVs(uv0_name)
	uv_counts, uv_ids = fn_mesh.getAssignedUVs(uv0_name)
	u_list = list(u_arr)
	v_list = list(v_arr)

	face_offsets = []
	cur = 0
	for c in uv_counts:
		face_offsets.append((cur, cur + int(c)))
		cur += int(c)

	target_uvids = set()
	for fi in face_indices:
		if 0 <= int(fi) < len(face_offsets):
			s, e = face_offsets[fi]
			for k in range(s, e):
				target_uvids.add(int(uv_ids[k]))
	if not target_uvids:
		return 0

	us = [u_list[k] for k in target_uvids]
	vs = [v_list[k] for k in target_uvids]
	old_umin, old_umax = min(us), max(us)
	old_vmin, old_vmax = min(vs), max(vs)
	du = max(1e-6, old_umax - old_umin)
	dv = max(1e-6, old_vmax - old_vmin)

	for k in target_uvids:
		nu = (u_list[k] - old_umin) / du
		nv = (v_list[k] - old_vmin) / dv
		if flip_u:
			nu = 1.0 - nu
		u_list[k], v_list[k] = slot.map_uv(nu, nv)

	fn_mesh.setUVs(om2.MFloatArray(u_list), om2.MFloatArray(v_list), uv0_name)
	fn_mesh.updateSurface()
	return len(target_uvids)


def reassign_selected_faces_uv_slot(slot, uv0_name="map1", root_at_top_maya=True, flip_u=False):
	"""将当前选中的发片网格/面的 UV0 重新映射到指定槽位。"""
	sel_faces = cmds.polyListComponentConversion(toFace=True) or []
	if not sel_faces:
		return 0
	sel_faces = cmds.filterExpand(sel_faces, selectionMask=34) or []
	if not sel_faces:
		return 0

	by_mesh = {}
	for fcomp in sel_faces:
		mesh_name, idx_str = fcomp.split(".f[", 1)
		fidx = int(idx_str.rstrip("]"))
		by_mesh.setdefault(mesh_name, []).append(fidx)

	updated = 0
	for mesh_name, face_indices in by_mesh.items():
		fn_mesh, _ = _get_mesh_fn(mesh_name)
		updated += _remap_faces_uv_to_slot(fn_mesh, face_indices, slot, uv0_name=uv0_name, flip_u=flip_u)
	return updated


def randomize_cards_uv_slots(
	target_meshes,
	uv_slots,
	allowed_indices=None,
	preserve_density=True,
	flip_u_prob=0.5,
	seed=None,
	uv0_name="map1",
):
	"""
	按卡片 Shell 粒度随机化目标网格的 UV0 槽位分布（借鉴 GS CurveTools）：
	- preserve_density=True：保持现有各槽位占比分布，仅随机交换卡片归属；
	- preserve_density=False：在允许槽位之间均匀随机分配。
	返回更新的发片卡数量。
	"""
	if not uv_slots:
		return 0
	valid_allowed = [int(i) for i in (allowed_indices or range(len(uv_slots))) if 0 <= int(i) < len(uv_slots)]
	if not valid_allowed:
		valid_allowed = list(range(len(uv_slots)))

	rng = np.random.default_rng(int(seed) if seed is not None else None)
	sync.flush_pending()
	total_cards_updated = 0
	layers = {l["mesh"]: l for l in list_scene_layers() if l.get("mesh") and not l["preserve_mesh"]}

	for mesh_name in target_meshes or []:
		if not cmds.objExists(mesh_name):
			continue
		fn_mesh, _ = _get_mesh_fn(mesh_name)
		if uv0_name not in list(fn_mesh.getUVSetNames() or []):
			continue

		meta = _get_card_meta(mesh_name) or {}
		layer = layers.get(cmds.ls(mesh_name, long=True)[0])
		if layer and meta.get("card_slot_indices"):
			group = _get_layer_curves_group(layer["group"])
			guides = ordered_layer_guides(group, mesh_name)
			if len(guides or []) != len(meta["card_slot_indices"]):
				raise RuntimeError("卡片数量与引导线不一致，请先修复图层。")
			overrides = [get_curve_card_override(g) for g in guides]
			dirty = [i for i, ov in enumerate(overrides) if not ov["frozen"]]
			assigned = core.randomize_card_uv_assignments(
				[meta["card_slot_indices"][i] for i in dirty], valid_allowed,
				preserve_density=preserve_density, seed=int(rng.integers(0, 2**31 - 1)))
			for idx, slot in zip(dirty, assigned):
				ov = overrides[idx]
				ov.update(uv_slot_index=int(slot), flip_u=bool(rng.random() < flip_u_prob))
				set_curve_card_override(guides[idx], ov)
			cfg = layer["config"]
			updated = update_cards_inplace(
				cfg.name, dirty, cfg, uv_slots, update_uv0=True, uv_only=True, layer_record=layer, guides=guides)
			if updated:
				total_cards_updated += updated
				if not sync.is_paused():
					sync.acknowledge(cfg.name, dirty)
			continue
		face_groups = _iter_card_face_groups(meta, fn_mesh.numPolygons)
		if not face_groups:
			continue

		# 识别每张卡片当前的槽位归属
		u_arr, v_arr = fn_mesh.getUVs(uv0_name)
		uv_counts, uv_ids = fn_mesh.getAssignedUVs(uv0_name)
		u_list = list(u_arr)
		v_list = list(v_arr)
		face_offsets = []
		cur = 0
		for c in uv_counts:
			face_offsets.append((cur, cur + int(c)))
			cur += int(c)

		card_uv_sets = []
		current_slots = []
		slot_centers = [
			sl.map_uv(.5, .5)
			for sl in uv_slots
		]
		for fg in face_groups:
			uv_set = set()
			for fi in fg:
				if 0 <= int(fi) < len(face_offsets):
					s, e = face_offsets[fi]
					for k in range(s, e):
						uv_set.add(int(uv_ids[k]))
			card_uv_sets.append(uv_set)
			if uv_set:
				cu = float(np.mean([u_list[k] for k in uv_set]))
				cv = float(np.mean([v_list[k] for k in uv_set]))
				best = min(
					range(len(uv_slots)),
					key=lambda idx: (slot_centers[idx][0] - cu) ** 2 + (slot_centers[idx][1] - cv) ** 2,
				)
				current_slots.append(best)
			else:
				current_slots.append(valid_allowed[0])

		new_slots = core.randomize_card_uv_assignments(
			current_slots,
			valid_allowed,
			preserve_density=preserve_density,
			seed=int(rng.integers(0, 2**31 - 1)),
		)

		for uv_set, dst_idx in zip(card_uv_sets, new_slots):
			if not uv_set:
				continue
			slot = uv_slots[dst_idx]
			us = [u_list[k] for k in uv_set]
			vs = [v_list[k] for k in uv_set]
			old_umin, old_umax = min(us), max(us)
			old_vmin, old_vmax = min(vs), max(vs)
			du = max(1e-6, old_umax - old_umin)
			dv = max(1e-6, old_vmax - old_vmin)
			flip_u = bool(rng.random() < float(flip_u_prob))
			for k in uv_set:
				nu = (u_list[k] - old_umin) / du
				nv = (v_list[k] - old_vmin) / dv
				if flip_u:
					nu = 1.0 - nu
				u_list[k], v_list[k] = slot.map_uv(nu, nv)
			total_cards_updated += 1

		fn_mesh.setUVs(om2.MFloatArray(u_list), om2.MFloatArray(v_list), uv0_name)
		fn_mesh.updateSurface()
		if meta:
			meta["card_slot_indices"] = new_slots
			_set_card_meta(mesh_name, meta)

	return total_cards_updated


# ---------------------------------------------------------------------------
# 5. 多级 LOD 生成、MetaHuman 体检与双模式 UE5 FBX 导出
# ---------------------------------------------------------------------------

def generate_lod_meshes(
	root_group=ROOT_GROUP_NAME,
	lod_group=LOD_GROUP_NAME,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.85,
	lod_presets=None,
	uv_slots=None,
	preserve_external_lod0=True,
):
	"""基于当前场景发片层一键生成 LOD0 / LOD1 / LOD2 合并网格（LOD0 可直通保留外部精修原模）。"""
	sync.flush_pending()
	layers = list_scene_layers(root_group)
	if not layers:
		raise RuntimeError("当前场景中没有可生成 LOD 的发片层。")

	lod_root = _ensure_group(lod_group)
	results = {}
	for lod_name in ("LOD0", "LOD1", "LOD2"):
		preset = (lod_presets or {}).get(lod_name)
		if not preset:
			continue
		lod_configs = core.generate_lod_layer_configs([l["config"] for l in layers], preset)
		if not lod_configs:
			continue

		per_lod_meshes = []
		hard_faces = []
		face_offset = 0
		for cfg in lod_configs:
			src_layer = next((l for l in layers if l["config"].name == cfg.name), None)
			if not src_layer:
				continue
			# 外部精修层在 LOD0 直接沿用英雄网格副本，保留手工造型与 UV0
			if lod_name == "LOD0" and preserve_external_lod0 and src_layer.get("preserve_mesh") and src_layer.get("mesh") and cmds.objExists(src_layer["mesh"]):
				dup = _duplicate_clean_mesh(src_layer["mesh"], f"__tmp_{lod_name}_{cfg.name}")
				dup = cmds.parent(dup, lod_root)[0]
				dup = (cmds.ls(dup, long=True) or [dup])[0]
				per_lod_meshes.append(dup)
				face_offset += int(cmds.polyEvaluate(dup, face=True))
				continue

			crv_grp = _get_layer_curves_group(src_layer["group"])
			if not crv_grp:
				continue
			guides = ordered_layer_guides(crv_grp, src_layer["mesh"])
			if not guides:
				continue
			strands = _sample_layer_guides(guides, max(16, cfg.length_segments * 3))
			adj, sn, ruv, vuv = sample_scalp_for_strands(scalp_mesh, strands, uv1_mode=cfg.uv1_mode, root_embed_cm=cfg.root_embed_cm)
			cdata = core.build_cards_mesh_data(adj, cfg, uv_slots or [], scalp_normals_per_strand=sn, root_uvs_per_strand=ruv, vertex_scalp_uvs_per_strand=vuv, project_root=_root_projector(scalp_mesh, cfg))
			m_path = create_or_replace_card_mesh(cdata, f"__tmp_{lod_name}_{cfg.name}", parent=lod_root, lock_normals=True)
			if m_path:
				per_lod_meshes.append(m_path)
				hard_faces.extend(face_offset+face for face in cdata.hard_faces)
				face_offset += cdata.stats["faces"]

		if not per_lod_meshes:
			continue

		out_name = f"HairCards_{lod_name}"
		existing = [c for c in (cmds.listRelatives(lod_root, children=True, fullPath=True) or []) if c.rsplit("|", 1)[-1] == out_name]
		if existing:
			cmds.delete(existing)

		if len(per_lod_meshes) == 1:
			combined = cmds.rename(per_lod_meshes[0], out_name)
			combined = cmds.ls(combined, long=True)[0]
		else:
			combined_res = cmds.polyUnite(per_lod_meshes, constructionHistory=False, mergeUVSets=True, name=out_name)
			if not cmds.objExists(lod_root):
				lod_root = _ensure_group(lod_group)
			combined = cmds.parent(combined_res[0], lod_root)[0]
			combined = cmds.ls(combined, long=True)[0]

		if float(proxy_normal_blend) > 1e-4:
			apply_proxy_normal_transfer([combined], proxy_mesh=proxy_mesh, scalp_mesh=scalp_mesh, blend_weight=proxy_normal_blend, lock_normals=True)
		else:
			fn_c, _ = _get_mesh_fn(combined)
			fn_c.lockVertexNormals(om2.MIntArray(list(range(fn_c.numVertices))))

		if hard_faces:
			_set_flat_faces(_get_mesh_fn(combined)[0],hard_faces)
		tris = int(cmds.polyEvaluate(combined, triangle=True) or 0)
		results[lod_name] = {"mesh": combined, "triangles": tris}

	return results


def collect_maya_mesh_metrics(target_meshes, uv0_name="map1", uv1_name="rootUV"):
	"""采集 Maya 发片网格的拓扑、双 UV、法线锁定与顶点色指标。"""
	valid_meshes = [m for m in (target_meshes or []) if cmds.objExists(m)]
	if not valid_meshes:
		return {"triangles": 0}

	total_tris = 0
	uv0_exists = True
	uv1_exists = True
	uv0_oob = 0
	uv1_covered_verts = 0
	total_verts = 0
	locked_verts = 0
	has_vcol = True
	zero_area = 0
	non_manifold = 0
	unfrozen = 0
	has_hist = False
	root_top_hits = 0
	root_top_checks = 0

	for m in valid_meshes:
		fn_mesh, dag = _get_mesh_fn(m)
		n_verts = fn_mesh.numVertices
		total_verts += n_verts
		total_tris += int(cmds.polyEvaluate(m, triangle=True) or 0)

		uv_sets = list(fn_mesh.getUVSetNames() or [])
		if uv0_name not in uv_sets:
			uv0_exists = False
		else:
			u0, v0 = fn_mesh.getUVs(uv0_name)
			for u, v in zip(u0, v0):
				if u < -1e-4 or u > 1.0 + 1e-4 or v < -1e-4 or v > 1.0 + 1e-4:
					uv0_oob += 1

			# 校验 Root 是否在纹理顶部 (Maya V_max)
			meta = _get_card_meta(m)
			if meta and meta.get("preserve_mesh") and meta.get("stats") and "root_top_ratio" in meta["stats"]:
				card_cnt = max(1, int(meta["stats"].get("cards", 1)))
				root_top_checks += card_cnt
				root_top_hits += int(round(card_cnt * float(meta["stats"]["root_top_ratio"])))
			elif meta and meta.get("card_vertex_ranges"):
				uv_counts, uv_ids = fn_mesh.getAssignedUVs(uv0_name)
				_, poly_connects = fn_mesh.getVertices()
				v_avg = np.zeros(n_verts, dtype=np.float64)
				v_cnt = np.zeros(n_verts, dtype=np.int32)
				for vid, uvid in zip(poly_connects, uv_ids):
					v_avg[vid] += float(v0[uvid])
					v_cnt[vid] += 1
				v_avg = np.divide(v_avg, np.maximum(1, v_cnt))
				for vs, ve in meta["card_vertex_ranges"][:50]:
					if ve - vs >= 2:
						root_top_checks += 1
						# 发片生成时首行是发根、末行是发梢
						if v_avg[vs] >= v_avg[ve - 1] - 1e-4:
							root_top_hits += 1

		if uv1_name not in uv_sets:
			uv1_exists = False
		else:
			u1, v1 = fn_mesh.getUVs(uv1_name)
			if len(u1) > 0:
				uv1_covered_verts += n_verts

		# 法线锁定比例
		normal_ids = fn_mesh.getNormalIds()[1]
		if len(normal_ids) > 0:
			unique_nids = set(int(nid) for nid in normal_ids)
			locked_n = sum(1 for nid in unique_nids if fn_mesh.isNormalLocked(nid))
			if locked_n == len(unique_nids):
				locked_verts += n_verts
			else:
				locked_verts += int(round(n_verts * (float(locked_n) / float(len(unique_nids)))))

		if not list(fn_mesh.getColorSetNames() or []):
			has_vcol = False

		# 零面积面检查
		it_poly = om2.MItMeshPolygon(dag)
		while not it_poly.isDone():
			if it_poly.getArea(om2.MSpace.kWorld) < 1e-7:
				zero_area += 1
			it_poly.next()

		nme = cmds.polyInfo(m, nonManifoldEdges=True) or []
		non_manifold += len(nme)

		t_node = om2.MFnDagNode(dag.transform()).fullPathName()
		tr = cmds.xform(t_node, q=True, translation=True)
		rt = cmds.xform(t_node, q=True, rotation=True)
		sc = cmds.xform(t_node, q=True, scale=True, relative=True)
		if any(abs(v) > 1e-4 for v in tr + rt) or any(abs(v - 1.0) > 1e-4 for v in sc):
			unfrozen += 1

		hist = [h for h in (cmds.listHistory(t_node, pruneDagObjects=True) or []) if cmds.nodeType(h) not in ("shadingEngine",)]
		if hist:
			has_hist = True

	return {
		"triangles": total_tris,
		"uv0_exists": uv0_exists,
		"uv1_exists": uv1_exists,
		"uv0_out_of_bounds": uv0_oob,
		"uv0_root_top_ratio": (float(root_top_hits) / float(root_top_checks)) if root_top_checks > 0 else 1.0,
		"uv1_coverage_ratio": (float(uv1_covered_verts) / float(total_verts)) if total_verts > 0 else 0.0,
		"locked_normal_ratio": (float(locked_verts) / float(total_verts)) if total_verts > 0 else 0.0,
		"has_vertex_colors": has_vcol,
		"zero_area_faces": zero_area,
		"non_manifold_edges": non_manifold,
		"unfrozen_transforms": unfrozen,
		"has_history": has_hist,
	}


def validate_maya_hair_cards(target_meshes, spec_cfg, export_mode="standalone_mesh", lod_name="LOD0"):
	"""执行 Maya 实测指标采集并返回 MetaHuman 规范体检报告。"""
	metrics = collect_maya_mesh_metrics(target_meshes)
	budget = int((spec_cfg.get("lod_presets", {}).get(lod_name, {})).get("budget_tris_max", 25000))
	return core.validate_card_metrics(metrics, budget_tris_max=budget, export_mode=export_mode)


def _export_single_fbx(export_nodes, out_path, z_up=True):
	os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
	cmds.select(export_nodes, replace=True)
	mel.eval("FBXResetExport;")
	mel.eval("FBXExportSmoothingGroups -v true;")
	mel.eval("FBXExportTangents -v true;")
	mel.eval("FBXExportHardEdges -v false;")
	mel.eval("FBXExportInputConnections -v false;")
	mel.eval("FBXExportScaleFactor 1.0;")
	mel.eval(f"FBXExportUpAxis {'z' if z_up else 'y'};")
	posix_path = out_path.replace("\\", "/")
	mel.eval(f'FBXExport -f "{posix_path}" -s;')
	return out_path


def export_ue5_fbx(target_meshes, out_fbx_path, export_mode="both", z_up=True, lod_meshes=None):
	"""
	以 UE5 规范导出 FBX（兼容模式 C）：
	- standalone_mesh: 导出独立发片网格（若提供 lod_meshes 则输出 LOD0/LOD1/LOD2 层级）
	- groom_cards: 导出干净合并的单片 FBX，用于直接导入 UE5 Groom Asset -> Cards 面板
	- both: 一键同时输出 *_Mesh.fbx 与 *_GroomCards.fbx
	"""
	sync.flush_pending()
	if not cmds.pluginInfo("fbxmaya", q=True, loaded=True):
		cmds.loadPlugin("fbxmaya", quiet=True)

	valid_src = [m for m in (target_meshes or []) if cmds.objExists(m)]
	if not valid_src and not lod_meshes:
		raise RuntimeError("没有可导出的发片网格。")

	base, ext = os.path.splitext(out_fbx_path)
	if not ext:
		ext = ".fbx"

	exported = {}
	tmp_nodes = []
	try:
		if export_mode in ("standalone_mesh", "both"):
			mesh_out = f"{base}_Mesh{ext}" if export_mode == "both" else f"{base}{ext}"
			if lod_meshes:
				dup_lods = []
				for lod_name in ("LOD0", "LOD1", "LOD2"):
					info = lod_meshes.get(lod_name)
					if not info or not cmds.objExists(info["mesh"]):
						continue
					dup = cmds.duplicate(info["mesh"], name=f"HairCards_{lod_name}_export")[0]
					cmds.parent(dup, world=True)
					cmds.delete(dup, constructionHistory=True)
					cmds.makeIdentity(dup, apply=True, translate=True, rotate=True, scale=True, normal=False)
					dup_lods.append(dup)
					tmp_nodes.append(dup)
				if dup_lods:
					_export_single_fbx(dup_lods, mesh_out, z_up=z_up)
					exported["standalone_mesh"] = mesh_out
			elif valid_src:
				dups = []
				for i, s in enumerate(valid_src):
					d = _duplicate_clean_mesh(s, f"__exp_mesh_{i}")
					if cmds.listRelatives(d, parent=True):
						cmds.parent(d, world=True)
					dups.append(d)
				if len(dups) > 1:
					comb = cmds.polyUnite(dups, constructionHistory=False, mergeUVSets=True, name="HairCards_Mesh")[0]
					tmp_nodes.append(comb)
					export_list = [comb]
				else:
					comb = cmds.rename(dups[0], "HairCards_Mesh")
					cmds.delete(comb, constructionHistory=True)
					tmp_nodes.append(comb)
					export_list = [comb]
				cmds.makeIdentity(export_list[0], apply=True, translate=True, rotate=True, scale=True, normal=False)
				_export_single_fbx(export_list, mesh_out, z_up=z_up)
				exported["standalone_mesh"] = mesh_out

		if export_mode in ("groom_cards", "both"):
			cards_out = f"{base}_GroomCards{ext}" if export_mode == "both" else f"{base}{ext}"
			# UE5 Groom Asset -> Cards 面板要求干净的单一闭合卡片网格
			src_for_cards = valid_src if valid_src else [lod_meshes["LOD0"]["mesh"]]
			dups = []
			for i, s in enumerate(src_for_cards):
				d = _duplicate_clean_mesh(s, f"__exp_card_{i}")
				if cmds.listRelatives(d, parent=True):
					cmds.parent(d, world=True)
				dups.append(d)
			if len(dups) > 1:
				comb = cmds.polyUnite(dups, constructionHistory=False, mergeUVSets=True, name="HairCards_GroomCards")[0]
			else:
				comb = cmds.rename(dups[0], "HairCards_GroomCards")
				cmds.delete(comb, constructionHistory=True)
			tmp_nodes.append(comb)
			cmds.makeIdentity(comb, apply=True, translate=True, rotate=True, scale=True, normal=False)
			_export_single_fbx([comb], cards_out, z_up=z_up)
			exported["groom_cards"] = cards_out
	finally:
		for n in tmp_nodes:
			if cmds.objExists(n):
				cmds.delete(n)

	return exported


# ---------------------------------------------------------------------------
# 6. Phase 2: 单卡覆写解析、局部顶点更新、CV 实时联动与高频曲线精修
# ---------------------------------------------------------------------------

def _get_layer_curves_group(layer_group):
	if not layer_group or not cmds.objExists(layer_group):
		return None
	linked = _resolve_message_link(layer_group, MSG_ATTR_CURVES)
	if linked and cmds.objExists(linked):
		return linked
	sub = cmds.listRelatives(layer_group, children=True, fullPath=True) or []
	return next((s for s in sub if s.rsplit("|", 1)[-1].endswith("_Curves")), None)


def ordered_guide_nodes(curves_group, mesh=None, rebuilding=False):
	"""以首次建片的 UUID 顺序匹配卡号。只有显式重建才接受新增或移除的曲线。"""
	if not curves_group or not cmds.objExists(curves_group):
		return []
	group = om2.MFnDagNode(_get_dag_path(curves_group))
	nodes = [group.child(i) for i in range(group.childCount())]
	guide_ids = (_get_card_meta(mesh) or {}).get("guide_ids") if mesh else None
	if not guide_ids:
		return nodes
	by_id = {om2.MFnDagNode(node).uuid().asString(): node for node in nodes}
	if not rebuilding and (len(guide_ids) != len(nodes) or any(uid not in by_id for uid in guide_ids)):
		return []
	ordered = [by_id.pop(uid) for uid in guide_ids if uid in by_id]
	ordered.extend(by_id.values())
	return ordered


def ordered_layer_guides(curves_group, mesh=None, rebuilding=False):
	if mesh and not rebuilding:
		paths = sync.cached_guides(curves_group, mesh)
		if paths is not None:
			return paths
	return [om2.MFnDagNode(node).fullPathName() for node in ordered_guide_nodes(curves_group, mesh, rebuilding)]


def resolve_selected_cards_and_curves(nodes=None, root_group=ROOT_GROUP_NAME):
	"""
	统一解析当前选中对象（支持源曲线、曲线 CV、发片面 .f、发片顶点 .vtx 或发片整模）对应的图层与精确单卡索引。
	返回: list[dict]，每项包含 {"layer", "curves_grp", "all_curves", "card_indices", "curves"}，
	且 card_indices 严格保留用户在 Maya 中的选择顺序（便于顺序链式 Fill 插值）。
	"""
	raw_sel = (cmds.ls(nodes, flatten=True, long=True) if nodes is not None else cmds.ls(selection=True, flatten=True, long=True)) or []
	if not raw_sel:
		return []

	scene_layers = list_scene_layers(root_group)
	if not scene_layers:
		return []

	# 建立快速反查索引：curve_long -> (layer_idx, card_idx) 与 mesh_long -> layer_idx
	layer_data = []
	curve_to_ref = {}
	mesh_to_layer = {}
	for l_idx, linfo in enumerate(scene_layers):
		cgrp = _get_layer_curves_group(linfo["group"])
		all_crvs = ordered_layer_guides(cgrp, linfo.get("mesh"))
		layer_data.append({
			"layer": linfo,
			"curves_grp": cgrp,
			"all_curves": all_crvs,
			"ordered_indices": [],
			"seen_indices": set(),
		})
		for c_idx, cp in enumerate(all_crvs):
			curve_to_ref[cp] = (l_idx, c_idx)
		m = linfo.get("mesh")
		if m and cmds.objExists(m):
			mesh_to_layer[m] = l_idx
			if cmds.nodeType(m) == "mesh":
				for ps in (cmds.listRelatives(m, parent=True, fullPath=True) or []):
					mesh_to_layer[ps] = l_idx
			else:
				for sh in (cmds.listRelatives(m, shapes=True, type="mesh", fullPath=True) or []):
					mesh_to_layer[sh] = l_idx

	def _record(l_idx, c_idx):
		entry = layer_data[l_idx]
		if 0 <= c_idx < len(entry["all_curves"]) and c_idx not in entry["seen_indices"]:
			entry["seen_indices"].add(c_idx)
			entry["ordered_indices"].append(c_idx)

	# 按选中的路径查找父变换，避免对每根引导线逐一执行 listRelatives。
	def _curve_ref(path):
		return curve_to_ref.get(path) or curve_to_ref.get(path.rsplit("|", 1)[0])

	lookups = {}
	def _component_index(l_idx, kind, component):
		key = (l_idx, kind)
		if key not in lookups:
			meta = _get_card_meta(layer_data[l_idx]["layer"]["mesh"]) or {}
			lists = meta.get("card_" + kind + "_lists")
			if lists:
				lookups[key] = (None, {item: i for i, group in enumerate(lists) for item in group})
			else:
				lookups[key] = (meta.get("card_" + kind + "_ranges") or [], None)
		ranges, direct = lookups[key]
		if direct is not None:
			return direct.get(component, -1)
		index = bisect_right(ranges, [component, float("inf")]) - 1
		return index if index >= 0 and component < ranges[index][1] else -1

	for item in raw_sel:
		# 1. 曲线 CV 组件 (.cv[...])
		if ".cv[" in item:
			base = item.split(".cv[", 1)[0]
			ref = _curve_ref(base)
			if ref:
				_record(*ref)
			continue

		# 2. 网格面/顶点组件 (.f[...] / .vtx[...])
		if ".f[" in item or ".vtx[" in item:
			is_face = ".f[" in item
			base, idx_str = item.split(".f[" if is_face else ".vtx[", 1)
			comp_idx = int(idx_str.rstrip("]"))
			l_idx = mesh_to_layer.get(base)
			if l_idx is None:
				continue
			_record(l_idx, _component_index(l_idx, "face" if is_face else "vertex", comp_idx))
			continue

		# 3. 完整对象（曲线或发片网格）
		long_n = item
		ref = _curve_ref(long_n)
		if ref:
			_record(*ref)
			continue
		if long_n in mesh_to_layer:
			l_idx = mesh_to_layer[long_n]
			for c_idx in range(len(layer_data[l_idx]["all_curves"])):
				_record(l_idx, c_idx)

	out = []
	for entry in layer_data:
		if entry["ordered_indices"]:
			out.append({
				"layer": entry["layer"],
				"curves_grp": entry["curves_grp"],
				"all_curves": entry["all_curves"],
				"card_indices": entry["ordered_indices"],
				"curves": [entry["all_curves"][i] for i in entry["ordered_indices"]],
			})
	return out


def _sample_layer_guides(curves, sample_points, preview=None):
	"""原生图层每条引导线对应一张卡。遇到无效曲线整批取消，不能错移卡号。"""
	count = max(2, int(sample_points))
	strands = []
	for path in curves:
		try:
			dag = _get_dag_path(path)
			transform = om2.MFnDagNode(dag)
			override = None
			if transform.hasAttribute(CARD_OVERRIDE_ATTR):
				raw = transform.findPlug(CARD_OVERRIDE_ATTR, False).asString()
				if raw:
					try:
						override = json.loads(raw)
					except ValueError:
						pass
			for index in range(transform.childCount()):
				child = transform.child(index)
				if child.hasFn(om2.MFn.kNurbsCurve) and not om2.MFnDagNode(child).isIntermediateObject:
					dag.push(child)
					break
			else:
				return []
			curve = om2.MFnNurbsCurve(dag)
			space = om2.MSpace.kWorld
			if preview and path in preview:
				values, override = preview[path]
				owner = om2.MFnNurbsCurveData().create()
				curve = om2.MFnNurbsCurve(om2.MFnNurbsCurve().copy(dag.node(), owner))
				cvs = curve.cvPositions()
				for i, xyz in enumerate(values / om2.MDistance.internalToUI(1.)):
					cvs[i] = om2.MPoint(*xyz, cvs[i].w)
				curve.setCVPositions(cvs)
				curve.updateCurve()
				space = om2.MSpace.kObject
			lo, hi = curve.knotDomain
			step = (hi - lo) / (count - 1)
			get_point = curve.getPointAtParam
			points = [get_point(lo + i * step, space) for i in range(count - 1)]
			points.append(get_point(hi, space))
			xyz = np.asarray([(p.x, p.y, p.z) for p in points], dtype=np.float64)
			source = {}
			if transform.hasAttribute("zionStrandData"):
				source = json.loads(transform.findPlug("zionStrandData", False).asString() or "{}")
			strands.append(core.StrandInput(points=xyz, overrides=override,
				root_uv=source.get("root_uv"), width_hint=source.get("width_hint")))
		except (RuntimeError, TypeError):
			return []
	return strands


# 平滑网格上每个顶点仅对应一个法线，但 Maya 以面角的遍历顺序分配法线 ID。
_NORMAL_MAPS = {}


def _vertex_normal_ids(fn, dag):
	if fn.numNormals != fn.numVertices:
		return None
	handle = om2.MObjectHandle(dag.node())
	key = (handle.hashCode(), fn.numVertices, fn.numPolygons)
	entry = _NORMAL_MAPS.get(key)
	if entry and entry[0].isValid() and entry[0].object() == dag.node():
		return entry[1]
	verts = np.asarray(fn.getVertices()[1], dtype=np.int32)
	ids = np.asarray(fn.getNormalIds()[1], dtype=np.int32)
	if len(verts) != len(ids):
		return None
	mapping = np.full(fn.numVertices, -1, dtype=np.int32)
	mapping[verts] = ids
	if (mapping < 0).any() or not np.array_equal(mapping[verts], ids):
		return None
	if len(_NORMAL_MAPS) >= 8:
		_NORMAL_MAPS.pop(next(iter(_NORMAL_MAPS)))
	_NORMAL_MAPS[key] = (handle, mapping.tolist())
	return _NORMAL_MAPS[key][1]


def _set_card_normals(fn, dag, vids, normals, identity):
	# 直接写回锁定法线的值，避免每帧在全层重算平滑组。
	mapping = _vertex_normal_ids(fn, dag) if identity else None
	if mapping and all(fn.isNormalLocked(mapping[i]) for i in vids):
		values = fn.getNormals()
		for i, normal in zip(vids, normals.tolist()):
			values[mapping[i]] = om2.MFloatVector(*normal)
		fn.setNormals(values)
	else:
		# 非单位变换、分裂法线或用户修改锁定状态的网格走兼容路径。
		_NORMAL_MAPS.clear()
		indices = om2.MIntArray(vids)
		fn.lockVertexNormals(indices)
		fn.setVertexNormals(om2.MVectorArray(normals.tolist()), indices, om2.MSpace.kWorld)


def _set_card_uvs(fn, uv_set, vids, values, expected=None):
	u, v = fn.getUVs(uv_set)
	if len(u) != (fn.numVertices if expected is None else expected):
		return
	changed = False
	for idx, (x, y) in zip(vids, values.astype(np.float32, copy=False).tolist()):
		if u[idx] != x or v[idx] != y:
			u[idx] = x
			v[idx] = y
			changed = True
	if changed:
		fn.setUVs(u, v, uv_set)


def _lookup_card_layer(layer_name, root_group):
	# 只读目标层。重命名过的组通过配置查找。
	group = "|" + root_group.strip("|") + "|" + layer_name
	if cmds.objExists(group) and (_get_json_attr(group, CONFIG_ATTR) or {}).get("name") == layer_name:
		return {"group": group, "mesh": _resolve_layer_cards_mesh(group)}
	return next((layer for layer in list_scene_layers(root_group) if layer["config"].name == layer_name), None)


def update_cards_inplace(
	layer_name,
	card_indices,
	layer_config,
	uv_slots,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.0,
	update_uv0=True,
	root_group=ROOT_GROUP_NAME,
	uv0_name="map1",
	uv_only=False,
	layer_record=None,
	guides=None,
	preview=None,
):
	"""按原始卡号批量求值，保持原分段及 Maya 网格拓扑。可复用场景服务的图层和引导线索引。"""
	indices = sorted(set(int(i) for i in card_indices)) if card_indices is not None else []
	if not indices:
		return 0
	target = layer_record or _lookup_card_layer(layer_name, root_group)
	if not target or not target.get("mesh") or not cmds.objExists(target["mesh"]):
		return 0
	mesh_path = target["mesh"]
	meta = _get_card_meta(mesh_path) or {}
	ranges = meta.get("card_vertex_ranges")
	if meta.get("preserve_mesh") or not ranges:
		return 0
	indices = [i for i in indices if 0 <= i < len(ranges)]
	if not indices:
		return 0
	if guides is not None:
		if len(guides) != len(ranges):
			return 0
		paths = [guides[i] for i in indices]
	else:
		curves_grp = _get_layer_curves_group(target["group"])
		if not curves_grp:
			return 0
		group = om2.MFnDagNode(_get_dag_path(curves_grp))
		if group.childCount() != len(ranges):
			return 0
		guide_ids = meta.get("guide_ids")
		paths = []
		for i in indices:
			child = om2.MFnDagNode(group.child(i))
			if guide_ids and (len(guide_ids) != len(ranges) or child.uuid().asString() != guide_ids[i]):
				ordered = ordered_layer_guides(curves_grp, mesh_path)
				if len(ordered) != len(ranges):
					return 0
				paths = [ordered[j] for j in indices]
				break
			paths.append(child.fullPathName())

	strands = _sample_layer_guides(paths, max(16, layer_config.length_segments * 3), preview)
	if len(strands) != len(indices):
		return 0
	adjusted, sn, roots, vertex_uvs = sample_scalp_for_strands(
		scalp_mesh, strands, uv1_mode=layer_config.uv1_mode, root_embed_cm=layer_config.root_embed_cm,
	)
	segments = meta.get("card_length_segments") or []
	batch = core.build_cards_mesh_data(
		adjusted, layer_config, uv_slots, scalp_normals_per_strand=sn,
		root_uvs_per_strand=roots, vertex_scalp_uvs_per_strand=vertex_uvs,
		project_root=_root_projector(scalp_mesh, layer_config), card_indices=indices,
		fixed_length_segments=[segments[i] if i < len(segments) else None for i in indices],
	)
	fn, dag = _get_mesh_fn(mesh_path)
	if fn.numVertices != ranges[-1][1] or len(batch.card_vertex_ranges) != len(indices):
		return 0
	vids = []
	for i, (start, end) in zip(indices, batch.card_vertex_ranges):
		first, last = ranges[i]
		if first < 0 or last > fn.numVertices or last - first != end - start:
			return 0
		vids.extend(range(first, last))

	sets = fn.getUVSetNames()
	uv_ranges = meta.get("card_uv_ranges") or []
	uv_ids = vids
	if update_uv0 and uv0_name in sets and (uv_ranges or batch.card_uv_ranges):
		if len(uv_ranges) != len(ranges) or not batch.card_uv_ranges:
			return 0
		uv_ids = []
		for i, (a, b) in zip(indices, batch.card_uv_ranges):
			first, last = uv_ranges[i]
			if last-first != b-a:
				return 0
			uv_ids.extend(range(first, last))
	if not uv_only:
		normals = batch.normals
		weight = max(0.0, min(1.0, float(proxy_normal_blend)))
		if weight > 1e-4:
			if proxy_mesh and cmds.objExists(proxy_mesh):
				proxy, _ = _get_mesh_fn(proxy_mesh)
				proxy_normals = _sample_surface_normals(proxy, (om2.MPoint(*p) for p in batch.vertices.tolist()))
			else:
				bb = cmds.exactWorldBoundingBox(scalp_mesh if scalp_mesh and cmds.objExists(scalp_mesh) else mesh_path)
				center = np.array([(bb[0] + bb[3]) * .5, bb[1] + (bb[4] - bb[1]) * .45, (bb[2] + bb[5]) * .5])
				proxy_normals = core._normalize_rows(batch.vertices - center)
			normals = core.blend_proxy_normals(normals, proxy_normals, blend_weight=weight)
		identity = dag.inclusiveMatrix().isEquivalent(om2.MMatrix(), 1.e-10)
		space = om2.MSpace.kObject if identity else om2.MSpace.kWorld
		write_start = perf_counter()
		points = fn.getPoints(space)
		for i, point in zip(vids, batch.vertices.tolist()):
			points[i] = om2.MPoint(*point)
		fn.setPoints(points, space)
		_set_card_normals(fn, dag, vids, normals, identity)
		if batch.hard_faces:
			starts = np.asarray([a for a, b in batch.card_face_ranges])
			targets = np.asarray([meta["card_face_ranges"][i][0] for i in indices])
			owners = np.searchsorted(starts, batch.hard_faces, side="right") - 1
			_set_flat_faces(fn, (targets[owners] - starts[owners] + batch.hard_faces).tolist())
		if layer_record is not None:
			sync.record_mesh_write(layer_name, perf_counter() - write_start)
		if scalp_mesh and "rootUV" in sets:
			_set_card_uvs(fn, "rootUV", vids, batch.uv1)

	if update_uv0 and uv0_name in sets:
		_set_card_uvs(fn, uv0_name, uv_ids, batch.uv0, uv_ranges[-1][1] if uv_ranges else None)
	fn.updateSurface()

	if preview is not None:
		return len(indices)
	previous = meta.get("card_slot_indices") or []
	if any(i >= len(previous) or previous[i] != slot for i, slot in zip(indices, batch.card_slot_indices)):
		slots = list(previous) + [0] * (len(ranges) - len(previous))
		for i, slot in zip(indices, batch.card_slot_indices):
			slots[i] = int(slot)
		meta["card_slot_indices"] = slots
		# 派生数据不产生额外撤销步骤。兼容旧场景中元数据挂在 shape 上的情况。
		for node in (_get_dag_path(mesh_path).node(), dag.node()):
			dep = om2.MFnDependencyNode(node)
			if dep.hasAttribute(CARD_META_ATTR):
				dep.findPlug(CARD_META_ATTR, False).setString(json.dumps(meta, ensure_ascii=False))
				break
	if root_group == ROOT_GROUP_NAME:
		mark_layers_changed()
		if not uv_only:
			sync.acknowledge(layer_name, indices)
	return len(indices)


def apply_override_to_selected_cards(
	override_patch,
	uv_slots,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.0,
	nodes=None,
	root_group=ROOT_GROUP_NAME,
):
	"""将单卡覆写增量补丁写入选中曲线，并立即触发局部顶点更新。"""
	resolved = resolve_selected_cards_and_curves(nodes=nodes, root_group=root_group)
	if not resolved:
		raise RuntimeError("请先在场景中选中发片层的源曲线或发片局部面。")

	total_updated = 0
	for batch in resolved:
		if batch["layer"]["preserve_mesh"]:
			continue
		cfg = batch["layer"]["config"]
		dirty = []
		for c_idx, crv in zip(batch["card_indices"], batch["curves"]):
			cur = get_curve_card_override(crv)
			if cur.get("frozen") and not override_patch.get("unfreeze"):
				continue
			merged = dict(cur)
			for k, v in (override_patch or {}).items():
				if k in core.DEFAULT_CARD_OVERRIDE:
					merged[k] = v
			set_curve_card_override(crv, merged)
			dirty.append(c_idx)

		if dirty:
			total_updated += update_cards_inplace(
				cfg.name,
				dirty,
				cfg,
				uv_slots,
				scalp_mesh=scalp_mesh,
				proxy_mesh=proxy_mesh,
				proxy_normal_blend=proxy_normal_blend,
				update_uv0=True,
				root_group=root_group,
			)
	return total_updated


def orient_selected_cards_to_scalp_normal(
	scalp_mesh,
	uv_slots,
	proxy_mesh=None,
	proxy_normal_blend=0.0,
	nodes=None,
	root_group=ROOT_GROUP_NAME,
):
	"""一键将选中发片（或曲线）的正面法线精准旋转对齐到头皮表面法线（原地热更新）。"""
	if not scalp_mesh or not cmds.objExists(scalp_mesh):
		raise RuntimeError("请先在顶部 HUD 绑定有效的头皮模型，再执行「对齐头皮法线」。")

	resolved = resolve_selected_cards_and_curves(nodes=nodes, root_group=root_group)
	if not resolved:
		raise RuntimeError("请先选中发片源曲线或发片面。")

	total_updated = 0
	for batch in resolved:
		cfg = batch["layer"]["config"]
		strands = extract_strands_from_nurbs_curves(batch["curves"], sample_points=max(16, cfg.length_segments * 3))
		adj_strands, scalp_normals, _, _ = sample_scalp_for_strands(
			scalp_mesh,
			strands,
			uv1_mode=cfg.uv1_mode,
			root_embed_cm=cfg.root_embed_cm,
		)
		dirty = []
		for local_i, (c_idx, crv) in enumerate(zip(batch["card_indices"], batch["curves"])):
			cur_ov = get_curve_card_override(crv)
			if cur_ov.get("frozen"):
				continue
			base_tw = core.get_card_base_twist_deg(cfg, c_idx if cur_ov["random_index"] is None else cur_ov["random_index"])
			opt_tw = core.compute_optimal_scalp_twist_offset(
				adj_strands[local_i].points,
				scalp_normals[local_i],
				cfg,
				base_twist_deg=base_tw,
			)
			cur_ov["twist_offset_deg"] = opt_tw
			set_curve_card_override(crv, cur_ov)
			dirty.append(c_idx)

		if dirty:
			total_updated += update_cards_inplace(
				cfg.name,
				dirty,
				cfg,
				uv_slots,
				scalp_mesh=scalp_mesh,
				proxy_mesh=proxy_mesh,
				proxy_normal_blend=proxy_normal_blend,
				update_uv0=False,
				root_group=root_group,
			)
	return total_updated


def _apply_scalp_collision_to_points(points, scalp_mesh, offset_cm=0.15, pin_root=False):
	if not scalp_mesh or not cmds.objExists(scalp_mesh):
		return np.asarray(points, dtype=np.float64)
	fn_scalp, _ = _get_mesh_fn(scalp_mesh)
	pts = np.asarray(points, dtype=np.float64)
	cps = np.empty_like(pts)
	cns = np.empty_like(pts)
	for i, p in enumerate(pts):
		cp, cn, _ = fn_scalp.getClosestPointAndNormal(om2.MPoint(float(p[0]), float(p[1]), float(p[2])), om2.MSpace.kWorld)
		cps[i] = (cp.x, cp.y, cp.z)
		cns[i] = (cn.x, cn.y, cn.z)
	return core.project_points_outside_surface(pts, cps, cns, offset_cm=offset_cm, pin_root=pin_root)


def fill_cards_between_selected_curves(
	layer_name,
	layer_config,
	uv_slots,
	fill_count=3,
	mode="chain",
	blend_overrides=True,
	collide_scalp=True,
	collide_offset_cm=0.15,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.85,
	guide_curves=None,
	replace_curves=None,
	root_group=ROOT_GROUP_NAME,
	collision_meshes=None,
):
	"""
	在选中的 2 条及以上引导线之间生成插值曲线与发片（支持链式 Fill / 空间体积 Fill Plus 与头皮防穿插外推）。
	支持传入 replace_curves 实现非模态弹窗实时增减补片数量。
	"""
	if guide_curves is None:
		resolved = resolve_selected_cards_and_curves(root_group=root_group)
		target_batch = next((b for b in resolved if b["layer"]["config"].name == layer_name), None)
		if target_batch is None and resolved:
			target_batch = resolved[0]
			layer_name = target_batch["layer"]["config"].name
			layer_config = target_batch["layer"]["config"]
		guide_curves = target_batch["curves"] if target_batch else []

	guide_curves = [c for c in (guide_curves or []) if cmds.objExists(c)]
	if len(guide_curves) < 2:
		raise RuntimeError("请先至少选中 2 条发片源曲线（或 2 张发片）再执行曲线间插值补片。")

	layers = list_scene_layers(root_group)
	target_layer = next((l for l in layers if l["config"].name == layer_name), None)
	if not target_layer:
		raise RuntimeError(f"未在场景中找到目标发片层「{layer_name}」。")

	curves_grp = _get_layer_curves_group(target_layer["group"])
	if not curves_grp:
		raise RuntimeError(f"发片层「{layer_name}」缺少源曲线组。")

	guide_strands = extract_strands_from_nurbs_curves(guide_curves, sample_points=12)
	filled_strands = core.interpolate_fill_strands(
		guide_strands,
		fill_count=fill_count,
		mode=mode,
		blend_overrides=blend_overrides,
		sample_points=12,
		seed=layer_config.seed,
	)
	if not filled_strands:
		raise RuntimeError("无法在所选曲线间生成有效插值曲线。")

	# 完成碰撞计算后再替换预览。无效碰撞体不会提前删除上一版。
	if collide_scalp:
		colliders = list(dict.fromkeys(([scalp_mesh] if scalp_mesh else []) + list(collision_meshes or [])))
		for collider in colliders:
			if not cmds.objExists(collider):
				raise RuntimeError("补片碰撞体已失效，请重新拾取。")
		for st in filled_strands:
			for _ in range(3 if len(colliders) > 1 else 1):
				old = st.points
				for collider in colliders:
					st.points = _apply_scalp_collision_to_points(st.points, collider, offset_cm=collide_offset_cm)
				if not colliders or np.max(np.abs(old-st.points)) < 1.e-6:
					break
	cmds.undoInfo(openChunk=True)
	try:
		for old_c in (replace_curves or []):
			if old_c and cmds.objExists(old_c):
				cmds.delete(old_c)

		created_curves = []
		existing_count = len(cmds.listRelatives(curves_grp, children=True) or [])
		for idx, st in enumerate(filled_strands):
			pt_list = (st.points * om2.MDistance.internalToUI(1.)).tolist()
			deg = 3 if len(pt_list) >= 4 else 1
			crv = cmds.curve(d=deg, p=pt_list, name=f"{layer_name}_fill_crv_{existing_count + idx:04d}")
			crv = cmds.parent(crv, curves_grp)[0]
			crv = (cmds.ls(crv, long=True) or [crv])[0]
			if isinstance(st.overrides, dict):
				set_curve_card_override(crv, st.overrides)
			created_curves.append(crv)

		mesh_path, stats = build_or_rebuild_layer(
			layer_config,
			uv_slots,
			strands=None,
			scalp_mesh=scalp_mesh,
			proxy_mesh=proxy_mesh,
			proxy_normal_blend=proxy_normal_blend,
			root_group=root_group,
		)
		return {
			"layer_name": layer_name,
			"guide_curves": guide_curves,
			"created_curves": created_curves,
			"mesh": mesh_path,
			"stats": stats,
		}
	finally:
		cmds.undoInfo(closeChunk=True)


def layer_bindings(layer):
	group = layer["group"]
	return dict(scalp_mesh=_resolve_message_link(group, MSG_ATTR_SCALP),
				proxy_mesh=_resolve_message_link(group, MSG_ATTR_PROXY),
				proxy_normal_blend=float(_get_json_attr(group, "zionProxyBlend") or 0.))


def mirror_selected_curves_in_layer(
	uv_slots,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=None,
	nodes=None,
	root_group=ROOT_GROUP_NAME,
	axis="X", plane=0.,
):
	"""复制当前形态，保留 CV、次数及节点矢量，在世界坐标中镜像。"""
	resolved = resolve_selected_cards_and_curves(nodes=nodes, root_group=root_group)
	if not resolved:
		raise RuntimeError("请先选中发片源曲线或发片面再执行镜像。")

	if any(b["layer"]["preserve_mesh"] for b in resolved):
		raise RuntimeError("保真层不能镜像重建，请先生成可编辑发片。")
	if axis not in ("X", "Y", "Z") or not np.isfinite(plane):
		raise ValueError("镜像平面无效。")
	created_all = []
	cmds.undoInfo(openChunk=True, chunkName="ZionMirrorCards")
	try:
		for batch in resolved:
			layer = batch["layer"]
			cfg = layer["config"]
			for index, source in zip(batch["card_indices"], batch["curves"]):
				shape, = cmds.listRelatives(source, shapes=True, fullPath=True, noIntermediate=True, type="nurbsCurve")
				guide = _copy_open_guide(shape, batch["curves_grp"], cfg.name + "_mirror_crv_#", None)
				pts = np.asarray(cmds.xform(guide+".cv[*]", q=True, ws=True, t=True)).reshape(-1, 3)
				positions, ov = core.mirror_curve_points(pts, get_curve_card_override(source), axis, plane)
				for i, pos in enumerate(positions):
					cmds.xform(f"{guide}.cv[{i}]", ws=True, t=pos.tolist())
				if ov["random_index"] is None:
					ov["random_index"] = index
				set_curve_card_override(guide, ov)
				created_all.append(guide)
			options = layer_bindings(layer)
			if len(resolved) == 1:
				for key, val in (("scalp_mesh", scalp_mesh), ("proxy_mesh", proxy_mesh), ("proxy_normal_blend", proxy_normal_blend)):
					if val is not None:
						options[key] = val
			build_or_rebuild_layer(cfg, uv_slots, root_group=root_group, **options)
		if created_all:
			cmds.select(created_all, replace=True)
	finally:
		cmds.undoInfo(closeChunk=True)
	return created_all


def modify_selected_curves_shape(
	action,
	uv_slots,
	factor=0.15,
	from_root=False,
	smooth_iterations=2,
	smooth_strength=0.5,
	pin_root_count=1,
	pin_tip_count=0,
	collide_scalp=True,
	collide_offset_cm=0.1,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.0,
	nodes=None,
	root_group=ROOT_GROUP_NAME,
):
	"""
	就地修改选中发片源曲线的形态并触发局部热更新（保持曲线节点、名称与单卡覆写完整）：
	- action="extend": 延长发梢 (或发根)
	- action="reduce": 缩短发梢 (或发根)
	- action="smooth": 锁根阻尼平滑 CV
	- action="fix_root_to_scalp": 检测发根/发梢到头皮距离，自动反转颠倒的曲线
	"""
	resolved = resolve_selected_cards_and_curves(nodes=nodes, root_group=root_group)
	if not resolved:
		raise RuntimeError("请先选中发片源曲线或发片局部面。")

	fn_scalp = None
	if scalp_mesh and cmds.objExists(scalp_mesh):
		fn_scalp, _ = _get_mesh_fn(scalp_mesh)

	total_modified = 0
	cmds.undoInfo(openChunk=True)
	try:
		for batch in resolved:
			if batch["layer"]["preserve_mesh"]:
				continue
			cfg = batch["layer"]["config"]
			dirty = []
			for c_idx, crv in zip(batch["card_indices"], batch["curves"]):
				ov = get_curve_card_override(crv)
				if ov["frozen"] or (ov["lock_root"] and action == "fix_root_to_scalp"):
					continue
				dag = _get_dag_path(crv)
				if dag.node().hasFn(om2.MFn.kTransform):
					dag.extendToShape()
				fn_crv = om2.MFnNurbsCurve(dag)
				cvs = fn_crv.cvPositions(om2.MSpace.kWorld)
				pts = np.array([[p.x, p.y, p.z] for p in cvs], dtype=np.float64)
				if len(pts) < 2:
					continue

				if action == "extend":
					new_pts = core.extend_or_reduce_curve_points(pts, factor=abs(float(factor)), from_root=from_root)
				elif action == "reduce":
					new_pts = core.extend_or_reduce_curve_points(pts, factor=-abs(float(factor)), from_root=from_root)
				elif action == "smooth":
					new_pts = core.smooth_curve_points(
						pts,
						iterations=smooth_iterations,
						strength=smooth_strength,
						pin_root_count=pin_root_count,
						pin_tip_count=pin_tip_count,
					)
				elif action == "fix_root_to_scalp":
					if fn_scalp is None:
						raise RuntimeError("请先绑定头皮模型再执行「修正发根朝向头皮」。")
					p0 = om2.MPoint(float(pts[0, 0]), float(pts[0, 1]), float(pts[0, 2]))
					p1 = om2.MPoint(float(pts[-1, 0]), float(pts[-1, 1]), float(pts[-1, 2]))
					cp0, _ = fn_scalp.getClosestPoint(p0, om2.MSpace.kWorld)
					cp1, _ = fn_scalp.getClosestPoint(p1, om2.MSpace.kWorld)
					if p0.distanceTo(cp0) <= p1.distanceTo(cp1):
						continue
					new_pts = pts[::-1].copy()
				else:
					raise ValueError(f"不支持的曲线形态操作: {action}")

				if collide_scalp and fn_scalp is not None and action in ("extend", "smooth"):
					new_pts = _apply_scalp_collision_to_points(
						new_pts,
						scalp_mesh,
						offset_cm=collide_offset_cm,
						pin_root=(pin_root_count > 0),
					)

				if ov["lock_root"]:
					new_pts[0] = pts[0]
				new_cvs = om2.MPointArray([om2.MPoint(float(p[0]), float(p[1]), float(p[2])) for p in new_pts])
				fn_crv.setCVPositions(new_cvs, om2.MSpace.kWorld)
				fn_crv.updateCurve()
				dirty.append(c_idx)

			if dirty:
				updated = update_cards_inplace(
					cfg.name,
					dirty,
					cfg,
					uv_slots,
					scalp_mesh=scalp_mesh,
					proxy_mesh=proxy_mesh,
					proxy_normal_blend=proxy_normal_blend,
					update_uv0=False,
					root_group=root_group,
				)
				total_modified += updated if updated > 0 else len(dirty)
	finally:
		cmds.undoInfo(closeChunk=True)
	return total_modified


def convert_selected_edges_to_layer_curves(
	layer_config,
	uv_slots,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.85,
	root_group=ROOT_GROUP_NAME,
):
	"""将当前选中的多边形边转换为 NURBS 曲线并追加到当前发片层（借鉴 GS EdgeToCurve）。"""
	sel_edges = cmds.filterExpand(selectionMask=32) or []
	if not sel_edges:
		raise RuntimeError("请先在视口中选中至少一条多边形边（Edge）。")

	cmds.undoInfo(openChunk=True)
	created_curves = []
	try:
		res = cmds.polyToCurve(form=2, degree=3, conformToSmoothMeshPreview=False, ch=False) or []
		if not res:
			raise RuntimeError("选中的多边形边未能转换为有效曲线。")

		root = _ensure_group(root_group)
		layer_grp = _ensure_group(layer_config.name, parent=root)
		curves_grp_name = f"{layer_config.name}_Curves"
		curves_grp = _get_layer_curves_group(layer_grp) or _ensure_group(curves_grp_name, parent=layer_grp)

		fn_scalp = None
		if scalp_mesh and cmds.objExists(scalp_mesh):
			fn_scalp, _ = _get_mesh_fn(scalp_mesh)

		base_idx = len(cmds.listRelatives(curves_grp, children=True) or [])
		for idx, crv in enumerate(res):
			moved = cmds.parent(crv, curves_grp)[0]
			renamed = cmds.rename(moved, f"{layer_config.name}_edge_crv_{base_idx + idx:04d}")
			long_c = (cmds.ls(renamed, long=True) or [renamed])[0]
			if fn_scalp is not None:
				try:
					dag = _get_dag_path(long_c)
					dag.extendToShape()
					fn_c = om2.MFnNurbsCurve(dag)
					u0, u1 = fn_c.knotDomain
					p0 = fn_c.getPointAtParam(u0, om2.MSpace.kWorld)
					p1 = fn_c.getPointAtParam(u1, om2.MSpace.kWorld)
					cp0, _ = fn_scalp.getClosestPoint(p0, om2.MSpace.kWorld)
					cp1, _ = fn_scalp.getClosestPoint(p1, om2.MSpace.kWorld)
					if p0.distanceTo(cp0) > p1.distanceTo(cp1):
						cmds.reverseCurve(long_c, ch=False, replaceOriginal=True)
				except Exception:
					pass
			created_curves.append(long_c)

		mesh_path, stats = build_or_rebuild_layer(
			layer_config,
			uv_slots,
			strands=None,
			scalp_mesh=scalp_mesh,
			proxy_mesh=proxy_mesh,
			proxy_normal_blend=proxy_normal_blend,
			root_group=root_group,
		)
		return created_curves, mesh_path, stats
	finally:
		cmds.undoInfo(closeChunk=True)


class LiveCurveSyncController:
	"""
	纯 OpenMaya 2.0 视口曲线 CV 实时联动控制器（零 C++ .mll 编译成本）：
	监听当前层源曲线 CV / Transform 属性变化，合并去抖后调用 update_cards_inplace 实现实时发片跟随。
	"""

	def __init__(self, flush_callback):
		self._flush_callback = flush_callback
		self._callback_ids = []
		self._scene_cb_ids = []
		self._layer_name = ""
		self._dirty_indices = set()
		self._active = False
		self._flushing = False

	@property
	def active(self):
		return self._active

	@property
	def layer_name(self):
		return self._layer_name

	def start(self, layer_name, root_group=ROOT_GROUP_NAME):
		self.stop()
		layers = list_scene_layers(root_group)
		target = next((l for l in layers if l["config"].name == layer_name), None)
		if not target:
			return 0
		curves_grp = _get_layer_curves_group(target["group"])
		if not curves_grp:
			return 0

		# 自动显示源曲线组，方便美术直接在视口中拉拽 CV
		try:
			cmds.setAttr(f"{curves_grp}.visibility", True)
		except Exception:
			pass

		all_curves, targets = sync.guide_watch_targets(curves_grp, target["mesh"])
		if not all_curves:
			return 0

		self._layer_name = layer_name
		self._dirty_indices.clear()
		for fn, indices in targets:
			nodes = [fn.object()]
			for i in range(fn.childCount()):
				shape = fn.child(i)
				if shape.hasFn(om2.MFn.kNurbsCurve) and not om2.MFnDagNode(shape).isIntermediateObject:
					nodes.append(shape)
			for node in nodes:
				callback = om2.MNodeMessage.addAttributeChangedCallback(node, self._make_attr_cb(indices))
				self._callback_ids.append(callback)

		# 场景新建/切换时自动释放回调，防止悬空引用
		for msg_id in (om2.MSceneMessage.kBeforeNew, om2.MSceneMessage.kBeforeOpen):
			try:
				scid = om2.MSceneMessage.addCallback(msg_id, lambda *_: self.stop())
				self._scene_cb_ids.append(scid)
			except Exception:
				pass

		self._active = bool(self._callback_ids)
		return len(all_curves)

	def _make_attr_cb(self, indices):
		def _cb(msg, plug, other_plug, client_data):
			if self._flushing or not self._active:
				return
			if not (msg & om2.MNodeMessage.kAttributeSet):
				return
			try:
				pname = plug.partialName(useLongNames=True)
			except Exception:
				return
			if any(k in pname for k in ("controlPoints", "xValue", "yValue", "zValue", "translate", "rotate", "scale", "zionCardOverride")):
				self._dirty_indices.update(indices)
				if callable(self._flush_callback):
					self._flush_callback()
		return _cb

	def consume_dirty_indices(self):
		if not self._dirty_indices:
			return []
		out = sorted(self._dirty_indices)
		self._dirty_indices.clear()
		return out

	def begin_flush(self):
		self._flushing = True

	def end_flush(self):
		self._flushing = False

	def stop(self):
		self._active = False
		self._dirty_indices.clear()
		if self._callback_ids:
			try:
				om2.MMessage.removeCallbacks(self._callback_ids)
			except Exception:
				pass
			self._callback_ids = []
		if self._scene_cb_ids:
			try:
				om2.MMessage.removeCallbacks(self._scene_cb_ids)
			except Exception:
				pass
			self._scene_cb_ids = []


# ---------------------------------------------------------------------------
# 7. Phase 3: 纯 Python VP2 Overlay 与视口交互笔刷 Context 插件接入
# ---------------------------------------------------------------------------

PLUGINS_DIR = os.path.normpath(
	os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "plugins")
)


def ensure_phase3_plugins_loaded():
	"""按需加载纯 Python VP2 叠加绘制插件与交互式笔刷 Context 插件（零 C++ 编译依赖）。"""
	import importlib
	import sys

	if PLUGINS_DIR not in sys.path:
		sys.path.insert(0, PLUGINS_DIR)

	existing_env = os.environ.get("MAYA_PLUG_IN_PATH", "")
	entries = [p for p in existing_env.split(os.pathsep) if p]
	if PLUGINS_DIR not in entries:
		entries.insert(0, PLUGINS_DIR)
		os.environ["MAYA_PLUG_IN_PATH"] = os.pathsep.join(entries)

	for fname in ("ZionHairCardOverlay.py", "ZionHairCardContexts.py"):
		full_path = os.path.join(PLUGINS_DIR, fname)
		if not os.path.isfile(full_path):
			raise FileNotFoundError(f"缺少 ZionHairCard Phase 3 插件文件: {full_path}")
		short_name = os.path.splitext(fname)[0]
		loaded = False
		for probe in (fname, short_name, full_path):
			try:
				if cmds.pluginInfo(probe, q=True, loaded=True):
					loaded = True
					break
			except Exception:
				continue
		if not loaded:
			cmds.loadPlugin(full_path, quiet=True)

	ov_mod = importlib.import_module("ZionHairCardOverlay")
	ctx_mod = importlib.import_module("ZionHairCardContexts")
	return ov_mod, ctx_mod


def refresh_xray_overlay_for_layer(
	layer_name,
	enabled=True,
	show_cvs=True,
	distance_fade=True,
	root_group=ROOT_GROUP_NAME,
):
	"""在 Maya Viewport 2.0 中开启或关闭指定发片层的 X-Ray 曲线与 CV 始终置顶叠加显示。"""
	ov_mod, _ = ensure_phase3_plugins_loaded()
	if not enabled:
		ov_mod.set_xray_curves([], enabled=False)
		return 0

	ov_mod.ensure_overlay_node()
	layers = list_scene_layers(root_group)
	target = next((l for l in layers if l["config"].name == layer_name), None)
	if not target:
		ov_mod.set_xray_curves([], enabled=False)
		return 0

	cgrp = _get_layer_curves_group(target["group"])
	all_crvs = cmds.listRelatives(cgrp, children=True, fullPath=True) or [] if cgrp else []
	curves_pts = []
	for crv in all_crvs:
		try:
			dag = _get_dag_path(crv)
			if dag.node().hasFn(om2.MFn.kTransform):
				dag.extendToShape()
			fn_c = om2.MFnNurbsCurve(dag)
			cvs = fn_c.cvPositions(om2.MSpace.kWorld)
			if len(cvs) >= 2:
				curves_pts.append([(float(p.x), float(p.y), float(p.z)) for p in cvs])
		except Exception:
			continue

	ov_mod.set_xray_curves(curves_pts, enabled=True, show_cvs=show_cvs, distance_fade=distance_fade)
	return len(curves_pts)


def configure_interactive_brush_session(**kwargs):
	"""同步面板参数到已加载的视口笔刷会话配置。"""
	_, ctx_mod = ensure_phase3_plugins_loaded()
	return ctx_mod.configure_ctx_session(**kwargs)


def activate_interactive_brush(
	brush_mode,
	layer_name,
	layer_config,
	uv_slots,
	scalp_mesh=None,
	proxy_mesh=None,
	proxy_normal_blend=0.0,
	brush_options=None,
	on_change_callback=None,
):
	"""
	激活或退出 Phase 3 视口交互笔刷：
	- brush_mode="place"       -> 头皮直绘发片曲线
	- brush_mode="sculpt"      -> 软选择雕刻笔刷 (B 键调径 + 锁弧长 + 防穿头皮)
	- brush_mode="twist_width" -> 视口拖拽调扭转/宽度
	- brush_mode="select"      -> 退出笔刷，恢复 Maya 选择工具并清理叠加层
	"""
	ov_mod, ctx_mod = ensure_phase3_plugins_loaded()
	if brush_mode == "select":
		ov_mod.clear_overlay_state(clear_xray=False)
		if not cmds.about(batch=True):
			try:
				cmds.setToolTo("selectSuperContext")
			except Exception:
				pass
		return "selectSuperContext"

	opts = dict(brush_options or {})
	ctx_mod.configure_ctx_session(
		layer_name=layer_name,
		layer_config=layer_config,
		uv_slots=list(uv_slots or []),
		scalp_mesh=scalp_mesh,
		proxy_mesh=proxy_mesh,
		proxy_normal_blend=float(proxy_normal_blend),
		on_change_callback=on_change_callback,
		**opts,
	)
	ov_mod.ensure_overlay_node()

	mapping = {
		"place": (ctx_mod.PLACE_CTX_CMD, ctx_mod.PLACE_CTX_NAME),
		"sculpt": (ctx_mod.SCULPT_CTX_CMD, ctx_mod.SCULPT_CTX_NAME),
		"twist_width": (ctx_mod.TWIST_CTX_CMD, ctx_mod.TWIST_CTX_NAME),
	}
	if brush_mode not in mapping:
		raise ValueError(f"不支持的视口笔刷模式: {brush_mode}")

	ctx_cmd, ctx_name = mapping[brush_mode]
	actual_ctx = ctx_name
	if not cmds.about(batch=True):
		if not cmds.contextInfo(ctx_name, exists=True):
			created = getattr(cmds, ctx_cmd)(ctx_name)
			if isinstance(created, str) and created:
				actual_ctx = created
		cmds.setToolTo(actual_ctx)
	return actual_ctx


# ---------------------------------------------------------------------------
# 8. Phase 4: 图层显隐/冻结控制、可逆 Layer Color Mode 与视口透明质量预设
# ---------------------------------------------------------------------------

_LAYER_COLOR_PALETTE = {
	"Base": (0.88, 0.36, 0.32),
	"Mid": (0.28, 0.78, 0.56),
	"Top": (0.30, 0.62, 0.92),
	"Flyaway": (0.94, 0.72, 0.24),
}


def set_guide_color(layer_name, color=None):
	"""通过曲线组的显示覆盖设置整层颜色。重置时恢复首次修改前的覆盖值。"""
	layer = _lookup_card_layer(layer_name, ROOT_GROUP_NAME)
	group = _get_layer_curves_group(layer["group"]) if layer else None
	if not group:
		raise RuntimeError("当前层没有可用的引导线组。")
	if color is not None:
		color = [float(x) for x in color]
		if len(color) != 3 or not all(0. <= x <= 1. for x in color):
			raise ValueError("引导线颜色需要三个 0 到 1 之间的值。")
	original = _get_json_attr(group, "zionGuideColorOriginal")
	cmds.undoInfo(openChunk=True, chunkName="ZionGuideColor")
	try:
		if color is not None:
			if not original:
				original = [cmds.getAttr(group + ".overrideEnabled"), cmds.getAttr(group + ".overrideRGBColors"),
					cmds.getAttr(group + ".overrideColorRGB")[0]]
				_set_json_attr(group, "zionGuideColorOriginal", original)
			values = True, True, color
		elif original:
			values = original
			_set_json_attr(group, "zionGuideColorOriginal", None)
		else:
			return
		cmds.setAttr(group + ".overrideColorRGB", *values[2])
		cmds.setAttr(group + ".overrideRGBColors", values[1])
		cmds.setAttr(group + ".overrideEnabled", values[0])
		_set_json_attr(layer["group"], "zionGuideColor", color)
	finally:
		cmds.undoInfo(closeChunk=True)


def set_layer_display_state(
	layer_name,
	show_cards=None,
	show_curves=None,
	frozen=None,
	root_group=ROOT_GROUP_NAME,
):
	"""独立控制指定发片层的几何体显隐、源曲线显隐及冻结引用状态（借鉴 GS 图层过滤与 HCC Freeze）。"""
	layers = list_scene_layers(root_group)
	target = next((l for l in layers if l["config"].name == layer_name), None)
	if not target:
		return False

	grp = target["group"]
	mesh = target.get("mesh")
	cgrp = _get_layer_curves_group(grp)

	if show_cards is not None or show_curves is not None:
		try:
			cmds.setAttr(f"{grp}.visibility", True)
		except Exception:
			pass
	if show_cards is not None and mesh and cmds.objExists(mesh):
		cmds.setAttr(f"{mesh}.visibility", bool(show_cards))
	if show_curves is not None and cgrp and cmds.objExists(cgrp):
		cmds.setAttr(f"{cgrp}.visibility", bool(show_curves))
	if frozen is not None and mesh and cmds.objExists(mesh):
		cmds.setAttr(f"{mesh}.overrideEnabled", bool(frozen))
		cmds.setAttr(f"{mesh}.overrideDisplayType", 2 if frozen else 0)
	return True


def _get_mesh_shading_group(mesh_node):
	if cmds.nodeType(mesh_node) == "mesh":
		shapes = [mesh_node]
	else:
		shapes = cmds.listRelatives(mesh_node, shapes=True, type="mesh", fullPath=True) or []
	if not shapes:
		return None
	sgs = cmds.listConnections(shapes[0], type="shadingEngine") or []
	return sgs[0] if sgs else None


def toggle_layer_color_mode(enabled=True, root_group=ROOT_GROUP_NAME):
	"""
	可逆图层着色模式（借鉴 GS CurveTools Color Mode）：
	- enabled=True：备份每层原 ShadingGroup 到 zionSavedSG，并按图层角色/序号赋予高区分度预览色；
	- enabled=False：一键恢复每层原有的毛发渲染材质，零数据丢失。
	返回切换成功的层数。
	"""
	layers = list_scene_layers(root_group)
	if not layers:
		return 0

	changed = 0
	for idx, linfo in enumerate(layers):
		mesh = linfo.get("mesh")
		if not mesh or not cmds.objExists(mesh):
			continue
		cfg = linfo["config"]

		if enabled:
			cur_sg = _get_mesh_shading_group(mesh)
			if cur_sg and not cur_sg.startswith("ZionHC_ColorModeSG_"):
				_ensure_string_attr(mesh, SAVED_SG_ATTR)
				cmds.setAttr(f"{mesh}.{SAVED_SG_ATTR}", cur_sg, type="string")

			safe_name = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in cfg.name)
			mat_name = f"ZionHC_ColorModeMat_{safe_name}"
			sg_name = f"ZionHC_ColorModeSG_{safe_name}"
			rgb = _LAYER_COLOR_PALETTE.get(cfg.role)
			if rgb is None:
				hue = (idx * 0.61803398875) % 1.0
				import colorsys
				rgb = colorsys.hsv_to_rgb(hue, 0.62, 0.88)

			if not cmds.objExists(mat_name):
				mat_name = cmds.shadingNode("lambert", asShader=True, name=mat_name)
			cmds.setAttr(f"{mat_name}.color", float(rgb[0]), float(rgb[1]), float(rgb[2]), type="double3")
			if not cmds.objExists(sg_name):
				sg_name = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=sg_name)
				cmds.connectAttr(f"{mat_name}.outColor", f"{sg_name}.surfaceShader", force=True)
			cmds.sets(mesh, edit=True, forceElement=sg_name)
			changed += 1
		else:
			saved_sg = None
			if cmds.attributeQuery(SAVED_SG_ATTR, node=mesh, exists=True):
				saved_sg = cmds.getAttr(f"{mesh}.{SAVED_SG_ATTR}")
			target_sg = saved_sg if (saved_sg and cmds.objExists(saved_sg)) else "initialShadingGroup"
			if cmds.objExists(target_sg):
				cmds.sets(mesh, edit=True, forceElement=target_sg)
				changed += 1
	return changed


def set_viewport_transparency_mode(mode="depth_peeling"):
	"""
	一键配置 Maya Viewport 2.0 透明排序算法（借鉴 GS CurveTools）：
	- "simple"         (0): 最快，适合单层简单发片
	- "object_sorting" (1): 均衡，适合中等层次
	- "alpha_cut"      (3): 硬切 Alpha，无排序穿帮
	- "depth_peeling"  (5): 最高质量多层半透明发片预览（推荐）
	"""
	algo_map = {
		"simple": 0,
		"object_sorting": 1,
		"alpha_cut": 3,
		"depth_peeling": 5,
	}
	if mode not in algo_map:
		raise ValueError(f"不支持的视口透明模式: {mode}")
	val = algo_map[mode]
	if cmds.objExists("hardwareRenderingGlobals") and cmds.attributeQuery("transparencyAlgorithm", node="hardwareRenderingGlobals", exists=True):
		cmds.setAttr("hardwareRenderingGlobals.transparencyAlgorithm", int(val))
	return mode, val
