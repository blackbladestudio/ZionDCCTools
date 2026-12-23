# -*- coding: utf-8 -*-
"""MA clip reader and namespace-local transfer for Maya 2024."""
import json
import math
import os
import re
import uuid
from collections import defaultdict, namedtuple
from contextlib import contextmanager
from pathlib import Path

import maya.cmds as c
import maya.mel as mel
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma

Curve = namedtuple('Curve', 'kind times values tangent pre post weighted extra')
Clip = namedtuple('Clip', 'curves switches unit paths')
TYPES = ('animCurveTA', 'animCurveTL', 'animCurveTU')
# Maya ASCII tangent codes differ from MFnAnimCurve constants.
TANGENT = {1: 1, 2: 2, 3: 3, 5: 5, 9: 4, 10: 8, 16: 9, 17: 10, 18: 11, 27: 27, 28: 28, 29: 29}
META = 'advMaTransferInfo'
PLUG = re.compile(r'^[\w:]+\.\w+$')


def _read_curve(kind, block, scale):
    times, values = [], []
    weighted, extra = True, defaultdict(dict)
    expected = None
    attrs = {'tan': 9, 'pre': 0, 'pst': 0}
    for flags, key, start, end, raw in re.findall(
            r'\bsetAttr\s+([^";]*)"\.(\w+)(?:\[(\d+)(?::(\d+))?\])?"([^;]*);', block):
        raw = raw.strip()
        if key == 'ktv':
            size = re.search(r'-s\s+(\d+)', flags)
            if size:
                expected = int(size[1])
            if not raw:
                continue
            data = list(map(float, raw.split()))
            if (int(start or 0) != len(times) or
                    len(data) != 2 * (1 + int(end or start or 0) - len(times)) or
                    not all(map(math.isfinite, data))):
                raise ValueError('关键帧数据不完整')
            times.extend(data[::2])
            values.extend(x * scale for x in data[1::2])
        elif key in attrs:
            attrs[key] = int(raw)
        elif key == 'wgt':
            weighted = raw in ('yes','true','1','on')
        elif key in ('kit','kot','kix','kiy','kox','koy','ktl','kwl','kbd'):
            if not raw:
                continue
            parts = raw.split()
            if len(parts) != int(end or start or 0) - int(start or 0) + 1:
                raise ValueError('切线数据不完整：'+key)
            for i, token in enumerate(parts,int(start or 0)):
                v = float({'yes':'1','no':'0','true':'1','false':'0'}.get(token,token))
                if not math.isfinite(v) or (key in ('kit','kot') and v not in TANGENT):
                    raise ValueError('暂不支持该切线类型。')
                extra[key][i] = v
        elif key not in ('ihi', 'nds', 'bin'):
            raise ValueError('含暂不支持的曲线属性 .%s，请先烘焙动画。' % key)
    if not all(map(math.isfinite, values)) or not times or expected not in (None, len(times)) or any(a >= b for a,b in zip(times,times[1:])):
        raise ValueError('关键帧缺失或时间重复')
    if attrs['tan'] not in TANGENT:
        raise ValueError('不支持此切线类型，请先烘焙动画。')
    return Curve(kind, times, values, TANGENT[attrs['tan']], attrs['pre'], attrs['pst'],weighted,extra)


