# -*- coding: utf-8 -*-
###ZSI{"name":"插片毛发工具 (HairCard)"}
"""
Zion 插片毛发管线工具（Maya 2022–2027 PySide6/PySide2 + UE5 MetaHuman 规范）。

覆盖：
- Phase 0 外部精修插件无侵入桥接：自动探测并一键联动 GS CurveTools / HairCardCreator / 手工多边形发片网格，
  支持保真接管网格并自动补全 UE5 MetaHuman UV1 (rootUV) + RGBA 顶点色 + 头壳锁法线，以及反向送出曲线精修
- Phase 1 Alpha 通道自动识别 UV Shell：纯 NumPy 连通域切壳 + 交互式缩放平移画布 + Shift 划线合并 / Ctrl 划线拆分
  + 点击即赋选中发片 + 保持密度分布 UV 随机化
- 曲线 / XGen Core / XGen IGS / Alembic 四源批量提取与 K-Means 聚类 + 曲率自适应 RMF 发片生成
- MetaHuman 多级 LOD (LOD0 可保留外部精修原模) + 7 项规范体检 + 双模式 UE5 FBX 导出 (Mesh + Groom Cards)
"""

import json
import os

import maya.cmds as cmds
import maya.OpenMayaUI as omui
import numpy as np

try:
	from PySide6 import QtCore, QtGui, QtWidgets
	from shiboken6 import wrapInstance, isValid
except ImportError:
	from PySide2 import QtCore, QtGui, QtWidgets
	from shiboken2 import wrapInstance, isValid

from Modeling import ZionHairCardAdapters as adapters
from Modeling import ZionHairCardCore as core
from Modeling import ZionHairCardMaya as mayaio

ZionMenuName = u"插片毛发工具 (HairCard)"
ZionMenuOrder = 34

_WINDOW_INSTANCE = None

_SOURCE_TAG_LABELS = {
	"procedural": "程序",
	"gs_curvetools": "GS精修",
	"haircard_creator": "HCC精修",
	"manual_mesh": "手工精修",
	"nurbs_curves": "曲线",
}


def _maya_main_window():
	if cmds.about(batch=True):
		return None
	ptr = omui.MQtUtil.mainWindow()
	return wrapInstance(int(ptr), QtWidgets.QWidget) if ptr else None


def _event_pos_f(event):
	"""兼容 PySide6 (event.position) 与 PySide2 (event.pos) 获取浮点控件坐标。"""
	if hasattr(event, "position"):
		p = event.position()
		return QtCore.QPointF(float(p.x()), float(p.y()))
	p = event.pos()
	return QtCore.QPointF(float(p.x()), float(p.y()))


def _qimage_to_rgba_numpy(qimage):
	"""将 QImage 转为连续的 (H, W, 4) uint8 RGBA 数组，兼容 PySide6 与 PySide2。"""
	if qimage is None or qimage.isNull():
		return None
	img = qimage.convertToFormat(QtGui.QImage.Format_RGBA8888)
	w = int(img.width())
	h = int(img.height())
	bpl = int(img.bytesPerLine())
	if w <= 0 or h <= 0:
		return None
	bits = img.constBits()
	if hasattr(bits, "tobytes"):
		raw = bits.tobytes()
	else:
		raw = bytes(bits)
	needed = h * bpl
	if len(raw) < needed:
		return None
	arr = np.frombuffer(raw[:needed], dtype=np.uint8).reshape((h, bpl))
	return arr[:, :w * 4].reshape((h, w, 4)).copy()


def extract_alpha_channel_from_image(qimage):
	"""
	从 QImage 提取用于发束切壳的二维灰度/Alpha 浮点矩阵 [0, 1]：
	- 存在有效非全白 Alpha 通道时优先使用 Alpha；
	- 否则自动回退到 RGB 亮度（兼容黑底 JPG/灰度发片图）。
	返回: (alpha_2d_float32, used_alpha_channel_bool)
	"""
	rgba = _qimage_to_rgba_numpy(qimage)
	if rgba is None:
		return None, False
	alpha = rgba[:, :, 3]
	if qimage.hasAlphaChannel() and int(alpha.min()) < 250 and int(alpha.max()) > 5:
		return (alpha.astype(np.float32) / 255.0), True
	luma = (
		0.299 * rgba[:, :, 0].astype(np.float32)
		+ 0.587 * rgba[:, :, 1].astype(np.float32)
		+ 0.114 * rgba[:, :, 2].astype(np.float32)
	) / 255.0
	# 兼容无 Alpha 的深灰底发片图（如背景亮度 ~0.08）：自动扣除暗背景底噪以适配默认阈值
	bg_floor = float(np.percentile(luma, 5))
	peak = float(luma.max())
	if 1e-4 < bg_floor < 0.25 and (peak - bg_floor) > 0.1:
		luma = np.clip((luma - bg_floor) / (1.0 - bg_floor), 0.0, 1.0)
	return luma, False


class ProceduralRampWidget(QtWidgets.QWidget):
	"""
	通用多点程序化渐变曲线控件（Root -> Tip）：
	- 左键拖动任意控制点
	- 双击空白区域添加控制点
	- 右键点击中间控制点删除
	"""

	rampChanged = QtCore.Signal(list)

	def __init__(
		self,
		default_points=None,
		y_min=0.05,
		y_max=1.5,
		line_color=(92, 184, 148),
		title_label="",
		parent=None,
	):
		super().__init__(parent)
		self.setMinimumHeight(88)
		self.setMaximumHeight(112)
		self._y_min = float(y_min)
		self._y_max = float(y_max)
		self._line_color = QtGui.QColor(*line_color)
		self._title_label = str(title_label or "")
		self._default_points = [
			[float(p[0]), float(p[1])]
			for p in (default_points or [[0.0, 1.0], [0.5, 0.9], [1.0, 0.2]])
		]
		self._points = [list(p) for p in self._default_points]
		self._drag_idx = -1

	def set_points(self, pts):
		if pts and len(pts) >= 2:
			self._points = [
				[max(0.0, min(1.0, float(p[0]))), max(self._y_min, min(self._y_max, float(p[1])))]
				for p in pts
			]
			self._points.sort(key=lambda x: x[0])
			self._points[0][0] = 0.0
			self._points[-1][0] = 1.0
			self.update()

	def reset_points(self):
		self.set_points(self._default_points)
		self.rampChanged.emit(self.points())

	def points(self):
		return [[float(p[0]), float(p[1])] for p in self._points]

	def _to_widget(self, t, v):
		pad = 12.0
		w = max(1.0, self.width() - 2 * pad)
		h = max(1.0, self.height() - 2 * pad)
		span = max(1e-4, self._y_max - self._y_min)
		x = pad + t * w
		y = pad + (self._y_max - v) / span * h
		return QtCore.QPointF(x, y)

	def _from_widget(self, pos):
		pad = 12.0
		w = max(1.0, self.width() - 2 * pad)
		h = max(1.0, self.height() - 2 * pad)
		span = max(1e-4, self._y_max - self._y_min)
		t = max(0.0, min(1.0, (pos.x() - pad) / w))
		v = max(self._y_min, min(self._y_max, self._y_max - (pos.y() - pad) / h * span))
		return t, v

	def _hit_point(self, pos, radius=13.0):
		best_i = -1
		best_d = float(radius)
		for i, (t, v) in enumerate(self._points):
			wp = self._to_widget(t, v)
			d = ((wp.x() - pos.x()) ** 2 + (wp.y() - pos.y()) ** 2) ** 0.5
			if d < best_d:
				best_d = d
				best_i = i
		return best_i

	def mousePressEvent(self, event):
		pos = _event_pos_f(event)
		hit = self._hit_point(pos)
		if event.button() == QtCore.Qt.RightButton:
			if 0 < hit < len(self._points) - 1 and len(self._points) > 2:
				self._points.pop(hit)
				self.update()
				self.rampChanged.emit(self.points())
			return
		self._drag_idx = hit

	def mouseMoveEvent(self, event):
		if self._drag_idx < 0:
			return
		pos = _event_pos_f(event)
		t, v = self._from_widget(pos)
		if self._drag_idx == 0:
			t = 0.0
		elif self._drag_idx == len(self._points) - 1:
			t = 1.0
		else:
			t = max(self._points[self._drag_idx - 1][0] + 0.03, min(self._points[self._drag_idx + 1][0] - 0.03, t))
		self._points[self._drag_idx] = [round(t, 3), round(v, 3)]
		self.update()
		self.rampChanged.emit(self.points())

	def mouseReleaseEvent(self, event):
		self._drag_idx = -1

	def mouseDoubleClickEvent(self, event):
		pos = _event_pos_f(event)
		if self._hit_point(pos) >= 0:
			self.reset_points()
			return
		t, v = self._from_widget(pos)
		if 0.04 < t < 0.96 and len(self._points) < 12:
			self._points.append([round(t, 3), round(v, 3)])
			self._points.sort(key=lambda x: x[0])
			self.update()
			self.rampChanged.emit(self.points())

	def paintEvent(self, event):
		p = QtGui.QPainter(self)
		p.setRenderHint(QtGui.QPainter.Antialiasing)
		p.fillRect(self.rect(), QtGui.QColor(34, 36, 40))

		p.setPen(QtGui.QPen(QtGui.QColor(58, 62, 68), 1, QtCore.Qt.DashLine))
		for g in (0.0, 0.25, 0.5, 0.75, 1.0):
			if self._y_min <= g <= self._y_max:
				y = self._to_widget(0.0, g).y()
				p.drawLine(8, int(y), self.width() - 8, int(y))

		pts_w = [self._to_widget(t, v) for t, v in self._points]
		if len(pts_w) >= 2:
			p.setPen(QtGui.QPen(self._line_color, 2))
			for i in range(len(pts_w) - 1):
				p.drawLine(pts_w[i], pts_w[i + 1])

		for i, wp in enumerate(pts_w):
			p.setBrush(QtGui.QColor(235, 180, 70) if i == self._drag_idx else self._line_color.lighter(125))
			p.setPen(QtGui.QPen(QtGui.QColor(20, 20, 20), 1))
			p.drawEllipse(wp, 4.8, 4.8)

		p.setPen(QtGui.QColor(160, 165, 175))
		font = p.font()
		font.setPointSize(8)
		p.setFont(font)
		if self._title_label:
			p.drawText(8, 12, self._title_label)
		p.drawText(8, self.height() - 4, "Root")
		p.drawText(self.width() - 28, self.height() - 4, "Tip")


WidthRampWidget = ProceduralRampWidget


class _CustomProfileCanvas(QtWidgets.QWidget):
	"""自定义多元素 2D 发片截面编辑器画布（拖拽顶点微调横向与拱高形态）。"""

	elementsChanged = QtCore.Signal(list)

	def __init__(self, elements, parent=None):
		super().__init__(parent)
		self.setMinimumSize(360, 220)
		self._elements = [
			[[float(p[0]), float(p[1]), float(p[2])] for p in el]
			for el in (elements or [[[-0.5, 0.0, 0.0], [0.0, 0.16, 0.5], [0.5, 0.0, 1.0]]])
		]
		self._drag_ref = None  # (elem_idx, pt_idx)

	def set_elements(self, elements):
		self._elements = [[[float(p[0]), float(p[1]), float(p[2])] for p in el] for el in elements]
		self.update()

	def elements(self):
		return [[[round(p[0], 3), round(p[1], 3), round(p[2], 3)] for p in el] for el in self._elements]

	def _to_widget(self, lat, arch):
		cx = self.width() * 0.5
		cy = self.height() * 0.58
		sx = max(80.0, (self.width() - 40.0) / 1.3)
		sy = max(80.0, (self.height() - 40.0) / 0.85)
		return QtCore.QPointF(cx + lat * sx, cy - arch * sy)

	def _from_widget(self, pos):
		cx = self.width() * 0.5
		cy = self.height() * 0.58
		sx = max(80.0, (self.width() - 40.0) / 1.3)
		sy = max(80.0, (self.height() - 40.0) / 0.85)
		lat = max(-0.6, min(0.6, (pos.x() - cx) / sx))
		arch = max(-0.35, min(0.45, (cy - pos.y()) / sy))
		return lat, arch

	def mousePressEvent(self, event):
		pos = _event_pos_f(event)
		best = None
		best_d = 14.0
		for ei, el in enumerate(self._elements):
			for pi, pt in enumerate(el):
				wp = self._to_widget(pt[0], pt[1])
				d = ((wp.x() - pos.x()) ** 2 + (wp.y() - pos.y()) ** 2) ** 0.5
				if d < best_d:
					best_d = d
					best = (ei, pi)
		self._drag_ref = best

	def mouseMoveEvent(self, event):
		if self._drag_ref is None:
			return
		ei, pi = self._drag_ref
		lat, arch = self._from_widget(_event_pos_f(event))
		self._elements[ei][pi][0] = round(lat, 3)
		self._elements[ei][pi][1] = round(arch, 3)
		self.update()
		self.elementsChanged.emit(self.elements())

	def mouseReleaseEvent(self, event):
		self._drag_ref = None

	def paintEvent(self, event):
		p = QtGui.QPainter(self)
		p.setRenderHint(QtGui.QPainter.Antialiasing)
		p.fillRect(self.rect(), QtGui.QColor(30, 32, 36))

		# 坐标十字准线
		origin = self._to_widget(0.0, 0.0)
		p.setPen(QtGui.QPen(QtGui.QColor(65, 70, 78), 1, QtCore.Qt.DashLine))
		p.drawLine(10, int(origin.y()), self.width() - 10, int(origin.y()))
		p.drawLine(int(origin.x()), 10, int(origin.x()), self.height() - 10)

		colors = (QtGui.QColor(92, 195, 155), QtGui.QColor(90, 165, 235), QtGui.QColor(235, 165, 85))
		for ei, el in enumerate(self._elements):
			col = colors[ei % len(colors)]
			pts_w = [self._to_widget(pt[0], pt[1]) for pt in el]
			p.setPen(QtGui.QPen(col, 2.2))
			for i in range(len(pts_w) - 1):
				p.drawLine(pts_w[i], pts_w[i + 1])
			for pi, wp in enumerate(pts_w):
				is_drag = (self._drag_ref == (ei, pi))
				p.setBrush(QtGui.QColor(255, 205, 75) if is_drag else col.lighter(120))
				p.setPen(QtGui.QPen(QtGui.QColor(20, 20, 20), 1))
				p.drawEllipse(wp, 5.5, 5.5)


class CustomProfileDialog(QtWidgets.QDialog):
	"""自定义多元素 2D 发片截面编辑对话框（支持预置切换与直接拖拽顶点）。"""

	def __init__(self, current_elements, presets_dict, parent=None):
		super().__init__(parent)
		self.setWindowTitle("自定义 2D 发片截面编辑器")
		self.setMinimumSize(420, 330)
		self._presets = presets_dict or {}

		lay = QtWidgets.QVBoxLayout(self)
		top = QtWidgets.QHBoxLayout()
		self.cmb_preset = QtWidgets.QComboBox()
		for key, info in self._presets.items():
			self.cmb_preset.addItem(info.get("label", key), key)
		self.btn_apply_preset = QtWidgets.QPushButton("载入预设")
		self.btn_apply_preset.clicked.connect(self._on_load_preset)
		top.addWidget(QtWidgets.QLabel("内置截面预设:"))
		top.addWidget(self.cmb_preset, 1)
		top.addWidget(self.btn_apply_preset)
		lay.addLayout(top)

		self.canvas = _CustomProfileCanvas(current_elements, self)
		lay.addWidget(self.canvas, 1)

		hint = QtWidgets.QLabel("拖动任意控制点调整横截面宽度分布与拱高，确定后应用到当前图层。")
		hint.setStyleSheet("color: #9aa5b1; font-size: 11px;")
		lay.addWidget(hint)

		btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, self)
		btns.accepted.connect(self.accept)
		btns.rejected.connect(self.reject)
		lay.addWidget(btns)

	def _on_load_preset(self):
		key = self.cmb_preset.currentData()
		info = self._presets.get(key)
		if info and info.get("elements"):
			self.canvas.set_elements(info["elements"])

	def result_elements(self):
		return self.canvas.elements()


