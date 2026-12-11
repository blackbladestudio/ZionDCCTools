# -*- coding: utf-8 -*-
"""Brand and style just the native HH V1.61 panel, not the surrounding Maya UI."""
from pathlib import Path
from Zion_Qt import QtCore, QtGui, QtWidgets, QAction, isValid

BRAND = 'ZionTools'
ICONS = Path(__file__).resolve().parents[1] / 'icons'
THEME_TAG = '/* ZionTools:MayaDark */'
_observer = None

# 贴合 Maya 2024 原生 Fusion 深色界面（底色 #444444、凹槽 #3B3B3B、按钮 #525252、高亮蓝 #5285A6）
CSS = '''
QWidget { color: #DCDCDC; font-family: 'Segoe UI', 'Microsoft YaHei UI'; font-size: 12px; font-weight: normal; }
QScrollArea > QWidget > QWidget { background: #3B3B3B; }
QFrame#mainFrame {
    background: #444444; border: 1px solid #262626; border-radius: 6px;
}
QLabel#ZionHeaderTitle { color: #EAEAEA; font-size: 13px; font-weight: 600; background: transparent; }
QLabel#ZionFooterStatus { color: #A6A6A6; font-size: 11px; background: transparent; }
QWidget#centralwidget, QWidget#widget_search, QWidget#widget_toolBox,
QWidget#scrollAreaWidgetContents, QScrollArea, QToolBox {
    background: transparent; border: none;
}
QMenuBar#menubar_haha { color: #DCDCDC; background: transparent; spacing: 3px; }
QMenuBar::item { color: #DCDCDC; background: transparent; border-radius: 3px; padding: 4px 5px; }
QMenuBar::item:selected { background: #5285A6; color: #FFFFFF; }
QMenu { color: #E2E2E2; background: #383838; border: 1px solid #242424; padding: 4px; }
QMenu::separator { height: 1px; background: #4E4E4E; margin: 4px 6px; }
QMenu::item { padding: 4px 18px 4px 10px; border-radius: 2px; }
QMenu::item:selected { color: #FFFFFF; background: #5285A6; }
QToolBar { background: transparent; border: none; spacing: 5px; }
QToolButton { color: #D8D8D8; background: transparent; border: 1px solid transparent; border-radius: 3px; }
QToolButton:hover { background: #585858; border-color: #666666; }
QToolButton:pressed { background: #333333; border-color: #262626; }
QToolButton#ZionHeaderSettings::menu-indicator { image: none; width: 0px; }
QToolButton#ZionHeaderClose:hover { background: #8F3F3F; border-color: #A65252; }
QToolButton#ZionHeaderClose:pressed { background: #733131; }
QToolBox::tab {
    color: #D8D8D8; background: #383838; border: 1px solid #2C2C2C;
    border-radius: 3px; padding: 3px 9px; font-weight: normal;
}
QToolBox::tab:hover { background: #4E4E4E; color: #F0F0F0; border-color: #5E5E5E; }
QToolBox::tab:selected { color: #FFFFFF; background: #5285A6; border-color: #6497B8; }
QLineEdit#lineEdit_search {
    background: #2B2B2B; color: #E6E6E6; border: 1px solid #595959;
    border-radius: 3px; padding: 3px 7px; selection-background-color: #5285A6; selection-color: #FFFFFF;
}
QLineEdit#lineEdit_search:focus { border-color: #5285A6; background: #262626; }
QScrollBar:vertical { background: #333333; width: 8px; margin: 2px 0; border-radius: 4px; }
QScrollBar::handle:vertical { background: #646464; min-height: 24px; border-radius: 4px; }
QScrollBar::handle:vertical:hover { background: #7A7A7A; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { height: 0; background: transparent; }
QProgressBar#progressBar_msg { border: none; background: #2F2F2F; max-height: 3px; }
QProgressBar#progressBar_msg::chunk { background: #5285A6; }
QSizeGrip#ZionSizeGrip { background: transparent; }
QMessageBox, QDialog { background-color: #444444; color: #E2E2E2; }
QMessageBox QLabel, QDialog QLabel { background: transparent; color: #E2E2E2; }
QMessageBox QPushButton, QDialog QPushButton {
    background-color: #525252; color: #E4E4E4; border: 1px solid #303030;
    border-radius: 3px; min-width: 68px; min-height: 24px; padding: 2px 12px;
}
QMessageBox QPushButton:hover, QDialog QPushButton:hover { background-color: #606060; color: #FFFFFF; }
QMessageBox QPushButton:pressed, QDialog QPushButton:pressed { background-color: #426C87; color: #FFFFFF; }
'''
ROW = '''
QAbstractButton {
    background-color: #525252; color: #E4E4E4; border: 1px solid #303030;
    border-radius: 3px; text-align: left; padding: 1px 12px;
}
QAbstractButton:hover { color: #FFFFFF; background-color: #606060; border-color: #707070; }
QAbstractButton:pressed, QAbstractButton:checked { color: #FFFFFF; background-color: #426C87; border-color: #5285A6; }
'''


