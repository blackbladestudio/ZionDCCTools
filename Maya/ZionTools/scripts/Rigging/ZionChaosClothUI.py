# -*- coding: utf-8 -*-
"""角色分块布料面板 UI（沿用 ZionHairCardUI 视觉体系，仅依赖 Qt，不改 Maya 全局样式）。"""
import os
import sys
from functools import partial

from pathlib import Path

try:
	from PySide6 import QtCore, QtGui, QtWidgets
	from PySide6.QtCore import Qt
	from shiboken6 import wrapInstance, isValid
except ImportError:
	from PySide2 import QtCore, QtGui, QtWidgets
	from PySide2.QtCore import Qt
	from shiboken2 import wrapInstance, isValid
if __package__:
	from . import ZionClothWorkspace as workspace, ZionClothProxy as proxy, ZionClothWeights as weights
	from . import ZionClothMaterialUI as material_ui
else:
	# Some Maya launchers load the entry point directly from a file.
	sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
	try:
		import ZionClothWorkspace as workspace, ZionClothProxy as proxy, ZionClothWeights as weights
		import ZionClothMaterialUI as material_ui
	finally:
		sys.path.pop(0)


ACCENT = "#70d7c1"
MUTED = "#9daab8"
TEXT = "#e4eaf0"
WARN = "#ffcb81"
ERR = "#f28b82"

WORKSPACE_CONTROL_NAME = "ZionChaosClothWorkspaceControl"
_WINDOW_INSTANCE = globals().get("_WINDOW_INSTANCE")

STYLE = """
QWidget { font-family: "Microsoft YaHei UI", "Microsoft YaHei", sans-serif; color: #e0e6ed; font-size: 13px; }
QDialog, QWidget#clothRoot, QWidget#clothBody, QWidget#clothPage, QScrollArea, QTabWidget::pane { background: #20242b; }
QFrame#clothHeader, QFrame#clothFooter { background: #272c34; }
QFrame#clothHeader { border-bottom: 1px solid #383e48; }
QFrame#clothFooter { border-top: 1px solid #383e48; }
QFrame#clothRail { background: #262b33; border: 1px solid #353d48; border-radius: 7px; }
QLabel { background: transparent; border: none; }
QLabel[kind="brand"] { font-size: 16px; font-weight: bold; color: #eff5f8; }
QLabel[kind="hint"] { color: #a7b4c3; font-size: 12px; }
QLabel[kind="section"] { color: #edf2f8; font-weight: bold; font-size: 14px; }
QLabel[kind="count"] { color: #8edccb; font-size: 12px; }
QLabel[kind="warn"] { color: #ffcb81; font-size: 12px; }
QLabel[kind="err"] { color: #f28b82; font-size: 12px; }
QLabel:disabled, QCheckBox:disabled, QRadioButton:disabled { color: #83909e; }
QGroupBox { background: #282e37; border: 1px solid #38414c; border-radius: 7px;
            font-size: 14px; font-weight: bold; color: #ecf2f7; padding: 31px 8px 8px 8px; margin-top: 0px; }
QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 13px; top: 10px; }
QPushButton, QToolButton { background: #353d48; color: #e1e7ee; border: 1px solid #46515f;
                          padding: 4px 8px; min-height: 20px; border-radius: 5px; }
QPushButton:hover, QToolButton:hover { background: #404b58; border-color: #718298; }
QPushButton:pressed, QToolButton:pressed { background: #222b34; }
QPushButton:checked, QToolButton:checked { color: #93e5d3; background: #234540; border-color: #417c72; }
QPushButton[tone="primary"] { background: #73d6c0; color: #142825; border-color: #73d6c0; font-weight: bold; }
QPushButton[tone="primary"]:hover { background: #93e6d3; }
QPushButton[tone="primary"]:pressed { background: #52af9c; }
QPushButton[tone="quiet"] { background: #2c333d; border-color: #424c59; color: #cbd6e3; }
QPushButton[tone="quiet"]:hover { background: #394451; }
QPushButton[tone="sync"] { color: #8fe2ce; background: #203f3b; border-color: #37665e; font-size: 12px; }
QPushButton[tone="sync"][state="warn"] { color: #ffcb81; background: #40372d; border-color: #705638; }
QPushButton[tone="sync"][state="err"] { color: #f28b82; background: #462b2d; border-color: #7d4044; }
QPushButton[tone="sync"]:hover { border-color: #79aca5; }
QPushButton[tone="icon"] { min-height: 16px; padding: 4px; background: transparent; border-color: transparent; }
QPushButton[tone="icon"]:hover { background: #414b59; }
QPushButton[tone="fold"] { text-align: left; background: #2a3039; border-color: #3b4350; color: #ccd6e1;
                           font-size: 13px; font-weight: bold; padding: 8px 12px; }
QPushButton[tone="fold"]:checked { background: #303d46; color: #92dbc9; }
QPushButton[tone="fold"]:hover { background: #353e49; }
QPushButton:disabled, QPushButton[tone="primary"]:disabled, QToolButton:disabled { color: #82909e; background: #2b313a; border-color: #363d47; }
QComboBox, QAbstractSpinBox, QLineEdit { background: #1d222a; border: 1px solid #46515f;
                                        border-radius: 4px; padding: 4px 6px; min-height: 20px;
                                        selection-background-color: #33796d; selection-color: #ffffff; }
QComboBox::drop-down { width: 19px; border: none; }
QComboBox::down-arrow, QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("@icons/ZionHairDown.svg"); width: 10px; height: 10px; }
QComboBox:hover, QAbstractSpinBox:hover, QLineEdit:hover { border-color: #617184; }
QComboBox:disabled, QAbstractSpinBox:disabled, QLineEdit:disabled { color: #78838f; background: #242932; border-color: #343c47; }
QComboBox QAbstractItemView { background: #262e39; color: #edf2f7; selection-background-color: #365957;
                              selection-color: #e2fffa; border: 1px solid #475563; outline: none; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus, QAbstractSpinBox:focus { border-color: #67beae; }
QCheckBox, QRadioButton { spacing: 6px; min-height: 22px; }
QCheckBox::indicator, QTableWidget::indicator { width: 13px; height: 13px; border: 1px solid #748295; border-radius: 3px; background: #1c2129; }
QCheckBox::indicator:hover, QTableWidget::indicator:hover { border-color: #8de9d7; }
QCheckBox::indicator:checked, QTableWidget::indicator:checked { background: #75d3bd; border-color: #75d3bd; image: url("@icons/ZionHairCheck.svg"); }
QCheckBox::indicator:disabled { border-color: #536073; background-color: #536073; }
QTabWidget::pane { border: none; }
QTabBar { background: transparent; }
QTabBar::tab { color: #abb7c6; background: #242a32; border: none; border-bottom: 2px solid #414956;
                padding: 0px; min-height: 37px; font-weight: bold; font-size: 14px; }
QTabBar::tab:hover { color: #eff8ff; background: #313a45; }
QTabBar::tab:selected { color: #86dfcc; background: #293a3d; border-bottom-color: #6ad2bb; }
QListWidget, QTableWidget, QPlainTextEdit { background: #1e232b; alternate-background-color: #262c35; border: 1px solid #3a4350;
                                            border-radius: 5px; outline: none; gridline-color: #39414c; selection-color: #e3fffa;
                                            selection-background-color: #2b504e; }
QHeaderView { background: #272d36; }
QHeaderView::section, QTableCornerButton::section { background: #343c48; color: #c2ccda;
                                                  padding: 5px 4px; border: 0; border-right: 1px solid #252a32; }
QTableWidget::item { padding: 3px; }
QProgressBar { background: #414955; border: none; border-radius: 3px; max-height: 6px; }
QProgressBar::chunk { background: #65cdb5; border-radius: 3px; }
QProgressBar[state="warn"]::chunk { background: #f0b367; }
QProgressBar[state="err"]::chunk { background: #e87670; }
QScrollArea { border: none; }
QScrollBar:vertical { background: #20242b; width: 10px; margin: 0; }
QScrollBar:horizontal { background: #20242b; height: 10px; margin: 0; }
QScrollBar::handle { background: #4c5765; min-height: 26px; min-width: 26px; border-radius: 4px; }
QScrollBar::handle:hover { background: #708193; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QToolTip { background: #141a21; color: #e0eaf5; padding: 5px; border: 1px solid #516070; }
"""


def style_panel(widget):
	"""设置深色面板调色板与局部样式表，不改 Maya 全局控件外观。"""
	palette = widget.palette()
	for name, color in (("Window", "#20242b"), ("WindowText", TEXT), ("Base", "#1d222a"),
						("AlternateBase", "#262c35"), ("Text", TEXT), ("Button", "#353d48"),
						("ButtonText", TEXT), ("Highlight", "#2b504e"), ("HighlightedText", "#e3fffa"),
						("PlaceholderText", "#8b9aab")):
		if hasattr(QtGui.QPalette, name):
			palette.setColor(getattr(QtGui.QPalette, name), QtGui.QColor(color))
	widget.setPalette(palette)
	widget.setStyleSheet(STYLE.replace("@icons", (Path(__file__).resolve().parents[2] / "icons").as_posix()))


def label(text, kind="hint", wrap=False):
	out = QtWidgets.QLabel(text)
	out.setProperty("kind", kind)
	out.setWordWrap(wrap)
	if wrap:
		out.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
	return out


def row(*items, spacing=7):
	layout = QtWidgets.QHBoxLayout()
	layout.setSpacing(spacing)
	for item in items:
		if isinstance(item, int):
			layout.addStretch(item)
		elif isinstance(item, str):
			layout.addWidget(QtWidgets.QLabel(item))
		elif isinstance(item, tuple):
			layout.addWidget(*item)
		else:
			layout.addWidget(item)
	return layout


def grid(items, columns=2):
	layout = QtWidgets.QGridLayout()
	layout.setSpacing(7)
	for i, item in enumerate(items):
		r, c = divmod(i, columns)
		if isinstance(item, QtWidgets.QLayout):
			layout.addLayout(item, r, c)
		else:
			layout.addWidget(item, r, c)
	for c in range(columns):
		layout.setColumnStretch(c, 1)
	return layout


def page():
	widget = QtWidgets.QWidget()
	widget.setObjectName("clothPage")
	layout = QtWidgets.QVBoxLayout(widget)
	layout.setContentsMargins(0, 10, 2, 2)
	layout.setSpacing(10)
	return widget, layout


def scroll(widget):
	if not widget.objectName():
		widget.setObjectName("clothPage")
	area = QtWidgets.QScrollArea()
	area.setWidgetResizable(True)
	area.setFrameShape(QtWidgets.QFrame.NoFrame)
	area.setWidget(widget)
	return area


def with_actions(page_widget, *buttons):
	"""让底部主操作按钮留在滚动区之外，保持随时可点。"""
	widget = QtWidgets.QWidget()
	widget.setObjectName("clothBody")
	layout = QtWidgets.QVBoxLayout(widget)
	layout.setContentsMargins(0, 0, 0, 2)
	layout.setSpacing(8)
	layout.addWidget(scroll(page_widget), 1)
	layout.addLayout(row(*buttons))
	return widget


def fold(layout, title, content, tip=""):
	btn = QtWidgets.QPushButton(title)
	btn.setProperty("tone", "fold")
	btn.setCheckable(True)
	btn.setIcon(icon("right"))
	btn.setToolTip(tip)
	content.hide()

	def toggle(checked):
		btn.setIcon(icon("down" if checked else "right"))
		content.setVisible(checked)

	btn.toggled.connect(toggle)
	layout.addWidget(btn)
	layout.addWidget(content)
	return btn


