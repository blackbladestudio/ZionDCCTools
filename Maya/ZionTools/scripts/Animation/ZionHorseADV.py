# -*- coding: utf-8 -*-
"""四足迁移 ADV，支持 FBX 批量转换和按命名空间导入 MA 动画。"""
from pathlib import Path
import runpy
from types import SimpleNamespace

import maya.cmds as cmds
import maya.mel as mel
import os
import json
import traceback
import math
import re
import maya.api.OpenMaya as om

# Load the companion beside this entry point, even if a third-party Animation package is active.
_ma = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name('ma_animation.py'))))


def _win():
    if cmds.window("fbxToAdv_win", ex=1):
        cmds.deleteUI("fbxToAdv_win", wnd=1)
    if cmds.windowPref("fbxToAdv_win", ex=1):
        cmds.windowPref("fbxToAdv_win", r=1)
    cmds.window("fbxToAdv_win", t=" ", wh=(402, 350),rtf=1, s=1)
    cmds.columnLayout(adj=1,rs=3)
    cmds.rowLayout(nc=2,adj=2,cw2=(88,310))
    cmds.optionMenu('advInputMode',cc=_ma.toggle)
    cmds.menuItem(label='FBX 路径')
    cmds.menuItem(label='MA 动画')
    cmds.textFieldButtonGrp('fbxPath_tfb',l='',tx='',bl='打开',cw3=(1,240,52),ad3=2,
                            bc=lambda *_:fileDilog('select'),
                            cc=lambda *_:_ma.populate(cmds.textFieldButtonGrp('fbxPath_tfb',q=True,tx=True)))
    cmds.setParent('..')
    cmds.columnLayout(adj=1)
    cmds.textScrollList('fbxFileList_tsl',w=325, h=200, ams=True)
    cmds.setParent('..')
    cmds.separator(st='single', h=5)
    cmds.rowColumnLayout('advCharacterRow',nc=2, cw=[(1, 50), (2, 100)], ro=(1, 'both', 5), cs=[(1, 5), (2, 5)])
    cmds.text(l=u'角色选择:')
    chara_optionMenu()      #添加角色选择菜单
    cmds.setParent('..')
    cmds.columnLayout('advMARig',adj=1,manage=False,visible=False)
    cmds.textFieldButtonGrp('advMAReference',l='绑定文件',bl='加载',editable=False,
                            placeholderText='打开 Reference Editor 添加引用',cw3=(65,250,52),ad3=2,
                            bc=_ma.reference_editor)
    cmds.setParent('..')
    cmds.columnLayout('advFBXRig',adj=1)
    cmds.textFieldButtonGrp('rigFile_path_tfb', l=u'绑定文件:', bl=u'加载',tx="",
                            cw=[(1,50), (2,100), (3,45)], cat=(2, 'left', 5), bc = lambda *args:fileDilog('character'), vis=1, ad3=2)
    cmds.setParent('..')
    cmds.frameLayout('advRetargetFrame',l='FBX 转换设置',collapsable=True,collapse=False,
                     collapseCommand=_ma.resize,expandCommand=_ma.resize)
    cmds.columnLayout(adj=1)
    cmds.rowColumnLayout(nc=2)
    cmds.rowColumnLayout(nc=3, cw=[(1, 50), (2, 60), (3, 60)], ro=(1, 'both', 5), cs=[(1, 5), (2, 5), (3, 5)])
    cmds.text(l=u'根部跟随:')
    cmds.optionMenu('rootmotion_optm', cc=lambda *args:rootMotion_changeCom(),
                    ann=u'Keep：保持绑定原root；Copy：传递FBX root运动')
    cmds.menuItem(l='Keep', ann=u'保持绑定原有root变换，动作位移由身体控制器承接')
    cmds.menuItem(l='Copy')
    cmds.menuItem(l='Fight')
    cmds.menuItem(l='Origin')
    cmds.checkBoxGrp('rootMotion_cbg', l1='RootX', v1=False, en1=0)
    cmds.setParent('..')
    cmds.rowColumnLayout(nc=1, cw=(1, 80), ro=(1, 'both', 5), cs=(1, 5))
    cmds.checkBoxGrp('facial_cbg', l1=u'表情骨骼', v1=False)
    cmds.setParent('..')
    cmds.setParent('..')
    cmds.columnLayout(adj=1, rs=4)
    cmds.checkBoxGrp('retarget_cbg', l1=u'体型适配（中间骨架）', v1=True,
                     ann=u'保持目标骨长并对齐FBX姿势；关闭Pose对齐时需提供绑定姿势或T/A参考')
    cmds.optionMenu('retargetPose_optm', l=u'源参考姿势',
                    cc=lambda *args: retarget_pose_change())
    cmds.menuItem(l=u'自动读取绑定姿势')
    cmds.menuItem(l=u'使用指定参考帧')
    cmds.menuItem(l=u'使用参考骨架文件')
    cmds.floatFieldGrp('retargetFrame_ffg', l=u'源参考帧', nf=1, v1=0, en=0,
                       ann=u'必须是源骨架的T/A姿势；动画首帧不一定是参考姿势')
    cmds.textFieldButtonGrp('retargetFile_tfb', l=u'源参考骨架', bl=u'选择', tx='', en=0,
                            cw=[(1, 80), (2, 195), (3, 45)],
                            bc=lambda *args: retarget_reference_file_dialog(),
                            ann=u'选择源角色同体型、同骨骼的T/A姿势文件（FBX/MA/MB）')
    cmds.checkBoxGrp('retargetScale_cbg', l1=u'根位移按腿长缩放', v1=False, en=False)
    cmds.checkBoxGrp('retargetPoseAlign_cbg', l1=u'Pose对齐FBX（保留目标骨长）', v1=True)
    cmds.checkBoxGrp('retargetRootVertical_cbg', l1=u'复制FBX root上下位移', v1=True, en=False)
    cmds.checkBoxGrp('retargetFootLock_cbg', l1=u'支撑脚防滑（IK）', v1=True,
                     ann=u'按源脚接触期间的位移锁定支撑点，保留目标腿长；腿部角度会按支撑位置调整')
    cmds.checkBoxGrp('retargetGround_cbg', l1=u'鞋底贴地修正', v1=True,
                     ann=u'按目标鞋底顶点修正穿地高度，保留源抬脚高度；需要开启支撑脚防滑')
    cmds.floatFieldGrp('retargetGroundHeight_ffg', l=u'地面高度', nf=1, v1=0,
                       ann=u'地面的世界高度，使用场景上轴及当前长度单位')
    cmds.floatFieldGrp('retargetGroundGap_ffg', l=u'鞋底间隙', nf=1, v1=0.2,
                       ann=u'鞋底与地面的最小间隙，默认0.2（厘米场景中为2毫米）')
    cmds.checkBoxGrp('retargetLeftGrip_cbg', l1=u'双手持同一武器（左手跟 weapon_r）', v1=False,
                     cc=lambda *args: _retarget_left_grip_change(),
                     ann=u'需开启体型适配；仅用于武器挂在右侧、左手辅助握持的动作，保留源动作每帧相对武器的握位')
    cmds.textFieldGrp('retargetLeftGripFrames_tfg', l=u'左手跟随帧段', tx='', en=False,
                      cw=[(1, 105), (2, 210)],
                      ann=u'60fps，留空使用整段；有松手时填写握持段，如 20-50,70-120。批量时每个文件使用相同设置。')
    cmds.checkBoxGrp('retargetLeftGripStretch_cbg', l1=u'够不到时允许左臂伸长', v1=False, en=False,
                     ann=u'优先贴合握把；只在目标手臂较短、够不到时用 ADV 伸缩。关闭则保留骨长。')
    cmds.setParent('..')
    cmds.columnLayout('advOutput',adj=1)
    cmds.text(l=u'目标绑定文件请保存为控制器默认姿势', align='left')
    cmds.rowColumnLayout(nc=1)
    cmds.rowColumnLayout(nc=3, cw=[(1, 45), (2, 45), (3, 80)], ro=(1, 'both', 5), cs=[(1, 5), (2, 5), (3, 5)])
    cmds.radioCollection('proceModule_rc')
    cmds.radioButton('single_rb', label=u'单选', sl=1, onc=lambda *args: output_changeCom('single'))
    cmds.radioButton('multiple_rb', label=u'多选', onc=lambda *args: output_changeCom('multiple'))
    cmds.radioButton('batch_rb', label=u'批量', onc=lambda *args: output_changeCom('batch'))
    cmds.setParent('..')
    cmds.rowColumnLayout('test_rcl', nc=3, cw=[(1, 50), (2, 40), (3, 40)], ro=(1, 'both', 5), cs=[(1, 5), (2, 5), (3, 5)])
    cmds.radioCollection('cvn_Module_rc')
    cmds.radioButton('mayaFile_rb', label=u'MAYA', sl=1, en=0)
    cmds.radioButton('fbxFile_rb', label=u'FBX', en=0)
    cmds.radioButton('maxFile_rb', label=u'Max', en=0)
    cmds.setParent('..')
    cmds.setParent('..')
    cmds.rowColumnLayout(nc=1, ro=(1, 'both', 5), adj=1)
    cmds.textFieldButtonGrp('animExport_tfb', l=u'导出路径: ', tx='', bl=u'加载', cw=[(1,50), (2,240), (3,45)], bc = lambda*args:fileDilog('export'), en=0)
    cmds.setParent('..')
    cmds.columnLayout(adj=1, rs=5)
    cmds.button('transfer_bt', l=u'传递FBX动画', c=lambda *args: transferFrame())
    cmds.setParent('..')
    cmds.setParent('..')
    cmds.button(l=u'使用文档', c=lambda *args: helpPage())
    cmds.setParent('..')
    cmds.setParent('..')
    _ma.build_tools()
    cmds.showWindow()
    cmds.optionMenu('specialChara_optM', e=1, v='基础女')
    character_dict = getData()['rigFile_path']
    cmds.textFieldButtonGrp('rigFile_path_tfb', e=1, tx=character_dict["FemaleBase"])

def chara_optionMenu():     #角色选择菜单设置
    cmds.optionMenu('specialChara_optM', cc=lambda *args: chara_changeCom())
    character_dict = getData()['character_dict']
    for key in character_dict.keys():
        cmds.menuItem(divider=True, dl=key, ld=0)
        charas = character_dict[key]
        for chara in charas:
            cmds.menuItem(l=u'{}'.format(chara))

def chara_changeCom():      #角色选择命令执行
    character_dict = getData()['rigFile_path']
    sel = chara_returnName()
    for key in character_dict.keys():
        if key == sel:
            path = character_dict[key]
            cmds.textFieldButtonGrp('rigFile_path_tfb', e=1, tx=path)

def chara_returnName():      #返回角色正式命名
    character_dict = getData()['character_dict']
    selChar = cmds.optionMenu('specialChara_optM', q=1, v=1)
    charaClass = ''
    for key, values in character_dict.items():
        for sub in character_dict[key].keys():
            if selChar == sub:
                charaClass = character_dict[key][sub]
    return charaClass

def rootMotion_changeCom():     #rootMotion 选择命令执行
    selChar = cmds.optionMenu('rootmotion_optm', q=1, v=1)
    if selChar == 'Fight':
        cmds.checkBoxGrp('rootMotion_cbg', e=1, en1=1)
    else:
        cmds.checkBoxGrp('rootMotion_cbg', e=1, en1=0)
        cmds.checkBoxGrp('rootMotion_cbg', e=1, v1=0)
    for control in ('retargetScale_cbg', 'retargetRootVertical_cbg'):
        if cmds.checkBoxGrp(control, exists=True):
            cmds.checkBoxGrp(control, e=True, en=selChar == 'Copy')

def errorWin(fileName, exportPath):
    def button_comm(path, fileInfo):
        if path:
            filePath = os.path.join(path, u'导出提示.txt')
        else:
            selected = cmds.fileDialog2(fm=0, ds=1, cap=u'保存完整错误日志', ff='Text Files (*.txt)')
            if not selected:
                return
            filePath = selected[0]
        try:
            with open(filePath, 'w', encoding='utf-8') as log_file:
                log_file.write('\n'.join(str(info) for info in fileInfo) + '\n')
        except Exception:
            cmds.warning(u'错误日志写入失败：\n{}'.format(traceback.format_exc()))
            return
        cmds.textField('exportPath_text', e=1, tx=u'列表导出路径：{}'.format(filePath))
    winName = 'fbxBatch_Window'
    if cmds.window(winName, ex=1):
        cmds.deleteUI(winName, wnd=1)
    if cmds.windowPref(winName, ex=1):
        cmds.windowPref(winName, r=1)
    cmds.window(winName, t=u'错误提示!!!')
    cmds.columnLayout(adj=1)
    cmds.textScrollList('error_tsl',w=325, h=200, ams=True)
    cmds.button(l=u'导出提示列表', c=lambda *args:button_comm(exportPath, fileName))
    cmds.textField('exportPath_text', tx=u'列表导出路径：', e=0)
    cmds.showWindow(winName)

    cmds.textScrollList('error_tsl', e=1, append=fileName)

