# -*- coding: utf-8 -*-
"""布料权重与预置选区。所有写入都使用 Maya 原生命令，避免 API 写顶点色绕过 Undo。"""
from collections import defaultdict, deque
from contextlib import contextmanager
import hashlib
import json
import math
import re
import uuid


_STATE = "zionClothWeightState"
_DEFAULT = "MaxDistance"
_LEGACY = "SimMask"
_PRESETS = ("MaxDistance", "BackstopDistance", "BackstopRadius", "Density", "InpaintMask")
_SET_PATTERN = re.compile(r"^(Pin|Sel|Chaos)_", re.I)
_CURVES = {
    "平滑": (0.0, 0.15625, 0.5, 0.84375, 1.0),
    "线性": (0.0, 0.25, 0.5, 0.75, 1.0),
    "缓入": (0.0, 0.0625, 0.25, 0.5625, 1.0),
    "缓出": (0.0, 0.4375, 0.75, 0.9375, 1.0),
}


def _clamp(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("权重必须为有限数值。")
    return max(0.0, min(1.0, value))


def _ramp(curve, position):
    p = _clamp(position) * (len(curve) - 1)
    i = min(len(curve) - 2, int(p))
    return _clamp(curve[i] + (curve[i + 1] - curve[i]) * (p - i))


def _gradient(neighbors, seeds, rings, curve):
    """按网格最短边数扩散，未命中的远端和其他连通片保持原值。"""
    if rings < 0 or len(curve) < 2:
        raise ValueError("请检查过渡圈数及曲线。")
    result = dict.fromkeys(seeds, 0.0)
    queue = deque((i, 0) for i in result)
    while queue:
        i, distance = queue.popleft()
        if distance >= rings:
            continue
        for j in neighbors[i]:
            if j not in result:
                result[j] = _ramp(curve, (distance + 1) / float(rings))
                queue.append((j, distance + 1))
    return result


def _smooth(neighbors, source, indices, iterations, strength):
    values = list(source)
    for _ in range(iterations):
        updated = {}
        for i in indices:
            adj = neighbors[i]
            if adj:
                average = sum(values[j] for j in adj) / len(adj)
                updated[i] = values[i] + (average - values[i]) * strength
        for i, value in updated.items():
            values[i] = value
    return {i: values[i] for i in indices}


def _mesh(node):
    """只接收明确的 LOD0 模拟代理，禁用实例共享 Shape 上的隐式多对象写入。"""
    import maya.cmds as mc
    if not node:
        raise ValueError("请先在左侧选中模拟代理。")
    found = mc.ls(node, long=True, type="transform") or []
    if len(found) != 1:
        raise ValueError("请指定唯一的代理网格。")
    node = found[0]
    short = node.rsplit("|", 1)[-1].rsplit(":", 1)[-1]
    if not re.match(r"^(?:.+_)?Sim_.+$", short, re.I) or re.match(r"^(?:.+_)?Render_.+$", short, re.I):
        raise ValueError("仅允许编辑 Sim_* 模拟代理，当前为 %s。" % short)
    for part in node.split("|"):
        if re.search(r"(?:^|_)lod[1-9]\d*(?:$|_)", part.rsplit(":", 1)[-1], re.I):
            raise ValueError("仅允许编辑 LOD0 代理。")
    shapes = mc.listRelatives(node, shapes=True, fullPath=True, noIntermediate=True, type="mesh") or []
    if len(shapes) != 1 or len(mc.ls(shapes[0], allPaths=True, long=True) or []) != 1:
        raise ValueError("代理需要一个独立的可见网格 Shape。")
    return node, shapes[0]


def _fn(shape):
    import maya.api.OpenMaya as om
    selection = om.MSelectionList()
    selection.add(shape)
    path = selection.getDagPath(0)
    if path.isInstanced():
        raise ValueError("请先将代理实例转为独立网格。")
    return om.MFnMesh(path)


def _neighbors(fn):
    adjacency = [[] for _ in range(fn.numVertices)]
    for i in range(fn.numEdges):
        a, b = fn.getEdgeVertices(i)
        adjacency[a].append(b)
        adjacency[b].append(a)
    return adjacency


def _topology(fn):
    return hashlib.sha256(repr((fn.numVertices, [list(a) for a in fn.getVertices()])).encode("ascii")).hexdigest()


def _selection(node=None):
    """对象级选择不能被 Maya 的组件转换静默扩大成全网格。"""
    import maya.cmds as mc
    components = mc.ls(selection=True, long=True) or []
    if not components or any(not re.match(r"^.+\.(?:vtx|e|f)\[[\d:*]+\]$", c) for c in components):
        raise ValueError("请在当前代理上选择顶点、边或面。整对象操作请先显式选中所有顶点。")
    vertices = mc.polyListComponentConversion(components, toVertex=True)
    flat = mc.ls(vertices, long=True, flatten=True) if vertices else []
    groups = defaultdict(set)
    for c in flat or ():
        name, index = c.rsplit(".vtx[", 1)
        groups[name].add(int(index[:-1]))
    if len(groups) != 1:
        raise ValueError("每次只能编辑一个代理的顶点。")
    owner, indices = next(iter(groups.items()))
    owner, shape = _mesh(owner)
    if node and _mesh(node)[0] != owner:
        raise ValueError("视口选择与当前代理不一致，请重新选择。")
    return owner, shape, indices


def _components(node, indices):
    return ["%s.vtx[%d]" % (node, i) for i in sorted(indices)]


def _layer_name(name):
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name or ""):
        raise ValueError("请输入英文字母或下划线开头的权重名，可包含数字。")
    return name