class UVAtlasCanvasWidget(QtWidgets.QWidget):
	"""
	Phase 1 交互式 UV 图集与 Alpha 发束壳预览画布：
	- 滚轮缩放 / 中键（或 Alt+左键）平移 / 双击重置视图
	- RGB 与 Alpha 通道背景切换
	- 悬停高亮 + 单击选槽/直赋当前 Maya 选中发片
	- Shift + 左键跨壳划线合并多个碎壳 / Ctrl + 左键划线拆分已合并壳
	- 内置 Root-at-Top 方向指示条
	"""

	slotSelected = QtCore.Signal(int)
	slotsStructureChanged = QtCore.Signal(list)

	def __init__(self, parent=None):
		super().__init__(parent)
		self.setMinimumSize(280, 280)
		self.setMouseTracking(True)
		self._slots = []
		self._base_slots = []
		self._source_groups = []
		self._merge_groups = []
		self._active_indices = set()
		self._selected_idx = 0
		self._hover_idx = -1
		self._root_at_top = True
		self._display_mode = "rgb"  # "rgb" | "alpha"

		self._texture_path = ""
		self._rgb_pixmap = None
		self._alpha_pixmap = None
		self._alpha_array = None
		self._used_alpha_channel = False

		# 视图交互状态
		self._zoom = 1.0
		self._pan = QtCore.QPointF(0.0, 0.0)
		self._panning = False
		self._pan_last = None
		self._line_start_uv = None
		self._line_end_uv = None
		self._line_mode = None  # "merge" | "unmerge"

	def set_data(self, slots, active_indices=None, selected_idx=0, reset_merge=False):
		self._slots = list(slots or [])
		self._active_indices = set(active_indices or [])
		self._selected_idx = int(selected_idx)
		if reset_merge or not self._base_slots or len(self._source_groups) != len(self._slots):
			self._base_slots = [core.UVSlot.from_dict(s.to_dict()) for s in self._slots]
			self._merge_groups = []
			self._source_groups = [[i] for i in range(len(self._slots))]
		self.update()

	def set_root_at_top(self, root_at_top):
		self._root_at_top = bool(root_at_top)
		self.update()

	def set_display_mode(self, mode):
		self._display_mode = "alpha" if mode == "alpha" else "rgb"
		self.update()

	def reset_view(self):
		self._zoom = 1.0
		self._pan = QtCore.QPointF(0.0, 0.0)
		self.update()

	def reset_merges(self):
		if not self._base_slots:
			return
		self._merge_groups = []
		eff, groups = core.rebuild_merged_uv_slots(self._base_slots, self._merge_groups)
		self._slots = eff
		self._source_groups = groups
		self.update()
		self.slotsStructureChanged.emit(list(self._slots))

	def alpha_array(self):
		return self._alpha_array

	def texture_path(self):
		return self._texture_path

	def load_texture(self, path):
		self._texture_path = str(path or "")
		if path and os.path.isfile(path):
			qimg = QtGui.QImage(path)
			if not qimg.isNull():
				self._rgb_pixmap = QtGui.QPixmap.fromImage(qimg)
				alpha_f, used_alpha = extract_alpha_channel_from_image(qimg)
				self._alpha_array = alpha_f
				self._used_alpha_channel = used_alpha
				if alpha_f is not None:
					a_u8 = np.ascontiguousarray(np.clip(alpha_f * 255.0, 0, 255).astype(np.uint8))
					h, w = a_u8.shape
					a_img = QtGui.QImage(a_u8.data, w, h, w, QtGui.QImage.Format_Grayscale8).copy()
					self._alpha_pixmap = QtGui.QPixmap.fromImage(a_img)
				else:
					self._alpha_pixmap = None
			else:
				self._rgb_pixmap = None
				self._alpha_pixmap = None
				self._alpha_array = None
		else:
			self._rgb_pixmap = None
			self._alpha_pixmap = None
			self._alpha_array = None
		self.update()

	def _canvas_rect(self):
		base_side = max(120.0, float(min(self.width(), self.height())) - 20.0)
		side = base_side * self._zoom
		cx = self.width() * 0.5 + self._pan.x()
		cy = self.height() * 0.5 + self._pan.y()
		return QtCore.QRectF(cx - side * 0.5, cy - side * 0.5, side, side)

	def _widget_to_uv(self, pos):
		cr = self._canvas_rect()
		if cr.width() <= 1e-3 or cr.height() <= 1e-3:
			return 0.0, 0.0
		u = (pos.x() - cr.left()) / cr.width()
		v = 1.0 - (pos.y() - cr.top()) / cr.height()
		return float(u), float(v)

	def _uv_to_widget(self, u, v):
		cr = self._canvas_rect()
		x = cr.left() + float(u) * cr.width()
		y = cr.top() + (1.0 - float(v)) * cr.height()
		return QtCore.QPointF(x, y)

	def _slot_at_uv(self, u, v):
		for i, sl in enumerate(self._slots):
			if sl.u_min <= u <= sl.u_max and sl.v_min <= v <= sl.v_max:
				return i
		return -1

	def wheelEvent(self, event):
		delta = event.angleDelta().y()
		if delta == 0:
			return
		pos = _event_pos_f(event)
		u_before, v_before = self._widget_to_uv(pos)
		factor = 1.15 if delta > 0 else (1.0 / 1.15)
		self._zoom = max(0.6, min(8.0, self._zoom * factor))
		# 保持鼠标指向的 UV 点尽量不动
		after_pt = self._uv_to_widget(u_before, v_before)
		self._pan += (pos - after_pt)
		self.update()
		event.accept()

	def mouseDoubleClickEvent(self, event):
		self.reset_view()
		event.accept()

	def mousePressEvent(self, event):
		pos = _event_pos_f(event)
		mods = event.modifiers()
		btn = event.button()

		# 中键或 Alt+左键平移
		if btn == QtCore.Qt.MiddleButton or (btn == QtCore.Qt.LeftButton and bool(mods & QtCore.Qt.AltModifier)):
			self._panning = True
			self._pan_last = pos
			self.setCursor(QtCore.Qt.ClosedHandCursor)
			event.accept()
			return

		if btn != QtCore.Qt.LeftButton:
			return

		u, v = self._widget_to_uv(pos)

		# Shift 划线合并 / Ctrl 划线拆分
		if bool(mods & QtCore.Qt.ShiftModifier) or bool(mods & QtCore.Qt.ControlModifier):
			self._line_start_uv = (u, v)
			self._line_end_uv = (u, v)
			self._line_mode = "unmerge" if bool(mods & QtCore.Qt.ControlModifier) else "merge"
			self.update()
			event.accept()
			return

		idx = self._slot_at_uv(u, v)
		if idx >= 0:
			self._selected_idx = idx
			self.update()
			self.slotSelected.emit(idx)
			event.accept()

	def mouseMoveEvent(self, event):
		pos = _event_pos_f(event)
		if self._panning and self._pan_last is not None:
			self._pan += (pos - self._pan_last)
			self._pan_last = pos
			self.update()
			event.accept()
			return

		u, v = self._widget_to_uv(pos)
		if self._line_start_uv is not None:
			self._line_end_uv = (u, v)
			self.update()
			event.accept()
			return

		new_hover = self._slot_at_uv(u, v)
		if new_hover != self._hover_idx:
			self._hover_idx = new_hover
			self.update()

	def mouseReleaseEvent(self, event):
		if self._panning:
			self._panning = False
			self._pan_last = None
			self.unsetCursor()
			event.accept()
			return

		if self._line_start_uv is not None and self._line_end_uv is not None:
			p0 = self._line_start_uv
			p1 = self._line_end_uv
			mode = self._line_mode
			self._line_start_uv = None
			self._line_end_uv = None
			self._line_mode = None
			self._apply_line_merge_or_unmerge(p0, p1, unmerge=(mode == "unmerge"))
			self.update()
			event.accept()

	def _apply_line_merge_or_unmerge(self, p0, p1, unmerge=False):
		"""用核心 Liang-Barsky 线段相交测试对跨过的所有 UV 壳执行合并或拆分。"""
		if not self._slots or not self._base_slots:
			return
		hit_indices = []
		for i, sl in enumerate(self._slots):
			if core.segment_intersects_rect(p0, p1, (sl.u_min, sl.v_min, sl.u_max, sl.v_max)):
				hit_indices.append(i)
		if not hit_indices:
			return

		hit_sources = set()
		for i in hit_indices:
			if i < len(self._source_groups):
				hit_sources.update(self._source_groups[i])
			else:
				hit_sources.add(i)

		if unmerge:
			new_groups = [g for g in self._merge_groups if not g.intersection(hit_sources)]
			if len(new_groups) == len(self._merge_groups):
				return
			self._merge_groups = new_groups
		else:
			if len(hit_sources) < 2:
				return
			merged_set = set(hit_sources)
			kept_groups = []
			for g in self._merge_groups:
				if g.intersection(merged_set):
					merged_set.update(g)
				else:
					kept_groups.append(g)
			kept_groups.append(merged_set)
			self._merge_groups = kept_groups

		eff, groups = core.rebuild_merged_uv_slots(self._base_slots, self._merge_groups)
		self._slots = eff
		self._source_groups = groups
		self._selected_idx = min(self._selected_idx, max(0, len(self._slots) - 1))
		self.slotsStructureChanged.emit(list(self._slots))

	def paintEvent(self, event):
		p = QtGui.QPainter(self)
		p.setRenderHint(QtGui.QPainter.Antialiasing)
		p.fillRect(self.rect(), QtGui.QColor(26, 28, 32))

		cr = self._canvas_rect()
		p.fillRect(cr, QtGui.QColor(38, 40, 46))

		pm = self._alpha_pixmap if (self._display_mode == "alpha" and self._alpha_pixmap is not None) else self._rgb_pixmap
		if pm is not None:
			p.drawPixmap(cr.toRect(), pm)

		# UV [0, 1] 外边框
		p.setPen(QtGui.QPen(QtGui.QColor(95, 102, 114), 1))
		p.drawRect(cr)

		font = p.font()
		font.setPointSize(8)
		p.setFont(font)

		for i, sl in enumerate(self._slots):
			x = cr.left() + sl.u_min * cr.width()
			w = max(2.0, (sl.u_max - sl.u_min) * cr.width())
			y = cr.top() + (1.0 - sl.v_max) * cr.height()
			h = max(2.0, (sl.v_max - sl.v_min) * cr.height())
			r = QtCore.QRectF(x, y, w, h)

			is_sel = (i == self._selected_idx)
			is_hov = (i == self._hover_idx)
			is_act = (i in self._active_indices)
			is_merged = (i < len(self._source_groups) and len(self._source_groups[i]) > 1)

			alpha_fill = 95 if is_hov else (72 if is_act else 28)
			fill_col = QtGui.QColor(82, 185, 220, alpha_fill) if is_merged else QtGui.QColor(70, 175, 130, alpha_fill)
			border_col = (
				QtGui.QColor(255, 205, 72) if is_sel
				else QtGui.QColor(255, 255, 255) if is_hov
				else QtGui.QColor(95, 210, 160) if is_act
				else QtGui.QColor(115, 122, 134)
			)
			p.fillRect(r, fill_col)
			p.setPen(QtGui.QPen(border_col, 2.2 if (is_sel or is_hov) else 1.1))
			p.drawRect(r)

			# Root 方向指示条
			bar_h = min(4.0, h * 0.12)
			bar_y = r.top() if self._root_at_top else (r.bottom() - bar_h)
			p.fillRect(QtCore.QRectF(r.left() + 1.0, bar_y, max(1.0, r.width() - 2.0), bar_h), QtGui.QColor(78, 215, 196, 200))

			p.setPen(QtGui.QColor(240, 244, 248))
			tag = f"{i}:{sl.name}" + (" [合]" if is_merged else "")
			p.drawText(r.adjusted(3, 5, -3, -3), QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft, tag)

		# 绘制划线合并/拆分辅助线
		if self._line_start_uv is not None and self._line_end_uv is not None:
			w0 = self._uv_to_widget(*self._line_start_uv)
			w1 = self._uv_to_widget(*self._line_end_uv)
			line_col = QtGui.QColor(235, 90, 90) if self._line_mode == "unmerge" else QtGui.QColor(95, 230, 145)
			p.setPen(QtGui.QPen(line_col, 2.2, QtCore.Qt.DashLine))
			p.drawLine(w0, w1)

		# 底部轻量 HUD 提示
		hud_text = f"缩放 {self._zoom * 100:.0f}% | {'Alpha' if self._display_mode == 'alpha' else 'RGB'}"
		if 0 <= self._hover_idx < len(self._slots):
			hs = self._slots[self._hover_idx]
			hud_text += f" | {hs.name} U[{hs.u_min:.2f},{hs.u_max:.2f}] V[{hs.v_min:.2f},{hs.v_max:.2f}]"
		p.fillRect(QtCore.QRectF(4, self.height() - 20, self.width() - 8, 17), QtGui.QColor(18, 20, 24, 185))
		p.setPen(QtGui.QColor(185, 195, 208))
		p.drawText(QtCore.QRectF(8, self.height() - 20, self.width() - 16, 17), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, hud_text)


class FillCountPopup(QtWidgets.QDialog):
	"""非模态悬浮插值补片实时调数窗（借鉴 HairCardCreator FillCountPopup）。"""

	def __init__(self, initial_count, mode, collide, offset_cm, apply_callback, cancel_callback, parent=None):
		super().__init__(parent, QtCore.Qt.Tool)
		self.setWindowTitle("实时调整补片数量 (Fill)")
		self.setModal(False)
		self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
		self.setMinimumWidth(310)
		self._apply_callback = apply_callback
		self._cancel_callback = cancel_callback
		self._confirmed = False
		self._syncing = False

		lay = QtWidgets.QVBoxLayout(self)
		lay.setContentsMargins(10, 10, 10, 10)
		lay.setSpacing(6)

		row_cnt = QtWidgets.QHBoxLayout()
		self.sp_count = QtWidgets.QSpinBox()
		self.sp_count.setRange(1, 32)
		self.sp_count.setValue(int(initial_count))
		self.sld_count = QtWidgets.QSlider(QtCore.Qt.Horizontal)
		self.sld_count.setRange(1, 20)
		self.sld_count.setValue(min(20, int(initial_count)))
		row_cnt.addWidget(QtWidgets.QLabel("补片数:"))
		row_cnt.addWidget(self.sld_count, 1)
		row_cnt.addWidget(self.sp_count)
		lay.addLayout(row_cnt)

		row_opt = QtWidgets.QHBoxLayout()
		self.cmb_mode = QtWidgets.QComboBox()
		self.cmb_mode.addItem("顺序链式 Fill", "chain")
		self.cmb_mode.addItem("空间体积 Fill Plus", "volume")
		m_idx = self.cmb_mode.findData(mode)
		if m_idx >= 0:
			self.cmb_mode.setCurrentIndex(m_idx)
		self.cb_collide = QtWidgets.QCheckBox("头皮防穿插")
		self.cb_collide.setChecked(bool(collide))
		self.sp_offset = QtWidgets.QDoubleSpinBox()
		self.sp_offset.setRange(0.0, 2.0)
		self.sp_offset.setDecimals(2)
		self.sp_offset.setSingleStep(0.05)
		self.sp_offset.setSuffix(" cm")
		self.sp_offset.setValue(float(offset_cm))
		row_opt.addWidget(self.cmb_mode, 1)
		row_opt.addWidget(self.cb_collide)
		row_opt.addWidget(self.sp_offset)
		lay.addLayout(row_opt)

		self.lbl_info = QtWidgets.QLabel("拖动滑块实时预览补片效果，确认后保留。")
		self.lbl_info.setStyleSheet("color: #9aa5b1; font-size: 11px;")
		lay.addWidget(self.lbl_info)

		btn_row = QtWidgets.QHBoxLayout()
		self.btn_ok = QtWidgets.QPushButton("确认保留")
		self.btn_ok.setStyleSheet("font-weight: bold; background-color: #2d6a4f; color: white;")
		self.btn_cancel = QtWidgets.QPushButton("取消并还原")
		self.btn_ok.clicked.connect(self._on_confirm)
		self.btn_cancel.clicked.connect(self._on_cancel)
		btn_row.addWidget(self.btn_ok)
		btn_row.addWidget(self.btn_cancel)
		lay.addLayout(btn_row)

		self.sld_count.valueChanged.connect(self._on_slider_changed)
		self.sp_count.valueChanged.connect(self._on_spin_changed)
		self.cmb_mode.currentIndexChanged.connect(self._trigger_apply)
		self.cb_collide.toggled.connect(self._trigger_apply)
		self.sp_offset.valueChanged.connect(self._trigger_apply)

	def _on_slider_changed(self, val):
		if self._syncing:
			return
		self._syncing = True
		self.sp_count.setValue(int(val))
		self._syncing = False
		self._trigger_apply()

	def _on_spin_changed(self, val):
		if self._syncing:
			return
		self._syncing = True
		self.sld_count.setValue(min(20, int(val)))
		self._syncing = False
		self._trigger_apply()

	def _trigger_apply(self, *_):
		if callable(self._apply_callback):
			info_txt = self._apply_callback(
				self.sp_count.value(),
				self.cmb_mode.currentData(),
				self.cb_collide.isChecked(),
				self.sp_offset.value(),
			)
			if info_txt:
				self.lbl_info.setText(str(info_txt))

	def _on_confirm(self):
		self._confirmed = True
		self.close()

	def _on_cancel(self):
		self._confirmed = False
		if callable(self._cancel_callback):
			self._cancel_callback()
		self.close()


