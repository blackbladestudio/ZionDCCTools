# -*- coding: utf-8 -*-
import maya.cmds as cmds
import maya.mel as mel

def win():
    winName = 'sliderJoints_win'
    if cmds.window(winName, ex=1):
        cmds.deleteUI(winName, wnd=1)
    if cmds.windowPref(winName, ex=1):
        cmds.windowPref(winName, r=1)
    cmds.window(winName, t=u'创建修型骨骼', w=200, s=0, tlb=1, bgc=(0.032, 0.138, 0.195))
    cmds.columnLayout(mar=5, rs=10, adj=1)
    cmds.rowColumnLayout(nc=4, cw=[(1, 50), (2, 50), (3, 50), (4, 50)], cs=[(1, 5), (2, 5), (3, 5), (4, 5)])
    cmds.text(l=u'轴  向:')
    cmds.radioCollection('axesSelect_rc')
    cmds.radioButton('axesX_rbt', label=u'X', sl=1)
    cmds.radioButton('axesY_rbt', label=u'Y')
    cmds.radioButton('axesZ_rbt', label=u'Z')
    cmds.setParent('..')
    #cmds.columnLayout()
    cmds.rowColumnLayout(nc=2, cw=[(1, 50), (2, 150)], cs=[(1, 5), (2, 5)], rs=[(1, 5)])
    cmds.text(l=u'偏移值:')
    cmds.intSliderGrp('offsetValue_isg', f=1, min=1, max=100, value=3, cw=[(1, 50), (2, 100)])
    cmds.text(l=u'驱动值:')
    cmds.intSliderGrp('driverValue_isg', f=1, min=1, max=100, value=5, cw=[(1, 50), (2, 100)])
    cmds.setParent('..')
    cmds.button(l=u'创建修型骨骼', bgc=(0.057, 0.247, 0.349), c=lambda *args:sortScence())
    cmds.setParent('..')
    cmds.showWindow(winName)

# 创建控制器
def create_ctrl(sel):
    ctrl_name = sel + "_ctrl"
    ctrl_crv = mel.eval(
        "curve -d 1 -p -0.5 0.5 0.5 -p 0.5 0.5 0.5 -p 0.5 0.5 -0.5 -p -0.5 0.5 -0.5 -p -0.5 0.5 0.5 -p -0.5 -0.5 0.5 -p 0.5 -0.5 0.5 -p 0.5 0.5 0.5 -p 0.5 0.5 -0.5 -p 0.5 -0.5 -0.5 -p 0.5 -0.5 0.5 -p 0.5 -0.5 -0.5 -p -0.5 -0.5 -0.5 -p -0.5 -0.5 0.5 -p -0.5 0.5 0.5 -p -0.5 0.5 -0.5 -p -0.5 -0.5 -0.5 -k 0 -k 1 -k 2 -k 3 -k 4 -k 5 -k 6 -k 7 -k 8 -k 9 -k 10 -k 11 -k 12 -k 13 -k 14 -k 15 -k 16 ;")
    ctrl = cmds.rename(ctrl_crv, ctrl_name)
    ctrl_shape = cmds.listRelatives(ctrl, c=1)[0]
    cmds.setAttr(ctrl_shape + ".overrideEnabled", 1)
    cmds.setAttr(ctrl_shape + ".overrideColor", 21)
    #cmds.delete(cmds.parentConstraint(sel, ctrl, mo=0))
    return ctrl
