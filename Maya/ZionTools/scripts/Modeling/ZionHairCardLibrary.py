# -*- coding: utf-8 -*-
"""场景内的发片集合与模板编辑器。所有操作先在对话框副本中完成。"""
from uuid import uuid4
import numpy as np

from Modeling import ZionHairCardUI as ui
from Modeling import ZionHairCardCore as core

QtCore, QtGui, QtWidgets, Qt = ui.QtCore, ui.QtGui, ui.QtWidgets, ui.Qt


class Collections:
	"""以稳定 ID 保存有序集合树，成员和图层组的实际 Maya 层级相互独立。"""
	def __init__(self, data=None):
		data = data or {}
		self.groups = {g["id"]: dict(g) for g in data.get("groups", [])}
		self.members = dict(data.get("members", {}))

	def data(self):
		return {"groups": list(self.groups.values()), "members": self.members}

	def tree(self, parent=""):
		for key, group in self.groups.items():
			if group["parent"] == parent:
				yield key
				yield from self.tree(key)

	def path(self, key):
		parts = []
		while key in self.groups and len(parts) < len(self.groups):
			g = self.groups[key]
			parts.append(g["name"])
			key = g["parent"]
		return " / ".join(reversed(parts)) or "未分组"

	def _check(self, name, parent, key=None):
		if not name.strip() or "/" in name:
			raise ValueError("请输入非空集合名，名称中不能包含 /。")
		if parent and parent not in self.groups:
			raise ValueError("目标集合不存在。")
		if parent == key or (key and parent in self.tree(key)):
			raise ValueError("不能将集合移到自身或下级集合中。")
		if any(k != key and g["parent"] == parent and g["name"] == name.strip() for k,g in self.groups.items()):
			raise ValueError("同一级已有同名集合。")

	def add(self, name, parent=""):
		self._check(name, parent)
		key = uuid4().hex
		self.groups[key] = dict(id=key, name=name.strip(), parent=parent)
		return key

	def change(self, key, name, parent):
		self._check(name, parent, key)
		self.groups[key].update(name=name.strip(), parent=parent)

	def reorder(self, key, step):
		keys = list(self.groups)
		siblings = [k for k in keys if self.groups[k]["parent"] == self.groups[key]["parent"]]
		idx = siblings.index(key) + step
		if 0 <= idx < len(siblings):
			a,b = keys.index(key), keys.index(siblings[idx])
			keys[a], keys[b] = keys[b], keys[a]
			self.groups = {k:self.groups[k] for k in keys}

	def assign(self, names, key):
		if key and key not in self.groups:
			raise ValueError("目标集合不存在。")
		for name in names:
			if key:
				self.members[name] = key
			else:
				self.members.pop(name, None)

	def remove(self, key):
		parent = self.groups[key]["parent"]
		children = [g for g in self.groups.values() if g["parent"] == key]
		for child in children:
			self._check(child["name"], parent, key)
		for child in children:
			child["parent"] = parent
		self.assign([n for n,v in self.members.items() if v == key], parent)
		del self.groups[key]
		return parent

	def filter(self, names, key):
		if key == "*":
			return list(names)
		branch = {key, *self.tree(key)} if key else {""}
		return [name for name in names if self.members.get(name, "") in branch]


