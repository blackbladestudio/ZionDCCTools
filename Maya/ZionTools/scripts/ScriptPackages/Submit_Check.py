# -*- coding: utf-8 -*-
import maya.cmds as cmds
import math
import os
import json

def win():
    if cmds.window("submitCheck_Win", ex=1):
        cmds.deleteUI("submitCheck_Win", wnd=1)
    if cmds.windowPref("submitCheck_Win", ex=1):
        cmds.windowPref("submitCheck_Win", r=1)
    cmds.window("submitCheck_Win", t=u"绑定检查工具", w=250, rtf=1, s=0, cc=f'if cmds.window("submitReturn_Win", ex=1): cmds.deleteUI("submitReturn_Win", wnd=1)')
    cmds.columnLayout(adj=1, rs=5)
    cmds.floatSliderGrp('float_flg', l=u'容差', pre=3, field=1, value=0.001, min=0.001, max=0.1, cw=[(1, 30), (2, 60), (3, 100)], cal=(1, 'both'), adj=3)
    cmds.separator()
    cmds.rowColumnLayout(nc=4, cw=[(1, 30), (2,65), (3,105), (4,30)], cs=[(3, 5), (4, 5)])
    cmds.text('boneAxes_text', l='')
    cmds.text(l=u'骨骼轴向', al='left')
    chara_optionMenu()
    cmds.button(l=u'检查', c=lambda *args:check_comm('boneAxes'))
    cmds.setParent('..')
    cmds.rowColumnLayout(nc=3, cw=[(1, 30), (2,180), (3, 30)],  rs=(1, 5))
    cmds.text('controler_text', l='')
    cmds.text(l=u'控制器是否有数值', al='left')
    cmds.button(l=u'检查', c=lambda *args:check_comm('controler'))
    cmds.text('keyFrame_text', l='')
    cmds.text(l=u'控制器是否有动画', al='left')
    cmds.button(l=u'检查', c=lambda *args:check_comm('keyFrame'))    
    cmds.text('bindPose_text',l='')
    cmds.text(l=u'BindPose', al='left')
    cmds.button(l=u'检查', c=lambda *args:check_comm('bindPose'))
    cmds.text('skinCluster_text',l='')
    cmds.text(l=u'SkinCluster状态', al='left')
    cmds.button(l=u'检查', c=lambda *args:check_comm('skinCluster'))
    cmds.text('unknownNode_text',l='')
    cmds.text(l=u'未知节点检查', al='left')
    cmds.button(l=u'检查', c=lambda *args:check_comm('unknownNode'))
    cmds.text('unknownPlug_text',l='')
    cmds.text(l=u'未知插件检查', al='left')
    cmds.button(l=u'检查', c=lambda *args:check_comm('unknownPlug'))  
    cmds.text('character_text',l='')
    cmds.text(l=u'角色体检查', al='left')
    cmds.button(l=u'检查', c=lambda *args:check_comm('character'))
    cmds.text('animLayer_text',l='')
    cmds.text(l=u'动画层检查', al='left')
    cmds.button(l=u'检查', c=lambda *args:check_comm('animLayer')) 
    cmds.text('disLayer_text',l='')
    cmds.text(l=u'显示层检查', al='left')
    cmds.button(l=u'检查', c=lambda *args:check_comm('disLayer'))
    cmds.text('semeName_text',l='')
    cmds.text(l=u'重命名', al='left')
    cmds.button(l=u'检查', c=lambda *args:check_comm('semeName')) 
    cmds.setParent('..')
    cmds.button(l=u'批量检查', c=lambda *args:batch_check())
    cmds.text(l=u'批量检查前请先确认"角色选择"')
    cmds.showWindow()

def return_win():
    if cmds.window("submitReturn_Win", ex=1):
        cmds.deleteUI("submitReturn_Win", wnd=1)   
    cmds.window("submitReturn_Win", t=u"报错提示窗口", w=250, rtf=1, s=1)
    cmds.formLayout('return_fml')
    cmds.textScrollList('prompt_textSL', dcc=lambda *args:_doubleCommand())
    cmds.showWindow("submitReturn_Win")

    cmds.formLayout('return_fml', e=1, attachForm=[('prompt_textSL', "left", 0), ('prompt_textSL', "right", 0),  ('prompt_textSL', "top", 0), ('prompt_textSL', "bottom", 0)]
)

def chara_optionMenu():     #角色选择菜单设置
    cmds.optionMenu('specialChara_optM', mvi=5)
    character_dict = getData()
    for key in character_dict.keys():        
        cmds.menuItem(l=u'{}'.format(key)) 

