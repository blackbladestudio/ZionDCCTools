# -*- coding: utf-8 -*-
"""相机相对运动导出的 Maya 执行层。

完整复现美术手动流程并自动清理临时节点：
1. 创建父子双 Locator（root_loc / cam_loc），分别无偏移父约束到基准 Root 与源相机。
2. 沿时间范围烘焙双 Locator 的运动，删除两条约束。
3. 清空 root_loc 动画并归零位移/旋转，再对 root_loc.rotateY 施加旋转偏置（默认 180°）。
4. 创建干净的导出相机，设置焦距与聚焦距离等参数，无偏移父约束到 cam_loc 并烘焙。
5. 对导出相机旋转曲线做 Euler Filter，仅选中导出相机以 Binary FBX 导出。
6. 恢复用户原有的 FBX 设置、时间轴、选择集与自动关键帧状态，并清理临时节点。
"""
import os

import maya.api.OpenMaya as om2
import maya.cmds as cmds
import maya.mel as mel

from Animation import ZionCameraExportCore as core

_TRANSFORM_ATTRS = ("tx", "ty", "tz", "rx", "ry", "rz")
_TRS_ATTRS = ("tx", "ty", "tz", "rx", "ry", "rz", "sx", "sy", "sz")
_FILM_BACK_ATTRS = (
	"horizontalFilmAperture",
	"verticalFilmAperture",
	"filmFit",
	"lensSqueezeRatio",
	"nearClipPlane",
	"farClipPlane",
)


class SceneInfo(object):
	"""当前 Maya 场景的相机、基准骨骼与未加载引用扫描结果。"""

	def __init__(self, scene_path, cameras, roots, start_frame, end_frame, up_axis, fps, unloaded_references=None):
		self.scene_path = scene_path
		self.cameras = cameras
		self.roots = roots
		self.start_frame = start_frame
		self.end_frame = end_frame
		self.up_axis = up_axis
		self.fps = fps
		self.unloaded_references = list(unloaded_references) if unloaded_references else []


def _is_attr_animated(node, attr):
	plug = "%s.%s" % (node, attr)
	if not cmds.objExists(plug):
		return False
	if cmds.keyframe(plug, query=True, keyframeCount=True) or 0:
		return True
	conns = cmds.listConnections(plug, source=True, destination=False) or []
	return len(conns) > 0


def _is_transform_animated(node):
	for attr in _TRANSFORM_ATTRS:
		if _is_attr_animated(node, attr):
			return True
	return False


def _find_camera_shape(camera_transform):
	"""从相机 Transform 节点获取其 Camera Shape 完整路径。"""
	if not camera_transform or not cmds.objExists(camera_transform):
		return None
	if cmds.nodeType(camera_transform) == "camera":
		return cmds.ls(camera_transform, long=True)[0]
	shapes = cmds.listRelatives(camera_transform, shapes=True, type="camera", fullPath=True) or []
	return shapes[0] if shapes else None


def _get_current_fps():
	try:
		return float(om2.MTime(1, om2.MTime.kSeconds).asUnits(om2.MTime.uiUnit()))
	except Exception:
		return 30.0


def _get_axis_compensation(node, up_axis="y"):
	"""从节点当前世界矩阵检测轴向补偿角（同时覆盖骨骼 jointOrient 与父组 rootSDK_grp 的 -90° 旋转）。"""
	if not node or not cmds.objExists(node):
		return (0.0, 0.0, 0.0)
	try:
		m = cmds.xform(node, query=True, worldSpace=True, matrix=True)
		return core.detect_axis_compensation(m, up_axis)
	except Exception:
		return (0.0, 0.0, 0.0)


