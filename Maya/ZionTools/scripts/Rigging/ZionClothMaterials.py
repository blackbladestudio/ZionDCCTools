# -*- coding: utf-8 -*-
"""模拟代理上的物理材质。场景只保存预设 ID、美术微调和精确值。"""
import hashlib
import json
import math
import os

STATE = "zionClothMaterialState"
FIELDS = tuple(p + d for p in ("StretchStiffness", "BendingStiffness", "BucklingStiffness")
               for d in ("Warp", "Weft", "Bias")) + (
	"BucklingRatio", "Density", "Thickness", "Friction", "StretchDamping", "BendingDamping", "globalDamping")
LABELS = tuple(p + d for p in ("抗拉", "抗弯", "屈曲刚度") for d in (" · 经", " · 纬", " · 斜")) + (
	"屈曲阈值", "面密度 kg/m²", "布料厚度 cm", "摩擦", "拉伸阻尼", "弯折阻尼", "整体阻尼")
KNOBS = (("轻重", ("Density",)), ("挺度", FIELDS[3:9]), ("抗拉", FIELDS[:3]), ("回摆衰减", ("globalDamping",)))
PREFIX = "zion:cloth:"
MAP_PREFIX = "ZionMaterial_"


def digest(value):
	return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def check_values(values):
	if set(values) != set(FIELDS):
		raise ValueError("物理材质字段缺失或版本不兼容。")
	for key, value in values.items():
		limit = 1 if key in ("BucklingRatio", "globalDamping") else 3.4028234e38
		if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= limit or (key == "Density" and not value):
			raise ValueError("物理参数超出范围 %s = %s" % (key, value))


def load_catalog(directory=None):
	"""校正只作用于明确指向的单条预设版本。"""
	directory = directory or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "presets")
	def read(name):
		with open(os.path.join(directory, name + ".json"), encoding="utf8") as stream:
			return json.load(stream)
	library = read("ZionClothMaterials")
	corrections = read("ZionClothMaterialCorrections")
	if library["version"] != 1 or corrections["version"] != 1:
		raise ValueError("不支持的面料库版本。")
	# 美术分类独立于 Atlas 工艺分组和物理版本，按预设 ID 关联，允许旧库缺少分类。
	categories = {}
	for category, ids in library.get("categories", {}).items():
		for preset in ids:
			if preset in categories:
				raise ValueError("面料重复分类 %s" % preset)
			categories[preset] = category
	result = {}
	for item in library["rows"]:
		key = item["preset"]
		if not key or key in result:
			raise ValueError("面料 ID 无效或重复 %s" % key)
		base = dict(item["values"], globalDamping=item["globalDamping"])
		check_values(base)
		version = digest(base)
		correction = corrections["corrections"].get(key, {}).get(version, {})
		values = dict(base)
		values.update(correction.get("values", {}))
		check_values(values)
		result[key] = dict(item, category=categories.get(key, "未分类"), presetVersion=version, base=base,
			correctionVersion=digest(correction) if correction else "", corrected=values,
			correction=correction)
	return result


def choose(row, preset):
	row.update({k: preset[k] for k in ("preset", "base", "corrected")})
	row["fabric"] = preset["name"]


def new_row(preset):
	row = dict(knobs={}, overrides={})
	choose(row, preset)
	return row


def effective(row):
	values = row["corrected"].copy()
	for name, keys in KNOBS:
		for key in keys:
			values[key] *= row["knobs"].get(name, 1.0)
	values["globalDamping"] = min(1.0, values["globalDamping"])
	values.update(row["overrides"])
	check_values(values)
	return values


def pack(row):
	if not row:
		return None
	values = effective(row)
	return {"preset": row["preset"], **{"values:" + k: [values[k]] for k in FIELDS}}


def validate(data):
	if not data.get("preset") or any(len(data["values:" + k]) != 1 for k in FIELDS):
		raise ValueError("每个代理只能指定一种面料。")
	check_values({k: data["values:" + k][0] for k in FIELDS})


def attributes(data):
	if data:
		yield PREFIX + "preset", "string", data["preset"]
		for key in FIELDS:
			yield PREFIX + "values:" + key, "float[]", data["values:" + key]
		for name, value in clo_fabric(data).items():
			yield "primvars:clo:" + name, "float[]", [value]


