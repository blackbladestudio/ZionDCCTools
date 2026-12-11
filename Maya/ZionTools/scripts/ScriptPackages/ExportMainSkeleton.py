# -*- coding: utf-8 -*-
"""
v2:增加IK骨骼、武器骨骼
v3:
    1、解决旧文件输出帧速率不一致,统一调整为60    
    2、解决因旧文件帧速率不匹配导致的跳帧
    3、冻结初始pose,所有输出骨骼初始值旋转轴默认为0
v4:
    1、添加处理引用文件功能 
    2、添加特殊角色处理(除主骨骼外的其他骨骼，例：金乌)
    3、控制器动画帧可传递至骨骼输出
v5:
    1、删除骨骼挂点下引用的武器骨骼
"""
import sys
import os
import json
import maya.cmds as cmds
import maya.mel as mel


def _win():
    if cmds.window("Anim_Win", ex=1):
        cmds.deleteUI("Anim_Win", wnd=1)
    cmds.window("Anim_Win", t=u"批量导出主骨骼动画_v4", wh=(320, 430),rtf=1, s=1)
    cmds.formLayout()
    cmds.rowColumnLayout(nc=1, ro=(1, 'both', 5), adj=1)
    cmds.textFieldButtonGrp('filePath_tfb', l=u'文件路径:', tx='', bl=u'打开', cw=[(1,50), (2,225), (3,40)], bc = lambda*args:_fileDilog('open'))
    cmds.rowColumnLayout(nc=1, cat=(1, 'left', 5))
    cmds.textScrollList('fileList_tsl',w=310, h=200, ams=True)
    cmds.setParent('..')
    cmds.rowColumnLayout(nc=1, ro=(1, 'both', 5), adj=1)
    cmds.textFieldButtonGrp('export_tfb', l=u'导出路径:', tx='', bl=u'导出', cw=[(1,50), (2,225), (3,40)], bc = lambda*args:_fileDilog('export'))
    cmds.setParent('..')
    cmds.separator(st='single', h=10)
    cmds.rowColumnLayout(nc=2, cw=[(1, 50), (2, 100)], ro=(1, 'both', 5), cs=(1, 5))
    cmds.text(l=u'特殊角色')
    cmds.optionMenu('chara_select', l=u':')
    cmds.menuItem(l=u'None')
    cmds.menuItem(l=u'金乌')
    cmds.menuItem(l=u'雷鬼')
    cmds.menuItem(l=u'埃其奥')
    cmds.setParent('..')
    cmds.rowColumnLayout(nc=2, cw=[(1, 155), (2, 150)], cs=[(1, 5), (2, 5)], ro=(1, 'top', 5))
    cmds.button(l=u'导出选择', c=lambda *args: _exportAnim('select'))
    cmds.button(l=u'导出全部', c=lambda *args: _exportAnim('all'))  
    cmds.setParent('..')
    cmds.showWindow()

def _promptWin():       #提示窗
    if cmds.window("promptWin", ex=1):
        cmds.deleteUI("promptWin", wnd=1)
    cmds.window("promptWin", t=u"提示窗", wh=(250, 100),rtf=1, s=0, mxb=0, mnb=0)
    cmds.rowColumnLayout(nc=1, cat=(1, 'left', 100), ro=(1, 'top', 40))
    cmds.text(l=u'导出完成',al='center')
    cmds.showWindow()

def _dynastyData():     #获取骨骼数据
    path = os.path.abspath(os.path.dirname(__file__))
    with open("{}/Json/dynasty_ExportAnim.json".format(path), "rb") as json_file:
        data = json.load(json_file)
    return data

def _character(name):   # 返回角色编号
    character = {"None":"None", "金乌":"Sunbird", "埃其奥":"Ezio"}
    sel_char = character[name]
    return sel_char

