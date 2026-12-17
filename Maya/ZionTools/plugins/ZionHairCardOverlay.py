# -*- coding: utf-8 -*-
"""
Zion 插片毛发 Viewport 2.0 X-Ray 叠加绘制插件（纯 Python OpenMaya 2.0，零 C++ 编译）。

负责在 Maya Viewport 2.0 中无深度遮挡绘制：
- 2D 屏幕空间雕刻笔刷圆环与 B 键调径实时反馈
- 按软选择衰减权重着色的命中 CV 点列
- 当前发片层曲线 X-Ray 始终置顶与相机距离渐暗着色
- 头皮直绘预览轨迹、扭转/宽度实时 HUD 提示
"""

import builtins
import math

import maya.api.OpenMaya as om
import maya.api.OpenMayaRender as omr
import maya.api.OpenMayaUI as omui
import maya.cmds as cmds

PLUGIN_VENDOR = "BlackBlade Studio / ZionTools"
PLUGIN_VERSION = "1.3.0"
NODE_TYPE_NAME = "ZionHairCardOverlay"
NODE_TYPE_ID = om.MTypeId(0x0013F7A1)
DRAW_DB_CLASSIFICATION = "drawdb/geometry/locator/ZionHairCardOverlay"
DRAW_REGISTRANT_ID = "ZionHairCardOverlayRegistrant"
OVERLAY_NODE_NAME = "ZionHairCard_VP2Overlay"

_SHARED_ATTR = "_ZION_HC_VP2_OVERLAY_STORE"


def maya_useNewAPI():
	pass


def _default_state():
	return {
		"visible": True,
		"brush_visible": False,
		"screen_center": (0.0, 0.0),
		"radius_px": 70.0,
		"brush_color": (0.90, 0.94, 0.98, 0.92),
		"brush_resize_color": (0.35, 0.85, 1.0, 0.96),
		"resizing": False,
		"hit_points": [],
		"hit_weights": [],
		"point_size": 7.0,
		"hit_color_low": (1.0, 0.45, 0.08, 0.95),
		"hit_color_high": (1.0, 0.98, 0.72, 1.0),
		"xray_enabled": False,
		"xray_curves": [],
		"xray_color": (0.28, 0.88, 0.72, 0.90),
		"xray_cv_color": (1.0, 0.82, 0.30, 0.95),
		"xray_line_width": 1.6,
		"xray_show_cvs": True,
		"xray_distance_fade": True,
		"xray_dist_min": 0.35,
		"preview_polylines": [],
		"preview_color": (0.30, 0.95, 0.55, 0.95),
		"preview_line_width": 2.2,
		"hud_text": "",
		"hud_pos": (24.0, 48.0),
	}


def _shared_store():
	store = getattr(builtins, _SHARED_ATTR, None)
	if store is None:
		store = {
			"state": _default_state(),
			"dag_path": None,
			"transform_path": None,
		}
		setattr(builtins, _SHARED_ATTR, store)
	return store


def get_overlay_state():
	return _shared_store()["state"]


def _mark_dirty():
	store = _shared_store()
	for key in ("dag_path", "transform_path"):
		path = store.get(key)
		if path is None:
			continue
		try:
			omr.MRenderer.setGeometryDrawDirty(path)
		except Exception:
			pass
	try:
		if not cmds.about(batch=True):
			omui.M3dView.active3dView().refresh(False, True)
	except Exception:
		pass


def register_overlay_node(node_name):
	store = _shared_store()
	try:
		sel = om.MSelectionList()
		sel.add(node_name)
		dag = sel.getDagPath(0)
		if dag.node().hasFn(om.MFn.kTransform):
			dag.extendToShape()
		store["dag_path"] = dag
		t_dag = om.MDagPath(dag)
		t_dag.pop()
		store["transform_path"] = t_dag
	except Exception:
		store["dag_path"] = None
		store["transform_path"] = None
	_mark_dirty()


