# -*- coding: utf-8 -*-
"""Maya 场景级发片联动。只在主线程定时器或显式 flush 中求值，生命周期独立于面板。"""

import json
from collections import OrderedDict
from itertools import islice
from threading import get_ident
from time import perf_counter

import maya.api.OpenMaya as om
import maya.cmds as cmds

try:
	from PySide6 import QtCore
except ImportError:
	from PySide2 import QtCore

from Modeling import ZionHairCardMaya as scene

_ENABLED_ATTR = "zionBackgroundSync"
_PENDING_ATTR = "zionSyncPending"
_DRIVER_ATTR = "zionBundleDriver"
_FRAME_SECONDS = 0.016
_BACKLOG_SECONDS = 0.023


def _remove_callbacks(ids):
	if not ids:
		return
	try:
		om.MMessage.removeCallbacks(ids)
	except RuntimeError:
		# Maya 可能已经随节点删除了部分回调。
		for callback in ids:
			try:
				om.MMessage.removeCallback(callback)
			except RuntimeError:
				pass
	ids.clear()


def guide_watch_targets(group, mesh=None):
	"""返回有序引导线长路径及去重的 (MFnDagNode, 受控索引集合)，包括所有上级主控。"""
	if not group or not cmds.objExists(group):
		return [], []
	guides = []
	targets = {}
	for index, node in enumerate(scene.ordered_guide_nodes(group, mesh)):
		if not node.hasFn(om.MFn.kTransform):
			return [], []
		guides.append(om.MFnDagNode(node).fullPathName())
		# 每个控制器只绑定一次监听，所有下游卡共用索引集合。已访问表示环。
		while node.hasFn(om.MFn.kTransform):
			key = om.MObjectHandle(node).hashCode()
			if key not in targets:
				targets[key] = (om.MFnDagNode(node), set())
			fn, indices = targets[key]
			if index in indices:
				break
			indices.add(index)
			if not fn.hasAttribute(_DRIVER_ATTR):
				break
			source = fn.findPlug(_DRIVER_ATTR, False).source()
			if source.isNull:
				break
			node = source.node()
	return guides, list(targets.values())


class _Layer:
	def __init__(self, record, curves):
		self.record = record
		self.curves = curves
		self.handle = om.MObjectHandle(scene._get_dag_path(curves).node())
		self.guides = []
		self.callbacks = []
		self.nodes = set()
		self.batch_size = 32
		self.write_seconds = 0.0

	def matches(self, record, curves):
		return (
			self.curves == curves and self.handle.isValid()
			and self.record["mesh"] == record["mesh"]
			and len(self.guides) == record["stats"]["cards"]
		)


