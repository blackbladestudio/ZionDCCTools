"""Maya UI: import export_adv_bodyrig; export_adv_bodyrig.show().
CLI remains: mayapy export_adv_bodyrig.py --source rig.ma --output rig.bodyrig.
"""
import os, sys, json, shutil, subprocess, tempfile, time, importlib.util
from pathlib import Path
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path: sys.path.insert(0, str(HERE))
UI_VERSION = '2022-2024-export-native-aux-r5-wyktools'

def _qt():
    try:
        from PySide2 import QtCore, QtGui, QtWidgets
        from shiboken2 import wrapInstance
    except ImportError:
        from PySide6 import QtCore, QtGui, QtWidgets
        from shiboken6 import wrapInstance
    return QtCore, QtGui, QtWidgets, wrapInstance

def _maya_parent():
    from maya import cmds
    if cmds.about(batch=True): return None
    from maya import OpenMayaUI
    pointer = OpenMayaUI.MQtUtil.mainWindow()
    _, _, widgets, wrap = _qt()
    return wrap(int(pointer), widgets.QWidget) if pointer else None

def _panel_class():
    QtCore, QtGui, QtWidgets, _ = _qt()
    class ExportPanel(QtWidgets.QDialog):
        def __init__(self, parent=None):
            super(ExportPanel, self).__init__(parent)
            from maya import cmds
            self.setObjectName('ADVBodyRigExportPanel')
            self.setProperty('advExportVersion', UI_VERSION)
            self.setProperty('advExportFolder', str(HERE))
            self.setWindowTitle('ADV BodyRig 导出')
            self.setFont(QtGui.QFont('Microsoft YaHei UI', 9))
            self.resize(620, 580)
            self.process = self.session = self.log_stream = self.last_result = None
            self.log_offset = 0
            self.cancelled = False
            layout = QtWidgets.QVBoxLayout(self)
            intro = QtWidgets.QLabel('将 ADV 身体绑定导出为 .bodyrig，供 Max 加载器使用。\n后台分析期间可以继续使用 Maya，当前场景不会被替换。')
            intro.setWordWrap(True); layout.addWidget(intro)
            group = QtWidgets.QGroupBox('导出来源'); box = QtWidgets.QVBoxLayout(group)
            self.current_scene = QtWidgets.QRadioButton('当前场景（包含未保存的修改）')
            self.scene_file = QtWidgets.QRadioButton('已有 Maya ASCII 场景文件（.ma）')
            self.current_scene.setChecked(True)
            box.addWidget(self.current_scene); box.addWidget(self.scene_file)
            self.source = QtWidgets.QLineEdit(); self.source.setPlaceholderText('选择 .ma 场景文件')
            self.source_button = QtWidgets.QPushButton('选择场景…')
            self.source_button.clicked.connect(self.choose_source)
            row = QtWidgets.QHBoxLayout(); row.addWidget(self.source, 1); row.addWidget(self.source_button); box.addLayout(row)
            layout.addWidget(group)
            self.include_mesh = QtWidgets.QCheckBox('同时导出 Mesh 和蒙皮（供 Max 原生 Skin 使用）')
            self.include_mesh.setChecked(True); layout.addWidget(self.include_mesh)
            scene_name = cmds.file(query=True, sceneName=True) or ''
            stem = Path(scene_name).stem if scene_name else 'Character'
            base = Path(scene_name).parent if scene_name else Path(cmds.workspace(query=True, rootDirectory=True))
            self.source.setText(scene_name if scene_name.lower().endswith('.ma') else '')
            self.output = QtWidgets.QLineEdit(str(base / (stem + '.bodyrig')))
            self.output_button = QtWidgets.QPushButton('保存位置…'); self.output_button.clicked.connect(self.choose_output)
            group = QtWidgets.QGroupBox('导出文件'); box = QtWidgets.QHBoxLayout(group)
            box.addWidget(self.output, 1); box.addWidget(self.output_button); layout.addWidget(group)
            current_mayapy = Path(sys.executable).resolve().parent / ('mayapy.exe' if os.name == 'nt' else 'mayapy')
            self.mayapy = QtWidgets.QLineEdit(str(current_mayapy))
            self.mayapy_button = QtWidgets.QPushButton('选择 mayapy…'); self.mayapy_button.clicked.connect(self.choose_mayapy)
            group = QtWidgets.QGroupBox('Maya 后台（支持 2022 / 2024）'); box = QtWidgets.QHBoxLayout(group)
            box.addWidget(self.mayapy, 1); box.addWidget(self.mayapy_button); layout.addWidget(group)
            hint = QtWidgets.QLabel('当前适配：root 骨架、MotionSystem、DeformationSystem；Hair 分支不导出。')
            hint.setWordWrap(True); layout.addWidget(hint)
            self.status = QtWidgets.QLabel('准备导出'); layout.addWidget(self.status)
            self.progress = QtWidgets.QProgressBar(); self.progress.setRange(0, 1); self.progress.setValue(0)
            self.progress.setTextVisible(False); layout.addWidget(self.progress)
            self.log = QtWidgets.QPlainTextEdit(); self.log.setReadOnly(True)
            self.log.setPlaceholderText('导出信息和错误原因会显示在这里。'); layout.addWidget(self.log, 1)
            row = QtWidgets.QHBoxLayout()
            self.open_folder_button = QtWidgets.QPushButton('打开输出文件夹'); self.open_folder_button.setEnabled(False)
            self.open_folder_button.clicked.connect(self.open_folder); row.addWidget(self.open_folder_button); row.addStretch()
            self.cancel_button = QtWidgets.QPushButton('取消导出'); self.cancel_button.setEnabled(False)
            self.cancel_button.clicked.connect(self.cancel); row.addWidget(self.cancel_button)
            self.export_button = QtWidgets.QPushButton('导出 BodyRig'); self.export_button.setDefault(True)
            self.export_button.clicked.connect(self.export); row.addWidget(self.export_button); layout.addLayout(row)
            self.timer = QtCore.QTimer(self); self.timer.setInterval(200); self.timer.timeout.connect(self.poll)
            self.current_scene.toggled.connect(self.source_mode_changed); self.source_mode_changed()

        def source_mode_changed(self):
            enabled = self.scene_file.isChecked() and self.process is None
            self.source.setEnabled(enabled); self.source_button.setEnabled(enabled)

        def choose_source(self):
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, '选择 ADV 场景', self.source.text(), 'Maya ASCII (*.ma)')
            if path:
                self.source.setText(path); self.output.setText(str(Path(path).with_suffix('.bodyrig')))

        def choose_output(self):
            path, _ = QtWidgets.QFileDialog.getSaveFileName(self, '保存 BodyRig', self.output.text(), 'BodyRig (*.bodyrig)')
            if path: self.output.setText(path if path.lower().endswith('.bodyrig') else path + '.bodyrig')

        def choose_mayapy(self):
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, '选择 Maya 2022 / 2024 的 mayapy', self.mayapy.text(), 'mayapy (mayapy.exe);;所有文件 (*)')
            if path: self.mayapy.setText(path)

        def set_running(self, running):
            for widget in (self.current_scene, self.scene_file, self.output, self.output_button, self.mayapy, self.mayapy_button, self.export_button, self.include_mesh):
                widget.setEnabled(not running)
            self.cancel_button.setEnabled(running)
            self.open_folder_button.setEnabled(not running and self.last_result is not None)
            self.source_mode_changed(); self.progress.setRange(0, 0 if running else 1)

        @staticmethod
        def signature(path):
            if not path.exists(): return None
            info = path.stat(); return (info.st_size, info.st_mtime_ns)

        def export(self):
            if self.process is not None: return
            from maya import cmds
            try:
                value = self.output.text().strip()
                if not value: raise ValueError('请选择导出文件的保存位置。')
                target = Path(value).expanduser().resolve()
                if target.suffix.lower() != '.bodyrig': target = Path(str(target) + '.bodyrig')
                if target.exists() and not target.is_file(): raise ValueError('保存位置是文件夹，请指定 .bodyrig 文件名。')
                mayapy = Path(self.mayapy.text().strip()).expanduser()
                if not mayapy.is_file() or mayapy.name.lower() not in ('mayapy.exe', 'mayapy'):
                    raise ValueError('请指定 Maya 2022 或 2024 安装目录中的 mayapy.exe。')
                source = None
                if self.scene_file.isChecked():
                    source = Path(self.source.text().strip()).expanduser().resolve()
                    if not source.is_file() or source.suffix.lower() != '.ma':
                        raise ValueError('请选择存在的 .ma 文件。已有 .mb 场景请打开后使用“当前场景”导出。')
                else:
                    missing = [n for n in ('root', 'MotionSystem', 'DeformationSystem') if not cmds.objExists(n)]
                    if missing: raise ValueError('当前场景缺少 ADV 身体绑定节点：' + '、'.join(missing) + '。请先打开角色绑定场景。')
                self.original_target_signature = self.signature(target)
                if target.exists():
                    answer = QtWidgets.QMessageBox.question(self, '替换已有导出文件', '此文件已存在：\n{}\n\n导出成功后替换它？'.format(target), QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
                    if answer != QtWidgets.QMessageBox.Yes: return
                self.log.clear(); self.last_result = None; self.cancelled = False
                self.target = target; self.output.setText(str(target))
                self.session = Path(tempfile.mkdtemp(prefix='adv_bodyrig_export_'))
                if source is None:
                    self.status.setText('正在创建当前场景快照…')
                    scene_name = cmds.file(query=True, sceneName=True) or 'Character.ma'
                    source = self.session / (Path(scene_name).stem + '.ma')
                    from maya_export_source import snapshot_body
                    removed = snapshot_body(cmds, source,include_mesh=self.include_mesh.isChecked())
                    self.log.appendPlainText('已创建身体绑定快照；未保存修改包含在本次导出中。')
                    if removed: self.log.appendPlainText('已忽略 {} 项未使用的旧插件记录。'.format(len(removed)))
                from maya_environment import maya_environment
                self.staged_output = self.session / target.name; self.log_path = self.session / 'export.log'
                self.log_stream = self.log_path.open('wb'); self.log_offset = 0
                environment = maya_environment(str(mayapy), self.session)
                environment['PYTHONIOENCODING'] = 'utf-8'
                from maya_export_source import export_command
                command = export_command(mayapy, HERE / 'export_adv_bodyrig_worker.py', source, self.staged_output,self.include_mesh.isChecked())
                self.process = subprocess.Popen(command,
                    cwd=str(self.session), env=environment, stdout=self.log_stream, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                self.set_running(True); self.status.setText('正在后台分析绑定并导出…')
                self.log.appendPlainText('使用后台：' + str(mayapy))
                self.log.appendPlainText('导出完成后保存到：' + str(target) + '\n'); self.timer.start()
            except Exception as exc:
                if self.log_stream is not None: self.log_stream.close(); self.log_stream = None
                self.process = None; self.set_running(False); self.progress.setValue(0)
                self.status.setText('无法开始导出'); self.log.appendPlainText(str(exc))

        def read_log(self):
            with self.log_path.open('rb') as stream:
                stream.seek(self.log_offset); data = stream.read()
            # Maya's native messages use the Windows code page; Python prints UTF-8.
            if self.process is not None and self.process.poll() is None:
                end = data.rfind(b'\n')
                data = data[:end + 1] if end >= 0 else b''
            lines = []
            for line in data.splitlines(keepends=True):
                try: lines.append(line.decode('utf-8'))
                except UnicodeDecodeError: lines.append(line.decode('mbcs' if os.name == 'nt' else 'utf-8', errors='replace'))
            text = ''.join(lines)
            self.log_offset += len(data)
            if text:
                cursor = self.log.textCursor(); cursor.movePosition(QtGui.QTextCursor.End); cursor.insertText(text)
                self.log.setTextCursor(cursor); self.log.ensureCursorVisible()

        def poll(self):
            if self.process is None: return
            self.read_log(); code = self.process.poll()
            if code is None:
                if self.cancelled and time.monotonic() - self.cancel_started > 3: self.process.kill()
                return
            self.timer.stop(); self.log_stream.close(); self.log_stream = None; self.read_log(); self.process = None
            succeeded = False
            try:
                if self.cancelled:
                    self.status.setText('已取消导出；原有文件保持不变'); return
                if code != 0 or not self.staged_output.is_file():
                    raise RuntimeError('导出失败，请查看上方具体原因。日志：' + str(self.log_path))
                if self.signature(self.target) != self.original_target_signature:
                    raise RuntimeError('目标文件在导出过程中发生变化，未覆盖。已生成文件保留在：' + str(self.staged_output))
                from package_format import read_package
                package = read_package(self.staged_output)
                bindings = json.loads(package['bindings.json'])
                self.target.parent.mkdir(parents=True, exist_ok=True)
                handle, tmp = tempfile.mkstemp(prefix='.' + self.target.stem + '_', suffix='.tmp', dir=str(self.target.parent)); os.close(handle)
                try:
                    shutil.copyfile(str(self.staged_output), tmp); os.replace(tmp, str(self.target))
                finally:
                    if os.path.exists(tmp): os.unlink(tmp)
                self.last_result = str(self.target); succeeded = True
                manifest=json.loads(package['manifest.json'])
                self.status.setText('导出成功：{} 个控制器 · {} 根骨骼 · {} 个 Mesh'.format(len(bindings['controls']), len(bindings['output_bones']),manifest.get('meshes',0)))
                self.log.appendPlainText('\n已保存：' + str(self.target)); self.log.appendPlainText('详细日志：' + str(self.log_path))
            except Exception as exc:
                self.status.setText('导出未完成'); self.log.appendPlainText(str(exc))
            finally:
                self.set_running(False); self.progress.setValue(1 if succeeded else 0)

        def cancel(self):
            if self.process is not None and not self.cancelled:
                self.cancelled = True; self.cancel_started = time.monotonic(); self.cancel_button.setEnabled(False)
                self.status.setText('正在取消导出…')
                if self.process.poll() is None: self.process.terminate()

        def open_folder(self):
            if self.last_result: QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(Path(self.last_result).parent)))

        def closeEvent(self, event):
            if self.process is not None:
                self.status.setText('导出仍在进行，请完成导出或先点击“取消导出”。'); event.ignore()
            else: event.accept()
    return ExportPanel

