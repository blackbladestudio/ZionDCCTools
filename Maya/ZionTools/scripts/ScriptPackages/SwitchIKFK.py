# -*- coding: utf-8 -*-
import maya.cmds as cmds
import maya.mel as mel


def win():
    if cmds.window('SwitchIKFK_Win', ex=1):
        cmds.deleteUI('SwitchIKFK_Win', wnd=1)
    cmds.window('SwitchIKFK_Win', t='IKFK无缝切换', wh=(335, 90), rtf=1, s=0)
    cmds.columnLayout(adj=1)
    cmds.rowColumnLayout(nc=2, cw=[(1, 150), (2, 100)], cs=[(1, 50), (2, 10)], rs=[(1, 10), (2, 10)], ro=[(1, 'top', 10)])
    cmds.radioCollection('switch_rcn')
    cmds.radioButton('simply_rdn', label=u'单帧切换', sl=1, onc=lambda *args:switchVis('simply'))
    cmds.radioButton('bake_rdn', label=u'烘焙切换', onc=lambda *args:switchVis('bake'))
    cmds.setParent('..') 
    cmds.separator( style='single' )   
    cmds.rowColumnLayout('timeRange_rcLayout',nc=3, cw=[(1, 80), (2, 100), (2,100)], cs=[(1, 20), (2, 5), (3, 20)], rs=[(1, 10), (2, 10)], ro=[(1, 'top', 10)], en=0)
    cmds.text(l=u'时间范围:')
    cmds.radioCollection('timeRange_rdn')
    cmds.radioButton('time_rdn', label=u'时间滑块', sl=1, onc=lambda *args:timeRange('time'))
    cmds.radioButton('start_rdn', label=u'开始/结束', onc=lambda *args:timeRange('input'))
    cmds.setParent('..')
    cmds.rowColumnLayout('frameRange_rcLayout',nc=3, cw=[(1, 80), (2, 100), (2,100)], cs=[(1, 20), (2, 5), (3, 20)], rs=[(1, 10), (2, 10)], ro=[(1, 'top', 10)], en=0)
    cmds.text('start_test', l='起始帧:', en=0)
    cmds.textField('start_textFld', tx='', en=0)
    cmds.text(l='')
    cmds.text('end_test', l='结束帧:', en=0)
    cmds.textField('end_textFld', tx='', en=0)
    cmds.setParent('..')
    cmds.rowColumnLayout(nc=1, ro=[(1, 'top', 10)], adj=1)
    cmds.button(l=u'执行IKFK切换', c=lambda *args:keyFrame())
    cmds.setParent('..')
    cmds.showWindow()

def switchVis(mod):
    if mod == 'simply':
        cmds.rowColumnLayout('timeRange_rcLayout', e=1, en=0)
        cmds.rowColumnLayout('frameRange_rcLayout', e=1, en=0)
    else:
        cmds.rowColumnLayout('timeRange_rcLayout', e=1, en=1)        
        cmds.rowColumnLayout('frameRange_rcLayout', e=1, en=1)
        sel = cmds.radioButton('start_rdn', q=1, sl=1)
        if sel:
            cmds.text('start_test', e=1, en=1)
            cmds.text('end_test', e=1, en=1)
            cmds.textField('start_textFld', e=1, en=1)
            cmds.textField('end_textFld', e=1, en=1)
        else:
            cmds.text('start_test', e=1, en=0)
            cmds.text('end_test', e=1, en=0)
            cmds.textField('start_textFld', e=1, en=0)
            cmds.textField('end_textFld', e=1, en=0)

def timeRange(mod):
    if mod == 'time':
        cmds.rowColumnLayout('frameRange_rcLayout', e=1, en=0)
    else:
        cmds.rowColumnLayout('frameRange_rcLayout', e=1, en=1)
        cmds.text('start_test', e=1, en=1)
        cmds.text('end_test', e=1, en=1)
        cmds.textField('start_textFld', e=1, en=1)
        cmds.textField('end_textFld', e=1, en=1)

