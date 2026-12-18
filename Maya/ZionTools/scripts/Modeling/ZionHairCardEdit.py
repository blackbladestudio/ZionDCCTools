# -*- coding: utf-8 -*-
"""Zion 发片的引导线编辑、成组控制与独立网格输出。"""
from contextlib import contextmanager
from uuid import uuid4

import maya.api.OpenMaya as om
import maya.cmds as cmds
import numpy as np

from Modeling import ZionHairCardCore as core
from Modeling import ZionHairCardMaya as scene
from Modeling import ZionHairCardSync as sync


@contextmanager
def undo_chunk(label):
	cmds.undoInfo(openChunk=True, chunkName=label)
	try:
		yield
	finally:
		cmds.undoInfo(closeChunk=True)


def _guides(nodes=None):
	batches = scene.resolve_selected_cards_and_curves(nodes)
	if not batches or any(b["layer"]["preserve_mesh"] for b in batches):
		raise RuntimeError("请选择可编辑发片的引导线、CV 或发片面。")
	return batches


def _points(curve):
	return np.asarray(cmds.xform(curve + ".cv[*]", q=True, ws=True, t=True)).reshape(-1, 3)


def _set_points(curve, points):
	for i, pt in enumerate(points):
		cmds.xform(f"{curve}.cv[{i}]", ws=True, t=pt.tolist())


def _controller(curve):
	return scene._resolve_message_link(curve, "zionBundleDriver")


def _random_values(guide, ov, rng, length, jitter, angles, arch, pin_tip, width, twist):
	pts = _points(guide)
	original_tip = pts[-1].copy()
	pts[1:] = pts[0] + (pts[1:] - pts[0]) * (1. + rng.uniform(-length,length))
	pts[1:] += rng.uniform(-jitter,jitter,pts[1:].shape)
	if angles.any():
		euler = om.MEulerRotation(*rng.uniform(-angles,angles))
		matrix = np.asarray(list(euler.asMatrix())).reshape(4,4)[:3,:3]
		pts[1:] = (pts[1:] - pts[0]) @ matrix + pts[0]
	if arch:
		ov["arch_scale"] *= 1. + rng.uniform(-arch,arch)
	if pin_tip:
		pts[-1] = original_tip
	ov["width_scale"] *= 1. + rng.uniform(-width,width)
	ov["twist_offset_deg"] += rng.uniform(-twist,twist)
	return pts, core.normalize_card_override(ov)


def preview_random(batches, slots, seed, width, twist, jitter, length, pin_tip, rotation, arch, restore=False):
	"""通过内存曲线重算选区网格，不写引导线、单卡属性和撤销队列。"""
	rng = np.random.default_rng(seed)
	angles = np.radians(rotation)
	for batch in batches:
		layer = batch["layer"]
		cfg = layer["config"]
		changes, dirty = {}, []
		for index,guide in zip(batch["card_indices"],batch["curves"]):
			ov = scene.get_curve_card_override(guide)
			if ov["frozen"]:
				continue
			if _controller(guide):
				raise RuntimeError("请先解包受控引导线。")
			dirty.append(index)
			if not restore:
				changes[guide] = _random_values(guide,ov,rng,length,jitter,angles,arch,pin_tip,width,twist)
		if dirty:
			updated = scene.update_cards_inplace(cfg.name,dirty,cfg,slots,layer_record=layer,
				guides=batch["all_curves"],preview=changes,**scene.layer_bindings(layer))
			if updated != len(dirty):
				raise RuntimeError("无法局部预览，请检查引导线和网格是否一致。")
	if not cmds.about(batch=True):
		cmds.refresh(force=True)


