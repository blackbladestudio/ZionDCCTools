import os,sys,json,hashlib,collections,traceback,re,zipfile,argparse
from pathlib import Path
HERE=Path(__file__).resolve().parent
parser=argparse.ArgumentParser(description='Export ADV body rig with Maya reference backend')
parser.add_argument('--source',required=True); parser.add_argument('--output',required=True)
parser.add_argument('--include-mesh',action='store_true',help='Include polygon meshes and linear Skin weights')
args=parser.parse_args(); TARGET=Path(args.output).resolve(); SOURCE=Path(args.source).resolve()
OUT=TARGET.parent/(TARGET.stem+'_definition')
OUT.mkdir(parents=True,exist_ok=True)
os.environ['MAYA_SKIP_USERSETUP_PY']='1'
os.environ['MAYA_APP_DIR']=str(OUT/'maya_isolated_app')
import maya.standalone
maya.standalone.initialize(name='python')
from maya import cmds
from maya.api import OpenMaya as om

BLOCK={'script','expression','unknown','nodeGraphEditorInfo','camera','shadingEngine','materialInfo','phong','lambert','blinn','file','place2dTexture','bump2d','aiOptions','aiAOVDriver','aiAOVFilter'}
C=om.MMatrix([1,0,0,0,0,0,1,0,0,-1,0,0,0,0,0,1])

def name(n):
    return om.MFnDependencyNode(om.MSelectionList().add(n).getDependNode(0)).name()
def uid(n): return om.MFnDependencyNode(om.MSelectionList().add(n).getDependNode(0)).uuid().asString()
def world(n): return list(om.MSelectionList().add(n).getDagPath(0).inclusiveMatrix())
def max_world(n): return list(C.inverse()*om.MMatrix(world(n))*C)
def inputs(n):
    pairs=cmds.listConnections(n,source=True,destination=False,plugs=True,connections=True,skipConversionNodes=False) or []
    return [(pairs[i+1],pairs[i]) for i in range(0,len(pairs),2)]
def scalar_sources(plug,seen=None):
    seen=seen or set()
    if plug in seen: return []
    seen.add(plug)
    src=cmds.listConnections(plug,s=True,d=False,plugs=True,skipConversionNodes=False) or []
    if not src:
        n,a=plug.split('.',1)
        return [plug] if cmds.nodeType(n)=='transform' and a in (cmds.listAttr(n,userDefined=True) or []) else []
    out=[]
    for p in src:
        n=p.split('.',1)[0]
        if cmds.nodeType(n) in ('transform','joint'):
            out.extend(scalar_sources(p,seen))
        else:
            for upstream,_ in inputs(n): out.extend(scalar_sources(upstream,seen))
    return sorted(set(out))
def constraints_of(n):
    cons=set(cmds.listConnections(n,source=True,destination=False,type='constraint') or [])
    return sorted(c for c in cons if any(dst.split('.')[0]==n for _,dst in inputs(n) if dst.split('.')[0]==n and _.split('.')[0]==c))

