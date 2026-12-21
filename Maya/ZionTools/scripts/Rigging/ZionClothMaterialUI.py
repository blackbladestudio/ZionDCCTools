# -*- coding: utf-8 -*-
"""模拟面料编辑器。所有修改使用当前代理的撤销事务，预览不改渲染材质。"""
from collections import Counter

try:
	from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
except ImportError:
	from PySide2 import QtCore as C, QtGui as G, QtWidgets as W
if __package__:
	from . import ZionClothMaterials as mat
else:
	import ZionClothMaterials as mat


class MaterialEditor(W.QWidget):
	def __init__(self, window, workspace):
		super().__init__()
		self.host, self.workspace = window, workspace
		self.node, self.state = "", None
		self._shown = None
		self.catalog, self.error = {}, ""
		try:
			self.catalog = mat.load_catalog()
		except (ValueError, KeyError, OSError, TypeError) as exc:
			self.error = "面料库不可用。%s" % exc
		root = W.QVBoxLayout(self)
		root.setSpacing(9)
		self.title = W.QLabel()
		self.title.setProperty("kind", "section")
		self.title.setWordWrap(True)
		root.addWidget(self.title)

		def box(title):
			group = W.QGroupBox(title)
			root.addWidget(group)
			return W.QVBoxLayout(group)

		def buttons(layout, *actions):
			line = W.QHBoxLayout()
			items = []
			for label, action in actions:
				button = W.QPushButton(label)
				button.clicked.connect(lambda checked=False, op=action: self.run(op))
				line.addWidget(button)
				items.append(button)
			layout.addLayout(line)
			return items

		library = box("面料库")
		filters = W.QHBoxLayout()
		self.category = W.QComboBox()
		self.category.setToolTip("一级分类 · 选择全部面料可跨类搜索")
		self.category.setAccessibleName("面料一级分类")
		filters.addWidget(self.category)
		self.search = W.QLineEdit()
		self.search.setPlaceholderText("搜索面料、工艺、部位或 ID")
		self.search.setClearButtonEnabled(True)
		filters.addWidget(self.search, 1)
		library.addLayout(filters)
		self.presets = W.QComboBox()
		self.presets.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
		self.presets.setMinimumContentsLength(10)
		library.addWidget(self.presets)
		self.note = W.QLabel()
		self.note.setWordWrap(True)
		library.addWidget(self.note)
		self.presets.currentIndexChanged.connect(self.describe)
		self.apply_preset = buttons(library, ("应用所选面料", "choose"))[0]
		self.search.textChanged.connect(self.filter)
		self.category.currentIndexChanged.connect(self.filter)
		self.populate_categories()
		self.info = W.QLabel()
		self.info.setWordWrap(True)
		library.addWidget(self.info)

		controls = box("美术微调  ·  1 倍为预设值")
		self.knobs = {}
		for key, _ in mat.KNOBS:
			line = W.QHBoxLayout()
			label = W.QLabel(key)
			label.setMinimumWidth(62)
			line.addWidget(label)
			slider = W.QSlider(C.Qt.Horizontal)
			slider.setRange(10, 300)
			value = W.QDoubleSpinBox()
			value.setRange(.1, 3)
			value.setSingleStep(.05)
			value.setKeyboardTracking(False)
			value.setSuffix(" ×")
			slider.valueChanged.connect(lambda x, v=value: self.sync(v, x / 100.0))
			slider.sliderReleased.connect(lambda k=key: self.run("knob", k))
			slider.actionTriggered.connect(lambda _, k=key, s=slider: self.key_slide(k, s))
			value.valueChanged.connect(lambda x, k=key: self.run("knob", k))
			line.addWidget(slider, 1)
			line.addWidget(value)
			controls.addLayout(line)
			self.knobs[key] = (slider, value)
		buttons(controls, ("还原微调", "reset"), ("清除精确值", "clear"))
		toggle = W.QPushButton("高级参数  ·  勾选后锁定精确值")
		toggle.setCheckable(True)
		root.addWidget(toggle)
		grid = W.QWidget()
		form = W.QGridLayout(grid)
		self.advanced = {}
		for i, (key, label) in enumerate(zip(mat.FIELDS, mat.LABELS)):
			lock = W.QCheckBox(label)
			lock.setToolTip(key)
			value = W.QDoubleSpinBox()
			value.setDecimals(9)
			value.setRange(0.000000001 if key == "Density" else 0, 1 if key in ("globalDamping", "BucklingRatio") else 1e8)
			value.setKeyboardTracking(False)
			value.setSingleStep(.001)
			lock.clicked.connect(lambda _, k=key: self.run("exact", k))
			value.valueChanged.connect(lambda _, k=key: self.run("exact", k))
			form.addWidget(lock, i, 0)
			form.addWidget(value, i, 1)
			self.advanced[key] = (lock, value)
		grid.hide()
		toggle.toggled.connect(grid.setVisible)
		root.addWidget(grid)
		self.status = W.QLabel()
		self.status.setWordWrap(True)
		self.status.setProperty("kind", "warn")
		root.addWidget(self.status)
		buttons(root, ("取消材质", "remove"))
		root.addStretch(1)

	def sync(self, widget, value):
		previous = widget.blockSignals(True)
		widget.setValue(value)
		widget.blockSignals(previous)

	def key_slide(self, key, slider):
		if not slider.isSliderDown():
			self.sync(self.knobs[key][1], slider.sliderPosition()/100.0)
			self.run("knob", key)

	def populate_categories(self):
		active = self.category.currentData()
		self.category.blockSignals(True)
		self.category.clear()
		self.category.addItem("全部面料 (%d)" % len(self.catalog), "")
		for name, count in Counter(p["category"] for p in self.catalog.values()).most_common():
			self.category.addItem("%s (%d)" % (name, count), name)
		self.category.setCurrentIndex(max(0, self.category.findData(active)))
		self.category.blockSignals(False)
		self.filter()

	def filter(self, *_):
		category = self.category.currentData()
		text = self.search.text().strip().casefold()
		selected = self.presets.currentData()
		self.presets.blockSignals(True)
		self.presets.clear()
		for k, v in self.catalog.items():
			if category and v["category"] != category:
				continue
			if text in " ".join([v["name"], k, v["category"], v["group"]] + v["roles"]).casefold():
				self.presets.addItem("%s  ·  %g g/m²  ·  %s" % (v["name"], round(v["gsm"], 2), v["group"]), k)
		if selected and self.presets.findData(selected) >= 0:
			self.presets.setCurrentIndex(self.presets.findData(selected))
		self.presets.blockSignals(False)
		self.describe()

	def describe(self, *_):
		p = self.catalog.get(self.presets.currentData())
		self.apply_preset.setEnabled(bool(p))
		empty = "本类没有匹配面料，可切换到「全部面料」或清空搜索。" if self.category.currentData() else "没有匹配面料，请更换关键词。"
		self.note.setText(self.error or (("MD 原生" if p["source"] == "native" else "公开数据重建") +
			("  ·  有复核标记 " + ", ".join(p["review"]) if p["review"] else "") +
			("  ·  项目已校正" if p["correctionVersion"] else "  ·  Atlas 原值") + "\n" + p["preset"] if p else empty))

	def refresh(self, *_):
		node = self.host.current_sim()
		self.node, self.state = node, None
		self.title.setText(node.rsplit("|", 1)[-1] if node else "请在左侧选择模拟代理")
		self.status.setText(self.error)
		try:
			self.state = mat.read_state(node) if node else None
		except Exception as exc:
			self.status.setText(str(exc))
		row = self.state
		self.info.setText("当前面料  " + row["fabric"] if row else "为整个代理选择一种面料。")
		shown = (node, row["preset"]) if row else None
		if row and self._shown != shown:
			self.search.clear()
			p = self.catalog.get(row["preset"])
			if p and self.category.currentData():
				self.category.setCurrentIndex(self.category.findData(p["category"]))
			self.presets.setCurrentIndex(self.presets.findData(row["preset"]))
		self._shown = shown
		for key, (slider, value) in self.knobs.items():
			x = row["knobs"].get(key, 1) if row else 1
			for control in (slider, value):
				control.setEnabled(bool(row))
			self.sync(slider, round(x*100))
			self.sync(value, x)
		values = mat.effective(row) if row else {}
		for key, (lock, value) in self.advanced.items():
			lock.setEnabled(bool(row))
			lock.setChecked(bool(row and key in row["overrides"]))
			value.setEnabled(lock.isChecked())
			self.sync(value, values.get(key, 0))
			if row:
				value.setToolTip("%s\nAtlas %.9g  ·  基准 %.9g  ·  %s" % (key, row["base"][key], row["corrected"][key],
					"精确值" if lock.isChecked() else "跟随微调"))

	def run(self, op, key=None):
		try:
			self.change(op, key)
		except Exception as exc:
			self.refresh()
			self.status.setText(str(exc))
			self.host._set_status(str(exc), "err")

	def change(self, op, key):
		if not self.node or self.node != self.host.current_sim():
			raise ValueError("请重新选择模拟代理。")
		node = self.node
		try:
			row = mat.read_state(node)
		except ValueError:
			if op not in ("choose", "remove"):
				raise
			row = None
		if row != self.state:
			raise ValueError("代理记录已更新，请重试。")
		if op in ("remove", "clear"):
			message = "移除整个代理的物理材质？" if op == "remove" else "清除全部精确值？"
			if W.QMessageBox.question(self, "物理材质", message) != W.QMessageBox.Yes:
				return
		if op == "choose":
			preset = self.catalog.get(self.presets.currentData())
			if not preset:
				raise ValueError("请从库中选择面料。")
			if row:
				mat.choose(row, preset)
			else:
				row = mat.new_row(preset)
		elif op == "remove":
			row = None
		elif not row:
			raise ValueError("请先指定面料。")
		elif op == "knob":
			row["knobs"][key] = self.knobs[key][1].value()
		elif op == "exact":
			lock, val = self.advanced[key]
			if lock.isChecked():
				row["overrides"][key] = val.value()
			else:
				row["overrides"].pop(key, None)
		elif op == "reset":
			row["knobs"].clear()
		elif op == "clear":
			row["overrides"].clear()
		with self.workspace.edit("ZionClothMaterial"):
			mat.save_state(node, row)
		self.host.invalidate_checks()
		self.refresh()
		self.host._set_status("已写入代理。保存场景后保留物理材质。")