def edit_guides(action, slots, nodes=None, count=6, offset=0., seed=1, width=0., twist=0.,
				jitter=0., length=0., pin_tip=False, rotation=(0., 0., 0.), arch=0., **build):
	"""选中曲线或面执行编辑。复制使用原随机索引，保留程序生成的扭转、宽度和槽位。"""
	batches = _guides(nodes)
	if action not in ("duplicate", "rebuild", "reverse", "random", "lock", "unlock", "freeze", "thaw"):
		raise ValueError(action)
	if action in ("rebuild", "reverse", "random") and any(_controller(g) for b in batches for g in b["curves"]):
		raise RuntimeError("请先解包主控曲线，再单独调整绑定的引导线。")
	rng = np.random.default_rng(seed)
	angles = np.radians(np.abs(np.asarray(rotation, dtype=np.float64)))
	if angles.shape != (3,) or not np.all(np.isfinite(angles)):
		raise ValueError("请提供 X、Y、Z 三轴的旋转范围。")
	done = []
	with undo_chunk("ZionEditGuides"):
		for batch in batches:
			cfg = batch["layer"]["config"]
			changed, dirty = [], []
			for idx, guide in zip(batch["card_indices"], batch["curves"]):
				ov = scene.get_curve_card_override(guide)
				if action in ("freeze", "thaw"):
					ov["frozen"] = action == "freeze"
				elif action in ("lock", "unlock"):
					ov["lock_root"] = action == "lock"
				elif action == "duplicate":
					guide = cmds.duplicate(guide, rr=True, name=cfg.name + "_Copy#")[0]
					guide = cmds.ls(guide, long=True)[0]
					if offset:
						cmds.move(offset, 0, 0, guide, relative=True, worldSpace=True)
					if ov["random_index"] is None:
						ov["random_index"] = idx
					ov["frozen"] = False
				elif ov["frozen"]:
					continue
				elif action == "rebuild":
					degree = min(count - 1, 3)
					cmds.rebuildCurve(guide, ch=False, rpo=True, rt=0, end=1, kr=0, kcp=False,
									  kep=True, kt=False, s=count - degree, d=degree)
				elif action == "reverse":
					if ov["lock_root"]:
						continue
					cmds.reverseCurve(guide, ch=False, rpo=True)
				elif action == "random":
					pts, ov = _random_values(guide,ov,rng,length,jitter,angles,arch,pin_tip,width,twist)
					_set_points(guide, pts)
				scene.set_curve_card_override(guide, ov)
				changed.append(guide)
				dirty.append(idx)
			options = scene.layer_bindings(batch["layer"]) if action == "random" and not build else build
			if changed and action == "random" and not cfg.dynamic_divisions:
				scene.update_cards_inplace(cfg.name, dirty, cfg, slots, layer_record=batch["layer"],
					guides=batch["all_curves"], **options)
			elif changed and action in ("duplicate", "rebuild", "reverse", "random"):
				scene.build_or_rebuild_layer(cfg, slots, **options)
			done.extend(changed)
	if done:
		cmds.select(done, replace=True)
	return done


def select_guides(mode, nodes=None, count=1, percent=50, seed=1):
	curves = [g for b in _guides(nodes) for g in b["curves"]]
	if mode == "random":
		rng = np.random.default_rng(seed)
		n = int(round(len(curves) * percent / 100.))
		items = [curves[i] for i in sorted(rng.choice(len(curves), n, replace=False))]
	else:
		items = []
		for g in curves:
			n = len(_points(g))
			a, b = (0, min(count, n) - 1) if mode == "root" else (max(0, n - count), n - 1)
			items.append(f"{g}.cv[{a}:{b}]")
	if items:
		cmds.select(items, replace=True)
	else:
		cmds.select(clear=True)
	return items


def select_card_parts(part, nodes=None):
	"""选中精确卡面，或一次选择这些卡所在的图层组。"""
	batches = _guides(nodes)
	items = []
	for batch in batches:
		layer = batch["layer"]
		if part == "groups":
			items.append(layer["group"])
			continue
		mesh = layer["mesh"]
		ranges = (scene._get_card_meta(mesh) or {}).get("card_face_ranges") or []
		if len(ranges) != len(batch["all_curves"]):
			raise RuntimeError("卡号与网格不一致，请先重建图层。")
		for index in batch["card_indices"]:
			first, end = ranges[index]
			items.append(f"{mesh}.f[{first}:{end-1}]")
	cmds.select(items, replace=True)
	return items


def scale_guides(slots, factor, pivot="root", center=(0., 0., 0.), nodes=None):
	"""等比缩放引导线、宽度和拱高。锁根卡始终绕自身发根缩放。"""
	if not np.isfinite(factor) or factor <= 0 or pivot not in ("root", "bounds", "custom"):
		raise ValueError("请检查缩放比例与枢轴模式。")
	batches = _guides(nodes)
	records = []
	for batch in batches:
		for guide in batch["curves"]:
			ov = scene.get_curve_card_override(guide)
			if ov["frozen"]:
				continue
			if _controller(guide):
				raise RuntimeError("请先解包受控引导线，或直接缩放主控。")
			if not .05 <= ov["width_scale"]*factor <= 5. or ov["arch_scale"]*factor > 5.:
				raise ValueError("缩放会超过单卡宽度或拱高范围，请减小变化幅度。")
			records.append((batch, guide, ov, _points(guide)))
	if not records:
		return 0
	if pivot == "bounds":
		all_points = np.concatenate([r[3] for r in records])
		center = (all_points.min(axis=0) + all_points.max(axis=0)) * .5
	center = np.asarray(center, dtype=float)
	if center.shape != (3,) or not np.isfinite(center).all():
		raise ValueError("请输入有效的世界空间枢轴坐标。")
	changed = {}
	with undo_chunk("ZionScaleCards"):
		for batch, guide, ov, points in records:
			origin = points[0] if pivot == "root" or ov["lock_root"] else center
			_set_points(guide, origin + (points - origin) * factor)
			ov["width_scale"] *= factor
			ov["arch_scale"] *= factor
			scene.set_curve_card_override(guide, ov)
			changed[batch["layer"]["group"]] = batch
		for batch in changed.values():
			layer = batch["layer"]
			scene.build_or_rebuild_layer(layer["config"], slots, **scene.layer_bindings(layer))
		cmds.select([r[1] for r in records], replace=True)
	return len(records)


