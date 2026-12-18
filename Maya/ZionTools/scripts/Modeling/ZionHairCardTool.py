# -*- coding: utf-8 -*-
###ZSI{"name":"插片毛发工具 (HairCard)"}
"""
Zion 插片毛发管线工具（Maya 2022–2027 PySide6/PySide2 + UE5 MetaHuman 规范）。

覆盖：
- 头皮直绘、NURBS 建片、网格逆向建片与按组分层，兼容历史发片导入
- Phase 1 Alpha 通道自动识别 UV Shell：纯 NumPy 连通域切壳 + 交互式缩放平移画布 + Shift 划线合并 / Ctrl 划线拆分
  + 点击即赋选中发片 + 保持密度分布 UV 随机化
- 曲线 / XGen Core / XGen IGS / Alembic 四源批量提取与 K-Means 聚类 + 曲率自适应 RMF 发片生成
- MetaHuman 多级 LOD (LOD0 可保留外部精修原模) + 7 项规范体检 + 双模式 UE5 FBX 导出 (Mesh + Groom Cards)
"""

from contextlib import contextmanager
import json
import sys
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

from Modeling import ZionHairCardCore as core
from Modeling import ZionHairCardMaya as mayaio
from Modeling import ZionHairCardEdit as edit
from Modeling import ZionHairCardSync as sync
from Modeling import ZionHairCardUI as ui
from Modeling import ZionHairCardLibrary as library

ZionMenuName = u"插片毛发工具 (HairCard)"
ZionMenuOrder = 34

