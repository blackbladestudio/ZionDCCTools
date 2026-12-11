# -*- coding: utf-8 -*-
###ZSI{"name":"Groom规范体检与导出工具"}

"""
Zion UE5 Groom 自动体检与一键修复导出工具（集成至 Maya ZionTools 菜单）。
- 规范配置持久化在 ZionTools/presets/ZionGroomSpec.json，支持美术/TA 按资产类型预设调整。
- 体检与 Alembic 后处理逻辑不依赖 Maya GUI，可在无头 mayapy 自动化测试与 CI 中直接复用。
"""

import gc
import json
import os
import tempfile
import numpy as np

ZionMenuName = u"Groom规范体检与导出工具"
ZionMenuOrder = 33

try:
	import alembic.Abc as abc
	import alembic.AbcGeom as abcg
	import imath
	HAS_ALEMBIC = True
except ImportError:
	HAS_ALEMBIC = False

SPEC_PATH = os.path.normpath(
	os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "presets", "ZionGroomSpec.json")
)

_WINDOW_INSTANCE = None


def load_spec(path=None):
	"""读取项目 Groom 规范 JSON 配置。"""
	target = path or SPEC_PATH
	with open(target, "r", encoding="utf-8") as f:
		return json.load(f)


def save_spec(spec_data, path=None):
	"""保存项目 Groom 规范 JSON 配置。"""
	target = path or SPEC_PATH
	os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
	with open(target, "w", encoding="utf-8") as f:
		json.dump(spec_data, f, ensure_ascii=False, indent="\t")


def _extract_abc_data(abc_path):
	"""解析 Alembic 文件中的所有 ICurves 节点，将父级 IXform 变换合并到世界空间。"""
	if not HAS_ALEMBIC:
		raise RuntimeError("当前 Python 环境缺少 alembic / imath 模块，请在 Maya / mayapy 中运行。")
	if not os.path.isfile(abc_path):
		raise FileNotFoundError(f"未找到 Alembic 文件: {abc_path}")

	ar = abc.IArchive(abc_path)
	nodes = []

	def walk(obj, parent_mat=np.eye(4, dtype=np.float64)):
		md = obj.getMetaData()
		cur_mat = parent_mat.copy()
		if abcg.IXform.matches(md):
			xf = abcg.IXform(obj, abc.WrapExistingFlag.kWrapExisting)
			m = xf.getSchema().getValue().getMatrix()
			local_mat = np.array([[m[r][c] for c in range(4)] for r in range(4)], dtype=np.float64)
			cur_mat = local_mat @ parent_mat
		elif abcg.ICurves.matches(md):
			ic = abcg.ICurves(obj, abc.WrapExistingFlag.kWrapExisting)
			sch = ic.getSchema()
			samp = sch.getValue()
			n_verts = np.array(samp.getCurvesNumVertices(), dtype=np.int32)
			raw_pos = np.array([[p.x, p.y, p.z] for p in samp.getPositions()], dtype=np.float64)
			if len(raw_pos) > 0:
				ones = np.ones((len(raw_pos), 1), dtype=np.float64)
				world_pos = (np.hstack([raw_pos, ones]) @ cur_mat)[:, :3].astype(np.float32)
			else:
				world_pos = raw_pos.astype(np.float32)

			widths = None
			w_scope = None
			wparam = sch.getWidthsParam()
			if wparam.valid():
				w_scope = str(wparam.getScope())
				widths = np.array(wparam.getValueProperty().getValue(), dtype=np.float32)

			uvs = None
			uv_scope = None
			uvparam = sch.getUVsParam()
			if uvparam.valid():
				uv_scope = str(uvparam.getScope())
				uvs = np.array([[u.x, u.y] for u in uvparam.getValueProperty().getValue()], dtype=np.float32)

			arb_names = []
			is_guide = False
			group_id = None
			root_uvs = None
			arb = sch.getArbGeomParams()
			if arb.valid():
				for i in range(arb.getNumProperties()):
					p = arb.getProperty(i)
					pname = p.getHeader().getName()
					arb_names.append(pname)
					if pname == "groom_guide":
						is_guide = True
					elif pname == "groom_group_id":
						try:
							if p.isScalar():
								group_id = int(abc.IScalarProperty(arb, pname).getValue())
							elif p.isArray():
								arr = abc.IArrayProperty(arb, pname).getValue()
								if len(arr) > 0:
									group_id = int(arr[0])
						except Exception:
							pass
					elif pname == "groom_root_uv":
						try:
							if p.isArray():
								arr = abc.IArrayProperty(arb, pname).getValue()
								root_uvs = np.array([[u.x, u.y] for u in arr], dtype=np.float32)
						except Exception:
							pass

			# Maya AbcExport 常将组级自定义属性写在父级 IXform 上
			parent_obj = obj.getParent()
			if parent_obj is not None and not is_guide:
				p_props = parent_obj.getProperties()
				if p_props.getPropertyHeader(".geom") is None:
					for idx_p in range(p_props.getNumProperties()):
						if p_props.getPropertyHeader(idx_p).getName() == "groom_guide":
							is_guide = True

			knots = samp.getKnots()
			num_knots = len(knots) if knots is not None else 0

			nodes.append({
				"name": obj.getName(),
				"full_name": obj.getFullName(),
				"n_verts": n_verts,
				"positions": world_pos,
				"widths": widths,
				"w_scope": w_scope,
				"uvs": uvs,
				"uv_scope": uv_scope,
				"root_uvs": root_uvs,
				"arb_names": arb_names,
				"is_guide": is_guide,
				"group_id": group_id,
				"curve_type": str(samp.getType()),
				"basis": str(samp.getBasis()),
				"num_knots": num_knots,
				"num_samples": sch.getNumSamples(),
			})

		for i in range(obj.getNumChildren()):
			walk(obj.getChild(i), cur_mat)

	walk(ar.getTop())
	del ar
	gc.collect()
	return nodes


