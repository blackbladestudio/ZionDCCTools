<#
.SYNOPSIS
打包 ZionDCCTools 的 Maya Release 产物、SHA-256 校验文件与 release.json。

.DESCRIPTION
始终输出轻量的 ZionDCCTools-Maya-<Version>-win64.zip（不含 LegacyHH 与 Python 缓存）。
传入 -LegacySource（支持 LegacyHH 目录、LegacyHH.zip 或旧版整合 ZIP）时，
额外输出 ZionDCCTools-Maya-LegacyHH-<LegacyVersion>-win64.zip，并自动剔除本机 MGTools 授权文件。
#>
param(
	[string]$Version,
	[string]$LegacySource,
	[string]$LegacyVersion = "1.0.1",
	[switch]$KeepFullLegacy,
	[string]$OutputDir
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (-not $Version) {
	$versionFile = Join-Path $repoRoot "VERSION"
	$Version = (Get-Content -LiteralPath $versionFile -Raw -Encoding UTF8).Trim()
}
if ($Version -notmatch "^\d+\.\d+\.\d+$") {
	throw "Version 必须符合 SemVer 格式（X.Y.Z），当前为：$Version"
}
if ($LegacySource -and $LegacyVersion -notmatch "^\d+\.\d+\.\d+$") {
	throw "LegacyVersion 必须符合 SemVer 格式（X.Y.Z），当前为：$LegacyVersion"
}
if (-not $OutputDir) {
	$OutputDir = Join-Path $repoRoot "dist"
}
New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
	throw "打包脚本需要 Python 3（用于稳定处理 LegacyHH 深层长路径与 ZIP 统一正斜杠）。"
}

$gitCommit = ""
$gitCmd = Get-Command git -ErrorAction SilentlyContinue
if ($gitCmd -and (Test-Path (Join-Path $repoRoot ".git"))) {
	$rev = & $gitCmd.Source -C $repoRoot rev-parse HEAD 2>$null
	if ($LASTEXITCODE -eq 0 -and $rev) {
		$gitCommit = $rev.Trim()
	}
}

$pyHelper = @'
import hashlib
import collections
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import sys
import tempfile
import zipfile

# 必须剥离的本机授权/机器码记录文件（保留 certifi/cacert.pem 等正常运行依赖）
BLOCKED_LEGACY_SUFFIXES = (".mgreg",)
BLOCKED_LEGACY_PATHS = (
	"mgtools_licensedata/",
	"mgtools_serverdata/mg_licenceconnector.txt",
)
# 仅面向 Windows x64 Maya 2022+ (Python 3)，剔除非 Windows 平台目录与原生二进制
NON_WINDOWS_DIRS = frozenset(("linux", "linux64", "mac", "macos", "osx", "darwin", "win32"))
NON_WINDOWS_EXTS = (".so", ".dylib", ".bundle", ".jnilib")
PRE_2022_DIR_RE = re.compile(
	r"^legacyhh/(?:"
	r"presets/mslivelink/dhi/plugins/windows/20(?:1\d|20)/"
	r"|files/mgear4-master/release/platforms/20(?:1\d|20)/"
	r"|files/shapes/modules/[^/]+/plug-ins/win64/20(?:1\d|20)/"
	r"|plug-ins/20(?:1\d|20)/"
	r")"
)
MGTOOLS_OLD_PLUGIN_RE = re.compile(
	r"^legacyhh/files/mgtools_[^/]+/mgtools/plug-ins/.*(?:8\.5|200[89]|201\d|2020|x32)",
)
OBSOLETE_PREFIXES = (
	("duplicate_as5797", "legacyhh/scripts/advancedskeleton5.797/"),
	("duplicate_as5797", "legacyhh/tools/advancedskeleton5.797.mel"),
	("pre2022_ngskintools_v1", "legacyhh/scripts/ngskintools/"),
	("pre2022_ngskintools_v1", "legacyhh/tools/rigging/ngskintools-1-8-3.mel"),
	("pre2022_mgtools_icon2011", "legacyhh/files/mgtools_release_windows.v3.4.releasedate2021-05-23/mgtools/icon/2011/"),
	("unused_residual", "legacyhh/files/http_file_server/"),
	("unused_residual", "legacyhh/files/deploy/alibaba-puhuiti-medium.ttf"),
	("offline_docs", "legacyhh/files/mgear4-master/docs/"),
	("offline_docs", "legacyhh/presets/mslivelink/dhi/pose_wrangler/epic_pose_wrangler/docs/"),
	("offline_docs", "legacyhh/files/mgtools_release_windows.v3.4.releasedate2021-05-23/mgtools/help/en/"),
)
# 同步清理已移除旧版工具及原包自带缺失文件空入口，避免面板出现无效按钮
PRUNED_DB_UUIDS = (
	"9D667B1B-A559-440C-81BD-D1F64FA08BD6",  # AdvancedSkeleton5.797（保留 5.860）
	"DE5593A7-7D77-4034-B430-C6D9A7AFEEF7",  # ngskintools-1-8-3（仅支持 Maya 2017-2020）
	"E1ABAD82-AE82-4968-AF26-C17665C2CD54",  # MateHumans To BlendShape（原包无文件）
	"A261540B-B756-4D96-AE23-EAC876C1DE81",  # 魔方绑定（原包无文件）
)
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)