class CollectionDialog(QtWidgets.QDialog):
	def __init__(self, data, names, current, active, parent):
		super().__init__(parent)
		self.setWindowTitle("管理发片集合")
		self.resize(650, 424)
		self.model = Collections(data)
		self.names = names
		lay = QtWidgets.QVBoxLayout(self)
		lay.addWidget(ui.label("左侧选择目标集合，右侧可用 Ctrl 或 Shift 多选图层。删除集合会将成员和子集合提升一级。", wrap=True))
		left, right = QtWidgets.QVBoxLayout(), QtWidgets.QVBoxLayout()
		self.tree = QtWidgets.QTreeWidget()
		self.tree.setHeaderLabel("集合层级")
		self.tree.setIndentation(16)
		self.tree.setStyleSheet("QTreeWidget {background:#1e232b;border:1px solid #38414c;} QTreeWidget::item {height:26px;} QTreeWidget::item:selected {background:#2b504e;color:#93e5d3;}")
		self.table = QtWidgets.QTableWidget(0,2)
		self.table.setHorizontalHeaderLabels(["图层", "所在集合"])
		self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
		self.table.verticalHeader().hide()
		self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
		self.table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
		self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
		left.addWidget(self.tree)
		right.addWidget(self.table)
		def button(title, action):
			btn = QtWidgets.QPushButton(title)
			btn.clicked.connect(lambda: self.run(action))
			return btn
		left.addLayout(ui.row(button("新增子集","add"),button("改名","rename"),button("删除","remove")))
		left.addLayout(ui.row(button("上移","up"),button("下移","down"),button("移至…","parent")))
		right.addLayout(ui.row(button("移入左侧集合","assign"),button("移出集合","clear")))
		right.addWidget(ui.label("选择「顶层」可创建一级集合。"))
		columns = QtWidgets.QHBoxLayout()
		columns.addLayout(left, 4)
		columns.addLayout(right, 6)
		lay.addLayout(columns,1)
		self.notice = ui.label("", "warn", wrap=True)
		lay.addWidget(self.notice)
		buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
		buttons.accepted.connect(self.accept)
		buttons.rejected.connect(self.reject)
		lay.addWidget(buttons)
		self.refresh(active, [current])

	def selected(self):
		return self.tree.currentItem().data(0, Qt.UserRole)

	def refresh(self, active, selection):
		self.tree.clear()
		items = {"": QtWidgets.QTreeWidgetItem(self.tree, ["顶层"])}
		items[""].setData(0, Qt.UserRole, "")
		for key in self.model.tree():
			group = self.model.groups[key]
			label = group["name"] + "  ·  " + str(len(self.model.filter(self.names,key)))
			items[key] = QtWidgets.QTreeWidgetItem(items[group["parent"]], [label])
			items[key].setData(0, Qt.UserRole, key)
		self.tree.expandAll()
		self.tree.setCurrentItem(items.get(active,items[""]))
		self.table.setRowCount(len(self.names))
		self.table.clearSelection()
		for i,name in enumerate(self.names):
			for col,value in enumerate((name,self.model.path(self.model.members.get(name)))):
				item = QtWidgets.QTableWidgetItem(value)
				item.setToolTip(value)
				self.table.setItem(i,col,item)
				if name in selection:
					item.setSelected(True)

	def run(self, action):
		key = self.selected()
		names = [self.names[i.row()] for i in self.table.selectionModel().selectedRows()]
		self.notice.clear()
		try:
			if action in ("assign","clear"):
				if not names:
					raise ValueError("请先选择右侧图层。")
				self.model.assign(names, key if action == "assign" else "")
			elif action == "add":
				name, ok = QtWidgets.QInputDialog.getText(self, "新建发片集合", "集合名")
				if not ok:
					return
				key = self.model.add(name,key)
			elif not key:
				raise ValueError("请先选择要整理的集合。")
			elif action == "remove":
				key = self.model.remove(key)
			elif action in ("up","down"):
				self.model.reorder(key, -1 if action == "up" else 1)
			else:
				group = self.model.groups[key]
				if action == "rename":
					name, ok = QtWidgets.QInputDialog.getText(self, "集合改名", "集合名", text=group["name"])
					if ok:
						self.model.change(key,name,group["parent"])
				else:
					blocked = {key, *self.model.tree(key)}
					ids = [""] + [k for k in self.model.tree() if k not in blocked]
					paths = ["顶层"] + [self.model.path(k) for k in ids[1:]]
					value, ok = QtWidgets.QInputDialog.getItem(self,"移动集合","新的上级集合",paths,0,False)
					if ok:
						self.model.change(key,group["name"],ids[paths.index(value)])
			self.refresh(key,names)
		except ValueError as exc:
			self.notice.setText(str(exc))