def clo_fabric(data):
	"""UE 的 ImportFabricProperties 只读每个 SimPattern 的第一项。逆换算 CLO 单位及相对屈曲刚度。"""
	v = {k: data["values:" + k][0] for k in FIELDS}
	raw = dict(density=v["Density"] / 1000, thickness=v["Thickness"] * 10,
		friction=v["Friction"], internalDamping=v["StretchDamping"])
	for suffix in ("Warp", "Weft", "BiasLeft", "BiasRight"):
		d = "Bias" if suffix.startswith("Bias") else suffix
		bend = v["BendingStiffness" + d]
		raw["bending" + suffix] = bend * 100000
		raw["bucklingRatio" + suffix] = v["BucklingRatio"]
		raw["bucklingStiffness" + suffix] = v["BucklingStiffness" + d] / bend if bend else 0.0
		stretch = "shear" + suffix[4:] if d == "Bias" else "stretch" + d
		raw[stretch] = v["StretchStiffness" + d] * 1000
	if any(x > 3.4028234e38 for x in raw.values()):
		raise ValueError("面料参数转换到 CLO 单位后超出 float 范围。")
	return raw


def fabric_fields(patterns):
	"""整片面料由原生节点建图。独立阻尼和原生退化分支走显式权重。"""
	if any(not p.physics for p in patterns):
		return set()
	fields = set(FIELDS) - {"globalDamping"}
	for pat in patterns:
		v = {k: pat.physics["values:" + k][0] for k in FIELDS}
		if v["BendingDamping"] != v["StretchDamping"]:
			fields.discard("BendingDamping")
		for d in ("Warp", "Weft", "Bias"):
			if v["BucklingRatio"] <= 1.e-8 or not v["BendingStiffness" + d]:
				fields.discard("BucklingStiffness" + d)
	return fields


def bake(mesh):
	"""用三角化后的静止面积混合，缝合点共享邻面。返回权重和面选区，不改场景或传入网格。"""
	samples = [{k: p.physics["values:" + k][0] for k in FIELDS} for p in mesh.patterns if p.physics]
	faces = [(face, index) for index, pat in enumerate(p for p in mesh.patterns if p.physics) for face in pat.face_indices]
	keys = set(FIELDS) - fabric_fields(mesh.patterns)
	ranges = {}
	for key in keys:
		values = [v[key] for v in samples]
		if values and min(values) != max(values):
			ranges[key] = (min(values), max(values))
	if not ranges:
		return {}

	parent = list(range(len(mesh.points)))
	def root(i):
		while parent[i] != i:
			parent[i] = parent[parent[i]]
			i = parent[i]
		return i
	for pairs in mesh.sewings.values():
		for a, b in pairs:
			parent[root(b)] = root(a)
	neighbours = {}
	for face, i in faces:
		tri = mesh.face_vertex_indices[3 * face:3 * face + 3]
		a, b, c = [mesh.points[v] for v in tri]
		u, v = [[p[k] - a[k] for k in range(3)] for p in (b, c)]
		area = math.sqrt(sum((u[k-1]*v[k] - u[k]*v[k-1])**2 for k in range(3)))
		if not area:
			continue
		for vertex in tri:
			bucket = neighbours.setdefault(root(vertex), {})
			bucket[i] = bucket.get(i, 0.0) + area
	maps = {MAP_PREFIX + k: [0.0] * len(parent) for k in ranges}
	for vertex in range(len(parent)):
		adjacent = neighbours.get(root(vertex))
		if not adjacent:
			continue
		parts = [(samples[i], a) for i, a in adjacent.items()]
		total = sum(a for _, a in parts)
		for k, (lo, hi) in ranges.items():
			maps[MAP_PREFIX + k][vertex] = sum((v[k] - lo) * a for v, a in parts) / (total * (hi - lo))
	return maps


def read_state(node):
	import maya.cmds as mc
	if not mc.objExists(node + "." + STATE):
		return None
	raw = mc.getAttr(node + "." + STATE)
	if not raw:
		return None
	record = json.loads(raw)
	preset = load_catalog().get(record.get("preset"))
	if not preset:
		raise ValueError("无法识别代理的面料，请重新指定。")
	row = new_row(preset)
	for key in ("knobs", "overrides"):
		row[key] = record[key]
	effective(row)
	return row


def save_state(node, row):
	import maya.cmds as mc
	if row:
		effective(row)
	record = {k: row[k] for k in ("preset", "knobs", "overrides")} if row else None
	raw = json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")) if record else ""
	if not mc.attributeQuery(STATE, node=node, exists=True):
		mc.addAttr(node, longName=STATE, dataType="string", hidden=True)
	mc.setAttr(node + "." + STATE, raw, type="string")
