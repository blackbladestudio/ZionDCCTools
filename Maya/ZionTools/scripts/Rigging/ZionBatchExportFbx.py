# -*- coding: utf-8 -*-
"""Maya 2022/2024 (Python 3) FBX 批量导出。运行脚本可打开面板。"""
import os
import re
import tempfile

import maya.cmds as cmds
import maya.mel as mel
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma


MODEL_TYPES = {'mesh', 'nurbsSurface', 'nurbsCurve'}
WINDOWS_RESERVED = re.compile(r'^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$', re.I)


def _scene_nodes(path):
    # allPaths 保留实例路径；只保留当前分支，不能按短名去重。
    return [node for node in (cmds.ls(path, dag=True, allPaths=True, long=True) or [])
            if node == path or node.startswith(path + '|')]


def _joint_root(joint):
    root = joint
    parent = joint.rsplit('|', 1)[0]
    while parent:
        if cmds.nodeType(parent) == 'joint':
            root = parent
        parent = parent.rsplit('|', 1)[0]
    return root


def _joints_under(root):
    return [node for node in _scene_nodes(root) if cmds.nodeType(node) == 'joint']


def _skin_influences(shapes):
    clusters = set()
    for shape in shapes:
        history = cmds.listHistory(shape, pruneDagObjects=True) or []
        if history:
            clusters.update(cmds.ls(history, type='skinCluster') or [])
    paths = set()
    for cluster in clusters:
        selection = om.MSelectionList()
        selection.add(cluster)
        skin = oma.MFnSkinCluster(selection.getDependNode(0))
        paths.update(path.fullPathName() for path in skin.influenceObjects())
    return paths


def _export_targets(selection, split):
    if not split:
        return list(dict.fromkeys(selection))
    targets = []
    for parent in selection:
        for child in cmds.listRelatives(parent, children=True, fullPath=True, type='transform') or []:
            if cmds.nodeType(child) != 'joint':
                targets.append(child)
    return list(dict.fromkeys(targets))


def _collect(group, root=None, skins=True, split=False):
    branch = _scene_nodes(group)
    shapes = [node for node in branch if cmds.nodeType(node) in MODEL_TYPES
              and not cmds.getAttr(node + '.intermediateObject')]
    models = {shape.rsplit('|', 1)[0] for shape in shapes}
    local_joints = {node for node in branch if cmds.nodeType(node) == 'joint'}
    if not models and (split or not local_joints):
        return [], 0, 0
    influences = _skin_influences(shapes) if skins else set()
    joint_influences = {node for node in influences if cmds.nodeType(node) == 'joint'}
    if root:
        joints = set(_joints_under(root))
        outside = joint_influences - joints
        if outside:
            raise RuntimeError('指定根骨骼不包含这些蒙皮关节：{}。请选择正确的根骨骼，或清除后自动识别。'.format(
                '、'.join(sorted(outside)[:4])))
    else:
        roots = {_joint_root(node) for node in local_joints | joint_influences}
        joints = {joint for found_root in roots for joint in _joints_under(found_root)}
    return sorted(models | joints | (influences - joint_influences)), len(models), len(joints)


def _next_filename(group, taken):
    leaf = group.rsplit('|', 1)[-1]
    leaf = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', leaf).strip(' .')[:120].rstrip(' .') or 'Export'
    if WINDOWS_RESERVED.fullmatch(leaf.split('.', 1)[0]):
        leaf = '_' + leaf
    name = leaf + '.fbx'
    suffix = 2
    while name.casefold() in taken:
        name = '{}_{}.fbx'.format(leaf, suffix)
        suffix += 1
    taken.add(name.casefold())
    return name


def _mel_path(path):
    return '"{}"'.format(path.replace(os.sep, '/').replace('\\', '\\\\').replace('"', '\\"'))