def transfer_cards(destination, slots, move=False, nodes=None, **bindings):
	"""将选中的卡移入或复制到当前层。移动保留 UUID，复制烘焙当前曲线。"""
	batches = _guides(nodes)
	target = next((l for l in scene.list_scene_layers() if l["config"].name == destination.name), None)
	if destination.source_kind != "procedural" or (target and target["preserve_mesh"]):
		raise RuntimeError("请选择空层或可编辑目标层。")
	if any(b["layer"]["config"].name == destination.name for b in batches):
		raise RuntimeError("请切换到另一个目标层，选区中不能包含目标层的卡。")
	if target:
		parent = target["group"]
		group = scene._get_layer_curves_group(parent)
		if not group or parent.rsplit("|", 1)[-1] != destination.name:
			raise RuntimeError("目标层缺少引导线组或组名已更改，请先修复。")
		if not bindings:
			bindings = scene.layer_bindings(target)
	elif cmds.objExists(scene.ROOT_GROUP_NAME + "|" + destination.name):
		raise RuntimeError("目标组重名，请换一个空层。")
	if move:
		if any(_controller(g) or scene.get_curve_card_override(g)["frozen"] for b in batches for g in b["curves"]):
			raise RuntimeError("受控或冻结的卡无法移动，请先解包、解冻，或改为复制。")
		if any(b["layer"]["group"].rsplit("|", 1)[-1] != b["layer"]["config"].name for b in batches):
			raise RuntimeError("源层组名已更改，请先恢复组名。")
	# 重建会替换整个网格变换节点。拒绝覆盖同名物体或删除用户挂在网格下的子物体。
	affected = [target] if target else []
	if move:
		affected.extend(b["layer"] for b in batches)
	for layer in affected:
		mesh = layer.get("mesh")
		expected = layer["group"] + "|" + layer["config"].name + "_Cards"
		if mesh:
			children = cmds.listRelatives(mesh, children=True, fullPath=True) or []
			if (cmds.ls(mesh, long=True) != [expected] or len(children) != 1
					or cmds.nodeType(children[0]) != "mesh"):
				raise RuntimeError("发片网格已改名、移位或包含额外子物体，请先整理层级。")
		elif cmds.objExists(expected):
			raise RuntimeError("目标层已有同名物体，请先改名。")
	if not cmds.undoInfo(q=True, state=True):
		raise RuntimeError("请先开启 Maya 撤销，以便跨层操作失败时还原。")
	result = []
	label = "ZionTransferCards_" + uuid4().hex
	try:
		with undo_chunk(label):
			if not target:
				parent = cmds.group(empty=True, name=destination.name, parent=scene.ROOT_GROUP_NAME)
				group = cmds.group(empty=True, name=destination.name + "_Curves", parent=parent)
				scene.bind_layer_message_links(parent, curves_grp=group)
			for batch in batches:
				layer = batch["layer"]
				if move:
					# 移走中间的卡时，剩余卡仍沿用原来的随机宽度、扭转和 UV。
					for index, g in enumerate(batch["all_curves"]):
						ov = scene.get_curve_card_override(g)
						if ov["random_index"] is None:
							ov["random_index"] = index
							scene.set_curve_card_override(g, ov)
				for index, g in zip(batch["card_indices"], batch["curves"]):
					if move:
						name = cmds.parent(g, group, absolute=True)[0]
						name = cmds.ls(name, long=True)[0]
					else:
						shape, = cmds.listRelatives(g, shapes=True, fullPath=True, noIntermediate=True, type="nurbsCurve")
						name = scene._copy_open_guide(shape, group, destination.name + "_Guide#", None)
						ov = scene.get_curve_card_override(name)
						if ov["random_index"] is None:
							ov["random_index"] = index
						ov["frozen"] = False
						scene.set_curve_card_override(name, ov)
					result.append(name)
				if move:
					if len(batch["all_curves"]) == len(batch["curves"]):
						cmds.delete(layer["mesh"])
						sync.notify_topology(layer["config"].name)
					else:
						scene.build_or_rebuild_layer(layer["config"], slots, **scene.layer_bindings(layer))
			scene.build_or_rebuild_layer(destination, slots, **bindings)
			cmds.select(result, replace=True)
	except Exception:
		if cmds.undoInfo(q=True, undoName=True) == label:
			cmds.undo()
		raise
	return result


