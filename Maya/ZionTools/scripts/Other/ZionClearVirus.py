# -*- coding: utf-8 -*-
"""Zion Maya 恶意脚本病毒扫描、自动守护与 .ma 离线清洗工具。

针对 maya_secure_system、vaccine、breed_gene、fuckVirus_gene 等常见 Maya 自传播脚本：
- 启动自动清理本机各版本 scripts 与 Maya site-packages 下的已知恶意文件（移入隔离目录并改后缀
  .quarantine 防止再次加载），并仅剔除 userSetup.py/.mel 中的恶意行（原文件留 .bak 备份）。
- 通过 SceneOpened / BeforeSave 两个 scriptJob 自动清空并删除当前场景自有恶意 script 节点、
  maya_secure_system 暂存 network 节点（codeExtractor / codeChunk*）及活跃恶意 scriptJob。
- 来自 Reference 的恶意节点无法在宿主场景中直接删除，统一汇总引用源文件路径供离线清洗。
- 离线 .ma 清洗采用二进制流式逐块剥离，不执行脚本，不破坏其他节点字节内容；跳过只读文件
  （如未 p4 edit 的仓库资产）并在改写前备份到用户数据目录 Documents/maya/ZionTools_UserData/。
"""
from datetime import datetime
from functools import partial
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

from maya import cmds, OpenMayaUI

GUARD_EVENTS = ("SceneOpened", "BeforeSave")
MAX_STARTUP_FILE_BYTES = 2 * 1024 * 1024

MALICIOUS_FILE_STEMS = (
	"maya_secure_system",
	"vaccine",
	"fuckVirus_gene",
	"fuck_virus",
	"breed_gene",
	"MayaMelUIConfigurationFile",
)
_MALICIOUS_STEMS_CF = frozenset(s.casefold() for s in MALICIOUS_FILE_STEMS)
_MALICIOUS_MODULE_EXACT = frozenset(("maya_secure_system", "vaccine", "leukocyte", "fuckVirus_gene", "breed_gene"))

MALICIOUS_SCRIPT_NODE_STEMS = frozenset(
	s.casefold()
	for s in (
		"maya_secure_system_scriptNode",
		"vaccine_gene",
		"breed_gene",
		"fuckVirus_gene",
		"MayaMelUIConfigurationFile",
	)
)

# 保留 Maya 内置配置节点本体，命中时仅剥离恶意特征行，避免破坏用户工作区布局
PROTECTED_SCRIPT_NODES = frozenset(("uiConfigurationScriptNode", "sceneConfigurationScriptNode"))

_STARTUP_LINE_RE = re.compile(
	r"\b(?:"
	r"maya_secure_system|MayaSecureSystem|vaccine_gene|leukocyte|"
	r"fuckVirus_gene|fuck_virus|breed_gene|MayaMelUIConfigurationFile|PuTianTongQing"
	r")\b|\b(?:import|from)\s+vaccine\b"
)

_BODY_RE = re.compile(
	r"maya_secure_system|Maya Secure System Stager|MayaSecureSystem|"
	r"\bvaccine_gene\b|leukocyte\.antivirus|\bfuckVirus_gene\b|\bbreed_gene\b|"
	r"\bMayaMelUIConfigurationFile\b|\bPuTianTongQing\b|"
	r"\bDCF_updateViewportList\b|\bCgAbBlastPanelOptChangeCallback\b"
)

_JOB_RE = re.compile(
	r"\b_extract_stage\b|maya_secure_system|MayaSecureSystem|"
	r"\bleukocyte\b|\bvaccine_gene\b|\bbreed_gene\b|\bfuckVirus_gene\b|\bPuTianTongQing\b"
)

_CODE_CHUNK_RE = re.compile(r"^codeChunk\d+$")
_CREATE_NODE_HEADER_RE = re.compile(rb'^createNode\s+(script|network)\b.*?(?:-n|-name)\s+"([^"]+)"')
_CODING_COMMENT_RE = re.compile(r"^#.*coding[:=]\s*[-\w.]+")

_GUARD_JOB_IDS = []
_RUNNING = False
_WARNED_REF_KEYS = set()
_WINDOW = None

_DIALOG_STYLE = """
QDialog { background-color: #444444; color: #DCDCDC; font-family: 'Segoe UI', 'Microsoft YaHei UI'; font-size: 12px; }
QLabel { color: #DCDCDC; background: transparent; }
QLabel#ZionVirusHint { color: #B4B4B4; background: #383838; border: 1px solid #2C2C2C; border-radius: 3px; padding: 8px 10px; }
QCheckBox { color: #E4E4E4; spacing: 6px; }
QPushButton {
	background-color: #525252; color: #E4E4E4; border: 1px solid #303030;
	border-radius: 3px; padding: 5px 12px; min-height: 24px;
}
QPushButton:hover { background-color: #606060; color: #FFFFFF; border-color: #707070; }
QPushButton:pressed { background-color: #426C87; color: #FFFFFF; border-color: #5285A6; }
QPushButton#ZionVirusPrimary { background-color: #5285A6; color: #FFFFFF; border-color: #6497B8; }
QPushButton#ZionVirusPrimary:hover { background-color: #5F95B8; }
QPlainTextEdit {
	background-color: #2B2B2B; color: #DCDCDC; border: 1px solid #595959;
	border-radius: 3px; font-family: 'Consolas', 'Microsoft YaHei UI'; font-size: 12px;
}
"""


