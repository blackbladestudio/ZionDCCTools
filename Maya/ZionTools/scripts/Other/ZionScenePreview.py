# -*- coding: utf-8 -*-
"""ZionTools: browse Maya scenes using adjacent, explicitly captured PNGs."""
from __future__ import unicode_literals

import os
import shutil
import sys
import tempfile
import threading

from maya import cmds, mel, OpenMayaUI

try:
    text_type = unicode
except NameError:
    text_type = str


def _qt():
    if sys.version_info[0] == 3:
        try:
            from Zion_Qt import QtCore, QtGui, QtWidgets, wrapInstance, isValid
            return QtCore, QtGui, QtWidgets, wrapInstance, isValid
        except ImportError:
            pass  # Older ZionTools installs may predate the shared Qt adapter.
        try:
            if str(cmds.about(qtVersion=True)).split('.')[0] == '6':
                from PySide6 import QtCore, QtGui, QtWidgets
                from shiboken6 import wrapInstance, isValid
                return QtCore, QtGui, QtWidgets, wrapInstance, isValid
        except (RuntimeError, TypeError):
            pass
    from PySide2 import QtCore, QtGui, QtWidgets
    from shiboken2 import wrapInstance, isValid
    return QtCore, QtGui, QtWidgets, wrapInstance, isValid


QtCore, QtGui, QtWidgets, _wrap, _is_valid = _qt()


def _enum(owner, group, name):
    return getattr(getattr(owner, group, owner), name)


_SCENE_SUFFIXES = ('.ma', '.mb')
_WINDOW = None
_FOLDER_SETTING = 'ZionScenePreviewFolder'


def _text(value):
    if isinstance(value, text_type):
        return value
    if isinstance(value, bytes):
        return value.decode(sys.getfilesystemencoding() or 'utf-8', 'replace')
    return text_type(value)


def preview_path(scene):
    return scene + '.preview.png'


def _directory_link(path):
    if os.path.islink(path):
        return True
    if sys.platform == 'win32':
        # Python 2 / older Python 3 os.walk can follow Windows junctions even
        # with followlinks=False, including junctions that lead back to root.
        import ctypes
        attributes = ctypes.windll.kernel32.GetFileAttributesW(_text(path))
        return attributes != -1 and bool(attributes & 0x400)
    return False


def scene_paths(folder, cancelled=None):
    """Return the sorted relative paths and number of unreadable subfolders."""
    errors = []
    results = []
    root_visited = [False]

    def on_error(exc):
        if not root_visited[0]:
            raise exc
        errors.append(exc)

    if not folder:
        raise OSError(u'请选择一个文件夹。')
    for directory, dirs, files in os.walk(folder, onerror=on_error, followlinks=False):
        root_visited[0] = True
        if cancelled is not None and cancelled.is_set():
            return [], 0
        dirs[:] = [name for name in dirs if not _directory_link(os.path.join(directory, name))]
        relative = os.path.relpath(directory, folder)
        for name in files:
            if name.lower().endswith(_SCENE_SUFFIXES):
                path = os.path.join(directory, name)
                if os.path.isfile(path):
                    results.append(name if relative == '.' else os.path.join(relative, name))
    return sorted(results, key=lambda name: (name.lower(), name)), len(errors)


def _scan(folder, token, response):
    try:
        names, skipped = scene_paths(folder, token)
        result = (names, skipped, None)
    except (OSError, ValueError) as exc:
        result = ([], 0, _text(exc))
    if not token.is_set():
        response.append(result)


def _same_scene(first, second):
    return bool(first and second and os.path.normcase(os.path.normpath(first)) ==
                os.path.normcase(os.path.normpath(second)))