def show():
    global ADV_BODYRIG_EXPORT_PANEL
    _, _, widgets, _ = _qt()
    for widget in widgets.QApplication.allWidgets():
        if isinstance(widget, widgets.QDialog) and widget.objectName() == 'ADVBodyRigExportPanel':
            if (widget.property('advExportVersion') != UI_VERSION or widget.property('advExportFolder') != str(HERE)) and getattr(widget, 'process', None) is None:
                widget.close(); widget.setObjectName('ADVBodyRigExportPanelRetired'); widget.deleteLater(); continue
            widget.show(); widget.raise_(); widget.activateWindow(); ADV_BODYRIG_EXPORT_PANEL = widget; return widget
    # A fresh launcher must not inherit helpers imported from an older tool copy.
    for name in ('maya_environment', 'maya_export_source', 'maya_mesh_export', 'package_format'):
        spec = importlib.util.spec_from_file_location(name, str(HERE / (name + '.py')))
        module = importlib.util.module_from_spec(spec); sys.modules[name] = module; spec.loader.exec_module(module)
    ADV_BODYRIG_EXPORT_PANEL = _panel_class()(_maya_parent())
    ADV_BODYRIG_EXPORT_PANEL.show(); ADV_BODYRIG_EXPORT_PANEL.raise_()
    return ADV_BODYRIG_EXPORT_PANEL

def onMayaDroppedPythonFile(*args):
    return show()

if __name__ == '__main__':
    if any(flag in sys.argv for flag in ('--source', '--output', '--help', '-h')):
        import runpy
        runpy.run_path(str(HERE / 'export_adv_bodyrig_worker.py'), run_name='__main__')
    else: show()