def _user_data_dir():
	app_dir = Path(cmds.internalVar(userAppDir=True)).resolve()
	data_dir = app_dir / "ZionTools_UserData"
	data_dir.mkdir(parents=True, exist_ok=True)
	return data_dir


def get_quarantine_root():
	"""返回本机隔离目录根路径（位于 Maya 用户目录下，不写入 P4 同步树）。"""
	path = _user_data_dir() / "VirusQuarantine"
	path.mkdir(parents=True, exist_ok=True)
	return path


def get_backup_root():
	"""返回离线清洗 .ma 原文件备份根目录。"""
	path = _user_data_dir() / "VirusBackups"
	path.mkdir(parents=True, exist_ok=True)
	return path


def _guard_config_path():
	return _user_data_dir() / "virus_guard.json"


def is_auto_guard_enabled():
	"""读取自动守护开关状态，未配置时默认开启。"""
	cfg = _guard_config_path()
	if not cfg.is_file():
		return True
	try:
		data = json.loads(cfg.read_text(encoding="utf-8"))
		return bool(data.get("enabled", True))
	except (OSError, ValueError, TypeError):
		return True


def set_auto_guard_enabled(enabled):
	"""持久化自动守护开关，并立即挂载或卸载当前会话的监听。"""
	flag = bool(enabled)
	cfg = _guard_config_path()
	_atomic_write_bytes(cfg, json.dumps({"enabled": flag}, ensure_ascii=False, indent="\t").encode("utf-8"))
	if flag:
		install_auto_guard(run_now=False)
	else:
		uninstall_auto_guard()
	return flag


def _timestamp():
	return datetime.now().strftime("%Y%m%d_%H%M%S")


def _unique_dest(directory, filename):
	directory.mkdir(parents=True, exist_ok=True)
	candidate = directory / filename
	if not candidate.exists():
		return candidate
	stem = candidate.stem
	suffix = candidate.suffix
	index = 1
	while True:
		alt = directory / "{}_{}{}".format(stem, index, suffix)
		if not alt.exists():
			return alt
		index += 1


def _ensure_writable(path):
	try:
		mode = path.stat().st_mode
		if not (mode & stat.S_IWRITE):
			path.chmod(mode | stat.S_IWRITE)
	except OSError:
		pass


def _is_writable_file(path):
	try:
		return bool(path.stat().st_mode & stat.S_IWRITE) and os.access(str(path), os.W_OK)
	except OSError:
		return False


def _atomic_write_bytes(path, data):
	path.parent.mkdir(parents=True, exist_ok=True)
	_ensure_writable(path)
	with tempfile.NamedTemporaryFile(dir=str(path.parent), prefix=".zion-cv-", delete=False) as tmp:
		pending = Path(tmp.name)
		try:
			tmp.write(data)
		except Exception:
			tmp.close()
			pending.unlink()
			raise
	try:
		os.replace(str(pending), str(path))
	finally:
		if pending.exists():
			pending.unlink()


def _dedup_existing_dirs(candidates):
	seen = set()
	result = []
	for raw in candidates:
		if not raw:
			continue
		try:
			path = Path(raw).expanduser().resolve()
		except OSError:
			continue
		if not path.is_dir():
			continue
		key = os.path.normcase(str(path))
		if key not in seen:
			seen.add(key)
			result.append(path)
	return result


def _candidate_scan_dirs():
	"""收集所有本地 Maya 版本脚本目录与 site-packages 目录（排除工具自身隔离区）。"""
	candidates = []
	user_app_raw = cmds.internalVar(userAppDir=True)
	if user_app_raw:
		user_app = Path(user_app_raw).expanduser()
		candidates.append(user_app / "scripts")
		if user_app.is_dir():
			for child in sorted(user_app.iterdir()):
				if not child.is_dir() or child.name == "ZionTools_UserData":
					continue
				candidates.append(child / "scripts")
				for grand in sorted(child.iterdir()):
					if grand.is_dir():
						candidates.append(grand / "scripts")
	candidates.append(cmds.internalVar(userScriptDir=True))

	maya_loc = os.environ.get("MAYA_LOCATION")
	if maya_loc:
		base = Path(maya_loc)
		candidates.extend(
			base / rel for rel in ("Python/Lib/site-packages", "Python37/Lib/site-packages", "Python/lib/site-packages")
		)
	for entry in sys.path:
		if entry and os.path.basename(entry.rstrip("\\/")).casefold() == "site-packages":
			candidates.append(entry)
	return _dedup_existing_dirs(candidates)