def _hintWin():         #提示窗口
    if cmds.window("hint_Window", ex=1):
        cmds.deleteUI("hint_Window", wnd=1)
    com = 'cmds.deleteUI("hint_Window", wnd=1)'
    cmds.window("hint_Window", t=u"提示窗口", wh=(250, 100),rtf=1, s=0, mxb=0, mnb=0)
    cmds.rowColumnLayout(nc=1, cat=(1, 'left',10), ro=(1, 'top', 10))
    cmds.button(l=u'导出完成\n点击关闭',w=230, h=80, c=com, bgc=(0.254, 0.563, 0.563))
    cmds.showWindow()

def output_changeCom(typ):       #单选、多选、批量面板设置
    if typ == 'single':
        cmds.textFieldButtonGrp('animExport_tfb', e=1, en=0)
        cmds.button('transfer_bt', e=1, l=u'传递FBX动画')
        cmds.radioButton('mayaFile_rb', e=1, en=0)
        cmds.radioButton('fbxFile_rb', e=1, en=0)
        cmds.radioButton('maxFile_rb', e=1, en=0)
    else:
        cmds.textFieldButtonGrp('animExport_tfb', e=1, en=1)
        cmds.radioButton('mayaFile_rb', e=1, en=1)
        cmds.radioButton('fbxFile_rb', e=1, en=1)
        cmds.radioButton('maxFile_rb', e=1, en=1)
        if typ == 'multiple':
            cmds.button('transfer_bt', e=1, l=u'选择多个输出')
        elif typ == 'batch':
            cmds.button('transfer_bt', e=1, l=u'批量输出动画')

def fileDilog(typ):        #打开文件夹对话框，通过输出类型获取文件夹内容
    if typ == 'select':
        paths = cmds.fileDialog2(fm=2, ds=1)
        if not paths:
            return
        filePath = paths[0]
        cmds.textFieldButtonGrp('fbxPath_tfb',tx=filePath, e=1)
        _ma.populate(filePath)
    elif typ == 'export':
        import_path = cmds.textFieldButtonGrp('fbxPath_tfb', q=1, tx=1)
        folder_path = os.path.dirname(import_path)
        paths = cmds.fileDialog2(fm=2, ds=1, dir=folder_path)
        if not paths:
            return
        filePath = paths[0]
        cmds.textFieldButtonGrp('animExport_tfb',tx=filePath, e=1)
    else:
        rigFile_path = cmds.textFieldButtonGrp('rigFile_path_tfb', q=1, tx=1)
        folder_path = os.path.dirname(rigFile_path)
        if not os.path.isdir(folder_path):
            folder_path = os.path.expanduser('~')
        singleFilter = "Maya Files (*.ma *.mb)"
        paths = cmds.fileDialog2(ff=singleFilter, fm=1, cap='加载绑定文件', okc=u'加载', ds=2, dir=folder_path)
        filePath = paths[0] if paths else None
        if filePath:
            cmds.textFieldButtonGrp('rigFile_path_tfb', e=1, tx=filePath)

def helpPage():
    cmds.confirmDialog(
        title='四足迁移ADV',
        message='MA 动画：加载引用，点 Refresh 选择目标命名空间，再点 Import。\n'
                '导入会切换全场景帧率。DeleteKey 会删除该目标的直接动画，包括手动键。\n\n'
                'FBX 路径：请先保存场景。选择动画目录，再加载同骨架 ADV 马匹绑定。\n'
                '工具会自动识别马匹并以 60 fps 烘焙 FK，无需选择马匹预设。\n'
                '单选用于预览，多选或批量请另选导出目录，输出 MAYA 或 FBX。\n'
                'Keep 保持绑定根部，Copy 传递源 root 运动。',
        button=['确定'])


def getData():
    path = Path(__file__).resolve().parents[1] / 'ScriptPackages' / 'Json' / 'fbxtoAdv.json'
    with path.open('rb') as json_file:
        return json.load(json_file)


def getInformation(character):
    return getData()[character]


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


def resetCtrl(ctrl):        #控制器恢复默认数值
    attrs = cmds.listAttr(ctrl,k=True,w=True,unlocked=True,s=True)
    if attrs:
        for attr in attrs:
            attrName = '{}.{}'.format(ctrl,attr)
            settable = cmds.getAttr(attrName,settable=True)
            if settable:
                dv = cmds.attributeQuery(attr,listDefault=True,n=ctrl)
                cmds.setAttr(attrName,dv[0])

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

def get_fileList():        #获操作模式(单选，多选，批量)，返回文件列表
    select_modules = cmds.radioCollection('proceModule_rc', q=1, sl=1)      #获取操作模式
    select_module = select_modules.split('_')[0]
    files_names = []
    if select_module == 'single' or select_module == 'multiple':
        files_names = cmds.textScrollList('fbxFileList_tsl', q=1, si=1)
    elif select_module == 'batch':
        files_names = cmds.textScrollList('fbxFileList_tsl', q=1, ai=1)
    if not files_names:
        cmds.error(u'请先选择列表中的文件再进行下一步操作')
    else:
        return files_names, select_module

def referenceFile(filePath, fileName):      #根据类型引用文件
    fileType_dict = {'ma':['mayaAscii', 'v=0;'], 'mb':['mayaBinary', 'v=0;'], 'FBX':['FBX', 'fbx'], 'fbx':['FBX', 'fbx']}
    nameSpace, suffix = fileName.rsplit('.', 1)
    nameSpace = nameSpace.replace('.', '_')
    suffix = suffix.lower()
    fileType, option_type = fileType_dict[suffix]
    file_fullPath = '{}/{}'.format(filePath, fileName)
    cmds.file(file_fullPath, reference=1, type=fileType, ns=nameSpace, iv=1, mnc=0, options=option_type, pr=1)
    return file_fullPath

def _output_extension():
    kind = cmds.radioCollection('cvn_Module_rc', q=True, sl=True)
    return '.ma' if kind == 'mayaFile_rb' else '.fbx'


def exportFileName(oldFile):
    return Path(oldFile).with_suffix(_output_extension()).name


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
        cmds.warning(u'删除未知节点：')
        for unknowns in del_unknowns:
            print(unknown)
    else:
        cmds.warning(u'未发现未知节点！')

    # 查询未知插件并删除
    del_unPlugs = []
    unknownPlugs = cmds.unknownPlugin(q=1, l=1)
    if unknownPlugs:
        for plug in unknownPlugs:
            cmds.unknownPlugin(plug, remove=1)
            del_unPlugs.append(plug)
    if del_unPlugs:
        cmds.warning(u'删除未知插件：')
        for plug in del_unPlugs:
            print(plug)
    else:
        cmds.warning(u'未发现未知插件！')
    # 删除HIKCharacterNode
    ikNodes = cmds.ls(typ='HIKCharacterNode')
    if len(ikNodes) > 1:
        cmds.delete(ikNodes)
        cmds.warning(u'已删除：{}'.format(ikNodes))
    #删除未使用材质节点
    melCode = 'hyperShadePanelMenuCommand("hyperShadePanel1", "deleteUnusedNodes");'
    mel.eval(melCode)

def removeReference(path):   #移除引用文件
    ref_nodes = cmds.file(path, q=1, rfn=1)
    if not ref_nodes:
        raise ValueError('引用未加载')
    constraints = cmds.listConnections(ref_nodes, t='constraint') or []
    cmds.delete(constraints)
    cmds.file(ur=ref_nodes)
    cmds.file(path, rr=1, force=1)

def RootMotion(loc, ctrl, grp):   #RootMotion 设置
    rootMode = cmds.optionMenu('rootmotion_optm', q=1, v=1)
    if rootMode == 'Keep':
        return
    Pan = cmds.checkBoxGrp('rootMotion_cbg', q=1, v1=1)
    if rootMode == 'Copy':
        pa_cons = cmds.parentConstraint(loc, ctrl, mo=0)
        cmds.parent(pa_cons, grp)
    elif rootMode == 'Fight':
        cmds.setAttr('{}.root'.format(ctrl), 0)
        if Pan:
            cmds.setAttr('{}.RootX'.format(ctrl), 10)
        else:
            cmds.setAttr('{}.RootX'.format(ctrl), 0)
    elif rootMode == 'Origin':
        cmds.setAttr('{}.root'.format(ctrl), 1)

def retarget_pose_change():
    mode = cmds.optionMenu('retargetPose_optm', q=True, sl=True)
    cmds.floatFieldGrp('retargetFrame_ffg', e=True, en=mode == 2)
    cmds.textFieldButtonGrp('retargetFile_tfb', e=True, en=mode == 3)


def retarget_reference_file_dialog():
    paths = cmds.fileDialog2(fm=1, ds=1, cap=u'选择源角色T/A姿势骨架',
                             ff='Skeleton Files (*.fbx *.FBX *.ma *.mb)')
    if paths:
        cmds.textFieldButtonGrp('retargetFile_tfb', e=True, tx=paths[0])


def _retarget_left_grip_change():
    enabled = cmds.checkBoxGrp('retargetLeftGrip_cbg', q=True, v1=True)
    cmds.textFieldGrp('retargetLeftGripFrames_tfg', e=True, en=enabled)
    cmds.checkBoxGrp('retargetLeftGripStretch_cbg', e=True, en=enabled)


def _retarget_ui_options():
    if not cmds.checkBoxGrp('retarget_cbg', exists=True):
        return {'enabled': False}
    return {
        'enabled': cmds.checkBoxGrp('retarget_cbg', q=True, v1=True),
        'reference_frame': (cmds.floatFieldGrp('retargetFrame_ffg', q=True, v1=True)
                            if cmds.optionMenu('retargetPose_optm', q=True, sl=True) == 2 else None),
        'reference_file': (cmds.textFieldButtonGrp('retargetFile_tfb', q=True, tx=True).strip()
                           if cmds.optionMenu('retargetPose_optm', q=True, sl=True) == 3 else None),
        'scale_root': cmds.checkBoxGrp('retargetScale_cbg', q=True, v1=True),
        'root_mode': cmds.optionMenu('rootmotion_optm', q=True, v=True),
        'align_fbx_pose': cmds.checkBoxGrp('retargetPoseAlign_cbg', q=True, v1=True),
        'copy_root_vertical': cmds.checkBoxGrp('retargetRootVertical_cbg', q=True, v1=True),
        'foot_lock': cmds.checkBoxGrp('retargetFootLock_cbg', q=True, v1=True),
        'foot_ground': cmds.checkBoxGrp('retargetGround_cbg', q=True, v1=True),
        'left_weapon_grip': cmds.checkBoxGrp('retargetLeftGrip_cbg', q=True, v1=True),
        'left_weapon_grip_ranges': cmds.textFieldGrp('retargetLeftGripFrames_tfg', q=True, tx=True),
        'left_weapon_grip_stretch': cmds.checkBoxGrp('retargetLeftGripStretch_cbg', q=True, v1=True),
        'ground_height': cmds.floatFieldGrp('retargetGroundHeight_ffg', q=True, v1=True),
        'ground_gap': max(0.0, cmds.floatFieldGrp('retargetGroundGap_ffg', q=True, v1=True))
    }


def aglinOrder(rigJoint, animJoint, handle, delGrp, rest_offsets=None, rotation_only=False): # 匹配动画骨骼与绑定控制器
    if rest_offsets is not None:
        if handle not in rest_offsets:
            raise ValueError(u'缺少控制器参考变换：{}'.format(handle))
        driver = cmds.createNode('transform', name='retargetAlign', parent=animJoint)
        cmds.xform(driver, objectSpace=True, matrix=rest_offsets[handle])
        constraint = (cmds.orientConstraint(driver, handle, mo=False) if rotation_only
                      else cmds.parentConstraint(driver, handle, mo=False))
        cmds.parent(constraint, delGrp)
        return
    temLoc01 = cmds.spaceLocator()
    temLoc02 = cmds.spaceLocator()
    cmds.parent(temLoc02, temLoc01)
    locCons = cmds.parentConstraint(rigJoint, animJoint, mo=0)
    poCons = cmds.pointConstraint(animJoint, temLoc01, mo=0)
    cmds.delete(cmds.orientConstraint(handle, temLoc01, mo=0))
    ortCons = cmds.orientConstraint(animJoint, temLoc01, mo=1)
    cmds.delete(locCons)
    order = cmds.xform(handle, q=1, roo=1)
    cmds.xform(temLoc02, p=1, roo=order)
    paCons = cmds.parentConstraint(temLoc02, handle, mo=0)
    cmds.parent(temLoc01, paCons, delGrp)

def matchSide(main):        #判断角色使用左右标识类型
    ctrlSide = []
    boneSide= []
    be_after = ''
    for key in main.keys():
        if '_l' in key:
            ctrlSide = ['_L', '_R']
            boneSide = ['_l', '_r']
            be_after = 'after'
            break
        elif 'L_' in key:
            ctrlSide = ['_L', '_R']
            boneSide = ['L_', 'R_']
            be_after = 'before'
            break
        elif 'LFBXASC032' in key:
            ctrlSide = ['_L', '_R']
            boneSide = ['LFBXASC032', 'RFBXASC032']
            be_after = 'before'
            break
    return ctrlSide, boneSide, be_after

