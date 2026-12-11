"""Data-only package checks shared by exporter and Max loader."""
import hashlib,json,re,zipfile
from pathlib import Path

ALLOWED={'requires','currentUnit','fileInfo','createNode','rename','setAttr','addAttr','connectAttr','disconnectAttr','select','relationship','lockNode','dataStructure'}
def scene_commands(text):
    quoted=escape=comment=False; buffer=[]; i=0
    while i<len(text):
        c=text[i]
        if comment:
            if c=='\n': comment=False
            i+=1; continue
        if not quoted and text[i:i+2]=='//': comment=True; i+=2; continue
        buffer.append(c)
        if quoted:
            if escape: escape=False
            elif c=='\\': escape=True
            elif c=='"': quoted=False
        elif c=='"': quoted=True
        elif c==';':
            yield ''.join(buffer).strip(); buffer=[]
        i+=1
    if ''.join(buffer).strip(): raise ValueError('Unterminated scene command')

def validate_scene(data):
    commands=list(scene_commands(data.decode('latin1')))
    used={c.split(None,1)[0] for c in commands}
    if used-ALLOWED: raise ValueError('Unsupported scene commands: '+repr(used-ALLOWED))
    if any(re.match(r'createNode\s+(script|expression)\b',c) for c in commands):
        raise ValueError('Script and expression nodes are not supported in this package')
    return sorted(used)

def sanitized_scene(source):
    text=Path(source).read_bytes().decode('latin1')
    text=re.sub(r'^createNode script\b[^\n]*\n.*?(?=^createNode |^select |\Z)','',text,flags=re.M|re.S)
    if 'maya_secure_system' in text or 'codeExtractor' in text: raise ValueError('Unexpected embedded startup code')
    data=without_optional_rendering(text.encode('latin1'))
    validate_scene(data); return data

def without_optional_rendering(data):
    """Strip Arnold-only requirements/data; never match aimMatrix or rig aim attrs."""
    text=data.decode('latin1'); commands=list(scene_commands(text))
    render_types=set()
    for c in commands:
        if c.startswith('requires ') and re.search(r'"mtoa"\s+"[^\"]+"',c):
            render_types.update(re.findall(r'-nodeType\s+"([^\"]+)"',c))
    # Also handle files that omit -nodeType flags on requires.
    render_types.update(('aiOptions','aiAOVFilter','aiAOVDriver','hardwareRenderingGlobals',
                         'hardwareRenderGlobals','renderGlobals','renderQuality','resolution',
                         'colorManagementGlobals'))
    # Maya 2024 writes newer viewport attributes such as .dli on default nodes.
    # These renderer settings play no part in the body solver and fail in 2022.
    removed={'hardwareRenderingGlobals','hardwareRenderGlobals','defaultHardwareRenderGlobals',
             'defaultRenderGlobals','defaultRenderQuality','defaultResolution','defaultColorMgtGlobals'}
    for c in commands:
        match=re.match(r'createNode\s+(\w+)\b',c)
        if match and match.group(1) in render_types:
            n=re.search(r'-n\s+"([^\"]+)"',c)
            if n: removed.add(n.group(1))
    result=[]; skip_node=False
    for c in commands:
        verb=c.split(None,1)[0]
        if verb=='requires' and re.search(r'"mtoa"\s+"[^\"]+"',c): continue
        if verb=='createNode':
            skip_node=re.match(r'createNode\s+(\w+)\b',c).group(1) in render_types
            if skip_node: continue
        elif verb=='select':
            targets=re.findall(r'"([^\"]*)"',c) or c.rstrip(';').split()[1:]
            skip_node=any(q.lstrip(':') in removed for q in targets)
            if skip_node: continue
        if skip_node and verb in ('rename','setAttr','addAttr','lockNode'): continue
        if verb in ('connectAttr','disconnectAttr','relationship'):
            quoted=re.findall(r'"([^\"]*)"',c)
            if any(q.split('.')[0].lstrip(':') in removed for q in quoted): continue
        if verb=='setAttr':
            quoted=re.findall(r'"([^\"]*)"',c)
            if quoted and re.search(r'(^|\.)ai_',quoted[0]): continue
        result.append(c)
    headers='\n'.join(line for line in text.splitlines()[:12] if line.startswith('//'))
    return (headers+'\n'+'\n'.join(result)+'\n').encode('latin1')

def build_package(source,definition,target):
    source=Path(source); definition=Path(definition); target=Path(target)
    clean=sanitized_scene(source)
    report=json.loads((definition/'extraction_report.json').read_text(encoding='utf-8'))
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    if digest!=report['source_sha256']: raise ValueError('Source changed after definition extraction')
    content={name:(definition/name).read_bytes() for name in ('bindings.json','graph.json','extraction_report.json')}
    content['rig_source.ma']=clean
    if report.get('include_mesh') and (definition/'meshes.json').exists(): content['meshes.json']=(definition/'meshes.json').read_bytes()
    manifest={'schema':'adv.bodyrig.package','version':2,'character':source.stem,'backend':'maya2022_reference',
        'source_sha256':digest,'clean_scene_sha256':hashlib.sha256(clean).hexdigest(),
        'maya_version':'2022','max_target':'2024','max_units':'cm','max_up':'Z','revision':'3.0-native-aux',
        'supported_backends':['max_native','maya_reference'],
        'exporter_maya_version':report.get('exporter_maya_version','2022'),
        'meshes':report.get('meshes',0),'skinned_meshes':report.get('skinned_meshes',0),
        'optional_render_dependencies_removed':['mtoa'],
        'script_nodes_removed':report['excluded_script_nodes'],'source_commands':validate_scene(clean),
        'hashes':{name:hashlib.sha256(data).hexdigest() for name,data in content.items()}}
    content['manifest.json']=json.dumps(manifest,indent=2).encode('utf-8')
    target.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED) as archive:
        for name,data in content.items(): archive.writestr(name,data)
    (definition/'manifest.json').write_bytes(content['manifest.json'])
    return target

def read_package(package):
    with zipfile.ZipFile(package) as archive:
        names=('manifest.json','bindings.json','rig_source.ma')
        if any(archive.getinfo(n).file_size>128*1024*1024 for n in names): raise ValueError('Package entry too large')
        content={n:archive.read(n) for n in names}
        if 'meshes.json' in archive.namelist():
            if archive.getinfo('meshes.json').file_size>512*1024*1024: raise ValueError('Mesh data too large')
            content['meshes.json']=archive.read('meshes.json')
    manifest=json.loads(content['manifest.json'])
    if manifest.get('schema')!='adv.bodyrig.package' or manifest.get('version')!=2: raise ValueError('Unsupported bodyrig package')
    for name in ('bindings.json','rig_source.ma')+ (('meshes.json',) if 'meshes.json' in content else ()):
        expected=manifest.get('hashes',{}).get(name)
        if not expected or hashlib.sha256(content[name]).hexdigest()!=expected: raise ValueError('Package checksum mismatch: '+name)
    validate_scene(content['rig_source.ma'])
    return content