def tinted_pixmap(path, color='#DCDCDC', size=None):
    """将单色图标/Logo 按目标色重着色，避免深色原图在 Maya 深灰背景下不可见。"""
    source = QtGui.QPixmap(str(path))
    if source.isNull():
        return source
    if size is not None:
        source = source.scaled(size, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
    colored = QtGui.QPixmap(source.size())
    colored.fill(QtCore.Qt.transparent)
    painter = QtGui.QPainter(colored)
    if painter.isActive():
        try:
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            painter.drawPixmap(0, 0, source)
            painter.setCompositionMode(QtGui.QPainter.CompositionMode_SourceIn)
            painter.fillRect(colored.rect(), QtGui.QColor(color))
        finally:
            painter.end()
    return colored


def tinted_icon(path, color='#D4D4D4', active_color='#FFFFFF', size=48):
    """生成带常规与激活态浅色着色的 QIcon；若原图无法解码则退回原始图标。"""
    base = QtGui.QIcon(str(path))
    raw = base.pixmap(size, size)
    if raw.isNull():
        return base
    result = QtGui.QIcon()
    for mode, hex_color in ((QtGui.QIcon.Normal, color), (QtGui.QIcon.Active, active_color), (QtGui.QIcon.Selected, active_color)):
        canvas = QtGui.QPixmap(raw.size())
        canvas.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(canvas)
        if painter.isActive():
            try:
                painter.drawPixmap(0, 0, raw)
                painter.setCompositionMode(QtGui.QPainter.CompositionMode_SourceIn)
                painter.fillRect(canvas.rect(), QtGui.QColor(hex_color))
            finally:
                painter.end()
        result.addPixmap(canvas, mode, QtGui.QIcon.Off)
        result.addPixmap(canvas, mode, QtGui.QIcon.On)
    return result


def _hh_panel(candidate):
    if not isinstance(candidate, QtWidgets.QWidget) or not isValid(candidate):
        return None
    if candidate.objectName() == 'MayaWindow':
        return None
    search = candidate.findChild(QtWidgets.QLineEdit, 'lineEdit_search')
    toolbox = candidate.findChild(QtWidgets.QToolBox, 'toolBox')
    if search is not None and toolbox is not None and candidate.findChild(QAction, 'action_refresh'):
        return candidate
    return None


def panel_window():
    if not isinstance(QtWidgets.QApplication.instance(), QtWidgets.QApplication):
        return None
    for widget in QtWidgets.QApplication.topLevelWidgets():
        panel = _hh_panel(widget)
        if panel is not None:
            return panel
    return None


def refresh(panel):
    action = panel.findChild(QAction, 'action_refresh')
    if action is None or not action.isEnabled():
        return False
    action.trigger()
    return True


def _font():
    names = QtGui.QFontDatabase().families()
    # Maya 2022's Qt 5 cannot reliably rasterize Windows variable fonts.
    candidates = ('SF Pro Text', 'SF Pro', 'SF Pro Display',
                  'Segoe UI', 'Microsoft YaHei UI')
    found = [name for name in candidates if name in names]
    font = QtGui.QFont(found[0] if found else QtWidgets.QApplication.font().family())
    font.setPointSize(9)
    font.setWeight(QtGui.QFont.Normal)
    # Keep QFont.family() a single name. Qt 5 can return a comma-separated
    # family list from setFamilies(), which is not a valid quoted CSS family.
    # The stylesheet and Windows font fallback handle Chinese glyphs.
    return font


def _set_title(panel):
    def mark(text):
        import re
        return bool(re.search(r'haha[ _-]*tools?|hh[ _-]*tools?|哈哈工具', text, re.I))
    if panel.windowTitle() != BRAND:
        if panel.property('zionOriginalTitle') is None:
            panel.setProperty('zionOriginalTitle', panel.windowTitle())
        panel.setWindowTitle(BRAND)
    for bar in panel.findChildren(QtWidgets.QMenuBar):
        for action in bar.actions():
            if mark(action.text()):
                action.setText(BRAND)
                if action.menu() is not None:
                    action.menu().setTitle(BRAND)
    for label in panel.findChildren(QtWidgets.QLabel):
        if not isValid(label):
            continue
        if mark(label.text()) or label.property('zionTitle'):
            if not label.property('zionTitle'):
                label.setProperty('zionOriginalText', label.text())
                label.setProperty('zionOriginalGeometry', label.geometry())
                label.setProperty('zionOriginalFont', label.font())
            label.setText(BRAND)
            label.setProperty('zionTitle', True)
            title_font = _font()
            title_font.setPointSize(10)
            title_font.setWeight(QtGui.QFont.Normal)
            label.setFont(title_font)
            label.setStyleSheet('background: transparent; color: #EAEAEA;')
            parent_pos = label.parentWidget().mapTo(panel, QtCore.QPoint(0, 0))
            # HH can replace its header label synchronously while relaying
            # font/layout events. Never keep using a deleted native wrapper.
            if isValid(label):
                label.setGeometry(260-parent_pos.x(), 16-parent_pos.y(), 116, 25)
    for button in panel.findChildren(QtWidgets.QAbstractButton):
        if mark(button.text()):
            button.setText(BRAND)


def _brand_about(panel):
    """Replace the old framework's About entry, including a live older window."""
    for action in panel.findChildren(QAction):
        if action.objectName() in ('action_update', 'action_autoUpdate', 'action_bilibili',
                                  'action_afdian', 'action_help', 'action_selfStarting'):
            action.setVisible(False)
            action.setEnabled(False)
        if action.text() == '框架署名' or action.objectName() in ('action_about', 'action_About'):
            if action.property('zionAbout'):continue
            try:action.triggered.disconnect()
            except (RuntimeError, TypeError):pass
            action.setText('关于 ZionTools')
            action.setProperty('zionAbout', True)
            action.triggered.connect(lambda *_: QtWidgets.QMessageBox.information(
                panel, BRAND, 'ZionTools由美术共建，需要大家一同使用的经过测试的工具可以上传并添加在此处。'))


class _NativeLogoPaint(QtCore.QObject):
    """Brand the native label without replacing its hover/menu behavior."""

    def __init__(self, label, pixmap):
        super().__init__(label)
        self.setObjectName('ZionNativeLogoPaint')
        self.pixmap = pixmap
        label.installEventFilter(self)
        label.update()

    def eventFilter(self, label, event):
        if event.type() != QtCore.QEvent.Paint:
            return False
        bounds = label.contentsRect()
        if bounds.isEmpty():
            return False
        size = self.pixmap.size().scaled(bounds.size(), QtCore.Qt.KeepAspectRatio)
        if size.isEmpty():
            return False
        target = QtCore.QRect(QtCore.QPoint(), size)
        target.moveCenter(bounds.center())
        # HH rewrites QLabel's pixmap during hover and collapse. Paint our own
        # icon on that same label instead of racing its assignments or adding
        # an overlay that could intercept mouse input.
        painter = QtGui.QPainter(label)
        if not painter.isActive():
            return False
        try:
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            painter.drawPixmap(target, self.pixmap)
        finally:
            painter.end()
        return True


def _set_logo(panel):
    panel.setWindowIcon(QtGui.QIcon(str(ICONS / 'ZionMaya.png')))
    if panel.property('zionCompatPanel'):
        return  # The Qt compatibility panel already owns its header logo.
    frame = panel.findChild(QtWidgets.QFrame, 'mainFrame')
    if frame is None:
        return
    labels = [child for child in frame.children() if isinstance(child, QtWidgets.QLabel)]
    state = next((label for label in labels if label.objectName() == 'label_state'), None)
    if state is None:
        return
    # The native pin indicator is a small sibling within the logo's bounds.
    # Use that relationship (including when the indicator is hidden), rather
    # than rebranding arbitrary image buttons near the top of the panel.
    for label in labels:
        if (label is state or not (36 <= label.width() <= 140 and 36 <= label.height() <= 140)
                or not label.geometry().contains(state.geometry())):
            continue
        if label.findChild(QtCore.QObject, 'ZionNativeLogoPaint') is not None:
            return
        current = label.pixmap()
        if current is None or current.isNull():
            continue
        pixmap = tinted_pixmap(ICONS / 'ZionMark.png', '#E2E2E2')
        if not pixmap.isNull():
            # Retain the Python wrapper so the override lives as long as the
            # native label, even if the panel observer is reloaded.
            label._zion_logo_paint = _NativeLogoPaint(label, pixmap)
        return


def apply_skin(panel=None):
    panel = panel if panel is not None else panel_window()
    if panel is None:
        return False
    for widget in [panel] + panel.findChildren(QtWidgets.QWidget):
        if isValid(widget) and widget.property('zionSavedFont') is None:
            widget.setProperty('zionSavedFont', widget.font())
            widget.setProperty('zionSavedStyle', widget.styleSheet())
    if panel.property('zionOriginalWindowIcon') is None:
        panel.setProperty('zionOriginalWindowIcon', panel.windowIcon())
    _set_title(panel)
    _brand_about(panel)
    font = _font()
    current_css = panel.styleSheet()
    if THEME_TAG not in current_css:
        base_css = current_css.split('\n/* ZionTools', 1)[0]
        if panel.property('zionOriginalStyle') is None:
            panel.setProperty('zionOriginalStyle', base_css)
        panel.setFont(font)
        themed_css = CSS.replace("'Segoe UI', 'Microsoft YaHei UI'", "'%s', 'Microsoft YaHei UI'" % font.family())
        panel.setStyleSheet(base_css + '\n' + THEME_TAG + '\n' + themed_css)
    search = panel.findChild(QtWidgets.QLineEdit, 'lineEdit_search')
    if search is not None and hasattr(QtGui.QPalette, 'PlaceholderText'):
        pal = search.palette()
        pal.setColor(QtGui.QPalette.PlaceholderText, QtGui.QColor('#8E8E8E'))
        search.setPalette(pal)
    for btn_name, icon_file in (('ZionHeaderSettings', 'ZionSettings.svg'), ('ZionHeaderClose', 'ZionClose.svg')):
        header_btn = panel.findChild(QtWidgets.QToolButton, btn_name)
        if header_btn is not None:
            header_btn.setIcon(tinted_icon(ICONS / icon_file))
    header_logo = panel.findChild(QtWidgets.QLabel, 'ZionHeaderLogo')
    if header_logo is not None:
        header_logo.setPixmap(tinted_pixmap(ICONS / 'ZionMark.png', '#E2E2E2', QtCore.QSize(64, 64)))
    for widget in panel.findChildren(QtWidgets.QWidget):
        if isValid(widget) and not widget.property('zionTitle'):
            widget.setFont(font)
    settings = panel.findChild(QtWidgets.QMenu, 'menu_settings')
    from Zion_NewScript import bind_new_script
    bind_new_script(panel, settings)
    if settings is not None and panel.findChild(QAction, 'ZionPanelConnectAction') is None:
        from Zion_ToolsMenu import connect_hh, reset_hh
        settings.addSeparator()
        for name, label, callback in (
                ('ZionPanelConnectAction', '连接已有工具库…', connect_hh),
                ('ZionPanelResetAction', '恢复内置默认工具库', reset_hh)):
            action = QAction(label, settings)
            action.setObjectName(name)
            action.triggered.connect(callback)
            settings.addAction(action)
    toolbar_icons = {'action_lastTools': 'Clock', 'action_pluginManager': 'Settings',
                     'action_newScript': 'Document', 'action_settings': 'Settings',
                     'action_quit': 'Close', 'action_addPlugin': 'Add'}
    for toolbar in panel.findChildren(QtWidgets.QToolBar):
        for action in toolbar.actions():
            if action.objectName() in toolbar_icons:
                if action.property('zionOriginalIcon') is None:
                    action.setProperty('zionOriginalIcon', action.icon())
                action.setIcon(tinted_icon(ICONS / ('Zion' + toolbar_icons[action.objectName()] + '.svg')))
    toolbox = panel.findChild(QtWidgets.QToolBox, 'toolBox')
    if toolbox is not None:
        for i in range(toolbox.count()):
            sections = {'收藏夹': 'Star', '其他': 'Folder', '绑定': 'Rig', '动画': 'Animation', '模型': 'Model', '渲染': 'Render'}
            name = next((icon for section, icon in sections.items() if toolbox.itemText(i).startswith(section)), None)
            if name:
                toolbox.setItemIcon(i, tinted_icon(ICONS / ('Zion' + name + '.svg'), color='#DCDCDC'))
            page = toolbox.widget(i)
            page.setStyleSheet('background: #3B3B3B;')
            for scroll in page.parentWidget().findChildren(QtWidgets.QScrollArea):
                scroll.viewport().setStyleSheet('background: #3B3B3B;')
            for row in page.findChildren(QtWidgets.QPushButton):
                # HH's original list icons are 20x20. Keep this native size,
                # independent of high-resolution source images and fonts.
                row.setIconSize(QtCore.QSize(20, 20))
                if row.text() and row.property('zionSkin') != THEME_TAG:
                    row.setFont(font)
                    raw = row.styleSheet()
                    # Preserve native per-tool color preferences via the native
                    # accent on the left instead of losing them to the new theme.
                    import re
                    custom = re.search(r'background(?:-color)?\s*:\s*(#[\da-fA-F]{6})', raw)
                    accent = custom.group(1) if custom and custom.group(1).lower() not in ('#5d5d5d','#555555','#525252','#222222','#ffffff') else None
                    selector = 'QPushButton#' + row.objectName()
                    clean_style = ROW.replace('QAbstractButton', selector)
                    clean_style += '\n%s { font-weight: normal; font-size: 12px; }' % selector
                    row.setStyleSheet(clean_style + ('\n%s { border-left: 3px solid %s; }' % (selector, accent) if accent else ''))
                    row.setProperty('zionSkin', THEME_TAG)
    _set_logo(panel)
    return True


class _PanelObserver(QtCore.QObject):
    def __init__(self, app):
        super().__init__(app)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(apply_skin)

    def eventFilter(self, watched, event):
        # One deferred update on opening or rebuilding this panel; never style
        # during Paint or install a per-frame timer in the Maya viewport.
        if event.type() in (QtCore.QEvent.Show, QtCore.QEvent.ChildAdded):
            if isinstance(watched, QtWidgets.QWidget):
                name = watched.objectName()
                if name in ('toolBox', 'mainFrame', 'lineEdit_search', 'MainWindow') or (
                        not name and watched.isWindow() and _hh_panel(watched) is not None):
                    self.timer.start(25)
        return False


def watch():
    global _observer
    app = QtWidgets.QApplication.instance()
    if app is not None and _observer is None:
        _observer = _PanelObserver(app)
        app.installEventFilter(_observer)


def unwatch():
    global _observer
    if _observer is not None:
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.removeEventFilter(_observer)
        _observer.timer.stop()
        _observer.deleteLater()
        _observer = None