try:
    if SOURCE.suffix.lower()!='.ma': raise ValueError('Expected a Maya ASCII (.ma) scene. Open .mb in Maya and export a current-scene snapshot.')
    from maya_export_source import clean_requirements, snapshot_body
    prepared = OUT / 'prepared_source.ma'
    removed = clean_requirements(SOURCE, prepared)
    from package_format import without_optional_rendering
    prepared.write_bytes(without_optional_rendering(prepared.read_bytes()))
    print('Maya export runtime: '+cmds.about(version=True),flush=True)
    if removed: print('Ignored unused plug-in records: '+', '.join(removed),flush=True)
    try:
        cmds.file(str(prepared),open=True,force=True,prompt=False,executeScriptNodes=False,ignoreVersion=True)
    except RuntimeError as exc:
        raise RuntimeError('Maya '+cmds.about(version=True)+' 无法完整读取绑定场景。若场景来自 Maya 2024，请在面板中选择 Maya 2024 的 mayapy.exe；必要的绑定插件也必须匹配后台版本。\n'+str(exc))
    missing=[n for n in ('root','MotionSystem','DeformationSystem') if not cmds.objExists(n)]
    if missing: raise ValueError('Missing ADV body rig nodes: '+', '.join(missing))
    # Package only the body graph, never unrelated models, materials or scene UI.
    original_source = SOURCE
    skin_influences=[]; meshes={'meshes':[]}
    if args.include_mesh:
        print('Extracting meshes and Skin weights...',flush=True)
        from maya_mesh_export import export_meshes
        meshes,skin_influences=export_meshes(cmds,om)
        (OUT/'meshes.json').write_text(json.dumps(meshes,separators=(',',':')),encoding='utf-8')
    SOURCE = OUT / original_source.name
    snapshot_body(cmds, SOURCE,extra_nodes=skin_influences)
    cmds.file(str(SOURCE),open=True,force=True,prompt=False,executeScriptNodes=False,ignoreVersion=True)
    controls=[]
    authored_controls={name(n.split('.')[0]) for n in (cmds.sets('ControlSet',q=True) or [])} if cmds.objExists('ControlSet') else set()
    for n in cmds.ls(type='transform'):
        path=cmds.ls(n,long=True)[0]
        if (cmds.listRelatives(n,shapes=True,type='nurbsCurve') or []) and '|FitSkeleton|' not in path and not path.endswith('|FitSkeleton') and 'Hair' not in n:
            # Accessory controls are often absent from ADV's ControlSet. Keep
            # every editable curve control, excluding the spline solver curve.
            shapes=cmds.listRelatives(n,shapes=True,type='nurbsCurve',noIntermediate=True) or []
            if n not in authored_controls and any(cmds.listConnections(s+'.worldSpace',s=False,d=True,type='ikHandle') for s in shapes): continue
            # Ignore bind/rest driver curves; editable controls have keyable TRS/custom attrs.
            channels=cmds.listAttr(n,keyable=True,unlocked=True) or []
            if channels: controls.append(n)
    output_joints=[n for n in (["root"]+(cmds.listRelatives('root',allDescendents=True,type='joint') or [])) if 'Hair' not in cmds.ls(n,long=True)[0]]
    output_joints=list(dict.fromkeys(output_joints+[name(n) for n in skin_influences]))
    seed=set(controls+output_joints)
    for root in ('MotionSystem','DeformationSystem'):
        seed.add(root); seed.update(cmds.listRelatives(root,allDescendents=True) or [])
    selected=set(); edges=set(); pending=list(seed)
    while pending:
        raw=pending.pop()
        if not cmds.objExists(raw): continue
        n=name(raw)
        if n in selected or cmds.nodeType(n) in BLOCK: continue
        selected.add(n)
        parent=cmds.listRelatives(n,parent=True) or []
        pending.extend(parent)
        for src,dst in inputs(n):
            sn=name(src.split('.')[0]); dn=name(dst.split('.')[0])
            if cmds.nodeType(sn) in BLOCK: continue
            edges.add((sn+'.'+src.split('.',1)[1],dn+'.'+dst.split('.',1)[1])); pending.append(sn)
        # Solver dependency is implicit in Maya, so record it explicitly.
        if cmds.nodeType(n)=='ikHandle':
            pending.extend(cmds.ikHandle(n,q=True,jointList=True) or [])
            pending.extend([cmds.ikHandle(n,q=True,endEffector=True)])
    ids={n:uid(n) for n in selected}
    graph={'schema':'adv.bodyrig.graph','version':2,'axis':'Maya Y-up','units':{'length':'cm','angle':'radian','time':'second'},
           'nodes':[],'connections':[],'dag_edges':[],'implicit_solvers':[],'excluded_types':sorted(BLOCK),'unserialized':[]}
    def endpoint(plug):
        n,a=plug.split('.',1)
        return {'node':ids[n],'attribute':a}
    for src,dst in sorted(edges):
        if src.split('.')[0] in ids and dst.split('.')[0] in ids: graph['connections'].append({'source':endpoint(src),'destination':endpoint(dst)})
    for n in sorted(selected):
        typ=cmds.nodeType(n); item={'id':ids[n],'name':n,'type':typ,'parameters':{}}
        if cmds.objectType(n,isAType='transform'):
            item['world_matrix']=world(n); item['max_world_matrix']=max_world(n)
            p=cmds.listRelatives(n,parent=True) or []
            if p and name(p[0]) in ids: graph['dag_edges'].append({'parent':ids[name(p[0])],'child':ids[n]})
        elif typ in ('nurbsCurve','locator'):
            p=cmds.listRelatives(n,parent=True) or []
            if p and name(p[0]) in ids: graph['dag_edges'].append({'parent':ids[name(p[0])],'child':ids[n]})
        attr_names=set(cmds.listAttr(n,write=True,multi=True) or [])
        attr_names.update(src.split('.',1)[1] for src,dst in edges if src.split('.',1)[0]==n)
        for attr in sorted(attr_names):
            plug=n+'.'+attr
            try:
                mp=om.MSelectionList().add(plug).getPlug(0)
                if mp.isCompound: continue
                atype=cmds.getAttr(plug,type=True)
                if atype in ('message','string','nurbsCurve','mesh','lattice','componentList','geometry','attributeAlias','TdataCompound'): continue
                if cmds.getAttr(plug,size=True)>1 and '[' not in attr and cmds.attributeQuery(attr,node=n,multi=True): continue
                if atype=='doubleAngle': value=mp.asMAngle().asRadians()
                elif atype=='doubleLinear': value=mp.asMDistance().asCentimeters()
                elif atype=='time': value=mp.asMTime().asUnits(om.MTime.kSeconds)
                else: value=cmds.getAttr(plug)
                if value is None: continue
                item['parameters'][attr]={'type':atype,'value':value,'connected':mp.isDestination}
            except (RuntimeError,TypeError,ValueError): pass
        if typ=='nurbsCurve':
            fn=om.MFnNurbsCurve(om.MSelectionList().add(n).getDagPath(0))
            item['curve']={'degree':fn.degree,'form':fn.form,'knots':list(fn.knots()),'cvs':[list(p) for p in fn.cvPositions()]}
        if typ.startswith('animCurve'):
            item['animation_curve']={'inputs':cmds.keyframe(n,q=True,floatChange=True),'values':cmds.keyframe(n,q=True,valueChange=True),
                                     'in_tangent':cmds.keyTangent(n,q=True,inTangentType=True),'out_tangent':cmds.keyTangent(n,q=True,outTangentType=True),
                                     'in_angle':cmds.keyTangent(n,q=True,inAngle=True),'out_angle':cmds.keyTangent(n,q=True,outAngle=True),
                                     'weighted':cmds.keyTangent(n,q=True,weightedTangents=True)}
            from maya_curve_export import native_samples
            item['animation_curve']['native_samples']=native_samples(om,n,item['animation_curve']['inputs'])
        graph['nodes'].append(item)
    constraint_items=[]
    for n in sorted(selected):
        typ=cmds.nodeType(n)
        if typ not in ('parentConstraint','pointConstraint','orientConstraint','scaleConstraint','poleVectorConstraint','aimConstraint'): continue
        command=getattr(cmds,typ); targets=command(n,q=True,targetList=True); aliases=command(n,q=True,weightAliasList=True)
        driven=set()
        for dst in cmds.listConnections(n,s=False,d=True,plugs=True) or []:
            target=name(dst.split('.')[0])
            if target in ids and cmds.nodeType(target) in ('transform','joint','ikHandle'): driven.add(target)
        constraint_items.append({'id':ids[n],'name':n,'type':typ,'driven':[ids[x] for x in sorted(driven)],
            'targets':[{'node':ids[t],'weight_plug':endpoint(n+'.'+a),'weight_sources':scalar_sources(n+'.'+a)} for t,a in zip(targets,aliases) if t in ids]})
    handles=[]
    for h in cmds.ls(type='ikHandle'):
        if h not in ids: continue
        joints=cmds.ikHandle(h,q=True,jointList=True); eff=cmds.ikHandle(h,q=True,endEffector=True)
        end_candidates=[p.split('.')[0] for p,_ in inputs(eff) if cmds.nodeType(p.split('.')[0])=='joint']
        end=name(end_candidates[0]) if end_candidates else None
        poles=cmds.listConnections(h,s=True,d=False,type='poleVectorConstraint') or []
        pole_targets=cmds.poleVectorConstraint(poles[0],q=True,targetList=True) if poles else []
        record={'handle':ids[h],'name':h,'solver':cmds.ikHandle(h,q=True,solver=True),'start':ids[joints[0]],
                'chain':[ids[j] for j in joints]+([ids[end]] if end and end in ids else []),
                'pole_targets':[ids[p] for p in pole_targets if p in ids], 'effector':ids.get(eff)}
        handles.append(record); graph['implicit_solvers'].append(record)
    matrix_blends=[]
    for n in cmds.ls(type='blendMatrix'):
        if n not in ids: continue
        for idx in cmds.getAttr(n+'.target',multiIndices=True) or []:
            weights=scalar_sources(n+'.target[{}].weight'.format(idx))
            if not any(p.endswith('.FKIKBlend') for p in weights): continue
            first=cmds.listConnections(n+'.inputMatrix',s=True,d=False,plugs=True) or []
            second=cmds.listConnections(n+'.target[{}].targetMatrix'.format(idx),s=True,d=False,plugs=True) or []
            matrix_blends.append({'id':ids[n],'name':n,'input':endpoint(first[0]) if first and first[0].split('.')[0] in ids else None,
                                  'target':endpoint(second[0]) if second and second[0].split('.')[0] in ids else None,
                                  'weight_sources':weights,'target_index':idx})
    switches=[]
    for control in controls:
        if not cmds.objExists(control+'.FKIKBlend'): continue
        low=cmds.attributeQuery('FKIKBlend',node=control,minimum=True)[0]
        high=cmds.attributeQuery('FKIKBlend',node=control,maximum=True)[0]
        relevant=[c for c in constraint_items if any(control+'.FKIKBlend' in t['weight_sources'] for t in c['targets'])]
        blends=[b for b in matrix_blends if control+'.FKIKBlend' in b['weight_sources']]
        chains=[]
        target_nodes={t['node'] for c in relevant for t in c['targets']}
        target_nodes.update(b['target']['node'] for b in blends if b['target'])
        for h in handles:
            if any(j in target_nodes for j in h['chain']): chains.append(h['handle'])
        switches.append({'node':ids[control],'name':control,'attribute':'FKIKBlend','range':[low,high],
                         'current':cmds.getAttr(control+'.FKIKBlend'),'constraints':[c['id'] for c in relevant],
                         'matrix_blends':[b['id'] for b in blends], 'solver_candidates':chains,
                         'direction':'inferred from sampled constraint weights, see verification'})
    controls_data=[]
    for n in sorted(controls):
        if n not in ids: continue
        entry={'id':ids[n],'name':n,'world_matrix':world(n),'max_world_matrix':max_world(n),'shapes':[],'channels':{},'attributes':{}}
        for a in cmds.listAttr(n,keyable=True,unlocked=True) or []:
            if cmds.getAttr(n+'.'+a,type=True) in ('double','doubleLinear','doubleAngle','float','bool','long','short','enum'):
                entry['channels'][a]={'type':cmds.getAttr(n+'.'+a,type=True),'value':cmds.getAttr(n+'.'+a),'connected':bool(cmds.listConnections(n+'.'+a,s=True,d=False))}
        for a in cmds.listAttr(n,userDefined=True,keyable=True) or []:
            if cmds.getAttr(n+'.'+a,type=True) not in ('double','float','bool','long','short','enum','doubleAngle'): continue
            p={'value':cmds.getAttr(n+'.'+a),'type':cmds.getAttr(n+'.'+a,type=True)}
            if cmds.attributeQuery(a,node=n,minExists=True): p['min']=cmds.attributeQuery(a,node=n,minimum=True)[0]
            if cmds.attributeQuery(a,node=n,maxExists=True): p['max']=cmds.attributeQuery(a,node=n,maximum=True)[0]
            entry['attributes'][a]=p
        for shape in cmds.listRelatives(n,shapes=True,type='nurbsCurve',noIntermediate=True) or []:
            fn=om.MFnNurbsCurve(om.MSelectionList().add(shape).getDagPath(0)); lo,hi=fn.knotDomain
            count=max(16,min(fn.numSpans*12,256)); pts=[fn.getPointAtParam(lo+(hi-lo)*i/count) for i in range(count+1)]
            rgb=cmds.getAttr(shape+'.overrideColorRGB')[0] if cmds.getAttr(shape+'.overrideRGBColors') else (cmds.colorIndex(cmds.getAttr(shape+'.overrideColor'),q=True) or [1,.7,0])
            entry['shapes'].append({'points':[[p.x,-p.z,p.y] for p in pts],'closed':fn.form!=om.MFnNurbsCurve.kOpen,'color':[int(v*255) for v in rgb]})
        controls_data.append(entry)
    bindings={'schema':'adv.bodyrig.bindings','version':2,'controls':controls_data,'output_bones':[{'id':ids[n],'name':n,'world_matrix':world(n),'max_world_matrix':max_world(n)} for n in output_joints],
              'constraints':constraint_items,'matrix_blends':matrix_blends,'ik_handles':handles,'ikfk':switches}
    # Only nodes needed for visual controls, output bones and their hierarchy are mirrored.
    visual=set(controls+output_joints)
    for n in list(visual):
        p=cmds.listRelatives(n,parent=True) or []
        while p:
            visual.add(name(p[0])); p=cmds.listRelatives(p[0],parent=True) or []
    view=[]
    for n in sorted(visual,key=lambda x:cmds.ls(x,long=True)[0].count('|')):
        if n not in ids: continue
        parent=cmds.listRelatives(n,parent=True) or []
        view.append({'id':ids[n],'name':n,'kind':'control' if n in controls else 'bone' if cmds.nodeType(n)=='joint' else 'helper',
                     'parent':ids[name(parent[0])] if parent and name(parent[0]) in ids else None,'world_matrix':max_world(n)})
    bindings['view']=view
    report={'source':str(SOURCE),'original_source':str(original_source),'exporter_maya_version':cmds.about(version=True),'source_sha256':hashlib.sha256(SOURCE.read_bytes()).hexdigest(),'selected_nodes':len(selected),'connections':len(graph['connections']),
            'include_mesh':args.include_mesh,'meshes':len(meshes['meshes']),'skinned_meshes':sum(bool(m['skin']) for m in meshes['meshes']),
            'node_types':dict(collections.Counter(n['type'] for n in graph['nodes']).most_common()),'controls':len(controls_data),'bones':len(output_joints),
            'ik_handles':len(handles),'ikfk':[dict({k:v for k,v in s.items() if k not in ('constraints','solver_candidates')},constraint_count=len(s['constraints'])) for s in switches],
            'excluded_script_nodes':cmds.ls(type='script'),'reference_script_execution':False}
    # Python 3.7 has no dict union.
    for filename,obj in [('graph.json',graph),('bindings.json',bindings),('extraction_report.json',report)]:
        (OUT/filename).write_text(json.dumps(obj,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='node_types'},indent=2))
except Exception:
    (OUT/'export_error.txt').write_text(traceback.format_exc(),encoding='utf-8'); print(traceback.format_exc()); raise
finally: maya.standalone.uninitialize()
from package_format import build_package
print('Saved',build_package(SOURCE,OUT,TARGET))
