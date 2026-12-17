# -*- coding: utf-8 -*-
"""
Zion 插片毛发视口交互式笔刷 Context 插件（纯 Python OpenMaya 2.0，零 C++ 编译）。

保持纯 Python 以兼容 Maya 2022–2027 的 MPxSelectionContext 回调与 PySide 事件过滤机制。
注册三大视口工具上下文命令：
1. ZionHCPlaceCtxCmd      — 头皮表面直绘/放置新发片曲线（自动吸附 + 重采样 + 实时预览轨迹）
2. ZionHCSculptCtxCmd     — 软选择曲线雕刻笔刷（B 键拖拽调半径 + 锁弧长 + 头皮防穿插 + 冻结首尾 CV + 原地热更新）
3. ZionHCTwistWidthCtxCmd — 视口交互式拖拽调节扭转角 / Shift 调宽度 / Ctrl 调发梢扭转（原地热更新）
"""

import builtins
import os
import sys

import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui
import maya.cmds as cmds
import numpy as np

# Maya loadPlugin() 通过 exec() 加载脚本插件时不注入 __file__，需安全回退解析路径
def _resolve_plugin_dir():
	raw_file = globals().get("__file__")
	if raw_file:
		return os.path.dirname(os.path.abspath(raw_file))
	try:
		mod_root = cmds.getModulePath(moduleName="ZionTools")
		if mod_root:
			cand = os.path.join(mod_root, "plugins")
			if os.path.isdir(cand):
				return os.path.normpath(cand)
	except Exception:
		pass
	for p in sys.path:
		if p and os.path.isfile(os.path.join(p, "ZionHairCardContexts.py")):
			return os.path.normpath(p)
	return os.getcwd()


_PLUGIN_DIR = _resolve_plugin_dir()
_SCRIPTS_DIR = os.path.normpath(os.path.join(_PLUGIN_DIR, "..", "scripts"))
if os.path.isdir(_SCRIPTS_DIR) and _SCRIPTS_DIR not in sys.path:
	sys.path.insert(0, _SCRIPTS_DIR)

try:
	from PySide6 import QtCore, QtWidgets
	from shiboken6 import wrapInstance
except ImportError:
	try:
		from PySide2 import QtCore, QtWidgets
		from shiboken2 import wrapInstance
	except ImportError:
		QtCore = None
		QtWidgets = None
		wrapInstance = None

from Modeling import ZionHairCardCore as core
from Modeling import ZionHairCardMaya as mayaio

PLUGIN_VENDOR = "BlackBlade Studio / ZionTools"
PLUGIN_VERSION = "1.3.0"

PLACE_CTX_CMD = "ZionHCPlaceCtxCmd"
SCULPT_CTX_CMD = "ZionHCSculptCtxCmd"
TWIST_CTX_CMD = "ZionHCTwistWidthCtxCmd"

PLACE_CTX_NAME = "ZionHC_PlaceContext"
SCULPT_CTX_NAME = "ZionHC_SculptContext"
TWIST_CTX_NAME = "ZionHC_TwistWidthContext"

_CTX_STORE_ATTR = "_ZION_HC_INTERACTIVE_CTX_STORE"
_QT_OBJ_BASE = QtCore.QObject if QtCore is not None else object


def maya_useNewAPI():
	pass


def _overlay_mod():
	"""获取已加载的 ZionHairCardOverlay 模块（若未加载返回 None）。"""
	mod = sys.modules.get("ZionHairCardOverlay")
	if mod is not None:
		return mod
	if _PLUGIN_DIR not in sys.path:
		sys.path.insert(0, _PLUGIN_DIR)
	try:
		import ZionHairCardOverlay as ov
		return ov
	except Exception:
		return None


def get_ctx_config():
	"""读取共享交互上下文会话配置（供主 UI 与 Context 双向同步）。"""
	store = getattr(builtins, _CTX_STORE_ATTR, None)
	if store is None:
		store = {
			"layer_name": "Base_Dense",
			"layer_config": None,
			"uv_slots": [],
			"scalp_mesh": None,
			"proxy_mesh": None,
			"proxy_normal_blend": 0.0,
			"radius_px": 70.0,
			"strength": 1.0,
			"lock_length": True,
			"backstop": True,
			"collide_offset_cm": 0.15,
			"freeze_root_count": 1,
			"freeze_tip_count": 0,
			"place_num_cvs": 6,
			"on_change_callback": None,
		}
		setattr(builtins, _CTX_STORE_ATTR, store)
	return store


