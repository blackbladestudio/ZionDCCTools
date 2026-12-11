# -*- coding: utf-8 -*-
"""相机相对运动一键导出 FBX：Maya 面板入口。

将当前场景中的相机动画转换为相对指定 Root 骨骼的运动（默认绕 Y 轴旋转 180° 归正朝向），
并单独导出为干净的相机 FBX，默认清理全部临时节点，不污染原 Maya 场景。
"""
import importlib
import os
import subprocess
import sys

import maya.OpenMayaUI as omui
import maya.mel as mel

try:
	from PySide2 import QtCore, QtGui, QtWidgets
	from shiboken2 import wrapInstance
except ImportError:  # Maya 2025+
	from PySide6 import QtCore, QtGui, QtWidgets
	from shiboken6 import wrapInstance

from Animation import ZionCameraExportCore as core
from Animation import ZionCameraExportMaya as mayaio

ZionMenuName = u"相机相对运动导出 (FBX)"
ZionMenuOrder = 10

_window = None


def _maya_main_window():
	ptr = omui.MQtUtil.mainWindow()
	return wrapInstance(int(ptr), QtWidgets.QWidget) if ptr else None


def _open_folder_in_explorer(file_or_dir_path):
	if not file_or_dir_path:
		return
	path = os.path.abspath(file_or_dir_path)
	if os.path.isfile(path) and sys.platform.startswith("win"):
		subprocess.Popen(["explorer", "/select,", path])
		return
	folder = path if os.path.isdir(path) else os.path.dirname(path)
	if folder and os.path.isdir(folder):
		if sys.platform.startswith("win"):
			os.startfile(folder)


