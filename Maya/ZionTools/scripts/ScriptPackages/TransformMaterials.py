# -*- coding: utf-8 -*-
'''传递材质球并按旧的方式赋予模型'''

import maya.cmds as cmds
import json
import maya.api.OpenMaya as om

def win():
	if(cmds.window('materialManage_win',q=True,ex=True)):
		cmds.deleteUI('materialManage_win')
	cmds.window('materialManage_win',t='材质贴图管理工具',s=0)
	cmds.formLayout()
	cmds.rowColumnLayout(nc=1, cw=(1, 300), rs=[(1, 5)], ro=[(1, 'top', 5), (2, 'bottom', 5)])#adj=4
	cmds.button(h=40,l=u'导出材质贴图信息', bgc=(0.5, 1.0, 1.0), c=lambda *args:getHypergraph())
	cmds.button(h=40,l=u'导入材质贴图信息', bgc=(0.416, 0.664, 1.0), c=lambda *args:setMaterials())
	
	cmds.setParent('..')
	cmds.showWindow('materialManage_win')

def getShape(geo):          #获取模型shape节点
    sel = om.MSelectionList()
    sel.add(geo)
    dag = sel.getDagPath(0)
    dag.extendToShape()
    return dag.partialPathName()

def getshadeGroup(shape):      #获取模型连接的SG节点
    sgList = []
    shadeGroup = cmds.listConnections(shape, t='shadingEngine') or []
    if shadeGroup:
        for shade in shadeGroup:
            if shade not in sgList:
                sgList.append(shade)
    return sgList

def getDestinationNode(material):       #获取上游连接file节点
    dest_nodes = cmds.listConnections(material, d=0)
    if dest_nodes:
        files = []
        for node in dest_nodes:
            if cmds.nodeType(node) == 'file':
                if node not in files:
                    files.append(node)
            else:
                nodeType = cmds.nodeType(node)
                node_dict = {node:nodeType}
                fileList = [node_dict]
                fileList.append(getDestinationNode(node)[0])
                files.append(fileList)
        return files
    else:
        return None

def getConnectPlugs(materialA, materialB):      #获取两个节点的连接属性
    conns = cmds.listConnections(materialA, c=True, p=True, s=True, d=True) or []
    res = []
    for i in range(0, len(conns), 2):
        src, dst = conns[i], conns[i+1]
        if src.startswith(materialA + ".") and dst.startswith(materialB + "."):
            res.append(dst)
            res.append(src)
    return res

def getMaterialAttr(material):      #获取材质球属性数值
    result = {material:{}}
    attrs = cmds.listAttr(material, se=1, w=1, k=1, u=1, m=0) or []
    for attr in attrs:
        plug = f'{material}.{attr}'
        try:
            settable = cmds.getAttr(plug, settable=1)
            if settable:
                value = cmds.getAttr(plug)
                if isinstance(value, list) and len(value) ==1:
                    pass
                else:
                    value = float(f'{value:.3f}')
                    result[material][attr] = value
        except Exception:
            pass
    return result
        
def getHypergraph():        #获取材质球链接关系w
    geos = cmds.ls(sl=1)
    if not geos:
        cmds.error(u'请先选择至少一个模型')
    material_dict = {"Materials":{},"subMaterials":{}, "Files":[], "conneGraph":[], "FilePath":{}, "shadings":{}, "attrValue":{}}
    for geo in geos:        
        shape = getShape(geo)
        shadings = getshadeGroup(shape)
        for shade in shadings:
            #获取材质、次级材质、贴图节点、贴图路径
            material_name = cmds.listConnections('{}.surfaceShader'.format(shade))[0]
            material_type = cmds.nodeType(material_name)
            
            materialDict = {material_name:material_type}
            material_dict["Materials"].update(materialDict)
    for material in material_dict['Materials'].keys():
        files = getDestinationNode(material)
        if files:
            for file in files:      #查找所有file贴图文件以及二级节点
                if isinstance(file, str):           # 一级节点及贴图节点
                    fileCnt = getConnectPlugs(material, file)
                    material_dict["conneGraph"].append(fileCnt)
                    filePath = cmds.getAttr('{}.ftn'.format(file))
                    file_dict = {file:filePath}
                    material_dict["FilePath"].update(file_dict)
                    material_dict["Files"].append(file)
                elif isinstance(file, list):        # 二级节点及贴图节点
                    material_dict["Files"].append(file[1])
                    filePath = cmds.getAttr('{}.ftn'.format(file[1]))
                    file_dict = {file[1]:filePath}
                    material_dict["FilePath"].update(file_dict)
                    subNode_name = list(file[0].keys())[0]
                    material_dict["subMaterials"].update(file[0])
                    subCnt = getConnectPlugs(material, subNode_name)                  
                    subFileCnt = getConnectPlugs(subNode_name, file[1])                    
                    material_dict["conneGraph"].append(subCnt)
                    material_dict["conneGraph"].append(subFileCnt)    
 
    # 获取材质球属性、数值
    for material in material_dict['Materials'].keys():
        result = getMaterialAttr(material)
        material_dict["attrValue"].update(result)
    # 获取二级节点属性、数值
    for material in material_dict['subMaterials'].keys():
        result = getMaterialAttr(material)
        material_dict["attrValue"].update(result)
    #获取SG节点影响到的面
    for material in material_dict['Materials'].keys():
        infFace = {material:[]}
        shadings = cmds.listConnections(material, s=0, d=1, t='shadingEngine')
        for shade in shadings:
            member = cmds.sets(shade, q=1) or []
            if member:
                for obj in member:
                    if '.f' in obj:
                        infFace[material].append(obj)
                    else:
                        face_count = cmds.polyEvaluate(obj, face=1) or 0
                        if face_count > 0:
                            faces = f'{obj}.f[0:{face_count-1}]'
                            infFace[material].append(faces)
                            #print(material, member)
        print(infFace)
        material_dict["shadings"].update(infFace) 
        #members = cmds.sets(shade, q=1) or []            
        #for member in members:
        #    if '.f' in member:
        #        infFace[material_name].append(member)
        #    else:
        #        face_count = cmds.polyEvaluate(member, face=1) or 0
        #        if face_count > 0:
        #            faces = f'{geo}.f[0:{face_count-1}]'
        #            infFace[material_name].append(faces)