def configure_ctx_session(**kwargs):
	cfg = get_ctx_config()
	for k, v in kwargs.items():
		if k in cfg:
			cfg[k] = v
	return cfg


def _get_active_layer_config():
	cfg = get_ctx_config()
	lname = cfg.get("layer_name") or ""
	layers = mayaio.list_scene_layers()
	target = next((l for l in layers if l["config"].name == lname), None)
	if target is None and layers:
		target = layers[0]
		cfg["layer_name"] = target["config"].name
	if target is not None:
		return target, target["config"]
	return None, cfg.get("layer_config")


def _active_view():
	try:
		return omui.M3dView.active3dView()
	except Exception:
		return None


def _raycast_scalp(view, screen_x, screen_y, scalp_mesh, offset_cm=0.15):
	"""从视口屏幕坐标向头皮网格发射射线求交，沿法线外推 offset_cm。"""
	if view is None or not scalp_mesh or not cmds.objExists(scalp_mesh):
		return None
	try:
		ray_src, ray_dir = view.viewToWorld(int(round(screen_x)), int(round(screen_y)))
		fn_mesh, _ = mayaio._get_mesh_fn(scalp_mesh)
		hit = fn_mesh.closestIntersection(
			om.MFloatPoint(ray_src.x, ray_src.y, ray_src.z),
			om.MFloatVector(ray_dir.x, ray_dir.y, ray_dir.z),
			om.MSpace.kWorld,
			10000.0,
			False,
		)
		if hit is None:
			return None
		hit_pt = hit[0]
		if hit_pt is None or (hit_pt.x == 0.0 and hit_pt.y == 0.0 and hit_pt.z == 0.0 and hit[1] == 0.0):
			return None
		mp = om.MPoint(hit_pt.x, hit_pt.y, hit_pt.z)
		cn, _ = fn_mesh.getClosestNormal(mp, om.MSpace.kWorld)
		cn_v = om.MVector(cn.x, cn.y, cn.z)
		if cn_v.length() > 1e-6:
			cn_v.normalize()
		out_p = mp + cn_v * float(offset_cm)
		return (float(out_p.x), float(out_p.y), float(out_p.z))
	except Exception:
		return None


def _viewport_widget_and_dpr(view):
	if view is None or QtWidgets is None or wrapInstance is None:
		return None, 1.0
	try:
		ptr = view.widget()
		if not ptr:
			return None, 1.0
		w = wrapInstance(int(ptr), QtWidgets.QWidget)
		dpr = float(w.devicePixelRatioF()) if hasattr(w, "devicePixelRatioF") else 1.0
		return w, dpr
	except Exception:
		return None, 1.0


def _world_delta_from_screen_drag(view, ref_world_pt, x0, y0, x1, y1):
	"""将屏幕拖动 (x0,y0)->(x1,y1) 投影到过 ref_world_pt 且平行相机成像面的 3D 位移向量。"""
	if view is None:
		return np.zeros((3,), dtype=np.float64)
	try:
		cam_dag = view.getCamera()
		cam_mat = cam_dag.inclusiveMatrix()
		cam_fwd = om.MVector(-cam_mat[8], -cam_mat[9], -cam_mat[10]).normal()
		plane_p = om.MPoint(float(ref_world_pt[0]), float(ref_world_pt[1]), float(ref_world_pt[2]))

		def _ray_plane(sx, sy):
			src, d = view.viewToWorld(int(round(sx)), int(round(sy)))
			denom = float(d * cam_fwd)
			if abs(denom) < 1e-6:
				return plane_p
			t = float((plane_p - src) * cam_fwd) / denom
			return src + d * t

		p0 = _ray_plane(x0, y0)
		p1 = _ray_plane(x1, y1)
		dv = p1 - p0
		return np.array([float(dv.x), float(dv.y), float(dv.z)], dtype=np.float64)
	except Exception:
		return np.zeros((3,), dtype=np.float64)


