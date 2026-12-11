# -*- coding: utf-8 -*-
"""ZionTools entry for FBX material sections."""
from maya import cmds
from maya.api import OpenMaya as om

_BASE_ATTR = "mmsSectionMaterialBase"
_UNDO = "Duplicate Section Materials"
_SURFACE_PORTS = ("surfaceShader", "aiSurfaceShader")
_AUX_PORTS = ("volumeShader", "displacementShader", "aiVolumeShader", "aiDisplacementShader")

def _mesh_targets(selection):
    targets = {}
    skipped = []
    for i in range(selection.length()):
        try:
            dag, component = selection.getComponent(i)
        except (TypeError, RuntimeError):
            continue
        if not component.isNull():
            if not (dag.node().hasFn(om.MFn.kMesh) and component.hasFn(om.MFn.kMeshPolygonComponent)):
                skipped.append(dag.fullPathName() + "（只支持对象或面选择）")
                continue
            face_comp = om.MFnSingleIndexedComponent(component)
            faces = (range(face_comp.getCompleteData()) if face_comp.isComplete
                     else face_comp.getElements())
            candidates = ((dag, faces),)
        elif dag.node().hasFn(om.MFn.kMesh):
            candidates = ((dag, None),)
        elif dag.node().hasFn(om.MFn.kTransform):
            candidates = []
            for j in range(dag.childCount()):
                child = dag.child(j)
                if child.hasFn(om.MFn.kMesh):
                    path = om.MDagPath(dag)
                    path.push(child)
                    candidates.append((path, None))
        else:
            continue
        for path, faces in candidates:
            if om.MFnDagNode(path).isIntermediateObject:
                continue
            name = path.fullPathName()
            if path.isInstanced():
                skipped.append(name + "（实例网格，请先转为独立对象）")
                continue
            if faces is None:
                targets[name] = (path, None)
            elif name not in targets:
                targets[name] = (path, set(faces))
            elif targets[name][1] is not None:
                targets[name][1].update(faces)
    return targets, skipped


def _shader_inputs(shading_group):
    fn = om.MFnDependencyNode(shading_group)
    inputs = {}
    for port in _SURFACE_PORTS + _AUX_PORTS:
        if not fn.hasAttribute(port):
            continue
        src = fn.findPlug(port, False).source()
        if not src.isNull:
            node = om.MFnDependencyNode(src.node()).absoluteName()
            attr = src.partialName(includeNodeName=False, useLongNames=True,
                                   useFullAttributePath=True, includeNonMandatoryIndices=True,
                                   includeInstancedIndices=True)
            inputs[port] = (node, attr)
    return inputs


def _face_members(path, faces, face_count):
    if len(faces) == face_count:
        return [path]
    # Compress consecutive faces into ranges (Maya accepts both f[7] and f[8:19]).
    ranges = []
    start = end = faces[0]
    for face in faces[1:]:
        if face == end + 1:
            end = face
            continue
        ranges.append((start, end))
        start = end = face
    ranges.append((start, end))
    return [path + (".f[{}]".format(a) if a == b else ".f[{}:{}]".format(a, b))
            for a, b in ranges]


def _plan(selection):
    targets, skipped = _mesh_targets(selection)
    jobs = []
    for name, (path, selected_faces) in targets.items():
        groups, slots = om.MFnMesh(path).getConnectedShaders(path.instanceNumber())
        by_slot = {}
        for i in (range(len(slots)) if selected_faces is None else sorted(selected_faces)):
            slot = slots[i]
            by_slot.setdefault(slot, []).append(i)
        for slot, faces in by_slot.items():
            if not (0 <= slot < len(groups)):
                skipped.append(name + "（{} 个面未分配材质）".format(len(faces)))
                continue
            inputs = _shader_inputs(groups[slot])
            sources = list(dict.fromkeys(inputs[port][0] for port in _SURFACE_PORTS if port in inputs))
            if not sources:
                sg = om.MFnDependencyNode(groups[slot]).name()
                skipped.append(name + "（{} 没有受支持的表面材质）".format(sg))
                continue
            jobs.append((_face_members(name, faces, len(slots)), sources, inputs))
    return jobs, list(dict.fromkeys(skipped))


