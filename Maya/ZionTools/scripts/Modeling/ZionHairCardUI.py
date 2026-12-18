# -*- coding: utf-8 -*-
"""发片面板共用控件。仅依赖 Qt，不改 Maya 的全局样式。"""
from pathlib import Path

try:
	from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
	from PySide2 import QtCore, QtGui, QtWidgets

Qt = QtCore.Qt
ACCENT = "#70d7c1"
MUTED = "#9daab8"
TEXT = "#e4eaf0"

STYLE = """
QWidget { color: #e0e6ed; font-size: 13px; }
QDialog, QWidget#hairRoot, QWidget#hairBody, QWidget#hairPage, QScrollArea, QTabWidget::pane { background: #20242b; }
QFrame#hairHeader, QFrame#hairFooter { background: #272c34; }
QFrame#hairHeader { border-bottom: 1px solid #383e48; }
QFrame#hairFooter { border-top: 1px solid #383e48; }
QFrame#hairRail { background: #262b33; border: 1px solid #353d48; border-radius: 7px; }
QLabel { background: transparent; border: none; }
QLabel[kind="brand"] { font-size: 16px; font-weight: bold; color: #eff5f8; }
QLabel[kind="hint"] { color: #a7b4c3; font-size: 12px; }
QLabel[kind="section"] { color: #edf2f8; font-weight: bold; font-size: 14px; }
QLabel[kind="count"] { color: #8edccb; font-size: 12px; }
QLabel[kind="warn"] { color: #ffcb81; }
QLabel:disabled, QCheckBox:disabled, QRadioButton:disabled { color: #83909e; }
QGroupBox { background: #282e37; border: 1px solid #38414c; border-radius: 7px;
            font-size: 14px; font-weight: bold; color: #ecf2f7; padding: 31px 3px 3px 3px; margin-top: 0px; }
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
QPushButton[tone="sync"] { color: #ffcb81; background: #40372d; border-color: #705638; font-size: 12px; }
QPushButton[tone="sync"]:checked { color: #8fe2ce; background: #203f3b; border-color: #37665e; }
QPushButton[tone="sync"]:hover { border-color: #79aca5; }
QPushButton[tone="icon"] { min-height: 16px; padding: 4px; background: transparent; border-color: transparent; }
QPushButton[tone="icon"]:hover { background: #414b59; }
QPushButton[tone="create"] { min-height: 102px; padding: 0; }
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
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("@icons/ZionHairUp.svg"); width: 10px; height: 10px; }
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {
    border: none; width: 15px; background: transparent; }
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {
    background: #3d4c57; }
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
QTabBar#hairSubTabs::tab { min-height: 31px; background: #2a3039; border: none; font-size: 12px;
                           font-weight: normal; color: #b7c4d4; border-right: 1px solid #20242b; }
QTabBar#hairSubTabs::tab:selected { background: #414d5e; color: #ffffff; font-weight: bold; }
QTabBar#hairSubTabs::tab:hover { background: #394552; }
QListWidget, QTableWidget { background: #1e232b; alternate-background-color: #262c35; border: 1px solid #3a4350;
                             border-radius: 5px; outline: none; gridline-color: #39414c; selection-color: #e3fffa;
                             selection-background-color: #2b504e; }
QHeaderView { background: #272d36; }
QHeaderView::section, QTableCornerButton::section { background: #343c48; color: #c2ccda;
                                                  padding: 5px 3px; border: 0; border-right: 1px solid #252a32; }
QTableWidget::item { padding: 3px; }
QProgressBar { background: #414955; border: none; border-radius: 3px; max-height: 6px; }
QProgressBar::chunk { background: #65cdb5; border-radius: 3px; }
QProgressBar[over="true"]::chunk { background: #f0b367; }
QSlider::groove:horizontal { background: #414b59; border-radius: 2px; height: 4px; }
QSlider::sub-page:horizontal { background: #59bca8; border-radius: 2px; }
QSlider::handle:horizontal { width: 12px; margin: -4px 0px; background: #92e1cf; border-radius: 6px; }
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
	# Qt 的箭头、勾选框、下拉列表仍使用原生控件配色，保持这些细节在深色底上可读。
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
	widget.setObjectName("hairPage")
	layout = QtWidgets.QVBoxLayout(widget)
	layout.setContentsMargins(0, 10, 2, 2)
	layout.setSpacing(10)
	return widget, layout


def scroll(widget):
	if not widget.objectName():
		widget.setObjectName("hairPage")
	area = QtWidgets.QScrollArea()
	area.setWidgetResizable(True)
	area.setFrameShape(QtWidgets.QFrame.NoFrame)
	area.setWidget(widget)
	return area


def with_actions(page_widget, *buttons):
	"""让应用和导出操作留在滚动区之外。"""
	widget = QtWidgets.QWidget()
	widget.setObjectName("hairBody")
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
		return QtCore.QSize(width, 32 if self.objectName() else 40)

	minimumTabSizeHint = tabSizeHint


class Tabs(QtWidgets.QTabWidget):
	def __init__(self, secondary=False):
		super().__init__()
		bar = _TabBar()
		if secondary:
			bar.setObjectName("hairSubTabs")
		bar.setExpanding(True)
		bar.setUsesScrollButtons(False)
		self.setTabBar(bar)
		self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Expanding)

	def resizeEvent(self, event):
		super().resizeEvent(event)
		self.tabBar().setFixedWidth(self.width())


class AdaptiveRow(QtWidgets.QWidget):
	"""工作区变窄时把并列控件排为上下两行。"""
	def __init__(self, left, right, width=590, stretches=(1, 1)):
		super().__init__()
		self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
		self.threshold = width
		self.box = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.TopToBottom, self)
		self.box.setContentsMargins(0, 0, 0, 0)
		self.box.setSpacing(8)
		for item, stretch in zip((left, right), stretches):
			if isinstance(item, QtWidgets.QLayout):
				self.box.addLayout(item, stretch)
			else:
				self.box.addWidget(item, stretch)

	def resizeEvent(self, event):
		super().resizeEvent(event)
		self.box.setDirection(QtWidgets.QBoxLayout.LeftToRight if self.width() >= self.threshold else QtWidgets.QBoxLayout.TopToBottom)


class ActionGrid(QtWidgets.QWidget):
	"""成对的字段和操作在窄栏中按原顺序换行。"""
	def __init__(self, items, wide=4, narrow=2, threshold=575):
		super().__init__()
		self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
		self.items = items
		self.wide, self.narrow = wide, narrow
		self.threshold = threshold
		self.grid = QtWidgets.QGridLayout(self)
		self.grid.setContentsMargins(0, 0, 0, 0)
		self.grid.setSpacing(6)
		self.columns = 0
		self._arrange(narrow)

	def _arrange(self, cols):
		if cols == self.columns:
			return
		self.columns = cols
		while self.grid.count():
			self.grid.takeAt(0)
		for c in range(self.wide):
			self.grid.setColumnStretch(c, int(c < cols))
		for i, w in enumerate(self.items):
			self.grid.addWidget(w, i//cols, i%cols)
		self.updateGeometry()

	def resizeEvent(self, event):
		super().resizeEvent(event)
		self._arrange(self.wide if self.width() >= self.threshold else self.narrow)


class CheckReport(QtWidgets.QTableWidget):
	"""窄栏内将实测、规范与建议按行排列，避免来回拖动表格查看结果。"""
	def __init__(self):
		super().__init__(0, 5)
		self.setHorizontalHeaderLabels(["状态", "检查项", "实测", "规范", "修复建议"])
		self.verticalHeader().hide()
		self.horizontalHeader().setStretchLastSection(True)
		self.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
		self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
		self.setAlternatingRowColors(True)
		self.setMinimumHeight(125)
		self.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
		self.empty = label("尚无检查结果", wrap=True)
		self.empty.setParent(self.viewport())
		self.empty.setAlignment(Qt.AlignCenter)
		self._compact = None

	def resizeEvent(self, event):
		super().resizeEvent(event)
		self.reflow()

	def reflow(self):
		width = self.viewport().width()
		compact = width < 620
		self.empty.setGeometry(self.viewport().rect())
		self.empty.setVisible(not self.rowCount())
		if self._compact != compact:
			self._compact = compact
			self.setColumnHidden(3, compact)
			self.setColumnHidden(4, compact)
			self.horizontalHeaderItem(2).setText("实测 / 规范 / 建议" if compact else "实测")
		columns = (50, min(125, width // 4)) if compact else (52, 123, 127, 138)
		for col, size in enumerate(columns):
			self.setColumnWidth(col, size)
		for r in range(self.rowCount()):
			actual = self.item(r, 2)
			if not actual or not self.item(r, 4):
				continue
			text = actual.data(Qt.UserRole)
			if compact:
				text += "\n规范  " + self.item(r, 3).text() + "\n建议  " + self.item(r, 4).text()
			if actual.text() != text:
				actual.setText(text)
		self.resizeRowsToContents()


class WheelGuard(QtCore.QObject):
	"""在滚动区内，只有主动聚焦的数值框和下拉框响应滚轮。"""
	def eventFilter(self, obj, event):
		if event.type() == QtCore.QEvent.Wheel and not obj.hasFocus():
			event.ignore()
			return True
		return super().eventFilter(obj, event)


def icon(name, color=MUTED, size=16):
	"""用 24 单位的矢量路径生成本地高 DPI 图标。"""
	pix = QtGui.QPixmap(size * 2, size * 2)
	pix.setDevicePixelRatio(2.)
	pix.fill(Qt.transparent)
	p = QtGui.QPainter(pix)
	p.setRenderHint(QtGui.QPainter.Antialiasing)
	p.scale(size / 24., size / 24.)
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
		if name == "hair":
			for x in (0, 4, 8):
				path((2+x, 21), (11+x, 16, 1+x, 8, 14+x, 3))
		elif name == "place":
			path((3, 19), (3, 12, 5, 7, 11, 6))
			path((6, 21), (7, 17, 15, 21, 18, 15))
			path((8, 15), (9, 11), (18, 2), (21, 5), (12, 14), (8, 15))
			path((16, 4), (19, 7))
		elif name == "curve":
			path((3, 19), (10, 19, 12, 5, 21, 5))
			p.setBrush(QtGui.QColor("#2b333d"))
			for x, y in ((3, 19), (12, 12), (21, 5)):
				p.drawEllipse(QtCore.QPointF(x, y), 1.8, 1.8)
		elif name == "mesh":
			path((2, 18), (9, 15), (12, 4), (22, 6), (18, 17), (12, 21), (2, 18))
			path((9, 15), (18, 17))
			path((7, 19), (13.5, 16), (17, 5))
			path((11, 9), (20, 11))
		elif name == "layers":
			path((2, 8), (12, 3), (22, 8), (12, 13), (2, 8))
			for y in (12, 16):
				path((2, y), (12, y+5), (22, y))
		elif name == "more":
			p.setBrush(QtGui.QColor(color))
			for x in (5,12,19):
				p.drawEllipse(QtCore.QPointF(x,12),1.3,1.3)
		elif name == "radial":
			for a in range(8):
				p.drawArc(QtCore.QRectF(3,3,18,18), (a*45+6)*16, 33*16)
			p.setBrush(QtGui.QColor(color))
			p.drawEllipse(QtCore.QPointF(12,12), 3, 3)
		elif name == "dock":
			p.drawRoundedRect(QtCore.QRectF(3, 4, 18, 16), 2, 2)
			path((14, 4), (14, 20))
		elif name == "copy":
			p.drawRoundedRect(QtCore.QRectF(8, 8, 12, 12), 2, 2)
			path((4, 16), (4, 4), (16, 4))
		elif name in ("add", "minus"):
			path((5, 12), (19, 12))
			if name == "add":
				path((12, 5), (12, 19))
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


class CreateButton(QtWidgets.QPushButton):
	"""保留按钮的键盘及无障碍语义，并显示输入类型示意图。"""
	def __init__(self, name, title, subtitle, color):
		super().__init__(title)
		self.setAccessibleDescription(subtitle)
		self.art = icon(name, color, 32)
		self.caption = subtitle
		self.setProperty("tone", "create")
		self.setFixedHeight(104)
		self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
		self.setCursor(Qt.PointingHandCursor)

	def paintEvent(self, event):
		p = QtGui.QPainter(self)
		p.setRenderHint(QtGui.QPainter.Antialiasing)
		rect = self.rect().adjusted(1, 1, -1, -1)
		hover = self.underMouse() or self.hasFocus()
		p.setPen(QtGui.QColor(ACCENT if hover else "#475260"))
		p.setBrush(QtGui.QColor("#24423f" if self.isDown() else "#33434b" if hover else "#2d3540"))
		p.drawRoundedRect(rect, 7, 7)
		self.art.paint(p, (self.width()-32)//2, 13, 32, 32)
		font = p.font()
		for y, text, size, color in ((51, self.text(), 14, TEXT), (74, self.caption, 11, "#b0becc")):
			font.setPixelSize(size)
			font.setBold(y == 51)
			p.setFont(font)
			p.setPen(QtGui.QColor(color))
			p.drawText(3, y, self.width()-6, 20, Qt.AlignCenter, text)


class LayerDelegate(QtWidgets.QStyledItemDelegate):
	def sizeHint(self, option, index):
		return QtCore.QSize(150, 53)

	def paint(self, p, option, index):
		p.save()
		rect = option.rect.adjusted(4, 3, -4, -1)
		selected = bool(option.state & QtWidgets.QStyle.State_Selected)
		p.setRenderHint(QtGui.QPainter.Antialiasing)
		if selected or option.state & QtWidgets.QStyle.State_MouseOver:
			p.setPen(Qt.NoPen)
			p.setBrush(QtGui.QColor("#284943" if selected else "#303a46"))
			p.drawRoundedRect(rect, 4, 4)
		if selected:
			p.fillRect(rect.left(), rect.top()+6, 3, rect.height()-12, QtGui.QColor(ACCENT))
		font = option.font
		for y, role, size, color in ((4, Qt.DisplayRole, 13, "#adf2e1" if selected else TEXT),
								(24, Qt.UserRole, 11, "#a8c6c2" if selected else MUTED)):
			font.setPixelSize(size)
			font.setBold(y == 4)
			p.setFont(font)
			p.setPen(QtGui.QColor(color))
			text = p.fontMetrics().elidedText(str(index.data(role) or ""), Qt.ElideRight, rect.width()-24)
			p.drawText(rect.x()+12, rect.y()+y, rect.width()-24, 20, Qt.AlignVCenter | Qt.AlignLeft, text)
		p.restore()



class HairRadialMenu(QtWidgets.QWidget):
	"""仅在唤起时接收鼠标。工具栏点击选取，热键按住划向目标并松开。"""
	chosen = QtCore.Signal(str)

	def __init__(self, pages, parent):
		super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
		self.setAttribute(Qt.WA_TranslucentBackground)
		self.setMouseTracking(True)
		self.setFocusPolicy(Qt.StrongFocus)
		self.setFixedSize(364, 364)
		self.pages = pages
		self.page = 0
		self.hovered = -1
		self.held = False

	def popup(self, held=False):
		if self.isVisible():
			return
		self.page, self.hovered, self.held = 0, -1, held
		cursor = QtGui.QCursor.pos()
		screen = QtGui.QGuiApplication.screenAt(cursor) or QtGui.QGuiApplication.primaryScreen()
		bounds = screen.availableGeometry()
		self.move(max(bounds.left(), min(cursor.x()-182, bounds.right()-363)),
				  max(bounds.top(), min(cursor.y()-182, bounds.bottom()-363)))
		self.show()
		self.setFocus()
		self.update()

	@staticmethod
	def _pos(event):
		return event.position().toPoint() if hasattr(event,"position") else event.pos()

	def _hit(self, pos):
		import math
		x, y = pos.x()-182, pos.y()-182
		if x*x+y*y < 56**2:
			return -1
		return int((math.degrees(math.atan2(x, -y)) + 22.5) % 360 // 45)

	def mouseMoveEvent(self, event):
		self.hovered = self._hit(self._pos(event))
		self.update()

	def _choose(self, index):
		self.hide()
		if index >= 0:
			self.chosen.emit(self.pages[self.page][1][index][1])

	def _next(self):
		self.page = (self.page+1) % len(self.pages)
		self.update()

	def mousePressEvent(self, event):
		if event.button() == Qt.RightButton or not self.rect().contains(self._pos(event)):
			self.hide()

	def mouseReleaseEvent(self, event):
		if event.button() != Qt.LeftButton or not self.isVisible():
			return
		index = self._hit(self._pos(event))
		if index < 0:
			self._next()
		else:
			self._choose(index)

	def wheelEvent(self, event):
		self._next()
		event.accept()

	def keyPressEvent(self, event):
		if event.key() == Qt.Key_Escape:
			self.hide()
		elif event.key() in (Qt.Key_Tab, Qt.Key_Space):
			self._next()
		elif Qt.Key_1 <= event.key() <= Qt.Key_8:
			self._choose(event.key()-Qt.Key_1)
		event.accept()

	def keyReleaseEvent(self, event):
		if (self.held and self.isVisible() and not event.isAutoRepeat() and
				event.key() not in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_Tab, Qt.Key_Space)):
			self._choose(self.hovered)
		event.accept()

	def paintEvent(self, event):
		import math
		p = QtGui.QPainter(self)
		p.setRenderHint(QtGui.QPainter.Antialiasing)
		p.translate(182,182)
		title, entries = self.pages[self.page]
		p.setPen(Qt.NoPen)
		p.setBrush(QtGui.QColor(18,23,30,245))
		p.drawEllipse(QtCore.QPointF(),179,179)
		font = p.font()
		for i,(label,_) in enumerate(entries):
			active = self.hovered == i
			p.setPen(Qt.NoPen)
			p.setBrush(QtGui.QColor("#71dac4" if active else "#303945"))
			p.drawPie(QtCore.QRectF(-173,-173,346,346), (68-i*45)*16, 44*16)
			r = math.radians(i*45)
			x,y = math.sin(r)*118,-math.cos(r)*118
			font.setBold(active)
			p.setFont(font)
			p.setPen(QtGui.QColor("#13322e" if active else TEXT))
			p.drawText(QtCore.QRectF(x-49,y-10,98,24),Qt.AlignCenter,label)
			p.setPen(QtGui.QColor("#27594e" if active else MUTED))
			p.drawText(QtCore.QRectF(x-14,y-30,28,20),Qt.AlignCenter,str(i+1))
		p.setPen(Qt.NoPen)
		p.setBrush(QtGui.QColor("#171e26"))
		p.drawEllipse(QtCore.QPointF(),58,58)
		p.setPen(QtGui.QColor(ACCENT))
		p.drawText(QtCore.QRectF(-55,-24,110,24),Qt.AlignCenter,title)
		p.setPen(QtGui.QColor(MUTED))
		p.drawText(QtCore.QRectF(-55,1,110,22),Qt.AlignCenter,"滚轮换页")
		p.end()


class HairGuide(QtWidgets.QDialog):
	"""离线手册按二级标题分章，正文和截图均从安装目录读取。"""
	def __init__(self, parent):
		super().__init__(parent)
		self.setWindowTitle("Zion 发片工具  ·  使用手册")
		self.resize(940, 760)
		self.setMinimumSize(610, 410)
		self.folder = Path(__file__).resolve().parents[2] / "docs"
		manual = (self.folder / "ZionHairCardGuide.md").read_text(encoding="utf-8")
		self.chapters = {}
		for part in manual.split("\n## ")[1:]:
			title = part.splitlines()[0]
			self.chapters[title.split()[0]] = (title, "## " + part)
		outer = QtWidgets.QHBoxLayout(self)
		nav = QtWidgets.QVBoxLayout()
		nav.addWidget(label("发片工具手册", "section"))
		self.search = QtWidgets.QLineEdit()
		self.search.setPlaceholderText("搜索功能或快捷键")
		self.search.setClearButtonEnabled(True)
		nav.addWidget(self.search)
		self.toc = QtWidgets.QListWidget()
		self.toc.setFixedWidth(201)
		self.toc.setStyleSheet("QListWidget::item {padding: 8px 4px;}")
		nav.addWidget(self.toc)
		nav.addWidget(label("点图片查看原尺寸", "hint"))
		outer.addLayout(nav)
		self.reader = QtWidgets.QTextBrowser()
		self.reader.setOpenLinks(False)
		self.reader.setStyleSheet("QTextBrowser {background:#20242b; border:0; font-size:14px; selection-background-color:#277465;}")
		self.reader.document().setDocumentMargin(14)
		self.reader.document().setBaseUrl(QtCore.QUrl.fromLocalFile(str(self.folder) + "/"))
		self.reader.anchorClicked.connect(self._open_picture)
		outer.addWidget(self.reader,1)
		self.toc.currentItemChanged.connect(self._read)
		self.search.textChanged.connect(self._filter)
		self._filter("")

	def _open_picture(self, url):
		if url.isLocalFile():
			path = Path(url.toLocalFile()).resolve()
			if path.parent == self.folder / "haircard" and path.suffix == ".png":
				QtGui.QDesktopServices.openUrl(url)

	def _filter(self, text):
		self.toc.clear()
		for key,(title,source) in self.chapters.items():
			if text.strip().casefold() in source.casefold():
				item = QtWidgets.QListWidgetItem(title)
				item.setData(Qt.UserRole,key)
				self.toc.addItem(item)
		if self.toc.count():
			self.toc.setCurrentRow(0)
		else:
			self.reader.setPlainText("未找到匹配内容。试试「补片」「封口」或「UV」。")

	def _read(self, item, previous=None):
		if item is None:
			return
		import re
		source = self.chapters[item.data(Qt.UserRole)][1]
		# 图片与飞书版共用一套资源，窄窗口下缩小到正文宽度。
		def picture(match):
			title, path = match.groups()
			return "[![" + title + "](" + path + ")](" + path + ")\n\n*" + title + "*"
		source = re.sub(r"!\[([^\]]+)\]\((haircard/[a-z-]+\.png)\)", picture, source)
		if hasattr(self.reader, "setMarkdown"):
			self.reader.setMarkdown(source)
			block = self.reader.document().begin()
			while block.isValid():
				fmt = block.blockFormat()
				if fmt.headingLevel():
					fmt.setTopMargin(12 if block.blockNumber() else 0)
					fmt.setBottomMargin(8)
				else:
					fmt.setBottomMargin(6)
				QtGui.QTextCursor(block).setBlockFormat(fmt)
				block = block.next()
		else:
			self.reader.setPlainText(source)
		self._fit_images()
		key = self.search.text().strip()
		if key:
			self.reader.find(key)
		else:
			self.reader.verticalScrollBar().setValue(0)

	def _fit_images(self):
		doc = self.reader.document()
		block = doc.begin()
		edits = []
		while block.isValid():
			it = block.begin()
			while not it.atEnd():
				fragment = it.fragment()
				fmt = fragment.charFormat()
				if fmt.isImageFormat():
					image = fmt.toImageFormat()
					url = doc.baseUrl().resolved(QtCore.QUrl(image.name()))
					size = QtGui.QImageReader(url.toLocalFile()).size()
					if size.isValid():
						width = min(size.width(),max(180,self.reader.viewport().width()-44))
						image.setWidth(width)
						image.setHeight(width * size.height() / size.width())
						image.setAnchor(True)
						image.setAnchorHref(url.toString())
						edits.append((fragment.position(),image))
				it += 1
			block = block.next()
		cursor = QtGui.QTextCursor(doc)
		for position,fmt in edits:
			cursor.setPosition(position)
			cursor.movePosition(QtGui.QTextCursor.NextCharacter, QtGui.QTextCursor.KeepAnchor)
			cursor.setCharFormat(fmt)

	def resizeEvent(self,event):
		super().resizeEvent(event)
		self._fit_images()

	def open_chapter(self, key):
		self.search.clear()
		for row in range(self.toc.count()):
			if self.toc.item(row).data(Qt.UserRole) == key:
				self.toc.setCurrentRow(row)
				break
		self.show()
		self._fit_images()
		self.reader.verticalScrollBar().setValue(0)
		self.raise_()
		self.activateWindow()