def ueSkeleton_ikfkSet(main, limbsDict, animNS, rigNS, orient, delGrp, retarget_data=None):
    if retarget_data is not None:
        return _retarget_limb_controls(main, limbsDict, rigNS, orient, delGrp, retarget_data)
    limbs = {"Arm":["Shoulder", "Elbow", "Wrist"],
             "Leg":["Hip", "Knee", "Ankle", "Toes"]}
    charSize = '{}:Main.height'.format(rigNS)
    ctrlSides,boneSides, be_after = matchSide(main)
    index = ctrlSides.index(orient)
    boneSide = boneSides[index]
    fkCtrls = []
    ikCtrls = []
    for key, value in limbs.items():
        startJoint = ''
        middleJoint = ''
        endJoint = ''
        toesJoint = ''
        if be_after == 'before':
            startJoint = '{}{}'.format(boneSide, '{}'.format(limbsDict[value[0]]))
            middleJoint = '{}{}'.format(boneSide, '{}'.format(limbsDict[value[1]]))
            endJoint = '{}{}'.format(boneSide, '{}'.format(limbsDict[value[2]]))
            if len(value) == 4:
                toesJoint = '{}{}'.format(boneSide, '{}'.format(limbsDict[value[3]]))
        else:
            startJoint = '{}{}'.format('{}'.format(limbsDict[value[0]]), boneSide)
            middleJoint = '{}{}'.format('{}'.format(limbsDict[value[1]]), boneSide)
            endJoint = '{}{}'.format('{}'.format(limbsDict[value[2]]), boneSide)
            if len(value) == 4:
                toesJoint = '{}{}'.format('{}'.format(limbsDict[value[3]]), boneSide)
        #IK设置
        cmds.setAttr('{}FKIK{}{}.FKIKBlend'.format(rigNS, key, orient), 10)
        startLen = cmds.getAttr('{}{}.tx'.format(rigNS, value[1]))
        endLen = cmds.getAttr('{}{}.tx'.format(rigNS, value[2]))
        tempLoc01 = cmds.spaceLocator()
        tempPaCons = cmds.pointConstraint('{}{}'.format(animNS, startJoint), '{}{}'.format(animNS, endJoint),tempLoc01[0], mo=0)
        tempConsAttr = cmds.listAttr(tempPaCons, ud=1)
        cmds.setAttr('{}.{}'.format(tempPaCons[0], tempConsAttr[0]), abs(endLen))       #反向赋值将locator定位至中间
        cmds.setAttr('{}.{}'.format(tempPaCons[0], tempConsAttr[1]), abs(startLen))
        tempAimCons = cmds.aimConstraint('{}{}'.format(animNS, middleJoint), tempLoc01, aim=(1, 0, 0), mo=0)
        tempLoc02 = cmds.spaceLocator()
        cmds.parent(tempLoc02, tempLoc01)
        for attr in 'translate', 'rotate':
            cmds.setAttr('{}.{}'.format(tempLoc02[0], attr), 0, 0, 0)
        disNode = cmds.distanceDimension(sp=(1, 2, 3), ep=(4, 5, 6))    #创建距离节点，获取中间关节到tempLoc01之间的距离
        disTrans = cmds.listRelatives(disNode, p=1)
        dis_Locator01 = cmds.listConnections('{}.startPoint'.format(disNode), d=1)
        dis_Locator02 = cmds.listConnections('{}.endPoint'.format(disNode), d=1)
        cmds.parentConstraint(tempLoc01, dis_Locator01, mo=0)
        cmds.parentConstraint('{}{}'.format(animNS, middleJoint), dis_Locator02, mo=0)
        multiplyDivide_node = cmds.createNode('multiplyDivide')     #创建乘除节点，获得与adv同步的空间比例
        cmds.setAttr('{}.operation'.format(multiplyDivide_node), 2)
        cmds.setAttr('{}.input2X'.format(multiplyDivide_node), 3.333)
        cmds.connectAttr(charSize, '{}.input1X'.format(multiplyDivide_node), f=1)
        plusMuis_node = cmds.createNode('plusMinusAverage')
        cmds.setAttr('{}.operation'.format(plusMuis_node, 1))
        cmds.connectAttr('{}.distance'.format(disNode), '{}.input1D[0]'.format(plusMuis_node), f=1)
        cmds.connectAttr('{}.outputX'.format(multiplyDivide_node), '{}.input1D[1]'.format(plusMuis_node), f=1)
        cmds.connectAttr('{}.output1D'.format(plusMuis_node), '{}.translateX'.format(tempLoc02[0]), f=1)
        if toesJoint:       #IK状态下，对齐时Toes旋转发生变化，放在对齐ik控制及极量控制器之前
            aglinOrder('{}{}'.format(rigNS, toesJoint), '{}{}'.format(animNS, toesJoint),'{}IK{}{}'.format(rigNS, value[3], orient), delGrp)
            ikCtrls.append('{}IK{}{}'.format(rigNS, value[3], orient))
        aglinOrder('{}{}'.format(rigNS, endJoint), '{}{}'.format(animNS, endJoint),'{}:IK{}{}'.format(rigNS, key, orient), delGrp)
        ikCtrls.append('{}IK{}{}'.format(rigNS, key, orient))
        poleCons = cmds.pointConstraint(tempLoc02, '{}Pole{}{}'.format(rigNS, key, orient), mo=0)
        cmds.parent(tempLoc01, tempAimCons, dis_Locator01, dis_Locator02, disTrans, poleCons, delGrp)
        ikCtrls.append('{}Pole{}{}'.format(rigNS, key, orient))

        #FK设置
        fkStart = cmds.getAttr('{}FKIK{}{}.startJoint'.format(rigNS, key, orient))
        fkMiddle = cmds.getAttr('{}FKIK{}{}.middleJoint'.format(rigNS, key, orient))
        fkEnd = cmds.getAttr('{}FKIK{}{}.endJoint'.format(rigNS, key, orient))
        cmds.setAttr('{}FKIK{}{}.FKIKBlend'.format(rigNS, key, orient), 0)
        cons01 = cmds.orientConstraint('{}IKX2{}{}'.format(rigNS, fkStart, orient), '{}FK{}{}'.format(rigNS, fkStart, orient), mo=0)
        cons02 = cmds.orientConstraint('{}IKX2{}{}'.format(rigNS, fkMiddle, orient), '{}FK{}{}'.format(rigNS, fkMiddle, orient), mo=0)
        cons03 = cmds.orientConstraint('{}IKX2{}{}'.format(rigNS, fkEnd, orient), '{}FK{}{}'.format(rigNS, fkEnd, orient), mo=0)
        cmds.parent(cons01, cons02, cons03, delGrp)
        if toesJoint:
            if cmds.objExists('{}IK{}{}.roll'.format(rigNS, key, orient)):
                cmds.setAttr('{}IK{}{}.roll'.format(rigNS, key, orient), 0)
                cmds.setAttr('{}Roll{}{}.translate'.format(rigNS, value[3], orient), 0, 0, 0)
                cmds.setAttr('{}Roll{}{}.rotate'.format(rigNS, value[3], orient), 0, 0, 0)
            cons04 = cmds.orientConstraint('{}IKX2{}{}'.format(rigNS, value[3], orient), '{}FK{}{}'.format(rigNS, value[3], orient), mo=0)
            cmds.parent(cons04, delGrp)
        for item in value:
            fkCtrls.append(item)

    return fkCtrls, ikCtrls

def _joint_name(node):
    return node.rsplit('|', 1)[-1].rsplit(':', 1)[-1]


def _joint_map(root):
    roots = cmds.ls(root, type='joint', long=True) or []
    if len(roots) != 1:
        raise ValueError(u'根骨骼不存在或不唯一：{}'.format(root))
    joints = cmds.ls(roots[0], dag=True, type='joint', long=True) or []
    result = {}
    for joint in joints:
        name = _joint_name(joint)
        if name in result:
            raise ValueError(u'骨骼层级中存在重复短名：{}'.format(name))
        result[name] = joint
    return result


def _world_matrix(node):
    return om.MMatrix(cmds.getAttr('{}.worldMatrix[0]'.format(node)))


def _rotation_matrix(matrix):
    return om.MTransformationMatrix(matrix).rotation(asQuaternion=True).asMatrix()


def _matrix_position(matrix):
    values = list(matrix)
    return om.MVector(values[12], values[13], values[14])


def _pose_matrix(rotation, position):
    values = list(rotation)
    values[12:15] = [position.x, position.y, position.z]
    return om.MMatrix(values)


def _read_bind_worlds(joints):
    """读取保存的绑定矩阵，不把当前动画帧当作参考姿势。"""
    wanted = set(joints)
    result = {}
    poses = set(cmds.listConnections(joints, source=True, destination=True, type='dagPose') or [])
    for pose in sorted(poses):
        if not cmds.getAttr('{}.bindPose'.format(pose)):
            continue
        for index in (cmds.getAttr('{}.members'.format(pose), multiIndices=True) or []):
            members = cmds.listConnections('{}.members[{}]'.format(pose, index),
                                           source=True, destination=False) or []
            if not members:
                continue
            paths = cmds.ls(members[0], long=True) or []
            if len(paths) == 1 and paths[0] in wanted:
                matrix = cmds.getAttr('{}.worldMatrix[{}]'.format(pose, index))
                if matrix:
                    result.setdefault(paths[0], om.MMatrix(matrix))
    # 有些FBX的dagPose不完整，蒙皮的逆绑定矩阵可补全加权骨骼。
    for joint in wanted - set(result):
        plugs = cmds.listConnections('{}.worldMatrix[0]'.format(joint), source=False,
                                     destination=True, plugs=True, type='skinCluster') or []
        for plug in plugs:
            if '.matrix[' not in plug:
                continue
            cluster, index = plug.split('.matrix[', 1)
            inverse_bind = cmds.getAttr('{}.bindPreMatrix[{}'.format(cluster, index))
            result[joint] = om.MMatrix(inverse_bind).inverse()
            break
    return result


def _limb_bone_names(main, limbs_dict, side):
    ctrl_sides, bone_sides, order = matchSide(main)
    if side not in ctrl_sides:
        raise ValueError(u'无法识别左右骨骼命名')
    marker = bone_sides[ctrl_sides.index(side)]
    def bone(key):
        return marker + limbs_dict[key] if order == 'before' else limbs_dict[key] + marker
    return {'Arm': [bone(key) for key in ('Shoulder', 'Elbow', 'Wrist')],
            'Leg': [bone(key) for key in ('Hip', 'Knee', 'Ankle', 'Toes')]}


def _leg_length_ratio(main, limbs_dict, source_rest, target_rest):
    source_length = target_length = 0.0
    for side in ('_L', '_R'):
        hip, knee, ankle = _limb_bone_names(main, limbs_dict, side)['Leg'][:3]
        for a, b in ((hip, knee), (knee, ankle)):
            source_length += (_matrix_position(source_rest[a]) - _matrix_position(source_rest[b])).length()
            target_length += (_matrix_position(target_rest[a]) - _matrix_position(target_rest[b])).length()
    if source_length < 1e-8 or target_length < 1e-8:
        raise ValueError(u'参考姿势腿长为零，请检查骨骼映射及参考帧')
    return target_length / source_length


def _joint_parent_name(joint, available):
    parents = cmds.listRelatives(joint, parent=True, fullPath=True) or []
    while parents:
        name = _joint_name(parents[0])
        if name in available and cmds.nodeType(parents[0]) == 'joint':
            return name
        parents = cmds.listRelatives(parents[0], parent=True, fullPath=True) or []
    return None


def _relative_dag_branches(node, reference):
    """返回到共同祖先的两条局部变换链，从叶节点向上排列。"""
    node_parts, reference_parts = (path.strip('|').split('|') for path in (node, reference))
    shared = 0
    for first, second in zip(node_parts, reference_parts):
        if first != second:
            break
        shared += 1
    return tuple(tuple('|' + '|'.join(parts[:end]) for end in range(len(parts), shared, -1))
                 for parts in (node_parts, reference_parts))


def _local_dag_product(branch):
    matrix = om.MMatrix()
    for node in branch:
        matrix *= om.MMatrix(cmds.getAttr(node + '.matrix'))
        matrix *= om.MMatrix(cmds.getAttr(node + '.offsetParentMatrix'))
    return matrix