def _reference(character):   #将引用的角色导入场景，并返回空间命名，
    ref_paths = {}
    ref_nodes = cmds.ls(type="reference")
    if ref_nodes:
        for ref_node in ref_nodes:
            try:
                raw_path = cmds.referenceQuery(ref_node, filename=True, unresolvedName= True)  #查询空间命名
                rig_file = raw_path.split('/')[-1]
                if character in rig_file:   #判断引用角色
                    nameSpace = cmds.file(raw_path, q=True, ns=True)
                    ref_paths[ref_node] = [nameSpace, raw_path]
                else:
                    nameSpace = cmds.file(raw_path, q=True, ns=True)
                    ref_paths[ref_node] = [nameSpace, raw_path]
            except Exception as e:
                pass
    else:
        jntList = cmds.ls('root', typ='joint', dag=1)
        cmds.namespace(add='{}'.format('character'))
        for jnt in jntList:
            cmds.rename(jnt, '{}:{}'.format('character', jnt))
        return 'character'
    #获取最终空间命名
    return_ref = {}
    for key in ref_paths.keys():
        childs = cmds.referenceQuery(key, nodes=1, dagPath=1)   #获取引用文件所有子物体
        for child in childs:
            if 'root' in child and cmds.objectType(child) == 'joint':
                root_hierarchy = cmds.ls(child, dag=1)
                if len(root_hierarchy) > 70:                            #判断角色输出骨骼
                    return_ref['namespace'] = ref_paths[key][0]
                    return_ref['filePath'] = ref_paths[key][1]
                    return_ref['skeleton'] = root_hierarchy

    if return_ref['namespace'] == ":":
        cmds.file(return_ref['filePath'], ir=True)     #导入当前引用文件 
        if character == 'None':
            sp_name = '{}'.format('character')
        else:
            sp_name = '{}'.format(character)
        if not cmds.namespace(ex=sp_name):
            cmds.namespace(add='{}'.format(sp_name))
        for jnt in return_ref['skeleton']:
            cmds.rename(jnt, '{}:{}'.format(sp_name, jnt))
        return sp_name
    else:
        return return_ref['namespace']

def _fileDilog(typ):        #打开文件夹对话框，通过输出类型获取文件夹内容
    filePath = cmds.fileDialog2(fm=2, ds=1)[0] #获取文件路径
    if typ == 'open':
        cmds.textFieldButtonGrp('filePath_tfb',tx=filePath, e=1)
        cmds.textScrollList('fileList_tsl',e=1, ra=1)
        all_files = []
        file_name = []
        with os.scandir(filePath) as entries:
            for entry in entries:
                if entry.is_file():
                    # 显式拼接路径（兼容性更好）
                    full_path = '{}/{}'.format(filePath, entry.name)
                    all_files.append(full_path)
                    file_name.append(entry.name)
        cmds.textScrollList('fileList_tsl',e=1, append=file_name)
        cmds.currentUnit(time='ntscf')
    if typ == 'export':
        cmds.textFieldButtonGrp('export_tfb',tx=filePath, e=1)

def _getFrameRange():        #获取所有骨骼最大帧范围
    cmds.currentUnit(time='ntscf')      #设置帧速率
    trunkList = cmds.ls(typ=['transform', 'joint'])
    maxFrame = 0.0
    for each in trunkList:
        #获取动画细节（帧范围）
        details = {}
        anim_attrs = cmds.listAnimatable(each)
        if anim_attrs:
            for attr in anim_attrs:
                if cmds.getAttr(attr, typ=1) != 'bool':
                    key_count = cmds.keyframe(attr, query=True, keyframeCount=True)
                    if key_count and key_count > 0:
                        times = cmds.keyframe(attr, query=True, timeChange=True) or []
                        details[attr] = {'keys': key_count, 'times': times} 

        all_times = []
        for attr_data in details.values():
            all_times.extend(attr_data['times'])
        if not all_times:
            continue
            #return None, None
        start_frame = min(all_times)
        end_frame = max(all_times)
        if end_frame > maxFrame:
            maxFrame = end_frame
    return maxFrame