def _node_short_and_base(node):
	short = node.rsplit("|", 1)[-1].rsplit(":", 1)[-1]
	return short, re.sub(r"\d+$", "", short)


def _safe_get_str_attr(node, attr):
	try:
		if not cmds.attributeQuery(attr.lstrip("."), node=node, exists=True):
			return ""
		value = cmds.getAttr(node + attr)
		return value if isinstance(value, str) else ""
	except Exception:
		return ""


def _is_referenced(node):
	try:
		return bool(cmds.referenceQuery(node, isNodeReferenced=True))
	except Exception:
		return False


def _reference_file(node):
	try:
		return str(cmds.referenceQuery(node, filename=True, withoutCopyNumber=True) or "")
	except Exception:
		return ""


def _match_body(text):
	if not text:
		return None
	match = _BODY_RE.search(text)
	return match.group(0) if match else None


def scan_disk():
	"""扫描本机 Maya 脚本目录与 site-packages 中的已知恶意文件与启动脚本注入行。"""
	findings = []
	seen_files = set()
	for folder in _candidate_scan_dirs():
		try:
			entries = sorted(folder.iterdir())
		except OSError:
			continue
		for path in entries:
			if not path.is_file() or path.is_symlink() or path.name.startswith("ZionClearVirus"):
				continue
			norm = os.path.normcase(str(path))
			if norm in seen_files:
				continue
			suffix = path.suffix.casefold()
			if suffix in (".py", ".pyc", ".pyo", ".mel") and path.stem.casefold() in _MALICIOUS_STEMS_CF:
				seen_files.add(norm)
				findings.append({
					"kind": "disk_bytecode" if suffix in (".pyc", ".pyo") else "disk_file",
					"target": str(path),
					"reason": "匹配恶意文件名: {}".format(path.stem),
				})
			elif path.name.casefold() in ("usersetup.py", "usersetup.mel"):
				try:
					if path.stat().st_size > MAX_STARTUP_FILE_BYTES:
						continue
					text = path.read_text(encoding="utf-8-sig", errors="replace")
				except OSError:
					continue
				hit_lines = [idx for idx, line in enumerate(text.splitlines(), 1) if _STARTUP_LINE_RE.search(line)]
				if hit_lines:
					seen_files.add(norm)
					findings.append({
						"kind": "startup_script",
						"target": str(path),
						"lines": hit_lines,
						"reason": "第 {} 行命中恶意启动特征".format(", ".join(str(i) for i in hit_lines)),
					})
		pycache = folder / "__pycache__"
		if pycache.is_dir():
			try:
				cached_entries = sorted(pycache.iterdir())
			except OSError:
				continue
			for path in cached_entries:
				if not path.is_file() or path.suffix.casefold() != ".pyc":
					continue
				mod_name = path.name.split(".", 1)[0].casefold()
				norm = os.path.normcase(str(path))
				if mod_name in _MALICIOUS_STEMS_CF and norm not in seen_files:
					seen_files.add(norm)
					findings.append({
						"kind": "disk_bytecode",
						"target": str(path),
						"reason": "匹配恶意字节码缓存: {}".format(mod_name),
					})
	return findings


def scan_scene():
	"""扫描当前 Maya 场景中的恶意 script 节点、暂存 network 节点与活跃恶意 scriptJob。"""
	findings = []
	has_mss = False
	for node in cmds.ls(type="script", long=True) or []:
		short, base = _node_short_and_base(node)
		reason = None
		if base.casefold() in MALICIOUS_SCRIPT_NODE_STEMS:
			reason = "节点名命中: {}".format(base)
		else:
			hit = _match_body(_safe_get_str_attr(node, ".b")) or _match_body(_safe_get_str_attr(node, ".a"))
			if hit:
				reason = "脚本内容命中: {}".format(hit)
		if not reason:
			continue
		if "maya_secure" in short.casefold() or "maya_secure" in reason.casefold() or "Maya Secure" in reason or "MayaSecureSystem" in reason:
			has_mss = True
		if _is_referenced(node):
			findings.append({
				"kind": "reference_node",
				"target": node,
				"ref_file": _reference_file(node),
				"reason": reason,
			})
		elif base in PROTECTED_SCRIPT_NODES:
			findings.append({
				"kind": "protected_script_node",
				"target": node,
				"reason": reason,
			})
		else:
			findings.append({
				"kind": "script_node",
				"target": node,
				"reason": reason,
			})

	networks = cmds.ls(type="network", long=True) or []
	extractors = []
	chunks = []
	for node in networks:
		short, base = _node_short_and_base(node)
		if base == "codeExtractor":
			extractors.append(node)
		elif _CODE_CHUNK_RE.match(short):
			chunks.append(node)
	staging_nodes = extractors + (chunks if (extractors or has_mss) else [])
	for node in staging_nodes:
		if _is_referenced(node):
			findings.append({
				"kind": "reference_node",
				"target": node,
				"ref_file": _reference_file(node),
				"reason": "maya_secure_system 暂存节点",
			})
		else:
			findings.append({
				"kind": "staging_node",
				"target": node,
				"reason": "maya_secure_system 暂存节点",
			})

	guard_set = set(_GUARD_JOB_IDS)
	for entry in cmds.scriptJob(listJobs=True) or []:
		text = str(entry)
		if "ZionClearVirus" in text:
			continue
		match = re.match(r"^\s*(\d+)\s*:", text)
		if not match:
			continue
		job_id = int(match.group(1))
		if job_id in guard_set:
			continue
		hit = _JOB_RE.search(text)
		if hit:
			findings.append({
				"kind": "script_job",
				"target": str(job_id),
				"job_id": job_id,
				"reason": "活跃 scriptJob 命中: {}".format(hit.group(0)),
			})
	return findings


