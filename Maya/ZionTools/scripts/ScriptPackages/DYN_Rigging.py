# -*- coding: utf-8 -*-

import maya.cmds as cmds
import maya.mel as mel
import json
import os


def _win():
    if cmds.window("Dynasty_win", ex=1):
        cmds.deleteUI("Dynasty_win", wnd=1)
    cmds.window("Dynasty_win", t="Dynasty_Tools", wh=(320, 200),rtf=1, s=0)
    #cmds.windowPref("Dynasty_win", remove=1)
    cmds.rowColumnLayout(nc=3, rs=[(1, 5)], cw=[(1, 100), (2, 100), (3, 100)], 
                            cs=[(1, 5), (2, 5), (3, 5)], ro=[(1, 'top', 5), (7, 'bottom', 5)])
    cmds.button(l=u"添加主体骨骼", c=lambda *args: add_MainJoint())
    cmds.button(l=u"添加武器骨骼", c=lambda *args: add_WeaponJoint())
    cmds.button(l=u"添加IK骨骼", c=lambda *args: add_Ikjoint())
    cmds.button(l=u"添加修型骨骼", c=lambda *args: add_modifyJoint())
    cmds.button(l=u"选择蒙皮骨骼", c=lambda *args: sortSelection("skinJnt"))
    cmds.button(l=u"选择修型骨骼", c=lambda *args: sortSelection("modifyJnt"))
    cmds.button(l=u"添加武器控制", c=lambda *args: add_WeaponCtrl())
    cmds.button(l=u"选择AdvCage", c=lambda *args: sortSelection("advCage")) 
    cmds.button(l=u"添加Master", c=lambda *args: _addMaster())
    cmds.button(l=u'添加root Motion', c=lambda *args: addRootMotion())
    cmds.button(l=u'获取偏移数值', c=lambda *args: getTarget_rotate()) 
    cmds.button(l=u"修改八字IK", c=lambda *args: _dynastyReIKLeg())
    cmds.button(l=u'连接表情面板', c=lambda *args: connFacial_vis())    
    cmds.button(l=u"道具绑定", c=lambda *args:_otherRig('Prop')) 
    cmds.button(l=u"武器绑定", c=lambda *args:_otherRig('WP')) 
    cmds.button(l=u"回退Adv控制", c=lambda *args: _gobackCtrl())
    cmds.button(l=u"替换蒙皮权重", c=lambda *args: replaceWeight())    
    cmds.button(l=u'移出非骨骼物体', c=lambda *args: _clearSkeleton())
    cmds.button(l=u'检查非法骨骼', c=lambda *args: checkInfluence())  
    cmds.button(l=u'获取矩阵数据', c=lambda *args: getBoneMatrix()) 
    cmds.button(l=u'修复主体骨骼层级', c=lambda *args: repair_MainJointHierarchy())
    
    cmds.showWindow()

def replaceWeight_win():
    pass

def _dynastyData():
    path = os.path.abspath(os.path.dirname(__file__))
    with open("{}/Json/dynastyRig.json".format(path), "rb") as json_file:
        data = json.load(json_file)
    return data

def _getBoundBox(control):        #获取控制器缩放值
    v1 = cmds.getAttr(control+'.boundingBoxMin')[0]
    v2 = cmds.getAttr(control+'.boundingBoxMax')[0]
    nwbBox = []
    for i in range(len(v1)):
        v_average = (v2[i] - v1[i])
        if round(v_average, 2) > 0:
            nwbBox.append(abs(v_average))
    scale = float('{:.2f}'.format(sum(nwbBox)/float(len(nwbBox))))
    return scale

def _parent_main_joint_hierarchy(hierarchy):
    """Missing joints fall back only to an existing ancestor in their own chain."""
    parents = {child: parent for parent, children in hierarchy.items()
               for child in children}
    fallbacks = []
    for child, expected_parent in parents.items():
        if not cmds.objExists(child):
            continue
        parent = expected_parent
        visited = {child}
        while parent and parent not in visited and not cmds.objExists(parent):
            visited.add(parent)
            parent = parents.get(parent)
        if not parent or parent in visited:
            cmds.warning(u'主体骨骼 {} 缺少有效父骨 {}，保留当前层级。'.format(
                child, expected_parent))
            continue
        current_parent = cmds.listRelatives(child, parent=True) or []
        if current_parent != [parent]:
            cmds.parent(child, parent, absolute=True)
        if parent != expected_parent:
            fallbacks.append((child, expected_parent, parent))
            cmds.warning(u'主体骨骼 {} 缺少父骨 {}，已沿正确骨链挂到 {}；请检查对应源骨。'.format(
                child, expected_parent, parent))
    return fallbacks


def repair_MainJointHierarchy():
    """Repair already generated joints without recreating bones or skin."""
    cmds.undoInfo(openChunk=True, chunkName='RepairMainJointHierarchy')
    try:
        return _parent_main_joint_hierarchy(_dynastyData()['mainJnt_Hierarchy'])
    finally:
        cmds.undoInfo(closeChunk=True)


