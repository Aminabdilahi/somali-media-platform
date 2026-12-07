"""Safe archive extraction (protects against zip-slip / tar traversal)."""

from __future__ import annotations

import os
import stat
import tarfile
import zipfile
from pathlib import Path

from ..core.errors import UnsafePathError
from ..core.paths import is_within

MAX_TOTAL = 8 * 1024**3        # refuse archives that expand beyond 8 GB
MAX_FILES = 200_000


def extract_zip(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_TOTAL:
            raise UnsafePathError("Archive is too large to extract safely.")
        for info in infos:
            target = (dest / info.filename).resolve()
            if not is_within(target, dest):
                raise UnsafePathError(f"Archive entry escapes destination: {info.filename}")
            mode = (info.external_attr >> 16) & 0o777777
            if stat.S_ISLNK(mode):
                raise UnsafePathError(f"Archive contains a symbolic link: {info.filename}")
        zf.extractall(dest)
        if os.name != "nt":
            for info in infos:
                mode = (info.external_attr >> 16) & 0o777
                if mode & 0o111:
                    p = dest / info.filename
                    if p.is_file():
                        p.chmod(p.stat().st_mode | 0o755)


def extract_tar(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as tf:
        members = tf.getmembers()
        if len(members) > MAX_FILES or sum(m.size for m in members) > MAX_TOTAL:
            raise UnsafePathError("Archive is too large to extract safely.")
        for m in members:
            if not is_within((dest / m.name).resolve(), dest):
                raise UnsafePathError(f"Archive entry escapes destination: {m.name}")
            if m.issym() or m.islnk():
                link_target = (dest / os.path.dirname(m.name) / m.linkname).resolve()
                if os.path.isabs(m.linkname) or not is_within(link_target, dest):
                    raise UnsafePathError(f"Archive link escapes destination: {m.name}")
            if m.isdev():
                raise UnsafePathError(f"Archive contains a device file: {m.name}")
        try:
            tf.extractall(dest, filter="data")
        except TypeError:  # Python < 3.12 without extraction filters
            tf.extractall(dest)


def single_top_dir(dest: Path) -> Path:
    """If an archive extracted to one top-level directory, return it."""
    entries = [p for p in dest.iterdir()]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return dest


def find_entry_point(root: Path, windows: bool, hint: str = "") -> Path | None:
    if hint:
        p = (root / hint).resolve()
        if is_within(p, root) and p.is_file():
            return p
    candidates: list[Path] = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel_depth = len(p.relative_to(root).parts)
        if rel_depth > 3:
            continue
        if windows and p.suffix.lower() == ".exe" and not any(
                w in p.name.lower() for w in ("uninst", "setup", "update", "crash", "helper")):
            candidates.append(p)
        elif not windows and os.access(p, os.X_OK) and p.suffix in ("", ".sh", ".AppImage"):
            candidates.append(p)
    candidates.sort(key=lambda p: (len(p.relative_to(root).parts), -p.stat().st_size))
    return candidates[0] if candidates else None