def getData():     #获取骨骼数据
    path = os.path.abspath(os.path.dirname(__file__))
    with open(r"{}/Json/skeleton_checkData.json".format(path), "rb") as json_file:
        data = json.load(json_file)
    return data

def sameName_check():       #检查重命名
    sameName_list = []
    all_objects = cmds.ls(ap=1)
    for item in all_objects:
        if '|' in item:
            sameName_list.append(item)
    return sameName_list

def boneAxes_check():       #检查骨骼轴向是否有更改
    tolerance = cmds.floatSliderGrp('float_flg', q=1, value=1)
    chara = cmds.optionMenu('specialChara_optM', q=1, v=1)
    error_list = []
    if chara in getData().keys():
        chara_dict = getData()[chara]
        if chara_dict:                
            for key in chara_dict.keys():
                if cmds.objExists(key):
                    matrix = cmds.xform(key, q=1, m=1, os=1)
                    for i in range(len(matrix)):
                        if abs(chara_dict[key][i] - matrix[i]) >= tolerance:
                            if key not in error_list:
                                error_list.append(key)
        else:
            cmds.warning(u'当前选择角色无骨骼数据')
            return False            
    if error_list:
        return error_list
    else:
        return None

def BoneAxes_check_old():
    def get_joint_axes(joint):
        #"""获取关节的局部坐标轴方向（单位向量）"""
        matrix = cmds.xform(joint, q=True, matrix=True, worldSpace=False)
        # 提取局部坐标轴方向（忽略位移和缩放）
        x_axis = [matrix[0], matrix[1], matrix[2]]
        y_axis = [matrix[4], matrix[5], matrix[6]]
        z_axis = [matrix[8], matrix[9], matrix[10]]
        return x_axis, y_axis, z_axis

    def angle_between_vectors(v1, v2):
        """计算两向量之间的角度（单位：度）"""
        dot = sum(a*b for a, b in zip(v1, v2))
        magnitude = math.sqrt(sum(a*a for a in v1)) * math.sqrt(sum(b*b for b in v2))
        if magnitude == 0:
            return 0.0
        cos_theta = max(min(dot / magnitude, 1), -1)  # 防止浮点误差
        return math.degrees(math.acos(cos_theta))

    def are_joint_axes_mismatched(joint1, joint2, angle_threshold=10):
        """
        判断两关节的局部轴向是否不一致
        :param joint1: 第一个关节名称
        :param joint2: 第二个关节名称
        :param angle_threshold: 允许的角度误差阈值（单位：度）
        :return: True（不一致） / False（一致）
        """
        # 检查旋转顺序是否一致
        rot_order1 = cmds.getAttr(f"{joint1}.rotateOrder")
        rot_order2 = cmds.getAttr(f"{joint2}.rotateOrder")
        if rot_order1 != rot_order2:
            return True
        
        # 获取局部坐标轴方向
        x1, y1, z1 = get_joint_axes(joint1)
        x2, y2, z2 = get_joint_axes(joint2)
        
        # 比较各轴角度差
        for v1, v2 in [(x1, x2), (y1, y2), (z1, z2)]:
            angle = angle_between_vectors(v1, v2)
            if angle > angle_threshold:
                return True
        return False

def controler_check():      #检查控制器属性是否有数值
    ctrl_list = []
    curves = cmds.ls(typ='nurbsCurve')
    for item in curves:
        ctrl = cmds.listRelatives(item, p=1)[0]
        userDefined = cmds.listAttr(ctrl, ud=1) or []
        attrs = cmds.listAttr(ctrl, keyable=1, unlocked=1, write=1)
        if attrs:
            for attr in attrs:
                if attr != 'visibility':
                    settable = cmds.getAttr(f'{ctrl}.{attr}', settable=1)
                    if settable and attr not in userDefined:
                        value = cmds.getAttr(f'{ctrl}.{attr}')
                        dv = cmds.attributeQuery(attr, ld=1, n=ctrl)[0]
                        if value != dv:
                            if ctrl not in ctrl_list:
                                ctrl_list.append(ctrl)
    return ctrl_list

def keyFrame_check():       #检查控制器是否有动画
    ctrl_list = []
    curves = cmds.ls(typ='nurbsCurve')
    for curve in curves:
        ctrl = cmds.listRelatives(curve, p=1)[0]
        attrs = cmds.listAttr(ctrl, k=1, settable=1) or []
        for attr in attrs:
            keyAttr = cmds.keyframe(f'{ctrl}.{attr}', q=1, kc=1)
            if keyAttr:
                if ctrl not in ctrl_list:
                    ctrl_list.append(ctrl)
    return ctrl_list

