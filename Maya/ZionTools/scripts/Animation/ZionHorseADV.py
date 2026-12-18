# -*- coding: utf-8 -*-
"""四足迁移ADV · 同骨架马匹动画转换。"""
from pathlib import Path
import traceback

from maya import cmds
from ScriptPackages.FbxConvertAdvanced import (
    _joint_map, _joint_name, _source_bake_range, _world_matrix,
)


def _source_skeleton(path):
    """Resolve an animation reference, including nested FBX namespaces, before baking."""
    ref = cmds.file(path, query=True, referenceNode=True)
    if not ref:
        raise ValueError(u'源动画没有创建引用：{}'.format(path))
    for attempt in range(2):
        if attempt:
            cmds.warning(u'源动画未读到 root 骨架，重新加载一次：{}'.format(path))
            if cmds.referenceQuery(ref, isLoaded=True):
                cmds.file(unloadReference=ref)
            cmds.file(loadReference=ref)
        loaded = cmds.referenceQuery(ref, isLoaded=True)
        nodes = (cmds.referenceQuery(ref, nodes=True, dagPath=True) or []) if loaded else []
        roots = [n for n in nodes if _joint_name(n) == 'root']
        roots = cmds.ls(roots, long=True, type='transform') if roots else []
        candidates = []
        for root in roots:
            if cmds.referenceQuery(root, referenceNode=True) != ref:
                continue
            joints = cmds.ls(root, dag=True, type='joint', long=True) or []
            if joints:
                ns = root.rsplit('|', 1)[-1][:-len('root')]
                candidates.append((ns, joints))
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            raise ValueError(u'源动画含多个 root 骨架，无法唯一匹配：{}，{}'.format(
                path, ', '.join(ns for ns, _ in candidates)))
    raise ValueError(u'重载后仍未找到源动画的 root 骨架：{}，引用 {}，已加载 {}，节点数 {}，关节数 {}'
                     .format(path, ref, loaded, len(nodes),
                             len(cmds.ls(nodes, type='joint') or []) if nodes else 0))


def _check_horse_bake(plugs, frames):
    # Maya can return from bakeResults after cancellation without raising.
    start, end = frames
    expected = end - start + 1
    for plug in plugs:
        times = cmds.keyframe(plug, query=True, time=frames, timeChange=True) or []
        if len(times) != expected or any(abs(t - (start+i)) > 1e-4 for i, t in enumerate(times)):
            raise ValueError(u'马匹烘焙不完整，已停止写入：{}，范围 {}-{}，应有 {} 帧，实际 {} 帧。'
                             .format(plug, start, end, expected, len(times)))


# Horse clips exported on the TianYiRider skeleton already use its joint axes.
# Use the actual front/back ADV switches; no humanoid preset or file-name match.
_HORSE_LEGS = ('FKIKLegFront_L', 'FKIKLegFront_R', 'FKIKLegBack_L', 'FKIKLegBack_R')


def _is_adv_horse(ns):
    return (cmds.objExists(ns + 'FKIKLegFront_L.FKIKBlend')
            and all(cmds.objExists(ns + n + '.FKIKBlend') for n in _HORSE_LEGS[1:])
            and all(cmds.objExists(ns + n) for n in ('FKTail0_M', 'FKNeck4_M', 'spine_06', 'toe_l')))


def _horse_controls():
    controls = {'pelvis': 'RootX_M', 'head_01': 'FKHead1_M', 'jaw_01': 'FKJaw1_M'}
    for i, fk in enumerate(('RootPart1', 'RootPart2', 'Spine1', 'Spine1Part1', 'Spine1Part2', 'Chest'), 1):
        controls['spine_%02d' % i] = 'FK' + fk + '_M'
    for i in range(5):
        controls['Neck_%02d' % (i+1)] = 'FKNeck%s_M' % (i or '')
    for i in range(6):
        controls['tail_%02d' % (i+1)] = 'FKTail%d_M' % i
    for side in ('_L', '_R'):
        for bone, fk in (('thigh', 'Hip'), ('calf', 'Knee'), ('foot', 'Ankle'),
                         ('ball', 'Toes1'), ('toe', 'Toes3'), ('clavicle', 'Scapula'),
                         ('upperarm', 'Shoulder'), ('lowerarm', 'Elbow'), ('hand', 'Wrist'),
                         ('thumb_01', 'Fingers1'), ('thumb_02', 'Fingers3'), ('eye_01', 'Eye1')):
            controls[bone + side.lower()] = 'FK' + fk + side
    return controls