def read_clip(path):
    """Read data only. Never execute MA commands or load external references."""
    path = Path(path)
    if path.suffix.lower() != '.ma':
        raise ValueError('请单选一个 .ma 动画文件。')
    data = path.read_bytes()
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = data.decode('gb18030')
    units = re.search(r'(?m)^currentUnit\s+([^;]+);', text)
    units = dict(re.findall(r'-([lat])\s+"?([\w.]+)', units[1])) if units else {}
    linear = {'centimeter':1, 'cm':1, 'm':100, 'meter':100, 'millimeter':.1,
              'mm':.1, 'inch':2.54, 'in':2.54, 'foot':30.48, 'ft':30.48}
    angular = {'degree':math.pi/180, 'deg':math.pi/180, 'radian':1, 'rad':1}
    scales = dict(zip(TYPES, [angular.get(units.get('a','deg')), linear.get(units.get('l','cm')), 1]))
    # Unloaded references store curve connections via RN.phl[index].
    edits = {}
    for dst, rn, idx in re.findall(
            r'\b5\s+\d+\s+"[^"]+"\s+"([^"]+)"\s+"([^"]+)\.(?:placeHolderList|phl)\[(\d+)\]"', text):
        edits['%s.phl[%s]' % (rn,idx)] = dst
    links = defaultdict(list)
    paths = {}
    for src, dst in re.findall(r'(?m)^connectAttr\s+(?:-f\s+)?"([^"]+)\.(?:o|output)"\s+"([^"]+)"', text):
        dst = dst.replace('.placeHolderList[','.phl[')
        target = edits.get(dst,dst)
        links[src].append(target.split('|')[-1])
        node = target.split('.')[0]
        paths[node.rsplit(':',1)[-1]] = _hierarchy(node)
    curves, namespaces = {}, set()
    for block in re.split(r'(?m)^(?:createNode|select|connectAttr)\s+', text):
        match = re.match(r'(animCurveT\w+)\s+[^;]*?-n\s+"([^"]+)"', block)
        if not match:
            if block.startswith(('animCurveT','animLayer ','animBlendNode')):
                raise ValueError('存在无法解析的时间曲线或动画层，请先烘焙为直接控制器动画。')
            continue
        kind, src = match.groups()
        if len(links[src]) != 1 or not PLUG.fullmatch(links[src][0]) or not scales.get(kind):
            raise ValueError('无法唯一解析动画曲线或单位：' + src)
        ns, _, plug = links[src][0].rpartition(':')
        namespaces.add(ns)
        if len(namespaces) > 1 or plug in curves:
            raise ValueError('源动画含多个角色或重复通道，请拆分后再导入。')
        curves[plug] = _read_curve(kind, block, scales[kind])
    if not curves:
        raise ValueError('文件中没有可导入的时间关键帧。')
    switches = _read_switches(text,namespaces,curves,paths)
    return Clip(curves,switches,units.get('t',''),paths)


def _hierarchy(path):
    return tuple(p.rsplit(':',1)[-1] for p in path.split('|') if p)


def _switch(attr):
    # Handle common naming variations without imposing a rig's blend range.
    return bool(re.search(r'ikfk|fkik', attr.lower().replace('_','')))


def _read_switches(text, namespaces, curves, paths):
    switches = {}
    def record(path, attr, value):
        ns, _, node = path.split('|')[-1].rpartition(':')
        key = node + '.' + attr
        if ns in namespaces and _switch(attr) and key not in curves and PLUG.fullmatch(key):
            switches[key] = float(value)
            paths.setdefault(node, _hierarchy(path))
    number = r'([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?)'
    for path, attr, value in re.findall(
            r'\b2\s+"([^"]+)"\s+"(\w+)"\s+"\s*(?:-k\s+\w+\s+)?'+number+r'\s*"',text):
        record(path,attr,value)
    for block in re.split(r'(?m)^(?:createNode|select|connectAttr)\s+',text):
        match = re.match(r'(?:transform|joint)\s+[^;]*?-n\s+"([^"]+)"',block)
        if match:
            for attr, value in re.findall(r'\bsetAttr\s+(?:-k\s+\w+\s+)?"\.(\w+)"\s+'+number+r'\s*;',block):
                record(match[1],attr,value)
    return switches


def namespaces():
    items = c.namespaceInfo(':', listOnlyNamespaces=True, recurse=True) or []
    return sorted(n.lstrip(':') for n in items if n.lstrip(':').split(':')[0] not in ('UI','shared')
                  and c.ls(':'+n.lstrip(':')+':*', type='transform'))


def _ref(node):
    return c.referenceQuery(node,referenceNode=True) if c.referenceQuery(node,isNodeReferenced=True) else None


def _branch_match(node, ns, source):
    # A controller can have lost its subnamespace. Require a matching DAG
    # suffix through at least two ancestors and a unique target branch.
    parts = node.strip('|').split('|')
    matched = 0
    for left,right in zip(reversed(_hierarchy(node)),reversed(source)):
        if left != right:
            break
        matched += 1
    if matched < 3:
        return False
    outer = ns.rpartition(':')[0]
    for i in range(len(parts)-2,len(parts)-matched-1,-1):
        owner = parts[i].rpartition(':')[0]
        if owner == ns:
            return _ref(node) == _ref('|'+'|'.join(parts[:i+1]))
        if owner != outer:
            return False
    return False


