# -*- coding: utf-8 -*-
"""Maya KawaiiBones.Maya/1 -> Zion UE 5.8 / Kawaii Physics 1.21.0."""
import builtins
import os
import traceback
import hashlib
import json
import math
from pathlib import Path
import re
import time

import unreal as ue

ASSETS = ue.EditorAssetLibrary
USER = re.sub(r"[^A-Za-z0-9_]", "", os.environ.get("USERNAME", "")) or "Local"
OUTPUT = f"/Game/Developers/{USER}/KawaiiBones"
INBOX = Path(ue.Paths.convert_relative_path_to_full(ue.Paths.project_saved_dir())) / "KawaiiBones"
TAG = "KawaiiBones.Source"
FIELDS = ("Damping", "Stiffness", "WorldDampingLocation", "WorldDampingRotation", "LimitAngle")
CURVES = ("DampingCurveData", "StiffnessCurveData", "LimitAngleCurveData")


def number(value, high):
    if type(value) not in (int, float) or not 0 <= value <= high:
        raise ValueError(f"参数超出范围 0–{high}，收到 {value!r}")
    return float(value)


def properties(node):
    settings = node["PhysicsSettings"]
    values = {key: number(settings[key], 180 if key == "LimitAngle" else 1) for key in FIELDS}
    curves = {}
    for field, points in node.get("Curves", {}).items():
        if field not in CURVES or not points:
            raise ValueError(f"无效的曲线 {field}")
        keys = [(number(x, 1), number(y, 100)) for x, y in points]
        if any(a[0] >= b[0] for a, b in zip(keys, keys[1:])):
            raise ValueError(f"曲线时间必须递增 {field}")
        curves[field] = keys
    return values, curves


def xyz(vector):
    return vector.x, vector.y, vector.z


def read_mesh(mesh):
    # Read reference positions and weights from the same LOD and vertex index space.
    dynamic, result = ue.GeometryScript_AssetUtils.copy_mesh_from_skeletal_mesh(
        mesh, ue.DynamicMesh(), ue.GeometryScriptCopyMeshFromAssetOptions(),
        ue.GeometryScriptMeshReadLOD())
    if result != ue.GeometryScriptOutcomePins.SUCCESS:
        raise ValueError(f"无法读取 {mesh.get_name()} 的 LOD 0 蒙皮")
    return dynamic


class ReferenceSkeleton:
    """Read-only LOD 0 hierarchy; never enter skeleton edit mode on the source mesh."""
    def __init__(self, dynamic):
        _, bones = dynamic.get_all_bones_info()
        self.bones = {str(b.name): b for b in bones}
        names = {b.index: str(b.name) for b in bones}
        self.parents = {str(b.name): names.get(b.parent_index) for b in bones}
        self.children = {name: [] for name in self.bones}
        for name, parent in self.parents.items():
            if parent is not None:
                self.children[parent].append(name)
        if not self.bones:
            raise ValueError("LOD 0 未包含参考骨架，请检查网格蒙皮。")

    def get_bone_transform(self, name, world):
        bone = self.bones[name]
        return bone.world_transform if world else bone.local_transform

    def get_parent_name(self, name):
        return self.parents[name]


def skin_samples(dynamic, joints):
    by_index = {}
    for joint in joints:
        _, found, index = dynamic.get_bone_index(joint)
        if not found:
            raise ValueError(f"蒙皮骨架缺少 {joint}")
        by_index[index] = joint
    samples = {name: {} for name in joints}
    for vertex in range(dynamic.get_num_vertex_i_ds()):
        _, influences, valid = dynamic.get_vertex_bone_weights(vertex)
        if valid:
            for influence in influences:
                name = by_index.get(influence.bone_index)
                if name and influence.weight > 0:
                    samples[name][vertex] = influence.weight
    return samples