def check_abc_file(abc_path, preset_cfg):
	"""
	按项目规范预设检查 Alembic (.abc) 文件。
	返回：{"passed": bool, "summary": {...}, "items": [{"level", "item", "actual", "rule", "suggestion"}]}
	"""
	nodes = _extract_abc_data(abc_path)
	items = []

	if not nodes:
		items.append({
			"level": "FAIL",
			"item": "曲线数据",
			"actual": "0 个 ICurves 节点",
			"rule": "至少包含 1 个有效 ICurves 节点",
			"suggestion": "确认导出时选中了曲线组或 XGen Interactive Groom 描述",
		})
		return {"passed": False, "summary": {}, "items": items}

	render_strands = 0
	guide_strands = 0
	total_points = 0
	max_cv = 0
	min_cv = 10 ** 9
	zero_len = 0
	nan_inf = 0
	all_min = None
	all_max = None
	has_group_id = False
	has_root_uv = False
	has_std_uv = False
	has_varying_width = False
	width_desc = "无"
	bad_knots = False
	multi_sample = False

	for nd in nodes:
		nv = nd["n_verts"]
		pos = nd["positions"]
		n_s = len(nv)
		total_points += len(pos)
		if nd["is_guide"]:
			guide_strands += n_s
		else:
			render_strands += n_s
		if n_s > 0:
			max_cv = max(max_cv, int(nv.max()))
			min_cv = min(min_cv, int(nv.min()))
		if nd["num_samples"] > 1:
			multi_sample = True
		if "kCubic" in nd["curve_type"] and nd["num_knots"] == 0:
			bad_knots = True
		if nd["group_id"] is not None or "groom_group_id" in nd["arb_names"]:
			has_group_id = True
		if nd["root_uvs"] is not None or "groom_root_uv" in nd["arb_names"]:
			has_root_uv = True
		if nd["uvs"] is not None and len(nd["uvs"]) > 0:
			has_std_uv = True
		if nd["widths"] is not None and len(nd["widths"]) > 0:
			w = nd["widths"]
			if len(w) > 1 and (float(w.max()) - float(w.min())) > 1e-4:
				has_varying_width = True
				width_desc = f"渐变 [{w.min():.3f} ~ {w.max():.3f}] cm"
			else:
				width_desc = f"常量 {float(w[0]):.3f} cm ({nd['w_scope']})"

		if len(pos) > 0:
			nan_inf += int(np.isnan(pos).sum() + np.isinf(pos).sum())
			mn = pos.min(axis=0)
			mx = pos.max(axis=0)
			all_min = mn.copy() if all_min is None else np.minimum(all_min, mn)
			all_max = mx.copy() if all_max is None else np.maximum(all_max, mx)

			starts = np.cumsum(np.concatenate(([0], nv[:-1])))
			ends = starts + nv - 1
			chord = np.linalg.norm(pos[ends] - pos[starts], axis=1)
			suspect = np.where((nv < 2) | (chord < 1e-4))[0]
			for si in suspect:
				pts = pos[starts[si]:ends[si] + 1]
				if len(pts) < 2 or float(np.linalg.norm(np.diff(pts, axis=0), axis=1).sum()) < 1e-4:
					zero_len += 1

	# 1. 发丝数
	max_strands = int(preset_cfg["max_strands"])
	rec_min = int(preset_cfg["recommended_strands_min"])
	rec_max = int(preset_cfg["recommended_strands_max"])
	if render_strands > max_strands:
		items.append({
			"level": "FAIL",
			"item": "渲染发丝数",
			"actual": f"{render_strands:,} 根",
			"rule": f"推荐 {rec_min:,}~{rec_max:,}，硬上限 ≤ {max_strands:,}",
			"suggestion": "降低 XGen 密度，优先靠发丝宽度和材质层次补体积",
		})
	elif render_strands > rec_max or render_strands < rec_min:
		items.append({
			"level": "WARN",
			"item": "渲染发丝数",
			"actual": f"{render_strands:,} 根",
			"rule": f"推荐 {rec_min:,}~{rec_max:,}（上限 {max_strands:,}）",
			"suggestion": "确认是否符合该部位密度预期",
		})
	else:
		items.append({
			"level": "PASS",
			"item": "渲染发丝数",
			"actual": f"{render_strands:,} 根",
			"rule": f"推荐 {rec_min:,}~{rec_max:,}，上限 ≤ {max_strands:,}",
			"suggestion": "—",
		})

	# 2. 单根控制点数
	rec_cv = int(preset_cfg["recommended_cv_max"])
	hard_cv = int(preset_cfg["max_cv_per_strand"])
	if max_cv > hard_cv:
		items.append({
			"level": "FAIL",
			"item": "单根控制点数 (CV)",
			"actual": f"{min_cv}~{max_cv} 点/根（总计 {total_points:,} 点）",
			"rule": f"推荐 ≤ {rec_cv}，硬上限 ≤ {hard_cv}",
			"suggestion": "勾选「超标自动降采样 CV」或在 XGen 中减少 CV Count（严禁 30~50 点直出）",
		})
	elif max_cv > rec_cv:
		items.append({
			"level": "WARN",
			"item": "单根控制点数 (CV)",
			"actual": f"{min_cv}~{max_cv} 点/根（总计 {total_points:,} 点）",
			"rule": f"推荐 ≤ {rec_cv}，硬上限 ≤ {hard_cv}",
			"suggestion": "可考虑降采样至推荐值以进一步压低体素化耗时",
		})
	else:
		items.append({
			"level": "PASS",
			"item": "单根控制点数 (CV)",
			"actual": f"{min_cv}~{max_cv} 点/根（总计 {total_points:,} 点）",
			"rule": f"推荐 ≤ {rec_cv}，硬上限 ≤ {hard_cv}",
			"suggestion": "—",
		})

	# 3. 包围盒紧凑度
	if all_min is not None:
		sz = all_max - all_min
		max_ext = float(sz.max())
		vol_m3 = float(sz[0] * sz[1] * sz[2]) / 1e6
		lim_ext = float(preset_cfg["max_bbox_extent_cm"])
		lim_vol = float(preset_cfg["max_bbox_volume_m3"])
		if max_ext > lim_ext or vol_m3 > lim_vol:
			items.append({
				"level": "FAIL",
				"item": "包围盒紧凑度",
				"actual": f"{sz[0]:.0f}×{sz[1]:.0f}×{sz[2]:.0f} cm（{vol_m3:.2f} m³）",
				"rule": f"最大边 ≤ {lim_ext:.0f} cm，体积 ≤ {lim_vol:.1f} m³",
				"suggestion": "按部位拆分为独立 GroomAsset，严禁跨肢体合并空心包围盒",
			})
		else:
			items.append({
				"level": "PASS",
				"item": "包围盒紧凑度",
				"actual": f"{sz[0]:.0f}×{sz[1]:.0f}×{sz[2]:.0f} cm（{vol_m3:.2f} m³）",
				"rule": f"最大边 ≤ {lim_ext:.0f} cm，体积 ≤ {lim_vol:.1f} m³",
				"suggestion": "—",
			})
	else:
		sz = np.zeros(3)
		vol_m3 = 0.0

	# 4. 物理导丝
	ratio_pct = (guide_strands / float(render_strands) * 100.0) if render_strands > 0 else 0.0
	min_r = float(preset_cfg["min_guide_ratio_pct"])
	max_r = float(preset_cfg["max_guide_ratio_pct"])
	if guide_strands == 0 and preset_cfg.get("require_groom_guide", True):
		items.append({
			"level": "FAIL",
			"item": "物理导丝 (groom_guide)",
			"actual": "0 根 (0.0%)",
			"rule": f"{min_r:.0f}% ~ {max_r:.0f}%（显式导出 groom_guide）",
			"suggestion": "勾选「自动补齐 Guides」或在 Maya 中导出带 groom_guide=1 的导丝组",
		})
	elif guide_strands > 0 and (ratio_pct < min_r or ratio_pct > max_r):
		items.append({
			"level": "WARN",
			"item": "物理导丝 (groom_guide)",
			"actual": f"{guide_strands:,} 根 ({ratio_pct:.2f}%)",
			"rule": f"{min_r:.0f}% ~ {max_r:.0f}%",
			"suggestion": "建议调整导丝比例至 3% ~ 8% 区间",
		})
	else:
		items.append({
			"level": "PASS",
			"item": "物理导丝 (groom_guide)",
			"actual": f"{guide_strands:,} 根 ({ratio_pct:.2f}%)",
			"rule": f"{min_r:.0f}% ~ {max_r:.0f}%",
			"suggestion": "—",
		})

	# 5. 分组属性
	if not has_group_id and preset_cfg.get("require_groom_group_id", True):
		items.append({
			"level": "FAIL",
			"item": "分组属性 (groom_group_id)",
			"actual": "缺失",
			"rule": "必带 groom_group_id，确保 Render 与 Guides 同组",
			"suggestion": "勾选「一键修复并导出」自动补齐 groom_group_id=0",
		})
	else:
		items.append({
			"level": "PASS",
			"item": "分组属性 (groom_group_id)",
			"actual": "已包含",
			"rule": "必带 groom_group_id",
			"suggestion": "—",
		})

	# 6. 发根 UV
	if has_root_uv:
		items.append({
			"level": "PASS",
			"item": "发根 UV (groom_root_uv)",
			"actual": "已包含 groom_root_uv",
			"rule": "贴图驱动时必带 groom_root_uv",
			"suggestion": "—",
		})
	elif has_std_uv:
		items.append({
			"level": "WARN",
			"item": "发根 UV (groom_root_uv)",
			"actual": "仅含标准 uvs，缺 groom_root_uv",
			"rule": "建议显式输出 groom_root_uv",
			"suggestion": "一键导出时会自动从标准 uvs 提取并补写 groom_root_uv",
		})
	else:
		items.append({
			"level": "WARN",
			"item": "发根 UV (groom_root_uv)",
			"actual": "无 UV 数据",
			"rule": "贴图驱动时必带 groom_root_uv",
			"suggestion": "如材质需按头皮贴图采样颜色，请在 XGen 导出时启用 UV",
		})

	# 7. 发丝宽度
	if has_varying_width:
		items.append({
			"level": "PASS",
			"item": "发丝宽度 (widths)",
			"actual": width_desc,
			"rule": "建议逐顶点根粗梢细渐变",
			"suggestion": "—",
		})
	else:
		items.append({
			"level": "WARN",
			"item": "发丝宽度 (widths)",
			"actual": width_desc,
			"rule": "建议逐顶点根粗梢细渐变",
			"suggestion": "勾选「写入根粗梢细渐变宽度」或在 XGen 启用 Width Ramp",
		})

	# 8. 曲线完整性与 Knots
	if zero_len > 0 or nan_inf > 0 or bad_knots:
		items.append({
			"level": "FAIL",
			"item": "曲线完整性与 Knots",
			"actual": f"零长={zero_len}, NaN/Inf={nan_inf}, Cubic缺Knots={bad_knots}",
			"rule": "零长=0，无 NaN，Linear 或带完整 Knots 的 Cubic",
			"suggestion": "一键导出会自动剔除退化曲线并规范化为 kLinear + kNoBasis",
		})
	elif multi_sample:
		items.append({
			"level": "WARN",
			"item": "单帧静态检查",
			"actual": "包含多帧采样（动画缓存）",
			"rule": "静态 Groom 资产仅导出单帧",
			"suggestion": "导出时 Time Range 选择 Current Frame",
		})
	else:
		items.append({
			"level": "PASS",
			"item": "曲线完整性与 Knots",
			"actual": "无退化曲线、无 NaN、单帧",
			"rule": "零长=0，无 NaN，单帧静态",
			"suggestion": "—",
		})

	has_fail = any(x["level"] == "FAIL" for x in items)
	return {
		"passed": not has_fail,
		"summary": {
			"render_strands": render_strands,
			"guide_strands": guide_strands,
			"total_points": total_points,
			"min_cv": min_cv if min_cv < 10 ** 9 else 0,
			"max_cv": max_cv,
			"bbox_size_cm": [float(sz[0]), float(sz[1]), float(sz[2])],
			"bbox_volume_m3": vol_m3,
		},
		"items": items,
	}