def add_MainJoint():       #D添加主体蒙皮骨骼
    cmds.select(cl=1)
    if cmds.objExists('root'):
        cmds.error(u'场景中已存在主体骨骼')
    else:
        root = cmds.createNode('joint', n='root')
        cmds.setAttr('{}.rotate'.format(root), -90, 0.0, 0.0)
        cmds.makeIdentity(root, apply=1, t=1, r=1, s=1, n=0, pn=1)
    #创建约束节点组
    if not cmds.objExists('constraint_grp'):
        cons_grp = cmds.group(em=1, n='constraint_grp')
    else:
        cons_grp = 'constraint_grp'
    #创建主体骨骼
    mainJnt_dict = _dynastyData()['mainJnt_locInfo']
    mainHieJnt_dict = _dynastyData()['mainJnt_Hierarchy']
    for key in mainJnt_dict.keys():      
        if cmds.objExists(key):
            skinJnt = cmds.createNode('joint', n=mainJnt_dict[key][0])
            pos = mainJnt_dict[key][1]
            loc = cmds.spaceLocator(p=(0,0,0), n='{}_loc'.format(skinJnt))[0]
            grp = cmds.group(loc, n='{}_grp'.format(loc))
            cmds.parent(grp, key)
            cmds.setAttr('{}.translate'.format(grp), 0, 0, 0)
            cmds.setAttr('{}.rotate'.format(grp), pos[0], pos[1], pos[2])
            cmds.delete(cmds.parentConstraint(loc, skinJnt, mo=0))
            cmds.makeIdentity(skinJnt, apply=1, t=1, r=1, s=1, n=0, pn=1)
            pc = cmds.parentConstraint(key, skinJnt, mo=1)
            cmds.connectAttr('MainScaleMultiplyDivide.output', '{}.scale'.format(skinJnt), f=1)
            #sc = cmds.scaleConstraint(key, skinJnt, mo=1)
            cmds.delete(grp)
            cmds.parent(pc,  cons_grp)
    _parent_main_joint_hierarchy(mainHieJnt_dict)
    
def add_modifyJoint():
    modifyHie_dict = _dynastyData()['modify_hierarchy']
    for value in modifyHie_dict.values():
        for item in value:
            if cmds.objExists(item):
                cmds.error(u'场景中已经存在修形骨骼')
    #
    if not cmds.objExists('constraint_grp'):
        cmds.group(em=1, n='constraint_grp')
    #判断当前场景使用驱动
    if cmds.objExists('ShouldermiddleSlider3_L'):
        modify_dict = _dynastyData()['modify_locInfo']
    else:
        modify_dict = _dynastyData()['modify_contrast']

    
    for key in modify_dict.keys():      
        if cmds.objExists(key):
            skinJnt = cmds.createNode('joint', n=modify_dict[key][0])
            pos = modify_dict[key][1]
            loc = cmds.spaceLocator(p=(0,0,0), n='{}_loc'.format(skinJnt))[0]
            grp = cmds.group(loc, n='{}_grp'.format(loc))
            cmds.parent(grp, key)
            cmds.setAttr('{}.translate'.format(grp), 0, 0, 0)
            cmds.setAttr('{}.rotate'.format(grp), pos[0], pos[1], pos[2])
            cmds.delete(cmds.parentConstraint(loc, skinJnt, mo=0))
            cmds.makeIdentity(skinJnt, apply=1, t=1, r=1, s=1, n=0, pn=1)
            pc = cmds.parentConstraint(key, skinJnt, mo=1)
            cmds.connectAttr('MainScaleMultiplyDivide.output', '{}.scale'.format(skinJnt), f=1)
            #sc = cmds.scaleConstraint(key, skinJnt, mo=1)
            cmds.delete(grp)
            cmds.parent(pc, 'constraint_grp')
    for key in modifyHie_dict.keys():
        if cmds.objExists(key):
            for jnt in modifyHie_dict[key]:
                if cmds.objExists(jnt):
                    cmds.parent(jnt, key)
                else:
                    pass

def add_WeaponJoint():
    exist_list = []
    weaponDict = _dynastyData()['weaponJoint']
    for key in weaponDict.keys():
        if cmds.objExists(weaponDict[key]):
            exist_list.append(weaponDict[key])
    if exist_list:
        cmds.error(u'场景中已经存在武器骨骼')
    else:
        for key in weaponDict.keys():            
            jnt = cmds.createNode('joint', n='{}'.format(weaponDict[key]))
            cmds.delete(cmds.pointConstraint(key, jnt, mo=0))
            cmds.parent(jnt, key)
            if '_l' in weaponDict[key]:
                cmds.setAttr('{}.translate'.format(jnt), 5, 0, -2.5)
            elif '_r' in weaponDict[key]:
                cmds.setAttr('{}.translate'.format(jnt), -5, 0, 2.5)
            else:
                cmds.setAttr('{}.translate'.format(jnt), 0, 9, 0)            