def section_radius(dynamic, weights, center, direction):
    """Intersect the weighted surface with the normal plane at this joint."""
    if not weights:
        return 0.0
    length = math.hypot(*direction)
    axis = tuple(x / length for x in direction) if length > 1e-7 else (0, 0, 0)
    cutoff = max(weights.values()) * 0.5
    offsets = {}

    def offset(index):
        if index not in offsets:
            point = xyz(dynamic.get_vertex_position(index)[0])
            delta = tuple(p - c for p, c in zip(point, center))
            depth = sum(x * y for x, y in zip(delta, axis))
            offsets[index] = delta, depth
        return offsets[index]

    section = 0.0
    projected = 0.0
    for vertex, weight in weights.items():
        if weight < cutoff:
            continue
        delta, depth = offset(vertex)
        projected = max(projected, math.sqrt(max(0, sum(x*x for x in delta) - depth*depth)))
        if abs(depth) < 1e-7:
            section = max(section, math.hypot(*delta))
            continue
        for neighbor in dynamic.get_vertex_connected_vertices(vertex)[1]:
            other, end = offset(neighbor)
            if depth * end > 0:
                continue
            t = depth / (depth - end)
            if weight + (weights.get(neighbor, 0) - weight) * t < cutoff:
                continue
            point = [a + (b - a) * t for a, b in zip(delta, other)]
            section = max(section, math.hypot(*point))
    # Some joint pivots (especially tips) are outside their patch of skin.
    return section or projected


def fit_chain(skeleton, dynamic, samples, joints, settings, curves):
    positions = {name: xyz(skeleton.get_bone_transform(name, True).translation) for name in joints}
    distances = {}
    children = {name: [] for name in joints}
    for name in joints:
        parent = str(skeleton.get_parent_name(name))
        if parent in children:
            children[parent].append(name)
            # Kawaii uses local reference translations for curve time.
            translation = skeleton.get_bone_transform(name, False).translation
            distances[name] = distances[parent] + math.hypot(*xyz(translation))
        else:
            distances[name] = 0.0
    longest = max(distances.values())
    radii = {}
    for name, center in positions.items():
        parent = str(skeleton.get_parent_name(name))
        start = positions.get(parent, center)
        end = positions[children[name][0]] if len(children[name]) == 1 else center
        direction = tuple(b - a for a, b in zip(start, end))
        radius = section_radius(dynamic, samples[name], center, direction)
        # Equal normalized lengths share one key in a Kawaii node.
        time_key = round(distances[name] / longest, 6) if longest else 0.0
        radii[time_key] = max(radii.get(time_key, 0), round(radius, 6))
    base = max(radii.values())
    settings["Radius"] = base
    if base:
        curves["RadiusCurveData"] = [(t, round(r / base, 7)) for t, r in sorted(radii.items())]
    else:
        ue.log_warning(f"[KawaiiBones] {joints[0]} 无有效蒙皮范围，碰撞半径为 0")
    ue.log(f"[KawaiiBones] {joints[0]} skin radii (cm) {list(radii.values())}")


# Anatomical collision drivers only. Maya supplies the dynamic roots independently.
BODY_NAME = re.compile(
    r"(?:^|[_:.])(?:head|neck|spine|chest|hips|pelvis|kosi|upperchest|"
    r"armup|armlow|upperarm|lowerarm|forearm|hand|legup|leglow|thigh|calf|shin|foot|"
    r"leftarm|rightarm|leftforearm|rightforearm|leftupleg|rightupleg|leftleg|rightleg)"
    r"(?:_?\d+)?(?:_s)?(?:[_.][lr])?$", re.I)
SKIN_SLOT = re.compile(r"(?:^|[_ .-])(?:skin|body|head|face|肤|身体|皮肤)(?:[_ .-]|\d|$)", re.I)
RADIUS_SCALE = 0.95


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[round(fraction * (len(ordered) - 1))]


