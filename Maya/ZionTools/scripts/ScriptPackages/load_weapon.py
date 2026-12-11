# -*- coding: utf-8 -*-
"""加载武器并匹配相应的骨骼"""

from Zion_Qt import QtWidgets, isValid
from functools import partial
import maya.cmds as cmds
import os

def maya_main_window():     #创建主窗口
    return QtWidgets.QApplication.activeWindow()

def close_window(objectName):
    app = QtWidgets.QApplication.instance()
    if not app:
        return
    for win in app.topLevelWidgets():
        if win.objectName() == objectName and isValid(win):
            win.close()
            win.deleteLater()

class loadWeapon_dialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        objectName = 'match_weapon_win'
        close_window(objectName)
        super(loadWeapon_dialog, self).__init__(parent or maya_main_window())

        self.setObjectName(objectName)
        self.setWindowTitle(u"加载武器窗口")
        self.setMinimumWidth(650)
        self.build_ui()
        self.connect()

    def build_ui(self):
        self.lineEdits = {}
        self.push_btn = {}
        self.btn_name = [("left", u"左手"), ("right", u"右手"), ("spine", u"背部")]

        from_layout = QtWidgets.QFormLayout()   
        for key, text in self.btn_name:
            vbox_layout = QtWidgets.QHBoxLayout()
            line = QtWidgets.QLineEdit()
            push = QtWidgets.QPushButton(u"加载")
            self.lineEdits[key] = line
            self.push_btn[key] = push
            vbox_layout.addWidget(line)
            vbox_layout.addWidget(push)
            from_layout.addRow(text, vbox_layout)

        self.com_btn = QtWidgets.QPushButton(u"匹配武器")    

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.addLayout(from_layout)
        main_layout.addWidget(self.com_btn)

    def connect(self):
        for key, _ in self.btn_name:
            self.push_btn[key].clicked.connect(partial(self.open_dialog, key))
        self.com_btn.clicked.connect(self.match_com)

    def open_dialog(self, kind):
        fileName = QtWidgets.QFileDialog.getOpenFileName()[0]
        self.lineEdits[kind].setText(fileName)
    
    def get_weapon_realName(self, weapons_name):        #获取场景中武器骨骼名称
        allJnts = cmds.ls(typ='joint')
        return_weapon = ''
        for jnt in allJnts:
            if weapons_name in jnt:
                return_weapon = jnt
        if return_weapon:
            return return_weapon
        else:
            cmds.error(u"当前场景没有找到{}对应的骨骼".format(weapons_name))

    def reference_file(self, path):
        fileName = os.path.basename(path)
        nameSpace, suffix = os.path.splitext(fileName)
        fileType_dict = {'.ma':['mayaAscii', 'v=0;'], '.mb':['mayaBinary', 'v=0;'], '.FBX':['FBX', 'fbx'], '.fbx':['FBX', 'fbx']}
        fileType, option_type = fileType_dict[suffix]        
        cmds.file(path, reference=1, type=fileType, ns=nameSpace, iv=1, mnc=0, options=option_type, pr=1)
        return nameSpace

    def getNameSpace(self, filePath):     #获取导入fbx空间命名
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

    def match_com(self):
        weapons = {"left":"weapon_l", "right":"weapon_r", "spine":"spine_03_weapon"}
        for key,_ in self.btn_name:
            filePath = self.lineEdits[key].text()
            if filePath:
                bone = weapons[key]
                chara_weapon = self.get_weapon_realName(bone)
                nameSpace = self.reference_file(filePath)
                #nameSpace = self.getNameSpace(filePath)
                prop_weapon = '{}:master_zero'.format(nameSpace)
                cmds.parentConstraint(chara_weapon, prop_weapon, mo=0)
                cmds.setAttr('{}:master_sdk.rotateX'.format(nameSpace), 90)