def add_WeaponCtrl():       #添加武器控制器
    cv_points = [(1.0, 1.0, 1.0), (1.0, 1.0, -1.0), (-1.0, 1.0, -1.0), (-1.0, -1.0, -1.0),
                 (1.0, -1.0, -1.0), (1.0, 1.0, -1.0), (-1.0, 1.0, -1.0), (-1.0, 1.0, 1.0), 
                 (1.0, 1.0, 1.0), (1.0, -1.0, 1.0), (1.0, -1.0, -1.0), (-1.0, -1.0, -1.0), 
                 (-1.0, -1.0, 1.0), (1.0, -1.0, 1.0), (-1.0, -1.0, 1.0), (-1.0, 1.0, 1.0)]
    weaponDict = _dynastyData()['weaponJoint']
    weapon_ctrl_grp = cmds.group(em=1, n='weapon_ctrl_grp')
    for key, value in weaponDict.items():
        if cmds.objExists(value):
            conneList = cmds.listConnections(value, s=0, d=1, t='parentConstraint') or []
            if not conneList:                
                ctrl = cmds.curve(d=1, p=cv_points, n=f'FK{value}')
                cmds.setAttr('{}.overrideEnabled'.format(ctrl), 1)
                cmds.setAttr('{}.overrideColor'.format(ctrl), 18)
                sdk = cmds.group(em=1, n=f'FKSdk_{value}')
                con = cmds.group(sdk, n=f'FKCon_{value}')
                grp = cmds.group(con, n=f'FKZero_{value}')
                cmds.parent(ctrl, sdk)
                cmds.delete(cmds.parentConstraint(value, grp, mo=0))
                cmds.parentConstraint(key, grp, mo=1)
                pa_cons = cmds.parentConstraint(ctrl, value, mo=1)
                cmds.parent(pa_cons, 'constraint_grp')
                cmds.parent(grp, weapon_ctrl_grp)
            else:
                pass
    cmds.parent(weapon_ctrl_grp, 'Main')

def add_Ikjoint():
    if not cmds.objExists('constraint_grp'):
        cons_grp = cmds.group(em=1, n='constraint_grp')
    else:
        cons_grp = 'constraint_grp'
    ikJoint_dict = _dynastyData()['ikJoint']
    for values in ikJoint_dict.values():
        for value in values:
            if cmds.objExists(value):
                cmds.error(u'场景中已经存在IK骨骼')
    #创建IK骨骼
    for key in ikJoint_dict.keys():     
        for jnt in ikJoint_dict[key]:
            ikJnt = cmds.createNode('joint', n=jnt)
            cmds.delete(cmds.parentConstraint(key, ikJnt, mo=0))
            cmds.makeIdentity(ikJnt, apply=1, t=1, r=1, s=1, n=0, pn=1)
            pc = cmds.parentConstraint(key, ikJnt, mo=1)
            cmds.parent(pc, cons_grp)
    #整理IK骨骼层级
    ikHieJnt_dict = _dynastyData()['ik_Hierarchy']
    for key in ikHieJnt_dict.keys():
        for jnt in ikHieJnt_dict[key]:
            cmds.parent(jnt, key)
    
def sortSelection(typ):     #选择蒙皮骨骼
    skinList = _dynastyData()['sort_Selection']
    selectList = []
    for key in skinList.keys():
        if key == typ:
            jntList = skinList[key]
            for jnt in jntList:
                if cmds.objExists(jnt):
                    selectList.append(jnt)
    cmds.select(selectList)

def _dynastyReIKLegMatrix():
    from maya.api.OpenMaya import MMatrix, MTransformationMatrix, MEulerRotation
    from math import radians, degrees
    plans = []
    for side in ('_L', '_R'):
        nodes = ['IKLeg' + side, 'Ankle' + side, 'PoleAimLegAM' + side]
        matches = [cmds.ls(node, long=True) or [] for node in nodes]
        if any(len(items) != 1 for items in matches):
            cmds.warning(u'修改八字IK：矩阵绑定节点缺失或重名，未修改场景。')
            return
        ctrl, ankle, aim = [items[0] for items in matches]
        extra = cmds.listRelatives(ctrl, parent=True, fullPath=True)[0]
        if extra.rsplit('|', 1)[-1] != 'IKExtraLeg' + side or any(
                not cmds.getAttr(extra + '.rotate' + axis, settable=True) for axis in 'XYZ'):
            cmds.warning(u'修改八字IK：IKExtraLeg 不可编辑，未修改场景。')
            return
        if any(not cmds.getAttr(ctrl + '.' + attr, settable=True)
               for attr in ('offsetParentMatrix', 'rotateAxisX', 'rotateAxisY', 'rotateAxisZ')):
            cmds.warning(u'修改八字IK：轴向或补偿矩阵不可编辑，未修改场景。')
            return
        plans.append((ctrl, MMatrix(cmds.getAttr(ankle + '.worldMatrix[0]'))))
    cmds.undoInfo(openChunk=True, chunkName='DynastyMatrixLegAxes')
    try:
        for ctrl, ankle_world in plans:
            old_local = MMatrix(cmds.getAttr(ctrl + '.matrix'))
            old_offset = MMatrix(cmds.getAttr(ctrl + '.offsetParentMatrix'))
            world = MMatrix(cmds.getAttr(ctrl + '.worldMatrix[0]'))
            parent_world = (old_local * old_offset).inverse() * world
            def orientation(matrix):
                return MTransformationMatrix(matrix).rotation(asQuaternion=True).asMatrix()
            angles = [radians(v) for v in cmds.getAttr(ctrl + '.rotate')[0]]
            channel_rotation = MEulerRotation(*(angles + [cmds.getAttr(ctrl + '.rotateOrder')])).asMatrix()
            # The frame after the Euler channels defines their rotation directions.
            target_frame = orientation(ankle_world) * orientation(parent_world).inverse()
            axis_rotation = orientation(old_local * old_offset) * target_frame.inverse() * channel_rotation.inverse()
            euler = MTransformationMatrix(axis_rotation).rotation()
            cmds.setAttr(ctrl + '.rotateAxis', *[degrees(v) for v in euler])
            new_local = MMatrix(cmds.getAttr(ctrl + '.matrix'))
            compensation = new_local.inverse() * old_local * old_offset
            cmds.setAttr(ctrl + '.offsetParentMatrix', *list(compensation), type='matrix')
    finally:
        cmds.undoInfo(closeChunk=True)
    if not cmds.about(batch=True):
        cmds.manipMoveContext('Move', edit=True, mode=2)


