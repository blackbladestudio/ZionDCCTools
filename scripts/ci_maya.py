"""Plan and verify a Maya core release without changing the checkout or creating tags."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SEMVER = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, encoding="utf-8").strip()


def numbers(version):
    if not SEMVER.fullmatch(version):
        raise ValueError("Expected a release version X.Y.Z without a v prefix")
    return tuple(map(int, version.split(".")))


def next_version(previous, requested):
    major, minor, patch = numbers(previous)
    if requested:
        if numbers(requested) <= (major, minor, patch):
            raise ValueError(f"Requested version must exceed {previous}")
        return requested
    return f"{major}.{minor}.{patch + 1}"


def is_ancestor(first, second):
    result = subprocess.run(["git", "merge-base", "--is-ancestor", first, second], cwd=ROOT)
    if result.returncode not in (0, 1):
        result.check_returncode()
    return result.returncode == 0


PRIVATE = re.compile(r"legacy[ ._-]*hh|\.mgreg$|mg_licen[cs]econnector\.txt$", re.I)
BLOCKED = (".zip", ".7z", ".rar", ".tar", ".gz", ".exe", ".dll", ".mll", ".pyd", ".pyc", ".pyo")


def check_path(name):
    path = name.replace("\\", "/").lower()
    if (PRIVATE.search(path) or path.endswith(BLOCKED) or "__pycache__" in path
            or path.startswith("/") or ":" in path or ".." in path.split("/")):
        raise ValueError(f"File forbidden in the public repository or core ZIP: {name!r}")


def check_header(name, header):
    if header.startswith((b"PK\x03\x04", b"7z\xbc\xaf\x27\x1c", b"Rar!", b"MZ", b"version https://git-lfs.")):
        raise ValueError(f"Unexpected archive, executable or LFS pointer: {name!r}")


def check_tracked():
    for name in git("ls-files", "-z").split("\0"):
        if not name:
            continue
        check_path(name)
        file = ROOT / name
        if file.is_symlink() or not file.is_file():
            raise ValueError(f"Expected a regular tracked file: {name!r}")
        with file.open("rb") as stream:
            check_header(name, stream.read(32))


def verify(out, version, sha):
    name = f"ZionDCCTools-Maya-{version}-win64.zip"
    path = out / name
    manifest = json.loads((out / "release.json").read_text(encoding="utf-8"))
    if set(manifest) != {"product", "dcc", "version", "distribution", "sourceCommit", "assets"} or (
            manifest["product"], manifest["dcc"], manifest["distribution"]) != (
            "ZionDCCTools", "Maya", "release-zip-only"):
        raise ValueError("Expected a core-only release manifest")
    if (manifest["version"], manifest["sourceCommit"]) != (version, sha):
        raise ValueError("release.json does not match this version and commit")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if (out / (name + ".sha256")).read_text(encoding="ascii").strip() != f"{digest}  {name}":
        raise ValueError("Bad SHA-256 sidecar")
    with zipfile.ZipFile(path) as archive:
        files = archive.namelist()
        required = {"VERSION", "InstallZionTools.bat", "UninstallZionTools.bat",
                    "Install_ZionTools.py", "ZionTools/scripts/ZionInitMenu.py"}
        if not required.issubset(files) or archive.testzip() is not None:
            raise ValueError("Missing or corrupt files in the core ZIP")
        if archive.read("VERSION").decode("ascii").strip() != version:
            raise ValueError("Wrong install version inside ZIP")
        for entry in archive.infolist():
            check_path(entry.filename)
            with archive.open(entry) as stream:
                check_header(entry.filename, stream.read(32))
    asset = dict(name=name, sha256=digest, size=path.stat().st_size, files=len(files))
    if manifest["assets"] != [asset]:
        raise ValueError("ZIP does not match the asset in release.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--version", default="")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    check_tracked()
    if args.check_only:
        return
    sha = git("rev-parse", "HEAD")
    if os.getenv("GITHUB_SHA", sha) != sha:
        raise ValueError("Checkout is not the triggering commit")

    tags = git("tag", "--list", "v*").splitlines()
    previous = max((t[1:] for t in tags if SEMVER.fullmatch(t[1:])), key=numbers)
    tag = f"v{previous}"
    ref = f"refs/tags/{tag}"
    # A delayed push or full rerun must never publish old code as a new patch.
    publishing = os.getenv("GITHUB_REF") == "refs/heads/main"
    if publishing:
        if not is_ancestor(ref, sha):
            if is_ancestor(sha, ref):
                print(f"Skipping an older commit already covered by {tag}")
                return
            raise ValueError(f"{tag} is not on this release history")
        if git("rev-parse", f"{ref}^{{commit}}") == sha and args.version in ("", previous):
            print(f"This commit is already tagged {tag}")
            return

    version = next_version(previous, args.version)
    print(f"Building {tag} -> v{version} at {sha}", flush=True)
    out = args.output_dir.resolve()
    subprocess.run(["pwsh", "-NoProfile", "-File", ROOT / "scripts/package_maya_release.ps1",
                    "-Version", version, "-OutputDir", out], cwd=ROOT, check=True)
    verify(out, version, sha)
    changes = git("log", "--no-merges", "--encoding=UTF-8", "--format=- %s (%h)", f"{ref}..{sha}")
    changes = "\n".join(line for line in changes.splitlines()
                        if not PRIVATE.search(line) and "releases/tag/v1.3.0" not in line.lower())
    notes = (f"## 自 {tag} 以来的更新\n\n{changes or '沿用上一版本的源码。'}\n\n"
             f"Windows x64 · 源码提交 `{sha}`\n\n"
             "本次仅发布 Maya 核心包、SHA-256 校验文件和发布清单。\n")
    (out / "notes.md").write_text(notes, encoding="utf-8")
    if publishing and "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as outputs:
            print(f"version={version}\nprevious={tag}", file=outputs)


if __name__ == "__main__":
    main()
