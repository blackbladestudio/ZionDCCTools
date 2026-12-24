# -*- coding: utf-8 -*-
"""Kawaii Bones 1.2.0 · Maya 骨链配置及 UE 接收回执。"""
import json
import math
import os
import re
import tempfile
import time
import uuid

from maya import cmds, OpenMayaUI
try:
    from PySide2 import QtCore, QtGui, QtWidgets as W
    from shiboken2 import wrapInstance
except ImportError:
    from PySide6 import QtCore, QtGui, QtWidgets as W
    from shiboken6 import wrapInstance

Qt = QtCore.Qt
WINDOW = "KawaiiBonesManualWindow"
SCHEMA = "KawaiiBones.Maya/1"
PRESETS = {
    "写实长发": (0.28, 0.08, 0.88, 0.85, 30),
    "写实短发": (0.38, 0.18, 0.95, 0.93, 12),
    "厚重衣物": (0.35, 0.12, 0.85, 0.88, 25),
    "柔软组织": (0.45, 0.20, 0.95, 0.96, 8),
    "Kawaii 默认": (0.10, 0.05, 0.80, 0.80, 0),
}
FIELDS = [
    ("Damping", "阻尼", "越高，余摆衰减越快"),
    ("Stiffness", "刚度", "越高，越快回到动画姿态"),
    ("WorldDampingLocation", "位移抑制", "越高，整体位移带来的甩动越小"),
    ("WorldDampingRotation", "旋转抑制", "越高，整体旋转带来的甩动越小"),
    ("LimitAngle", "角度限制", "单位为度，0 表示不限角度"),
]
CURVES = {
    "StiffnessCurveData": (2.5, 1.8, 1.0, 0.7, 0.4),
    "DampingCurveData": (1.5, 1.3, 1.0, 0.9, 0.8),
    "LimitAngleCurveData": (0.2, 0.4, 0.6, 0.8, 1.0),
}
DEFAULT = (PRESETS["Kawaii 默认"], False)


PROJECT_KEY = "KawaiiBonesZionUEProject"


def receiver_dir():
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(root, "companions", "KawaiiBones", "UE")


def open_receiver_dir():
    if not QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(receiver_dir())):
        W.QMessageBox.warning(None, "请手动打开 UE 脚本目录", receiver_dir())


def project_path():
    if cmds.optionVar(exists=PROJECT_KEY):
        return cmds.optionVar(q=PROJECT_KEY)
    return ""


def inbox_path():
    project = project_path()
    if not os.path.isfile(project):
        raise ValueError("请先点「选择 UE 工程」指定本机的 .uproject。")
    return os.path.join(os.path.dirname(project), "Saved", "KawaiiBones")


def mesh_package(value):
    # Accept Copy Reference, package/object paths, and local Content/*.uasset paths.
    text = value.strip().strip('"').replace("\\", "/")
    if "'" in text:
        text = text.split("'", 1)[1].rstrip("'")
    if text.lower().endswith(".uasset"):
        text = text[:-7]
        if not text.startswith("/Game/"):
            content = os.path.join(os.path.dirname(project_path()), "Content").replace("\\", "/") + "/"
            if not text.casefold().startswith(content.casefold()):
                raise ValueError("请选择目标工程 Content 目录内的骨骼网格。")
            text = "/Game/" + text[len(content):]
    package, sep, obj = text.partition(".")
    if (sep and obj != package.rsplit("/", 1)[-1]) or not re.fullmatch(r"/Game/(?:[\w-]+/)*[\w-]+", package):
        raise ValueError("请粘贴 UE 骨骼网格的复制引用，或填写 /Game/目录/网格名。")
    return package


def leaf(path):
    return path.rsplit("|", 1)[-1]


def bone_name(path):
    return leaf(path).rsplit(":", 1)[-1]