def extract_guides(nodes=None):
	"""烘焙所选引导线到世界层级，保留曲线形状并断开上游依赖。"""
	batches = _guides(nodes)
	with undo_chunk("ZionExtractGuides"):
		group = cmds.group(empty=True, name="ZionCurves#")
		try:
			for batch in batches:
				for guide in batch["curves"]:
					shape, = cmds.listRelatives(guide, shapes=True, fullPath=True, noIntermediate=True, type="nurbsCurve")
					scene._copy_open_guide(shape, group, "Guide#", None)
		except Exception:
			cmds.delete(group)
			raise
		cmds.select(group)
	return group


def combine_layers(layers):
	"""合并独立副本，失败只清理本次临时结果。"""
	if not layers:
		raise RuntimeError("没有可合并的发片层。")
	expected = 0
	for layer in layers:
		mesh = layer["mesh"]
		if not mesh or not cmds.objExists(mesh):
			raise RuntimeError(f"图层 {layer['config'].name} 缺失网格，请先修复。")
		fn, _ = scene._get_mesh_fn(mesh)
		if not fn.numPolygons or not {"map1", "rootUV"}.issubset(fn.getUVSetNames()) or not fn.getColorSetNames():
			raise RuntimeError(f"{mesh} 缺少面、双 UV 或顶点色，请先修复。")
		expected += fn.numPolygons

	with undo_chunk("ZionCombine"):
		temp = []
		try:
			for layer in layers:
				dup = scene._duplicate_clean_mesh(layer["mesh"], "ZionBaked#")
				temp.append(dup)
				if cmds.listRelatives(dup, parent=True):
					temp[-1] = cmds.parent(dup, world=True)[0]
				cmds.delete(temp[-1], constructionHistory=True)
				cmds.setAttr(temp[-1] + ".visibility", True)
				cmds.setAttr(temp[-1] + ".overrideEnabled", False)
			if len(temp) > 1:
				result = cmds.polyUnite(temp, ch=False, mergeUVSets=1, name="ZionCombined#")[0]
				temp.append(result)
			else:
				result = temp[0]
			fn, _ = scene._get_mesh_fn(result)
			if fn.numPolygons != expected or not fn.getColorSetNames():
				raise RuntimeError("合并结果丢失面或顶点色。")
			for uv in ("map1", "rootUV"):
				if uv not in fn.getUVSetNames() or len(fn.getAssignedUVs(uv)[1]) != fn.numFaceVertices:
					raise RuntimeError(f"合并结果的 {uv} 不完整。")
			for attr in (scene.CARD_META_ATTR, scene.CONFIG_ATTR, scene.SAVED_SG_ATTR):
				if cmds.attributeQuery(attr, node=result, exists=True):
					cmds.deleteAttr(result, attribute=attr)
			cmds.select(result)
			return result
		except Exception:
			for obj in temp:
				if cmds.objExists(obj):
					cmds.delete(obj)
			raise


def heal_layer(name, slots, **build):
	"""用引导线复原丢失的程序网格及 message 连接。"""
	layer = next((l for l in scene.list_scene_layers() if l["config"].name == name), None)
	if not layer or layer["config"].source_kind != "procedural":
		raise RuntimeError("仅能从现有程序图层的引导线修复。")
	group = scene._get_layer_curves_group(layer["group"])
	if not group:
		children = cmds.listRelatives(layer["group"], children=True, type="transform", fullPath=True) or []
		candidates = [g for g in children if cmds.listRelatives(g, ad=True, type="nurbsCurve")]
		if len(candidates) != 1:
			raise RuntimeError("无法唯一确定引导线组，保留当前场景。")
		group = candidates[0]
	with undo_chunk("ZionHeal"):
		scene.bind_layer_message_links(layer["group"], curves_grp=group)
		return scene.build_or_rebuild_layer(layer["config"], slots, **build)


def _is_bundle(curve):
	return cmds.attributeQuery("zionBundleNodes", node=curve, exists=True)


def _bundle_children(driver):
	connections = cmds.listConnections(driver + ".message", source=False, destination=True, plugs=True) or []
	children = [p.rsplit(".", 1)[0] for p in connections if p.endswith(".zionBundleDriver")]
	if not children:
		raise RuntimeError(f"主控曲线没有可识别的下级绑定：{driver}")
	return cmds.ls(children, long=True)


def _bundle_leaves(roots):
	"""沿 message 边迭代遍历，防止损坏的绑定形成循环，拒绝同时选中父子层级。"""
	pending = list(reversed(roots))
	leaves, seen = [], set()
	while pending:
		node = pending.pop()
		if node in seen:
			raise RuntimeError("选区包含重复分支或绑定循环，请勿同时选择上级主控与下级曲线。")
		seen.add(node)
		if _is_bundle(node):
			pending.extend(reversed(_bundle_children(node)))
		else:
			leaves.append(node)
	return leaves


