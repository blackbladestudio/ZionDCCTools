# -*- coding: utf-8 -*-
"""相机相对运动导出核心逻辑（纯 Python，不依赖 Maya）。

负责导出参数校验、输出文件名推导（如 AS_Yongniao_Skill_Grab_01.ma ->
CS_Yongniao_Show_Grab_01_Y180.fbx），以及场景相机与基准 Root 候选列表的排序规则。
"""
import math
import os
import re

TOOL_VERSION = "1.4"

DEFAULT_YAW_OFFSET = 180.0
DEFAULT_FOCAL_LENGTH = 18.0
DEFAULT_FOCUS_DISTANCE = 10000.0
DEFAULT_EXPORT_CAMERA_NAME = "camera"

FOCAL_MODE_FIXED = "fixed"
FOCAL_MODE_INHERIT = "inherit"

# 常见人形/主角骨架命名关键字，用于在包含多套骨架的抓投/交互场景中优先预选主角 root
_HUMAN_ROOT_HINTS = (
	"male",
	"female",
	"hero",
	"boy",
	"girl",
	"player",
	"char",
	"protagonist",
)

# 常见的绑定内部辅助层级名，默认排除在顶层导出骨架 root 之外
_INTERNAL_RIG_PARENT_HINTS = (
	"fitskeleton",
	"deformationsystem",
	"motionsystem",
	"controls",
)

_TRAILING_YAW_RE = re.compile(r"_Y-?\d+(?:\.\d+)?$", re.IGNORECASE)
_SKILL_TOKEN_RE = re.compile(r"(^|_)Skill(?=_|$)", re.IGNORECASE)


class ExportConfig(object):
	"""相机相对运动导出配置。"""

	def __init__(
		self,
		source_camera="",
		reference_root="",
		output_path="",
		start_frame=0.0,
		end_frame=100.0,
		yaw_offset_deg=DEFAULT_YAW_OFFSET,
		focal_length_mode=FOCAL_MODE_FIXED,
		focal_length=DEFAULT_FOCAL_LENGTH,
		focus_distance=DEFAULT_FOCUS_DISTANCE,
		enable_dof=False,
		inherit_film_back=True,
		export_camera_name=DEFAULT_EXPORT_CAMERA_NAME,
		keep_temp_nodes=False,
		apply_euler_filter=True,
		compensate_joint_orient=True,
	):
		self.source_camera = source_camera
		self.reference_root = reference_root
		self.output_path = output_path
		self.start_frame = float(start_frame)
		self.end_frame = float(end_frame)
		self.yaw_offset_deg = float(yaw_offset_deg)
		self.focal_length_mode = focal_length_mode
		self.focal_length = float(focal_length)
		self.focus_distance = float(focus_distance)
		self.enable_dof = bool(enable_dof)
		self.inherit_film_back = bool(inherit_film_back)
		self.export_camera_name = export_camera_name or DEFAULT_EXPORT_CAMERA_NAME
		self.keep_temp_nodes = bool(keep_temp_nodes)
		self.apply_euler_filter = bool(apply_euler_filter)
		self.compensate_joint_orient = bool(compensate_joint_orient)


class ExportResult(object):
	"""一次相机 FBX 导出的结果摘要。"""

	def __init__(
		self,
		output_path,
		start_frame,
		end_frame,
		frame_count,
		source_camera,
		reference_root,
		export_camera_name,
		yaw_offset_deg,
		file_size_bytes=0,
		kept_nodes=None,
	):
		self.output_path = output_path
		self.start_frame = start_frame
		self.end_frame = end_frame
		self.frame_count = frame_count
		self.source_camera = source_camera
		self.reference_root = reference_root
		self.export_camera_name = export_camera_name
		self.yaw_offset_deg = yaw_offset_deg
		self.file_size_bytes = file_size_bytes
		self.kept_nodes = list(kept_nodes) if kept_nodes else []


def short_node_name(dag_path):
	"""提取 DAG 路径最末段节点名，去掉命名空间前缀。"""
	if not dag_path:
		return ""
	leaf = dag_path.rsplit("|", 1)[-1]
	return leaf.rsplit(":", 1)[-1]


def display_node_name(dag_path):
	"""提取 DAG 路径最末段节点名，保留命名空间以便在 UI 中区分不同角色。"""
	if not dag_path:
		return ""
	return dag_path.rsplit("|", 1)[-1]


def is_internal_rig_path(dag_path):
	"""判断节点路径是否位于绑定内部辅助层级（如 FitSkeleton/MotionSystem）。"""
	if not dag_path:
		return False
	parts = [p.rsplit(":", 1)[-1].lower() for p in dag_path.split("|") if p]
	# 只检查父级路径，不检查节点自身
	for parent_part in parts[:-1]:
		if parent_part in _INTERNAL_RIG_PARENT_HINTS:
			return True
	return False