def skeleton():
    """Index all Maya joints without guessing which should receive physics."""
    joints = sorted(cmds.ls(type="joint", long=True) or [])
    children = {path: [] for path in joints}
    parents = {}
    for path in joints:
        parent = path.rpartition("|")[0]
        while parent and parent not in children:
            parent = parent.rpartition("|")[0]
        parents[path] = parent
        if parent:
            children[parent].append(path)
    return parents, children


def branch(root, children):
    stack = [root]
    while stack:
        path = stack.pop()
        yield path
        stack.extend(reversed(children[path]))


def sample_curve(key, ratio, enabled):
    if not enabled:
        return 1.0
    values = CURVES[key]
    x = max(0.0, min(1.0, ratio)) * (len(values) - 1)
    left = min(int(x), len(values) - 2)
    return values[left] + (values[left + 1] - values[left]) * (x - left)


def motion(settings, ratio, t):
    """Damped step response for illustration only. Angles in degrees."""
    values, varying = settings
    damping, stiffness, loc, rot, limit = values
    damping *= sample_curve("DampingCurveData", ratio, varying)
    stiffness *= sample_curve("StiffnessCurveData", ratio, varying)
    limit *= sample_curve("LimitAngleCurveData", ratio, varying)
    speed = (7 + 24 * math.sqrt(stiffness)) / (0.85 + 0.35 * ratio)
    decay = 0.9 + 17 * damping
    strength = (60 * (1 - loc) + 85 * (1 - rot)) / (1 + 3 * stiffness)
    angle = 0.0
    for start, direction in ((0.15, 1), (0.57, -1), (1.65, -1), (2.07, 1)):
        elapsed = t - start - 0.12 * ratio
        if elapsed > 0:
            angle += direction * strength * math.sin(speed * elapsed) * math.exp(-decay * elapsed)
    angle *= min(1.0, max(0.0, (4.0 - t) * 3))
    return max(-limit, min(limit, angle)) if limit else angle


class Comparison(W.QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(156)
        self.settings = (PRESETS["写实长发"], True)
        self.started = time.monotonic()
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(33)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        w, h = self.width(), self.height()
        painter.fillRect(self.rect(), QtGui.QColor("#141a20"))
        painter.setPen(QtGui.QColor("#222c34"))
        for x in range(0, w, 16):
            painter.drawLine(x, 0, x, h)
        for y in range(0, h, 16):
            painter.drawLine(0, y, w, y)
        t = (time.monotonic() - self.started) % 4
        for i, (label, color, settings) in enumerate((
            ("默认", "#a7b6d4", DEFAULT), ("当前", "#57e1c2", self.settings)
        )):
            center = w * (0.25 + i * 0.5)
            point = QtCore.QPointF(center, 34)
            tint = QtGui.QColor(color)
            painter.setPen(tint)
            painter.drawText(QtCore.QRectF(center - 48, 4, 96, 20), Qt.AlignCenter, label)
            painter.setPen(QtGui.QPen(QtGui.QColor("#415263"), 1, Qt.DashLine))
            painter.drawLine(point, QtCore.QPointF(center, h - 13))
            painter.setBrush(QtGui.QColor("#141a20"))
            painter.setPen(QtGui.QPen(tint, 2))
            painter.drawEllipse(point, 4.5, 4.5)
            for j in range(1, 8):
                angle = math.radians(motion(settings, j / 7, t))
                delta = QtCore.QPointF(math.sin(angle), math.cos(angle)) * ((h - 47) / 7)
                target = point + delta
                painter.drawLine(point, target)
                painter.drawEllipse(target, 2.7, 2.7)
                point = target
        painter.end()


def write_config(filename, configs, children, parents, target=""):
    nodes = []
    names = {}
    for root, (values, varying) in configs.items():
        bones = []
        for path in branch(root, children):
            name = bone_name(path)
            previous = names.setdefault(name.casefold(), path)
            if previous != path:
                raise ValueError("移除命名空间后骨名重复，请分角色导出或先改名\n" + name)
            bones.append({"Name": name, "Parent": bone_name(parents[path]) if path != root else None})
        curves = {}
        if varying:
            for key, factors in CURVES.items():
                curves[key] = [[index / 4, value] for index, value in enumerate(factors)]
        nodes.append({
            "RootBone": bone_name(root), "MayaPath": root, "Bones": bones,
            "PhysicsSettings": dict(zip([field[0] for field in FIELDS], values)),
            "Curves": curves,
        })
    data = {"Schema": SCHEMA, "Nodes": nodes, "ExportId": uuid.uuid4().hex}
    if target:
        data["TargetMesh"] = target
    handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False,
                                         dir=os.path.dirname(os.path.abspath(filename)))
    try:
        with handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(handle.name, filename)
    finally:
        if os.path.exists(handle.name):
            os.unlink(handle.name)
    return data["ExportId"]