# ---------------------------------------------------------------------------
# 1. 头皮直绘 / 放置发片 Context (ZionHCPlaceContext)
# ---------------------------------------------------------------------------

class ZionHCPlaceContext(omui.MPxSelectionContext):
	def __init__(self):
		super().__init__()
		self.setTitleString("Zion 放置/直绘发片曲线")
		try:
			self.setCursor(omui.MCursor.kCrossHairCursor)
		except Exception:
			pass
		self._stroke_pts = []
		self._dragging = False

	def toolOnSetup(self, event):
		super().toolOnSetup(event)
		self.setHelpString("在已绑定的头皮模型上按住左键拖动即可直接绘制新发片曲线")
		ov = _overlay_mod()
		if ov is not None:
			ov.ensure_overlay_node()

	def toolOffCleanup(self):
		self._stroke_pts = []
		self._dragging = False
		ov = _overlay_mod()
		if ov is not None:
			ov.clear_overlay_state(clear_xray=False)
		super().toolOffCleanup()

	def doPress(self, event, *_args):
		cfg = get_ctx_config()
		scalp = cfg.get("scalp_mesh")
		if not scalp or not cmds.objExists(scalp):
			cmds.warning("[ZionHairCard] 请先在面板顶部拾取头皮模型再使用直绘放置工具。")
			return
		x, y = event.position
		hit = _raycast_scalp(_active_view(), x, y, scalp, offset_cm=cfg.get("collide_offset_cm", 0.15))
		if hit is None:
			return
		self._dragging = True
		self._stroke_pts = [hit]
		ov = _overlay_mod()
		if ov is not None:
			ov.set_preview_state(polylines=[self._stroke_pts], hud_text="直绘发片中...", hud_pos=(x + 16, y + 16))

	def doDrag(self, event, *_args):
		if not self._dragging:
			return
		cfg = get_ctx_config()
		x, y = event.position
		hit = _raycast_scalp(_active_view(), x, y, cfg.get("scalp_mesh"), offset_cm=cfg.get("collide_offset_cm", 0.15))
		if hit is None:
			return
		last = self._stroke_pts[-1]
		dist = ((hit[0] - last[0]) ** 2 + (hit[1] - last[1]) ** 2 + (hit[2] - last[2]) ** 2) ** 0.5
		if dist >= 0.12:
			self._stroke_pts.append(hit)
			ov = _overlay_mod()
			if ov is not None:
				ov.set_preview_state(
					polylines=[self._stroke_pts],
					hud_text=f"直绘采样点: {len(self._stroke_pts)}",
					hud_pos=(x + 16, y + 16),
				)

	def doRelease(self, event, *_args):
		if not self._dragging:
			return
		self._dragging = False
		raw_pts = list(self._stroke_pts)
		self._stroke_pts = []
		ov = _overlay_mod()
		if ov is not None:
			ov.clear_overlay_state(clear_xray=False)
		commit_placed_stroke_to_layer(raw_pts)