def format_yaw_suffix(yaw_offset_deg):
	"""把绕 Y 轴旋转角度格式化为文件名后缀；角度为 0 时返回空串。"""
	val = float(yaw_offset_deg)
	if abs(val) < 1e-4:
		return ""
	rounded = round(val)
	if abs(val - rounded) < 1e-4:
		return "_Y%d" % int(rounded)
	return "_Y%g" % val


def suggest_output_filename(scene_path, yaw_offset_deg=DEFAULT_YAW_OFFSET):
	"""根据 Maya 场景路径和 Y 轴旋转角度推导默认输出 FBX 文件名。

	规则：
	- 前缀 AS_ 转为 CS_；未带 CS_ 前缀时自动补 CS_
	- 独立的 Skill 分段替换为 Show（如 AS_Yongniao_Skill_Grab_01 -> CS_Yongniao_Show_Grab_01）
	- 非零 Y 轴旋转附加 _Y<角度> 后缀（如 _Y180）
	"""
	if scene_path:
		stem = os.path.splitext(os.path.basename(scene_path))[0].strip()
	else:
		stem = ""
	if not stem:
		stem = "Camera"

	if stem.lower().startswith("as_"):
		stem = "CS_" + stem[3:]
	elif not stem.lower().startswith("cs_"):
		stem = "CS_" + stem

	stem = _SKILL_TOKEN_RE.sub(r"\1Show", stem)
	stem = _TRAILING_YAW_RE.sub("", stem)
	return stem + format_yaw_suffix(yaw_offset_deg) + ".fbx"


def suggest_output_path(scene_path, yaw_offset_deg=DEFAULT_YAW_OFFSET):
	"""推导完整的默认输出 FBX 路径；若当前场景未保存则仅返回文件名。"""
	filename = suggest_output_filename(scene_path, yaw_offset_deg)
	if scene_path:
		folder = os.path.dirname(os.path.abspath(scene_path))
		if folder:
			return os.path.join(folder, filename)
	return filename


def update_filename_yaw_suffix(output_path, new_yaw_deg):
	"""在保留用户自定义目录与主名称的前提下，同步更新文件名末尾的 _Y<角度> 后缀。"""
	if not output_path:
		return output_path
	folder = os.path.dirname(output_path)
	basename = os.path.basename(output_path)
	stem, ext = os.path.splitext(basename)
	if not ext:
		ext = ".fbx"
	clean_stem = _TRAILING_YAW_RE.sub("", stem)
	new_name = clean_stem + format_yaw_suffix(new_yaw_deg) + ext
	return os.path.join(folder, new_name) if folder else new_name


def rank_camera_candidates(cameras):
	"""对场景相机候选列表排序，使带动画的非默认透视相机排在首位。"""
	def sort_key(item):
		is_startup = bool(item.get("is_startup", False))
		is_ortho = bool(item.get("is_ortho", False))
		is_animated = bool(item.get("is_animated", False))
		short = short_node_name(item.get("path", "")).lower()
		looks_like_persp = short.startswith("persp")
		return (
			1 if is_startup else 0,
			1 if is_ortho else 0,
			0 if is_animated else 1,
			1 if looks_like_persp else 0,
			short,
			item.get("display", "").lower(),
		)

	return sorted(cameras, key=sort_key)


def rank_root_candidates(roots):
	"""对基准 Root 候选列表排序：人形/主角优先，同角色下优先顶层导出 root 骨骼，其次 root_ctrl。"""
	def sort_key(item):
		path = item.get("path", "")
		display = item.get("display", path).lower()
		short = short_node_name(path).lower()
		is_root_ctrl = (short == "root_ctrl")
		is_exact_root = (short == "root")
		is_top_joint = bool(item.get("is_top_joint", False))
		has_human_hint = any(hint in display for hint in _HUMAN_ROOT_HINTS)
		is_internal = is_internal_rig_path(path) and not is_root_ctrl
		return (
			0 if (is_exact_root or is_root_ctrl) else 1,
			1 if is_internal else 0,
			0 if has_human_hint else 1,
			0 if (is_exact_root and is_top_joint) else (1 if is_root_ctrl else 2),
			display,
		)

	return sorted(roots, key=sort_key)