def _selected_bundle_members(nodes):
	selected = cmds.ls(selection=True, long=True, flatten=True) if nodes is None else cmds.ls(nodes, long=True, flatten=True)
	drivers, cards = {}, []
	for item in selected or []:
		if ".f[" not in item and ".vtx[" not in item:
			g = scene._curve_transform_path(item.split(".", 1)[0])
			if g and _is_bundle(g):
				drivers[g] = None
				continue
		cards.append(item)
	members = list(drivers)
	if cards:
		for batch in _guides(cards):
			members.extend(batch["curves"])
	if not members:
		raise RuntimeError("请选择主控曲线、引导线或发片面。")
	return members


def _bundle_layer(members):
	leaves = _bundle_leaves(members)
	groups = {curve.rsplit("|", 1)[0] for curve in leaves}
	for layer in scene.list_scene_layers():
		if not layer["preserve_mesh"] and groups == {scene._get_layer_curves_group(layer["group"])}:
			return layer["config"].name
	raise RuntimeError("主控与引导线必须来自同一个可编辑发片层。")


def selected_fill_drivers():
	"""主控参与时使用它自身的中心线，避免展开整束后产生多余补片。"""
	selected = cmds.ls(selection=True,long=True) or []
	drivers = {}
	for item in selected:
		if ".f[" not in item and ".vtx[" not in item:
			guide = scene._curve_transform_path(item.split(".",1)[0])
			if guide and _is_bundle(guide):
				drivers[item] = guide
	if not drivers:
		return None
	members = []
	for item in selected:
		if item in drivers:
			members.append(drivers[item])
		else:
			for batch in _guides([item]):
				members.extend(batch["curves"])
	members = list(dict.fromkeys(members))
	name = _bundle_layer(members)
	full = next(l for l in scene.list_scene_layers() if l["config"].name == name)
	return {"layer": full, "curves": members}


def bundle_layer_name(nodes=None):
	"""查询混选主控、发片面与引导线所对应的程序图层。"""
	return _bundle_layer(_selected_bundle_members(nodes))


def select_bundle(mode, nodes=None):
	"""逐级查找主控或子级；从发片/叶引导线向下查询时，以其直属主控为起点。"""
	if mode not in ("parent", "top", "children", "leaves"):
		raise ValueError(mode)
	parents, roots, targets = {}, {}, {}
	for member in _selected_bundle_members(nodes):
		current, chain = member, []
		while current not in roots:
			if current in chain:
				raise RuntimeError("主控链中存在循环，请检查 zionBundleDriver 连接。")
			chain.append(current)
			parent = parents[current] = _controller(current)
			if not parent:
				roots[current] = current if _is_bundle(current) else None
				break
			if not _is_bundle(parent):
				raise RuntimeError(f"上级主控记录不完整：{parent}")
			current = parent
		for node in chain:
			roots[node] = roots[current]
		if not roots[member]:
			continue
		if mode == "parent":
			target = parents[member]
		elif mode == "top":
			target = roots[member]
		else:
			target = member if _is_bundle(member) else parents[member]
		if target:
			targets[target] = None
	if not targets:
		raise RuntimeError("选区没有可用的绑定层级，请选择已绑定的发片或主控。")
	if mode in ("children", "leaves"):
		selected = {}
		for ctrl in targets:
			branch = _bundle_children(ctrl) if mode == "children" else _bundle_leaves([ctrl])
			selected.update(dict.fromkeys(branch))
		targets = selected
	cmds.select(list(targets), replace=True)
	return list(targets)


def _bundle_utility(driver, owned, kind):
	node = cmds.createNode(kind, name="zionBundle_" + kind + "#", skipSelect=True)
	owned.append(node)
	cmds.addAttr(node, longName="zionBundleOwner", attributeType="message")
	cmds.connectAttr(driver + ".zionBundleOwner", node + ".zionBundleOwner")
	cmds.connectAttr(node + ".message", f"{driver}.zionBundleNodes[{len(owned) - 1}]")
	return node


def _new_frame(driver, shape, owned, parameter):
	"""每个归一化参数只建一套标架。切向对齐不依赖世界向上轴，保留主控的旋转与缩放。"""
	sample = _bundle_utility(driver, owned, "pointOnCurveInfo")
	cmds.connectAttr(shape + ".local", sample + ".inputCurve")
	cmds.setAttr(sample + ".turnOnPercentage", True)
	cmds.setAttr(sample + ".parameter", parameter)
	position = _bundle_utility(driver, owned, "composeMatrix")
	cmds.connectAttr(sample + ".position", position + ".inputTranslate")
	aim = _bundle_utility(driver, owned, "aimMatrix")
	cmds.connectAttr(position + ".outputMatrix", aim + ".inputMatrix")
	cmds.setAttr(aim + ".primaryMode", 2)
	axis = cmds.getAttr(sample + ".normalizedTangent")[0]
	if np.linalg.norm(axis) < 1e-8:
		raise RuntimeError("主控曲线含重合采样点，请调整发片方向或目标 CV 数。")
	cmds.setAttr(aim + ".primaryInputAxis", *axis)
	cmds.connectAttr(sample + ".normalizedTangent", aim + ".primaryTargetVector")
	frame = _bundle_utility(driver, owned, "multMatrix")
	cmds.connectAttr(aim + ".outputMatrix", frame + ".matrixIn[0]")
	cmds.connectAttr(driver + ".worldMatrix[0]", frame + ".matrixIn[1]")
	return frame + ".matrixSum", np.array(cmds.getAttr(sample + ".position")[0])