class SceneSync(QtCore.QObject):
	"""同一 Maya 进程只安装一份。layer_name 仅为面板的当前层，不限制监听范围。"""

	scene_opened = QtCore.Signal()
	history_changed = QtCore.Signal()
	enabled_changed = QtCore.Signal(bool)
	_queued_mark = QtCore.Signal(object, bool)

	def __init__(self):
		super().__init__()
		self._owner = get_ident()
		self._queued_mark.connect(self._mark)
		self.enabled = True
		self._pending_toggle = None
		self.layer_name = ""
		self._layers = {}
		self._dirty = OrderedDict()
		self._rebuild = set()
		self._refresh_needed = False
		self._flushing = False
		self._callbacks = []
		self._timer = None
		if QtCore.QCoreApplication.instance() is not None:
			self._timer = QtCore.QTimer(self)
			self._timer.setSingleShot(True)
			self._timer.timeout.connect(self._tick)

	@property
	def active(self):
		return self.enabled and any(layer.guides for layer in self._layers.values())

	def install(self):
		sm = om.MSceneMessage
		for event, handler in (
			(sm.kBeforeNew, self._reset), (sm.kBeforeOpen, self._reset),
			(sm.kAfterNew, self._opened), (sm.kAfterOpen, self._opened),
			(sm.kAfterImport, self._rescan), (sm.kBeforeSave, self._before_save),
			(sm.kBeforeExport, self.flush), (sm.kMayaExiting, self.stop),
		):
			self._callbacks.append(sm.addCallback(event, handler))
		for event in ("Undo", "Redo"):
			self._callbacks.append(om.MEventMessage.addEventCallback(event, self._history))
		self._callbacks.append(om.MNodeMessage.addNameChangedCallback(om.MObject.kNullObj, self._renamed))
		self._opened()

	def _reset(self, *_):
		if self._timer is not None:
			self._timer.stop()
		for layer in self._layers.values():
			_remove_callbacks(layer.callbacks)
		self._layers.clear()
		self._dirty.clear()
		self._rebuild.clear()
		self._refresh_needed = False
		self.layer_name = ""
		scene.clear_surface_caches()

	def stop(self, *_):
		self._reset()
		_remove_callbacks(self._callbacks)
		if self._timer is not None:
			self._timer.timeout.disconnect(self._tick)
			self._timer.deleteLater()
			self._timer = None

	def _opened(self, *_):
		self._pending_toggle = None
		self.refresh()
		if not self.enabled:
			self._restore_paused()
		self.scene_opened.emit()

	def _restore_paused(self):
		saved = scene._get_json_attr(scene.ROOT_GROUP_NAME, _PENDING_ATTR)
		if not isinstance(saved, dict):
			return
		for name, indices in saved.items():
			layer = self._layers.get(name)
			if not layer or not isinstance(indices, list):
				continue
			for item in indices:
				if isinstance(item, list) and len(item) == 2 and isinstance(item[0], int):
					index, uv = item
					if 0 <= index < len(layer.guides):
						self._mark((layer, (index,)), bool(uv))

	def _before_save(self, *_):
		self.flush()
		if not cmds.objExists(scene.ROOT_GROUP_NAME):
			return
		# 暂停期间只保存需要追赶的卡号和 UV 标记，不额外写入 Maya 撤销队列。
		pending = {name: list(cards.items()) for name, cards in self._dirty.items()} if not self.enabled else {}
		root = om.MFnDependencyNode(scene._get_dag_path(scene.ROOT_GROUP_NAME).node())
		if not root.hasAttribute(_PENDING_ATTR):
			if not pending:
				return
			attr = om.MFnTypedAttribute().create(_PENDING_ATTR, _PENDING_ATTR, om.MFnData.kString)
			root.addAttribute(attr)
		plug = root.findPlug(_PENDING_ATTR, False)
		raw = json.dumps(pending, separators=(",", ":"))
		if plug.asString() != raw:
			plug.setString(raw)

	def set_enabled(self, enabled):
		enabled = bool(enabled)
		if enabled == self.enabled:
			return
		self._pending_toggle = enabled
		self._save_toggle()
		self.refresh()

	def _save_toggle(self):
		if self._pending_toggle is not None and cmds.objExists(scene.ROOT_GROUP_NAME):
			scene._set_json_attr(scene.ROOT_GROUP_NAME, _ENABLED_ATTR, self._pending_toggle)
			self._pending_toggle = None

	def start(self, layer_name):
		self.layer_name = layer_name
		if self.enabled and (self._refresh_needed or layer_name not in self._layers):
			self.refresh()
		layer = self._layers.get(layer_name)
		return len(layer.guides) if layer else 0

	def _history(self, *_):
		self._rescan()
		self.history_changed.emit()

	def _rescan(self, *_):
		self._refresh_needed = True
		self._schedule()

	def _topology_changed(self, name):
		self._rebuild.add(name)
		self._rescan()

	def _renamed(self, node, old_name, _):
		if not self._layers:
			return
		key = om.MObjectHandle(node).hashCode()
		for name, layer in self._layers.items():
			if key in layer.nodes:
				self._topology_changed(name)

	def _children_changed(self, parent, child, name):
		self._topology_changed(name)

	def refresh(self):
		"""复用结构未改变的图层监听，更新配置及 mesh 记录。"""
		self._refresh_needed = False
		was_enabled = self.enabled
		stored = scene._get_json_attr(scene.ROOT_GROUP_NAME, _ENABLED_ATTR)
		self.enabled = self._pending_toggle if self._pending_toggle is not None else stored is not False
		remaining = set(self._layers)
		for record in scene.list_scene_layers():
			cfg = record["config"]
			if cfg.source_kind != "procedural" or record["preserve_mesh"] or not record["mesh"]:
				continue
			curves = scene._get_layer_curves_group(record["group"])
			if not curves:
				continue
			name = cfg.name
			old = self._layers.get(name)
			remaining.discard(name)
			if old and name not in self._rebuild and old.matches(record, curves):
				old.record = record
				continue
			if old:
				_remove_callbacks(old.callbacks)
			layer = _Layer(record, curves)
			self._layers[name] = layer
			try:
				self._watch(name, layer)
			except RuntimeError as exc:
				_remove_callbacks(layer.callbacks)
				remaining.add(name)
				cmds.warning("[ZionHairCard] %s 监听失败: %s" % (name, exc))
		for name in remaining:
			_remove_callbacks(self._layers.pop(name).callbacks)
			self._dirty.pop(name, None)
		self._rebuild.clear()
		if self.enabled != was_enabled:
			if self.enabled and self._dirty:
				self._schedule()
			self.enabled_changed.emit(self.enabled)

	def _watch(self, name, layer):
		group = om.MFnDagNode(layer.handle.object())
		path = group.getPath()
		for add_callback in (
			om.MDagMessage.addChildAddedDagPathCallback, om.MDagMessage.addChildRemovedDagPathCallback,
			om.MDagMessage.addChildReorderedDagPathCallback,
		):
			layer.callbacks.append(add_callback(path, self._children_changed, name))
		layer.callbacks.append(om.MDagMessage.addChildRemovedDagPathCallback(
			scene._get_dag_path(layer.record["group"]), self._children_changed, name))
		for node in (layer.record["group"], layer.record["mesh"], layer.curves):
			layer.nodes.add(om.MObjectHandle(scene._get_dag_path(node).node()).hashCode())

		# 外部删除/添加曲线后索引不再可靠。只保留曲线组监听，待重建或撤销。
		if group.childCount() != layer.record["stats"]["cards"]:
			return
		layer.guides, targets = guide_watch_targets(layer.curves, layer.record["mesh"])
		if not layer.guides:
			return
		layer.callbacks.append(om.MNodeMessage.addAttributeChangedCallback(
			group.object(), self._transform_changed, (layer, range(len(layer.guides)))))
		for fn, indices in targets:
			layer.nodes.add(om.MObjectHandle(fn.object()).hashCode())
			data = (layer, indices)
			layer.callbacks.append(om.MNodeMessage.addAttributeChangedCallback(
				fn.object(), self._transform_changed, data))
			for i in range(fn.childCount()):
				shape = fn.child(i)
				if shape.hasFn(om.MFn.kNurbsCurve) and not om.MFnDagNode(shape).isIntermediateObject:
					layer.callbacks.append(om.MNodeMessage.addNodeDirtyPlugCallback(
						shape, self._curve_changed, data))

	def _transform_changed(self, msg, plug, other, data):
		if self._flushing:
			return
		if msg & (om.MNodeMessage.kConnectionMade | om.MNodeMessage.kConnectionBroken):
			if plug.partialName(useLongNames=True) == _DRIVER_ATTR:
				self._topology_changed(data[0].record["config"].name)
				self._mark(data)
		elif msg & om.MNodeMessage.kAttributeSet:
			key = plug.partialName(useLongNames=True)
			if key == scene.CARD_OVERRIDE_ATTR:
				self._mark(data, uv=True)
			elif key.startswith(("translate", "rotate", "scale", "shear", "offsetParentMatrix")):
				self._mark(data)

	def _curve_changed(self, node, plug, data):
		# xform -ws 修改 CV 时 Maya 有时只触发 create 的脏标记。
		if not self._flushing and plug.partialName(useLongNames=True).startswith(
			("create", "controlPoints", "xValue", "yValue", "zValue")
		):
			self._mark(data)

	@QtCore.Slot(object, bool)
	def _mark(self, data, uv=False):
		if get_ident() != self._owner:
			self._queued_mark.emit(data, uv)
			return
		layer, indices = data
		name = layer.record["config"].name
		if self._layers.get(name) is not layer:
			return
		pending = self._dirty.setdefault(name, {})
		for index in indices:
			pending[index] = uv or pending.get(index, False)
		if self.enabled:
			self._schedule()

	def _schedule(self, delay=12):
		if self._timer is not None and not self._timer.isActive():
			self._timer.start(delay)

	def consume_dirty_indices(self):
		return sorted(self._dirty.pop(self.layer_name, {}))

	def _acknowledge(self, name, indices):
		pending = self._dirty.get(name)
		if not pending:
			return
		for index in indices:
			pending.pop(index, None)
		if not pending:
			self._dirty.pop(name, None)

	def _tick(self):
		self._drain(interactive=True)
		if (self.enabled and self._dirty) or self._refresh_needed:
			self._schedule(1)

	def flush(self, *_):
		"""保存/导出和脚本调用时同步排空全部待更新卡片。"""
		if self._timer is not None:
			self._timer.stop()
		return self._drain(interactive=False)

	def _drain(self, interactive):
		if self._flushing:
			return 0
		self._flushing = True
		total = 0
		try:
			if self._refresh_needed:
				self.refresh()
			if not self.enabled or not self._dirty:
				return 0
			slots = scene.load_scene_atlas()
			while self._dirty:
				name, pending = self._dirty.popitem(last=False)
				layer = self._layers.get(name)
				if not layer or not layer.guides:
					continue
				# 按各层耗时独立调整。大选区略增预算，避免每次只改几张却反复提交整层网格。
				backlog = len(pending) > 128
				indices = list(islice(pending, layer.batch_size)) if interactive else list(pending)
				# UV0 只写回显式改过覆盖参数的卡，不碰同帧其他仅移动过的卡。
				update_uv = pending[indices[0]]
				indices = [index for index in indices if pending[index] == update_uv]
				for index in indices:
					del pending[index]
				if pending:
					self._dirty[name] = pending
				layer.write_seconds = 0.0
				started = perf_counter()
				group = layer.record["group"]
				try:
					total += scene.update_cards_inplace(
						name, indices, layer.record["config"], slots,
						scalp_mesh=scene._resolve_message_link(group, scene.MSG_ATTR_SCALP),
						proxy_mesh=scene._resolve_message_link(group, scene.MSG_ATTR_PROXY),
						proxy_normal_blend=scene._get_json_attr(group, "zionProxyBlend") or 0.0,
						update_uv0=update_uv, layer_record=layer.record, guides=layer.guides,
					)
				except Exception as exc:
					cmds.warning("[ZionHairCard] %s 联动更新失败: %s" % (name, exc))
				if interactive:
					# 每帧至多处理一个图层切片，轮换图层以免持续拖动时阻塞其他层。
					elapsed = max(perf_counter() - started, 1e-6)
					if len(indices) == layer.batch_size or elapsed > _BACKLOG_SECONDS:
						# setPoints 和锁定法线始终提交整层数组。若这部分已经超过预算，
						# 继续减少每批卡数只会重复传输同一张大网格，直至队列积压。
						budget = max(_BACKLOG_SECONDS, layer.write_seconds * 2.) if backlog else max(
							_FRAME_SECONDS, layer.write_seconds * 1.5)
						desired = round(len(indices) * budget / elapsed)
						layer.batch_size = max(8, min(128, desired))
					break
		finally:
			self._flushing = False
		return total


