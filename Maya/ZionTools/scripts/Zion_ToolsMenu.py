# -*- coding: utf-8 -*-
"""ZionTools 工具盒面板启动器与工具目录路由（P4 只读分发 + 纯 Python 兼容面板）。

源码、图标与空白 SQLite 模板随 P4 同步存放在只读目录 ZionTools/；
运行期会产生写入的文件（database.db 副本、包装脚本、收藏/热键、hh_framework.json、
备份）全部隔离到用户目录 Documents/maya/ZionTools_UserData/，避免撞上 P4 只读属性或污染 CL。
"""
from contextlib import contextmanager
from importlib import import_module, invalidate_caches, reload
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import traceback

from maya import cmds, mel

BRAND = "ZionTools"
TOOLBOX_VERSION = "1.2.11"
STATUS_BUTTON = "ZionToolsIconButton"
_ZION_SCRIPTS_ROOT = Path(__file__).resolve().parent
ROOT = _ZION_SCRIPTS_ROOT.parent
TEMPLATE_FRAMEWORK = ROOT / "framework"

if str(_ZION_SCRIPTS_ROOT) not in sys.path:
	sys.path.insert(0, str(_ZION_SCRIPTS_ROOT))

# 暴露 ZionToolMain() 的原生模块：点击时热重载模块以方便本地迭代调试
_NATIVE_ENTRY_KEYS = frozenset((
	"ZionGroomExporter",
	"ZionHairCardTool",
	"ZionCameraExportTool",
	"ZionChaosClothUsdExporter",
))

_BASE_GROUPS = (
	("Model", "模型", (
		("ZionGroomExporter", "Groom规范体检与导出工具"),
		("ZionHairCardTool", "插片毛发工具 (HairCard)"),
		("ZionRenameTool", "通用重命名工具"),
		("ZionReplaceTexturesPath", "替换贴图路径"),
	)),
	("Animation", "动画", (
		("ZionCameraExportTool", "相机相对运动导出 (FBX)"),
		("ZionSwitchIKFK", "ADV IK / FK 无缝切换"),
		("ZionExportMainSkeleton", "批量导出主体骨骼动画"),
		("ZionFbxConvertAdvanced", "FBX 动画批量迁移到 ADV"),
		("ZionHorseADV", "四足迁移ADV"),
		("ZionRetargetWeapon", "武器骨骼批量重定向"),
		("ZionLoadWeapon", "加载武器"),
	)),
	("Rigging", "绑定", (
		("ZionChaosClothUsdExporter", "角色分块布料USD导出工具"),
		("ZionDynRigging", "角色骨骼工具"),
		("ZionKawaiiBones", "Kawaii 动态骨骼工具"),
		("ZionRenameBoneTool", "骨骼重命名"),
		("ZionDriverSlider", "创建修型骨骼"),
		("ZionCopySkinWeights", "多模型复制蒙皮权重"),
		("ZionInfluenceCheck", "检查蒙皮权重影响数"),
		("ZionSubmitCheck", "绑定检查"),
		("ZionAdvBodyRigBiped", "ADV BodyRig 转 Biped（导出）"),
		("ZionBatchExportFbx", "FBX 批量导出"),
		("ZionElbowTwistControls", "肘部扭转控制器"),
		("ZionSkirtWeightBalancer", "裙子计算插件"),
	)),
	("Render", "材质与渲染", (
		("ZionTransformMaterials", "材质节点导入与导出"),
		("ZionDuplicateSectionMaterials", "复制分段材质"),
	)),
	("Others", "场景与其他", (
		("ZionAssetHive", "Asset Hive"),
		("ZionOptimizeScene", "场景优化工具集"),
		("ZionClearUnknown", "清理场景节点（谨慎）"),
		("ZionClearVirus", "Maya 病毒扫描与清理"),
		("ZionScenePreview", "场景预览"),
	)),
)
# 面板 SQLite 分类标识到 scripts/ 下驼峰包目录的映射，保持磁盘目录与面板分类一致
_CATEGORY_TO_PKG = {
	"Model": "Modeling",
	"Animation": "Animation",
	"Rigging": "Rigging",
	"Render": "Render",
	"Others": "Other",
}