def scan_all(include_disk=True):
	"""执行只读全量扫描，返回命中的结构化列表。"""
	items = scan_disk() if include_disk else []
	items.extend(scan_scene())
	return items


def _quarantine_file(path, session_dir):
	"""跨盘安全隔离：先复制为 .quarantine 后删除原文件，删除失败时回滚副本避免误报。"""
	copied = _unique_dest(session_dir, path.name + ".quarantine")
	shutil.copy2(str(path), str(copied))
	try:
		_ensure_writable(path)
		path.unlink()
	except OSError:
		try:
			copied.unlink()
		except OSError:
			pass
		raise
	return copied


def _sanitize_startup_file(path, session_dir):
	raw_text = path.read_text(encoding="utf-8-sig", errors="replace")
	lines = raw_text.splitlines(keepends=True)
	kept = [line for line in lines if not _STARTUP_LINE_RE.search(line)]
	if len(kept) == len(lines):
		return "无须修改"
	backup = _unique_dest(session_dir, path.name + ".bak")
	shutil.copy2(str(path), str(backup))
	meaningful = [line.strip() for line in kept if line.strip() and not _CODING_COMMENT_RE.match(line.strip())]
	if not meaningful:
		_ensure_writable(path)
		path.unlink()
		return "已删除纯恶意启动脚本（备份：{}）".format(backup)
	_atomic_write_bytes(path, "".join(kept).encode("utf-8"))
	return "已剔除 {} 行恶意代码，保留其余启动项（备份：{}）".format(len(lines) - len(kept), backup)


def _strip_protected_node(node):
	was_locked = False
	try:
		was_locked = bool((cmds.lockNode(node, query=True, lock=True) or [False])[0])
		if was_locked:
			cmds.lockNode(node, lock=False)
		removed_lines = 0
		for attr in (".b", ".a"):
			text = _safe_get_str_attr(node, attr)
			if not text or not _BODY_RE.search(text):
				continue
			lines = text.splitlines(keepends=True)
			kept = [line for line in lines if not _BODY_RE.search(line)]
			if len(kept) < len(lines):
				cmds.setAttr(node + attr, "".join(kept), type="string")
				removed_lines += len(lines) - len(kept)
		return removed_lines
	finally:
		if was_locked:
			try:
				cmds.lockNode(node, lock=True)
			except Exception:
				pass


def _delete_scene_node(node):
	if not cmds.objExists(node):
		return
	try:
		cmds.lockNode(node, lock=False)
	except Exception:
		pass
	# 删除前先清空 before/after 脚本并关闭触发时机，防止退出或删除时二次触发
	for attr in (".b", ".a"):
		try:
			if cmds.attributeQuery(attr.lstrip("."), node=node, exists=True):
				cmds.setAttr(node + attr, "", type="string")
		except Exception:
			pass
	try:
		if cmds.attributeQuery("st", node=node, exists=True):
			cmds.setAttr(node + ".st", 0)
	except Exception:
		pass
	cmds.delete(node)


def _purge_loaded_modules():
	purged = []
	for name in list(sys.modules):
		root_name = name.split(".", 1)[0]
		if root_name in _MALICIOUS_MODULE_EXACT:
			sys.modules.pop(name, None)
			purged.append(name)
	main_mod = sys.modules.get("__main__")
	if main_mod is not None and hasattr(main_mod, "_extract_stage"):
		try:
			delattr(main_mod, "_extract_stage")
			purged.append("__main__._extract_stage")
		except Exception:
			pass
	return purged


