# -*- coding: utf-8 -*-
"""代理制作。几何预览使用单独的无历史副本，提交保留代理 Transform 及所有绑定引用。"""
from collections import defaultdict
from contextlib import contextmanager
import json
import math
import re
import statistics
import uuid


_AUX = "|ZionClothAux"
_SOURCE = "zionClothSurface"
_BACKUP = "zionInitialProxy"


def _cmds():
    from maya import cmds
    return cmds


@contextmanager
def _edit(operation):
    """Undo the failed transaction only when Maya actually pushed our chunk."""
    mc = _cmds()
    name = "ZionProxy%s_%s" % (operation, uuid.uuid4().hex[:10])
    was_enabled = mc.undoInfo(query=True, state=True)
    if not was_enabled:
        mc.undoInfo(stateWithoutFlush=True)
    try:
        mc.undoInfo(openChunk=True, chunkName=name)
        try:
            yield
        finally:
            mc.undoInfo(closeChunk=True)
    except Exception:
        if mc.undoInfo(query=True, undoName=True) == name:
            mc.undo()
        raise
    finally:
        if not was_enabled:
            mc.undoInfo(stateWithoutFlush=False)


def _temporary(node):
    return bool(re.match(r"^\|(?:ZionClothAux|zionClothOverlay\d*)(?:\||$)", node))


def _mesh(node):
    mc = _cmds()
    if not node:
        raise ValueError("请在列表中选择一块模拟代理。")
    nodes = mc.ls(node, long=True) or []
    if len(nodes) != 1:
        raise ValueError("请重新扫描并选择有效网格。")
    obj = nodes[0]
    if mc.nodeType(obj) == "mesh":
        obj = mc.listRelatives(obj, parent=True, fullPath=True)[0]
    shapes = mc.listRelatives(obj, shapes=True, noIntermediate=True, fullPath=True, type="mesh") or []
    if len(shapes) != 1 or len(mc.listRelatives(shapes[0], allParents=True) or []) > 1:
        raise ValueError("请使用仅含一个有效 Shape 的独立网格，实例请先转为独立对象。")
    return obj, shapes[0]


def _fn(node):
    import maya.api.OpenMaya as om
    sel = om.MSelectionList()
    sel.add(_mesh(node)[1])
    return om.MFnMesh(sel.getDagPath(0))


def _link(owner, key, source):
    mc = _cmds()
    if not mc.attributeQuery(key, node=owner, exists=True):
        mc.addAttr(owner, longName=key, attributeType="message")
    mc.connectAttr(source + ".message", owner + "." + key, force=True)


def _linked(owner, key):
    mc = _cmds()
    if owner and mc.objExists(owner + "." + key):
        links = mc.listConnections(owner + "." + key, source=True, destination=False, plugs=True) or []
        if links:
            # MPlug.node() avoids ambiguous short DAG names.
            import maya.api.OpenMaya as om
            sel = om.MSelectionList()
            sel.add(owner + "." + key)
            src = sel.getPlug(0).source()
            if not src.isNull:
                return om.MFnDagNode(src.node()).fullPathName()
    return ""


def _aux_group():
    mc = _cmds()
    if not mc.objExists(_AUX):
        mc.createNode("transform", name=":ZionClothAux", skipSelect=True)
        mc.addAttr(_AUX, longName="zionProxyAux", attributeType="bool", hidden=True)
    if mc.nodeType(_AUX) != "transform":
        raise ValueError("场景中 ZionClothAux 名称被占用。")
    return _AUX


def _remove_empty_aux():
    mc = _cmds()
    if mc.objExists(_AUX + ".zionProxyAux") and not mc.listRelatives(_AUX, children=True):
        mc.delete(_AUX)


def _copy_mesh(source, name, parent=None):
    """Snapshot only evaluated geometry. Never duplicate rig children, constraints, sets or scripts."""
    mc = _cmds()
    obj, shape = _mesh(source)
    kw = dict(parent=parent) if parent else {}
    tmp = mc.createNode("transform", name=":" + name, skipSelect=True, **kw)
    out = mc.ls(tmp, long=True)[0]
    mc.xform(out, matrix=mc.xform(obj, query=True, matrix=True, worldSpace=True), worldSpace=True)
    mc.createNode("mesh", parent=out, name=out.rsplit("|", 1)[1] + "Shape", skipSelect=True)
    dst = _mesh(out)[1] + ".inMesh"
    mc.connectAttr(shape + ".outMesh", dst)
    mc.polyEvaluate(out, vertex=True)
    mc.disconnectAttr(shape + ".outMesh", dst)
    mc.sets(out, edit=True, forceElement="initialShadingGroup")
    return out


def _history(node):
    mc = _cmds()
    targets = []
    try:
        targets.append(_mesh(node)[1])
    except Exception:
        pass
    targets.append(node)
    seen = set()
    result = []
    for target in targets:
        for item in (mc.listHistory(target, pruneDagObjects=True) or []):
            if item not in seen:
                seen.add(item)
                result.append(item)
    return result


def _skin(node):
    mc = _cmds()
    skins = [n for n in _history(node) if mc.nodeType(n) == "skinCluster"]
    if len(skins) > 1:
        raise ValueError("%s 的蒙皮来源不唯一，请先整理蒙皮历史。" % node)
    return skins[0] if skins else ""


