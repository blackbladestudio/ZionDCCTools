# -*- coding: utf-8 -*-
"""常用场景统计、蒙皮权重影响数检查、清理与 LOD 显示层选择工具。"""
from maya import cmds


def scene_summary(*_):
    counts = [len(cmds.ls(type=t) or []) for t in ('mesh', 'joint', 'skinCluster', 'unknown')]
    result = dict(zip(('meshes', 'joints', 'skin_clusters', 'unknown_nodes'), counts))
    if not cmds.about(batch=True):
        cmds.confirmDialog(title='场景统计', message='网格：{}\n骨骼：{}\n蒙皮节点：{}\n未知节点：{}'.format(*counts), button=['关闭'])
    return result


def _select_lod(index, *_):
    names = ('LOD{}'.format(index), 'LOD_{}'.format(index))
    layers = [n for n in cmds.ls(type='displayLayer') or [] if n.rsplit(':', 1)[-1] in names]
    if not layers:
        cmds.warning('没有找到 LOD{} 或 LOD_{} 显示层。'.format(index, index))
        return []
    members = [n for layer in layers for n in cmds.editDisplayLayerMembers(layer, query=True, fullNames=True) or []]
    if members:
        cmds.select(members, replace=True, noExpand=True)
    else:
        cmds.warning('匹配的显示层没有成员。')
    return members


def _fallback_window():
    from functools import partial
    from Zion_ToolsMenu import run_tool
    name = 'ZionPortableSceneOptimize'
    if cmds.window(name, exists=True):
        cmds.deleteUI(name, window=True)
    window = cmds.window(name, title='场景优化工具集', widthHeight=(350, 240))
    cmds.columnLayout(adjustableColumn=True, rowSpacing=6)
    cmds.text(label='常用场景统计、权重与清理工具', align='left')
    cmds.button(label='场景统计', command=scene_summary)
    cmds.button(label='检查蒙皮权重影响数', command=partial(run_tool, 'ZionInfluenceCheck'))
    cmds.button(label='清理场景节点（先确认）', command=partial(run_tool, 'ZionClearUnknown'))
    cmds.text(label='选择现有 LOD 显示层的成员', align='left')
    cmds.rowColumnLayout(numberOfColumns=6)
    for i in range(6):
        cmds.button(label='LOD{}'.format(i), command=partial(_select_lod, i))
    cmds.showWindow(window)
    return window


def main():
    return _fallback_window()
