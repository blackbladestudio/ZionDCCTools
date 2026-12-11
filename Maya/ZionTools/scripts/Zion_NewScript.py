# -*- coding: utf-8 -*-
"""Local script creation without the legacy panel's source-encoding assumptions."""
from contextlib import closing
from pathlib import Path, PureWindowsPath
import sqlite3
import sys
from uuid import uuid4

from maya import mel
from Zion_Qt import QAction, QT_MAJOR, QtCore, QtWidgets

CATALOG = Path('files/deploy/database.db')
FOLDER = Path('tools/ZionUserScripts')
TYPES = ('Python', 'MEL')


def _connect(root):
    db = root / CATALOG
    if not db.is_file() or db.resolve() != db:
        raise OSError('找不到本机工具库的数据库。')
    return sqlite3.connect(db.as_uri()+'?mode=rw', uri=True, timeout=5)


def _categories(connection):
    return [(str(key), str(label)) for key, label, _ in connection.execute(
        'SELECT uuid,objectName,iconsFile FROM ToolBox_Info ORDER BY rowid') if key and label and '收藏' not in label]


def categories(root):
    with closing(_connect(root.resolve())) as connection:
        return _categories(connection)


def save_script(root, title, kind, text, category):
    """Create a UTF-8 source file and an ASCII launcher, without executing the script."""
    root = root.resolve()
    title = title.strip()
    suffix = {'Python': '.py', 'MEL': '.mel'}[kind]
    if title.lower().endswith(suffix):
        title = title[:-len(suffix)].strip()
    if (not title or len(title) > 90 or title.endswith('.') or PureWindowsPath(title).is_reserved()
            or any(c in '<>:"/\\|?*' or ord(c) < 32 for c in title)):
        raise ValueError('请输入有效脚本名称（不能包含路径或 Windows 文件名保留字符）。')
    if not text.strip():
        raise ValueError('请先填写脚本内容。')
    if not text.endswith('\n'):
        text += '\n'
    tools = root/'tools'
    folder = root/FOLDER
    key = str(uuid4()).upper()
    target = folder/key
    source = target/(title+suffix)
    launcher = target/'_ZionLaunch.py'
    for p in (tools, folder, target):
        if p.resolve() != p or p.is_symlink():
            raise OSError('脚本目录指向工具库以外的位置，未写入。')
    if kind == 'Python':
        compile(text, str(source), 'exec')  # Check source before touching the catalog or files.
    with closing(_connect(root)) as connection:
        created = []
        made_directory = False
        try:
            with connection:
                connection.execute('BEGIN IMMEDIATE')
                if category not in dict(_categories(connection)):
                    raise ValueError('该工具分类已不存在，请重新打开面板。')
                if any(title.casefold() == (name or '').casefold() for (name,) in connection.execute(
                        'SELECT objectName FROM PlugIn_Info WHERE type=?', (category,))):
                    raise ValueError('该分类已有同名工具，未覆盖。')
                folder.mkdir(exist_ok=True)
                target.mkdir(exist_ok=False)
                made_directory = True
                wrapper = 'from Zion_NewScript import run_saved\nrun_saved({})\n'.format(
                    ascii(source.relative_to(root).as_posix()))
                for path, data in ((source, text.encode('utf-8')), (launcher, wrapper.encode('ascii'))):
                    with path.open('xb') as stream:
                        created.append(path)
                        stream.write(data)
                connection.execute('INSERT INTO PlugIn_Info(uuid,objectName,filePath,iconsFile,colour,favorites,type,help) '
                                   'VALUES(?,?,?,?,?,?,?,?)',
                                   (key, title, launcher.relative_to(root).as_posix(), '', '', 0, category,
                                    '本机脚本：'+source.relative_to(root).as_posix()))
        except Exception:
            for path in reversed(created):
                path.unlink()
            if made_directory:
                target.rmdir()
            raise
    return source


