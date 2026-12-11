import maya.cmds as cmds
import maya.mel as mel
import os
import stat

def _clearUnknown():    # 查询未知节点及插件，并删除
    # 查询未知节点并删除
    unknowns = cmds.ls(type="unknown")
    del_unknowns = [] 
    for unknown in unknowns: 
        if cmds.objExists(unknown):
            lockNode = cmds.lockNode(unknown, q=1, l=1)
            if lockNode:
                cmds.lockNode(unknown, l=0)
            cmds.delete(unknown)
            del_unknowns.append(unknown)
    if del_unknowns:
        for unknowns in del_unknowns:
            print('# Result: 删除未知节点---{}'.format(unknown))
    else:
        print('# Result: 未发现未知节点！')
    
    # 查询未知插件并删除
    del_unPlugs = []
    unknownPlugs = cmds.unknownPlugin(q=1, l=1)
    if unknownPlugs:
        for plug in unknownPlugs:
            cmds.unknownPlugin(plug, remove=1)
            del_unPlugs.append(plug)
    if del_unPlugs:
        for plug in del_unPlugs:
            print('# Result: 删除未知插---{}'.format(plug))
    else:
        print('# Result: 未发现未知插件！')

    #删除defaultArnoldDisplayDriver
    if cmds.objExists('defaultArnoldDisplayDriver'):
        cmds.delete('defaultArnoldDisplayDriver')
    if cmds.objExists("defaultArnoldRenderOptions"):
        cmds.delete('defaultArnoldRenderOptions')
        
    # 删除HIKCharacterNode
    ikNodes = cmds.ls(typ='HIKCharacterNode')
    if len(ikNodes) > 1:
        cmds.delete(ikNodes)
        print('# Result: 删除HumanIK Character---{}'.format(ikNodes))
    #删除未使用节点
    melCode = 'hyperShadePanelMenuCommand("hyperShadePanel1", "deleteUnusedNodes");'
    mel.eval(melCode)

    # 删除动画层
    layers = cmds.ls(typ='animLayer')
    if layers:
        for layer in layers:        
            cmds.delete(layers)
            print('# Result: 删除动画层---{}'.format(layer))