def _resample_curves_linear(positions, n_verts, target_cv):
	"""将超过 target_cv 的曲线按弧长均匀重采样到 target_cv 个点。"""
	new_pts_list = []
	new_nv = np.empty(len(n_verts), dtype=np.int32)
	idx = 0
	for i, nv in enumerate(n_verts):
		pts = positions[idx:idx + nv]
		idx += nv
		if nv <= target_cv:
			new_pts_list.append(pts)
			new_nv[i] = nv
			continue
		segs = np.linalg.norm(np.diff(pts, axis=0), axis=1)
		cum = np.concatenate(([0.0], np.cumsum(segs)))
		tot = float(cum[-1])
		if tot < 1e-6:
			new_pts_list.append(np.repeat(pts[:1], target_cv, axis=0))
		else:
			t_samples = np.linspace(0.0, tot, target_cv)
			rx = np.interp(t_samples, cum, pts[:, 0])
			ry = np.interp(t_samples, cum, pts[:, 1])
			rz = np.interp(t_samples, cum, pts[:, 2])
			new_pts_list.append(np.column_stack((rx, ry, rz)).astype(np.float32))
		new_nv[i] = target_cv
	return np.vstack(new_pts_list).astype(np.float32), new_nv


def _build_taper_widths(n_verts, root_w, tip_w):
	"""生成逐顶点根粗梢细的平滑宽度数组（1 - t^1.5 保持中段饱满、发梢收尖）。"""
	out = np.empty(int(n_verts.sum()), dtype=np.float32)
	idx = 0
	for nv in n_verts:
		if nv <= 1:
			out[idx:idx + nv] = root_w
		else:
			t = np.linspace(0.0, 1.0, nv, dtype=np.float32)
			out[idx:idx + nv] = root_w + (tip_w - root_w) * (t ** 1.5)
		idx += nv
	return out