def read_config(filename, children):
    with open(filename, encoding="utf-8-sig") as stream:
        return parse_config(json.load(stream), children)


def parse_config(data, children):
    if data["Schema"] != SCHEMA:
        raise ValueError("请选择本插件导出的 JSON。")
    configs = {}
    for node in data["Nodes"]:
        root = node["MayaPath"]
        if root not in children:
            matches = [path for path in children if bone_name(path) == node["RootBone"]]
            if len(matches) != 1:
                raise ValueError("无法唯一匹配父骨骼 " + node["RootBone"])
            root = matches[0]
        if not children[root] or root in configs:
            raise ValueError("父骨骼重复或缺少子骨骼 " + root)
        values = []
        for key, _, _ in FIELDS:
            number = float(node["PhysicsSettings"][key])
            if not 0 <= number <= (180 if key == "LimitAngle" else 1):
                raise ValueError("参数超出范围 " + key)
            values.append(number)
        configs[root] = (tuple(values), bool(node["Curves"]))
    if not configs:
        raise ValueError("文件中没有动骨配置。")
    for path in configs:
        if any(path.startswith(other + "|") for other in configs):
            raise ValueError("配置包含重叠的骨骼链。")
    return configs

STYLE = """
QDialog#KawaiiBonesManualWindow {background:#1d2229;}
QWidget {font: 13px "Microsoft YaHei UI"; color:#e1e8ef;}
QLabel#title {font-size:21px; font-weight:bold;}
QLabel#section {font-weight:bold; color:#78dfca; font-size:14px;}
QLabel#hint {color:#a7b7c6; font-size:12px;}
QPushButton, QComboBox, QLineEdit, QDoubleSpinBox {
    background:#303944; border:1px solid #404b59; border-radius:5px; padding:6px 9px;}
QPushButton:hover,QComboBox:hover {background:#405061;}
QPushButton:pressed {background:#192128;}
QPushButton#primary {background:#62ddbf; border-color:#62ddbf; color:#102e28; font-weight:bold;}
QPushButton#primary:hover {background:#81ebd1;}
QTreeWidget, QComboBox QAbstractItemView {background:#161c22; border:1px solid #34404d;
    selection-background-color:#294f50; selection-color:#ecfffa; border-radius:5px;}
QTreeWidget::item {height:26px;}
QTreeWidget::item:hover {background:#263641;}
QSlider::groove:horizontal {background:#394652; height:4px;}
QSlider::sub-page:horizontal {background:#58cab2;}
QSlider::handle:horizontal {background:#75e6ce; width:12px; margin:-4px 0; border-radius:6px;}
QToolTip {background:#293540; color:#fff; border:1px solid #425063;}
"""


def label(text, role="section"):
    widget = W.QLabel(text)
    widget.setObjectName(role)
    return widget


def button(caption, action, primary=False):
    widget = W.QPushButton(caption)
    widget.setAutoDefault(False)
    widget.clicked.connect(lambda checked=False: action())
    if primary:
        widget.setObjectName("primary")
    return widget