def skinCluster_check():        #检查蒙皮节点是否开启
    skin_list = []
    skinNodes = cmds.ls(typ='skinCluster')
    for node in skinNodes:
        value = cmds.getAttr(f'{node}.envelope')
        if not value:
            skin_list.append(node)
    return skin_list

def bindPose_check():       #检查bindPose是否为默认值    
    if cmds.objExists('mesh'):
        geometry_list = cmds.listRelatives('mesh', c=1)
        skin_nodes = []
        for geo in geometry_list:
            history_list = cmds.listHistory(geo, pdo=1, gl=1)
            skin = cmds.ls(history_list, typ='skinCluster')
            if skin and skin not in skin_nodes:
                skin_nodes.append(skin[0])
    else:
        geometry_list = []
        skin_nodes = cmds.ls(typ='skinCluster')
    dag_dict = {}
    for skin in skin_nodes:
        bindPose = cmds.listConnections(f'{skin}.bindPose') or []
        if bindPose:
            geometry = cmds.skinCluster(skin, q=1, g=1)[0]
            if geometry not in dag_dict.keys():
                if geometry in geometry_list:
                    dag_dict[geometry] = bindPose[0]
    error_list = []

    for geo, bindPose in dag_dict.items():
        joints = cmds.dagPose(bindPose, q=1, m=1)
        for joint in joints:
            bind_matrix = cmds.getAttr(f'{joint}.bindPose')
            joint_matrix = cmds.getAttr(f'{joint}.matrix')
            if bind_matrix != joint_matrix:
                if geo not in error_list:
                    error_list.append(geo)
    if error_list:
        return error_list

def unknownNode_check():    # 查询未知节点
    # 查询未知节点并删除
    unknowns = cmds.ls(type="unknown")
    del_unknowns = [] 
    for unknown in unknowns: 
        if cmds.objExists(unknown):
            del_unknowns.append(unknown)

def unknownPlug_check():        # 查询未知插件    
    # 查询未知插件并删除
    unknownPlugs = cmds.unknownPlugin(q=1, l=1)
    if unknownPlugs:
        return unknownPlugs

def character_check():      #检查角色体      
    # 删除HIKCharacterNode
    character_list = []
    ikNodes = cmds.ls(typ='HIKCharacterNode')
    if len(ikNodes) > 1:
        for chara in ikNodes:
            character_list.append(chara)
    if character_list:
        return character_list
    
def animLayer_check():      #检查动画层
    # 删除动画层
    layer_list = []
    layers = cmds.ls(typ='animLayer')
    if layers:
        for layer in layers:
            if layer not in layer_list:
                layer_list.append(layer)    
    if layer_list:
        return layer_list
def disLayer_check():        #检查显示层
    # 删除动画层
    layer_list = []
    layers = cmds.ls(typ='displayLayer')
    if layers:
        for layer in layers:
            if layer != 'defaultLayer' and layer not in layer_list:
                layer_list.append(layer)
    if layer_list:
        return layer_list

func_call_dict = {
    'controler' : controler_check,
    'keyFrame' : keyFrame_check,
    'bindPose' : bindPose_check,
    'skinCluster' : skinCluster_check,
    'semeName' : sameName_check,
    'boneAxes' : boneAxes_check,
    'unknownNode': unknownNode_check,
    'unknownPlug': unknownPlug_check,
    'character': character_check, 
    'animLayer': animLayer_check,
    'disLayer' : disLayer_check}

def check_comm(check_type):
    com = func_call_dict[check_type]
    return_value = com()
    if return_value:
        cmds.text(f'{check_type}_text', e=1, l='❌')
        print(f'// Result: {", ".join(item for item in return_value) } //')
        return return_value
    elif return_value == False:
        cmds.text(f'{check_type}_text', e=1, l='❌')
    else:
        cmds.text(f'{check_type}_text', e=1, l='✅')
        return None

def batch_check():
    error_list = []
    for key in func_call_dict:
        return_list = check_comm(key)
        if return_list != None:
            error_list.append(f'{key}:')
            error_content = f'{", ".join(item for item in return_list)}'
            error_list.append(f'    {error_content}') 
            return_win()
            cmds.textScrollList('prompt_textSL', e=1, append=error_list)

def _doubleCommand():   # 信息面板双击设置
    callback = cmds.textScrollList('prompt_textSL', q=1, si=1)[0]
    new = callback.strip().split(',')
    cmds.select(new)