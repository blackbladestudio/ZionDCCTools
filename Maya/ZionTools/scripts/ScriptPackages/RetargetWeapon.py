# -*- coding: utf-8 -*-
"""批量重定向武器骨骼动画"""

import maya.cmds as cmds
import os
def win():
    if cmds.window("retagetWeapon_win", ex=1):
        cmds.deleteUI("retagetWeapon_win", wnd=1)
    if cmds.windowPref("retagetWeapon_win", ex=1):
        cmds.windowPref("retagetWeapon_win", r=1)
    cmds.window("retagetWeapon_win", t=u"批量重定向武器骨骼", wh=(350, 240),rtf=1, s=0)
    cmds.columnLayout(adj=1, rs=5)
    cmds.columnLayout(rs=5)
    cmds.textFieldButtonGrp('sourcePath_tfb', l=u'源动画路径:', tx='', bl=u'打开', cw=[(1,80), (2,230), (3,45)], bc = lambda*args:fileDilog('select'))  
    cmds.textFieldButtonGrp('retargetPath_tfb', l=u'目标动画路径:', tx='', bl=u'打开', cw=[(1,80), (2,230), (3,45)], bc = lambda*args:fileDilog('retarget'))      
    cmds.textFieldButtonGrp('exportAnim_tfb', l=u'导出路径: ', tx='', bl=u'加载', cw=[(1,80), (2,230), (3,45)], bc = lambda*args:fileDilog('export'))
    cmds.setParent('..')
    cmds.columnLayout(adj=1)
    cmds.button('retarget_bt', l=u'批量重定向', c=lambda *args: retarget())
    cmds.setParent('..')
    cmds.columnLayout(cat=('left', 10), cal='left', rs=5, adj=1)
    cmds.text(l=u'1、源动画为引擎重定向源')
    cmds.text(l=u'2、目标动画为重定向后的新体型动画' )
    cmds.text(l=u'3、导出路径为武器骨骼重定向后存放的路径')
    cmds.setParent('..')
    cmds.columnLayout(cat=('left', 5),  rs=5, adj=1)
    cmds.text(l=u'  注：源动画文件命名与目标动画命名必须一致！！！',h=40, rs=1, fn='boldLabelFont', bgc=(1, 0, 0))
    cmds.setParent('..')
    cmds.setParent('..')     
    cmds.showWindow()

def fileDilog(typ):        #打开文件夹对话框，通过输出类型获取文件夹内容
    if typ == 'select':
        filePath = cmds.fileDialog2(fm=2, ds=1)[0]
        cmds.textFieldButtonGrp('sourcePath_tfb',tx=filePath, e=1)
    elif typ == 'retarget':
        filePath = cmds.fileDialog2(fm=2, ds=1)[0]
        cmds.textFieldButtonGrp('retargetPath_tfb',tx=filePath, e=1)
    elif typ == 'export':
        import_path = cmds.textFieldButtonGrp('retargetPath_tfb', q=1, tx=1)
        folder_path = os.path.dirname(import_path)
        filePath = cmds.fileDialog2(fm=2, ds=1, dir=folder_path)[0]
        cmds.textFieldButtonGrp('exportAnim_tfb',tx=filePath, e=1)

def getFileList(filePath):
    file_name = []
    with os.scandir(filePath) as entries:
        for entry in entries:
            if entry.is_file():
                file_name.append(entry.name)
    return file_name

def referenceFile(filePath, fileName):      #根据类型引用文件
    fileType_dict = {'ma':['mayaAscii', 'v=0;'], 'mb':['mayaBinary', 'v=0;'], 'FBX':['FBX', 'fbx'], 'fbx':['FBX', 'fbx']}
    nameSpace, suffix = fileName.split('.')
    fileType, option_type = fileType_dict[suffix]
    file_fullPath = os.path.join(filePath, fileName)
    print(nameSpace)
    cmds.file(file_fullPath, reference=1, type=fileType, ns=nameSpace, iv=1, mnc=0, options=option_type, pr=1)
    return file_fullPath