def _copy_skin(source, dest):
    mc = _cmds()
    original = _skin(source)
    if not original:
        return False
    joints = mc.skinCluster(original, query=True, influence=True)
    target = _skin(dest)
    if target:
        if set(joints) != set(mc.skinCluster(target, query=True, influence=True)):
            raise ValueError("源模型与代理骨骼列表不同，请先检查代理的蒙皮绑定。")
    else:
        target = mc.skinCluster(joints, dest, toSelectedBones=True, normalizeWeights=1,
                                maximumInfluences=mc.getAttr(original + ".maxInfluences"),
                                skinMethod=mc.getAttr(original + ".skinningMethod"))[0]
    mc.copySkinWeights(sourceSkin=original, destinationSkin=target, noMirror=True,
                       surfaceAssociation="closestPoint", influenceAssociation=["name", "oneToOne"],
                       normalize=True)
    return True


def _index(component):
    return int(component.rsplit("[", 1)[1][:-1])


def _components(obj, kind, ids):
    """Return compact Maya ranges instead of one argument per face or vertex."""
    ids = sorted(set(ids))
    parts = []
    start = 0
    while start < len(ids):
        end = start
        while end+1 < len(ids) and ids[end+1] == ids[end] + 1:
            end += 1
        key = str(ids[start]) if start == end else "%d:%d" % (ids[start], ids[end])
        parts.append("%s.%s[%s]" % (obj, kind, key))
        start = end + 1
    return parts


def _one_source(faces):
    mc = _cmds()
    faces = mc.ls(faces, flatten=True, long=True) if faces else []
    if not faces or any(".f[" not in item for item in faces):
        raise ValueError("请先在一件渲染高模上选择要复制的面。")
    owners = {f.split(".", 1)[0] for f in faces}
    if len(owners) != 1:
        raise ValueError("请一次处理一个渲染网格。")
    source = _mesh(owners.pop())[0]
    if _temporary(source) or re.search(r"(?:^|_)Sim_", source.split("|")[-1].split(":")[-1], re.I):
        raise ValueError("请在渲染高模上选面，不能从模拟代理或预览创建。")
    return source, faces


def _proxy_name(raw):
    text = re.sub(r"^Sim_", "", raw.strip(), flags=re.I)
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", text) or re.search(r"(?:^|_)LOD[1-9]\d*(?:_|$)", text, re.I):
        raise ValueError("请输入以英文字母开头的 LOD0 区块名，可含数字与下划线。")
    if re.search(r"(?:^|_)(?:Sim|Render)_", text, re.I):
        raise ValueError("区块名称不能嵌套 Sim_ 或 Render_ 前缀。")
    name = "Sim_" + text
    if _cmds().objExists(":" + name):
        raise ValueError("%s 已存在，请改用其他名称。" % name)
    return name


def create_from_faces(window, raw, bind=True, transfer=True):
    mc = _cmds()
    source, faces = _one_source(mc.ls(selection=True, long=True))
    exp = window.exp
    if exp._is_non_lod0_dag_path(source, mc):
        raise ValueError("请使用 LOD0 模型制作代理。")
    parent = (mc.listRelatives(source, parent=True, fullPath=True) or [None])[0]
    if parent and (mc.referenceQuery(parent, isNodeReferenced=True) or mc.lockNode(parent, query=True, lock=True)[0]):
        parent = None
    name = _proxy_name(raw)
    keep = {_index(item) for item in faces}
    with _edit("Create"):
        out = _copy_mesh(source, name, parent)
        to_delete = _components(out, "f", set(range(mc.polyEvaluate(out, face=True))) - keep)
        if to_delete:
            mc.delete(to_delete)
            mc.delete(out, constructionHistory=True)
        if mc.polyEvaluate(out, face=True) != len(keep):
            raise ValueError("代理与源面数量不一致，已中止创建。")
        _link(out, _SOURCE, source)
        skinned = transfer and _copy_skin(source, out)
        mc.select(out, replace=True)
        window.bind_created_proxy(out, faces, bind=bind)
    return out, len(keep), skinned


def adopt(window, raw):
    mc = _cmds()
    selected = mc.ls(selection=True, long=True, type="transform") or []
    if len(selected) != 1:
        raise ValueError("请选中一个已有手工代理网格。")
    src = _mesh(selected[0])[0]
    if (window.exp._parse_block_role_and_name(src)[0] or _temporary(src)
            or window.exp._is_non_lod0_dag_path(src, mc) or mc.referenceQuery(src, isNodeReferenced=True)):
        raise ValueError("请选择尚未命名的独立 LOD0 代理，已有代理请用区块栏改名。")
    if mc.listRelatives(src, children=True, type="transform"):
        raise ValueError("接入代理不能包含子模型。")
    for group in mc.listSets(object=src, extendToShape=True) or []:
        if mc.attributeQuery("zionSimTargets", node=group, exists=True):
            raise ValueError("该模型已有渲染分区，请勿将高模接入为代理。")
    name = _proxy_name(raw)
    with _edit("Adopt"):
        result = _mesh(mc.rename(src, ":" + name))[0]
        window.bind_created_proxy(result, [], bind=False)
    return result


def _component_sets(obj):
    """Only snapshot this mesh's members. Other proxies may share the same set."""
    mc = _cmds()
    names = mc.listSets(object=obj, extendToShape=True) or []
    allowed = set(_mesh(obj))
    result = {}
    for name in names:
        if not re.match(r"^(Pin_|Sel_|Chaos_|ZionFeature_)", name.split(":")[-1], re.I):
            continue
        parts = [part.split(".", 1)[1] for part in (mc.ls(mc.sets(name, query=True) or [], long=True) or [])
                 if "." in part and part.split(".", 1)[0] in allowed]
        if parts:
            result[name] = parts
    return result


