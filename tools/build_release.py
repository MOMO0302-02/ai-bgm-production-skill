#!/usr/bin/env python3
"""Validate and build deterministic byte-identical .zip and .skill release archives."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import os
import re
import sys
import zipfile
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from validate_skill import validate_repo  # noqa: E402

SKILL_NAME = "ai-bgm-production"
ALLOWED_TOP_LEVEL = {"SKILL.md", "references", "assets", "scripts"}
EXCLUDE_DIRS = {"__pycache__", "node_modules", ".git"}
EXCLUDE_GLOBS = {"*.pyc", "*.pyo", "*.tmp"}
EXCLUDE_FILES = {".DS_Store", "Thumbs.db"}
SENSITIVE_FILES = {".local-blocklist.txt"}
SENSITIVE_GLOBS = {".env", ".env.*", "*.pem", "*.key"}
VERSION_RE = re.compile(r"^v?\d+\.\d+\.\d+(?:-[A-Za-z0-9.]+)?$")


def should_exclude(rel_path: Path) -> bool:
    if any(part in EXCLUDE_DIRS for part in rel_path.parts):
        return True
    if rel_path.name in EXCLUDE_FILES:
        return True
    return any(fnmatch.fnmatch(rel_path.name, pat) for pat in EXCLUDE_GLOBS)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_copy(src: Path, dst: Path) -> None:
    tmp = dst.with_name(f".{dst.name}.tmp.{os.getpid()}")
    try:
        tmp.write_bytes(src.read_bytes())
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            tmp.unlink()


def build_release(repo_root: Path, version: str | None) -> int:
    if version is not None and not VERSION_RE.match(version):
        print(f"Release aborted: invalid version '{version}'.")
        return 1

    errors, warnings = validate_repo(repo_root)
    for w in warnings:
        print(f"[WARN] {w}")
    if errors:
        print("Release aborted: validation failed!")
        for e in errors:
            print(f"  [FAIL] {e}")
        return 1

    skill_dir = repo_root / "skill" / SKILL_NAME
    dist_dir = repo_root / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)

    for top in sorted(skill_dir.iterdir()):
        if os.path.islink(top):
            print(f"Release aborted: symlink not allowed: {top.name}")
            return 1
        if top.name in EXCLUDE_DIRS or top.name in EXCLUDE_FILES:
            continue
        if top.name not in ALLOWED_TOP_LEVEL:
            print(f"Release aborted: unexpected top-level entry: {top.name}")
            return 1

    candidate_files: list[tuple[Path, Path]] = []
    for root, dirs, files in os.walk(skill_dir, followlinks=False):
        root_p = Path(root)
        for d in list(dirs):
            dp = root_p / d
            if os.path.islink(dp):
                print(f"Release aborted: symlink directory not allowed: {dp.relative_to(skill_dir)}")
                return 1
            if d in EXCLUDE_DIRS:
                dirs.remove(d)
        for fname in files:
            fp = root_p / fname
            if os.path.islink(fp):
                print(f"Release aborted: symlink file not allowed: {fp.relative_to(skill_dir)}")
                return 1
            if fname in SENSITIVE_FILES or any(fnmatch.fnmatch(fname, pat) for pat in SENSITIVE_GLOBS):
                print(f"Release aborted: sensitive file forbidden: {fp.relative_to(skill_dir)}")
                return 1
            rel = fp.relative_to(skill_dir.parent)
            if should_exclude(rel):
                continue
            candidate_files.append((fp, rel))

    candidate_files.sort(key=lambda pair: pair[1].as_posix())

    clean_ver = version.lstrip("v") if version else None
    suffix = f"-v{clean_ver}" if clean_ver else ""
    zip_path = dist_dir / f"{SKILL_NAME}{suffix}.zip"
    skill_pkg_path = dist_dir / f"{SKILL_NAME}{suffix}.skill"
    latest_zip_path = dist_dir / f"{SKILL_NAME}.zip"
    tmp_zip = dist_dir / f".{zip_path.name}.tmp.{os.getpid()}"

    files_added: list[str] = []
    try:
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for fp, rel in candidate_files:
                arcname = rel.as_posix()
                zi = zipfile.ZipInfo(filename=arcname, date_time=(2026, 1, 1, 0, 0, 0))
                zi.create_system = 3
                zi.external_attr = (0o100755 if arcname.endswith(".py") else 0o100644) << 16
                zf.writestr(zi, fp.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
                files_added.append(arcname)
        with zipfile.ZipFile(tmp_zip, "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                print(f"Corrupt zip entry detected: {bad}")
                return 1
        os.replace(tmp_zip, zip_path)
    finally:
        if tmp_zip.exists():
            tmp_zip.unlink()

    outputs: list[Path] = [zip_path]
    if skill_pkg_path != zip_path:
        _atomic_copy(zip_path, skill_pkg_path)
        outputs.append(skill_pkg_path)
    if latest_zip_path != zip_path:
        _atomic_copy(zip_path, latest_zip_path)
        outputs.append(latest_zip_path)

    hashes = {out: sha256_file(out) for out in outputs}
    if len(set(hashes.values())) != 1:
        print("Release aborted: artifact SHA-256 mismatch across outputs!")
        return 1

    print(f"Packaged {len(files_added)} files:")
    for item in files_added:
        print(f"  + {item}")
    print("\nRelease artifacts verified:")
    for out in outputs:
        print(f"  {out.name:38s} {out.stat().st_size:7d} B  sha256={hashes[out]}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Build deterministic .zip and .skill archives.")
    parser.add_argument("--version", "-v", default=None, help="Release version, e.g. 0.1.0-beta")
    args = parser.parse_args()
    return build_release(Path(__file__).resolve().parent.parent, args.version)


if __name__ == "__main__":
    sys.exit(main())