@contextmanager
def _undo(operation):
    import maya.cmds as mc
    if not mc.undoInfo(query=True, state=True):
        raise ValueError("请先在 Maya 首选项中启用撤销功能。")
    # 唯一标识避免第一个命令失败时误撤销上一笔同名操作。
    chunk = "ZionCloth_%s_%s" % (operation, uuid.uuid4().hex[:6])
    mc.undoInfo(openChunk=True, chunkName=chunk)
    try:
        yield
    except Exception:
        mc.undoInfo(closeChunk=True)
        if mc.undoInfo(query=True, undoName=True) == chunk:
            mc.undo()
        raise
    else:
        mc.undoInfo(closeChunk=True)


def _layers(node):
    import maya.cmds as mc
    return mc.polyColorSet(node, query=True, allColorSets=True) or []


def _read(fn, name, required=False):
    layers = fn.getColorSetNames()
    if name == _DEFAULT and name not in layers and _LEGACY in layers:
        name = _LEGACY
    if name not in layers:
        if required:
            raise ValueError("源代理没有 %s 权重层。" % name)
        return [1.0] * fn.numVertices
    return [_clamp(c.r) for c in fn.getVertexColors(name)]


def _ensure(node, shape, name, default=1.0):
    import maya.cmds as mc
    _layer_name(name)
    layers = _layers(node)
    copy = name not in layers and name == _DEFAULT and _LEGACY in layers
    if copy:
        mc.polyColorSet(node, copy=True, colorSet=_LEGACY, newColorSet=name)
    elif name not in layers:
        mc.polyColorSet(node, create=True, colorSet=name, clamped=True, representation="RGBA")
    if name not in _layers(node):
        raise RuntimeError("创建颜色层失败，请检查代理是否只读。")
    if (mc.polyColorSet(node, query=True, currentColorSet=True) or [""])[0] != name:
        mc.polyColorSet(node, currentColorSet=True, colorSet=name)
    if name not in layers and not copy:
        mc.polyColorPerVertex(node + ".vtx[*]", rgb=(_clamp(default),) * 3)
    if not mc.getAttr(shape + ".displayColors"):
        mc.setAttr(shape + ".displayColors", True)
    return name not in layers


def ensure_weight_color_set(nodes, color_set=_DEFAULT, default_value=1.0):
    """兼容导出器的显式代理列表调用。UI 每次只编辑当前代理。"""
    verified = [_mesh(node) for node in nodes or ()]
    created = []
    with _undo("Ensure"):
        for node, shape in verified:
            if _ensure(node, shape, color_set, default_value):
                created.append(node.rsplit("|", 1)[-1])
    return created


def _metadata(node):
    import maya.cmds as mc
    if mc.attributeQuery(_STATE, node=node, exists=True):
        return json.loads(mc.getAttr(node + "." + _STATE) or "{}")
    return {}


def _save_metadata(node, state):
    import maya.cmds as mc
    if not mc.attributeQuery(_STATE, node=node, exists=True):
        mc.addAttr(node, longName=_STATE, dataType="string", hidden=True)
    mc.setAttr(node + "." + _STATE, json.dumps(state, separators=(",", ":")), type="string")


def _locks(node, fn, name):
    entry = _metadata(node).get(name, {})
    if entry.get("locked") and entry.get("lockMesh") != _topology(fn):
        raise ValueError("拓扑已改变。请先清空旧锁定，再重新选择锁定范围。")
    return set(entry.get("locked", ()))


def _write(node, shape, name, values, locked):
    """按相同权重分组批写，保留 Undo/Redo 和 skinCluster 历史。"""
    import maya.cmds as mc
    groups = defaultdict(list)
    for i, value in values.items():
        if i not in locked:
            groups[_clamp(value)].append(i)
    if not groups:
        raise ValueError("当前区域没有可写顶点，请检查选择与锁定。")
    _ensure(node, shape, name)
    for value, indices in groups.items():
        mc.polyColorPerVertex(_components(node, indices), rgb=(value,) * 3)
    return sum(len(indices) for indices in groups.values())


def fill_selected_vertices_weight(value, color_set=_DEFAULT, node=None):
    owner, shape, selected = _selection(node)
    locked = _locks(owner, _fn(shape), color_set)
    with _undo("Fill"):
        return _write(owner, shape, color_set, dict.fromkeys(selected, value), locked)


def modify_weight(node, name, operation, iterations=1, strength=0.5):
    node, shape, selected = _selection(node)
    fn = _fn(shape)
    locked = _locks(node, fn, name)
    editable = selected - locked
    values = _read(fn, name)
    if operation == "smooth":
        updated = _smooth(_neighbors(fn), values, editable, iterations, strength)
    elif operation == "invert":
        updated = {i: 1.0 - values[i] for i in editable}
    else:
        raise ValueError(operation)
    with _undo("Modify"):
        return _write(node, shape, name, updated, locked)


