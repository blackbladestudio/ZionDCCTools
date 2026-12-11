# -*- coding: utf-8 -*-
import os
import maya.cmds as cmds

def win():
    winName = 'TexturesReplace_Window'
    if cmds.window(winName, ex=1):
        cmds.deleteUI(winName, wnd=1)
    if cmds.windowPref(winName, ex=1):
        cmds.windowPref(winName, r=1)
    fileName = checkFilePath()
    cmds.window(winName, t=u'替换贴图路径')
    cmds.columnLayout(adj=1)
    cmds.textScrollList('texturesPath_tsl',w=600, h=200, ams=True, append=fileName) 
    cmds.textFieldButtonGrp('newTexturesPath_tfb', l=u'贴图路径: ', tx='', bl=u'加载', cw=[(1,50), (2,100), (3,45)], adj=2, bc=lambda *args:loadPath())
    cmds.button(l=u'替换贴图路径', c=lambda *args:repalcePath())
    cmds.showWindow(winName)

def checkFilePath():
    files = cmds.ls(typ='file')
    text_append_list = []
    for file in files:
        path = cmds.getAttr('{}.ftn'.format(file))
        text = '{}*{}'.format(file, path)
        text_append_list.append(text)
    return text_append_list
    
def loadPath():
    locPath = cmds.file(f=1, q=1, location=1)
    folder_path = os.path.dirname(locPath)
    filePath = cmds.fileDialog2(fm=2, ds=1, dir=folder_path)[0]
    cmds.textFieldButtonGrp('newTexturesPath_tfb',tx=filePath, e=1)

def repalcePath():
    newPath = cmds.textFieldButtonGrp('newTexturesPath_tfb', q=1, tx=1)
    sel_list = cmds.textScrollList('texturesPath_tsl', q=1, si=1)
    if sel_list:
        file_list = sel_list
    else:
        file_list = cmds.textScrollList('texturesPath_tsl', q=1, ai=1)
    a = 1
    for file in file_list:
        fileName, filePath = file.split('*')
        texName = os.path.basename(filePath)
        rePath = os.path.join(newPath, texName)
        cmds.setAttr('{}.ftn'.format(fileName), rePath, typ='string')
        text = '{}*{}'.format(fileName, rePath)
        cmds.textScrollList('texturesPath_tsl', e=1, rii=a)
        cmds.textScrollList('texturesPath_tsl', e=1, ap=[a, text])
        a += 1

    #append_list = checkFilePath()
    #cmds.textScrollList('texturesPath_tsl', e=1, ra=1)
    #cmds.textScrollList('texturesPath_tsl', e=1, append=append_list) 