"""Data-only triangle meshes and native Skin weights, preserving source vertex IDs."""
import math

def export_meshes(cmds, om):
    from maya.api import OpenMayaAnim as oma
    C=om.MMatrix([1,0,0,0,0,0,1,0,0,-1,0,0,0,0,0,1])
    def canonical(matrix): return list(C.inverse()*om.MMatrix(matrix)*C)
    def identity(node): return om.MFnDependencyNode(om.MSelectionList().add(node).getDependNode(0)).uuid().asString()
    meshes=[]; influences=set()
    for shape in cmds.ls(type='mesh',long=True,noIntermediate=True) or []:
        parents=cmds.listRelatives(shape,parent=True,fullPath=True) or []
        if not parents: continue
        transform=parents[0]
        skins=cmds.ls(cmds.listHistory(shape,pruneDagObjects=True) or [],type='skinCluster') or []
        if not skins and '|Geometry|' not in shape: continue
        if len(skins)>1: raise ValueError('Multiple Skin deformers require baking first: '+transform)
        path=om.MSelectionList().add(shape).getDagPath(0); fn=om.MFnMesh(path)
        skin_data=None; final_points=fn.getPoints(om.MSpace.kObject);points=final_points
        if skins:
            skin=skins[0]; method=int(cmds.getAttr(skin+'.skinningMethod'))
            if method!=0: raise ValueError('当前原生 Max Skin 导入要求线性蒙皮；请将此蒙皮改为 Classic Linear：'+skin)
            envelope=float(cmds.getAttr(skin+'.envelope'))
            if envelope not in (0.,1.): raise ValueError('当前原生 Max Skin 导入要求蒙皮 Envelope 为 0 或 1：'+skin)
            skinfn=oma.MFnSkinCluster(om.MSelectionList().add(skin).getDependNode(0))
            paths=skinfn.influenceObjects(); compfn=om.MFnSingleIndexedComponent()
            component=compfn.create(om.MFn.kMeshVertComponent);compfn.setCompleteData(fn.numVertices)
            weights,count=skinfn.getWeights(path,component)
            geometry_index=skinfn.indexForOutputShape(path.node())
            # Read the evaluated geometry entering Skin, including upstream
            # static shape edits. inputShapeAtIndex can return the untouched Orig.
            input_plug=om.MFnDependencyNode(skinfn.object()).findPlug('input',False).elementByLogicalIndex(geometry_index).child(0)
            points=om.MFnMesh(input_plug.asMObject()).getPoints(om.MSpace.kObject)
            if len(points)!=fn.numVertices: raise ValueError('Skin input/output topology mismatch: '+transform)
            influence_data=[]
            geom=om.MMatrix(cmds.getAttr(skin+'.geomMatrix'))
            for influence in paths:
                full=influence.fullPathName(); influences.add(full)
                logical=skinfn.indexForInfluenceObject(influence)
                bind=om.MMatrix(cmds.getAttr(skin+'.bindPreMatrix[{}]'.format(logical))).inverse()
                influence_data.append({'id':identity(full),'name':om.MFnDependencyNode(influence.node()).name(),'bind_world_matrix':canonical(bind)})
            sparse=[]
            for vertex in range(fn.numVertices):
                pairs=[[i,float(weights[vertex*count+i])] for i in range(count) if weights[vertex*count+i]>1e-8]
                total=sum(pair[1] for pair in pairs)
                if total<=0: raise ValueError('Vertex has no Skin influence: {} [{}]'.format(transform,vertex))
                sparse.append([[i,w/total] for i,w in pairs])
            skin_data={'method':'linear','envelope':envelope,'influences':influence_data,'weights':sparse,
                       'mesh_bind_world_matrix':canonical(geom)}
        triangle_counts,triangle_vertices=fn.getTriangles(); faces=[];uv_faces=[];material_ids=[];offset=0
        uv_sets=fn.getUVSetNames();uv_set=uv_sets[0] if uv_sets else None
        if uv_set: u,v=fn.getUVs(uv_set);uvs=[[float(a),float(b),0.] for a,b in zip(u,v)]
        else:uvs=[]
        shaders,assignments=fn.getConnectedShaders(path.instanceNumber())
        for polygon,count in enumerate(triangle_counts):
            vertices=list(fn.getPolygonVertices(polygon));corners={vertex:i for i,vertex in enumerate(vertices)}
            for triangle in range(count):
                face=list(triangle_vertices[offset:offset+3]);offset+=3;faces.append(face)
                material_ids.append(int(assignments[polygon])+1 if assignments[polygon]>=0 else 1)
                if uv_set:
                    try:uv_faces.append([int(fn.getPolygonUVid(polygon,corners[vertex],uv_set)) for vertex in face])
                    except RuntimeError:uv_faces.append([0,0,0])
        materials=[]
        for sg in shaders:
            sg_name=om.MFnDependencyNode(sg).name();sources=cmds.listConnections(sg_name+'.surfaceShader',source=True,destination=False) or []
            material=sources[0] if sources else sg_name;color=[.65,.65,.65];texture=None
            for attr in ('baseColor','color','diffuseColor'):
                if not cmds.objExists(material+'.'+attr): continue
                try:color=list(cmds.getAttr(material+'.'+attr)[0])
                except (RuntimeError,TypeError):pass
                files=cmds.listConnections(material+'.'+attr,source=True,destination=False,type='file') or []
                if files:texture=cmds.getAttr(files[0]+'.fileTextureName')
                break
            materials.append({'name':material,'color':color,'texture':texture})
        visible=True;node=transform
        while node:
            visible=visible and bool(cmds.getAttr(node+'.visibility'))
            ancestor=cmds.listRelatives(node,parent=True,fullPath=True) or [];node=ancestor[0] if ancestor else None
        meshes.append({'id':identity(transform),'name':om.MFnDependencyNode(om.MSelectionList().add(transform).getDependNode(0)).name(),
                       'source_path':transform,'vertices':[[float(p.x),float(-p.z),float(p.y)] for p in points],
                       'faces':faces,'uvs':uvs,'uv_faces':uv_faces,'material_ids':material_ids,'materials':materials,
                       'world_matrix':canonical(path.inclusiveMatrix()),'visible':visible,'skin':skin_data})
    return {'schema':'adv.bodyrig.meshes','version':1,'meshes':meshes},sorted(influences)