def _initial(obj):
    old = _linked(obj, _BACKUP)
    if old:
        return old
    mc = _cmds()
    snap = _copy_mesh(obj, "zionProxyInitial#", _aux_group())
    mc.setAttr(snap + ".visibility", False)
    _copy_skin(obj, snap)
    mc.addAttr(snap, longName="zionSetSnapshot", dataType="string")
    mc.setAttr(snap + ".zionSetSnapshot", json.dumps(_component_sets(obj)), type="string")
    if mc.objExists(obj + ".zionClothMaterialState"):
        mc.addAttr(snap, longName="zionMaterialSnapshot", dataType="string", hidden=True)
        mc.setAttr(snap + ".zionMaterialSnapshot", mc.getAttr(obj + ".zionClothMaterialState") or "", type="string")
    _link(obj, _BACKUP, snap)
    return snap


def _simple_history(obj):
    mc = _cmds()
    for item in _history(obj):
        if mc.nodeType(item) != "skinCluster" and mc.objectType(item, isAType="geometryFilter"):
            raise ValueError("检测到额外变形器 %s，请先复制为简单代理。" % item)


def restore_initial(obj):
    mc = _cmds()
    snap = _linked(obj, _BACKUP)
    if not snap or not snap.startswith(_AUX + "|") or not mc.objExists(snap + ".zionSetSnapshot"):
        raise ValueError("当前代理没有可用的初始备份。")
    _simple_history(obj)
    with _edit("Restore"):
        for name, parts in _component_sets(obj).items():
            mc.sets([obj + "." + p for p in parts], remove=name)
        mc.delete(obj, constructionHistory=True)
        # Swap the baked shape after confirmation. In-place inMesh rewrites cannot be
        # undone reliably on history-free meshes. Keep the proxy transform and UUID.
        old_shape = _mesh(obj)[1]
        for plug in ("worldMesh", "outMesh"):
            if mc.listConnections(old_shape + "." + plug, source=False, destination=True):
                raise ValueError("代理形状被其他节点引用，请先解除连接后再恢复。")
        tmp = _copy_mesh(snap, "zionProxyRestore#", _aux_group())
        shape = mc.parent(_mesh(tmp)[1], obj, relative=True, shape=True)[0]
        mc.delete(tmp)
        mc.delete(old_shape)
        mc.rename(shape, ":" + old_shape.rsplit("|", 1)[-1])
        _copy_skin(snap, obj)
        if mc.objExists(snap + ".zionMaterialSnapshot"):
            if not mc.objExists(obj + ".zionClothMaterialState"):
                mc.addAttr(obj, longName="zionClothMaterialState", dataType="string", hidden=True)
            mc.setAttr(obj + ".zionClothMaterialState", mc.getAttr(snap + ".zionMaterialSnapshot") or "", type="string")
        for name, parts in json.loads(mc.getAttr(snap + ".zionSetSnapshot")).items():
            members = [obj + "." + p for p in parts]
            if not mc.objExists(name):
                mc.sets(members, name=name)
            elif mc.nodeType(name) == "objectSet" and not mc.attributeQuery("zionSimTargets", node=name, exists=True):
                mc.sets(members, add=name)
            else:
                raise ValueError("同名节点已被其他用途占用，无法恢复 %s" % name)
        mc.select(obj, replace=True)


def _vertex_ids(obj, components):
    mc = _cmds()
    if not components:
        return set()
    verts = mc.polyListComponentConversion(components, toVertex=True)
    return {_index(part) for part in (mc.ls(verts or [], long=True, flatten=True) or [])
            if part.startswith(obj + ".vtx[")}


def _protected(obj, border, pins, features):
    """Pin_* + zero R weights + hard edges + user-marked feature edges."""
    import maya.api.OpenMaya as om
    result = set()
    fn = _fn(obj)
    if border or features:
        edges = om.MItMeshEdge(fn.getPath())
        while not edges.isDone():
            if (border and edges.onBoundary()) or (features and not edges.isSmooth):
                result.update((edges.vertexId(0), edges.vertexId(1)))
            edges.next()
    if pins or features:
        for name, parts in _component_sets(obj).items():
            name = name.rsplit(":", 1)[-1].lower()
            if (pins and name.startswith(("pin_", "sel_", "chaos_"))) or (features and name.startswith("zionfeature_")):
                result.update(_vertex_ids(obj, [obj + "." + p for p in parts]))
    if pins:
        for layer in ("MaxDistance", "SimMask"):
            if layer in fn.getColorSetNames():
                colors = fn.getVertexColors(layer, om.MColor((1, 1, 1, 1)))
                result.update(i for i, c in enumerate(colors) if 0 <= c.r <= 1e-6)
                break
    return result


def mark_features(obj):
    mc = _cmds()
    selected = mc.ls(selection=True, long=True) or []
    if not selected or any(not c.startswith(obj + ".e[") for c in selected):
        raise ValueError("请选择当前代理上需保留的特征边。")
    with _edit("ProtectEdges"):
        return mc.sets(selected, name="ZionFeature_Edges#")


def _selection(obj):
    mc = _cmds()
    selected = mc.ls(selection=True, long=True) or []
    if any(not c.startswith(obj + ".") for c in selected):
        raise ValueError("局部操作仅接受当前代理的点、边或面。")
    verts = _vertex_ids(obj, selected)
    if not verts:
        raise ValueError("请选择要处理的局部顶点、边或面。")
    return verts


def _coordinates(obj):
    import maya.api.OpenMaya as om
    return _fn(obj).getPoints(om.MSpace.kWorld)


def _neighbor_map(fn):
    adj = defaultdict(set)
    for i in range(fn.numEdges):
        a, b = fn.getEdgeVertices(i)
        adj[a].add(b)
        adj[b].add(a)
    return adj