def _dynastyReIKLeg():       #修改八字脚腿部IK控制器轴向
    cons = ['PoleAimLeg_L_aimConstraint1','PoleAimLeg_R_aimConstraint1','RootCenterBtwLegs_M_orientConstraint1','RootCenterBtwLegs_M_pointConstraint1']
    if any(cmds.objExists('PoleAimLegAM' + side) for side in ('_L', '_R')):
        return _dynastyReIKLegMatrix()
    required = cons + ['RootCenterBtwLegs_M', 'CenterBtwLegsNodeStateCondition.outColorR']
    for side in ('_L', '_R'):
        required.extend(base + side for base in
                        ('IKLeg', 'IKOffsetLeg', 'IKFKAlignedOffsetLeg', 'PoleAimLeg', 'Ankle'))
        required.append('IKLeg' + side + '.swivel')
    missing = [node for node in required if len(cmds.ls(node, long=True) or []) != 1]
    if missing:
        cmds.warning(u'修改八字IK：旧版绑定节点缺失或重名，未修改场景：' + u', '.join(missing))
        return
    cmds.delete(cons)
    rootBt = 'RootCenterBtwLegs_M'
    aimUpObj = 'IKFKAlignedOffsetLeg'
    aimCons = 'PoleAimLeg'
    offset = 'IKOffsetLeg'
    ikLegCtrl = 'IKLeg'
    for oreint in '_L','_R':
        childs = cmds.listRelatives('{}{}'.format(ikLegCtrl, oreint), c=1, typ='transform')
        for child in childs:
            cmds.parent('{}'.format(child), w=1)        
        loc = cmds.spaceLocator(n='leg_loc{}'.format(oreint))[0]
        grp = cmds.group(loc, n='{}_grp'.format(loc))
        cmds.delete(cmds.parentConstraint('Ankle{}'.format(oreint), grp, mo=0))
        cmds.parent(grp, 'Ankle{}'.format(oreint))
        if oreint == '_L':
            cmds.setAttr('{}.rotate'.format(loc), 0, 90, -90)
        else:
            cmds.setAttr('{}.rotate'.format(loc), 0, 90, 90)
        cmds.parent(grp, w=1)
        cmds.delete(cmds.parentConstraint(loc, '{}{}'.format(offset, oreint), mo=0))
        rots = cmds.getAttr('{}{}.rotate'.format(offset,oreint))[0]
        Extra = cmds.listRelatives('{}{}'.format(ikLegCtrl,oreint), p=1)[0]
        cmds.setAttr('{}.rotate'.format(Extra), rots[0], rots[1]*-1, rots[2])
        cmds.makeIdentity('{}'.format(Extra), a=1, t=0, r=1, s=0, n=0, pn=1)
        cmds.parent(childs, '{}{}'.format(ikLegCtrl, oreint))
        cmds.delete(grp)
        #极向量控制器目标约束
        if oreint == '_L':
            poleAim = cmds.aimConstraint('{}{}'.format(ikLegCtrl, oreint), '{}{}'.format(aimCons, oreint), wut='objectrotation', 
                                            aim=(-1, 0, 0), u=(0,0,1), wu=(0,0,1),wuo='{}{}'.format(aimUpObj, oreint), mo=0)[0]
        else:
            poleAim = cmds.aimConstraint('{}{}'.format(ikLegCtrl, oreint), '{}{}'.format(aimCons, oreint), wut='objectrotation', 
                                            aim=(1, 0, 0), u=(0,0,1), wu=(0,0,1),wuo='{}{}'.format(aimUpObj, oreint), mo=0)[0]
        cmds.connectAttr('{}{}.swivel'.format(ikLegCtrl, oreint), '{}.offsetX'.format(poleAim), f=1)

    pointCons = cmds.pointConstraint('{}_R'.format(ikLegCtrl), '{}_L'.format(ikLegCtrl), rootBt, skip='y', mo=0)[0]
    orientCons = cmds.orientConstraint('{}_R'.format(ikLegCtrl), '{}_L'.format(ikLegCtrl), rootBt, skip=['x', 'z'], mo=0)[0]
    cmds.connectAttr('CenterBtwLegsNodeStateCondition.outColorR', '{}.nodeState'.format(pointCons), f=1)
    cmds.connectAttr('CenterBtwLegsNodeStateCondition.outColorR', '{}.nodeState'.format(orientCons), f=1)
    for side in 'L', 'R':
        cmds.delete(cmds.parentConstraint('IKLeg_{}'.format(side), 'IKFKAlignedOffsetLeg_{}'.format(side), mo=0))
    cmds.select(cl=1)