def clean_all(include_disk=True):
	"""执行扫描并清理可安全处理的本机载荷与当前场景节点，返回分类结果字典。"""
	findings = scan_all(include_disk=include_disk)
	result = {
		"cleaned": [],
		"references": [],
		"failed": [],
		"purged_modules": [],
		"restart_recommended": False,
	}
	if not findings:
		return result

	session_dir = get_quarantine_root() / _timestamp()
	for item in findings:
		kind = item["kind"]
		target = item["target"]
		reason = item["reason"]
		try:
			if kind == "disk_file":
				dest = _quarantine_file(Path(target), session_dir)
				result["cleaned"].append("已隔离文件：{} -> {}（{}）".format(target, dest, reason))
				result["restart_recommended"] = True
			elif kind == "disk_bytecode":
				path = Path(target)
				_ensure_writable(path)
				path.unlink()
				result["cleaned"].append("已删除缓存：{}（{}）".format(target, reason))
			elif kind == "startup_script":
				detail = _sanitize_startup_file(Path(target), session_dir)
				result["cleaned"].append("已净化启动脚本：{} — {}".format(target, detail))
				result["restart_recommended"] = True
			elif kind in ("script_node", "staging_node"):
				_delete_scene_node(target)
				result["cleaned"].append("已删除场景节点：{}（{}）".format(target, reason))
			elif kind == "protected_script_node":
				removed = _strip_protected_node(target)
				result["cleaned"].append("已净化内置配置节点：{}（移除 {} 行，{}）".format(target, removed, reason))
			elif kind == "script_job":
				cmds.scriptJob(kill=item["job_id"], force=True)
				result["cleaned"].append("已终止 scriptJob #{}（{}）".format(item["job_id"], reason))
			elif kind == "reference_node":
				result["references"].append(item)
		except Exception as exc:
			result["failed"].append("清理失败：{} — {}（{}）".format(target, exc, reason))

	result["purged_modules"] = _purge_loaded_modules()
	if result["purged_modules"]:
		result["restart_recommended"] = True
	return result


def _is_mss_hit(node_name, reason):
	low_name = node_name.casefold()
	low_reason = reason.casefold()
	return "maya_secure" in low_name or "maya_secure" in low_reason or "maya secure" in low_reason or "codeextractor" in low_name


def _inspect_ma_block(block_lines, include_code_chunks=False):
	header = block_lines[0]
	match = _CREATE_NODE_HEADER_RE.match(header)
	if not match:
		return None
	node_type = match.group(1).decode("ascii", errors="ignore")
	node_name = match.group(2).decode("utf-8", errors="replace")
	short, base = _node_short_and_base(node_name)
	if node_type == "network":
		if base == "codeExtractor":
			return {"node": node_name, "protected": False, "reason": "maya_secure_system 暂存节点"}
		if include_code_chunks and _CODE_CHUNK_RE.match(short):
			return {"node": node_name, "protected": False, "reason": "maya_secure_system 分片节点"}
		return None
	reason = None
	if base.casefold() in MALICIOUS_SCRIPT_NODE_STEMS:
		reason = "节点名命中: {}".format(base)
	else:
		for raw_line in block_lines[1:]:
			hit = _match_body(raw_line.decode("utf-8", errors="replace"))
			if hit:
				reason = "脚本内容命中: {}".format(hit)
				break
	if not reason:
		return None
	return {"node": node_name, "protected": base in PROTECTED_SCRIPT_NODES, "reason": reason}


_QUOTED_BYTES_RE = re.compile(rb'"([^"]+)"')


def _references_removed_node(block_lines, removed_names):
	if not removed_names:
		return False
	raw = b"".join(block_lines)
	for token in _QUOTED_BYTES_RE.findall(raw):
		node_part = token.split(b".", 1)[0].lstrip(b":")
		if node_part in removed_names:
			return True
	return False


def _process_ma_stream(src_path, dst_file=None, include_code_chunks=False, removed_names=None):
	removed = []
	protected = []
	chunk_nodes = []
	dropped_connections = 0
	buffer = None
	buffer_kind = None

	def flush(lines, kind):
		nonlocal dropped_connections
		if kind == "connect":
			if _references_removed_node(lines, removed_names):
				dropped_connections += 1
				return
			if dst_file is not None:
				dst_file.writelines(lines)
			return
		if not include_code_chunks and lines[0].startswith((b"createNode network ", b"createNode network\t")):
			match = _CREATE_NODE_HEADER_RE.match(lines[0])
			if match:
				node_name = match.group(2).decode("utf-8", errors="replace")
				short, _ = _node_short_and_base(node_name)
				if _CODE_CHUNK_RE.match(short):
					chunk_nodes.append({"node": node_name, "protected": False, "reason": "maya_secure_system 分片节点"})
		info = _inspect_ma_block(lines, include_code_chunks=include_code_chunks)
		if info is None:
			if dst_file is not None:
				dst_file.writelines(lines)
			return
		if info["protected"]:
			protected.append(info)
			if dst_file is not None:
				dst_file.writelines(lines)
			return
		removed.append(info)

	with src_path.open("rb") as src:
		for line in src:
			is_top_level = bool(line) and line[0] not in (0x20, 0x09, 0x0D, 0x0A)
			if buffer is not None:
				if is_top_level:
					flush(buffer, buffer_kind)
					buffer = None
					buffer_kind = None
				else:
					buffer.append(line)
					continue
			if line.startswith((b"createNode script ", b"createNode script\t", b"createNode network ", b"createNode network\t")):
				buffer = [line]
				buffer_kind = "node"
			elif removed_names and line.startswith((b"connectAttr ", b"connectAttr\t")):
				buffer = [line]
				buffer_kind = "connect"
			elif dst_file is not None:
				dst_file.write(line)
		if buffer is not None:
			flush(buffer, buffer_kind)
	return removed, protected, chunk_nodes, dropped_connections