def export_batch(groups, folder, split=False, root=None, skins=True, blendshapes=True, report=print):
    """groups 为完整 DAG 路径；split=True 时每个大组的直接子分支各自导出。"""
    if not os.path.isdir(folder):
        raise RuntimeError('导出文件夹不存在：' + folder)
    folder = os.path.abspath(folder)
    if root and not cmds.ls(root, type='joint', long=True):
        raise RuntimeError('找不到之前指定的根骨骼，请重新选择或清除。')
    targets = _export_targets(groups, split)
    if not targets:
        report('没有直接子分支可导出。若模型直接挂在所选节点上，请改用「导出选中的组」。')
        return []
    if not cmds.pluginInfo('fbxmaya', query=True, loaded=True):
        cmds.loadPlugin('fbxmaya', quiet=True)
    # 只避免本批导出互相覆盖；目录中已有的同名文件允许更新。
    taken = set()
    original_selection = om.MGlobal.getActiveSelectionList()
    written = []
    failed = skipped = 0
    mel.eval('FBXPushSettings;')
    try:
        for flag, value in (
            ('SmoothingGroups', True), ('Triangulate', True), ('EmbeddedTextures', False),
            ('InputConnections', False), ('IncludeChildren', False), ('Shapes', blendshapes),
            ('Skins', skins), ('BakeComplexAnimation', False), ('AnimationOnly', False),
        ):
            mel.eval('FBXExport{} -v {};'.format(flag, 'true' if value else 'false'))
        for group in targets:
            try:
                nodes, model_count, joint_count = _collect(group, root, skins, split)
                if not nodes:
                    skipped += 1
                    report('跳过 {}：没有可导出的模型{}。'.format(group, '' if split else '或组内骨骼'))
                    continue
                # 只导出已确认的选区；选区建立失败时绝不沿用上一次的选区。
                cmds.select(nodes, replace=True, noExpand=True)
                wanted = set(nodes)
                actual = set(cmds.ls(selection=True, long=True) or [])
                if actual != wanted:
                    raise RuntimeError('实际选区与导出清单不一致，已停止导出此分支。')
                name = _next_filename(group, taken)
                path = os.path.join(folder, name)
                # 临时文件与成品同目录，避免移动文件后 FBX 的相对贴图路径失效。
                fd, staged_file = tempfile.mkstemp(prefix='_fbx_', suffix='.fbx', dir=folder)
                os.close(fd)
                try:
                    mel.eval('FBXExport -f {} -s;'.format(_mel_path(staged_file)))
                    if not os.path.isfile(staged_file) or os.path.getsize(staged_file) == 0:
                        raise RuntimeError('FBX 插件没有写出有效文件。')
                    # 新 FBX 写出成功后才替换已有资产，导出失败时旧文件不受影响。
                    os.replace(staged_file, path)
                finally:
                    try:
                        os.remove(staged_file)
                    except FileNotFoundError:
                        pass
                written.append(path)
                report('已导出 {} → {}（{} 个模型，{} 根骨骼）'.format(group, name, model_count, joint_count))
            except Exception as exc:
                failed += 1
                report('导出失败 {}：{}'.format(group, exc))
    finally:
        try:
            mel.eval('FBXPopSettings;')
        finally:
            om.MGlobal.setActiveSelectionList(original_selection)
    report('完成：成功 {} 个，跳过 {} 个，失败 {} 个。'.format(len(written), skipped, failed))
    return written