def _addMaster():       #添加master控制器
    main = 'Main'
    radius = _getBoundBox(main)/2.0
    up = cmds.listRelatives(main, p=1)[0]
    master1 = cmds.circle(nr=(0,1,0), r=radius*1.5, n='Master1', ch=0)[0]
    master2 = cmds.circle(nr=(0,1,0), r=radius*1.2, n='Master2', ch=0)[0]
    for each in master1,master2:
        shape = cmds.listRelatives(each, s=1)[0]
        cmds.setAttr('{}.lineWidth'.format(shape), 2)
        cmds.setAttr('{}.overrideEnabled'.format(shape), 1)
        if each == "Master1":
            cmds.setAttr('{}.overrideColor'.format(shape), 17)
        else:
            cmds.setAttr('{}.overrideColor'.format(shape), 20)
    cmds.parent(master1, up)
    cmds.parent(master2, master1)
    cmds.parent(main, master2)
    md1 = cmds.createNode('multiplyDivide', n='MainScaleMultiplyDivide1')
    md2 = cmds.createNode('multiplyDivide', n='MainScaleMultiplyDivide2')
    cmds.connectAttr('{}.scale'.format(main), '{}.input1'.format(md1), f=1)
    cmds.connectAttr('{}.scale'.format(master2), '{}.input2'.format(md1), f=1)        
    cmds.connectAttr('{}.output'.format(md1), '{}.input1'.format(md2), f=1)
    cmds.connectAttr('{}.scale'.format(master1), '{}.input2'.format(md2), f=1)
    cmds.connectAttr('{}.output'.format(md2), 'MainScaleMultiplyDivide.input1', f=1)

def connFacial_vis():    #添加表情面板控制属性
    main='Main'
    facialCtrl = 'GRP_faceGUI'
    cmds.addAttr(main, ln='facial', at='bool', dv=1.0)
    cmds.setAttr('{}.facial'.format(main), e=1, channelBox =1)
    cmds.connectAttr('{}.facial'.format(main), '{}.v'.format(facialCtrl), f=1)

def _gobackCtrl(): #回退adv控制器
    fkCtrl = _dynastyData()["FKControl"]
    for ctrl in fkCtrl:
        shape = cmds.listRelatives(ctrl, s=1)[0]
        color = cmds.getAttr('{}.overrideColor'.format(shape))
        lineWidth = cmds.getAttr('%s.lineWidth'%shape)
        scale = _getBoundBox(shape)
        cmds.delete(shape)
        newCtrl = cmds.circle(c=(0,0,0), nr=(1,0,0), r=scale/2.0, d=3, ut=0, s=8, ch=0, n='{}_new'.format(ctrl))
        newShape = cmds.listRelatives(newCtrl, s=1)[0]
        cmds.rename(newShape, shape)
        cmds.parent(shape, ctrl, add=1, s=1)
        cmds.reorder(shape, f=1)
        cmds.delete(newCtrl) 
        cmds.setAttr('{}.lineWidth'.format(shape), lineWidth)
        cmds.setAttr('{}.overrideEnabled'.format(shape), 1)
        cmds.setAttr('{}.overrideColor'.format(shape), color)
        print(scale)

        #cmds.setAttr('%s.lineWidth'%newShape, lineWidth)
        #cmds.setAttr('{}.overrideEnabled'.format(newShape), 1)
        #cmds.setAttr('{}.overrideColor'.format(newShape), color-1)
        #           
        #rotPivot = cmds.xform(ctrl, q=1, os=1, rp=1)        #获取旋转轴心数值
        #curveCV = cmds.getAttr('{}.cv[*]'.format(ctrl))     #获取曲线点信息
        ##scale = float('{:2f}'.format(abs(ctrlBB[1]) + abs(ctrlBB[4])))
        #for i in range(len(curveCV)):
        #    newCV = self._scaleCurve(self._scaleCurve(curveCV[i], rotPivot, 1), rotPivot, scale)
        #    cmds.xform('{}.cv[{}]'.format(ctrl, i), os=1, t=(newCV[0], newCV[1], newCV[2]))
        #cmds.select(ctrl)

def replaceWeight():        #替换权重
    meshList = cmds.ls(sl=1)
    for mesh in meshList:
        #查找主体骨骼并添加影响物
        if cmds.findDeformers(mesh):
            skin = [node  for node in cmds.findDeformers(mesh) if cmds.objectType(node) == 'skinCluster']
        cmds.skinCluster(skin, e=1, rui=1)
        infJoints = cmds.skinCluster(skin, q=1, inf=1)
        infJoint_dict = {}
        for jnt in infJoints:
            cmds.setAttr('{}.liw'.format(jnt), 1)
            if 'prefix' in jnt:
                addJnt = jnt.replace('prefix_', '')
                if cmds.objExists(addJnt):
                    infJoint_dict[jnt]=addJnt
        addJnt_list = [value for value in infJoint_dict.values()]
        cmds.skinCluster(skin, e=1, lw=1, wt=0, ai=addJnt_list)
        #替换权重
        vtx_list = cmds.ls('{}.vtx[*]'.format(mesh))
        for key in infJoint_dict.keys():
            useJnt = infJoint_dict[key]
            cmds.setAttr('{}.liw'.format(useJnt), 0)
            cmds.skinPercent(skin[0], vtx_list[0], tv=(key, 0))
            cmds.setAttr('{}.liw'.format(useJnt), 1)
            
        cmds.skinCluster(skin, e=1, rui=1)
        print(u"// Result: {}---替换权重成功//".format(mesh))