def open_scene(path, choose):
    """Open only on explicit request; never force-open unless discard was chosen."""
    if not path or not path.lower().endswith(_SCENE_SUFFIXES) or not os.path.isfile(path):
        raise OSError(u'场景文件不存在或无法访问。请刷新列表。')
    if _same_scene(cmds.file(q=True, sceneName=True), path):
        return 'current'
    if cmds.play(q=True, state=True):
        raise RuntimeError(u'请先停止播放，再打开场景。')
    discard = False
    if cmds.file(q=True, modified=True):
        action = choose()
        if action == 'save':
            mel.eval('SaveScene;')  # Maya's standard save, including Save As on untitled scenes.
            current = cmds.file(q=True, sceneName=True)
            if cmds.file(q=True, modified=True) or not current or not os.path.isfile(current):
                return 'cancelled'
            if _same_scene(current, path):
                return 'current'
        elif action == 'discard':
            discard = True
        else:
            return 'cancelled'
    cmds.file(path.replace('\\', '/'), open=True, force=discard)
    return 'opened'


def _read_png(path):
    if os.path.getsize(path) > 32 * 1024 * 1024:
        raise ValueError(u'预览文件过大。')
    reader = QtGui.QImageReader(path, QtCore.QByteArray(b'png'))
    reader.setDecideFormatFromContent(False)
    size = reader.size()
    if not size.isValid() or max(size.width(), size.height()) > 4096 or min(size.width(), size.height()) < 1:
        raise ValueError(u'预览图尺寸无效。')
    image = reader.read()
    if image.isNull():
        raise ValueError(u'预览图无法读取。')
    return image


def _model_panel(preferred=None):
    visible = set(cmds.getPanel(visiblePanels=True) or [])
    panels = [panel for panel in (cmds.getPanel(type='modelPanel') or []) if panel in visible]
    if not panels:
        raise RuntimeError(u'找不到可见的 Maya 模型视口。')
    for panel in (cmds.getPanel(withFocus=True), preferred, 'modelPanel4'):
        if panel in panels:
            return panel
    return panels[0]