class FBXExportTool:
    window_name = 'fbx_export_tool_window'
    default_path = r'Z:\Artist\Animation\Rig'

    def __init__(self):
        self.root = None
        self.log = []

    def create_ui(self):
        if cmds.window(self.window_name, exists=True):
            cmds.deleteUI(self.window_name)
        window = cmds.window(self.window_name, title='FBX 批量导出工具', widthHeight=(565, 380))
        scroll = cmds.scrollLayout(parent=window, childResizable=True)
        content = cmds.columnLayout(parent=scroll, adjustableColumn=True, rowSpacing=8)

        path_panel = cmds.frameLayout(parent=content, label='导出路径', marginWidth=8, marginHeight=6)
        self.folder = cmds.textFieldButtonGrp(parent=path_panel, text=self.default_path,
                                              buttonLabel='浏览…', buttonCommand=self.browse)
        root_panel = cmds.frameLayout(parent=content, label='骨骼设置', marginWidth=8, marginHeight=6)
        root_ui = cmds.columnLayout(parent=root_panel, adjustableColumn=True, rowSpacing=4)
        self.root_field = cmds.textFieldButtonGrp(parent=root_ui, text='自动识别蒙皮骨骼', editable=False,
                                                  buttonLabel='设置根骨骼', buttonCommand=self.choose_root)
        cmds.button(parent=root_ui, label='清除指定根骨骼', command=self.clear_root)

        options_panel = cmds.frameLayout(parent=content, label='导出选项', marginWidth=8, marginHeight=6)
        options = cmds.columnLayout(parent=options_panel, adjustableColumn=True, rowSpacing=4)
        self.mode = cmds.radioButtonGrp(parent=options, numberOfRadioButtons=2, select=1,
                                       labelArray2=('导出选中的组', '导出大组下的子组'))
        self.skins = cmds.checkBox(parent=options, label='导出蒙皮', value=True)
        self.blendshapes = cmds.checkBox(parent=options, label='导出 BlendShape', value=True)
        cmds.button(parent=content, label='导出 FBX', height=32, command=self.export_fbx)
        self.status = cmds.scrollField(parent=content, text='请选择模型组，再点击导出。',
                                       editable=False, wordWrap=True, height=130)
        cmds.showWindow(window)

    def report(self, message):
        print('[FBX] ' + message)
        self.log.insert(0, message)
        self.log = self.log[:120]
        cmds.scrollField(self.status, edit=True, text='\n'.join(self.log))

    def browse(self, *args):
        path = cmds.textFieldButtonGrp(self.folder, query=True, text=True)
        options = {'fileMode': 2, 'caption': '选择导出文件夹'}
        if os.path.isdir(path):
            options['startingDirectory'] = path
        result = cmds.fileDialog2(**options)
        if result:
            cmds.textFieldButtonGrp(self.folder, edit=True, text=result[0])

    def choose_root(self, *args):
        joints = cmds.ls(selection=True, long=True, type='joint') or []
        if len(joints) != 1:
            self.report('请先选择一根骨骼。')
            return
        self.root = _joint_root(joints[0])
        cmds.textFieldButtonGrp(self.root_field, edit=True, text=self.root)
        self.report('已设置根骨骼：{}（{} 根骨骼）'.format(self.root, len(_joints_under(self.root))))

    def clear_root(self, *args):
        self.root = None
        cmds.textFieldButtonGrp(self.root_field, edit=True, text='自动识别蒙皮骨骼')
        self.report('已切回自动识别。')

    def export_fbx(self, *args):
        groups = [path for path in cmds.ls(selection=True, long=True, type='transform', objectsOnly=True) or []
                  if cmds.nodeType(path) != 'joint']
        if not groups:
            self.report('请先在大纲中选择一个或多个模型组。')
            return
        try:
            export_batch(groups, cmds.textFieldButtonGrp(self.folder, query=True, text=True).strip(),
                         split=cmds.radioButtonGrp(self.mode, query=True, select=True) == 2,
                         root=self.root, skins=cmds.checkBox(self.skins, query=True, value=True),
                         blendshapes=cmds.checkBox(self.blendshapes, query=True, value=True), report=self.report)
        except Exception as exc:
            self.report('无法导出：{}'.format(exc))


def run_fbx_export_tool():
    tool = FBXExportTool()
    tool.create_ui()
    return tool


def main():
    return run_fbx_export_tool()


if __name__ in ('__main__', '__builtin__'):
    main()