def _resolve(ns, name, source=()):
    found = c.ls(':'+ns+':'+name, long=True, type='transform') or []
    if len(found) == 1:
        return found[0]
    if found:
        matches = [n for n in found if len(source)>=2 and _hierarchy(n)[-len(source):]==source]
    else:
        outer = ns.rpartition(':')[0]
        query = ':' + (outer+':' if outer else '') + name
        matches = [n for n in c.ls(query,long=True,type='transform') or [] if _branch_match(n,ns,source)]
    if len(matches)==1:
        return matches[0]
    raise ValueError('控制器缺失或重名：'+ns+':'+name)


def _plan(ns, clip):
    if ns not in namespaces():
        raise ValueError('目标不存在，请 Refresh 后重新选择。')
    if c.namespace(q=True, relativeNames=True):
        raise ValueError('请先关闭 Maya 相对命名空间模式。')
    resolved, keys, changes, conflicts = {}, {}, {}, []
    for key in list(clip.curves)+list(clip.switches):
        name, attr = key.split('.')
        if name not in resolved:
            resolved[name] = _resolve(ns,name,clip.paths.get(name,()))
        node = resolved[name]
        plug = node+'.'+attr
        if not c.objExists(plug):
            raise ValueError('属性不匹配：'+key)
        plug = node+'.'+c.attributeQuery(attr,node=node,longName=True)
        if plug in keys:
            raise ValueError('源动画通道重复：'+key)
        if c.connectionInfo(plug,isDestination=True) or not c.getAttr(plug,settable=True):
            conflicts.append(key)
            continue
        kind = c.getAttr(plug,type=True)
        if key in clip.curves:
            curve = clip.curves[key]
            allowed = {'animCurveTA':('doubleAngle',), 'animCurveTL':('doubleLinear',),
                       'animCurveTU':('bool','enum','float','double','long','short','byte')}
            if kind not in allowed[curve.kind]:
                raise ValueError('属性类型不符：'+key)
            keys[plug] = curve
        else:
            value = clip.switches[key]
            if (kind not in ('double','float','long','short','bool','enum','byte') or not math.isfinite(value)
                    or (c.attributeQuery(attr,node=node,minExists=True) and value<c.attributeQuery(attr,node=node,minimum=True)[0])
                    or (c.attributeQuery(attr,node=node,maxExists=True) and value>c.attributeQuery(attr,node=node,maximum=True)[0])):
                raise ValueError('FK/IK 开关不兼容：'+key)
            if c.getAttr(plug) != value:
                changes[plug] = value
    if conflicts:
        raise ValueError('有 %d 个通道已有关键帧、驱动或锁定：%s。\n未写入。请核对目标；已有动画可先用 DeleteKey 删除，驱动或锁定需手动检查。'
                         % (len(conflicts), '、'.join(conflicts[:3])))
    return keys, changes


@contextmanager
def _transaction(label):
    if not c.undoInfo(q=True,state=True):
        raise ValueError('请启用 Maya 撤销队列后再操作。')
    # If the very first Maya command fails, the previous operation must
    # never be undone even when it was another import or deletion.
    label += '_' + uuid.uuid4().hex[:8]
    c.undoInfo(openChunk=True,chunkName=label)
    try:
        yield
    except Exception:
        c.undoInfo(closeChunk=True)
        if c.undoInfo(q=True,undoName=True) == label:
            c.undo()
        raise
    else:
        c.undoInfo(closeChunk=True)


def _time_unit(unit):
    aliases = {'game':'Games','film':'Film','pal':'PALFrame','ntsc':'NTSCFrame',
               'show':'ShowScan','palf':'PALField','ntscf':'NTSCField','sec':'Seconds',
               'millisec':'Milliseconds','min':'Minutes','hour':'Hours'}
    enum = aliases.get(unit,unit.replace('.','_').upper())
    result = getattr(om.MTime,'k'+enum,None)
    if result is None or not re.fullmatch(r'[\d.]+(?:fps|df)|'+ '|'.join(aliases),unit):
        raise ValueError('无法确认源文件的时间单位：'+unit)
    return result