def _read_reference_file_worlds(path, bone_names):
    """临时引用明确的源T/A姿势文件，读取矩阵后完整移除引用。"""
    if not path or not os.path.isfile(path):
        raise ValueError(u'请先选择存在的源参考骨架文件：{}'.format(path or ''))
    path = os.path.abspath(path).replace('\\', '/')
    extension = os.path.splitext(path)[1].lower()
    file_type = {'.fbx': 'FBX', '.ma': 'mayaAscii', '.mb': 'mayaBinary'}.get(extension)
    if not file_type:
        raise ValueError(u'源参考骨架文件仅支持FBX、MA、MB格式')
    if extension == '.fbx' and not cmds.pluginInfo('fbxmaya', q=True, loaded=True):
        cmds.loadPlugin('fbxmaya', quiet=True)
    namespace = '_fbxSourceRest'
    suffix = 1
    while cmds.namespace(exists=namespace):
        namespace = '_fbxSourceRest{}'.format(suffix)
        suffix += 1
    existing_refs = set(cmds.ls(type='reference') or [])
    original_time = cmds.currentTime(q=True)
    try:
        cmds.file(path, reference=True, type=file_type, namespace=namespace,
                   mergeNamespacesOnClash=False, executeScriptNodes=False)
        cmds.currentTime(0, update=True)
        members = cmds.namespaceInfo(namespace, listOnlyDependencyNodes=True, recurse=True) or []
        joints = cmds.ls(members, type='joint', long=True) if members else []
        roots = [joint for joint in (joints or []) if _joint_name(joint) == 'root']
        if len(roots) != 1:
            raise ValueError(u'源参考文件的root骨骼不存在或不唯一')
        skeleton = _joint_map(roots[0])
        missing = sorted(set(bone_names) - set(skeleton))
        if missing:
            raise ValueError(u'源参考文件缺少匹配骨骼：{}'.format(', '.join(missing[:12])))
        return {name: _world_matrix(skeleton[name]) for name in bone_names}
    finally:
        for reference in sorted(set(cmds.ls(type='reference') or []) - existing_refs):
            if not cmds.objExists(reference):
                continue
            filename = cmds.referenceQuery(reference, filename=True, withoutCopyNumber=True)
            if os.path.normcase(os.path.normpath(filename)) == os.path.normcase(os.path.normpath(path)):
                cmds.file(removeReference=True, referenceNode=reference)
        if cmds.namespace(exists=namespace):
            cmds.namespace(removeNamespace=namespace, mergeNamespaceWithRoot=True)
        cmds.currentTime(original_time, update=True)


def _source_axis_reference(source):
    """无绑定数据时只重建骨骼自身的零旋转轴向；位置用于测量段长，不作为T/A姿势。"""
    rotations = {}
    result = {}
    current = {name: _world_matrix(node) for name, node in source.items()}
    for name in sorted(source, key=lambda bone: source[bone].count('|')):
        node = source[name]
        parent = _joint_parent_name(node, source)
        axis = cmds.getAttr(node + '.rotateAxis')[0]
        orient = cmds.getAttr(node + '.jointOrient')[0]
        axis_rotation = om.MEulerRotation(*(math.radians(value) for value in axis)).asMatrix()
        joint_rotation = om.MEulerRotation(*(math.radians(value) for value in orient)).asMatrix()
        if parent:
            parent_rotation = rotations[parent]
        else:
            parents = cmds.listRelatives(node, parent=True, fullPath=True) or []
            parent_rotation = _rotation_matrix(_world_matrix(parents[0])) if parents else om.MMatrix()
        rotations[name] = axis_rotation * joint_rotation * parent_rotation
        if parent:
            local_offset = ((_matrix_position(current[name]) - _matrix_position(current[parent]))
                            * _rotation_matrix(current[parent]).inverse())
            position = local_offset * rotations[parent] + _matrix_position(result[parent])
        else:
            position = _matrix_position(current[name])
        result[name] = _pose_matrix(rotations[name], position)
    return result


def _pose_children(main, parents, common, limbs_dict):
    children = {name: [] for name in common}
    for name in common:
        parent = parents.get(name)
        if parent in common:
            children[parent].append(name)
    preferred = {}
    for side in ('_L', '_R'):
        for chain in _limb_bone_names(main, limbs_dict, side).values():
            for parent, child in zip(chain, chain[1:]):
                if parents.get(child) == parent:
                    preferred[parent] = child
    priorities = ('FKSpine', 'FKChest', 'FKNeck', 'FKHead', 'FKMiddleFinger', 'FKIndexFinger', 'FKThumbFinger')
    for name, candidates in children.items():
        if name not in preferred and candidates:
            preferred[name] = min(candidates, key=lambda child: (
                next((index for index, prefix in enumerate(priorities)
                      if main.get(child, '').startswith(prefix)), len(priorities)), child))
    return preferred


def _pose_frame(name, matrices, parents, primary_children, main, limbs_dict):
    child = primary_children.get(name)
    if child is None:
        return None
    origin = _matrix_position(matrices[name])
    forward = _matrix_position(matrices[child]) - origin
    if forward.length() < 1e-8:
        return None
    forward = forward.normal()
    role = main.get(name, '')
    side_bones = [_limb_bone_names(main, limbs_dict, side) for side in ('_L', '_R')]
    across = None
    if role == 'RootX_M' or role in ('Master', 'Master2', 'Pelvis'):
        across = (side_bones[0]['Leg'][0], side_bones[1]['Leg'][0])
    elif role.startswith(('FKSpine', 'FKChest', 'FKNeck')):
        across = (side_bones[0]['Arm'][0], side_bones[1]['Arm'][0])
    elif role.startswith('FKWrist'):
        marker = role.rsplit('_', 1)[-1]
        index = next((bone for bone, control in main.items() if control == 'FKIndexFinger1_' + marker), None)
        pinky = next((bone for bone, control in main.items() if control == 'FKPinkyFinger1_' + marker), None)
        if index in matrices and pinky in matrices:
            across = (index, pinky)
    candidates = []
    if across and all(bone in matrices for bone in across):
        candidates.append(_matrix_position(matrices[across[0]]) - _matrix_position(matrices[across[1]]))
    grandchild = primary_children.get(child)
    if grandchild is not None:
        candidates.append(_matrix_position(matrices[grandchild]) - _matrix_position(matrices[child]))
    parent = parents.get(name)
    if parent in matrices:
        candidates.append(origin - _matrix_position(matrices[parent]))
    # 几何弯曲平面退化时使用骨骼当前轴向，不让伸直肢体随机翻转。
    rotation = _rotation_matrix(matrices[name])
    candidates.extend(om.MVector(*axis) * rotation for axis in ((0, 1, 0), (0, 0, 1), (1, 0, 0)))
    for candidate in candidates:
        up = candidate - forward * (candidate * forward)
        if up.length() > 1e-5:
            up = up.normal()
            normal = (forward ^ up).normal()
            up = normal ^ forward
            return om.MMatrix([forward.x, forward.y, forward.z, 0,
                               up.x, up.y, up.z, 0,
                               normal.x, normal.y, normal.z, 0,
                               0, 0, 0, 1])
    return None


def _build_retarget_skeleton(main, limbs_dict, source_ns, target_ns, group, bake_range, options):
    source = _joint_map('{}root'.format(source_ns))
    target = _joint_map('{}root'.format(target_ns))
    required = {'root'}
    for side in ('_L', '_R'):
        for bones in _limb_bone_names(main, limbs_dict, side).values():
            required.update(bones)
    missing = sorted(required - (set(source) & set(target)))
    if missing:
        raise ValueError(u'体型适配缺少必要骨骼：{}'.format(', '.join(missing)))
    common = set(source) & set(target)
    align_pose = options.get('align_fbx_pose', True)
    source_parents = {name: _joint_parent_name(source[name], common) for name in common}
    target_parents = {name: _joint_parent_name(target[name], target) for name in target}
    # 当前目标绑定必须是控制器默认姿势，保证骨骼与控制器参考矩阵一致。
    target_rest = {name: _world_matrix(node) for name, node in target.items()}
    frame = options.get('reference_frame')
    reference_file = options.get('reference_file')
    if reference_file is not None:
        # 同一批动画只读取一次参考文件；缓存不改变源动画场景。
        cache_key = (os.path.abspath(reference_file), tuple(sorted(common)), cmds.currentUnit(q=True, linear=True))
        cache = options.setdefault('_reference_pose_cache', {})
        if cache_key not in cache:
            cache[cache_key] = _read_reference_file_worlds(reference_file, common)
        source_rest = cache[cache_key]
    elif frame is None:
        bind_worlds = _read_bind_worlds([source[name] for name in common])
        missing_bind = sorted(name for name in common if source[name] not in bind_worlds)
        if missing_bind:
            if not align_pose:
                raise ValueError(u'源骨架缺少绑定姿势：{}。请选择确实为T/A姿势的参考帧或参考骨架文件。'
                                 .format(', '.join(missing_bind[:12])))
            axes = _source_axis_reference(source)
            source_rest = {name: bind_worlds.get(source[name], axes[name]) for name in common}
            print(u'源FBX无完整绑定数据：使用骨骼自身轴向及每帧几何姿势对齐，不把动作首帧当作T/A姿势。')
        else:
            source_rest = {name: bind_worlds[source[name]] for name in common}
    else:
        cmds.currentTime(frame, update=True)
        try:
            source_rest = {name: _world_matrix(source[name]) for name in common}
        finally:
            cmds.currentTime(0, update=True)
    ratio = _leg_length_ratio(main, limbs_dict, source_rest, target_rest)
    keep_root = options.get('root_mode', 'Keep') == 'Keep'
    root_scale = ratio if options.get('scale_root') else 1.0
    source_rot = {name: _rotation_matrix(matrix) for name, matrix in source_rest.items()}
    target_rot = {name: _rotation_matrix(matrix) for name, matrix in target_rest.items()}
    rotation_offsets = {name: target_rot[name] * source_rot[name].inverse() for name in common}
    primary_children = _pose_children(main, target_parents, common, limbs_dict)
    pose_axis_offsets = {}
    if align_pose:
        for name in common - {'root'}:
            target_frame = _pose_frame(name, target_rest, target_parents, primary_children, main, limbs_dict)
            source_frame = _pose_frame(name, source_rest, source_parents, primary_children, main, limbs_dict)
            if target_frame is not None and source_frame is not None:
                # 校准骨骼几何轴向，保留FBX原始旋转（含绕骨骼自身的扭转），不逐帧重建弯曲平面。
                pose_axis_offsets[name] = target_rot[name] * target_frame.inverse() * source_frame * source_rot[name].inverse()
    local_offsets = {}
    for name, parent in target_parents.items():
        local_offsets[name] = ((_matrix_position(target_rest[name]) - _matrix_position(target_rest[parent]))
                               * target_rot[parent].inverse() if parent else _matrix_position(target_rest[name]))
    # 在任何IK/FK切换或约束创建之前缓存控制器默认位置。
    control_joints = {target_ns + name: name for name in target}
    control_joints.update({target_ns + ctrl: name for name, ctrl in main.items() if name in target})
    for side in ('_L', '_R'):
        for limb, bones in _limb_bone_names(main, limbs_dict, side).items():
            control_joints[target_ns + 'IK' + limb + side] = bones[2]
            if limb == 'Leg':
                control_joints[target_ns + 'IKToes' + side] = bones[3]
    rest_offsets = {}
    control_rest = {}
    for control, name in control_joints.items():
        if cmds.objExists(control):
            control_rest[control] = _world_matrix(control)
            clean_rest = _pose_matrix(target_rot[name], _matrix_position(target_rest[name]))
            rest_offsets[control] = list(control_rest[control] * clean_rest.inverse())
    for side in ('_L', '_R'):
        for limb in ('Arm', 'Leg'):
            control = target_ns + 'Pole' + limb + side
            if cmds.objExists(control):
                control_rest[control] = _world_matrix(control)
    left_grip = None
    if options.get('left_weapon_grip'):
        weapon = 'weapon_r'
        if weapon not in common or weapon not in main:
            raise ValueError(u'双手持武器需要源和目标都包含 weapon_r，且目标配置映射了这根骨骼。')
        arm = _limb_bone_names(main, limbs_dict, '_L')['Arm']
        wrist = arm[2]
        left_grip = {'weapon': target[weapon], 'arm': [target[bone] for bone in arm],
                     'branches': _relative_dag_branches(source[wrist], source[weapon]),
                     'axis': pose_axis_offsets.get(wrist, rotation_offsets[wrist]),
                     'weights': _left_grip_weights(bake_range, options.get('left_weapon_grip_ranges', '')),
                     'stretch': options.get('left_weapon_grip_stretch', False), 'samples': {}}
    namespace = '_fbxRetarget'
    suffix = 1
    while cmds.namespace(exists=namespace):
        namespace = '_fbxRetarget{}'.format(suffix)
        suffix += 1
    cmds.namespace(add=namespace)
    proxy_group = cmds.createNode('transform', name=namespace + ':skeleton_grp', parent=group)
    proxies = {}
    ordered = sorted(target, key=lambda name: target[name].count('|'))
    original_time = cmds.currentTime(q=True)
    source_samples, proxy_samples = {}, {}
    foot_drivers, foot_contacts = {}, {}
    ground_data = None
    weapon_drivers = {}
    weapon_bindings = {}
    try:
        for side in ('_L', '_R'):
            weapon = 'weapon' + side.lower()
            if weapon not in common or weapon not in main:
                continue
            hand = _limb_bone_names(main, limbs_dict, side)['Arm'][2]
            source_grip_rotation = source_rot[weapon] * source_rot[hand].inverse()
            target_grip_rotation = target_rot[weapon] * target_rot[hand].inverse()
            weapon_bindings[weapon] = (_relative_dag_branches(source[weapon], source[hand]),
                                       target_grip_rotation * source_grip_rotation.inverse())
            # 手腕本身的新位置、旋转与缩放由绑定计算，不叠加任何世界空间握持偏移。
            hand_driver = cmds.createNode('transform', name='retargetWeaponHand' + side, parent=proxy_group)
            cmds.setAttr(hand_driver + '.inheritsTransform', False)
            cmds.connectAttr(target[hand] + '.worldMatrix[0]', hand_driver + '.offsetParentMatrix')
            driver = cmds.createNode('transform', name='retargetWeaponGrip' + side, parent=hand_driver)
            cmds.setAttr(driver + '.rotateOrder', cmds.getAttr(target[weapon] + '.rotateOrder'))
            weapon_drivers[weapon] = driver
        for name in ordered:
            parent = proxies[target_parents[name]] if target_parents[name] else proxy_group
            node = cmds.createNode('joint', name=namespace + ':' + name, parent=parent)
            proxies[name] = node
            cmds.setAttr(node + '.rotateOrder', cmds.getAttr(target[name] + '.rotateOrder'))
            cmds.setAttr(node + '.segmentScaleCompensate', False)
            cmds.xform(node, worldSpace=True,
                       matrix=list(_pose_matrix(target_rot[name], _matrix_position(target_rest[name]))))
        up_index = {'x': 0, 'y': 1, 'z': 2}[cmds.upAxis(q=True, axis=True)]
        moving_bones = {name for name, ctrl in main.items()
                        if ctrl in ('RootX_M', 'Master', 'Master2', 'Pelvis') or 'weapon' in name.lower()}
        for sample in range(int(bake_range[0]), int(bake_range[1]) + 1):
            cmds.currentTime(sample, update=True)
            source_world = {name: _world_matrix(source[name]) for name in common}
            source_samples[sample] = source_world
            if left_grip:
                wrist_branch, weapon_branch = left_grip['branches']
                grip = _local_dag_product(wrist_branch) * _local_dag_product(weapon_branch).inverse()
                left_grip['samples'][sample] = _pose_matrix(left_grip['axis'] * _rotation_matrix(grip),
                                                           _matrix_position(grip))
            current_rot = {name: _rotation_matrix(matrix) for name, matrix in source_world.items()}
            pose_rotations = {name: offset_matrix * current_rot[name]
                              for name, offset_matrix in pose_axis_offsets.items()}
            proxy_world = {}
            for name in ordered:
                parent = target_parents[name]
                rotation = (pose_rotations.get(name, rotation_offsets[name] * current_rot[name]) if name in common
                            else target_rot[name] * target_rot[parent].inverse() * _rotation_matrix(proxy_world[parent])
                            if parent else target_rot[name])
                offset = om.MVector(local_offsets[name])
                if name == 'root':
                    # 文件已在同一Maya世界坐标中，骨骼轴向差不能再次旋转世界位移。
                    delta = _matrix_position(source_world[name]) - _matrix_position(source_rest[name])
                    if not options.get('copy_root_vertical', True):
                        components = [delta.x, delta.y, delta.z]
                        components[up_index] = 0
                        delta = om.MVector(*components)
                    position = _matrix_position(target_rest[name]) + (om.MVector() if keep_root else delta * root_scale)
                    if keep_root:
                        rotation = target_rot[name]
                elif parent:
                    source_parent = source_parents.get(name)
                    if align_pose and main.get(name) == 'RootX_M' and source_parent is not None:
                        # 骨盆用FBX相对父骨骼的实际高度，避免将下蹲首帧映射成站立基准后重复加高度。
                        position = (_matrix_position(proxy_world[parent])
                                    + (_matrix_position(source_world[name]) - _matrix_position(source_world[source_parent])) * ratio)
                        if keep_root:
                            # root保留绑定原位，源整体位移通过骨盆承接，和腿部体型比例一致。
                            position += (_matrix_position(source_world['root'])
                                         - _matrix_position(source_rest['root'])) * ratio
                        proxy_world[name] = _pose_matrix(rotation, position)
                        cmds.xform(proxies[name], worldSpace=True, matrix=list(proxy_world[name]))
                        continue
                    if name in moving_bones and source_parent is not None and parent in common:
                        current_local = ((_matrix_position(source_world[name]) - _matrix_position(source_world[source_parent]))
                                         * current_rot[source_parent].inverse())
                        rest_local = ((_matrix_position(source_rest[name]) - _matrix_position(source_rest[source_parent]))
                                      * source_rot[source_parent].inverse())
                        delta = (current_local - rest_local) * source_rot[source_parent] * target_rot[parent].inverse()
                        offset += delta * (1.0 if 'weapon' in name.lower() else ratio)
                    position = offset * _rotation_matrix(proxy_world[parent]) + _matrix_position(proxy_world[parent])
                else:
                    position = _matrix_position(target_rest[name])
                proxy_world[name] = _pose_matrix(rotation, position)
                cmds.xform(proxies[name], worldSpace=True, matrix=list(proxy_world[name]))
            proxy_samples[sample] = proxy_world
            cmds.setKeyframe(list(proxies.values()), attribute=['translate', 'rotate'], time=(sample, sample))
            for weapon, ((weapon_branch, hand_branch), weapon_axes) in weapon_bindings.items():
                grip = _local_dag_product(weapon_branch) * _local_dag_product(hand_branch).inverse()
                # 平移直接复制源手腕空间原值；参考轴差只用于旋转，不作用到握持位置。
                local_pose = _pose_matrix(weapon_axes * _rotation_matrix(grip), _matrix_position(grip))
                cmds.xform(weapon_drivers[weapon], objectSpace=True, matrix=list(local_pose))
                cmds.setKeyframe(weapon_drivers[weapon], attribute=['translate', 'rotate'], time=(sample, sample))
        if align_pose and options.get('foot_lock', True):
            foot_drivers, foot_contacts = _build_foot_lock_drivers(
                main, limbs_dict, source_samples, proxy_samples, target_rest,
                target_parents, proxies, proxy_group, ratio, up_index,
                grounding=options.get('foot_ground', True))
            if options.get('foot_ground', True):
                cmds.currentTime(original_time, update=True)
                ground_data = _prepare_ground_data(main, limbs_dict, target_ns, target_rest,
                                                   source_samples, foot_contacts, ratio, up_index, options)
        animated_nodes = list(proxies.values()) + list(weapon_drivers.values())
        curves = cmds.listConnections([node + '.' + attr for node in animated_nodes
                                       for attr in ('rotateX', 'rotateY', 'rotateZ')],
                                      source=True, destination=False, type='animCurve') or []
        if curves:
            cmds.filterCurve(list(set(curves)))
        cmds.keyTangent(animated_nodes, e=True, itt='linear', ott='linear')
        cmds.setAttr(proxy_group + '.visibility', False)
    except Exception:
        cmds.delete(proxy_group)
        cmds.namespace(removeNamespace=namespace, mergeNamespaceWithRoot=True)
        raise
    finally:
        cmds.currentTime(original_time, update=True)
    print(u'中间骨架：{}，腿长比例：{:.4f}，root模式：{}'.format(namespace, ratio, options.get('root_mode', 'Keep')))
    return {'namespace': namespace + ':', 'proxies': proxies, 'rest_offsets': rest_offsets,
            'target_rest': target_rest, 'control_rest': control_rest, 'bake_range': bake_range,
            'foot_drivers': foot_drivers, 'foot_contacts': foot_contacts, 'leg_ratio': ratio,
            'ground': ground_data, 'weapon_drivers': weapon_drivers, 'left_grip': left_grip,
            'body_proxy': proxies.get(next((bone for bone, ctrl in main.items() if ctrl == 'RootX_M'), None)),
            'leg_chains': {side: _limb_bone_names(main, limbs_dict, side)['Leg'] for side in ('_L', '_R')}}


