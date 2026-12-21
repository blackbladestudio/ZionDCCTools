# -*- coding: utf-8 -*-
"""Maya 布料区块、显示快照、场景配置。仅在操作时导入 Maya。"""
import base64
import colorsys
from contextlib import contextmanager
import hashlib
import json
import os
import re
import uuid


def _cmds():
    import maya.cmds as mc
    return mc


@contextmanager
def edit(name):
    """One named undo step. Never undo the user's previous command on a failed first write."""
    mc = _cmds()
    if not mc.undoInfo(q=True, state=True):
        raise ValueError("请先启用 Maya 撤销功能。")
    token = name + "_" + uuid.uuid4().hex[:8]
    mc.undoInfo(openChunk=True, chunkName=token)
    try:
        yield
    except Exception:
        mc.undoInfo(closeChunk=True)
        if mc.undoInfo(q=True, undoName=True) == token:
            mc.undo()
        raise
    else:
        mc.undoInfo(closeChunk=True)


@contextmanager
def transient():
    mc = _cmds()
    enabled = mc.undoInfo(q=True, state=True)
    if enabled:
        mc.undoInfo(stateWithoutFlush=False)
    try:
        yield
    finally:
        if enabled:
            mc.undoInfo(stateWithoutFlush=True)


def configuration(value=None):
    mc = _cmds()
    if not hasattr(mc, "fileInfo"):
        return {}
    key = "ZionClothWorkspaceV2"
    if value is not None:
        payload = base64.b64encode(json.dumps(value, ensure_ascii=False).encode("utf8")).decode("ascii")
        mc.fileInfo(key, payload)
        return value
    data = mc.fileInfo(key, q=True) or []
    if not data:
        return {}
    decoded = json.loads(base64.b64decode(data[0]).decode("utf8"))
    if not isinstance(decoded, dict) or decoded.get("version") != 2:
        raise ValueError("场景布料配置版本不匹配，请重新指定资产。")
    return decoded


def signature(fingerprint, path):
    if not fingerprint or not path or not os.path.isfile(path):
        return ""
    # Compare with the actual companion file, even if somebody replaced it outside Maya.
    digest = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode("utf8"))
    digest.update(os.path.normcase(os.path.abspath(path)).encode("utf8"))
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def capture_scope(use_group):
    mc = _cmds()
    chosen = list(dict.fromkeys(c.split(".", 1)[0] for c in mc.ls(sl=True, long=True) or []))
    if not chosen:
        raise ValueError("请先在 Maya 选择角色组或待锁定的网格。")
    if any(re.match(r"^\|(?:ZionClothAux|zionClothOverlay\d*)(?:\||$)", n) for n in chosen):
        raise ValueError("预览和备份不能作为交付对象。")
    if not all(mc.nodeType(n) == "transform" for n in chosen):
        raise ValueError("请选角色组或模型，不能使用集合或骨骼作为导出范围。")
    if not use_group:
        return {"nodes": chosen}
    roots = set()
    for node in chosen:
        parts = node.split("|")
        match = next((i for i in reversed(range(1, len(parts)))
                      if re.match(r"^SKM?_", parts[i].split(":")[-1], re.I)), None)
        roots.add("|".join(parts[:match + 1]) if match else node)
    if len(roots) != 1:
        raise ValueError("请选择一个角色根组。其他外部代理可用「追加」纳入。")
    return {"root": roots.pop(), "nodes": []}


def in_scope(node, scope):
    if not scope:
        return True
    return any(parent and (node == parent or node.startswith(parent + "|"))
               for parent in [scope.get("root")] + list(scope.get("nodes", [])))