def _list_unloaded_references():
	"""检测场景中未加载或路径失效的引用节点，避免美术在缺失主角引用的场景里误用怪物 root 导出。"""
	unloaded = []
	for ref in cmds.ls(type="reference") or []:
		if ref in ("sharedReferenceNode", "_UNKNOWN_REF_NODE_") or ref.endswith("sharedReferenceNode"):
			continue
		try:
			is_loaded = cmds.referenceQuery(ref, isLoaded=True)
		except Exception:
			continue
		if not is_loaded:
			try:
				ref_file = cmds.referenceQuery(ref, filename=True, withoutCopyNumber=True)
			except Exception:
				ref_file = ""
			unloaded.append({"node": ref, "file": ref_file})
	return unloaded


def scan_scene():
	"""扫描当前 Maya 场景，返回排好序的相机列表、基准 Root 列表与时间轴信息。"""
	scene_path = cmds.file(query=True, sceneName=True) or ""

	cameras = []
	for shape in cmds.ls(type="camera", long=True) or []:
		parents = cmds.listRelatives(shape, parent=True, fullPath=True) or []
		if not parents:
			continue
		cam_xform = parents[0]
		is_startup = bool(cmds.camera(shape, query=True, startupCamera=True))
		if is_startup:
			continue
		is_ortho = bool(cmds.getAttr(shape + ".orthographic"))
		focal_length = float(cmds.getAttr(shape + ".focalLength"))
		cameras.append({
			"path": cam_xform,
			"shape": shape,
			"display": core.display_node_name(cam_xform),
			"is_startup": is_startup,
			"is_ortho": is_ortho,
			"is_animated": _is_transform_animated(cam_xform),
			"focal_length": focal_length,
		})
	cameras = core.rank_camera_candidates(cameras)

	up_axis = cmds.upAxis(query=True, axis=True) or "y"

	roots = []
	seen_paths = set()

	# 优先收集场景中的 root_ctrl 控制器（与骨骼一样通过世界矩阵自动识别是否处于 Z-Up 偏置下）
	for xform in cmds.ls(type="transform", long=True) or []:
		if cmds.nodeType(xform) != "transform":
			continue
		if core.short_node_name(xform).lower() != "root_ctrl":
			continue
		if xform in seen_paths:
			continue
		seen_paths.add(xform)
		roots.append({
			"path": xform,
			"display": core.display_node_name(xform),
			"node_type": "transform",
			"is_top_joint": False,
			"axis_comp": _get_axis_compensation(xform, up_axis),
		})

	all_joints = cmds.ls(type="joint", long=True) or []
	for joint in all_joints:
		short = core.short_node_name(joint).lower()
		if short != "root":
			continue
		parent_joints = cmds.listRelatives(joint, parent=True, type="joint", fullPath=True) or []
		is_top_joint = len(parent_joints) == 0
		# 过滤绑定内部的辅助 Root（例如 FitSkeleton 下的 Root），避免干扰动画师选择
		if not is_top_joint and core.is_internal_rig_path(joint):
			continue
		if joint in seen_paths:
			continue
		seen_paths.add(joint)
		roots.append({
			"path": joint,
			"display": core.display_node_name(joint),
			"node_type": "joint",
			"is_top_joint": is_top_joint,
			"axis_comp": _get_axis_compensation(joint, up_axis),
		})
	# 若场景没有名为 root / root_ctrl 的节点，退化为列出所有顶层骨骼
	if not roots:
		for joint in all_joints:
			parent_joints = cmds.listRelatives(joint, parent=True, type="joint", fullPath=True) or []
			if not parent_joints and not core.is_internal_rig_path(joint):
				roots.append({
					"path": joint,
					"display": core.display_node_name(joint),
					"node_type": "joint",
					"is_top_joint": True,
					"axis_comp": _get_axis_compensation(joint, up_axis),
				})
	roots = core.rank_root_candidates(roots)

	start_frame = float(cmds.playbackOptions(query=True, minTime=True))
	end_frame = float(cmds.playbackOptions(query=True, maxTime=True))
	fps = _get_current_fps()
	unloaded_refs = _list_unloaded_references()

	return SceneInfo(
		scene_path=scene_path,
		cameras=cameras,
		roots=roots,
		start_frame=start_frame,
		end_frame=end_frame,
		up_axis=up_axis,
		fps=fps,
		unloaded_references=unloaded_refs,
	)