def fit_body_shape(name, transform, points):
    # Find the longest axis in component space. Work in cm even on scaled bones.
    center = tuple(sum(coords) / len(points) for coords in zip(*points))
    offsets = [tuple(p - c for p, c in zip(point, center)) for point in points]
    columns = list(zip(*offsets))
    matrix = [[dot(a, b) for a in columns] for b in columns]
    axis = max(matrix, key=lambda row: dot(row, row))
    for _ in range(16):
        direction = [dot(row, axis) for row in matrix]
        size = math.hypot(*direction)
        if size < 1e-16:
            return None
        axis = tuple(x / size for x in direction)

    depths = [dot(v, axis) for v in offsets]
    low, high = (percentile(depths, q) for q in (0.025, 0.975))
    if high - low < 1e-5:
        return None
    sections = [[] for _ in range(8)]
    for offset, z in zip(offsets, depths):
        if low <= z <= high:
            index = min(7, int(8 * (z - low) / (high - low)))
            sections[index].append(math.sqrt(max(0, dot(offset, offset) - z*z)))
    widths = [percentile(row, 0.90) for row in sections if row]
    # 1.21 only has uniform capsules. Use the upper quartile, preserving axial extent.
    radius = percentile(widths, 0.75) * RADIUS_SCALE
    length = high - low - 2 * radius

    def location(mid):
        point = ue.Vector(*(c + mid * d for c, d in zip(center, axis)))
        local = transform.inverse_transform_location(point)
        return f"(X={local.x:.7f},Y={local.y:.7f},Z={local.z:.7f})"

    driver = f'DrivingBone=(BoneName={json.dumps(name, ensure_ascii=False)})'
    if length <= 1e-4 or radius <= 1e-5:
        radius = percentile([math.hypot(*p) for p in offsets], 0.85) * RADIUS_SCALE
        if radius <= 1e-5:
            return None
        return "SphericalLimits", f"({driver},OffsetLocation={location(0)},Radius={radius:.7f})"
    mid = (low + high) / 2
    rotation = ue.MathLibrary.make_rot_from_z(transform.inverse_transform_direction(ue.Vector(*axis)))
    angles = f"(Pitch={rotation.pitch:.7f},Yaw={rotation.yaw:.7f},Roll={rotation.roll:.7f})"
    return ("CapsuleLimits",
            f"({driver},OffsetLocation={location(mid)},OffsetRotation={angles},"
            f"Radius={radius:.7f},Length={length:.7f})")


def body_limits(mesh, skeleton, dynamic, samples, drivers, occupied):
    materials = [str(m.material_slot_name) for m in mesh.materials]
    slots = {i for i, name in enumerate(materials) if SKIN_SLOT.search(name)
             and not re.search(r"(?:^|[_ .-])(?:acs|accessory|hair|hat|mask|cloth)(?:[_ .-]|$)", name, re.I)}
    if not slots:
        ue.log_warning('[KawaiiBones] 未识别到皮肤材质，使用未被动骨控制的表面估算。衣物可能影响碰撞，请检查。')
    moving = {vertex for name in occupied for vertex, weight in samples[name].items() if weight >= 0.1}
    allowed = {}

    def is_skin(vertex):
        if vertex in moving:
            return False
        if not slots:
            return True
        if vertex not in allowed:
            triangles = dynamic.get_vertex_connected_triangles(vertex)[1]
            allowed[vertex] = any(dynamic.get_triangle_material_id(t)[0] in slots for t in triangles)
        return allowed[vertex]

    limits = {}
    for name in sorted(drivers):
        weights = samples[name]
        if not weights:
            continue
        selected = [(v, w) for v, w in weights.items() if w >= 0.02 and is_skin(v)]
        if not selected:
            continue
        threshold = 0.35 * max(w for _, w in selected)
        points = [xyz(dynamic.get_vertex_position(v)[0]) for v, w in selected if w >= threshold]
        if len(points) < 8:
            continue
        shape = fit_body_shape(name, skeleton.get_bone_transform(name, True), points)
        if shape:
            field, text = shape
            limits.setdefault(field, []).append(text)
    if not limits:
        ue.log_warning("[KawaiiBones] 未匹配身体蒙皮。请检查 UE 脚本中的 BODY_NAME 和 SKIN_SLOT。")
    else:
        ue.log(f"[KawaiiBones] Body collision: {[(k, len(v)) for k, v in limits.items()]}, slots {sorted(slots)}")
    return limits