#
        #material_dict["shadings"].update(infFace)               
    filePath = cmds.fileDialog2(ds=2, fm=0, ff='*.json', okc='Export', cap='ExportMaterial Window', rf=1) or []
    if filePath:
        with open(filePath[0], 'w', encoding='utf-8') as json_file:
                json.dump(material_dict, json_file, ensure_ascii=False, indent=4)
    print(material_dict)

def setMaterials():         # 设置材质节点并进行连接
    #删除非特定材质球
    filePath = cmds.fileDialog2(ds=2, fm=4, ff='*.json', okc='Import', cap='ImportMaterial Window', rf=1) or []
    if not filePath:
        return    
    noDelete_list = ['lambert1', 'standardSurface1', 'particleCloud1']
    old_Materials = cmds.ls(mat=1)
    for material in old_Materials:
        if material not in noDelete_list:
            if 'GUI' not in material:
                if cmds.objExists(material):
                    cmds.delete(material)
    with open(filePath[0], "r", encoding='utf-8') as json_file:
        data = json.load(json_file)
    # 创建一级材质球并连接SG
    attrValue = data["attrValue"]
    shading_dict = {}
    materials = data['Materials']
    for name, material in materials.items():
        if material == 'dx11Shader':
            newMaterial =cmds.shadingNode('lambert', asShader=1, n=name)
        else:
            newMaterial = cmds.shadingNode(material, asShader=1, n=name)
        newMaterialSG = cmds.sets(renderable=1, nss=1, em=1, n=f'{newMaterial}SG')
        cmds.connectAttr(f'{newMaterial}.outColor', f'{newMaterialSG}.surfaceShader', f=1)
        shading_dict[newMaterial] = newMaterialSG
        for attr, value in attrValue[name].items():
            if cmds.objExists(f'{name}.{attr}'):
                cmds.setAttr(f'{name}.{attr}', value)
    # 创建二级节点
    subMaterials = data['subMaterials']
    for name, material in subMaterials.items():
        newMaterial = cmds.createNode(material, n=name)
        for attr, value in attrValue[name].items():
            if cmds.objExists(f'{name}.{attr}'):
                cmds.setAttr(f'{name}.{attr}', value)
    # 创建file贴图节点\place2dTexture节点，并进行属性连接
    conneList = {"coverage":"coverage", "translateFrame":"translateFrame", "rotateFrame":"rotateFrame", "mirrorU":"mirrorU",
             "mirrorV":"mirrorV", "stagger":"stagger", "wrapU":"wrapU", "wrapV":"wrapV", "repeatUV":"repeatUV",
             "offset":"offset", "rotateUV":"rotateUV", "noiseUV":"noiseUV", "vertexUvOne":"vertexUvOne",
             "vertexUvTwo":"vertexUvTwo", "vertexUvThree":"vertexUvThree", "vertexCameraOne":"vertexCameraOne",
             "outUV":"uvCoord", "outUvFilterSize":"uvFilterSize"}
    files = data['Files']
    path = data['FilePath']
    for item in files:
        fileNode = cmds.shadingNode('file', asTexture=1, icm=0, n=item)
        cmds.setAttr(f'{item}.ftn', path[item], typ="string")
        filePT = cmds.shadingNode('place2dTexture', asUtility=1, n=f'{item}_plaTex')
        for key,value in conneList.items():
            cmds.connectAttr(f'{filePT}.{key}', f'{fileNode}.{value}', f=1)
    # 连接各个节点属性
    conneGraph = data["conneGraph"]
    for attr in conneGraph:
        for i in range(0, len(attr), 2):
            plug = cmds.listConnections(attr[i+1], p=1) or []
            if not plug:
                cmds.connectAttr(attr[i], attr[i+1], f=1)
    # 传递材质节点属性数值
    attrValue = data["attrValue"]

    # 将材质赋予模型面
    shaging = data['shadings']
    for key, values in shaging.items():
        print(key)
        sg = shading_dict[key]
        for value in values:
            cmds.sets(value, e=1, fe=sg)
    