def render_faces(exp, faces, scope):
    mc = _cmds()
    components = mc.ls(faces, long=True, flatten=True) if faces else []
    if not components or any(".f[" not in f for f in components):
        raise ValueError("请在渲染高模上选择面，不要混选其他组件。")
    for mesh in {f.partition(".")[0] for f in components}:
        if exp._parse_block_role_and_name(mesh)[0] == "sim" or exp._is_non_lod0_dag_path(mesh, mc):
            raise ValueError("绑定仅接受 LOD0 渲染网格的面。")
        if not in_scope(mesh, scope) or re.match(r"^\|(?:ZionClothAux|zionClothOverlay\d*)\|", mesh):
            raise ValueError("高模不在当前资产范围内，请检查角色组。")
    return set(components)


def members(name):
    mc = _cmds()
    return mc.ls(mc.sets(name, q=True) or [], flatten=True, long=True) or []


def validate_set(exp, name, scope):
    mc = _cmds()
    if mc.nodeType(name) != "objectSet" or name.split(":")[-1].lower().startswith("zioncloth_"):
        raise ValueError("不能修改系统集合或导出专用面集。")
    return render_faces(exp, members(name), scope)


def change_members(exp, name, scope, action):
    mc = _cmds()
    old = validate_set(exp, name, scope)
    chosen = render_faces(exp, mc.ls(sl=True, long=True), scope)
    new = {"add": old | chosen, "remove": old - chosen, "replace": chosen}[action]
    if not new:
        raise ValueError("操作会清空整个面集。若确实不再需要，请使用删除面集。")
    with edit("ZionClothEditFaces"):
        if new - old:
            mc.sets(sorted(new - old), add=name)
        if old - new:
            mc.sets(sorted(old - new), remove=name)
    return len(new)


def bind_faces(exp, faces, targets, scope):
    mc = _cmds()
    chosen = render_faces(exp, faces, scope)
    keys = list(dict.fromkeys(targets))
    base = "Cloth_" + exp._sanitize_usd_identifier("_".join(keys) or "Static")
    name = base
    count = 1
    while mc.objExists(name):
        count += 1
        name = base + "_" + str(count)
    with edit("ZionClothBindFaces"):
        name = mc.sets(sorted(chosen), name=name)
        try:
            mc.addAttr(name, longName="zionSimTargets", dataType="string")
            mc.setAttr(name + ".zionSimTargets", ",".join(keys), type="string")
        except Exception:
            mc.delete(name)
            raise
    return name


def rename_proxy(exp, scan, node, raw):
    """Rewrite explicit drivers, and preserve automatic render matches that would disappear."""
    mc = _cmds()
    new_name = raw.strip()
    if not new_name.lower().startswith("sim_"):
        new_name = "Sim_" + new_name
    role, new_key, _ = exp._parse_block_role_and_name(new_name)
    if role != "sim" or not re.fullmatch(r"Sim_[A-Za-z0-9_]+", new_name, flags=re.I):
        raise ValueError("代理名请使用 Sim_ 加字母、数字或下划线。")
    old = dict((path, key) for key, path in scan["sim_entries"]).get(node)
    if any(n != node and k.lower() == new_key.lower() for k, n in scan["sim_entries"]):
        raise ValueError("范围内已有同名模拟区块。")
    if old and sum(1 for k, _ in scan["sim_entries"] if k == old) > 1:
        raise ValueError("有重名区块，无法判断绑定归属。请先限定角色范围。")
    parent, _, leaf = node.rpartition("|")
    namespace = leaf[:-len(leaf.split(":")[-1])]
    dest = parent + "|" + namespace + new_name
    if dest == node:
        return node
    if mc.objExists(dest):
        raise ValueError("场景中已存在该名称。")
    changes = {}
    if old:
        for key, render in scan["render_entries"]:
            targets = exp.default_cloth_targets(scan, key, render)
            if old in targets:
                changes[render] = targets
        for name in scan.get("render_face_sets", []):
            if mc.attributeQuery("zionSimTargets", node=name, exists=True) and old in exp._sim_targets(name):
                changes[name] = exp._sim_targets(name)
        for n in changes:
            if mc.attributeQuery("zionSimTargets", node=n, exists=True) and not mc.getAttr(n + ".zionSimTargets", settable=True):
                raise ValueError("绑定已锁定，无法同步 " + n)
    with edit("ZionClothRenameProxy"):
        mc.rename(node, ":" + namespace + new_name)
        if not mc.objExists(dest):
            raise RuntimeError("Maya 自动调整了名称，请换用唯一名称。")
        for n, targets in changes.items():
            if not mc.attributeQuery("zionSimTargets", node=n, exists=True):
                mc.addAttr(n, longName="zionSimTargets", dataType="string")
            mc.setAttr(n + ".zionSimTargets", ",".join(new_key if t == old else t for t in targets), type="string")
    return dest