def partsInfo(ctrl):    #获取选择控制器的空间名、方向、部位名称、IKFK
    limbsCtrl_dict = {'Arm':['IKArm', 'PoleArm', 'FKShoulder', 'FKElbow', 'FKWrist', 'FKIKArm'],
                  'Leg':['IKLeg', 'PoleLeg', 'FKHip', 'FKKnee', 'FKAnkle', 'FKToes', 'FKIKLeg']}
    side = ''
    part = ''
    nameSpace = ''
    if ':' in ctrl:
        count = ctrl.count(':', 0, len(ctrl))
        if count == 1:
            splitName = ctrl.split(':')
            nameSpace = splitName[0]
        else:
            splitName = ctrl.split(':')
            nameSpace = ':'.join(splitName[:-1])
    if '_L' in ctrl:
        side = '_L'
    if '_R' in ctrl:
        side = '_R'    
    for key,value in limbsCtrl_dict.items():
        for item in value:
            if item in ctrl:
                part = key
                break
    print(nameSpace, part, side)
    return nameSpace, part, side

def getAttrOPM(objAttr):      #获取精准数值
        obj,attr = objAttr.split('.')
        value = cmds.getAttr(objAttr)
        if cmds.objExists('{}.offsetParentMatrix'.format(obj)):
            decompose_node = cmds.createNode("decomposeMatrix")
            cmds.connectAttr(f"{obj}.offsetParentMatrix", f"{decompose_node}.inputMatrix")
            if attr == 'tx':
                opmValue = cmds.getAttr(f"{decompose_node}.outputTranslateX")
            cmds.delete(decompose_node)
            if abs(opmValue) > abs(value):
                return opmValue
        return value

def getToesJoint(nameSpace, endJoint):
    childJoints = cmds.listRelatives('{}:{}'.format(nameSpace, endJoint), typ='joint', ad=1)
    for child in childJoints:
        if cmds.getAttr('{}.drawLabel'.format(child)) or []:
            label = cmds.getAttr('{}.otherType'.format(child))
            if label == 'Toes':
                return 'Toes'
            
def checkLocked(ctrlAttr):      #返回控制器属性是否被锁定
    trans_list = ['translateX', 'translateY', 'translateZ']
    rotate_list = ['rotateX', 'rotateY', 'rotateZ']
    locked = []
    attr_list = cmds.listAttr(ctrlAttr, locked=1)
    if attr_list:
        for item in attr_list:
            if item in trans_list:
                if 'rotate' not in locked:
                    locked.append('rotate')
            elif item in rotate_list:
                if 'translate' not in locked:
                    locked.append('translate')  
        return locked
    else:
        return None