def _otherRig(asset):     #道具绑定
    mesh = cmds.ls(sl=1)
    radio = _getBoundBox(mesh[0])
    root = cmds.createNode('joint', n='{}_root'.format(asset))
    cmds.setAttr('{}.rotateX'.format(root), -90)
    cmds.makeIdentity(root, a=1, t=1, r=1, s=1, n=0, pn=1)
    main = cmds.circle(nr=(0, 1, 0), r=radio, ch=0, n='main')
    master = cmds.circle(nr=(0, 1, 0), r=radio*1.2, ch=0, n='master')
    color = 12
    for ctrl in master,main:
        shape = cmds.listRelatives(ctrl, s=1)
        cmds.setAttr('{}.overrideEnabled'.format(shape[0]), 1)
        cmds.setAttr('{}.overrideColor'.format(shape[0]), color)
        cmds.setAttr('{}.lineWidth'.format(shape[0]), 2)
        color += 13
    cmds.parent(main, master)
    sdk = cmds.group(master, n='{}_sdk'.format(master[0]))
    zero = cmds.group(sdk, n='{}_zero'.format(master[0]))
    Grp = cmds.group(zero, n='Group')
    pc = cmds.parentConstraint(main, root, mo=1)
    sc = cmds.scaleConstraint(main, root, mo=1)
    cmds.group(pc, sc, n='constraint_grp', p=Grp)