def _restore_member(g, points, offset_matrix):
	if offset_matrix is not None:
		cmds.setAttr(g + ".offsetParentMatrix", *offset_matrix, type="matrix")
	_set_points(g, points)
	for attr in ("zionBundleRest", "zionBundleRestMatrix", "zionBundleDriver"):
		if cmds.attributeQuery(attr, node=g, exists=True):
			cmds.deleteAttr(g, attribute=attr)


def bind_guides(nodes=None, count=6):
	"""绑定同层独立引导线及已有顶层主控，保留所有下级连接。"""
	if isinstance(nodes, (list, tuple)) and len(set(nodes)) != len(nodes):
		raise RuntimeError("选区包含重复成员，请重新选择。")
	curves = _selected_bundle_members(nodes)
	_bundle_layer(curves)
	if len(curves) < 2 or not 2 <= count <= 128:
		raise RuntimeError("请选择至少两个独立成员，主控 CV 数应在 2 至 128 之间。")
	members = []
	for g in curves:
		ov = scene.get_curve_card_override(g)
		if _controller(g) or ov["frozen"]:
			raise RuntimeError("选区含已受控或冻结的成员，请选择其最上级主控或先解冻。")
		shape, = cmds.listRelatives(g, shapes=True, noIntermediate=True, fullPath=True, type="nurbsCurve")
		if any(cmds.lockNode([g, shape], query=True, lock=True)):
			raise RuntimeError(f"成员节点已锁定：{g}")
		if cmds.listConnections(shape + ".create", s=True, d=False) or cmds.listConnections(shape + ".controlPoints", s=True, d=False):
			raise RuntimeError(f"引导线已有输入，无法重复绑定：{g}")
		matrix = None
		if _is_bundle(g):
			if not cmds.getAttr(g + ".offsetParentMatrix", settable=True):
				raise RuntimeError(f"主控已有矩阵输入：{g}")
			matrix = cmds.getAttr(g + ".offsetParentMatrix")
		members.append((g, shape, _points(g), matrix, int(ov["lock_root"])))
	samples = scene.extract_strands_from_nurbs_curves(curves, sample_points=count)
	if len(samples) != len(curves):
		raise RuntimeError("选区存在无法采样的引导线。")
	center = np.mean([s.points for s in samples], axis=0)
	if core.compute_curve_segment_lengths(center).sum() < 1e-4:
		raise RuntimeError("主控线长度为零，请检查各引导线的方向。")
	owned, records, frames = [], [], {}
	point_type = "pointMatrixMultDL" if "pointMatrixMultDL" in cmds.allNodeTypes() else "pointMatrixMult"
	with undo_chunk("ZionBind"):
		# MFnNurbsCurve 采样和存档均使用厘米，cmds 的长度参数则随场景单位变化。
		to_ui = om.MDistance.internalToUI(1.0)
		ctrl = cmds.curve(name="ZionBundle#", degree=min(3, count - 1), p=(center * to_ui).tolist())
		try:
			shape, = cmds.listRelatives(ctrl, shapes=True, fullPath=True)
			cmds.setAttr(shape + ".overrideEnabled", True)
			cmds.setAttr(shape + ".overrideColor", 17)
			cmds.setAttr(shape + ".lineWidth", 3)
			cmds.addAttr(ctrl, longName="zionBundleNodes", attributeType="message", multi=True)
			cmds.addAttr(ctrl, longName="zionBundleOwner", attributeType="message")
			for g, crv_shape, original, matrix, first in members:
				records.append((g, original, matrix))
				scene._set_json_attr(g, "zionBundleRest", (original / to_ui).tolist())
				scene._ensure_message_attr(g, "zionBundleDriver")
				cmds.connectAttr(ctrl + ".message", g + ".zionBundleDriver")
				if matrix is not None:
					# 上级变换同时传给下级标架，绕主控自身长轴旋转时下级发片仍随动。
					scene._set_json_attr(g, "zionBundleRestMatrix", matrix)
					parent = _bundle_utility(ctrl, owned, "multMatrix")
					cmds.setAttr(parent + ".matrixIn[0]", *matrix, type="matrix")
					ancestor = g.rsplit("|", 1)[0]
					if ancestor and cmds.getAttr(g + ".inheritsTransform"):
						cmds.connectAttr(ancestor + ".worldMatrix[0]", parent + ".matrixIn[1]")
						cmds.connectAttr(ctrl + ".worldMatrix[0]", parent + ".matrixIn[2]")
						cmds.connectAttr(ancestor + ".worldInverseMatrix[0]", parent + ".matrixIn[3]")
					else:
						cmds.connectAttr(ctrl + ".worldMatrix[0]", parent + ".matrixIn[1]")
					cmds.connectAttr(parent + ".matrixSum", g + ".offsetParentMatrix")
				for i in range(first, len(original)):
					t = i / (len(original) - 1.)
					if t not in frames:
						frames[t] = _new_frame(ctrl, shape, owned, t)
					frame, ref = frames[t]
					local = _bundle_utility(ctrl, owned, "multMatrix")
					cmds.connectAttr(frame, local + ".matrixIn[0]")
					cmds.connectAttr(g + ".worldInverseMatrix[0]", local + ".matrixIn[1]")
					point = _bundle_utility(ctrl, owned, point_type)
					cmds.setAttr(point + ".inPoint", *(original[i] - ref))
					cmds.connectAttr(local + ".matrixSum", point + ".inMatrix")
					cmds.connectAttr(point + ".output", f"{crv_shape}.controlPoints[{i}]")
		except Exception:
			cmds.delete(owned + [ctrl])
			for record in records:
				_restore_member(*record)
			raise
		cmds.select(ctrl)
	sync.notify_topology()
	return ctrl