def _create_export_skeleton(namespace, main_skeleton):       #整理需要导出动画的骨骼
    all_skeleton = []
    ik_dict = _dynastyData()['ikJoint']
    ikParent_dict = _dynastyData()['ik_Parent']
    ikHiy_dict = _dynastyData()['ik_hierarchy']
    mainSkeleton_dict = _dynastyData()['hierarchyJoint']
    cons_grp = cmds.group(em=1, n='exp_consGrp')
    noJnt_list = []
    
    #生成输出主骨骼
    for jnt in main_skeleton:
        if cmds.objExists('{}:{}'.format(namespace, jnt)):
            newJnt = cmds.createNode('joint', n=jnt)
            cmds.delete(cmds.parentConstraint('{}:{}'.format(namespace, jnt), newJnt))
            all_skeleton.append(newJnt)
        else:
            noJnt_list.append(jnt)
    #检查IK骨骼并创建
    dis_ikJoint =[]
    for key in ik_dict.keys():
        for ikJnt in ik_dict[key]:
            old_jnt = '{}:{}'.format(namespace, ikJnt)
            if not cmds.objExists(old_jnt):
                old_Ikjnt = cmds.createNode('joint', n=old_jnt)
                cmds.parentConstraint('{}:{}'.format(namespace, key), old_Ikjnt, mo=0)
                dis_ikJoint.append(old_Ikjnt)
    for key in ikHiy_dict.keys():
        for jnt in ikHiy_dict[key]:
            org_ikJnt = '{}:{}'.format(namespace, jnt)
            if org_ikJnt in dis_ikJoint:
                cmds.parent(org_ikJnt, '{}:{}'.format(namespace, key))
                ikJnt = cmds.createNode('joint', n=jnt)
                cmds.delete(cmds.parentConstraint(org_ikJnt, ikJnt, mo=0))
                all_skeleton.append(ikJnt)
    
    #检查武器骨骼并创建
    weapon_dict = _dynastyData()['weaponJoint']
    for key in weapon_dict.keys(): 
        old_jnt = '{}:{}'.format(namespace, weapon_dict[key])
        if not cmds.objExists(old_jnt):
            old_weapoint = cmds.createNode('joint', n=old_jnt)
            cmds.delete(cmds.pointConstraint('{}:{}'.format(namespace, key), old_weapoint, mo=0))
            cmds.parent(old_weapoint, '{}:{}'.format(namespace, key))
            cmds.makeIdentity(old_weapoint, a=1, t=1, r=1, s=1, n=0, pn=1)
            if '_l' in old_weapoint:
                cmds.setAttr('{}.translate'.format(old_weapoint), 5, 0, -2.5)
            elif '_r' in old_weapoint:
                cmds.setAttr('{}.translate'.format(old_weapoint), -5, 0, 2.5)
            else:
                cmds.setAttr('{}.translate'.format(old_weapoint), 0, 9, 0)
            weapon = cmds.createNode('joint', n=weapon_dict[key])
            cmds.delete(cmds.parentConstraint(old_weapoint, weapon, mo=0))
            all_skeleton.append(weapon)
        else:   #删除武器挂点下所有子物体（引用的武器骨骼）                                                                
            childs = cmds.listRelatives(old_jnt, c=1, f=1)
            if childs:
                cmds.delete(childs)
    
    #处理特殊角色骨骼层级（例：脖子、武器等）
    noHierarchy = []
    print(mainSkeleton_dict.keys())
    for key in mainSkeleton_dict.keys():
        if cmds.objExists(key):
            for jnt in mainSkeleton_dict[key]:
                if cmds.objExists(jnt):
                    cmds.parent(jnt, key)
                else:
                    pass
        else:
            noHierarchy = mainSkeleton_dict[key]
    if noHierarchy:
            cmds.parent(noHierarchy[0], 'neck_01')
    cmds.makeIdentity(all_skeleton, a=1, t=1, r=1, s=1, n=0, pn=1)

    for jnt in all_skeleton:
        org_jnt = '{}:{}'.format(namespace,jnt)
        if cmds.objExists(org_jnt):
            if 'ik_' not in jnt:
                pc = cmds.parentConstraint(org_jnt, jnt, mo=0)
                sc = cmds.scaleConstraint(org_jnt, jnt, mo=1)
                cmds.parent(pc,sc, cons_grp)
    for key in ikParent_dict.keys():
        for ik in ikParent_dict[key]:
            pc = cmds.parentConstraint(key, ik, mo=0)
            sc = cmds.scaleConstraint(key, ik, mo=1)
            cmds.parent(pc,sc, cons_grp)

    return all_skeleton