def shape_icon(data):
	# 用模板本身的扫掠几何做轴测预览，固定输入发束，便于并排比较。
	cfg = core.CardLayerConfig.from_dict(data)
	cfg.width_random = cfg.twist_random_deg = 0.
	cfg.width_cm = min(5.,cfg.width_cm)
	cfg.length_segments = min(20,cfg.length_segments)
	cfg.dynamic_divisions = False
	sample = core.StrandInput(points=np.array([[0.,0.,0.],[.6,2.,.5],[.3,4.,1.],[-.3,6.,.5]]))
	mesh = core.build_cards_mesh_data([sample],cfg,[])
	points = mesh.vertices @ np.array([[.8,.25,.5],[0.,.9,-.32],[-.55,.3,.8]])
	xy = points[:,:2]
	xy = (xy - (xy.max(axis=0)+xy.min(axis=0))*.5) * (103./max(.01,float(np.ptp(xy,axis=0).max()))) + 58.
	# 按照面深度从远到近绘制。
	faces = mesh.poly_connects[np.cumsum(mesh.poly_counts) - mesh.poly_counts]
	pix = QtGui.QPixmap(116,116)
	pix.fill(QtGui.QColor("#191f27"))
	p = QtGui.QPainter(pix)
	try:
		p.setRenderHint(QtGui.QPainter.Antialiasing)
		p.setPen(QtGui.QPen(QtGui.QColor("#192e37"),.5))
		offsets = np.cumsum(np.r_[0,mesh.poly_counts])
		order = np.argsort(points[faces,2])
		for idx in order:
			ids = mesh.poly_connects[offsets[idx]:offsets[idx+1]]
			light = abs(float(mesh.normals[ids[0]] @ np.array([.5,-.32,.8])))
			p.setBrush(QtGui.QColor.fromRgbF(.17+.27*light,.38+.45*light,.42+.36*light))
			p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(*pt) for pt in xy[ids]]))
	finally:
		p.end()
	return QtGui.QIcon(pix)


class TemplateDialog(QtWidgets.QDialog):
	def __init__(self, templates, current, parent):
		super().__init__(parent)
		self.setWindowTitle("场景形态模板")
		self.resize(610,418)
		lay = QtWidgets.QVBoxLayout(self)
		lay.addWidget(ui.label("缩略图使用同一条示例曲线。双击模板可载入面板，应用后重建当前层。",wrap=True))
		self.items = QtWidgets.QListWidget()
		self.items.setViewMode(QtWidgets.QListView.IconMode)
		self.items.setMovement(QtWidgets.QListView.Static)
		self.items.setResizeMode(QtWidgets.QListView.Adjust)
		self.items.setIconSize(QtCore.QSize(116,116))
		self.items.setGridSize(QtCore.QSize(137,148))
		self.items.setUniformItemSizes(True)
		for key,data in templates.items():
			try:
				icon = shape_icon(data)
			except (ValueError,TypeError,IndexError,KeyError):
				icon = ui.icon("hair")
			item = QtWidgets.QListWidgetItem(icon,key)
			item.setToolTip(key)
			self.items.addItem(item)
		self.items.setCurrentRow(list(templates).index(current) if current in templates else 0)
		lay.addWidget(self.items)
		back = QtWidgets.QPushButton("前移")
		forward = QtWidgets.QPushButton("后移")
		sort = QtWidgets.QPushButton("按名称排列")
		back.clicked.connect(lambda: self.shift(-1))
		forward.clicked.connect(lambda: self.shift(1))
		sort.clicked.connect(lambda: self.items.sortItems())
		save = QtWidgets.QPushButton("只保存排序")
		apply = QtWidgets.QPushButton("载入到面板")
		apply.setProperty("tone","primary")
		self.load = False
		save.clicked.connect(self.accept)
		apply.clicked.connect(self.choose)
		self.items.itemDoubleClicked.connect(self.choose)
		lay.addLayout(ui.row(back,forward,sort,1,save,apply))

	def choose(self,*_):
		self.load = True
		self.accept()

	def shift(self,delta):
		row = self.items.currentRow()
		if 0 <= row+delta < self.items.count():
			self.items.insertItem(row+delta,self.items.takeItem(row))
			self.items.setCurrentRow(row+delta)

	def order(self):
		return [self.items.item(i).text() for i in range(self.items.count())]