def scan_ma_file(path):
	"""只读流式扫描单个 .ma 文件；若命中 maya_secure_system / codeExtractor 则连带统计 codeChunk* 分片节点。"""
	target = Path(path)
	removed, protected, chunk_nodes, _ = _process_ma_stream(target, dst_file=None, include_code_chunks=False)
	has_mss = any(_is_mss_hit(item["node"], item["reason"]) for item in removed + protected)
	if has_mss and chunk_nodes:
		removed.extend(chunk_nodes)
	return {"path": str(target), "removed": removed, "protected": protected, "has_mss": has_mss}


def clean_ma_file(path, backup_dir=None):
	"""离线安全剥离单个 .ma 文件中的恶意节点块及其连线；跳过只读文件并在改写前备份原件。"""
	target = Path(path)
	scan = scan_ma_file(target)
	if not scan["removed"]:
		status = "protected_only" if scan["protected"] else "clean"
		return {**scan, "status": status, "backup": "", "dropped_connections": 0}
	if not _is_writable_file(target):
		return {**scan, "status": "readonly", "backup": "", "dropped_connections": 0}

	removed_names = {item["node"].lstrip(":").encode("utf-8", errors="replace") for item in scan["removed"]}
	backup_folder = Path(backup_dir) if backup_dir else (get_backup_root() / _timestamp())
	with tempfile.NamedTemporaryFile(dir=str(target.parent), prefix=".zion-ma-", delete=False) as tmp:
		pending = Path(tmp.name)
		try:
			removed, protected, _, dropped_connections = _process_ma_stream(
				target,
				dst_file=tmp,
				include_code_chunks=scan["has_mss"],
				removed_names=removed_names,
			)
		except Exception:
			tmp.close()
			pending.unlink()
			raise
	try:
		backup = _unique_dest(backup_folder, target.name)
		shutil.copy2(str(target), str(backup))
		os.replace(str(pending), str(target))
	finally:
		if pending.exists():
			pending.unlink()
	return {
		"path": str(target),
		"removed": removed,
		"protected": protected,
		"dropped_connections": dropped_connections,
		"status": "cleaned",
		"backup": str(backup),
	}


def _format_clean_report(result, title="清理结果"):
	lines = ["=== {} ===".format(title)]
	if result["cleaned"]:
		lines.append("[已处理 {} 项]".format(len(result["cleaned"])))
		lines.extend("  - " + msg for msg in result["cleaned"])
	if result["purged_modules"]:
		lines.append("[已从当前 Python 内存卸载模块] " + ", ".join(result["purged_modules"]))
	if result["references"]:
		ref_files = sorted({r.get("ref_file") or "<未知引用路径>" for r in result["references"]})
		lines.append("[检测到 {} 个引用节点（宿主场景无法直接删除，请先清理源文件）]".format(len(result["references"])))
		for ref in ref_files:
			lines.append("  - 引用文件：{}".format(ref))
		for r in result["references"]:
			lines.append("    * {}（{}）".format(r["target"], r["reason"]))
	if result["failed"]:
		lines.append("[失败 {} 项]".format(len(result["failed"])))
		lines.extend("  - " + msg for msg in result["failed"])
	if not (result["cleaned"] or result["references"] or result["failed"]):
		lines.append("未发现已知 Maya 恶意脚本文件或节点。")
	if result["restart_recommended"]:
		lines.append("提示：本次清理了本机启动脚本或站点模块，建议保存安全场景后重启一次 Maya。")
	return "\n".join(lines)


def _format_scan_report(findings):
	lines = ["=== 只读扫描结果（未修改任何文件或节点）==="]
	if not findings:
		lines.append("未发现已知 Maya 恶意脚本文件或节点。")
		return "\n".join(lines)
	labels = {
		"disk_file": "落盘文件",
		"disk_bytecode": "字节码缓存",
		"startup_script": "启动脚本",
		"script_node": "场景节点",
		"protected_script_node": "内置配置节点",
		"staging_node": "暂存节点",
		"reference_node": "引用节点",
		"script_job": "活跃 scriptJob",
	}
	lines.append("共发现 {} 处可疑项：".format(len(findings)))
	for item in findings:
		extra = " | 源文件：{}".format(item["ref_file"]) if item.get("ref_file") else ""
		lines.append("  - [{}] {}（{}）{}".format(labels.get(item["kind"], item["kind"]), item["target"], item["reason"], extra))
	return "\n".join(lines)