def commit_placed_stroke_to_layer(raw_world_pts):
	"""将采集到的头皮表面 3D 轨迹简化为光滑 NURBS 曲线并追加到当前发片层（支持无头测试直调）。"""
	cfg = get_ctx_config()
	cvs = core.simplify_and_resample_stroke(raw_world_pts, num_cvs=int(cfg.get("place_num_cvs", 6)))
	if cvs is None:
		return None

	layer_info, layer_cfg = _get_active_layer_config()
	if layer_cfg is None:
		layer_cfg = core.CardLayerConfig(name=cfg.get("layer_name") or "Base_Dense")

	cmds.undoInfo(openChunk=True)
	try:
		root = mayaio._ensure_group(mayaio.ROOT_GROUP_NAME)
		layer_grp = mayaio._ensure_group(layer_cfg.name, parent=root)
		curves_grp_name = f"{layer_cfg.name}_Curves"
		curves_grp = mayaio._get_layer_curves_group(layer_grp) or mayaio._ensure_group(curves_grp_name, parent=layer_grp)

		existing = cmds.listRelatives(curves_grp, children=True) or []
		pt_list = [(float(p[0]), float(p[1]), float(p[2])) for p in cvs]
		deg = 3 if len(pt_list) >= 4 else 1
		crv = cmds.curve(d=deg, p=pt_list, name=f"{layer_cfg.name}_draw_crv_{len(existing):04d}")
		crv = cmds.parent(crv, curves_grp)[0]
		crv = (cmds.ls(crv, long=True) or [crv])[0]
		cmds.setAttr(f"{curves_grp}.visibility", True)

		mayaio.build_or_rebuild_layer(
			layer_cfg,
			cfg.get("uv_slots") or [],
			strands=None,
			scalp_mesh=cfg.get("scalp_mesh"),
			proxy_mesh=cfg.get("proxy_mesh"),
			proxy_normal_blend=float(cfg.get("proxy_normal_blend", 0.0)),
		)
		cmds.select(crv, replace=True)
	finally:
		cmds.undoInfo(closeChunk=True)

	cb = cfg.get("on_change_callback")
	if callable(cb):
		try:
			cb(f"已在头皮上直绘新增发片曲线: {crv.rsplit('|', 1)[-1]}")
		except Exception:
			pass
	return crv


class ZionHCPlaceCtxCmd(omui.MPxContextCommand):
	def makeObj(self):
		return ZionHCPlaceContext()

	@staticmethod
	def creator():
		return ZionHCPlaceCtxCmd()


# ---------------------------------------------------------------------------
# 2. 软选择曲线雕刻笔刷 Context (ZionHCSculptContext + B 键调径)
# ---------------------------------------------------------------------------

class _SculptViewportFilter(_QT_OBJ_BASE):
	"""Qt 事件过滤器：在雕刻 Context 激活时支持按住 B 键左右拖拽实时调笔刷半径，以及悬停高亮。"""

	def __init__(self, owner_ctx, parent=None):
		if QtCore is not None:
			super().__init__(parent)
		self._ctx = owner_ctx
		self._b_held = False
		self._b_dragging = False
		self._b_start_x = 0.0
		self._b_start_radius = 70.0
		self._b_lock_pos = (0.0, 0.0)

	def _is_sculpt_active(self):
		try:
			return cmds.currentCtx() == SCULPT_CTX_NAME
		except Exception:
			return False

	def eventFilter(self, obj, event):
		if QtCore is None or not self._is_sculpt_active():
			return False
		et = event.type()
		if et in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress) and event.key() == QtCore.Qt.Key_B:
			if not self._b_held:
				self._b_held = True
				self._b_dragging = False
				self._b_start_radius = float(get_ctx_config().get("radius_px", 70.0))
			return True
		if et == QtCore.QEvent.KeyRelease and event.key() == QtCore.Qt.Key_B:
			if hasattr(event, "isAutoRepeat") and event.isAutoRepeat():
				return True
			self._b_held = False
			self._b_dragging = False
			self._ctx.update_hover_overlay(*self._b_lock_pos, resizing=False)
			return True

		if self._b_held and et in (
			QtCore.QEvent.MouseButtonPress,
			QtCore.QEvent.MouseMove,
			QtCore.QEvent.MouseButtonRelease,
		):
			view = _active_view()
			w, dpr = _viewport_widget_and_dpr(view)
			if w is None:
				return False
			try:
				gpos = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
				lpos = w.mapFromGlobal(gpos)
				sx = float(lpos.x()) * dpr
				sy = (float(w.height()) - float(lpos.y()) - 1.0) * dpr
			except Exception:
				return False

			if et == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
				self._b_dragging = True
				self._b_start_x = sx
				self._b_start_radius = float(get_ctx_config().get("radius_px", 70.0))
				self._b_lock_pos = (sx, sy)
				self._ctx.update_hover_overlay(sx, sy, resizing=True)
				return True
			if et == QtCore.QEvent.MouseMove and self._b_dragging:
				new_r = max(10.0, min(400.0, self._b_start_radius + (sx - self._b_start_x) * 0.65))
				get_ctx_config()["radius_px"] = new_r
				self._ctx.update_hover_overlay(self._b_lock_pos[0], self._b_lock_pos[1], resizing=True)
				return True
			if et == QtCore.QEvent.MouseButtonRelease and self._b_dragging:
				self._b_dragging = False
				self._ctx.update_hover_overlay(sx, sy, resizing=False)
				return True

		# 普通悬停移动更新笔刷圈和命中点预览
		if (not self._b_held) and et == QtCore.QEvent.MouseMove and not self._ctx.is_dragging:
			view = _active_view()
			w, dpr = _viewport_widget_and_dpr(view)
			if w is not None and obj is w:
				try:
					lpos = event.position() if hasattr(event, "position") else event.pos()
					sx = float(lpos.x()) * dpr
					sy = (float(w.height()) - float(lpos.y()) - 1.0) * dpr
					self._b_lock_pos = (sx, sy)
					self._ctx.update_hover_overlay(sx, sy, resizing=False)
				except Exception:
					pass
		return False