def change_selection(node, grow=True):
    import maya.cmds as mc
    node, shape, selected = _selection(node)
    adjacency = _neighbors(_fn(shape))
    if grow:
        result = selected.union(j for i in selected for j in adjacency[i])
    else:
        result = {i for i in selected if selected.issuperset(adjacency[i])}
    if result:
        mc.select(_components(node, result), replace=True)
    else:
        mc.select(clear=True)
    return len(result)


def lock_selected(node, name, operation):
    node, shape = _mesh(node)
    fn = _fn(shape)
    state = _metadata(node)
    entry = state.setdefault(_layer_name(name), {})
    if operation == "clear":
        locked = set()
    else:
        selected = _selection(node)[2]
        locked = _locks(node, fn, name)
        if operation == "lock":
            locked.update(selected)
        elif operation == "unlock":
            locked.difference_update(selected)
        else:
            raise ValueError(operation)
    entry.update(locked=sorted(locked), lockMesh=_topology(fn))
    with _undo("Lock"):
        _save_metadata(node, state)
    return len(locked)


def backup_weight(node, name):
    node, shape = _mesh(node)
    fn = _fn(shape)
    state = _metadata(node)
    state.setdefault(_layer_name(name), {}).update(backup=_read(fn, name, True), backupMesh=_topology(fn))
    with _undo("Backup"):
        _save_metadata(node, state)


def restore_weight(node, name, legacy=False):
    node, shape = _mesh(node)
    fn = _fn(shape)
    if legacy:
        values = _read(fn, _LEGACY, True)
        name = _DEFAULT
    else:
        entry = _metadata(node).get(name, {})
        if "backup" not in entry:
            raise ValueError("当前代理的 %s 尚无备份。" % name)
        if entry.get("backupMesh") != _topology(fn):
            raise ValueError("网格拓扑已改变，无法按原点序还原。请改用代理间传递。")
        values = entry["backup"]
    locked = _locks(node, fn, name)
    with _undo("Restore"):
        return _write(node, shape, name, dict(enumerate(values)), locked)


def create_pin(node, set_name, rings=5, curve=_CURVES["平滑"], auto_weight=True):
    """固定边选区与 MaxDistance 同步写入，圈数为零时只固定所选顶点。"""
    import maya.cmds as mc
    node, shape, selected = _selection(node)
    if not re.match(r"^Pin_[A-Za-z0-9_]+$", set_name) or mc.objExists(set_name):
        raise ValueError("请输入未使用的 Pin_ 名称，只能包含英文字母、数字和下划线。")
    if auto_weight:
        fn = _fn(shape)
        locked = _locks(node, fn, _DEFAULT)
        if selected & locked:
            raise ValueError("固定边中存在锁定点，请先解锁。")
        values = _gradient(_neighbors(fn), selected, rings, curve)
    with _undo("Pin"):
        created = mc.sets(_components(node, selected), name=set_name)
        count = _write(node, shape, _DEFAULT, values, locked) if auto_weight else 0
    return created, count


def transfer_weight(node, source, name, mirror=None, selected_only=True):
    """在世界空间以源三角面重心插值，允许从当前代理的一侧镜像到另一侧。"""
    import maya.api.OpenMaya as om
    node, shape = _mesh(node)
    source, source_shape = _mesh(source)
    if source == node and not mirror:
        raise ValueError("请选择另一个来源代理，或选择镜像方向。")
    fn = _fn(shape)
    src = _fn(source_shape)
    locked = _locks(node, fn, name)
    selection = _selection(node)[2] if selected_only else range(fn.numVertices)
    values = _read(src, name, True)
    intersector = om.MMeshIntersector()
    intersector.create(src.object(), om.MMatrix())
    inverse = src.dagPath().inclusiveMatrixInverse()
    points = fn.getPoints(om.MSpace.kWorld)
    result = {}
    for i in selection:
        if i in locked:
            continue
        p = om.MPoint(points[i])
        if mirror:
            if (mirror > 0 and p.x <= 0) or (mirror < 0 and p.x >= 0):
                continue
            p.x = -p.x
        hit = intersector.getClosestPoint(p * inverse)
        a, b, c = src.getPolygonTriangleVertices(hit.face, hit.triangle)
        u, v = hit.barycentricCoords
        result[i] = u * values[a] + v * values[b] + (1.0 - u - v) * values[c]
    with _undo("Transfer"):
        return _write(node, shape, name, result, locked)


def _qt():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        from PySide2 import QtCore, QtGui, QtWidgets
    return QtCore, QtGui, QtWidgets