def _transform_points(pos, offset_xyz=(0.0, 0.0, 0.0), bake_ue_zup=True):
	"""
	应用坐标偏移与 Maya Y-up -> UE Z-up 烘焙。
	offset_xyz 按 UE 空间 (X, Y, Z) 语义叠加（例如与 Zion SK 偏移 +237.5975 on Y_ue 对齐）。
	"""
	out = np.empty_like(pos, dtype=np.float32)
	ox, oy, oz = float(offset_xyz[0]), float(offset_xyz[1]), float(offset_xyz[2])
	if bake_ue_zup:
		out[:, 0] = pos[:, 0] + ox
		out[:, 1] = pos[:, 2] + oy
		out[:, 2] = pos[:, 1] + oz
	else:
		out[:, 0] = pos[:, 0] + ox
		out[:, 1] = pos[:, 1] + oz
		out[:, 2] = pos[:, 2] + oy
	return np.ascontiguousarray(out, dtype=np.float32)


def _write_curve_node(parent_xf, name, positions, n_verts, widths, root_uvs, group_id, is_guide):
	"""写入单个符合 UE 5.8 AlembicHairTranslator 规范的 OCurves 节点。"""
	oc = abcg.OCurves(parent_xf, name)
	sch = oc.getSchema()

	v3_pts = imath.V3fArrayFromBuffer(np.ascontiguousarray(positions, dtype=np.float32))
	i_nv = imath.IntArrayFromBuffer(np.ascontiguousarray(n_verts, dtype=np.int32))

	samp = abcg.OCurvesSchemaSample(
		v3_pts,
		i_nv,
		abcg.CurveType.kLinear,
		abcg.CurvePeriodicity.kNonPeriodic,
	)
	samp.setBasis(abcg.BasisType.kNoBasis)

	if widths is not None and len(widths) == len(positions):
		w_arr = imath.FloatArrayFromBuffer(np.ascontiguousarray(widths, dtype=np.float32))
		samp.setWidths(abcg.OFloatGeomParamSample(w_arr, abcg.GeometryScope.kVertexScope))

	sch.set(samp)

	arb = sch.getArbGeomParams()
	p_gid = abcg.OInt16GeomParam(arb, "groom_group_id", False, abcg.GeometryScope.kConstantScope, 1)
	gid_arr = imath.ShortArray(1)
	gid_arr[0] = int(group_id)
	p_gid.set(abcg.OInt16GeomParamSample(gid_arr, abcg.GeometryScope.kConstantScope))

	if is_guide:
		p_guide = abcg.OInt16GeomParam(arb, "groom_guide", False, abcg.GeometryScope.kConstantScope, 1)
		g_arr = imath.ShortArray(1)
		g_arr[0] = 1
		p_guide.set(abcg.OInt16GeomParamSample(g_arr, abcg.GeometryScope.kConstantScope))

	if root_uvs is not None and len(root_uvs) == len(n_verts):
		p_ruv = abcg.OV2fGeomParam(arb, "groom_root_uv", False, abcg.GeometryScope.kUniformScope, 1)
		uv_arr = imath.V2fArray(len(root_uvs))
		for i in range(len(root_uvs)):
			uv_arr[i] = imath.V2f(float(root_uvs[i, 0]), float(root_uvs[i, 1]))
		p_ruv.set(abcg.OV2fGeomParamSample(uv_arr, abcg.GeometryScope.kUniformScope))