class ZionHairCardWindow(QtWidgets.QDialog):
	"""Zion 插片毛发管线主面板（Phase 0 外部桥接 + Phase 1 Alpha UV + Phase 2 单卡热更新与曲线工具 + UE5 MetaHuman 交付）。"""

	def __init__(self, parent=None):
		super().__init__(parent or _maya_main_window())
		self.setWindowTitle(f"Zion {ZionMenuName} v{core.TOOL_VERSION}  [GS/HCC 桥接 · Alpha UV · 单卡精修 · UE5 MetaHuman]")
		self.setMinimumSize(940, 810)
		self.setWindowFlag(QtCore.Qt.WindowContextHelpButtonHint, False)
		self.setWindowFlag(QtCore.Qt.WindowCloseButtonHint, True)
		self.setWindowFlag(QtCore.Qt.WindowMinimizeButtonHint, True)
		self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)

		self.spec_data = core.load_spec()
		self.uv_slots = [core.UVSlot.from_dict(s) for s in self.spec_data.get("default_uv_slots", [])]
		self.layers = [core.CardLayerConfig.from_dict(d) for d in self.spec_data.get("default_layers", [])]
		self.current_layer_idx = 0
		self._syncing_ui = False
		self._lod_meshes = {}
		self._plugin_status = {}
		self._override_clipboard = None
		self._fill_popup = None
		self._fill_session = None

		self._live_flush_timer = QtCore.QTimer(self)
		self._live_flush_timer.setSingleShot(True)
		self._live_flush_timer.setInterval(16)
		self._live_flush_timer.timeout.connect(self._flush_live_curve_sync)
		self._live_sync = mayaio.LiveCurveSyncController(self._schedule_live_flush)

		self._build_ui()
		self._refresh_plugin_bridge_status()
		self._sync_from_scene_if_any()
		self._refresh_layer_list()
		self._load_layer_to_ui()
		self._refresh_uv_table_and_canvas(reset_merge=True)
		self._update_hud_stats()

	def _build_ui(self):
		root_lay = QtWidgets.QVBoxLayout(self)
		root_lay.setSpacing(8)

		# 顶部 HUD：头皮 / 代理头壳 + 实时面数统计
		hud_box = QtWidgets.QGroupBox("场景绑定与实时预算 (UE5 MetaHuman)")
		hud_lay = QtWidgets.QGridLayout(hud_box)

		self.le_scalp = QtWidgets.QLineEdit()
		self.le_scalp.setPlaceholderText("拾取头皮网格 (用于发根吸附、发根方向校验、头皮法线对齐与 UV1 rootUV 投影)")
		self.btn_pick_scalp = QtWidgets.QPushButton("拾取选中")
		self.btn_pick_scalp.clicked.connect(lambda: self._pick_mesh_to(self.le_scalp))

		self.le_proxy = QtWidgets.QLineEdit()
		self.le_proxy.setPlaceholderText("可选：拾取平滑包裹头壳 Proxy Dome (用于法线传递，留空则自动球心估算)")
		self.btn_pick_proxy = QtWidgets.QPushButton("拾取选中")
		self.btn_pick_proxy.clicked.connect(lambda: self._pick_mesh_to(self.le_proxy))

		self.lbl_hud_stats = QtWidgets.QLabel("层数: 0 | 发片: 0 | 三角面: 0 / 25,000 (LOD0)")
		self.lbl_hud_stats.setStyleSheet("font-weight: bold; color: #8ad4b2;")
		self.prog_budget = QtWidgets.QProgressBar()
		self.prog_budget.setRange(0, 25000)
		self.prog_budget.setMaximumHeight(14)

		self.btn_dock_workspace = QtWidgets.QPushButton("停靠到 Maya 侧栏")
		self.btn_dock_workspace.clicked.connect(self._on_dock_to_maya_workspace)

		hud_lay.addWidget(QtWidgets.QLabel("头皮模型:"), 0, 0)
		hud_lay.addWidget(self.le_scalp, 0, 1)
		hud_lay.addWidget(self.btn_pick_scalp, 0, 2)
		hud_lay.addWidget(self.btn_dock_workspace, 0, 3)
		hud_lay.addWidget(QtWidgets.QLabel("代理头壳:"), 1, 0)
		hud_lay.addWidget(self.le_proxy, 1, 1)
		hud_lay.addWidget(self.btn_pick_proxy, 1, 2, 1, 2)
		hud_lay.addWidget(self.lbl_hud_stats, 2, 0, 1, 2)
		hud_lay.addWidget(self.prog_budget, 2, 2, 1, 2)
		root_lay.addWidget(hud_box)

		# 主体 4 页签
		self.tabs = QtWidgets.QTabWidget()
		self.tabs.addTab(self._build_tab_extract(), "1. 发片接入与分层")
		self.tabs.addTab(self._build_tab_geometry(), "2. 形态与单卡精修")
		self.tabs.addTab(self._build_tab_uv(), "3. UV 图集与 Alpha 识别")
		self.tabs.addTab(self._build_tab_export(), "4. 后处理与 UE5 导出")
		root_lay.addWidget(self.tabs, 1)

		self.lbl_status = QtWidgets.QLabel("就绪：可直接接管 GS CurveTools / HairCardCreator / 手工发片网格，或从曲线/XGen 批量生成。")
		root_lay.addWidget(self.lbl_status)

	# ---------------- Tab 1 ----------------
	def _build_tab_extract(self):
		w = QtWidgets.QWidget()
		lay = QtWidgets.QVBoxLayout(w)
		lay.setSpacing(6)

		# 1A. Phase 0 核心：外部精修插件桥接 & 手工发片接管（置顶）
		bridge_box = QtWidgets.QGroupBox("外部精修插件桥接与手工发片接管 (GS CurveTools / HairCardCreator / 手工网格)")
		b_lay = QtWidgets.QVBoxLayout(bridge_box)

		plug_row = QtWidgets.QHBoxLayout()
		self.lbl_gs_status = QtWidgets.QLabel("GS CurveTools: 检测中...")
		self.btn_launch_gs = QtWidgets.QPushButton("打开 GS")
		self.btn_launch_gs.clicked.connect(lambda: self._on_launch_external("gs_curvetools"))

		self.lbl_hcc_status = QtWidgets.QLabel("HairCardCreator: 检测中...")
		self.btn_launch_hcc = QtWidgets.QPushButton("打开 HCC")
		self.btn_launch_hcc.clicked.connect(lambda: self._on_launch_external("haircard_creator"))

		self.btn_refresh_plugins = QtWidgets.QPushButton("刷新检测")
		self.btn_refresh_plugins.clicked.connect(self._refresh_plugin_bridge_status)

		plug_row.addWidget(self.lbl_gs_status)
		plug_row.addWidget(self.btn_launch_gs)
		plug_row.addSpacing(12)
		plug_row.addWidget(self.lbl_hcc_status)
		plug_row.addWidget(self.btn_launch_hcc)
		plug_row.addStretch(1)
		plug_row.addWidget(self.btn_refresh_plugins)
		b_lay.addLayout(plug_row)

		opt_row = QtWidgets.QHBoxLayout()
		self.cmb_ingest_mode = QtWidgets.QComboBox()
		self.cmb_ingest_mode.addItem("保真接管网格 + 自动补齐 MetaHuman 通道 (推荐：保留 GS/HCC 精修造型与 UV0)", "preserve_mesh")
		self.cmb_ingest_mode.addItem("提取源曲线交由 Zion 重建发片 (用于统一改截面/重新分布)", "curves_to_zion")

		bridge_def = self.spec_data.get("bridge_defaults", {})
		self.cb_auto_fix_uv_root = QtWidgets.QCheckBox("自动翻转反向 UV0 (确保 Root 在顶)")
		self.cb_auto_fix_uv_root.setChecked(bool(bridge_def.get("auto_fix_uv_root_top", False)))
		self.cb_ext_extract_curves = QtWidgets.QCheckBox("同步提取中心线 (支持 LOD1/2)")
		self.cb_ext_extract_curves.setChecked(True)

		opt_row.addWidget(QtWidgets.QLabel("接管模式:"))
		opt_row.addWidget(self.cmb_ingest_mode, 1)
		opt_row.addWidget(self.cb_auto_fix_uv_root)
		opt_row.addWidget(self.cb_ext_extract_curves)
		b_lay.addLayout(opt_row)

		act_row = QtWidgets.QHBoxLayout()
		self.btn_ingest_external = QtWidgets.QPushButton("从选中接管发片到当前层 (GS / HCC / 手工网格)")
		self.btn_ingest_external.setStyleSheet("font-weight: bold; background-color: #2d6a4f; color: white; padding: 7px;")
		self.btn_ingest_external.clicked.connect(self._on_ingest_external_selected)

		self.btn_ingest_all_hcc = QtWidgets.QPushButton("一键导入全部 HCC 集合")
		self.btn_ingest_all_hcc.clicked.connect(self._on_ingest_all_hcc)

		self.btn_refresh_ext_mh = QtWidgets.QPushButton("刷新外部层 MetaHuman 通道")
		self.btn_refresh_ext_mh.clicked.connect(self._on_refresh_external_layer)

		self.btn_send_curves_ext = QtWidgets.QPushButton("送出当前层曲线去精修")
		self.btn_send_curves_ext.clicked.connect(self._on_export_curves_for_external)

		act_row.addWidget(self.btn_ingest_external, 2)
		act_row.addWidget(self.btn_ingest_all_hcc, 1)
		act_row.addWidget(self.btn_refresh_ext_mh, 1)
		act_row.addWidget(self.btn_send_curves_ext, 1)
		b_lay.addLayout(act_row)
		lay.addWidget(bridge_box)

		# 1B. 曲线 / XGen / Alembic 程序化批量生成
		src_box = QtWidgets.QGroupBox("程序化批量提取（NURBS 曲线 / Alembic .abc / XGen 可选）")
		src_lay = QtWidgets.QVBoxLayout(src_box)
		mode_row = QtWidgets.QHBoxLayout()
		self.rb_src_maya = QtWidgets.QRadioButton("从当前 Maya 选中 NURBS 曲线 / XGen 提取")
		self.rb_src_abc = QtWidgets.QRadioButton("从本地 .abc 文件提取")
		self.rb_src_maya.setChecked(True)
		self.cb_prefer_guides = QtWidgets.QCheckBox("优先提取 Guides 引导线")
		mode_row.addWidget(self.rb_src_maya)
		mode_row.addWidget(self.rb_src_abc)
		mode_row.addStretch(1)
		mode_row.addWidget(self.cb_prefer_guides)
		src_lay.addLayout(mode_row)

		abc_row = QtWidgets.QHBoxLayout()
		self.le_src_abc = QtWidgets.QLineEdit()
		self.le_src_abc.setPlaceholderText("可选：选择 Groom / XGen 导出的 .abc 文件...")
		self.btn_browse_abc = QtWidgets.QPushButton("浏览...")
		self.btn_browse_abc.clicked.connect(self._on_browse_abc)
		abc_row.addWidget(QtWidgets.QLabel("Alembic 路径:"))
		abc_row.addWidget(self.le_src_abc, 1)
		abc_row.addWidget(self.btn_browse_abc)
		src_lay.addLayout(abc_row)

		smp_lay = QtWidgets.QGridLayout()
		self.sp_sample_ratio = QtWidgets.QDoubleSpinBox()
		self.sp_sample_ratio.setRange(1.0, 100.0)
		self.sp_sample_ratio.setSuffix(" %")
		self.sp_sample_ratio.setValue(100.0)

		self.sp_max_strands = QtWidgets.QSpinBox()
		self.sp_max_strands.setRange(1, 20000)
		self.sp_max_strands.setValue(1200)

		self.sp_min_spacing = QtWidgets.QDoubleSpinBox()
		self.sp_min_spacing.setRange(0.0, 20.0)
		self.sp_min_spacing.setDecimals(2)
		self.sp_min_spacing.setSuffix(" cm")

		self.cb_enable_clump = QtWidgets.QCheckBox("启用 K-Means 发束聚类")
		self.sp_clump_count = QtWidgets.QSpinBox()
		self.sp_clump_count.setRange(1, 2000)
		self.sp_clump_count.setValue(64)

		smp_lay.addWidget(QtWidgets.QLabel("保留比例:"), 0, 0)
		smp_lay.addWidget(self.sp_sample_ratio, 0, 1)
		smp_lay.addWidget(QtWidgets.QLabel("上限条数:"), 0, 2)
		smp_lay.addWidget(self.sp_max_strands, 0, 3)
		smp_lay.addWidget(QtWidgets.QLabel("发根最小间距:"), 0, 4)
		smp_lay.addWidget(self.sp_min_spacing, 0, 5)
		smp_lay.addWidget(self.cb_enable_clump, 1, 0, 1, 4)
		smp_lay.addWidget(QtWidgets.QLabel("聚类发片数:"), 1, 4)
		smp_lay.addWidget(self.sp_clump_count, 1, 5)
		src_lay.addLayout(smp_lay)
		lay.addWidget(src_box)

		# 1C. 发片分层管理
		lyr_box = QtWidgets.QGroupBox("发片分层管理（统一承载外部精修层与程序生成层，Message 防重命名绑定）")
		lyr_outer = QtWidgets.QVBoxLayout(lyr_box)
		lyr_lay = QtWidgets.QHBoxLayout()
		self.lst_layers = QtWidgets.QListWidget()
		self.lst_layers.currentRowChanged.connect(self._on_layer_selected)
		lyr_lay.addWidget(self.lst_layers, 1)

		btn_col = QtWidgets.QVBoxLayout()
		self.btn_add_layer = QtWidgets.QPushButton("新增图层")
		self.btn_dup_layer = QtWidgets.QPushButton("复制当前层")
		self.btn_del_layer = QtWidgets.QPushButton("删除当前层")
		self.btn_extract_gen = QtWidgets.QPushButton("从曲线/XGen 批量生成当前层")
		self.btn_extract_gen.setStyleSheet("font-weight: bold; background-color: #2c5282; color: white; padding: 6px;")
		self.btn_rebuild_cur = QtWidgets.QPushButton("无损重建当前层 (按源曲线)")
		self.btn_rebuild_all = QtWidgets.QPushButton("无损重建全部程序层")

		self.btn_add_layer.clicked.connect(self._on_add_layer)
		self.btn_dup_layer.clicked.connect(self._on_dup_layer)
		self.btn_del_layer.clicked.connect(self._on_del_layer)
		self.btn_extract_gen.clicked.connect(self._on_extract_and_build_current)
		self.btn_rebuild_cur.clicked.connect(self._on_rebuild_current_from_curves)
		self.btn_rebuild_all.clicked.connect(self._on_rebuild_all)

		for b in (
			self.btn_add_layer,
			self.btn_dup_layer,
			self.btn_del_layer,
			self.btn_extract_gen,
			self.btn_rebuild_cur,
			self.btn_rebuild_all,
		):
			btn_col.addWidget(b)
		btn_col.addStretch(1)
		lyr_lay.addLayout(btn_col)
		lyr_outer.addLayout(lyr_lay, 1)

		# Phase 4 图层显隐/冻结/着色模式与视口透明排序快捷栏
		vis_row = QtWidgets.QHBoxLayout()
		self.btn_vis_all = QtWidgets.QPushButton("显示全层")
		self.btn_vis_crv = QtWidgets.QPushButton("仅曲线")
		self.btn_vis_geo = QtWidgets.QPushButton("仅发片")
		self.btn_vis_hide = QtWidgets.QPushButton("隐藏层")
		self.btn_vis_freeze = QtWidgets.QPushButton("冻结发片")
		self.btn_vis_freeze.setCheckable(True)
		self.btn_color_mode = QtWidgets.QPushButton("图层着色模式")
		self.btn_color_mode.setCheckable(True)
		self.cmb_vp_trans = QtWidgets.QComboBox()
		self.cmb_vp_trans.addItem("视口透明: 深度剥离 (推荐)", "depth_peeling")
		self.cmb_vp_trans.addItem("视口透明: 对象排序", "object_sorting")
		self.cmb_vp_trans.addItem("视口透明: Alpha 硬切", "alpha_cut")
		self.cmb_vp_trans.addItem("视口透明: 简单快速", "simple")

		self.btn_vis_all.clicked.connect(lambda: self._on_set_layer_display(show_cards=True, show_curves=True))
		self.btn_vis_crv.clicked.connect(lambda: self._on_set_layer_display(show_cards=False, show_curves=True))
		self.btn_vis_geo.clicked.connect(lambda: self._on_set_layer_display(show_cards=True, show_curves=False))
		self.btn_vis_hide.clicked.connect(lambda: self._on_set_layer_display(show_cards=False, show_curves=False))
		self.btn_vis_freeze.toggled.connect(lambda chk: self._on_set_layer_display(frozen=chk))
		self.btn_color_mode.toggled.connect(self._on_toggle_color_mode)
		self.cmb_vp_trans.currentIndexChanged.connect(self._on_viewport_transparency_changed)

		for b in (self.btn_vis_all, self.btn_vis_crv, self.btn_vis_geo, self.btn_vis_hide, self.btn_vis_freeze, self.btn_color_mode):
			vis_row.addWidget(b)
		vis_row.addWidget(self.cmb_vp_trans)
		lyr_outer.addLayout(vis_row)
		lay.addWidget(lyr_box, 1)
		return w

	# ---------------- Tab 2 (图层批量形态 + Phase 2 单卡实时精修与曲线工具) ----------------
	def _build_tab_geometry(self):
		container = QtWidgets.QWidget()
		c_lay = QtWidgets.QVBoxLayout(container)
		c_lay.setContentsMargins(4, 4, 4, 4)

		self.sub_tabs_geo = QtWidgets.QTabWidget()
		self.sub_tabs_geo.addTab(self._build_subtab_single_card_refine(), "单卡精修与曲线工具 (实时热更新)")
		self.sub_tabs_geo.addTab(self._build_subtab_layer_geometry(), "图层批量形态参数")
		c_lay.addWidget(self.sub_tabs_geo, 1)
		return container

	def _build_subtab_single_card_refine(self):
		w = QtWidgets.QWidget()
		lay = QtWidgets.QVBoxLayout(w)
		lay.setSpacing(6)

		# 2.0 Phase 3: 视口交互笔刷与 VP2 X-Ray 叠加高亮
		brush_box = QtWidgets.QGroupBox("0. 视口交互笔刷与 VP2 X-Ray 高亮（纯 Python 插件，按住 B+左键调雕刻半径）")
		br_lay = QtWidgets.QVBoxLayout(brush_box)

		br_btn_row = QtWidgets.QHBoxLayout()
		self.btn_brush_place = QtWidgets.QPushButton("头皮直绘发片")
		self.btn_brush_sculpt = QtWidgets.QPushButton("曲线雕刻笔刷 (B调径)")
		self.btn_brush_twist = QtWidgets.QPushButton("拖拽调扭转/宽度")
		self.btn_brush_exit = QtWidgets.QPushButton("退出笔刷")
		self.btn_xray_toggle = QtWidgets.QPushButton("X-Ray 曲线置顶")
		for b in (self.btn_brush_place, self.btn_brush_sculpt, self.btn_brush_twist, self.btn_xray_toggle):
			b.setCheckable(True)

		self.btn_brush_place.clicked.connect(lambda: self._on_activate_brush("place"))
		self.btn_brush_sculpt.clicked.connect(lambda: self._on_activate_brush("sculpt"))
		self.btn_brush_twist.clicked.connect(lambda: self._on_activate_brush("twist_width"))
		self.btn_brush_exit.clicked.connect(lambda: self._on_activate_brush("select"))
		self.btn_xray_toggle.toggled.connect(self._on_toggle_xray_overlay)

		for b in (self.btn_brush_place, self.btn_brush_sculpt, self.btn_brush_twist, self.btn_brush_exit, self.btn_xray_toggle):
			br_btn_row.addWidget(b)
		br_lay.addLayout(br_btn_row)

		br_opt_row = QtWidgets.QHBoxLayout()
		self.sp_brush_radius = QtWidgets.QDoubleSpinBox()
		self.sp_brush_radius.setRange(10.0, 400.0)
		self.sp_brush_radius.setDecimals(0)
		self.sp_brush_radius.setSuffix(" px")
		self.sp_brush_radius.setValue(70.0)

		self.sp_brush_strength = QtWidgets.QDoubleSpinBox()
		self.sp_brush_strength.setRange(0.1, 2.0)
		self.sp_brush_strength.setDecimals(2)
		self.sp_brush_strength.setSingleStep(0.1)
		self.sp_brush_strength.setValue(1.0)

		self.cb_brush_lock_len = QtWidgets.QCheckBox("锁弧长")
		self.cb_brush_lock_len.setChecked(True)
		self.cb_brush_backstop = QtWidgets.QCheckBox("防穿头皮")
		self.cb_brush_backstop.setChecked(True)

		self.sp_brush_freeze_root = QtWidgets.QSpinBox()
		self.sp_brush_freeze_root.setRange(0, 3)
		self.sp_brush_freeze_root.setValue(1)
		self.sp_brush_freeze_root.setPrefix("冻根:")

		self.sp_brush_freeze_tip = QtWidgets.QSpinBox()
		self.sp_brush_freeze_tip.setRange(0, 3)
		self.sp_brush_freeze_tip.setValue(0)
		self.sp_brush_freeze_tip.setPrefix("冻梢:")

		self.sp_place_cvs = QtWidgets.QSpinBox()
		self.sp_place_cvs.setRange(3, 12)
		self.sp_place_cvs.setValue(6)
		self.sp_place_cvs.setPrefix("直绘CV:")

		for ctrl in (
			self.sp_brush_radius,
			self.sp_brush_strength,
			self.sp_brush_freeze_root,
			self.sp_brush_freeze_tip,
			self.sp_place_cvs,
		):
			ctrl.valueChanged.connect(self._sync_brush_options_if_loaded)
		self.cb_brush_lock_len.toggled.connect(self._sync_brush_options_if_loaded)
		self.cb_brush_backstop.toggled.connect(self._sync_brush_options_if_loaded)

		br_opt_row.addWidget(QtWidgets.QLabel("半径:"))
		br_opt_row.addWidget(self.sp_brush_radius)
		br_opt_row.addWidget(QtWidgets.QLabel("力度:"))
		br_opt_row.addWidget(self.sp_brush_strength)
		br_opt_row.addWidget(self.cb_brush_lock_len)
		br_opt_row.addWidget(self.cb_brush_backstop)
		br_opt_row.addWidget(self.sp_brush_freeze_root)
		br_opt_row.addWidget(self.sp_brush_freeze_tip)
		br_opt_row.addWidget(self.sp_place_cvs)
		br_lay.addLayout(br_opt_row)
		lay.addWidget(brush_box)

		# 2A. 单卡级覆写与 60fps 局部顶点切片热更新
		ov_box = QtWidgets.QGroupBox("1. 单卡级参数覆写与局部热更新（无需重整层，单卡 < 2ms 原地刷新）")
		ov_lay = QtWidgets.QVBoxLayout(ov_box)

		top_row = QtWidgets.QHBoxLayout()
		self.btn_read_card_ov = QtWidgets.QPushButton("读取选中单卡覆写")
		self.btn_read_card_ov.clicked.connect(self._on_read_selected_card_override)

		self.btn_live_sync = QtWidgets.QPushButton("视口 CV 实时联动: 关闭")
		self.btn_live_sync.setCheckable(True)
		self.btn_live_sync.setToolTip("开启后，在视口中用移动工具拖拽当前层曲线 CV，发片将 60fps 实时跟随变形")
		self.btn_live_sync.toggled.connect(self._on_toggle_live_sync)

		self.btn_orient_normal = QtWidgets.QPushButton("一键对齐头皮法线")
		self.btn_orient_normal.setStyleSheet("font-weight: bold; background-color: #2d6a4f; color: white;")
		self.btn_orient_normal.clicked.connect(self._on_orient_cards_to_scalp)

		self.btn_copy_ov = QtWidgets.QPushButton("复制覆写")
		self.btn_paste_ov = QtWidgets.QPushButton("粘贴覆写")
		self.btn_reset_ov = QtWidgets.QPushButton("重置选中")
		self.btn_copy_ov.clicked.connect(self._on_copy_card_override)
		self.btn_paste_ov.clicked.connect(self._on_paste_card_override)
		self.btn_reset_ov.clicked.connect(self._on_reset_card_override)

		for b in (
			self.btn_read_card_ov,
			self.btn_live_sync,
			self.btn_orient_normal,
			self.btn_copy_ov,
			self.btn_paste_ov,
			self.btn_reset_ov,
		):
			top_row.addWidget(b)
		ov_lay.addLayout(top_row)

		grid = QtWidgets.QGridLayout()

		def _add_slider_spin(row_i, label, key, s_min, s_max, scale, decimals, suffix, default_val):
			sld = QtWidgets.QSlider(QtCore.Qt.Horizontal)
			sld.setRange(int(s_min), int(s_max))
			sld.setValue(int(round(default_val * scale)))
			sp = QtWidgets.QDoubleSpinBox()
			sp.setRange(float(s_min) / scale, float(s_max) / scale)
			sp.setDecimals(decimals)
			sp.setSingleStep(1.0 / scale if scale >= 10 else 5.0)
			sp.setSuffix(suffix)
			sp.setValue(float(default_val))

			def _from_slider(iv):
				if self._syncing_ui:
					return
				self._syncing_ui = True
				sp.setValue(float(iv) / scale)
				self._syncing_ui = False
				self._apply_single_card_override_patch({key: float(iv) / scale})

			def _from_spin(fv):
				if self._syncing_ui:
					return
				self._syncing_ui = True
				sld.setValue(int(round(float(fv) * scale)))
				self._syncing_ui = False
				self._apply_single_card_override_patch({key: float(fv)})

			sld.valueChanged.connect(_from_slider)
			sp.valueChanged.connect(_from_spin)
			grid.addWidget(QtWidgets.QLabel(label), row_i, 0)
			grid.addWidget(sld, row_i, 1)
			grid.addWidget(sp, row_i, 2)
			return sld, sp

		self.sld_ov_width, self.sp_ov_width = _add_slider_spin(0, "单卡宽度倍率:", "width_scale", 20, 300, 100.0, 2, " x", 1.0)
		self.sld_ov_twist, self.sp_ov_twist = _add_slider_spin(1, "单卡扭转偏移:", "twist_offset_deg", -180, 180, 1.0, 1, " °", 0.0)
		self.sld_ov_twist_tip, self.sp_ov_twist_tip = _add_slider_spin(2, "发梢追加扭转:", "twist_tip_offset_deg", -180, 180, 1.0, 1, " °", 0.0)
		self.sld_ov_tilt, self.sp_ov_tilt = _add_slider_spin(3, "单卡法线倾角:", "tilt_offset_deg", -45, 45, 1.0, 1, " °", 0.0)
		self.sld_ov_arch, self.sp_ov_arch = _add_slider_spin(4, "单卡拱高倍率:", "arch_scale", 0, 300, 100.0, 2, " x", 1.0)

		uv_ov_row = QtWidgets.QHBoxLayout()
		self.cmb_ov_uv_slot = QtWidgets.QComboBox()
		self.cmb_ov_uv_slot.currentIndexChanged.connect(self._on_ov_uv_slot_changed)
		self.cmb_ov_flip_u = QtWidgets.QComboBox()
		self.cmb_ov_flip_u.addItem("水平镜像: 跟随图层", None)
		self.cmb_ov_flip_u.addItem("强制正向", False)
		self.cmb_ov_flip_u.addItem("强制水平镜像", True)
		self.cmb_ov_flip_u.currentIndexChanged.connect(self._on_ov_flip_u_changed)

		uv_ov_row.addWidget(QtWidgets.QLabel("单卡 UV 槽位:"))
		uv_ov_row.addWidget(self.cmb_ov_uv_slot, 1)
		uv_ov_row.addWidget(self.cmb_ov_flip_u, 1)

		ov_lay.addLayout(grid)
		ov_lay.addLayout(uv_ov_row)
		lay.addWidget(ov_box)

		# 2B. 曲线间插值补片 (Fill / Fill Plus + 头皮防穿插)
		fill_box = QtWidgets.QGroupBox("2. 曲线间插值补片 (Fill / Fill Plus + 头皮防穿插外推)")
		f_lay = QtWidgets.QGridLayout(fill_box)

		self.sp_fill_count = QtWidgets.QSpinBox()
		self.sp_fill_count.setRange(1, 32)
		self.sp_fill_count.setValue(3)

		self.cmb_fill_mode = QtWidgets.QComboBox()
		self.cmb_fill_mode.addItem("顺序链式 Fill (2+ 曲线按选择顺序)", "chain")
		self.cmb_fill_mode.addItem("空间体积 Fill Plus (3+ 曲线免排序)", "volume")

		self.cb_fill_collide = QtWidgets.QCheckBox("头皮防穿插外推")
		self.cb_fill_collide.setChecked(True)
		self.sp_fill_offset = QtWidgets.QDoubleSpinBox()
		self.sp_fill_offset.setRange(0.0, 2.0)
		self.sp_fill_offset.setDecimals(2)
		self.sp_fill_offset.setSingleStep(0.05)
		self.sp_fill_offset.setSuffix(" cm")
		self.sp_fill_offset.setValue(0.15)
		self.cb_fill_blend_ov = QtWidgets.QCheckBox("混合两端单卡覆写")
		self.cb_fill_blend_ov.setChecked(True)

		self.btn_fill_cards = QtWidgets.QPushButton("曲线间插值补片 (弹窗实时调数)")
		self.btn_fill_cards.setStyleSheet("font-weight: bold; background-color: #2d6a4f; color: white; padding: 6px;")
		self.btn_fill_cards.clicked.connect(self._on_open_fill_popup)

		f_lay.addWidget(QtWidgets.QLabel("补片数:"), 0, 0)
		f_lay.addWidget(self.sp_fill_count, 0, 1)
		f_lay.addWidget(QtWidgets.QLabel("模式:"), 0, 2)
		f_lay.addWidget(self.cmb_fill_mode, 0, 3, 1, 2)
		f_lay.addWidget(self.cb_fill_collide, 1, 0, 1, 2)
		f_lay.addWidget(self.sp_fill_offset, 1, 2)
		f_lay.addWidget(self.cb_fill_blend_ov, 1, 3)
		f_lay.addWidget(self.btn_fill_cards, 1, 4)
		lay.addWidget(fill_box)

		# 2C. 高频曲线精修工具集
		crv_box = QtWidgets.QGroupBox("3. 高频曲线精修工具集（就地修改 CV 并原地热更新发片）")
		crv_lay = QtWidgets.QGridLayout(crv_box)

		self.btn_crv_mirror = QtWidgets.QPushButton("X 轴镜像复制")
		self.btn_crv_extend = QtWidgets.QPushButton("延长发梢 (+15%)")
		self.btn_crv_reduce = QtWidgets.QPushButton("缩短发梢 (-15%)")
		self.btn_crv_smooth = QtWidgets.QPushButton("平滑曲线 (锁发根)")
		self.btn_crv_fix_root = QtWidgets.QPushButton("修正发根朝向头皮")
		self.btn_edge_to_crv = QtWidgets.QPushButton("选中多边形边 → 曲线发片")

		self.sp_smooth_pin_root = QtWidgets.QSpinBox()
		self.sp_smooth_pin_root.setRange(0, 3)
		self.sp_smooth_pin_root.setValue(1)
		self.sp_smooth_pin_root.setPrefix("锁根 CV: ")

		self.btn_crv_mirror.clicked.connect(self._on_mirror_selected_curves)
		self.btn_crv_extend.clicked.connect(lambda: self._on_modify_curves("extend"))
		self.btn_crv_reduce.clicked.connect(lambda: self._on_modify_curves("reduce"))
		self.btn_crv_smooth.clicked.connect(lambda: self._on_modify_curves("smooth"))
		self.btn_crv_fix_root.clicked.connect(lambda: self._on_modify_curves("fix_root_to_scalp"))
		self.btn_edge_to_crv.clicked.connect(self._on_edges_to_layer_curves)

		crv_lay.addWidget(self.btn_crv_mirror, 0, 0)
		crv_lay.addWidget(self.btn_crv_extend, 0, 1)
		crv_lay.addWidget(self.btn_crv_reduce, 0, 2)
		crv_lay.addWidget(self.btn_crv_smooth, 0, 3)
		crv_lay.addWidget(self.btn_crv_fix_root, 1, 0, 1, 2)
		crv_lay.addWidget(self.btn_edge_to_crv, 1, 2)
		crv_lay.addWidget(self.sp_smooth_pin_root, 1, 3)
		lay.addWidget(crv_box)
		lay.addStretch(1)
		return w

	def _build_subtab_layer_geometry(self):
		w = QtWidgets.QWidget()
		lay = QtWidgets.QVBoxLayout(w)

		geo_box = QtWidgets.QGroupBox("截面拓扑、动态长度细分与曲率防自交校正（Phase 4 升级）")
		g_lay = QtWidgets.QGridLayout(geo_box)

		self.cmb_profile = QtWidgets.QComboBox()
		self.cmb_profile.addItem("V-Arc 折弧 (MetaHuman 推荐)", "v_arc")
		self.cmb_profile.addItem("U-Arc 圆弧 (4列立体)", "u_arc")
		self.cmb_profile.addItem("Flat 平面 (碎发/极低模)", "flat")
		self.cmb_profile.addItem("Cross 十字交叉 (蓬松体积)", "cross")
		self.cmb_profile.addItem("Tube 封闭管状 (立体束)", "tube")
		self.cmb_profile.addItem("Braid 三股麻花辫", "braid")
		self.cmb_profile.addItem("Custom 自定义 2D 截面", "custom")

		self.sp_arch_depth = QtWidgets.QDoubleSpinBox()
		self.sp_arch_depth.setRange(0.0, 2.0)
		self.sp_arch_depth.setDecimals(3)
		self.sp_arch_depth.setSingleStep(0.02)

		self.sp_len_segs = QtWidgets.QSpinBox()
		self.sp_len_segs.setRange(1, 32)

		self.sp_bend_bias = QtWidgets.QDoubleSpinBox()
		self.sp_bend_bias.setRange(0.0, 0.95)
		self.sp_bend_bias.setDecimals(2)
		self.sp_bend_bias.setSingleStep(0.05)

		self.sp_tube_sides = QtWidgets.QSpinBox()
		self.sp_tube_sides.setRange(3, 12)
		self.sp_tube_sides.setValue(4)
		self.sp_braid_turns = QtWidgets.QDoubleSpinBox()
		self.sp_braid_turns.setRange(0.5, 12.0)
		self.sp_braid_turns.setDecimals(1)
		self.sp_braid_turns.setValue(3.0)
		self.btn_edit_custom_profile = QtWidgets.QPushButton("编辑自定义截面...")
		self.btn_edit_custom_profile.clicked.connect(self._on_edit_custom_profile)

		self.cb_dyn_divs = QtWidgets.QCheckBox("按弧长动态分段 (省面)")
		self.sp_target_seg_cm = QtWidgets.QDoubleSpinBox()
		self.sp_target_seg_cm.setRange(0.3, 10.0)
		self.sp_target_seg_cm.setDecimals(2)
		self.sp_target_seg_cm.setSuffix(" cm")
		self.sp_target_seg_cm.setValue(2.0)

		self.cb_curv_corr = QtWidgets.QCheckBox("曲率防自交校正")
		self.cb_curv_corr.setChecked(True)
		self.sp_curv_strength = QtWidgets.QDoubleSpinBox()
		self.sp_curv_strength.setRange(0.0, 1.0)
		self.sp_curv_strength.setDecimals(2)
		self.sp_curv_strength.setSingleStep(0.1)
		self.sp_curv_strength.setValue(0.65)

		g_lay.addWidget(QtWidgets.QLabel("发片截面:"), 0, 0)
		g_lay.addWidget(self.cmb_profile, 0, 1)
		g_lay.addWidget(QtWidgets.QLabel("弧度拱高 (cm):"), 0, 2)
		g_lay.addWidget(self.sp_arch_depth, 0, 3)
		g_lay.addWidget(QtWidgets.QLabel("固定分段数:"), 1, 0)
		g_lay.addWidget(self.sp_len_segs, 1, 1)
		g_lay.addWidget(QtWidgets.QLabel("曲率自适应 (BendBias):"), 1, 2)
		g_lay.addWidget(self.sp_bend_bias, 1, 3)
		g_lay.addWidget(QtWidgets.QLabel("Tube 边数 / 编发圈数:"), 2, 0)
		tb_row = QtWidgets.QHBoxLayout()
		tb_row.addWidget(self.sp_tube_sides)
		tb_row.addWidget(self.sp_braid_turns)
		g_lay.addLayout(tb_row, 2, 1)
		g_lay.addWidget(self.btn_edit_custom_profile, 2, 2, 1, 2)
		g_lay.addWidget(self.cb_dyn_divs, 3, 0)
		g_lay.addWidget(self.sp_target_seg_cm, 3, 1)
		g_lay.addWidget(self.cb_curv_corr, 3, 2)
		g_lay.addWidget(self.sp_curv_strength, 3, 3)
		lay.addWidget(geo_box)

		w_box = QtWidgets.QGroupBox("宽度 / 扭转多点渐变曲线（双击加点 · 右键删点 · 双击点重置）")
		w_lay = QtWidgets.QVBoxLayout(w_box)
		w_top = QtWidgets.QHBoxLayout()
		self.sp_width_cm = QtWidgets.QDoubleSpinBox()
		self.sp_width_cm.setRange(0.02, 20.0)
		self.sp_width_cm.setDecimals(3)
		self.sp_width_cm.setSuffix(" cm")

		self.sp_width_rand = QtWidgets.QDoubleSpinBox()
		self.sp_width_rand.setRange(0.0, 0.9)
		self.sp_width_rand.setDecimals(2)

		self.sp_seed = QtWidgets.QSpinBox()
		self.sp_seed.setRange(0, 999999)

		w_top.addWidget(QtWidgets.QLabel("基础宽度:"))
		w_top.addWidget(self.sp_width_cm)
		w_top.addWidget(QtWidgets.QLabel("宽度随机 (±比例):"))
		w_top.addWidget(self.sp_width_rand)
		w_top.addWidget(QtWidgets.QLabel("随机种子:"))
		w_top.addWidget(self.sp_seed)
		w_lay.addLayout(w_top)

		ramp_row = QtWidgets.QHBoxLayout()
		self.ramp_width = ProceduralRampWidget(
			default_points=[[0.0, 1.0], [0.5, 0.9], [1.0, 0.2]],
			y_min=0.05,
			y_max=1.5,
			line_color=(92, 184, 148),
			title_label="Width Ramp (宽度曲线)",
		)
		self.ramp_twist = ProceduralRampWidget(
			default_points=[[0.0, 0.0], [1.0, 1.0]],
			y_min=-1.0,
			y_max=1.5,
			line_color=(110, 175, 235),
			title_label="Twist Ramp (扭转分布)",
		)
		ramp_row.addWidget(self.ramp_width, 1)
		ramp_row.addWidget(self.ramp_twist, 1)
		w_lay.addLayout(ramp_row)
		lay.addWidget(w_box)

		ori_box = QtWidgets.QGroupBox("头皮贴合与防翻转扭转")
		o_lay = QtWidgets.QGridLayout(ori_box)
		self.sp_scalp_blend = QtWidgets.QDoubleSpinBox()
		self.sp_scalp_blend.setRange(0.0, 1.0)
		self.sp_scalp_blend.setDecimals(2)
		self.sp_root_embed = QtWidgets.QDoubleSpinBox()
		self.sp_root_embed.setRange(-2.0, 2.0)
		self.sp_root_embed.setDecimals(3)
		self.sp_root_embed.setSuffix(" cm")
		self.sp_twist = QtWidgets.QDoubleSpinBox()
		self.sp_twist.setRange(-180.0, 180.0)
		self.sp_twist.setSuffix(" °")
		self.sp_twist_tip = QtWidgets.QDoubleSpinBox()
		self.sp_twist_tip.setRange(-180.0, 180.0)
		self.sp_twist_tip.setSuffix(" °")
		self.sp_twist_rand = QtWidgets.QDoubleSpinBox()
		self.sp_twist_rand.setRange(0.0, 90.0)
		self.sp_twist_rand.setSuffix(" °")
		self.sp_tilt = QtWidgets.QDoubleSpinBox()
		self.sp_tilt.setRange(-45.0, 45.0)
		self.sp_tilt.setSuffix(" °")

		o_lay.addWidget(QtWidgets.QLabel("头皮法线对齐权重:"), 0, 0)
		o_lay.addWidget(self.sp_scalp_blend, 0, 1)
		o_lay.addWidget(QtWidgets.QLabel("发根内插深度:"), 0, 2)
		o_lay.addWidget(self.sp_root_embed, 0, 3)
		o_lay.addWidget(QtWidgets.QLabel("整体扭转:"), 1, 0)
		o_lay.addWidget(self.sp_twist, 1, 1)
		o_lay.addWidget(QtWidgets.QLabel("发梢追加扭转:"), 1, 2)
		o_lay.addWidget(self.sp_twist_tip, 1, 3)
		o_lay.addWidget(QtWidgets.QLabel("随机扭转 (±):"), 2, 0)
		o_lay.addWidget(self.sp_twist_rand, 2, 1)
		o_lay.addWidget(QtWidgets.QLabel("法线倾角 Tilt:"), 2, 2)
		o_lay.addWidget(self.sp_tilt, 2, 3)
		lay.addWidget(ori_box)

		self.btn_apply_geo = QtWidgets.QPushButton("应用形态参数并无损重建当前层")
		self.btn_apply_geo.setMinimumHeight(36)
		self.btn_apply_geo.setStyleSheet("font-weight: bold; background-color: #2d6a4f; color: white;")
		self.btn_apply_geo.clicked.connect(self._on_rebuild_current_from_curves)
		lay.addWidget(self.btn_apply_geo)
		lay.addStretch(1)
		return w

	# ---------------- Tab 3 (Phase 1 大升级) ----------------
	def _build_tab_uv(self):
		w = QtWidgets.QWidget()
		lay = QtWidgets.QVBoxLayout(w)
		lay.setSpacing(6)

		# Alpha 自动切壳参数条
		alpha_box = QtWidgets.QGroupBox("Alpha 通道自动识别发束 UV 槽位（纯 NumPy，免编译）")
		a_lay = QtWidgets.QHBoxLayout(alpha_box)
		alpha_def = self.spec_data.get("alpha_uv_detect_defaults", {})

		self.btn_load_uv_tex = QtWidgets.QPushButton("1. 加载发片贴图...")
		self.btn_load_uv_tex.clicked.connect(self._on_load_uv_texture)

		self.btn_detect_alpha_uv = QtWidgets.QPushButton("2. Alpha 自动识别槽位")
		self.btn_detect_alpha_uv.setStyleSheet("font-weight: bold; background-color: #2d6a4f; color: white; padding: 5px 10px;")
		self.btn_detect_alpha_uv.clicked.connect(self._on_detect_uv_shells_from_alpha)

		self.sp_alpha_thresh = QtWidgets.QDoubleSpinBox()
		self.sp_alpha_thresh.setRange(0.01, 0.95)
		self.sp_alpha_thresh.setDecimals(2)
		self.sp_alpha_thresh.setSingleStep(0.02)
		self.sp_alpha_thresh.setValue(float(alpha_def.get("alpha_threshold", 0.05)))

		self.sp_alpha_dilate = QtWidgets.QSpinBox()
		self.sp_alpha_dilate.setRange(0, 16)
		self.sp_alpha_dilate.setSuffix(" px")
		self.sp_alpha_dilate.setValue(int(alpha_def.get("dilate_px", 2)))

		self.sp_alpha_pad = QtWidgets.QDoubleSpinBox()
		self.sp_alpha_pad.setRange(0.0, 20.0)
		self.sp_alpha_pad.setDecimals(1)
		self.sp_alpha_pad.setSuffix(" px")
		self.sp_alpha_pad.setValue(float(alpha_def.get("padding_px", 1.0)))

		self.btn_assign_mat = QtWidgets.QPushButton("赋予双面预览材质")
		self.btn_assign_mat.clicked.connect(self._on_assign_preview_shader)

		a_lay.addWidget(self.btn_load_uv_tex)
		a_lay.addWidget(self.btn_detect_alpha_uv)
		a_lay.addWidget(QtWidgets.QLabel("阈值:"))
		a_lay.addWidget(self.sp_alpha_thresh)
		a_lay.addWidget(QtWidgets.QLabel("聚丝半径:"))
		a_lay.addWidget(self.sp_alpha_dilate)
		a_lay.addWidget(QtWidgets.QLabel("留白:"))
		a_lay.addWidget(self.sp_alpha_pad)
		a_lay.addStretch(1)
		a_lay.addWidget(self.btn_assign_mat)
		lay.addWidget(alpha_box)

		top_split = QtWidgets.QHBoxLayout()
		left_col = QtWidgets.QVBoxLayout()
		self.uv_canvas = UVAtlasCanvasWidget()
		self.uv_canvas.slotSelected.connect(self._on_canvas_slot_clicked)
		self.uv_canvas.slotsStructureChanged.connect(self._on_canvas_slots_merged)
		left_col.addWidget(self.uv_canvas, 1)

		view_row = QtWidgets.QHBoxLayout()
		self.btn_uv_mode_rgb = QtWidgets.QPushButton("RGB")
		self.btn_uv_mode_rgb.setCheckable(True)
		self.btn_uv_mode_rgb.setChecked(True)
		self.btn_uv_mode_alpha = QtWidgets.QPushButton("Alpha")
		self.btn_uv_mode_alpha.setCheckable(True)
		self.btn_uv_mode_rgb.clicked.connect(lambda: self._on_uv_view_mode("rgb"))
		self.btn_uv_mode_alpha.clicked.connect(lambda: self._on_uv_view_mode("alpha"))

		self.btn_uv_reset_view = QtWidgets.QPushButton("重置视图")
		self.btn_uv_reset_view.clicked.connect(self.uv_canvas.reset_view)
		self.btn_uv_reset_merge = QtWidgets.QPushButton("重置合并")
		self.btn_uv_reset_merge.clicked.connect(self.uv_canvas.reset_merges)

		self.cb_click_assign_uv = QtWidgets.QCheckBox("单击即赋选中发片")
		self.cb_click_assign_uv.setChecked(True)

		view_row.addWidget(self.btn_uv_mode_rgb)
		view_row.addWidget(self.btn_uv_mode_alpha)
		view_row.addWidget(self.btn_uv_reset_view)
		view_row.addWidget(self.btn_uv_reset_merge)
		view_row.addStretch(1)
		view_row.addWidget(self.cb_click_assign_uv)
		left_col.addLayout(view_row)

		lbl_gesture = QtWidgets.QLabel("提示：滚轮缩放 · 中键/Alt+左键平移 · Shift+左键划线合并碎壳 · Ctrl+左键划线拆分")
		lbl_gesture.setStyleSheet("color: #9aa5b1; font-size: 11px;")
		left_col.addWidget(lbl_gesture)

		split_row = QtWidgets.QHBoxLayout()
		for cnt in (4, 6, 8):
			b = QtWidgets.QPushButton(f"等分 {cnt} 条")
			b.clicked.connect(lambda _=False, n=cnt: self._on_quick_split_uv(n))
			split_row.addWidget(b)
		self.btn_rand_uv_keep = QtWidgets.QPushButton("保持分布随机化 UV")
		self.btn_rand_uv_keep.setToolTip("借鉴 GS CurveTools：保持现有各槽位发片数量占比，仅随机重排归属卡片")
		self.btn_rand_uv_keep.clicked.connect(lambda: self._on_randomize_uvs(preserve_density=True))
		self.btn_rand_uv_uni = QtWidgets.QPushButton("均匀随机化 UV")
		self.btn_rand_uv_uni.clicked.connect(lambda: self._on_randomize_uvs(preserve_density=False))
		split_row.addWidget(self.btn_rand_uv_keep)
		split_row.addWidget(self.btn_rand_uv_uni)
		left_col.addLayout(split_row)
		top_split.addLayout(left_col, 3)

		right_col = QtWidgets.QVBoxLayout()
		self.tbl_uv_slots = QtWidgets.QTableWidget(0, 6)
		self.tbl_uv_slots.setHorizontalHeaderLabels(["启用", "槽位名", "U_min", "U_max", "权重", "参考宽"])
		self.tbl_uv_slots.horizontalHeader().setStretchLastSection(True)
		self.tbl_uv_slots.setColumnWidth(0, 40)
		self.tbl_uv_slots.setColumnWidth(1, 80)
		self.tbl_uv_slots.setColumnWidth(2, 56)
		self.tbl_uv_slots.setColumnWidth(3, 56)
		self.tbl_uv_slots.setColumnWidth(4, 46)
		self.tbl_uv_slots.itemChanged.connect(self._on_uv_table_edited)
		right_col.addWidget(self.tbl_uv_slots, 1)

		preset_row = QtWidgets.QHBoxLayout()
		self.btn_save_uv_json = QtWidgets.QPushButton("保存图集预设(JSON)")
		self.btn_load_uv_json = QtWidgets.QPushButton("加载图集预设")
		self.btn_save_uv_json.clicked.connect(self._on_save_uv_preset)
		self.btn_load_uv_json.clicked.connect(self._on_load_uv_preset)
		preset_row.addWidget(self.btn_save_uv_json)
		preset_row.addWidget(self.btn_load_uv_json)
		right_col.addLayout(preset_row)
		top_split.addLayout(right_col, 2)
		lay.addLayout(top_split, 1)

		cfg_box = QtWidgets.QGroupBox("MetaHuman 双 UV 分配规则")
		c_lay = QtWidgets.QGridLayout(cfg_box)
		self.cmb_uv_mode = QtWidgets.QComboBox()
		self.cmb_uv_mode.addItem("按权重随机分配", "weighted_random")
		self.cmb_uv_mode.addItem("按发片宽度自动匹配槽位", "width_match")
		self.cmb_uv_mode.addItem("锁定首个启用槽位", "single")

		self.sp_flip_u = QtWidgets.QDoubleSpinBox()
		self.sp_flip_u.setRange(0.0, 1.0)
		self.sp_flip_u.setDecimals(2)

		self.cb_root_top = QtWidgets.QCheckBox("UV0 Root 在纹理顶部 (Maya V_max / UE V=0)")
		self.cb_root_top.setChecked(True)
		self.cb_root_top.toggled.connect(self.uv_canvas.set_root_at_top)

		self.cmb_uv1_mode = QtWidgets.QComboBox()
		self.cmb_uv1_mode.addItem("发根头皮 UV (MetaHuman rootUV 标准)", "root_point")
		self.cmb_uv1_mode.addItem("逐顶点头皮投影 UV1", "per_vertex")

		c_lay.addWidget(QtWidgets.QLabel("UV0 分配策略:"), 0, 0)
		c_lay.addWidget(self.cmb_uv_mode, 0, 1)
		c_lay.addWidget(QtWidgets.QLabel("随机水平镜像概率:"), 0, 2)
		c_lay.addWidget(self.sp_flip_u, 0, 3)
		c_lay.addWidget(self.cb_root_top, 1, 0, 1, 2)
		c_lay.addWidget(QtWidgets.QLabel("UV1 (rootUV):"), 1, 2)
		c_lay.addWidget(self.cmb_uv1_mode, 1, 3)
		lay.addWidget(cfg_box)
		return w

	# ---------------- Tab 4 ----------------
	def _build_tab_export(self):
		w = QtWidgets.QWidget()
		lay = QtWidgets.QVBoxLayout(w)

		post_box = QtWidgets.QGroupBox("1. 法线传递、RGBA 顶点色与发片微调")
		p_lay = QtWidgets.QGridLayout(post_box)
		self.sp_proxy_blend = QtWidgets.QDoubleSpinBox()
		self.sp_proxy_blend.setRange(0.0, 1.0)
		self.sp_proxy_blend.setDecimals(2)
		self.sp_proxy_blend.setValue(0.85)
		self.btn_transfer_norm = QtWidgets.QPushButton("一键法线传递并锁定法线")
		self.btn_toggle_norm = QtWidgets.QPushButton("切换法线显示")
		self.btn_toggle_norm.setCheckable(True)
		self.btn_transfer_norm.clicked.connect(self._on_transfer_normals)
		self.btn_toggle_norm.toggled.connect(self._on_toggle_normals)

		self.cmb_vc_preset = QtWidgets.QComboBox()
		for k in self.spec_data.get("vertex_color_presets", {}):
			self.cmb_vc_preset.addItem(k, k)
		self.btn_refresh_vc = QtWidgets.QPushButton("一键刷新顶点色")
		self.btn_toggle_vc = QtWidgets.QPushButton("切换顶点色预览")
		self.btn_toggle_vc.setCheckable(True)
		self.btn_refresh_vc.clicked.connect(self._on_refresh_vertex_colors)
		self.btn_toggle_vc.toggled.connect(self._on_toggle_vcolors)

		p_lay.addWidget(QtWidgets.QLabel("代理法线混合:"), 0, 0)
		p_lay.addWidget(self.sp_proxy_blend, 0, 1)
		p_lay.addWidget(self.btn_transfer_norm, 0, 2)
		p_lay.addWidget(self.btn_toggle_norm, 0, 3)
		p_lay.addWidget(QtWidgets.QLabel("顶点色规范预设:"), 1, 0)
		p_lay.addWidget(self.cmb_vc_preset, 1, 1)
		p_lay.addWidget(self.btn_refresh_vc, 1, 2)
		p_lay.addWidget(self.btn_toggle_vc, 1, 3)

		hg_row = QtWidgets.QHBoxLayout()
		self.btn_sel_src_crv = QtWidgets.QPushButton("选中发片/面 → 精准反选源曲线")
		self.btn_sel_roots = QtWidgets.QPushButton("一键选发根顶点")
		self.btn_sel_tips = QtWidgets.QPushButton("一键选发梢顶点")
		self.btn_reassign_uv = QtWidgets.QPushButton("选中面改到当前 UV 槽位")
		self.btn_sel_src_crv.clicked.connect(lambda: mayaio.select_source_curves_from_selection())
		self.btn_sel_roots.clicked.connect(lambda: mayaio.select_card_roots_or_tips(self._all_layer_meshes(), "roots"))
		self.btn_sel_tips.clicked.connect(lambda: mayaio.select_card_roots_or_tips(self._all_layer_meshes(), "tips"))
		self.btn_reassign_uv.clicked.connect(self._on_reassign_selected_uv)
		for b in (self.btn_sel_src_crv, self.btn_sel_roots, self.btn_sel_tips, self.btn_reassign_uv):
			hg_row.addWidget(b)
		p_lay.addLayout(hg_row, 2, 0, 1, 4)
		lay.addWidget(post_box)

		lod_box = QtWidgets.QGroupBox("2. MetaHuman 多级 LOD 与 UE5 双模式导出 (Option C 兼容)")
		l_lay = QtWidgets.QGridLayout(lod_box)
		self.btn_gen_lods = QtWidgets.QPushButton("一键生成 LOD0 / LOD1 / LOD2 网格")
		self.btn_gen_lods.clicked.connect(self._on_generate_lods)
		self.cb_preserve_ext_lod0 = QtWidgets.QCheckBox("LOD0 保留外部精修原模")
		self.cb_preserve_ext_lod0.setChecked(bool(self.spec_data.get("bridge_defaults", {}).get("preserve_external_lod0", True)))
		self.lbl_lod_info = QtWidgets.QLabel("LOD 状态：尚未生成（导出时也可直接按当前发片层合并输出）")

		self.cmb_export_mode = QtWidgets.QComboBox()
		self.cmb_export_mode.addItem("双模式同时导出 (*_Mesh.fbx + *_GroomCards.fbx)", "both")
		self.cmb_export_mode.addItem("仅独立发片网格 FBX (Static / Skeletal Mesh)", "standalone_mesh")
		self.cmb_export_mode.addItem("仅 UE5 Groom Asset Cards FBX", "groom_cards")

		self.cb_z_up = QtWidgets.QCheckBox("Z-Up 导出 (UE5 标准)")
		self.cb_z_up.setChecked(True)
		self.cb_include_lods = QtWidgets.QCheckBox("包含已生成的 LOD 组")
		self.cb_include_lods.setChecked(True)

		self.le_fbx_out = QtWidgets.QLineEdit()
		self.le_fbx_out.setPlaceholderText("选择 UE5 FBX 导出路径...")
		self.btn_browse_fbx = QtWidgets.QPushButton("浏览...")
		self.btn_browse_fbx.clicked.connect(self._on_browse_fbx)

		l_lay.addWidget(self.btn_gen_lods, 0, 0)
		l_lay.addWidget(self.cb_preserve_ext_lod0, 0, 1)
		l_lay.addWidget(self.lbl_lod_info, 0, 2, 1, 2)
		l_lay.addWidget(QtWidgets.QLabel("UE5 资产形态:"), 1, 0)
		l_lay.addWidget(self.cmb_export_mode, 1, 1)
		l_lay.addWidget(self.cb_z_up, 1, 2)
		l_lay.addWidget(self.cb_include_lods, 1, 3)
		l_lay.addWidget(QtWidgets.QLabel("FBX 输出路径:"), 2, 0)
		l_lay.addWidget(self.le_fbx_out, 2, 1, 1, 2)
		l_lay.addWidget(self.btn_browse_fbx, 2, 3)
		lay.addWidget(lod_box)

		val_box = QtWidgets.QGroupBox("3. MetaHuman 规范体检报告")
		v_lay = QtWidgets.QVBoxLayout(val_box)
		self.tbl_report = QtWidgets.QTableWidget(0, 5)
		self.tbl_report.setHorizontalHeaderLabels(["状态", "检查项", "实测数据", "MetaHuman 规范", "修复建议"])
		self.tbl_report.horizontalHeader().setStretchLastSection(True)
		self.tbl_report.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
		self.tbl_report.setColumnWidth(0, 58)
		self.tbl_report.setColumnWidth(1, 145)
		self.tbl_report.setColumnWidth(2, 165)
		self.tbl_report.setColumnWidth(3, 175)
		v_lay.addWidget(self.tbl_report)
		lay.addWidget(val_box, 1)

		act_row = QtWidgets.QHBoxLayout()
		self.btn_validate = QtWidgets.QPushButton("1. MetaHuman 规范体检")
		self.btn_validate.setMinimumHeight(38)
		self.btn_export_fbx = QtWidgets.QPushButton("2. 一键导出 UE5 FBX")
		self.btn_export_fbx.setMinimumHeight(38)
		self.btn_export_fbx.setStyleSheet("font-weight: bold; background-color: #2d6a4f; color: white;")
		self.btn_validate.clicked.connect(self._on_validate)
		self.btn_export_fbx.clicked.connect(self._on_export_fbx)
		act_row.addWidget(self.btn_validate)
		act_row.addWidget(self.btn_export_fbx)
		lay.addLayout(act_row)
		return w

	# ------------------------------------------------------------------
	# 状态同步与数据绑定
	# ------------------------------------------------------------------

	def _refresh_plugin_bridge_status(self):
		self._plugin_status = adapters.detect_installed_plugins()
		for key, lbl, btn in (
			("gs_curvetools", self.lbl_gs_status, self.btn_launch_gs),
			("haircard_creator", self.lbl_hcc_status, self.btn_launch_hcc),
		):
			info = self._plugin_status.get(key, {})
			installed = bool(info.get("installed"))
			loaded = bool(info.get("loaded"))
			title = info.get("label", key)
			if loaded:
				lbl.setText(f"{title}: 已加载")
				lbl.setStyleSheet("color: #68d391; font-weight: bold;")
				btn.setEnabled(True)
			elif installed:
				lbl.setText(f"{title}: 已安装")
				lbl.setStyleSheet("color: #90cdf4; font-weight: bold;")
				btn.setEnabled(True)
			else:
				lbl.setText(f"{title}: 未安装")
				lbl.setStyleSheet("color: #a0aec0;")
				btn.setEnabled(False)

	def _pick_mesh_to(self, line_edit):
		sel = cmds.ls(selection=True, long=True) or []
		for n in sel:
			if cmds.nodeType(n) == "mesh" or cmds.listRelatives(n, shapes=True, type="mesh"):
				line_edit.setText(n)
				self.lbl_status.setText(f"已绑定网格: {n}")
				return
		QtWidgets.QMessageBox.information(self, "提示", "请先在视口或大纲中选中一个多边形网格。")

	def _sync_from_scene_if_any(self):
		scene_layers = mayaio.list_scene_layers()
		if scene_layers:
			self.layers = [l["config"] for l in scene_layers]
		bound_scalp, bound_proxy = mayaio.get_scene_bound_scalp_and_proxy()
		if bound_scalp and not self.le_scalp.text().strip():
			self.le_scalp.setText(bound_scalp)
		if bound_proxy and not self.le_proxy.text().strip():
			self.le_proxy.setText(bound_proxy)

	def _all_layer_meshes(self):
		return [l["mesh"] for l in mayaio.list_scene_layers() if l.get("mesh")]

	def _current_layer(self):
		if 0 <= self.current_layer_idx < len(self.layers):
			return self.layers[self.current_layer_idx]
		return None

	def _refresh_layer_list(self):
		self._syncing_ui = True
		try:
			scene_map = {l["config"].name: l for l in mayaio.list_scene_layers()}
			self.lst_layers.clear()
			for cfg in self.layers:
				info = scene_map.get(cfg.name)
				src_tag = _SOURCE_TAG_LABELS.get(getattr(cfg, "source_kind", "procedural"), "程序")
				if info:
					st = info["stats"]
					suffix = f"  [{src_tag} | {st.get('cards', 0)}片 / {st.get('triangles', 0):,}面]"
				else:
					suffix = "  [未生成]"
				self.lst_layers.addItem(f"{cfg.name} ({cfg.role}){suffix}")
			if self.layers:
				idx = max(0, min(self.current_layer_idx, len(self.layers) - 1))
				self.current_layer_idx = idx
				self.lst_layers.setCurrentRow(idx)
		finally:
			self._syncing_ui = False

	def _load_layer_to_ui(self):
		cfg = self._current_layer()
		if not cfg:
			return
		self._syncing_ui = True
		try:
			self.sp_sample_ratio.setValue(cfg.sample_ratio * 100.0)
			self.sp_max_strands.setValue(cfg.max_strands)
			self.sp_min_spacing.setValue(cfg.min_root_spacing_cm)
			self.cb_enable_clump.setChecked(cfg.enable_clumping)
			self.sp_clump_count.setValue(cfg.clump_count)

			p_idx = self.cmb_profile.findData(cfg.profile)
			if p_idx >= 0:
				self.cmb_profile.setCurrentIndex(p_idx)
			self.sp_arch_depth.setValue(cfg.arch_depth)
			self.sp_len_segs.setValue(cfg.length_segments)
			self.sp_bend_bias.setValue(cfg.bend_bias)
			self.sp_width_cm.setValue(cfg.width_cm)
			self.sp_width_rand.setValue(cfg.width_random)
			self.sp_seed.setValue(cfg.seed)
			self.ramp_width.set_points(cfg.width_ramp)
			self.ramp_twist.set_points(getattr(cfg, "twist_ramp", [[0.0, 0.0], [1.0, 1.0]]))
			self.sp_tube_sides.setValue(int(getattr(cfg, "tube_sides", 4)))
			self.sp_braid_turns.setValue(float(getattr(cfg, "braid_turns", 3.0)))
			self.cb_dyn_divs.setChecked(bool(getattr(cfg, "dynamic_divisions", False)))
			self.sp_target_seg_cm.setValue(float(getattr(cfg, "target_segment_cm", 2.0)))
			self.cb_curv_corr.setChecked(bool(getattr(cfg, "curvature_correction", True)))
			self.sp_curv_strength.setValue(float(getattr(cfg, "curvature_strength", 0.65)))

			self.sp_scalp_blend.setValue(cfg.scalp_normal_blend)
			self.sp_root_embed.setValue(cfg.root_embed_cm)
			self.sp_twist.setValue(cfg.twist_deg)
			self.sp_twist_tip.setValue(cfg.twist_tip_deg)
			self.sp_twist_rand.setValue(cfg.twist_random_deg)
			self.sp_tilt.setValue(cfg.tilt_deg)

			u_idx = self.cmb_uv_mode.findData(cfg.uv_assign_mode)
			if u_idx >= 0:
				self.cmb_uv_mode.setCurrentIndex(u_idx)
			self.sp_flip_u.setValue(cfg.flip_u_prob)
			self.cb_root_top.setChecked(cfg.root_at_top_maya)
			self.uv_canvas.set_root_at_top(cfg.root_at_top_maya)
			u1_idx = self.cmb_uv1_mode.findData(cfg.uv1_mode)
			if u1_idx >= 0:
				self.cmb_uv1_mode.setCurrentIndex(u1_idx)
		finally:
			self._syncing_ui = False
		self._refresh_uv_table_and_canvas(reset_merge=False)

	def _save_ui_to_current_layer(self):
		cfg = self._current_layer()
		if not cfg or self._syncing_ui:
			return
		cfg.sample_ratio = self.sp_sample_ratio.value() / 100.0
		cfg.max_strands = self.sp_max_strands.value()
		cfg.min_root_spacing_cm = self.sp_min_spacing.value()
		cfg.enable_clumping = self.cb_enable_clump.isChecked()
		cfg.clump_count = self.sp_clump_count.value()

		cfg.profile = self.cmb_profile.currentData()
		cfg.arch_depth = self.sp_arch_depth.value()
		cfg.length_segments = self.sp_len_segs.value()
		cfg.bend_bias = self.sp_bend_bias.value()
		cfg.width_cm = self.sp_width_cm.value()
		cfg.width_random = self.sp_width_rand.value()
		cfg.seed = self.sp_seed.value()
		cfg.width_ramp = self.ramp_width.points()
		cfg.twist_ramp = self.ramp_twist.points()
		cfg.tube_sides = self.sp_tube_sides.value()
		cfg.braid_turns = self.sp_braid_turns.value()
		cfg.dynamic_divisions = self.cb_dyn_divs.isChecked()
		cfg.target_segment_cm = self.sp_target_seg_cm.value()
		cfg.curvature_correction = self.cb_curv_corr.isChecked()
		cfg.curvature_strength = self.sp_curv_strength.value()

		cfg.scalp_normal_blend = self.sp_scalp_blend.value()
		cfg.root_embed_cm = self.sp_root_embed.value()
		cfg.twist_deg = self.sp_twist.value()
		cfg.twist_tip_deg = self.sp_twist_tip.value()
		cfg.twist_random_deg = self.sp_twist_rand.value()
		cfg.tilt_deg = self.sp_tilt.value()

		cfg.uv_assign_mode = self.cmb_uv_mode.currentData()
		cfg.flip_u_prob = self.sp_flip_u.value()
		cfg.root_at_top_maya = self.cb_root_top.isChecked()
		cfg.uv1_mode = self.cmb_uv1_mode.currentData()

		vc_key = self.cmb_vc_preset.currentData()
		if vc_key in self.spec_data.get("vertex_color_presets", {}):
			cfg.vertex_color_map = dict(self.spec_data["vertex_color_presets"][vc_key])

	def _refresh_uv_table_and_canvas(self, reset_merge=False):
		cfg = self._current_layer()
		active = set(cfg.uv_slot_indices) if cfg else set()
		self._syncing_ui = True
		try:
			self.tbl_uv_slots.setRowCount(len(self.uv_slots))
			for r, sl in enumerate(self.uv_slots):
				chk = QtWidgets.QTableWidgetItem()
				chk.setFlags(QtCore.Qt.ItemIsUserCheckable | QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable)
				chk.setCheckState(QtCore.Qt.Checked if r in active else QtCore.Qt.Unchecked)
				self.tbl_uv_slots.setItem(r, 0, chk)
				name_it = QtWidgets.QTableWidgetItem(sl.name)
				name_it.setToolTip(f"U:[{sl.u_min:.3f}, {sl.u_max:.3f}]  V:[{sl.v_min:.3f}, {sl.v_max:.3f}]")
				self.tbl_uv_slots.setItem(r, 1, name_it)
				self.tbl_uv_slots.setItem(r, 2, QtWidgets.QTableWidgetItem(f"{sl.u_min:.3f}"))
				self.tbl_uv_slots.setItem(r, 3, QtWidgets.QTableWidgetItem(f"{sl.u_max:.3f}"))
				self.tbl_uv_slots.setItem(r, 4, QtWidgets.QTableWidgetItem(f"{sl.weight:.2f}"))
				self.tbl_uv_slots.setItem(r, 5, QtWidgets.QTableWidgetItem(f"{sl.width_hint:.2f}"))
		finally:
			self._syncing_ui = False
		self.uv_canvas.set_data(
			self.uv_slots,
			active_indices=active,
			selected_idx=min(self.uv_canvas._selected_idx, max(0, len(self.uv_slots) - 1)),
			reset_merge=reset_merge,
		)
		self._refresh_single_card_uv_combo()

	def _refresh_single_card_uv_combo(self):
		if not hasattr(self, "cmb_ov_uv_slot"):
			return
		prev_data = self.cmb_ov_uv_slot.currentData()
		self._syncing_ui = True
		try:
			self.cmb_ov_uv_slot.clear()
			self.cmb_ov_uv_slot.addItem("跟随图层规则", None)
			for idx, sl in enumerate(self.uv_slots):
				self.cmb_ov_uv_slot.addItem(f"{idx}: {sl.name}", idx)
			if prev_data is not None:
				found = self.cmb_ov_uv_slot.findData(prev_data)
				if found >= 0:
					self.cmb_ov_uv_slot.setCurrentIndex(found)
		finally:
			self._syncing_ui = False

	# ------------------------------------------------------------------
	# Phase 4 自定义截面、图层显隐/着色模式、视口透明与 WorkspaceControl 停靠
	# ------------------------------------------------------------------

	def _on_edit_custom_profile(self):
		cfg = self._current_layer()
		if not cfg:
			return
		dlg = CustomProfileDialog(
			getattr(cfg, "custom_profile_elements", None),
			self.spec_data.get("custom_profile_presets", {}),
			parent=self,
		)
		if dlg.exec() == QtWidgets.QDialog.Accepted:
			cfg.custom_profile_elements = dlg.result_elements()
			idx = self.cmb_profile.findData("custom")
			if idx >= 0:
				self.cmb_profile.setCurrentIndex(idx)
			self.lbl_status.setText("已更新自定义 2D 发片截面，点击「应用形态参数并无损重建当前层」即可生效。")

	def _on_set_layer_display(self, show_cards=None, show_curves=None, frozen=None):
		cfg = self._current_layer()
		if not cfg:
			return
		ok = mayaio.set_layer_display_state(
			cfg.name,
			show_cards=show_cards,
			show_curves=show_curves,
			frozen=frozen,
		)
		if ok:
			self.lbl_status.setText(f"已更新图层「{cfg.name}」的视口显示/冻结状态。")

	def _on_toggle_color_mode(self, checked):
		cnt = mayaio.toggle_layer_color_mode(enabled=checked)
		if checked:
			self.btn_color_mode.setStyleSheet("font-weight: bold; background-color: #b7791f; color: white;")
			self.lbl_status.setText(f"已开启图层着色模式（Color Mode，覆盖 {cnt} 个发片层，关闭可一键还原原材质）。")
		else:
			self.btn_color_mode.setStyleSheet("")
			self.lbl_status.setText(f"已关闭图层着色模式，还原 {cnt} 个发片层的原有渲染材质。")

	def _on_viewport_transparency_changed(self, _idx):
		mode = self.cmb_vp_trans.currentData()
		if not mode:
			return
		_, val = mayaio.set_viewport_transparency_mode(mode)
		self.lbl_status.setText(f"已切换 Maya 视口透明排序模式为「{mode}」(algorithm={val})。")

	def _on_dock_to_maya_workspace(self):
		if cmds.about(batch=True):
			return
		dock_to_maya_workspace(self)

	# ------------------------------------------------------------------
	# Phase 3 视口交互笔刷与 VP2 X-Ray 叠加事件槽
	# ------------------------------------------------------------------

	def _collect_brush_options(self):
		return {
			"radius_px": self.sp_brush_radius.value(),
			"strength": self.sp_brush_strength.value(),
			"lock_length": self.cb_brush_lock_len.isChecked(),
			"backstop": self.cb_brush_backstop.isChecked(),
			"collide_offset_cm": self.sp_fill_offset.value(),
			"freeze_root_count": self.sp_brush_freeze_root.value(),
			"freeze_tip_count": self.sp_brush_freeze_tip.value(),
			"place_num_cvs": self.sp_place_cvs.value(),
		}

	def _sync_brush_options_if_loaded(self, *_):
		try:
			if cmds.pluginInfo("ZionHairCardContexts", q=True, loaded=True) or cmds.pluginInfo("ZionHairCardContexts.py", q=True, loaded=True):
				cfg = self._current_layer()
				mayaio.configure_interactive_brush_session(
					layer_name=cfg.name if cfg else "Base_Dense",
					layer_config=cfg,
					uv_slots=self.uv_slots,
					scalp_mesh=self.le_scalp.text().strip() or None,
					proxy_mesh=self.le_proxy.text().strip() or None,
					proxy_normal_blend=self.sp_proxy_blend.value(),
					**self._collect_brush_options(),
				)
		except Exception:
			pass

	def _on_brush_stroke_finished(self, msg):
		self._refresh_layer_list()
		self._update_hud_stats()
		if self.btn_xray_toggle.isChecked():
			cfg = self._current_layer()
			if cfg:
				try:
					mayaio.refresh_xray_overlay_for_layer(cfg.name, enabled=True)
				except Exception:
					pass
		if msg:
			self.lbl_status.setText(str(msg))

	def _on_activate_brush(self, brush_mode):
		try:
			cfg = self._current_layer()
			layer_name = cfg.name if cfg else "Base_Dense"
			mayaio.activate_interactive_brush(
				brush_mode,
				layer_name,
				cfg,
				self.uv_slots,
				scalp_mesh=self.le_scalp.text().strip() or None,
				proxy_mesh=self.le_proxy.text().strip() or None,
				proxy_normal_blend=self.sp_proxy_blend.value(),
				brush_options=self._collect_brush_options(),
				on_change_callback=self._on_brush_stroke_finished,
			)
			self.btn_brush_place.setChecked(brush_mode == "place")
			self.btn_brush_sculpt.setChecked(brush_mode == "sculpt")
			self.btn_brush_twist.setChecked(brush_mode == "twist_width")
			tips = {
				"place": "已激活「头皮直绘发片」：在头皮网格上按住左键拖拽即可直接画出发片曲线。",
				"sculpt": "已激活「曲线雕刻笔刷」：左键拖拽梳发，按住 B + 左键左右拖动实时调整半径。",
				"twist_width": "已激活「拖拽调扭转/宽度」：左右拖调扭转，Shift+拖调宽度，Ctrl+拖调发梢扭转。",
				"select": "已退出发片交互笔刷并恢复 Maya 选择工具。",
			}
			self.lbl_status.setText(tips.get(brush_mode, "已切换工具。"))
		except Exception as exc:
			self.btn_brush_place.setChecked(False)
			self.btn_brush_sculpt.setChecked(False)
			self.btn_brush_twist.setChecked(False)
			QtWidgets.QMessageBox.warning(self, "视口笔刷启动失败", str(exc))

	def _on_toggle_xray_overlay(self, checked):
		try:
			cfg = self._current_layer()
			if not cfg:
				return
			cnt = mayaio.refresh_xray_overlay_for_layer(cfg.name, enabled=checked)
			if checked:
				self.btn_xray_toggle.setStyleSheet("font-weight: bold; background-color: #2b6cb0; color: white;")
				self.lbl_status.setText(f"已开启 VP2 X-Ray 置顶显示（{cnt} 条发片曲线）。")
			else:
				self.btn_xray_toggle.setStyleSheet("")
				self.lbl_status.setText("已关闭 VP2 X-Ray 置顶显示。")
		except Exception as exc:
			self.btn_xray_toggle.setChecked(False)
			QtWidgets.QMessageBox.warning(self, "X-Ray 叠加失败", str(exc))

	# ------------------------------------------------------------------
	# Phase 2 单卡覆写、实时 CV 联动、Fill 补片与曲线精修事件槽
	# ------------------------------------------------------------------

	def _schedule_live_flush(self):
		if not self._live_flush_timer.isActive():
			self._live_flush_timer.start()

	def _flush_live_curve_sync(self):
		if not self._live_sync.active:
			return
		dirty = self._live_sync.consume_dirty_indices()
		if not dirty:
			return
		layer_name = self._live_sync.layer_name
		cfg = next((l for l in self.layers if l.name == layer_name), None)
		if cfg is None:
			return
		self._live_sync.begin_flush()
		try:
			scalp = self.le_scalp.text().strip() or None
			proxy = self.le_proxy.text().strip() or None
			mayaio.update_cards_inplace(
				layer_name,
				dirty,
				cfg,
				self.uv_slots,
				scalp_mesh=scalp,
				proxy_mesh=proxy,
				proxy_normal_blend=self.sp_proxy_blend.value(),
				update_uv0=True,
			)
		finally:
			self._live_sync.end_flush()

	def _on_toggle_live_sync(self, checked):
		if checked:
			cfg = self._current_layer()
			if not cfg:
				self.btn_live_sync.setChecked(False)
				return
			watched = self._live_sync.start(cfg.name)
			if watched <= 0:
				self.btn_live_sync.setChecked(False)
				self.btn_live_sync.setText("视口 CV 实时联动: 关闭")
				QtWidgets.QMessageBox.information(self, "提示", f"发片层「{cfg.name}」尚未生成源曲线，请先生成发片层。")
				return
			self.btn_live_sync.setText(f"视口 CV 实时联动: 开启 ({watched}条)")
			self.btn_live_sync.setStyleSheet("font-weight: bold; background-color: #2b6cb0; color: white;")
			self.lbl_status.setText(f"已开启「{cfg.name}」实时 CV 联动，直接拖拽源曲线 CV 即可实时预览发片变化。")
		else:
			self._live_sync.stop()
			self._live_flush_timer.stop()
			self.btn_live_sync.setText("视口 CV 实时联动: 关闭")
			self.btn_live_sync.setStyleSheet("")
			self.lbl_status.setText("已关闭视口 CV 实时联动。")

	def _load_override_dict_to_ui(self, ov):
		norm = core.normalize_card_override(ov)
		self._syncing_ui = True
		try:
			self.sp_ov_width.setValue(norm["width_scale"])
			self.sld_ov_width.setValue(int(round(norm["width_scale"] * 100.0)))
			self.sp_ov_twist.setValue(norm["twist_offset_deg"])
			self.sld_ov_twist.setValue(int(round(norm["twist_offset_deg"])))
			self.sp_ov_twist_tip.setValue(norm["twist_tip_offset_deg"])
			self.sld_ov_twist_tip.setValue(int(round(norm["twist_tip_offset_deg"])))
			self.sp_ov_tilt.setValue(norm["tilt_offset_deg"])
			self.sld_ov_tilt.setValue(int(round(norm["tilt_offset_deg"])))
			self.sp_ov_arch.setValue(norm["arch_scale"])
			self.sld_ov_arch.setValue(int(round(norm["arch_scale"] * 100.0)))
			uv_i = self.cmb_ov_uv_slot.findData(norm["uv_slot_index"])
			self.cmb_ov_uv_slot.setCurrentIndex(uv_i if uv_i >= 0 else 0)
			fl_i = self.cmb_ov_flip_u.findData(norm["flip_u"])
			self.cmb_ov_flip_u.setCurrentIndex(fl_i if fl_i >= 0 else 0)
		finally:
			self._syncing_ui = False

	def _on_read_selected_card_override(self):
		resolved = mayaio.resolve_selected_cards_and_curves()
		if not resolved:
			QtWidgets.QMessageBox.information(self, "提示", "请先在视口中选中发片层的源曲线或发片面。")
			return
		first_crv = resolved[0]["curves"][0]
		ov = mayaio.get_curve_card_override(first_crv)
		self._load_override_dict_to_ui(ov)
		total_sel = sum(len(b["curves"]) for b in resolved)
		self.lbl_status.setText(f"已读取选中单卡覆写（共选中 {total_sel} 张发片，拖动滑块即实时原地热更新）。")

	def _apply_single_card_override_patch(self, patch):
		try:
			scalp = self.le_scalp.text().strip() or None
			proxy = self.le_proxy.text().strip() or None
			cnt = mayaio.apply_override_to_selected_cards(
				patch,
				self.uv_slots,
				scalp_mesh=scalp,
				proxy_mesh=proxy,
				proxy_normal_blend=self.sp_proxy_blend.value(),
			)
			if cnt > 0:
				self.lbl_status.setText(f"已原地热更新 {cnt} 张发片的单卡覆写。")
		except Exception:
			pass

	def _on_ov_uv_slot_changed(self, _idx):
		if self._syncing_ui:
			return
		self._apply_single_card_override_patch({"uv_slot_index": self.cmb_ov_uv_slot.currentData()})

	def _on_ov_flip_u_changed(self, _idx):
		if self._syncing_ui:
			return
		self._apply_single_card_override_patch({"flip_u": self.cmb_ov_flip_u.currentData()})

	def _on_copy_card_override(self):
		resolved = mayaio.resolve_selected_cards_and_curves()
		if not resolved:
			QtWidgets.QMessageBox.information(self, "提示", "请先选中一张发片或源曲线作为复制来源。")
			return
		self._override_clipboard = mayaio.get_curve_card_override(resolved[0]["curves"][0])
		self._load_override_dict_to_ui(self._override_clipboard)
		self.lbl_status.setText("已复制选中单卡的覆写参数。")

	def _on_paste_card_override(self):
		if not self._override_clipboard:
			QtWidgets.QMessageBox.information(self, "提示", "剪贴板为空，请先点击「复制覆写」。")
			return
		try:
			cnt = mayaio.apply_override_to_selected_cards(
				self._override_clipboard,
				self.uv_slots,
				scalp_mesh=self.le_scalp.text().strip() or None,
				proxy_mesh=self.le_proxy.text().strip() or None,
				proxy_normal_blend=self.sp_proxy_blend.value(),
			)
			self.lbl_status.setText(f"已将单卡覆写粘贴并热更新到 {cnt} 张发片。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "粘贴覆写失败", str(exc))

	def _on_reset_card_override(self):
		try:
			cnt = mayaio.apply_override_to_selected_cards(
				dict(core.DEFAULT_CARD_OVERRIDE),
				self.uv_slots,
				scalp_mesh=self.le_scalp.text().strip() or None,
				proxy_mesh=self.le_proxy.text().strip() or None,
				proxy_normal_blend=self.sp_proxy_blend.value(),
			)
			self._load_override_dict_to_ui(core.DEFAULT_CARD_OVERRIDE)
			self.lbl_status.setText(f"已重置 {cnt} 张发片的单卡覆写。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "重置覆写失败", str(exc))

	def _on_orient_cards_to_scalp(self):
		try:
			scalp = self.le_scalp.text().strip() or None
			proxy = self.le_proxy.text().strip() or None
			cnt = mayaio.orient_selected_cards_to_scalp_normal(
				scalp,
				self.uv_slots,
				proxy_mesh=proxy,
				proxy_normal_blend=self.sp_proxy_blend.value(),
			)
			self.lbl_status.setText(f"已将 {cnt} 张发片正面法线对齐到头皮表面法线。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "对齐头皮法线失败", str(exc))

	def _on_open_fill_popup(self):
		try:
			cfg = self._current_layer()
			if not cfg:
				return
			resolved = mayaio.resolve_selected_cards_and_curves()
			target_batch = next((b for b in resolved if b["layer"]["config"].name == cfg.name), None)
			if target_batch is None and resolved:
				target_batch = resolved[0]
				cfg = target_batch["layer"]["config"]
			guide_curves = target_batch["curves"] if target_batch else []
			if len(guide_curves) < 2:
				raise RuntimeError("请先至少选中 2 条发片源曲线（或 2 张发片）再执行曲线间插值补片。")

			if self._fill_popup is not None and isValid(self._fill_popup):
				self._fill_popup.close()

			self._fill_session = {
				"layer_name": cfg.name,
				"layer_config": cfg,
				"guide_curves": list(guide_curves),
				"created_curves": [],
			}

			def _apply_fill(count, mode, collide, offset_cm):
				sess = self._fill_session
				if not sess:
					return ""
				res = mayaio.fill_cards_between_selected_curves(
					sess["layer_name"],
					sess["layer_config"],
					self.uv_slots,
					fill_count=count,
					mode=mode,
					blend_overrides=self.cb_fill_blend_ov.isChecked(),
					collide_scalp=collide,
					collide_offset_cm=offset_cm,
					scalp_mesh=self.le_scalp.text().strip() or None,
					proxy_mesh=self.le_proxy.text().strip() or None,
					proxy_normal_blend=self.sp_proxy_blend.value(),
					guide_curves=sess["guide_curves"],
					replace_curves=sess["created_curves"],
				)
				sess["created_curves"] = res["created_curves"]
				self._refresh_layer_list()
				self._update_hud_stats()
				msg = f"已插入 {len(res['created_curves'])} 片（当前层共 {res['stats']['cards']} 片）"
				self.lbl_status.setText(msg)
				return msg

			def _cancel_fill():
				sess = self._fill_session
				if not sess:
					return
				for c in sess["created_curves"]:
					if c and cmds.objExists(c):
						cmds.delete(c)
				sess["created_curves"] = []
				mayaio.build_or_rebuild_layer(
					sess["layer_config"],
					self.uv_slots,
					strands=None,
					scalp_mesh=self.le_scalp.text().strip() or None,
					proxy_mesh=self.le_proxy.text().strip() or None,
					proxy_normal_blend=self.sp_proxy_blend.value(),
				)
				self._refresh_layer_list()
				self._update_hud_stats()
				self.lbl_status.setText("已取消插值补片并还原。")

			init_msg = _apply_fill(
				self.sp_fill_count.value(),
				self.cmb_fill_mode.currentData(),
				self.cb_fill_collide.isChecked(),
				self.sp_fill_offset.value(),
			)
			self._fill_popup = FillCountPopup(
				self.sp_fill_count.value(),
				self.cmb_fill_mode.currentData(),
				self.cb_fill_collide.isChecked(),
				self.sp_fill_offset.value(),
				apply_callback=_apply_fill,
				cancel_callback=_cancel_fill,
				parent=self,
			)
			self._fill_popup.lbl_info.setText(init_msg)
			self._fill_popup.show()
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "插值补片失败", str(exc))

	def _on_mirror_selected_curves(self):
		try:
			created = mayaio.mirror_selected_curves_in_layer(
				self.uv_slots,
				scalp_mesh=self.le_scalp.text().strip() or None,
				proxy_mesh=self.le_proxy.text().strip() or None,
				proxy_normal_blend=self.sp_proxy_blend.value(),
			)
			self._refresh_layer_list()
			self._update_hud_stats()
			self.lbl_status.setText(f"已完成 X 轴镜像复制，新增 {len(created)} 片发卡。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "镜像复制失败", str(exc))

	def _on_modify_curves(self, action):
		try:
			cnt = mayaio.modify_selected_curves_shape(
				action,
				self.uv_slots,
				factor=0.15,
				pin_root_count=self.sp_smooth_pin_root.value(),
				collide_scalp=self.cb_fill_collide.isChecked(),
				collide_offset_cm=self.sp_fill_offset.value(),
				scalp_mesh=self.le_scalp.text().strip() or None,
				proxy_mesh=self.le_proxy.text().strip() or None,
				proxy_normal_blend=self.sp_proxy_blend.value(),
			)
			self.lbl_status.setText(f"已完成曲线形态操作「{action}」并热更新 {cnt} 张发片。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "曲线编辑失败", str(exc))

	def _on_edges_to_layer_curves(self):
		try:
			self._save_ui_to_current_layer()
			cfg = self._current_layer()
			if not cfg:
				return
			crvs, _, st = mayaio.convert_selected_edges_to_layer_curves(
				cfg,
				self.uv_slots,
				scalp_mesh=self.le_scalp.text().strip() or None,
				proxy_mesh=self.le_proxy.text().strip() or None,
				proxy_normal_blend=self.sp_proxy_blend.value(),
			)
			self._refresh_layer_list()
			self._update_hud_stats()
			self.lbl_status.setText(f"已从多边形边生成 {len(crvs)} 条曲线发片（当前层共 {st['cards']} 片）。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "多边形边转曲线失败", str(exc))

	def _update_hud_stats(self):
		scene_layers = mayaio.list_scene_layers()
		total_cards = sum(int(l["stats"].get("cards", 0)) for l in scene_layers)
		total_tris = sum(int(l["stats"].get("triangles", 0)) for l in scene_layers)
		budget = int(self.spec_data["lod_presets"]["LOD0"]["budget_tris_max"])
		self.lbl_hud_stats.setText(f"已生成层: {len(scene_layers)} | 发片数: {total_cards} | 总三角面: {total_tris:,} / {budget:,} (LOD0)")
		self.prog_budget.setMaximum(budget)
		self.prog_budget.setValue(min(budget, total_tris))

	# ------------------------------------------------------------------
	# Phase 0 外部桥接事件槽
	# ------------------------------------------------------------------

	def _on_launch_external(self, plugin_key):
		try:
			adapters.launch_external_plugin(plugin_key)
			self._refresh_plugin_bridge_status()
			self.lbl_status.setText(f"已打开外部精修插件: {plugin_key}")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "启动外部插件失败", str(exc))

	def _on_ingest_external_selected(self):
		try:
			self._save_ui_to_current_layer()
			cfg = self._current_layer()
			if not cfg:
				return
			mode = self.cmb_ingest_mode.currentData()
			scalp = self.le_scalp.text().strip() or None
			proxy = self.le_proxy.text().strip() or None
			res = adapters.ingest_from_external_source(
				cfg,
				source_kind="auto",
				mode=mode,
				scalp_mesh=scalp,
				proxy_mesh=proxy,
				proxy_normal_blend=self.sp_proxy_blend.value(),
				uv_slots=self.uv_slots,
				auto_fix_uv_root_top=self.cb_auto_fix_uv_root.isChecked(),
				extract_curves=self.cb_ext_extract_curves.isChecked(),
			)
			self._refresh_layer_list()
			self._update_hud_stats()
			tag = _SOURCE_TAG_LABELS.get(res["source_kind"], res["source_kind"])
			st = res["stats"]
			self.lbl_status.setText(f"已接管 [{tag}] 到图层「{cfg.name}」：{st['cards']} 片 / {st['triangles']:,} 三角面，MetaHuman 通道已补全。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "外部发片接管失败", str(exc))

	def _on_ingest_all_hcc(self):
		try:
			self._save_ui_to_current_layer()
			cfg = self._current_layer()
			scalp = self.le_scalp.text().strip() or None
			proxy = self.le_proxy.text().strip() or None
			imported = adapters.ingest_all_hcc_collections(
				base_layer_template=cfg,
				scalp_mesh=scalp,
				proxy_mesh=proxy,
				proxy_normal_blend=self.sp_proxy_blend.value(),
				auto_fix_uv_root_top=self.cb_auto_fix_uv_root.isChecked(),
				extract_curves=self.cb_ext_extract_curves.isChecked(),
			)
			self._sync_from_scene_if_any()
			self._refresh_layer_list()
			self._load_layer_to_ui()
			self._update_hud_stats()
			total_cards = sum(int(item["stats"]["cards"]) for item in imported)
			self.lbl_status.setText(f"已一键接管 {len(imported)} 个 HairCardCreator 集合，共 {total_cards} 片。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "导入 HairCardCreator 集合失败", str(exc))

	def _on_refresh_external_layer(self):
		try:
			self._save_ui_to_current_layer()
			cfg = self._current_layer()
			if not cfg:
				return
			scalp = self.le_scalp.text().strip() or None
			proxy = self.le_proxy.text().strip() or None
			_, st = mayaio.refresh_external_layer_metahuman_data(
				cfg.name,
				cfg,
				scalp_mesh=scalp,
				proxy_mesh=proxy,
				proxy_normal_blend=self.sp_proxy_blend.value(),
				auto_fix_uv_root_top=self.cb_auto_fix_uv_root.isChecked(),
			)
			self._refresh_layer_list()
			self._update_hud_stats()
			self.lbl_status.setText(f"已刷新外部层「{cfg.name}」的 UV1(rootUV)、RGBA 顶点色与头壳锁法线（{st['cards']} 片）。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "刷新外部层失败", str(exc))

	def _on_export_curves_for_external(self):
		try:
			cfg = self._current_layer()
			if not cfg:
				return
			scalp = self.le_scalp.text().strip() or None
			grp, crvs = adapters.export_layer_curves_for_external(cfg.name, scalp_mesh=scalp, select_exported=True)
			self.lbl_status.setText(f"已送出 {len(crvs)} 条曲线至 {grp}（已选中，可直接点击 GS CurveCard 或 HCC Convert Curves）。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "送出曲线失败", str(exc))

	# ------------------------------------------------------------------
	# Phase 1 Alpha UV 与交互式画布事件槽
	# ------------------------------------------------------------------

	def _on_uv_view_mode(self, mode):
		self.btn_uv_mode_rgb.setChecked(mode == "rgb")
		self.btn_uv_mode_alpha.setChecked(mode == "alpha")
		self.uv_canvas.set_display_mode(mode)

	def _on_detect_uv_shells_from_alpha(self):
		alpha_arr = self.uv_canvas.alpha_array()
		if alpha_arr is None:
			self._on_load_uv_texture()
			alpha_arr = self.uv_canvas.alpha_array()
			if alpha_arr is None:
				return
		cfg = self._current_layer()
		base_w = float(cfg.width_cm) if cfg else 2.2
		detected = core.detect_uv_shells_from_alpha(
			alpha_arr,
			alpha_threshold=self.sp_alpha_thresh.value(),
			dilate_px=self.sp_alpha_dilate.value(),
			padding_px=self.sp_alpha_pad.value(),
			base_width_cm=base_w,
		)
		if not detected:
			QtWidgets.QMessageBox.information(self, "未识别到发束", "当前阈值下未检测到有效发束岛，请适当降低 Alpha 阈值或更换贴图。")
			return
		self.uv_slots = detected
		if cfg:
			cfg.uv_slot_indices = list(range(len(self.uv_slots)))
		self._refresh_uv_table_and_canvas(reset_merge=True)
		self.lbl_status.setText(f"已从贴图 Alpha 自动识别 {len(self.uv_slots)} 个发束 UV 槽位（Shift 划线可合并碎壳）。")

	def _on_canvas_slot_clicked(self, idx):
		if not (0 <= idx < len(self.uv_slots)):
			return
		self.tbl_uv_slots.selectRow(idx)
		if self.cb_click_assign_uv.isChecked():
			cnt = mayaio.reassign_selected_faces_uv_slot(
				self.uv_slots[idx],
				root_at_top_maya=self.cb_root_top.isChecked(),
			)
			if cnt > 0:
				self.lbl_status.setText(f"已单击将选中发片（{cnt} 个 UV 点）赋给槽位「{self.uv_slots[idx].name}」。")

	def _on_canvas_slots_merged(self, merged_slots):
		self.uv_slots = list(merged_slots)
		cfg = self._current_layer()
		if cfg:
			cfg.uv_slot_indices = list(range(len(self.uv_slots)))
		self._refresh_uv_table_and_canvas(reset_merge=False)
		self.lbl_status.setText(f"已更新合并/拆分后的 UV 槽位结构（当前共 {len(self.uv_slots)} 个槽位）。")

	def _on_randomize_uvs(self, preserve_density=True):
		meshes = self._all_layer_meshes()
		if not meshes:
			QtWidgets.QMessageBox.information(self, "提示", "场景中尚未生成或接管发片网格。")
			return
		cfg = self._current_layer()
		allowed = cfg.uv_slot_indices if (cfg and cfg.uv_slot_indices) else list(range(len(self.uv_slots)))
		cnt = mayaio.randomize_cards_uv_slots(
			meshes,
			self.uv_slots,
			allowed_indices=allowed,
			preserve_density=preserve_density,
			flip_u_prob=self.sp_flip_u.value(),
		)
		mode_txt = "保持原分布" if preserve_density else "均匀随机"
		self.lbl_status.setText(f"已完成 {cnt} 张发片的 UV0 随机化（{mode_txt}）。")

	# ------------------------------------------------------------------
	# 图层 / 批量生成 / 常规事件槽
	# ------------------------------------------------------------------

	def _on_layer_selected(self, row):
		if self._syncing_ui or row < 0 or row >= len(self.layers):
			return
		self._save_ui_to_current_layer()
		self.current_layer_idx = row
		self._load_layer_to_ui()

	def _on_add_layer(self):
		idx = len(self.layers) + 1
		new_cfg = core.CardLayerConfig(name=f"Layer_{idx:02d}", role="Mid", layer_depth=0.5)
		self.layers.append(new_cfg)
		self.current_layer_idx = len(self.layers) - 1
		self._refresh_layer_list()
		self._load_layer_to_ui()

	def _on_dup_layer(self):
		cur = self._current_layer()
		if not cur:
			return
		self._save_ui_to_current_layer()
		cloned = core.CardLayerConfig.from_dict(cur.to_dict())
		cloned.name = f"{cur.name}_Copy"
		cloned.seed = cur.seed + 17
		self.layers.append(cloned)
		self.current_layer_idx = len(self.layers) - 1
		self._refresh_layer_list()
		self._load_layer_to_ui()

	def _on_del_layer(self):
		if len(self.layers) <= 1:
			return
		self.layers.pop(self.current_layer_idx)
		self.current_layer_idx = max(0, self.current_layer_idx - 1)
		self._refresh_layer_list()
		self._load_layer_to_ui()

	def _on_browse_abc(self):
		path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "选择 Groom / XGen Alembic (.abc)", "", "Alembic (*.abc)")
		if path:
			self.le_src_abc.setText(path)
			self.rb_src_abc.setChecked(True)

	def _on_extract_and_build_current(self):
		try:
			self._save_ui_to_current_layer()
			cfg = self._current_layer()
			if not cfg:
				return
			abc_path = self.le_src_abc.text().strip() if self.rb_src_abc.isChecked() else None
			strands = mayaio.extract_strands_from_maya_selection(
				prefer_guides=self.cb_prefer_guides.isChecked(),
				abc_path=abc_path,
			)
			scalp = self.le_scalp.text().strip() or None
			proxy = self.le_proxy.text().strip() or None
			_, stats = mayaio.build_or_rebuild_layer(
				cfg,
				self.uv_slots,
				strands=strands,
				scalp_mesh=scalp,
				proxy_mesh=proxy,
				proxy_normal_blend=self.sp_proxy_blend.value(),
			)
			self._refresh_layer_list()
			self._update_hud_stats()
			self.lbl_status.setText(f"已生成发片层「{cfg.name}」：{stats['cards']} 片 / {stats['triangles']:,} 三角面")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "提取生成失败", str(exc))

	def _on_rebuild_current_from_curves(self):
		try:
			self._save_ui_to_current_layer()
			cfg = self._current_layer()
			if not cfg:
				return
			scalp = self.le_scalp.text().strip() or None
			proxy = self.le_proxy.text().strip() or None
			_, stats = mayaio.build_or_rebuild_layer(
				cfg,
				self.uv_slots,
				strands=None,
				scalp_mesh=scalp,
				proxy_mesh=proxy,
				proxy_normal_blend=self.sp_proxy_blend.value(),
			)
			self._refresh_layer_list()
			self._update_hud_stats()
			self.lbl_status.setText(f"已无损重建「{cfg.name}」：{stats['cards']} 片 / {stats['triangles']:,} 三角面")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "重建失败", str(exc))

	def _on_rebuild_all(self):
		self._save_ui_to_current_layer()
		scalp = self.le_scalp.text().strip() or None
		proxy = self.le_proxy.text().strip() or None
		rebuilt = 0
		for cfg in self.layers:
			if getattr(cfg, "source_kind", "procedural") != "procedural":
				continue
			try:
				mayaio.build_or_rebuild_layer(
					cfg,
					self.uv_slots,
					strands=None,
					scalp_mesh=scalp,
					proxy_mesh=proxy,
					proxy_normal_blend=self.sp_proxy_blend.value(),
				)
				rebuilt += 1
			except Exception:
				continue
		self._refresh_layer_list()
		self._update_hud_stats()
		self.lbl_status.setText(f"已无损重建 {rebuilt} 个程序化发片层（外部精修层保持原样）。")

	def _on_uv_table_edited(self, item):
		if self._syncing_ui:
			return
		r = item.row()
		if not (0 <= r < len(self.uv_slots)):
			return
		sl = self.uv_slots[r]
		try:
			sl.name = self.tbl_uv_slots.item(r, 1).text().strip() or sl.name
			sl.u_min = max(0.0, min(1.0, float(self.tbl_uv_slots.item(r, 2).text())))
			sl.u_max = max(sl.u_min + 1e-3, min(1.0, float(self.tbl_uv_slots.item(r, 3).text())))
			sl.weight = max(0.01, float(self.tbl_uv_slots.item(r, 4).text()))
			sl.width_hint = max(0.05, float(self.tbl_uv_slots.item(r, 5).text()))
		except (ValueError, AttributeError):
			pass
		cfg = self._current_layer()
		if cfg:
			active = []
			for row_i in range(self.tbl_uv_slots.rowCount()):
				chk = self.tbl_uv_slots.item(row_i, 0)
				if chk and chk.checkState() == QtCore.Qt.Checked:
					active.append(row_i)
			cfg.uv_slot_indices = active
		self.uv_canvas.set_data(self.uv_slots, active_indices=(cfg.uv_slot_indices if cfg else []), selected_idx=r)

	def _on_quick_split_uv(self, count):
		step = 1.0 / float(count)
		self.uv_slots = [
			core.UVSlot(name=f"Strip_{i + 1}", u_min=i * step, v_min=0.0, u_max=(i + 1) * step, v_max=1.0, weight=1.0, width_hint=2.0 - i * (1.5 / max(1, count - 1)))
			for i in range(count)
		]
		cfg = self._current_layer()
		if cfg:
			cfg.uv_slot_indices = list(range(count))
		self._refresh_uv_table_and_canvas(reset_merge=True)

	def _on_load_uv_texture(self):
		path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "选择发片贴图", "", "Images (*.png *.tga *.jpg *.tif *.exr)")
		if path:
			self.uv_canvas.load_texture(path)
			self.lbl_status.setText(f"已加载发片贴图：{os.path.basename(path)}（可直接点击「Alpha 自动识别槽位」）")

	def _on_assign_preview_shader(self):
		meshes = self._all_layer_meshes()
		if not meshes:
			QtWidgets.QMessageBox.information(self, "提示", "场景中尚未生成或接管发片网格。")
			return
		mayaio.assign_preview_shader(meshes, texture_path=self.uv_canvas.texture_path(), use_embedded_alpha=True)
		self.lbl_status.setText("已为当前发片层赋予双面实时预览材质。")

	def _on_save_uv_preset(self):
		path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "保存 UV 图集预设", "", "JSON (*.json)")
		if path:
			with open(path, "w", encoding="utf-8") as f:
				json.dump([s.to_dict() for s in self.uv_slots], f, ensure_ascii=False, indent="\t")
			self.lbl_status.setText(f"已保存 UV 图集预设: {path}")

	def _on_load_uv_preset(self):
		path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "加载 UV 图集预设", "", "JSON (*.json)")
		if path:
			with open(path, "r", encoding="utf-8") as f:
				data = json.load(f)
			self.uv_slots = [core.UVSlot.from_dict(d) for d in data]
			self._refresh_uv_table_and_canvas(reset_merge=True)

	def _on_transfer_normals(self):
		meshes = self._all_layer_meshes()
		if not meshes:
			return
		mayaio.apply_proxy_normal_transfer(
			meshes,
			proxy_mesh=self.le_proxy.text().strip() or None,
			scalp_mesh=self.le_scalp.text().strip() or None,
			blend_weight=self.sp_proxy_blend.value(),
			lock_normals=True,
		)
		self.lbl_status.setText("已完成头壳法线传递并锁定全部发片法线。")

	def _on_toggle_normals(self, checked):
		mayaio.toggle_normal_display(self._all_layer_meshes(), show=checked)

	def _on_refresh_vertex_colors(self):
		self._save_ui_to_current_layer()
		vc_key = self.cmb_vc_preset.currentData()
		vmap = self.spec_data.get("vertex_color_presets", {}).get(vc_key, {})
		for l in mayaio.list_scene_layers():
			if l.get("mesh"):
				cfg = l["config"]
				if vmap:
					cfg.vertex_color_map = dict(vmap)
				mayaio.refresh_vertex_colors(l["mesh"], cfg)
		self.lbl_status.setText(f"已按「{vc_key}」刷新全部发片顶点色。")

	def _on_toggle_vcolors(self, checked):
		mayaio.toggle_vertex_color_display(self._all_layer_meshes(), show=checked)

	def _on_reassign_selected_uv(self):
		idx = self.uv_canvas._selected_idx
		if not (0 <= idx < len(self.uv_slots)):
			return
		cnt = mayaio.reassign_selected_faces_uv_slot(self.uv_slots[idx], root_at_top_maya=self.cb_root_top.isChecked())
		self.lbl_status.setText(f"已将选中面（{cnt} 个 UV 点）重映射至槽位「{self.uv_slots[idx].name}」。")

	def _on_generate_lods(self):
		try:
			self._lod_meshes = mayaio.generate_lod_meshes(
				scalp_mesh=self.le_scalp.text().strip() or None,
				proxy_mesh=self.le_proxy.text().strip() or None,
				proxy_normal_blend=self.sp_proxy_blend.value(),
				lod_presets=self.spec_data.get("lod_presets"),
				uv_slots=self.uv_slots,
				preserve_external_lod0=self.cb_preserve_ext_lod0.isChecked(),
			)
			desc = " | ".join(f"{k}: {v['triangles']:,} Tris" for k, v in self._lod_meshes.items())
			self.lbl_lod_info.setText(f"已生成：{desc}")
			self.lbl_status.setText("已生成 MetaHuman LOD0 / LOD1 / LOD2 网格组。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "LOD 生成失败", str(exc))

	def _on_browse_fbx(self):
		path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "选择 UE5 FBX 导出路径", "", "FBX (*.fbx)")
		if path:
			self.le_fbx_out.setText(path)

	def _populate_report(self, report):
		items = report["items"]
		self.tbl_report.setRowCount(len(items))
		color_map = {
			"PASS": QtGui.QColor(45, 106, 79),
			"WARN": QtGui.QColor(180, 120, 20),
			"FAIL": QtGui.QColor(175, 45, 45),
		}
		label_map = {"PASS": "通过", "WARN": "警告", "FAIL": "阻断"}
		for r, it in enumerate(items):
			st = QtWidgets.QTableWidgetItem(label_map.get(it["level"], it["level"]))
			st.setBackground(color_map.get(it["level"], QtGui.QColor(80, 80, 80)))
			st.setForeground(QtGui.QColor(255, 255, 255))
			st.setTextAlignment(QtCore.Qt.AlignCenter)
			self.tbl_report.setItem(r, 0, st)
			self.tbl_report.setItem(r, 1, QtWidgets.QTableWidgetItem(it["item"]))
			self.tbl_report.setItem(r, 2, QtWidgets.QTableWidgetItem(it["actual"]))
			self.tbl_report.setItem(r, 3, QtWidgets.QTableWidgetItem(it["rule"]))
			self.tbl_report.setItem(r, 4, QtWidgets.QTableWidgetItem(it["suggestion"]))

	def _on_validate(self):
		meshes = self._all_layer_meshes()
		mode = self.cmb_export_mode.currentData()
		report = mayaio.validate_maya_hair_cards(meshes, self.spec_data, export_mode=mode, lod_name="LOD0")
		self._populate_report(report)
		self.lbl_status.setText("MetaHuman 规范体检通过。" if report["passed"] else "体检存在阻断项，请按修复建议处理。")
		return report

	def _on_export_fbx(self):
		try:
			report = self._on_validate()
			if not report["passed"]:
				ans = QtWidgets.QMessageBox.question(
					self,
					"体检发现阻断项",
					"规范体检存在 FAIL 阻断项，是否仍继续导出 FBX？",
					QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
				)
				if ans != QtWidgets.QMessageBox.Yes:
					return

			out_path = self.le_fbx_out.text().strip()
			if not out_path:
				out_path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "保存 UE5 FBX", "", "FBX (*.fbx)")
				if not out_path:
					return
				self.le_fbx_out.setText(out_path)

			lods = self._lod_meshes if (self.cb_include_lods.isChecked() and self._lod_meshes) else None
			exported = mayaio.export_ue5_fbx(
				self._all_layer_meshes(),
				out_path,
				export_mode=self.cmb_export_mode.currentData(),
				z_up=self.cb_z_up.isChecked(),
				lod_meshes=lods,
			)
			msg = "\n".join(f"• {k}: {v}" for k, v in exported.items())
			self.lbl_status.setText(f"已导出 UE5 FBX ({len(exported)} 份)。")
			QtWidgets.QMessageBox.information(self, "导出成功", f"已按 MetaHuman 规范导出 UE5 FBX：\n{msg}")
		except Exception as exc:
			QtWidgets.QMessageBox.critical(self, "导出失败", str(exc))

	def closeEvent(self, event):
		global _WINDOW_INSTANCE
		self._live_sync.stop()
		self._live_flush_timer.stop()
		try:
			if cmds.pluginInfo("ZionHairCardOverlay", q=True, loaded=True) or cmds.pluginInfo("ZionHairCardOverlay.py", q=True, loaded=True):
				import ZionHairCardOverlay as _ov_mod
				_ov_mod.clear_overlay_state(clear_xray=True)
		except Exception:
			pass
		if self._fill_popup is not None and isValid(self._fill_popup):
			try:
				self._fill_popup.close()
			except RuntimeError:
				pass
		if _WINDOW_INSTANCE is self:
			_WINDOW_INSTANCE = None
		super().closeEvent(event)


WORKSPACE_CONTROL_NAME = "ZionHairCardWorkspaceControl"


def dock_to_maya_workspace(window_instance):
	"""将主面板无损停靠到 Maya 原生 WorkspaceControl 侧边栏（兼容 Maya 2022–2027）。"""
	if cmds.about(batch=True) or window_instance is None:
		return None
	if cmds.workspaceControl(WORKSPACE_CONTROL_NAME, exists=True):
		cmds.deleteUI(WORKSPACE_CONTROL_NAME)
	ctrl = cmds.workspaceControl(
		WORKSPACE_CONTROL_NAME,
		label=f"Zion {ZionMenuName}",
		retain=False,
		floating=False,
		dockToMainWindow=("right", True),
		initialWidth=540,
	)
	ptr = omui.MQtUtil.findControl(ctrl)
	if not ptr:
		return ctrl
	host = wrapInstance(int(ptr), QtWidgets.QWidget)
	host_lay = host.layout()
	if host_lay is None:
		host_lay = QtWidgets.QVBoxLayout(host)
		host_lay.setContentsMargins(0, 0, 0, 0)
	window_instance.setWindowFlags(QtCore.Qt.Widget)
	host_lay.addWidget(window_instance)
	window_instance.show()
	return ctrl


def ZionToolMain(dockable=False):
	"""ZionTools 菜单统一入口（支持普通浮窗或 dockable=True 侧边停靠）。"""
	global _WINDOW_INSTANCE
	if _WINDOW_INSTANCE is not None and isValid(_WINDOW_INSTANCE):
		try:
			_WINDOW_INSTANCE.close()
			_WINDOW_INSTANCE.deleteLater()
		except RuntimeError:
			pass
	if cmds.workspaceControl(WORKSPACE_CONTROL_NAME, exists=True):
		try:
			cmds.deleteUI(WORKSPACE_CONTROL_NAME)
		except Exception:
			pass
	_WINDOW_INSTANCE = ZionHairCardWindow()
	if dockable and not cmds.about(batch=True):
		dock_to_maya_workspace(_WINDOW_INSTANCE)
	else:
		_WINDOW_INSTANCE.show()
	return _WINDOW_INSTANCE


main = ZionToolMain
