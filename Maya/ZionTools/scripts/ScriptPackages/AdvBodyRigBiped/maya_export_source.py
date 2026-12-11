"""Create a body-only snapshot without editing or saving the live scene."""
import re, json
from pathlib import Path

def export_command(mayapy, worker, source, output, include_mesh=False):
    # Some Maya 2024 mayapy builds decode Windows argv through the ANSI code page.
    # Use an ASCII-only bootstrap; restore Unicode paths inside Python.
    job = json.dumps({'worker':str(worker),'folder':str(Path(worker).parent),
                      'source':str(source),'output':str(output),'mesh':bool(include_mesh)},ensure_ascii=True)
    code = ('import json,runpy,sys; job=json.loads(%r); '
            'sys.path.insert(0,job["folder"]); '
            'sys.argv=[job["worker"],"--source",job["source"],"--output",job["output"]]; '
            'sys.argv.extend(["--include-mesh"] if job["mesh"] else []); '
            'runpy.run_path(job["worker"],run_name="__main__")') % job
    return [str(mayapy),'-u','-c',code]

def clean_requirements(source, target):
    text = Path(source).read_bytes().decode('latin1')
    node_types = set(re.findall(r'^createNode\s+(\S+)', text, re.M))
    data_types = set(re.findall(r'-type\s+"([^\"]+)"', text))
    removed = []
    def requirement(match):
        command = match.group(0)
        quoted = re.findall(r'"([^\"]*)"', command)
        # Final two strings are the plug-in name and version.
        plugin = quoted[-2] if len(quoted) >= 2 else ''
        types = set(re.findall(r'-nodeType\s+"([^\"]+)"', command))
        data = set(re.findall(r'-dataType\s+"([^\"]+)"', command))
        if re.match(r'requires\s+"?maya"?\s', command) or types & node_types or data & data_types:
            return command
        # Old unknownPlugin records contain no types and describe no usable nodes.
        removed.append(plugin)
        return ''
    text = re.sub(r'^requires\b[^;]*;', requirement, text, flags=re.M)
    Path(target).write_bytes(text.encode('latin1'))
    return removed

def snapshot_body(cmds, target, include_mesh=False, extra_nodes=()):
    selection = cmds.ls(selection=True, long=True) or []
    modified = cmds.file(query=True, modified=True)
    nodes = ['root', 'MotionSystem', 'DeformationSystem']
    nodes.extend(extra_nodes)
    if include_mesh:
        if cmds.objExists('Geometry'): nodes.append('Geometry')
        for shape in cmds.ls(type='mesh',long=True,noIntermediate=True) or []:
            if cmds.ls(cmds.listHistory(shape,pruneDagObjects=True) or [],type='skinCluster'):
                nodes.extend(cmds.listRelatives(shape,parent=True,fullPath=True) or [])
    if cmds.objExists('ControlSet'):
        nodes.append('ControlSet')
        nodes.extend(cmds.sets('ControlSet', query=True) or [])
    nodes = list(dict.fromkeys(nodes))
    try:
        cmds.select(nodes, replace=True, noExpand=True)
        cmds.file(str(target), exportSelected=True, force=True, type='mayaAscii',
                  preserveReferences=False, shader=False, constructionHistory=True,
                  constraints=True, expressions=True, channels=True)
    finally:
        if selection: cmds.select(selection, replace=True, noExpand=True)
        else: cmds.select(clear=True)
        cmds.file(modified=modified)
    if include_mesh: return []  # Large mesh cleanup runs in the background process.
    removed = clean_requirements(target, target)
    from package_format import without_optional_rendering
    Path(target).write_bytes(without_optional_rendering(Path(target).read_bytes()))
    return removed
