# -*- coding: utf-8 -*-
"""Zion_Tools > Rigging > 多模型复制蒙皮权重。"""

import uuid

from maya import cmds
from maya.api import OpenMaya as om, OpenMayaAnim as oma


_WINDOW = 'wykCopySkinWeightsWindow'


def _ordered_selection():
    if not cmds.selectPref(query=True, trackSelectionOrder=True):
        raise ValueError('未开启 Maya 的选取顺序记录。请重新打开工具，再依次选择源模型和目标模型。')
    return cmds.ls(orderedSelection=True, long=True) or []


def _selection_item(name):
    selection = om.MSelectionList()
    selection.add(name)
    return selection


def _mesh_path(node):
    if '.' in node:
        raise ValueError('请在物体模式选择模型，不要选择顶点、边或面：{}'.format(node))
    if cmds.nodeType(node) == 'mesh':
        shapes = [node] if not cmds.getAttr(node + '.intermediateObject') else []
    else:
        shapes = cmds.listRelatives(node, shapes=True, noIntermediate=True, type='mesh', fullPath=True) or []
    if len(shapes) != 1:
        raise ValueError('请选择单个多边形模型，不要选择组或多个网格形状所在的节点：{}'.format(node))
    path = _selection_item(shapes[0]).getDagPath(0)
    if path.isInstanced():
        raise ValueError('暂不支持实例模型，请先转换为独立模型：{}'.format(node))
    return path


def _find_skin(mesh):
    history = cmds.listHistory(mesh.fullPathName(), pruneDagObjects=True) or []
    found = []
    for node in cmds.ls(history, type='skinCluster') or []:
        skin = oma.MFnSkinCluster(_selection_item(node).getDependNode(0))
        outputs = skin.getOutputGeometry()
        if mesh.node() not in outputs:
            continue
        if len(outputs) != 1:
            raise ValueError('蒙皮节点作用于多个模型，不能安全复制：{}'.format(node))
        found.append(skin)
    if len(found) > 1:
        raise ValueError('模型有多个蒙皮节点，无法确定应使用哪一个：{}'.format(mesh.fullPathName()))
    return found[0] if found else None


def _bone_key(path):
    return tuple(part.rsplit(':', 1)[-1] for part in path.split('|') if part)


def _reference_owner(node):
    if cmds.referenceQuery(node, isNodeReferenced=True):
        return cmds.referenceQuery(node, referenceNode=True)
    return None


def _reference_joints(reference):
    if not reference:
        return []
    nodes = cmds.referenceQuery(reference, nodes=True, dagPath=True) or []
    return [path for path in cmds.ls(nodes, long=True, type='joint') or []
            if _reference_owner(path) == reference]


def _mapped_influence(path, existing, existing_joints, reference_joints, target_reference, reference_binding):
    if path in existing or (not existing and not target_reference):
        return path
    key = _bone_key(path)
    candidates = existing_joints.get(key[-1], [])
    if not candidates:
        candidates = reference_joints.get(key[-1], [])
        if path in candidates:
            return path
    if not candidates:
        if target_reference or reference_binding or _reference_owner(path) or ':' in path.rsplit('|', 1)[-1]:
            raise ValueError('目标骨架找不到对应影响：{}。请先在目标绑定中加入对应骨骼，再复制。'.format(path))
        return path

    def matching_parents(node):
        score = 0
        for src, dst in zip(reversed(key), reversed(_bone_key(node))):
            if src != dst:
                break
            score += 1
        return score
    best_score = max(map(matching_parents, candidates))
    best = [node for node in candidates if matching_parents(node) == best_score]
    if len(best) != 1:
        raise ValueError('目标有多个同名影响，无法安全匹配：{}。'.format(path))
    return best[0]