def _tangents(fn, curve):
    data = curve.extra
    if fn.isWeighted != curve.weighted:
        fn.setIsWeighted(curve.weighted)
    for i in sorted({idx for values in data.values() for idx in values}):
        fn.setTangentsLocked(i,False)
        fn.setWeightsLocked(i,False)
        for side, incoming in (('i',True),('o',False)):
            code = data.get('k'+side+'t',{}).get(i)
            if code is not None:
                (fn.setInTangentType if incoming else fn.setOutTangentType)(i,TANGENT[code])
            tangent = (fn.inTangentType if incoming else fn.outTangentType)(i)
            if tangent == oma.MFnAnimCurve.kTangentFixed:
                x = data.get('k'+side+'x',{}).get(i,0.0)
                y = data.get('k'+side+'y',{}).get(i,0.0)
                fn.setTangent(i,x,y,incoming,convertUnits=False)
        fn.setTangentsLocked(i,bool(data.get('ktl',{}).get(i,True)))
        fn.setWeightsLocked(i,bool(data.get('kwl',{}).get(i,False)))
        if i in data.get('kbd',{}):
            fn.setIsBreakdown(i,bool(data['kbd'][i]))


def _create_curve(plug, curve, metadata, source_unit):
    name = c.createNode(curve.kind, name=':advMA_'+plug.split('|')[-1].replace(':','_').replace('.','_')+'#',
                        skipSelect=True)
    sel = om.MSelectionList()
    sel.add(name)
    fn = oma.MFnAnimCurve(sel.getDependNode(0))
    times = om.MTimeArray([om.MTime(t,source_unit) for t in curve.times])
    tin = 4 if curve.tangent in (5,10) else curve.tangent
    fn.addKeys(times,om.MDoubleArray(curve.values),tin,curve.tangent)
    _tangents(fn,curve)
    if fn.numKeys != len(curve.times):
        raise ValueError('目标时间精度不足：'+plug)
    c.setAttr(name+'.pre',curve.pre)
    c.setAttr(name+'.pst',curve.post)
    c.addAttr(name,longName=META,dataType='string')
    c.setAttr(name+'.'+META,json.dumps(metadata),type='string')
    c.connectAttr(name+'.output',plug)
    if not c.isConnected(name+'.output',plug):
        raise RuntimeError('连接失败：'+plug)


def _confirm(title, message, action):
    return c.confirmDialog(title=title,message=message,button=[action,'取消'],defaultButton='取消',
                           cancelButton='取消',dismissString='取消',icon='warning') == action


def transfer(path, ns):
    clip = read_clip(path)
    keys, changes = _plan(ns,clip)
    source_unit = _time_unit(clip.unit)
    count = sum(len(k.times) for k in keys.values())
    saved = {p.split('|')[-1].split(':')[-1]: [c.getAttr(p),v] for p,v in changes.items()}
    with _transaction('ADV_MA_Import'):
        # Preserve the time in seconds of any existing animation when changing fps.
        if source_unit != om.MTime.uiUnit():
            c.currentUnit(time=clip.unit,updateAnimation=True)
        if source_unit != om.MTime.uiUnit():
            raise RuntimeError('场景帧率无法切换为源文件帧率。')
        first = min(k.times[0] for k in keys.values())
        last = max(k.times[-1] for k in keys.values())
        for plug, curve in keys.items():
            name = plug.split('|')[-1].split(':')[-1].split('.')[0]
            metadata = dict(ns=ns,old=c.getAttr(plug),switches=saved)
            if plug.split('|')[-1].rpartition(':')[0] != ns:
                metadata['branch'] = clip.paths[name]
            _create_curve(plug,curve,metadata,source_unit)
        for plug, value in changes.items():
            c.setAttr(plug,value)
        if last > first:
            c.playbackOptions(ast=first,aet=last,min=first,max=last)
    return '%s · %g fps · %d 条曲线 · %d 个键 · %g – %g 帧' % (ns,om.MTime(1,om.MTime.kSeconds).asUnits(source_unit),len(keys),count,first,last)