# 用户首次初始化后保留本地副本，避免 p4 sync 覆盖个人收藏、热键和自定义分类
_USER_OWNED_RELPATHS = (
	"files/deploy/database.db",
	"files/deploy/Haha_Info.xml",
)

_OWNED_PACKAGES = frozenset(("Animation", "Modeling", "Rigging", "Render", "Other", "ScriptPackages"))
_ZION_MODULE_CACHE = {}
_SAVED_FOREIGN_MODULES = {}
_SAVED_SYS_PATH = None
_SCOPE_DEPTH = 0

TOOL_MODULES = {}
GROUPS = ()
LABELS = {}


def _is_owned_module(module):
	"""判断模块是否来自当前 ZionTools/scripts 目录，排除外部同名包与命名空间目录。"""
	mod_file = getattr(module, "__file__", None) if module is not None else None
	if not mod_file:
		return False
	root_cf = os.path.normcase(str(_ZION_SCRIPTS_ROOT))
	try:
		resolved = os.path.normcase(str(Path(mod_file).resolve()))
	except OSError:
		return False
	return resolved == root_cf or resolved.startswith(root_cf + os.sep)


@contextmanager
def zion_import_scope():
	"""可重入导入隔离区：执行 ZionTools 工具时优先解析自有分类包，退出后还原外部同名模块。"""
	global _SCOPE_DEPTH, _SAVED_SYS_PATH, _SAVED_FOREIGN_MODULES
	if _SCOPE_DEPTH > 0:
		_SCOPE_DEPTH += 1
		try:
			yield
		finally:
			_SCOPE_DEPTH -= 1
		return
	_SCOPE_DEPTH = 1
	root_str = str(_ZION_SCRIPTS_ROOT)
	root_cf = os.path.normcase(root_str)
	_SAVED_SYS_PATH = list(sys.path)
	moved_path = not sys.path or os.path.normcase(sys.path[0]) != root_cf
	sys.path[:] = [root_str] + [p for p in sys.path if os.path.normcase(p) != root_cf]
	_SAVED_FOREIGN_MODULES = {}
	for name in list(sys.modules):
		if name.split(".", 1)[0] in _OWNED_PACKAGES and not _is_owned_module(sys.modules[name]):
			_SAVED_FOREIGN_MODULES[name] = sys.modules.pop(name)
	for name, module in list(_ZION_MODULE_CACHE.items()):
		sys.modules[name] = module
	if moved_path or _SAVED_FOREIGN_MODULES:
		invalidate_caches()
	try:
		yield
	finally:
		foreign_roots = {name.split(".", 1)[0] for name in _SAVED_FOREIGN_MODULES}
		for name in list(sys.modules):
			top = name.split(".", 1)[0]
			if top in _OWNED_PACKAGES and _is_owned_module(sys.modules[name]):
				_ZION_MODULE_CACHE[name] = sys.modules[name]
				if top in foreign_roots:
					sys.modules.pop(name, None)
		if _SAVED_FOREIGN_MODULES:
			sys.modules.update(_SAVED_FOREIGN_MODULES)
			_SAVED_FOREIGN_MODULES = {}
		saved_cf = {os.path.normcase(p) for p in _SAVED_SYS_PATH}
		extras = [p for p in sys.path if os.path.normcase(p) not in saved_cf]
		sys.path[:] = _SAVED_SYS_PATH + extras
		_SAVED_SYS_PATH = None
		_SCOPE_DEPTH = 0


def get_user_data_dir():
	"""返回本机可写运行数据目录，独立于 P4 同步目录之外。"""
	app_dir = Path(cmds.internalVar(userAppDir=True)).resolve()
	data_dir = app_dir / "ZionTools_UserData"
	data_dir.mkdir(parents=True, exist_ok=True)
	return data_dir