def _prepare_copy(selection):
    if len(selection) < 2:
        raise ValueError('请先选至少一个源模型，再加选目标模型。')
    meshes = [_mesh_path(node) for node in selection]
    paths = [mesh.fullPathName() for mesh in meshes]
    if len(set(paths)) != len(paths):
        raise ValueError('选区里有重复的模型。请确认目标模型没有同时被选为源。')
    skins = [_find_skin(mesh) for mesh in meshes]
    target_skin = skins[-1]
    existing = {}
    swap = None
    target_reference = _reference_owner(paths[-1])
    if target_skin is not None:
        for influence in target_skin.influenceObjects():
            path = influence.fullPathName()
            index = target_skin.indexForInfluenceObject(influence)
            if cmds.getAttr('{}.lockWeights[{}]'.format(target_skin.name(), index)):
                raise ValueError('目标蒙皮影响已锁定，请先解锁权重：{}'.format(path))
            existing[path] = index
        if _reference_owner(target_skin.name()):
            shape = paths[-1]
            index = target_skin.indexForOutputShape(meshes[-1].node())
            old_in = '{}.input[{}].inputGeometry'.format(target_skin.name(), index)
            old_out = '{}.outputGeometry[{}]'.format(target_skin.name(), index)
            upstream = cmds.connectionInfo(old_in, sourceFromDestination=True)
            direct = cmds.connectionInfo(shape + '.inMesh', sourceFromDestination=True)
            connections = cmds.listConnections(old_out, source=False, destination=True, plugs=True) or []
            if not upstream or direct != old_out or len(connections) != 1:
                raise ValueError('目标的引用蒙皮不是直接连接到网格。为避免破坏变形历史，请在原绑定文件中复制，或使用本地目标网格。')
            swap = upstream
    elif target_reference:
        history = cmds.listHistory(paths[-1], pruneDagObjects=True) or []
        if cmds.ls(history, type='skinCluster'):
            raise ValueError('无法安全识别目标的引用蒙皮。请在原绑定文件中复制，或使用本地目标网格。')

    # 用已绑定骨骼确定目标骨架；未绑定的引用模型只在自己的引用里找骨骼。
    # 即使两个引用用了同一个文件，也不允许把未绑定目标绑到源引用上。
    owners = {_reference_owner(path) for path in existing}
    rig_reference = next(iter(owners)) if len(owners) == 1 else None
    if target_skin is None:
        rig_reference = target_reference
    existing_joints, reference_joints = {}, {}
    for path in existing:
        existing_joints.setdefault(_bone_key(path)[-1], []).append(path)
    for path in _reference_joints(rig_reference):
        reference_joints.setdefault(_bone_key(path)[-1], []).append(path)
    if target_reference and target_skin is None and not reference_joints:
        raise ValueError('引用目标尚未蒙皮，且同一引用内没有可用骨骼。请先绑定到目标骨架，再复制权重。')

    sources = []
    influences = dict.fromkeys(existing)
    for mesh, skin in zip(meshes[:-1], skins[:-1]):
        if skin is None:
            raise ValueError('源模型没有蒙皮：{}'.format(mesh.fullPathName()))
        original = [node.fullPathName() for node in skin.influenceObjects()]
        mapped = [_mapped_influence(path, existing, existing_joints, reference_joints,
                                    target_reference, bool(owners - {None})) for path in original]
        if not mapped or len(set(mapped)) != len(mapped):
            raise ValueError('源模型没有可用影响，或多个源影响匹配到了同一目标骨骼：{}'.format(mesh.fullPathName()))
        influences.update(dict.fromkeys(mapped))
        sources.append((mesh, skin, original, mapped))

    # Maya 的 name 匹配不区分 DAG 中短名完全相同的骨骼。
    names = {}
    for path in influences:
        name = path.rsplit('|', 1)[-1]
        if names.setdefault(name, path) != path:
            raise ValueError('存在同名但不同路径的目标骨骼，无法安全复制：{}'.format(name))
    missing = [path for path in influences if path not in existing]
    methods = {cmds.getAttr(skin.name() + '.skinningMethod') for _, skin, _, _ in sources}
    method = methods.pop() if len(methods) == 1 else 0
    return paths, sources, target_skin, existing, missing, method, swap


def _vertex_component(mesh):
    component = om.MFnSingleIndexedComponent()
    obj = component.create(om.MFn.kMeshVertComponent)
    component.setCompleteData(om.MFnMesh(mesh).numVertices)
    return obj


def _select_in_order(items):
    cmds.select(clear=True)
    cmds.select(items, replace=True)


def _duplicate_mesh(path, name):
    copy = cmds.duplicate(path, returnRootsOnly=True, name=name)[0]
    copy = cmds.ls(copy, long=True)[0]
    if cmds.listRelatives(copy, parent=True):
        copy = cmds.parent(copy, world=True, absolute=True)[0]
    return cmds.ls(copy, long=True)[0]