def _closest(surface, points, ids):
    import maya.api.OpenMaya as om
    fn = _fn(surface)
    intersector = om.MMeshIntersector()
    path = fn.getPath()
    matrix = path.inclusiveMatrix()
    normal_matrix = path.inclusiveMatrixInverse().transpose()
    intersector.create(path.node(), matrix)
    for idx in ids:
        hit = intersector.getClosestPoint(points[idx])
        if hit is None:
            raise ValueError("无法计算高模表面的最近点。")
        q = om.MPoint(hit.point) * matrix
        n = (om.MVector(hit.normal) * normal_matrix).normal()
        yield idx, q, n


def _reshape(obj, op, movable, surface, offset, smooth):
    import maya.api.OpenMaya as om
    mc = _cmds()
    fn = _fn(obj)
    points = fn.getPoints(om.MSpace.kWorld)
    if op == "fit":
        for i, q, n in _closest(surface, points, movable):
            points[i] = q + n*offset
    elif op == "offset":
        normals = fn.getVertexNormals(True, om.MSpace.kWorld)
        for i in movable:
            points[i] += om.MVector(normals[i])*offset
    elif op == "smooth":
        adj = _neighbor_map(fn)
        for _ in range(smooth):
            steps = {}
            for i in movable:
                if adj[i]:
                    delta = sum((points[j]-points[i] for j in adj[i]), om.MVector())
                    steps[i] = delta*(0.5/len(adj[i]))
            for i, delta in steps.items():
                points[i] += delta
    else:
        raise ValueError("未知代理顶点操作。")
    # xform is undoable even on existing skinned meshes. API setPoints alone is not.
    for idx in sorted(movable):
        q = points[idx]
        mc.xform("%s.vtx[%d]" % (obj, idx), worldSpace=True, translation=(q.x, q.y, q.z))


def _topology(obj, op, locked, target, length):
    mc = _cmds()
    fn = _fn(obj)
    before = _coordinates(obj)
    faces = [i for i in range(fn.numPolygons)
             if not locked.intersection(fn.getPolygonVertices(i))]
    if not faces:
        raise ValueError("全部面均接触保护区。请检查固定权重、边界与特征边选项。")
    selection = _components(obj, "f", faces) if locked else obj
    if op == "reduce":
        if target >= mc.polyEvaluate(obj, triangle=True):
            raise ValueError("目标三角面数须小于原三角面数。")
        mc.polyReduce(selection, version=1, termination=2, triangleCount=target,
                      preserveTopology=True, keepBorder=bool(locked), keepBorderWeight=1,
                      keepMapBorder=True, keepMapBorderWeight=1, keepOriginalVertices=True,
                      keepHardEdge=False, replaceOriginal=True, constructionHistory=True)
    elif op == "remesh":
        if length <= 0:
            raise ValueError("目标边长需大于 0。")
        mc.polyRemesh(selection, useRelativeValues=False, maxEdgeLength=length,
                      collapseThreshold=55, smoothStrength=0.15, tessellateBorders=not bool(locked),
                      maxTriangleCount=250000, worldSpace=True, constructionHistory=True)
    if _skin(obj):
        mc.bakePartialHistory(obj, prePostDeformers=True)
    else:
        mc.delete(obj, constructionHistory=True)
    if mc.polyEvaluate(obj, face=True) < 1:
        raise ValueError("输出为空，请调整处理参数。")
    if locked:
        # Fail closed if a Maya version changed protected coordinates at a patch border.
        after = _coordinates(obj)
        buckets = defaultdict(list)
        step = 1e-3
        def bucket(p):
            return tuple(int(math.floor(val/step)) for val in (p.x, p.y, p.z))
        for p in after:
            buckets[bucket(p)].append(p)
        for idx in locked:
            p = before[idx]
            x, y, z = bucket(p)
            if not any(p.distanceTo(q) < step for i in range(x-1, x+2) for j in range(y-1, y+2)
                       for k in range(z-1, z+2) for q in buckets.get((i, j, k), ())):
                raise ValueError("重建影响了受保护的顶点 %d，已回滚。请调整目标精度。" % idx)


def _distance(obj, surface, limit):
    """Display distances on the auxiliary copy only. No temporary color sets on the proxy."""
    import maya.api.OpenMaya as om
    mc = _cmds()
    points = _coordinates(obj)
    values = [points[i].distanceTo(q) for i, q, _ in _closest(surface, points, range(len(points)))]
    colors = om.MColorArray()
    for distance in values:
        t = min(1.0, distance / limit)
        colors.append(om.MColor((min(1.0, 2*t), min(1.0, 2*(1-t)), 0.18, 1)))
    layer = "ZionProxyDistance"
    mc.polyColorSet(obj, create=True, colorSet=layer, representation="RGB")
    mc.polyColorSet(obj, currentColorSet=True, colorSet=layer)
    _fn(obj).setVertexColors(colors, om.MIntArray(range(len(points))))
    mc.setAttr(_mesh(obj)[1] + ".displayColors", True)
    return "距离最大 %.3f cm，红色 ≥ %.3f cm，共 %d 个点" % (
        max(values), limit, sum(d >= limit for d in values))