def process_and_export_abc(src_abc_path, out_abc_path, options):
	"""
	读取源 .abc，按规范选项一键修复（剔除退化曲线、超标 CV 降采样、补 Guides、
	补齐 groom_group_id / groom_root_uv、渐变宽度、UE Z-up 烘焙与原点补偿），写出标准 .abc。
	"""
	nodes = _extract_abc_data(src_abc_path)
	if not nodes:
		raise RuntimeError("源 Alembic 中未检测到任何曲线节点。")

	asset_name = options.get("asset_name") or os.path.splitext(os.path.basename(out_abc_path))[0]
	auto_resample = bool(options.get("auto_resample_cv", True))
	target_cv = int(options.get("target_cv", 16))
	auto_guides = bool(options.get("auto_generate_guides", True))
	guide_ratio = float(options.get("guide_ratio_pct", 5.0)) / 100.0
	write_taper = bool(options.get("write_taper_widths", True))
	root_w = float(options.get("root_width_cm", 0.8))
	tip_w = float(options.get("tip_width_cm", 0.15))
	bake_ue = bool(options.get("bake_ue_zup", True))
	offset_xyz = tuple(options.get("offset_xyz_cm", (0.0, 0.0, 0.0)))

	render_pts_list, render_nv_list, render_ruv_list = [], [], []
	guide_pts_list, guide_nv_list = [], []

	for nd in nodes:
		pos = nd["positions"]
		nv = nd["n_verts"]
		if len(nv) == 0 or len(pos) == 0:
			continue

		starts = np.cumsum(np.concatenate(([0], nv[:-1])))
		valid_pts, valid_nv, valid_ruvs = [], [], []
		raw_uvs = nd["uvs"]
		raw_ruvs = nd["root_uvs"]

		for i, c_nv in enumerate(nv):
			s = starts[i]
			pts = pos[s:s + c_nv]
			if c_nv < 2 or np.isnan(pts).any() or np.isinf(pts).any():
				continue
			if float(np.linalg.norm(np.diff(pts, axis=0), axis=1).sum()) < 1e-4:
				continue
			valid_pts.append(pts)
			valid_nv.append(c_nv)
			if raw_ruvs is not None and i < len(raw_ruvs):
				valid_ruvs.append(raw_ruvs[i])
			elif raw_uvs is not None and s < len(raw_uvs):
				valid_ruvs.append(raw_uvs[s])

		if not valid_nv:
			continue

		c_pos = np.vstack(valid_pts).astype(np.float32)
		c_nv = np.array(valid_nv, dtype=np.int32)
		c_ruv = np.array(valid_ruvs, dtype=np.float32) if len(valid_ruvs) == len(valid_nv) else None

		if auto_resample and int(c_nv.max()) > target_cv:
			c_pos, c_nv = _resample_curves_linear(c_pos, c_nv, target_cv)

		c_pos = _transform_points(c_pos, offset_xyz=offset_xyz, bake_ue_zup=bake_ue)

		if nd["is_guide"]:
			guide_pts_list.append(c_pos)
			guide_nv_list.append(c_nv)
		else:
			render_pts_list.append(c_pos)
			render_nv_list.append(c_nv)
			if c_ruv is not None:
				render_ruv_list.append(c_ruv)

	if not render_nv_list:
		raise RuntimeError("过滤退化曲线后没有剩余有效的渲染发丝。")

	render_pos = np.vstack(render_pts_list)
	render_nv = np.concatenate(render_nv_list)
	render_ruv = np.vstack(render_ruv_list) if len(render_ruv_list) == len(render_nv_list) else None

	if write_taper:
		render_widths = _build_taper_widths(render_nv, root_w, tip_w)
	else:
		render_widths = np.full(len(render_pos), root_w, dtype=np.float32)

	if guide_nv_list:
		guide_pos = np.vstack(guide_pts_list)
		guide_nv = np.concatenate(guide_nv_list)
	elif auto_guides and guide_ratio > 0.0:
		n_render = len(render_nv)
		step = max(1, int(round(1.0 / guide_ratio)))
		pick_indices = np.arange(0, n_render, step, dtype=np.int32)
		starts = np.cumsum(np.concatenate(([0], render_nv[:-1])))
		g_pts = [render_pos[starts[i]:starts[i] + render_nv[i]] for i in pick_indices]
		guide_pos = np.vstack(g_pts).astype(np.float32)
		guide_nv = render_nv[pick_indices].astype(np.int32)
	else:
		guide_pos, guide_nv = None, None

	os.makedirs(os.path.dirname(os.path.abspath(out_abc_path)), exist_ok=True)
	ar_out = abc.OArchive(out_abc_path, True)
	xf_root = abcg.OXform(ar_out.getTop(), asset_name)

	_write_curve_node(
		xf_root,
		f"{asset_name}_strands",
		render_pos,
		render_nv,
		render_widths,
		render_ruv,
		group_id=0,
		is_guide=False,
	)

	if guide_pos is not None and len(guide_nv) > 0:
		guide_widths = _build_taper_widths(guide_nv, root_w, tip_w)
		_write_curve_node(
			xf_root,
			f"{asset_name}_guides",
			guide_pos,
			guide_nv,
			guide_widths,
			None,
			group_id=0,
			is_guide=True,
		)

	del ar_out
	gc.collect()
	return out_abc_path


def export_maya_selection_to_temp_abc(root_nodes):
	"""在 Maya 中将选中节点导出为临时单帧 Alembic，供统一检查与后处理管线使用。"""
	import maya.cmds as cmds

	if not cmds.pluginInfo("AbcExport", q=True, loaded=True):
		cmds.loadPlugin("AbcExport")

	cur_frame = cmds.currentTime(q=True)
	tmp_abc = os.path.join(tempfile.gettempdir(), "zion_groom_stage.abc").replace("\\", "/")
	root_flags = " ".join(f"-root {n}" for n in root_nodes)
	attrs = "-attr groom_guide -attr groom_group_id -attr groom_root_uv -attr groom_width"
	job = f"-frameRange {cur_frame} {cur_frame} -uvWrite -worldSpace -writeVisibility {attrs} -dataFormat ogawa {root_flags} -file \"{tmp_abc}\""
	cmds.AbcExport(j=job)
	return tmp_abc