def _bake_adv_horse(source_ns, ns, frames, mode, root_x=False):
    source = _joint_map(source_ns + 'root')
    target = _joint_map(ns + 'root')
    mapping = _horse_controls()
    switches = [ns + name + '.FKIKBlend' for name in
                _HORSE_LEGS + ('FKIKSpine_M', 'FKIKSplineNeck_M', 'FKIKSplineTail_M')]
    missing = [source_ns + k for k in mapping if k not in source]
    missing += [ns + k for k in mapping if k not in target]
    missing += [n for n in switches + [ns + v for v in mapping.values()] + [ns + 'root_ctrl']
                if not cmds.objExists(n)]
    if missing:
        raise ValueError(u'马匹转换缺少骨骼或控制器：' + ', '.join(missing))
    for k in mapping:
        if _joint_name(source[k].rsplit('|', 1)[0]) != _joint_name(target[k].rsplit('|', 1)[0]):
            raise ValueError(u'马匹源和目标骨骼父级不同：' + k)
    print(u'检测到 ADV 马匹：使用同骨架 FK 转换，不使用人形 IK、防滑及鞋底修正。')
    for plug in switches:
        cmds.setAttr(plug, 0)
    if mode == 'Copy':
        mapping['root'] = 'root_ctrl'
    elif mode == 'Fight':
        cmds.setAttr(ns + 'root_ctrl.root', 0)
        cmds.setAttr(ns + 'root_ctrl.RootX', 10 if root_x else 0)
    elif mode == 'Origin':
        cmds.setAttr(ns + 'root_ctrl.root', 1)
    # Keep the rig's root at rest in Keep mode. RootX_M carries world pelvis motion.
    # Cache every offset before connecting any parent. Only the body/root translate.
    offsets = {k: _world_matrix(ns + v) * _world_matrix(target[k]).inverse()
               for k, v in mapping.items()}
    temporary = []
    def node(kind):
        n = cmds.createNode(kind, name='horseBake_' + kind + '#', skipSelect=True)
        temporary.append(n)
        return n
    plugs = []
    try:
        for bone, name in mapping.items():
            ctrl = ns + name
            local = node('multMatrix')
            cmds.setAttr(local + '.matrixIn[0]', *list(offsets[bone]), type='matrix')
            cmds.connectAttr(source[bone] + '.worldMatrix[0]', local + '.matrixIn[1]')
            cmds.connectAttr(ctrl + '.parentInverseMatrix[0]', local + '.matrixIn[2]')
            # ADV's inbetween blend applies 1/3 of FKSpine1's rotation at spine_03.
            # Invert that blend in rotation space, not by scaling Euler channels.
            weight = ns + 'Spine1InbetweenBM_M.target[0].rotateWeight'
            if bone == 'spine_03' and cmds.objExists(weight):
                if abs(cmds.getAttr(weight) - 1.0/3.0) > 1e-5:
                    raise ValueError(u'请将马匹绑定 FKSpine1_M.bias 恢复为默认值后再转换')
                triple = node('multMatrix')
                for i in range(3):
                    cmds.connectAttr(local + '.matrixSum', triple + '.matrixIn[%d]' % i)
                local = triple
            decomp = node('decomposeMatrix')
            cmds.connectAttr(local + '.matrixSum', decomp + '.inputMatrix')
            cmds.connectAttr(ctrl + '.rotateOrder', decomp + '.inputRotateOrder')
            attrs = ('Rotate', 'Translate') if bone in ('pelvis', 'root') else ('Rotate',)
            for attr in attrs:
                cmds.connectAttr(decomp + '.output' + attr, ctrl + '.' + attr.lower())
                plugs.extend(ctrl + '.' + attr.lower() + axis for axis in 'XYZ')
        cmds.bakeResults(plugs, time=frames, simulation=True, sampleBy=1,
                         minimizeRotation=True, shape=False)
    finally:
        if temporary:
            cmds.delete(temporary)
    _check_horse_bake(plugs, frames)
    return target