def _apply(obj, recipe):
    mc = _cmds()
    op = recipe["op"]
    locked = recipe["locked"]
    if op == "distance":
        return _distance(obj, recipe["surface"], recipe["limit"])
    if op in ("reduce", "remesh"):
        _topology(obj, op, locked, recipe["target"], recipe["length"])
    elif op == "uv":
        mc.polyAutoProjection(obj + ".f[*]", planes=6, layout=2, optimize=1, percentageSpace=0.5,
                              scaleMode=1, constructionHistory=True)
        if not _skin(obj):
            mc.delete(obj, constructionHistory=True)
    elif op == "skin":
        if not _copy_skin(recipe["surface"], obj):
            raise ValueError("来源网格没有蒙皮。")
    else:
        _reshape(obj, op, recipe["movable"], recipe["surface"], recipe["offset"], recipe["smooth"])
    return "%d 顶点 · %d 三角面 · %d UV" % (
        mc.polyEvaluate(obj, vertex=True), mc.polyEvaluate(obj, triangle=True), mc.polyEvaluate(obj, uv=True))


def _fingerprint(obj):
    """Reject stale recipes after animation, topology, pose, UV or transform changes."""
    import hashlib
    from array import array
    fn = _fn(obj)
    digest = hashlib.sha256()
    for data in tuple(fn.getVertices()) + tuple(fn.getAssignedUVs()):
        digest.update(array("i", data).tobytes())
    digest.update(array("d", (a for p in _coordinates(obj) for a in (p.x, p.y, p.z))).tobytes())
    for data in fn.getUVs():
        digest.update(array("f", data).tobytes())
    return digest.hexdigest()


def _preview_node(window):
    mc = _cmds()
    info = getattr(window, "_proxy_preview", None)
    if info:
        matches = mc.ls(info["uuid"], long=True) or []
        if len(matches) == 1 and matches[0].startswith(_AUX + "|"):
            return matches[0]
    return ""


@contextmanager
def _transient():
    # Undoing a submitted edit must never resurrect a preview or hide the source.
    mc = _cmds()
    enabled = mc.undoInfo(query=True, state=True)
    if enabled:
        mc.undoInfo(stateWithoutFlush=False)
    try:
        yield
    finally:
        if enabled:
            mc.undoInfo(stateWithoutFlush=True)


def _discard(window):
    mc = _cmds()
    info = window._proxy_preview
    node = _preview_node(window)
    if info.get("hidden"):
        original = mc.ls(info["original"], long=True) or []
        if len(original) == 1 and mc.getAttr(original[0] + ".visibility", settable=True):
            mc.setAttr(original[0] + ".visibility", True)
    if node:
        selection = mc.ls(selection=True, long=True) or []
        mc.delete(node)
        if not selection or all(c.partition(".")[0] == node for c in selection):
            previous = window._proxy_preview.get("selection", [])
            if previous:
                mc.select(mc.ls(previous, long=True) or [], replace=True)
    _remove_empty_aux()
    window._proxy_preview = None


def clear_preview(window):
    if getattr(window, "_proxy_preview", None):
        with _transient():
            _discard(window)


def preview(window, obj, op, surface="", target=500, length=2.0, offset=0.0,
            smooth=2, limit=1.0, border=True, pins=True, features=False, local=False):
    mc = _cmds()
    clear_preview(window)
    obj = _mesh(obj)[0]
    if mc.currentUnit(query=True, linear=True) != "cm":
        raise ValueError("请先将 Maya 场景单位设为 cm，避免边长和偏移单位不一致。")
    if op in ("fit", "distance", "skin"):
        surface = _mesh(surface or _linked(obj, _SOURCE))[0]
        if surface == obj or _temporary(surface):
            raise ValueError("先选中另一件高模并点击「指定来源」。")
    else:
        surface = ""
    locked = set()
    movable = set()
    if op in ("fit", "offset", "smooth", "reduce", "remesh"):
        locked = _protected(obj, border, pins, features)
        if op in ("fit", "offset", "smooth"):
            movable = (_selection(obj) if local else set(range(_fn(obj).numVertices))) - locked
            if not movable:
                raise ValueError("选区内的顶点全部受保护。")
    recipe = dict(op=op, surface=surface, target=target, length=length, offset=offset,
                  smooth=smooth, limit=limit, locked=locked, movable=movable)
    with _transient():
        original_selection = mc.ls(selection=True, long=True) or []
        previous = set(mc.listRelatives(_aux_group(), children=True, fullPath=True) or [])
        hidden = False
        try:
            copy = _copy_mesh(obj, "zionProxyPreview#", _aux_group())
            _link(copy, "zionOriginal", obj)
            message = _apply(copy, recipe)
            if op != "distance":
                shape = _mesh(copy)[1]
                mc.setAttr(shape + ".overrideEnabled", True)
                mc.setAttr(shape + ".overrideShading", op in ("uv", "skin"))
                mc.setAttr(shape + ".overrideColor", 18)
                mc.select(copy, replace=True)
            else:
                mc.select(clear=True)
            if (mc.getAttr(obj + ".visibility") and mc.getAttr(obj + ".visibility", settable=True)
                    and not mc.connectionInfo(obj + ".visibility", isDestination=True)
                    and not mc.referenceQuery(obj, isNodeReferenced=True)):
                mc.setAttr(obj + ".visibility", False)
                hidden = True
            window._proxy_preview = {
                "original": mc.ls(obj, uuid=True)[0], "hidden": hidden,
                "uuid": mc.ls(copy, uuid=True)[0], "obj": obj, "recipe": recipe,
                "finger": _fingerprint(obj), "source": _fingerprint(surface) if surface else "",
                "selection": original_selection,
            }
        except Exception:
            if hidden:
                mc.setAttr(obj + ".visibility", True)
            added = set(mc.listRelatives(_AUX, children=True, fullPath=True) or []) - previous
            for candidate in added:
                if candidate.startswith(_AUX + "|zionProxyPreview"):
                    mc.delete(candidate)
            _remove_empty_aux()
            mc.select(original_selection, replace=True)
            raise
    return message


