# -*- coding: utf-8 -*-
"""Read the unchanged HH catalog when its supplied native binary is incompatible.

No native binary, original tool, shortcut or category is rewritten. Maya 2022
continues to use the native panel; this is a Python/Qt compatibility adapter.
"""
from contextlib import closing
import json
from pathlib import Path
import runpy
import sqlite3
import stat
import sys
import traceback
from functools import partial
from maya import cmds, mel, OpenMayaUI
from Zion_Qt import (QtCore, QtGui, QtWidgets, wrapInstance, isValid,
                     QShortcut, menu_exec, mouse_pos, mouse_global_pos)

_panel = None
ICONS = Path(__file__).resolve().parents[1]/'icons'
DEFAULT_PANEL_SIZE = (830, 440)
_RESIZE_MARGIN = 8


class _ResizeGrip(QtWidgets.QSizeGrip):
    """深色无边框面板右下角可见缩放手柄，避免样式表吞掉 Qt 原生斜纹。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._hovered = False
        self.setAttribute(QtCore.Qt.WA_Hover, True)
        self.setCursor(QtCore.Qt.SizeFDiagCursor)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        if not painter.isActive():
            return
        try:
            pen = QtGui.QPen(QtGui.QColor('#CFCFCF' if self._hovered else '#8C8C8C'), 1.3)
            painter.setPen(pen)
            w, h = self.width(), self.height()
            for offset in (3, 7, 11):
                painter.drawLine(w - offset, h - 1, w - 1, h - offset)
        finally:
            painter.end()


class _HeaderDrag(QtCore.QObject):
    """无边框面板交互：四边与四角拖拽缩放，顶部标题区拖拽移动。"""
    def __init__(self, panel, frame):
        super().__init__(panel)
        self.panel, self.frame = panel, frame
        self.offset = None
        self.edges = ''
        self.press_global = None
        self.press_geo = None

    def _hit_edges(self, point):
        rect = self.frame.rect()
        edges = ''
        if point.y() <= _RESIZE_MARGIN:
            edges += 'T'
        elif point.y() >= rect.height() - _RESIZE_MARGIN:
            edges += 'B'
        if point.x() <= _RESIZE_MARGIN:
            edges += 'L'
        elif point.x() >= rect.width() - _RESIZE_MARGIN:
            edges += 'R'
        return edges

    @staticmethod
    def _cursor_for(edges):
        if edges in ('TL', 'BR'):
            return QtCore.Qt.SizeFDiagCursor
        if edges in ('TR', 'BL'):
            return QtCore.Qt.SizeBDiagCursor
        if edges in ('L', 'R'):
            return QtCore.Qt.SizeHorCursor
        if edges in ('T', 'B'):
            return QtCore.Qt.SizeVerCursor
        return None

    def _update_cursor(self, point):
        cursor = self._cursor_for(self._hit_edges(point))
        if cursor is not None:
            self.frame.setCursor(cursor)
        else:
            self.frame.unsetCursor()

    def _apply_resize(self, global_pos):
        delta = global_pos - self.press_global
        geo = QtCore.QRect(self.press_geo)
        min_w, min_h = self.panel.minimumWidth(), self.panel.minimumHeight()
        if 'R' in self.edges:
            geo.setRight(max(geo.left() + min_w - 1, self.press_geo.right() + delta.x()))
        if 'B' in self.edges:
            geo.setBottom(max(geo.top() + min_h - 1, self.press_geo.bottom() + delta.y()))
        if 'L' in self.edges:
            geo.setLeft(min(geo.right() - min_w + 1, self.press_geo.left() + delta.x()))
        if 'T' in self.edges:
            geo.setTop(min(geo.bottom() - min_h + 1, self.press_geo.top() + delta.y()))
        self.panel.setGeometry(geo)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QtCore.QEvent.HoverMove and not self.edges and self.offset is None:
            point = mouse_pos(event) if watched is self.frame else watched.mapTo(self.frame, mouse_pos(event))
            self._update_cursor(point)
            return False
        if kind == QtCore.QEvent.HoverLeave and not self.edges and self.offset is None:
            self.frame.unsetCursor()
            return False
        if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
            point = watched.mapTo(self.frame, mouse_pos(event))
            edges = self._hit_edges(point)
            if edges:
                self.edges = edges
                self.press_global = mouse_global_pos(event)
                self.press_geo = QtCore.QRect(self.panel.geometry())
                return True
            if point.y() < 76:
                self.offset = mouse_global_pos(event) - self.panel.pos()
                return True
        elif kind == QtCore.QEvent.MouseMove:
            if self.edges and (event.buttons() & QtCore.Qt.LeftButton):
                self._apply_resize(mouse_global_pos(event))
                return True
            if self.offset is not None and (event.buttons() & QtCore.Qt.LeftButton):
                self.panel.move(mouse_global_pos(event) - self.offset)
                return True
            if watched is self.frame:
                self._update_cursor(mouse_pos(event))
        elif kind == QtCore.QEvent.MouseButtonRelease and (self.edges or self.offset is not None):
            self.edges = ''
            self.press_global = None
            self.press_geo = None
            self.offset = None
            return True
        return False


def remove_outer_frame(panel):
    """Also retrofit an existing 1.2.2 window without replacing its contents."""
    position, visible = panel.pos(), panel.isVisible()
    if not (panel.windowFlags() & QtCore.Qt.FramelessWindowHint):
        panel.setWindowFlags(QtCore.Qt.Window|QtCore.Qt.FramelessWindowHint)
        panel.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        panel.move(position)
        if visible:panel.show()
    panel.menuBar().hide()
    panel.centralWidget().layout().setContentsMargins(4, 4, 4, 4)
    frame = panel.findChild(QtWidgets.QFrame, 'mainFrame')
    header = frame.layout().itemAt(0).layout()
    if panel.findChild(QtWidgets.QToolButton, 'ZionHeaderSettings') is None:
        settings = QtWidgets.QToolButton(frame)
        settings.setObjectName('ZionHeaderSettings')
        settings.setToolTip('设置 / 刷新清单 / 工具库')
        settings.setFixedSize(24, 24)
        settings.setIcon(QtGui.QIcon(str(ICONS/'ZionSettings.svg')))
        settings.setIconSize(QtCore.QSize(18, 18))
        settings.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        settings.setMenu(panel.findChild(QtWidgets.QMenu, 'menu_settings'))
        header.addWidget(settings)
        close = QtWidgets.QToolButton(frame)
        close.setObjectName('ZionHeaderClose')
        close.setToolTip('关闭面板')
        close.setFixedSize(24, 24)
        close.setIcon(QtGui.QIcon(str(ICONS/'ZionClose.svg')))
        close.setIconSize(QtCore.QSize(18, 18))
        close.clicked.connect(panel.close)
        header.addWidget(close)
        status = panel.findChild(QtWidgets.QLabel, 'ZionFooterStatus') or getattr(panel, 'status', None)
        if status is not None:
            frame.layout().removeWidget(status)
            footer = QtWidgets.QHBoxLayout()
            footer.addWidget(status, 1)
            grip = _ResizeGrip(frame)
            grip.setObjectName('ZionSizeGrip')
            grip.setFixedSize(14, 14)
            footer.addWidget(grip, 0, QtCore.Qt.AlignRight|QtCore.Qt.AlignBottom)
            frame.layout().addLayout(footer)
    existing_grip = panel.findChild(QtWidgets.QSizeGrip, 'ZionSizeGrip')
    if existing_grip is not None and not isinstance(existing_grip, _ResizeGrip):
        grip = _ResizeGrip(frame)
        grip.setObjectName('ZionSizeGrip')
        grip.setFixedSize(14, 14)
        existing_grip.parentWidget().layout().replaceWidget(existing_grip, grip)
        existing_grip.deleteLater()
    frame.setAttribute(QtCore.Qt.WA_Hover, True)
    frame.setMouseTracking(True)
    old_drag = getattr(panel, '_zion_header_drag', None)
    if not isinstance(old_drag, _HeaderDrag) or not hasattr(old_drag, '_apply_resize'):
        if old_drag is not None:
            frame.removeEventFilter(old_drag)
            for label in frame.findChildren(QtWidgets.QLabel):
                label.removeEventFilter(old_drag)
        drag = _HeaderDrag(panel, frame)
        frame.installEventFilter(drag)
        for label in frame.findChildren(QtWidgets.QLabel):
            if label.mapTo(frame, QtCore.QPoint()).y() < 76:
                label.installEventFilter(drag)
        panel._zion_header_drag = drag


class CatalogPanel(QtWidgets.QMainWindow):
    def __init__(self, root, parent=None):
        super().__init__(parent, QtCore.Qt.Window|QtCore.Qt.FramelessWindowHint)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.root = Path(root).resolve()
        self.setObjectName('MainWindow')
        self.setProperty('zionCompatPanel', True)
        self.setWindowTitle('ZionTools')
        self.resize(*DEFAULT_PANEL_SIZE)
        self.setMinimumSize(340, 420)
        self.bar = self.menuBar()
        self.bar.setObjectName('ZionMenuBar')
        self.settings = self.bar.addMenu('设置')
        self.settings.setObjectName('menu_settings')
        self.refresh_action = self.settings.addAction('刷新工具清单')
        self.refresh_action.setObjectName('action_refresh')
        self.refresh_action.triggered.connect(lambda *_: __import__('Zion_ToolsMenu').refresh_catalog())
        self.settings.addAction('打开用户工具目录', lambda: __import__('os').startfile(str(self.root/'tools')))
        self.settings.addAction('关于 ZionTools', lambda: QtWidgets.QMessageBox.information(self, 'ZionTools',
            'ZionTools由美术共建，需要大家一同使用的经过测试的工具可以上传并添加在此处。'))
        central = QtWidgets.QWidget(self)
        central.setObjectName('centralwidget')
        self.setCentralWidget(central)
        layout = QtWidgets.QVBoxLayout(central)
        layout.setContentsMargins(8, 6, 8, 8)
        frame = QtWidgets.QFrame(central)
        frame.setObjectName('mainFrame')
        layout.addWidget(frame)
        body = QtWidgets.QVBoxLayout(frame)
        body.setContentsMargins(10, 8, 10, 10)
        header = QtWidgets.QHBoxLayout()
        logo = QtWidgets.QLabel(frame)
        logo.setObjectName('ZionHeaderLogo')
        logo.setFixedSize(64, 64)
        logo.setAlignment(QtCore.Qt.AlignCenter)
        logo.setPixmap(QtGui.QPixmap(str(ICONS/'ZionMark.png')).scaled(64, 64, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation))
        header.addWidget(logo)
        title = QtWidgets.QLabel('ZionTools', frame)
        title.setObjectName('ZionHeaderTitle')
        header.addWidget(title)
        header.addStretch()
        body.addLayout(header)
        self.search = QtWidgets.QLineEdit(frame)
        self.search.setObjectName('lineEdit_search')
        self.search.setPlaceholderText('搜索工具…')
        body.addWidget(self.search)
        self.toolbox = QtWidgets.QToolBox(frame)
        self.toolbox.setObjectName('toolBox')
        body.addWidget(self.toolbox, 1)
        self.status = QtWidgets.QLabel('右键工具可添加/移出收藏夹', frame)
        self.status.setObjectName('ZionFooterStatus')
        body.addWidget(self.status)
        self.search.textChanged.connect(self.rebuild)
        self.rebuild()
        remove_outer_frame(self)

    def read(self):
        db = self.root/'files/deploy/database.db'
        with closing(sqlite3.connect(db.as_uri()+'?mode=ro', uri=True, timeout=5)) as connection:
            connection.row_factory = sqlite3.Row
            rows = [dict(row) for row in connection.execute('select * from PlugIn_Info order by rowid')]
            categories = [dict(row) for row in connection.execute('select * from ToolBox_Info order by rowid')]
            keys = [dict(row) for row in connection.execute('select * from Hotkey_Info')]
        return rows, categories, keys

    def rebuild(self, *_):
        if not isValid(self):
            return
        rows, categories, keys = self.read()
        selected = self.toolbox.itemText(self.toolbox.currentIndex()).split('  (')[0] if self.toolbox.count() else '收藏夹'
        while self.toolbox.count():
            widget = self.toolbox.widget(0)
            self.toolbox.removeItem(0)
            widget.deleteLater()
        for shortcut in self.findChildren(QShortcut):
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        query = self.search.text().strip().casefold()
        if query:
            pages = [('搜索结果', '', [r for r in rows if query in str(r['objectName']).casefold() or query in str(r.get('help','')).casefold()])]
        else:
            pages = [('收藏夹', '', [r for r in rows if r.get('favorites')])]
            for category in categories:
                if '收藏' not in category['objectName']:
                    pages.append((category['objectName'], category.get('iconsFile',''), [r for r in rows if r['type']==category['uuid']]))
        for label, icon, items in pages:
            page = QtWidgets.QWidget(self.toolbox)
            layout = QtWidgets.QVBoxLayout(page)
            layout.setContentsMargins(4, 4, 4, 4)
            layout.setSpacing(4)
            for row in items:
                button = QtWidgets.QPushButton(str(row['objectName']), page)
                button.setObjectName('tool_'+str(row['uuid']).replace('-',''))
                button.setMinimumHeight(28)
                button.setIconSize(QtCore.QSize(20, 20))
                image = row.get('iconsFile')
                if image:
                    button.setIcon(QtGui.QIcon(str(self.root/image)))
                color = str(row.get('colour') or '')
                if QtGui.QColor(color).isValid():
                    button.setStyleSheet('background-color: '+QtGui.QColor(color).name()+';')
                button.setToolTip(str(row.get('help') or row['filePath']))
                button.clicked.connect(partial(self.execute, row))
                button.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
                button.customContextMenuRequested.connect(partial(self.context_menu, row, button))
                layout.addWidget(button)
            layout.addStretch()
            scroll = QtWidgets.QScrollArea(self.toolbox)
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            index = self.toolbox.addItem(scroll, QtGui.QIcon(str(self.root/icon)) if icon else QtGui.QIcon(), label+'  ('+str(len(items))+')')
            if label==selected:
                self.toolbox.setCurrentIndex(index)
        # The HH catalog uses Key_0 ... Key_9, not Maya-global shortcuts.
        # Preserve these assignments without overriding the user's Maya hotkeys.
        by_uuid = {r['uuid']:r for r in rows}
        for key in keys:
            token = str(key['hotkey'])
            if token.startswith('Key_') and token[4:].isdigit() and len(token[4:])==1 and key['uuid'] in by_uuid:
                shortcut = QShortcut(QtGui.QKeySequence(token[4:]), self)
                shortcut.setContext(QtCore.Qt.WidgetShortcut)
                shortcut.activated.connect(partial(self.execute, by_uuid[key['uuid']]))
        if '/* ZionTools' in self.styleSheet():
            from Zion_HHPanel import apply_skin
            apply_skin(self)

    def context_menu(self, row, button, position):
        menu = QtWidgets.QMenu(button)
        toggle = menu.addAction('移出收藏夹' if row.get('favorites') else '添加到收藏夹')
        chosen = menu_exec(menu, button.mapToGlobal(position))
        if chosen is toggle:
            db = self.root/'files/deploy/database.db'
            mode = db.stat().st_mode
            try:
                db.chmod(mode|stat.S_IWRITE)
                with closing(sqlite3.connect(db.as_uri()+'?mode=rw',uri=True,timeout=5)) as connection:
                    with connection:
                        connection.execute('update PlugIn_Info set favorites=? where uuid=?',(0 if row.get('favorites') else 1,row['uuid']))
            finally:
                db.chmod(mode)
            self.rebuild()

    def execute(self, row, *_):
        path = (self.root/str(row['filePath'])).resolve()
        try:
            if not path.is_file():
                raise OSError('工具文件不存在：'+str(path))
            if path.suffix.casefold()=='.mel':
                return mel.eval('source '+json.dumps(path.as_posix(),ensure_ascii=False)+';')
            if path.suffix.casefold()!='.py':
                raise ValueError('此入口仅执行 .py / .mel 脚本，不安装第三方程序。')
            old = list(sys.path)
            try:
                sys.path[:0] = [str(Path(__file__).resolve().parent), str(path.parent), str(self.root/'tools'), str(self.root/'prefs/scripts')]
                return runpy.run_path(str(path), run_name='__main__')
            finally:
                sys.path[:] = old
        except Exception as exc:
            cmds.warning('[ZionTools] '+str(exc))
            traceback.print_exc()


def open_panel(root):
    global _panel
    from Zion_HHPanel import panel_window, apply_skin
    existing = panel_window()
    if existing is not None and existing.property('zionCompatPanel'):
        _panel = existing
        _panel.root = Path(root).resolve()
        _panel.rebuild()
    elif _panel is None or not isValid(_panel):
        pointer = OpenMayaUI.MQtUtil.mainWindow()
        parent = wrapInstance(int(pointer), QtWidgets.QWidget) if pointer else None
        _panel = CatalogPanel(root, parent)
    _panel.show()
    remove_outer_frame(_panel)
    _panel.raise_()
    apply_skin(_panel)
    return _panel