def addRootMotion():     #添加rootMotion
    points = [(0.0, 0.0, 4.0), (2.0, 0.0, 1.0), (1.0, 0.0, 1.0), (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0), (-1.0, 0.0, 1.0), (-2.0, 0.0, 1.0), (0.0, 0.0, 4.0)]
    mainRaius = cmds.xform('Main', q=1, bb=1)
    raius = (mainRaius[3] - mainRaius[0])*0.5
    ctrl_nbs = cmds.curve(d=1, p=points)
    root_ctrl = cmds.rename(ctrl_nbs, 'root_ctrl')
    shape = cmds.listRelatives(root_ctrl, s=1)[0]
    #设置曲线及隐藏属性
    cmds.setAttr('{}.lineWidth'.format(shape), 2)
    cmds.setAttr('{}.overrideEnabled'.format(shape), 1)
    cmds.setAttr('{}.overrideColor'.format(shape), 17)
    cmds.setAttr('{}.scale'.format(root_ctrl), raius*0.15, raius*0.15, raius*0.15)
    cmds.makeIdentity(root_ctrl, apply=1)
    for attr in 'sx', 'sy', 'sz', 'v':
        cmds.setAttr('{}.{}'.format(root_ctrl, attr), l=1, k=0, cb=0)
    
    #添加属性
    cmds.addAttr(root_ctrl, ln='root', at='enum', en='fight:art:')
    cmds.setAttr('{}.root'.format(root_ctrl), e=1, k=1)
    cmds.setAttr('{}.root'.format(root_ctrl), 1)
    cmds.addAttr(root_ctrl, ln='root_Rotate', at='double', dv=0)
    cmds.setAttr('{}.root_Rotate'.format(root_ctrl), e=1, k=1)
    cmds.addAttr(root_ctrl, ln='RootX', nn='Side', at='double', min=0, max=10, dv=10)
    cmds.setAttr('{}.RootX'.format(root_ctrl), e=1, k=1)
    cmds.addAttr(root_ctrl, ln='RootY', nn='Front', at='double', min=0, max=10, dv=10)
    cmds.setAttr('{}.RootY'.format(root_ctrl), e=1, k=1)
    cmds.addAttr(root_ctrl, ln='RootZ', nn='Jump', at='double', min=0, max=10, dv=10)
    cmds.setAttr('{}.RootZ'.format(root_ctrl), e=1, k=1)
    #设置组及匹配方向
    motion_grp = cmds.group(em=1, n='rootMotion_grp')
    SDK_grp = cmds.group(motion_grp, n='rootSDK_grp')
    grp = cmds.group(SDK_grp, n='{}_grp'.format(root_ctrl))
    motionX_grp = cmds.group(em=1, n='rootMotionX_grp', p=SDK_grp)
    motionY_grp = cmds.group(em=1, n='rootMotionY_grp', p=SDK_grp)
    motionZ_grp = cmds.group(em=1, n='rootMotionZ_grp', p=SDK_grp)
    cmds.parent(root_ctrl, motion_grp)
    cmds.setAttr('{}.rotateX'.format(SDK_grp), -90)
    cmds.setAttr('{}.rotateX'.format(root_ctrl), 90)
    cmds.makeIdentity(root_ctrl, a=1, r=1, n=0, pn=1)

    #设置root组连接
    MainFollow_grp = cmds.group(em=1, n='Main_unfollow_grp')
    pt_cons = cmds.pointConstraint(root_ctrl, 'root', mo=1)
    ot_cons = cmds.orientConstraint(root_ctrl, 'root', mo=1, sk=['x', 'y'])
    cmds.parent(pt_cons, ot_cons, 'constraint_grp')

    grp_cons = cmds.parentConstraint('Main', MainFollow_grp, grp, mo=1)[0]
    root_rev = cmds.createNode('reverse', n='rootMotion_rev')
    cmds.connectAttr('{}.root'.format(root_ctrl), '{}.inputX'.format(root_rev), f=1)
    cmds.connectAttr('{}.outputX'.format(root_rev), '{}.MainW0'.format(grp_cons), f=1)
    cmds.connectAttr('{}.root'.format(root_ctrl), '{}.Main_unfollow_grpW1'.format(grp_cons), f=1)

    #设置SDK组连接
    RootFollow_grp = cmds.group(em=1, n='Root_unfollow_grp')
    RootLoc = cmds.spaceLocator(p=(0, 0, 0), n='RootCorrection_loc')
    RootLoc_ptCons = cmds.pointConstraint('Root_M', RootLoc, mo=1)[0]
    RootFollow_cons = cmds.pointConstraint(RootLoc, RootFollow_grp, SDK_grp, mo=1)[0]
    rootSDK_rev = cmds.createNode('reverse', n='rootSDK_rev')
    cmds.connectAttr('{}.root'.format(root_ctrl), '{}.inputX'.format(rootSDK_rev), f=1)
    cmds.connectAttr('{}.outputX'.format(rootSDK_rev), '{}.RootCorrection_locW0'.format(RootFollow_cons), f=1)
    cmds.connectAttr('{}.root'.format(root_ctrl), '{}.Root_unfollow_grpW1'.format(RootFollow_cons), f=1)
    cmds.connectAttr('{}.root_Rotate'.format(root_ctrl), '{}.rotateY'.format(SDK_grp), f=1)

    #设置rootMotion 节点连接
    motion_MD = cmds.createNode('multiplyDivide', n='rootMotion_MD')
    #motion_rve = cmds.createNode('reverse1', n='rootMotion_rve')
    motion_PMA = cmds.createNode('plusMinusAverage', n='rootMotion_PMA')
    cmds.setAttr('{}.operation'.format(motion_MD), 2)
    cmds.setAttr('{}.input2X'.format(motion_MD), 10)
    cmds.setAttr('{}.input2Y'.format(motion_MD), 10)
    cmds.setAttr('{}.input2Z'.format(motion_MD), 10)
    cmds.setAttr('{}.operation'.format(motion_PMA), 2)
    cmds.setAttr('{}.input3D[0].input3Dx'.format(motion_PMA), 1)
    cmds.setAttr('{}.input3D[0].input3Dy'.format(motion_PMA), 1)
    cmds.setAttr('{}.input3D[0].input3Dz'.format(motion_PMA), 1)
    cmds.connectAttr('{}.RootX'.format(root_ctrl), '{}.input1X'.format(motion_MD), f=1)
    cmds.connectAttr('{}.RootY'.format(root_ctrl), '{}.input1Y'.format(motion_MD), f=1)
    cmds.connectAttr('{}.RootZ'.format(root_ctrl), '{}.input1Z'.format(motion_MD), f=1)
    cmds.connectAttr('{}.outputX'.format(motion_MD), '{}.input3D[1].input3Dx'.format(motion_PMA), f=1)
    cmds.connectAttr('{}.outputY'.format(motion_MD), '{}.input3D[1].input3Dy'.format(motion_PMA), f=1)
    cmds.connectAttr('{}.outputZ'.format(motion_MD), '{}.input3D[1].input3Dz'.format(motion_PMA), f=1)

    rootCtrl_PMA = cmds.createNode('plusMinusAverage', n='rootMotionXYZ_PMA')
    rootCtrl_MD = cmds.createNode('multiplyDivide', n='rootMotionXYZ_MD')
    cmds.setAttr('{}.operation'.format(rootCtrl_PMA), 2)
    cmds.setAttr('{}.input1D[1]'.format(rootCtrl_PMA), 1)
    cmds.setAttr('{}.operation'.format(rootCtrl_MD), 1)
    cmds.connectAttr('{}.root'.format(root_ctrl), '{}.input1D[2]'.format(rootCtrl_PMA), f=1)
    for axis in 'X', 'Y', 'Z':
        cmds.connectAttr('{}.output1D'.format(rootCtrl_PMA), '{}.input1{}'.format(rootCtrl_MD, axis), f=1)
        cmds.connectAttr('rootMotion{}_grp.translate{}'.format(axis, axis), '{}.input2{}'.format(rootCtrl_MD, axis), f=1)
        cmds.connectAttr('{}.output{}'.format(rootCtrl_MD, axis), '{}.translate{}'.format(motion_grp, axis), f=1)
        
    #motionX连接
    motionX_cons = cmds.pointConstraint(RootLoc, RootFollow_grp, motionX_grp, mo=1, sk=['y', 'z'])[0]
    cmds.connectAttr('{}.output3Dx'.format(motion_PMA), '{}.{}W1'.format(motionX_cons, RootFollow_grp), f=1)
    cmds.connectAttr('{}.outputX'.format(motion_MD), '{}.{}W0'.format(motionX_cons, RootLoc[0]), f=1)
    #motionY连接
    motionY_cons = cmds.pointConstraint(RootLoc, RootFollow_grp, motionY_grp, mo=1, sk=['x', 'z'])[0]
    cmds.connectAttr('{}.output3Dy'.format(motion_PMA), '{}.{}W1'.format(motionY_cons, RootFollow_grp), f=1)
    cmds.connectAttr('{}.outputY'.format(motion_MD), '{}.{}W0'.format(motionY_cons, RootLoc[0]), f=1)
    #motionZ连接
    motionZ_cons = cmds.pointConstraint(RootLoc, RootFollow_grp, motionZ_grp, mo=1, sk=['x', 'y'])[0]
    cmds.connectAttr('{}.output3Dz'.format(motion_PMA), '{}.{}W1'.format(motionZ_cons, RootFollow_grp), f=1)
    cmds.connectAttr('{}.outputZ'.format(motion_MD), '{}.{}W0'.format(motionZ_cons, RootLoc[0]), f=1)
    #设置pelvis与motion的偏移
    motion_offset = cmds.getAttr('{}.offsetZ'.format(RootLoc_ptCons))
    print(motion_offset)
    motion_cd = cmds.createNode('condition', n='rootMotion_ct')
    cmds.setAttr('{}.operation'.format(motion_cd), 0)
    cmds.setAttr('{}.colorIfFalseR'.format(motion_cd), motion_offset)
    cmds.connectAttr('{}.root'.format(root_ctrl), '{}.firstTerm'.format(motion_cd), f=1)
    cmds.connectAttr('{}.outColorR'.format(motion_cd), '{}.offsetZ'.format(RootLoc_ptCons), f=1)

    #整理大纲
    cmds.parent(grp, 'Main')
    rootMotion_grp = cmds.group(em=1, n='root_motion_grp')
    cmds.setAttr('{}.v'.format(rootMotion_grp), 0)
    cmds.parent(RootLoc, MainFollow_grp, RootFollow_grp, rootMotion_grp)
    if cmds.objExists('other'):
        cmds.parent(rootMotion_grp, 'other')
    else:
        cmds.group(em=1, n='other')
        cmds.parent(rootMotion_grp, 'other')