def _prepare_ground_data(main, limbs_dict, target_ns, target_rest, source_samples,
                         contacts, ratio, up_index, options):
    """在目标默认姿势中读取鞋底顶点；无模型时使用脚踝、脚掌的参考离地偏移。"""
    from maya.api import OpenMayaAnim as oma
    height = float(options.get('ground_height', 0.0))
    gap = max(0.0, float(options.get('ground_gap', 0.2)))
    patches, landmarks, clearance = {}, {}, {}
    vertices_cache = {}
    for side in ('_L', '_R'):
        bones = _limb_bone_names(main, limbs_dict, side)['Leg']
        feet = bones[2:]
        names = [target_ns + bone for bone in feet]
        clusters = set(cmds.listConnections(names, source=False, destination=True, type='skinCluster') or [])
        patches[side] = {}
        for cluster in sorted(clusters):
            selection = om.MSelectionList()
            selection.add(cluster)
            skin = oma.MFnSkinCluster(selection.getDependNode(0))
            # getWeights使用物理索引；移除过影响骨骼的skinCluster可能有逻辑索引空洞。
            influences = {_joint_name(path.fullPathName()): index
                          for index, path in enumerate(skin.influenceObjects())}
            for mesh in cmds.skinCluster(cluster, q=True, geometry=True) or []:
                selection = om.MSelectionList()
                selection.add(mesh)
                path = selection.getDagPath(0)
                mesh_name = path.fullPathName()
                if mesh_name not in vertices_cache:
                    vertices_cache[mesh_name] = om.MFnMesh(path).getPoints(om.MSpace.kWorld)
                vertices = vertices_cache[mesh_name]
                component_fn = om.MFnSingleIndexedComponent()
                component = component_fn.create(om.MFn.kMeshVertComponent)
                component_fn.setCompleteData(len(vertices))
                weights = [skin.getWeights(path, component, influences[bone])
                           for bone in feet if bone in influences]
                selected = [index for index in range(len(vertices))
                            if sum(values[index] for values in weights) >= 0.5]
                if not selected:
                    continue
                # 使用整只脚的顶点，翻转或滚脚时最低点可能来自参考姿势中的脚尖上表面。
                patches[side].setdefault(mesh_name, set()).update(selected)
        patches[side] = {name: sorted(indices) for name, indices in patches[side].items()}
        landmarks[side] = []
        for bone in feet:
            position = _matrix_position(target_rest[bone])
            reference = list(position)
            # 参考鞋底偏移与用户指定地面高度分离，以允许地面在任意世界高度。
            reference[up_index] = list(_matrix_position(target_rest['root']))[up_index]
            local = (om.MVector(*reference) - position) * _rotation_matrix(target_rest[bone]).inverse()
            landmarks[side].append((target_ns + bone, list(local)))
        floors = {bone: min(list(_matrix_position(sample[bone]))[up_index]
                            for sample in source_samples.values()) for bone in feet}
        clearance[side] = {
            frame: (0.0 if frame in contacts.get(side, {}) else
                    max(0.0, min(list(_matrix_position(sample[bone]))[up_index] - floors[bone]
                                 for bone in feet)) * ratio)
            for frame, sample in source_samples.items()}
    print(u'鞋底校准：{}'.format(', '.join(u'{} {}个顶点'.format(side, sum(len(indices) for indices in patches[side].values()))
                                         if patches[side] else u'{} 使用骨架参考偏移'.format(side) for side in patches)))
    return {'up_index': up_index, 'height': height, 'gap': gap, 'patches': patches,
            'landmarks': landmarks, 'clearance': clearance}


def _ground_sole_heights(ground):
    """读取实际变形后的鞋底高度，按网格缓存，避免左右脚重复求值。"""
    up_index = ground['up_index']
    cache, result = {}, {}
    for side, meshes in ground['patches'].items():
        if meshes:
            points = []
            for mesh, indices in meshes.items():
                if mesh not in cache:
                    selection = om.MSelectionList()
                    selection.add(mesh)
                    cache[mesh] = om.MFnMesh(selection.getDagPath(0)).getPoints(om.MSpace.kWorld)
                points.extend(list(cache[mesh][index])[up_index] for index in indices)
            result[side] = min(points)
        else:
            result[side] = min(list(om.MPoint(*local) * _pose_matrix(_rotation_matrix(_world_matrix(joint)),
                                                                  _matrix_position(_world_matrix(joint))))[up_index]
                               for joint, local in ground['landmarks'][side])
    return result