_WINDOW_INSTANCE = globals().get("_WINDOW_INSTANCE")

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
	pointSelected = QtCore.Signal(int)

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
		self._default_points = core._ramp_data(default_points or [[0., 1.], [.5, .9], [1., .2]])
		self.monotone = False
		self._points = [list(p) for p in self._default_points]
		self._drag_idx = -1

	def set_points(self, pts):
		if pts and len(pts) >= 2:
			self._points = [
				[max(0.0, min(1.0, float(p[0]))), max(self._y_min, min(self._y_max, float(p[1])))] + p[2:]
				for p in core._ramp_data(pts)
			]
			self._points.sort(key=lambda x: x[0])
			self._points[0][0] = 0.0
			self._points[-1][0] = 1.0
			self.update()

	def reset_points(self):
		self._drag_idx = -1
		self.set_points(self._default_points)
		self.rampChanged.emit(self.points())

	def points(self):
		return core._ramp_data(self._points)

	def _to_widget(self, t, v):
		pad = 12.0
		w = max(1.0, self.width() - 2 * pad)
		h = max(1.0, self.height() - 40.0)
		span = max(1e-4, self._y_max - self._y_min)
		x = pad + t * w
		y = 21.0 + (self._y_max - v) / span * h
		return QtCore.QPointF(x, y)

	def _from_widget(self, pos):
		pad = 12.0
		w = max(1.0, self.width() - 2 * pad)
		h = max(1.0, self.height() - 40.0)
		span = max(1e-4, self._y_max - self._y_min)
		t = max(0.0, min(1.0, (pos.x() - pad) / w))
		v = max(self._y_min, min(self._y_max, self._y_max - (pos.y() - 21.0) / h * span))
		return t, v

	def _hit_point(self, pos, radius=13.0):
		best_i = -1
		best_d = float(radius)
		for i, point in enumerate(self._points):
			wp = self._to_widget(*point[:2])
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
		if hit >= 0:
			self.pointSelected.emit(hit)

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
		if self.monotone:
			if self._drag_idx in (0, len(self._points)-1):
				return
			v = np.clip(v, self._points[self._drag_idx-1][1]+.001, self._points[self._drag_idx+1][1]-.001)
		self._points[self._drag_idx][:2] = [round(t, 3), round(float(v), 3)]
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
			if any(abs(p[0] - t) < .03 for p in self._points):
				return
			if self.monotone:
				v = float(core.evaluate_ramp(self._points, t))
				if any(abs(p[1]-v) < .001 for p in self._points):
					return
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

		pts_w = [self._to_widget(*pt[:2]) for pt in self._points]
		if len(pts_w) >= 2:
			p.setPen(QtGui.QPen(self._line_color, 2))
			samples = np.linspace(0., 1., max(32, self.width() // 2))
			values = core.evaluate_ramp(self._points, samples)
			p.drawPolyline(QtGui.QPolygonF([self._to_widget(t, v) for t, v in zip(samples, values)]))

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


class RampDialog(QtWidgets.QDialog):
	"""在临时副本中调节节点，确认后整体写回。"""
	def __init__(self, ramp, parent):
		super().__init__(parent)
		self.setWindowTitle(ramp._title_label.split(" · ")[0] + " · 控制点")
		self.resize(410, 285)
		lay = QtWidgets.QVBoxLayout(self)
		self.preview = ProceduralRampWidget(ramp.points(), ramp._y_min, ramp._y_max)
		self.preview.monotone = ramp.monotone
		lay.addWidget(self.preview)
		lay.addWidget(ui.label("双击空白加点，右键删除中间点。插值从当前点延伸至下一点。", wrap=True))
		self.node = QtWidgets.QComboBox()
		self.mode = QtWidgets.QComboBox()
		for title, key in (("线性", "linear"), ("平滑", "smooth"), ("保形样条", "spline"), ("阶梯", "step")):
			if key != "step" or not ramp.monotone:
				self.mode.addItem(title, key)
		self.pos, self.value = QtWidgets.QDoubleSpinBox(), QtWidgets.QDoubleSpinBox()
		for spin in self.pos, self.value:
			spin.setDecimals(3)
			spin.setSingleStep(.01)
			spin.setKeyboardTracking(False)
		lay.addLayout(ui.row("控制点", (self.node, 1), "插值", (self.mode, 1)))
		lay.addLayout(ui.row("位置", (self.pos, 1), "数值", (self.value, 1)))
		reset = QtWidgets.QPushButton("重置")
		def reset_preview():
			self.preview.set_points(ramp._default_points)
			self.refresh()
		reset.clicked.connect(reset_preview)
		buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
		buttons.accepted.connect(self.accept)
		buttons.rejected.connect(self.reject)
		lay.addLayout(ui.row(reset, 1, buttons))
		self.preview.rampChanged.connect(self.refresh)
		self.preview.pointSelected.connect(self.node.setCurrentIndex)
		self.node.currentIndexChanged.connect(self.refresh)
		self.mode.currentIndexChanged.connect(self.edit)
		self.pos.valueChanged.connect(self.edit)
		self.value.valueChanged.connect(self.edit)
		self.refresh()

	def refresh(self, *_):
		pts = self.preview.points()
		index = min(len(pts)-1, max(0, self.node.currentIndex()))
		self._loading = True
		try:
			if self.node.count() != len(pts):
				self.node.blockSignals(True)
				self.node.clear()
				self.node.addItems([str(i+1) for i in range(len(pts))])
				self.node.setCurrentIndex(index)
				self.node.blockSignals(False)
			middle = 0 < index < len(pts)-1
			self.pos.setEnabled(middle)
			if middle:
				self.pos.setRange(pts[index-1][0]+.03, pts[index+1][0]-.03)
			else:
				self.pos.setRange(0., 1.)
			self.value.setEnabled(middle or not self.preview.monotone)
			if middle and self.preview.monotone:
				self.value.setRange(pts[index-1][1]+.001, pts[index+1][1]-.001)
			else:
				self.value.setRange(self.preview._y_min, self.preview._y_max)
			pt = pts[index]
			self.pos.setValue(pt[0])
			self.value.setValue(pt[1])
			self.mode.setCurrentIndex(self.mode.findData(pt[2] if len(pt)>2 else "linear"))
			self.mode.setEnabled(index < len(pts)-1)
		finally:
			self._loading = False

	def edit(self, *_):
		if self._loading:
			return
		pts = self.preview.points()
		pts[self.node.currentIndex()] = [self.pos.value(), self.value.value(), self.mode.currentData()]
		self.preview.set_points(pts)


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


def _slot_polygon(slot, rect):
	tile = slot.udim - 1001
	points = []
	for a,b in ((0.,0.),(1.,0.),(1.,1.),(0.,1.)):
		u,v = slot.map_uv(a,b)
		points.append(QtCore.QPointF(rect.left()+(u-tile%10)*rect.width(),rect.bottom()-(v-tile//10)*rect.height()))
	return QtGui.QPolygonF(points)


class TileOverview(QtWidgets.QWidget):
	"""按实际 UDIM 排列，仅解码滚动区域内的贴图缩略图。"""
	selected = QtCore.Signal(int)
	step = 204

	def __init__(self,canvas):
		super().__init__()
		self.canvas = canvas
		self.cache = {}
		self.tiles = {}
		for i,slot in enumerate(canvas._slots):
			self.tiles.setdefault(slot.udim,[]).append(i)
		coords = {k:((k-1001)%10,(k-1001)//10) for k in self.tiles}
		left = min(x for x,y in coords.values())
		top = max(y for x,y in coords.values())
		self.rects = {k:QtCore.QRectF((x-left)*self.step,(top-y)*self.step,200,200) for k,(x,y) in coords.items()}
		self.setFixedSize(int(max(r.right() for r in self.rects.values())),int(max(r.bottom() for r in self.rects.values())))

	def paintEvent(self, event):
		p = QtGui.QPainter(self)
		p.setRenderHint(QtGui.QPainter.Antialiasing)
		for tile,r in self.rects.items():
			if not r.intersects(QtCore.QRectF(event.rect())):
				continue
			path = core.udim_path(self.canvas.texture_path(),tile)
			if path and os.path.isfile(path) and path not in self.cache:
				reader = QtGui.QImageReader(path)
				reader.setScaledSize(QtCore.QSize(200,200))
				image = reader.read()
				if self.canvas._display_mode == "alpha" and not image.isNull():
					values, _ = extract_alpha_channel_from_image(image)
					a = np.ascontiguousarray(values*255,dtype=np.uint8)
					image = QtGui.QImage(a.data,a.shape[1],a.shape[0],a.shape[1],QtGui.QImage.Format_Grayscale8).copy()
				if len(self.cache) >= 48:
					self.cache.pop(next(iter(self.cache)))
				self.cache[path] = image
			p.fillRect(r,QtGui.QColor("#191f27"))
			if path in self.cache:
				p.drawImage(r,self.cache[path])
			for idx in self.tiles[tile]:
				color = "#ffcd48" if idx == self.canvas._selected_idx else ui.ACCENT
				p.setPen(QtGui.QPen(QtGui.QColor(color),2))
				p.drawPolygon(_slot_polygon(self.canvas._slots[idx],r.adjusted(1,1,-1,-1)))
			p.fillRect(r.adjusted(4,4,-148,-172),QtGui.QColor("#192634"))
			p.setPen(QtGui.QColor(ui.TEXT))
			p.drawText(r.adjusted(10,6,-3,-3),QtCore.Qt.AlignLeft|QtCore.Qt.AlignTop,str(tile))
		p.end()

	def mousePressEvent(self,event):
		if event.button() != QtCore.Qt.LeftButton:
			return
		pos = _event_pos_f(event)
		for tile,r in self.rects.items():
			if r.contains(pos):
				pick = next((i for i in reversed(self.tiles[tile]) if
					_slot_polygon(self.canvas._slots[i],r).containsPoint(pos,QtCore.Qt.OddEvenFill)),self.tiles[tile][0])
				self.selected.emit(pick)
				return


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
	boxesEdited = QtCore.Signal(list)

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
		self._shown_texture = ""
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
		self.edit_mode = "select"
		self._drag_slot = None
		self._undo_slots = []
		self._redo_slots = []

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

	def active_tile(self):
		return self._slots[self._selected_idx].udim if 0 <= self._selected_idx < len(self._slots) else 1001

	def load_texture(self, path):
		self._texture_path = str(path or "")
		self._load_tile(force=True)

	def _load_tile(self, force=False):
		path = core.udim_path(self._texture_path,self.active_tile())
		if not force and self._shown_texture == path:
			return
		self._shown_texture = path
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
		for i in reversed(range(len(self._slots))):
			sl = self._slots[i]
			if sl.udim != self.active_tile():
				continue
			if sl.u_min <= u <= sl.u_max and sl.v_min <= v <= sl.v_max:
				return i
		return -1

	def _snapshot(self):
		return ([s.to_dict() for s in self._slots], self._selected_idx)

	def restore_edit(self, redo=False):
		stack, other = (self._redo_slots, self._undo_slots) if redo else (self._undo_slots, self._redo_slots)
		if not stack:
			return
		other.append(self._snapshot())
		data, selected = stack.pop()
		self._commit_boxes([core.UVSlot.from_dict(d) for d in data], selected)

	def _commit_boxes(self, slots, selected):
		self.set_data(slots, self._active_indices, selected, reset_merge=True)
		self.boxesEdited.emit(slots)

	def _edit_box(self, mode, idx, a, b):
		x, y = a
		u, v = b
		if mode == "draw":
			return core.UVSlot(name=f"Slot_{len(self._slots)+1}", udim=self.active_tile(), u_min=min(x, u), u_max=max(x, u),
							   v_min=min(y, v), v_max=max(y, v))
		slot = core.UVSlot.from_dict(self._slots[idx].to_dict())
		if mode == "move":
			du = max(-slot.u_min, min(1. - slot.u_max, u - x))
			dv = max(-slot.v_min, min(1. - slot.v_max, v - y))
			slot.u_min += du
			slot.u_max += du
			slot.v_min += dv
			slot.v_max += dv
		else:
			if x < (slot.u_min + slot.u_max) * .5:
				slot.u_min = min(u, slot.u_max - .001)
			else:
				slot.u_max = max(u, slot.u_min + .001)
			if y < (slot.v_min + slot.v_max) * .5:
				slot.v_min = min(v, slot.v_max - .001)
			else:
				slot.v_max = max(v, slot.v_min + .001)
		return slot

	def _finish_box(self, slot, idx):
		if min(slot.u_max - slot.u_min, slot.v_max - slot.v_min) < .0009:
			return
		self._undo_slots.append(self._snapshot())
		self._undo_slots = self._undo_slots[-40:]
		self._redo_slots.clear()
		slots = list(self._slots)
		slots[idx:idx + 1] = [slot]
		self._commit_boxes(slots, idx)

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
		if self.edit_mode == "draw":
			idx = len(self._slots)
		if self.edit_mode != "select" and idx >= 0:
			self._drag_slot = (self.edit_mode, idx, tuple(np.clip([u, v], 0., 1.)), None)
			event.accept()
			return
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
		if self._drag_slot:
			mode, idx, start, _ = self._drag_slot
			self._drag_slot = (mode, idx, start, self._edit_box(mode, idx, start, np.clip([u, v], 0., 1.)))
			self.update()
			event.accept()
			return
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

		if self._drag_slot:
			_, idx, _, slot = self._drag_slot
			self._drag_slot = None
			if slot:
				self._finish_box(slot, idx)
			self.update()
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
			if sl.udim == self.active_tile() and core.segment_intersects_rect(p0, p1, (sl.u_min, sl.v_min, sl.u_max, sl.v_max)):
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
			if len({(self._slots[i].udim, self._slots[i].rotation) for i in hit_indices}) > 1:
				QtWidgets.QToolTip.showText(QtGui.QCursor.pos(), "请在同一 UDIM 和旋转角度内合并槽位。")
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
			if sl.udim != self.active_tile():
				continue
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
			p.setPen(QtGui.QPen(border_col, 2.2 if (is_sel or is_hov) else 1.1))
			p.setBrush(fill_col)
			corners = _slot_polygon(sl,cr)
			p.drawPolygon(corners)
			p.setBrush(QtCore.Qt.NoBrush)
			p.setPen(QtGui.QPen(QtGui.QColor(78,215,196,200),min(4.,h*.12)))
			a,b = (2,3) if self._root_at_top else (0,1)
			p.drawLine(corners[a],corners[b])

			p.setPen(QtGui.QColor(240, 244, 248))
			tag = f"{i+1}  {sl.name}" + (" [合]" if is_merged else "")
			if p.fontMetrics().horizontalAdvance(tag) > w - 16:
				tag = str(i + 1) + ("+" if is_merged else "")
			if w >= p.fontMetrics().horizontalAdvance(tag) + 6 and h >= p.fontMetrics().height() + 8:
				p.drawText(r.adjusted(3, 5, -3, -3), QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft, tag)

		if self._drag_slot and self._drag_slot[-1]:
			box = self._drag_slot[-1]
			p.setPen(QtGui.QPen(QtGui.QColor(255, 208, 73), 2, QtCore.Qt.DashLine))
			p.drawRect(QtCore.QRectF(self._uv_to_widget(box.u_min, box.v_max), self._uv_to_widget(box.u_max, box.v_min)))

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
	"""非模态补片预览。仅确认后保留本次生成的曲线。"""

	def __init__(self, initial_count, mode, collide, offset_cm, apply_callback, cancel_callback, parent=None):
		super().__init__(parent, QtCore.Qt.Tool)
		self.setWindowTitle("补片预览")
		self.setModal(False)
		self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
		self.setMinimumWidth(310)
		self._apply_callback = apply_callback
		self._cancel_callback = cancel_callback
		self._confirmed = False
		self._syncing = False
		self.finished.connect(self._finish)

		lay = QtWidgets.QVBoxLayout(self)
		lay.setContentsMargins(10, 10, 10, 10)
		lay.setSpacing(6)

		row_cnt = QtWidgets.QHBoxLayout()
		self.sp_count = QtWidgets.QSpinBox()
		self.sp_count.setRange(1, 32)
		self.sp_count.setKeyboardTracking(False)
		self.sp_count.setValue(int(initial_count))
		self.sld_count = QtWidgets.QSlider(QtCore.Qt.Horizontal)
		self.sld_count.setRange(self.sp_count.minimum(), self.sp_count.maximum())
		self.sld_count.setValue(self.sp_count.value())
		row_cnt.addWidget(QtWidgets.QLabel("补片数量"))
		row_cnt.addWidget(self.sld_count, 1)
		row_cnt.addWidget(self.sp_count)
		lay.addLayout(row_cnt)

		row_opt = QtWidgets.QHBoxLayout()
		self.cmb_mode = QtWidgets.QComboBox()
		self.cmb_mode.addItem("顺序补片", "chain")
		self.cmb_mode.addItem("空间补片", "volume")
		self.cmb_mode.setToolTip("顺序模式在每对相邻引导线之间插入指定数量。空间模式需要至少三条引导线，数量为总数。")
		m_idx = self.cmb_mode.findData(mode)
		if m_idx >= 0:
			self.cmb_mode.setCurrentIndex(m_idx)
		self.cb_collide = QtWidgets.QCheckBox("补片避碰")
		self.cb_collide.setChecked(bool(collide))
		self.sp_offset = QtWidgets.QDoubleSpinBox()
		self.sp_offset.setRange(0.0, 2.0)
		self.sp_offset.setDecimals(2)
		self.sp_offset.setSingleStep(0.05)
		self.sp_offset.setSuffix(" cm")
		self.sp_offset.setValue(float(offset_cm))
		self.sp_offset.setEnabled(bool(collide))
		self.cb_collide.toggled.connect(self.sp_offset.setEnabled)
		row_opt.addWidget(self.cmb_mode, 1)
		row_opt.addWidget(self.cb_collide)
		row_opt.addWidget(self.sp_offset)
		lay.addLayout(row_opt)

		self.lbl_info = QtWidgets.QLabel("拖动滑块实时预览补片效果，确认后保留。")
		self.lbl_info.setWordWrap(True)
		self.lbl_info.setProperty("kind", "hint")
		lay.addWidget(self.lbl_info)

		btn_row = QtWidgets.QHBoxLayout()
		self.btn_ok = QtWidgets.QPushButton("确认保留")
		self.btn_ok.setProperty("tone", "primary")
		self.btn_ok.setDefault(True)
		self.btn_cancel = QtWidgets.QPushButton("取消并还原")
		self.btn_ok.clicked.connect(self._on_confirm)
		self.btn_cancel.setAutoDefault(False)
		self.btn_cancel.clicked.connect(self._on_cancel)
		self.btn_cancel.setToolTip("Esc 或关闭弹窗也会取消预览。")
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
		self.sld_count.setValue(int(val))
		self._syncing = False
		self._trigger_apply()

	def _trigger_apply(self, *_):
		if not callable(self._apply_callback):
			return
		try:
			info = self._apply_callback(
				self.sp_count.value(), self.cmb_mode.currentData(),
				self.cb_collide.isChecked(), self.sp_offset.value(),
			)
			self.btn_ok.setEnabled(True)
			if info:
				self.lbl_info.setText(str(info))
		except RuntimeError as exc:
			self.btn_ok.setEnabled(False)
			self.lbl_info.setText(str(exc))

	def _on_confirm(self):
		self.accept()

	def _on_cancel(self):
		self.reject()

	def _finish(self, result):
		# Qt 会把 Esc、标题栏关闭按钮和 reject() 统一送到 finished。
		self._confirmed = result == QtWidgets.QDialog.Accepted
		cancel = self._cancel_callback
		self._cancel_callback = self._apply_callback = None
		if not self._confirmed and callable(cancel):
			cancel()


class ZionHairCardWindow(QtWidgets.QDialog):
	"""Zion 插片毛发管线主面板（内置建片 + Alpha UV + 单卡热更新与曲线工具 + UE5 MetaHuman 交付）。"""

	def __init__(self, parent=None):
		super().__init__(parent or _maya_main_window())
		self.setWindowTitle(f"Zion 发片工具  ·  Hair Cards  {core.TOOL_VERSION}")
		self.setMinimumSize(390, 460)
		self.resize(960, 820)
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
		self._lod_revision = None
		self._override_clipboard = None
		self._fill_popup = None
		self._fill_session = None

		self._live_sync = sync.install()

		self._build_ui()
		self._live_sync.scene_opened.connect(self._on_scene_opened)
		self._live_sync.history_changed.connect(self._restore_library, QtCore.Qt.QueuedConnection)
		self._live_sync.enabled_changed.connect(self._show_sync_state)
		self._sync_from_scene_if_any()
		self._refresh_layer_list()
		self._load_layer_to_ui()
		self._refresh_uv_table_and_canvas(reset_merge=True)
		self._update_hud_stats()

	def _build_ui(self):
		self.setObjectName("hairRoot")
		ui.style_panel(self)
		root = QtWidgets.QVBoxLayout(self)
		root.setContentsMargins(0, 0, 0, 0)
		root.setSpacing(0)
		header = QtWidgets.QFrame()
		header.setObjectName("hairHeader")
		bar = QtWidgets.QHBoxLayout(header)
		bar.setContentsMargins(13, 10, 13, 10)
		bar.setSpacing(8)
		self.logo = QtWidgets.QLabel()
		self.logo.setPixmap(ui.icon("hair", ui.ACCENT, 28).pixmap(28, 28))
		self.brand = ui.label("ZION   发片工具", "brand")
		self.btn_layers = QtWidgets.QPushButton("图层")
		self.btn_layers.setIcon(ui.icon("layers", ui.ACCENT))
		self.btn_layers.setCheckable(True)
		self.btn_layers.setToolTip("打开图层管理，再点一次回到工作区。")
		self.btn_layers.toggled.connect(self._arrange_workspace)
		self.layer_prompt = ui.label("当前层")
		self.cmb_layer = QtWidgets.QComboBox()
		self.cmb_layer.setAccessibleName("当前图层")
		self.cmb_layer.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
		self.cmb_layer.setMaximumWidth(236)
		self.btn_live_sync = QtWidgets.QPushButton()
		self.btn_live_sync.setCheckable(True)
		self.btn_live_sync.setProperty("tone", "sync")
		self.btn_live_sync.setToolTip("所有可编辑层跟随曲线和主控更新。关窗后仍有效，点击可暂停或恢复。")
		self.btn_live_sync.toggled.connect(self._on_toggle_live_sync)
		self.btn_dock_workspace = QtWidgets.QPushButton("停靠")
		self.btn_dock_workspace.setIcon(ui.icon("dock"))
		self.btn_dock_workspace.setToolTip("停靠到 Maya 侧栏")
		self.btn_dock_workspace.setAccessibleName("停靠到 Maya 侧栏")
		self.btn_dock_workspace.clicked.connect(self._on_dock_to_maya_workspace)
		for ctrl in (self.logo, self.brand, self.btn_layers):
			bar.addWidget(ctrl)
		self.header_space = QtWidgets.QWidget()
		self.header_space.setFixedWidth(23)
		bar.addWidget(self.header_space)
		bar.addWidget(self.layer_prompt)
		bar.addWidget(self.cmb_layer, 5)
		self.header_stretch = QtWidgets.QWidget()
		bar.addWidget(self.header_stretch, 1)
		self.btn_radial = QtWidgets.QPushButton()
		self.btn_radial.setIcon(ui.icon("radial",ui.ACCENT,18))
		self.btn_radial.setFixedWidth(32)
		self.btn_radial.setProperty("tone","icon")
		self.btn_radial.setToolTip("径向菜单 · 滚轮换页，左键执行，右键取消")
		self.btn_radial.setAccessibleName("径向菜单")
		self.btn_radial.clicked.connect(lambda: self._open_radial(False))
		self.btn_guide = QtWidgets.QPushButton("?")
		self.btn_guide.setAccessibleName("发片工具使用手册")
		self.btn_guide.setToolTip("使用手册 · 按 F1 查看当前模块")
		self.btn_guide.setFixedWidth(27)
		self.btn_guide.clicked.connect(self._open_guide)
		shortcut = getattr(QtGui, "QShortcut", None) or QtWidgets.QShortcut
		self.help_shortcut = shortcut(QtGui.QKeySequence("F1"), self)
		self.help_shortcut.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
		self.help_shortcut.activated.connect(self._open_guide)
		bar.addWidget(self.btn_radial)
		bar.addWidget(self.btn_guide)
		bar.addWidget(self.btn_live_sync)
		bar.addWidget(self.btn_dock_workspace)
		root.addWidget(header)

		self.work_lay = QtWidgets.QHBoxLayout()
		self.work_lay.setContentsMargins(12, 12, 12, 10)
		self.work_lay.setSpacing(13)
		self.rail = ui.scroll(self._build_layer_rail())
		self.work_lay.addWidget(self.rail)
		self.cmb_layer.currentIndexChanged.connect(self.lst_layers.setCurrentRow)
		self.tabs = ui.Tabs()
		self.tabs.addTab(ui.scroll(self._build_tab_extract()), "建片")
		self.tabs.addTab(self._build_tab_geometry(), "精修")
		self.tabs.addTab(ui.scroll(self._build_tab_uv()), "UV 图集")
		self.tabs.addTab(self._build_tab_export(), "导出")
		self.work_lay.addWidget(self.tabs, 1)
		root.addLayout(self.work_lay, 1)

		footer = QtWidgets.QFrame()
		footer.setObjectName("hairFooter")
		f = QtWidgets.QVBoxLayout(footer)
		f.setContentsMargins(14, 8, 14, 9)
		f.setSpacing(5)
		self.lbl_hud_stats = ui.label("", "count")
		self.prog_budget = QtWidgets.QProgressBar()
		self.prog_budget.setTextVisible(False)
		self.prog_budget.setFixedHeight(6)
		self.prog_budget.setAccessibleName("LOD0 三角面预算")
		f.addLayout(ui.row(self.lbl_hud_stats, (self.prog_budget, 1), spacing=14))
		self.lbl_status = ui.label("选择建片方式，或切换到已有图层继续精修。", wrap=True)
		self.lbl_status.setTextFormat(QtCore.Qt.PlainText)
		self.lbl_status.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
		f.addWidget(self.lbl_status)
		root.addWidget(footer)

		self.tabs.currentChanged.connect(self._on_page_changed)
		self._wheel_guard = ui.WheelGuard(self)
		for ctrl in self.findChildren(QtWidgets.QAbstractSpinBox) + self.findChildren(QtWidgets.QComboBox):
			ctrl.setFocusPolicy(QtCore.Qt.StrongFocus)
			ctrl.installEventFilter(self._wheel_guard)
			if isinstance(ctrl, QtWidgets.QAbstractSpinBox):
				ctrl.setKeyboardTracking(False)
			elif ctrl is not self.cmb_layer:
				ctrl.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
				ctrl.setMinimumContentsLength(5)
		for button in self.findChildren(QtWidgets.QPushButton):
			button.setAutoDefault(False)
		self._arrange_workspace()

	def resizeEvent(self, event):
		super().resizeEvent(event)
		if hasattr(self, "rail"):
			self._arrange_workspace()

	def _open_guide(self):
		if self.btn_layers.isVisible() and self.btn_layers.isChecked():
			key = "02"
		elif self.tabs.currentIndex() == 1:
			key = ("04","06","07","08")[self.sub_tabs_geo.currentIndex()]
		else:
			key = ("03" if self.btn_batch.isChecked() or self.btn_legacy_import.isChecked() else "01",
				   "04","09","10")[self.tabs.currentIndex()]
		try:
			if not hasattr(self, "_guide") or not isValid(self._guide):
				self._guide = ui.HairGuide(self)
			self._guide.open_chapter(key)
		except OSError as exc:
			self.lbl_status.setText(f"未能读取手册，请检查安装包中的 docs 目录。{exc}")

	def _open_radial(self, held=False):
		if not hasattr(self, "_radial"):
			self._radial = ui.HairRadialMenu(_RADIAL_PAGES, self)
			self._radial.chosen.connect(self._dispatch_command)
		self._radial.popup(held)

	def _dispatch_command(self, label):
		action = _HOTKEYS[label]
		if label == "Radial":
			self._open_radial(True)
		elif action.startswith("btn_"):
			getattr(self, action).click()
		else:
			self._run_guide_action(action)

	def _on_page_changed(self, page):
		if page != 3:
			return
		revision = mayaio.layer_revision()
		if self.tbl_report.rowCount() and self._report_revision != revision:
			self._reset_report()
		if not self._lod_meshes:
			self.lbl_lod_info.setText("未生成 LOD 时，直接合并现有发片层导出。")
		elif self._lod_revision != revision:
			self.lbl_lod_info.setText("发片已修改。包含 LOD 时会按当前造型重新生成导出副本。")

	def _arrange_workspace(self, *_):
		compact = self.width() < 860
		drawer = compact and self.btn_layers.isChecked()
		for w in (self.logo, self.brand, self.layer_prompt, self.header_space, self.header_stretch):
			w.setVisible(not compact)
		self.btn_layers.setVisible(compact)
		self.btn_layers.setText("返回" if drawer else "图层")
		self.btn_dock_workspace.setText("" if compact else "停靠")
		self.cmb_layer.setMaximumWidth(16777215 if compact else 236)
		self.rail.setMaximumWidth(16777215 if compact else 232)
		self.rail.setMinimumWidth(0 if compact else 232)
		self.tabs.setVisible(not drawer)
		self.rail.setVisible(not compact or drawer)
		if not compact and self.btn_layers.isChecked():
			self.btn_layers.setChecked(False)

	def _build_layer_rail(self):
		pane = QtWidgets.QFrame()
		pane.setObjectName("hairRail")
		lay = QtWidgets.QVBoxLayout(pane)
		lay.setContentsMargins(10, 9, 10, 12)
		lay.setSpacing(8)
		def layer_button(icon, tip, slot):
			b = QtWidgets.QPushButton()
			b.setIcon(ui.icon(icon, "#d4dfe9", 17))
			b.setToolTip(tip)
			b.setAccessibleName(tip)
			b.setProperty("tone", "icon")
			b.clicked.connect(slot)
			return b
		self.btn_add_layer = layer_button("add", "新增图层", self._on_add_layer)
		self.btn_dup_layer = layer_button("copy", "复制当前层", self._on_dup_layer)
		self.btn_del_layer = layer_button("minus", "从列表移除当前层，保留场景对象并参与导出", self._on_del_layer)
		lay.addLayout(ui.row(ui.label("发片图层", "section"), 1, self.btn_add_layer,
							  self.btn_dup_layer, self.btn_del_layer, spacing=2))
		self.cmb_sets = QtWidgets.QComboBox()
		self.cmb_sets.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
		self.cmb_sets.setAccessibleName("筛选发片集合")
		self.cmb_sets.currentIndexChanged.connect(self._filter_collection)
		self.btn_manage_sets = QtWidgets.QPushButton("集合")
		self.btn_manage_sets.setToolTip("管理嵌套集合、批量移动图层")
		self.btn_manage_sets.clicked.connect(self._manage_collections)
		self.set_menu = QtWidgets.QToolButton()
		self.set_menu.setIcon(ui.icon("more",ui.TEXT,17))
		self.set_menu.setStyleSheet("QToolButton::menu-indicator {image:none; width:0px;}")
		self.set_menu.setAccessibleName("集合操作")
		self.set_menu.setToolTip("集合操作（含子集合）")
		self.set_menu.setPopupMode(QtWidgets.QToolButton.InstantPopup)
		menu = QtWidgets.QMenu(self.set_menu)
		for label, key in (("收纳当前层","assign"),("选择集合引导线","select"),("显示集合","show"),
						   ("隐藏集合","hide"),("独显集合","solo"),("显示全部集合","all")):
			menu.addAction(label).triggered.connect(lambda checked=False, k=key: self._collection_action(k))
		self.set_menu.setMenu(menu)
		lay.addLayout(ui.row((self.cmb_sets,1), self.btn_manage_sets, self.set_menu, spacing=3))
		self.lst_layers = QtWidgets.QListWidget()
		self.lst_layers.setMinimumHeight(120)
		self.lst_layers.setMouseTracking(True)
		self.lst_layers.setItemDelegate(ui.LayerDelegate(self.lst_layers))
		self.lst_layers.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
		self.lst_layers.currentRowChanged.connect(self._on_layer_selected)
		self.lst_layers.itemDoubleClicked.connect(lambda *_: self.btn_native_edit.click())
		self.lst_layers.setToolTip("单击切层，双击精修。Ctrl 选整层，Shift 加选，Alt 切换显隐。")
		self.lst_layers.viewport().installEventFilter(self)
		lay.addWidget(self.lst_layers, 1)
		self.btn_native_edit = QtWidgets.QPushButton("精修当前层")
		self.btn_native_edit.clicked.connect(self._on_native_edit)
		self.btn_native_edit.setProperty("tone", "primary")
		lay.addWidget(self.btn_native_edit)
		self.btn_rebuild_cur = QtWidgets.QPushButton("重建当前层")
		self.btn_rebuild_all = QtWidgets.QPushButton("重建全部")
		self.btn_rebuild_cur.setToolTip("按源曲线重建当前层")
		self.btn_rebuild_all.setToolTip("按各层源曲线重建全部程序层")
		self.btn_rebuild_cur.clicked.connect(self._on_rebuild_current_from_curves)
		self.btn_rebuild_all.clicked.connect(self._on_rebuild_all)
		lay.addLayout(ui.row(self.btn_rebuild_cur, self.btn_rebuild_all))
		lay.addSpacing(4)
		lay.addWidget(ui.label("视口显示", "section"))
		self.btn_vis_all = QtWidgets.QPushButton("全部显示")
		self.btn_vis_crv = QtWidgets.QPushButton("仅引导线")
		self.btn_vis_geo = QtWidgets.QPushButton("仅发片")
		self.btn_vis_hide = QtWidgets.QPushButton("隐藏")
		self.btn_vis_freeze = QtWidgets.QPushButton("冻结发片")
		self.btn_color_mode = QtWidgets.QPushButton("分层着色")
		for b in (self.btn_vis_all, self.btn_vis_crv, self.btn_vis_geo, self.btn_vis_hide, self.btn_vis_freeze, self.btn_color_mode):
			b.setCheckable(True)
		self.btn_vis_all.clicked.connect(lambda: self._on_set_layer_display(True, True))
		self.btn_vis_crv.clicked.connect(lambda: self._on_set_layer_display(False, True))
		self.btn_vis_geo.clicked.connect(lambda: self._on_set_layer_display(True, False))
		self.btn_vis_hide.clicked.connect(lambda: self._on_set_layer_display(False, False))
		self.btn_vis_freeze.toggled.connect(lambda chk: self._on_set_layer_display(frozen=chk))
		self.btn_color_mode.toggled.connect(self._on_toggle_color_mode)
		self.btn_guide_color = QtWidgets.QPushButton("引导线颜色")
		self.btn_reset_guide_color = QtWidgets.QPushButton("还原线色")
		self.btn_guide_color.clicked.connect(lambda: self._on_guide_color(False))
		self.btn_reset_guide_color.clicked.connect(lambda: self._on_guide_color(True))
		lay.addLayout(ui.grid([self.btn_vis_all, self.btn_vis_hide, self.btn_vis_crv, self.btn_vis_geo,
							   self.btn_vis_freeze, self.btn_color_mode, self.btn_guide_color, self.btn_reset_guide_color]))
		self.cmb_vp_trans = QtWidgets.QComboBox()
		for title, key in (("透明 · 深度剥离", "depth_peeling"), ("透明 · 对象排序", "object_sorting"),
						   ("透明 · Alpha 硬切", "alpha_cut"), ("透明 · 简单快速", "simple")):
			self.cmb_vp_trans.addItem(title, key)
		self.cmb_vp_trans.currentIndexChanged.connect(self._on_viewport_transparency_changed)
		lay.addWidget(self.cmb_vp_trans)
		return pane

	def eventFilter(self, source, event):
		if (event.type() == QtCore.QEvent.MouseButtonPress and hasattr(self, "lst_layers")
				and source is self.lst_layers.viewport() and event.button() == QtCore.Qt.LeftButton):
			item = self.lst_layers.itemAt(_event_pos_f(event).toPoint())
			mods = event.modifiers()
			if item and mods in (QtCore.Qt.ControlModifier, QtCore.Qt.ShiftModifier, QtCore.Qt.AltModifier,
								 QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier,
								 QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier):
				self._layer_shortcut(item.text(), mods)
				return True
		return super().eventFilter(source, event)

	@staticmethod
	def _collections():
		return library.Collections(mayaio._get_json_attr(mayaio.ROOT_GROUP_NAME, "zionLayerCollections"))

	def _save_collections(self, model):
		with edit.undo_chunk("ZionLayerCollections"):
			root = mayaio._ensure_group(mayaio.ROOT_GROUP_NAME)
			mayaio._set_json_attr(root, "zionLayerCollections", model.data())

	def _manage_collections(self):
		model = self._collections()
		dlg = library.CollectionDialog(model.data(), [cfg.name for cfg in self.layers],
			self._current_layer().name, self.cmb_sets.currentData(), self)
		try:
			if dlg.exec() == QtWidgets.QDialog.Accepted:
				if model.data() != dlg.model.data():
					self._save_collections(dlg.model)
				self._refresh_collections(dlg.selected() or "*")
		finally:
			dlg.deleteLater()

	def _refresh_collections(self, key=None):
		if key is None:
			key = self.cmb_sets.currentData()
		model = self._collections()
		previous = self.cmb_sets.blockSignals(True)
		try:
			self.cmb_sets.clear()
			self.cmb_sets.addItem("全部图层", "*")
			self.cmb_sets.addItem("未分组", "")
			for k in model.tree():
				self.cmb_sets.addItem(model.path(k), k)
			self.cmb_sets.setCurrentIndex(max(0, self.cmb_sets.findData(key)))
		finally:
			self.cmb_sets.blockSignals(previous)
		self._filter_collection()

	def _filter_collection(self, *_):
		key = self.cmb_sets.currentData()
		names = self._collections().filter([cfg.name for cfg in self.layers], key)
		visible = set(names)
		self.cmb_sets.setToolTip(f"{self.cmb_sets.currentText()} · {len(names)} 层（含子集合）")
		for row,cfg in enumerate(self.layers):
			self.lst_layers.setRowHidden(row, cfg.name not in visible)
		if self._current_layer() and self._current_layer().name not in visible:
			self.lbl_status.setText("仅筛选左侧列表，顶部仍是当前工作层。可在集合菜单收纳当前层。")

	def _collect_layers(self, names, key):
		model = self._collections()
		if key in model.groups or key == "":
			model.assign(names, key)
			self._save_collections(model)

	def _collection_action(self, action):
		key = self.cmb_sets.currentData()
		if action == "assign":
			if key == "*":
				self.lbl_status.setText("请选择目标集合，或选择「未分组」移出当前集合。")
				return
			self._collect_layers([self._current_layer().name], key)
			self._filter_collection()
			return
		layers = mayaio.list_scene_layers()
		visible = set(self._collections().filter([l["config"].name for l in layers],key))
		if action != "all" and not visible:
			self.lbl_status.setText("此集合还没有场景图层。")
			return
		with edit.undo_chunk("ZionCollectionDisplay"):
			items = []
			for layer in layers:
				member = layer["config"].name in visible
				if not member and action not in ("solo","all"):
					continue
				if action == "select":
					group = mayaio._get_layer_curves_group(layer["group"])
					if group:
						items.extend(mayaio.ordered_layer_guides(group, layer.get("mesh")))
				else:
					plug = layer["group"] + ".visibility"
					if cmds.getAttr(plug, settable=True):
						cmds.setAttr(plug, action == "all" or (member and action != "hide"))
			if items:
				cmds.select(items, replace=True)
		self._refresh_freeze_state()

	def _layer_shortcut(self, name, mods):
		layer = mayaio._lookup_card_layer(name, mayaio.ROOT_GROUP_NAME)
		if not layer or not layer.get("mesh"):
			self.lbl_status.setText(f"「{name}」尚未生成发片。")
			return
		group = layer["group"]
		curves = mayaio._get_layer_curves_group(group)
		try:
			if mods not in (QtCore.Qt.ControlModifier, QtCore.Qt.ShiftModifier):
				node = group if mods == QtCore.Qt.AltModifier else (curves if mods & QtCore.Qt.ShiftModifier else layer["mesh"])
				if not node:
					return
				cmds.setAttr(node+".visibility", not cmds.getAttr(node+".visibility"))
				self._refresh_freeze_state()
				return
			items = mayaio.ordered_layer_guides(curves, layer["mesh"]) if curves else []
			if mods == QtCore.Qt.ShiftModifier:
				cmds.select(items or [layer["mesh"]], add=True)
			else:
				cmds.select(items or [layer["mesh"]], replace=True)
			self.lbl_status.setText(f"已选取「{name}」的引导线或网格，当前工作层不变。")
		except RuntimeError as exc:
			self.lbl_status.setText(str(exc))

	def _build_tab_extract(self):
		w, lay = ui.page()
		targets = QtWidgets.QGroupBox("场景模型")
		form = QtWidgets.QGridLayout(targets)
		form.setColumnStretch(1, 1)
		self.le_scalp = QtWidgets.QLineEdit()
		self.le_scalp.setPlaceholderText("选择头皮网格后拾取")
		self.le_scalp.setToolTip("头皮用于直绘、贴合、法线对齐和 rootUV 投影。曲线和网格建片可留空。")
		self.le_proxy = QtWidgets.QLineEdit()
		self.le_proxy.setPlaceholderText("可选，留空自动估算")
		self.btn_pick_scalp = QtWidgets.QPushButton("拾取")
		self.btn_pick_proxy = QtWidgets.QPushButton("拾取")
		for i, (name, field, button) in enumerate((("头皮", self.le_scalp, self.btn_pick_scalp),
													 ("代理头壳", self.le_proxy, self.btn_pick_proxy))):
			field.setClearButtonEnabled(True)
			field.editingFinished.connect(self._sync_brush_options_if_loaded)
			button.clicked.connect(lambda checked=False, dest=field: self._pick_mesh_to(dest))
			button.setAccessibleName("拾取" + name)
			form.addWidget(QtWidgets.QLabel(name), i, 0)
			form.addWidget(field, i, 1)
			form.addWidget(button, i, 2)
		lay.addWidget(targets)

		self.btn_native_place = ui.CreateButton("place", "头皮直绘", "在视口画发片", "#7dd9c3")
		self.btn_native_curves = ui.CreateButton("curve", "曲线建片", "选 NURBS 曲线", "#8bbff3")
		self.btn_native_mesh = ui.CreateButton("mesh", "网格转片", "选条带网格", "#ecbc84")
		self.btn_native_place.clicked.connect(self._on_native_place)
		self.btn_native_curves.clicked.connect(lambda: self._on_native_create("nurbsCurve"))
		self.btn_native_mesh.clicked.connect(lambda: self._on_native_create("mesh"))
		self.btn_native_mesh.setToolTip("按连通片提取中心线并拟合发片。需保留原拓扑和 UV 时，请用保真导入。")
		self.cb_native_separate = QtWidgets.QCheckBox("按选中对象或组分别建层")
		lay.addSpacing(4)
		lay.addLayout(ui.row(ui.label("创建发片", "section"), 1, self.cb_native_separate))
		lay.addLayout(ui.grid([self.btn_native_place, self.btn_native_curves, self.btn_native_mesh], 3))
		self.build_hint = ui.label("", wrap=True)
		lay.addWidget(self.build_hint)
		lay.addSpacing(5)
		self.btn_batch = ui.fold(lay, "批量提取    /    XGen、曲线、Alembic", self._build_batch())
		self.btn_legacy_import = ui.fold(lay, "保真导入与旧场景交换", self._build_bridge())
		lay.addStretch()
		return w

	def _build_bridge(self):
		bridge_box = QtWidgets.QWidget()
		b_lay = QtWidgets.QVBoxLayout(bridge_box)
		self.cmb_ingest_mode = QtWidgets.QComboBox()
		self.cmb_ingest_mode.addItem("保真导入网格，保留拓扑与 UV0", "preserve_mesh")
		self.cmb_ingest_mode.addItem("从历史节点提取引导线重建", "curves_to_zion")

		bridge_def = self.spec_data.get("bridge_defaults", {})
		self.cb_auto_fix_uv_root = QtWidgets.QCheckBox("翻转反向 UV0")
		self.cb_auto_fix_uv_root.setChecked(bool(bridge_def.get("auto_fix_uv_root_top", False)))
		self.cb_ext_extract_curves = QtWidgets.QCheckBox("提取中心线")
		self.cb_ext_extract_curves.setChecked(True)

		b_lay.addLayout(ui.row("接管模式", (self.cmb_ingest_mode, 1)))
		b_lay.addLayout(ui.row(self.cb_auto_fix_uv_root, self.cb_ext_extract_curves))
		self.btn_ingest_external = QtWidgets.QPushButton("导入选中发片到当前层")
		self.btn_ingest_external.setProperty("tone", "primary")
		self.btn_ingest_external.clicked.connect(self._on_ingest_external_selected)

		self.btn_ingest_all_hcc = QtWidgets.QPushButton("导入全部 HCC 集合")
		self.btn_ingest_all_hcc.clicked.connect(self._on_ingest_all_hcc)

		self.btn_refresh_ext_mh = QtWidgets.QPushButton("刷新外部层通道")
		self.btn_refresh_ext_mh.clicked.connect(self._on_refresh_external_layer)

		self.btn_send_curves_ext = QtWidgets.QPushButton("导出独立曲线副本")
		self.btn_send_curves_ext.clicked.connect(self._on_export_curves_for_external)

		b_lay.addLayout(ui.grid([self.btn_ingest_external, self.btn_ingest_all_hcc,
								 self.btn_refresh_ext_mh, self.btn_send_curves_ext]))
		return bridge_box

	def _build_batch(self):
		src_box = QtWidgets.QWidget()
		src_lay = QtWidgets.QVBoxLayout(src_box)
		mode_row = QtWidgets.QHBoxLayout()
		self.rb_src_maya = QtWidgets.QRadioButton("选中曲线 / XGen")
		self.rb_src_abc = QtWidgets.QRadioButton("Alembic")
		self.rb_src_maya.setChecked(True)
		self.cb_prefer_guides = QtWidgets.QCheckBox("优先引导线")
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
		for obj in (self.le_src_abc, self.btn_browse_abc):
			obj.setEnabled(False)
			self.rb_src_abc.toggled.connect(obj.setEnabled)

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

		self.cb_enable_clump = QtWidgets.QCheckBox("发束聚类")
		self.sp_clump_count = QtWidgets.QSpinBox()
		self.sp_clump_count.setRange(1, 2000)
		self.sp_clump_count.setValue(64)

		self.sp_clump_count.setEnabled(False)
		self.cb_enable_clump.toggled.connect(self.sp_clump_count.setEnabled)
		for i, (name, field) in enumerate((("保留比例", self.sp_sample_ratio), ("上限条数", self.sp_max_strands),
										 ("根部间距", self.sp_min_spacing), (self.cb_enable_clump, self.sp_clump_count))):
			smp_lay.addWidget(QtWidgets.QLabel(name) if isinstance(name, str) else name, i//2, i%2*2)
			smp_lay.addWidget(field, i//2, i%2*2+1)
		src_lay.addLayout(smp_lay)
		self.btn_extract_gen = QtWidgets.QPushButton("批量生成到当前层")
		self.btn_extract_gen.setProperty("tone", "primary")
		self.btn_extract_gen.clicked.connect(self._on_extract_and_build_current)
		src_lay.addWidget(self.btn_extract_gen)
		return src_box

	def _build_tab_geometry(self):
		container = QtWidgets.QWidget()
		c_lay = QtWidgets.QVBoxLayout(container)
		c_lay.setContentsMargins(4, 4, 4, 4)

		self.sub_tabs_geo = ui.Tabs(secondary=True)
		self.sub_tabs_geo.addTab(ui.scroll(self._build_subtab_single_card_refine()), "单卡与笔刷")
		self.sub_tabs_geo.addTab(self._build_subtab_layer_geometry(), "整层形态")
		self.sub_tabs_geo.addTab(self._build_guide_tools(), "引导线与绑定")
		self.sub_tabs_geo.addTab(self._build_surface_tools(), "贴合与分壳")
		c_lay.addWidget(self.sub_tabs_geo, 1)
		return container

	def _action_button(self, label, action):
		button = QtWidgets.QPushButton(label)
		button.clicked.connect(lambda: self._run_guide_action(action))
		return button

	@staticmethod
	def _number(label, maximum, value, suffix="", minimum=0, decimals=0):
		spin = QtWidgets.QDoubleSpinBox() if decimals else QtWidgets.QSpinBox()
		if decimals:
			spin.setDecimals(decimals)
			spin.setSingleStep(0.05)
		spin.setRange(minimum, maximum)
		spin.setValue(value)
		spin.setPrefix(label + "  ")
		spin.setSuffix(suffix)
		return spin

	def _build_guide_tools(self):
		w, lay = ui.page()

		def section(title, rows, hint=""):
			box = QtWidgets.QGroupBox(title)
			stack = QtWidgets.QVBoxLayout(box)
			if hint:
				stack.addWidget(ui.label(hint, wrap=True))
			items = [self._action_button(*item) if isinstance(item, tuple) else item for row in rows for item in row]
			stack.addWidget(ui.ActionGrid(items))
			lay.addWidget(box)

		self.sp_edit_count = self._number("目标 CV 数", 128, 6, minimum=2)
		self.sp_copy_offset = self._number("沿 X 偏移", 100., 0., " cm", -100., 2)
		self.sp_pick_count = self._number("端点数", 128, 1, minimum=1)
		self.sp_pick_ratio = self._number("保留", 100, 50, " %")
		section("多级绑定", [
			[("选上级主控", "parent"), ("选顶层主控", "top"), ("选直接下级", "children"), ("选整束引导线", "leaves")],
			[("绑定主控线", "bind"), ("解绑并恢复原形", "restore"), ("解包保留变形", "unpack"), ("提取独立曲线", "extract")],
		], "同层主控可再次成束。先解除最外层，再调整下级或单张发片。")
		section("复制、重建与选择", [
			[self.sp_copy_offset, ("独立复制发片", "duplicate"), self.sp_edit_count, ("重建选中引导线", "rebuild")],
			[self.sp_pick_count, ("选发根 CV", "root"), ("选发梢 CV", "tip"), ("反转根梢", "reverse")],
			[("锁根", "lock"), ("解锁根部", "unlock"), ("冻结单卡", "freeze"), ("解冻单卡", "thaw")],
		])
		section("选区与跨层整理", [
			[("选对应卡面", "faces"), ("选所属组", "groups"), ("复制到当前层", "copy_into"), ("移到当前层", "move_into")],
		], "选源卡或引导线，再用顶部下拉框切到目标层。转入后按目标层的截面与绑定生成。")
		self.cmb_pivot = QtWidgets.QComboBox()
		for label, value in (("各自发根", "root"), ("选区中心", "bounds"), ("自定义枢轴", "custom")):
			self.cmb_pivot.addItem(label, value)
		self.sp_scale = self._number("比例", 10., 1.2, minimum=.1, decimals=2)
		self.pivot_xyz = [self._number(axis, 1.e5, 0., " cm", minimum=-1.e5, decimals=2) for axis in "XYZ"]
		section("等比缩放", [
			[self.cmb_pivot, self.sp_scale, ("缩放选中", "scale"), ("反向缩放", "inverse")],
			self.pivot_xyz,
		], "按比例调整引导线、宽度和拱高。锁根卡绕自身发根缩放。")
		def update_pivot(*_):
			for field in self.pivot_xyz:
				field.setVisible(self.cmb_pivot.currentData() == "custom")
		self.cmb_pivot.currentIndexChanged.connect(update_pivot)
		update_pivot()
		self.sp_edit_seed = self._number("随机种子", 999999, 101)
		self.sp_jitter = self._number("控制点 ±", 10., .05, " cm", decimals=3)
		self.sp_edit_width = self._number("宽度 ±", 90, 10, " %")
		self.sp_edit_twist = self._number("扭转 ±", 180, 8, " °")
		self.sp_edit_length = self._number("长度 ±", 90, 5, " %")
		self.sp_edit_rotation = [self._number(f"旋转 {axis} ±", 180, 0, " °") for axis in "XYZ"]
		self.sp_edit_arch = self._number("拱高 ±", 100, 0, " %")
		self.cb_pin_tip = QtWidgets.QCheckBox("保持发梢位置")
		section("随机变化", [
			[self.sp_edit_seed, self.sp_pick_ratio, ("随机筛选", "random_select"), self.cb_pin_tip],
			[self.sp_jitter, self.sp_edit_width, self.sp_edit_twist, self.sp_edit_length],
			[*self.sp_edit_rotation, self.sp_edit_arch],
		])
		lay.addLayout(ui.row(self._action_button("预览随机变化", "random_preview"),
			self._action_button("应用随机变化", "random")))
		self.cmb_warp_axis = QtWidgets.QComboBox()
		self.cmb_warp_axis.addItems(["自动长轴", "X 轴", "Y 轴", "Z 轴"])
		self.cb_warp_flip = QtWidgets.QCheckBox("反向")
		section("沿曲线变形", [
			[self.cmb_warp_axis, self.cb_warp_flip, ("沿曲线绑定副本", "warp"), ("烘焙独立网格", "bake_warp")],
		], "选中一个网格和一条曲线，在副本上创建变形。")
		self.cmb_transfer = QtWidgets.QComboBox()
		for title, keys in (("只传递 UV", ("uv_slot_index", "flip_u")),
							("只传递宽度与拱高", ("width_scale", "arch_scale")),
							("只传递扭转与倾角", ("twist_offset_deg", "twist_tip_offset_deg", "tilt_offset_deg"))):
			self.cmb_transfer.addItem(title, keys)
		section("单卡属性传递", [
			[("复制选中卡参数", "copy"), self.cmb_transfer, ("粘贴所选属性", "transfer")],
		])
		lay.addWidget(self._action_button("注册 Maya 热键编辑器命令（不占用按键）", "hotkeys"))
		lay.addStretch()
		return ui.scroll(w)

	def _ramp_controls(self, ramp):
		edit_button = QtWidgets.QPushButton("编辑控制点")
		copy = QtWidgets.QPushButton("复制")
		paste = QtWidgets.QPushButton("粘贴")
		def edit_points():
			dialog = RampDialog(ramp, self)
			if (dialog.exec() if hasattr(dialog, "exec") else dialog.exec_()):
				ramp.set_points(dialog.preview.points())
			dialog.deleteLater()
		def paste_points():
			points = getattr(self, "_ramp_clipboard", None)
			if not points:
				self.lbl_status.setText("请先复制一条参数曲线。")
				return
			if ramp.monotone and (points[0][1] != 0. or points[-1][1] != 1. or
					any(a[1] >= b[1] or "step" in a for a,b in zip(points, points[1:]))):
				self.lbl_status.setText("UV 间距需要从 0 到 1 递增，不能使用阶梯。")
				return
			ramp.set_points(points)
			self.lbl_status.setText("已粘贴曲线，应用参数后重建。")
		edit_button.clicked.connect(edit_points)
		copy.clicked.connect(lambda: setattr(self, "_ramp_clipboard", ramp.points()))
		paste.clicked.connect(paste_points)
		box = QtWidgets.QVBoxLayout()
		box.addWidget(ramp)
		box.addLayout(ui.row(edit_button, copy, paste))
		return box

	def _build_surface_tools(self):
		w, lay = ui.page()
		surface = QtWidgets.QGroupBox("根部贴合与厚度")
		s_lay = QtWidgets.QVBoxLayout(surface)
		self.sp_contact = self._number("根部贴合", 1., 0., decimals=2)
		self.sp_falloff = self._number("影响范围", 1., .2, minimum=.01, decimals=2)
		self.sp_thickness = self._number("厚度", 1., 0., " cm", decimals=3)
		s_lay.addWidget(ui.ActionGrid([self.sp_contact, self.sp_falloff, self.sp_thickness], wide=3, threshold=515))
		self.sp_contact_limit = self._number("贴合形变上限", 1., 0., decimals=2)
		self.sp_contact_limit.setSpecialValueText("贴合形变不限")
		self.sp_contact_limit.setToolTip("相邻点的贴合位移差相对于原边长的上限。0 不限，0.25 表示最多 25%。")
		self.sp_wall_steps = self._number("厚度分段", 8, 1, minimum=1)
		self.cb_wall_uv = QtWidgets.QCheckBox("侧壁独立 UV")
		self.cb_wall_hard = QtWidgets.QCheckBox("侧壁硬边")
		self.cb_wall_uv.setToolTip("按周边顺序将侧壁展开为独立条带，复用当前壳槽位。")
		s_lay.addLayout(ui.row(self.sp_contact_limit, self.sp_wall_steps))
		s_lay.addLayout(ui.row(self.cb_wall_uv, self.cb_wall_hard))
		def wall_state(value):
			for widget in (self.sp_wall_steps, self.cb_wall_uv, self.cb_wall_hard):
				widget.setEnabled(value > 0.)
		self.sp_thickness.valueChanged.connect(wall_state)
		wall_state(0.)
		s_lay.addWidget(ui.label("贴合需拾取头皮。厚度为 0 时保持单面，管状截面不加厚。", wrap=True))
		lay.addWidget(surface)
		self.ramp_spacing = ProceduralRampWidget(default_points=[[0., 0.], [1., 1.]], y_min=0., y_max=1.,
			title_label="纵向 UV 间距 · 双击加点，保持递增")
		self.ramp_spacing.monotone = True
		lay.addLayout(self._ramp_controls(self.ramp_spacing))
		box = QtWidgets.QGroupBox("分壳 UV")
		box_lay = QtWidgets.QVBoxLayout(box)
		box_lay.addWidget(ui.label("十字片、编发和自定义截面可分别指定槽位。0 跟随单卡。", wrap=True))
		columns = [QtWidgets.QVBoxLayout(), QtWidgets.QVBoxLayout()]
		box_lay.addWidget(ui.AdaptiveRow(*columns, width=415))
		self.shell_controls = []
		for i in range(10):
			slot = self._number(f"壳 {i + 1}  槽", 999, 0)
			slot.setSpecialValueText(f"壳 {i + 1}  跟随")
			flip = QtWidgets.QCheckBox("反向 U")
			self.shell_controls.append((slot, flip))
			columns[i // 5].addLayout(ui.row((slot, 1), flip))
		lay.addWidget(box)
		templates = QtWidgets.QGroupBox("场景形态模板")
		template_box = QtWidgets.QVBoxLayout(templates)
		row = QtWidgets.QHBoxLayout()
		template_box.addLayout(row)
		self.cmb_templates = QtWidgets.QComboBox()
		self.cmb_templates.setEditable(True)
		self.cmb_templates.addItems(list(mayaio._get_json_attr(mayaio.ROOT_GROUP_NAME, "zionShapeTemplates") or {}))
		self.cmb_templates.setMinimumWidth(75)
		self.cmb_templates.lineEdit().setPlaceholderText("输入模板名")
		row.addWidget(self.cmb_templates, 1)
		row.addWidget(self._action_button("保存模板", "save_template"))
		row.addWidget(self._action_button("载入到面板", "load_template"))
		template_box.addWidget(self._action_button("浏览缩略图与排序", "template_library"))
		lay.addWidget(templates)
		self.btn_apply_surface = QtWidgets.QPushButton("应用参数并重建当前层")
		self.btn_apply_surface.setProperty("tone", "primary")
		self.btn_apply_surface.clicked.connect(self._on_rebuild_current_from_curves)
		self.btn_apply_surface.setMinimumHeight(32)
		lay.addStretch(1)
		return ui.with_actions(w, self.btn_apply_surface)

	def _template_library(self):
		root = mayaio.ROOT_GROUP_NAME
		data = mayaio._get_json_attr(root, "zionShapeTemplates") or {}
		if not data:
			self.lbl_status.setText("请先输入名称并保存一个形态模板。")
			return
		dlg = library.TemplateDialog(data,self.cmb_templates.currentText(),self)
		if dlg.exec() == QtWidgets.QDialog.Accepted:
			order = dlg.order()
			if order != list(data):
				mayaio._set_json_attr(root,"zionShapeTemplates",{name:data[name] for name in order})
				self.cmb_templates.clear()
				self.cmb_templates.addItems(order)
			self.cmb_templates.setCurrentText(dlg.items.currentItem().text())
			if dlg.load:
				self._shape_template(False)
		dlg.deleteLater()

	def _shape_template(self, save):
		key = self.cmb_templates.currentText().strip()
		if not key:
			raise ValueError("请输入或选择模板名。")
		cfg = self._current_layer()
		root = mayaio.ROOT_GROUP_NAME
		templates = mayaio._get_json_attr(root, "zionShapeTemplates") or {}
		if save:
			self._save_ui_to_current_layer()
			data = cfg.to_dict()
			for field in ("name", "role", "source_kind", "layer_depth", "sample_ratio", "max_strands",
						  "min_root_spacing_cm", "enable_clumping", "clump_count"):
				data.pop(field, None)
			templates[key] = data
			mayaio._set_json_attr(mayaio._ensure_group(root), "zionShapeTemplates", templates)
			if self.cmb_templates.findText(key) < 0:
				self.cmb_templates.addItem(key)
			self.lbl_status.setText(f"已保存场景模板「{key}」。")
		else:
			if key not in templates:
				raise ValueError("场景中没有该模板。")
			data = cfg.to_dict()
			data.update(templates[key])
			self.layers[self.current_layer_idx] = core.CardLayerConfig.from_dict(data)
			self._load_layer_to_ui()
			self.lbl_status.setText(f"已载入「{key}」，点击应用后生效。")

	def _random_options(self, strength=1.):
		return dict(seed=self.sp_edit_seed.value(),width=strength*self.sp_edit_width.value()/100.,
			twist=strength*self.sp_edit_twist.value(),jitter=strength*self.sp_jitter.value(),
			length=strength*self.sp_edit_length.value()/100.,arch=strength*self.sp_edit_arch.value()/100.,
			rotation=tuple(strength*sp.value() for sp in self.sp_edit_rotation),
			pin_tip=self.cb_pin_tip.isChecked())

	def _preview_random(self):
		self._live_sync.flush()
		batches = edit._guides()
		guides = [g for b in batches for g in b["curves"] if not mayaio.get_curve_card_override(g)["frozen"]]
		if not guides or any(edit._controller(g) for g in guides):
			raise RuntimeError("请选择已解冻、未绑定的发片。")
		dlg = QtWidgets.QDialog(self)
		dlg.setWindowTitle("预览随机变化")
		dlg.setMinimumWidth(320)
		lay = QtWidgets.QVBoxLayout(dlg)
		text = ui.label("", "count")
		lay.addWidget(text)
		slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
		slider.setRange(0,100)
		slider.setValue(100)
		lay.addWidget(slider)
		lay.addWidget(ui.label("预览固定当前分段，确认后按图层设置更新。",wrap=True))
		buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
		buttons.accepted.connect(dlg.accept)
		buttons.rejected.connect(dlg.reject)
		lay.addWidget(buttons)
		timer = QtCore.QTimer(dlg)
		timer.setSingleShot(True)
		def preview():
			try:
				edit.preview_random(batches,self.uv_slots,**self._random_options(slider.value()/100.))
			except Exception as exc:
				text.setText(str(exc))
				buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
		def change(value):
			text.setText(f"{len(guides)} 张发片    ·    随机强度 {value}%")
			if not timer.isActive():
				timer.start(40)
		timer.timeout.connect(preview)
		slider.valueChanged.connect(change)
		change(slider.value())
		try:
			accepted = dlg.exec() == QtWidgets.QDialog.Accepted
			amount = slider.value()
		finally:
			timer.stop()
			dlg.deleteLater()
			edit.preview_random(batches,self.uv_slots,restore=True,**self._random_options())
		if accepted and amount:
			edit.edit_guides("random",self.uv_slots,nodes=guides,**self._random_options(amount/100.))
			self._lod_meshes = {}
			self._refresh_layer_list()
			self._update_hud_stats()
			self.lbl_status.setText(f"已按 {amount}% 强度随机调整 {len(guides)} 张发片。")

	def _run_guide_action(self, action):
		try:
			cfg = self._current_layer()
			opts = dict(scalp_mesh=self.le_scalp.text().strip() or None,
						proxy_mesh=self.le_proxy.text().strip() or None, proxy_normal_blend=self.sp_proxy_blend.value())
			if action == "hotkeys":
				register_hair_commands()
				self.lbl_status.setText("已注册命令。可在 Maya 热键编辑器 → Zion Hair Cards 给 ZionHairRadial 分配按键。")
				return
			if action == "random_preview":
				return self._preview_random()
			if action == "template_library":
				return self._template_library()
			if action in ("save_template", "load_template"):
				return self._shape_template(action == "save_template")
			if action in ("combine", "bake"):
				self._live_sync.flush()
				layers = mayaio.list_scene_layers()
				if action == "bake":
					layers = [l for l in layers if l["config"].name == cfg.name]
				out = edit.combine_layers(layers)
				self.lbl_status.setText(f"已合并 {len(layers)} 个图层为独立网格 {out}。")
				return
			if action in ("warp", "bake_warp"):
				out = edit.warp_mesh_copy(axis=self.cmb_warp_axis.currentIndex()+1, flip=self.cb_warp_flip.isChecked()) if action == "warp" else edit.bake_warp_copy()
				self.lbl_status.setText(f"已生成 {out}，原对象保留。")
				return
			if action == "extract":
				group = edit.extract_guides()
				self.lbl_status.setText(f"已提取独立引导线至 {group}。")
				return
			if action == "copy":
				return self._on_copy_card_override()
			if action == "transfer":
				if not self._override_clipboard:
					raise RuntimeError("请先复制单卡参数。")
				return self._apply_single_card_override_patch({k: self._uv_clipboard[k] for k in self.cmb_transfer.currentData()})
			if action in ("root", "tip", "random_select"):
				edit.select_guides("random" if action == "random_select" else action, count=self.sp_pick_count.value(),
								   percent=self.sp_pick_ratio.value(), seed=self.sp_edit_seed.value())
				return
			if action in ("parent", "top", "children", "leaves"):
				selected = edit.select_bundle(action)
				self.lbl_status.setText(f"已选中 {len(selected)} 条曲线。")
				return
			if action in ("faces", "groups"):
				selected = edit.select_card_parts(action)
				unit = "个图层组" if action == "groups" else "张发片的面"
				self.lbl_status.setText(f"已选中 {len(selected)} {unit}。")
				return
			if action in ("move_into", "copy_into"):
				self._save_ui_to_current_layer()
				self._live_sync.flush()
				move = action == "move_into"
				selected = edit.transfer_cards(cfg, self.uv_slots, move, **opts)
				verb = "移动" if move else "复制"
				msg = f"已将 {len(selected)} 张发片{verb}到「{cfg.name}」。"
			elif action in ("scale", "inverse"):
				factor = self.sp_scale.value()
				if action == "inverse":
					factor = 1. / factor
				count = edit.scale_guides(self.uv_slots, factor, self.cmb_pivot.currentData(),
										  [field.value() for field in self.pivot_xyz])
				msg = f"已将 {count} 张发片缩放至 {factor:.3g} 倍。"
			elif action == "heal":
				edit.heal_layer(cfg.name, self.uv_slots, **opts)
				msg = f"已从引导线修复「{cfg.name}」。"
			elif action == "bind":
				if edit.bundle_layer_name() != cfg.name:
					raise RuntimeError("请先切换至选中发片所在图层。")
				ctrl = edit.bind_guides(count=self.sp_edit_count.value())
				msg = f"已绑定至 {ctrl}。拖动主控 CV 调整整束，也可选中它与其他束继续绑定。"
			elif action in ("unpack", "restore"):
				released = edit.release_bundle(restore=action == "restore")
				for b in mayaio.resolve_selected_cards_and_curves():
					config = b["layer"]["config"]
					mayaio.update_cards_inplace(config.name, b["card_indices"], config, self.uv_slots, **opts)
				msg = f"已解除最外一级控制，涉及 {len(released)} 条引导线。"
			else:
				done = edit.edit_guides(action,self.uv_slots,count=self.sp_edit_count.value(),
					offset=self.sp_copy_offset.value(),**self._random_options(),**({} if action == "random" else opts))
				msg = f"已处理 {len(done)} 条引导线。"
			self._lod_meshes = {}
			self._refresh_layer_list()
			self._update_hud_stats()
			self.lbl_status.setText(msg)
		except Exception as exc:
			self.lbl_status.setText(str(exc))
			cmds.warning(str(exc))

	def _build_subtab_single_card_refine(self):
		w, lay = ui.page()
		brush_box = QtWidgets.QGroupBox("视口笔刷")
		br_lay = QtWidgets.QVBoxLayout(brush_box)
		self.btn_brush_place = QtWidgets.QPushButton("直绘")
		self.btn_brush_sculpt = QtWidgets.QPushButton("雕刻")
		self.btn_brush_twist = QtWidgets.QPushButton("扭转 / 宽度")
		self.btn_brush_exit = QtWidgets.QPushButton("退出笔刷")
		self.btn_xray_toggle = QtWidgets.QPushButton("曲线置顶")
		for b in (self.btn_brush_place, self.btn_brush_sculpt, self.btn_brush_twist, self.btn_xray_toggle):
			b.setCheckable(True)

		self.btn_brush_place.clicked.connect(lambda: self._on_activate_brush("place"))
		self.btn_brush_sculpt.clicked.connect(lambda: self._on_activate_brush("sculpt"))
		self.btn_brush_twist.clicked.connect(lambda: self._on_activate_brush("twist_width"))
		self.btn_brush_exit.clicked.connect(lambda: self._on_activate_brush("select"))
		self.btn_xray_toggle.toggled.connect(self._on_toggle_xray_overlay)

		br_lay.addLayout(ui.grid([self.btn_brush_place, self.btn_brush_sculpt, self.btn_brush_twist, self.btn_brush_exit], 4))
		self.cmb_sculpt_mode = QtWidgets.QComboBox()
		for label, key in (("梳理", "sculpt"), ("整束移动", "move"), ("平滑", "smooth"), ("刷选", "select"), ("推拉", "pull"),
						   ("缩放", "scale"), ("沿梢伸缩", "extend"), ("剪短", "cut"), ("落笔剪发", "trim")):
			self.cmb_sculpt_mode.addItem(label, key)
		self.cmb_sculpt_mode.setToolTip("水平拖动可缩放、沿梢伸缩或剪短。推拉时上下拖动。刷选时 Ctrl 减选。落笔剪发在光标最近的控制线段裁切，每笔每张卡只剪一次。")
		self.cmb_sculpt_mode.currentIndexChanged.connect(self._sync_brush_options_if_loaded)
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

		self.sp_brush_freeze_tip = QtWidgets.QSpinBox()
		self.sp_brush_freeze_tip.setRange(0, 3)
		self.sp_brush_freeze_tip.setValue(0)

		self.sp_place_cvs = QtWidgets.QSpinBox()
		self.sp_place_cvs.setRange(3, 12)
		self.sp_place_cvs.setValue(6)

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

		self.sp_brush_freeze_root.setPrefix("冻根  ")
		self.sp_brush_freeze_tip.setPrefix("冻梢  ")
		self.sp_place_cvs.setPrefix("直绘 CV  ")
		br_lay.addLayout(ui.row("雕刻模式", (self.cmb_sculpt_mode, 1), self.btn_xray_toggle))
		br_lay.addLayout(ui.row("半径", (self.sp_brush_radius, 1), "力度", (self.sp_brush_strength, 1)))
		br_lay.addWidget(ui.AdaptiveRow(ui.row(self.sp_brush_freeze_root, self.sp_brush_freeze_tip, self.sp_place_cvs),
			ui.row(self.cb_brush_lock_len, self.cb_brush_backstop), 555, (3, 2)))
		br_lay.addWidget(ui.label("雕刻时按 B 拖动调半径。扭转时按 Shift 调宽度，按 Ctrl 调发梢。", wrap=True))
		lay.addWidget(brush_box)

		ov_box = QtWidgets.QGroupBox("选中发片")
		ov_lay = QtWidgets.QVBoxLayout(ov_box)

		self.btn_read_card_ov = QtWidgets.QPushButton("读取选中")
		self.btn_read_card_ov.clicked.connect(self._on_read_selected_card_override)

		self.btn_orient_normal = QtWidgets.QPushButton("对齐头皮")
		self.btn_orient_normal.clicked.connect(self._on_orient_cards_to_scalp)

		self.btn_copy_ov = QtWidgets.QPushButton("复制参数")
		self.btn_paste_ov = QtWidgets.QPushButton("粘贴参数")
		self.btn_reset_ov = QtWidgets.QPushButton("重置选中")
		self.btn_copy_ov.clicked.connect(self._on_copy_card_override)
		self.btn_paste_ov.clicked.connect(self._on_paste_card_override)
		self.btn_reset_ov.clicked.connect(self._on_reset_card_override)

		ov_lay.addWidget(ui.ActionGrid([self.btn_read_card_ov, self.btn_orient_normal, self.btn_copy_ov,
			self.btn_paste_ov, self.btn_reset_ov], wide=5, narrow=3, threshold=400))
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

		self.sld_ov_width, self.sp_ov_width = _add_slider_spin(0, "宽度倍率", "width_scale", 5, 500, 100.0, 2, " x", 1.0)
		self.sld_ov_twist, self.sp_ov_twist = _add_slider_spin(1, "整体扭转", "twist_offset_deg", -180, 180, 1.0, 1, " °", 0.0)
		self.sld_ov_twist_tip, self.sp_ov_twist_tip = _add_slider_spin(2, "发梢扭转", "twist_tip_offset_deg", -180, 180, 1.0, 1, " °", 0.0)
		self.sld_ov_tilt, self.sp_ov_tilt = _add_slider_spin(3, "法线倾角", "tilt_offset_deg", -45, 45, 1.0, 1, " °", 0.0)
		self.sld_ov_arch, self.sp_ov_arch = _add_slider_spin(4, "拱高倍率", "arch_scale", 0, 300, 100.0, 2, " x", 1.0)

		uv_ov_row = QtWidgets.QHBoxLayout()
		self.cmb_ov_uv_slot = QtWidgets.QComboBox()
		self.cmb_ov_uv_slot.currentIndexChanged.connect(self._on_ov_uv_slot_changed)
		self.cmb_ov_flip_u = QtWidgets.QComboBox()
		self.cmb_ov_flip_u.addItem("镜像跟随图层", None)
		self.cmb_ov_flip_u.addItem("正向", False)
		self.cmb_ov_flip_u.addItem("水平镜像", True)
		self.cmb_ov_flip_u.currentIndexChanged.connect(self._on_ov_flip_u_changed)

		uv_ov_row.addWidget(QtWidgets.QLabel("UV 槽位"))
		uv_ov_row.addWidget(self.cmb_ov_uv_slot, 1)
		uv_ov_row.addWidget(self.cmb_ov_flip_u, 1)

		ov_lay.addLayout(grid)
		ov_lay.addLayout(uv_ov_row)
		lay.addWidget(ov_box)

		# 2B. 曲线间插值补片 (Fill / Fill Plus + 头皮防穿插)
		fill_box = QtWidgets.QGroupBox("曲线间补片")
		f_lay = QtWidgets.QGridLayout(fill_box)

		self.sp_fill_count = QtWidgets.QSpinBox()
		self.sp_fill_count.setRange(1, 32)
		self.sp_fill_count.setValue(3)

		self.cmb_fill_mode = QtWidgets.QComboBox()
		self.cmb_fill_mode.addItem("顺序 · 至少 2 条", "chain")
		self.cmb_fill_mode.addItem("空间 · 至少 3 条", "volume")

		self.cb_fill_collide = QtWidgets.QCheckBox("补片避碰")
		self.cb_fill_collide.setChecked(True)
		self.sp_fill_offset = QtWidgets.QDoubleSpinBox()
		self.sp_fill_offset.setRange(0.0, 2.0)
		self.sp_fill_offset.setDecimals(2)
		self.sp_fill_offset.setSingleStep(0.05)
		self.sp_fill_offset.setSuffix(" cm")
		self.sp_fill_offset.setValue(0.15)
		self.cb_fill_collide.toggled.connect(self.sp_fill_offset.setEnabled)
		self.sp_fill_offset.valueChanged.connect(self._sync_brush_options_if_loaded)
		self.cb_fill_blend_ov = QtWidgets.QCheckBox("混合两端参数")
		self.cb_fill_blend_ov.setChecked(True)

		self.btn_fill_cards = QtWidgets.QPushButton("预览补片")
		self.btn_fill_cards.clicked.connect(self._on_open_fill_popup)
		f_lay.addLayout(ui.row("数量", self.sp_fill_count, (self.cmb_fill_mode, 1), self.btn_fill_cards), 0, 0)
		f_lay.addLayout(ui.row(self.cb_fill_collide, self.sp_fill_offset, self.cb_fill_blend_ov), 1, 0)
		self.btn_colliders = QtWidgets.QPushButton("拾取额外碰撞体")
		self.btn_colliders.setToolTip("先多选碰撞网格再拾取，随后选择引导线或主控。碰撞体仅在当前面板和场景有效。")
		self.btn_colliders.clicked.connect(self._pick_colliders)
		self.lbl_colliders = ui.label("0 个")
		clear = QtWidgets.QPushButton("清空")
		clear.clicked.connect(self._clear_colliders)
		self._clear_colliders()
		f_lay.addLayout(ui.row(self.btn_colliders,self.lbl_colliders,1,clear),2,0)
		lay.addWidget(fill_box)
		crv_box = QtWidgets.QGroupBox("曲线修整")
		crv_lay = QtWidgets.QVBoxLayout(crv_box)

		self.cmb_mirror_axis = QtWidgets.QComboBox()
		self.cmb_mirror_axis.addItems(["X", "Y", "Z"])
		self.cmb_mirror_axis.setFixedWidth(54)
		self.sp_mirror_plane = self._number("平面", 1.e5, 0., " cm", minimum=-1.e5, decimals=2)
		self.btn_crv_mirror = QtWidgets.QPushButton("镜像复制")
		self.sp_mirror_plane.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
		crv_lay.addLayout(ui.row("轴", self.cmb_mirror_axis, (self.sp_mirror_plane, 1), self.btn_crv_mirror))
		self.btn_crv_extend = QtWidgets.QPushButton("延长发梢 (+15%)")
		self.btn_crv_reduce = QtWidgets.QPushButton("缩短发梢 (-15%)")
		self.btn_crv_smooth = QtWidgets.QPushButton("锁根平滑")
		self.btn_crv_fix_root = QtWidgets.QPushButton("修正发根朝向")
		self.btn_edge_to_crv = QtWidgets.QPushButton("多边形边转发片")

		self.sp_smooth_pin_root = QtWidgets.QSpinBox()
		self.sp_smooth_pin_root.setRange(0, 3)
		self.sp_smooth_pin_root.setValue(1)
		self.sp_smooth_pin_root.setPrefix("锁根 CV  ")

		self.btn_crv_mirror.clicked.connect(self._on_mirror_selected_curves)
		self.btn_crv_extend.clicked.connect(lambda: self._on_modify_curves("extend"))
		self.btn_crv_reduce.clicked.connect(lambda: self._on_modify_curves("reduce"))
		self.btn_crv_smooth.clicked.connect(lambda: self._on_modify_curves("smooth"))
		self.btn_crv_fix_root.clicked.connect(lambda: self._on_modify_curves("fix_root_to_scalp"))
		self.btn_edge_to_crv.clicked.connect(self._on_edges_to_layer_curves)

		crv_lay.addWidget(ui.ActionGrid([self._action_button("选对应卡面", "faces"), self.btn_crv_fix_root,
			self.btn_crv_extend, self.btn_crv_reduce, self.btn_crv_smooth, self.sp_smooth_pin_root,
			self.btn_edge_to_crv, self._source_curve_button()]))
		lay.addWidget(crv_box)
		lay.addStretch(1)
		return w

	def _source_curve_button(self):
		self.btn_sel_src_crv = QtWidgets.QPushButton("反选引导线")
		self.btn_sel_src_crv.clicked.connect(lambda: mayaio.select_source_curves_from_selection())
		return self.btn_sel_src_crv

	def _build_subtab_layer_geometry(self):
		w, lay = ui.page()

		geo_box = QtWidgets.QGroupBox("截面与分段")
		g_lay = QtWidgets.QGridLayout(geo_box)
		g_lay.setContentsMargins(6, 6, 6, 6)

		self.cmb_profile = QtWidgets.QComboBox()
		self.cmb_profile.addItem("V-Arc 折弧", "v_arc")
		self.cmb_profile.addItem("U-Arc 圆弧", "u_arc")
		self.cmb_profile.addItem("Flat 平面", "flat")
		self.cmb_profile.addItem("Cross 十字片", "cross")
		self.cmb_profile.addItem("Tube 管状", "tube")
		self.cmb_profile.addItem("Braid 编发", "braid")
		self.cmb_profile.addItem("自定义截面", "custom")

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
		self.cmb_caps = QtWidgets.QComboBox()
		for label, value in (("管端开口", "none"), ("仅封发根", "root"), ("仅封发梢", "tip"), ("两端封口", "both")):
			self.cmb_caps.addItem(label, value)
		self.cmb_caps.setToolTip("封口后焊接管身接缝，端盖使用独立的圆形 UV。")
		self.sp_braid_turns = QtWidgets.QDoubleSpinBox()
		self.sp_braid_turns.setRange(0.5, 12.0)
		self.sp_braid_turns.setDecimals(1)
		self.sp_braid_turns.setValue(3.0)
		self.btn_edit_custom_profile = QtWidgets.QPushButton("编辑根部截面")
		self.btn_edit_custom_profile.clicked.connect(self._on_edit_custom_profile)
		self.btn_edit_end_profile = QtWidgets.QPushButton("编辑梢部截面")
		self.btn_edit_end_profile.clicked.connect(lambda: self._on_edit_custom_profile(tip=True))
		self.btn_clear_end_profile = QtWidgets.QPushButton("梢部跟随根部")
		self.btn_clear_end_profile.clicked.connect(self._clear_end_profile)
		self.ramp_profile = ProceduralRampWidget([[0., 0.], [1., 1.]], 0., 1., (110, 175, 235), "梢部截面权重")
		self.profile_edit = QtWidgets.QWidget()
		self.profile_edit.setLayout(self._ramp_controls(self.ramp_profile))

		self.cb_dyn_divs = QtWidgets.QCheckBox("按弧长")
		self.cb_dyn_divs.setToolTip("按弧长动态分段，右侧设置每段的目标长度")
		self.sp_target_seg_cm = QtWidgets.QDoubleSpinBox()
		self.sp_target_seg_cm.setRange(0.3, 10.0)
		self.sp_target_seg_cm.setDecimals(2)
		self.sp_target_seg_cm.setSuffix(" cm")
		self.sp_target_seg_cm.setValue(2.0)

		self.cb_curv_corr = QtWidgets.QCheckBox("防自交")
		self.cb_curv_corr.setChecked(True)
		self.sp_curv_strength = QtWidgets.QDoubleSpinBox()
		self.sp_curv_strength.setRange(0.0, 1.0)
		self.sp_curv_strength.setDecimals(2)
		self.sp_curv_strength.setSingleStep(0.1)
		self.sp_curv_strength.setValue(0.65)

		g_lay.addLayout(ui.row("截面", (self.cmb_profile, 1), "拱高", self.sp_arch_depth), 0, 0)
		self.sp_arch_depth.setSuffix(" cm")
		self.sp_tube_sides.setPrefix("管边数  ")
		self.sp_braid_turns.setPrefix("编发圈数  ")
		g_lay.addLayout(ui.row(self.sp_tube_sides, self.sp_braid_turns, self.btn_edit_custom_profile,
			self.btn_edit_end_profile, self.btn_clear_end_profile), 1, 0)
		g_lay.addWidget(self.profile_edit, 7, 0)
		g_lay.addLayout(ui.grid([ui.row("分段", self.sp_len_segs), ui.row("曲率", self.sp_bend_bias),
			ui.row(self.cb_dyn_divs, self.sp_target_seg_cm), ui.row(self.cb_curv_corr, self.sp_curv_strength)]), 2, 0)
		self.cb_dyn_divs.toggled.connect(self.sp_len_segs.setDisabled)
		self.cb_dyn_divs.toggled.connect(self.sp_target_seg_cm.setEnabled)
		self.cb_curv_corr.toggled.connect(self.sp_curv_strength.setEnabled)
		self.sp_target_seg_cm.setEnabled(False)
		self.sp_braid_count = self._number("股数", 8, 3, minimum=2)
		self.cmb_braid = QtWidgets.QComboBox()
		self.cmb_braid.addItem("交织发片", "braid")
		self.cmb_braid.addItem("绞绳圆股", "rope")
		self.cb_braid_reverse = QtWidgets.QCheckBox("反向编织")
		self.sp_braid_scale = self._number("股宽倍率", 5., 1., minimum=.1, decimals=2)
		self.cb_cross_tube = QtWidgets.QCheckBox("十字片加管")
		self.sp_cross_tube_size = self._number("管径比例", 1., .5, minimum=.1, decimals=2)
		self.sp_tube_x = self._number("管宽 X", 5., 1., minimum=.05, decimals=2)
		self.sp_tube_z = self._number("管厚 Z", 5., 1., minimum=.05, decimals=2)
		self.sp_width_subdiv = self._number("横向每边细分", 8, 1, minimum=1)
		g_lay.addLayout(ui.row(self.cmb_braid, self.sp_braid_count, self.cb_braid_reverse), 3, 0)
		g_lay.addLayout(ui.row(self.sp_braid_scale, self.sp_width_subdiv, self.cmb_caps), 6, 0)
		g_lay.addLayout(ui.row(self.cb_cross_tube, self.sp_cross_tube_size), 4, 0)
		g_lay.addLayout(ui.row(self.sp_tube_x, self.sp_tube_z), 5, 0)
		self.cmb_braid.currentIndexChanged.connect(self._update_profile_fields)
		self.cb_cross_tube.toggled.connect(self._update_profile_fields)
		self.cmb_profile.currentIndexChanged.connect(self._update_profile_fields)
		self._update_profile_fields()
		lay.addWidget(geo_box)

		w_box = QtWidgets.QGroupBox("宽度与扭转")
		w_lay = QtWidgets.QVBoxLayout(w_box)
		self.sp_width_cm = QtWidgets.QDoubleSpinBox()
		self.sp_width_cm.setRange(0.02, 20.0)
		self.sp_width_cm.setDecimals(3)
		self.sp_width_cm.setSuffix(" cm")

		self.sp_width_rand = QtWidgets.QDoubleSpinBox()
		self.sp_width_rand.setRange(0.0, 0.9)
		self.sp_width_rand.setDecimals(2)

		self.sp_seed = QtWidgets.QSpinBox()
		self.sp_seed.setRange(0, 999999)

		w_lay.addLayout(ui.row("宽度", self.sp_width_cm, "随机 ±", self.sp_width_rand))
		w_lay.addLayout(ui.row("随机种子", self.sp_seed, 1, ui.label("双击加点，右键删除")))
		self.ramp_width = ProceduralRampWidget(
			default_points=[[0.0, 1.0], [0.5, 0.9], [1.0, 0.2]],
			y_min=0.05,
			y_max=1.5,
			line_color=(92, 184, 148),
			title_label="宽度曲线",
		)
		self.ramp_twist = ProceduralRampWidget(
			default_points=[[0.0, 0.0], [1.0, 1.0]],
			y_min=-1.0,
			y_max=1.5,
			line_color=(110, 175, 235),
			title_label="扭转分布",
		)
		w_lay.addWidget(ui.AdaptiveRow(self._ramp_controls(self.ramp_width), self._ramp_controls(self.ramp_twist), 495))
		self.sp_taper = self._number("梢宽倍率", 5., 1., minimum=.01, decimals=2)
		self.sp_root_twist = self._number("根部扭转", 360., 0., " °", minimum=-360., decimals=1)
		w_lay.addLayout(ui.row(self.sp_taper, self.sp_root_twist))
		self.ramp_arch = ProceduralRampWidget([[0., 1.], [1., 1.]], 0., 2., (225, 182, 119), "拱高倍率")
		self.arch_edit = QtWidgets.QWidget()
		self.arch_edit.setLayout(self._ramp_controls(self.ramp_arch))
		self.arch_fold = ui.fold(w_lay, "沿发长调整拱高", self.arch_edit)
		self._update_profile_fields()
		lay.addWidget(w_box)

		ori_box = QtWidgets.QGroupBox("法线与朝向")
		o_lay = QtWidgets.QGridLayout(ori_box)
		o_lay.setContentsMargins(6, 6, 6, 6)
		o_lay.setHorizontalSpacing(4)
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

		o_lay.addWidget(QtWidgets.QLabel("法线权重"), 0, 0)
		o_lay.addWidget(self.sp_scalp_blend, 0, 1)
		o_lay.addWidget(QtWidgets.QLabel("内嵌"), 0, 2)
		o_lay.addWidget(self.sp_root_embed, 0, 3)
		o_lay.addWidget(QtWidgets.QLabel("整体扭转"), 1, 0)
		o_lay.addWidget(self.sp_twist, 1, 1)
		o_lay.addWidget(QtWidgets.QLabel("发梢扭转"), 1, 2)
		o_lay.addWidget(self.sp_twist_tip, 1, 3)
		o_lay.addWidget(QtWidgets.QLabel("随机 ±"), 2, 0)
		o_lay.addWidget(self.sp_twist_rand, 2, 1)
		o_lay.addWidget(QtWidgets.QLabel("法线倾角"), 2, 2)
		o_lay.addWidget(self.sp_tilt, 2, 3)
		lay.addWidget(ori_box)

		self.btn_apply_geo = QtWidgets.QPushButton("应用参数并重建当前层")
		self.btn_apply_geo.setMinimumHeight(36)
		self.btn_apply_geo.setProperty("tone", "primary")
		self.btn_apply_geo.clicked.connect(self._on_rebuild_current_from_curves)
		lay.addStretch(1)
		return ui.with_actions(w, self.btn_apply_geo)

	def _update_profile_fields(self, *_):
		key = self.cmb_profile.currentData()
		rope = key == "braid" and self.cmb_braid.currentData() == "rope"
		with_tube = key == "tube" or rope or (key == "cross" and self.cb_cross_tube.isChecked())
		self.sp_tube_sides.setVisible(with_tube or key == "braid")
		self.sp_tube_sides.setEnabled(with_tube)
		self.cmb_caps.setVisible(with_tube)
		for ctrl in self.sp_tube_x, self.sp_tube_z:
			ctrl.setVisible(with_tube)
		for ctrl in self.cb_cross_tube, self.sp_cross_tube_size:
			ctrl.setVisible(key == "cross")
		self.sp_cross_tube_size.setEnabled(with_tube)
		for ctrl in self.cmb_braid, self.cb_braid_reverse, self.sp_braid_scale, self.sp_braid_count:
			ctrl.setVisible(key == "braid")
		self.sp_width_subdiv.setVisible(key != "tube" and not rope)
		has_arch = key in ("v_arc", "u_arc", "custom") or (key == "braid" and not rope)
		self.sp_arch_depth.setEnabled(has_arch and key != "custom")
		if hasattr(self, "arch_fold"):
			self.arch_fold.setVisible(has_arch)
			self.arch_edit.setVisible(has_arch and self.arch_fold.isChecked())
		self.sp_braid_turns.setVisible(key == "braid")
		self.btn_edit_custom_profile.setVisible(key == "custom")
		self.btn_edit_end_profile.setVisible(key == "custom")
		has_tip = key == "custom" and bool(getattr(self._current_layer(), "custom_end_elements", []))
		self.btn_clear_end_profile.setVisible(has_tip)
		self.profile_edit.setVisible(has_tip)

	# ---------------- Tab 3 ----------------
	def _build_tab_uv(self):
		w, lay = ui.page()
		alpha_def = self.spec_data.get("alpha_uv_detect_defaults", {})

		self.btn_load_uv_tex = QtWidgets.QPushButton("加载贴图…")
		self.btn_load_uv_tex.clicked.connect(self._on_load_uv_texture)
		self.btn_detect_alpha_uv = QtWidgets.QPushButton("Alpha 识别")
		self.btn_detect_alpha_uv.setProperty("tone", "primary")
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

		self.btn_assign_mat = QtWidgets.QPushButton("全层预览材质")
		self.btn_assign_mat.setToolTip("给场景中所有发片层赋予双面预览材质")
		self.btn_assign_mat.clicked.connect(self._on_assign_preview_shader)
		lay.addLayout(ui.grid([self.btn_load_uv_tex, self.btn_detect_alpha_uv, self.btn_assign_mat], 3))
		for field, title in ((self.sp_alpha_thresh, "阈值"), (self.sp_alpha_dilate, "聚丝"), (self.sp_alpha_pad, "留白")):
			field.setPrefix(title + "  ")
		lay.addLayout(ui.grid([self.sp_alpha_thresh, self.sp_alpha_dilate, self.sp_alpha_pad], 3))

		left_col = QtWidgets.QVBoxLayout()
		self.uv_canvas = UVAtlasCanvasWidget()
		self.uv_canvas.slotSelected.connect(self._on_canvas_slot_clicked)
		self.uv_canvas.slotsStructureChanged.connect(self._on_canvas_slots_merged)
		self.uv_canvas.boxesEdited.connect(self._on_uv_boxes)
		tools = QtWidgets.QHBoxLayout()
		self.cmb_box_mode = QtWidgets.QComboBox()
		for label, mode in (("选择与赋槽", "select"), ("框选新槽", "draw"), ("移动槽位", "move"), ("缩放最近角", "resize")):
			self.cmb_box_mode.addItem(label, mode)
		self.cmb_box_mode.currentIndexChanged.connect(lambda _: setattr(self.uv_canvas, "edit_mode", self.cmb_box_mode.currentData()))
		tools.addWidget(self.cmb_box_mode, 1)
		for label, redo in (("撤销框", False), ("重做框", True)):
			b = QtWidgets.QPushButton(label)
			b.clicked.connect(lambda checked=False, r=redo: self.uv_canvas.restore_edit(r))
			tools.addWidget(b)
		left_col.addLayout(tools)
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

		self.cb_click_assign_uv = QtWidgets.QCheckBox("点击画布即赋给选中发片")
		self.cb_click_assign_uv.setChecked(True)

		view_row.addWidget(self.btn_uv_mode_rgb)
		view_row.addWidget(self.btn_uv_mode_alpha)
		view_row.addWidget(self.btn_uv_reset_view)
		view_row.addWidget(self.btn_uv_reset_merge)
		left_col.addLayout(view_row)
		left_col.addWidget(ui.label("滚轮缩放 · 中键平移 · Shift 划线合并 · Ctrl 划线拆分", wrap=True))

		self.btn_tile_view = QtWidgets.QPushButton("拼接预览")
		self.btn_tile_view.clicked.connect(self._tile_overview)
		split_row = QtWidgets.QHBoxLayout()
		split_row.addWidget(self.btn_tile_view)
		for cnt in (4, 6, 8):
			b = QtWidgets.QPushButton(f"等分 {cnt} 条")
			b.clicked.connect(lambda _=False, n=cnt: self._on_quick_split_uv(n))
			split_row.addWidget(b)
		left_col.addLayout(split_row)
		right_col = QtWidgets.QVBoxLayout()
		self.btn_reassign_uv = QtWidgets.QPushButton("赋给选中面")
		self.btn_reassign_uv.clicked.connect(self._on_reassign_selected_uv)
		right_col.addLayout(ui.row(self.cb_click_assign_uv, 1, self.btn_reassign_uv))
		self.tbl_uv_slots = QtWidgets.QTableWidget(0, 10)
		self.tbl_uv_slots.setHorizontalHeaderLabels(["启用", "槽位名", "U_min", "U_max", "权重", "参考宽", "V_min", "V_max", "旋转°", "UDIM"])
		self.tbl_uv_slots.horizontalHeader().setStretchLastSection(True)
		self.tbl_uv_slots.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
		self.tbl_uv_slots.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
		self.tbl_uv_slots.setMinimumHeight(175)
		self.tbl_uv_slots.setAlternatingRowColors(True)
		self.tbl_uv_slots.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
		self.tbl_uv_slots.currentCellChanged.connect(self._on_uv_row_changed)
		self.tbl_uv_slots.setColumnWidth(0, 40)
		self.tbl_uv_slots.setColumnWidth(1, 80)
		self.tbl_uv_slots.setColumnWidth(2, 56)
		self.tbl_uv_slots.setColumnWidth(3, 56)
		self.tbl_uv_slots.setColumnWidth(4, 46)
		for i in range(5, 10):
			self.tbl_uv_slots.setColumnWidth(i, 64)
		self.tbl_uv_slots.setToolTip("向右滚动编辑 V 范围、旋转角度与 UDIM。MetaHuman 建议 0°、1001。")
		self.tbl_uv_slots.itemChanged.connect(self._on_uv_table_edited)
		right_col.addWidget(self.tbl_uv_slots, 1)

		preset_row = QtWidgets.QHBoxLayout()
		self.btn_save_uv_json = QtWidgets.QPushButton("保存图集预设")
		self.btn_load_uv_json = QtWidgets.QPushButton("加载图集预设")
		self.btn_save_uv_json.clicked.connect(self._on_save_uv_preset)
		self.btn_load_uv_json.clicked.connect(self._on_load_uv_preset)
		preset_row.addWidget(self.btn_save_uv_json)
		preset_row.addWidget(self.btn_load_uv_json)
		right_col.addLayout(preset_row)
		self.slot_tile = ui.label("", "count")
		tile_row = ui.row(self.slot_tile, 1, spacing=3)
		for label, step, tip in (("←", -1, "左移一格"), ("→", 1, "右移一格"), ("↑", 10, "上移一格"),
								 ("↓", -10, "下移一格"), ("转 90°", 0, "将当前槽位逆时针旋转 90°")):
			button = QtWidgets.QPushButton(label)
			button.setToolTip(tip)
			button.setAccessibleName(tip)
			button.clicked.connect(lambda checked=False, delta=step: self._transform_slot(delta))
			tile_row.addWidget(button)
		right_col.addLayout(tile_row)
		self.btn_rand_uv_keep = QtWidgets.QPushButton("保持分布")
		self.btn_rand_uv_keep.setToolTip("全层随机重排槽位，保留各槽位现有的发片数量占比")
		self.btn_rand_uv_keep.clicked.connect(lambda: self._on_randomize_uvs(preserve_density=True))
		self.btn_rand_uv_uni = QtWidgets.QPushButton("均匀分布")
		self.btn_rand_uv_uni.clicked.connect(lambda: self._on_randomize_uvs(preserve_density=False))
		right_col.addLayout(ui.row("全层随机", self.btn_rand_uv_keep, self.btn_rand_uv_uni))
		lay.addWidget(ui.AdaptiveRow(left_col, right_col, 625, (6, 5)), 1)

		self.cmb_uv_mode = QtWidgets.QComboBox()
		self.cmb_uv_mode.addItem("按权重随机分配", "weighted_random")
		self.cmb_uv_mode.addItem("匹配发片宽度", "width_match")
		self.cmb_uv_mode.addItem("首个启用槽位", "single")

		self.sp_flip_u = QtWidgets.QDoubleSpinBox()
		self.sp_flip_u.setRange(0.0, 1.0)
		self.sp_flip_u.setDecimals(2)

		self.cb_root_top = QtWidgets.QCheckBox("发根在贴图顶部")
		self.cb_root_top.setChecked(True)
		self.cb_root_top.toggled.connect(self.uv_canvas.set_root_at_top)

		self.cmb_uv1_mode = QtWidgets.QComboBox()
		self.cmb_uv1_mode.addItem("发根头皮 UV", "root_point")
		self.cmb_uv1_mode.addItem("逐顶点投影", "per_vertex")

		self.sp_flip_u.setPrefix("镜像概率  ")
		self.cb_root_top.setToolTip("UV0 发根位于 Maya 的 V_max，对应 UE 的 V=0")
		lay.addWidget(ui.AdaptiveRow(ui.row("UV0", (self.cmb_uv_mode, 1), self.sp_flip_u),
			ui.row("UV1", (self.cmb_uv1_mode, 1), self.cb_root_top), 665))
		return w

	# ---------------- Tab 4 ----------------
	def _build_tab_export(self):
		w, lay = ui.page()
		post_box = QtWidgets.QWidget()
		p_lay = QtWidgets.QVBoxLayout(post_box)
		p_lay.setContentsMargins(0, 0, 0, 0)
		self.sp_proxy_blend = QtWidgets.QDoubleSpinBox()
		self.sp_proxy_blend.setRange(0.0, 1.0)
		self.sp_proxy_blend.setDecimals(2)
		self.sp_proxy_blend.setValue(0.85)
		self.btn_transfer_norm = QtWidgets.QPushButton("传递并锁定法线")
		self.btn_toggle_norm = QtWidgets.QPushButton("显示法线")
		self.btn_toggle_norm.setCheckable(True)
		self.btn_transfer_norm.clicked.connect(self._on_transfer_normals)
		self.btn_toggle_norm.toggled.connect(self._on_toggle_normals)

		self.cmb_vc_preset = QtWidgets.QComboBox()
		for k in self.spec_data.get("vertex_color_presets", {}):
			self.cmb_vc_preset.addItem(k, k)
		self.btn_refresh_vc = QtWidgets.QPushButton("刷新顶点色")
		self.btn_toggle_vc = QtWidgets.QPushButton("预览顶点色")
		self.btn_toggle_vc.setCheckable(True)
		self.btn_refresh_vc.clicked.connect(self._on_refresh_vertex_colors)
		self.btn_toggle_vc.toggled.connect(self._on_toggle_vcolors)

		self.sp_proxy_blend.setPrefix("混合  ")
		self.sp_proxy_blend.valueChanged.connect(self._sync_brush_options_if_loaded)
		p_lay.addWidget(ui.label("法线传递、顶点色刷新和顶点选择会作用于所有发片层。", wrap=True))
		p_lay.addLayout(ui.row((self.sp_proxy_blend, 1), self.btn_transfer_norm, self.btn_toggle_norm))
		p_lay.addLayout(ui.row((self.cmb_vc_preset, 1), self.btn_refresh_vc, self.btn_toggle_vc))
		self.btn_sel_roots = QtWidgets.QPushButton("选发根顶点")
		self.btn_sel_tips = QtWidgets.QPushButton("选发梢顶点")
		self.btn_sel_roots.clicked.connect(lambda: mayaio.select_card_roots_or_tips(self._all_layer_meshes(), "roots"))
		self.btn_sel_tips.clicked.connect(lambda: mayaio.select_card_roots_or_tips(self._all_layer_meshes(), "tips"))
		p_lay.addLayout(ui.row(self.btn_sel_roots, self.btn_sel_tips))
		p_lay.addLayout(ui.row(self._action_button("合并当前层副本", "bake"), self._action_button("合并全部层副本", "combine"),
							  self._action_button("修复当前层", "heal")))
		ui.fold(lay, "法线、顶点色与网格整理", post_box)

		lod_box = QtWidgets.QGroupBox("UE5 输出  ·  全部发片层")
		l_lay = QtWidgets.QVBoxLayout(lod_box)
		self.btn_gen_lods = QtWidgets.QPushButton("生成 LOD 0 / 1 / 2")
		self.btn_gen_lods.clicked.connect(self._on_generate_lods)
		self.cb_preserve_ext_lod0 = QtWidgets.QCheckBox("LOD0 保留外部精修原模")
		self.cb_preserve_ext_lod0.setChecked(bool(self.spec_data.get("bridge_defaults", {}).get("preserve_external_lod0", True)))
		self.lbl_lod_info = ui.label("未生成 LOD 时，直接合并现有发片层导出。", wrap=True)

		self.cmb_export_mode = QtWidgets.QComboBox()
		self.cmb_export_mode.addItem("发片网格 + Groom Cards", "both")
		self.cmb_export_mode.addItem("仅发片网格", "standalone_mesh")
		self.cmb_export_mode.addItem("仅 Groom Cards", "groom_cards")
		self.cb_z_up = QtWidgets.QCheckBox("Z 轴向上")
		self.cb_z_up.setChecked(True)
		self.cb_include_lods = QtWidgets.QCheckBox("包含已生成的 LOD")
		self.cb_include_lods.setChecked(True)
		self.cb_include_lods.setToolTip("只对发片网格 FBX 生效")
		self.cmb_export_mode.currentIndexChanged.connect(
			lambda *_: self.cb_include_lods.setEnabled(self.cmb_export_mode.currentData() != "groom_cards"))

		self.le_fbx_out = QtWidgets.QLineEdit()
		self.le_fbx_out.setPlaceholderText("选择 FBX 保存位置…")
		self.btn_browse_fbx = QtWidgets.QPushButton("浏览…")
		self.btn_browse_fbx.clicked.connect(self._on_browse_fbx)
		l_lay.addLayout(ui.row("类型", (self.cmb_export_mode, 1)))
		l_lay.addLayout(ui.row("路径", (self.le_fbx_out, 1), self.btn_browse_fbx))
		l_lay.addLayout(ui.row(self.cb_z_up, self.cb_include_lods, 1))
		l_lay.addSpacing(4)
		l_lay.addLayout(ui.row(self.btn_gen_lods, self.cb_preserve_ext_lod0, 1))
		l_lay.addWidget(self.lbl_lod_info)
		lay.addWidget(lod_box)

		self.lbl_report_summary = ui.label("导出前会自动检查，也可提前查看修复建议。", wrap=True)
		lay.addLayout(ui.row(ui.label("MetaHuman 规范检查", "section"), (self.lbl_report_summary, 1), spacing=14))
		self.tbl_report = ui.CheckReport()
		self.cmb_export_mode.currentIndexChanged.connect(self._reset_report)
		lay.addWidget(self.tbl_report, 1)

		self.btn_validate = QtWidgets.QPushButton("规范检查")
		self.btn_validate.setMinimumHeight(38)
		self.btn_export_fbx = QtWidgets.QPushButton("导出 FBX")
		self.btn_export_fbx.setMinimumHeight(38)
		self.btn_export_fbx.setProperty("tone", "primary")
		self.btn_validate.clicked.connect(self._on_validate)
		self.btn_export_fbx.clicked.connect(self._on_export_fbx)
		return ui.with_actions(w, self.btn_validate, self.btn_export_fbx)

	# ------------------------------------------------------------------
	# 状态同步与数据绑定
	# ------------------------------------------------------------------

	def _pick_mesh_to(self, line_edit):
		sel = cmds.ls(selection=True, long=True) or []
		for n in sel:
			if cmds.nodeType(n) == "mesh" or cmds.listRelatives(n, shapes=True, type="mesh"):
				line_edit.setText(n)
				self._sync_brush_options_if_loaded()
				self.lbl_status.setText(f"已拾取{'头皮' if line_edit is self.le_scalp else '代理头壳'}「{n.rsplit('|', 1)[-1]}」。")
				return
		QtWidgets.QMessageBox.information(self, "提示", "请先在视口或大纲中选中一个多边形网格。")

	def _restore_library(self):
		# 等 Maya 结束撤销或重做，再刷新集合筛选和模板顺序，保留未应用的造型参数。
		if getattr(self,"_closing",False):
			return
		self._refresh_collections()
		self._refresh_freeze_state()
		names = list(mayaio._get_json_attr(mayaio.ROOT_GROUP_NAME,"zionShapeTemplates") or {})
		if names != [self.cmb_templates.itemText(i) for i in range(self.cmb_templates.count())]:
			current = self.cmb_templates.currentText()
			self.cmb_templates.clear()
			self.cmb_templates.addItems(names)
			if current:
				self.cmb_templates.setEditText(current)

	def _on_scene_opened(self):
		self.cmb_sets.setCurrentIndex(0)
		if hasattr(self, "_radial"):
			self._radial.hide()
		self._clear_colliders()
		self._close_fill_popup(scene_changed=True)
		self._reset_layer_flow()
		self.btn_layers.setChecked(False)
		self.tabs.setCurrentIndex(0)
		self.sub_tabs_geo.setCurrentIndex(0)
		self.layers = [core.CardLayerConfig.from_dict(d) for d in self.spec_data.get("default_layers", [])]
		self.uv_slots = [core.UVSlot.from_dict(d) for d in self.spec_data.get("default_uv_slots", [])]
		self.current_layer_idx = 0
		self._lod_meshes = {}
		self._lod_revision = None
		self.lbl_lod_info.setText("未生成 LOD 时，直接合并现有发片层导出。")
		self._reset_report()
		self.le_fbx_out.clear()
		self.uv_canvas.load_texture("")
		self.uv_canvas.reset_view()
		self.uv_canvas._selected_idx = 0
		self._on_uv_view_mode("rgb")
		self.cmb_box_mode.setCurrentIndex(0)
		self.cmb_templates.clear()
		self.cmb_templates.addItems(list(mayaio._get_json_attr(mayaio.ROOT_GROUP_NAME, "zionShapeTemplates") or {}))
		for button in (self.btn_color_mode, self.btn_toggle_norm, self.btn_toggle_vc):
			self._display_checked(button, False)
		self.lbl_status.setText("已切换场景。选择建片方式或继续精修已有图层。")
		self.le_scalp.clear()
		self.le_proxy.clear()
		self.sp_proxy_blend.setValue(.85)
		self._sync_from_scene_if_any()
		self._refresh_layer_list()
		self._load_layer_to_ui()
		self._refresh_uv_table_and_canvas(reset_merge=True)
		self._update_hud_stats()

	def _sync_from_scene_if_any(self):
		scene_layers = mayaio.list_scene_layers()
		self.uv_slots = mayaio.load_scene_atlas() or self.uv_slots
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
			self.cmb_layer.blockSignals(True)
			self.cmb_layer.clear()
			for cfg in self.layers:
				info = scene_map.get(cfg.name)
				if info and info.get("mesh"):
					st = info["stats"]
					tag = "保真" if info["preserve_mesh"] else "可编辑"
					details = f"{tag}   ·   {st.get('cards', 0):,} 片   ·   {st.get('triangles', 0):,} 面"
				else:
					details = f"{cfg.role}   ·   未生成"
				item = QtWidgets.QListWidgetItem(cfg.name)
				item.setData(QtCore.Qt.UserRole, details)
				item.setData(QtCore.Qt.UserRole + 1, bool(info and info.get("mesh")))
				item.setToolTip(cfg.name + "  " + details + "\nCtrl 选层 · Shift 加选 · Alt 显隐\nCtrl+Shift 引导线显隐 · Ctrl+Alt 发片显隐")
				self.lst_layers.addItem(item)
				self.cmb_layer.addItem(cfg.name)
				self.cmb_layer.setItemData(self.cmb_layer.count()-1, item.toolTip(), QtCore.Qt.ToolTipRole)
			if self.layers:
				self.current_layer_idx = max(0, min(self.current_layer_idx, len(self.layers)-1))
				self.lst_layers.setCurrentRow(self.current_layer_idx)
		finally:
			self.cmb_layer.blockSignals(False)
			self._syncing_ui = False
		self._refresh_collections()
		has_mesh = any(layer.get("mesh") for layer in scene_map.values())
		for button in (self.btn_color_mode, self.btn_export_fbx, self.btn_gen_lods, self.btn_assign_mat):
			button.setEnabled(has_mesh)
		self.btn_rebuild_all.setEnabled(any(
			cfg.name in scene_map and scene_map[cfg.name].get("mesh") and not scene_map[cfg.name]["preserve_mesh"] for cfg in self.layers))
		self._live_sync.refresh()
		self._sync_live_layer()

	def _sync_live_layer(self):
		cfg = self._current_layer()
		if cfg:
			self._live_sync.start(cfg.name)
		self.cmb_layer.setCurrentIndex(self.current_layer_idx)
		self.cmb_layer.setToolTip(self.cmb_layer.currentData(QtCore.Qt.ToolTipRole) or "")
		item = self.lst_layers.currentItem()
		generated = bool(item and item.data(QtCore.Qt.UserRole + 1))
		editable = generated and cfg.source_kind == "procedural"
		for button in (self.btn_native_edit, self.btn_rebuild_cur, self.btn_apply_geo, self.btn_apply_surface):
			button.setEnabled(editable)
			button.setToolTip("作用于当前图层" if editable else "请先建片或选择可编辑图层")
		self.build_hint.setText("当前层已有发片，曲线和网格建片会另建图层并保留原对象。" if generated
								else "直绘需要先拾取头皮。曲线和网格建片会保留原对象。")
		self.btn_del_layer.setEnabled(len(self.layers) > 1)
		self._show_sync_state(self._live_sync.enabled)
		self._refresh_freeze_state()

	def _show_sync_state(self, enabled):
		blocked = self.btn_live_sync.blockSignals(True)
		self.btn_live_sync.setChecked(enabled)
		self.btn_live_sync.blockSignals(blocked)
		self.btn_live_sync.setIcon(ui.icon("sync", ui.ACCENT if enabled else "#ffd38d", 14))
		self.btn_live_sync.setText("自动更新" if enabled else "已暂停")

	@staticmethod
	def _display_checked(button, checked):
		"""回显状态时不触发 Maya 的显示、冻结或工具切换命令。"""
		previous = button.blockSignals(True)
		try:
			button.setChecked(bool(checked))
		finally:
			button.blockSignals(previous)

	def _refresh_freeze_state(self):
		cfg = self._current_layer()
		layer = mayaio._lookup_card_layer(cfg.name, mayaio.ROOT_GROUP_NAME) if cfg else None
		mesh = layer.get("mesh") if layer else None
		curves = mayaio._get_layer_curves_group(layer["group"]) if layer else None
		shown = bool(layer and cmds.getAttr(layer["group"] + ".visibility"))
		cards_on = bool(shown and mesh and cmds.getAttr(mesh + ".visibility"))
		curves_on = bool(shown and curves and cmds.getAttr(curves + ".visibility"))
		frozen = mesh and cmds.getAttr(mesh + ".overrideEnabled") and cmds.getAttr(mesh + ".overrideDisplayType") == 2
		for button, available, checked in (
			(self.btn_vis_all, mesh and curves, cards_on and curves_on),
			(self.btn_vis_geo, mesh, cards_on and not curves_on),
			(self.btn_vis_crv, curves, curves_on and not cards_on),
			(self.btn_vis_hide, mesh or curves, not cards_on and not curves_on),
			(self.btn_vis_freeze, mesh, frozen),
		):
			button.setEnabled(bool(available))
			self._display_checked(button, available and checked)
		self.btn_guide_color.setEnabled(bool(curves))
		self.btn_reset_guide_color.setEnabled(bool(curves))

	def _reset_layer_flow(self):
		self._binding_drafts = {}
		self._shown_binding = None
		overlay = sys.modules.get("ZionHairCardOverlay")
		if overlay and self.btn_xray_toggle.isChecked():
			overlay.clear_overlay_state(clear_xray=True)
		self._display_checked(self.btn_xray_toggle, False)
		self._stop_layer_brush()

	@staticmethod
	def _stored_binding(layer):
		if not layer:
			return None
		opts = mayaio.layer_bindings(layer)
		return opts["scalp_mesh"] or "", opts["proxy_mesh"] or "", opts["proxy_normal_blend"]

	def _target_binding(self, name, layer):
		stored = self._stored_binding(layer)
		if not hasattr(self, "_binding_drafts"):
			self._binding_drafts = {}
		draft = self._binding_drafts.get(name)
		if draft and draft[0] != stored:
			# 已重建、改名或重新绑定，旧草稿不得覆盖新的场景连接。
			self._binding_drafts.pop(name)
			draft = None
		return draft[1] if draft else stored

	def _binding_fields(self):
		return self.le_scalp.text().strip(), self.le_proxy.text().strip(), self.sp_proxy_blend.value()

	def _load_layer_to_ui(self):
		cfg = self._current_layer()
		if not cfg:
			return
		self._syncing_ui = True
		try:
			target = mayaio._lookup_card_layer(cfg.name, mayaio.ROOT_GROUP_NAME)
			# 未生成的层沿用上一次拾取，已有层只显示本层的绑定或待应用的修改。
			values = self._target_binding(cfg.name, target)
			if values is not None:
				self.le_scalp.setText(values[0])
				self.le_proxy.setText(values[1])
				self.sp_proxy_blend.setValue(values[2])
			self._shown_binding = self._binding_fields() if values is not None else None
			presets = self.spec_data.get("vertex_color_presets", {})
			key = next((key for key, mapping in presets.items() if mapping == cfg.vertex_color_map), None)
			self.cmb_vc_preset.setPlaceholderText("图层自定义")
			self.cmb_vc_preset.setCurrentIndex(self.cmb_vc_preset.findData(key) if key is not None else -1)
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
			self.sp_width_subdiv.setValue(cfg.width_subdivisions)
			self.sp_taper.setValue(cfg.taper)
			self.sp_root_twist.setValue(cfg.root_twist_deg)
			self.sp_tube_x.setValue(cfg.tube_scale_x)
			self.sp_tube_z.setValue(cfg.tube_scale_z)
			self.cb_cross_tube.setChecked(cfg.cross_tube)
			self.sp_cross_tube_size.setValue(cfg.cross_tube_size)
			self.cmb_braid.setCurrentIndex(self.cmb_braid.findData(cfg.braid_mode))
			self.cb_braid_reverse.setChecked(cfg.braid_reverse)
			self.sp_braid_scale.setValue(cfg.braid_scale)
			self.ramp_arch.set_points(cfg.arch_ramp)
			self.ramp_profile.set_points(cfg.profile_blend)
			self._update_profile_fields()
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
			self.sp_thickness.setValue(cfg.thickness_cm)
			self.cmb_caps.setCurrentIndex(self.cmb_caps.findData(cfg.tube_caps))
			self.sp_wall_steps.setValue(cfg.wall_segments)
			self.cb_wall_uv.setChecked(cfg.wall_uv)
			self.cb_wall_hard.setChecked(cfg.wall_hard)
			self.sp_contact_limit.setValue(cfg.contact_limit)
			self.sp_contact.setValue(cfg.root_contact)
			self.sp_falloff.setValue(cfg.contact_falloff)
			self.ramp_spacing.set_points(cfg.uv_spacing)
			self.sp_braid_count.setValue(cfg.braid_strands)
			for i, (slot, flip) in enumerate(self.shell_controls):
				slot.setValue(cfg.shell_slots[i] + 1 if i < len(cfg.shell_slots) else 0)
				flip.setChecked(i < len(cfg.shell_flips) and cfg.shell_flips[i])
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
		if self.btn_xray_toggle.isChecked():
			self._on_toggle_xray_overlay(True)
		self._retarget_layer_brush(cfg, target)

	def _save_ui_to_current_layer(self):
		cfg = self._current_layer()
		if not cfg or self._syncing_ui:
			return
		fields = self._binding_fields()
		if fields != self._shown_binding:
			stored = self._stored_binding(mayaio._lookup_card_layer(cfg.name, mayaio.ROOT_GROUP_NAME))
			if fields != stored:
				self._binding_drafts[cfg.name] = (stored, fields)
			else:
				self._binding_drafts.pop(cfg.name, None)
			self._shown_binding = fields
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
		cfg.width_subdivisions = self.sp_width_subdiv.value()
		cfg.taper = self.sp_taper.value()
		cfg.root_twist_deg = self.sp_root_twist.value()
		cfg.tube_scale_x = self.sp_tube_x.value()
		cfg.tube_scale_z = self.sp_tube_z.value()
		cfg.cross_tube = self.cb_cross_tube.isChecked()
		cfg.cross_tube_size = self.sp_cross_tube_size.value()
		cfg.braid_mode = self.cmb_braid.currentData()
		cfg.braid_reverse = self.cb_braid_reverse.isChecked()
		cfg.braid_scale = self.sp_braid_scale.value()
		cfg.arch_ramp = self.ramp_arch.points()
		cfg.profile_blend = self.ramp_profile.points()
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
		cfg.thickness_cm = self.sp_thickness.value()
		cfg.tube_caps = self.cmb_caps.currentData()
		cfg.wall_segments = self.sp_wall_steps.value()
		cfg.wall_uv = self.cb_wall_uv.isChecked()
		cfg.wall_hard = self.cb_wall_hard.isChecked()
		cfg.contact_limit = self.sp_contact_limit.value()
		cfg.root_contact = self.sp_contact.value()
		cfg.contact_falloff = self.sp_falloff.value()
		cfg.braid_strands = self.sp_braid_count.value()
		cfg.uv_spacing = self.ramp_spacing.points()
		cfg.uv_spacing[0][1], cfg.uv_spacing[-1][1] = 0., 1.
		cfg.shell_slots = [slot.value() - 1 for slot, _ in self.shell_controls]
		cfg.shell_flips = [flip.isChecked() for _, flip in self.shell_controls]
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
		if reset_merge:
			self.uv_canvas._undo_slots.clear()
			self.uv_canvas._redo_slots.clear()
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
				for col, value in enumerate((f"{sl.v_min:.4f}", f"{sl.v_max:.4f}", f"{sl.rotation:g}", sl.udim), 6):
					self.tbl_uv_slots.setItem(r, col, QtWidgets.QTableWidgetItem(str(value)))
		finally:
			self._syncing_ui = False
		self.uv_canvas.set_data(
			self.uv_slots,
			active_indices=active,
			selected_idx=min(self.uv_canvas._selected_idx, max(0, len(self.uv_slots) - 1)),
			reset_merge=reset_merge,
		)
		if self.uv_slots and self.tbl_uv_slots.currentRow() != self.uv_canvas._selected_idx:
			self.tbl_uv_slots.setCurrentCell(self.uv_canvas._selected_idx, 0)
		self._show_slot_tile()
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
				self.cmb_ov_uv_slot.addItem(f"{idx+1}: {sl.name}", idx)
			if prev_data is not None:
				found = self.cmb_ov_uv_slot.findData(prev_data)
				if found >= 0:
					self.cmb_ov_uv_slot.setCurrentIndex(found)
		finally:
			self._syncing_ui = False

	# ------------------------------------------------------------------
	# Phase 4 自定义截面、图层显隐/着色模式、视口透明与 WorkspaceControl 停靠
	# ------------------------------------------------------------------

	def _clear_end_profile(self):
		cfg = self._current_layer()
		if cfg:
			cfg.custom_end_elements = []
			self._update_profile_fields()
			self.lbl_status.setText("梢部已跟随根部截面，重建当前层后生效。")

	def _on_edit_custom_profile(self, checked=False, tip=False):
		cfg = self._current_layer()
		if not cfg:
			return
		start = cfg.custom_profile_elements
		end = cfg.custom_end_elements
		dlg = CustomProfileDialog((end or start) if tip else start,
			self.spec_data.get("custom_profile_presets", {}), parent=self)
		dlg.setWindowTitle("编辑梢部截面" if tip else "编辑根部截面")
		if dlg.exec() == QtWidgets.QDialog.Accepted:
			elements = dlg.result_elements()
			other = start if tip else end
			if other and len(other) != len(elements):
				self.lbl_status.setText("根部与梢部壳数不同，未应用。请使用同壳数预设，或先点「梢部跟随根部」。")
			else:
				if tip:
					cfg.custom_end_elements = elements
				else:
					cfg.custom_profile_elements = elements
				self.cmb_profile.setCurrentIndex(self.cmb_profile.findData("custom"))
				self._update_profile_fields()
				self.lbl_status.setText("已更新自定义截面，点击「应用参数并重建当前层」即可生效。")
		dlg.deleteLater()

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
		self._refresh_freeze_state()
		if ok:
			self.lbl_status.setText(f"已更新图层「{cfg.name}」的视口显示/冻结状态。")

	def _on_guide_color(self, reset):
		name = self._current_layer().name
		try:
			color = None
			if not reset:
				layer = mayaio._lookup_card_layer(name, mayaio.ROOT_GROUP_NAME)
				if not layer:
					raise RuntimeError("请先生成引导线。")
				rgb = mayaio._get_json_attr(layer["group"], "zionGuideColor") or (.3, .8, 1.)
				pick = QtWidgets.QColorDialog.getColor(QtGui.QColor.fromRgbF(*rgb), self, "当前层引导线颜色")
				if not pick.isValid():
					return
				color = pick.getRgbF()[:3]
			mayaio.set_guide_color(name, color)
			self.lbl_status.setText(f"已更新「{name}」的引导线颜色。")
		except RuntimeError as exc:
			self.lbl_status.setText(str(exc))

	def _on_toggle_color_mode(self, checked):
		cnt = mayaio.toggle_layer_color_mode(enabled=checked)
		if checked:
			self.lbl_status.setText(f"已开启图层着色模式（Color Mode，覆盖 {cnt} 个发片层，关闭可一键还原原材质）。")
		else:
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
			"sculpt_mode": self.cmb_sculpt_mode.currentData(),
			"radius_px": self.sp_brush_radius.value(),
			"strength": self.sp_brush_strength.value(),
			"lock_length": self.cb_brush_lock_len.isChecked(),
			"backstop": self.cb_brush_backstop.isChecked(),
			"collide_offset_cm": self.sp_fill_offset.value(),
			"freeze_root_count": self.sp_brush_freeze_root.value(),
			"freeze_tip_count": self.sp_brush_freeze_tip.value(),
			"place_num_cvs": self.sp_place_cvs.value(),
		}

	def _display_brush(self, mode=None, context=None):
		self._brush_mode, self._brush_context = mode, context
		for key, button in (("place", self.btn_brush_place), ("sculpt", self.btn_brush_sculpt),
							("twist_width", self.btn_brush_twist)):
			self._display_checked(button, mode == key)
		if not hasattr(self, "_brush_watch"):
			self._brush_watch = QtCore.QTimer(self)
			self._brush_watch.setInterval(250)
			self._brush_watch.timeout.connect(self._check_layer_brush)
		if mode and not cmds.about(batch=True):
			self._brush_watch.start()
		else:
			self._brush_watch.stop()

	def _check_layer_brush(self):
		"""Maya 快捷键可直接退出笔刷。仅在笔刷激活期间同步工具状态及 B 键调径。"""
		if not getattr(self, "_brush_mode", None):
			return
		if not cmds.about(batch=True) and cmds.currentCtx() != self._brush_context:
			self._display_brush()
			return
		ctx = sys.modules.get("ZionHairCardContexts")
		if ctx and self._brush_mode == "sculpt" and not self.sp_brush_radius.hasFocus():
			radius = ctx.get_ctx_config()["radius_px"]
			if abs(radius - self.sp_brush_radius.value()) > .5:
				previous = self.sp_brush_radius.blockSignals(True)
				try:
					self.sp_brush_radius.setValue(radius)
				finally:
					self.sp_brush_radius.blockSignals(previous)

	def _stop_layer_brush(self):
		self._check_layer_brush()
		if getattr(self, "_brush_mode", None):
			if not cmds.about(batch=True):
				cmds.setToolTo("selectSuperContext")
			self._display_brush()

	def _retarget_layer_brush(self, cfg, target):
		self._check_layer_brush()
		mode = getattr(self, "_brush_mode", None)
		if not mode:
			return
		# 切层不改变目标层显隐，也不让按 Maya 选区工作的扭转笔刷继续操作旧层。
		reason = None
		if cfg.source_kind != "procedural":
			reason = "保真层请先转为可编辑发片。"
		elif mode == "twist_width":
			reason = "请先在当前层选中发片或引导线。"
		elif mode == "sculpt":
			group = mayaio._get_layer_curves_group(target["group"]) if target and target["mesh"] else None
			if not group:
				reason = "请先生成引导线。"
			elif not cmds.getAttr(target["group"] + ".visibility") or not cmds.getAttr(group + ".visibility"):
				reason = "当前层隐藏了引导线。点击雕刻笔刷可显示并继续。"
		if reason:
			self._stop_layer_brush()
			self.lbl_status.setText(f"「{cfg.name}」已退出笔刷。{reason}")
		else:
			self._sync_brush_options_if_loaded()

	def _sync_brush_options_if_loaded(self, *_):
		if self._syncing_ui or not getattr(self, "_brush_mode", None):
			return
		if self.sender() is not self.sp_brush_radius:
			self._check_layer_brush()
		cfg = self._current_layer()
		if not cfg or not self._brush_mode:
			return
		if self._brush_mode == "place" and not cmds.objExists(self.le_scalp.text().strip()):
			self._stop_layer_brush()
			self.lbl_status.setText(f"「{cfg.name}」已退出直绘，请先拾取头皮。")
			return
		try:
			mayaio.configure_interactive_brush_session(
				layer_name=cfg.name, layer_config=cfg, uv_slots=self.uv_slots,
				scalp_mesh=self.le_scalp.text().strip() or None,
				proxy_mesh=self.le_proxy.text().strip() or None,
				proxy_normal_blend=self.sp_proxy_blend.value(),
				**self._collect_brush_options(),
			)
		except Exception as exc:
			self._stop_layer_brush()
			self.lbl_status.setText(f"笔刷已退出，设置同步失败。{exc}")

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
			if brush_mode != "select" and cfg and cfg.source_kind != "procedural":
				raise RuntimeError("保真层保留原始网格。请先从原网格建片，或新增图层进行直绘。")
			layer_name = cfg.name if cfg else "Base_Dense"
			if brush_mode == "place":
				if not cmds.objExists(self.le_scalp.text().strip()):
					raise RuntimeError("请先在「建片」页拾取头皮模型。")
				self._save_ui_to_current_layer()
			elif brush_mode == "sculpt":
				layer = mayaio._lookup_card_layer(layer_name, mayaio.ROOT_GROUP_NAME)
				group = mayaio._get_layer_curves_group(layer["group"]) if layer and layer["mesh"] else None
				if not group:
					raise RuntimeError("当前层还没有引导线，请先建片或直绘。")
				# 笔刷只命中可见曲线。显式启动时显示曲线，保留发片和冻结状态。
				if not cmds.getAttr(layer["group"] + ".visibility") or not cmds.getAttr(group + ".visibility"):
					mayaio.set_layer_display_state(layer_name, show_curves=True)
					self._refresh_freeze_state()
			self._check_layer_brush()
			context = mayaio.activate_interactive_brush(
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
			self._display_brush(None if brush_mode == "select" else brush_mode, context)
			tips = {
				"place": "已激活「头皮直绘发片」：在头皮网格上按住左键拖拽即可直接画出发片曲线。",
				"sculpt": "已激活「曲线雕刻笔刷」：左键拖拽梳发，按住 B + 左键左右拖动实时调整半径。",
				"twist_width": "已激活「拖拽调扭转/宽度」：左右拖调扭转，Shift+拖调宽度，Ctrl+拖调发梢扭转。",
				"select": "已退出发片交互笔刷并恢复 Maya 选择工具。",
			}
			self.lbl_status.setText(tips.get(brush_mode, "已切换工具。"))
		except Exception as exc:
			self._stop_layer_brush()
			self._display_brush()
			QtWidgets.QMessageBox.warning(self, "视口笔刷启动失败", str(exc))

	def _on_toggle_xray_overlay(self, checked):
		try:
			cfg = self._current_layer()
			if not cfg:
				return
			cnt = mayaio.refresh_xray_overlay_for_layer(cfg.name, enabled=checked)
			if checked and cnt:
				self.lbl_status.setText(f"「{cfg.name}」已置顶显示 {cnt} 条引导线。")
			elif checked:
				self._display_checked(self.btn_xray_toggle, False)
				self.lbl_status.setText(f"「{cfg.name}」没有可置顶的引导线。")
			else:
				self.lbl_status.setText("已关闭引导线置顶。")
		except Exception as exc:
			self._display_checked(self.btn_xray_toggle, False)
			self.lbl_status.setText(f"未能显示置顶引导线。{exc}")

	# ------------------------------------------------------------------
	# Phase 2 单卡覆写、实时 CV 联动、Fill 补片与曲线精修事件槽
	# ------------------------------------------------------------------

	def _on_toggle_live_sync(self, checked):
		self._live_sync.set_enabled(checked)
		self._sync_live_layer()
		self.lbl_status.setText("所有可编辑层自动更新，关闭面板后仍有效。" if checked else "已暂停场景自动更新。")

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
		self.lbl_status.setText(f"已读取首张发片的参数。拖动滑块会修改选中的 {total_sel} 张发片。")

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
				self.lbl_status.setText(f"已更新选中的 {cnt} 张发片。")
			else:
				self.lbl_status.setText("没有可更新的发片，请检查图层类型和冻结状态。")
		except Exception as exc:
			self.lbl_status.setText(str(exc))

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
		batch = resolved[0]
		self._override_clipboard = mayaio.get_curve_card_override(batch["curves"][0])
		self._uv_clipboard = dict(self._override_clipboard)
		meta = mayaio._get_card_meta(batch["layer"]["mesh"]) or {}
		idx = batch["card_indices"][0]
		if idx < len(meta.get("card_slot_indices", [])):
			self._uv_clipboard["uv_slot_index"] = meta["card_slot_indices"][idx]
			first = (meta.get("card_uv_ranges") or meta["card_vertex_ranges"])[idx][0]
			fn, _ = mayaio._get_mesh_fn(batch["layer"]["mesh"])
			us, vs = fn.getUVs("map1")
			config = batch["layer"]["config"]
			flips = config.shell_flips
			slot = config.shell_slots[0] if config.shell_slots and config.shell_slots[0] >= 0 else self._uv_clipboard["uv_slot_index"]
			uv = self.uv_slots[slot] if 0 <= slot < len(self.uv_slots) else core.UVSlot()
			axis = np.subtract(uv.map_uv(1.,0.),uv.map_uv(0.,0.))
			delta = (us[first+1]-us[first], vs[first+1]-vs[first])
			self._uv_clipboard["flip_u"] = bool(np.dot(axis,delta) < 0) ^ bool(flips and flips[0])
		self._load_override_dict_to_ui(self._override_clipboard)
		self.lbl_status.setText("已复制选中单卡的覆写参数。")

	def _on_paste_card_override(self):
		if not self._override_clipboard:
			QtWidgets.QMessageBox.information(self, "提示", "剪贴板为空，请先点击「复制参数」。")
			return
		try:
			cnt = mayaio.apply_override_to_selected_cards(
				self._override_clipboard,
				self.uv_slots,
				scalp_mesh=self.le_scalp.text().strip() or None,
				proxy_mesh=self.le_proxy.text().strip() or None,
				proxy_normal_blend=self.sp_proxy_blend.value(),
			)
			self.lbl_status.setText(f"已将参数粘贴到 {cnt} 张发片。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "粘贴参数失败", str(exc))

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

	def _close_fill_popup(self, scene_changed=False):
		if scene_changed:
			# 文件已经切换，旧预览的撤销逻辑不能操作新场景中的同名节点。
			self._fill_session = None
		if self._fill_popup is not None and isValid(self._fill_popup):
			self._fill_popup.reject()
		self._fill_popup = self._fill_session = None

	def _clear_colliders(self):
		self._colliders = []
		self.lbl_colliders.setText("0 个")
		self.lbl_colliders.setToolTip("")

	def _pick_colliders(self):
		meshes = cmds.ls(selection=True,dag=True,noIntermediate=True,type="mesh",long=True) or []
		if not meshes:
			self.lbl_status.setText("请先选择一个或多个碰撞网格。")
			return
		self._colliders = list(dict.fromkeys(cmds.ls(meshes,uuid=True)))
		self.lbl_colliders.setText(f"{len(self._colliders)} 个")
		self.lbl_colliders.setToolTip("\n".join(meshes))
		self.lbl_status.setText("已拾取补片碰撞体。请选择同层引导线、发片或主控后预览。")

	def _on_open_fill_popup(self):
		self._close_fill_popup()
		try:
			cfg = self._current_layer()
			if not cfg:
				return
			self._live_sync.flush()
			batch = edit.selected_fill_drivers()
			if batch is None:
				resolved = mayaio.resolve_selected_cards_and_curves()
				batch = next((b for b in resolved if b["layer"]["config"].name == cfg.name), None)
				if batch is None and resolved:
					batch = resolved[0]
			if not batch or len(batch["curves"]) < 2:
				raise RuntimeError("请在同一层至少选中两条引导线或两张发片。")
			if batch["layer"]["preserve_mesh"]:
				raise RuntimeError("保真层请先创建可编辑副本，再进行补片。")

			# 弹窗是非模态的。后续切层、改名不能改变预览归属或清理其他对象。
			group = batch["layer"]["group"]
			cfg = batch["layer"]["config"]
			group_id = cmds.ls(group, uuid=True)[0]
			guide_ids = cmds.ls(batch["curves"], uuid=True)
			sess = self._fill_session = {"created_ids": []}
			collider_ids = list(self._colliders)

			def _options():
				layer = (cmds.ls(group_id, long=True) or [None])[0]
				if not layer:
					raise RuntimeError("原图层已移除，无法继续补片。")
				return dict(
					scalp_mesh=mayaio._resolve_message_link(layer, mayaio.MSG_ATTR_SCALP),
					proxy_mesh=mayaio._resolve_message_link(layer, mayaio.MSG_ATTR_PROXY),
					proxy_normal_blend=mayaio._get_json_attr(layer, "zionProxyBlend") or 0.,
				)

			@contextmanager
			def _preserve_selection(label):
				selection = cmds.ls(selection=True, long=True) or []
				with edit.undo_chunk(label):
					try:
						yield
					finally:
						items = cmds.ls(selection, long=True) or []
						if items:
							cmds.select(items, replace=True)
						else:
							cmds.select(clear=True)

			def _apply_fill(count, mode, collide, offset_cm):
				if self._fill_session is not sess:
					return
				guides = cmds.ls(guide_ids, long=True) or []
				if len(guides) != len(guide_ids):
					raise RuntimeError("原引导线已移除，请取消预览后重新选择。")
				extra = (cmds.ls(collider_ids,long=True) or []) if collide and collider_ids else []
				if collide and len(extra) != len(collider_ids):
					raise RuntimeError("额外碰撞体已失效，请取消预览并重新拾取。")
				with _preserve_selection("ZionFillPreview"):
					res = mayaio.fill_cards_between_selected_curves(
						cfg.name, cfg, self.uv_slots, fill_count=count, mode=mode,
						blend_overrides=self.cb_fill_blend_ov.isChecked(),
						collide_scalp=collide, collide_offset_cm=offset_cm, collision_meshes=extra,
						guide_curves=guides, replace_curves=cmds.ls(sess["created_ids"], long=True),
						**_options(),
					)
					# 撤销一次调数可能让上一次预览重新出现，保留会话内的全部 UUID。
					sess["created_ids"].extend(cmds.ls(res["created_curves"], uuid=True))
				self._refresh_layer_list()
				self._update_hud_stats()
				msg = f"「{cfg.name}」预览新增 {len(res['created_curves'])} 张，共 {res['stats']['cards']} 张。"
				self.lbl_status.setText(msg)
				return msg

			def _cancel_fill():
				if self._fill_session is not sess:
					return
				preview = cmds.ls(sess["created_ids"], long=True) or []
				if not preview:
					return
				try:
					opts = _options()
					with _preserve_selection("ZionCancelFill"):
						cmds.delete(preview)
						mayaio.build_or_rebuild_layer(cfg, self.uv_slots, **opts)
					self._refresh_layer_list()
					self._update_hud_stats()
					self.lbl_status.setText(f"已取消「{cfg.name}」补片预览。")
				except RuntimeError as exc:
					self.lbl_status.setText(str(exc))
					cmds.warning(str(exc))

			def _finished(result):
				if self._fill_session is not sess:
					return
				if result == QtWidgets.QDialog.Accepted:
					count = len(cmds.ls(sess["created_ids"], long=True) or [])
					self.lbl_status.setText(f"「{cfg.name}」已保留 {count} 张补片。")
				self._fill_popup = self._fill_session = None

			values = (self.sp_fill_count.value(), self.cmb_fill_mode.currentData(),
					  self.cb_fill_collide.isChecked(), self.sp_fill_offset.value())
			self._fill_popup = FillCountPopup(*values, apply_callback=_apply_fill, cancel_callback=_cancel_fill, parent=self)
			self._fill_popup.finished.connect(_finished)
			self._fill_popup.lbl_info.setText(_apply_fill(*values))
			self._fill_popup.show()
		except Exception as exc:
			self._close_fill_popup()
			QtWidgets.QMessageBox.warning(self, "插值补片失败", str(exc))

	def _on_mirror_selected_curves(self):
		try:
			axis, plane = self.cmb_mirror_axis.currentText(), self.sp_mirror_plane.value()
			created = mayaio.mirror_selected_curves_in_layer(self.uv_slots, axis=axis, plane=plane)
			self._refresh_layer_list()
			self._update_hud_stats()
			self.lbl_status.setText(f"已沿 {axis} = {plane:g} cm 镜像复制 {len(created)} 张发片。")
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
		self.lbl_hud_stats.setText(f"{len(scene_layers)} 层    {total_cards:,} 片    {total_tris:,} / {budget:,} 三角面")
		over = total_tris > budget
		if self.prog_budget.property("over") != over:
			self.prog_budget.setProperty("over", over)
			self.prog_budget.style().polish(self.prog_budget)
		self.prog_budget.setToolTip(f"LOD0 预算使用率 {total_tris / max(1, budget):.1%}")
		self.prog_budget.setMaximum(budget)
		self.prog_budget.setValue(min(budget, total_tris))

	# ------------------------------------------------------------------
	# 内置建片与精修
	# ------------------------------------------------------------------

	def _show_refine_tab(self):
		self.btn_layers.setChecked(False)
		self.tabs.setCurrentIndex(1)
		self.sub_tabs_geo.setCurrentIndex(0)
		self.sub_tabs_geo.currentWidget().verticalScrollBar().setValue(0)

	def _on_native_place(self):
		if not cmds.objExists(self.le_scalp.text().strip()):
			self.lbl_status.setText("直绘前，请在视口选中头皮网格，再点头皮右侧的「拾取」。")
			self.btn_pick_scalp.setFocus()
			return
		self._on_activate_brush("place")
		if getattr(self, "_brush_mode", None) == "place":
			self._show_refine_tab()

	def _on_native_create(self, source_type):
		try:
			self._save_ui_to_current_layer()
			cfg = self._current_layer()
			separate = self.cb_native_separate.isChecked()
			results = mayaio.create_editable_layers(
				cfg, self.uv_slots, source_type, separate=separate,
				reserved_names=[l.name for l in self.layers if separate or l is not cfg],
				scalp_mesh=self.le_scalp.text().strip() or None,
				proxy_mesh=self.le_proxy.text().strip() or None,
				proxy_normal_blend=self.sp_proxy_blend.value(),
			)
			self._lod_meshes = {}
			for result in results:
				built = result["config"]
				if built.name == cfg.name:
					self.layers[self.current_layer_idx] = built
				else:
					self.layers.append(built)
			parent = self._collections().members.get(cfg.name)
			if parent:
				self._collect_layers([item["config"].name for item in results], parent)
			self.current_layer_idx = self.layers.index(results[0]["config"])
			self._refresh_layer_list()
			self._load_layer_to_ui()
			self._update_hud_stats()
			self._on_native_edit()
			count = sum(item["stats"]["cards"] for item in results)
			self.lbl_status.setText(f"已生成 {len(results)} 层共 {count} 片。拖动「{self._current_layer().name}」的引导线 CV 即可精修。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "建片失败", str(exc))

	def _on_native_edit(self):
		cfg = self._current_layer()
		if not cfg:
			return
		layer = next((l for l in mayaio.list_scene_layers() if l["config"].name == cfg.name), None)
		if not layer or layer["preserve_mesh"]:
			self.lbl_status.setText("请先用曲线或网格建片。保真层请从原网格创建可编辑副本。")
			return
		group = mayaio._get_layer_curves_group(layer["group"])
		guides = mayaio.ordered_layer_guides(group, layer["mesh"]) if group else []
		if not guides:
			self.lbl_status.setText("当前层没有可编辑引导线。")
			return
		# 从发片面进入精修时保留对应的引导线，未选择本层发片才退回首根。
		selected = next((b["curves"] for b in mayaio.resolve_selected_cards_and_curves()
						 if b["layer"]["group"] == layer["group"]), None)
		self._show_refine_tab()
		mayaio.set_layer_display_state(cfg.name, show_cards=True, show_curves=True)
		if not cmds.about(batch=True):
			cmds.setToolTo("selectSuperContext")
		self._display_brush()
		active = selected or guides[:1]
		cmds.select(active, replace=True)
		self._load_override_dict_to_ui(mayaio.get_curve_card_override(active[0]))
		self._sync_live_layer()
		self.lbl_status.setText(f"「{cfg.name}」已选中 {len(active)} 条引导线。可拖动 CV，或选发片面调整宽度与扭转。")

	# 旧场景兼容，仅在主动导入或导出时加载适配层。
	def _on_ingest_external_selected(self):
		try:
			from Modeling import ZionHairCardAdapters as adapters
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
			from Modeling import ZionHairCardAdapters as adapters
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
			from Modeling import ZionHairCardAdapters as adapters
			cfg = self._current_layer()
			if not cfg:
				return
			scalp = self.le_scalp.text().strip() or None
			grp, crvs = adapters.export_layer_curves_for_external(cfg.name, scalp_mesh=scalp, select_exported=True)
			self.lbl_status.setText(f"已送出 {len(crvs)} 条曲线至 {grp}，已选中独立曲线副本。")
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
		tile = self.uv_canvas.active_tile()
		for slot in detected:
			slot.udim = tile
		others = [s for s in self.uv_slots if s.udim != tile]
		self.uv_canvas._selected_idx = len(others)
		self.uv_slots = others + detected
		mayaio.save_scene_atlas(self.uv_slots)
		if cfg:
			cfg.uv_slot_indices = list(range(len(self.uv_slots)))
		self._refresh_uv_table_and_canvas(reset_merge=True)
		self.lbl_status.setText(f"已从贴图 Alpha 自动识别 {len(detected)} 个发束 UV 槽位（Shift 划线可合并碎壳）。")

	def _tile_overview(self):
		if not self.uv_slots:
			return
		dlg = QtWidgets.QDialog(self)
		dlg.setWindowTitle("UDIM 拼接预览")
		layout = QtWidgets.QVBoxLayout(dlg)
		layout.addWidget(ui.label("点击切换到对应槽位。贴图序列支持 hair.1001.png 等命名。",wrap=True))
		grid = TileOverview(self.uv_canvas)
		scroll = QtWidgets.QScrollArea()
		scroll.setWidget(grid)
		scroll.setAlignment(QtCore.Qt.AlignCenter)
		layout.addWidget(scroll)
		dlg.resize(min(900,max(440,grid.width()+50)),min(680,grid.height()+100))
		def pick(idx):
			self.tbl_uv_slots.setCurrentCell(idx,0)
			dlg.accept()
		grid.selected.connect(pick)
		dlg.exec()
		dlg.deleteLater()

	def _show_slot_tile(self):
		self.uv_canvas._load_tile()
		i = self.uv_canvas._selected_idx
		if 0 <= i < len(self.uv_slots):
			sl = self.uv_slots[i]
			self.slot_tile.setText(f"{sl.udim} · {sl.rotation:.5g}°")
		else:
			self.slot_tile.clear()

	def _transform_slot(self, delta):
		canvas = self.uv_canvas
		idx = canvas._selected_idx
		if not 0 <= idx < len(self.uv_slots):
			return
		updated = core.UVSlot.from_dict(self.uv_slots[idx].to_dict())
		column = (updated.udim - 1001) % 10
		if delta:
			if not (1001 <= updated.udim + delta <= 1999) or (delta in (-1, 1) and not 0 <= column + delta < 10):
				self.lbl_status.setText("当前已到 UDIM 边界。")
				return
			updated.udim += delta
		else:
			updated.rotation = (updated.rotation + 90) % 360
		canvas._undo_slots.append(canvas._snapshot())
		canvas._undo_slots = canvas._undo_slots[-40:]
		canvas._redo_slots.clear()
		slots = list(self.uv_slots)
		slots[idx] = updated
		canvas._commit_boxes(slots, idx)
		self.lbl_status.setText(f"「{updated.name}」已设为 {updated.udim}、{updated.rotation}°。重建图层后应用。")

	def _on_uv_row_changed(self, row, *_):
		if not self._syncing_ui and 0 <= row < len(self.uv_slots):
			self.uv_canvas._selected_idx = row
			self._show_slot_tile()
			self.uv_canvas.update()

	def _on_canvas_slot_clicked(self, idx):
		if not (0 <= idx < len(self.uv_slots)):
			return
		self.tbl_uv_slots.setCurrentCell(idx, 0)
		if self.cb_click_assign_uv.isChecked():
			self._assign_uv_slot(idx)

	def _on_uv_boxes(self, slots):
		cfg = self._current_layer()
		if cfg:
			cfg.uv_slot_indices = [i for i in cfg.uv_slot_indices if i < len(slots)]
			cfg.uv_slot_indices.extend(range(len(self.uv_slots), len(slots)))
		self.uv_slots = list(slots)
		mayaio.save_scene_atlas(self.uv_slots)
		self._refresh_uv_table_and_canvas()
		self.lbl_status.setText("槽位边界已更新。重建图层即可应用到已有发片。")

	def _on_canvas_slots_merged(self, merged_slots):
		self.uv_canvas._undo_slots.clear()
		self.uv_canvas._redo_slots.clear()
		self.uv_slots = list(merged_slots)
		mayaio.save_scene_atlas(self.uv_slots)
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
		self.lbl_status.setText(f"已切换到「{self._current_layer().name}」。单卡参数作用于 Maya 当前选区。")
		self._load_layer_to_ui()
		self._sync_live_layer()

	def _on_add_layer(self):
		self._save_ui_to_current_layer()
		idx = len(self.layers) + 1
		while cmds.objExists(f"Layer_{idx:02d}") or any(l.name == f"Layer_{idx:02d}" for l in self.layers):
			idx += 1
		new_cfg = core.CardLayerConfig(name=f"Layer_{idx:02d}", role="Mid", layer_depth=0.5)
		if self.cmb_sets.currentData() not in ("*", ""):
			self._collect_layers([new_cfg.name], self.cmb_sets.currentData())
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
		i = 2
		while cmds.objExists(cloned.name) or any(l.name == cloned.name for l in self.layers):
			cloned.name = f"{cur.name}_Copy{i}"
			i += 1
		layer = next((l for l in mayaio.list_scene_layers() if l["config"].name == cur.name), None)
		if layer:
			try:
				cloned = edit.duplicate_layer(dict(layer, config=cur), cloned.name, self.uv_slots,
					scalp_mesh=self.le_scalp.text().strip() or None,
					proxy_mesh=self.le_proxy.text().strip() or None, proxy_normal_blend=self.sp_proxy_blend.value())
			except Exception as exc:
				self.lbl_status.setText(str(exc))
				return
			self._lod_meshes = {}
		parent = self._collections().members.get(cur.name)
		if parent:
			self._collect_layers([cloned.name], parent)
		self.layers.append(cloned)
		self.current_layer_idx = len(self.layers) - 1
		self._refresh_layer_list()
		self._load_layer_to_ui()

	def _on_del_layer(self):
		if len(self.layers) <= 1:
			return
		removed = self.layers.pop(self.current_layer_idx)
		self._binding_drafts.pop(removed.name, None)
		self.lbl_status.setText(f"已从列表移除「{removed.name}」。场景中已有的网格仍参与全层操作和导出。")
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
			if cfg.root_contact and not self.le_scalp.text().strip():
				raise RuntimeError("使用根部贴合前，请先拾取头皮。")
			if cfg.source_kind != "procedural":
				self.lbl_status.setText("已保留原始网格。如需重建，请选中原网格并使用「网格转片」。")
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
		scene = {layer["config"].name: layer for layer in mayaio.list_scene_layers()}
		rebuilt = 0
		failed = []
		for cfg in self.layers:
			layer = scene.get(cfg.name)
			if not layer or not layer.get("mesh") or layer["preserve_mesh"] or cfg.source_kind != "procedural":
				continue
			try:
				scalp, proxy, blend = self._target_binding(cfg.name, layer)
				mayaio.build_or_rebuild_layer(
					cfg, self.uv_slots, strands=None,
					scalp_mesh=scalp or None, proxy_mesh=proxy or None, proxy_normal_blend=blend,
				)
				rebuilt += 1
			except Exception as exc:
				failed.append(f"「{cfg.name}」{exc}")
		self._refresh_layer_list()
		self._update_hud_stats()
		msg = f"已按各层的头皮和代理设置重建 {rebuilt} 个程序化发片层。"
		if failed:
			msg += f"有 {len(failed)} 层失败。{failed[0]}"
		self.lbl_status.setText(msg)

	def _on_uv_table_edited(self, item):
		if self._syncing_ui:
			return
		r = item.row()
		if not (0 <= r < len(self.uv_slots)):
			return
		sl = self.uv_slots[r]
		col = item.column()
		if col:
			key = ("", "name", "u_min", "u_max", "weight", "width_hint", "v_min", "v_max", "rotation", "udim")[col]
			try:
				value = item.text().strip()
				if col == 8:
					value = float(value) % 360.
					if not np.isfinite(value):
						raise ValueError()
				elif col == 9:
					value = int(value)
					if not 1001 <= value <= 1999:
						raise ValueError()
				elif col != 1:
					value = float(value)
					if not np.isfinite(value) or value <= 0 and col in (4, 5):
						raise ValueError()
				elif not value:
					raise ValueError()
				proposed = dict(sl.to_dict(), **{key: value})
				if not (0 <= proposed["u_min"] < proposed["u_max"] <= 1 and 0 <= proposed["v_min"] < proposed["v_max"] <= 1):
					raise ValueError()
				setattr(sl, key, value)
				self.uv_canvas.set_data(self.uv_slots, selected_idx=r, reset_merge=True)
				self.uv_canvas._undo_slots.clear()
				self.uv_canvas._redo_slots.clear()
				if col == 8:
					self.tbl_uv_slots.blockSignals(True)
					item.setText(f"{value:g}")
					self.tbl_uv_slots.blockSignals(False)
				if col in (8, 9):
					self.lbl_status.setText("槽内按输入角度旋转并等比收进槽框。MetaHuman 根梢和 UV 范围检查建议使用 0°、1001。")
			except ValueError:
				self._refresh_uv_table_and_canvas()
				self.lbl_status.setText("请检查槽位边界、旋转角度和 UDIM（1001–1999）。")
				return
		cfg = self._current_layer()
		if cfg:
			active = []
			for row_i in range(self.tbl_uv_slots.rowCount()):
				chk = self.tbl_uv_slots.item(row_i, 0)
				if chk and chk.checkState() == QtCore.Qt.Checked:
					active.append(row_i)
			cfg.uv_slot_indices = active
		self.uv_canvas.set_data(self.uv_slots, active_indices=(cfg.uv_slot_indices if cfg else []), selected_idx=r)
		self._show_slot_tile()
		mayaio.save_scene_atlas(self.uv_slots)

	def _on_quick_split_uv(self, count):
		step = 1.0 / float(count)
		tile = self.uv_canvas.active_tile()
		others = [s for s in self.uv_slots if s.udim != tile]
		self.uv_canvas._selected_idx = len(others)
		self.uv_slots = others + [
			core.UVSlot(name=f"Strip_{i + 1}",udim=tile, u_min=i * step, v_min=0.0, u_max=(i + 1) * step, v_max=1.0, weight=1.0, width_hint=2.0 - i * (1.5 / max(1, count - 1)))
			for i in range(count)
		]
		mayaio.save_scene_atlas(self.uv_slots)
		cfg = self._current_layer()
		if cfg:
			cfg.uv_slot_indices = list(range(len(self.uv_slots)))
		self._refresh_uv_table_and_canvas(reset_merge=True)

	def _on_load_uv_texture(self):
		path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "选择发片贴图", "", "Images (*.png *.tga *.jpg *.tif *.exr)")
		if path:
			self.uv_canvas.load_texture(path)
			if self.uv_canvas.alpha_array() is None:
				self.lbl_status.setText(f"当前瓦片没有可读贴图，请检查 {os.path.basename(self.uv_canvas._shown_texture)}。")
			else:
				self.lbl_status.setText(f"已加载发片贴图 {os.path.basename(self.uv_canvas._shown_texture)}，可点击「Alpha 识别」。")

	def _on_assign_preview_shader(self):
		meshes = self._all_layer_meshes()
		if not meshes:
			QtWidgets.QMessageBox.information(self, "提示", "场景中尚未生成或接管发片网格。")
			return
		mayaio.assign_preview_shader(meshes, texture_path=self.uv_canvas.texture_path(), use_embedded_alpha=True)
		self.lbl_status.setText("已为全部发片层赋予双面实时预览材质。")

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
			mayaio.save_scene_atlas(self.uv_slots)
			self._refresh_uv_table_and_canvas(reset_merge=True)

	def _on_transfer_normals(self):
		self._live_sync.flush()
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
		for layer in mayaio.list_scene_layers():
			if layer["mesh"] and not layer["preserve_mesh"]:
				mayaio._set_json_attr(layer["group"], "zionProxyBlend", self.sp_proxy_blend.value())
				mayaio._connect_message_link(self.le_proxy.text().strip() or None, layer["group"], mayaio.MSG_ATTR_PROXY)
		mayaio.mark_layers_changed()
		self.lbl_status.setText("已完成头壳法线传递并锁定全部发片法线。")

	def _on_toggle_normals(self, checked):
		mayaio.toggle_normal_display(self._all_layer_meshes(), show=checked)

	def _on_refresh_vertex_colors(self):
		self._save_ui_to_current_layer()
		maps = {cfg.name: cfg.vertex_color_map for cfg in self.layers}
		count = 0
		for layer in mayaio.list_scene_layers():
			if not layer.get("mesh"):
				continue
			# 颜色按各层选择的映射刷新，拓扑仍用已生成网格对应的配置。
			cfg = layer["config"]
			mapping = maps.get(cfg.name, cfg.vertex_color_map)
			changed = mapping != cfg.vertex_color_map
			cfg.vertex_color_map = dict(mapping)
			mayaio.refresh_vertex_colors(layer["mesh"], cfg)
			if changed:
				data = mayaio._get_json_attr(layer["group"], mayaio.CONFIG_ATTR)
				data["vertex_color_map"] = cfg.vertex_color_map
				mayaio._set_json_attr(layer["group"], mayaio.CONFIG_ATTR, data)
				mayaio.mark_layers_changed()
			count += 1
		self.lbl_status.setText(f"已按各层的通道设置刷新 {count} 个发片层的顶点色。")

	def _on_toggle_vcolors(self, checked):
		mayaio.toggle_vertex_color_display(self._all_layer_meshes(), show=checked)

	def _on_reassign_selected_uv(self):
		self._assign_uv_slot(self.uv_canvas._selected_idx, allow_external_faces=True)

	@staticmethod
	def _uv_assignment_targets(selection, allow_external_faces):
		# 只按场景注册的网格和引导线识别发片，绝不把整个 Maya 选区转换为面。
		meshes = {}
		guide_groups = []
		for layer in mayaio.list_scene_layers():
			mesh = layer.get("mesh")
			if not mesh:
				continue
			_, dag = mayaio._get_mesh_fn(mesh)
			shape = dag.fullPathName()
			meshes[shape] = meshes[shape.rsplit("|", 1)[0]] = layer
			if not layer["preserve_mesh"]:
				group = mayaio._get_layer_curves_group(layer["group"])
				if group:
					guide_groups.append(group + "|")

		editable = skipped = False
		faces = {}
		guide_groups = tuple(guide_groups)
		for item in selection:
			node, _, component = item.partition(".")
			layer = meshes.get(node)
			if (layer and not layer["preserve_mesh"]) or node.startswith(guide_groups):
				editable = True
				continue
			if not layer and not (allow_external_faces and component.startswith("f[")):
				skipped = True
				continue
			# 保真层允许选整张网格。场景中的其它对象只能从显式按钮传入具体面。
			mesh = layer["mesh"] if layer else node
			if not component:
				faces[mesh] = None
				continue
			indices = faces.setdefault(mesh, set())
			if indices is None:
				continue
			parts = [item] if component.startswith("f[") else cmds.polyListComponentConversion(item, toFace=True)
			if parts:
				for face in cmds.ls(parts, long=True, flatten=True) or []:
					indices.add(int(face.rsplit(".f[", 1)[1].rstrip("]")))
		return editable, faces, skipped

	def _assign_uv_slot(self, idx, allow_external_faces=False):
		if not (0 <= idx < len(self.uv_slots)):
			self.lbl_status.setText("请先在图集或表格中选择一个 UV 槽位。")
			return
		slot = self.uv_slots[idx]
		selection = cmds.ls(selection=True, long=True)
		if not selection:
			self.lbl_status.setText(f"已选槽位「{slot.name}」。请在视口选择发片、引导线或网格面。")
			return
		editable, faces, skipped = self._uv_assignment_targets(selection, allow_external_faces)
		messages = []
		if editable:
			# 可编辑层写入曲线覆写，重建和生成 LOD 时沿用该槽位。
			self._apply_single_card_override_patch({"uv_slot_index": idx})
			messages.append(self.lbl_status.text())
		if faces:
			count = 0
			for mesh, indices in faces.items():
				fn, _ = mayaio._get_mesh_fn(mesh)
				count += mayaio._remap_faces_uv_to_slot(fn, range(fn.numPolygons) if indices is None else indices, slot)
			if count:
				mayaio.mark_layers_changed()
				messages.append(f"已将 {count} 个 UV 点映射到「{slot.name}」。")
			else:
				messages.append("所选面没有可分配的 map1 UV。")
		if skipped:
			messages.append("已跳过其它对象。外部网格请选具体面后点击「赋给选中面」。")
		self.lbl_status.setText("".join(messages))

	def _generate_lods(self, group):
		return mayaio.generate_lod_meshes(
			lod_group=group, scalp_mesh=self.le_scalp.text().strip() or None,
			proxy_mesh=self.le_proxy.text().strip() or None,
			proxy_normal_blend=self.sp_proxy_blend.value(),
			lod_presets=self.spec_data.get("lod_presets"), uv_slots=self.uv_slots,
			preserve_external_lod0=self.cb_preserve_ext_lod0.isChecked(),
		)

	@contextmanager
	def _export_lods(self):
		self._live_sync.flush()
		if not self.cb_include_lods.isChecked() or not self._lod_meshes or self.cmb_export_mode.currentData() == "groom_cards":
			yield None
		elif self._lod_revision == mayaio.layer_revision() and all(cmds.objExists(info["mesh"]) for info in self._lod_meshes.values()):
			yield self._lod_meshes
		else:
			# 源层在生成 LOD 后有修改，导出使用临时快照，保留场景里的旧副本。
			group = cmds.group(empty=True, name="ZionExportLODs#")
			try:
				lods = self._generate_lods(group)
				if not lods:
					raise RuntimeError("未能从当前发片生成导出用 LOD。")
				yield lods
			finally:
				if cmds.objExists(group):
					cmds.delete(group)

	def _on_generate_lods(self):
		try:
			self._lod_meshes = self._generate_lods(mayaio.LOD_GROUP_NAME)
			self._lod_revision = mayaio.layer_revision()
			desc = " | ".join(f"{k}: {v['triangles']:,} Tris" for k, v in self._lod_meshes.items())
			self.lbl_lod_info.setText(f"已生成  {desc}" if desc else "当前没有可生成 LOD 的发片层。")
			self.lbl_status.setText("已生成 LOD 网格组。" if desc else "请先建片。")
		except Exception as exc:
			QtWidgets.QMessageBox.warning(self, "LOD 生成失败", str(exc))

	def _on_browse_fbx(self):
		path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "选择 UE5 FBX 导出路径", "", "FBX (*.fbx)")
		if path:
			self.le_fbx_out.setText(path)

	def _reset_report(self, *_):
		self.tbl_report.setRowCount(0)
		self.tbl_report.reflow()
		self.lbl_report_summary.setText("导出前会自动检查，也可提前查看修复建议。")

	def _populate_report(self, report):
		items = report["items"]
		self._report_revision = mayaio.layer_revision()
		self.tbl_report.setRowCount(len(items))
		counts = [sum(it["level"] == lvl for it in items) for lvl in ("PASS", "WARN", "FAIL")]
		self.lbl_report_summary.setText("通过 {}   ·   警告 {}   ·   阻断 {}".format(*counts))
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
			for col, key in enumerate(("item", "actual", "rule", "suggestion"), 1):
				cell = QtWidgets.QTableWidgetItem(str(it[key]))
				cell.setToolTip(cell.text())
				if col == 2:
					cell.setData(QtCore.Qt.UserRole, cell.text())
				self.tbl_report.setItem(r, col, cell)
		self.tbl_report.reflow()
		self.tbl_report.scrollToTop()

	def _on_validate(self):
		self._live_sync.flush()
		meshes = self._all_layer_meshes()
		mode = self.cmb_export_mode.currentData()
		report = mayaio.validate_maya_hair_cards(meshes, self.spec_data, export_mode=mode, lod_name="LOD0")
		self._populate_report(report)
		self.lbl_status.setText("规范检查通过。" if report["passed"] else "发现阻断项，请查看修复建议。")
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

			with self._export_lods() as lods:
				exported = mayaio.export_ue5_fbx(
					self._all_layer_meshes(), out_path, export_mode=self.cmb_export_mode.currentData(),
					z_up=self.cb_z_up.isChecked(), lod_meshes=lods,
				)
			msg = "\n".join(f"• {k}: {v}" for k, v in exported.items())
			self.lbl_status.setText(f"已导出 UE5 FBX ({len(exported)} 份)。")
			QtWidgets.QMessageBox.information(self, "导出成功", f"已按 MetaHuman 规范导出 UE5 FBX：\n{msg}")
		except Exception as exc:
			QtWidgets.QMessageBox.critical(self, "导出失败", str(exc))

	def _release_ui(self):
		global _WINDOW_INSTANCE
		if getattr(self, "_closing", False):
			return
		self._closing = True
		if hasattr(self,"_guide") and isValid(self._guide):
			self._guide.close()
		if hasattr(self, "_radial"):
			self._radial.hide()
		self._close_fill_popup()
		self._stop_layer_brush()
		self._live_sync.flush()
		self._live_sync.scene_opened.disconnect(self._on_scene_opened)
		self._live_sync.history_changed.disconnect(self._restore_library)
		self._live_sync.enabled_changed.disconnect(self._show_sync_state)
		# 笔刷配置是进程共享的，窗口销毁后不能再回调这个实例。
		contexts = sys.modules.get("ZionHairCardContexts")
		if contexts and contexts.get_ctx_config().get("on_change_callback") == self._on_brush_stroke_finished:
			contexts.configure_ctx_session(on_change_callback=None)
		try:
			if cmds.pluginInfo("ZionHairCardOverlay", q=True, loaded=True) or cmds.pluginInfo("ZionHairCardOverlay.py", q=True, loaded=True):
				import ZionHairCardOverlay as _ov_mod
				_ov_mod.clear_overlay_state(clear_xray=True)
		except Exception:
			pass
		if _WINDOW_INSTANCE is self:
			_WINDOW_INSTANCE = None

	def reject(self):
		self._release_ui()
		super().reject()

	def closeEvent(self, event):
		self._release_ui()
		super().closeEvent(event)


WORKSPACE_CONTROL_NAME = "ZionHairCardWorkspaceControl"


def dock_to_maya_workspace(window_instance):
	"""将主面板无损停靠到 Maya 原生 WorkspaceControl 侧边栏（兼容 Maya 2022–2027）。"""
	if cmds.about(batch=True) or window_instance is None:
		return None
	if cmds.workspaceControl(WORKSPACE_CONTROL_NAME, exists=True):
		if getattr(window_instance, "_docked", False):
			return WORKSPACE_CONTROL_NAME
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
	window_instance._docked = True
	window_instance.btn_dock_workspace.hide()
	host_lay.addWidget(window_instance)
	window_instance.show()
	return ctrl


def ZionToolMain(dockable=False):
	"""ZionTools 菜单统一入口（支持普通浮窗或 dockable=True 侧边停靠）。"""
	global _WINDOW_INSTANCE
	if _WINDOW_INSTANCE is not None and isValid(_WINDOW_INSTANCE):
		try:
			previous = _WINDOW_INSTANCE
			previous.close()
			previous.deleteLater()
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


_HOTKEYS = {
	"Place": "btn_native_place", "Sculpt": "btn_brush_sculpt", "TwistWidth": "btn_brush_twist",
	"ExitBrush": "btn_brush_exit", "Fill": "btn_fill_cards", "Mirror": "btn_crv_mirror",
	"Duplicate": "duplicate", "RebuildGuide": "rebuild", "Bind": "bind", "Unpack": "unpack",
	"Radial": "radial", "Smooth": "btn_crv_smooth", "Orient": "btn_orient_normal",
	"Guides": "btn_sel_src_crv", "Faces": "faces", "Roots": "root", "Tips": "tip",
	"Top": "top", "Bundle": "leaves",
}

_RADIAL_PAGES = (
	("造型", (("雕刻","Sculpt"), ("扭转宽度","TwistWidth"), ("补片","Fill"), ("镜像","Mirror"),
			  ("退出笔刷","ExitBrush"), ("锁根平滑","Smooth"), ("对齐头皮","Orient"), ("直绘","Place"))),
	("选区与绑定", (("选引导线","Guides"), ("选发根","Roots"), ("选卡面","Faces"), ("选发梢","Tips"),
					("绑定主控","Bind"), ("选顶层","Top"), ("选整束","Bundle"), ("解包","Unpack"))),
)


def register_hair_commands():
	"""按需注册命令，不绑定按键，也不覆盖已有命令。"""
	for label in _HOTKEYS:
		name = "ZionHair" + label
		if not cmds.runTimeCommand(name, exists=True):
			cmds.runTimeCommand(name, category="Zion Hair Cards", annotation="Zion Hair " + label,
				commandLanguage="python",
				command=f"from Modeling import ZionHairCardTool as hair; hair.invoke_hair_command({label!r})")


def invoke_hair_command(label):
	window = _WINDOW_INSTANCE
	if window is None or not isValid(window):
		window = ZionToolMain()
	window._dispatch_command(label)


main = ZionToolMain