def _exportAnim(type):      #导出fbx格式的骨骼动画
    #判断输出类型
    if type == 'select':
        files_name = cmds.textScrollList('fileList_tsl', q=1, si=1)
        if not files_name:
            cmds.error(u'至少选择一个文件导出')
    elif type == 'all':
        files_name = cmds.textScrollList('fileList_tsl', q=1, ai=1)
    file_path = cmds.textFieldButtonGrp('filePath_tfb', q=1, tx=1)    
    export_path = cmds.textFieldButtonGrp('export_tfb', q=1, tx=1)
    if not export_path:
        cmds.error(r'请设置输出路径!')
    #确保FBX插件加载
    if not cmds.pluginInfo("fbxmaya", query=True, loaded=True):
        cmds.loadPlugin("fbxmaya")

    #确认角色并获取该角色主骨骼
    character = cmds.optionMenu('chara_select', q=1, v=1)
    sel_chara = _character(character)
    main_skeleton = _dynastyData()['anim_skeleton']
    if sel_chara == "None":
        pass
    elif sel_chara == 'Sunbird':
        skeleton_wing = _dynastyData()[sel_chara]
        for jnt in skeleton_wing:
            main_skeleton.append(jnt)
    elif sel_chara == 'Ezio':
        skeleton_dagger = _dynastyData()[sel_chara]
        for jnt in skeleton_dagger:
            main_skeleton.append(jnt)
    else:
        pass
        
    #输出        
    for i in range(len(files_name)):
        cmds.textScrollList('fileList_tsl',e=1, da=1)
        cmds.textScrollList('fileList_tsl',e=1, si=files_name[i])
        #判断文件类型
        split_name = files_name[i].split('.')
        if split_name[1] == 'fbx' or split_name[1] == 'FBX':
            cmds.file('{}/{}'.format(file_path, files_name[i]), f=1, op="v=0", iv=1, typ='FBX', o=1 )
        elif split_name[1] == 'ma':
            cmds.file('{}/{}'.format(file_path, files_name[i]), f=1, op="v=0", iv=1, typ='mayaAscii', o=1 )
        elif split_name[1] == 'mb':
            cmds.file('{}/{}'.format(file_path, files_name[i]), f=1, op="v=0", iv=1, typ='mayaBinary', o=1 )
        #获取最大帧范围，导出骨骼列表
        maxFram = _getFrameRange()
        nameSpaces = _reference(sel_chara)
        out_jntList = _create_export_skeleton(nameSpaces, main_skeleton)
        cmds.bakeResults(out_jntList, t=(0, maxFram), sm=1, sb=1)
        cmds.delete('exp_consGrp')
        cmds.select('root')
        name = '{}.fbx'.format(split_name[0])
        cmds.file(r'{}/{}'.format(export_path, name), f=1, op="v=0", typ='FBX export', es=1)
        cmds.file(f=1, new=1)
        if cmds.window("FbxWarningWindow", ex=1):
            cmds.deleteUI("FbxWarningWindow", window=1)
    for fileName in files_name:
        fileName = '{}.fbx'.format(fileName.split('.')[0])
        result = r'print "导出文件：{} \n"'.format(fileName)
        mel.eval(result)
    _promptWin()
    result = r'print "导出路径：{}"'.format(export_path)
    mel.eval(result)