def _correct_ground_clearance(data):
    """校准身体的鞋底基准，再贴地修正IK高度，不改变水平防滑或root。"""
    if not data or not data.get('ground') or not data.get('foot_drivers'):
        return
    ground, drivers = data['ground'], data['foot_drivers']
    up_index = ground['up_index']
    original_time = cmds.currentTime(q=True)
    largest_lift = 0.0
    body_lift = 0.0
    try:
        reference_frames = sorted({frame for contacts in data.get('foot_contacts', {}).values() for frame in contacts})
        if reference_frames and data.get('body_proxy'):
            reference_frame = reference_frames[0]
            cmds.currentTime(reference_frame, update=True)
            heights = _ground_sole_heights(ground)
            active = [side for side in drivers if reference_frame in data['foot_contacts'].get(side, {})]
            body_lift = max(0.0, sum(ground['height'] + ground['gap'] - heights[side] for side in active) / len(active))
            if body_lift > 0.001:
                delta = [0.0, 0.0, 0.0]
                delta[up_index] = body_lift
                nodes = [data['body_proxy']] + data.get('pole_drivers', [])
                nodes += [node for items in drivers.values() for node in items.values()]
                for frame in range(int(data['bake_range'][0]), int(data['bake_range'][1]) + 1):
                    cmds.currentTime(frame, update=True)
                    _translate_ground_nodes(nodes, om.MVector(*delta), frame)
        ground['body_height_offset'] = body_lift
        for frame in range(int(data['bake_range'][0]), int(data['bake_range'][1]) + 1):
            cmds.currentTime(frame, update=True)
            for _ in range(5):
                heights = _ground_sole_heights(ground)
                lifts = {}
                for side in drivers:
                    adjustment = ground['height'] + ground['gap'] + ground['clearance'][side][frame] - heights[side]
                    planted = frame in data.get('foot_contacts', {}).get(side, {})
                    lifts[side] = adjustment if planted else max(0.0, adjustment)
                if max((abs(value) for value in lifts.values()), default=0.0) <= 0.001:
                    break
                for side, lift in lifts.items():
                    if abs(lift) <= 0.001:
                        continue
                    largest_lift = max(largest_lift, abs(lift))
                    delta = [0.0, 0.0, 0.0]
                    delta[up_index] = lift
                    _translate_ground_nodes(list(drivers[side].values()), om.MVector(*delta), frame)
                if data.get('body_proxy'):
                    worlds = {name: _world_matrix(node) for name, node in data['proxies'].items()}
                    requests = [(data['leg_chains'][side], _matrix_position(_world_matrix(items[data['leg_chains'][side][2]])))
                                for side, items in drivers.items() if frame in data['foot_contacts'].get(side, {})]
                    shift = _reachable_pelvis_shift(worlds, requests, data['target_rest'])
                    if shift.length() > 1e-6:
                        _translate_ground_nodes([data['body_proxy']] + data.get('pole_drivers', []), shift, frame)
            heights = _ground_sole_heights(ground)
            if any(heights[side] < ground['height'] + ground['gap']
                   + ground['clearance'][side][frame] - 0.01 for side in drivers):
                raise ValueError(u'第{}帧鞋底贴地修正未收敛，请检查脚部IK是否可用或地面高度是否过高。'.format(frame))
        for items in drivers.values():
            cmds.keyTangent(list(items.values()), e=True, attribute='translate', itt='linear', ott='linear')
    finally:
        cmds.currentTime(original_time, update=True)
    print(u'鞋底贴地修正完成：地面高度 {:.3f}，鞋底间隙 {:.3f}，身体基准上移 {:.3f}，最大单次脚部调整 {:.3f}'.format(
        ground['height'], ground['gap'], body_lift, largest_lift))


def _translate_ground_nodes(nodes, delta, frame):
    for node in set(nodes):
        position = om.MVector(*cmds.xform(node, q=True, worldSpace=True, translation=True)) + delta
        cmds.xform(node, worldSpace=True, translation=list(position))
        cmds.setKeyframe(node, attribute='translate', time=(frame, frame))


def _source_foot_contacts(samples, bones, leg_length, up_index):
    """寻找低位、慢速支撑段；踝或脚掌作为支点，避免把滚脚误判成滑步。"""
    frames = sorted(samples)
    points = {bone: [_matrix_position(samples[frame][bone]) for frame in frames] for bone in bones[2:]}
    valid, speeds = {}, {}
    for bone, positions in points.items():
        heights = [list(point)[up_index] for point in positions]
        floor = min(heights)
        speed = [max((positions[index] - positions[neighbor]).length()
                     for neighbor in (max(0, index - 1), min(len(frames) - 1, index + 1)))
                 for index in range(len(frames))]
        speeds[bone] = speed
        valid[bone] = [height <= floor + leg_length * 0.035 and velocity <= leg_length * 0.003
                       for height, velocity in zip(heights, speed)]
    contacts = {}
    index = 0
    while index < len(frames):
        candidates = [bone for bone in points if all(valid[bone][j]
                      for j in range(index, min(index + 3, len(frames))))
                      and index + 2 < len(frames)]
        if not candidates:
            index += 1
            continue
        bone = min(candidates, key=lambda name: sum(speeds[name][index:index + 3]))
        end = index + 1
        while end < len(frames) and valid[bone][end]:
            end += 1
        for j in range(index, end):
            contacts[frames[j]] = (bone, frames[index], frames[end - 1])
        index = end
    # 滚脚时支点速度会短暂升高；低位的两帧间隙继续传递源轨迹，避免补偿先释放又恢复。
    intervals = sorted(set(contacts.values()), key=lambda item: item[1])
    for previous, following in zip(intervals, intervals[1:]):
        bone, start, end = previous
        gap = following[1] - end - 1
        if 0 < gap <= 2:
            indices = [frames.index(frame) for frame in range(end + 1, following[1])]
            floor = min(list(point)[up_index] for point in points[bone])
            if all(list(points[bone][index])[up_index] <= floor + leg_length * 0.035 for index in indices):
                for frame in range(start, following[1]):
                    contacts[frame] = (bone, start, following[1] - 1)
    return contacts


def _reachable_pelvis_shift(worlds, requests, target_rest):
    """最小幅度调整身体，避免支撑目标超出腿长而被IK拉长或截断。"""
    shift = om.MVector()
    for _ in range(12):
        previous = om.MVector(shift)
        for bones, end in requests:
            lengths = [(_matrix_position(target_rest[b]) - _matrix_position(target_rest[a])).length()
                       for a, b in zip(bones[:2], bones[1:3])]
            start = _matrix_position(worlds[bones[0]]) + shift
            direction = start - end
            distance = direction.length()
            maximum = sum(lengths) * (1 - 1e-6)
            minimum = abs(lengths[0] - lengths[1]) + 1e-5
            if distance > maximum:
                shift += direction.normal() * (maximum - distance)
            elif 1e-8 < distance < minimum:
                shift += direction.normal() * (minimum - distance)
        if (shift - previous).length() < 1e-6:
            break
    return shift


def _build_foot_lock_drivers(main, limbs_dict, source_samples, proxy_samples, target_rest,
                           parents, proxies, group, ratio, up_index, grounding=False):
    """在源支撑段传递支点轨迹；离地后平滑释放，腿部由IK保持长度。"""
    frames = sorted(source_samples)
    chains, contacts, drivers = {}, {}, {}
    for side in ('_L', '_R'):
        bones = _limb_bone_names(main, limbs_dict, side)['Leg']
        length = sum((_matrix_position(source_samples[frames[0]][b])
                      - _matrix_position(source_samples[frames[0]][a])).length()
                     for a, b in zip(bones[:2], bones[1:3]))
        intervals = _source_foot_contacts(source_samples, bones, length, up_index)
        if not intervals and not grounding:
            continue
        chains[side], contacts[side] = bones, intervals
        drivers[side] = {bone: cmds.createNode('transform', name='retargetFootPlant', parent=group)
                         for bone in bones[2:]}
    if not drivers:
        return {}, {}
    pelvis = next((bone for bone, ctrl in main.items() if ctrl == 'RootX_M'), None)
    descendants = set()
    for name in proxies:
        ancestor = name
        while ancestor is not None:
            if ancestor == pelvis:
                descendants.add(name)
                break
            ancestor = parents.get(ancestor)
    offsets = {side: om.MVector() for side in chains}
    anchors = {}
    release = {side: 0 for side in chains}
    for frame in frames:
        worlds = proxy_samples[frame]
        requests, targets, constrained = [], {}, set()
        for side, bones in chains.items():
            contact = contacts[side].get(frame)
            if contact is not None:
                support, start, end = contact
                if frame == start:
                    anchors[side] = _matrix_position(worlds[support]) + offsets[side]
                desired = (anchors[side] + (_matrix_position(source_samples[frame][support])
                           - _matrix_position(source_samples[start][support])) * ratio)
                offsets[side] = desired - _matrix_position(worlds[support])
                release[side] = 0
                constrained.add(side)
            elif offsets[side].length() > 1e-8:
                release[side] += 1
                # 四帧平滑释放累积的补偿，不在抬脚时突然跳回FK位置。
                if release[side] == 1:
                    anchors[side] = om.MVector(offsets[side])
                t = min(1.0, release[side] / 4.0)
                offsets[side] = anchors[side] * (1 - t * t * (3 - 2 * t))
                if t < 1:
                    constrained.add(side)
            targets[side] = {bone: _matrix_position(worlds[bone]) + offsets[side] for bone in bones[2:]}
            if side in constrained:
                requests.append((bones, targets[side][bones[2]]))
        shift = _reachable_pelvis_shift(worlds, requests, target_rest)
        if shift.length() > 1e-8:
            for name in descendants:
                worlds[name] = _pose_matrix(_rotation_matrix(worlds[name]), _matrix_position(worlds[name]) + shift)
            for side in chains:
                if side not in constrained:
                    targets[side] = {bone: position + shift for bone, position in targets[side].items()}
        cmds.currentTime(frame, update=True)
        for name in descendants:
            cmds.xform(proxies[name], worldSpace=True, matrix=list(worlds[name]))
        cmds.setKeyframe([proxies[name] for name in descendants], attribute=['translate', 'rotate'], time=(frame, frame))
        for side, bones in chains.items():
            for bone, node in drivers[side].items():
                matrix = _pose_matrix(_rotation_matrix(worlds[bone]), targets[side][bone])
                cmds.xform(node, worldSpace=True, matrix=list(matrix))
                cmds.setKeyframe(node, attribute=['translate', 'rotate'], time=(frame, frame))
    for items in drivers.values():
        cmds.keyTangent(list(items.values()), e=True, itt='linear', ott='linear')
        curves = cmds.listConnections(list(items.values()), source=True, destination=False, type='animCurveTA') or []
        if curves:
            cmds.filterCurve(list(set(curves)))
    print(u'支撑脚防滑：{}，按源支点轨迹驱动IK并保持目标腿长'.format(', '.join(sorted(drivers))))
    return drivers, contacts


def _pole_position(start, middle, end, fallback, distance):
    axis = end - start
    if axis.length() < 1e-8:
        raise ValueError(u'极向量计算失败：肢体首尾位置重合')
    unit = axis.normal()
    bend = middle - (start + unit * ((middle - start) * unit))
    if bend.length() < 1e-5:
        bend = fallback - unit * (fallback * unit)
    if bend.length() < 1e-8:
        seed = om.MVector(0, 1, 0) if abs(unit.y) < 0.9 else om.MVector(1, 0, 0)
        bend = seed - unit * (seed * unit)
    direction = bend.normal()
    return middle + direction * distance, direction


def _retarget_limb_controls(main, limbs_dict, target_ns, side, group, data):
    proxies, offsets = data['proxies'], data['rest_offsets']
    fk_names, ik_controls = [], []
    original_time = cmds.currentTime(q=True)
    try:
        for limb, bones in _limb_bone_names(main, limbs_dict, side).items():
            planted = data.get('foot_drivers', {}).get(side, {}) if limb == 'Leg' else {}
            blend = '{}FKIK{}{}.FKIKBlend'.format(target_ns, limb, side)
            if not cmds.objExists(blend):
                raise ValueError(u'目标绑定缺少IK/FK切换属性：{}'.format(blend))
            cmds.setAttr(blend, 10 if planted else 0)
            for bone in bones:
                if bone not in main:
                    raise ValueError(u'骨骼没有FK控制器映射：{}'.format(bone))
                control = target_ns + main[bone]
                aglinOrder(target_ns + bone, proxies[bone], control, group, offsets, rotation_only=True)
                fk_names.append(main[bone].split('_')[0].replace('FK', '', 1))
            ik = '{}IK{}{}'.format(target_ns, limb, side)
            ik_controls.append(ik)
            if limb == 'Arm' and side == '_L' and data.get('left_grip'):
                # 这个IK控制器和极向量稍后使用修正后的右手武器，而不是中间骨架。
                ik_controls.append(target_ns + 'PoleArm_L')
                continue
            aglinOrder(target_ns + bones[2], planted.get(bones[2], proxies[bones[2]]), ik, group, offsets)
            if limb == 'Leg':
                toes = target_ns + 'IKToes' + side
                if cmds.objExists(toes):
                    aglinOrder(target_ns + bones[3], planted.get(bones[3], proxies[bones[3]]), toes, group, offsets)
                    ik_controls.append(toes)
            pole = '{}Pole{}{}'.format(target_ns, limb, side)
            if pole not in data['control_rest']:
                raise ValueError(u'目标绑定缺少极向量控制器：{}'.format(pole))
            rest_positions = [_matrix_position(data['target_rest'][bone]) for bone in bones[:3]]
            fallback = _matrix_position(data['control_rest'][pole]) - rest_positions[1]
            local_fallback = fallback * _rotation_matrix(data['target_rest'][bones[0]]).inverse()
            length = ((rest_positions[1] - rest_positions[0]).length()
                      + (rest_positions[2] - rest_positions[1]).length())
            if length < 1e-8:
                raise ValueError(u'目标参考姿势肢体长度为零：{}{}'.format(limb, side))
            driver = cmds.createNode('transform', name='retargetPole', parent=group)
            data.setdefault('pole_drivers', []).append(driver)
            for sample in range(int(data['bake_range'][0]), int(data['bake_range'][1]) + 1):
                cmds.currentTime(sample, update=True)
                positions = [_matrix_position(_world_matrix(proxies[bone])) for bone in bones[:3]]
                if planted:
                    positions[2] = _matrix_position(_world_matrix(planted[bones[2]]))
                fallback = local_fallback * _rotation_matrix(_world_matrix(proxies[bones[0]]))
                position, fallback = _pole_position(*positions, fallback=fallback, distance=length * 0.5)
                cmds.xform(driver, worldSpace=True, translation=(position.x, position.y, position.z))
                cmds.setKeyframe(driver, attribute='translate', time=(sample, sample))
            cmds.keyTangent(driver, e=True, itt='linear', ott='linear')
            constraint = cmds.pointConstraint(driver, pole, mo=False)
            cmds.parent(constraint, group)
            ik_controls.append(pole)
    finally:
        cmds.currentTime(original_time, update=True)
    return fk_names, ik_controls