#设置驱动
def createDriver(joint, about, locGrp, ctrlGrp, offsetValue, driValue):
    if not cmds.objExists('constraint_grp'):
        cmds.group(em=1, n='constraint_grp', p='other')
    jointName = '{}_{}'.format(joint, about)    
    partialRoot = cmds.createNode('joint', n='{}Partial_{}'.format(joint, about))
    print(partialRoot)
    cmds.delete(cmds.parentConstraint(jointName, partialRoot, mo=0))
    joint_parent = cmds.listRelatives(jointName, p=1)[0]
    cmds.parent(partialRoot, joint_parent)
    cmds.makeIdentity(partialRoot, apply=1)
    ctrl_grp = cmds.group(em=1, n='{}_grp'.format(partialRoot), p=ctrlGrp)
    cmds.delete(cmds.parentConstraint(partialRoot, ctrl_grp, mo=0))

    #创建修型根骨方向约束loc
    orient_loc = cmds.spaceLocator(n='{}Partial_loc_{}'.format(joint, about))[0]
    orient_loc_grp = cmds.group(orient_loc, n='{}_grp'.format(orient_loc))
    cmds.delete(cmds.parentConstraint(jointName, orient_loc_grp, mo=0))
    cmds.parentConstraint(joint_parent, orient_loc_grp, mo=1)
    point_cons = cmds.pointConstraint(jointName, partialRoot, mo=1)
    orient_cons = cmds.orientConstraint(jointName, orient_loc, partialRoot, mo=1)[0]
    cmds.setAttr('{}.interpType'.format(orient_cons), 2)
    cmds.parent(point_cons, orient_cons, 'constraint_grp')
    cmds.parent(orient_loc_grp, locGrp)

    #创建四个方向的修型骨骼并连接属性
    initial_offset_md = cmds.createNode('multiplyDivide', n='{}_initialOffset_md'.format(jointName))
    cmds.setAttr('{}.input2'.format(initial_offset_md), 0.01, 0.01, 0.01)
    cmds.connectAttr('{}.rotate'.format(partialRoot), '{}.input1'.format(initial_offset_md), f=1)
    slider_position = [(0, offsetValue, 0), (0, 0, offsetValue), (0, -offsetValue, 0), (0, 0, -offsetValue)]
    for i in range(4):
        #创建驱动骨骼
        sliderName = '{}Slider{}'.format(joint, i)
        slider_jnt = cmds.createNode('joint', n='{}_{}'.format(sliderName, about))
        cmds.delete(cmds.parentConstraint(partialRoot, slider_jnt, mo=0))
        cmds.parent(slider_jnt, partialRoot)
        cmds.makeIdentity(slider_jnt, apply=1)
        cmds.setAttr('{}.translate'.format(slider_jnt), slider_position[i][0], slider_position[i][1], slider_position[i][2])
        #创建驱动骨骼控制器
        ctrl = create_ctrl('{}_{}'.format(sliderName, about))        
        trans_offset = cmds.group(ctrl, n='{}_transOffset'.format(ctrl))
        slider_drv = cmds.group(trans_offset, n='{}_drv'.format(ctrl))
        trans_grp = cmds.group(slider_drv, n='{}_transGrp'.format(ctrl))
        orient_offset = cmds.group(trans_grp, n='{}_orientOffset'.format(ctrl)) 
        grp = cmds.group(orient_offset, n='{}_grp'.format(ctrl)) 
        cmds.setAttr('{}.translate'.format(trans_grp), slider_position[i][0], slider_position[i][1], slider_position[i][2])
        cmds.parentConstraint(partialRoot, grp, mo=0)
        parent_Cons = cmds.parentConstraint(ctrl, slider_jnt, mo=1)
        cmds.parent(parent_Cons, 'constraint_grp')
        cmds.parent(grp, ctrl_grp)

        #控制器添加属性
        cmds.addAttr(ctrl, longName="translate_offset", at="double", dv=0)
        cmds.setAttr(ctrl + ".translate_offset", keyable=1)
        cmds.addAttr(ctrl, longName="rotate_offset", at="double", dv=0)
        cmds.setAttr(ctrl + ".rotate_offset", keyable=1)
        cmds.addAttr(ctrl, longName="slider", at="double", dv=driValue)
        cmds.setAttr(ctrl + ".slider", keyable=1)

        #创建计算节点，并设置运算方式及初始值
        slider_md = cmds.createNode('multiplyDivide', n='{}_slider_md'.format(ctrl))
        proof_md = cmds.createNode('multiplyDivide', n='{}_proof_md'.format(ctrl))
        out_cd = cmds.createNode('condition', n='{}_cd'.format(ctrl))
        cmds.connectAttr('{}.output'.format(initial_offset_md), '{}.input1'.format(slider_md), f=1)
        cmds.setAttr('{}.input2'.format(proof_md), -1, -1, -1)
        cmds.setAttr('{}.operation'.format(out_cd), 3)
        
        #移动、旋转偏移属性连接        
        trans_Axes = ['X', 'Y', 'Z']
        rotate_Axes = ['X', 'Z', 'Y']
        trans_md = []
        rotate_md = []
        for n in range(len(slider_position[i])):
            value = slider_position[i][n]
            if value > 0:
                cmds.connectAttr('{}.translate_offset'.format(ctrl), '{}.translate{}'.format(trans_offset, trans_Axes[n]), f=1)
                cmds.connectAttr('{}.rotate_offset'.format(ctrl), '{}.rotate{}'.format(orient_offset, rotate_Axes[n]), f=1)
                #连接slider属性
                cmds.connectAttr('{}.slider'.format(ctrl), '{}.input2{}'.format(slider_md, rotate_Axes[n]), f=1)
                cmds.connectAttr('{}.output{}'.format(slider_md, rotate_Axes[n]), '{}.input1X'.format(proof_md), f=1)
                cmds.connectAttr('{}.output{}'.format(slider_md, rotate_Axes[n]), '{}.firstTerm'.format(out_cd), f=1)
                cmds.connectAttr('{}.output{}'.format(slider_md, rotate_Axes[n]), '{}.colorIfTrueR'.format(out_cd), f=1)
                cmds.connectAttr('{}.outputX'.format(proof_md), '{}.colorIfFalseR'.format(out_cd), f=1)
                cmds.connectAttr('{}.outColorR'.format(out_cd), '{}.translate{}'.format(slider_drv, trans_Axes[n]), f=1)
            elif value < 0:
                #创建trans_md节点
                if not trans_md:
                    trans_md = cmds.createNode('multiplyDivide', n='{}_trOffset_md'.format(ctrl))
                    cmds.setAttr('{}.input2'.format(trans_md), -1, -1, -1)
                    cmds.connectAttr('{}.translate_offset'.format(ctrl), '{}.input1X'.format(trans_md), f=1)
                    cmds.connectAttr('{}.outputX'.format(trans_md), '{}.translate{}'.format(trans_offset, trans_Axes[n]), f=1) 
                else:
                    cmds.connectAttr('{}.translate_offset'.format(ctrl), '{}.input1Y'.format(trans_md), f=1)
                    cmds.connectAttr('{}.outputY'.format(trans_md), '{}.translate{}'.format(trans_offset, trans_Axes[n]), f=1)
                #创建rotate_md节点
                if not rotate_md:
                    rotate_md = cmds.createNode('multiplyDivide', n='{}_rtOffset_md'.format(ctrl))
                    cmds.setAttr('{}.input2'.format(rotate_md), -1, -1, -1)
                    cmds.connectAttr('{}.rotate_offset'.format(ctrl), '{}.input1X'.format(rotate_md), f=1)
                    cmds.connectAttr('{}.outputX'.format(rotate_md), '{}.rotate{}'.format(orient_offset, rotate_Axes[n]), f=1) 
                else:
                    cmds.connectAttr('{}.rotate_offset'.format(ctrl), '{}.input1Y'.format(rotate_md), f=1)
                    cmds.connectAttr('{}.outputY'.format(rotate_md), '{}.rotate{}'.format(orient_offset, rotate_Axes[n]), f=1)
                #连接slider属性
                cmds.connectAttr('{}.slider'.format(ctrl), '{}.input2{}'.format(slider_md, rotate_Axes[n]), f=1)
                cmds.connectAttr('{}.output{}'.format(slider_md, rotate_Axes[n]), '{}.input1X'.format(proof_md), f=1)
                cmds.connectAttr('{}.output{}'.format(slider_md, rotate_Axes[n]), '{}.firstTerm'.format(out_cd), f=1)
                cmds.connectAttr('{}.output{}'.format(slider_md, rotate_Axes[n]), '{}.colorIfFalseR'.format(out_cd), f=1)
                cmds.connectAttr('{}.outputX'.format(proof_md), '{}.colorIfTrueR'.format(out_cd), f=1)
                cmds.connectAttr('{}.outColorR'.format(out_cd), '{}.translate{}'.format(slider_drv, trans_Axes[n]), f=1)
    cmds.select(partialRoot) 