def _curve_editor():
    core, gui, widgets = _qt()

    class Curve(widgets.QWidget):
        """横轴为相对圈数，拖动中间三个控制点改变过渡曲线。"""
        def __init__(self):
            super().__init__()
            self.setMinimumHeight(84)
            self.setMouseTracking(True)
            self.setToolTip("上下拖动三个圆点，分别调整 25%、50%、75% 过渡位置的权重。")
            self.values = list(_CURVES["平滑"])
            self.handle = None

        def preset(self, name):
            if name in _CURVES:
                self.values = list(_CURVES[name])
                self.update()

        def mousePressEvent(self, event):
            if event.button() == core.Qt.LeftButton:
                ratio = (event.pos().x() - 12) / max(1, self.width() - 24)
                self.handle = min(3, max(1, round(4 * ratio)))
                self.mouseMoveEvent(event)

        def mouseMoveEvent(self, event):
            if self.handle is not None:
                value = 1 - (event.pos().y() - 12) / max(1, self.height() - 24)
                self.values[self.handle] = round(_clamp(value), 2)
                self.update()

        def mouseReleaseEvent(self, event):
            self.handle = None

        def paintEvent(self, event):
            paint = gui.QPainter(self)
            paint.setRenderHint(gui.QPainter.Antialiasing)
            paint.fillRect(self.rect(), gui.QColor("#1c2229"))
            width, height = self.width() - 24, self.height() - 24
            for i in range(5):
                paint.setPen(gui.QColor("#3a4350"))
                x = round(12 + width * i / 4)
                paint.drawLine(x, 12, x, 12 + height)
            points = [core.QPointF(12 + width * i / 4, 12 + height * (1 - v))
                      for i, v in enumerate(self.values)]
            paint.setPen(gui.QPen(gui.QColor("#72dbc6"), 2))
            paint.drawPolyline(gui.QPolygonF(points))
            for i in (1, 2, 3):
                p = points[i]
                paint.setBrush(gui.QColor("#1e2e34"))
                paint.drawEllipse(p, 5, 5)
                y = p.y() - 21 if p.y() > 24 else p.y() + 3
                tag = core.QRectF(p.x() + 7, y, 36, 18)
                paint.fillRect(tag, gui.QColor("#1c2229"))
                paint.drawText(tag, core.Qt.AlignCenter, "%.2f" % self.values[i])
            paint.end()

    return Curve()


def _heat_map(parent, title, points, triangles, weights, locked):
    """独立可旋转的只读热力图，不临时修改颜色层或产生可被导出的预览对象。"""
    core, gui, widgets = _qt()
    center = [(min(axis) + max(axis)) * 0.5 for axis in zip(*points)]
    positions = [(x - center[0], y - center[1], z - center[2]) for x, y, z in points]
    radius = max(math.sqrt(x*x + y*y + z*z) for x, y, z in positions) or 1.0
    palette = [gui.QColor.fromHsvF((1 - i / 255.0) * 0.64, 0.79, 0.99) for i in range(256)]
    colors = [palette[round(255 * _clamp(v))] for v in weights]

    class HeatView(widgets.QWidget):
        def __init__(self):
            super().__init__()
            self.yaw, self.pitch, self.zoom = -0.3, 0.45, 1.0
            self.drag = None
            self.setMinimumSize(280, 220)

        def mousePressEvent(self, event):
            self.drag = event.pos()

        def mouseMoveEvent(self, event):
            if self.drag is not None:
                delta = event.pos() - self.drag
                self.drag = event.pos()
                self.yaw += delta.x() * 0.01
                self.pitch += delta.y() * 0.01
                self.update()

        def mouseReleaseEvent(self, event):
            self.drag = None

        def wheelEvent(self, event):
            self.zoom = max(0.2, min(8.0, self.zoom * 1.1 ** (event.angleDelta().y() / 120)))
            self.update()

        def paintEvent(self, event):
            paint = gui.QPainter(self)
            paint.setRenderHint(gui.QPainter.Antialiasing)
            paint.fillRect(self.rect(), gui.QColor("#191e25"))
            cx, cy = self.width() * 0.5, self.height() * 0.5
            scale = self.zoom * min(cx, cy) * 0.93 / radius
            sy, cyaw = math.sin(self.yaw), math.cos(self.yaw)
            sp, cp = math.sin(self.pitch), math.cos(self.pitch)
            projected, depths = [], []
            for x, y, z in positions:
                x, z = cyaw * x + sy * z, cyaw * z - sy * x
                projected.append(core.QPointF(cx + scale*x, cy - scale*(cp*y - sp*z)))
                depths.append(sp*y + cp*z)
            # 背面先画。面内颜色沿顶点标量梯度插值，白圈标出锁定点。
            for ids in sorted(triangles, key=lambda t: sum(depths[i] for i in t)):
                a, b, c = sorted(ids, key=weights.__getitem__)
                p, q, r = projected[a], projected[b], projected[c]
                paint.setPen(gui.QColor(18, 33, 44, 110))
                u, v = q - p, r - p
                det = u.x() * v.y() - u.y() * v.x()
                delta = weights[c] - weights[a]
                if abs(det) > 0.001 and delta > 1e-6:
                    ratio = (weights[b] - weights[a]) / delta
                    direction = core.QPointF((ratio*v.y()-u.y())/det, (u.x()-ratio*v.x())/det)
                    length2 = direction.x()**2 + direction.y()**2
                    grad = gui.QLinearGradient(p, p + direction / length2)
                    grad.setColorAt(0, colors[a])
                    grad.setColorAt(1, colors[c])
                    for idx in range(1, 5):
                        pos = (idx * 0.2 - weights[a]) / delta
                        if 0 < pos < 1:
                            grad.setColorAt(pos, palette[idx * 51])
                    paint.setBrush(gui.QBrush(grad))
                else:
                    paint.setBrush(colors[a])
                paint.drawPolygon(gui.QPolygonF([p, q, r]))
                for i in ids:
                    if i in locked:
                        paint.setPen(gui.QColor("white"))
                        paint.setBrush(colors[i])
                        paint.drawEllipse(projected[i], 3, 3)
            paint.end()

    dialog = widgets.QDialog(parent)
    dialog.setWindowTitle("权重热力图 · " + title)
    dialog.setAttribute(core.Qt.WA_DeleteOnClose)
    layout = widgets.QVBoxLayout(dialog)
    layout.addWidget(HeatView(), 1)
    legend = widgets.QLabel()
    legend.setFixedHeight(6)
    legend.setStyleSheet("background: qlineargradient(x1:0,y1:0,x2:1,y2:0,%s);" % ",".join(
        "stop:%.2f %s" % (i / 5, palette[i * 51].name()) for i in range(6)))
    layout.addWidget(legend)
    layout.addWidget(widgets.QLabel("0 蓝   ·   白圈为锁定点   ·   拖动旋转，滚轮缩放   ·   红 1"))
    layout.addWidget(widgets.QLabel("当前快照范围 %.3f 至 %.3f    共 %d 个顶点" %
                                    (min(weights), max(weights), len(weights))))
    dialog.resize(520, 480)
    dialog.show()
    return dialog