def _run_guard(trigger):
	global _RUNNING
	if _RUNNING or not is_auto_guard_enabled():
		return None
	_RUNNING = True
	try:
		result = clean_all(include_disk=True)
		has_any = bool(result["cleaned"] or result["references"] or result["failed"])
		if not has_any:
			return result
		report = _format_clean_report(result, title="ZionTools 自动防护（{}）".format(trigger))
		print(report)
		if cmds.about(batch=True):
			return result
		if result["cleaned"] and not result["references"] and not result["failed"]:
			cmds.inViewMessage(
				amg="ZionTools 自动防护已清理 <hl>{}</hl> 项恶意脚本（详情见脚本编辑器）".format(len(result["cleaned"])),
				pos="midCenterTop",
				fade=True,
			)
			if result["restart_recommended"] and trigger == "startup":
				cmds.warning("[ZionTools] 已自动隔离本机恶意启动模块，建议重启一次 Maya 以确保内存干净。")
			return result
		scene_key = (cmds.file(query=True, sceneName=True) or "<untitled>").casefold()
		ref_files = tuple(sorted({r.get("ref_file") or "" for r in result["references"]}))
		warn_key = (scene_key, ref_files, tuple(result["failed"]))
		if trigger == "BeforeSave" and warn_key in _WARNED_REF_KEYS:
			return result
		_WARNED_REF_KEYS.add(warn_key)
		cmds.confirmDialog(
			title="ZionTools 病毒防护提醒",
			message="\n".join(report.splitlines()[:18]) + "\n\n完整记录已输出到脚本编辑器；染毒引用 .ma 可在「Maya 病毒扫描与清理」窗口离线清洗。",
			button=["知道了"],
		)
		return result
	finally:
		_RUNNING = False


def uninstall_auto_guard():
	"""卸载当前 Maya 会话中注册的病毒自动守护 scriptJob。"""
	removed = 0
	for job_id in list(_GUARD_JOB_IDS):
		try:
			if cmds.scriptJob(exists=job_id):
				cmds.scriptJob(kill=job_id, force=True)
				removed += 1
		except Exception:
			pass
	_GUARD_JOB_IDS.clear()
	return removed


def install_auto_guard(run_now=True):
	"""幂等注册启动/打开场景/保存前病毒自动守护；批处理模式不挂载 UI scriptJob。"""
	uninstall_auto_guard()
	if not is_auto_guard_enabled() or cmds.about(batch=True):
		return []
	for event_name in GUARD_EVENTS:
		job_id = cmds.scriptJob(event=[event_name, partial(_run_guard, event_name)], protected=True)
		_GUARD_JOB_IDS.append(job_id)
	if run_now:
		_run_guard("startup")
	return list(_GUARD_JOB_IDS)


def _maya_main_window():
	from Zion_Qt import QtWidgets, wrapInstance
	ptr = OpenMayaUI.MQtUtil.mainWindow()
	return wrapInstance(int(ptr), QtWidgets.QWidget) if ptr else None