def match_chains(mesh, document):
    if document.get("Schema") != "KawaiiBones.Maya/1" or not document.get("Nodes"):
        raise ValueError("请选择 Maya 动骨插件导出的非空 JSON")
    dynamic = read_mesh(mesh)
    skeleton = ReferenceSkeleton(dynamic)
    names = {name.casefold(): name for name in skeleton.bones}
    occupied = set()
    chains = []
    joint_groups = []
    for node in document["Nodes"]:
        root = node["RootBone"]
        source = node["Bones"]
        if len(source) < 2 or source[0]["Name"] != root or source[0]["Parent"] is not None:
            raise ValueError(f"父骨骼或子链无效 {root}")
        mapping = {}
        for index, bone in enumerate(source):
            name = bone["Name"]
            parent = mapping.get(bone["Parent"])
            if name in mapping or (index and not parent):
                raise ValueError(f"骨骼重复或父子顺序有误 {name}")
            # FBX spaces may be escaped in Maya and replaced by '-' in Unreal.
            candidates = [name]
            if "FBXASC032" in name:
                candidates.extend(name.replace("FBXASC032", sep) for sep in ("-", "_", " "))
            matches = []
            for alias in candidates:
                actual = names.get(alias.casefold())
                if actual and (not parent or str(skeleton.get_parent_name(actual)) == parent):
                    matches.append(actual)
                    if alias == name:
                        break
            if len(matches) != 1:
                raise ValueError(f"{mesh.get_name()} 无法唯一匹配 {parent or '根'} → {name}")
            actual = matches[0]
            if actual in occupied:
                raise ValueError(f"多条链重复控制关节 {actual}")
            occupied.add(actual)
            mapping[name] = actual
            if actual != name:
                ue.log(f"[KawaiiBones] {name} -> {actual}")
        included = set(mapping.values())
        exclude = sorted({str(child) for joint in included
                          for child in skeleton.children[joint]
                          if str(child) not in included})
        values, curves = properties(node)
        joint_groups.append(list(mapping.values()))
        chains.append((mapping[root], exclude, values, curves))
    drivers = {name for name in names.values() if BODY_NAME.search(name)} - occupied
    samples = skin_samples(dynamic, occupied | drivers)
    limits = body_limits(mesh, skeleton, dynamic, samples, drivers, occupied)
    for joints, (_, _, settings, curves) in zip(joint_groups, chains):
        fit_chain(skeleton, dynamic, samples, joints, settings, curves)
    ue.log(f"[KawaiiBones] {len(chains)} chains, {len(occupied)} bones")
    return chains, limits


# UE 5.8 exposes graph spawners under localized action names, not stable class IDs.
ACTIONS = {
    "LinkedInputPose": ("InputPose", "输入姿势", "输入姿态"),
    "LocalToComponentSpace": ("LocalToComponent", "本地到组件空间", "局部到组件空间"),
    "KawaiiPhysics": ("KawaiiPhysics",),
    "ComponentToLocalSpace": ("ComponentToLocal", "从组件空间到本地", "组件空间到局部"),
}
WIND_SCALE = 1.0


def node_text(chain, limits):
    root, exclude, settings, curves = chain
    def bone(name):
        return '(BoneName=' + json.dumps(name, ensure_ascii=False) + ')'
    fields = ["RootBone=" + bone(root), "bEnableWind=True", f"WindScale={WIND_SCALE:.6f}"]
    if exclude:
        fields.append("ExcludeBones=(" + ",".join(map(bone, exclude)) + ")")
    fields.append("PhysicsSettings=(" + ",".join(f"{k}={v:.9f}" for k, v in settings.items()) + ")")
    for key, shapes in limits.items():
        fields.append(key + "=(" + ",".join(shapes) + ")")
    for key, points in curves.items():
        keys = ",".join(f"(InterpMode=RCIM_Linear,Time={x:.9f},Value={y:.9f})" for x, y in points)
        fields.append(f"{key}=(EditorCurveData=(Keys=({keys})),ExternalCurve=None)")
    return "(" + ",".join(fields) + ")"


