# -*- coding: utf-8 -*-
"""角色分块布料面板 UI（沿用 ZionHairCardUI 视觉体系，仅依赖 Qt，不改 Maya 全局样式）。"""
import os
from pathlib import Path

try:
	from PySide6 import QtCore, QtGui, QtWidgets
	from PySide6.QtCore import Qt
	from shiboken6 import wrapInstance, isValid
except ImportError:
	from PySide2 import QtCore, QtGui, QtWidgets
	from PySide2.QtCore import Qt
	from shiboken2 import wrapInstance, isValid
ACCENT = "#70d7c1"
MUTED = "#9daab8"
TEXT = "#e4eaf0"
WARN = "#ffcb81"
ERR = "#f28b82"

WORKSPACE_CONTROL_NAME = "ZionChaosClothWorkspaceControl"
_WINDOW_INSTANCE = globals().get("_WINDOW_INSTANCE")

STYLE = """
QWidget { color: #e0e6ed; font-size: 13px; }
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
		self.setFixedHeight(88)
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
			p.drawText(rect.adjusted(10, y, -8, 0), Qt.AlignLeft | Qt.AlignTop, str(index.data(role) or ""))
		p.restore()


def _maya_main_window():
	import maya.cmds as cmds
	import maya.OpenMayaUI as omui
	if cmds.about(batch=True):
		return None
	ptr = omui.MQtUtil.mainWindow()
	return wrapInstance(int(ptr), QtWidgets.QWidget) if ptr else None


class ZionChaosClothWindow(QtWidgets.QDialog):
	"""Zion 角色分块布料主面板（3 分页工作流 + 左侧代理导览 + 自适应停靠）。"""

	def __init__(self, exporter_mod, parent=None, auto_scan=True):
		super().__init__(parent)
		self.exp = exporter_mod
		self.setObjectName("clothRoot")
		self.setWindowTitle(u"Zion 分块布料工具  ·  Chaos Cloth USD (UE 5.8)")
		self.setMinimumSize(400, 480)
		self.resize(920, 740)
		self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
		self.setWindowFlag(Qt.WindowCloseButtonHint, True)
		self.setWindowFlag(Qt.WindowMinimizeButtonHint, True)
		self.setAttribute(Qt.WA_DeleteOnClose, True)

		self._skm_mode = False
		self._suggested = {"ca": "CA_Hero_ClothPart", "skm": "SK_Hero_ClothPart"}
		self._available_targets = []
		self._scan_cache = None
		self._sim_wire_mode = False
		self._vcolor_preview = False

		self._build_ui()
		if auto_scan:
			self._safe_initial_scan()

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
		self.cmb_mode.addItem(u"模式 A · 独立 CA", False)
		self.cmb_mode.addItem(u"模式 B · 仅模拟 CA + SKM", True)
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

		# 2. Body: 左侧代理栏 + 右侧 3 分页
		self.work_lay = QtWidgets.QHBoxLayout()
		self.work_lay.setContentsMargins(12, 12, 12, 10)
		self.work_lay.setSpacing(13)
		self.rail = scroll(self._build_sim_rail())
		self.work_lay.addWidget(self.rail)

		self.tabs = Tabs()
		self.tabs.addTab(scroll(self._build_tab_binding()), u"分区绑定")
		self.tabs.addTab(scroll(self._build_tab_weights()), u"选区与权重")
		self.tabs.addTab(self._build_tab_export(), u"体检与导出")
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
		self.lbl_status = label(u"先在「分区绑定」选择模式并扫描场景；确认面集或区块配对后即可导出。", wrap=True)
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

		self.btn_rename_sim = rail_btn("add", u"将当前选中网格规范命名为 Sim_<区块名>", self._on_rename_selected_to_sim)
		self.btn_rail_refresh = rail_btn("refresh", u"重新扫描场景", self.on_scan)
		lay.addLayout(row(label(u"模拟代理 (Sim_*)", "section"), 1, self.btn_rename_sim, self.btn_rail_refresh, spacing=2))

		self.lst_sims = QtWidgets.QListWidget()
		self.lst_sims.setMinimumHeight(140)
		self.lst_sims.setMouseTracking(True)
		self.lst_sims.setItemDelegate(SimBlockDelegate(self.lst_sims))
		self.lst_sims.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
		self.lst_sims.setToolTip(u"单击在视口选中对应 Sim_* 代理，双击居中聚焦。")
		self.lst_sims.itemClicked.connect(self._on_sim_item_clicked)
		self.lst_sims.itemDoubleClicked.connect(self._on_sim_item_double_clicked)
		lay.addWidget(self.lst_sims, 1)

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
		return pane

	def _build_tab_binding(self):
		w, lay = page()
		mode_group = QtWidgets.QGroupBox(u"工作模式选择")
		mg_lay = QtWidgets.QVBoxLayout(mode_group)
		self.card_mode_a = ModeCard("standalone", u"模式 A · 独立 CA", u"渲染与模拟同写 USD · 另出 *_NonCloth.fbx")
		self.card_mode_b = ModeCard("simonly", u"模式 B · 仅模拟 CA + SKM", u"高模留 SKM · 面集分区不占 UV/材质槽")
		self.card_mode_a.clicked.connect(lambda: self._set_mode(False))
		self.card_mode_b.clicked.connect(lambda: self._set_mode(True))
		mg_lay.addLayout(row(self.card_mode_a, self.card_mode_b, spacing=10))

		self.chk_only_selected = QtWidgets.QCheckBox(u"仅扫描当前选中网格")
		self.chk_alias_maxdist = QtWidgets.QCheckBox(u"自动映射标准权重名 (SimMask → MaxDistance)")
		self.chk_alias_maxdist.setChecked(True)
		self.chk_only_selected.toggled.connect(lambda _: self.on_scan())
		self.chk_alias_maxdist.toggled.connect(lambda _: self.on_scan())
		mg_lay.addLayout(row(self.chk_only_selected, self.chk_alias_maxdist, 1, spacing=14))
		lay.addWidget(mode_group)

		# 模式 B 专用：渲染面集驱动绑定
		self.grp_skm_binding = QtWidgets.QGroupBox(u"渲染面集驱动绑定（模式 B）")
		b_lay = QtWidgets.QVBoxLayout(self.grp_skm_binding)

		self.btn_new_faceset = QtWidgets.QPushButton(u"由选中面新建面集")
		self.btn_new_faceset.setProperty("tone", "primary")
		self.btn_sel_faceset = QtWidgets.QPushButton(u"视口选中面集")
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

		self.cmb_face_set = QtWidgets.QComboBox()
		self.cmb_face_set.currentTextChanged.connect(self._show_binding)
		self.le_sim_targets = QtWidgets.QLineEdit()
		self.le_sim_targets.setPlaceholderText(u"模拟区块名，如 Cape 或 Front,Back；留空写入即纯蒙皮")
		self.le_sim_targets.textChanged.connect(lambda _: self.lbl_binding_state.setText(u"尚未写入 · 请点「写入绑定」或「设为纯蒙皮」"))
		b_lay.addLayout(row(label(u"当前面集"), (self.cmb_face_set, 1), label(u"目标"), (self.le_sim_targets, 2)))

		self.cmb_sim_target = QtWidgets.QComboBox()
		self.btn_add_target = QtWidgets.QPushButton(u"添加目标")
		self.btn_add_target.clicked.connect(self._on_append_target)
		self.btn_save_binding = QtWidgets.QPushButton(u"写入绑定")
		self.btn_save_binding.setProperty("tone", "primary")
		self.btn_save_binding.clicked.connect(lambda: self._on_update_binding(mode="save"))
		self.btn_static_binding = QtWidgets.QPushButton(u"设为纯蒙皮")
		self.btn_static_binding.clicked.connect(lambda: self._on_update_binding(mode="static"))
		self.btn_remove_binding = QtWidgets.QPushButton(u"取消绑定")
		self.btn_remove_binding.setToolTip(u"移除面集上的显式属性，恢复网格同名/父子默认规则。")
		self.btn_remove_binding.clicked.connect(lambda: self._on_update_binding(mode="remove"))
		b_lay.addLayout(row(self.cmb_sim_target, self.btn_add_target, 1, self.btn_save_binding, self.btn_static_binding, self.btn_remove_binding))

		self.lbl_binding_state = label(u"请先扫描场景或创建面集。")
		b_lay.addWidget(self.lbl_binding_state)
		lay.addWidget(self.grp_skm_binding)

		# 模式 A 专用：网格自动配对清单
		self.grp_standalone_pairs = QtWidgets.QGroupBox(u"网格区块自动配对清单（模式 A）")
		sa_lay = QtWidgets.QVBoxLayout(self.grp_standalone_pairs)
		sa_lay.addWidget(label(u"命名规范：Render_<区块> 自动匹配 Sim_<区块>（1:N 时代理命名为 Sim_<区块>__<子部位>）。", wrap=True))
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

	def _build_tab_weights(self):
		w, lay = page()
		sel_group = QtWidgets.QGroupBox(u"局部预置选区（Pin_* / Sel_* / Chaos_*）")
		s_lay = QtWidgets.QVBoxLayout(sel_group)
		s_lay.addWidget(label(u"用于把固定边（如 Pin_Waist）或局部点/面带入 UE WeightMap 笔刷下拉框一键隔离或填 0。", wrap=True))
		self.lst_selections = QtWidgets.QListWidget()
		self.lst_selections.setMinimumHeight(115)
		self.lst_selections.setAlternatingRowColors(True)
		self.lst_selections.itemClicked.connect(self._on_selection_set_clicked)
		s_lay.addWidget(self.lst_selections)
		self.btn_new_pin = QtWidgets.QPushButton(u"由选中点/面新建 Pin_* 选区")
		self.btn_new_pin.setProperty("tone", "primary")
		self.btn_del_pin = QtWidgets.QPushButton(u"删除选区")
		self.btn_new_pin.clicked.connect(self._on_create_pin_set)
		self.btn_del_pin.clicked.connect(self._on_delete_pin_set)
		s_lay.addLayout(row(self.btn_new_pin, self.btn_del_pin, 1))
		lay.addWidget(sel_group)

		w_group = QtWidgets.QGroupBox(u"Maya 顶点颜色权重（读取 R 通道 → UE WeightMap）")
		w_lay = QtWidgets.QVBoxLayout(w_group)
		w_lay.addWidget(label(u"推荐颜色层命名 MaxDistance（或保留 SimMask 自动映射）；黑(0)=固定不动，白(1)=最大自由摆动。", wrap=True))
		self.lst_color_sets = QtWidgets.QListWidget()
		self.lst_color_sets.setMinimumHeight(90)
		self.lst_color_sets.setAlternatingRowColors(True)
		w_lay.addWidget(self.lst_color_sets)

		self.btn_ensure_maxdist = QtWidgets.QPushButton(u"补齐 MaxDistance 层")
		self.btn_fill_zero = QtWidgets.QPushButton(u"选中点填 0 (固定)")
		self.btn_fill_one = QtWidgets.QPushButton(u"选中点填 1 (自由)")
		self.btn_paint_vcol = QtWidgets.QPushButton(u"打开顶点色笔刷")
		self.btn_paint_vcol.setProperty("tone", "primary")

		self.btn_ensure_maxdist.clicked.connect(self._on_ensure_max_distance)
		self.btn_fill_zero.clicked.connect(lambda: self._on_fill_weight(0.0))
		self.btn_fill_one.clicked.connect(lambda: self._on_fill_weight(1.0))
		self.btn_paint_vcol.clicked.connect(self._on_open_paint_vertex_color)
		w_lay.addLayout(grid([self.btn_ensure_maxdist, self.btn_paint_vcol, self.btn_fill_zero, self.btn_fill_one]))
		lay.addWidget(w_group)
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
		self.chk_export_fbx = QtWidgets.QCheckBox(u"同时导出带面集的 SKM FBX")
		self.chk_export_fbx.setChecked(True)
		self.chk_export_fbx.setToolTip(u"按项目命名导出带 ZionCloth_ 面集的 SKM FBX；若仅更新模拟权重，可取消勾选只导 USD。")
		self.chk_export_fbx.toggled.connect(lambda _: self._refresh_export_button())
		self.lbl_fbx_preview = label(u"FBX: SK_Hero_ClothPart.fbx", "count")
		fbx_l.addWidget(self.chk_export_fbx)
		fbx_l.addWidget(self.lbl_fbx_preview, 1)
		o_lay.addWidget(self.fbx_row_widget)

		self.lbl_export_summary = label(u"点击下方「重新扫描体检」查看场景区块、缝合对与面数摘要。", wrap=True)
		fold(o_lay, u"场景摘要与导出明细", self.lbl_export_summary)
		lay.addWidget(out_group)

		self.lbl_report_summary = label(u"导出前将自动核对拓扑、UV、蒙皮与区块绑定。", wrap=True)
		lay.addLayout(row(label(u"UE 5.8 规范体检", "section"), (self.lbl_report_summary, 1), spacing=14))
		self.tbl_report = CheckReport()
		lay.addWidget(self.tbl_report, 1)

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
		drawer = compact and self.btn_drawer.isChecked()
		for w in (self.logo, self.brand, self.mode_prompt, self.header_space):
			w.setVisible(not compact)
		self.btn_drawer.setVisible(compact)
		self.btn_drawer.setText(u"返回" if drawer else u"代理")
		self.btn_dock.setText("" if compact else u"停靠")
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
			self.btn_export.setText(u"一键导出 USD + SKM FBX" if self.chk_export_fbx.isChecked() else u"仅导出 OpenUSD (.usd / .usda)")
		else:
			self.btn_export.setText(u"一键导出 OpenUSD (.usd / .usda)")

	# ------------------------------------------------------------------
	# 扫描与状态刷新
	# ------------------------------------------------------------------

	def _safe_initial_scan(self):
		if not self._has_maya():
			return
		try:
			self.on_scan()
		except Exception as exc:
			self._set_status(u"初始化扫描跳过：%s" % exc, state="warn")

	def _set_status(self, text, state="ok"):
		self.lbl_status.setText(text)
		self.btn_scan_badge.setProperty("state", state)
		self.prog_health.setProperty("state", state)
		badge_text = {
			"ok": u"● 体检通过",
			"warn": u"● 存在告警",
			"err": u"● 存在错误",
		}.get(state, u"● 待扫描")
		self.btn_scan_badge.setText(badge_text)
		for w in (self.btn_scan_badge, self.prog_health):
			w.style().unpolish(w)
			w.style().polish(w)

	def on_scan(self):
		if not self._has_maya():
			self._set_status(u"当前为离线预览环境，无 Maya 场景可扫描。", state="warn")
			return
		mc = self._mc()
		try:
			scan = self.exp.scan_maya_cloth_scene(only_selected=self.chk_only_selected.isChecked(), skm_mode=self._skm_mode)
		except Exception as exc:
			self.txt_raw_log.setPlainText(u"[扫描失败]\n%s" % exc)
			self._set_status(u"扫描失败：%s" % exc, state="err")
			return

		self._scan_cache = scan
		scene_file = mc.file(q=True, sn=True) or ""
		ca_suggest, skm_suggest = self.exp.suggest_cloth_export_names(scan["render_entries"], scene_file)
		cur_root = self.le_root_name.text().strip()
		if not cur_root or cur_root in ("CA_Hero_ClothPart", self._suggested["ca"]):
			self.le_root_name.setText(ca_suggest)
		self._suggested = {"ca": ca_suggest, "skm": skm_suggest}
		self.lbl_fbx_preview.setText(u"FBX: %s.fbx" % skm_suggest)

		self._populate_sim_rail(scan)
		self._populate_weights_tab(scan)

		sim_data = None
		ren_data = None
		bindings = None
		faces = None
		issues = []
		raw_lines = [
			u"=== 扫描结果 (线性单位: %s | 精度: LOD0) ===" % scan["scene_unit"],
			u"模式: %s" % (u"模式 B（仅模拟 CA + SKM 面集）" if self._skm_mode else u"模式 A（独立 CA）"),
			u"渲染网格 (%d): %s" % (len(scan["render_entries"]), ", ".join(k for k, _ in scan["render_entries"]) or u"无"),
			u"模拟代理 (%d): %s" % (len(scan["sim_entries"]), ", ".join(k for k, _ in scan["sim_entries"]) or u"无"),
		]

		if scan["sim_entries"]:
			try:
				sim_data = self.exp._extract_maya_combined_mesh(
					scan["sim_entries"], "SimMesh", True,
					scan["selection_sets"], scan["weight_color_sets"],
					check_sim_skin=self._skm_mode
				)
			except Exception as exc:
				raw_lines.append(u"[模拟提取错误] %s" % exc)

		if self._skm_mode:
			self._populate_skm_binding_ui(scan)
			if scan["render_entries"] and scan["sim_entries"]:
				try:
					bindings, faces = self.exp._collect_skm_blocks(scan)
					self._update_face_set_table(scan, bindings, faces)
				except Exception as exc:
					raw_lines.append(u"[面集绑定冲突] %s" % exc)
					self._update_face_set_table(scan, None, None)
		else:
			self._populate_standalone_table(scan)
			if scan["render_entries"] and scan["sim_entries"]:
				try:
					ren_data = self.exp._extract_maya_combined_mesh(
						scan["render_entries"], "RenderMesh", False,
						scan["selection_sets"], scan["weight_color_sets"],
						scan["sim_group_by_parent"]
					)
				except Exception as exc:
					raw_lines.append(u"[渲染提取错误] %s" % exc)

		if sim_data and (ren_data or bindings is not None):
			issues = self.exp.validate_cloth_export_bundle(sim_data, ren_data, scene_unit=scan["scene_unit"], skm_bindings=bindings)
		elif scan["render_entries"] and scan["sim_entries"] and not sim_data:
			issues = []

		check_rows = self.exp.build_cloth_check_rows(
			scan, sim_data=sim_data, ren_data=ren_data, bindings=bindings, issues=issues, skm_mode=self._skm_mode
		)
		self.tbl_report.populate(check_rows)

		err_cnt = sum(1 for r in check_rows if r["status"] == "ERROR")
		warn_cnt = sum(1 for r in check_rows if r["status"] == "WARN")
		sew_cnt = sum(len(v) for v in getattr(sim_data, "sewings", {}).values()) if sim_data else 0
		self.lbl_export_summary.setText(
			u"CA 根名: %s  |  模拟区块: %d  |  缝合对: %d  |  选区: %d  |  权重层: %d" % (
				self.le_root_name.text().strip() or ca_suggest,
				len(scan["sim_entries"]),
				sew_cnt,
				len(scan["selection_sets"]),
				len(scan["weight_color_sets"]),
			)
		)
		for it in issues:
			raw_lines.append(str(it))
		self.txt_raw_log.setPlainText("\n".join(raw_lines))

		self.lbl_hud_stats.setText(
			u"代理 %d 块  ·  缝合 %d 对  ·  %d 错 / %d 警" % (len(scan["sim_entries"]), sew_cnt, err_cnt, warn_cnt)
		)
		if err_cnt:
			self.prog_health.setValue(35)
			self.lbl_report_summary.setText(u"发现 %d 项阻塞错误，请先按表格修复。" % err_cnt)
			self._set_status(u"体检未通过：%d 项错误，%d 项告警。" % (err_cnt, warn_cnt), state="err")
		elif warn_cnt:
			self.prog_health.setValue(80)
			self.lbl_report_summary.setText(u"无阻塞错误，有 %d 项告警可按需优化，当前可导出。" % warn_cnt)
			self._set_status(u"扫描完成：%d 项告警，可以直接导出。" % warn_cnt, state="warn")
		else:
			self.prog_health.setValue(100)
			self.lbl_report_summary.setText(u"全部体检通过，可直接导出 UE 5.8 OpenUSD。")
			self._set_status(u"体检全部通过：可一键导出。", state="ok")

	def _populate_sim_rail(self, scan):
		mc = self._mc()
		self.lst_sims.clear()
		for block_name, node in scan["sim_entries"]:
			faces = mc.polyEvaluate(node, f=True)
			uvs = mc.polyEvaluate(node, uv=True)
			skins = [h for h in (mc.listHistory(node, pdo=True) or []) if mc.nodeType(h) == "skinCluster"]
			item = QtWidgets.QListWidgetItem()
			item.setData(Qt.DisplayRole, u"Sim_%s" % block_name)
			item.setData(Qt.UserRole, u"%d 面 · UV %d · 蒙皮 %d" % (faces, uvs, len(skins)))
			item.setData(Qt.UserRole + 1, node)
			self.lst_sims.addItem(item)

	def _populate_weights_tab(self, scan):
		mc = self._mc()
		self.lst_selections.clear()
		for sname in scan["selection_sets"]:
			cnt = len(mc.ls(mc.sets(sname, query=True) or [], flatten=True) or [])
			it = QtWidgets.QListWidgetItem(u"%s  (%d 成员)" % (sname, cnt))
			it.setData(Qt.UserRole, sname)
			self.lst_selections.addItem(it)

		self.lst_color_sets.clear()
		for cname in scan["weight_color_sets"]:
			suffix = u"  →  自动映射为 MaxDistance" if (cname == "SimMask" and self.chk_alias_maxdist.isChecked()) else ""
			self.lst_color_sets.addItem(u"%s%s" % (cname, suffix))

	def _populate_skm_binding_ui(self, scan):
		self._available_targets = [key for key, _ in scan["sim_entries"]]
		self.cmb_sim_target.clear()
		self.cmb_sim_target.addItems(self._available_targets)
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

	def _populate_standalone_table(self, scan):
		self.tbl_standalone_pairs.setRowCount(0)
		sim_keys = {k for k, _ in scan["sim_entries"]}
		groups = scan.get("sim_group_by_parent") or {}
		for rkey, _ in scan["render_entries"]:
			r = self.tbl_standalone_pairs.rowCount()
			self.tbl_standalone_pairs.insertRow(r)
			if rkey in groups:
				sim_txt = ", ".join(u"Sim_%s" % x for x in groups[rkey])
				status = u"1:N 自动配对"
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
		if not self._has_maya():
			return
		mc = self._mc()
		sel = mc.ls(selection=True, type="transform", long=True) or []
		if not sel:
			self._set_status(u"请先在视口选中一个待命名的代理网格。", state="warn")
			return
		short = sel[0].rsplit("|", 1)[-1].rsplit(":", 1)[-1]
		default_name = short if short.lower().startswith("sim_") else ("Sim_" + short.replace("_Chaos", ""))
		text, ok = QtWidgets.QInputDialog.getText(self, u"规范模拟代理命名", u"输入新名称（须以 Sim_ 开头）：", text=default_name)
		if not ok or not text.strip():
			return
		new_name = text.strip()
		if not new_name.lower().startswith("sim_"):
			new_name = "Sim_" + new_name
		mc.undoInfo(openChunk=True, chunkName="ZionClothRenameSim")
		try:
			mc.rename(sel[0], new_name)
		finally:
			mc.undoInfo(closeChunk=True)
		self.on_scan()

	def _on_viewport_filter(self, mode):
		if not self._has_maya() or not self._scan_cache:
			return
		mc = self._mc()
		sim_nodes = [n for _, n in self._scan_cache.get("sim_entries", []) if mc.objExists(n)]
		ren_nodes = [n for _, n in self._scan_cache.get("render_entries", []) if mc.objExists(n)]
		for n in sim_nodes:
			mc.setAttr(n + ".visibility", mode in ("all", "sim"))
		for n in ren_nodes:
			mc.setAttr(n + ".visibility", mode in ("all", "render"))
		self._set_status(u"视口显示已切换为：%s" % {"all": u"全部", "sim": u"仅看代理", "render": u"仅看高模"}[mode])

	def _on_toggle_sim_wireframe(self, checked):
		if not self._has_maya() or not self._scan_cache:
			return
		mc = self._mc()
		for _, n in self._scan_cache.get("sim_entries", []):
			for shp in mc.listRelatives(n, shapes=True, noIntermediate=True, fullPath=True) or []:
				if mc.nodeType(shp) == "mesh":
					mc.setAttr(shp + ".overrideEnabled", 1 if checked else 0)
					mc.setAttr(shp + ".overrideShading", 0 if checked else 1)

	def _on_toggle_sim_vcolors(self, checked):
		if not self._has_maya() or not self._scan_cache:
			return
		mc = self._mc()
		for _, n in self._scan_cache.get("sim_entries", []):
			for shp in mc.listRelatives(n, shapes=True, noIntermediate=True, fullPath=True) or []:
				if mc.nodeType(shp) == "mesh":
					mc.setAttr(shp + ".displayColors", 1 if checked else 0)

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
		self.le_sim_targets.setText(", ".join(targets))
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

	def _on_append_target(self):
		cur = self.le_sim_targets.text()
		merged = self.exp._parse_sim_targets(cur + "," + self.cmb_sim_target.currentText())
		self.le_sim_targets.setText(", ".join(merged))
		self.le_sim_targets.setModified(True)

	def _on_update_binding(self, mode="save"):
		if not self._has_maya():
			return
		mc = self._mc()
		name = self.cmb_face_set.currentText()
		if not name:
			return
		if mode == "static":
			self.le_sim_targets.setText("")
			value = ""
		elif mode == "save":
			try:
				value = self.exp._binding_input(self.le_sim_targets.text(), self._available_targets)
			except ValueError as exc:
				self._set_status(u"未写入绑定：%s" % exc, state="err")
				return
		mc.undoInfo(openChunk=True, chunkName="ZionClothFaceBinding")
		try:
			if mode == "remove":
				if mc.attributeQuery("zionSimTargets", node=name, exists=True):
					mc.deleteAttr(name + ".zionSimTargets")
			else:
				if not mc.attributeQuery("zionSimTargets", node=name, exists=True):
					mc.addAttr(name, longName="zionSimTargets", dataType="string")
				mc.setAttr(name + ".zionSimTargets", value, type="string")
		finally:
			mc.undoInfo(closeChunk=True)
		self.le_sim_targets.setModified(False)
		self.on_scan()

	def _on_create_quick_face_set(self):
		if not self._has_maya():
			return
		text, ok = QtWidgets.QInputDialog.getText(self, u"新建渲染面集", u"面集名称（建议 Cloth_<部位>）：", text="Cloth_Part")
		if not ok or not text.strip():
			return
		try:
			created, cnt = self.exp.create_quick_render_face_set(text.strip())
			self.on_scan()
			idx = self.cmb_face_set.findText(created)
			if idx >= 0:
				self.cmb_face_set.setCurrentIndex(idx)
			self._set_status(u"已创建面集 %s（%d 个面），请选择目标并点「写入绑定」。" % (created, cnt))
		except Exception as exc:
			self._set_status(str(exc), state="err")

	def _on_select_current_face_set(self):
		name = self.cmb_face_set.currentText()
		if name and self._has_maya() and self._mc().objExists(name):
			self._mc().select(name, replace=True)
			self._set_status(u"已在视口选中面集：%s" % name)

	def _on_delete_current_face_set(self):
		name = self.cmb_face_set.currentText()
		if name and self._has_maya() and self._mc().objExists(name):
			self._mc().delete(name)
			self.on_scan()

	def _on_selection_set_clicked(self, item):
		sname = item.data(Qt.UserRole)
		if sname and self._has_maya() and self._mc().objExists(sname):
			self._mc().select(sname, replace=True)
			self._set_status(u"已在视口选中预置选区：%s" % sname)

	def _on_create_pin_set(self):
		if not self._has_maya():
			return
		text, ok = QtWidgets.QInputDialog.getText(self, u"新建预置选区", u"选区名称（Pin_ / Sel_ / Chaos_ 开头）：", text="Pin_Waist")
		if not ok or not text.strip():
			return
		try:
			created, cnt = self.exp.create_preset_selection_set(text.strip())
			self.on_scan()
			self._set_status(u"已创建预置选区 %s（%d 个成员）。" % (created, cnt))
		except Exception as exc:
			self._set_status(str(exc), state="err")

	def _on_delete_pin_set(self):
		item = self.lst_selections.currentItem()
		if not item or not self._has_maya():
			return
		sname = item.data(Qt.UserRole)
		if sname and self._mc().objExists(sname):
			self._mc().delete(sname)
			self.on_scan()

	def _on_ensure_max_distance(self):
		if not self._has_maya() or not self._scan_cache:
			return
		nodes = [n for _, n in self._scan_cache.get("sim_entries", [])]
		if not nodes:
			self._set_status(u"未找到模拟代理网格（Sim_*）。", state="warn")
			return
		created = self.exp.ensure_weight_color_set(nodes, color_set="MaxDistance", default_value=1.0)
		self.on_scan()
		self._set_status(u"已补齐并显示 MaxDistance 权重层（新建 %d 个）。" % len(created))

	def _on_fill_weight(self, val):
		if not self._has_maya():
			return
		try:
			cnt = self.exp.fill_selected_vertices_weight(val, color_set="MaxDistance")
			self.on_scan()
			self._set_status(u"已将 %d 个选中顶点的 MaxDistance 设为 %.1f。" % (cnt, val))
		except Exception as exc:
			self._set_status(str(exc), state="err")

	def _on_open_paint_vertex_color(self):
		if not self._has_maya():
			return
		try:
			import maya.mel as mel
			mel.eval("PaintVertexColorTool;")
		except Exception as exc:
			self._set_status(u"无法打开顶点色笔刷：%s" % exc, state="warn")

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
		if self._skm_mode and self.le_sim_targets.isModified():
			self._set_status(u"面集 %s 的修改尚未写入，请先点「写入绑定」或重新扫描。" % self.cmb_face_set.currentText(), state="warn")
			return
		out_file = self.le_usd_path.text().strip()
		if not out_file:
			self._on_browse_usd()
			out_file = self.le_usd_path.text().strip()
		if not out_file:
			return
		want_fbx = self._skm_mode and self.chk_export_fbx.isChecked()
		fbx_file = os.path.join(os.path.dirname(os.path.abspath(out_file)), self._suggested["skm"] + ".fbx") if want_fbx else ""
		if want_fbx and os.path.exists(fbx_file):
			if QtWidgets.QMessageBox.question(
				self, u"覆盖 SKM FBX", u"导出将同时覆盖已有文件 %s，是否继续？" % fbx_file
			) != QtWidgets.QMessageBox.Yes:
				return
		try:
			issues = self.exp.export_maya_cloth_to_usd(
				output_path=out_file,
				root_prim_name=self.le_root_name.text().strip() or self._suggested["ca"],
				only_selected=self.chk_only_selected.isChecked(),
				apply_standard_weight_aliases=self.chk_alias_maxdist.isChecked(),
				skm_mode=self._skm_mode,
				export_fbx=want_fbx,
				fbx_output_path=fbx_file or None
			)
			msg = [u"[导出成功] %s" % out_file]
			if want_fbx:
				msg.append(u"[导出成功] %s" % fbx_file)
			for w in issues:
				msg.append(str(w))
			self.txt_raw_log.setPlainText("\n".join(msg))
			self._set_status(u"导出完成：%s" % os.path.basename(out_file), state="warn" if issues else "ok")
		except Exception as exc:
			self.txt_raw_log.setPlainText(u"[导出失败]\n%s" % exc)
			self._set_status(u"导出失败：%s" % exc, state="err")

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

	def closeEvent(self, event):
		global _WINDOW_INSTANCE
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