def _owned_nodes(driver):
	"""只清理绑定工具创建的节点；旧单层场景使用历史命名及节点类型识别。"""
	nodes = set(cmds.listConnections(driver + ".zionBundleNodes", s=True, d=False) or [])
	if cmds.attributeQuery("zionBundleOwner", node=driver, exists=True):
		tagged = set(cmds.listConnections(driver + ".zionBundleOwner", s=False, d=True) or [])
		kinds = ("pointOnCurveInfo", "composeMatrix", "aimMatrix", "multMatrix", "pointMatrixMult", "pointMatrixMultDL")
		if not tagged or not tagged.issubset(nodes) or not set(cmds.ls(list(tagged), showType=True)[1::2]).issubset(kinds):
			raise RuntimeError("绑定节点的归属连接不完整，已停止解绑。")
		return tagged
	return {node for node in nodes if node.split(":")[-1].startswith("zionBundle_") and
			cmds.nodeType(node) in ("pointOnCurveInfo", "plusMinusAverage", "pointMatrixMult", "pointMatrixMultDL")}


def release_bundle(restore=False, nodes=None):
	"""仅解除所选的最上一级，保留子主控。返回所有受影响的叶引导线供刷新。"""
	drivers = {}
	for g in _selected_bundle_members(nodes):
		driver = g if _is_bundle(g) else _controller(g)
		if driver:
			drivers[driver] = None
	if not drivers:
		raise RuntimeError("请选择主控曲线或已绑定的引导线。")
	released = _bundle_leaves(drivers)
	plans = []
	for ctrl in drivers:
		if _controller(ctrl):
			raise RuntimeError("当前主控仍受上级控制，请先解绑或解包最上级主控。")
		owned = _owned_nodes(ctrl)
		to_ui = om.MDistance.internalToUI(1.) if cmds.attributeQuery("zionBundleOwner", node=ctrl, exists=True) else 1.
		records, member_shapes = [], set()
		for g in _bundle_children(ctrl):
			shape, = cmds.listRelatives(g, shapes=True, noIntermediate=True, fullPath=True, type="nurbsCurve")
			member_shapes.add(shape)
			inputs = set(cmds.listConnections(shape + ".controlPoints", s=True, d=False) or [])
			if not inputs or not inputs.issubset(owned):
				raise RuntimeError(f"引导线输入已发生改变，已停止解绑：{g}")
			matrix = scene._get_json_attr(g, "zionBundleRestMatrix")
			if _is_bundle(g) or matrix is not None:
				if np.shape(matrix) != (16,) or not np.isfinite(matrix).all():
					raise RuntimeError(f"找不到完整的绑定前矩阵：{g}")
				source = cmds.listConnections(g + ".offsetParentMatrix", s=True, d=False) or []
				if len(source) != 1 or source[0] not in owned:
					raise RuntimeError(f"主控矩阵连接已改变，已停止解绑：{g}")
				if not restore:
					matrix = cmds.getAttr(g + ".offsetParentMatrix")
			pts = _points(g)
			if restore:
				rest = np.asarray(scene._get_json_attr(g, "zionBundleRest"))
				if pts.shape != rest.shape or not np.isfinite(rest).all():
					raise RuntimeError(f"找不到完整的绑定前数据：{g}")
				pts = rest * to_ui
			records.append((g, pts, matrix))
		# 手动断开某条成员的 message 后，它可能仍有 CV 输入，此时切勿删除相关节点。
		outputs = cmds.listConnections(list(owned), source=False, destination=True, type="nurbsCurve", shapes=True) or []
		if set(cmds.ls(outputs, long=True) or []) != member_shapes:
			raise RuntimeError("绑定的曲线输出与成员记录不符，已停止解绑。")
		affected = list(owned | member_shapes) + [ctrl] + [row[0] for row in records]
		if any(cmds.lockNode(affected, query=True, lock=True)):
			raise RuntimeError("绑定中存在锁定的节点，已停止解绑。")
		plans.append((ctrl, owned, records))
	with undo_chunk("ZionRelease"):
		for ctrl, owned, records in plans:
			cmds.delete(list(owned))
			for record in records:
				_restore_member(*record)
			cmds.deleteAttr(ctrl, attribute="zionBundleNodes")
			if cmds.attributeQuery("zionBundleOwner", node=ctrl, exists=True):
				cmds.deleteAttr(ctrl, attribute="zionBundleOwner")
		cmds.select(released, replace=True)
	sync.notify_topology()
	return released