def _hh_config_path():
	return get_user_data_dir() / "hh_framework.json"


def _backup_dir():
	return get_user_data_dir() / "backups"


def _default_framework_dir():
	return get_user_data_dir() / "framework"


def _ensure_writable(path):
	try:
		mode = path.stat().st_mode
		if not (mode & stat.S_IWRITE):
			path.chmod(mode | stat.S_IWRITE)
	except OSError:
		pass


def _write_text(path, text):
	_write_text_path_bytes(Path(path), text.encode("utf-8"))


def _write_text_path_bytes(path, data):
	path.parent.mkdir(parents=True, exist_ok=True)
	if path.is_file():
		_ensure_writable(path)
	with tempfile.NamedTemporaryFile(dir=str(path.parent), prefix=".zion-", delete=False) as tmp:
		pending = Path(tmp.name)
		try:
			tmp.write(data)
		except Exception:
			tmp.close()
			pending.unlink()
			raise
	try:
		os.replace(str(pending), str(path))
		_ensure_writable(path)
	finally:
		if pending.exists():
			pending.unlink()


def ensure_runtime_framework():
	"""从 P4 只读模板初始化或补齐用户本地可写工具库目录，并清除复制继承的只读位。"""
	target = _default_framework_dir()
	(target / "tools").mkdir(parents=True, exist_ok=True)
	if not TEMPLATE_FRAMEWORK.is_dir():
		return target
	for src in TEMPLATE_FRAMEWORK.rglob("*"):
		if not src.is_file():
			continue
		rel = src.relative_to(TEMPLATE_FRAMEWORK).as_posix()
		dst = target / rel
		if rel in _USER_OWNED_RELPATHS and dst.is_file():
			_ensure_writable(dst)
			continue
		data = src.read_bytes()
		if not dst.is_file() or dst.read_bytes() != data:
			_write_text_path_bytes(dst, data)
	return target.resolve()


def refresh_tool_index():
	"""根据 _BASE_GROUPS 重建内存中的工具索引与模块映射。"""
	global TOOL_MODULES, GROUPS, LABELS
	invalidate_caches()
	TOOL_MODULES = {}
	for folder, _, tools in _BASE_GROUPS:
		pkg = _CATEGORY_TO_PKG[folder]
		for key, _ in tools:
			TOOL_MODULES[key] = "{}.{}".format(pkg, key)
	GROUPS = _BASE_GROUPS
	LABELS = {key: label for _, _, tools in GROUPS for key, label in tools}


refresh_tool_index()


def announce(message):
	print("[ZionTools] {}".format(message))
	if not cmds.about(batch=True):
		cmds.inViewMessage(amg=message, pos="midCenter", fade=True)


def _run_native_tool(module_path):
	with zion_import_scope():
		module = import_module(module_path)
		module = reload(module)
		entry = getattr(module, "ZionToolMain")
		return entry()


def load_tool(key):
	"""按工具 key 解析并返回可执行模块对象。"""
	if key not in LABELS:
		raise ValueError("Unknown Zion tool: " + key)
	module_path = TOOL_MODULES[key]
	if key in _NATIVE_ENTRY_KEYS:
		return SimpleNamespace(main=lambda mp=module_path: _run_native_tool(mp))
	with zion_import_scope():
		return import_module(module_path)