def _make_mapped_source(mesh, skin, mapped, temporary):
    component = _vertex_component(mesh)
    weights, count = skin.getWeights(mesh, component)
    blends = skin.getBlendWeights(mesh, component)
    proxy = _duplicate_mesh(mesh.fullPathName(), 'wykWeightSource#')
    temporary.append(proxy)
    proxy_mesh = _mesh_path(proxy)
    proxy_skin = cmds.skinCluster(mapped, proxy, toSelectedBones=True, skinMethod=2,
                                 normalizeWeights=1, obeyMaxInfluences=False)[0]
    temporary.append(proxy_skin)
    mapped_skin = oma.MFnSkinCluster(_selection_item(proxy_skin).getDependNode(0))
    indices = {node.fullPathName(): i for i, node in enumerate(mapped_skin.influenceObjects())}
    component = _vertex_component(proxy_mesh)
    mapped_skin.setWeights(proxy_mesh, component, om.MIntArray([indices[node] for node in mapped]), weights, False)
    mapped_skin.setBlendWeights(proxy_mesh, component, blends)
    return proxy_mesh.fullPathName()


def _copy_plug(src, dst, attr_type=None):
    connection = cmds.connectionInfo(src, sourceFromDestination=True)
    if connection:
        if not cmds.isConnected(connection, dst):
            cmds.connectAttr(connection, dst, force=True)
    elif attr_type == 'matrix':
        cmds.setAttr(dst, *cmds.getAttr(src), type='matrix')
    else:
        cmds.setAttr(dst, cmds.getAttr(src))


def _replace_reference_skin(target, old_skin, existing, local_skin, proxy_shape, upstream):
    # 引用蒙皮的 weightList 编辑可能在重新打开时丢失；将新权重存在本地蒙皮节点中。
    old = old_skin.name()
    new = oma.MFnSkinCluster(_selection_item(local_skin).getDependNode(0))
    _copy_plug(old + '.geomMatrix', local_skin + '.geomMatrix', 'matrix')
    for attr in ('envelope', 'skinningMethod', 'normalizeWeights', 'maxInfluences', 'maintainMaxInfluences',
                 'deformUserNormals', 'useComponents', 'dqsSupportNonRigid'):
        if cmds.objExists(old + '.' + attr) and cmds.objExists(local_skin + '.' + attr):
            _copy_plug(old + '.' + attr, local_skin + '.' + attr)
    for influence in new.influenceObjects():
        path = influence.fullPathName()
        if path in existing:
            i, j = existing[path], new.indexForInfluenceObject(influence)
            for attr in ('bindPreMatrix', 'matrix'):
                _copy_plug('{}.{}[{}]'.format(old, attr, i),
                           '{}.{}[{}]'.format(local_skin, attr, j), 'matrix')
    cmds.connectAttr(upstream, local_skin + '.input[0].inputGeometry', force=True)
    output = local_skin + '.outputGeometry[0]'
    cmds.connectAttr(output, target + '.inMesh', force=True)
    cmds.disconnectAttr(output, proxy_shape + '.inMesh')


