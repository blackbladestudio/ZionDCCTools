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
			"sculpt_mode": "sculpt",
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
	# 新图层还没有场景节点，不得把第一笔追加到已有层。
	if not lname and layers:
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


def _view_ray(view, x, y):
	# M3dView 使用两个输出参数；返回值是视口自身。
	source, direction = om.MPoint(), om.MVector()
	view.viewToWorld(int(round(x)), int(round(y)), source, direction)
	return source, direction


def _raycast_scalp(view, screen_x, screen_y, scalp_mesh, offset_cm=0.15):
	"""从视口屏幕坐标向头皮网格发射射线求交，沿法线外推 offset_cm。"""
	if view is None or not scalp_mesh or not cmds.objExists(scalp_mesh):
		return None
	try:
		ray_src, ray_dir = _view_ray(view, screen_x, screen_y)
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
			src, d = _view_ray(view, sx, sy)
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
	if layer_info and layer_info["preserve_mesh"]:
		raise RuntimeError("保真层无法直接追加发片，请新建图层。")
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


class _BrushIndex:
	"""缓存世界 CV；按屏幕网格查找候选，鼠标移动只处理笔刷圆内的导线。"""

	_TILE = 64

	def __init__(self):
		self.callbacks = []
		self.clear()

	def clear(self):
		for callback in self.callbacks:
			try:
				om.MMessage.removeCallback(callback)
			except RuntimeError:
				pass  # Maya 会随已删除的节点清理部分回调。
		self.callbacks.clear()
		self.layer = None
		self.guides = []
		self._shapes = {}
		self._world = {}
		self._screen = {}
		self._tiles = {}
		self._membership = {}
		self._overrides = {}
		self._dirty = set()
		self._camera = None
		self._invalid = True

	def _invalidate(self, *_):
		self._invalid = True

	def _attribute_changed(self, msg, plug, other, index):
		if not msg & (om.MNodeMessage.kAttributeSet | om.MNodeMessage.kConnectionMade |
					  om.MNodeMessage.kConnectionBroken | om.MNodeMessage.kAttributeRemoved):
			return
		if index is None:
			self._invalidate()
		else:
			self._dirty.add(index)
			self._overrides.pop(index, None)

	def _shape_changed(self, node, plug, index):
		# Maya 的 xform -ws 写 CV 时有时只将 create 标脏。
		self._dirty.add(index)

	def _build(self):
		self.clear()
		layer, cfg = _get_active_layer_config()
		if not layer or not cfg or layer["preserve_mesh"]:
			return
		group = mayaio._get_layer_curves_group(layer["group"])
		if not group:
			return
		self.layer = layer
		self.guides = mayaio.ordered_layer_guides(group, layer["mesh"])
		for event in ("Undo", "Redo", "NameChanged", "PreFileNewOrOpened", "timeChanged",
					  "displayLayerVisibilityChanged", "displayLayerChange"):
			self.callbacks.append(om.MEventMessage.addEventCallback(event, self._invalidate))
		self.callbacks.append(om.MDagMessage.addAllDagChangesCallback(self._invalidate))
		ancestor = mayaio._get_dag_path(group)
		while ancestor.length():
			self.callbacks.append(om.MNodeMessage.addAttributeChangedCallback(
				ancestor.node(), self._attribute_changed))
			ancestor.pop()
		for idx, curve in enumerate(self.guides):
			dag = mayaio._get_dag_path(curve)
			self.callbacks.append(om.MNodeMessage.addAttributeChangedCallback(
				dag.node(), self._attribute_changed, idx))
			fn = om.MFnDagNode(dag)
			for k in range(fn.childCount()):
				shape = fn.child(k)
				if shape.hasFn(om.MFn.kNurbsCurve) and not om.MFnDagNode(shape).isIntermediateObject:
					dag.push(shape)
					self._shapes[idx] = dag
					self.callbacks.append(om.MNodeMessage.addNodeDirtyPlugCallback(
						shape, self._shape_changed, idx))
					self._dirty.add(idx)
					break
		self._invalid = False

	def _read_world(self, idx):
		dag = self._shapes.get(idx)
		if not dag or not dag.isVisible() or dag.isTemplated():
			return None
		transform = om.MFnDependencyNode(dag.transform())
		if transform.hasAttribute("zionBundleDriver") and transform.findPlug("zionBundleDriver", False).isDestination:
			return None
		cvs = om.MFnNurbsCurve(dag).cvPositions(om.MSpace.kWorld)
		return np.array([(p.x, p.y, p.z) for p in cvs], dtype=np.float64)

	def _project(self, view, idx, points):
		for key in self._membership.pop(idx, ()):
			tile = self._tiles[key]
			del tile[idx]
			if not tile:
				del self._tiles[key]
		if points is None:
			self._world.pop(idx, None)
			self._screen.pop(idx, None)
			return
		self._world[idx] = points
		screen = self._screen[idx] = np.full((len(points), 2), np.inf)
		keys = self._membership[idx] = set()
		for k, p in enumerate(points):
			x, y, visible = view.worldToView(om.MPoint(*p))
			if visible:
				screen[k] = x, y
				key = x // self._TILE, y // self._TILE
				keys.add(key)
				self._tiles.setdefault(key, {}).setdefault(idx, []).append((x, y))

		if get_ctx_config().get("sculpt_mode") == "trim":
			# 剪刀还要命中稀疏 CV 之间的段。只在此模式下补充途经的屏幕块。
			for a,b in zip(screen,screen[1:]):
				if not np.isfinite([a,b]).all():
					continue
				steps = int(np.ceil(np.max(np.abs(b-a)) / self._TILE * 2))
				for j in range(1,steps):
					x,y = a + (b-a)*(j/steps)
					key = int(x//self._TILE), int(y//self._TILE)
					keys.add(key)
					self._tiles.setdefault(key, {}).setdefault(idx, [])

	def _refresh(self, view):
		if self._invalid or self.layer["config"].name != get_ctx_config()["layer_name"]:
			self._build()
		if not self.layer:
			return
		camera = (tuple(view.modelViewMatrix()), tuple(view.projectionMatrix()), view.portWidth(), view.portHeight(), get_ctx_config().get("sculpt_mode") == "trim")
		dirty, self._dirty = self._dirty, set()
		if camera != self._camera:
			self._camera = camera
			for idx, pts in self._world.items():
				if idx not in dirty:
					self._project(view, idx, pts)
		for idx in dirty:
			self._project(view, idx, self._read_world(idx))

	def samples(self, view, center, radius):
		self._refresh(view)
		if not self.layer or self._invalid:
			return []
		sx, sy = center
		indices = set()
		trim = get_ctx_config().get("sculpt_mode") == "trim"
		if trim:
			radius += self._TILE * .5
		for tx in range(int((sx - radius) // self._TILE), int((sx + radius) // self._TILE) + 1):
			for ty in range(int((sy - radius) // self._TILE), int((sy + radius) // self._TILE) + 1):
				for idx, points in self._tiles.get((tx, ty), {}).items():
					if idx not in indices and (trim or any((x - sx)**2 + (y - sy)**2 < radius**2 for x, y in points)):
						indices.add(idx)
		out = []
		for idx in sorted(indices):
			curve = self.guides[idx]
			if idx not in self._overrides:
				self._overrides[idx] = mayaio.get_curve_card_override(curve)
			ov = self._overrides[idx]
			if not ov["frozen"]:
				out.append((idx, curve, self._world[idx], self._screen[idx], int(ov["lock_root"])))
		return out


_brush_index = _BrushIndex()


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
		self._stroke_seg_lens = {}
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
		_brush_index.clear()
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

	def update_hover_overlay(self, sx, sy, resizing=False):
		ov = _overlay_mod()
		view = _active_view()
		if ov is None or view is None:
			return
		cfg = get_ctx_config()
		r_px = float(cfg.get("radius_px", 70.0))
		fr = int(cfg.get("freeze_root_count", 1))
		ft = int(cfg.get("freeze_tip_count", 0))
		sampled = _brush_index.samples(view, (sx, sy), r_px)
		hit_pts = []
		hit_w = []
		selecting = cfg.get("sculpt_mode") == "select"
		for _, _, w_pts, s_pts, lock_root in sampled:
			if cfg.get("sculpt_mode") == "trim":
				cut = core.trim_at_cursor(w_pts, s_pts, (sx,sy), r_px, max(fr,lock_root)) if not ft else None
				if cut is not None:
					hit_pts.append(cut[-1])
					hit_w.append(1.)
				continue
			ws = core.compute_sculpt_brush_weights(s_pts, (sx, sy), r_px, freeze_root_count=0 if selecting else max(fr, lock_root),
												 freeze_tip_count=0 if selecting else ft)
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
		cfg = get_ctx_config()
		r_px = float(cfg.get("radius_px", 70.0))
		fr = int(cfg.get("freeze_root_count", 1))
		ft = int(cfg.get("freeze_tip_count", 0))

		sampled = _brush_index.samples(view, (sx, sy), r_px)
		if not _brush_index.layer:
			return
		if cfg.get("sculpt_mode") == "trim":
			if ft:
				cmds.warning("按位置剪发需要将冻结梢部点数设为 0。")
				return
			self._trimmed = set()
			self._stroke_layer_cfg = _brush_index.layer["config"]
			self.is_dragging = True
			self._drag_ref_world = None
			cmds.undoInfo(openChunk=True,chunkName="ZionTrimCards")
			self._undo_open = True
			self._trim(event,sampled)
			return
		if cfg.get("sculpt_mode") == "select":
			self.is_dragging = True
			self._drag_ref_world = None
			cmds.undoInfo(openChunk=True)
			self._undo_open = True
			self._paint_selection(event, sampled)
			return

		# 找笔刷中心最近的命中 CV 作为相机平面深度参考
		best_ref = None
		best_w = -1.0
		for _, _, w_pts, s_pts, lock_root in sampled:
			ws = core.compute_sculpt_brush_weights(s_pts, (sx, sy), r_px, freeze_root_count=max(fr, lock_root), freeze_tip_count=ft)
			max_i = int(np.argmax(ws)) if len(ws) > 0 else -1
			if max_i >= 0 and float(ws[max_i]) > best_w and float(ws[max_i]) > 1e-4:
				best_w = float(ws[max_i])
				best_ref = w_pts[max_i]

		if best_ref is None:
			return

		self.is_dragging = True
		self._drag_last_xy = (float(sx), float(sy))
		self._drag_ref_world = best_ref.copy()
		self._stroke_layer_cfg = _brush_index.layer["config"]
		self._stroke_layer_name = self._stroke_layer_cfg.name
		self._stroke_seg_lens = {}
		cmds.undoInfo(openChunk=True)
		self._undo_open = True
		self.update_hover_overlay(sx, sy, resizing=False)

	def _trim(self, event, sampled):
		layer = _brush_index.layer
		if not layer or layer["config"] is not self._stroke_layer_cfg:
			self.doRelease(event)
			return
		cfg = get_ctx_config()
		dirty = []
		try:
			for idx, guide, pts, screen, locked in sampled:
				if idx in self._trimmed:
					continue
				pinned = max(1,locked,cfg.get("freeze_root_count",1))
				new = core.trim_at_cursor(pts, screen, event.position, cfg["radius_px"], pinned)
				if new is None:
					continue
				to_ui = om.MDistance.internalToUI(1.)
				for k in range(pinned,len(new)):
					cmds.xform(f"{guide}.cv[{k}]",ws=True,t=(new[k]*to_ui).tolist())
				self._trimmed.add(idx)
				dirty.append(idx)
			if dirty:
				mayaio.update_cards_inplace(layer["config"].name,dirty,layer["config"],cfg.get("uv_slots") or [],
					update_uv0=False,layer_record=layer,guides=_brush_index.guides,**mayaio.layer_bindings(layer))
		except Exception:
			self.doRelease(event)
			raise

	def _paint_selection(self, event, sampled):
		hits = [item[1] for item in sampled]
		if hits:
			if event.mouseButton() == omui.MEvent.kMiddleMouse or event.isModifierControl():
				cmds.select(hits, deselect=True)
			else:
				cmds.select(hits, add=True)

	def doDrag(self, event, *_args):
		if self.is_dragging and get_ctx_config().get("sculpt_mode") == "trim":
			view = _active_view()
			if view is not None:
				self._trim(event, _brush_index.samples(view, event.position, get_ctx_config()["radius_px"]))
			return
		if self.is_dragging and get_ctx_config().get("sculpt_mode") == "select":
			view = _active_view()
			if view is not None:
				self._paint_selection(event, _brush_index.samples(view, event.position, get_ctx_config()["radius_px"]))
			return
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
		if get_ctx_config().get("sculpt_mode") == "pull":
			_, direction = _view_ray(view, sx, sy)
			delta_w = np.asarray(list(direction.normal())) * np.linalg.norm(delta_w) * np.sign(ly - sy)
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

		sampled = _brush_index.samples(view, (sx, sy), r_px)
		dirty_indices = []
		hit_pts = []
		hit_w = []

		if not _brush_index.layer or _brush_index.layer["config"] is not self._stroke_layer_cfg:
			self.doRelease(event)
			return
		to_ui = om.MDistance.internalToUI(1.0)
		for c_idx, crv, w_pts, s_pts, lock_root in sampled:
			pinned = max(fr, lock_root)
			if c_idx not in self._stroke_seg_lens:
				self._stroke_seg_lens[c_idx] = core.compute_curve_segment_lengths(w_pts)
			mode = cfg.get("sculpt_mode", "sculpt")
			new_pts, ws, touched = core.apply_sculpt_brush_stroke(
				w_pts,
				s_pts,
				(sx, sy),
				r_px,
				delta_w,
				strength=strength,
				freeze_root_count=pinned,
				freeze_tip_count=ft,
				mode=mode,
				drag_amount=(sx - lx) * 0.008,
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
					pin_root=(pinned > 0),
				)
			new_pts[:pinned] = w_pts[:pinned]
			if ft and (not lock_len or mode in ("cut", "extend", "scale")):
				new_pts[-ft:] = w_pts[-ft:]
			# 通过 Maya 命令写入本笔改变的 CV，纳入当前 undo chunk。
			changed = np.flatnonzero(np.any(np.abs(new_pts - w_pts) > 1e-8, axis=1))
			if not len(changed):
				continue
			for k in changed:
				cmds.xform(f"{crv}.cv[{k}]", ws=True, t=(new_pts[k] * to_ui).tolist())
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
				layer_record=_brush_index.layer, guides=_brush_index.guides,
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
			if batch["layer"]["preserve_mesh"]:
				continue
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
	_brush_index.clear()
	fn = om.MFnPlugin(plugin_obj)
	for cmd_name in (PLACE_CTX_CMD, SCULPT_CTX_CMD, TWIST_CTX_CMD):
		try:
			fn.deregisterContextCommand(cmd_name)
		except Exception:
			pass