def _next_names(source, needs_group):
    namespace, leaf = source.rsplit(":", 1)
    marker = source + "." + _BASE_ATTR
    base = leaf
    if cmds.objExists(marker) and cmds.getAttr(marker, type=True) == "string":
        old_base = cmds.getAttr(marker)
        if old_base and ":" not in old_base and "." not in old_base:
            base = old_base
    counter = 1
    while True:
        target = "{}:{}_{:02b}".format(namespace, base, counter)
        sg = target + "SG"
        if not cmds.objExists(target) and (not needs_group or not cmds.objExists(sg)):
            return base, target, sg
        counter += 1


def _is_ready():
    if cmds.undoInfo(query=True, state=True):
        return True
    cmds.warning("请先开启 Maya 的撤销功能，再复制分段材质。")
    return False


def duplicate_section_materials(*_):
    """Clone each selected mesh's material assignments; return the new shader names."""
    selection = om.MGlobal.getActiveSelectionList()
    jobs, skipped = _plan(selection)
    for note in skipped:
        cmds.warning("已跳过：" + note)
    if not jobs:
        cmds.warning("请选择要分段的多边形网格，或直接选择网格上的面。")
        return []
    if not _is_ready():
        return []

    created = []
    cmds.undoInfo(openChunk=True, chunkName=_UNDO)
    try:
        try:
            for members, sources, inputs in jobs:
                clones = {}
                for j, source in enumerate(sources):
                    base, target, sg_name = _next_names(source, needs_group=(j == 0))
                    src_fn = om.MFnDependencyNode(om.MSelectionList().add(source).getDependNode(0))
                    if src_fn.isDefaultNode:
                        # Maya blocks duplicate() on internal nodes such as lambert1.
                        result = cmds.shadingNode(src_fn.typeName, name=target, asShader=True)
                        created.append(result)
                        cmds.copyAttr(source, target, values=True, inConnections=True,
                                      keepSourceConnections=True)
                    else:
                        result = cmds.duplicate(source, name=target, inputConnections=True)[0]
                        created.append(result)
                    # Query the actual name, independent of Maya's relative-name setting.
                    dup = om.MSelectionList().add(result).getDependNode(0)
                    actual = om.MFnDependencyNode(dup).absoluteName()
                    if not cmds.objExists(actual + "." + _BASE_ATTR):
                        cmds.addAttr(actual, longName=_BASE_ATTR, dataType="string", hidden=True)
                    cmds.setAttr(actual + "." + _BASE_ATTR, base, type="string")
                    clones[source] = actual
                    if j == 0:
                        group_target = sg_name
                sg = cmds.sets(name=group_target, renderable=True, noSurfaceShader=True, empty=True)
                sg_node = om.MSelectionList().add(sg).getDependNode(0)
                sg = om.MFnDependencyNode(sg_node).absoluteName()
                for port, (node, attr) in inputs.items():
                    if not cmds.objExists(sg + "." + port):
                        if port in _SURFACE_PORTS:
                            raise RuntimeError("新建材质组不支持表面连接：" + port)
                        cmds.warning("未复制材质组的连接：" + port)
                        continue
                    cmds.connectAttr(clones.get(node, node) + "." + attr, sg + "." + port)
                cmds.sets(members, edit=True, forceElement=sg)
        finally:
            cmds.undoInfo(closeChunk=True)
    except Exception:
        if created:
            cmds.undo()
        raise
    finally:
        om.MGlobal.setActiveSelectionList(selection)
    om.MGlobal.displayInfo("已复制 {} 个材质。Ctrl+Z 可一次撤销。".format(len(created)))
    return created



def main():
    return duplicate_section_materials()