def run_tool(key, *_):
	"""统一执行入口，供面板包装脚本与顶部菜单分类项复用。"""
	if key == "ZionClearUnknown":
		decision = cmds.confirmDialog(
			title="清理场景节点",
			message="原工具会删除未知节点、未使用材质、动画层及部分渲染或 HumanIK 节点。请先另存场景，再确认执行。",
			button=["继续清理", "取消"],
			defaultButton="取消",
			cancelButton="取消",
			dismissString="取消",
		)
		if decision != "继续清理":
			return None
	try:
		with zion_import_scope():
			module = load_tool(key)
			main = getattr(module, "main", None)
			return main() if callable(main) else None
	except Exception as exc:
		label = LABELS.get(key, key)
		cmds.warning("[ZionTools] {}：{}".format(label, exc))
		traceback.print_exc()
		if not cmds.about(batch=True):
			cmds.confirmDialog(
				title="ZionTools 执行失败",
				message="{} 打开失败：\n{}\n\n详细堆栈已输出到脚本编辑器（Script Editor）。".format(label, exc),
				button=["确定"],
			)
		return None


def _hh_candidate(path):
	if not path:
		return None
	candidate = Path(path).expanduser().resolve()
	from Zion_HH import is_framework
	return candidate if is_framework(candidate) else None


def find_hh():
	"""优先返回用户显式挂接的外部工具库；否则自动初始化并返回本机默认可写工具库。"""
	cfg = _hh_config_path()
	if cfg.is_file():
		try:
			custom = _hh_candidate(json.loads(cfg.read_text(encoding="utf-8")).get("root"))
			if custom:
				return custom
		except (ValueError, OSError, TypeError):
			pass
	return _hh_candidate(ensure_runtime_framework())


def remember_hh(root):
	_write_text(_hh_config_path(), json.dumps({"root": Path(root).resolve().as_posix()}, ensure_ascii=False))


def sync_hh(root=None):
	"""先清理已移除的过期适配器条目，再将当前全部 Zion 工具幂等登记到目标 SQLite 目录。"""
	from Zion_HH import integrate, prune_removed
	target = _hh_candidate(root) if root else find_hh()
	if not target:
		return 0
	# 必须在 integrate 之前清理，避免团队脚本路径调整产生新 hash 后与同名旧包装文件冲突
	prune_removed(target, GROUPS)
	return integrate(
		target,
		GROUPS,
		_backup_dir(),
		_write_text,
		{"ZionAssetHive": {"favorites": 1, "icon": ROOT / "icons/AssetHive.png"}},
	)


def choose_hh():
	picked = cmds.fileDialog2(fileMode=3, dialogStyle=2, caption="选择已有工具库根目录") or []
	root = _hh_candidate(picked[0]) if picked else None
	if picked and not root:
		cmds.warning("[ZionTools] 请选择有效的工具库根目录（需包含 tools 与 files/deploy/database.db）。")
	return root


def connect_hh(*_):
	"""允许本机已有旧工具库（如 LegacyHH）的美术手动挂接，不影响 P4 仓库。"""
	root = choose_hh()
	if not root:
		return
	try:
		refresh_tool_index()
		count = sync_hh(root)
		if count:
			remember_hh(root)
			build_menu()
			open_hh(refresh_existing=True)
			announce("ZionTools：已连接外部工具库并登记 {} 个工具。".format(count))
	except (OSError, UnicodeError) as exc:
		cmds.warning("[ZionTools] 外部工具库同步失败：{}".format(exc))


def reset_hh(*_):
	"""清除外部工具库绑定，切回本机默认内置工具库。"""
	cfg = _hh_config_path()
	if cfg.is_file():
		_ensure_writable(cfg)
		cfg.unlink()
	refresh_tool_index()
	root = find_hh()
	count = sync_hh(root)
	build_menu()
	open_hh(refresh_existing=True)
	announce("ZionTools：已切回内置默认工具库（共 {} 个工具）。".format(count))


def refresh_catalog(*_):
	"""刷新内存索引、SQLite 清单、已打开面板与顶部菜单。"""
	refresh_tool_index()
	root = find_hh()
	count = sync_hh(root) if root else 0
	from Zion_HHPanel import apply_skin, panel_window
	panel = panel_window()
	if panel is not None and hasattr(panel, "rebuild"):
		panel.root = Path(root).resolve()
		panel.rebuild()
		apply_skin(panel)
	build_menu()
	announce("ZionTools：已刷新工具清单（共 {} 个工具）。".format(count))
	return count