def win_long(path):
	text = os.path.abspath(str(path))
	if os.name == "nt" and not text.startswith("\\\\?\\"):
		return "\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text
	return text


def sha256_file(path):
	digest = hashlib.sha256()
	with open(path, "rb") as fp:
		for chunk in iter(lambda: fp.read(4 * 1024 * 1024), b""):
			digest.update(chunk)
	return digest.hexdigest()


def write_sha256_sidecar(asset_path):
	digest = sha256_file(asset_path)
	sidecar = Path(str(asset_path) + ".sha256")
	sidecar.write_text(f"{digest}  {Path(asset_path).name}\n", encoding="utf-8", newline="\n")
	return digest


def legacy_skip_reason(rel_posix, slim):
	# 第三方闭源插件（如 animBot / SHAPES）依赖 Python 3 .pyc 分发，因此绝不泛删全部 .pyc/.pyo。
	low = rel_posix.lower()
	if any(low.endswith(sfx) for sfx in BLOCKED_LEGACY_SUFFIXES):
		return "license_data"
	if any(marker in low for marker in BLOCKED_LEGACY_PATHS):
		return "license_data"
	if not slim:
		return None
	parts = PurePosixPath(low).parts
	if any(seg in NON_WINDOWS_DIRS for seg in parts[:-1]) or low.endswith(NON_WINDOWS_EXTS):
		return "non_windows"
	if PRE_2022_DIR_RE.match(low) or MGTOOLS_OLD_PLUGIN_RE.match(low):
		return "pre2022_binary"
	if low.startswith("legacyhh/files/animbot_") and low.endswith("27.pyc"):
		return "py27_bytecode"
	for reason, prefix in OBSOLETE_PREFIXES:
		if prefix.endswith("/"):
			if low.startswith(prefix):
				return reason
		elif low == prefix:
			return reason
	return None


def prune_legacy_database_bytes(raw_bytes):
	"""从 LegacyHH/files/deploy/database.db 剔除已瘦身旧版与缺失文件空条目并整理空间。"""
	fd, tmp_name = tempfile.mkstemp(prefix="zion-legacy-db-", suffix=".db")
	os.close(fd)
	try:
		Path(tmp_name).write_bytes(raw_bytes)
		con = sqlite3.connect(tmp_name)
		try:
			placeholders = ",".join("?" for _ in PRUNED_DB_UUIDS)
			cur = con.execute(f"DELETE FROM PlugIn_Info WHERE UPPER(uuid) IN ({placeholders})", PRUNED_DB_UUIDS)
			removed_plugins = cur.rowcount
			con.execute(f"DELETE FROM Hotkey_Info WHERE UPPER(uuid) IN ({placeholders})", PRUNED_DB_UUIDS)
			con.commit()
			con.execute("VACUUM")
		finally:
			con.close()
		return Path(tmp_name).read_bytes(), removed_plugins
	finally:
		if os.path.exists(tmp_name):
			os.unlink(tmp_name)


def write_zip_file(zf, src_path, arc_name):
	# Windows cmd.exe 在中文代码页下遇到 LF 换行批处理会偏移错乱，打包时强制转为 CRLF。
	if arc_name.lower().endswith((".bat", ".cmd")):
		raw = Path(src_path).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
		info = zipfile.ZipInfo(arc_name, date_time=FIXED_ZIP_TIME)
		info.compress_type = zipfile.ZIP_DEFLATED
		zf.writestr(info, raw)
		return
	zf.write(src_path, arc_name)