class ZionCameraExportWindow(QtWidgets.QDialog):
	"""相机相对运动一键导出面板。"""

	def __init__(self, parent=None):
		super(ZionCameraExportWindow, self).__init__(parent)
		self.setWindowTitle(u"Zion %s v%s" % (ZionMenuName, core.TOOL_VERSION))
		self.setMinimumWidth(560)
		self.setWindowFlags(self.windowFlags() & ~QtCore.Qt.WindowContextHelpButtonHint)

		self._last_output_path = ""
		self._updating_ui = False

		self._build_ui()
		self._refresh_scene()

	def _build_ui(self):
		root_layout = QtWidgets.QVBoxLayout(self)
		root_layout.setSpacing(10)

		# 顶部场景信息条
		header_row = QtWidgets.QHBoxLayout()
		self.scene_label = QtWidgets.QLabel(u"当前场景：-")
		self.scene_label.setStyleSheet("color: #cfd8dc; font-weight: bold;")
		self.refresh_btn = QtWidgets.QPushButton(u"刷新场景")
		self.refresh_btn.setFixedWidth(88)
		self.refresh_btn.clicked.connect(self._refresh_scene)
		header_row.addWidget(self.scene_label, 1)
		header_row.addWidget(self.refresh_btn)
		root_layout.addLayout(header_row)

		# 未加载引用告警条（如主角 Reference 路径变更导致未加载，避免误选怪物 root）
		self.ref_warn_frame = QtWidgets.QFrame()
		self.ref_warn_frame.setStyleSheet(
			"QFrame { background-color: #4a2f12; border: 1px solid #d9822b; border-radius: 4px; }"
			"QLabel { color: #ffd699; border: none; }"
		)
		ref_warn_layout = QtWidgets.QHBoxLayout(self.ref_warn_frame)
		ref_warn_layout.setContentsMargins(8, 6, 8, 6)
		self.ref_warn_label = QtWidgets.QLabel(u"")
		self.ref_warn_label.setWordWrap(True)
		self.ref_editor_btn = QtWidgets.QPushButton(u"打开 Reference Editor")
		self.ref_editor_btn.setFixedWidth(135)
		self.ref_editor_btn.clicked.connect(lambda: mel.eval("ReferenceEditor"))
		ref_warn_layout.addWidget(self.ref_warn_label, 1)
		ref_warn_layout.addWidget(self.ref_editor_btn)
		self.ref_warn_frame.setVisible(False)
		root_layout.addWidget(self.ref_warn_frame)

		# 1. 节点选择
		node_group = QtWidgets.QGroupBox(u"1. 场景节点（自动识别，也可点击拾取当前选中）")
		node_grid = QtWidgets.QGridLayout(node_group)
		node_grid.setColumnStretch(1, 1)

		self.camera_combo = QtWidgets.QComboBox()
		self.camera_combo.setMinimumHeight(26)
		self.pick_cam_btn = QtWidgets.QPushButton(u"拾取选中")
		self.pick_cam_btn.setFixedWidth(80)
		self.pick_cam_btn.clicked.connect(self._pick_camera)

		self.root_combo = QtWidgets.QComboBox()
		self.root_combo.setMinimumHeight(26)
		self.pick_root_btn = QtWidgets.QPushButton(u"拾取选中")
		self.pick_root_btn.setFixedWidth(80)
		self.pick_root_btn.clicked.connect(self._pick_root)

		node_grid.addWidget(QtWidgets.QLabel(u"源相机："), 0, 0)
		node_grid.addWidget(self.camera_combo, 0, 1)
		node_grid.addWidget(self.pick_cam_btn, 0, 2)
		node_grid.addWidget(QtWidgets.QLabel(u"基准 Root："), 1, 0)
		node_grid.addWidget(self.root_combo, 1, 1)
		node_grid.addWidget(self.pick_root_btn, 1, 2)
		root_layout.addWidget(node_group)

		# 2. 帧范围与朝向
		space_group = QtWidgets.QGroupBox(u"2. 帧范围与相对坐标系")
		space_grid = QtWidgets.QGridLayout(space_group)

		self.start_spin = QtWidgets.QDoubleSpinBox()
		self.start_spin.setRange(-1000000.0, 1000000.0)
		self.start_spin.setDecimals(2)
		self.end_spin = QtWidgets.QDoubleSpinBox()
		self.end_spin.setRange(-1000000.0, 1000000.0)
		self.end_spin.setDecimals(2)
		self.timeline_btn = QtWidgets.QPushButton(u"读取时间轴")
		self.timeline_btn.setFixedWidth(88)
		self.timeline_btn.clicked.connect(self._sync_timeline)

		frame_row = QtWidgets.QHBoxLayout()
		frame_row.addWidget(self.start_spin)
		frame_row.addWidget(QtWidgets.QLabel(u"~"))
		frame_row.addWidget(self.end_spin)
		frame_row.addWidget(self.timeline_btn)

		self.yaw_spin = QtWidgets.QDoubleSpinBox()
		self.yaw_spin.setRange(-360.0, 360.0)
		self.yaw_spin.setDecimals(1)
		self.yaw_spin.setSingleStep(90.0)
		self.yaw_spin.setValue(core.DEFAULT_YAW_OFFSET)
		self.yaw_spin.setSuffix(u" °")
		self.yaw_spin.valueChanged.connect(self._on_yaw_changed)

		yaw_row = QtWidgets.QHBoxLayout()
		yaw_row.addWidget(self.yaw_spin)
		for preset_deg in (180.0, 0.0, -90.0, 90.0):
			btn = QtWidgets.QPushButton(u"%d°" % int(preset_deg))
			btn.setFixedWidth(48)
			btn.clicked.connect(lambda checked=False, deg=preset_deg: self.yaw_spin.setValue(deg))
			yaw_row.addWidget(btn)
		yaw_row.addStretch(1)

		space_grid.addWidget(QtWidgets.QLabel(u"导出帧范围："), 0, 0)
		space_grid.addLayout(frame_row, 0, 1)
		space_grid.addWidget(QtWidgets.QLabel(u"绕 Y 轴旋转："), 1, 0)
		space_grid.addLayout(yaw_row, 1, 1)
		root_layout.addWidget(space_group)

		# 3. 相机参数
		cam_group = QtWidgets.QGroupBox(u"3. 导出相机属性")
		cam_grid = QtWidgets.QGridLayout(cam_group)

		self.focal_mode_combo = QtWidgets.QComboBox()
		self.focal_mode_combo.addItem(u"固定焦距（推荐，默认 18mm）", core.FOCAL_MODE_FIXED)
		self.focal_mode_combo.addItem(u"继承源相机焦距（含缩放动画）", core.FOCAL_MODE_INHERIT)
		self.focal_mode_combo.currentIndexChanged.connect(self._on_focal_mode_changed)

		self.focal_spin = QtWidgets.QDoubleSpinBox()
		self.focal_spin.setRange(1.0, 5000.0)
		self.focal_spin.setDecimals(2)
		self.focal_spin.setValue(core.DEFAULT_FOCAL_LENGTH)
		self.focal_spin.setSuffix(u" mm")

		focal_row = QtWidgets.QHBoxLayout()
		focal_row.addWidget(self.focal_mode_combo, 1)
		focal_row.addWidget(self.focal_spin)

		self.focus_dist_spin = QtWidgets.QDoubleSpinBox()
		self.focus_dist_spin.setRange(0.1, 1000000.0)
		self.focus_dist_spin.setDecimals(1)
		self.focus_dist_spin.setValue(core.DEFAULT_FOCUS_DISTANCE)

		self.dof_check = QtWidgets.QCheckBox(u"开启景深 (Depth of Field)")
		self.dof_check.setChecked(False)

		dof_row = QtWidgets.QHBoxLayout()
		dof_row.addWidget(self.focus_dist_spin)
		dof_row.addWidget(self.dof_check)
		dof_row.addStretch(1)

		cam_grid.addWidget(QtWidgets.QLabel(u"焦距："), 0, 0)
		cam_grid.addLayout(focal_row, 0, 1)
		cam_grid.addWidget(QtWidgets.QLabel(u"聚焦距离："), 1, 0)
		cam_grid.addLayout(dof_row, 1, 1)
		root_layout.addWidget(cam_group)

		# 4. 输出设置
		out_group = QtWidgets.QGroupBox(u"4. 输出 FBX")
		out_layout = QtWidgets.QVBoxLayout(out_group)

		path_row = QtWidgets.QHBoxLayout()
		self.output_edit = QtWidgets.QLineEdit()
		self.output_edit.setPlaceholderText(u"选择或输入输出的 .fbx 完整路径")
		self.browse_btn = QtWidgets.QPushButton(u"浏览...")
		self.browse_btn.setFixedWidth(72)
		self.browse_btn.clicked.connect(self._browse_output)
		self.open_dir_btn = QtWidgets.QPushButton(u"打开目录")
		self.open_dir_btn.setFixedWidth(76)
		self.open_dir_btn.clicked.connect(self._open_output_dir)
		path_row.addWidget(self.output_edit, 1)
		path_row.addWidget(self.browse_btn)
		path_row.addWidget(self.open_dir_btn)
		out_layout.addLayout(path_row)

		opt_row = QtWidgets.QHBoxLayout()
		self.clean_temp_check = QtWidgets.QCheckBox(u"导出后清理临时节点（不污染当前场景）")
		self.clean_temp_check.setChecked(True)
		self.euler_filter_check = QtWidgets.QCheckBox(u"启用欧拉滤波（防翻转跳变）")
		self.euler_filter_check.setChecked(True)
		opt_row.addWidget(self.clean_temp_check)
		opt_row.addWidget(self.euler_filter_check)
		opt_row.addStretch(1)
		out_layout.addLayout(opt_row)
		root_layout.addWidget(out_group)

		# 主操作按钮
		self.export_btn = QtWidgets.QPushButton(u"一键导出相机 FBX")
		self.export_btn.setMinimumHeight(40)
		self.export_btn.setStyleSheet(
			"QPushButton { background-color: #2d7dd2; color: #ffffff; font-size: 14px; font-weight: bold; border-radius: 4px; }"
			"QPushButton:hover { background-color: #3a8ee6; }"
			"QPushButton:pressed { background-color: #2365ad; }"
			"QPushButton:disabled { background-color: #555555; color: #aaaaaa; }"
		)
		self.export_btn.clicked.connect(self._on_export)
		root_layout.addWidget(self.export_btn)

		# 状态日志
		self.log_edit = QtWidgets.QPlainTextEdit()
		self.log_edit.setReadOnly(True)
		self.log_edit.setMaximumHeight(110)
		self.log_edit.setPlaceholderText(u"点击上方按钮后，这里将显示烘焙与导出进度...")
		root_layout.addWidget(self.log_edit)

	def _append_log(self, text):
		self.log_edit.appendPlainText(text)
		QtWidgets.QApplication.processEvents()

	def _refresh_scene(self):
		self._updating_ui = True
		try:
			info = mayaio.scan_scene()
			scene_name = os.path.basename(info.scene_path) if info.scene_path else u"未保存场景"
			self.scene_label.setText(
				u"当前场景：%s  |  %.0f fps  |  %s-Up" % (scene_name, info.fps, info.up_axis.upper())
			)

			self.camera_combo.clear()
			for cam in info.cameras:
				tags = []
				if cam["is_animated"]:
					tags.append(u"带动画")
				if cam["is_ortho"]:
					tags.append(u"正交")
				label = cam["display"]
				if tags:
					label += u"  [%s]" % u"/".join(tags)
				self.camera_combo.addItem(label, cam["path"])

			self.root_combo.clear()
			for root in info.roots:
				kind = u"骨骼" if root.get("node_type") == "joint" else u"控制器"
				label = u"%s  [%s]" % (root["display"], kind)
				self.root_combo.addItem(label, root["path"])

			if info.unloaded_references:
				names = [r["node"] for r in info.unloaded_references]
				files = [r["file"] for r in info.unloaded_references if r.get("file")]
				msg = u"检测到未加载的引用：%s（若需以该角色为基准，请先在 Reference Editor 中重新加载/指向正确路径后再点“刷新场景”）" % u", ".join(names)
				if files:
					msg += u"\n引用路径：%s" % u"; ".join(files)
				self.ref_warn_label.setText(msg)
				self.ref_warn_frame.setVisible(True)
			else:
				self.ref_warn_frame.setVisible(False)

			self.start_spin.setValue(info.start_frame)
			self.end_spin.setValue(info.end_frame)

			suggested = core.suggest_output_path(info.scene_path, self.yaw_spin.value())
			self.output_edit.setText(suggested)
		finally:
			self._updating_ui = False

	def _sync_timeline(self):
		info = mayaio.scan_scene()
		self.start_spin.setValue(info.start_frame)
		self.end_spin.setValue(info.end_frame)

	def _set_combo_node(self, combo, node_path, display_suffix=""):
		for i in range(combo.count()):
			if combo.itemData(i) == node_path:
				combo.setCurrentIndex(i)
				return
		label = core.display_node_name(node_path) + display_suffix
		combo.insertItem(0, label, node_path)
		combo.setCurrentIndex(0)

	def _pick_camera(self):
		cam = mayaio.get_selected_camera()
		if not cam:
			QtWidgets.QMessageBox.warning(self, ZionMenuName, u"请先在视口或大纲视图中选中一个相机节点。")
			return
		self._set_combo_node(self.camera_combo, cam, u"  [手动拾取]")

	def _pick_root(self):
		root = mayaio.get_selected_root()
		if not root:
			QtWidgets.QMessageBox.warning(self, ZionMenuName, u"请先在视口或大纲视图中选中一个骨骼或 Transform 节点。")
			return
		self._set_combo_node(self.root_combo, root, u"  [手动拾取]")

	def _on_yaw_changed(self, value):
		if self._updating_ui:
			return
		current_path = self.output_edit.text().strip()
		if current_path:
			self.output_edit.setText(core.update_filename_yaw_suffix(current_path, value))

	def _on_focal_mode_changed(self):
		mode = self.focal_mode_combo.currentData()
		self.focal_spin.setEnabled(mode == core.FOCAL_MODE_FIXED)

	def _browse_output(self):
		current = self.output_edit.text().strip()
		path, _ = QtWidgets.QFileDialog.getSaveFileName(
			self,
			u"选择相机 FBX 输出路径",
			current,
			u"FBX 文件 (*.fbx)",
		)
		if path:
			if not path.lower().endswith(".fbx"):
				path += ".fbx"
			self.output_edit.setText(os.path.normpath(path))

	def _open_output_dir(self):
		target = self._last_output_path or self.output_edit.text().strip()
		if not target:
			return
		_open_folder_in_explorer(target)

	def _build_config(self):
		return core.ExportConfig(
			source_camera=self.camera_combo.currentData() or "",
			reference_root=self.root_combo.currentData() or "",
			output_path=self.output_edit.text().strip(),
			start_frame=self.start_spin.value(),
			end_frame=self.end_spin.value(),
			yaw_offset_deg=self.yaw_spin.value(),
			focal_length_mode=self.focal_mode_combo.currentData(),
			focal_length=self.focal_spin.value(),
			focus_distance=self.focus_dist_spin.value(),
			enable_dof=self.dof_check.isChecked(),
			inherit_film_back=True,
			export_camera_name=core.DEFAULT_EXPORT_CAMERA_NAME,
			keep_temp_nodes=not self.clean_temp_check.isChecked(),
			apply_euler_filter=self.euler_filter_check.isChecked(),
		)

	def _on_export(self):
		config = self._build_config()
		errors = core.validate_config(config)
		if errors:
			QtWidgets.QMessageBox.warning(self, ZionMenuName, "\n".join(errors))
			return

		self.log_edit.clear()
		self.export_btn.setEnabled(False)
		try:
			result = mayaio.export_relative_camera_fbx(config, progress_cb=self._append_log)
			self._last_output_path = result.output_path
			size_kb = result.file_size_bytes / 1024.0
			summary = (
				u"导出成功！\n"
				u"文件：%s\n"
				u"帧范围：%g ~ %g（共 %d 帧，%.1f KB）\n"
				u"基准 Root：%s | 绕 Y 旋转：%g°"
				% (
					result.output_path,
					result.start_frame,
					result.end_frame,
					result.frame_count,
					size_kb,
					core.display_node_name(result.reference_root),
					result.yaw_offset_deg,
				)
			)
			self._append_log(u"完成：" + result.output_path)
			QtWidgets.QMessageBox.information(self, ZionMenuName, summary)
		except Exception as exc:
			self._append_log(u"失败：%s" % exc)
			QtWidgets.QMessageBox.critical(self, ZionMenuName, u"导出失败：\n%s" % exc)
		finally:
			self.export_btn.setEnabled(True)


def ZionToolMain():
	"""菜单入口。每次打开前 reload 核心模块，保证改动立即生效。"""
	global _window
	importlib.reload(core)
	importlib.reload(mayaio)
	if _window is not None:
		try:
			_window.close()
			_window.deleteLater()
		except RuntimeError:
			pass
	_window = ZionCameraExportWindow(_maya_main_window())
	_window.show()
	_window.raise_()
	_window.activateWindow()


if __name__ == "__main__":
	ZionToolMain()