def _targets(ns):
    """Trace actual outgoing plugs. Never infer ownership from a curve name."""
    targets, restore = [], {}
    for name in c.ls(type=list(TYPES)) or []:
        sel = om.MSelectionList()
        sel.add(name)
        dep = om.MFnDependencyNode(sel.getDependNode(0))
        dests = dep.findPlug('output',False).destinations()
        for dest in dests:
            if not dest.node().hasFn(om.MFn.kTransform):
                continue
            node = om.MFnDagNode(dest.node()).fullPathName()
            leaf = node.split('|')[-1]
            owner = leaf.rpartition(':')[0]
            tagged = c.objExists(name+'.'+META)
            if owner != ns and not tagged:
                continue
            info = json.loads(c.getAttr(name+'.'+META)) if tagged else {}
            if tagged and info['ns'] != ns:
                continue
            if owner != ns and not _branch_match(node,ns,info.get('branch',())):
                continue
            attr = dest.partialName(useLongNames=True)
            plug = node+'.'+attr
            if (len(dests)!=1 or c.referenceQuery(name,isNodeReferenced=True)
                    or c.lockNode(name,q=True,lock=True)[0] or c.getAttr(plug,lock=True)
                    or not c.isConnected(name+'.output',plug)
                    or c.listConnections(name+'.input',s=True,d=False,type='time') !=
                       c.listConnections(name+'.input',s=True,d=False)):
                raise ValueError('检测到共享、引用、锁定或非直接动画。已停止删除：'+leaf+'.'+attr)
            targets.append((name,plug,info.get('old')))
            for key, pair in info.get('switches',{}).items():
                if not PLUG.fullmatch(key) or ':' in key or not _switch(key.split('.')[1]):
                    continue
                target = ns+':'+key
                if (c.objExists(target) and c.getAttr(target,settable=True)
                        and not c.connectionInfo(target,isDestination=True) and c.getAttr(target)==pair[1]):
                    restore[target] = pair[0]
    return targets, restore


def delete_keys(ns, confirm=_confirm):
    if ns not in namespaces() or c.namespace(q=True,relativeNames=True):
        raise ValueError('请关闭相对命名空间模式并 Refresh 选择有效目标。')
    targets, restore = _targets(ns)
    if not targets:
        raise ValueError('所选目标没有可直接删除的时间曲线。')
    count = sum(c.keyframe(n,q=True,keyframeCount=True) for n,p,v in targets)
    msg = '%s\n删除全部 %d 条直接动画曲线（%d 个键），包括手动设置的键。\n恢复 %d 个未被改动的 FK/IK 开关。可用 Ctrl+Z 撤销。' % (
        ns,len(targets),count,len(restore))
    if any(p.split('|')[-1].rpartition(':')[0] != ns for _,p,_ in targets):
        msg += '\n包含按层级匹配的控制器。'
    if not confirm('确认删除关键帧',msg,'删除'):
        return
    with _transaction('ADV_MA_DeleteKey'):
        c.delete([n for n,p,v in targets])
        for _,plug,old in targets:
            if old is not None:
                c.setAttr(plug,old)
        for plug,value in restore.items():
            c.setAttr(plug,value)
    return '已删除 %d 条曲线 · %d 个键' % (len(targets),count)


def is_ma():
    return c.optionMenu('advInputMode',q=True,sl=True)==2


def refresh(*_):
    # References belong to the scene. Changing the target never changes the file field.
    paths = sorted(set(c.file(q=True,reference=True) or []))
    label = paths[0] if len(paths)==1 else ('已加载 %d 个引用' % len(paths) if paths else '')
    c.textFieldButtonGrp('advMAReference',e=True,tx=label,ann='\n'.join(paths))
    menu = 'advNamespace'
    current = c.optionMenu(menu,q=True,value=True) if c.optionMenu(menu,q=True,numberOfItems=True) else ''
    for item in c.optionMenu(menu,q=True,itemListLong=True) or []:
        c.deleteUI(item)
    items = namespaces()
    for name in items:
        c.menuItem(parent=menu,label=name)
    if items:
        c.optionMenu(menu,e=True,value=current if current in items else items[0])
    c.optionMenu(menu,e=True,en=bool(items))
    for button in ('advImport','advDelete'):
        c.button(button,e=True,en=bool(items))