def build_core_zip(repo_root, version, out_dir):
	maya_dir = repo_root / "Maya"
	zip_name = f"ZionDCCTools-Maya-{version}-win64.zip"
	zip_path = out_dir / zip_name
	root_files = [
		(maya_dir / "InstallZionTools.bat", "InstallZionTools.bat"),
		(maya_dir / "UninstallZionTools.bat", "UninstallZionTools.bat"),
		(maya_dir / "Install_ZionTools.py", "Install_ZionTools.py"),
		(repo_root / "docs" / "框架来源说明.txt", "docs/框架来源说明.txt"),
	]
	file_count = 0
	with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
		# InstallZionTools.bat 读取包内 VERSION。显式 -Version 必须同时覆盖文件名、清单和安装版本。
		zf.writestr(zipfile.ZipInfo("VERSION", date_time=FIXED_ZIP_TIME), (version + "\r\n").encode("ascii"))
		file_count += 1
		for src, arc in root_files:
			if not src.is_file():
				raise FileNotFoundError(f"缺少必需发布文件：{src}")
			write_zip_file(zf, src, arc)
			file_count += 1
		zion_root = maya_dir / "ZionTools"
		for cur, dirs, files in os.walk(zion_root):
			dirs[:] = sorted(d for d in dirs if d != "__pycache__")
			for name in sorted(files):
				if name.endswith((".pyc", ".pyo")):
					continue
				full = Path(cur) / name
				rel = full.relative_to(maya_dir).as_posix()
				zf.write(win_long(full), rel)
				file_count += 1
	digest = write_sha256_sidecar(zip_path)
	print(f"[PACK] core: {zip_name} ({file_count} files, {zip_path.stat().st_size / 1048576:.2f} MB, sha256={digest})")
	return {"name": zip_name, "size": zip_path.stat().st_size, "sha256": digest, "files": file_count}


def verify_legacy_markers(seen_paths):
	has_tools = any(p.startswith("legacyhh/tools/") for p in seen_paths)
	has_db = "legacyhh/files/deploy/database.db" in seen_paths
	has_bridge = (
		"legacyhh/prefs/scripts/hahacreatemenuitem.mel" in seen_paths
		or "legacyhh/prefs/scripts/zionframeworkbridge.mel" in seen_paths
	)
	if not (has_tools and has_db and has_bridge):
		raise RuntimeError("LegacyHH 缺少 Zion_HH.is_framework 必需的目录/数据库/桥接脚本，已中止打包。")


def normalize_legacy_arc(raw_rel):
	parts = [p for p in PurePosixPath(raw_rel.replace("\\", "/")).parts if p not in ("", ".")]
	if not parts or any(p == ".." or ":" in p for p in parts):
		raise ValueError(f"检测到非法路径：{raw_rel}")
	if parts[0].lower() == "legacyhh":
		parts = parts[1:]
	if not parts:
		return None
	return "LegacyHH/" + "/".join(parts)


def repack_from_zip(src_zip, dst_zip, slim):
	kept = 0
	kept_bytes = 0
	stats = collections.defaultdict(lambda: [0, 0])
	db_removed = 0
	seen = set()
	for info in src_zip.infolist():
		if info.is_dir():
			continue
		arc = normalize_legacy_arc(info.filename)
		if arc is None:
			continue
		reason = legacy_skip_reason(arc, slim)
		if reason:
			stats[reason][0] += 1
			stats[reason][1] += info.file_size
			continue
		out_info = zipfile.ZipInfo(arc, date_time=info.date_time if info.date_time[0] >= 1980 else FIXED_ZIP_TIME)
		out_info.compress_type = zipfile.ZIP_DEFLATED
		if slim and arc.lower() == "legacyhh/files/deploy/database.db":
			pruned, db_removed = prune_legacy_database_bytes(src_zip.read(info))
			dst_zip.writestr(out_info, pruned)
			kept_bytes += len(pruned)
		else:
			with src_zip.open(info, "r") as reader, dst_zip.open(out_info, "w") as writer:
				while True:
					chunk = reader.read(4 * 1024 * 1024)
					if not chunk:
						break
					writer.write(chunk)
			kept_bytes += info.file_size
		seen.add(arc.lower())
		kept += 1
	return kept, kept_bytes, stats, db_removed, seen