class _TabBar(QtWidgets.QTabBar):
	def tabSizeHint(self, index):
		n = max(1, self.count())
		width = max(72, (self.parentWidget().width() - 2) // n)
		return QtCore.QSize(width, 40)

	minimumTabSizeHint = tabSizeHint


class Tabs(QtWidgets.QTabWidget):
	def __init__(self):
		super().__init__()
		bar = _TabBar()
		bar.setExpanding(True)
		bar.setUsesScrollButtons(False)
		self.setTabBar(bar)
		self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Expanding)

	def resizeEvent(self, event):
		super().resizeEvent(event)
		self.tabBar().setFixedWidth(self.width())


class CheckReport(QtWidgets.QTableWidget):
	"""自适应体检报告表，窄栏内自动合并实测、规范与修复建议。"""

	def __init__(self):
		super().__init__(0, 5)
		self.setHorizontalHeaderLabels(["状态", "检查项", "实测", "规范", "修复建议"])
		self.verticalHeader().hide()
		self.horizontalHeader().setStretchLastSection(True)
		self.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
		self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
		self.setAlternatingRowColors(True)
		self.setMinimumHeight(140)
		self.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
		self.empty = label("尚无检查结果", wrap=True)
		self.empty.setParent(self.viewport())
		self.empty.setAlignment(Qt.AlignCenter)
		self._compact = None

	def populate(self, rows_data):
		self.setRowCount(0)
		color_map = {"PASS": ACCENT, "WARN": WARN, "ERROR": ERR}
		for row_dict in rows_data or ():
			r = self.rowCount()
			self.insertRow(r)
			status = str(row_dict.get("status", "PASS"))
			st_item = QtWidgets.QTableWidgetItem(status)
			st_item.setTextAlignment(Qt.AlignCenter)
			st_item.setForeground(QtGui.QColor(color_map.get(status, TEXT)))
			font = st_item.font()
			font.setBold(True)
			st_item.setFont(font)

			actual_raw = str(row_dict.get("actual", ""))
			act_item = QtWidgets.QTableWidgetItem(actual_raw)
			act_item.setData(Qt.UserRole, actual_raw)
			self.setItem(r, 0, st_item)
			self.setItem(r, 1, QtWidgets.QTableWidgetItem(str(row_dict.get("item", ""))))
			self.setItem(r, 2, act_item)
			self.setItem(r, 3, QtWidgets.QTableWidgetItem(str(row_dict.get("rule", ""))))
			self.setItem(r, 4, QtWidgets.QTableWidgetItem(str(row_dict.get("advice", ""))))
		self.reflow()

	def resizeEvent(self, event):
		super().resizeEvent(event)
		self.reflow()

	def reflow(self):
		width = self.viewport().width()
		compact = width < 600
		self.empty.setGeometry(self.viewport().rect())
		self.empty.setVisible(not self.rowCount())
		if self._compact != compact:
			self._compact = compact
			self.setColumnHidden(3, compact)
			self.setColumnHidden(4, compact)
			self.horizontalHeaderItem(2).setText("实测 / 规范 / 建议" if compact else "实测")
		columns = (54, min(130, max(80, width // 4))) if compact else (54, 128, 150, 165)
		for col, size in enumerate(columns):
			self.setColumnWidth(col, size)
		for r in range(self.rowCount()):
			actual = self.item(r, 2)
			if not actual or not self.item(r, 4):
				continue
			text = actual.data(Qt.UserRole) or ""
			if compact:
				text += "\n规范  " + self.item(r, 3).text() + "\n建议  " + self.item(r, 4).text()
			if actual.text() != text:
				actual.setText(text)
		self.resizeRowsToContents()


class WheelGuard(QtCore.QObject):
	"""在滚动区内，只有主动聚焦的控件响应滚轮。"""

	def eventFilter(self, obj, event):
		if event.type() == QtCore.QEvent.Wheel and not obj.hasFocus():
			event.ignore()
			return True
		return super().eventFilter(obj, event)


def icon(name, color=MUTED, size=16):
	"""生成本地高 DPI 矢量图标，不依赖外部图片资源。"""
	pix = QtGui.QPixmap(size * 2, size * 2)
	pix.setDevicePixelRatio(2.0)
	pix.fill(Qt.transparent)
	p = QtGui.QPainter(pix)
	p.setRenderHint(QtGui.QPainter.Antialiasing)
	p.scale(size / 24.0, size / 24.0)
	pen = QtGui.QPen(QtGui.QColor(color), 1.65 if size < 24 else 1.35)
	pen.setCapStyle(Qt.RoundCap)
	pen.setJoinStyle(Qt.RoundJoin)
	p.setPen(pen)

	def path(*coords):
		q = QtGui.QPainterPath(QtCore.QPointF(*coords[0]))
		for point in coords[1:]:
			if len(point) == 6:
				q.cubicTo(*point)
			else:
				q.lineTo(*point)
		p.drawPath(q)

	try:
		if name == "cloth":
			path((6, 4), (9, 7), (15, 7), (18, 4), (21, 9), (18, 12), (19, 20), (5, 20), (6, 12), (3, 9), (6, 4))
			path((9, 12), (9, 19))
			path((15, 12), (15, 19))
		elif name == "standalone":
			p.drawRoundedRect(QtCore.QRectF(4, 4, 16, 16), 2.5, 2.5)
			path((8, 9), (16, 9))
			path((8, 14), (16, 14))
		elif name == "simonly":
			p.drawRoundedRect(QtCore.QRectF(3, 5, 9, 14), 2, 2)
			p.drawRoundedRect(QtCore.QRectF(14, 5, 7, 14), 2, 2)
			path((12, 12), (14, 12))
		elif name == "layers":
			path((2, 8), (12, 3), (22, 8), (12, 13), (2, 8))
			for y in (12, 16):
				path((2, y), (12, y + 5), (22, y))
		elif name == "dock":
			p.drawRoundedRect(QtCore.QRectF(3, 4, 18, 16), 2, 2)
			path((14, 4), (14, 20))
		elif name in ("add", "minus"):
			path((5, 12), (19, 12))
			if name == "add":
				path((12, 5), (12, 19))
		elif name == "refresh":
			p.drawArc(QtCore.QRectF(5, 5, 14, 14), 30 * 16, 290 * 16)
			path((18, 4), (19, 9), (14, 9))
		elif name == "guide":
			p.drawRoundedRect(QtCore.QRectF(5, 3, 14, 18), 2, 2)
			path((9, 8), (15, 8))
			path((9, 12), (15, 12))
			path((9, 16), (13, 16))
		elif name == "right":
			path((9, 6), (15, 12), (9, 18))
		elif name == "down":
			path((6, 9), (12, 15), (18, 9))
		elif name == "sync":
			p.setBrush(QtGui.QColor(color))
			p.drawEllipse(QtCore.QPointF(12, 12), 4.5, 4.5)
	finally:
		p.end()
	return QtGui.QIcon(pix)


class ModeCard(QtWidgets.QPushButton):
	"""双态工作流模式卡片（仿 CreateButton 视觉风格，支持选中高亮）。"""

	def __init__(self, icon_name, title, subtitle, color=ACCENT):
		super().__init__(title)
		self.setCheckable(True)
		self.setAccessibleDescription(subtitle)
		self.art = icon(icon_name, color, 28)
		self.caption = subtitle
		self.setStyleSheet("min-height: 78px; max-height: 78px;")
		self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
		self.setCursor(Qt.PointingHandCursor)

	def paintEvent(self, event):
		p = QtGui.QPainter(self)
		p.setRenderHint(QtGui.QPainter.Antialiasing)
		rect = self.rect().adjusted(1, 1, -1, -1)
		checked = self.isChecked()
		hover = self.underMouse() or self.hasFocus()
		border = ACCENT if checked else ("#718298" if hover else "#424c59")
		bg = "#23423e" if checked else ("#333d48" if hover else "#2a313b")
		p.setPen(QtGui.QPen(QtGui.QColor(border), 1.6 if checked else 1.0))
		p.setBrush(QtGui.QColor(bg))
		p.drawRoundedRect(rect, 7, 7)
		self.art.paint(p, (self.width() - 28) // 2, 10, 28, 28)
		font = p.font()
		for y, text, size, color in ((42, self.text(), 13, "#adf2e1" if checked else TEXT),
									 (62, self.caption, 11, "#a8c6c2" if checked else "#9fb0c2")):
			font.setPixelSize(size)
			font.setBold(y == 42)
			p.setFont(font)
			p.setPen(QtGui.QColor(color))
			p.drawText(6, y, self.width() - 12, 18, Qt.AlignCenter, text)


class SimBlockDelegate(QtWidgets.QStyledItemDelegate):
	"""左侧代理块列表项渲染（仿 LayerDelegate 左侧青条 + 双行结构）。"""

	def sizeHint(self, option, index):
		return QtCore.QSize(150, 50)

	def paint(self, p, option, index):
		p.save()
		rect = option.rect.adjusted(4, 3, -4, -1)
		selected = bool(option.state & QtWidgets.QStyle.State_Selected)
		p.setRenderHint(QtGui.QPainter.Antialiasing)
		if selected or (option.state & QtWidgets.QStyle.State_MouseOver):
			p.setPen(Qt.NoPen)
			p.setBrush(QtGui.QColor("#284943" if selected else "#303a46"))
			p.drawRoundedRect(rect, 4, 4)
		if selected:
			p.fillRect(rect.left(), rect.top() + 6, 3, rect.height() - 12, QtGui.QColor(ACCENT))
		font = option.font
		for y, role, size, color in ((5, Qt.DisplayRole, 13, "#adf2e1" if selected else TEXT),
									 (24, Qt.UserRole, 11, "#a8c6c2" if selected else MUTED)):
			font.setPixelSize(size)
			font.setBold(y == 5)
			p.setFont(font)
			p.setPen(QtGui.QColor(color))
			p.drawText(rect.adjusted(10, y, -17, 0), Qt.AlignLeft | Qt.AlignTop, str(index.data(role) or ""))
		p.setPen(Qt.NoPen)
		p.setBrush(QtGui.QColor(index.data(Qt.UserRole + 2) or MUTED))
		p.drawEllipse(QtCore.QPoint(rect.right() - 10, rect.top() + 14), 4, 4)
		p.restore()


def _maya_main_window():
	import maya.cmds as cmds
	import maya.OpenMayaUI as omui
	if cmds.about(batch=True):
		return None
	ptr = omui.MQtUtil.mainWindow()
	return wrapInstance(int(ptr), QtWidgets.QWidget) if ptr else None


class ZionChaosClothWindow(QtWidgets.QDialog):
	"""Zion 角色分块布料主面板（4 分页工作流 + 左侧代理导览 + 自适应停靠）。"""

	def __init__(self, exporter_mod, parent=None, auto_scan=True):
		super().__init__(parent)
		self.exp = exporter_mod
		self.setObjectName("clothRoot")
		self.setWindowTitle(u"Zion 分块布料工具  ·  Chaos Cloth USD (UE 5.8)")
		self.setMinimumSize(400, 480)
		self.resize(1010, 815)
		self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
		self.setWindowFlag(Qt.WindowCloseButtonHint, True)
		self.setWindowFlag(Qt.WindowMinimizeButtonHint, True)
		self.setAttribute(Qt.WA_DeleteOnClose, True)

		self._skm_mode = False
		self._suggested = {"ca": "CA_Hero_ClothPart", "skm": "SK_Hero_ClothPart"}
		self._available_targets = []
		self._scan_cache = None
		self._scope = {}
		self._report = {}
		self._drafts = {}
		self._editing = ""
		self._active = ""
		self._previous_pair = ""
		self._view = workspace.ViewState()
		self._jobs = []
		self._callbacks = []
		self._refreshing = False
		self._loading = False
		self._healthy = False
		self._asset_name = ""
		self._pinned_ids = {}

		self._build_ui()
		if auto_scan:
			self._open_scene()

	def _mc(self):
		import maya.cmds as mc
		return mc

	def _has_maya(self):
		try:
			import maya.cmds as mc
			return hasattr(mc, "ls")
		except Exception:
			return False

	def _build_ui(self):
		style_panel(self)
		root = QtWidgets.QVBoxLayout(self)
		root.setContentsMargins(0, 0, 0, 0)
		root.setSpacing(0)

		# 1. Header
		header = QtWidgets.QFrame()
		header.setObjectName("clothHeader")
		bar = QtWidgets.QHBoxLayout(header)
		bar.setContentsMargins(13, 10, 13, 10)
		bar.setSpacing(8)
		self.logo = QtWidgets.QLabel()
		self.logo.setPixmap(icon("cloth", ACCENT, 26).pixmap(26, 26))
		self.brand = label(u"ZION   分块布料", "brand")
		self.btn_drawer = QtWidgets.QPushButton(u"代理")
		self.btn_drawer.setIcon(icon("layers", ACCENT))
		self.btn_drawer.setCheckable(True)
		self.btn_drawer.setToolTip(u"展开左侧模拟代理与视口栏，再点一次返回工作区。")
		self.btn_drawer.toggled.connect(self._arrange_workspace)

		self.mode_prompt = label(u"模式")
		self.cmb_mode = QtWidgets.QComboBox()
		self.cmb_mode.addItem(u"A · 独立布料资产", False)
		self.cmb_mode.addItem(u"B · 角色模型局部布料", True)
		self.cmb_mode.setMaximumWidth(210)
		self.cmb_mode.currentIndexChanged.connect(lambda idx: self._set_mode(bool(self.cmb_mode.itemData(idx))))

		self.btn_scan_badge = QtWidgets.QPushButton(u"● 待扫描")
		self.btn_scan_badge.setProperty("tone", "sync")
		self.btn_scan_badge.setToolTip(u"点击立即重新扫描 Maya 场景并更新拓扑体检。")
		self.btn_scan_badge.clicked.connect(self.on_scan)

		self.btn_guide = QtWidgets.QPushButton(u"速查卡")
		self.btn_guide.setIcon(icon("guide", "#d4dfe9", 15))
		self.btn_guide.setToolTip(u"打开随包离线美术操作速查卡")
		self.btn_guide.clicked.connect(self.show_guide)

		self.btn_dock = QtWidgets.QPushButton(u"停靠")
		self.btn_dock.setIcon(icon("dock"))
		self.btn_dock.setToolTip(u"停靠到 Maya 右侧工作区")
		self.btn_dock.clicked.connect(self._on_dock_to_maya)

		for w in (self.logo, self.brand, self.btn_drawer):
			bar.addWidget(w)
		self.header_space = QtWidgets.QWidget()
		self.header_space.setFixedWidth(14)
		bar.addWidget(self.header_space)
		bar.addWidget(self.mode_prompt)
		bar.addWidget(self.cmb_mode, 3)
		bar.addStretch(1)
		bar.addWidget(self.btn_scan_badge)
		bar.addWidget(self.btn_guide)
		bar.addWidget(self.btn_dock)
		root.addWidget(header)
		asset = QtWidgets.QHBoxLayout()
		asset.setContentsMargins(13, 6, 13, 0)
		asset.setSpacing(5)
		self.lbl_asset = label("选择角色组或自动识别", "count")
		self.lbl_asset.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
		asset.addWidget(self.lbl_asset, 1)
		for title, fun, tip in (
				("选角色组", self._choose_root, "使用选中的角色组及所有 LOD0 子网格"),
				("追加", self._append_nodes, "追加组外代理或模型到锁定的范围"),
				("自动", self._auto_scope, "解除锁定，重新识别场景"),
				("记住配置", self._save_config, "随场景保存当前范围、模式、命名和路径")):
			b = QtWidgets.QPushButton(title)
			b.setToolTip(tip)
			b.clicked.connect(fun)
			asset.addWidget(b)
		root.addLayout(asset)

		# 2. Body: 左侧代理栏 + 右侧 4 分页
		self.work_lay = QtWidgets.QHBoxLayout()
		self.work_lay.setContentsMargins(12, 12, 12, 10)
		self.work_lay.setSpacing(13)
		self.rail = scroll(self._build_sim_rail())
		self.rail.widget().setMinimumWidth(0)
		self.work_lay.addWidget(self.rail)

		self.tabs = Tabs()
		self.tabs.addTab(self._build_creation_page(), "代理制作")
		self.tabs.addTab(scroll(self._build_tab_binding()), u"分区绑定")
		self.materials = material_ui.MaterialEditor(self, workspace)
		self.material_tab = self.tabs.addTab(scroll(self.materials), "物理材质")
		self.weight_tab = self.tabs.addTab(scroll(weights.build_page(self)), "权重绘制")
		self.export_tab = self.tabs.addTab(self._build_tab_export(), "体检导出")
		self.tabs.currentChanged.connect(self._tab_changed)
		self.work_lay.addWidget(self.tabs, 1)
		root.addLayout(self.work_lay, 1)

		# 3. Footer
		footer = QtWidgets.QFrame()
		footer.setObjectName("clothFooter")
		f = QtWidgets.QVBoxLayout(footer)
		f.setContentsMargins(14, 8, 14, 9)
		f.setSpacing(5)
		self.lbl_hud_stats = label(u"待扫描 · 选择工作模式并扫描场景", "count")
		self.prog_health = QtWidgets.QProgressBar()
		self.prog_health.setTextVisible(False)
		self.prog_health.setRange(0, 100)
		self.prog_health.setValue(0)
		self.prog_health.setFixedHeight(6)
		f.addLayout(row(self.lbl_hud_stats, (self.prog_health, 1), spacing=14))
		self.lbl_status = label("选择角色组，创建模拟代理或接入已有网格。", wrap=True)
		self.lbl_status.setTextFormat(Qt.PlainText)
		self.lbl_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
		f.addWidget(self.lbl_status)
		root.addWidget(footer)

		self._wheel_guard = WheelGuard(self)
		for ctrl in self.findChildren(QtWidgets.QComboBox):
			ctrl.setFocusPolicy(Qt.StrongFocus)
			ctrl.installEventFilter(self._wheel_guard)
		for button in self.findChildren(QtWidgets.QPushButton):
			button.setAutoDefault(False)

		self._set_mode(False, rescan=False)
		self._arrange_workspace()

	def _build_creation_page(self):
		host = QtWidgets.QWidget()
		host.setObjectName("clothBody")
		layout = QtWidgets.QVBoxLayout(host)
		layout.setContentsMargins(0, 6, 0, 0)
		self.start_box = QtWidgets.QGroupBox("准备角色资产")
		intro = QtWidgets.QVBoxLayout(self.start_box)
		self.start_info = label("选择已绑定角色的根组，或直接选择高模上的布料区域。", "count", True)
		intro.addWidget(self.start_info)
		start = QtWidgets.QPushButton("使用所选角色开始局部布料")
		start.setToolTip("锁定角色范围并切换到模式 B，保留角色完整高模。")
		start.clicked.connect(self._start_character)
		intro.addWidget(start)
		layout.addWidget(self.start_box)
		layout.addWidget(proxy.build_page(self), 1)
		return host

	def _start_character(self):
		try:
			scope = workspace.capture_scope(True)
			self._set_mode(True, rescan=False)
			self._set_scope(scope)
			if self._scan_cache and self._scan_cache["render_entries"]:
				self._set_status("角色范围已锁定。在高模选面，输入区块名，再点「从选中面创建」。")
		except Exception as exc:
			self._set_status(str(exc), "warn")

	def _build_sim_rail(self):
		pane = QtWidgets.QFrame()
		pane.setObjectName("clothRail")
		lay = QtWidgets.QVBoxLayout(pane)
		lay.setContentsMargins(10, 9, 10, 12)
		lay.setSpacing(8)

		def rail_btn(ic, tip, slot):
			b = QtWidgets.QPushButton()
			b.setIcon(icon(ic, "#d4dfe9", 16))
			b.setToolTip(tip)
			b.setProperty("tone", "icon")
			b.clicked.connect(slot)
			return b

		self.btn_rename_sim = rail_btn("add", "新建或接入代理", lambda: self._goto(0))
		self.btn_rail_refresh = rail_btn("refresh", u"重新扫描场景", self.on_scan)
		lay.addLayout(row(label(u"模拟代理 (Sim_*)", "section"), 1, self.btn_rename_sim, self.btn_rail_refresh, spacing=2))

		self.lst_sims = QtWidgets.QListWidget()
		self.lst_sims.setMinimumHeight(116)
		self.lst_sims.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Expanding)
		self.lst_sims.setMouseTracking(True)
		self.lst_sims.setItemDelegate(SimBlockDelegate(self.lst_sims))
		self.lst_sims.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
		self.lst_sims.setToolTip(u"单击在视口选中对应 Sim_* 代理，双击居中聚焦。")
		self.lst_sims.currentItemChanged.connect(self._active_changed)
		self.lst_sims.itemClicked.connect(self._on_sim_item_clicked)
		self.lst_sims.itemDoubleClicked.connect(self._on_sim_item_double_clicked)
		lay.addWidget(self.lst_sims, 1)
		self.lbl_block = label("选择代理查看关联面集和权重", "count", True)
		lay.addWidget(self.lbl_block)
		actions = []
		for title, fun in (
				("当前隔离", self._isolate), ("关联高模", self._select_related),
				("显示 / 隐藏", self._toggle_visible), ("锁定 / 解锁", self._toggle_lock),
				("同步改名", self._on_rename_selected_to_sim), ("查看权重", lambda: self._goto(self.weight_tab))):
			b = QtWidgets.QPushButton(title)
			b.clicked.connect(fun)
			actions.append(b)
		lay.addLayout(grid(actions))

		lay.addSpacing(4)
		lay.addWidget(label(u"视口快捷", "section"))
		self.btn_vp_all = QtWidgets.QPushButton(u"显示全部")
		self.btn_vp_sim = QtWidgets.QPushButton(u"仅看代理")
		self.btn_vp_ren = QtWidgets.QPushButton(u"仅看高模")
		self.btn_vp_wire = QtWidgets.QPushButton(u"代理线框")
		self.btn_vp_vcol = QtWidgets.QPushButton(u"切换顶点色")
		self.btn_vp_sel = QtWidgets.QPushButton(u"选中全部")
		self.btn_vp_wire.setCheckable(True)
		self.btn_vp_vcol.setCheckable(True)

		self.btn_vp_all.clicked.connect(lambda: self._on_viewport_filter("all"))
		self.btn_vp_sim.clicked.connect(lambda: self._on_viewport_filter("sim"))
		self.btn_vp_ren.clicked.connect(lambda: self._on_viewport_filter("render"))
		self.btn_vp_wire.toggled.connect(self._on_toggle_sim_wireframe)
		self.btn_vp_vcol.toggled.connect(self._on_toggle_sim_vcolors)
		self.btn_vp_sel.clicked.connect(self._on_select_all_cloth)

		lay.addLayout(grid([
			self.btn_vp_all, self.btn_vp_sim,
			self.btn_vp_ren, self.btn_vp_wire,
			self.btn_vp_vcol, self.btn_vp_sel,
		]))
		self.btn_partition = QtWidgets.QPushButton("分区着色")
		self.btn_partition.clicked.connect(self._show_partitions)
		self.btn_ghost = QtWidgets.QPushButton("半透明贴合")
		self.btn_ghost.clicked.connect(self._ghost)
		lay.addLayout(grid([self.btn_partition, self.btn_ghost]))
		self.lbl_legend = label("灰色为纯蒙皮，红色为冲突。", wrap=True)
		lay.addWidget(self.lbl_legend)
		self.btn_restore = QtWidgets.QPushButton("恢复原显示")
		self.btn_restore.clicked.connect(self._restore_view)
		lay.addWidget(self.btn_restore)
		return pane

	def _build_tab_binding(self):
		w, lay = page()
		mode_group = QtWidgets.QGroupBox(u"工作模式选择")
		mg_lay = QtWidgets.QVBoxLayout(mode_group)
		self.card_mode_a = ModeCard("standalone", u"A · 独立布料资产", u"高模独立 · CA 含渲染网格")
		self.card_mode_b = ModeCard("simonly", u"B · 角色模型局部布料", u"高模留 SKM · 面集驱动")
		self.card_mode_a.clicked.connect(lambda: self._set_mode(False))
		self.card_mode_b.clicked.connect(lambda: self._set_mode(True))
		mg_lay.addLayout(row(self.card_mode_a, self.card_mode_b, spacing=10))

		self.chk_only_selected = QtWidgets.QCheckBox("锁定所选模型")
		self.chk_alias_maxdist = QtWidgets.QCheckBox("SimMask → MaxDistance")
		self.chk_alias_maxdist.setChecked(True)
		self.chk_only_selected.setToolTip("固定使用此刻选择的模型及子网格。此后选面、绘权重不会改变交付范围。")
		self.chk_only_selected.toggled.connect(self._lock_scope)
		self.chk_alias_maxdist.toggled.connect(lambda _: self.on_scan())
		self.chk_export_pins = QtWidgets.QCheckBox("导出 Pin_* 点选集")
		self.chk_export_pins.setToolTip("固定点已由 MaxDistance 权重图表达。勾选后额外导出 Pin_* 点选集，仅用于 UE 中选点，会增加下拉选项。")
		self.chk_export_pins.toggled.connect(lambda _: self.on_scan())
		mg_lay.addLayout(row(self.chk_only_selected, self.chk_alias_maxdist, 1))
		mg_lay.addWidget(self.chk_export_pins)
		lay.addWidget(mode_group)

		# 模式 B 专用：渲染面集驱动绑定
		self.grp_skm_binding = QtWidgets.QGroupBox(u"渲染面集驱动绑定（模式 B）")
		b_lay = QtWidgets.QVBoxLayout(self.grp_skm_binding)

		self.quick_targets = QtWidgets.QListWidget()
		self.quick_targets.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
		self.quick_targets.setMaximumHeight(94)
		self.quick_targets.setMinimumHeight(64)
		self.quick_targets.setFlow(QtWidgets.QListView.LeftToRight)
		self.quick_targets.setWrapping(True)
		self.quick_targets.setResizeMode(QtWidgets.QListView.Adjust)
		self.quick_targets.setSpacing(3)
		b_lay.addWidget(label("在高模选面，点选一个代理，然后直接绑定。", wrap=True))
		b_lay.addWidget(self.quick_targets)
		self.btn_direct = QtWidgets.QPushButton("选中面绑定到代理")
		self.btn_direct.setProperty("tone", "primary")
		self.btn_direct.clicked.connect(lambda: self._bind_selected(False))
		self.btn_static = QtWidgets.QPushButton("选中面设为纯蒙皮")
		self.btn_static.clicked.connect(lambda: self._bind_selected(True))
		b_lay.addLayout(row(self.btn_direct, self.btn_static))
		self.btn_new_faceset = QtWidgets.QPushButton("新建面集")
		self.btn_new_faceset.setToolTip("仅建面集，稍后指定驱动")
		self.btn_sel_faceset = QtWidgets.QPushButton("选中面集")
		self.btn_del_faceset = QtWidgets.QPushButton(u"删除面集")
		self.btn_new_faceset.clicked.connect(self._on_create_quick_face_set)
		self.btn_sel_faceset.clicked.connect(self._on_select_current_face_set)
		self.btn_del_faceset.clicked.connect(self._on_delete_current_face_set)
		b_lay.addLayout(row(self.btn_new_faceset, self.btn_sel_faceset, self.btn_del_faceset, 1))

		self.tbl_face_sets = QtWidgets.QTableWidget(0, 3)
		self.tbl_face_sets.setHorizontalHeaderLabels([u"面集名称", u"面数", u"驱动目标"])
		self.tbl_face_sets.verticalHeader().hide()
		self.tbl_face_sets.horizontalHeader().setStretchLastSection(True)
		self.tbl_face_sets.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
		self.tbl_face_sets.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
		self.tbl_face_sets.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
		self.tbl_face_sets.setAlternatingRowColors(True)
		self.tbl_face_sets.setMinimumHeight(140)
		self.tbl_face_sets.itemSelectionChanged.connect(self._on_face_set_table_selected)
		b_lay.addWidget(self.tbl_face_sets)
		buttons = []
		for title, action in (("添加选中面", "add"), ("移除选中面", "remove"), ("替换成员", "replace")):
			b = QtWidgets.QPushButton(title)
			b.clicked.connect(partial(self._edit_members, action))
			buttons.append(b)
		b_lay.addLayout(row(*buttons))
		self.btn_discard = QtWidgets.QPushButton("放弃当前草稿")
		self.btn_discard.clicked.connect(self._discard_draft)

		self.cmb_face_set = QtWidgets.QComboBox()
		self.cmb_face_set.currentTextChanged.connect(self._show_binding)
		self.le_sim_targets = QtWidgets.QLineEdit()
		self.le_sim_targets.setPlaceholderText(u"模拟区块名，如 Cape，留空写入即纯蒙皮")
		self.le_sim_targets.textChanged.connect(self._draft_changed)
		self.cmb_face_set.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
		b_lay.addLayout(row(label("面集"), (self.cmb_face_set, 1), label("目标"), (self.le_sim_targets, 2)))

		self.cmb_sim_target = QtWidgets.QComboBox()
		self.cmb_sim_target.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
		self.btn_add_target = QtWidgets.QPushButton(u"指定目标")
		self.btn_add_target.clicked.connect(self._on_append_target)
		self.btn_save_binding = QtWidgets.QPushButton(u"写入绑定")
		self.btn_save_binding.setProperty("tone", "primary")
		self.btn_save_binding.clicked.connect(lambda: self._on_update_binding(mode="save"))
		self.btn_static_binding = QtWidgets.QPushButton(u"设为纯蒙皮")
		self.btn_static_binding.clicked.connect(lambda: self._on_update_binding(mode="static"))
		self.btn_remove_binding = QtWidgets.QPushButton(u"取消绑定")
		self.btn_remove_binding.setToolTip(u"移除面集上的显式属性，恢复网格同名/父子默认规则。")
		self.btn_remove_binding.clicked.connect(lambda: self._on_update_binding(mode="remove"))
		b_lay.addLayout(row((self.cmb_sim_target, 1), self.btn_add_target, self.btn_discard))
		b_lay.addLayout(row(self.btn_save_binding, self.btn_static_binding, self.btn_remove_binding))

		self.lbl_binding_state = label("请先扫描场景或创建面集。", wrap=True)
		b_lay.addWidget(self.lbl_binding_state)
		lay.addWidget(self.grp_skm_binding)

		# 模式 A 专用：网格自动配对清单
		self.grp_standalone_pairs = QtWidgets.QGroupBox(u"网格区块自动配对清单（模式 A）")
		sa_lay = QtWidgets.QVBoxLayout(self.grp_standalone_pairs)
		sa_lay.addWidget(label(u"命名规范：Render_<区块> 自动匹配 Sim_<区块>。", wrap=True))
		self.tbl_standalone_pairs = QtWidgets.QTableWidget(0, 3)
		self.tbl_standalone_pairs.setHorizontalHeaderLabels([u"渲染区块 (Render_*)", u"配对模拟代理 (Sim_*)", u"状态"])
		self.tbl_standalone_pairs.verticalHeader().hide()
		self.tbl_standalone_pairs.horizontalHeader().setStretchLastSection(True)
		self.tbl_standalone_pairs.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
		self.tbl_standalone_pairs.setAlternatingRowColors(True)
		self.tbl_standalone_pairs.setMinimumHeight(140)
		sa_lay.addWidget(self.tbl_standalone_pairs)
		lay.addWidget(self.grp_standalone_pairs)
		lay.addStretch(1)
		return w

	def _build_tab_export(self):
		w, lay = page()
		out_group = QtWidgets.QGroupBox(u"UE 5.8 输出配置")
		o_lay = QtWidgets.QVBoxLayout(out_group)

		self.le_root_name = QtWidgets.QLineEdit("CA_Hero_ClothPart")
		self.btn_recalc_names = QtWidgets.QPushButton(u"按场景重算")
		self.btn_recalc_names.clicked.connect(self._on_recalc_names)
		o_lay.addLayout(row(label(u"CA 资产根名"), (self.le_root_name, 1), self.btn_recalc_names))

		self.le_usd_path = QtWidgets.QLineEdit("")
		self.le_usd_path.setPlaceholderText(u"选择 OpenUSD (.usda / .usd) 保存路径…")
		self.btn_browse_usd = QtWidgets.QPushButton(u"浏览…")
		self.btn_open_dir = QtWidgets.QPushButton(u"打开目录")
		self.btn_browse_usd.clicked.connect(self._on_browse_usd)
		self.btn_open_dir.clicked.connect(self._on_open_output_dir)
		o_lay.addLayout(row(label(u"USD 路径"), (self.le_usd_path, 1), self.btn_browse_usd, self.btn_open_dir))

		self.fbx_row_widget = QtWidgets.QWidget()
		fbx_l = QtWidgets.QHBoxLayout(self.fbx_row_widget)
		fbx_l.setContentsMargins(0, 0, 0, 0)
		self.chk_export_fbx = QtWidgets.QCheckBox("同时导出 SKM FBX")
		self.chk_export_fbx.setChecked(True)
		self.chk_export_fbx.setToolTip(u"按项目命名导出带 ZionCloth_ 面集的 SKM FBX；若仅更新模拟权重，可取消勾选只导 USD。")
		self.chk_export_fbx.toggled.connect(lambda _: self._refresh_export_button())
		self.lbl_fbx_preview = label("FBX", "count", True)
		fbx_l.addWidget(self.chk_export_fbx)
		fbx_l.addWidget(self.lbl_fbx_preview, 1)
		o_lay.addWidget(self.fbx_row_widget)

		self.lbl_export_summary = label("请重新扫描体检。", wrap=True)
		o_lay.addWidget(self.lbl_export_summary)
		self.lbl_repair = label("", "count", True)
		o_lay.addWidget(self.lbl_repair)
		self.btn_delivery = QtWidgets.QPushButton("查看导出对象")
		self.btn_delivery.clicked.connect(self._select_delivery)
		self.btn_auto_export = QtWidgets.QPushButton("按上次交付判断返修")
		self.btn_auto_export.clicked.connect(self._recommend_export)
		o_lay.addLayout(row(self.btn_delivery, self.btn_auto_export))
		lay.addWidget(out_group)

		self.lbl_report_summary = label(u"导出前将自动核对拓扑、UV、蒙皮与区块绑定。", wrap=True)
		lay.addLayout(row(label(u"UE 5.8 规范体检", "section"), (self.lbl_report_summary, 1), spacing=14))
		self.tbl_report = CheckReport()
		lay.addWidget(self.tbl_report, 1)
		self.tbl_report.cellDoubleClicked.connect(lambda r, c: self._locate(r))
		self.btn_locate = QtWidgets.QPushButton("定位选中问题")
		self.btn_locate.clicked.connect(lambda: self._locate(self.tbl_report.currentRow()))
		self.btn_fix = QtWidgets.QPushButton("前往修复")
		self.btn_fix.clicked.connect(self._repair)
		b_preview = QtWidgets.QPushButton("高亮冲突")
		b_preview.clicked.connect(self._show_partitions)
		lay.addLayout(row(self.btn_locate, self.btn_fix, b_preview))

		self.txt_raw_log = QtWidgets.QPlainTextEdit()
		self.txt_raw_log.setReadOnly(True)
		self.txt_raw_log.setMinimumHeight(110)
		fold(lay, u"原始扫描与导出日志", self.txt_raw_log)

		self.btn_rescan = QtWidgets.QPushButton(u"重新扫描体检")
		self.btn_rescan.setMinimumHeight(38)
		self.btn_rescan.clicked.connect(self.on_scan)

		self.btn_export = QtWidgets.QPushButton(u"导出 OpenUSD")
		self.btn_export.setMinimumHeight(38)
		self.btn_export.setProperty("tone", "primary")
		self.btn_export.clicked.connect(self.on_export)
		return with_actions(w, self.btn_rescan, self.btn_export)

	# ------------------------------------------------------------------
	# 响应式布局与模式切换
	# ------------------------------------------------------------------

	def resizeEvent(self, event):
		super().resizeEvent(event)
		if hasattr(self, "rail"):
			self._arrange_workspace()

	def _arrange_workspace(self, *_):
		compact = self.width() < 840
		self._display_asset()
		self.cmb_mode.blockSignals(True)
		self.cmb_mode.setItemText(0, "A · 独立 CA" if compact else "A · 独立布料资产")
		self.cmb_mode.setItemText(1, "B · 局部布料" if compact else "B · 角色模型局部布料")
		self.cmb_mode.blockSignals(False)
		drawer = compact and self.btn_drawer.isChecked()
		for w in (self.logo, self.brand, self.mode_prompt, self.header_space):
			w.setVisible(not compact)
		self.btn_drawer.setVisible(compact)
		self.btn_drawer.setText(u"返回" if drawer else u"代理")
		self.btn_dock.setText("" if compact else u"停靠")
		self.btn_guide.setText("" if compact else "速查卡")
		self.cmb_mode.setMinimumWidth(60)
		self.cmb_mode.setSizePolicy(QtWidgets.QSizePolicy.Ignored if compact else QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
		self.cmb_mode.setMaximumWidth(16777215 if compact else 210)
		self.rail.setMaximumWidth(16777215 if compact else 248)
		self.rail.setMinimumWidth(0 if compact else 248)
		self.tabs.setVisible(not drawer)
		self.rail.setVisible(not compact or drawer)
		if not compact and self.btn_drawer.isChecked():
			self.btn_drawer.setChecked(False)

	def _set_mode(self, skm_mode, rescan=True):
		self._skm_mode = bool(skm_mode)
		self.card_mode_a.blockSignals(True)
		self.card_mode_b.blockSignals(True)
		self.cmb_mode.blockSignals(True)
		self.card_mode_a.setChecked(not self._skm_mode)
		self.card_mode_b.setChecked(self._skm_mode)
		self.cmb_mode.setCurrentIndex(1 if self._skm_mode else 0)
		self.card_mode_a.blockSignals(False)
		self.card_mode_b.blockSignals(False)
		self.cmb_mode.blockSignals(False)

		self.grp_skm_binding.setVisible(self._skm_mode)
		self.grp_standalone_pairs.setVisible(not self._skm_mode)
		self.fbx_row_widget.setVisible(self._skm_mode)
		self._refresh_export_button()
		if rescan:
			self.on_scan()

	def _refresh_export_button(self):
		if self._skm_mode:
			self.btn_export.setText(u"一键导出 USD + SKM FBX" if self.chk_export_fbx.isChecked() else "仅导出 OpenUSD")
		else:
			self.btn_export.setText("一键导出 OpenUSD")

	# ------------------------------------------------------------------
	# 扫描与状态刷新
	# ------------------------------------------------------------------

	def _open_scene(self, *_):
		self._loading = True
		self._drafts.clear()
		self._editing = ""
		self._active = ""
		self.le_usd_path.clear()
		self.le_root_name.clear()
		self._scope = {}
		self._scan_cache = None
		self._report = {}
		self._previous_pair = ""
		self._pinned_ids = {}
		self._suggested = {"ca": "CA_Hero_ClothPart", "skm": "SK_Hero_ClothPart"}
		try:
			if self._has_maya():
				config = workspace.configuration()
				self._scope = config.get("scope", {})
				self._pinned_ids = config.get("ids", {})
				self._previous_pair = config.get("pair", "")
				self._set_mode(config.get("skm", False), rescan=False)
				self.le_root_name.setText(config.get("ca", ""))
				self.le_usd_path.setText(config.get("path", ""))
				self.chk_alias_maxdist.blockSignals(True)
				self.chk_alias_maxdist.setChecked(config.get("alias", True))
				self.chk_alias_maxdist.blockSignals(False)
				self.chk_export_fbx.setChecked(True)
				self._sync_scope()
				self._watch_scene()
		except Exception as exc:
			self._set_status(str(exc), "err")
			return
		finally:
			self._loading = False
		self._safe_initial_scan()

	def _watch_scene(self):
		mc = self._mc()
		if self._callbacks or not hasattr(mc, "scriptJob") or mc.about(batch=True):
			return
		import maya.api.OpenMaya as om
		for event, handler in (
			(om.MSceneMessage.kBeforeSave, self._before_scene_change),
			(om.MSceneMessage.kBeforeNew, self._before_scene_change),
			(om.MSceneMessage.kBeforeOpen, self._before_scene_change),
			(om.MSceneMessage.kAfterOpen, self._open_scene),
			(om.MSceneMessage.kAfterNew, self._open_scene)):
			self._callbacks.append(om.MSceneMessage.addCallback(event, handler))
		for event in ("Undo", "Redo"):
			self._jobs.append(mc.scriptJob(event=[event, self._deferred_refresh], protected=True))

	def _deferred_refresh(self):
		if not self._refreshing and isValid(self):
			self._health("dirty")
			QtCore.QTimer.singleShot(0, lambda: isValid(self) and self._refresh_after_edit())

	def _before_scene_change(self, *_):
		if isValid(self):
			self._restore_view()

	def _save_config(self, *_):
		try:
			workspace.configuration(dict(version=2, scope=self._scope, ids=self._pinned_ids, pair=self._previous_pair,
				skm=self._skm_mode, ca=self.le_root_name.text().strip(), path=self.le_usd_path.text().strip(),
				alias=self.chk_alias_maxdist.isChecked()))
			self._set_status("配置已写入场景，请保存 Maya 文件。")
			return True
		except Exception as exc:
			self._set_status("未能记录场景配置 · %s" % exc, "err")
			return False

	def _sync_scope(self):
		self.chk_only_selected.blockSignals(True)
		self.chk_only_selected.setChecked(bool(self._scope.get("nodes")) and not self._scope.get("root"))
		self.chk_only_selected.blockSignals(False)

	def _set_scope(self, scope):
		if self._drafts and self._scope != scope:
			self._sync_scope()
			self._set_status("切换范围前，请先写入或放弃面集草稿。", "warn")
			return
		self._restore_view()
		if self._scope != scope:
			self._pinned_ids = {}
			self.le_usd_path.clear()
			self._previous_pair = ""
			self.le_root_name.clear()
			self.chk_export_fbx.setChecked(True)
		self._scope = scope
		self._sync_scope()
		self._active = ""
		self.on_scan()

	def _choose_root(self):
		try:
			self._set_scope(workspace.capture_scope(True))
		except Exception as exc:
			self._set_status(str(exc), "err")

	def _append_nodes(self):
		try:
			selection = workspace.capture_scope(False)["nodes"]
			scope = dict(self._scope)
			if not scope and self._scan_cache:
				scope["root"] = self._scan_cache.get("root") or ""
				if not scope["root"]:
					raise ValueError("请先锁定所选模型或选择一个角色组。")
				scope["nodes"] = [n for _, n in self._scan_cache["sim_entries"] if not workspace.in_scope(n, scope)]
			scope["nodes"] = list(dict.fromkeys(scope.get("nodes", []) + selection))
			self._set_scope(scope)
		except Exception as exc:
			self._set_status(str(exc), "err")

	def _auto_scope(self):
		self._set_scope({})

	def _lock_scope(self, checked):
		try:
			self._set_scope(workspace.capture_scope(False) if checked else {})
		except Exception as exc:
			self._sync_scope()
			self._set_status(str(exc), "err")

	def _resolve_pins(self):
		# Keep renamed nodes pinned through undo/redo. A missing pinned node must never become a full scan.
		mc = self._mc()
		if not self._scope:
			return
		live = {}
		def resolve(path):
			uid = self._pinned_ids.get(path)
			if uid:
				matches = mc.ls(uid, long=True) or []
				if len(matches) == 1:
					path = matches[0]
				elif mc.objExists(path):
					raise ValueError("锁定路径上的模型已被替换，请重新指定范围。")
			else:
				uid = (mc.ls(path, uuid=True) or [""])[0]
			if uid:
				live[path] = uid
			return path
		if self._scope.get("root"):
			self._scope["root"] = resolve(self._scope["root"])
		self._scope["nodes"] = [resolve(n) for n in self._scope.get("nodes", [])]
		self._pinned_ids = live

	def _effective_scope(self):
		if self._scope:
			return self._scope
		root = (self._scan_cache or {}).get("root")
		return {"root": root} if root else {}

	def _goto(self, index):
		self.btn_drawer.setChecked(False)
		self.tabs.setCurrentIndex(index)

	def _display_asset(self):
		if not self._scan_cache:
			return
		name = self._asset_name
		if self.width() >= 840:
			name += "   ·   高模 %d   代理 %d" % (len(self._scan_cache["render_entries"]), len(self._scan_cache["sim_entries"]))
		self.lbl_asset.setText(name)

	def _tab_changed(self, index):
		if index != 0 and getattr(self, "_proxy_preview", None):
			proxy.clear_preview(self)
			self._proxy_page.feedback.setText("切换分页已退出临时预览，原代理保持不变。")
		if index == self.export_tab and not self._loading:
			self.on_scan()
		elif index == self.material_tab:
			self.materials.refresh()
		elif index == self.weight_tab and self._scan_cache:
			weights.refresh(self, self._scan_cache)

	def _safe_initial_scan(self):
		if self._has_maya():
			self.on_scan()

	def _set_status(self, text, state="ok"):
		# Transient feedback (selection, renaming) never changes the validation verdict.
		self.lbl_status.setText(str(text) if len(str(text)) < 200 else str(text)[:196] + " …")
		self.lbl_status.setToolTip(str(text))
		self.lbl_status.setProperty("kind", "hint" if state == "ok" else state)
		self.lbl_status.style().unpolish(self.lbl_status)
		self.lbl_status.style().polish(self.lbl_status)

	def _health(self, state):
		self._healthy = state in ("ok", "warn")
		self.btn_scan_badge.setText({"ok": "● 体检通过", "warn": "● 存在告警", "err": "● 存在错误"}.get(state, "● 待复检"))
		self.prog_health.setValue({"ok": 100, "warn": 80, "err": 35}.get(state, 0))
		for w in (self.btn_scan_badge, self.prog_health):
			w.setProperty("state", state)
			w.style().unpolish(w)
			w.style().polish(w)

	def invalidate_checks(self):
		self._health("dirty")
		self.lbl_export_summary.setText("重新体检后更新交付摘要。")
		self.lbl_report_summary.setText("已修改，请复检后交付。")
		self.lbl_repair.clear()
		self.tbl_report.populate([])
		self._report = {}
		if self._scan_cache:
			self.lbl_hud_stats.setText("代理 %d 块  ·  待复检" % len(self._scan_cache["sim_entries"]))
			self._populate_sim_rail(self._scan_cache)

	def _refresh_after_edit(self):
		self.on_scan(full=False)

	def on_scan(self, *_, full=True):
		if self._loading or self._refreshing or not self._has_maya():
			return False
		self._refreshing = True
		try:
			if self._view.temporary:
				self._restore_view()
			mc = self._mc()
			self._resolve_pins()
			scan = self.exp.scan_maya_cloth_scene(skm_mode=self._skm_mode, scope=self._scope or None)
			self._scan_cache = scan
			self.start_box.setVisible(not scan["sim_entries"])
			self._report = {}
			entries = scan["render_entries"]
			scene_file = mc.file(q=True, sn=True) or ""
			ca, skm = self.exp.suggest_cloth_export_names(entries, scene_file)
			cur_root = self.le_root_name.text().strip()
			if not cur_root or cur_root in ("CA_Hero_ClothPart", self._suggested["ca"]):
				self.le_root_name.setText(ca)
			self._suggested = {"ca": ca, "skm": skm}
			self.lbl_fbx_preview.setText("FBX · %s.fbx" % skm)
			self._view.capture(scan)
			if self._skm_mode:
				self._populate_skm_binding_ui(scan)
			else:
				self._populate_standalone_table(scan)
			if full:
				with workspace.transient():
					self._report = self.exp.inspect_cloth_scene(scan, skm_mode=self._skm_mode,
						apply_standard_weight_aliases=self.chk_alias_maxdist.isChecked(),
						export_pin_sets=self.chk_export_pins.isChecked())
				self._apply_report()
			else:
				self.invalidate_checks()
			root = self._scope.get("root") or scan.get("root") or ""
			label_text = root.split("|")[-1] or ("锁定 %d 项" % len(self._scope["nodes"]) if self._scope.get("nodes") else "自动识别")
			self._asset_name = label_text
			self._display_asset()
			self.start_info.setText("%s  ·  %s  ·  %d 个渲染网格  ·  %d 根骨骼\n先选角色根组。独立 CA 可直接按 Render_* 和 Sim_* 配对。" % (
				label_text, scan.get("scene_unit", ""), len(entries), len(self._report.get("joints") or [])))
			self.lbl_asset.setToolTip("\n".join([root] + [n for _, n in entries + scan["sim_entries"]] + list(self._report.get("joints") or [])))
			if full:
				self._populate_sim_rail(scan)
			self._refresh_block()
			return self._healthy
		except Exception as exc:
			self._report = {}
			self._health("err")
			self._scan_cache = None
			self._active = ""
			self.lst_sims.clear()
			self.tbl_face_sets.setRowCount(0)
			self.tbl_standalone_pairs.setRowCount(0)
			self.quick_targets.clear()
			self.cmb_face_set.clear()
			weights.refresh(self, {})
			proxy.refresh(self, {})
			self.lbl_asset.setText("范围待确认")
			self.lbl_export_summary.setText("")
			self.lbl_repair.clear()
			self.lbl_report_summary.setText("扫描中断，请修复后重新体检。")
			self.lbl_hud_stats.setText("扫描中断")
			self.txt_raw_log.setPlainText(str(exc))
			self.tbl_report.populate([dict(status="ERROR", item="扫描失败", actual=str(exc), advice="检查角色范围后重试。")])
			self._set_status("扫描失败 · %s" % exc, "err")
			return False
		finally:
			self._refreshing = False

	def _apply_report(self):
		report, scan = self._report, self._scan_cache
		rows = report["rows"]
		self.tbl_report.populate(rows)
		errors = [r for r in rows if r["status"] == "ERROR"]
		warnings = [r for r in rows if r["status"] == "WARN"]
		state = "err" if errors else ("warn" if warnings else "ok")
		self._health(state)
		self.txt_raw_log.setPlainText(report.get("log") or "")
		bindings = report.get("bindings") or {}
		if self._skm_mode:
			self._update_face_set_table(scan, bindings, report.get("faces"))
		dyn = sum(bool(v) for v in bindings.values())
		binding_stats = "动态 %d  ·  纯蒙皮 %d" % (dyn, len(bindings) - dyn) if self._skm_mode else "独立 CA"
		summary = "%s  ·  骨骼 %d  ·  选区 %d\n权重层  %s" % (binding_stats, len(report.get("joints") or []),
			len(scan["selection_sets"]), ", ".join(scan["weight_color_sets"]) or "无")
		self.lbl_export_summary.setText(summary)
		self.lbl_hud_stats.setText("代理 %d 块  ·  缝合 %d 对  ·  %d 错 / %d 警" % (
			len(scan["sim_entries"]), report.get("sew_count", 0), len(errors), len(warnings)))
		message = ("有 %d 项阻塞问题，双击定位。" % len(errors) if errors else
			("有 %d 项建议，可继续导出。" % len(warnings) if warnings else "体检通过，可以导出。"))
		self.lbl_report_summary.setText(message)
		self._set_status(message, state)
		if errors or warnings:
			self.tbl_report.selectRow(rows.index((errors or warnings)[0]))
		self._update_repair()

	def current_sim(self):
		return self._active

	def _populate_sim_rail(self, scan):
		mc = self._mc()
		failed = set()
		warnings = set()
		for issue in self._report.get("rows", []):
			if issue["status"] not in ("ERROR", "WARN"):
				continue
			nodes = {c.partition(".")[0] for c in issue.get("components", [])}
			destination = failed if issue["status"] == "ERROR" else warnings
			destination.update(k for k, n in scan["sim_entries"] if n in nodes)
			if issue.get("fix") == "binding" and self._skm_mode:
				for name, members in scan.get("binding_sets", {}).items():
					if any(f.partition(".")[0] in nodes for f in members):
						destination.update(self.exp._sim_targets(name))
		self.lst_sims.blockSignals(True)
		self.lst_sims.clear()
		palette = workspace.palette(scan["sim_entries"])
		legend = []
		active_row = 0
		for i, (block_name, node) in enumerate(scan["sim_entries"]):
			if node == self._active:
				active_row = i
			faces = mc.polyEvaluate(node, triangle=True)
			layers = set(mc.polyColorSet(node, query=True, allColorSets=True) or [])
			skins = [h for h in (mc.listHistory(node, pdo=True) or []) if mc.nodeType(h) == "skinCluster"]
			problems = [r for r in self._report.get("rows", []) if r["status"] == "ERROR" and
				(any(c.partition(".")[0] == node for c in r.get("components", [])) or block_name in r.get("actual", "").split(","))]
			weight = "已赋权" if layers.intersection({"SimMask", "MaxDistance"}) else "待赋权"
			item = QtWidgets.QListWidgetItem()
			tint = QtGui.QColor.fromRgbF(*palette[block_name]).name()
			legend.append('<span style="color:%s">● %s</span>' % (tint, block_name))
			marker = ERR if block_name in failed else (WARN if block_name in warnings else (ACCENT if self._healthy else MUTED))
			item.setData(Qt.UserRole + 2, marker)
			item.setData(Qt.DisplayRole, "Sim_" + block_name)
			item.setData(Qt.UserRole, "%d 三角 · 蒙皮 %d · %s" % (faces, len(skins), weight))
			item.setData(Qt.UserRole + 1, node)
			item.setToolTip(node + "\n" + "\n".join(r["advice"] for r in problems))
			self.lst_sims.addItem(item)
		self.lst_sims.setCurrentRow(active_row)
		self.lst_sims.blockSignals(False)
		self._active = self.lst_sims.currentItem().data(Qt.UserRole + 1) if self.lst_sims.currentItem() else ""
		self.lbl_legend.setText("  ".join(legend) + "<br>灰色 纯蒙皮 · 红色 冲突")

	def _active_changed(self, item, *_):
		if item and self._scan_cache:
			if self._active != item.data(Qt.UserRole + 1) and getattr(self, "_proxy_preview", None):
				proxy.clear_preview(self)
				self._proxy_page.feedback.setText("切换区块已退出临时预览，原代理保持不变。")
			self._active = item.data(Qt.UserRole + 1)
			self._refresh_block()
			if self._skm_mode:
				for i in range(self.tbl_face_sets.rowCount()):
					if self._active_key() in self.tbl_face_sets.item(i, 2).text().split(", "):
						self.tbl_face_sets.selectRow(i)
						break

	def _active_key(self):
		return next((k for k, n in (self._scan_cache or {}).get("sim_entries", []) if n == self._active), "")

	def _refresh_block(self):
		key = self._active_key()
		if self._skm_mode:
			for i in range(self.quick_targets.count()):
				item = self.quick_targets.item(i)
				item.setSelected(item.data(Qt.UserRole) == key)
			if key:
				self.cmb_sim_target.setCurrentText(key)
		bindings = self._report.get("bindings") or {}
		names = [k for k, targets in bindings.items() if key in targets]
		if not names:
			table = self.tbl_face_sets if self._skm_mode else self.tbl_standalone_pairs
			col = 2 if self._skm_mode else 1
			names = [table.item(i, 0).text() for i in range(table.rowCount()) if key and
				(key if self._skm_mode else "Sim_" + key) in table.item(i, col).text().split(", ")]
		weights.refresh(self, self._scan_cache)
		pins = [self.lst_selections.item(i).data(Qt.UserRole) for i in range(self.lst_selections.count())]
		detail = ("关联  " + "、".join(names)) if names else ("未发现显式关联" if key else "尚无代理")
		if pins:
			detail += "\n选区  " + "、".join(pins)
		self.lbl_block.setToolTip(detail)
		self.lbl_block.setText(detail)
		proxy.refresh(self, self._scan_cache)
		if self.tabs.currentIndex() == self.material_tab:
			self.materials.refresh()

	def _populate_skm_binding_ui(self, scan):
		self._available_targets = [key for key, _ in scan["sim_entries"]]
		self._drafts = {k: v for k, v in self._drafts.items() if k in scan["render_face_sets"]}
		self.cmb_sim_target.clear()
		self.cmb_sim_target.addItems(self._available_targets)
		self.quick_targets.clear()
		for key in self._available_targets:
			item = QtWidgets.QListWidgetItem("  Sim_" + key + "  ")
			item.setData(Qt.UserRole, key)
			self.quick_targets.addItem(item)
		previous = self.cmb_face_set.currentText()
		self.cmb_face_set.blockSignals(True)
		self.cmb_face_set.clear()
		self.cmb_face_set.addItems(scan["render_face_sets"])
		if previous and self.cmb_face_set.findText(previous) >= 0:
			self.cmb_face_set.setCurrentText(previous)
		self.cmb_face_set.blockSignals(False)
		self._show_binding(self.cmb_face_set.currentText())
		self._update_face_set_table(scan, None, None)

	def _update_face_set_table(self, scan, bindings, faces):
		mc = self._mc()
		self.tbl_face_sets.setRowCount(0)
		for sname in scan["render_face_sets"]:
			r = self.tbl_face_sets.rowCount()
			self.tbl_face_sets.insertRow(r)
			is_bound = mc.attributeQuery("zionSimTargets", node=sname, exists=True)
			targets = self.exp._sim_targets(sname) if is_bound else None
			if faces and sname in faces:
				fcnt = len(faces[sname])
			else:
				fcnt = len(mc.ls(mc.sets(sname, query=True) or [], flatten=True) or [])
			target_txt = (", ".join(targets) or u"纯蒙皮") if is_bound else u"未绑定（按网格规则）"
			self.tbl_face_sets.setItem(r, 0, QtWidgets.QTableWidgetItem(sname))
			self.tbl_face_sets.setItem(r, 1, QtWidgets.QTableWidgetItem(str(fcnt)))
			self.tbl_face_sets.setItem(r, 2, QtWidgets.QTableWidgetItem(target_txt))
		self.tbl_face_sets.resizeColumnsToContents()
		if self.cmb_face_set.currentIndex() >= 0:
			self.tbl_face_sets.selectRow(self.cmb_face_set.currentIndex())

	def _populate_standalone_table(self, scan):
		self.tbl_standalone_pairs.setRowCount(0)
		sim_keys = {k for k, _ in scan["sim_entries"]}
		for rkey, render in scan["render_entries"]:
			r = self.tbl_standalone_pairs.rowCount()
			self.tbl_standalone_pairs.insertRow(r)
			if self._mc().attributeQuery("zionSimTargets", node=render, exists=True) and self.exp._sim_targets(render):
				sim_txt = ", ".join("Sim_" + x for x in self.exp._sim_targets(render))
				status = "显式目标" if len(self.exp._sim_targets(render)) == 1 else "请只指定一个代理"
			elif rkey in sim_keys:
				sim_txt = u"Sim_%s" % rkey
				status = u"1:1 自动配对"
			else:
				sim_txt = u"未找到匹配"
				status = u"缺模拟目标"
			self.tbl_standalone_pairs.setItem(r, 0, QtWidgets.QTableWidgetItem(u"Render_%s" % rkey))
			self.tbl_standalone_pairs.setItem(r, 1, QtWidgets.QTableWidgetItem(sim_txt))
			self.tbl_standalone_pairs.setItem(r, 2, QtWidgets.QTableWidgetItem(status))
		self.tbl_standalone_pairs.resizeColumnsToContents()

	# ------------------------------------------------------------------
	# 交互事件：左侧栏、面集绑定、选区权重、导出
	# ------------------------------------------------------------------

	def _on_sim_item_clicked(self, item):
		node = item.data(Qt.UserRole + 1)
		if node and self._has_maya() and self._mc().objExists(node):
			self._mc().select(node, replace=True)
			self._set_status(u"已选中模拟代理：%s" % node.rsplit("|", 1)[-1])

	def _on_sim_item_double_clicked(self, item):
		self._on_sim_item_clicked(item)
		if self._has_maya():
			try:
				self._mc().viewFit()
			except Exception:
				pass

	def _on_rename_selected_to_sim(self):
		if getattr(self, "_proxy_preview", None):
			self._set_status("请先应用或退出代理预览。", "warn")
			return
		if not self._active:
			self._set_status("请先选中代理。", "warn")
			return
		if self._drafts:
			self._set_status("请先写入或放弃面集草稿。", "warn")
			return
		name, ok = QtWidgets.QInputDialog.getText(self, "同步改名", "代理名（自动更新目标引用）", text="Sim_" + self._active_key())
		if not ok or not name.strip():
			return
		try:
			self._restore_view()
			scan = self.exp.scan_maya_cloth_scene(skm_mode=True, scope=self._scope or None)
			old = self._active
			self._active = workspace.rename_proxy(self.exp, scan, old, name)
			if self._scope.get("root") == old:
				self._scope["root"] = self._active
			if "nodes" in self._scope:
				self._scope["nodes"] = [self._active if p == old else p for p in self._scope["nodes"]]
			self.on_scan()
		except Exception as exc:
			self._set_status(str(exc), "err")

	def _nodes(self, kind):
		return [n for _, n in (self._scan_cache or {}).get(kind + "_entries", []) if self._mc().objExists(n)]

	def _restore_view(self):
		proxy.clear_preview(self)
		self._view.restore()
		for b in (self.btn_vp_wire, self.btn_vp_vcol):
			b.blockSignals(True)
			b.setChecked(False)
			b.blockSignals(False)

	def _on_viewport_filter(self, mode):
		if self._scan_cache:
			self._view.clear_overlay()
			for kind in ("sim", "render"):
				self._view.display(self._nodes(kind), mode in (kind, "all"))
			self._set_status("显示已切换，可用「恢复原显示」还原。")

	def _on_toggle_sim_wireframe(self, checked):
		self._view.shape_flags(self._nodes("sim"), overrideEnabled=int(checked), overrideShading=int(not checked))

	def _on_toggle_sim_vcolors(self, checked):
		self._view.shape_flags(self._nodes("sim"), displayColors=int(checked))

	def _toggle_visible(self):
		if self._active and self._mc().objExists(self._active):
			self._view.display([self._active], not self._mc().getAttr(self._active + ".visibility"))

	def _toggle_lock(self):
		if self._active:
			mc = self._mc()
			shapes = mc.listRelatives(self._active, shapes=True, noIntermediate=True, fullPath=True) or []
			if shapes:
				locked = mc.getAttr(shapes[0] + ".overrideEnabled") and mc.getAttr(shapes[0] + ".overrideDisplayType") == 2
				self._view.shape_flags([self._active], overrideEnabled=1, overrideDisplayType=0 if locked else 2)
				self._set_status("已解除视口选择锁定" if locked else "已锁定视口选择")

	def _isolate(self):
		if self._active:
			self._view.clear_overlay()
			self._view.display(self._nodes("render") + self._nodes("sim"), False)
			self._view.display([self._active], True)

	def _select_related(self):
		if not self._active:
			return
		try:
			key = self._active_key()
			self._view.clear_overlay()
			groups = workspace.partitions(self.exp, self._scan_cache, self._skm_mode)
			faces = sorted({f for targets, group in groups.values() if key in targets for f in group})
			if not faces:
				raise ValueError("当前代理没有驱动渲染面。")
			self._view.display({f.partition(".")[0] for f in faces}, True)
			self._mc().select(faces, replace=True)
			self._set_status("已选中 %d 个关联面。" % len(faces))
		except Exception as exc:
			self._set_status(str(exc), "warn")

	def _show_partitions(self):
		if not self._scan_cache:
			return
		try:
			self.on_scan()
			errors = [c for r in self._report.get("rows", []) if r["status"] == "ERROR" for c in r.get("components", [])]
			colors = workspace.partition_colors(self.exp, self._scan_cache, self._skm_mode, errors)
			if not colors:
				raise ValueError("未找到渲染区块。请检查角色范围与模式。")
			proxy.clear_preview(self)
			self._view.overlay(self._scan_cache, colors)
			self._view.display(self._nodes("sim"), False)
			self._set_status("红色为冲突或异常，灰色为纯蒙皮。编辑前请恢复原显示。")
		except Exception as exc:
			self._set_status(str(exc), "err")

	def _ghost(self):
		if self._scan_cache:
			try:
				proxy.clear_preview(self)
				self._view.overlay(self._scan_cache)
				self._view.display(self._nodes("sim"), True)
				self.btn_vp_wire.setChecked(True)
				self._set_status("高模半透明，模拟代理显示线框。")
			except Exception as exc:
				self._set_status(str(exc), "err")

	def _on_select_all_cloth(self):
		if not self._has_maya() or not self._scan_cache:
			return
		nodes = [n for _, n in self._scan_cache.get("render_entries", []) + self._scan_cache.get("sim_entries", []) if self._mc().objExists(n)]
		if nodes:
			self._mc().select(nodes, replace=True)
			self._set_status(u"已选中全部 %d 个布料相关网格。" % len(nodes))

	def _on_face_set_table_selected(self):
		items = self.tbl_face_sets.selectedItems()
		if not items:
			return
		name = items[0].text()
		idx = self.cmb_face_set.findText(name)
		if idx >= 0:
			self.cmb_face_set.setCurrentIndex(idx)

	def _show_binding(self, name):
		if not self._has_maya():
			return
		mc = self._mc()
		is_bound = bool(name) and mc.attributeQuery("zionSimTargets", node=name, exists=True)
		targets = self.exp._sim_targets(name) if is_bound else []
		self.le_sim_targets.blockSignals(True)
		self._editing = name
		if self.tbl_face_sets.rowCount() == self.cmb_face_set.count() and name:
			self.tbl_face_sets.blockSignals(True)
			self.tbl_face_sets.selectRow(self.cmb_face_set.currentIndex())
			self.tbl_face_sets.blockSignals(False)
		self.le_sim_targets.setText(self._drafts.get(name, ", ".join(targets)))
		self.le_sim_targets.setModified(False)
		self.le_sim_targets.blockSignals(False)
		if not name:
			self.lbl_binding_state.setText(u"请在渲染网格上选中面后点击「由选中面新建面集」。")
		elif is_bound:
			self.lbl_binding_state.setText(u"当前状态：已写入 · " + (", ".join(targets) or u"纯蒙皮"))
		else:
			self.lbl_binding_state.setText(u"当前状态：未单独指定 · 按网格默认规则处理")
		self.le_sim_targets.setEnabled(bool(name))
		self.btn_add_target.setEnabled(bool(name and self._available_targets))
		self.btn_save_binding.setEnabled(bool(name))
		self.btn_static_binding.setEnabled(bool(name))
		self.btn_remove_binding.setEnabled(is_bound)
		self.btn_discard.setEnabled(name in self._drafts)
		if name in self._drafts:
			self.le_sim_targets.setModified(True)
			self.lbl_binding_state.setText("尚未写入 · 已保留草稿，请写入或放弃。")

	def _draft_changed(self, text):
		if self._editing:
			self._drafts[self._editing] = text
			self.btn_discard.setEnabled(True)
			self.lbl_binding_state.setText("尚未写入 · 请点「写入绑定」或放弃当前草稿。")

	def _discard_draft(self):
		self._drafts.pop(self._editing, None)
		self._show_binding(self._editing)

	def _on_append_target(self):
		self.le_sim_targets.setText(self.cmb_sim_target.currentText())
		self.le_sim_targets.setModified(True)

	def _on_update_binding(self, mode="save"):
		name = self.cmb_face_set.currentText()
		if not name:
			return
		mc = self._mc()
		try:
			if hasattr(mc, "createNode"):
				workspace.validate_set(self.exp, name, self._effective_scope())
			value = self.exp._binding_input(self.le_sim_targets.text(), self._available_targets) if mode == "save" else ""
			with workspace.edit("ZionClothFaceBinding"):
				exists = mc.attributeQuery("zionSimTargets", node=name, exists=True)
				if mode == "remove":
					if exists:
						mc.deleteAttr(name + ".zionSimTargets")
				else:
					if not exists:
						mc.addAttr(name, longName="zionSimTargets", dataType="string")
					mc.setAttr(name + ".zionSimTargets", value, type="string")
			self._drafts.pop(name, None)
			self._refresh_after_edit()
		except Exception as exc:
			self._set_status("未写入绑定 · %s" % exc, "err")

	def bind_created_proxy(self, node, faces, bind=True):
		mc = self._mc()
		node = (mc.ls(node, long=True) or [node])[0]
		key = self.exp._parse_block_role_and_name(node)[1]
		if not key:
			raise ValueError("代理名无效。")
		name = workspace.bind_faces(self.exp, faces, [key], self._effective_scope()) if bind else ""
		if self._scope and not workspace.in_scope(node, self._scope):
			self._resolve_pins()
			if not workspace.in_scope(node, self._scope):
				self._scope.setdefault("nodes", []).append(node)
		self._active = node
		if bind:
			self._set_mode(True, rescan=False)
		self._refresh_after_edit()
		self._set_status("已接入 %s，请继续制作或体检。" % key)
		if name:
			self.cmb_face_set.setCurrentText(name)

	def _bind_selected(self, static):
		try:
			keys = [] if static else [i.data(Qt.UserRole) for i in self.quick_targets.selectedItems()]
			if not keys and not static:
				raise ValueError("请点选至少一个模拟代理。")
			name = workspace.bind_faces(self.exp, self._mc().ls(sl=True, long=True), keys, self._effective_scope())
			self._refresh_after_edit()
			self.cmb_face_set.setCurrentText(name)
			self._set_status("已写入 %s · %s，体检可定位共享边冲突。" % (name, "、".join(keys) or "纯蒙皮"))
		except Exception as exc:
			self._set_status(str(exc), "err")

	def _edit_members(self, action, *_):
		try:
			name = self.cmb_face_set.currentText()
			if not name:
				raise ValueError("请先选择要编辑的面集。")
			count = workspace.change_members(self.exp, name, self._effective_scope(), action)
			self._refresh_after_edit()
			self._set_status("%s 现在有 %d 个面。" % (name, count))
		except Exception as exc:
			self._set_status(str(exc), "err")

	def _on_create_quick_face_set(self):
		text, ok = QtWidgets.QInputDialog.getText(self, "新建渲染面集", "名称", text="Cloth_Part")
		if not ok or not text.strip():
			return
		try:
			workspace.render_faces(self.exp, self._mc().ls(sl=True, long=True), self._effective_scope())
			created, cnt = self.exp.create_quick_render_face_set(text.strip())
			self._refresh_after_edit()
			self.cmb_face_set.setCurrentText(created)
			self._set_status("已创建面集 %s（%d 个面），请选择目标并写入绑定。" % (created, cnt))
		except Exception as exc:
			self._set_status(str(exc), "err")

	def _on_select_current_face_set(self):
		name = self.cmb_face_set.currentText()
		if name and self._mc().objExists(name):
			self._view.clear_overlay()
			self._mc().select(name, replace=True)
			self._set_status("已在视口选中面集 %s" % name)

	def _on_delete_current_face_set(self):
		name = self.cmb_face_set.currentText()
		if name and self._mc().objExists(name):
			try:
				count = len(workspace.validate_set(self.exp, name, self._effective_scope()))
				if QtWidgets.QMessageBox.question(self, "删除面集", "删除 %s 和其绑定？%d 个面将恢复网格规则。不会删除模型。" % (
						name, count), QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No) == QtWidgets.QMessageBox.Yes:
					self._mc().delete(name)
					self._drafts.pop(name, None)
					self._refresh_after_edit()
			except Exception as exc:
				self._set_status(str(exc), "err")

	def _locate(self, row_index):
		rows = self._report.get("rows", [])
		if not 0 <= row_index < len(rows):
			self._set_status("请先体检并选中一条问题。", "warn")
			return
		self._restore_view()
		entry = rows[row_index]
		components = entry.get("components") or []
		if components:
			mc = self._mc()
			found = mc.ls(components, long=True) or []
			if found:
				objects = {p.partition(".")[0] for p in found}
				self._view.display(objects, True)
				for i, (_, node) in enumerate(self._scan_cache["sim_entries"]):
					if node in objects:
						self.lst_sims.setCurrentRow(i)
						break
				mc.select(found, replace=True)
				if not mc.about(batch=True):
					mc.viewFit()
		self._set_status(entry.get("advice", "") + "  " + entry.get("actual", ""), "warn")

	def _open_uv(self):
		try:
			import maya.mel as mel
			if not self._mc().about(batch=True):
				mel.eval("TextureViewWindow;")
		except Exception as exc:
			self._set_status("请从 Maya 的 UV 菜单打开 UV 编辑器 · %s" % exc, "warn")

	def _repair(self):
		index = self.tbl_report.currentRow()
		self._locate(index)
		rows = self._report.get("rows", [])
		if 0 <= index < len(rows):
			fix = rows[index].get("fix")
			if fix == "scope":
				self._set_status("请选一个角色根组，点上方「选角色组」，或在绑定页锁定所选模型。", "warn")
			self._goto({"binding": 1, "scope": 1, "weights": self.weight_tab, "materials": self.material_tab}.get(fix, 0))
			if fix == "uv" and any(".f[" in c for c in rows[index].get("components", [])):
				self._open_uv()

	def _select_delivery(self):
		self._restore_view()
		self.on_scan()
		nodes = self._nodes("sim")
		if not self._skm_mode or self.chk_export_fbx.isChecked():
			nodes += self._nodes("render")
		if nodes:
			self._mc().select(nodes, replace=True)
			self._set_status("已选中 %d 个交付网格，完整路径见原始日志。" % len(nodes))

	def _fbx_path(self):
		path = self.le_usd_path.text().strip()
		return os.path.join(os.path.dirname(os.path.abspath(path)), self._suggested["skm"] + ".fbx") if path else ""

	def _update_repair(self):
		self.btn_auto_export.setVisible(self._skm_mode)
		self._same_pair = False
		if self._skm_mode:
			if self._previous_pair:
				self._same_pair = self._previous_pair == workspace.signature(self._report.get("fingerprint"), self._fbx_path())
			self.lbl_repair.setText("SKM 与上次交付一致，可仅更新 USD。" if self._same_pair else
				"首次交付、SKM 已变化或无法核对配套文件，建议成对导出。")
		else:
			self.lbl_repair.setText("布料高模随 USD 交付，主体按项目流程另出 FBX。")

	def _recommend_export(self):
		if self.on_scan():
			self.chk_export_fbx.setChecked(not self._same_pair)

	def _on_recalc_names(self):
		if not self._has_maya() or not self._scan_cache:
			return
		scene_file = self._mc().file(q=True, sn=True) or ""
		ca_suggest, skm_suggest = self.exp.suggest_cloth_export_names(self._scan_cache.get("render_entries"), scene_file)
		self.le_root_name.setText(ca_suggest)
		self._suggested = {"ca": ca_suggest, "skm": skm_suggest}
		self.lbl_fbx_preview.setText(u"FBX: %s.fbx" % skm_suggest)

	def _on_browse_usd(self):
		default_name = (self.le_root_name.text().strip() or self._suggested["ca"]) + ".usda"
		file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
			self,
			u"保存 Chaos Cloth OpenUSD",
			self.le_usd_path.text() or default_name,
			"OpenUSD Files (*.usd *.usda *.usdc)"
		)
		if file_path:
			self.le_usd_path.setText(file_path)

	def _on_open_output_dir(self):
		out_path = self.le_usd_path.text().strip()
		if not out_path:
			return
		folder = os.path.dirname(os.path.abspath(out_path))
		if os.path.isdir(folder):
			QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(folder))

	def on_export(self):
		if not self._has_maya():
			return
		if getattr(self, "_proxy_preview", None):
			self._set_status("代理预览尚未应用。请在代理制作页应用或退出预览后导出。", "warn")
			return
		if self._skm_mode and self._drafts:
			self._goto(1)
			self.cmb_face_set.setCurrentText(next(iter(self._drafts)))
			self._set_status("面集 %s 的修改尚未写入，请写入或放弃草稿。" % "、".join(self._drafts), "warn")
			return
		self._restore_view()
		if not self.on_scan():
			return
		if not self.le_usd_path.text().strip():
			self._on_browse_usd()
		path = self.le_usd_path.text().strip()
		if not path:
			return
		if Path(path).suffix.lower() not in (".usda", ".usd", ".usdc"):
			self._set_status("请使用 .usda、.usd 或 .usdc 文件名。", "err")
			return
		try:
			self._update_repair()
			want_fbx = self._skm_mode and self.chk_export_fbx.isChecked()
			fbx = self._fbx_path() if want_fbx else ""
			if self._skm_mode and not want_fbx and not self._same_pair:
				if QtWidgets.QMessageBox.question(self, "无法核对配套 FBX",
						"当前 SKM 与上次交付不一致或缺少记录。仅更新 USD 可能导致分区错位。仍然仅导出 USD？",
						QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
					return
			overwrite = [p for p in (path, fbx) if p and os.path.exists(p)]
			if overwrite and QtWidgets.QMessageBox.question(self, "确认覆盖", "覆盖以下文件？\n" + "\n".join(overwrite),
					QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
				return
			with workspace.transient():
				issues = self.exp.export_maya_cloth_to_usd(
					output_path=path, root_prim_name=self.le_root_name.text().strip() or self._suggested["ca"],
					apply_standard_weight_aliases=self.chk_alias_maxdist.isChecked(), skm_mode=self._skm_mode,
					export_fbx=want_fbx, fbx_output_path=fbx or None, scope=self._scope or None,
					export_pin_sets=self.chk_export_pins.isChecked())
			msg = ["[导出成功] " + p for p in (path, fbx) if p]
			self.txt_raw_log.setPlainText("\n".join(msg + [str(w) for w in issues]))
			if want_fbx:
				self._previous_pair = workspace.signature(self._report.get("fingerprint"), fbx)
				self._update_repair()
			if self._save_config():
				self._set_status("已导出 " + "、".join(os.path.basename(p) for p in (path, fbx) if p) + "。保存场景可保留本次交付记录。")
		except Exception as exc:
			self._health("err")
			self.txt_raw_log.setPlainText("[导出失败]\n%s" % exc)
			self._set_status("导出失败 · %s" % exc, "err")

	def show_guide(self):
		"""读取随包分发的速查卡，离线环境也可查阅。"""
		guide_path = Path(__file__).resolve().parents[2] / "docs" / "ZionClothGuide.md"
		try:
			content = guide_path.read_text(encoding="utf-8")
		except OSError as exc:
			self._set_status(u"无法读取速查卡：%s" % exc, state="err")
			return
		guide = QtWidgets.QDialog(self)
		guide.setWindowTitle(u"角色分块布料制作速查卡")
		guide.setAttribute(Qt.WA_DeleteOnClose)
		guide.resize(800, 740)
		style_panel(guide)
		g_lay = QtWidgets.QVBoxLayout(guide)
		browser = QtWidgets.QTextBrowser()
		g_lay.addWidget(browser)
		if hasattr(browser, "setMarkdown"):
			browser.setMarkdown(content)
		else:
			browser.setPlainText(content)
		guide.show()

	def _on_dock_to_maya(self):
		if self._has_maya():
			dock_to_maya_workspace(self)

	def _shutdown(self, *_):
		if self._jobs or self._callbacks:
			import maya.api.OpenMaya as om
			for jid in self._jobs:
				if self._mc().scriptJob(exists=jid):
					self._mc().scriptJob(kill=jid, force=True)
			for cid in self._callbacks:
				om.MMessage.removeCallback(cid)
			self._callbacks.clear()
			self._jobs.clear()
		self._before_scene_change()

	def closeEvent(self, event):
		global _WINDOW_INSTANCE
		self._shutdown()
		if _WINDOW_INSTANCE is self:
			_WINDOW_INSTANCE = None
		super().closeEvent(event)


def dock_to_maya_workspace(window_instance):
	"""将主面板停靠到 Maya 原生右侧 WorkspaceControl（兼容 Maya 2022–2027）。"""
	import maya.cmds as cmds
	import maya.OpenMayaUI as omui
	if cmds.about(batch=True) or window_instance is None:
		return None
	if cmds.workspaceControl(WORKSPACE_CONTROL_NAME, exists=True):
		if getattr(window_instance, "_docked", False):
			return WORKSPACE_CONTROL_NAME
		cmds.deleteUI(WORKSPACE_CONTROL_NAME)
	ctrl = cmds.workspaceControl(
		WORKSPACE_CONTROL_NAME,
		label=u"Zion 分块布料工具",
		retain=False,
		floating=False,
		dockToMainWindow=("right", True),
		initialWidth=540,
		closeCommand=window_instance._shutdown,
	)
	ptr = omui.MQtUtil.findControl(ctrl)
	if not ptr:
		return ctrl
	host = wrapInstance(int(ptr), QtWidgets.QWidget)
	host_lay = host.layout()
	if host_lay is None:
		host_lay = QtWidgets.QVBoxLayout(host)
		host_lay.setContentsMargins(0, 0, 0, 0)
	window_instance.setWindowFlags(Qt.Widget)
	window_instance._docked = True
	window_instance.btn_dock.hide()
	host_lay.addWidget(window_instance)
	window_instance.show()
	return ctrl


def show_window(exporter_mod, dockable=False):
	"""Maya 菜单统一入口（支持浮窗与停靠侧栏）。"""
	global _WINDOW_INSTANCE
	if _WINDOW_INSTANCE is not None and isValid(_WINDOW_INSTANCE):
		try:
			_WINDOW_INSTANCE.close()
			_WINDOW_INSTANCE.deleteLater()
		except RuntimeError:
			pass
	if not exporter_mod:
		raise RuntimeError("exporter_mod is required")
	in_maya = False
	try:
		import maya.cmds as cmds
		in_maya = hasattr(cmds, "workspaceControl") and not cmds.about(batch=True)
		if in_maya and cmds.workspaceControl(WORKSPACE_CONTROL_NAME, exists=True):
			cmds.deleteUI(WORKSPACE_CONTROL_NAME)
	except Exception:
		in_maya = False

	parent = _maya_main_window() if in_maya else None
	_WINDOW_INSTANCE = ZionChaosClothWindow(exporter_mod, parent=parent, auto_scan=True)
	if dockable and in_maya:
		dock_to_maya_workspace(_WINDOW_INSTANCE)
	else:
		_WINDOW_INSTANCE.show()
	return _WINDOW_INSTANCE