def accept(window, obj):
    mc = _cmds()
    node = _preview_node(window)
    if not node:
        raise ValueError("请先预览要提交的操作。")
    info = window._proxy_preview
    recipe = info["recipe"]
    if recipe["op"] == "distance":
        raise ValueError("距离图用于检查，请点击「退出预览」。")
    if obj != info["obj"] or _linked(node, "zionOriginal") != obj or _fingerprint(obj) != info["finger"]:
        raise ValueError("当前代理已改变，请重新预览。")
    if recipe["surface"] and info["source"] != _fingerprint(recipe["surface"]):
        raise ValueError("来源高模已改变，请重新预览。")
    _simple_history(obj)
    clear_preview(window)
    with _edit("Apply"):
        _initial(obj)
        message = _apply(obj, recipe)
        mc.select(obj, replace=True)
    window._proxy_preview = None
    return message


def inspect_uv(obj, stretch_limit=3.0):
    """Mirror the exporter's seam test (different UV coordinates at a shared vertex)."""
    import maya.api.OpenMaya as om
    mc = _cmds()
    fn = _fn(obj)
    points = fn.getPoints(om.MSpace.kWorld)
    uv = defaultdict(dict)
    missing, stretched, seams, boundary, invalid = set(), set(), set(), set(), set()
    scales = {}
    polygons = om.MItMeshPolygon(fn.getPath())
    while not polygons.isDone():
        idx = polygons.index()
        if not polygons.hasUVs():
            missing.add(idx)
            polygons.next()
            continue
        vertices = polygons.getVertices()
        us, vs = polygons.getUVs()
        if len(us) != len(vertices) or not all(math.isfinite(v) for v in list(us) + list(vs)):
            missing.add(idx)
            polygons.next()
            continue
        ratios = []
        for i, vid in enumerate(vertices):
            uv[vid][idx] = (us[i], vs[i])
            length = points[vid].distanceTo(points[vertices[i-1]])
            if length > 1e-9:
                ratios.append(math.hypot(us[i]-us[i-1], vs[i]-vs[i-1])/length)
        area = polygons.getArea(om.MSpace.kWorld)
        uv_area = abs(polygons.getUVArea())
        if not ratios or uv_area < 1e-12 or area < 1e-12 or min(ratios) < 1e-9:
            invalid.add(idx)
        else:
            if max(ratios)/min(ratios) > stretch_limit:
                stretched.add(idx)
            scales[idx] = math.sqrt(uv_area/area)
        polygons.next()
    if scales:
        median = statistics.median(scales.values())
        stretched.update(idx for idx, s in scales.items()
                         if max(s/median, median/s) > stretch_limit)
    edges = om.MItMeshEdge(fn.getPath())
    coincident = defaultdict(list)
    while not edges.isDone():
        eid = edges.index()
        ends = (edges.vertexId(0), edges.vertexId(1))
        faces = edges.getConnectedFaces()
        if len(faces) == 1:
            boundary.add(eid)
            pair = tuple(sorted(tuple(round(t, 4) for t in (points[i].x, points[i].y, points[i].z)) for i in ends))
            coincident[pair].append(eid)
        elif len(faces) == 2:
            for v in ends:
                a, b = (uv[v].get(f) for f in faces)
                if a and b and max(abs(a[0]-b[0]), abs(a[1]-b[1])) > 1e-4:
                    seams.add(eid)
        edges.next()
    cracks = {e for ids in coincident.values() if len(ids) > 1 for e in ids}
    overlap = set()
    if scales:
        parts = mc.polyUVOverlap(obj + ".f[*]", overlappingComponents=True) or []
        overlap.update(_index(f) for f in (mc.ls(parts, flatten=True) or []))
    return {"missing": missing, "invalid": invalid, "stretch": stretched, "overlap": overlap,
            "seam": seams, "boundary": boundary - cracks, "crack": cracks}


def _summary(report):
    return ("UV 缺失 %d 面 · 退化 %d 面 · 重叠 %d 面 · 拉伸 %d 面\n"
            "自动缝合 %d 边 · 开放边界 %d 边 · 疑似断边 %d 边") % tuple(
                len(report[k]) for k in ("missing", "invalid", "overlap", "stretch", "seam", "boundary", "crack"))


def _selection_summary():
    """Reading native component lengths avoids expanding a selected cloth panel into strings."""
    import maya.api.OpenMaya as om
    selection = om.MGlobal.getActiveSelectionList()
    faces = defaultdict(int)
    for i in range(selection.length()):
        try:
            path, comp = selection.getComponent(i)
        except (RuntimeError, TypeError):
            return ""
        if comp.isNull() or not comp.hasFn(om.MFn.kMeshPolygonComponent):
            return ""
        if path.node().hasFn(om.MFn.kMesh):
            path.pop()
        owner = path.fullPathName()
        if _temporary(owner) or re.search(r"(?:^|_)Sim_", owner.split("|")[-1].split(":")[-1], re.I):
            return ""
        faces[owner] += om.MFnSingleIndexedComponent(comp).elementCount
    if len(faces) > 1:
        return "选中了多个网格，请一次处理一件高模。"
    if not faces:
        return ""
    source, count = next(iter(faces.items()))
    return "来源 %s · 已选 %s 面" % (source.rsplit("|", 1)[-1], format(count, ","))