def build_legacy_zip(legacy_source, legacy_version, out_dir, slim):
	src = Path(legacy_source)
	if not src.exists():
		raise FileNotFoundError(f"未找到 LegacySource：{src}")
	zip_name = f"ZionDCCTools-Maya-LegacyHH-{legacy_version}-win64.zip"
	zip_path = out_dir / zip_name
	kept = 0
	kept_bytes = 0
	stats = collections.defaultdict(lambda: [0, 0])
	db_removed = 0
	seen = set()
	with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as dst_zip:
		if src.is_dir():
			base = win_long(src)
			for cur, dirs, files in os.walk(base):
				dirs.sort()
				for name in sorted(files):
					full = os.path.join(cur, name)
					rel = os.path.relpath(full, base)
					arc = normalize_legacy_arc(rel)
					if arc is None:
						continue
					fsize = os.path.getsize(full)
					reason = legacy_skip_reason(arc, slim)
					if reason:
						stats[reason][0] += 1
						stats[reason][1] += fsize
						continue
					if slim and arc.lower() == "legacyhh/files/deploy/database.db":
						pruned, db_removed = prune_legacy_database_bytes(Path(full).read_bytes())
						out_info = zipfile.ZipInfo(arc, date_time=FIXED_ZIP_TIME)
						out_info.compress_type = zipfile.ZIP_DEFLATED
						dst_zip.writestr(out_info, pruned)
						kept_bytes += len(pruned)
					else:
						dst_zip.write(full, arc)
						kept_bytes += fsize
					seen.add(arc.lower())
					kept += 1
		else:
			with zipfile.ZipFile(src, "r") as outer:
				nested = next((n for n in outer.namelist() if n.lower().endswith("legacyhh.zip")), None)
				if nested:
					with outer.open(nested, "r") as inner_stream:
						with zipfile.ZipFile(inner_stream, "r") as inner_zip:
							kept, kept_bytes, stats, db_removed, seen = repack_from_zip(inner_zip, dst_zip, slim)
				else:
					kept, kept_bytes, stats, db_removed, seen = repack_from_zip(outer, dst_zip, slim)
	verify_legacy_markers(seen)
	digest = write_sha256_sidecar(zip_path)
	drop_files = sum(c for c, _ in stats.values())
	drop_bytes = sum(s for _, s in stats.values())
	mode = "slim" if slim else "full"
	print(f"[PACK] legacy ({mode}): {zip_name} ({kept} files, uncompressed={kept_bytes / 1048576:.2f} MB, zip={zip_path.stat().st_size / 1048576:.2f} MB, dropped={drop_files} files / {drop_bytes / 1048576:.2f} MB, db_pruned={db_removed}, sha256={digest})")
	for reason, (cnt, total) in sorted(stats.items(), key=lambda x: -x[1][1]):
		print(f"[PACK]   -{reason:26s}: {cnt:5d} files | {total / 1048576:7.2f} MB")
	return {"name": zip_name, "size": zip_path.stat().st_size, "uncompressedSize": kept_bytes, "sha256": digest, "files": kept}


def main():
	repo_root = Path(os.environ["ZION_PACK_REPO"])
	version = os.environ["ZION_PACK_VERSION"]
	legacy_source = os.environ.get("ZION_PACK_LEGACY_SOURCE", "")
	legacy_version = os.environ.get("ZION_PACK_LEGACY_VERSION", "1.0.1")
	slim_legacy = os.environ.get("ZION_PACK_SLIM_LEGACY", "1") != "0"
	out_dir = Path(os.environ["ZION_PACK_OUT"])
	git_commit = os.environ.get("ZION_PACK_COMMIT", "")

	assets = [build_core_zip(repo_root, version, out_dir)]
	manifest = {
		"product": "ZionDCCTools",
		"dcc": "Maya",
		"version": version,
		"distribution": "release-zip-only",
		"sourceCommit": git_commit,
		"assets": assets,
	}
	if legacy_source:
		assets.append(build_legacy_zip(legacy_source, legacy_version, out_dir, slim_legacy))
		manifest["legacyVersion"] = legacy_version

	manifest_path = out_dir / "release.json"
	manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
	print(f"[PACK] manifest: {manifest_path}")


if __name__ == "__main__":
	main()
'@

# 通过环境变量传参，规避 Windows PowerShell 5.1 调用原生 exe 时吞掉空字符串参数的问题。
$env:ZION_PACK_REPO = $repoRoot
$env:ZION_PACK_VERSION = $Version
$env:ZION_PACK_LEGACY_SOURCE = if ($LegacySource) { $LegacySource } else { "" }
$env:ZION_PACK_LEGACY_VERSION = $LegacyVersion
$env:ZION_PACK_SLIM_LEGACY = if ($KeepFullLegacy) { "0" } else { "1" }
$env:ZION_PACK_OUT = $OutputDir
$env:ZION_PACK_COMMIT = $gitCommit
try {
	$pyHelper | & $python.Source -
	if ($LASTEXITCODE -ne 0) {
		exit $LASTEXITCODE
	}
} finally {
	Remove-Item Env:ZION_PACK_REPO, Env:ZION_PACK_VERSION, Env:ZION_PACK_LEGACY_SOURCE, Env:ZION_PACK_LEGACY_VERSION, Env:ZION_PACK_SLIM_LEGACY, Env:ZION_PACK_OUT, Env:ZION_PACK_COMMIT -ErrorAction SilentlyContinue
}