def detect_axis_compensation(world_matrix_16, scene_up_axis="y"):
	"""根据基准节点的世界矩阵（Maya 行主序 16 浮点）判断其自身轴向相对世界向上轴的静息偏置。

	项目中无论 UE 导出骨架 root 骨骼（jointOrient=-90,0,0）还是绑定里的 root_ctrl
	（父级 rootSDK_grp.rotate=-90,0,0），在 Maya Y-Up 场景里其局部 +Z 都指向世界 +Y。
	在 root_loc 归零时保留 (-90, 0, 0) 偏置，可确保输出相机保持在正确 Y-Up 坐标系中。
	"""
	if not world_matrix_16 or len(world_matrix_16) < 16:
		return (0.0, 0.0, 0.0)
	if str(scene_up_axis).lower() != "y":
		return (0.0, 0.0, 0.0)

	def _norm_y(vx, vy, vz):
		length = math.sqrt(vx * vx + vy * vy + vz * vz)
		if length < 1e-8:
			return 0.0
		return vy / length

	local_y_world_y = _norm_y(world_matrix_16[4], world_matrix_16[5], world_matrix_16[6])
	local_z_world_y = _norm_y(world_matrix_16[8], world_matrix_16[9], world_matrix_16[10])

	if abs(local_y_world_y) >= 0.7:
		return (0.0, 0.0, 0.0)
	if local_z_world_y >= 0.7:
		return (-90.0, 0.0, 0.0)
	if local_z_world_y <= -0.7:
		return (90.0, 0.0, 0.0)
	return (0.0, 0.0, 0.0)


def _shift_start_into_range(values, prefer_positive_180=False):
	"""将整条连续欧拉角曲线平移整数倍 360°，使首帧落在 [-180, 180] 内且不破坏帧间连续性。"""
	if not values:
		return []
	v0 = float(values[0])
	wrapped = (v0 + 180.0) % 360.0 - 180.0
	if prefer_positive_180 and abs(wrapped + 180.0) < 1e-4:
		wrapped = 180.0
	shift = round((wrapped - v0) / 360.0) * 360.0
	return [float(v) + shift for v in values]


def normalize_euler_xyz_upright(rx_list, ry_list, rz_list, prefer_positive_yaw=True):
	"""将连续 XYZ 欧拉角曲线规整到正立等价分支，避免通道盒出现 (176.985, 0, 180) 这类倒置数值。

	对 XYZ 旋转顺序，(x, y, z) 与 (x - 180, 180 - y, z - 180) 对应完全相同的三维旋转矩阵。
	仅当首帧 rx 与 rz 同时落在 (-90°, 90°) 之外（典型的 180° 等价翻转分支）时整体切换，
	既保证 3D 朝向与曲线连续性完全不变，又不干扰正常的镜头倾角动画。
	"""
	if not rx_list or not (len(rx_list) == len(ry_list) == len(rz_list)):
		return list(rx_list), list(ry_list), list(rz_list)

	rx0_wrapped = (float(rx_list[0]) + 180.0) % 360.0 - 180.0
	rz0_wrapped = (float(rz_list[0]) + 180.0) % 360.0 - 180.0
	if abs(rx0_wrapped) > 90.0 and abs(rz0_wrapped) > 90.0:
		rx_out = [float(x) - 180.0 for x in rx_list]
		ry_out = [180.0 - float(y) for y in ry_list]
		rz_out = [float(z) - 180.0 for z in rz_list]
	else:
		rx_out = [float(x) for x in rx_list]
		ry_out = [float(y) for y in ry_list]
		rz_out = [float(z) for z in rz_list]

	rx_out = _shift_start_into_range(rx_out, prefer_positive_180=False)
	ry_out = _shift_start_into_range(ry_out, prefer_positive_180=prefer_positive_yaw)
	rz_out = _shift_start_into_range(rz_out, prefer_positive_180=False)
	return rx_out, ry_out, rz_out


def validate_config(config):
	"""校验导出配置，返回中文错误信息列表（空列表表示通过）。"""
	errors = []
	if not config.source_camera:
		errors.append(u"请选择源相机节点。")
	if not config.reference_root:
		errors.append(u"请选择基准 Root 骨骼或节点。")
	if config.source_camera and config.reference_root and config.source_camera == config.reference_root:
		errors.append(u"源相机与基准 Root 不能是同一个节点。")
	if not config.output_path or not config.output_path.strip():
		errors.append(u"请指定输出 FBX 路径。")
	elif not config.output_path.lower().endswith(".fbx"):
		errors.append(u"输出文件扩展名必须为 .fbx。")
	if config.end_frame < config.start_frame:
		errors.append(u"结束帧不能小于起始帧。")
	if config.focal_length_mode not in (FOCAL_MODE_FIXED, FOCAL_MODE_INHERIT):
		errors.append(u"无效的焦距模式：%s" % config.focal_length_mode)
	if config.focal_length_mode == FOCAL_MODE_FIXED and config.focal_length <= 0.0:
		errors.append(u"焦距必须大于 0。")
	if config.focus_distance <= 0.0:
		errors.append(u"聚焦距离必须大于 0。")
	return errors