def palette(sim_entries):
    # Keep reds and violets for conflicts and multi-target bindings.
    hues = (.56, .36, .12, .48, .62, .22)
    return {name: colorsys.hsv_to_rgb(hues[i % len(hues)] + .045 * ((i // len(hues)) % 3), .7, .95)
            for i, (name, _) in enumerate(sim_entries)}


def partitions(exp, scan, skm):
    """Return actual driver groups including defaults. Resolve colors even on invalid boundaries."""
    mc = _cmds()
    groups = {}
    remaining = {}
    for key, path in scan["render_entries"]:
        targets = exp.default_cloth_targets(scan, key, path)
        remaining[path] = (targets, set(mc.ls(path + ".f[*]", flatten=True, long=True) or []))
    if skm:
        for name in scan.get("render_face_sets", []):
            if name not in scan.get("binding_sets", {}):
                continue
            parts = set(scan["binding_sets"][name])
            scoped = set()
            for _, rest in remaining.values():
                scoped.update(parts & rest)
                rest.difference_update(parts)
            scoped.update(f for f in parts if f.partition(".")[0] in remaining and ".f[" in f)
            groups[name] = (exp._sim_targets(name), scoped)
    groups.update((path, group) for path, group in remaining.items() if group[1])
    return groups


def partition_colors(exp, scan, skm, errors=()):
    mc = _cmds()
    scale = palette(scan["sim_entries"])
    owners = {}
    colors = {}
    red = (1., .035, .025)
    for targets, faces in partitions(exp, scan, skm).values():
        tint = (.35, .36, .39) if skm else red
        if targets:
            tint = (scale.get(targets[0], red) if len(targets) == 1 else
                    ((.64, .2, .92) if set(targets).issubset(scale) else red))
        for face in faces:
            colors[face] = red if face in owners else tint
            owners[face] = targets
    components = [f for f in errors if "." in f]
    if components:
        conflict = mc.polyListComponentConversion(components, toFace=True)
        for f in mc.ls(conflict or [], long=True, flatten=True) or []:
            if f in colors:
                colors[f] = red
    return colors


class ViewState:
    """Temporary per-mesh overrides. Overlay meshes have no skin, history or persistent shading."""
    def __init__(self):
        self.attrs = {}
        self.layers = {}
        self.changed = set()
        self.temporary = []
        self.overlays = set()

    def capture(self, scan):
        mc = _cmds()
        if not hasattr(mc, "undoInfo") or not hasattr(mc, "createNode"):
            return
        for _, node in scan["sim_entries"] + scan["render_entries"]:
            if node not in self.layers:
                self.layers[node] = (mc.polyColorSet(node, q=True, currentColorSet=True) or [None])[0]
            for n in [node] + (mc.listRelatives(node, shapes=True, noIntermediate=True, fullPath=True, type="mesh") or []):
                for key in (("visibility",) if n == node else ("overrideEnabled", "overrideShading", "overrideDisplayType", "displayColors")):
                    plug = n + "." + key
                    if plug not in self.attrs:
                        self.attrs[plug] = mc.getAttr(plug)

    def put(self, plug, value):
        mc = _cmds()
        if (mc.objExists(plug) and mc.getAttr(plug, settable=True)
                and not mc.connectionInfo(plug, isDestination=True) and mc.getAttr(plug) != value):
            self.attrs.setdefault(plug, mc.getAttr(plug))
            self.changed.add(plug)
            mc.setAttr(plug, value)

    def clear_overlay(self):
        if not self.temporary:
            return
        mc = _cmds()
        with transient():
            for uuid in self.temporary:
                nodes = mc.ls(uuid, long=True) or []
                if nodes:
                    mc.delete(nodes)
            for node in self.overlays:
                key = node + ".visibility"
                if key in self.attrs:
                    self.put(key, self.attrs[key])
        self.temporary.clear()
        self.overlays.clear()

    def restore(self):
        if not self.attrs and not self.temporary and not self.layers:
            return
        self.clear_overlay()
        mc = _cmds()
        with transient():
            for plug, value in list(self.attrs.items()):
                if plug in self.changed or plug.endswith(".displayColors"):
                    self.put(plug, value)
            for node, layer in self.layers.items():
                if layer and mc.objExists(node) and layer in (mc.polyColorSet(node, q=True, allColorSets=True) or []):
                    if layer not in (mc.polyColorSet(node, q=True, currentColorSet=True) or []):
                        mc.polyColorSet(node, currentColorSet=True, colorSet=layer)
        self.attrs.clear()
        self.changed.clear()
        self.layers.clear()

    def shape_flags(self, nodes, **attrs):
        mc = _cmds()
        with transient():
            for node in nodes:
                for shape in mc.listRelatives(node, shapes=True, type="mesh", fullPath=True, noIntermediate=True) or []:
                    for attr, value in attrs.items():
                        self.put(shape + "." + attr, value)

    def display(self, nodes, show):
        with transient():
            for n in nodes:
                self.put(n + ".visibility", bool(show))

    def overlay(self, scan, colors=None):
        """World-space copy avoids writing color sets or shading assignments to the source."""
        import maya.api.OpenMaya as om
        mc = _cmds()
        self.clear_overlay()
        self.capture(scan)
        def remember(n):
            self.temporary.append(mc.ls(n, uuid=True)[0])
            return n
        with transient():
            selection = om.MGlobal.getActiveSelectionList()
            try:
                root = remember(mc.createNode("transform", name=":zionClothOverlay#", skipSelect=True))
                # The overlay only ever contains unmarked temporary geometry.
                shading = "initialShadingGroup"
                if colors is None:
                    shading = remember(mc.sets(renderable=True, noSurfaceShader=True, empty=True, name="zionGhostSG#"))
                    shader = remember(mc.shadingNode("lambert", asShader=True, name="zionGhost#"))
                    mc.setAttr(shader + ".transparency", .7, .7, .7, type="double3")
                    mc.connectAttr(shader + ".outColor", shading + ".surfaceShader")
                for _, node in scan["render_entries"]:
                    src = om.MSelectionList()
                    src.add((mc.listRelatives(node, shapes=True, type="mesh", fullPath=True, noIntermediate=True) or [node])[0])
                    fn = om.MFnMesh(src.getDagPath(0))
                    parent = mc.createNode("transform", name=":zionClothTintMesh#", parent=root, skipSelect=True)
                    dest = om.MSelectionList()
                    dest.add(parent)
                    obj = om.MFnMesh().create(fn.getPoints(om.MSpace.kWorld), *fn.getVertices(), parent=dest.getDependNode(0))
                    copy = om.MFnMesh(obj)
                    mc.sets(parent, edit=True, forceElement=shading)
                    if colors is not None:
                        rgb = [om.MColor((*colors.get(node + ".f[%d]" % i, (.34, .36, .4)), 1.))
                               for i in range(copy.numPolygons)]
                        copy.setFaceColors(om.MColorArray(rgb), om.MIntArray(list(range(len(rgb)))))
                        mc.setAttr(om.MFnDagNode(obj).fullPathName() + ".displayColors", 1)
                    mc.setAttr(parent + ".overrideEnabled", 1)
                    mc.setAttr(parent + ".overrideDisplayType", 2)
                    self.overlays.add(node)
                    self.put(node + ".visibility", False)
            except Exception:
                self.clear_overlay()
                raise
            finally:
                om.MGlobal.setActiveSelectionList(selection)