def configure_framework(root):
	"""注入图标与脚本路径环境变量，确保面板图标及兼容 MEL 过程可解析。"""
	changes = {
		"MAYA_SCRIPT_PATH": (root / "prefs/scripts", root / "scripts"),
		"XBMLANGPATH": (ROOT / "icons", root / "prefs/icons/images", root / "prefs/icons"),
	}
	for variable, directories in changes.items():
		paths = [p for p in os.environ.get(variable, "").split(os.pathsep) if p]
		for directory in directories:
			if directory.is_dir() and directory.as_posix() not in paths:
				paths.insert(0, directory.as_posix())
		value = os.pathsep.join(paths)
		os.environ[variable] = value
		mel.eval("putenv " + json.dumps(variable) + " " + json.dumps(value, ensure_ascii=False) + ";")
	mel.eval('putenv "HAHA_PATH" ' + json.dumps(root.as_posix().rstrip("/") + "/", ensure_ascii=False) + ";")
	bridge = ROOT / "framework/prefs/scripts/ZionFrameworkBridge.mel"
	if bridge.is_file():
		mel.eval("source " + json.dumps(bridge.as_posix(), ensure_ascii=False) + ";")


def open_hh(*_, refresh_existing=False):
	"""以纯 Python/Qt 兼容面板打开 ZionTools 工具盒（不加载原生 .mll）。"""
	refresh_tool_index()
	root = find_hh()
	if not root:
		cmds.warning("[ZionTools] 未能初始化工具库目录。")
		return None
	from Zion_CompatPanel import open_panel
	from Zion_HHPanel import apply_skin, watch
	try:
		sync_hh(root)
		configure_framework(root)
		watch()
		panel = open_panel(root)
		if refresh_existing and panel is not None and hasattr(panel, "rebuild"):
			panel.rebuild()
		if panel is not None:
			apply_skin(panel)
		return panel
	except (OSError, RuntimeError, UnicodeError) as exc:
		cmds.warning("[ZionTools] 面板未能打开：{}".format(exc))
		traceback.print_exc()
		return None


def get_small_icon_path():
	return (ROOT / "icons/ZionMayaSmall.png").as_posix()


def install_status_button():
	"""在 Maya 顶部状态栏安装 22x22 的 ZionTools 面板快捷图标按钮。"""
	remove_legacy_entries()
	if not cmds.iconTextButton("statusFieldButton", exists=True):
		return False
	parent = cmds.iconTextButton("statusFieldButton", query=True, parent=True)
	if cmds.iconTextButton(STATUS_BUTTON, exists=True):
		cmds.deleteUI(STATUS_BUTTON)
	logo = get_small_icon_path()
	button = cmds.iconTextButton(
		STATUS_BUTTON,
		parent=parent,
		style="iconOnly",
		image1=logo,
		highlightImage=logo,
		width=22,
		height=22,
		annotation="打开 ZionTools 面板",
		command=open_hh,
	)
	from maya import OpenMayaUI
	from Zion_Qt import QtWidgets, wrapInstance
	pointer = OpenMayaUI.MQtUtil.findControl(button)
	if pointer:
		wrapInstance(int(pointer), QtWidgets.QWidget).setFixedSize(22, 22)
	return True


def remove_legacy_entries():
	for name in ("HAHA_TOOLS_MENU", "HAHA_TOOLS_MENUITEM", "HAHA_TOOLS_ICONBUTTON", "ZionToolsMenu", "ProjectToolsMenu"):
		if cmds.menu(name, exists=True):
			cmds.deleteUI(name, menu=True)
		elif cmds.menuItem(name, exists=True) or cmds.control(name, exists=True):
			cmds.deleteUI(name)


def build_menu():
	"""委托 ZionInitMenu 统一重建顶部 ZionTools 菜单，避免出现重复菜单。"""
	import ZionInitMenu
	return ZionInitMenu.init_zion_tool_menu()