def _set_members(name):
    import maya.cmds as mc
    members = mc.sets(name, query=True) or []
    return (mc.ls(members, long=True, flatten=True) or []) if members else []


class _WeightEditor:
    def __init__(self, window):
        self.window = window
        self.scan = {}
        self.node = ""
        self.core, _, self.qt = _qt()
        qt = self.qt
        self.page = qt.QWidget()
        self.page.setObjectName("clothPage")
        self.layout = qt.QVBoxLayout(self.page)
        self.layout.setContentsMargins(0, 10, 2, 2)
        self.layout.setSpacing(9)

        self.owner = self._label("请先在左侧选择模拟代理。", "count")
        self.layout.addWidget(self.owner)
        self.tools = qt.QWidget()
        self.layout.addWidget(self.tools)
        self.body = qt.QVBoxLayout(self.tools)
        self.body.setSpacing(9)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.tools.setEnabled(False)

        box = self._group("权重图层")
        self.layer = qt.QComboBox()
        self.layer.setEditable(True)
        self.layer.addItems(_PRESETS)
        self.layer.setToolTip("选择已有层或直接输入图层名。权重使用顶点色 R 通道。")
        self.layer.currentTextChanged.connect(self._info)
        window.btn_ensure_maxdist = self._button("补齐并显示", self._ensure_current, True)
        self._row(box, self.layer, window.btn_ensure_maxdist)
        self.info = self._label("")
        box.addWidget(self.info)
        window.btn_paint_vcol = self._button("顶点色笔刷", self._brush)
        self._row(box, self._button("权重热力图", self._heat), self._button("全部代理热力图", self._heat_all))
        box.addWidget(window.btn_paint_vcol)
        box.addWidget(self._label("图层读取 R 通道。首次补齐 MaxDistance 自动继承 SimMask。"))

        box = self._group("固定边与自动渐变")
        self.rings = self._spin(0, 1000, 5)
        self.rings.setSuffix(" 圈")
        self.rings.setToolTip("沿网格边扩散，设为 0 时只固定选中的顶点。")
        preset = qt.QComboBox()
        preset.addItems(list(_CURVES))
        self.curve = _curve_editor()
        preset.activated.connect(lambda i: self.curve.preset(preset.itemText(i)))
        self._row(box, qt.QLabel("过渡"), self.rings, preset)
        box.addWidget(self.curve)
        box.addWidget(self._label("拖动圆点调节过渡。固定边写 0，最外圈写 1，其他区域不变。"))
        window.btn_new_pin = self._button("创建 Pin 并写入 MaxDistance", self._pin, True)
        box.addWidget(window.btn_new_pin)
        box.addWidget(self._button("按外层遮挡自动生成固定与渐变", self._occlusion_pin))
        box.addWidget(self._button("按当前选区重新生成渐变", self._apply_ramp))

        box = self._group("局部编辑")
        self._row(box, self._button("扩选一圈", lambda: self._grow(True)),
                  self._button("收缩一圈", lambda: self._grow(False)))
        window.btn_fill_zero = self._button("填 0 · 固定", lambda: self._fill(0))
        window.btn_fill_one = self._button("填 1 · 自由", lambda: self._fill(1))
        self._row(box, window.btn_fill_zero, window.btn_fill_one)
        self.value = self._spin(0, 1, 0.5, True)
        self._row(box, self.value, self._button("填充", lambda: self._fill(self.value.value())),
                  self._button("反转", lambda: self._modify("invert")))
        self.steps = self._spin(1, 100, 2)
        self.steps.setSuffix(" 次")
        self.strength = self._spin(0, 1, 0.5, True)
        self.strength.setPrefix("强度 ")
        self._row(box, self.steps, self.strength, self._button("平滑", lambda: self._modify("smooth")))
        self._row(box, self._button("锁定", lambda: self._lock("lock")),
                  self._button("解锁", lambda: self._lock("unlock")),
                  self._button("清空锁定", lambda: self._lock("clear")))
        box.addWidget(self._label("仅修改当前代理选中点、边或面对应的顶点。锁定按图层保存，写入时跳过。"))

        box = self._group("镜像与跨代理传递")
        self.source = qt.QComboBox()
        self.source.setMinimumContentsLength(9)
        self.source.setSizeAdjustPolicy(qt.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._row(box, qt.QLabel("取自"), self.source)
        self.scope = qt.QCheckBox("只修改选中的顶点")
        self.scope.setChecked(True)
        box.addWidget(self.scope)
        self._row(box, self._button("−X → +X", lambda: self._transfer(1)),
                  self._button("+X → −X", lambda: self._transfer(-1)))
        box.addWidget(self._button("传递到当前代理", lambda: self._transfer(None)))
        box.addWidget(self._label("镜像使用世界 X=0 对称面，可从当前代理或另一块代理取值。传递按最近三角面插值。"))

        box = self._group("图层管理与备份")
        window.lst_color_sets = qt.QListWidget()
        window.lst_color_sets.setFixedHeight(76)
        window.lst_color_sets.itemClicked.connect(lambda it: self.layer.setCurrentText(it.text()))
        box.addWidget(window.lst_color_sets)
        self._row(box, self._button("备份当前层", self._backup),
                  self._button("恢复当前层", lambda: self._restore(False)))
        box.addWidget(self._button("从 SimMask 恢复 MaxDistance", lambda: self._restore(True)))
        box.addWidget(self._label("每个权重层可保存一份 R 通道备份，随场景保存。恢复时跳过锁定点。"))

        box = self._group("预置选区")
        window.lst_selections = qt.QListWidget()
        window.lst_selections.setMinimumHeight(90)
        window.lst_selections.itemClicked.connect(lambda it: self._invoke(self._select_set))
        box.addWidget(window.lst_selections)
        window.btn_del_pin = self._button("删除选区", self._delete_set)
        self._row(box, self._button("仅保存选区", self._save_set), window.btn_del_pin)
        box.addWidget(self._label("可保存 Pin_*、Sel_* 或 Chaos_* 点/面选区。点击列表可选中成员。"))
        self.layout.addStretch(1)

    def _group(self, title):
        group = self.qt.QGroupBox(title)
        self.body.addWidget(group)
        return self.qt.QVBoxLayout(group)

    def _row(self, layout, *widgets):
        row = self.qt.QHBoxLayout()
        for item in widgets:
            row.addWidget(item, 0 if isinstance(item, self.qt.QLabel) else 1)
        layout.addLayout(row)

    def _label(self, text, kind="hint"):
        label = self.qt.QLabel(text)
        label.setWordWrap(True)
        label.setSizePolicy(self.qt.QSizePolicy.Ignored, self.qt.QSizePolicy.Preferred)
        label.setProperty("kind", kind)
        return label

    def _button(self, text, action, primary=False):
        button = self.qt.QPushButton(text)
        if primary:
            button.setProperty("tone", "primary")
        button.clicked.connect(lambda checked=False: self._invoke(action))
        return button

    def _spin(self, low, high, value, decimal=False):
        spin = self.qt.QDoubleSpinBox() if decimal else self.qt.QSpinBox()
        if decimal:
            spin.setSingleStep(0.05)
            spin.setDecimals(3)
        spin.setRange(low, high)
        spin.setValue(value)
        return spin

    def _confirm(self, text):
        msg = self.qt.QMessageBox
        return msg.question(self.window, "确认权重操作", text, msg.Yes | msg.No, msg.No) == msg.Yes

    def _invoke(self, action):
        try:
            if not self.node or self.window.current_sim() != self.node:
                raise ValueError("当前代理已变化，请刷新后重试。")
            message = action()
            if message:
                self.window._set_status(message)
        except Exception as exc:
            self.window._set_status(str(exc), state="err")

    def _name(self):
        return _layer_name(self.layer.currentText().strip())

    def _info(self, *args):
        if not self.node:
            return
        name = self.layer.currentText().strip()
        entry = self.state.get(name, {})
        exists = name in self.layers
        status = "已有" if exists else "待创建"
        if name == _DEFAULT and _LEGACY in self.layers:
            status = "优先使用 MaxDistance" if exists else "将继承 SimMask"
        elif name == _LEGACY and _DEFAULT in self.layers:
            status = "旧层，不覆盖 MaxDistance"
        self.info.setText("%s  ·  锁定 %d 点  ·  %s" %
                          (status, len(entry.get("locked", [])), "有备份" if entry.get("backup") else "无备份"))

    def refresh(self, scan):
        self.scan = scan or {}
        previous = self.source.currentData()
        self.source.clear()
        self.node = self.window.current_sim() or ""
        for key, path in self.scan.get("sim_entries", []):
            self.source.addItem(key + ("（当前）" if path == self.node else ""), path)
        self.source.setCurrentIndex(max(0, self.source.findData(previous or self.node)))
        self.window.lst_selections.clear()
        self.window.lst_color_sets.clear()
        self.tools.setEnabled(False)
        self.owner.setText("请先在左侧选择模拟代理。")
        if not self.node:
            return
        self._load_layers()
        self._load_sets(self.scan.get("selection_sets", ()))
        self.owner.setText("当前代理   " + self.node.rsplit("|", 1)[-1])
        self.owner.setToolTip(self.node)
        self.tools.setEnabled(True)

    def _load_layers(self):
        self.layers = _layers(self.node)
        self.state = _metadata(self.node)
        current = self.layer.currentText().strip() or _DEFAULT
        self.layer.blockSignals(True)
        self.layer.clear()
        self.layer.addItems(list(dict.fromkeys(list(_PRESETS) + self.layers)))
        self.layer.setCurrentText(current)
        self.layer.blockSignals(False)
        self.window.lst_color_sets.clear()
        self.window.lst_color_sets.addItems(self.layers)
        self._info()

    def _load_sets(self, names):
        import maya.cmds as mc
        listing = self.window.lst_selections
        listing.clear()
        for name in names:
            if not mc.objExists(name):
                continue
            members = _set_members(name)
            current_count = sum(1 for member in members if member.partition(".")[0] == self.node)
            if not current_count:
                continue
            item = self.qt.QListWidgetItem("%s    %d / %d" % (name, current_count, len(members)))
            item.setData(self.core.Qt.UserRole, name)
            item.setToolTip("当前代理成员 / 选区全部成员。点击只选择当前代理成员。")
            listing.addItem(item)

    def _changed(self, text, sets=False):
        # 创建/删除集合时同步场景索引，否则切换区块再回来会丢失刚创建的 Pin。
        if sets and hasattr(self.window, "_refresh_after_edit"):
            self.window._refresh_after_edit()
            return text
        self.window.invalidate_checks()
        self._load_layers()
        if sets:
            import maya.cmds as mc
            names = [n for n in mc.ls(type="objectSet") or [] if _SET_PATTERN.match(n.rsplit(":", 1)[-1])]
            self._load_sets(sorted(names))
        return text

    def _ensure_current(self):
        created = ensure_weight_color_set([self.node], self._name())
        return self._changed(("已补齐并显示 " if created else "已切换至 ") + self._name())

    def _brush(self):
        import maya.cmds as mc
        import maya.mel as mel
        node, shape = _mesh(self.node)
        if _locks(node, _fn(shape), self._name()):
            raise ValueError("Maya 原生笔刷不识别工具锁定，请先解锁或使用局部填充。")
        self._ensure_current()
        mc.select(node, replace=True)
        mel.eval("PaintVertexColorTool;")
        return "正在绘制 %s，请使用 R 通道。" % self._name()

    def _heat(self):
        import maya.api.OpenMaya as om
        fn = _fn(_mesh(self.node)[1])
        values = _read(fn, self._name(), True)
        points = [(p.x, p.y, p.z) for p in fn.getPoints(om.MSpace.kWorld)]
        indices = list(fn.getTriangles()[1])
        triangles = list(zip(indices[::3], indices[1::3], indices[2::3]))
        title = self.node.rsplit("|", 1)[-1] + " / " + self._name()
        self.heat = _heat_map(self.window, title, points, triangles, values, _locks(self.node, fn, self._name()))

    def _heat_all(self):
        import maya.api.OpenMaya as om
        layer_name = self._name()
        entries = self.scan.get("sim_entries", [])
        if not entries:
            raise ValueError("当前范围没有可显示的模拟代理。")
        all_points, all_triangles, all_weights, all_locked = [], [], [], set()
        count = 0
        for _, path in entries:
            node, shape = _mesh(path)
            fn = _fn(shape)
            offset = len(all_points)
            all_points.extend((p.x, p.y, p.z) for p in fn.getPoints(om.MSpace.kWorld))
            indices = list(fn.getTriangles()[1])
            all_triangles.extend((a + offset, b + offset, c + offset)
                                 for a, b, c in zip(indices[::3], indices[1::3], indices[2::3]))
            all_weights.extend(_read(fn, layer_name, required=False))
            all_locked.update(i + offset for i in _locks(node, fn, layer_name))
            count += 1
        title = "全部代理 (%d) / %s" % (count, layer_name)
        self.heat_all = _heat_map(self.window, title, all_points, all_triangles, all_weights, all_locked)

    def _pin(self):
        _selection(self.node)
        short = self.node.rsplit("|", 1)[-1].rsplit(":", 1)[-1]
        name = "Pin_" + re.sub("^(?:.+_)?Sim_", "", short, flags=re.I)
        name, ok = self.qt.QInputDialog.getText(self.window, "创建固定边", "新建 Pin_* 选区名称", text=name)
        if ok:
            created, count = create_pin(self.node, name.strip(), self.rings.value(), self.curve.values)
            self.layer.setCurrentText(_DEFAULT)
            return self._changed("已创建 %s，写入 %d 个顶点。" % (created, count), True)

    def _occlusion_pin(self):
        if __package__:
            from . import ZionClothOcclusionPin
        else:
            import ZionClothOcclusionPin
        summary = ZionClothOcclusionPin.apply_occlusion_pin(
            self.node,
            close_rings=1,
            margin_rings=1,
            transition_rings=self.rings.value(),
            curve=self.curve.values,
            smooth_iterations=8,
            smooth_strength=0.6,
        )
        self.layer.setCurrentText(_DEFAULT)
        return self._changed(
            "已按遮挡更新 %s：固定 %d / 过渡 %d / 自由 %d 点。" % (
                summary["set_name"],
                summary["pinned_count"],
                summary["transition_count"],
                summary["free_count"],
            ),
            True,
        )

    def _apply_ramp(self):
        node, shape, indices = _selection(self.node)
        fn = _fn(shape)
        locked = _locks(node, fn, _DEFAULT)
        if indices & locked:
            raise ValueError("固定边中存在锁定点，请先解锁。")
        gradient = _gradient(_neighbors(fn), indices, self.rings.value(), self.curve.values)
        with _undo("Ramp"):
            count = _write(node, shape, _DEFAULT, gradient, locked)
        self.layer.setCurrentText(_DEFAULT)
        return self._changed("已重算 %d 个顶点的 MaxDistance。" % count)

    def _fill(self, value):
        count = fill_selected_vertices_weight(value, self._name(), self.node)
        return self._changed("已将 %d 个顶点的 %s 设为 %.3f。" % (count, self._name(), value))

    def _modify(self, operation):
        count = modify_weight(self.node, self._name(), operation, self.steps.value(), self.strength.value())
        return self._changed("已更新 %d 个顶点的 %s。" % (count, self._name()))

    def _grow(self, grow):
        return "已选中 %d 个顶点。" % change_selection(self.node, grow)

    def _lock(self, operation):
        count = lock_selected(self.node, self._name(), operation)
        self._load_layers()
        return "%s 已锁定 %d 个顶点。" % (self._name(), count)

    def _backup(self):
        name = self._name()
        if _metadata(self.node).get(name, {}).get("backup") and not self._confirm("覆盖 %s 已有的备份？" % name):
            return
        backup_weight(self.node, name)
        self._load_layers()
        return "已备份 %s，保存 Maya 场景后可继续使用。" % name

    def _restore(self, legacy):
        name = _DEFAULT if legacy else self._name()
        source = _LEGACY if legacy else "备份"
        if self._confirm("从 %s 覆盖 %s 所有未锁定顶点？" % (source, name)):
            count = restore_weight(self.node, name, legacy)
            self.layer.setCurrentText(name)
            return self._changed("已从 %s 还原 %d 个顶点。" % (source, count))

    def _transfer(self, mirror):
        selected_only = self.scope.isChecked()
        source = self.source.currentData()
        if not selected_only and not self._confirm("将修改整个代理目标范围中未锁定的 %s，继续？" % self._name()):
            return
        count = transfer_weight(self.node, source, self._name(), mirror, selected_only)
        return self._changed("已更新 %d 个顶点的 %s。" % (count, self._name()))

    def _save_set(self):
        import maya.cmds as mc
        members = mc.ls(selection=True, long=True) or []
        if not members or any(not re.match(r"^.+\.(?:vtx|f)\[", c) for c in members):
            raise ValueError("请在当前代理上选择顶点或面。")
        _selection(self.node)
        name, ok = self.qt.QInputDialog.getText(self.window, "预置选区", "新建 Pin_*、Sel_*、Chaos_*", text="Sel_Part")
        if ok:
            created, count = self.window.exp.create_preset_selection_set(name.strip())
            return self._changed("已创建 %s，共 %d 个成员。" % (created, count), True)

    def _set_name(self):
        item = self.window.lst_selections.currentItem()
        if not item:
            raise ValueError("请先在列表中选择一个预置选区。")
        return item.data(self.core.Qt.UserRole)

    def _select_set(self):
        import maya.cmds as mc
        name = self._set_name()
        members = [m for m in _set_members(name) if m.partition(".")[0] == self.node]
        if members:
            mc.select(members, replace=True)
            return "已选中 %s 中当前代理的 %d 个成员。" % (name, len(members))

    def _delete_set(self):
        import maya.cmds as mc
        name = self._set_name()
        members = _set_members(name)
        if not members or any(m.partition(".")[0] != self.node for m in members):
            raise ValueError("共享或已改变的选区不能在单个代理中删除，请在 Maya 集合编辑器中检查。")
        if mc.nodeType(name) != "objectSet" or mc.attributeQuery("zionSimTargets", node=name, exists=True):
            raise ValueError("此集合用于绑定或其他用途，请在对应模块操作。")
        if self._confirm("删除 %s（%d 个成员）？保留顶点权重。" % (name, len(members))):
            with _undo("DeleteSet"):
                mc.delete(name)
            return self._changed("已删除 %s。" % name, True)


def build_page(window):
    window.weight_editor = _WeightEditor(window)
    return window.weight_editor.page


def refresh(window, scan):
    try:
        window.weight_editor.refresh(scan)
    except (RuntimeError, ValueError, AttributeError, ImportError, TypeError) as exc:
        window.weight_editor.tools.setEnabled(False)
        window.weight_editor.owner.setText("无法读取当前代理权重，请检查后刷新。%s" % exc)