def ikfk_Switch(selParts):       #IKFK切换
    keyFrame_ctrl = []
    nameSpace, part, side = partsInfo(selParts)   #nameSpace 空间命名, part 部位, side 左右,
    fkikCtrl = '{}:FKIK{}{}'.format(nameSpace, part, side)
    keyFrame_ctrl.append(fkikCtrl)
    #整理FKIKBlend
    blend = cmds.getAttr('{}.FKIKBlend'.format(fkikCtrl))
    ikfk = ''
    if blend > 5:        
        ikfk = 'IK'
    else:
        ikfk = 'FK'
    startJoint  =  cmds.getAttr('{}.startJoint'.format(fkikCtrl))
    middleJoint  = cmds.getAttr('{}.middleJoint'.format(fkikCtrl))
    endJoint  = cmds.getAttr('{}.endJoint'.format(fkikCtrl))
    toesJoint = getToesJoint(nameSpace, endJoint)
    charSize = '{}:Main.height'.format(nameSpace)
    delGrp = cmds.group(em=1, n='delete_grp')
   
    if ikfk == 'FK': 
        #ik控制器与对齐组匹配旋转顺序，并约束到对齐组位置
        order = cmds.xform('{}:IK{}{}'.format(nameSpace, part, side), q=1, roo=1)
        cmds.xform('{}:AlignIKTo{}{}'.format(nameSpace, endJoint, side), p=1, roo=order)
        parent_cons = cmds.parentConstraint('{}:AlignIKTo{}{}'.format(nameSpace, endJoint, side), '{}:IK{}{}'.format(nameSpace, part, side), mo=0)
        keyFrame_ctrl.append('{}:IK{}{}'.format(nameSpace, part, side))
        #通过矩阵获取精准长度
        upLimbs_Lenght = getAttrOPM('{}:{}.tx'.format(nameSpace, middleJoint))
        lowLimbs_Lenght = getAttrOPM('{}:{}.tx'.format(nameSpace, endJoint))
        #通过辅助定位器确定极向量控制器的位置
        tempLoc01 = cmds.spaceLocator()
        tempPaCons = cmds.pointConstraint('{}:FKX{}{}'.format(nameSpace, startJoint, side), '{}:FKX{}{}'.format(nameSpace, endJoint, side), tempLoc01[0], mo=0)
        tempConsAttr = cmds.listAttr(tempPaCons, ud=1)
        cmds.setAttr('{}.{}'.format(tempPaCons[0], tempConsAttr[0]), abs(lowLimbs_Lenght))       #反向赋值将locator定位至中间
        cmds.setAttr('{}.{}'.format(tempPaCons[0], tempConsAttr[1]), abs(upLimbs_Lenght))
        tempAimCons = cmds.aimConstraint('{}:FKX{}{}'.format(nameSpace, middleJoint, side), tempLoc01, aim=(1, 0, 0), mo=0)
        tempLoc02 = cmds.spaceLocator()
        cmds.parent(tempLoc02, tempLoc01)
        for attr in 'translate', 'rotate':
            cmds.setAttr('{}.{}'.format(tempLoc02[0], attr), 0, 0, 0)        
        disNode = cmds.distanceDimension(sp=(1, 2, 3), ep=(4, 5, 6))    #创建距离节点，获取中间关节到tempLoc01之间的距离
        dis_Locator01 = cmds.listConnections('{}.startPoint'.format(disNode), d=1)
        dis_Locator02 = cmds.listConnections('{}.endPoint'.format(disNode), d=1)
        cmds.parentConstraint(tempLoc01, dis_Locator01, mo=0)
        cmds.parentConstraint('{}:FKX{}{}'.format(nameSpace, middleJoint, side), dis_Locator02, mo=0)
        multiplyDivide_node = cmds.createNode('multiplyDivide')     #创建乘除节点，获得与adv同步的空间比例
        cmds.setAttr('{}.operation'.format(multiplyDivide_node), 2)
        cmds.setAttr('{}.input2X'.format(multiplyDivide_node), 3.333)       
        cmds.connectAttr(charSize, '{}.input1X'.format(multiplyDivide_node), f=1)        
        plusMuis_node = cmds.createNode('plusMinusAverage')
        cmds.setAttr('{}.operation'.format(plusMuis_node, 1))
        cmds.connectAttr('{}.distance'.format(disNode), '{}.input1D[0]'.format(plusMuis_node), f=1)
        cmds.connectAttr('{}.outputX'.format(multiplyDivide_node), '{}.input1D[1]'.format(plusMuis_node), f=1)
        cmds.connectAttr('{}.output1D'.format(plusMuis_node), '{}.translateX'.format(tempLoc02[0]), f=1)
        point_cons = cmds.pointConstraint(tempLoc02, '{}:Pole{}{}'.format(nameSpace, part, side), mo=0)
        keyFrame_ctrl.append('{}:Pole{}{}'.format(nameSpace, part, side))
        #判断当前选择的控制器是否是腿部，是则切换Toes数据
        if toesJoint and cmds.objExists('{}:{}'.format(nameSpace, toesJoint)):
            if cmds.objExists('{}:IK{}{}.roll'.format(nameSpace, part, side)):
                cmds.setAttr('{}:IK{}{}.roll'.format(nameSpace, part, side), 0)
                cmds.setAttr('{}:Roll{}{}.translate'.format(nameSpace, toesJoint, side), 0, 0, 0)
                cmds.setAttr('{}:Roll{}{}.rotate'.format(nameSpace, toesJoint, side), 0, 0, 0)
            print(toesJoint)
            paCons = cmds.parentConstraint('{}:AlignIKTo{}{}'.format(nameSpace, toesJoint, side), '{}:IK{}{}'.format(nameSpace, toesJoint, side), mo=0)
            cmds.parent(paCons, delGrp)
            #tempFloat = cmds.xform('{}:AlignIKTo{}{}'.format(nameSpace, toesJoint, side), ws=1, q=1, ro=1)
            #cmds.xform('{}:IK{}{}'.format(nameSpace, toesJoint, side), ws=1, ro=tempFloat)
            keyFrame_ctrl.append('{}:IK{}{}'.format(nameSpace, toesJoint, side))
        cmds.setAttr('{}.FKIKBlend'.format(fkikCtrl), 10) 
        cmds.parent(parent_cons, point_cons, tempAimCons, tempLoc01, dis_Locator01, dis_Locator02, delGrp)
    if ikfk == 'IK':
        cons01 = cmds.orientConstraint('{}:IKX2{}{}'.format(nameSpace, startJoint, side), '{}:FK{}{}'.format(nameSpace, startJoint, side), mo=0)
        cons02 = cmds.orientConstraint('{}:IKX2{}{}'.format(nameSpace, middleJoint, side), '{}:FK{}{}'.format(nameSpace, middleJoint, side), mo=0)
        cons03 = cmds.orientConstraint('{}:IKX2{}{}'.format(nameSpace, endJoint, side), '{}:FK{}{}'.format(nameSpace, endJoint, side), mo=0)
        cmds.parent(cons01, cons02, cons03, delGrp)
        fkCtrl = ['{}:FK{}{}'.format(nameSpace, startJoint, side), '{}:FK{}{}'.format(nameSpace, middleJoint, side), '{}:FK{}{}'.format(nameSpace, endJoint, side)]
        for ctrl in fkCtrl:
            keyFrame_ctrl.append(ctrl)
        #判断当前选择的控制器是否是腿部，是则切换Toes数据
        if toesJoint and cmds.objExists('{}:{}'.format(nameSpace, toesJoint)):
            cons04 = cmds.orientConstraint('{}:IKX2{}{}'.format(nameSpace, toesJoint, side), '{}:FK{}{}'.format(nameSpace, toesJoint, side), mo=0)
            cmds.parent(cons04, delGrp)
            keyFrame_ctrl.append('{}:FK{}{}'.format(nameSpace, toesJoint, side))
        cmds.setAttr('{}.FKIKBlend'.format(fkikCtrl), 0) 
    
    return keyFrame_ctrl, delGrp