def _clearSkeleton():       #移出骨骼链中非骨骼物体
    childs = cmds.ls(sl=1, dag=1)
    for item in childs:
        if cmds.objectType(item) != 'joint':
            cmds.parent(item, w=1)

def checkInfluence():       #检查模型蒙皮骨骼
    rootList = cmds.ls('root', dag=1)
    meshs = cmds.ls(sl=1)
    illegalMesh = []
    for mesh in meshs:
        if cmds.findDeformers(mesh):
            skin = [node  for node in cmds.findDeformers(mesh) if cmds.objectType(node) == 'skinCluster']
        jnts = cmds.skinCluster(skin, q=1, inf=1)
        for jnt in jnts:
            if jnt not in rootList:
                if mesh not in illegalMesh:
                    illegalMesh.append(mesh)
    cmds.select(illegalMesh)

def getBoneMatrix():        #获取主体骨骼矩阵数据
    outBone = []
    main = _dynastyData()['mainJnt_locInfo']
    for value in main.values():
        if value[0] not in outBone:
            outBone.append(value[0])
    modify = _dynastyData()['modify_locInfo']
    for value in modify.values():
        if value[0] not in outBone:
            outBone.append(value[0])
    ik = _dynastyData()['ikJoint']
    for value in ik.values():
        if value[0] not in outBone:
            outBone.append(value[0])
    for bone in outBone:
        if cmds.objExists(bone):   
            matrix = cmds.xform(bone, q=1, m=1, os=1)
            newList = []
            for mx in matrix:
                m = round(mx, 4)
                newList.append(m)
            print('"{}":{},'.format(bone, newList))

    #print(outBone)

def getCharacter():
	characterName_list = []
	characterMenu_list = cmds.optionMenuGrp('hikCharacterList', q=1, ils=1)
	for item in characterMenu_list:
		character_name = cmds.menuItem(item, q=1, label=1)
		if character_name != 'None':
			characterName_list.append(character_name)
	return characterName_list

def getTarget_rotate():     # 获取对应骨骼以及旋转数值，针对生成主体骨骼前置操作
    jntList = cmds.ls(sl=1, dag=1)
    cnntDict = {}
    for jnt in jntList:    
        cnnts = cmds.listConnections(jnt, t='parentConstraint') or []
        if cnnts:
            pact = list(set(cnnts))
            tarObj = cmds.parentConstraint(pact, q=1, tl=1)[0]        
            loc = cmds.spaceLocator()[0]
            grp = cmds.group(loc)
            cmds.delete(cmds.parentConstraint(tarObj, grp, mo=0))
            cmds.delete(cmds.orientConstraint(jnt, loc, mo=0))
            rotate = cmds.getAttr('{}.rotate'.format(loc))[0]
            rotate = [float(f'{item:.2f}') for item in rotate]
            ro_tuple = (rotate[0], rotate[1], rotate[2])
            parentObj = cmds.listRelatives(jnt, p=1)[0] 
            cnntDict[tarObj] = [jnt, parentObj, ro_tuple]
            cmds.delete(grp)
    print(cnntDict)