def _build_dialog_class():
	"""延迟构建 Qt 弹窗类，避免在无头 mayapy 测试中强依赖 GUI 模块。"""
	try:
		from PySide6 import QtCore, QtGui, QtWidgets
		from shiboken6 import wrapInstance
	except ImportError:
		from PySide2 import QtCore, QtGui, QtWidgets
		from shiboken2 import wrapInstance

	import maya.cmds as cmds
	import maya.OpenMayaUI as omui

	def _get_maya_main_window():
		ptr = omui.MQtUtil.mainWindow()
		return wrapInstance(int(ptr), QtWidgets.QWidget) if ptr is not None else None

	class ZionGroomExporterDialog(QtWidgets.QDialog):
		"""Zion Groom 规范配置、自动体检与一键导出窗口。"""

		def __init__(self, parent=None):
			super().__init__(parent or _get_maya_main_window())
			self.setWindowTitle("Zion UE5 Groom 规范体检与一键导出工具")
			self.setMinimumSize(780, 680)
			self.setWindowFlags(self.windowFlags() & ~QtCore.Qt.WindowContextHelpButtonHint)

			self.spec_data = load_spec()
			self._build_ui()
			self._load_preset_to_ui()

		def _build_ui(self):
			main_layout = QtWidgets.QVBoxLayout(self)
			main_layout.setSpacing(8)

			spec_box = QtWidgets.QGroupBox("1. 项目规范配置（支持自定义修改并保存）")
			spec_lay = QtWidgets.QVBoxLayout(spec_box)

			top_row = QtWidgets.QHBoxLayout()
			top_row.addWidget(QtWidgets.QLabel("资产类型预设:"))
			self.cmb_preset = QtWidgets.QComboBox()
			for key, cfg in self.spec_data["presets"].items():
				self.cmb_preset.addItem(f"{cfg['label']} ({key})", key)
			def_idx = self.cmb_preset.findData(self.spec_data.get("default_preset", "Boss_Part"))
			if def_idx >= 0:
				self.cmb_preset.setCurrentIndex(def_idx)
			self.cmb_preset.currentIndexChanged.connect(self._load_preset_to_ui)
			top_row.addWidget(self.cmb_preset, 1)

			self.btn_save_spec = QtWidgets.QPushButton("保存当前参数为项目规范")
			self.btn_save_spec.clicked.connect(self._on_save_spec)
			top_row.addWidget(self.btn_save_spec)
			spec_lay.addLayout(top_row)

			grid = QtWidgets.QGridLayout()
			self.sp_max_strands = QtWidgets.QSpinBox()
			self.sp_max_strands.setRange(1000, 500000)
			self.sp_max_strands.setSingleStep(5000)
			self.sp_max_cv = QtWidgets.QSpinBox()
			self.sp_max_cv.setRange(4, 100)
			self.sp_rec_cv = QtWidgets.QSpinBox()
			self.sp_rec_cv.setRange(4, 64)
			self.sp_max_ext = QtWidgets.QDoubleSpinBox()
			self.sp_max_ext.setRange(10.0, 5000.0)
			self.sp_max_vol = QtWidgets.QDoubleSpinBox()
			self.sp_max_vol.setRange(0.1, 10000.0)
			self.sp_guide_ratio = QtWidgets.QDoubleSpinBox()
			self.sp_guide_ratio.setRange(0.0, 50.0)
			self.sp_guide_ratio.setSuffix(" %")

			grid.addWidget(QtWidgets.QLabel("发丝硬上限:"), 0, 0)
			grid.addWidget(self.sp_max_strands, 0, 1)
			grid.addWidget(QtWidgets.QLabel("推荐单根 CV:"), 0, 2)
			grid.addWidget(self.sp_rec_cv, 0, 3)
			grid.addWidget(QtWidgets.QLabel("CV 硬上限:"), 0, 4)
			grid.addWidget(self.sp_max_cv, 0, 5)

			grid.addWidget(QtWidgets.QLabel("包围盒最大边(cm):"), 1, 0)
			grid.addWidget(self.sp_max_ext, 1, 1)
			grid.addWidget(QtWidgets.QLabel("包围盒上限(m³):"), 1, 2)
			grid.addWidget(self.sp_max_vol, 1, 3)
			grid.addWidget(QtWidgets.QLabel("自动导丝比例:"), 1, 4)
			grid.addWidget(self.sp_guide_ratio, 1, 5)
			spec_lay.addLayout(grid)
			main_layout.addWidget(spec_box)

			src_box = QtWidgets.QGroupBox("2. 检查与导出源")
			src_lay = QtWidgets.QVBoxLayout(src_box)

			mode_row = QtWidgets.QHBoxLayout()
			self.rb_maya_sel = QtWidgets.QRadioButton("使用当前 Maya 选中对象（曲线组 / XGen 描述）")
			self.rb_abc_file = QtWidgets.QRadioButton("直接检查 / 清洗本地 .abc 文件")
			self.rb_abc_file.setChecked(True)
			self.rb_maya_sel.toggled.connect(self._on_mode_changed)
			mode_row.addWidget(self.rb_maya_sel)
			mode_row.addWidget(self.rb_abc_file)
			src_lay.addLayout(mode_row)

			in_row = QtWidgets.QHBoxLayout()
			in_row.addWidget(QtWidgets.QLabel("源 .abc 路径:"))
			self.le_src_abc = QtWidgets.QLineEdit()
			self.le_src_abc.setPlaceholderText("选择美术导出的原始 .abc 文件...")
			self.btn_browse_src = QtWidgets.QPushButton("浏览...")
			self.btn_browse_src.clicked.connect(self._on_browse_src)
			in_row.addWidget(self.le_src_abc, 1)
			in_row.addWidget(self.btn_browse_src)
			src_lay.addLayout(in_row)

			out_row = QtWidgets.QHBoxLayout()
			out_row.addWidget(QtWidgets.QLabel("输出 .abc 路径:"))
			self.le_out_abc = QtWidgets.QLineEdit()
			self.le_out_abc.setPlaceholderText("留空则在源文件同目录生成 *_UE_Ready.abc")
			self.btn_browse_out = QtWidgets.QPushButton("浏览...")
			self.btn_browse_out.clicked.connect(self._on_browse_out)
			out_row.addWidget(self.le_out_abc, 1)
			out_row.addWidget(self.btn_browse_out)
			src_lay.addLayout(out_row)
			main_layout.addWidget(src_box)

			chk_box = QtWidgets.QGroupBox("3. 自动规范体检结果")
			chk_lay = QtWidgets.QVBoxLayout(chk_box)
			self.tbl_report = QtWidgets.QTableWidget(0, 5)
			self.tbl_report.setHorizontalHeaderLabels(["状态", "检查项", "实测数据", "项目规范", "修复建议"])
			self.tbl_report.horizontalHeader().setStretchLastSection(True)
			self.tbl_report.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
			self.tbl_report.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
			self.tbl_report.setColumnWidth(0, 62)
			self.tbl_report.setColumnWidth(1, 145)
			self.tbl_report.setColumnWidth(2, 185)
			self.tbl_report.setColumnWidth(3, 165)
			chk_lay.addWidget(self.tbl_report)
			main_layout.addWidget(chk_box, 1)

			opt_box = QtWidgets.QGroupBox("4. 一键修复与导出选项")
			opt_lay = QtWidgets.QGridLayout(opt_box)

			self.cb_auto_guides = QtWidgets.QCheckBox("缺 Guides 时自动抽取并写入 groom_guide")
			self.cb_auto_guides.setChecked(True)
			self.cb_auto_resample = QtWidgets.QCheckBox("单根 CV 超推荐值时自动均匀降采样")
			self.cb_auto_resample.setChecked(True)
			self.cb_bake_ue = QtWidgets.QCheckBox("烘焙为 UE Z-up 坐标系（UE 零参数导入）")
			self.cb_bake_ue.setChecked(True)
			self.cb_taper_width = QtWidgets.QCheckBox("写入逐顶点根粗梢细渐变宽度 (cm):")
			self.cb_taper_width.setChecked(True)

			self.sp_root_w = QtWidgets.QDoubleSpinBox()
			self.sp_root_w.setRange(0.01, 10.0)
			self.sp_root_w.setDecimals(3)
			self.sp_root_w.setPrefix("根 ")
			self.sp_tip_w = QtWidgets.QDoubleSpinBox()
			self.sp_tip_w.setRange(0.005, 10.0)
			self.sp_tip_w.setDecimals(3)
			self.sp_tip_w.setPrefix("梢 ")

			self.sp_off_x = QtWidgets.QDoubleSpinBox()
			self.sp_off_y = QtWidgets.QDoubleSpinBox()
			self.sp_off_z = QtWidgets.QDoubleSpinBox()
			for sp, pre in ((self.sp_off_x, "X "), (self.sp_off_y, "Y "), (self.sp_off_z, "Z ")):
				sp.setRange(-10000.0, 10000.0)
				sp.setDecimals(4)
				sp.setPrefix(pre)

			opt_lay.addWidget(self.cb_auto_guides, 0, 0, 1, 2)
			opt_lay.addWidget(self.cb_auto_resample, 0, 2, 1, 2)
			opt_lay.addWidget(self.cb_bake_ue, 1, 0, 1, 2)
			opt_lay.addWidget(self.cb_taper_width, 1, 2, 1, 1)
			w_lay = QtWidgets.QHBoxLayout()
			w_lay.addWidget(self.sp_root_w)
			w_lay.addWidget(self.sp_tip_w)
			opt_lay.addLayout(w_lay, 1, 3, 1, 1)

			opt_lay.addWidget(QtWidgets.QLabel("UE 空间原点补偿(cm):"), 2, 0)
			off_lay = QtWidgets.QHBoxLayout()
			off_lay.addWidget(self.sp_off_x)
			off_lay.addWidget(self.sp_off_y)
			off_lay.addWidget(self.sp_off_z)
			opt_lay.addLayout(off_lay, 2, 1, 1, 3)
			main_layout.addWidget(opt_box)

			btn_row = QtWidgets.QHBoxLayout()
			self.btn_check = QtWidgets.QPushButton("1. 自动检查（体检）")
			self.btn_check.setMinimumHeight(38)
			self.btn_check.clicked.connect(self._on_check)
			self.btn_export = QtWidgets.QPushButton("2. 一键修复并导出规范 .abc")
			self.btn_export.setMinimumHeight(38)
			self.btn_export.setStyleSheet("font-weight: bold; background-color: #2d6a4f; color: white;")
			self.btn_export.clicked.connect(self._on_export)
			btn_row.addWidget(self.btn_check)
			btn_row.addWidget(self.btn_export)
			main_layout.addLayout(btn_row)

			self.lbl_status = QtWidgets.QLabel("就绪：请选择预设与来源后点击「自动检查」。")
			main_layout.addWidget(self.lbl_status)

			self._on_mode_changed()

		def _current_preset_key(self):
			return self.cmb_preset.currentData()

		def _collect_preset_from_ui(self):
			key = self._current_preset_key()
			cfg = dict(self.spec_data["presets"][key])
			cfg["max_strands"] = self.sp_max_strands.value()
			cfg["recommended_cv_max"] = self.sp_rec_cv.value()
			cfg["max_cv_per_strand"] = self.sp_max_cv.value()
			cfg["max_bbox_extent_cm"] = self.sp_max_ext.value()
			cfg["max_bbox_volume_m3"] = self.sp_max_vol.value()
			cfg["auto_guide_ratio_pct"] = self.sp_guide_ratio.value()
			cfg["default_root_width_cm"] = self.sp_root_w.value()
			cfg["default_tip_width_cm"] = self.sp_tip_w.value()
			cfg["bake_ue_zup"] = self.cb_bake_ue.isChecked()
			return cfg

		def _load_preset_to_ui(self):
			key = self._current_preset_key()
			cfg = self.spec_data["presets"][key]
			self.sp_max_strands.setValue(int(cfg["max_strands"]))
			self.sp_rec_cv.setValue(int(cfg["recommended_cv_max"]))
			self.sp_max_cv.setValue(int(cfg["max_cv_per_strand"]))
			self.sp_max_ext.setValue(float(cfg["max_bbox_extent_cm"]))
			self.sp_max_vol.setValue(float(cfg["max_bbox_volume_m3"]))
			self.sp_guide_ratio.setValue(float(cfg["auto_guide_ratio_pct"]))
			self.sp_root_w.setValue(float(cfg["default_root_width_cm"]))
			self.sp_tip_w.setValue(float(cfg["default_tip_width_cm"]))
			self.cb_bake_ue.setChecked(bool(cfg.get("bake_ue_zup", True)))

		def _on_mode_changed(self):
			use_file = self.rb_abc_file.isChecked()
			self.le_src_abc.setEnabled(use_file)
			self.btn_browse_src.setEnabled(use_file)

		def _on_browse_src(self):
			path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "选择源 Groom .abc", "", "Alembic (*.abc)")
			if path:
				self.le_src_abc.setText(path)
				if not self.le_out_abc.text().strip():
					base, _ = os.path.splitext(path)
					self.le_out_abc.setText(f"{base}_UE_Ready.abc")

		def _on_browse_out(self):
			path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "选择输出 .abc 路径", "", "Alembic (*.abc)")
			if path:
				self.le_out_abc.setText(path)

		def _on_save_spec(self):
			key = self._current_preset_key()
			self.spec_data["presets"][key] = self._collect_preset_from_ui()
			self.spec_data["default_preset"] = key
			save_spec(self.spec_data)
			self.lbl_status.setText(f"已保存项目规范到: {SPEC_PATH}")

		def _resolve_stage_abc(self):
			if self.rb_abc_file.isChecked():
				src = self.le_src_abc.text().strip()
				if not src or not os.path.isfile(src):
					raise RuntimeError("请先选择有效的源 .abc 文件。")
				return src, False
			sel = cmds.ls(selection=True, long=True) or []
			if not sel:
				raise RuntimeError("请先在 Maya Outliner 中选中要检查/导出的头发组节点。")
			tmp = export_maya_selection_to_temp_abc(sel)
			return tmp, True

		def _populate_report(self, report):
			items = report["items"]
			self.tbl_report.setRowCount(len(items))
			color_map = {
				"PASS": QtGui.QColor(45, 106, 79),
				"WARN": QtGui.QColor(180, 120, 20),
				"FAIL": QtGui.QColor(175, 45, 45),
			}
			label_map = {"PASS": "通过", "WARN": "警告", "FAIL": "阻断"}
			for r, it in enumerate(items):
				st = QtWidgets.QTableWidgetItem(label_map.get(it["level"], it["level"]))
				st.setBackground(color_map.get(it["level"], QtGui.QColor(80, 80, 80)))
				st.setForeground(QtGui.QColor(255, 255, 255))
				st.setTextAlignment(QtCore.Qt.AlignCenter)
				self.tbl_report.setItem(r, 0, st)
				self.tbl_report.setItem(r, 1, QtWidgets.QTableWidgetItem(it["item"]))
				self.tbl_report.setItem(r, 2, QtWidgets.QTableWidgetItem(it["actual"]))
				self.tbl_report.setItem(r, 3, QtWidgets.QTableWidgetItem(it["rule"]))
				self.tbl_report.setItem(r, 4, QtWidgets.QTableWidgetItem(it["suggestion"]))

			fails = sum(1 for x in items if x["level"] == "FAIL")
			warns = sum(1 for x in items if x["level"] == "WARN")
			if fails == 0:
				self.lbl_status.setText(f"体检通过（阻断 0 项，警告 {warns} 项）。")
			else:
				self.lbl_status.setText(f"体检发现 {fails} 项阻断问题、{warns} 项警告，请点击「一键修复并导出」。")

		def _on_check(self):
			try:
				preset = self._collect_preset_from_ui()
				stage_abc, is_tmp = self._resolve_stage_abc()
				report = check_abc_file(stage_abc, preset)
				self._populate_report(report)
				if is_tmp and os.path.isfile(stage_abc):
					os.remove(stage_abc)
			except Exception as e:
				QtWidgets.QMessageBox.warning(self, "检查失败", str(e))

		def _on_export(self):
			try:
				preset = self._collect_preset_from_ui()
				stage_abc, is_tmp = self._resolve_stage_abc()
				out_abc = self.le_out_abc.text().strip()
				if not out_abc:
					if not is_tmp:
						base, _ = os.path.splitext(stage_abc)
						out_abc = f"{base}_UE_Ready.abc"
					else:
						out_abc, _ = QtWidgets.QFileDialog.getSaveFileName(self, "保存规范 .abc", "", "Alembic (*.abc)")
						if not out_abc:
							return
					self.le_out_abc.setText(out_abc)

				options = {
					"auto_resample_cv": self.cb_auto_resample.isChecked(),
					"target_cv": int(preset["recommended_cv_max"]),
					"auto_generate_guides": self.cb_auto_guides.isChecked(),
					"guide_ratio_pct": float(preset["auto_guide_ratio_pct"]),
					"write_taper_widths": self.cb_taper_width.isChecked(),
					"root_width_cm": float(self.sp_root_w.value()),
					"tip_width_cm": float(self.sp_tip_w.value()),
					"bake_ue_zup": self.cb_bake_ue.isChecked(),
					"offset_xyz_cm": (
						float(self.sp_off_x.value()),
						float(self.sp_off_y.value()),
						float(self.sp_off_z.value()),
					),
				}

				process_and_export_abc(stage_abc, out_abc, options)
				if is_tmp and os.path.isfile(stage_abc):
					os.remove(stage_abc)

				post_report = check_abc_file(out_abc, preset)
				self._populate_report(post_report)
				self.lbl_status.setText(f"一键导出并复检完成: {out_abc}")
				QtWidgets.QMessageBox.information(
					self,
					"导出完成",
					f"已生成规范 Groom 文件并完成自动复检：\n{out_abc}\n\n复检结果：{'全部通过' if post_report['passed'] else '仍有阻断项，请查看列表'}",
				)
			except Exception as e:
				QtWidgets.QMessageBox.critical(self, "导出失败", str(e))

	return ZionGroomExporterDialog


def ZionToolMain():
	"""ZionTools 菜单统一入口：打开或置顶 Groom 规范体检与导出窗口。"""
	global _WINDOW_INSTANCE
	if _WINDOW_INSTANCE is not None:
		try:
			_WINDOW_INSTANCE.close()
			_WINDOW_INSTANCE.deleteLater()
		except Exception:
			pass
	dlg_cls = _build_dialog_class()
	_WINDOW_INSTANCE = dlg_cls()
	_WINDOW_INSTANCE.show()
	return _WINDOW_INSTANCE