def keyFrame():
    selPart = cmds.ls(sl=1)
    if not selPart:
        cmds.error(u'请选择任一四肢控制器')
    if len(selPart) > 1:
        cmds.error(u'请选择任一四肢控制器')    
    limbsCtrl, delGrp = ikfk_Switch(selPart[0])
    switchType = cmds.radioCollection('switch_rcn', q=1, sl=1)
    #单帧切换
    if switchType == 'simply_rdn':
        #判断控制器是否有k帧， 有则k帧。没有则跳过
        for ctrl in limbsCtrl:
            setAttrs = cmds.listAttr(ctrl, k=1, settable=1) or []
            for attr in setAttrs:
                keyAttr = cmds.keyframe('{}.{}'.format(ctrl, attr), q=1, kc=1)
                if keyAttr:
                    cmds.setKeyframe(limbsCtrl)
                    continue
                else:
                    pass
    #烘焙切换
    if switchType == 'bake_rdn':
        frameType = cmds.radioCollection('timeRange_rdn', q=1, sl=1)
        timeRange = []
        if frameType == 'time_rdn':
            #检查当前时间滑块有无选择范围
            timeSlider = mel.eval('$tmpVar=$gPlayBackSlider')
            timeRangeA = cmds.timeControl(timeSlider, q=True, ra=True)             
            if timeRangeA[1] - timeRangeA[0] > 1:                       #获取选择范围
                timeRange = [int(timeRangeA[0]), int(timeRangeA[1]-1)]
            else:                                                       #获取当前时间滑块范围             
                startTime = cmds.playbackOptions(q=1, min=1)
                endTime = cmds.playbackOptions(q=1, max=1)
                timeRange = [int(startTime), int(endTime)]
        else:                                                           #获取开始帧、结束帧
            startTime = cmds.textField('start_textFld', q=1, tx=1)
            endTime = cmds.textField('end_textFld', q=1, tx=1)
            timeRange = [int(startTime), int(endTime)]
        fkikBlend = cmds.getAttr('{}.FKIKBlend'.format(limbsCtrl[0]))
        for i in range(timeRange[0], timeRange[1]+1):
            cmds.currentTime(i)
            cmds.setAttr('{}.FKIKBlend'.format(limbsCtrl[0]), fkikBlend)
            cmds.setKeyframe('{}.FKIKBlend'.format(limbsCtrl[0]))
        cmds.bakeResults(limbsCtrl, t=(timeRange[0], timeRange[1]), sm=1, sb=1, osr=1, dic=1, pok=1)
    cmds.delete(delGrp)
    cmds.select(limbsCtrl[1])

if "__name__" == "__main__":
    win() 
        
    