def ensure_overlay_node():
	"""确保场景中存在隐藏在通道盒外的轻量 VP2 叠加 Locator 节点。"""
	if cmds.objExists(OVERLAY_NODE_NAME):
		register_overlay_node(OVERLAY_NODE_NAME)
		return OVERLAY_NODE_NAME
	if not cmds.pluginInfo("ZionHairCardOverlay", q=True, loaded=True):
		return None
	t_node = cmds.createNode("transform", name=OVERLAY_NODE_NAME)
	shp = cmds.createNode(NODE_TYPE_NAME, name=f"{OVERLAY_NODE_NAME}Shape", parent=t_node)
	try:
		cmds.setAttr(f"{t_node}.hiddenInOutliner", True)
	except Exception:
		pass
	register_overlay_node(shp)
	return t_node


def remove_overlay_node():
	clear_overlay_state(clear_xray=True)
	if cmds.objExists(OVERLAY_NODE_NAME):
		try:
			cmds.delete(OVERLAY_NODE_NAME)
		except Exception:
			pass
	store = _shared_store()
	store["dag_path"] = None
	store["transform_path"] = None


def set_brush_state(
	visible=True,
	screen_center=(0.0, 0.0),
	radius_px=70.0,
	hit_points=None,
	hit_weights=None,
	resizing=False,
	hud_text="",
	hud_pos=None,
):
	st = get_overlay_state()
	st["visible"] = True
	st["brush_visible"] = bool(visible)
	st["screen_center"] = (float(screen_center[0]), float(screen_center[1]))
	st["radius_px"] = max(4.0, float(radius_px))
	st["resizing"] = bool(resizing)
	st["hit_points"] = [(float(p[0]), float(p[1]), float(p[2])) for p in (hit_points or [])]
	st["hit_weights"] = [float(w) for w in (hit_weights or [])]
	st["hud_text"] = str(hud_text or "")
	if hud_pos is not None:
		st["hud_pos"] = (float(hud_pos[0]), float(hud_pos[1]))
	_mark_dirty()


def set_preview_state(polylines=None, hud_text="", hud_pos=None, color=None):
	st = get_overlay_state()
	st["visible"] = True
	st["preview_polylines"] = [
		[(float(p[0]), float(p[1]), float(p[2])) for p in line]
		for line in (polylines or [])
		if len(line) >= 2
	]
	if color is not None and len(color) >= 4:
		st["preview_color"] = tuple(float(c) for c in color[:4])
	st["hud_text"] = str(hud_text or "")
	if hud_pos is not None:
		st["hud_pos"] = (float(hud_pos[0]), float(hud_pos[1]))
	_mark_dirty()


def set_xray_curves(curves_pts, enabled=True, show_cvs=True, distance_fade=True, color=None):
	st = get_overlay_state()
	st["visible"] = True
	st["xray_enabled"] = bool(enabled)
	st["xray_curves"] = [
		[(float(p[0]), float(p[1]), float(p[2])) for p in line]
		for line in (curves_pts or [])
		if len(line) >= 2
	]
	st["xray_show_cvs"] = bool(show_cvs)
	st["xray_distance_fade"] = bool(distance_fade)
	if color is not None and len(color) >= 4:
		st["xray_color"] = tuple(float(c) for c in color[:4])
	_mark_dirty()


def clear_overlay_state(clear_xray=False):
	st = get_overlay_state()
	st["brush_visible"] = False
	st["resizing"] = False
	st["hit_points"] = []
	st["hit_weights"] = []
	st["preview_polylines"] = []
	st["hud_text"] = ""
	if clear_xray:
		st["xray_enabled"] = False
		st["xray_curves"] = []
	_mark_dirty()


class ZionHairCardOverlayNode(omui.MPxLocatorNode):
	drawDbClassification = DRAW_DB_CLASSIFICATION
	drawRegistrantId = DRAW_REGISTRANT_ID

	@staticmethod
	def creator():
		return ZionHairCardOverlayNode()

	@staticmethod
	def initialize():
		return

	def isBounded(self):
		return False