def _left_grip_weights(bake_range, ranges):
    first, last = (int(frame) for frame in bake_range)
    if not ranges.strip():
        return dict.fromkeys(range(first, last + 1), 10.0)
    active = set()
    for entry in ranges.replace(u'，', ',').split(','):
        match = re.fullmatch(r'\s*(-?\d+)\s*-\s*(-?\d+)\s*', entry)
        if not match or int(match[1]) > int(match[2]):
            raise ValueError(u'左手跟随帧段格式错误：{}。示例：20-50,70-120。'.format(entry))
        active.update(range(max(first, int(match[1])), min(last, int(match[2])) + 1))
    if not active:
        raise ValueError(u'左手跟随帧段不在源动作范围内（{}-{}，60fps）。'.format(first, last))
    weights = dict.fromkeys(range(first, last + 1), 0.0)
    for start in sorted(frame for frame in active if frame - 1 not in active):
        end = start
        while end + 1 in active:
            end += 1
        # 仅在指定段内淡入和淡出；短段也至少留一帧全IK。
        fade = min(2, (end - start) // 2)
        for frame in range(start, end + 1):
            entry = frame - start + 1 if start > first else fade + 1
            exit = end - frame + 1 if end < last else fade + 1
            weights[frame] = 10.0 * min(entry, exit, fade + 1) / (fade + 1)
    return weights


def _apply_left_weapon_grip(data, target_ns, group):
    if not data or not data.get('left_grip'):
        return
    grip = data['left_grip']
    ik, pole, blend = (target_ns + name for name in ('IKArm_L', 'PoleArm_L', 'FKIKArm_L.FKIKBlend'))
    if ik not in data['rest_offsets'] or pole not in data['control_rest']:
        raise ValueError(u'双手持武器需要目标绑定提供左臂IK及极向量控制器。')
    stretch = ik + '.stretchy'
    if grip['stretch'] and (not cmds.objExists(stretch) or not cmds.getAttr(stretch, settable=True)):
        raise ValueError(u'目标绑定没有可用的左臂伸缩属性：{}'.format(stretch))
    rest_elbow = data['target_rest'][_joint_name(grip['arm'][1])]
    fallback = _matrix_position(data['control_rest'][pole]) - _matrix_position(rest_elbow)
    # 右腕 → 实际 weapon_r → 左腕IK。仅写武器空间的源轨迹，不驱动右腕/武器。
    anchor = cmds.createNode('transform', name='retargetLeftGripSpace', parent=group)
    cmds.setAttr(anchor + '.inheritsTransform', False)
    cmds.connectAttr(grip['weapon'] + '.worldMatrix[0]', anchor + '.offsetParentMatrix')
    wrist = cmds.createNode('transform', name='retargetLeftGripWrist', parent=anchor)
    cmds.setAttr(wrist + '.rotateOrder', cmds.getAttr(ik + '.rotateOrder'))
    pole_driver = cmds.createNode('transform', name='retargetLeftGripPole', parent=group)
    original_time = cmds.currentTime(q=True)
    unreachable = []
    try:
        # 肩、肘、腕此时仍是原FK。把原弯肘方向转到新的肩腕方向，避免改变肘的弯曲侧。
        for frame, local in grip['samples'].items():
            cmds.currentTime(frame, update=True)
            cmds.xform(wrist, objectSpace=True, matrix=list(local))
            cmds.setKeyframe(wrist, attribute=['translate', 'rotate'], time=frame)
            start, middle, end = [_matrix_position(_world_matrix(node)) for node in grip['arm']]
            fk_axis = end - start
            wanted_axis = _matrix_position(_world_matrix(wrist)) - start
            upper, lower = (middle - start).length(), (end - middle).length()
            length = upper + lower
            if grip['weights'][frame] == 10.0 and wanted_axis.length() > length + 0.05:
                unreachable.append((frame, wanted_axis.length() - length))
            if fk_axis.length() < 1e-8:
                fk_axis = wanted_axis if wanted_axis.length() >= 1e-8 else om.MVector(1, 0, 0)
            _, bend = _pole_position(start, middle, start + fk_axis, fallback, length * 0.5)
            if wanted_axis.length() < 1e-8:
                wanted_axis = fk_axis
            direction = bend.rotateBy(fk_axis.rotateTo(wanted_axis))
            position = start + wanted_axis.normal() * upper + direction * length
            cmds.xform(pole_driver, worldSpace=True, translation=list(position))
            cmds.setKeyframe(pole_driver, attribute='translate', time=frame)
        cmds.filterCurve(wrist)
        cmds.keyTangent(wrist, e=True, itt='linear', ott='linear')
        cmds.keyTangent(pole_driver, e=True, itt='linear', ott='linear')
        aglinOrder(grip['arm'][2], wrist, ik, group, data['rest_offsets'])
        cmds.parent(cmds.pointConstraint(pole_driver, pole, mo=False), group)
        weights = grip['weights']
        if all(weight == 10.0 for weight in weights.values()):
            cmds.setAttr(blend, 10.0)
        else:
            for frame, weight in weights.items():
                cmds.setKeyframe(blend, time=frame, value=weight, inTangentType='linear', outTangentType='linear')
        if grip['stretch']:
            # ADV 按实际距离伸缩。FK 帧即使仍有 IK 轨迹，FK 骨长也不受影响。
            cmds.setAttr(stretch, 10.0)
        if unreachable and not grip['stretch']:
            frame, excess = max(unreachable, key=lambda item: item[1])
            cmds.warning(u'左手辅助握持：{}个全IK帧超出目标手臂长度，最长在第{}帧差 {:.2f}（场景长度单位）。'
                         .format(len(unreachable), frame, excess))
    finally:
        cmds.currentTime(original_time, update=True)


def _cleanup_retarget(data):
    if data and cmds.namespace(exists=data['namespace'].rstrip(':')):
        cmds.namespace(removeNamespace=data['namespace'].rstrip(':'), mergeNamespaceWithRoot=True)


def _fbx_source_skeleton(path):
    """Resolve the actual FBX reference, including any nested namespace, before baking."""
    ref = cmds.file(path, query=True, referenceNode=True)
    if not ref:
        raise ValueError(u'源 FBX 没有创建引用：{}'.format(path))
    for attempt in range(2):
        if attempt:
            cmds.warning(u'源 FBX 未读到 root 骨架，重新加载一次：{}'.format(path))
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
            raise ValueError(u'源 FBX 含多个 root 骨架，无法唯一匹配：{}，{}'.format(
                path, ', '.join(ns for ns, _ in candidates)))
    raise ValueError(u'重载后仍未找到源 FBX 的 root 骨架：{}，引用 {}，已加载 {}，节点数 {}，关节数 {}'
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


def _source_bake_range(joints):
    """补帧前读取源骨骼的时间曲线，包括动画层；范围向外取整并保留第0帧。"""
    if not joints:
        raise ValueError(u'未找到源动画骨骼，无法确定烘焙范围')
    history = cmds.listHistory(joints, pruneDagObjects=True) or []
    curves = cmds.ls(history, type='animCurve') if history else []
    # 驱动关键帧使用 animCurveU*，它们的输入不是时间，不能作为帧范围。
    time_curves = [curve for curve in (curves or [])
                   if cmds.nodeType(curve).startswith('animCurveT')]
    times = cmds.keyframe(time_curves, q=True, tc=True) if time_curves else []
    if not times:
        cmds.warning(u'源骨骼没有时间关键帧，按静态姿势仅烘焙第0帧')
        return 0, 0
    return min(0, math.floor(min(times))), max(0, math.ceil(max(times)))


def _prune_export_joints(root, export_bones):
    """只删除无用骨骼，保留导出骨骼到根节点之间的完整祖先链。"""
    roots = cmds.ls(root, type='joint', long=True) or []
    if len(roots) != 1:
        raise ValueError(u'导出根骨骼不存在或名称不唯一：{}'.format(root))
    if not export_bones:
        raise ValueError(u'导出骨骼列表为空，取消骨骼清理')
    root_path = roots[0]
    all_joints = set(cmds.ls(root_path, dag=True, type='joint', long=True) or [])
    all_joints.add(root_path)
    keep_nodes = {root_path}
    export_paths = cmds.ls(export_bones, type='joint', long=True) or []
    for joint in export_paths:
        if joint not in all_joints:
            continue
        node = joint
        while node != root_path:
            keep_nodes.add(node)
            node = node.rsplit('|', 1)[0]
        keep_nodes.add(root_path)
    if not (set(export_paths) & all_joints):
        raise ValueError(u'导出名单中没有属于当前骨骼层级的骨骼，取消骨骼清理')
    # 全路径避免短名重复；从最深层向上删除，保留骨骼不需要重新挂接。
    delete_joints = sorted(all_joints - keep_nodes,
                           key=lambda node: (node.count('|'), node), reverse=True)
    for joint in delete_joints:
        if cmds.objExists(joint):
            cmds.delete(joint)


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


def _bake_adv_horse(source_ns, ns, frames, mode):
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
    elif mode in ('Fight', 'Origin'):
        RootMotion(None, ns + 'root_ctrl', None)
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


def TransferAnim(main,assBone, accBone, facailBone, limbs_dict, retarget_options=None):     #正常角色传递动画（引用角色绑定文件）
    #ma格式输出
    import_dirPath = cmds.textFieldButtonGrp('fbxPath_tfb', q=1, tx=1)              #获取文件夹路径
    rigFile_fullPath = cmds.textFieldButtonGrp('rigFile_path_tfb', q=1, tx=1)       #绑定文件绝对路径、文件夹路径、文件名
    rigFile_name = os.path.basename(rigFile_fullPath)
    rigFile_path = os.path.dirname(rigFile_fullPath)
    export_filePath = cmds.textFieldButtonGrp('animExport_tfb', q=1, tx=1)
    files_list, select_module = get_fileList()                                      #获取文件列表
    error_dict = {}
    retarget_options = _retarget_ui_options() if retarget_options is None else retarget_options
    retarget_options = dict(retarget_options)
    retarget_options.setdefault('root_mode', cmds.optionMenu('rootmotion_optm', q=True, v=True))
    try:
        folder = None
        if select_module != 'single':
            if not export_filePath:
                raise ValueError('请先选择有效的导出文件夹。')
            folder = Path(export_filePath)
            if folder.is_dir() and Path(import_dirPath).resolve() == folder.resolve():
                raise ValueError('请将输出放在其他文件夹，避免覆盖源动画。')
        _plan(Path(rigFile_fullPath), [Path(import_dirPath) / name for name in files_list],
              folder, _output_extension())
    except ValueError as exc:
        cmds.warning(str(exc))
        return

    if cmds.file(q=True, modified=True):
        choice = cmds.confirmDialog(title='当前场景尚未保存',
            message='转换会新建场景，当前未保存的修改将丢失。是否继续？',
            button=['取消', '放弃修改并继续'], defaultButton='取消',
            cancelButton='取消', dismissString='取消')
        if choice != '放弃修改并继续':
            return
    finger_base_names = [
        "FKRingFinger3_R", "FKRingFinger2_R", "FKIndexFinger3_R", "FKPinkyFinger1_R",
        "FKMiddleFinger3_R", "FKThumbFinger2_R", "FKPinkyFinger2_R", "FKThumbFinger1_R",
        "FKMiddleFinger1_R", "FKIndexFinger1_R", "FKRingFinger1_R", "FKPinkyFinger3_R",
        "FKMiddleFinger2_R", "FKIndexFinger2_R", "FKThumbFinger3_R",
        "FKRingFinger2_L", "FKMiddleFinger1_L", "FKThumbFinger1_L", "FKRingFinger1_L",
        "FKIndexFinger1_L", "FKIndexFinger2_L", "FKMiddleFinger3_L", "FKMiddleFinger2_L",
        "FKIndexFinger3_L", "FKThumbFinger2_L", "FKRingFinger3_L", "FKPinkyFinger2_L",
        "FKThumbFinger3_L", "FKPinkyFinger3_L", "FKPinkyFinger1_L"
    ]

    def clear_finger_translates(ns):
        """删除手指控制器的平移关键帧并归零"""
        for name in finger_base_names:
            ctrl = '{}{}'.format(ns, name)
            if cmds.objExists(ctrl):
                for attr in ['tx', 'ty', 'tz']:
                    if cmds.attributeQuery(attr, node=ctrl, exists=True):
                        cmds.cutKey(ctrl, attribute=attr, clear=True)
                        cmds.setAttr('{}.{}'.format(ctrl, attr), 0)
    for fileName in files_list:
        stage = u'新建场景'
        retarget_data = None
        del_grp = None
        try:
            ### No1、整理场景、引用绑定文件及动画文件，通过locator连接fbx骨骼和控制器
            cmds.file(f=1, new=1)
            # 在引用前设置输出帧率，避免源文件按默认24fps被换算后再切到60fps。
            cmds.currentUnit(time='ntscf')
            stage = u'引用绑定文件'
            referenceFile(rigFile_path, rigFile_name)                                   #引用绑定文件
            rigFile_ns = getNameSpace(rigFile_fullPath)
            stage = u'引用源动画文件'
            importFile_fullPath = referenceFile(import_dirPath, fileName)               #引用动画文件
            stage = u'解析源动画引用及根骨骼'
            if fileName.lower().endswith('.fbx'):
                importFile_ns, import_jnt_Hierarchy = _fbx_source_skeleton(importFile_fullPath)
            else:
                importFile_ns = getNameSpace(importFile_fullPath)
                import_jnt_Hierarchy = cmds.ls(importFile_ns + 'root', dag=True, type='joint', long=True) or []
            stage = u'确定源动画范围及第0帧补帧'
            cmds.autoKeyframe(state=0)
            start_frame, end_frame = _source_bake_range(import_jnt_Hierarchy)
            cmds.playbackOptions(minTime=start_frame, maxTime=end_frame,
                                 animationStartTime=start_frame, animationEndTime=end_frame)
            cmds.currentTime(0, update=True)
            cmds.setKeyframe(import_jnt_Hierarchy, time=(0, 0))
            if _is_adv_horse(rigFile_ns):
                stage = u'马匹前后腿、躯干、颈尾 FK 转换'
                frames = (start_frame, end_frame)
                horse = _bake_adv_horse(importFile_ns, rigFile_ns, frames, retarget_options['root_mode'])
                if select_module != 'single':
                    stage = u'移除马匹源动画引用'
                    removeReference(importFile_fullPath)
                    output = os.path.join(export_filePath, exportFileName(fileName)).replace('\\', '/')
                    kind = cmds.radioCollection('cvn_Module_rc', q=True, sl=True)
                    if kind == 'mayaFile_rb':
                        stage = u'保存马匹 Maya 动画'
                        cmds.file(rename=output)
                        cmds.file(force=True, save=True, options='v=0', type='mayaAscii')
                    elif kind == 'fbxFile_rb':
                        stage = u'导出马匹 FBX 动画'
                        _export_adv_horse_fbx(horse, frames, output)
                    else:
                        raise ValueError(u'此马匹绑定没有 Max Bip 骨架，请选择 MAYA 或 FBX 输出')
                    cmds.file(force=True, new=True)
                continue
            #设置IKFK无缝切换并且连接四肢IKFK控制器
            del_grp = cmds.group(em=1, n='delete_grp')
            animation_ns = importFile_ns
            if retarget_options.get('enabled'):
                stage = u'构建并烘焙目标体型中间骨架'
                retarget_data = _build_retarget_skeleton(main, limbs_dict, importFile_ns, rigFile_ns,
                                                        del_grp, (start_frame, end_frame), retarget_options)
                animation_ns = retarget_data['namespace']
            bake_body_ctrl = []
            fkCtrls = []
            for side in '_L', '_R':
                stage = u'创建四肢IKFK约束：{}'.format(side)
                fkCtrls, ikCtrl = ueSkeleton_ikfkSet(main, limbs_dict, animation_ns, rigFile_ns, side,
                                                  del_grp, retarget_data=retarget_data)
                for item in ikCtrl:
                    bake_body_ctrl.append(item)
            #设置主体骨骼与控制器的连接，四肢除外
            mainSkeleton_list = []
            noFollowjnt = []
            for key in main.keys():                                                 #获取四肢控制器
                value = main[key]
                for item in fkCtrls:
                    if item in value:
                        if key not in noFollowjnt:
                            noFollowjnt.append(key)
            for key,value in main.items():
                stage = u'创建主体约束：{}'.format(key)
                imp_joint = '{}{}'.format(animation_ns, key)
                rig_joint = '{}{}'.format(rigFile_ns, key)
                rig_ctrl = '{}{}'.format(rigFile_ns, value)
                if cmds.objExists(imp_joint) and cmds.objExists(rig_joint):
                    if key not in noFollowjnt:                                               #除四肢外，其他骨骼、控制器约束跟随
                        if retarget_data is not None:
                            if 'root_ctrl' in rig_ctrl:
                                if retarget_options.get('root_mode') in ('Copy', 'Keep'):
                                    aglinOrder(rig_joint, imp_joint, rig_ctrl, del_grp, retarget_data['rest_offsets'])
                                else:
                                    RootMotion(None, rig_ctrl, del_grp)
                            else:
                                if 'weapon' in key.lower() and not cmds.objExists(rig_ctrl):
                                    rig_ctrl = rig_joint
                                driver = retarget_data['weapon_drivers'].get(key, imp_joint)
                                aglinOrder(rig_joint, driver, rig_ctrl, del_grp, retarget_data['rest_offsets'],
                                           rotation_only=value.startswith('FK') and 'weapon' not in key.lower())
                        elif 'root_ctrl' not in rig_ctrl:
                            if 'weapon' in rig_joint:
                                conneList = cmds.listConnections(rig_joint, s=0, d=1, t='parentConstraint') or []
                                if conneList:
                                    aglinOrder(rig_joint, imp_joint, rig_ctrl, del_grp)
                                else:
                                    rig_ctrl = rig_joint
                                    aglinOrder(rig_joint, imp_joint, rig_ctrl, del_grp)
                            else:
                                aglinOrder(rig_joint, imp_joint, rig_ctrl, del_grp)

                        else:                                                                #添加RootMotion设置
                            loc = cmds.spaceLocator(p=(0, 0, 0), n='{}_loc'.format(key))
                            locCons = cmds.parentConstraint(rig_joint, imp_joint, mo=0)
                            poCons = cmds.pointConstraint(imp_joint, loc, mo=0)
                            cmds.delete(cmds.orientConstraint(rig_ctrl, loc, mo=0))
                            ortCons = cmds.orientConstraint(imp_joint, loc, mo=1)
                            cmds.delete(locCons)
                            RootMotion(loc, rig_ctrl, del_grp)
                            cmds.parent(loc, del_grp)
                    bake_body_ctrl.append(rig_ctrl)
                    mainSkeleton_list.append(rig_joint)

            stage = u'按目标模型鞋底修正穿地高度'
            _correct_ground_clearance(retarget_data)
            stage = u'应用左手对右侧武器的局部握位'
            _apply_left_weapon_grip(retarget_data, rigFile_ns, del_grp)

            ### No2、按照输出模式处理文件并输出
            if select_module == 'single':                                                   #单选模式（保留当前场景不输出）
                stage = u'烘焙控制器动画'
                cmds.bakeResults(bake_body_ctrl, t=(start_frame, end_frame), sm=1, sb=1)
                stage = u'清理手指平移及临时约束'
                clear_finger_translates(rigFile_ns)
                cmds.delete(del_grp)
                _cleanup_retarget(retarget_data)
            else:
                #根据选择模式进行批处理并输出
                stage = u'确定输出文件名及格式'
                exFile_Name = exportFileName(fileName)
                export_Type = cmds.radioCollection('cvn_Module_rc', q=1, sl=1)
                if export_Type == 'mayaFile_rb':                                            #文件另存为maya文件
                    stage = u'烘焙控制器动画'
                    cmds.bakeResults(bake_body_ctrl, t=(start_frame, end_frame), sm=1, sb=1)
                    stage = u'清理手指平移及临时约束'
                    clear_finger_translates(rigFile_ns)
                    cmds.delete(del_grp)
                    _cleanup_retarget(retarget_data)
                    stage = u'移除源动画引用'
                    removeReference(importFile_fullPath)
                    stage = u'保存Maya动画文件'
                    cmds.file(rename='{}/{}'.format(export_filePath, exFile_Name))
                    cmds.file(f=1, save=1, op='v=0', type='mayaAscii')

                elif export_Type == 'fbxFile_rb':                                            #文件导出为fbx文件
                    stage = u'导入绑定引用'
                    cmds.file('{}/{}'.format(rigFile_path, rigFile_name), importReference=1)
                    assistedBone_list = ['{}{}'.format(rigFile_ns, item) for item in assBone]
                    accessoryBone_list = ['{}{}'.format(rigFile_ns, item) for item in accBone]
                    facialBone_list = ['{}{}'.format(rigFile_ns, item) for item in facailBone]
                    exportBone_list = mainSkeleton_list + assistedBone_list + accessoryBone_list + facialBone_list
                    stage = u'清理导出骨骼并保留祖先链'
                    _prune_export_joints('{}root'.format(rigFile_ns), exportBone_list)
                    stage = u'合并绑定命名空间'
                    cmds.namespace(rm=rigFile_ns.rstrip(':'), mergeNamespaceWithRoot=True)
                    bake_joint_list = cmds.ls('root', dag=1)
                    cmds.setAttr('root.visibility', 1)
                    stage = u'烘焙FBX骨骼动画'
                    cmds.bakeResults(bake_joint_list, t=(start_frame, end_frame), sm=1, sb=1)
                    if retarget_data is not None:
                        stage = u'清理中间骨架及临时约束'
                        cmds.delete(del_grp)
                        _cleanup_retarget(retarget_data)
                    stage = u'移除源动画引用'
                    removeReference(importFile_fullPath)
                    stage = u'导出FBX文件'
                    cmds.select('root')
                    cmds.file('{}/{}'.format(export_filePath, exFile_Name), f=1, op='v=0', typ='FBX export', pr=1, es=1, con=0)
                    if cmds.window("FbxWarningWindow", ex=1):
                        cmds.deleteUI("FbxWarningWindow", window=1)
                elif export_Type == 'maxFile_rb':
                    stage = u'检查Max输出骨骼'
                    if not cmds.objExists('{}Bip'.format(rigFile_ns)):
                        cmds.error('场景中没有发现"{}Bip"骨骼'.format(rigFile_ns))
                    bake_list = cmds.ls('{}Bip'.format(rigFile_ns), dag=1)
                    cmds.setAttr('{}Bip.visibility'.format(rigFile_ns), 1)
                    stage = u'烘焙Max骨骼动画'
                    cmds.bakeResults(bake_list, t=(start_frame, end_frame), sm=1, sb=1)
                    if retarget_data is not None:
                        stage = u'清理中间骨架及临时约束'
                        cmds.delete(del_grp)
                        _cleanup_retarget(retarget_data)
                    stage = u'移除源动画引用'
                    removeReference(importFile_fullPath)
                    stage = u'导出Max用FBX文件'
                    cmds.select('{}Bip'.format(rigFile_ns))
                    cmds.file('{}/{}'.format(export_filePath, exFile_Name), f=1, op='v=0', typ='FBX export', pr=1, es=1, con=0)
                    stage = u'导出后新建场景'
                    cmds.file(f=1, new=1)
                    if cmds.window("FbxWarningWindow", ex=1):
                        cmds.deleteUI("FbxWarningWindow", window=1)
                stage = u'导出后新建场景'
                cmds.file(f=1, new=1)

        except Exception as er:
            full_traceback = traceback.format_exc()
            error_dict[fileName] = [
                u'处理阶段：{}'.format(stage),
                u'错误：{}: {}'.format(type(er).__name__, er)
            ] + full_traceback.splitlines()
            print(u'文件：{}\n处理阶段：{}\n{}'.format(fileName, stage, full_traceback))
            if retarget_data is not None:
                try:
                    if del_grp and cmds.objExists(del_grp):
                        cmds.delete(del_grp)
                    _cleanup_retarget(retarget_data)
                except Exception:
                    print(u'清理中间骨架时发生错误：\n{}'.format(traceback.format_exc()))
    if error_dict:
        dis_error = []
        for key in error_dict.keys():
            dis_error.append(key)
            for item in error_dict[key]:
                dis_error.append(item)
        errorWin(dis_error, export_filePath)
    else:
        _hintWin()

def transferFrame():
    if cmds.optionMenu('advInputMode',exists=True) and _ma.is_ma():
        cmds.warning('MA 模式请使用 Import。')
        return
    #查找角色对应的数据
    def find_class(character, character_dict):
        for key, value in character_dict.items():
            if isinstance(value, list):
                if character in value:
                    return key
            else: #isinstance(value, dict):
                result = find_class(character, value)
                if result is not None:
                    return result
        return None
    charaClass_Dict = getInformation('codeRun_dict')        #查找分类
    chara = chara_returnName()
    chara_class = find_class(chara, charaClass_Dict)
    skeleton_dict = getInformation(chara_class)
    mainSkeleton = skeleton_dict['Main']
    assistedBone =  skeleton_dict['AssistedBone']
    limbs_dict = skeleton_dict['ikfk']
    if chara in skeleton_dict['AccessoryBone']:
        accessoryBone = skeleton_dict['AccessoryBone'][chara]
    else:
        accessoryBone = []             #获取英雄角色骨骼信息
    facial = cmds.checkBoxGrp('facial_cbg', q=1, v1=1)
    if facial:
        facialBone = skeleton_dict['facialBone']
    else:
        facialBone = []
    auto_key = cmds.autoKeyframe(query=True, state=True)
    try:
        TransferAnim(mainSkeleton, assistedBone, accessoryBone, facialBone, limbs_dict)
    finally:
        cmds.autoKeyframe(state=auto_key)


def main():
    getData()
    if not cmds.pluginInfo("fbxmaya", query=True, loaded=True):
        cmds.loadPlugin("fbxmaya", quiet=True)
    _win()