def copy_selected_weights():
    """把按顺序选中的前 N 个模型复制到最后一个，整个操作可一次撤销。"""
    selection = _ordered_selection()
    paths, sources, target_skin, existing, missing, method, swap = _prepare_copy(selection)
    if not cmds.undoInfo(query=True, state=True):
        raise ValueError('请先开启 Maya 撤销，再复制权重。')
    target = paths[-1]
    result_target = target
    restore_selection = selection
    chunk = 'wykCopySkinWeights_' + uuid.uuid4().hex
    remapped = {path for _, _, original, mapped in sources if mapped != original for path in mapped}
    changed_locks = set(missing) | remapped | (set(existing) if swap else set())
    locked = [path + '.lockInfluenceWeights' for path in sorted(changed_locks)
              if cmds.objExists(path + '.lockInfluenceWeights') and cmds.getAttr(path + '.lockInfluenceWeights')]
    try:
        cmds.undoInfo(openChunk=True, chunkName=chunk)
        try:
            temporary = []
            destination = target
            local_skin = None
            if swap:
                proxy = _duplicate_mesh(target, 'wykWeightTarget#')
                temporary.append(proxy)
                destination = _mesh_path(proxy).fullPathName()
                local_skin = cmds.skinCluster(list(existing) + missing, destination, toSelectedBones=True,
                                              skinMethod=2, normalizeWeights=1, obeyMaxInfluences=False,
                                              name='wykLocalSkinWeights#')[0]
            elif target_skin is None:
                bound = cmds.skinCluster(missing, target, toSelectedBones=True, skinMethod=method,
                                         normalizeWeights=1, obeyMaxInfluences=False)[0]
                # 给引用网格绑定时 Maya 会把旧 shape 变为中间形状并生成本地输出。
                bound_skin = oma.MFnSkinCluster(_selection_item(bound).getDependNode(0))
                output_mesh = _mesh_path(target.rsplit('|', 1)[0])
                if list(bound_skin.getOutputGeometry()) != [output_mesh.node()]:
                    raise ValueError('未找到目标蒙皮的可见输出网格，已取消复制。')
                destination = result_target = output_mesh.fullPathName()
                if selection[-1] == target:
                    restore_selection = selection[:-1] + [result_target]
            else:
                for influence in missing:
                    cmds.skinCluster(target_skin.name(), edit=True, addInfluence=influence, weight=0.0)
            # 原生多源采样；仅在骨骼名称需要重映射时创建临时本地源，不编辑引用的源网格。
            source_paths = [_make_mapped_source(mesh, skin, mapped, temporary) if original != mapped
                            else mesh.fullPathName() for mesh, skin, original, mapped in sources]
            _select_in_order(source_paths + [destination])
            cmds.copySkinWeights(noMirror=True, sampleSpace=0, surfaceAssociation='closestPoint',
                                 influenceAssociation='name', smooth=True, normalize=True)
            if swap:
                _replace_reference_skin(target, target_skin, existing, local_skin, destination, swap)
            nodes = [node for node in temporary if cmds.objExists(node)]
            if nodes:
                cmds.delete(nodes)
            for attr in locked:
                if not cmds.getAttr(attr):
                    cmds.setAttr(attr, True)
        finally:
            try:
                _select_in_order(restore_selection)
            finally:
                cmds.undoInfo(closeChunk=True)
    except Exception:
        if cmds.undoInfo(query=True, undoName=True) == chunk:
            cmds.undo()
        raise
    return result_target, len(paths) - 1


def main():
    if cmds.window(_WINDOW, exists=True):
        cmds.deleteUI(_WINDOW, window=True)
    ordered = cmds.selectPref(query=True, trackSelectionOrder=True)
    previous = []
    if not ordered:
        cmds.selectPref(trackSelectionOrder=True)
        previous = _ordered_selection()

    window = cmds.window(_WINDOW, title='多模型复制蒙皮权重', widthHeight=(430, 240), sizeable=True)
    cmds.columnLayout(adjustableColumn=True, rowSpacing=8)
    cmds.text(label='先选源模型，再加选目标模型。\n按最近表面复制，覆盖目标原权重。', align='left')
    cmds.text(label='源模型（必须已有蒙皮）', align='left')
    source_list = cmds.textScrollList(height=85, allowMultiSelection=False)
    target_field = cmds.textFieldGrp(label='目标（最后选）', editable=False, adjustableColumn=2,
                                     columnWidth2=(90, 325))
    status = cmds.text(label='', align='left')

    def run(*_):
        try:
            target, count = copy_selected_weights()
        except (ValueError, RuntimeError) as error:
            cmds.warning(str(error))
            cmds.confirmDialog(title='未能复制权重', message=str(error), button=['确定'])
            return
        short = target.split('|')[-2]
        cmds.text(status, edit=True, label='已复制 {} 个源模型的权重到 {}。可一次撤销。'.format(count, short))

    button = cmds.button(label='复制权重到最后选中的模型', command=run, height=34)

    def refresh(*_):
        try:
            current = _ordered_selection()
            message = ''
        except ValueError as error:
            current, message = [], str(error)
        if previous and current == previous:
            current, message = [], '已开启选取顺序记录；请清空选择后重选。'
        else:
            previous[:] = []
        cmds.textScrollList(source_list, edit=True, removeAll=True)
        if len(current) >= 2:
            cmds.textScrollList(source_list, edit=True, append=current[:-1])
        cmds.textFieldGrp(target_field, edit=True, text=current[-1] if len(current) >= 2 else '')
        cmds.button(button, edit=True, enable=len(current) >= 2)
        cmds.text(status, edit=True, label=message or '源模型数：{}'.format(max(0, len(current) - 1)))

    cmds.scriptJob(event=['SelectionChanged', refresh], parent=window)
    refresh()
    cmds.showWindow(window)
    return window