def _export_adv_horse_fbx(target, frames, path):
    # Build a clean export hierarchy without editing the rig reference or
    # pruning the front hooves, neck and tail with the biped's bone list.
    joints, constraints = {}, []
    try:
        for name in sorted(target, key=lambda k: target[k].count('|')):
            joint = target[name]
            parent = _joint_name(joint.rsplit('|', 1)[0])
            kwargs = {} if name == 'root' else {'parent': joints[parent]}
            out = cmds.createNode('joint', name=':' + name, skipSelect=True, **kwargs)
            joints[name] = out
            cmds.setAttr(out + '.rotateOrder', cmds.getAttr(joint + '.rotateOrder'))
            cmds.setAttr(out + '.jointOrient', *cmds.getAttr(joint + '.jointOrient')[0])
            constraints.extend(cmds.parentConstraint(joint, out, mo=False))
        cmds.bakeResults(list(joints.values()), time=frames, simulation=True, sampleBy=1,
                         minimizeRotation=True, shape=False, at=['tx','ty','tz','rx','ry','rz'])
        cmds.delete(constraints)
        _check_horse_bake((joint + '.' + attr for joint in joints.values()
                           for attr in ('tx', 'ty', 'tz', 'rx', 'ry', 'rz')), frames)
        cmds.select(list(joints.values()), replace=True)
        cmds.file(path, force=True, type='FBX export', exportSelected=True, preserveReferences=True,
                  constructionHistory=False, constraints=False, options='v=0;')
    finally:
        if 'root' in joints and cmds.objExists(joints['root']):
            cmds.delete(joints['root'])


def _convert(rig, clip, output, mode, root_x):
    cmds.file(new=True, force=True)
    cmds.currentUnit(time='ntscf')
    cmds.autoKeyframe(state=False)
    cmds.file(rig.as_posix(), reference=True, namespace='horseRig', ignoreVersion=True)
    rig_ref = cmds.file(rig.as_posix(), query=True, referenceNode=True)
    roots = [n for n in cmds.referenceQuery(rig_ref, nodes=True, dagPath=True) or []
             if _joint_name(n) == 'root']
    joints = cmds.ls(roots, type='joint', long=True) if roots else []
    matches = [n.rsplit('|', 1)[-1][:-len('root')] for n in joints or []]
    if len(matches) != 1 or not _is_adv_horse(matches[0]):
        raise ValueError('请加载含前后腿、颈部和尾部控制器的同骨架 ADV 马匹绑定。')

    cmds.file(clip.as_posix(), reference=True, namespace='horseClip', ignoreVersion=True)
    source_ns, joints = _source_skeleton(clip.as_posix())
    frames = _source_bake_range(joints)
    start, end = frames
    cmds.playbackOptions(minTime=start, maxTime=end, animationStartTime=start, animationEndTime=end)
    cmds.currentTime(0, update=True)
    cmds.setKeyframe(joints, time=(0, 0))
    target = _bake_adv_horse(source_ns, matches[0], frames, mode, root_x)
    if output is None:
        return
    cmds.file(clip.as_posix(), removeReference=True)
    if output.suffix == '.ma':
        cmds.file(rename=output.as_posix())
        cmds.file(save=True, type='mayaAscii', options='v=0;')
    else:
        _export_adv_horse_fbx(target, frames, output.as_posix())
    cmds.file(new=True, force=True)


_FORMATS = ('.fbx', '.ma', '.mb')


def _plan(rig, clips, folder, extension):
    if not rig.is_file() or rig.suffix.lower() not in ('.ma', '.mb'):
        raise ValueError('请先加载 Maya 绑定文件。')
    if not clips or any(not p.is_file() or p.suffix.lower() not in _FORMATS for p in clips):
        raise ValueError('请先选择有效的动画文件。')
    if rig in clips:
        raise ValueError('请将绑定文件与源动画分开。')
    if folder is None:
        if len(clips) != 1:
            raise ValueError('单选模式只能选择一个动画。如需导出多个文件，请切换为多选或批量。')
        return [(clips[0], None)]
    if not folder.is_dir():
        raise ValueError('请选择已有的导出目录。')
    outputs = [folder / (clip.stem + extension) for clip in clips]
    if len(set(outputs)) != len(outputs):
        raise ValueError('存在同名输出，请将同名动画分批导出到不同目录。')
    for path in outputs:
        if path.exists():
            raise ValueError('为避免覆盖文件，请更换输出目录：{}'.format(path))
    return list(zip(clips, outputs))