def _hintWin():         #提示窗口
    if cmds.window("hint_Window", ex=1):
        cmds.deleteUI("hint_Window", wnd=1)
    com = 'cmds.deleteUI("hint_Window", wnd=1)'
    cmds.window("hint_Window", t=u"提示窗口", wh=(250, 100),rtf=1, s=0, mxb=0, mnb=0)
    cmds.rowColumnLayout(nc=1, cat=(1, 'left',10), ro=(1, 'top', 10))
    cmds.button(l=u'导出完成\n点击关闭',w=230, h=80, c=com, bgc=(0.254, 0.563, 0.563))
    cmds.showWindow()

def getNameSpace(filePath):     #获取导入fbx空间命名
    all_RefNodes = cmds.ls(typ='reference')
    #查询导入文件空间命名
    namaSpace = ''
    for node in all_RefNodes:
        if node != 'sharedReferenceNode':
            if cmds.referenceQuery(node, filename=1)  == filePath:
                namaSpace = cmds.referenceQuery(node, ns=1, shn=1)
            else:
                pass
        else:
            pass
    #判断是否存在多级空间命名
    absolute_ns = cmds.namespaceInfo(namaSpace, lon=1, r=1, an=1) or [] 
    if absolute_ns:
        return_ns = absolute_ns[0]
    else:
        return_ns = namaSpace
    return return_ns + ':'

def retarget():
    source_path = cmds.textFieldButtonGrp('sourcePath_tfb', q=1, tx=1)
    retaget_path = cmds.textFieldButtonGrp('retargetPath_tfb', q=1, tx=1)
    export_path = cmds.textFieldButtonGrp('exportAnim_tfb', q=1, tx=1)
    retarget_files = getFileList(retaget_path)
    source_files = getFileList(source_path)
    noFiles = []
    correct_names = []
    for src_File in source_files:
        src_file_pre = '{}'.format(os.path.splitext(src_File)[0])
        correct_names.append(src_file_pre)
    for rtg_file in retarget_files:
        retagetFile_pre ='{}'.format(os.path.splitext(rtg_file)[0])
        if retagetFile_pre not in correct_names:
            noFiles.append(rtg_file)
        else:
            rts_file_path = os.path.join(retaget_path, rtg_file)
            #检查文件是否存在
            if not os.path.isfile(rts_file_path):
                noFiles.append(rtg_file)
            else:        
                ret_fullPath = os.path.join(retaget_path, rtg_file)
                cmds.file(ret_fullPath, f=1, open=1, options="fbx", typ='FBX')        
                old_fullPath = os.path.join(source_path, rtg_file)
                old_fullPath = '{}/{}'.format(source_path, rtg_file)

                referenceFile(source_path, rtg_file)

                ns = getNameSpace(old_fullPath)
                end_frame = int(cmds.playbackOptions(q=True, max=True))
                weapons = ['weapon_l', 'weapon_r', 'spine_03_weapon']
                for i in range(end_frame + 1):
                    for weapon in weapons:
                        matrix = cmds.xform('{}:{}'.format(ns, weapon), q=1, m=1, os=1)
                        cmds.xform(weapon, m=matrix, os=1)
                        cmds.setKeyframe(weapon)
                        cmds.currentTime(i)
                ref_nodes = cmds.file(old_fullPath, q=1, rfn=1)
                cmds.file(ur=ref_nodes)
                cmds.file(old_fullPath, rr=1, force=1)
                outName = rtg_file.split('.')[0]
                cmds.select('root')
                cmds.file('{}/{}'.format(export_path, outName), f=1, op='v=0', typ='FBX export', pr=1, es=1, con=0)
                print(u"// Result: {}武器骨骼重定向动画完成！".format(rtg_file))
            if cmds.window("FbxWarningWindow", ex=1):
                cmds.deleteUI("FbxWarningWindow", window=1) 
    if noFiles:
        for item in noFiles:
            cmds.warning(u"源动画路径下没有发现文件 {}".format(item))
    else:
        _hintWin()
        