def get_selected_camera():
	"""从当前 Maya 选择中解析第一个相机 Transform 完整路径。"""
	sel = cmds.ls(selection=True, long=True) or []
	for node in sel:
		if cmds.nodeType(node) == "camera":
			parents = cmds.listRelatives(node, parent=True, fullPath=True) or []
			if parents:
				return parents[0]
		elif _find_camera_shape(node):
			return node
	return None


def get_selected_root():
	"""从当前 Maya 选择中解析第一个可用作基准的 Transform 或 Joint 完整路径。"""
	sel = cmds.ls(selection=True, long=True) or []
	for node in sel:
		if cmds.nodeType(node) in ("joint", "transform"):
			return node
		parents = cmds.listRelatives(node, parent=True, fullPath=True) or []
		if parents and cmds.nodeType(parents[0]) in ("joint", "transform"):
			return parents[0]
	return None


def _disconnect_incoming(node, attrs):
	for attr in attrs:
		plug = "%s.%s" % (node, attr)
		if not cmds.objExists(plug):
			continue
		conns = cmds.listConnections(plug, source=True, destination=False, plugs=True) or []
		for src_plug in conns:
			try:
				cmds.disconnectAttr(src_plug, plug)
			except Exception:
				pass


def _sample_frames(start_frame, end_frame):
	frames = []
	f = float(start_frame)
	end_f = float(end_frame)
	while f < end_f - 1e-6:
		frames.append(f)
		f += 1.0
	frames.append(end_f)
	return frames


def _copy_or_bake_focal_length(src_shape, exp_shape, start_frame, end_frame):
	"""继承源相机焦距；若源焦距带动画或上游驱动，则逐帧采样到导出相机。"""
	src_plug = src_shape + ".focalLength"
	if _is_attr_animated(src_shape, "focalLength"):
		for f in _sample_frames(start_frame, end_frame):
			val = cmds.getAttr(src_plug, time=f)
			cmds.setKeyframe(exp_shape, attribute="focalLength", time=(f,), value=val)
	else:
		cmds.setAttr(exp_shape + ".focalLength", float(cmds.getAttr(src_plug)))


def _configure_export_camera(exp_shape, src_shape, config):
	"""按配置设置导出相机属性（胶片背板、焦距、景深与聚焦距离）。"""
	if config.inherit_film_back and src_shape:
		for attr in _FILM_BACK_ATTRS:
			src_plug = "%s.%s" % (src_shape, attr)
			dst_plug = "%s.%s" % (exp_shape, attr)
			if cmds.objExists(src_plug) and cmds.objExists(dst_plug):
				try:
					cmds.setAttr(dst_plug, cmds.getAttr(src_plug))
				except Exception:
					pass

	if config.focal_length_mode == core.FOCAL_MODE_INHERIT and src_shape:
		_copy_or_bake_focal_length(src_shape, exp_shape, config.start_frame, config.end_frame)
	else:
		cmds.setAttr(exp_shape + ".focalLength", float(config.focal_length))

	cmds.setAttr(exp_shape + ".depthOfField", bool(config.enable_dof))
	cmds.setAttr(exp_shape + ".focusDistance", float(config.focus_distance))