class _OverlayDrawData(om.MUserData):
	def __init__(self):
		super().__init__(False)
		self.snapshot = _default_state()
		self.camera_pos = None


def _blend_color(c0, c1, t):
	t_c = max(0.0, min(1.0, float(t)))
	return om.MColor((
		c0[0] + (c1[0] - c0[0]) * t_c,
		c0[1] + (c1[1] - c0[1]) * t_c,
		c0[2] + (c1[2] - c0[2]) * t_c,
		c0[3] + (c1[3] - c0[3]) * t_c,
	))


class ZionHairCardOverlayDrawOverride(omr.MPxDrawOverride):
	def __init__(self, obj):
		super().__init__(obj, ZionHairCardOverlayDrawOverride.draw)

	@staticmethod
	def creator(obj):
		return ZionHairCardOverlayDrawOverride(obj)

	def supportedDrawAPIs(self):
		return int(omr.MRenderer.kAllDevices)

	def hasUIDrawables(self):
		return True

	def prepareForDraw(self, obj_path, camera_path, frame_context, old_data):
		data = old_data if isinstance(old_data, _OverlayDrawData) else _OverlayDrawData()
		st = get_overlay_state()
		snap = dict(st)
		snap["hit_points"] = list(st["hit_points"])
		snap["hit_weights"] = list(st["hit_weights"])
		snap["xray_curves"] = list(st["xray_curves"])
		snap["preview_polylines"] = list(st["preview_polylines"])
		data.snapshot = snap

		cam_pos = None
		try:
			if camera_path and camera_path.isValid():
				t_mat = camera_path.inclusiveMatrix()
				cam_pos = (float(t_mat[12]), float(t_mat[13]), float(t_mat[14]))
		except Exception:
			cam_pos = None
		data.camera_pos = cam_pos
		return data

	def addUIDrawables(self, obj_path, draw_manager, frame_context, data):
		if not isinstance(data, _OverlayDrawData):
			return
		st = data.snapshot
		if not st.get("visible", True):
			return

		has_anything = (
			st.get("brush_visible")
			or st.get("hit_points")
			or (st.get("xray_enabled") and st.get("xray_curves"))
			or st.get("preview_polylines")
			or st.get("hud_text")
		)
		if not has_anything:
			return

		draw_manager.beginDrawable(omr.MUIDrawManager.kNonSelectable)
		set_depth = getattr(draw_manager, "setDepthTestEnabled", None)
		if callable(set_depth):
			try:
				set_depth(False)
			except Exception:
				pass
		try:
			draw_manager.setDepthPriority(omr.MRenderItem.sSelectionDepthPriority)
		except Exception:
			pass

		# 1. X-Ray 曲线与 CV 置顶（支持相机距离渐暗）
		if st.get("xray_enabled") and st.get("xray_curves"):
			curves = st["xray_curves"]
			base_col = st["xray_color"]
			cv_col = st["xray_cv_color"]
			cam = data.camera_pos
			use_fade = bool(st.get("xray_distance_fade") and cam is not None)
			d_min_val = float(st.get("xray_dist_min", 0.35))

			dists = []
			if use_fade:
				for line in curves:
					mid = line[len(line) // 2]
					d = math.sqrt((mid[0] - cam[0]) ** 2 + (mid[1] - cam[1]) ** 2 + (mid[2] - cam[2]) ** 2)
					dists.append(d)
				near_d = min(dists) if dists else 0.0
				far_d = max(dists) if dists else 1.0
				span_d = max(1e-4, far_d - near_d)
			else:
				near_d, span_d = 0.0, 1.0

			draw_manager.setLineWidth(float(st.get("xray_line_width", 1.6)))
			for idx, line in enumerate(curves):
				if use_fade:
					fac = 1.0 - ((dists[idx] - near_d) / span_d) * (1.0 - d_min_val)
				else:
					fac = 1.0
				draw_manager.setColor(om.MColor((base_col[0] * fac, base_col[1] * fac, base_col[2] * fac, base_col[3])))
				pts_arr = om.MPointArray([om.MPoint(p[0], p[1], p[2]) for p in line])
				draw_manager.lineStrip(pts_arr, False)
				if st.get("xray_show_cvs"):
					draw_manager.setPointSize(4.5)
					draw_manager.setColor(om.MColor((cv_col[0] * fac, cv_col[1] * fac, cv_col[2] * fac, cv_col[3])))
					for p in line:
						draw_manager.point(om.MPoint(p[0], p[1], p[2]))

		# 2. 实时预览线（直绘曲线轨迹 / 扭转参考线）
		if st.get("preview_polylines"):
			draw_manager.setLineWidth(float(st.get("preview_line_width", 2.2)))
			draw_manager.setColor(om.MColor(st["preview_color"]))
			for line in st["preview_polylines"]:
				pts_arr = om.MPointArray([om.MPoint(p[0], p[1], p[2]) for p in line])
				draw_manager.lineStrip(pts_arr, False)

		# 3. 命中 CV 点按衰减权重着色
		if st.get("hit_points"):
			draw_manager.setPointSize(float(st.get("point_size", 7.0)))
			c_lo = st["hit_color_low"]
			c_hi = st["hit_color_high"]
			weights = st["hit_weights"]
			for i, pt in enumerate(st["hit_points"]):
				w = weights[i] if i < len(weights) else 1.0
				draw_manager.setColor(_blend_color(c_lo, c_hi, w))
				draw_manager.point(om.MPoint(pt[0], pt[1], pt[2]))

		# 4. 2D 屏幕空间笔刷圆环
		if st.get("brush_visible"):
			cx, cy = st["screen_center"]
			r_px = float(st["radius_px"])
			col = st["brush_resize_color"] if st.get("resizing") else st["brush_color"]
			draw_manager.setColor(om.MColor(col))
			draw_manager.setLineWidth(2.0 if st.get("resizing") else 1.5)
			try:
				draw_manager.circle2d(om.MPoint(cx, cy, 0.0), r_px, False)
				draw_manager.setPointSize(3.5)
				draw_manager.point2d(om.MPoint(cx, cy, 0.0))
			except Exception:
				pass

		# 5. 2D 实时数值 HUD 提示
		if st.get("hud_text"):
			hx, hy = st["hud_pos"]
			draw_manager.setColor(om.MColor((0.96, 0.98, 1.0, 1.0)))
			try:
				draw_manager.setFontSize(13)
				draw_manager.text2d(om.MPoint(hx, hy, 0.0), st["hud_text"])
			except Exception:
				pass

		draw_manager.endDrawable()

	@staticmethod
	def draw(context, data):
		return


def initializePlugin(plugin_obj):
	fn = om.MFnPlugin(plugin_obj, PLUGIN_VENDOR, PLUGIN_VERSION, "Any")
	fn.registerNode(
		NODE_TYPE_NAME,
		NODE_TYPE_ID,
		ZionHairCardOverlayNode.creator,
		ZionHairCardOverlayNode.initialize,
		om.MPxNode.kLocatorNode,
		DRAW_DB_CLASSIFICATION,
	)
	omr.MDrawRegistry.registerDrawOverrideCreator(
		DRAW_DB_CLASSIFICATION,
		DRAW_REGISTRANT_ID,
		ZionHairCardOverlayDrawOverride.creator,
	)


def uninitializePlugin(plugin_obj):
	fn = om.MFnPlugin(plugin_obj)
	try:
		omr.MDrawRegistry.deregisterDrawOverrideCreator(
			DRAW_DB_CLASSIFICATION,
			DRAW_REGISTRANT_ID,
		)
	except Exception:
		pass
	try:
		fn.deregisterNode(NODE_TYPE_ID)
	except Exception:
		pass
