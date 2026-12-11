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
	[string]$LegacyVersion = "1.0.0",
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
import json
import os
from pathlib import Path, PurePosixPath
import sys
import zipfile

# 必须剥离的本机授权/机器码记录文件（保留 certifi/cacert.pem 等正常运行依赖）
BLOCKED_LEGACY_SUFFIXES = (".mgreg",)
BLOCKED_LEGACY_PATHS = (
	"mgtools_licensedata/",
	"mgtools_serverdata/mg_licenceconnector.txt",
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


def should_skip_legacy(rel_posix):
	# 第三方闭源插件（如 animBot / SHAPES）依赖纯 .pyc 分发，因此 LegacyHH 仅剥离本机授权记录文件，不得清理 .pyc/.pyo。
	low = rel_posix.lower()
	if any(low.endswith(sfx) for sfx in BLOCKED_LEGACY_SUFFIXES):
		return True
	if any(marker in low for marker in BLOCKED_LEGACY_PATHS):
		return True
	return False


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
		(repo_root / "VERSION", "VERSION"),
		(maya_dir / "InstallZionTools.bat", "InstallZionTools.bat"),
		(maya_dir / "UninstallZionTools.bat", "UninstallZionTools.bat"),
		(maya_dir / "Install_ZionTools.py", "Install_ZionTools.py"),
		(repo_root / "docs" / "框架来源说明.txt", "docs/框架来源说明.txt"),
	]
	file_count = 0
	with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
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


def repack_from_zip(src_zip, dst_zip):
	kept = 0
	stripped = []
	seen = set()
	for info in src_zip.infolist():
		if info.is_dir():
			continue
		arc = normalize_legacy_arc(info.filename)
		if arc is None:
			continue
		if should_skip_legacy(arc):
			stripped.append(arc)
			continue
		out_info = zipfile.ZipInfo(arc, date_time=info.date_time if info.date_time[0] >= 1980 else FIXED_ZIP_TIME)
		out_info.compress_type = zipfile.ZIP_DEFLATED
		with src_zip.open(info, "r") as reader, dst_zip.open(out_info, "w") as writer:
			while True:
				chunk = reader.read(4 * 1024 * 1024)
				if not chunk:
					break
				writer.write(chunk)
		seen.add(arc.lower())
		kept += 1
	return kept, stripped, seen


def build_legacy_zip(legacy_source, legacy_version, out_dir):
	src = Path(legacy_source)
	if not src.exists():
		raise FileNotFoundError(f"未找到 LegacySource：{src}")
	zip_name = f"ZionDCCTools-Maya-LegacyHH-{legacy_version}-win64.zip"
	zip_path = out_dir / zip_name
	kept = 0
	stripped = []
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
					if should_skip_legacy(arc):
						stripped.append(arc)
						continue
					dst_zip.write(full, arc)
					seen.add(arc.lower())
					kept += 1
		else:
			with zipfile.ZipFile(src, "r") as outer:
				nested = next((n for n in outer.namelist() if n.lower().endswith("legacyhh.zip")), None)
				if nested:
					with outer.open(nested, "r") as inner_stream:
						with zipfile.ZipFile(inner_stream, "r") as inner_zip:
							kept, stripped, seen = repack_from_zip(inner_zip, dst_zip)
				else:
					kept, stripped, seen = repack_from_zip(outer, dst_zip)
	verify_legacy_markers(seen)
	digest = write_sha256_sidecar(zip_path)
	print(f"[PACK] legacy: {zip_name} ({kept} files, {zip_path.stat().st_size / 1048576:.2f} MB, stripped={len(stripped)}, sha256={digest})")
	for item in stripped:
		print(f"[PACK] stripped: {item}")
	return {"name": zip_name, "size": zip_path.stat().st_size, "sha256": digest, "files": kept}


def main():
	repo_root = Path(os.environ["ZION_PACK_REPO"])
	version = os.environ["ZION_PACK_VERSION"]
	legacy_source = os.environ.get("ZION_PACK_LEGACY_SOURCE", "")
	legacy_version = os.environ.get("ZION_PACK_LEGACY_VERSION", "1.0.0")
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
		assets.append(build_legacy_zip(legacy_source, legacy_version, out_dir))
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
$env:ZION_PACK_OUT = $OutputDir
$env:ZION_PACK_COMMIT = $gitCommit
try {
	$pyHelper | & $python.Source -
	if ($LASTEXITCODE -ne 0) {
		exit $LASTEXITCODE
	}
} finally {
	Remove-Item Env:ZION_PACK_REPO, Env:ZION_PACK_VERSION, Env:ZION_PACK_LEGACY_SOURCE, Env:ZION_PACK_LEGACY_VERSION, Env:ZION_PACK_OUT, Env:ZION_PACK_COMMIT -ErrorAction SilentlyContinue
}