def refresh(window, scan):
    """Called after initialization, selection changes and rescans."""
    page = getattr(window, "_proxy_page", None)
    if page is None:
        return
    try:
        obj = window.current_sim()
        if getattr(window, "_proxy_preview", None) and window._proxy_preview["obj"] != obj:
            clear_preview(window)
        if obj and _cmds().objExists(obj):
            mc = _cmds()
            src = _linked(obj, _SOURCE)
            name = obj.rsplit("|", 1)[-1]
            origin = src.rsplit("|", 1)[-1] if src else "未指定"
            page.current.setText("%s · %d 三角面 · 来源 %s" % (name, mc.polyEvaluate(obj, triangle=True), origin))
            page.current.setToolTip(obj + "\n" + src)
            return
    except (AttributeError, ImportError, RuntimeError, TypeError, ValueError):
        pass
    page.current.setText("在高模选面创建代理，或从侧栏选择已有代理。")


def build_page(window):
    """Qt controls for both docked and floating layouts. No Maya calls during construction."""
    try:
        from PySide6 import QtWidgets as qt
    except ImportError:
        from PySide2 import QtWidgets as qt

    page = qt.QWidget()
    page.setObjectName("clothPage")
    window._proxy_page = page
    layout = qt.QVBoxLayout(page)
    layout.setContentsMargins(0, 10, 2, 2)
    layout.setSpacing(10)

    def note(text="", kind="hint"):
        label = qt.QLabel(text)
        label.setProperty("kind", kind)
        label.setWordWrap(True)
        label.setSizePolicy(qt.QSizePolicy.Ignored, qt.QSizePolicy.Preferred)
        return label

    def section(title):
        group = qt.QGroupBox(title)
        layout.addWidget(group)
        vbox = qt.QVBoxLayout(group)
        vbox.setSpacing(7)
        return vbox

    def pair(container, *controls):
        row = qt.QHBoxLayout()
        row.setSpacing(6)
        for item in controls:
            if isinstance(item, str):
                row.addWidget(qt.QLabel(item))
            else:
                row.addWidget(item, 1)
        container.addLayout(row)

    def toggle(label, enabled=False):
        out = qt.QCheckBox(label)
        out.setChecked(enabled)
        return out

    def number(default, low, high, units=""):
        if isinstance(default, float):
            spin = qt.QDoubleSpinBox()
            spin.setDecimals(3)
            spin.setSingleStep(.1)
        else:
            spin = qt.QSpinBox()
        spin.setRange(low, high)
        spin.setValue(default)
        spin.setSuffix(units)
        spin.setSizePolicy(qt.QSizePolicy.Ignored, qt.QSizePolicy.Fixed)
        spin.setMinimumWidth(86)
        return spin

    def report(msg, state="ok"):
        page.feedback.setText(msg)
        window._set_status(msg, state=state)

    def button(label, action, tip="", primary=False):
        out = qt.QPushButton(label)
        out.setToolTip(tip)
        if primary:
            out.setProperty("tone", "primary")

        def run(*_):
            try:
                action()
            except Exception as exc:
                report(str(exc), "err")
        out.clicked.connect(run)
        return out

    def current():
        obj = window.current_sim()
        if not obj or not _cmds().objExists(obj):
            raise ValueError("请先在代理列表选择要操作的区块。")
        return obj

    def create():
        if getattr(window, "_proxy_preview", None):
            raise ValueError("请先提交或退出已有预览。")
        out, count, skinned = create_from_faces(window, page.name.text(), page.bind.isChecked(), page.skin.isChecked())
        msg = "已创建 %s · %d 面" % (out.rsplit("|", 1)[1], count)
        if page.skin.isChecked():
            msg += " · 已传递蒙皮" if skinned else " · 来源无蒙皮"
        report(msg)

    def attach():
        if getattr(window, "_proxy_preview", None):
            raise ValueError("请先提交或退出已有预览。")
        if qt.QMessageBox.question(window, "接入手工代理", "将选中的手工模型重命名为 Sim_* 并纳入代理列表，继续吗？") == qt.QMessageBox.Yes:
            obj = adopt(window, page.name.text())
            report("已接入 " + obj.rsplit("|", 1)[-1])

    def source():
        mc = _cmds()
        obj = current()
        chosen = mc.ls(selection=True, type="transform", long=True) or []
        if len(chosen) != 1:
            raise ValueError("选好当前代理后，请在 Maya 单选一件来源高模。")
        src = _mesh(chosen[0])[0]
        if src == obj or _temporary(src) or window.exp._parse_block_role_and_name(src)[0] == "sim":
            raise ValueError("请选择渲染模型作为贴合和蒙皮来源。")
        with _edit("AssignSource"):
            _link(obj, _SOURCE, src)
        refresh(window, None)
        report("已指定来源 " + src.rsplit("|", 1)[-1])

    def render(op):
        obj = current()
        if op in ("distance", "fit", "skin") and not _linked(obj, _SOURCE):
            raise ValueError("当前区块没有来源，请在 Maya 单选高模后点击「指定来源」。")
        text = preview(window, obj, op, target=page.target.value(), length=page.length.value(),
                       offset=page.offset.value(), smooth=page.smooth.value(), limit=page.limit.value(),
                       border=page.border.isChecked(), pins=page.pins.isChecked(),
                       features=page.feature.isChecked(), local=page.local.isChecked())
        report("预览 · " + text)

    def submit():
        msg = accept(window, current())
        window._refresh_after_edit()
        report("已应用 · " + msg)

    def cancel():
        clear_preview(window)
        report("已退出预览，保留原代理。")

    def restore():
        obj = current()
        if qt.QMessageBox.question(
                window, "恢复初始代理",
                "恢复首次在本页提交前的几何、颜色层、蒙皮与预置选区。将重建该代理的历史，可撤销。是否继续？",
                qt.QMessageBox.Yes | qt.QMessageBox.No, qt.QMessageBox.No) != qt.QMessageBox.Yes:
            return
        clear_preview(window)
        restore_initial(obj)
        window._refresh_after_edit()
        report("已恢复初始代理。")

    def mark():
        name = mark_features(current())
        page.feature.setChecked(True)
        report("已保护特征边 · " + name)

    def inspect(kind=""):
        mc = _cmds()
        obj = _preview_node(window) or current()
        result = inspect_uv(obj)
        indices = result.get(kind, set())
        if kind == "missing":
            indices = indices | result["invalid"]
        if indices:
            tag = "e" if kind in ("seam", "crack", "boundary") else "f"
            mc.select(_components(obj, tag, indices), replace=True)
        prefix = "预览" if obj.startswith(_AUX + "|") else "当前代理"
        text = prefix + " · " + _summary(result)
        if kind and not indices:
            text += "\n当前检查项无对应组件。"
        page.uv_info.setText(text)
        report(text)

    page.current = note("", "count")
    layout.addWidget(page.current)
    group = section("从高模创建或接入手工代理")
    picked = note("", "count")
    picked.hide()
    group.addWidget(picked)

    def update_source(*_):
        if window._refreshing or window._loading or not page.isVisible():
            return
        try:
            text = _selection_summary()
        except (ImportError, RuntimeError, TypeError, AttributeError):
            text = ""
        picked.setText(text)
        picked.setVisible(bool(text))

    if hasattr(window, "_jobs") and window._has_maya():
        mc = _cmds()
        if hasattr(mc, "scriptJob") and not mc.about(batch=True):
            window._jobs.append(mc.scriptJob(event=["SelectionChanged", update_source], protected=True))
            window.tabs.currentChanged.connect(update_source)
    page.name = qt.QLineEdit()
    page.name.setPlaceholderText("如 Skirt_Front")
    pair(group, "Sim_", page.name)
    page.bind = toggle("创建面集并绑定", True)
    page.bind.setToolTip("创建后切入角色局部布料模式 B，源高模与原始选面均保留。")
    page.skin = toggle("传递蒙皮", True)
    pair(group, page.bind, page.skin)
    pair(group, button("从选中面创建", create, "复制高模选区，保留原始高模。", True),
         button("接入已有代理", attach, "单选未命名的手工网格，改名后纳入代理范围。"))
    pair(group, button("指定来源", source, "手工代理可在选好区块后单选来源高模。"),
         button("预览蒙皮传递", lambda: render("skin")))

    group = section("代理拓扑与保护")
    page.border = toggle("边界与开衩", True)
    page.pins = toggle("固定区", True)
    page.pins.setToolTip("保留 Pin_*、Sel_*、Chaos_* 选区与 MaxDistance（旧层 SimMask）为 0 的顶点。")
    page.feature = toggle("特征边")
    page.feature.setToolTip("保留硬边与手工标记的特征边。保护包含邻近的面，实际精度可能高于目标。")
    pair(group, page.border, page.pins)
    pair(group, page.feature, button("标记选中特征边", mark))
    page.target = number(500, 1, 1000000)
    page.length = number(2.0, .01, 1000, " cm")
    pair(group, "目标三角面", page.target, button("预览减面", lambda: render("reduce")))
    pair(group, "最大边长", page.length, button("均匀重拓扑", lambda: render("remesh"), "按边长局部拆分和折叠三角形，保留保护区。"))
    group.addWidget(note("受保护面不会主动细分或折叠，最终精度以预览为准。"))

    group = section("表面贴合与距离检查")
    page.local = toggle("仅处理选区内的点、边或面")
    group.addWidget(page.local)
    page.offset = number(.0, -1000.0, 1000.0, " cm")
    pair(group, "法线偏移", page.offset, button("预览偏移", lambda: render("offset")))
    page.smooth = number(2, 1, 30, " 次")
    pair(group, "平滑", page.smooth, button("预览平滑", lambda: render("smooth")))
    pair(group, button("贴合高模", lambda: render("fit"), "先投影至来源高模，再按法线偏移。"),
         button("恢复初始代理", restore))
    page.limit = number(1.0, 0.001, 10000, " cm")
    pair(group, "红色阈值", page.limit, button("预览距离", lambda: render("distance")))
    group.addWidget(note("绿 → 黄 → 红表示到来源高模的距离增大。距离图只用于检查。"))

    group = section("UV 与缝合")
    page.uv_info = note("按 UV 坐标差异识别自动缝合边，重合的开边单独标为疑似断边。可直接点击选中组件。")
    group.addWidget(page.uv_info)
    pair(group, button("检查 UV", inspect), button("自动展开预览", lambda: render("uv")))
    pair(group, button("缺失与退化", lambda: inspect("missing")), button("UV 重叠", lambda: inspect("overlap")))
    pair(group, button("异常拉伸", lambda: inspect("stretch"), "边长比或面积尺度偏离中位数超过 3 倍。"),
         button("缝合边", lambda: inspect("seam")))
    pair(group, button("开放边界", lambda: inspect("boundary")), button("疑似断边", lambda: inspect("crack")))

    page.feedback = note("先预览结果，再应用到当前代理。首次应用前会保留初始备份。", "count")
    layout.addStretch(1)
    root = qt.QWidget()
    root.setObjectName("clothBody")
    main = qt.QVBoxLayout(root)
    main.setContentsMargins(0, 0, 0, 2)
    main.setSpacing(7)
    area = qt.QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(qt.QFrame.NoFrame)
    area.setWidget(page)
    main.addWidget(area, 1)
    main.addWidget(page.feedback)
    pair(main, button("退出预览", cancel), button("应用预览", submit, primary=True))
    refresh(window, None)
    return root