def main():
    title = '四足迁移ADV'
    name = 'ZionHorseADVWindow'
    if cmds.window(name, exists=True):
        cmds.deleteUI(name, window=True)
    window = cmds.window(name, title=title, widthHeight=(480, 510))
    cmds.columnLayout(adjustableColumn=True, rowSpacing=8)
    cmds.text(label='同骨架 ADV 马匹  ·  FK 烘焙  ·  60 fps', height=26)

    def browse(field, directory=True):
        options = {} if directory else {'fileFilter': 'Maya (*.ma *.mb)'}
        selection = cmds.fileDialog2(fileMode=2 if directory else 1, dialogStyle=2, **options)
        if selection:
            cmds.textFieldButtonGrp(field, edit=True, text=selection[0])

    def path_field(label, callback):
        return cmds.textFieldButtonGrp(label=label, buttonLabel='选择', adjustableColumn=2,
                                       columnWidth3=(80, 310, 70), buttonCommand=callback)

    def read(field):
        return cmds.textFieldButtonGrp(field, query=True, text=True).strip()

    def refresh(*_):
        cmds.textScrollList(files, edit=True, removeAll=True)
        if read(src) and Path(read(src)).is_dir():
            names = sorted(p.name for p in Path(read(src)).iterdir()
                           if p.is_file() and p.suffix.lower() in _FORMATS)
            if names:
                cmds.textScrollList(files, edit=True, append=names)

    def choose_source(*_):
        browse(src)
        refresh()

    rig = path_field('绑定文件', lambda *_: browse(rig, False))
    src = path_field('动画目录', choose_source)
    files = cmds.textScrollList(allowMultiSelection=True, height=170)
    cmds.textFieldButtonGrp(src, edit=True, changeCommand=refresh)
    root = cmds.optionMenu(label='根部跟随')
    for item in ('Keep', 'Copy', 'Fight', 'Origin'):
        cmds.menuItem(label=item)
    root_x = cmds.checkBox(label='RootX（仅 Fight）', enable=False)
    cmds.optionMenu(root, edit=True, changeCommand=lambda v: cmds.checkBox(root_x, edit=True, enable=v == 'Fight'))
    action = cmds.radioButtonGrp(numberOfRadioButtons=3, labelArray3=['单选预览', '多选导出', '批量导出'], select=1)
    output = path_field('导出目录', lambda *_: browse(output))
    kind = cmds.radioButtonGrp(numberOfRadioButtons=2, labelArray2=['MAYA (.ma)', 'FBX (.fbx)'], select=1)

    def update_mode(*_):
        enabled = cmds.radioButtonGrp(action, query=True, select=True) != 1
        cmds.textFieldButtonGrp(output, edit=True, enable=enabled)
        cmds.radioButtonGrp(kind, edit=True, enable=enabled)

    cmds.radioButtonGrp(action, edit=True, changeCommand=update_mode)
    update_mode()

    def run(*_):
        choice = cmds.radioButtonGrp(action, query=True, select=True)
        items = cmds.textScrollList(files, query=True, **({'allItems': True} if choice == 3 else {'selectItem': True}))
        clips = [Path(read(src)) / item for item in items or []]
        ext = '.ma' if cmds.radioButtonGrp(kind, query=True, select=True) == 1 else '.fbx'
        target = Path(read(rig))
        try:
            if choice != 1 and not read(output):
                raise ValueError('请先选择导出目录。')
            jobs = _plan(target, clips, None if choice == 1 else Path(read(output)), ext)
        except ValueError as exc:
            cmds.warning(str(exc))
            return
        if cmds.file(query=True, modified=True):
            cmds.warning('转换将新建场景。请先保存当前场景，再执行转换。')
            return
        if not cmds.pluginInfo('fbxmaya', query=True, loaded=True):
            cmds.loadPlugin('fbxmaya')
        mode = cmds.optionMenu(root, query=True, value=True)
        pan = cmds.checkBox(root_x, query=True, value=True)
        auto_key = cmds.autoKeyframe(query=True, state=True)
        errors = []
        try:
            for clip, dest in jobs:
                try:
                    _convert(target, clip, dest, mode, pan)
                except Exception as exc:
                    traceback.print_exc()
                    errors.append('{}：{}'.format(clip.name, exc))
        finally:
            cmds.autoKeyframe(state=auto_key)
        summary = '完成 {} / {} 个动画'.format(len(jobs) - len(errors), len(jobs))
        if errors:
            summary += '\n' + '\n'.join(errors[:5]) + '\n完整错误信息请查看脚本编辑器。'
        cmds.confirmDialog(title=title, message=summary, button=['确定'])

    cmds.text(label='转换会新建场景，请先保存。批量模式会处理目录中全部动画。')
    cmds.button(label='传递动画', height=36, command=run)
    cmds.showWindow(window)
