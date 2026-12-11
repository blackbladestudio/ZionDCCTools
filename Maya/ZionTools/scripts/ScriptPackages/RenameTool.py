# -*- coding: utf-8 -*-

import maya.cmds as cmds


def _win():
    if cmds.window('reName_win',ex=True):
        cmds.deleteUI('reName_win',wnd=True)
    cmds.window('reName_win',title = u'重命名工具',menuBar=True)
    cmds.rowColumnLayout(nr=6,adj=1,ro=(1,'top',1))
    commonMenu()
    cmds.showWindow()

def commonMenu():
    cmds.rowColumnLayout(nr=4,adj=1)
    cmds.textFieldGrp('Search_TFG',l=u'查   找:',tx='',cw=[(1,40),(2,200)],cal=[(1,'right'),(2,'right')],adj=2)
    cmds.textFieldGrp('Replace_TFG',l=u'替   换:',tx='',cw=[(1,40),(2,200)],cal=[(1,'right'),(2,'right')],adj=2)
    cmds.button(l=u'执  行',c=lambda args:replaceName())
    #cmds.separator(st='out',h=5)
    cmds.setParent('..')
    cmds.rowColumnLayout(nr=3,adj=1)
    cmds.textFieldGrp('Prefix_TFG',l=u'前   缀:',tx='',cw=[(1,40),(2,200)],cal=[(1,'right'),(2,'right')],adj=2)
    cmds.button(l=u'添加前缀',c=lambda *args:preName())
    #cmds.separator(st='out',h=5)
    cmds.setParent('..')
    cmds.rowColumnLayout(nr=3,adj=1)
    cmds.textFieldGrp('Suffix_TFG',l=u'后   缀:',tx='',cw=[(1,40),(2,200)],cal=[(1,'right'),(2,'right')],adj=2)
    cmds.button(l=u'添加后缀',c=lambda *args:subName())
    #cmds.separator(st='out',h=5)
    cmds.setParent('..')
    cmds.columnLayout(adj=1)
    cmds.rowColumnLayout(nr=3,adj=1)
    cmds.textFieldGrp('letter_TFG',l=u'名   称:',tx='',cw=[(1,40),(2,200)],cal=[(1,'right'),(2,'right')],adj=2)
    cmds.setParent('..')
    cmds.rowColumnLayout(nc=2, cw=[(1, 130), (2, 50)], cat=(1, 'left', 50))
    cmds.radioCollection('letSize_rct')
    cmds.radioButton('minName_rb', l=u'小写')
    cmds.radioButton('maxName_rb', l=u'大写', sl=1)
    cmds.setParent('..')
    cmds.button(l=u'添加字母后缀',c=lambda *args:letterName())
    #cmds.separator(st='out',h=5)
    cmds.setParent('..')
    cmds.rowColumnLayout(nr=4,adj=1)
    cmds.textFieldGrp('Rename_TFG',l=u'名   称:',tx='',cw=[(1,40),(2,180)],cal=[(1,'right'),(2,'right')],adj=2)
    cmds.textFieldGrp('Start_TFG',l=u'开   始:',tx='1',cw=[(1,40),(2,50)],cal=[(1,'right'),(2,'right')])
    cmds.textFieldGrp('Padding_TFG',l=u'填   充:',tx='1',cw=[(1,40),(2,50)],cal=[(1,'right'),(2,'right')])
    cmds.button(l=u'按序号重命名',c=lambda *args:reName())
    cmds.setParent('..')
    cmds.columnLayout(adj=1)
    cmds.separator(st='out',h=5)
    cmds.button(l=u'重命名上级组',c=lambda *args:reObjGrpName())
    cmds.setParent('..')

def reName():    #按序号重命名
    reName = cmds.textFieldGrp('Rename_TFG',q=True,text=True)
    start = cmds.textFieldGrp('Start_TFG',q=True,text=True)
    pad = cmds.textFieldGrp('Padding_TFG',q=True,text=True)
    objList = _getObjs()[0]
    for i in range(len(objList)-1, -1, -1):
        cmds.rename(objList[i],'{0}{1:0>{2}d}'.format(reName,i+int(start),int(pad)))

def letterName():     #添加字母后缀
    minList=['a','b','c','d','e','f','g','h','i','j','k','l','m',
                'n','o','p','q','r','s','t','u','v','w','s','y','z']
    maxList = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M',
               'N', 'O', 'P', 'Q', 'R', 'S', 'T', 'U', 'V', 'W', 'S', 'Y', 'Z']
    letSize = cmds.radioCollection('letSize_rct', q=1, sl=1)
    if letSize == 'maxName_rb':
        letList = maxList
    else:
        letList = minList
    reName = cmds.textFieldGrp('letter_TFG',q=True,text=True)
    objList = _getObjs()[0]
    objName = _getObjs()[1]
    for i in range(len(objList)-1, -1, -1):
        if objList and objName:
            if not reName:
                cmds.rename(objList[i],'{}_{}'.format(objName[i],letList[i]))
            else:
                cmds.rename(objList[i],'{}_{}'.format(reName,letList[i]))
        else:
            if not reName:
                cmds.rename(objList[i],'{}_{}'.format(objList[i],letList[i]))
            else:
                cmds.rename(objList[i],'{}_{}'.format(reName,letList[i]))
def preName():     #添加前缀
    preName = cmds.textFieldGrp('Prefix_TFG',q=True,text=True)
    objList = _getObjs()[0]
    objName = _getObjs()[1]
    if preName:
        for i in range(len(objList)-1, -1, -1):
            if objList and objName:
                cmds.rename(objList[i],'{}{}'.format(preName,objName[i]))
            else:
                cmds.rename(objList[i],'{}{}'.format(preName,objList[i]))
    else:
        cmds.error('The prefix is empty ! ! !')

def subName():     #添加后缀
    subName = cmds.textFieldGrp('Suffix_TFG',q=True,text=True)
    objList, objName = _getObjs()

    if subName:
        for i in range(len(objList)-1, -1, -1):
            if objList and objName:
                cmds.rename(objList[i],'{}{}'.format(objName[i],subName))
            else:
                cmds.rename(objList[i],'{}{}'.format(objList[i],subName))
    else:
        cmds.error('The subfix is empty ! ! !')

def replaceName(): #查找替换
    serName = cmds.textFieldGrp('Search_TFG',q=True,text=True)
    repName = cmds.textFieldGrp('Replace_TFG',q=True,text=True)
    objList = _getObjs()[0]
    objName = _getObjs()[1]
    if not serName:
        cmds.error('The replacement character is not in the object name!  __{}__!!!'.format(serName))
    for i in range(len(objList)-1, -1, -1):
        if objList and objName:
            newName = objName[i].replace('{}'.format(serName),'{}'.format(repName))
            cmds.rename(objList[i],newName)
        else:
            newName = objList[i].replace('{}'.format(serName),'{}'.format(repName))
            cmds.rename(objList[i],newName)

def reObjGrpName():
    objList = _getObjs()[0]
    print (objList)
    for obj in objList:
        grp = cmds.listRelatives(obj,p=1)
        cmds.rename(grp,'{}_grp'.format(obj))

def _getObjs():     #获取
    objList = []
    objName = []
    objs = cmds.ls(sl=1)
    for obj in objs:
        if obj :
            objList.append(obj)
            if '|' in obj:
                FalseName = obj.split('|')[-1:][0]
                objName.append(FalseName)
            else:
                objName.append(obj)
        else:
            cmds.error('Select the object whose name you want to replace !!!')
            break

    return objList,objName