class BonesDialog(W.QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName(WINDOW)
        self.setWindowTitle("Kawaii Bones 1.2  ·  Zion UE 5.8  /  Kawaii Physics 1.21")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setStyleSheet(STYLE)
        self.resize(1020, 745)
        self.configs = {}
        self.active = None
        self.loading = False
        self.items = {}
        outer = W.QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 18)
        outer.setSpacing(12)
        header = W.QHBoxLayout()
        header.addWidget(label("Kawaii Bones   /   动骨设置", "title"))
        header.addStretch()
        header.addWidget(button("打开 UE 脚本目录", open_receiver_dir))
        header.addWidget(button("刷新骨架", self.refresh))
        header.addWidget(button("载入 JSON", self.load))
        outer.addLayout(header)
        body = W.QHBoxLayout()
        body.setSpacing(20)
        outer.addLayout(body, 1)
        left = W.QVBoxLayout()
        body.addLayout(left, 5)
        left.addWidget(label("父骨骼"))
        left.addWidget(label("勾选固定根，子孙关节随链加入。双击骨名可在 Maya 中选中。", "hint"))
        self.search = W.QLineEdit()
        self.search.setPlaceholderText("搜索骨名或层级路径…")
        self.search.setClearButtonEnabled(True)
        left.addWidget(self.search)
        self.tree = W.QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(13)
        self.tree.setUniformRowHeights(True)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setHorizontalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(W.QHeaderView.ResizeToContents)
        left.addWidget(self.tree, 1)
        actions = W.QHBoxLayout()
        self.only = W.QCheckBox("仅看已勾选")
        actions.addWidget(self.only)
        actions.addStretch()
        actions.addWidget(button("勾选 Maya 当前选择", self.add_selection))
        actions.addWidget(button("清空", self.clear))
        left.addLayout(actions)

        right = W.QVBoxLayout()
        body.addLayout(right, 5)
        self.target = label("新勾选骨链的参数")
        right.addWidget(self.target)
        presets = W.QHBoxLayout()
        self.preset = W.QComboBox()
        self.preset.addItems(list(PRESETS))
        self.preset.addItem("自定义")
        self.preset.model().item(self.preset.count() - 1).setEnabled(False)
        presets.addWidget(self.preset, 1)
        presets.addWidget(button("应用到全部已勾选", self.apply_all))
        right.addLayout(presets)
        grid = W.QGridLayout()
        self.spins = []
        for i, (key, name, tip) in enumerate(FIELDS):
            title = W.QLabel(name)
            title.setToolTip(key + "\n" + tip)
            slider = W.QSlider(Qt.Horizontal)
            spin = W.QDoubleSpinBox()
            spin.setButtonSymbols(W.QAbstractSpinBox.NoButtons)
            spin.setFixedWidth(70)
            angle = key == "LimitAngle"
            scale = 1 if angle else 100
            slider.setRange(0, 180 if angle else 100)
            spin.setRange(0, 180 if angle else 1)
            spin.setDecimals(0 if angle else 2)
            spin.setSingleStep(1 / scale)
            if angle:
                spin.setSuffix("°")
            slider.setToolTip(tip)
            spin.setToolTip(key)
            slider.valueChanged.connect(lambda v, box=spin, s=scale: box.setValue(v / s))
            spin.valueChanged.connect(lambda v, bar=slider, s=scale: bar.setValue(round(v * s)))
            spin.valueChanged.connect(self.changed)
            self.spins.append(spin)
            grid.addWidget(title, i, 0)
            grid.addWidget(slider, i, 1)
            grid.addWidget(spin, i, 2)
        right.addLayout(grid)
        self.varying = W.QCheckBox("根部偏硬，末端偏软  ·  启用长度曲线")
        self.varying.setToolTip("按骨链长度比例调节刚度、阻尼和角度限制，导出五个倍率采样点。")
        right.addWidget(self.varying)
        right.addSpacing(8)
        row = W.QHBoxLayout()
        row.addWidget(label("摆动对比"))
        row.addStretch()
        row.addWidget(label("七节示意链  ·  近似模拟", "hint"))
        right.addLayout(row)
        self.view = Comparison()
        right.addWidget(self.view, 1)
        destination = W.QHBoxLayout()
        destination.addWidget(label("UE 骨骼网格"))
        self.mesh_path = W.QLineEdit()
        self.mesh_path.setPlaceholderText("粘贴 UE 骨骼网格的「复制引用」或 /Game/…/SK_角色名")
        destination.addWidget(self.mesh_path, 1)
        destination.addWidget(button("选择 UE 工程", self.choose_project))
        outer.addLayout(destination)
        self.project_hint = label("", "hint")
        outer.addWidget(self.project_hint)
        self.update_project_hint()
        bottom = W.QHBoxLayout()
        self.count = label("")
        self.message = label("", "hint")
        self.message.setWordWrap(True)
        self.reply_timer = QtCore.QTimer(self)
        self.reply_timer.setInterval(1500)
        self.reply_timer.timeout.connect(self.check_reply)
        bottom.addWidget(self.count)
        bottom.addWidget(self.message, 1)
        bottom.addWidget(button("导出 Kawaii 配置  JSON", self.export, True))
        outer.addLayout(bottom)

        self.tree.itemChanged.connect(self.check_item)
        self.tree.currentItemChanged.connect(self.focus_item)
        self.tree.itemDoubleClicked.connect(self.select_maya)
        self.search.textChanged.connect(self.filter_items)
        self.only.toggled.connect(self.filter_items)
        self.preset.activated.connect(self.choose_preset)
        self.varying.toggled.connect(self.changed)
        self.choose_preset(0)
        self.refresh()

    def settings(self):
        return (tuple(box.value() for box in self.spins), self.varying.isChecked())

    def display(self, settings):
        values, varying = settings
        self.loading = True
        try:
            for box, value in zip(self.spins, values):
                box.setValue(value)
            self.varying.setChecked(varying)
        finally:
            self.loading = False
        self.changed()

    def choose_preset(self, index):
        name = self.preset.itemText(index)
        if name in PRESETS:
            self.display((PRESETS[name], name != "Kawaii 默认"))

    def changed(self, *_):
        if self.loading:
            return
        settings = self.settings()
        self.view.settings = settings
        if self.active in self.configs:
            self.configs[self.active] = settings
        name = next((name for name, values in PRESETS.items()
                     if settings == (values, name != "Kawaii 默认")), "自定义")
        self.preset.setCurrentText(name)

    def apply_all(self):
        self.configs = dict.fromkeys(self.configs, self.settings())
        self.message.setText("已应用到 %d 个父骨骼" % len(self.configs))

    def refresh(self):
        self.parents, self.children = skeleton()
        self.configs = {path: settings for path, settings in self.configs.items()
                        if self.children.get(path)}
        self.active = None
        self.tree.blockSignals(True)
        try:
            self.tree.clear()
            self.items.clear()
            for path, parent in self.parents.items():
                item = W.QTreeWidgetItem(self.items[parent] if parent else self.tree, [leaf(path)])
                item.setData(0, Qt.UserRole, path)
                item.setToolTip(0, path)
                if self.children[path]:
                    item.setCheckState(0, Qt.Checked if path in self.configs else Qt.Unchecked)
                else:
                    item.setForeground(0, QtGui.QBrush(QtGui.QColor("#8494a4")))
                self.items[path] = item
        finally:
            self.tree.blockSignals(False)
        self.tree.expandToDepth(1)
        self.filter_items()
        self.status()
        self.focus_item(None)
        if self.configs:
            self.tree.setCurrentItem(self.items[next(iter(self.configs))])
        self.message.setText("场景共 %d 个关节" % len(self.items) if self.items else "请导入骨架后刷新")

    def filter_items(self, *_):
        term = self.search.text().strip().casefold()
        only = self.only.isChecked()
        visible = set()
        self.tree.setUpdatesEnabled(False)
        try:
            for path, item in reversed(list(self.items.items())):
                match = (not only or path in self.configs) and term in path.casefold()
                show = match or path in visible
                item.setHidden(not show)
                if show:
                    visible.add(self.parents[path])
                    if (term or only) and path in visible:
                        item.setExpanded(True)
        finally:
            self.tree.setUpdatesEnabled(True)

    def status(self):
        total = sum(1 for root in self.configs for node in branch(root, self.children) if node != root)
        self.count.setText("%d 个父骨骼   /   %d 个子关节" % (len(self.configs), total))

    def focus_item(self, item, *_):
        path = item.data(0, Qt.UserRole) if item else None
        self.active = path if path in self.configs else None
        if self.active:
            self.target.setText("当前骨链   " + QtGui.QFontMetrics(self.target.font()).elidedText(
                leaf(path), Qt.ElideMiddle, 310))
            self.target.setToolTip(path)
            self.display(self.configs[path])
        else:
            self.target.setText("新勾选骨链的参数")
            self.target.setToolTip("勾选后可分别调整各链参数")

    def check_item(self, item, column):
        path = item.data(0, Qt.UserRole)
        self.message.clear()
        if item.checkState(0) == Qt.Checked:
            for other in self.configs:
                if path.startswith(other + "|") or other.startswith(path + "|"):
                    self.tree.blockSignals(True)
                    item.setCheckState(0, Qt.Unchecked)
                    self.tree.blockSignals(False)
                    self.message.setText("层级重叠，请先取消勾选 " + leaf(other))
                    return
            self.configs[path] = self.settings()
            self.tree.setCurrentItem(item)
        else:
            self.configs.pop(path, None)
        self.focus_item(self.tree.currentItem())
        self.status()
        if self.only.isChecked():
            self.filter_items()

    def add_selection(self):
        paths = cmds.ls(selection=True, type="joint", long=True) or []
        valid = [path for path in paths if self.children.get(path)]
        if not valid:
            self.message.setText("请先在 Maya 选择带子关节的父骨骼，骨架有变化时请刷新。")
            return
        self.search.clear()
        for path in sorted(valid):
            self.items[path].setCheckState(0, Qt.Checked)
        self.filter_items()
        self.tree.scrollToItem(self.items[valid[0]])
        skipped = len(paths) - sum(path in self.configs for path in valid)
        if skipped:
            self.message.setText("已跳过 %d 个末端、重叠或未刷新关节" % skipped)

    def select_maya(self, item, *_):
        path = item.data(0, Qt.UserRole)
        if cmds.objExists(path):
            cmds.select(path, replace=True)
        else:
            self.message.setText("请刷新骨架")

    def clear(self):
        self.configs.clear()
        self.only.setChecked(False)
        self.refresh()

    def update_project_hint(self):
        try:
            text = "导出目录：" + inbox_path()
        except ValueError as error:
            text = str(error)
        self.project_hint.setText(text)
        self.project_hint.setToolTip(project_path())

    def choose_project(self):
        path = W.QFileDialog.getOpenFileName(self, "选择目标工程", os.path.dirname(project_path()), "Unreal (*.uproject)")[0]
        if path:
            cmds.optionVar(stringValue=(PROJECT_KEY, path))
            self.update_project_hint()
            self.message.setText("已选择 " + os.path.basename(path))

    def load(self):
        filename = W.QFileDialog.getOpenFileName(self, "载入骨链配置", "", "Kawaii Bones (*.json)")[0]
        if not filename:
            return
        try:
            _, children = skeleton()
            with open(filename, encoding="utf-8-sig") as stream:
                data = json.load(stream)
            configs = parse_config(data, children)
            self.mesh_path.setText(data.get("TargetMesh", ""))
        except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
            W.QMessageBox.warning(self, "载入失败", str(error))
            return
        self.configs = configs
        self.search.clear()
        self.only.setChecked(True)
        self.refresh()
        self.message.setText("已载入 " + os.path.basename(filename))

    def check_reply(self):
        if time.monotonic() > self.reply_until:
            self.reply_timer.stop()
            return
        try:
            with open(self.reply_path, encoding="utf-8") as stream:
                reply = json.load(stream)
            if reply.get("ExportId") != self.export_id:
                return
            message = reply["Message"]
        except (OSError, ValueError, KeyError, AttributeError):
            return
        self.reply_timer.stop()
        self.message.setToolTip(message)
        self.message.setText(QtGui.QFontMetrics(self.message.font()).elidedText(message, Qt.ElideMiddle, 460))

    def export(self):
        if not self.configs:
            self.message.setText("请先勾选父骨骼")
            return
        if skeleton() != (self.parents, self.children):
            self.message.setText("骨架有变化，请刷新并确认勾选项。")
            return
        overlaps = []
        for root in self.configs:
            points = {}
            for path in branch(root, self.children):
                points[path] = cmds.xform(path, query=True, worldSpace=True, translation=True)
                if path != root and sum((a-b)**2 for a, b in zip(points[path], points[self.parents[path]])) < 1e-10:
                    overlaps.append(leaf(path))
        if overlaps:
            detail = "当前姿态有 %d 个关节与父关节重合。仍要按勾选项导出吗？\n" % len(overlaps)
            detail += "、".join(overlaps[:6])
            if W.QMessageBox.question(self, "检查零长度骨段", detail,
                                     W.QMessageBox.Yes | W.QMessageBox.No,
                                     W.QMessageBox.No) != W.QMessageBox.Yes:
                return
        try:
            target = mesh_package(self.mesh_path.text())
            self.mesh_path.setText(target)
            inbox = inbox_path()
            os.makedirs(inbox, exist_ok=True)
        except (ValueError, OSError) as error:
            W.QMessageBox.warning(self, "请检查导出设置", str(error))
            return
        suggested = os.path.join(inbox, target.rsplit("/", 1)[-1] + ".json")
        filename = W.QFileDialog.getSaveFileName(
            self, "导出 Kawaii 配置", suggested, "JSON (*.json)")[0]
        if not filename:
            return
        if not filename.lower().endswith(".json"):
            filename += ".json"
            if os.path.exists(filename) and W.QMessageBox.question(
                    self, "覆盖配置", "覆盖已有文件？\n" + filename) != W.QMessageBox.Yes:
                return
        try:
            self.export_id = write_config(filename, self.configs, self.children, self.parents, target)
        except (OSError, ValueError) as error:
            W.QMessageBox.warning(self, "导出失败", str(error))
            return
        self.message.setText("已导出，尚未确认 UE 导入：" + os.path.basename(filename))
        self.message.setToolTip(filename)
        self.reply_timer.stop()
        if os.path.normcase(os.path.abspath(filename)).startswith(os.path.normcase(os.path.abspath(inbox)) + os.sep):
            self.reply_path = os.path.splitext(filename)[0] + ".json.result"
            self.reply_until = time.monotonic() + 600
            self.reply_timer.start()
        else:
            self.message.setText("仅保存 JSON：文件不在 UE 监听目录内。")


def show():
    parent = wrapInstance(int(OpenMayaUI.MQtUtil.mainWindow()), W.QWidget)
    existing = parent.findChild(W.QDialog, WINDOW)
    if existing:
        existing.showNormal()
        existing.raise_()
        existing.activateWindow()
        return existing
    window = BonesDialog(parent)
    window.show()
    return window


def main():
    return show()