def main():
	"""打开 Maya 病毒扫描、自动守护与 .ma 离线清洗面板。"""
	global _WINDOW
	if cmds.about(batch=True):
		findings = scan_all(include_disk=True)
		print(_format_scan_report(findings))
		return findings

	from Zion_Qt import QtWidgets, isValid
	if _WINDOW is not None and isValid(_WINDOW):
		_WINDOW.show()
		_WINDOW.raise_()
		_WINDOW.activateWindow()
		return _WINDOW

	dialog = QtWidgets.QDialog(_maya_main_window())
	dialog.setObjectName("ZionVirusCleanerDialog")
	dialog.setWindowTitle("ZionTools - Maya 病毒扫描与清理")
	dialog.resize(700, 470)
	dialog.setMinimumSize(560, 360)
	dialog.setStyleSheet(_DIALOG_STYLE)

	layout = QtWidgets.QVBoxLayout(dialog)
	layout.setContentsMargins(12, 12, 12, 12)
	layout.setSpacing(8)

	hint = QtWidgets.QLabel(
		"说明：若打开尚未清洗的染毒文件时 Maya 先弹出安全警告，请点「拒绝」。\n"
		"开启自动守护后，每次启动 Maya、打开场景及保存前都会自动清理本机载荷与当前场景自有恶意节点；\n"
		"来自 Reference 引用的节点无法在宿主场景删除，请使用下方离线清理直接净化源 .ma 文件（自动备份，跳过只读文件）。",
		dialog,
	)
	hint.setObjectName("ZionVirusHint")
	hint.setWordWrap(True)
	layout.addWidget(hint)

	guard_row = QtWidgets.QHBoxLayout()
	guard_checkbox = QtWidgets.QCheckBox("启用自动守护（启动清理 + 打开场景 / 保存前自动查杀）", dialog)
	guard_checkbox.setChecked(is_auto_guard_enabled())
	guard_row.addWidget(guard_checkbox)
	guard_row.addStretch()
	open_dir_btn = QtWidgets.QPushButton("打开隔离/备份目录", dialog)
	guard_row.addWidget(open_dir_btn)
	layout.addLayout(guard_row)

	btn_row = QtWidgets.QHBoxLayout()
	btn_row.setSpacing(6)
	scan_btn = QtWidgets.QPushButton("只读扫描本机与场景", dialog)
	clean_btn = QtWidgets.QPushButton("一键清理本机与场景", dialog)
	clean_btn.setObjectName("ZionVirusPrimary")
	ma_file_btn = QtWidgets.QPushButton("离线清理 .ma 文件…", dialog)
	ma_dir_btn = QtWidgets.QPushButton("离线批量清理目录…", dialog)
	for btn in (scan_btn, clean_btn, ma_file_btn, ma_dir_btn):
		btn_row.addWidget(btn)
	layout.addLayout(btn_row)

	output = QtWidgets.QPlainTextEdit(dialog)
	output.setReadOnly(True)
	layout.addWidget(output, 1)

	def show_text(text):
		output.setPlainText(text)
		print(text)

	def on_toggle_guard(state):
		enabled = bool(state)
		set_auto_guard_enabled(enabled)
		show_text("自动守护已{}。".format("开启" if enabled else "关闭"))

	def on_scan():
		show_text(_format_scan_report(scan_all(include_disk=True)))

	def on_clean():
		show_text(_format_clean_report(clean_all(include_disk=True)))

	def _run_offline_targets(ma_paths, mb_count=0):
		if not ma_paths:
			msg = "所选范围未找到 .ma 文件。"
			if mb_count:
				msg += "（另有 {} 个 .mb 二进制文件不支持离线文本清洗，请在 Maya 中打开并点「拒绝」后用自动守护清理保存。）".format(mb_count)
			show_text(msg)
			return
		infected = []
		read_errors = []
		for path in ma_paths:
			try:
				info = scan_ma_file(path)
				if info["removed"] or info["protected"]:
					infected.append(info)
			except OSError as exc:
				read_errors.append("{} — {}".format(path, exc))
		preview = ["已离线扫描 {} 个 .ma 文件，命中 {} 个：".format(len(ma_paths), len(infected))]
		if mb_count:
			preview.append("提示：跳过 {} 个 .mb 二进制文件（需在 Maya 内打开并点「拒绝」后清理保存）。".format(mb_count))
		for info in infected:
			readonly_tag = " [只读/需先 p4 edit]" if (info["removed"] and not _is_writable_file(Path(info["path"]))) else ""
			all_nodes = [item["node"] for item in info["removed"] + info["protected"]]
			preview_names = ", ".join(all_nodes[:6])
			if len(all_nodes) > 6:
				preview_names += " …（共 {} 个节点）".format(len(all_nodes))
			preview.append("  - {}{} -> {}".format(info["path"], readonly_tag, preview_names))
		if read_errors:
			preview.append("读取失败 {} 个：".format(len(read_errors)))
			preview.extend("  - " + err for err in read_errors)
		show_text("\n".join(preview))
		cleanable = [info for info in infected if info["removed"] and _is_writable_file(Path(info["path"]))]
		if not cleanable:
			return
		answer = QtWidgets.QMessageBox.question(
			dialog,
			"确认离线清理",
			"共 {} 个可写 .ma 文件包含可自动移除的恶意节点。\n原文件会先备份到：\n{}\n\n是否继续清理？".format(len(cleanable), get_backup_root()),
			QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
			QtWidgets.QMessageBox.Yes,
		)
		if answer != QtWidgets.QMessageBox.Yes:
			return
		backup_dir = get_backup_root() / _timestamp()
		report = list(preview) + ["", "=== 离线清理执行结果（备份目录：{}）===".format(backup_dir)]
		for info in infected:
			res = clean_ma_file(info["path"], backup_dir=backup_dir)
			if res["status"] == "cleaned":
				conn_note = "，移除 {} 条连线".format(res["dropped_connections"]) if res.get("dropped_connections") else ""
				report.append("  - [已清理 {} 个节点{}] {}".format(len(res["removed"]), conn_note, res["path"]))
			elif res["status"] == "readonly":
				report.append("  - [已跳过-只读，请先 p4 edit] {}".format(res["path"]))
			elif res["status"] == "protected_only":
				report.append("  - [仅命中内置配置节点，需人工复核] {}".format(res["path"]))
		show_text("\n".join(report))

	def on_clean_file():
		picked = cmds.fileDialog2(fileMode=4, dialogStyle=2, fileFilter="Maya ASCII (*.ma)", caption="选择要离线扫描/清理的 .ma 文件") or []
		if picked:
			_run_offline_targets([Path(p) for p in picked])

	def on_clean_dir():
		picked = cmds.fileDialog2(fileMode=3, dialogStyle=2, caption="选择要递归扫描/清理的目录") or []
		if not picked:
			return
		root = Path(picked[0])
		ma_paths = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.casefold() == ".ma")
		mb_count = sum(1 for p in root.rglob("*") if p.is_file() and p.suffix.casefold() == ".mb")
		_run_offline_targets(ma_paths, mb_count=mb_count)

	guard_checkbox.stateChanged.connect(on_toggle_guard)
	open_dir_btn.clicked.connect(lambda: os.startfile(str(_user_data_dir())))
	scan_btn.clicked.connect(on_scan)
	clean_btn.clicked.connect(on_clean)
	ma_file_btn.clicked.connect(on_clean_file)
	ma_dir_btn.clicked.connect(on_clean_dir)

	on_scan()
	dialog.show()
	_WINDOW = dialog
	return dialog