#执行驱动
def sortScence():
    selJnt = cmds.ls(sl=1)
    #整理大纲层级、组
    if not cmds.objExists('other'):
        cmds.group(em=1, n='other')
    if not cmds.objExists('slider_grp'):    
        ctrl_grp = cmds.group(em=1, n='slider_grp', p='other')
    else:
        ctrl_grp = 'slider_grp'
    if not cmds.objExists('sliderLoc_grp'):    
        sliderLoc_grp = cmds.group(em=1, n='sliderLoc_grp', p='other')
    else:
        sliderLoc_grp = 'sliderLoc_grp'    

    #获取相关数值
    offsetValue = int(cmds.intSliderGrp('offsetValue_isg', q=1, v=1))
    drivertValue = int(cmds.intSliderGrp('driverValue_isg', q=1, v=1))
    if selJnt:
        for jnt in selJnt:
            if cmds.objectType(jnt) == 'joint':
                joint = jnt.split('_')[0]
                about = jnt.split('_')[-1]
                createDriver(joint, about, sliderLoc_grp, ctrl_grp, offsetValue, drivertValue)
    else: 
        joints_list = ["Shoulder", "Elbow", "Wrist", "Hip", "Knee", "Ankle"]
        for joint in joints_list:
            for about in 'L', 'R':
                print(joint, about)
                createDriver(joint, about, sliderLoc_grp, ctrl_grp, offsetValue, drivertValue)

if __name__ == '__main__':
    sortScence()