# importlib.reload 时先移除上一版回调，避免多个计时器同时写回同一网格。
if globals().get("_service") is not None:
	_service.stop()
_service = None


def install():
	global _service
	if _service is None or not _service._callbacks:
		_service = SceneSync()
		try:
			_service.install()
		except Exception:
			uninstall()
			raise
	return _service


def uninstall():
	global _service
	if _service is not None:
		_service.stop()
		_service = None


def notify_topology(layer_name=None):
	"""工具提交结构变更后立即接管新主控，避免下一次空闲前的首个编辑丢失。"""
	if _service is not None:
		_service._save_toggle()
		if layer_name:
			_service._dirty.pop(layer_name, None)
		elif not _service._rebuild:
			_service._rebuild.update(_service._layers)
		_service.refresh()


def record_mesh_write(name, seconds):
	"""供分批调度估计一次点和法线数组提交的时间。"""
	if _service is not None and _service._flushing:
		layer = _service._layers.get(name)
		if layer:
			layer.write_seconds = seconds


def cached_guides(group, mesh):
	"""在未发生 DAG 变更时返回路径副本，供笔刷与面选复用。"""
	if _service is not None and not _service._refresh_needed:
		for layer in _service._layers.values():
			if layer.curves == group and layer.record["mesh"] == mesh and layer.handle.isValid():
				return list(layer.guides)
	return None


def is_paused():
	return _service is not None and not _service.enabled


def flush_pending():
	"""在独立 UV 等操作之前完成待更新的几何编辑。"""
	return _service.flush() if _service is not None else 0


def acknowledge(layer_name, indices):
	"""主动更新已完成，取消这一批卡片的重复后台刷新。"""
	if _service is not None:
		_service._acknowledge(layer_name, indices)