def verify_settings(node, chain, limits):
    root, exclude, settings, curves = chain
    raw = node.get_editor_property("node").export_text()
    def field(key):
        # UE exports nested UStruct values in parentheses, separated by commas.
        m = re.search(r"(?:\(|,)" + key + "=", raw)
        if not m:
            raise RuntimeError(f"{root} 缺少 {key}")
        start = m.end()
        depth = 0
        for i in range(start, len(raw)):
            if not depth and raw[i] in ',)':
                return raw[start:i]
            depth += (raw[i] == '(') - (raw[i] == ')')
        raise RuntimeError(f"{root} 读取 {key} 失败")
    def bones(text):
        return re.findall(r'BoneName="?([^",)]+)', text)
    if bones(field('RootBone')) != [root] or bones(field('ExcludeBones')) != exclude:
        raise RuntimeError(f"{root} 根骨或排除骨回读失败")
    if field('bEnableWind') != 'True' or not math.isclose(float(field('WindScale')), WIND_SCALE):
        raise RuntimeError(f"{root} 场景风回读失败")
    for key in ('SphericalLimits', 'CapsuleLimits'):
        shapes = limits.get(key, [])
        if bones(field(key)) != bones(','.join(shapes)):
            raise RuntimeError(f"{root} 身体碰撞 {key} 回读失败")
    values = field('PhysicsSettings')
    for key, expected in settings.items():
        m = re.search(r"(?:\(|,)" + key + r"=([^,)]+)", values)
        if not m or not math.isclose(float(m[1]), expected, abs_tol=1e-5):
            raise RuntimeError(f"{root} 参数 {key} 回读失败")
    for key, points in curves.items():
        text = field(key)
        # UE 5.8 omits FRichCurveKey fields equal to defaults (notably Time=0).
        keys = text.partition('Keys=(')[2].partition('),DefaultValue=')[0]
        pairs = []
        for item in re.findall(r'\(([^()]*)\)', keys):
            values = dict(re.findall(r'(Time|Value)=([-\d.eE+]+)', item))
            pairs.append((float(values.get('Time', 0)), float(values.get('Value', 0))))
        if len(pairs) != len(points) or any(abs(float(x)-a)>1e-5 or abs(float(y)-b)>1e-5
                                             for (x,y),(a,b) in zip(pairs, points)):
            raise RuntimeError(f"{root} 曲线 {key} 回读失败 {text[:350]}")
    ue.log(f"[KawaiiBones] verified {root} ({len(curves)} curves)")


def graph(bp):
    editor = ue.BlueprintGraphEditor.get_graph_editor_by_name(bp, 'AnimGraph')
    if not editor:
        raise RuntimeError('无法找到 AnimGraph')
    return editor


def kind(node):
    return node.get_class().get_name().removeprefix('AnimGraphNode_')


def layout(chains):
    return ['LinkedInputPose', 'LocalToComponentSpace'] + ['KawaiiPhysics']*len(chains) + ['ComponentToLocalSpace','Root']


def verify(bp, chains, limits):
    editor = graph(bp)
    nodes = editor.list_all_nodes()
    roots = [node for node in nodes if kind(node) == 'Root']
    if len(roots) != 1 or len(nodes) != len(chains)+4:
        raise RuntimeError('蓝图结构已变化，不覆盖。')
    n = roots[0]
    remaining = list(chains)
    for expected in reversed(layout(chains)):
        if kind(n) != expected:
            raise RuntimeError(f'节点连接不符：应为 {expected}，实际为 {kind(n)}')
        if expected == 'KawaiiPhysics':
            verify_settings(n, remaining.pop(), limits)
        if expected != 'LinkedInputPose':
            pin = {'Root':'Result','LocalToComponentSpace':'LocalPose'}.get(expected, 'ComponentPose')
            links = n.find_input_pin(pin).list_connected_pins()
            if len(links) != 1:
                raise RuntimeError(f'{expected} 姿势输入未连接')
            n = links[0].get_owning_node()
    if editor.list_nodes_with_errors() or bp.status not in (ue.BlueprintStatus.BS_UP_TO_DATE, ue.BlueprintStatus.BS_UP_TO_DATE_WITH_WARNINGS):
        raise RuntimeError(f'蓝图编译状态异常：{bp.status}')