def _normalize_camera_euler_upright(exp_cam, prefer_positive_yaw=True):
	"""将烘焙后的相机 XYZ 旋转曲线规整到正立等价分支，使导出数值与通道盒直观一致。"""
	plugs = (exp_cam + ".rx", exp_cam + ".ry", exp_cam + ".rz")
	times = cmds.keyframe(plugs[0], query=True, timeChange=True) or []
	if not times:
		r = cmds.getAttr(exp_cam + ".rotate")[0]
		nx, ny, nz = core.normalize_euler_xyz_upright([r[0]], [r[1]], [r[2]], prefer_positive_yaw)
		cmds.setAttr(exp_cam + ".rotate", nx[0], ny[0], nz[0], type="double3")
		return
	rx = cmds.keyframe(plugs[0], query=True, valueChange=True) or []
	ry = cmds.keyframe(plugs[1], query=True, valueChange=True) or []
	rz = cmds.keyframe(plugs[2], query=True, valueChange=True) or []
	if not (len(times) == len(rx) == len(ry) == len(rz)):
		return
	nx, ny, nz = core.normalize_euler_xyz_upright(rx, ry, rz, prefer_positive_yaw)
	if (
		all(abs(a - b) < 1e-9 for a, b in zip(rx, nx))
		and all(abs(a - b) < 1e-9 for a, b in zip(ry, ny))
		and all(abs(a - b) < 1e-9 for a, b in zip(rz, nz))
	):
		return
	for t, vx, vy, vz in zip(times, nx, ny, nz):
		cmds.keyframe(plugs[0], edit=True, time=(t, t), valueChange=vx)
		cmds.keyframe(plugs[1], edit=True, time=(t, t), valueChange=vy)
		cmds.keyframe(plugs[2], edit=True, time=(t, t), valueChange=vz)


def _export_camera_fbx_file(exp_cam, output_path, start_frame, end_frame, up_axis):
	"""在保护用户当前 FBX 设置的前提下，仅导出目标相机为 Binary FBX。"""
	out_dir = os.path.dirname(os.path.abspath(output_path))
	if out_dir and not os.path.isdir(out_dir):
		os.makedirs(out_dir)

	fbx_path = os.path.abspath(output_path).replace("\\", "/").replace('"', '\\"')
	axis = "z" if str(up_axis).lower() == "z" else "y"

	# 保护并恢复用户原本的 FBX 导出选项，避免插件污染手工导出习惯
	mel.eval("FBXPushSettings")
	try:
		mel.eval("FBXResetExport")
		mel.eval("FBXExportCameras -v true")
		mel.eval("FBXExportLights -v false")
		mel.eval("FBXExportShapes -v false")
		mel.eval("FBXExportSkins -v false")
		mel.eval("FBXExportConstraints -v false")
		mel.eval("FBXExportInputConnections -v false")
		mel.eval("FBXExportSkeletonDefinitions -v false")
		mel.eval("FBXExportAnimationOnly -v false")
		mel.eval("FBXExportBakeComplexAnimation -v true")
		mel.eval("FBXExportBakeComplexStart -v %s" % start_frame)
		mel.eval("FBXExportBakeComplexEnd -v %s" % end_frame)
		mel.eval("FBXExportBakeComplexStep -v 1")
		mel.eval("FBXExportBakeResampleAnimation -v true")
		mel.eval("FBXExportQuaternion -v euler")
		mel.eval("FBXExportInAscii -v false")
		mel.eval("FBXExportUpAxis %s" % axis)

		cmds.select(exp_cam, replace=True)
		mel.eval('FBXExport -f "%s" -s' % fbx_path)
	finally:
		mel.eval("FBXPopSettings")


