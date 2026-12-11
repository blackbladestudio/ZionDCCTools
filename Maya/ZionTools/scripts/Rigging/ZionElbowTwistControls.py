# -*- coding: utf-8 -*-
"""在 Zion 双臂绑定上创建可打关键帧的肘部扭转控制器。"""

import math

from maya import cmds


TITLE = '肘部扭转控制器'
UNDO_CHUNK = 'ZionCreateElbowTwistControls'
CHANNELS = (
	('Elbow', 'twistAddition', 'Elbow Twist Addition'),
	('ElbowPart1', 'forearm01TwistAddition', 'Forearm 01 Twist Addition'),
	('ElbowPart2', 'forearm02TwistAddition', 'Forearm 02 Twist Addition'),
)


def _qualified(namespace, name):
	return ':' + ':'.join(filter(None, (namespace, name)))


def _namespace(node):
	return node.rsplit('|', 1)[-1].lstrip(':').rpartition(':')[0]


def _required(namespace, name, node_type):
	qualified = _qualified(namespace, name)
	matches = cmds.ls(qualified, type=node_type, long=True) or []
	if len(matches) != 1:
		raise RuntimeError('需要唯一的 {}（{}），找到 {} 个。'.format(qualified, node_type, len(matches)))
	return matches[0] if matches[0].startswith('|') else qualified


def _rig_namespace():
	right = cmds.ls('::Elbow_R', type='joint', long=True) or []
	left = cmds.ls('::Elbow_L', type='joint', long=True) or []
	choices = {_namespace(node) for node in right} & {_namespace(node) for node in left}
	if not choices:
		raise RuntimeError('场景里没有找到同时包含 Elbow_L 和 Elbow_R 的 Zion 绑定。')
	selected = {_namespace(node) for node in cmds.ls(selection=True, objectsOnly=True, long=True) or []}
	candidates = choices & selected or choices
	if len(candidates) != 1:
		raise RuntimeError('场景里有多个角色，请只选中目标角色的一个骨骼或控制器再运行。')
	return next(iter(candidates))


def _radius(elbow, wrist, driver):
	start = cmds.xform(elbow, query=True, worldSpace=True, translation=True)
	end = cmds.xform(wrist, query=True, worldSpace=True, translation=True)
	length = math.sqrt(sum((a - b) ** 2 for a, b in zip(start, end)))
	matrix = cmds.getAttr(driver)
	scale = sum(math.sqrt(sum(value ** 2 for value in matrix[i:i + 3])) for i in (4, 8)) / 2.0
	if length <= 1e-6 or scale <= 1e-6:
		raise RuntimeError('{} 的前臂长度或缩放接近 0，无法确定控制器尺寸。'.format(elbow))
	return length * 0.15 / scale


def _arm(namespace, side):
	driver = _required(namespace, 'ElbowBM_' + side, 'blendMatrix') + '.outputMatrix'
	group_name = _qualified(namespace, 'ZionElbowTwistFollow_' + side)
	control_name = _qualified(namespace, 'ZionElbowTwist_CTRL_' + side)
	group = '|' + group_name[1:]
	control = group + '|' + control_name[1:]
	plugs = []
	for joint_name, attr, label in CHANNELS:
		joint = _required(namespace, '{}_{}'.format(joint_name, side), 'joint')
		destination = joint + '.twistAddition'
		if not cmds.objExists(destination) or cmds.getAttr(destination, type=True) != 'double':
			raise RuntimeError('{} 缺少预期的 twistAddition 数值属性。'.format(joint))
		plugs.append((attr, label, destination))
	return {
		'driver': driver, 'group_name': group_name, 'control_name': control_name,
		'group': group, 'control': control, 'plugs': plugs, 'side': side,
	}


def _existing(arms):
	if not any(cmds.objExists(arm[key]) for arm in arms for key in ('group_name', 'control_name')):
		return False
	for arm in arms:
		group, control = arm['group'], arm['control']
		if not (cmds.objExists(group) and cmds.objExists(control)
				and cmds.isConnected(arm['driver'], group + '.offsetParentMatrix')
				and all(cmds.objExists(control + '.' + attr)
						and cmds.isConnected(control + '.' + attr, dest)
						for attr, _, dest in arm['plugs'])):
			raise RuntimeError('检测到同名或不完整的肘部控制器。为避免覆盖场景，未进行修改。')
	return True


def _preflight(namespace, arms):
	for arm in arms:
		for _, _, dest in arm['plugs']:
			if cmds.getAttr(dest, lock=True) or cmds.connectionInfo(dest, isDestination=True):
				raise RuntimeError('{} 已锁定或已有输入（例如关键帧）；不会覆盖。'.format(dest))
		arm['values'] = [cmds.getAttr(dest) for _, _, dest in arm['plugs']]
		elbow = arm['plugs'][0][2].rsplit('.', 1)[0]
		wrist = _required(namespace, 'Wrist_' + arm['side'], 'joint')
		arm['radius'] = _radius(elbow, wrist, arm['driver'])


def _build(arm):
	group, control = arm['group'], arm['control']
	cmds.createNode('transform', name=arm['group_name'], skipSelect=True)
	# 用修正前的 IK/FK 肘矩阵，否则读取已受本控制器驱动的关节会形成反馈。
	cmds.connectAttr(arm['driver'], group + '.offsetParentMatrix')
	curve = cmds.circle(name=arm['control_name'], normal=(1, 0, 0),
						radius=arm['radius'], constructionHistory=False)[0]
	cmds.parent(curve, group, relative=True)
	cmds.setAttr(control + '.overrideEnabled', True)
	cmds.setAttr(control + '.overrideColor', 13 if arm['side'] == 'R' else 6)
	for node in (group, control):
		for attr in ('tx', 'ty', 'tz', 'rx', 'ry', 'rz', 'sx', 'sy', 'sz'):
			cmds.setAttr(node + '.' + attr, lock=True, keyable=False, channelBox=False)
	for (attr, label, dest), value in zip(arm['plugs'], arm['values']):
		cmds.addAttr(control, longName=attr, niceName=label, attributeType='double',
					 defaultValue=value, keyable=True)
		cmds.connectAttr(control + '.' + attr, dest)


def create_controls(namespace=None):
	"""为同一角色创建或者找回两个控制器；已有输入不被替换。"""
	namespace = _rig_namespace() if namespace is None else namespace.strip(':')
	arms = [_arm(namespace, side) for side in ('L', 'R')]
	controls = [arm['control'] for arm in arms]
	if _existing(arms):
		cmds.select(controls, replace=True)
		return controls
	_preflight(namespace, arms)
	if not cmds.undoInfo(query=True, state=True):
		raise RuntimeError('请先打开 Maya 的撤销功能再创建控制器。')
	try:
		cmds.undoInfo(openChunk=True, chunkName=UNDO_CHUNK)
		try:
			for arm in arms:
				_build(arm)
			cmds.select(controls, replace=True)
		finally:
			cmds.undoInfo(closeChunk=True)
	except Exception:
		if (any(cmds.objExists(arm['group']) for arm in arms)
				and cmds.undoInfo(query=True, undoName=True) == UNDO_CHUNK):
			cmds.undo()
		raise
	return controls


def main():
	"""从 ZionTools 绑定分类创建控制器，不写入场景文件。"""
	try:
		controls = create_controls()
	except RuntimeError as exc:
		cmds.warning('{}：{}'.format(TITLE, exc))
		return None
	if not cmds.about(batch=True):
		cmds.inViewMessage(amg='已选中左右肘部控制器，可在通道盒调整 Twist Addition。',
						   pos='midCenter', fade=True)
	return controls