def build(bp, chains, limits):
    editor = graph(bp)
    nodes = editor.list_all_nodes()
    if len(nodes) != 1 or kind(nodes[0]) != 'Root':
        raise RuntimeError('仅支持新建的空动画蓝图')
    root = nodes[0]
    actions = editor.list_available_nodes([])
    spawn = {}
    for key, titles in ACTIONS.items():
        matches = {a for a in actions if a.rsplit('|',1)[-1] in titles}
        if len(matches) != 1:
            raise RuntimeError(f'找不到唯一的 {key} 节点，请检查插件及编辑器语言（简中/英文）。')
        spawn[key] = matches.pop()
    previous = None
    it = iter(chains)
    order = layout(chains)
    for i, key in enumerate(order):
        pos = ue.Vector2D((i + 1 - len(order))*340, 0)
        n = root if key == 'Root' else editor.create_node_from_name(spawn[key], pos, [])
        if not n or kind(n) != key:
            raise RuntimeError('无法添加节点 ' + key)
        if key == 'KawaiiPhysics':
            value = n.get_editor_property('node')
            if not value.import_text(node_text(next(it), limits)):
                raise RuntimeError('Kawaii Physics 1.21 参数写入失败')
            n.set_editor_property('node', value)
        if previous:
            pin = {'Root':'Result','LocalToComponentSpace':'LocalPose'}.get(key, 'ComponentPose')
            if not previous.list_output_pins()[0].try_create_connection(n.find_input_pin(pin)):
                raise RuntimeError(f'无法连接 {key}')
        previous = n
    ue.BlueprintEditorLibrary.compile_blueprint(bp)
    verify(bp, chains, limits)


def confirm(path, package, chains, limits):
    message = (f"网格：{package}\n骨链：{len(chains)} 条，身体碰撞：{sum(map(len,limits.values()))} 个\n"
               f"将新建并保存后处理动画蓝图：\n{path}\n\n不会绑定网格或替换已有蓝图。是否创建？")
    return ue.EditorDialog.show_message('Kawaii Bones · 新建预览蓝图', message, ue.AppMsgType.YES_NO,
                                        ue.AppReturnType.NO) == ue.AppReturnType.YES


def generate(filename, data=None):
    if data is None:
        data = Path(filename).read_text(encoding='utf-8-sig')
        data = json.loads(data)
    package = data.get('TargetMesh')
    if not isinstance(package, str) or not re.fullmatch(r'/Game/(?:[\w-]+/)*[\w-]+', package):
        raise ValueError('请在 Maya 明确填写 TargetMesh 后重新导出。')
    if not ASSETS.does_asset_exist(package):
        raise ValueError('找不到骨骼网格 ' + package)
    mesh = ASSETS.load_asset(package)
    if not isinstance(mesh, ue.SkeletalMesh):
        raise ValueError('目标不是骨骼网格 ' + package)
    skeleton = mesh.get_editor_property('skeleton')
    if not skeleton:
        raise ValueError('目标没有关联骨架')
    chains, limits = match_chains(mesh, data)
    signature = json.dumps(['Zion1.2', mesh.get_path_name(), skeleton.get_path_name(), chains, limits, WIND_SCALE], sort_keys=True)
    digest = hashlib.sha256(signature.encode()).hexdigest()
    name = f'ABP_{mesh.get_name()}_Kawaii_{digest[:10]}'
    path = OUTPUT + '/' + name
    if ASSETS.does_asset_exist(path):
        existing = ASSETS.load_asset(path)
        if not isinstance(existing, ue.AnimBlueprint) or ASSETS.get_metadata_tag(existing, TAG) != digest:
            raise RuntimeError('资产名冲突，不覆盖 ' + path)
        verify(existing, chains, limits)
        ue.log('[KawaiiBones] 已复用 ' + path)
        return existing
    if not confirm(path, package, chains, limits):
        ue.log('[KawaiiBones] 已取消 ' + path)
        return None
    if ASSETS.does_asset_exist(path):
        raise RuntimeError('目标已存在，不覆盖 ' + path)
    factory = ue.AnimBlueprintFactory()
    factory.set_editor_property('target_skeleton', skeleton)
    factory.set_editor_property('parent_class', ue.AnimInstance.static_class())
    bp = ue.AssetToolsHelpers.get_asset_tools().create_asset(name, OUTPUT, ue.AnimBlueprint, factory)
    if not bp:
        raise RuntimeError('无法创建 ' + path)
    try:
        build(bp, chains, limits)
        ASSETS.set_metadata_tag(bp, TAG, digest)
        if not ASSETS.save_loaded_asset(bp, False):
            raise RuntimeError('保存失败 ' + path)
    except Exception:
        # Force-deleting an in-use graph can invalidate the editor's undo history.
        ue.log_warning('[KawaiiBones] 未完成验证或保存，请不要保存本次新建的蓝图：' + path)
        raise
    ue.log('[KawaiiBones] 新建成功 ' + path)
    return bp