def capture_current(preferred=None):
    """Write scene.ext.preview.png without opening, saving or editing a scene."""
    if cmds.about(batch=True):
        raise RuntimeError(u'请在 Maya 界面中生成预览。')
    scene = cmds.file(q=True, sceneName=True)
    if not scene or not scene.lower().endswith(_SCENE_SUFFIXES) or not os.path.isfile(scene):
        raise ValueError(u'请先将当前场景保存为 .ma 或 .mb 文件。')
    if cmds.file(q=True, modified=True):
        raise ValueError(u'当前场景有未保存的修改，请先保存，再生成预览。')
    if cmds.play(q=True, state=True):
        raise RuntimeError(u'请先停止播放，再生成预览。')
    panel = _model_panel(preferred)
    view = OpenMayaUI.M3dView()
    OpenMayaUI.M3dView.getM3dViewFromModelPanel(panel, view)
    width, height = view.portWidth(), view.portHeight()
    if min(width, height) < 16:
        raise RuntimeError(u'模型视口太小，请放大视口后再试。')
    scale = min(1.0, 960.0 / max(width, height))
    size = tuple(max(4, int(value * scale) // 4 * 4) for value in (width, height))
    scratch = tempfile.mkdtemp(prefix='zion-scene-preview-')
    frame = os.path.join(_text(scratch), 'view.png').replace('\\', '/')
    try:
        cmds.playblast(editorPanelName=panel, format='image', compression='png',
                       completeFilename=frame, frame=cmds.currentTime(q=True),
                       widthHeight=size, percent=100, showOrnaments=False,
                       viewer=False, offScreen=True, forceOverwrite=True)
        if not os.path.isfile(frame):
            raise RuntimeError(u'Maya 未能生成视口图像。')
        image = _read_png(frame)
        output = preview_path(scene)
        # Atomic replacement preserves the old image if the save fails or the share is read-only.
        writer = QtCore.QSaveFile(output)
        if not writer.open(_enum(QtCore.QIODevice, 'OpenModeFlag', 'WriteOnly')):
            raise OSError(u'无法写入场景旁边的预览图：' + writer.errorString())
        if not image.save(writer, 'PNG'):
            writer.cancelWriting()
            raise OSError(u'无法保存预览图。')
        if not writer.commit():
            raise OSError(u'无法更新预览图：' + writer.errorString())
        return scene
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


class ScenePreview(QtWidgets.QDialog):
    def __init__(self, parent, panel):
        super(ScenePreview, self).__init__(parent)
        self.setObjectName('ZionScenePreview')
        self.setWindowTitle(u'ZionTools · 场景预览')
        self.setAttribute(_enum(QtCore.Qt, 'WidgetAttribute', 'WA_DeleteOnClose'))
        self.resize(890, 570)
        self.setMinimumSize(630, 380)
        self.preferred_panel = panel
        self.folder = ''
        self.names = []
        self.image = None
        self.scan_token = None
        self.scan_response = None
        self.scan_select = None
        self.scan_error = None
        self.skipped = 0
        self.opening = False
        self.scan_timer = QtCore.QTimer(self)
        self.scan_timer.setInterval(75)
        self.scan_timer.timeout.connect(self._finish_scan)

        outer = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        self.path = QtWidgets.QLineEdit()
        self.path.setPlaceholderText(u'输入目录路径，按 Enter 搜索所有子文件夹')
        self.path.returnPressed.connect(self.refresh)
        top.addWidget(self.path, 1)
        self._button(top, u'选择文件夹…', self.choose_folder)
        self._button(top, u'刷新', self.refresh)
        outer.addLayout(top)

        split = QtWidgets.QSplitter()
        self.split = split
        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText(u'筛选文件名或相对路径')
        self.search.textChanged.connect(self.filter_names)
        self.kind = QtWidgets.QComboBox()
        self.kind.addItems([u'全部', '.ma', '.mb'])
        self.kind.currentIndexChanged.connect(self.filter_names)
        self.scenes = QtWidgets.QListWidget()
        self.scenes.currentTextChanged.connect(self.show_preview)
        self.scenes.itemDoubleClicked.connect(self.open_selected)
        filters = QtWidgets.QHBoxLayout()
        filters.addWidget(self.search, 1)
        filters.addWidget(self.kind)
        left_layout.addLayout(filters)
        left_layout.addWidget(self.scenes, 1)
        split.addWidget(left)

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.preview = QtWidgets.QLabel()
        self.preview.setMinimumSize(240, 170)
        policy = _enum(QtWidgets.QSizePolicy, 'Policy', 'Ignored')
        self.preview.setSizePolicy(policy, policy)
        self.preview.setAlignment(_enum(QtCore.Qt, 'AlignmentFlag', 'AlignCenter'))
        self.preview.setWordWrap(True)
        self.preview.setStyleSheet('background-color: #23262b; color: #dedfe2; border-radius: 4px;')
        self.preview.installEventFilter(self)
        right_layout.addWidget(self.preview, 1)
        self.details = QtWidgets.QLabel()
        self.details.setTextFormat(_enum(QtCore.Qt, 'TextFormat', 'PlainText'))
        self.details.setWordWrap(True)
        details_policy = _enum(QtWidgets.QSizePolicy, 'Policy', 'Preferred')
        self.details.setSizePolicy(policy, details_policy)
        right_layout.addWidget(self.details)
        split.addWidget(right)
        split.setSizes([284, 590])
        outer.addWidget(split, 1)

        actions = QtWidgets.QHBoxLayout()
        self.count = QtWidgets.QLabel()
        actions.addWidget(self.count, 1)
        self.open_button = self._button(actions, u'打开选中场景', self.open_selected)
        self.open_button.setEnabled(False)
        self.capture = self._button(actions, u'生成当前场景预览', self.generate)
        self.capture.setToolTip(u'保存后的当前 Maya 场景才可生成预览；使用当前模型视口。')
        outer.addLayout(actions)
        self.path.setText(self._initial_folder())
        self.refresh()

    @staticmethod
    def _button(layout, label, callback):
        button = QtWidgets.QPushButton(label)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    @staticmethod
    def _initial_folder():
        if cmds.optionVar(exists=_FOLDER_SETTING):
            folder = cmds.optionVar(q=_FOLDER_SETTING)
            if folder:
                return folder
        current = cmds.file(q=True, sceneName=True)
        if current:
            return os.path.dirname(current)
        project = cmds.workspace(q=True, rootDirectory=True)
        scenes = os.path.join(project, 'scenes')
        return scenes if os.path.isdir(scenes) else project

    def choose_folder(self):
        picked = QtWidgets.QFileDialog.getExistingDirectory(self, u'选择场景文件夹', self.folder)
        if picked:
            self.path.setText(os.path.normpath(picked))
            self.refresh()

    def refresh(self, _checked=False, select=None):
        item = self.scenes.currentItem()
        old = item.text() if item is not None else ''
        raw = self.path.text().strip().strip('"')
        folder = os.path.abspath(os.path.expanduser(raw)) if raw else ''
        if self.scan_token is not None:
            self.scan_token.set()
        self.scan_token = threading.Event()
        self.scan_response = []
        self.scan_select = select or (old if _same_scene(folder, self.folder) else '')
        self.scan_error = None
        self.skipped = 0
        self.folder = folder
        self.names = []
        self.path.setText(folder)
        self.filter_names()
        worker = threading.Thread(target=_scan, args=(folder, self.scan_token, self.scan_response),
                                  name='ZionSceneScan')
        worker.daemon = True
        worker.start()
        self.scan_timer.start()

    def _finish_scan(self):
        if not self.scan_response:
            return
        self.scan_timer.stop()
        self.names, self.skipped, self.scan_error = self.scan_response[0]
        self.scan_response = None
        self.scan_token = None
        if self.scan_error is None:
            cmds.optionVar(stringValue=(_FOLDER_SETTING, self.folder))
        self.filter_names(select=self.scan_select)
        self.scan_select = None

    def closeEvent(self, event):
        self.scan_timer.stop()
        if self.scan_token is not None:
            self.scan_token.set()
        super(ScenePreview, self).closeEvent(event)

    def filter_names(self, _value=None, select=None):
        current = self.scenes.currentItem()
        keep = select if select else (current.text() if current is not None else None)
        query = self.search.text().strip().replace('\\', '/').lower()
        suffix = ('', '.ma', '.mb')[self.kind.currentIndex()]
        names = [name for name in self.names if name.lower().endswith(suffix) and
                 (not query or query in name.replace('\\', '/').lower())]
        self.scenes.blockSignals(True)
        self.scenes.setUpdatesEnabled(False)
        try:
            self.scenes.clear()
            self.scenes.addItems(names)
            self.scenes.setCurrentRow(names.index(keep) if keep in names else (0 if names else -1))
        finally:
            self.scenes.setUpdatesEnabled(True)
            self.scenes.blockSignals(False)
        item = self.scenes.currentItem()
        self.show_preview(item.text() if item is not None else '')
        if self.scan_response is not None:
            self.count.setText(u'正在扫描目录及子文件夹…')
        else:
            text = u'{} / {} 个场景 · 含子文件夹'.format(len(names), len(self.names))
            if self.skipped:
                text += u' · 跳过 {} 个不可访问目录'.format(self.skipped)
            self.count.setText(text)

    def show_preview(self, name):
        self.image = None
        self.preview.clear()
        self.details.clear()
        self.details.setToolTip('')
        self.open_button.setEnabled(bool(name and self.folder and not self.opening))
        if not name or not self.folder:
            if self.scan_error is not None:
                self.preview.setText(u'无法读取该文件夹，请检查路径和权限。')
                self.details.setText(self.scan_error)
            elif self.scan_response is not None:
                self.preview.setText(u'正在查找 Maya 场景…')
            else:
                self.preview.setText(u'没有符合条件的 Maya 场景')
            return
        scene = os.path.join(self.folder, name)
        self.details.setToolTip(scene)
        image_file = preview_path(scene)
        if not os.path.isfile(image_file):
            self.preview.setText(u'没有预览图\n打开并保存这个场景后，点「生成当前场景预览」。')
            self.details.setText(name)
            return
        try:
            preview_time = os.path.getmtime(image_file)
            is_stale = os.path.getmtime(scene) > preview_time
            self.image = _read_png(image_file)
        except (OSError, ValueError):
            self.preview.setText(u'预览图无法读取，请重新生成。')
            self.details.setText(name)
            return
        self.details.setText(name + (u'\n场景已更新，预览可能不是最新。' if is_stale else ''))
        self.fit_image()

    def fit_image(self):
        if self.image is not None:
            pixmap = QtGui.QPixmap.fromImage(self.image)
            self.preview.setPixmap(pixmap.scaled(
                self.preview.contentsRect().size(),
                _enum(QtCore.Qt, 'AspectRatioMode', 'KeepAspectRatio'),
                _enum(QtCore.Qt, 'TransformationMode', 'SmoothTransformation')))

    def eventFilter(self, watched, event):
        if watched is self.preview and event.type() == _enum(QtCore.QEvent, 'Type', 'Resize'):
            self.fit_image()
        return super(ScenePreview, self).eventFilter(watched, event)

    def _confirm_unsaved(self):
        dialog = QtWidgets.QMessageBox(self)
        dialog.setWindowTitle(u'打开场景')
        dialog.setText(u'当前场景有未保存的修改。打开另一个场景前要保存吗？')
        buttons = _enum(QtWidgets.QMessageBox, 'StandardButton', 'Save')
        discard = _enum(QtWidgets.QMessageBox, 'StandardButton', 'Discard')
        cancel = _enum(QtWidgets.QMessageBox, 'StandardButton', 'Cancel')
        dialog.setStandardButtons(buttons | discard | cancel)
        dialog.setDefaultButton(buttons)
        dialog.setEscapeButton(cancel)
        dialog.button(buttons).setText(u'保存并打开')
        dialog.button(discard).setText(u'不保存并打开')
        dialog.button(cancel).setText(u'取消')
        execute = getattr(dialog, 'exec_', None) or getattr(dialog, 'exec')
        decision = execute()
        if decision == buttons:
            return 'save'
        if decision == discard:
            return 'discard'
        return 'cancel'

    def open_selected(self, _clicked=False):
        item = self.scenes.currentItem()
        if item is None or not self.folder or self.opening:
            return
        self.opening = True
        self.open_button.setEnabled(False)
        try:
            name = item.text()
            result = open_scene(os.path.join(self.folder, name), self._confirm_unsaved)
            if result in ('opened', 'current') and _is_valid(self):
                self.show_preview(name)
                self.details.setText(self.details.text() + u'\n已在 Maya 打开。')
        except (OSError, RuntimeError, ValueError) as exc:
            if _is_valid(self):
                QtWidgets.QMessageBox.warning(self, u'无法打开场景', _text(exc))
        finally:
            if _is_valid(self):
                self.opening = False
                self.open_button.setEnabled(self.scenes.currentItem() is not None)

    def generate(self):
        self.capture.setEnabled(False)
        try:
            scene = capture_current(self.preferred_panel)
        except (OSError, RuntimeError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, u'无法生成场景预览', _text(exc))
        else:
            try:
                relative = os.path.relpath(scene, self.folder) if self.folder else None
            except ValueError:  # Separate Windows drives.
                relative = None
            if relative is None or relative == os.pardir or relative.startswith(os.pardir + os.sep):
                self.path.setText(os.path.dirname(scene))
                relative = os.path.basename(scene)
            self.search.blockSignals(True)
            self.kind.blockSignals(True)
            self.search.clear()
            self.kind.setCurrentIndex(0)
            self.kind.blockSignals(False)
            self.search.blockSignals(False)
            self.refresh(select=relative)
        finally:
            self.capture.setEnabled(True)


def main():
    global _WINDOW
    if cmds.about(batch=True):
        raise RuntimeError(u'场景预览需要 Maya 界面。')
    if _WINDOW is None or not _is_valid(_WINDOW):
        pointer = OpenMayaUI.MQtUtil.mainWindow()
        parent = _wrap(int(pointer), QtWidgets.QWidget) if pointer else None
        _WINDOW = ScenePreview(parent, cmds.getPanel(withFocus=True))
    _WINDOW.showNormal()
    _WINDOW.raise_()
    _WINDOW.activateWindow()
    return _WINDOW