def warp_mesh_copy(nodes=None, axis=1, flip=False):
	"""Maya 自带的 curveWarp 仅在此操作时按需加载。只在独立网格副本上创建历史。"""
	selected = nodes if nodes is not None else (cmds.ls(selection=True, long=True) or [])
	if not selected or any("." in n for n in selected):
		raise RuntimeError("请选择一个多边形对象和一条普通 NURBS 曲线。")
	shapes = cmds.ls(selected, dag=True, long=True, noIntermediate=True, type="nurbsCurve") or []
	meshes = scene._collect_mesh_transforms(selected)
	if len(shapes) != 1 or len(meshes) != 1:
		raise RuntimeError("请只选一条曲线和一个多边形对象。")
	src = meshes[0]
	if cmds.listRelatives(src, type="transform", children=True):
		raise RuntimeError("请选取不含子物体的独立网格。")
	if not cmds.pluginInfo("curveWarp", q=True, loaded=True):
		cmds.loadPlugin("curveWarp", quiet=True)
	with undo_chunk("ZionWarpMeshCopy"):
		dup = cmds.duplicate(src, rr=True, name="ZionWarp#")[0]
		try:
			if cmds.listRelatives(dup, parent=True):
				dup = cmds.parent(dup, world=True)[0]
			cmds.delete(dup, constructionHistory=True)
			cmds.makeIdentity(dup, apply=True, t=True, r=True, s=True)
			node = cmds.deformer(dup, type="curveWarp")[0]
			cmds.setAttr(node + ".alignmentMode", int(axis))
			cmds.setAttr(node + ".flipAxis", bool(flip))
			cmds.setAttr(node + ".keepLength", False)
			cmds.connectAttr(shapes[0] + ".worldSpace[0]", node + ".inputCurve")
			scene._connect_message_link(node, dup, "zionCurveWarp")
			cmds.select(dup)
			return dup
		except Exception:
			cmds.delete(dup)
			raise


def bake_warp_copy():
	selected = cmds.ls(selection=True, long=True) or []
	if len(selected) != 1 or not scene._resolve_message_link(selected[0], "zionCurveWarp"):
		raise RuntimeError("请选择一个 Zion 沿曲线变形的网格副本。")
	with undo_chunk("ZionBakeWarp"):
		dup = cmds.duplicate(selected[0], rr=True, name="ZionUnpacked#")[0]
		cmds.delete(dup, constructionHistory=True)
		cmds.deleteAttr(dup, attribute="zionCurveWarp")
		cmds.select(dup)
		return dup

def duplicate_layer(layer, name, slots, **build):
	"""完整复制程序图层。对主控驱动的曲线取当前状态，副本不共享任何输入。"""
	if layer["preserve_mesh"]:
		raise RuntimeError("保真层请使用合并当前层副本。")
	source = scene._get_layer_curves_group(layer["group"])
	guides = scene.ordered_layer_guides(source, layer.get("mesh"))
	if not guides or cmds.objExists(name):
		raise RuntimeError("引导线为空或目标层重名。")
	cfg = core.CardLayerConfig.from_dict(layer["config"].to_dict())
	cfg.name = name
	with undo_chunk("ZionDuplicateLayer"):
		target = cmds.group(empty=True, name=name, parent=scene.ROOT_GROUP_NAME)
		try:
			group = cmds.group(empty=True, name=name + "_Curves", parent=target)
			for g in guides:
				shape, = cmds.listRelatives(g, shapes=True, fullPath=True, noIntermediate=True, type="nurbsCurve")
				scene._copy_open_guide(shape, group, name + "_Guide#", None)
			scene.bind_layer_message_links(target, curves_grp=group)
			mesh, _ = scene.build_or_rebuild_layer(cfg, slots, **build)
			color = scene._get_json_attr(layer["group"], "zionGuideColor")
			if color:
				scene.set_guide_color(cfg.name, color)
			sg = scene._get_mesh_shading_group(layer["mesh"]) if layer.get("mesh") else None
			if sg:
				cmds.sets(mesh, edit=True, forceElement=sg)
		except Exception:
			cmds.delete(target)
			raise
		return cfg