class Inbox:
    def __init__(self, include_latest=True):
        self.busy = False
        self.next_check = 0
        self.callback = None
        self.pending = {}
        self.processed = self.files()
        if include_latest and self.processed:
            # Manual launch can consume the last export, but never replay an entire backlog.
            newest = max(self.processed, key=self.processed.get)
            del self.processed[newest]

    @staticmethod
    def files():
        result = {}
        for path in INBOX.rglob('*.json'):
            if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(INBOX.resolve()):
                info = path.stat()
                result[path] = (info.st_mtime_ns, info.st_size)
        return result

    def scan(self):
        files = self.files()
        for path, stamp in files.items():
            if self.processed.get(path) == stamp or self.pending.get(path) != stamp:
                continue
            self.processed[path] = stamp
            export_id = None
            try:
                data = json.loads(path.read_text(encoding='utf-8-sig'))
                export_id = data.get('ExportId')
                bp = generate(path, data)
                if bp:
                    result = '已验证蓝图：' + bp.get_path_name().split('.')[0]
                    try:
                        ue.EditorAssetLibrary.sync_browser_to_objects([bp.get_path_name()])
                    except Exception as error:
                        ue.log_warning(f'[KawaiiBones] 无法定位内容浏览器：{error}')
                else:
                    result = 'UE 已取消，未创建蓝图。'
            except Exception as error:
                result = 'UE 处理失败：' + str(error)
                ue.log_error(f'[KawaiiBones] {path}: {traceback.format_exc()}')
            if export_id:
                # Replies have a separate extension; stale responses cannot acknowledge newer exports.
                reply = path.with_suffix('.json.result')
                tmp = reply.with_suffix('.tmp')
                tmp.write_text(json.dumps({'ExportId':export_id, 'Message':result}, ensure_ascii=False), encoding='utf-8')
                tmp.replace(reply)
            break  # at most one potentially modal operation per tick
        self.pending = files
        self.processed = {p:s for p,s in self.processed.items() if p in files}

    def tick(self, delta):
        if self.busy or time.monotonic() < self.next_check:
            return
        self.next_check = time.monotonic() + 1
        self.busy = True
        try:
            if ue.AssetRegistryHelpers.get_asset_registry().is_loading_assets():
                return
            if ue.get_editor_subsystem(ue.UnrealEditorSubsystem).get_game_world():
                return
            self.scan()
        except Exception as error:
            ue.log_warning(f'[KawaiiBones] 监听异常：{error}')
            self.next_check = time.monotonic() + 10
        finally:
            self.busy = False


# A persistent handle survives repeated Execute Python Script invocations without duplicate listeners.
KEY = '_kawaii_bones_zion_receiver_12'


def stop():
    old = getattr(builtins, KEY, None)
    if old and old.callback is not None:
        ue.unregister_slate_post_tick_callback(old.callback)
        old.callback = None
        delattr(builtins, KEY)
        ue.log('[KawaiiBones] 已停止接收')


def start(include_latest=True):
    if '-run=' in ue.SystemLibrary.get_command_line().lower():
        return
    if not ue.SystemLibrary.get_engine_version().startswith('5.8.'):
        raise RuntimeError('此接收器仅适用于 UE 5.8 和 Kawaii Physics 1.21。')
    required = ('AnimGraphNode_KawaiiPhysics','BlueprintGraphEditor','BlueprintEditorLibrary',
                'GeometryScript_AssetUtils','DynamicMesh','UnrealEditorSubsystem','EditorDialog')
    missing = [name for name in required if not hasattr(ue, name)]
    if missing:
        raise RuntimeError('UE 缺少接口，请检查插件：' + ', '.join(missing))
    stop()
    inbox = Inbox(include_latest)
    inbox.callback = ue.register_slate_post_tick_callback(inbox.tick)
    setattr(builtins, KEY, inbox)
    ue.log(f'[KawaiiBones] 监听 {INBOX}；确认后仅新建至 {OUTPUT}')
    return inbox


if __name__ == '__main__':
    start()