class ZionHCSculptContext(omui.MPxSelectionContext):
	def __init__(self):
		super().__init__()
		self.setTitleString("Zion 发片曲线雕刻笔刷")
		try:
			self.setCursor(omui.MCursor.kCrossHairCursor)
		except Exception:
			pass
		self.is_dragging = False
		self._qt_filter = None
		self._drag_last_xy = (0.0, 0.0)
		self._drag_ref_world = None
		self._stroke_layer_name = ""
		self._stroke_layer_cfg = None
		self._stroke_curves = []
		self._stroke_seg_lens = []
		self._undo_open = False

	def _install_qt_filter(self):
		if QtWidgets is None:
			return
		self._remove_qt_filter()
		app = QtWidgets.QApplication.instance()
		if app is None:
			return
		self._qt_filter = _SculptViewportFilter(self, app)
		app.installEventFilter(self._qt_filter)
		view = _active_view()
		w, _ = _viewport_widget_and_dpr(view)
		if w is not None:
			try:
				w.setMouseTracking(True)
			except Exception:
				pass

	def _remove_qt_filter(self):
		if QtWidgets is None or self._qt_filter is None:
			return
		app = QtWidgets.QApplication.instance()
		if app is not None:
			try:
				app.removeEventFilter(self._qt_filter)
			except Exception:
				pass
		self._qt_filter = None

	def toolOnSetup(self, event):
		super().toolOnSetup(event)
		self.setHelpString("左键拖拽雕刻当前层发片曲线 | 按住 B + 左键左右拖拽实时调笔刷半径")
		ov = _overlay_mod()
		if ov is not None:
			ov.ensure_overlay_node()
		self._install_qt_filter()

	def toolOffCleanup(self):
		self._remove_qt_filter()
		self._close_undo_if_open()
		self.is_dragging = False
		ov = _overlay_mod()
		if ov is not None:
			ov.clear_overlay_state(clear_xray=False)
		super().toolOffCleanup()

	def _close_undo_if_open(self):
		if self._undo_open:
			try:
				cmds.undoInfo(closeChunk=True)
			except Exception:
				pass
			self._undo_open = False

	def _sample_active_curves_screen(self, view):
		layer_info, layer_cfg = _get_active_layer_config()
		if layer_info is None or layer_cfg is None:
			return None, None, []
		cgrp = mayaio._get_layer_curves_group(layer_info["group"])
		all_crvs = cmds.listRelatives(cgrp, children=True, fullPath=True) or [] if cgrp else []
		out = []
		for c_idx, crv in enumerate(all_crvs):
			try:
				dag = mayaio._get_dag_path(crv)
				if dag.node().hasFn(om.MFn.kTransform):
					dag.extendToShape()
				fn_c = om.MFnNurbsCurve(dag)
				cvs = fn_c.cvPositions(om.MSpace.kWorld)
				w_pts = np.array([[p.x, p.y, p.z] for p in cvs], dtype=np.float64)
				s_pts = np.empty((len(w_pts), 2), dtype=np.float64)
				for k, p in enumerate(cvs):
					vx, vy, _ = view.worldToView(p)
					s_pts[k] = (float(vx), float(vy))
				out.append((c_idx, crv, w_pts, s_pts))
			except Exception:
				continue
		return layer_info, layer_cfg, out

	def update_hover_overlay(self, sx, sy, resizing=False):
		ov = _overlay_mod()
		view = _active_view()
		if ov is None or view is None:
			return
		cfg = get_ctx_config()
		r_px = float(cfg.get("radius_px", 70.0))
		fr = int(cfg.get("freeze_root_count", 1))
		ft = int(cfg.get("freeze_tip_count", 0))
		_, _, sampled = self._sample_active_curves_screen(view)
		hit_pts = []
		hit_w = []
		for _, _, w_pts, s_pts in sampled:
			ws = core.compute_sculpt_brush_weights(s_pts, (sx, sy), r_px, freeze_root_count=fr, freeze_tip_count=ft)
			for k, w in enumerate(ws):
				if w > 1e-4:
					hit_pts.append(w_pts[k])
					hit_w.append(float(w))
		hud = f"笔刷半径: {r_px:.0f} px" if resizing else ""
		ov.set_brush_state(
			visible=True,
			screen_center=(sx, sy),
			radius_px=r_px,
			hit_points=hit_pts,
			hit_weights=hit_w,
			resizing=resizing,
			hud_text=hud,
			hud_pos=(sx + r_px + 10.0, sy),
		)

	def doPress(self, event, *_args):
		view = _active_view()
		if view is None:
			return
		sx, sy = event.position
		layer_info, layer_cfg, sampled = self._sample_active_curves_screen(view)
		if layer_info is None or not sampled:
			return

		cfg = get_ctx_config()
		r_px = float(cfg.get("radius_px", 70.0))
		fr = int(cfg.get("freeze_root_count", 1))
		ft = int(cfg.get("freeze_tip_count", 0))

		# 找笔刷中心最近的命中 CV 作为相机平面深度参考
		best_ref = None
		best_w = -1.0
		seg_lens_map = {}
		for c_idx, crv, w_pts, s_pts in sampled:
			seg_lens_map[c_idx] = core.compute_curve_segment_lengths(w_pts)
			ws = core.compute_sculpt_brush_weights(s_pts, (sx, sy), r_px, freeze_root_count=fr, freeze_tip_count=ft)
			max_i = int(np.argmax(ws)) if len(ws) > 0 else -1
			if max_i >= 0 and float(ws[max_i]) > best_w and float(ws[max_i]) > 1e-4:
				best_w = float(ws[max_i])
				best_ref = w_pts[max_i]

		if best_ref is None:
			return

		self.is_dragging = True
		self._drag_last_xy = (float(sx), float(sy))
		self._drag_ref_world = best_ref.copy()
		self._stroke_layer_name = layer_cfg.name
		self._stroke_layer_cfg = layer_cfg
		self._stroke_curves = [(c_idx, crv) for c_idx, crv, _, _ in sampled]
		self._stroke_seg_lens = seg_lens_map
		cmds.undoInfo(openChunk=True)
		self._undo_open = True
		self.update_hover_overlay(sx, sy, resizing=False)

	def doDrag(self, event, *_args):
		if not self.is_dragging or self._drag_ref_world is None:
			return
		view = _active_view()
		if view is None:
			return
		sx, sy = float(event.position[0]), float(event.position[1])
		lx, ly = self._drag_last_xy
		if abs(sx - lx) < 0.5 and abs(sy - ly) < 0.5:
			return

		delta_w = _world_delta_from_screen_drag(view, self._drag_ref_world, lx, ly, sx, sy)
		self._drag_last_xy = (sx, sy)
		self._drag_ref_world = self._drag_ref_world + delta_w

		cfg = get_ctx_config()
		r_px = float(cfg.get("radius_px", 70.0))
		strength = float(cfg.get("strength", 1.0))
		fr = int(cfg.get("freeze_root_count", 1))
		ft = int(cfg.get("freeze_tip_count", 0))
		lock_len = bool(cfg.get("lock_length", True))
		backstop = bool(cfg.get("backstop", True))
		offset_cm = float(cfg.get("collide_offset_cm", 0.15))
		scalp = cfg.get("scalp_mesh")

		_, _, sampled = self._sample_active_curves_screen(view)
		dirty_indices = []
		hit_pts = []
		hit_w = []

		for c_idx, crv, w_pts, s_pts in sampled:
			new_pts, ws, touched = core.apply_sculpt_brush_stroke(
				w_pts,
				s_pts,
				(sx, sy),
				r_px,
				delta_w,
				strength=strength,
				freeze_root_count=fr,
				freeze_tip_count=ft,
				lock_length=lock_len,
				target_seg_lengths=self._stroke_seg_lens.get(c_idx),
			)
			if not touched:
				continue
			if backstop and scalp and cmds.objExists(scalp):
				new_pts = mayaio._apply_scalp_collision_to_points(
					new_pts,
					scalp,
					offset_cm=offset_cm,
					pin_root=(fr > 0),
				)
			dag = mayaio._get_dag_path(crv)
			if dag.node().hasFn(om.MFn.kTransform):
				dag.extendToShape()
			fn_c = om.MFnNurbsCurve(dag)
			fn_c.setCVPositions(om.MPointArray([om.MPoint(float(p[0]), float(p[1]), float(p[2])) for p in new_pts]), om.MSpace.kWorld)
			fn_c.updateCurve()
			dirty_indices.append(c_idx)
			for k, w in enumerate(ws):
				if w > 1e-4:
					hit_pts.append(new_pts[k])
					hit_w.append(float(w))

		if dirty_indices:
			mayaio.update_cards_inplace(
				self._stroke_layer_name,
				dirty_indices,
				self._stroke_layer_cfg,
				cfg.get("uv_slots") or [],
				scalp_mesh=scalp,
				proxy_mesh=cfg.get("proxy_mesh"),
				proxy_normal_blend=float(cfg.get("proxy_normal_blend", 0.0)),
				update_uv0=False,
			)

		ov = _overlay_mod()
		if ov is not None:
			ov.set_brush_state(
				visible=True,
				screen_center=(sx, sy),
				radius_px=r_px,
				hit_points=hit_pts,
				hit_weights=hit_w,
				resizing=False,
			)

	def doRelease(self, event, *_args):
		self.is_dragging = False
		self._close_undo_if_open()
		cb = get_ctx_config().get("on_change_callback")
		if callable(cb):
			try:
				cb("雕刻笔划已完成（Ctrl+Z 可整笔撤销）。")
			except Exception:
				pass