def action(remove=False):
    try:
        if not is_ma() or not c.optionMenu('advNamespace',q=True,numberOfItems=True):
            c.warning('请先加载引用并刷新。')
            return
        ns = c.optionMenu('advNamespace',q=True,value=True)
        if remove:
            msg = delete_keys(ns)
        else:
            files = c.textScrollList('fbxFileList_tsl',q=True,si=True) or []
            if len(files)!=1:
                c.warning('请单选一个 .ma 动画文件。')
                return
            path = os.path.join(c.textFieldButtonGrp('fbxPath_tfb',q=True,tx=True),files[0])
            msg = transfer(path,ns)
        if msg:
            om.MGlobal.displayInfo(msg)
    except (ValueError, OSError) as exc:
        c.warning(str(exc))
    except Exception as exc:
        c.warning(str(exc))
        c.confirmDialog(title='MA 操作异常',message=str(exc),button=['确定'],icon='critical')


def populate(folder):
    c.textScrollList('fbxFileList_tsl',e=True,ra=True)
    if not folder:
        return
    suffix = ('.ma',) if is_ma() else ('.fbx','.ma','.mb')
    try:
        files = sorted((f.name for f in os.scandir(folder) if f.is_file() and
                        f.name.lower().endswith(suffix)),key=str.casefold)
    except OSError as exc:
        c.warning(str(exc))
        return
    if files:
        c.textScrollList('fbxFileList_tsl',e=True,append=files)



def resize(*_):
    if c.window('fbxToAdv_win',exists=True):
        c.window('fbxToAdv_win',e=True,height=1)


_inputs = {}
_active_ma = False


def toggle(*_):
    global _active_ma
    ma = is_ma()
    if ma == _active_ma:
        return
    folder = c.textFieldButtonGrp('fbxPath_tfb',q=True,tx=True)
    _inputs[_active_ma] = (folder, c.textScrollList('fbxFileList_tsl',q=True,si=True) or [])
    folder, selection = _inputs.get(ma,(folder if ma else '', []))
    _active_ma = ma
    c.textFieldButtonGrp('fbxPath_tfb',e=True,tx=folder)
    c.textScrollList('fbxFileList_tsl',e=True,deselectAll=True,ams=not ma)
    for layout in ('advCharacterRow','advFBXRig'):
        c.layout(layout,e=True,manage=not ma,visible=not ma)
    for layout in ('advMARig','advMATools'):
        c.layout(layout,e=True,manage=ma,visible=ma)
    c.columnLayout('advOutput',e=True,enable=not ma)
    c.frameLayout('advRetargetFrame',e=True,collapse=ma)
    populate(folder)
    available = set(c.textScrollList('fbxFileList_tsl',q=True,ai=True) or [])
    for name in selection:
        if name in available:
            c.textScrollList('fbxFileList_tsl',e=True,si=name)
    if ma:
        refresh()
    resize()


def build_tools():
    global _active_ma
    _active_ma = False
    _inputs.clear()
    c.columnLayout('advMATools',adj=True,manage=False,visible=False)
    c.formLayout('advMAActions',h=32)
    refresh_btn = c.button('advRefresh',label='Refresh',command=refresh,w=62,h=26)
    menu = c.optionMenu('advNamespace',ann='目标命名空间',h=26)
    import_btn = c.button('advImport',label='Import',command=lambda *_:action(),en=False,w=58,h=26)
    delete_btn = c.button('advDelete',label='DeleteKey',command=lambda *_:action(True),en=False,w=73,h=26)
    controls = [refresh_btn,menu,import_btn,delete_btn]
    c.formLayout('advMAActions',e=True,
                 attachForm=[(b,'top',3) for b in controls]+[(refresh_btn,'left',3),(delete_btn,'right',3)],
                 attachControl=[(menu,'left',4,refresh_btn),(menu,'right',4,import_btn),
                                (import_btn,'right',4,delete_btn)])
    c.setParent('..')
    c.setParent('..')


def reference_editor(*_):
    mel.eval('ReferenceEditor;')