def run_saved(relative):
    from Zion_ToolsMenu import find_hh
    root = find_hh()
    if root is None:
        raise OSError('未找到本机工具库。')
    base = root/FOLDER
    source = (root/relative).resolve(strict=True)
    if base not in source.parents:
        raise OSError('脚本不在当前工具库：'+relative)
    text = source.read_text(encoding='utf-8-sig')
    if source.suffix.casefold() == '.mel':
        return mel.eval(text)
    if source.suffix.casefold() != '.py':
        raise ValueError('不支持的脚本类型：'+str(source))
    before = list(sys.path)
    try:
        sys.path[:0] = [str(source.parent), str(root/'tools')]
        exec(compile(text, str(source), 'exec'), {'__name__': '__main__', '__file__': str(source)})
    finally:
        sys.path[:] = before


class NewScriptDialog(QtWidgets.QDialog):
    def __init__(self, root, panel):
        super().__init__(panel)
        self.setObjectName('ZionNewScriptDialog')
        self.setWindowTitle('ZionTools · 新建脚本')
        self.resize(560, 430)
        self.root = root
        self.saved = None
        self.name = QtWidgets.QLineEdit(self)
        self.name.setObjectName('ZionNewScriptName')
        self.kind = QtWidgets.QComboBox(self)
        self.kind.setObjectName('ZionNewScriptLanguage')
        self.kind.addItems(TYPES)
        self.category = QtWidgets.QComboBox(self)
        for key, label in categories(root):
            self.category.addItem(label, key)
        self.editor = QtWidgets.QPlainTextEdit(self)
        self.editor.setObjectName('ZionNewScriptSource')
        self.editor.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        self.editor.setPlaceholderText('在这里粘贴 Python 或 MEL 脚本。保存时不会运行代码。')
        self.status = QtWidgets.QLabel(self)
        self.status.setObjectName('ZionNewScriptError')
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel, parent=self)
        buttons.button(QtWidgets.QDialogButtonBox.Save).setText('保存')
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self.submit)
        buttons.rejected.connect(self.reject)
        form = QtWidgets.QFormLayout()
        form.addRow('脚本名称：', self.name)
        form.addRow('脚本类型：', self.kind)
        form.addRow('脚本分类：', self.category)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.editor, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)

    def submit(self):
        try:
            self.saved = save_script(self.root, self.name.text(), self.kind.currentText(), self.editor.toPlainText(),
                                     self.category.currentData())
        except SyntaxError as error:
            self.status.setText('Python 第 {} 行第 {} 列：{}\n脚本未保存，请修正后重试。'.format(
                error.lineno or 1, error.offset or 1, error.msg))
        except (ValueError, OSError, sqlite3.Error) as error:
            self.status.setText('脚本未保存：'+str(error))
        else:
            self.accept()


def open_dialog(panel):
    from maya import cmds
    from Zion_HHPanel import refresh
    from Zion_ToolsMenu import find_hh
    root = find_hh()
    if root is None:
        cmds.warning('[ZionTools] 未找到本机工具库。')
        return
    try:
        dialog = NewScriptDialog(root, panel)
    except (ValueError, OSError, sqlite3.Error) as error:
        cmds.warning('[ZionTools] 无法新建脚本：'+str(error))
        return
    dialog.exec() if QT_MAJOR == 6 else dialog.exec_()
    if dialog.saved is not None:
        refresh(panel)
        print('[ZionTools] 已保存脚本：'+str(dialog.saved))
    dialog.deleteLater()


def bind_new_script(panel, settings):
    action = panel.findChild(QAction, 'action_newScript')
    if action is not None:
        if action.property('zionNewScriptRevision') == 1:
            return
        action.triggered.disconnect()
    elif settings is not None:
        action = settings.addAction('新建脚本')
        action.setObjectName('action_newScript')
    else:
        return
    action.triggered.connect(lambda *_: open_dialog(panel))
    action.setProperty('zionNewScriptRevision', 1)