class ZionHCSculptCtxCmd(omui.MPxContextCommand):
	def makeObj(self):
		return ZionHCSculptContext()

	@staticmethod
	def creator():
		return ZionHCSculptCtxCmd()


# ---------------------------------------------------------------------------
# 3. 交互式扭转 / 宽度拖拽 Context (ZionHCTwistWidthContext)
# ---------------------------------------------------------------------------

class ZionHCTwistWidthContext(omui.MPxSelectionContext):
	def __init__(self):
		super().__init__()
		self.setTitleString("Zion 视口拖拽调扭转/宽度")
		self._dragging = False
		self._start_x = 0.0
		self._start_y = 0.0
		self._mode = "twist"  # "twist" | "width" | "twist_tip"
		self._targets = []
		self._undo_open = False

	def toolOnSetup(self, event):
		super().toolOnSetup(event)
		self.setHelpString("左右拖拽调单卡扭转 | Shift+拖拽调宽度倍率 | Ctrl+拖拽调发梢追加扭转")
		ov = _overlay_mod()
		if ov is not None:
			ov.ensure_overlay_node()

	def toolOffCleanup(self):
		if self._undo_open:
			try:
				cmds.undoInfo(closeChunk=True)
			except Exception:
				pass
			self._undo_open = False
		self._dragging = False
		ov = _overlay_mod()
		if ov is not None:
			ov.clear_overlay_state(clear_xray=False)
		super().toolOffCleanup()

	def doPress(self, event, *_args):
		resolved = mayaio.resolve_selected_cards_and_curves()
		if not resolved:
			cmds.warning("[ZionHairCard] 请先选中至少一条发片曲线或发片面，再拖拽调整扭转/宽度。")
			return
		sx, sy = event.position
		self._start_x = float(sx)
		self._start_y = float(sy)
		if event.isModifierShift():
			self._mode = "width"
		elif event.isModifierControl():
			self._mode = "twist_tip"
		else:
			self._mode = "twist"

		self._targets = []
		for batch in resolved:
			cfg_l = batch["layer"]["config"]
			items = []
			for c_idx, crv in zip(batch["card_indices"], batch["curves"]):
				ov_dict = mayaio.get_curve_card_override(crv)
				if not ov_dict.get("frozen"):
					items.append((c_idx, crv, dict(ov_dict)))
			if items:
				self._targets.append((cfg_l, items))
		if not self._targets:
			return
		self._dragging = True
		cmds.undoInfo(openChunk=True)
		self._undo_open = True

	def doDrag(self, event, *_args):
		if not self._dragging or not self._targets:
			return
		sx, sy = float(event.position[0]), float(event.position[1])
		dx = sx - self._start_x
		cfg = get_ctx_config()

		hud = ""
		for layer_cfg, items in self._targets:
			dirty = []
			for c_idx, crv, init_ov in items:
				new_ov = dict(init_ov)
				if self._mode == "width":
					new_w = max(0.1, min(4.0, float(init_ov["width_scale"]) * max(0.1, 1.0 + dx * 0.005)))
					new_ov["width_scale"] = round(new_w, 3)
					hud = f"单卡宽度倍率: {new_w:.2f}x"
				elif self._mode == "twist_tip":
					new_tt = max(-360.0, min(360.0, float(init_ov["twist_tip_offset_deg"]) + dx * 0.6))
					new_ov["twist_tip_offset_deg"] = round(new_tt, 1)
					hud = f"发梢追加扭转: {new_tt:+.1f}°"
				else:
					new_tw = max(-360.0, min(360.0, float(init_ov["twist_offset_deg"]) + dx * 0.6))
					new_ov["twist_offset_deg"] = round(new_tw, 1)
					hud = f"单卡扭转偏移: {new_tw:+.1f}°"
				mayaio.set_curve_card_override(crv, new_ov)
				dirty.append(c_idx)
			if dirty:
				mayaio.update_cards_inplace(
					layer_cfg.name,
					dirty,
					layer_cfg,
					cfg.get("uv_slots") or [],
					scalp_mesh=cfg.get("scalp_mesh"),
					proxy_mesh=cfg.get("proxy_mesh"),
					proxy_normal_blend=float(cfg.get("proxy_normal_blend", 0.0)),
					update_uv0=False,
				)

		ov = _overlay_mod()
		if ov is not None:
			ov.set_preview_state(polylines=[], hud_text=hud, hud_pos=(sx + 18.0, sy + 18.0))

	def doRelease(self, event, *_args):
		self._dragging = False
		if self._undo_open:
			try:
				cmds.undoInfo(closeChunk=True)
			except Exception:
				pass
			self._undo_open = False
		ov = _overlay_mod()
		if ov is not None:
			ov.clear_overlay_state(clear_xray=False)
		cb = get_ctx_config().get("on_change_callback")
		if callable(cb):
			try:
				cb(f"已完成交互式单卡调整 ({self._mode})。")
			except Exception:
				pass


class ZionHCTwistWidthCtxCmd(omui.MPxContextCommand):
	def makeObj(self):
		return ZionHCTwistWidthContext()

	@staticmethod
	def creator():
		return ZionHCTwistWidthCtxCmd()


def initializePlugin(plugin_obj):
	fn = om.MFnPlugin(plugin_obj, PLUGIN_VENDOR, PLUGIN_VERSION, "Any")
	fn.registerContextCommand(PLACE_CTX_CMD, ZionHCPlaceCtxCmd.creator)
	fn.registerContextCommand(SCULPT_CTX_CMD, ZionHCSculptCtxCmd.creator)
	fn.registerContextCommand(TWIST_CTX_CMD, ZionHCTwistWidthCtxCmd.creator)


def uninitializePlugin(plugin_obj):
	fn = om.MFnPlugin(plugin_obj)
	for cmd_name in (PLACE_CTX_CMD, SCULPT_CTX_CMD, TWIST_CTX_CMD):
		try:
			fn.deregisterContextCommand(cmd_name)
		except Exception:
			pass