def export_relative_camera_fbx(config, progress_cb=None):
	"""执行完整的相对相机烘焙与 FBX 导出流程。

	Args:
		config: ZionCameraExportCore.ExportConfig 实例。
		progress_cb: 可选回调 progress_cb(message)，用于向 UI 汇报阶段进度。

	Returns:
		ZionCameraExportCore.ExportResult。
	"""
	def report(msg):
		if progress_cb:
			progress_cb(msg)

	errors = core.validate_config(config)
	if errors:
		raise ValueError("\n".join(errors))

	if not cmds.objExists(config.source_camera):
		raise RuntimeError(u"场景中找不到源相机：%s" % config.source_camera)
	if not cmds.objExists(config.reference_root):
		raise RuntimeError(u"场景中找不到基准 Root：%s" % config.reference_root)

	src_shape = _find_camera_shape(config.source_camera)
	if not src_shape:
		raise RuntimeError(u"所选源相机节点不包含 Camera Shape：%s" % config.source_camera)

	# 提前加载 fbxmaya，避免烘焙完才发现插件缺失
	if not cmds.pluginInfo("fbxmaya", query=True, loaded=True):
		cmds.loadPlugin("fbxmaya")

	orig_sel = cmds.ls(selection=True, long=True) or []
	orig_time = cmds.currentTime(query=True)
	orig_auto_key = cmds.autoKeyframe(query=True, state=True)
	up_axis = cmds.upAxis(query=True, axis=True) or "y"

	start_f = float(config.start_frame)
	end_f = float(config.end_frame)
	frame_count = len(_sample_frames(start_f, end_f))

	yaw_grp = None
	root_loc = None
	cam_loc = None
	exp_cam = None
	exp_shape = None
	constraints = []

	# 保留基准节点在起始帧的静态初始朝向 R0（涵盖骨骼 jointOrient=-90,0,0、父组 rootSDK_grp=-90,0,0、
	# 以及角色自身初始朝向 rz=180° 等全部静态旋转）。烘焙后将 root_loc 位移归零并恢复为 R0，再由外层
	# yaw_grp 施加用户指定的绕 Y 旋转（如 180°），数学上：
	#   M_out(t) = R_y(yaw) * R0 * M_root(t)^-1 * M_cam(t) = R_y(yaw) * DeltaR(t)^-1 * (M_cam(t) - T_root(t))
	# 既能完整跟随动画期间的相对位移与增量旋转 DeltaR(t)，又彻底杜绝 -90° 翻折和 180° 双重翻转。
	try:
		cmds.autoKeyframe(state=False)
		cmds.refresh(suspend=True)

		report(u"1/5 创建相对基准 Locator 并建立父约束...")
		yaw_grp = cmds.ls(cmds.group(empty=True, name="ZionCamExp_YawGrp"), long=True)[0]
		root_loc_raw = cmds.spaceLocator(name="ZionCamExp_RootLoc")[0]
		root_loc = cmds.ls(cmds.parent(root_loc_raw, yaw_grp)[0], long=True)[0]
		cam_loc_raw = cmds.spaceLocator(name="ZionCamExp_CamLoc")[0]
		cam_loc = cmds.ls(cmds.parent(cam_loc_raw, root_loc)[0], long=True)[0]

		c_root = cmds.parentConstraint(config.reference_root, root_loc, maintainOffset=False)[0]
		c_cam = cmds.parentConstraint(config.source_camera, cam_loc, maintainOffset=False)[0]
		constraints = [c_root, c_cam]

		report(u"2/5 烘焙基准与相机运动（%g ~ %g，共 %d 帧）..." % (start_f, end_f, frame_count))
		cmds.bakeResults(
			[root_loc, cam_loc],
			time=(start_f, end_f),
			sampleBy=1,
			simulation=True,
			attribute=list(_TRANSFORM_ATTRS),
			disableImplicitControl=True,
			preserveOutsideKeys=False,
			sparseAnimCurveBake=False,
			removeBakedAttributeFromLayer=False,
			bakeOnOverrideLayer=False,
			minimizeRotation=True,
			controlPoints=False,
			shape=False,
		)

		for con in constraints:
			if cmds.objExists(con):
				cmds.delete(con)
		constraints = []

		cmds.currentTime(start_f, edit=True)
		if config.compensate_joint_orient:
			init_rot = cmds.getAttr(root_loc + ".rotate")[0]
			rest_rot = (float(init_rot[0]), float(init_rot[1]), float(init_rot[2]))
		else:
			rest_rot = (0.0, 0.0, 0.0)

		rest_note = (
			u"（保留基准起始朝向 %.1f,%.1f,%.1f）" % rest_rot
			if any(abs(v) > 1e-4 for v in rest_rot)
			else u""
		)
		report(u"3/5 归零基准位移并施加 Y 轴旋转偏置（%g°）%s..." % (config.yaw_offset_deg, rest_note))
		cmds.cutKey(root_loc, clear=True)
		_disconnect_incoming(root_loc, _TRS_ATTRS)
		cmds.setAttr(root_loc + ".translate", 0.0, 0.0, 0.0, type="double3")
		cmds.setAttr(root_loc + ".rotate", rest_rot[0], rest_rot[1], rest_rot[2], type="double3")
		cmds.setAttr(root_loc + ".scale", 1.0, 1.0, 1.0, type="double3")
		cmds.setAttr(yaw_grp + ".rotate", 0.0, float(config.yaw_offset_deg), 0.0, type="double3")

		report(u"4/5 生成导出相机并烘焙最终世界运动...")
		created_cam, created_shape = cmds.camera(name=config.export_camera_name)
		exp_cam = cmds.ls(created_cam, long=True)[0]
		exp_shape = cmds.ls(created_shape, long=True)[0]
		_configure_export_camera(exp_shape, src_shape, config)

		c_exp = cmds.parentConstraint(cam_loc, exp_cam, maintainOffset=False)[0]
		constraints.append(c_exp)

		# 此时 cam_loc 已是纯动画曲线，无需 simulation=True，可快速烘焙导出相机
		cmds.bakeResults(
			[exp_cam],
			time=(start_f, end_f),
			sampleBy=1,
			simulation=False,
			attribute=list(_TRANSFORM_ATTRS),
			disableImplicitControl=True,
			preserveOutsideKeys=False,
			sparseAnimCurveBake=False,
			removeBakedAttributeFromLayer=False,
			bakeOnOverrideLayer=False,
			minimizeRotation=True,
			controlPoints=False,
			shape=False,
		)
		if cmds.objExists(c_exp):
			cmds.delete(c_exp)
		constraints = []

		if config.apply_euler_filter and frame_count >= 2:
			rot_curves = cmds.listConnections(
				[exp_cam + ".rx", exp_cam + ".ry", exp_cam + ".rz"],
				type="animCurve",
				source=True,
				destination=False,
			) or []
			if rot_curves:
				cmds.filterCurve(rot_curves)

		_normalize_camera_euler_upright(exp_cam, prefer_positive_yaw=(config.yaw_offset_deg >= 0.0))

		report(u"5/5 导出相机 FBX：%s" % config.output_path)
		_export_camera_fbx_file(exp_cam, config.output_path, start_f, end_f, up_axis)

		if not os.path.isfile(config.output_path):
			raise RuntimeError(u"FBX 导出后未找到目标文件：%s" % config.output_path)
		file_size = os.path.getsize(config.output_path)
		if file_size <= 0:
			raise RuntimeError(u"导出的 FBX 文件为空：%s" % config.output_path)

		kept_nodes = [n for n in (exp_cam, yaw_grp, root_loc, cam_loc) if n] if config.keep_temp_nodes else []
		return core.ExportResult(
			output_path=os.path.abspath(config.output_path),
			start_frame=start_f,
			end_frame=end_f,
			frame_count=frame_count,
			source_camera=config.source_camera,
			reference_root=config.reference_root,
			export_camera_name=core.display_node_name(exp_cam),
			yaw_offset_deg=config.yaw_offset_deg,
			file_size_bytes=file_size,
			kept_nodes=kept_nodes,
		)
	finally:
		for con in constraints:
			if con and cmds.objExists(con):
				try:
					cmds.delete(con)
				except Exception:
					pass

		if not config.keep_temp_nodes:
			for node in (exp_cam, yaw_grp, root_loc, cam_loc):
				if node and cmds.objExists(node):
					try:
						cmds.delete(node)
					except Exception:
						pass

		try:
			cmds.autoKeyframe(state=orig_auto_key)
		except Exception:
			pass
		try:
			cmds.currentTime(orig_time, edit=True)
		except Exception:
			pass
		try:
			valid_sel = [n for n in orig_sel if cmds.objExists(n)]
			if valid_sel:
				cmds.select(valid_sel, replace=True)
			else:
				cmds.select(clear=True)
		except Exception:
			pass
		try:
			cmds.refresh(suspend=False)
		except Exception:
			pass
