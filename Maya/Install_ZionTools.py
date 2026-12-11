# -*- coding: utf-8 -*-
"""Windows Maya Py3 视口拖拽与命令行通用安装入口。

兼容原一键安装包的拖拽使用方式：
- 检查 Windows + Python 3.7+（Maya 2022 及以上）。
- 若同目录附带 LegacyHH_Offline/LegacyHH.zip 且用户目录尚未安装 LegacyHH，
  则首次安全解压到 Documents/maya/ZionTools_UserData/LegacyHH（不覆盖已有旧库）。
- 调用同目录 InstallZionTools.bat /nopause 写入 ZionTools.mod 与安全模式配置。
"""
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import zipfile


def _win_long_path(path):
	"""规避第三方 LegacyHH 嵌套目录触发 Windows 260 字符路径上限。"""
	text = os.path.abspath(str(path))
	if os.name == "nt" and not text.startswith("\\\\?\\"):
		return "\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text
	return text


def _get_documents_dir():
	if os.name == "nt":
		import ctypes
		from ctypes import wintypes

		buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
		# CSIDL_PERSONAL = 5（当前用户“文档”目录）
		if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
			return Path(buf.value)
	return Path.home() / "Documents"


def _safe_rel_path(raw_name):
	normalized = raw_name.replace("\\", "/")
	parts = [part for part in PurePosixPath(normalized).parts if part not in ("", ".")]
	if not parts or any(part == ".." or ":" in part for part in parts):
		raise ValueError("压缩包包含非法路径：{}".format(raw_name))
	if parts[0].lower() == "legacyhh":
		parts = parts[1:]
	return Path(*parts) if parts else None


def _extract_legacy_zip_if_absent(installer_dir, user_data_dir):
	"""仅在附带离线 LegacyHH.zip 且用户目录尚无旧库时解压，避免覆盖个人收藏与热键。"""
	target_dir = user_data_dir / "LegacyHH"
	if (target_dir / "files" / "deploy" / "database.db").is_file():
		return False

	candidates = [installer_dir / "LegacyHH_Offline" / "LegacyHH.zip"]
	candidates.extend(sorted(installer_dir.glob("ZionDCCTools-Maya-LegacyHH-*.zip")))
	legacy_zip = next((path for path in candidates if path.is_file()), None)
	if legacy_zip is None:
		return False

	staging_dir = user_data_dir / "LegacyHH.staging"
	if os.path.exists(_win_long_path(staging_dir)):
		shutil.rmtree(_win_long_path(staging_dir))
	os.makedirs(_win_long_path(staging_dir), exist_ok=True)
	try:
		with zipfile.ZipFile(str(legacy_zip), "r") as archive:
			for info in archive.infolist():
				rel = _safe_rel_path(info.filename)
				if rel is None:
					continue
				dest = _win_long_path(staging_dir / rel)
				if info.is_dir():
					os.makedirs(dest, exist_ok=True)
					continue
				os.makedirs(os.path.dirname(dest), exist_ok=True)
				with archive.open(info, "r") as src, open(dest, "wb") as dst:
					shutil.copyfileobj(src, dst, length=1024 * 1024)
		if os.path.exists(_win_long_path(target_dir)):
			shutil.rmtree(_win_long_path(target_dir))
		os.replace(_win_long_path(staging_dir), _win_long_path(target_dir))
		return True
	finally:
		if os.path.exists(_win_long_path(staging_dir)):
			shutil.rmtree(_win_long_path(staging_dir), ignore_errors=True)


def install():
	"""执行 ZionTools 模块注册及可选离线 LegacyHH 首次释放。"""
	if sys.platform != "win32" or sys.version_info < (3, 7):
		raise RuntimeError("此安装包仅支持 Windows Maya 2022 及更新版本的 Python 3 环境。")

	installer_dir = Path(__file__).resolve().parent
	bat_path = installer_dir / "InstallZionTools.bat"
	if not bat_path.is_file():
		raise RuntimeError("安装包不完整，缺少 InstallZionTools.bat。")

	user_data_dir = _get_documents_dir() / "maya" / "ZionTools_UserData"
	user_data_dir.mkdir(parents=True, exist_ok=True)
	legacy_extracted = _extract_legacy_zip_if_absent(installer_dir, user_data_dir)

	creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
	result = subprocess.run(
		["cmd.exe", "/c", str(bat_path), "/nopause"],
		cwd=str(installer_dir),
		capture_output=True,
		text=True,
		creationflags=creation_flags,
	)
	if result.returncode != 0:
		detail = (result.stderr or result.stdout or "").strip()
		raise RuntimeError("注册 ZionTools.mod 失败（exit {}）：{}".format(result.returncode, detail))

	return {
		"module_root": str(installer_dir / "ZionTools"),
		"legacy_extracted": legacy_extracted,
		"output": (result.stdout or "").strip(),
	}


def onMayaDroppedPythonFile(*_):
	"""Maya 视口拖入 .py 时自动调用的标准入口。"""
	from maya import cmds

	try:
		summary = install()
	except Exception as exc:
		message = "[ZionTools] 安装未完成：{}".format(exc)
		cmds.warning(message)
		if not cmds.about(batch=True):
			cmds.confirmDialog(title="ZionTools 安装未完成", message=message, button=["确定"])
		raise

	lines = ["ZionTools 安装完成。", "模块路径：{}".format(summary["module_root"])]
	if summary["legacy_extracted"]:
		lines.append("已释放离线 LegacyHH 旧库并完成默认挂接。")
	lines.append("请保存当前场景并重启 Maya，在顶部打开「ZionTools」菜单。")
	text = "\n".join(lines)
	print(text)
	if not cmds.about(batch=True):
		cmds.confirmDialog(title="ZionTools 安装完成", message=text, button=["确定"])
	return summary


if __name__ == "__main__":
	if "maya" in sys.modules:
		onMayaDroppedPythonFile()
	else:
		info = install()
		print(info["output"])
		if info["legacy_extracted"]:
			print("LegacyHH extracted to user data directory.")
