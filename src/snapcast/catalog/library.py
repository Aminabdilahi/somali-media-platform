"""The USB software library: installer files stored under ``Software/<OS>/<Category>/``.

Each installer may have a sidecar manifest ``<file>.snapcast.json``::

    {
      "name": "VLC media player",
      "version": "3.0.21",
      "app_id": "vlc",                   # link to the catalog (optional)
      "publisher": "VideoLAN",
      "sha256": "<publisher checksum>",  # verified before every install (optional)
      "silent_args": ["/S"],             # documented silent switch (optional)
      "arch": "x64",
      "license": "GPL-2.0",
      "source_url": "https://...",
      "description": "..."
    }

A directory containing ``snapcast-portable.json`` (``{"name", "version",
"entry": "app.exe"}``) is a portable application.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..core.errors import InsufficientStorageError, IntegrityError, SnapCastError
from ..core.models import OSFamily
from ..core.paths import LIBRARY_CATEGORIES, safe_join
from ..security.integrity import sha256_file
from ..security.runner import CancelToken
from ..security.validation import safe_filename

log = logging.getLogger(__name__)

SIDECAR_SUFFIX = ".snapcast.json"
PORTABLE_MARKER = "snapcast-portable.json"

FORMATS = {
    "windows": {
        ".exe": "exe", ".msi": "msi", ".msix": "msix", ".msixbundle": "msix", ".appx": "msix",
        ".appxbundle": "msix", ".zip": "portable-zip",
    },
    "linux": {
        ".deb": "deb", ".rpm": "rpm", ".appimage": "appimage", ".flatpak": "flatpak-bundle",
        ".flatpakref": "flatpakref", ".snap": "snap", ".zip": "portable-zip", ".tar.gz": "portable-tar",
        ".tgz": "portable-tar", ".tar.xz": "portable-tar",
    },
}

FORMAT_LABELS = {
    "exe": "Windows installer (EXE)", "msi": "Windows Installer (MSI)", "msix": "MSIX / AppX package",
    "portable-zip": "Portable application (ZIP)", "portable-tar": "Portable application (tarball)",
    "portable-dir": "Portable application (folder)", "deb": "Debian package (DEB)", "rpm": "RPM package",
    "appimage": "AppImage", "flatpak-bundle": "Flatpak bundle", "flatpakref": "Flatpak reference",
    "snap": "Snap package",
}

_ARCH_TOKENS = [
    (re.compile(r"(x86[_-]64|amd64|x64|win64)", re.I), "x64"),
    (re.compile(r"(aarch64|arm64)", re.I), "arm64"),
    (re.compile(r"(i[3-6]86|x86|win32|ia32)(?![_-]?64)", re.I), "x86"),
]
_VER_RE = re.compile(r"(?:^|[-_ .v])(\d+(?:\.\d+){1,3}(?:[-.]?(?:rc|beta|b)\d*)?)", re.I)


def detect_format(name: str, os_family: str) -> str | None:
    low = name.lower()
    for ext in sorted(FORMATS.get(os_family, {}), key=len, reverse=True):
        if low.endswith(ext):
            return FORMATS[os_family][ext]
    return None


def guess_arch(name: str) -> str:
    for rx, arch in _ARCH_TOKENS:
        if rx.search(name):
            return arch
    return "any"


def guess_name_version(filename: str) -> tuple[str, str]:
    stem = filename
    for ext in (".tar.gz", ".tar.xz", ".appimage", ".msixbundle", ".appxbundle"):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
            break
    else:
        stem = os.path.splitext(stem)[0]
    m = _VER_RE.search(stem)
    version = m.group(1) if m else ""
    name = stem[: m.start()] if m else stem
    name = re.sub(r"[-_.]+(setup|installer|win(32|64)?|x64|x86|amd64|linux)$", "", name, flags=re.I)
    name = re.sub(r"[-_]+", " ", name).strip(" .") or stem
    return name, version


def read_sidecar(path: Path) -> dict[str, Any]:
    sc = path.with_name(path.name + SIDECAR_SUFFIX)
    if not sc.exists():
        return {}
    try:
        data = json.loads(sc.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        log.warning("unreadable sidecar manifest: %s", sc)
        return {}


def write_sidecar(path: Path, data: dict[str, Any]) -> None:
    sc = path.with_name(path.name + SIDECAR_SUFFIX)
    sc.write_text(json.dumps(data, indent=2), encoding="utf-8")


@dataclass
class ScanStats:
    total: int = 0
    hashed: int = 0
    removed: int = 0


class LibraryService:
    def __init__(self, ctx):
        self.ctx = ctx

    @property
    def layout(self):
        return self.ctx.layout

    def scan(self, cancel: CancelToken | None = None, progress: Callable[[str], None] | None = None) -> ScanStats:
        stats = ScanStats()
        existing = {i["rel_path"]: i for i in self.ctx.db.library_items()}
        seen: set[str] = set()
        catalog = {a["id"]: a for a in self.ctx.db.catalog_apps()}
        for os_family, osdir in (("windows", "Windows"), ("linux", "Linux")):
            base = self.layout.software / osdir
            if not base.is_dir():
                continue
            for category_dir in sorted(p for p in base.iterdir() if p.is_dir()):
                for path in self._walk(category_dir, os_family):
                    if cancel:
                        cancel.raise_if_cancelled()
                    rel = self.layout.relative(path)
                    seen.add(rel)
                    stats.total += 1
                    item = self._describe(path, os_family, category_dir.name, existing.get(rel), catalog, stats,
                                          progress, cancel)
                    if item:
                        self.ctx.db.upsert_library_item(item)
        stats.removed = self.ctx.db.remove_library_items_except(seen)
        return stats

    def _walk(self, root: Path, os_family: str, depth: int = 0):
        try:
            entries = sorted(root.iterdir())
        except OSError:
            return
        for p in entries:
            if p.is_symlink():
                continue  # never follow links out of the library
            if p.is_dir():
                if (p / PORTABLE_MARKER).is_file():
                    yield p
                elif depth < 2:
                    yield from self._walk(p, os_family, depth + 1)
            elif p.is_file() and not p.name.endswith((SIDECAR_SUFFIX, ".assert", ".sig", ".asc", ".part")) \
                    and detect_format(p.name, os_family):
                yield p

    def _describe(self, path: Path, os_family: str, category: str, prev: dict | None, catalog: dict,
                  stats: ScanStats, progress, cancel) -> dict[str, Any] | None:
        if path.is_dir():
            try:
                meta = json.loads((path / PORTABLE_MARKER).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            size = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
            mtime = (path / PORTABLE_MARKER).stat().st_mtime
            fmt, sha = "portable-dir", ""
        else:
            meta = read_sidecar(path)
            st = path.stat()
            size, mtime = st.st_size, st.st_mtime
            fmt = detect_format(path.name, os_family)
            if prev and prev["size"] == size and abs(prev["mtime"] - mtime) < 1 and prev["sha256"]:
                sha = prev["sha256"]
            else:
                if progress:
                    progress(f"Computing checksum: {path.name}")
                sha = sha256_file(path, cancel)
                stats.hashed += 1
        g_name, g_version = guess_name_version(path.name)
        app_id = meta.get("app_id") if meta.get("app_id") in catalog else None
        if not app_id:
            low = (meta.get("name") or g_name).lower()
            # Longest catalog names first so "Thunderbird" wins over shorter partial matches.
            for cid, capp in sorted(catalog.items(), key=lambda kv: -len(kv[1]["name"])):
                for needle in (capp["name"].lower(), cid):
                    if re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", low):
                        app_id = cid
                        break
                if app_id:
                    break
        capp = catalog.get(app_id or "", {})
        silent = meta.get("silent_args") or []
        if not isinstance(silent, list) or not all(isinstance(a, str) for a in silent):
            silent = []
        return {
            "rel_path": self.layout.relative(path),
            "os": os_family,
            "category": category,
            "app_id": app_id,
            "name": meta.get("name") or capp.get("name") or g_name,
            "version": str(meta.get("version") or g_version),
            "arch": meta.get("arch") or guess_arch(path.name),
            "format": fmt,
            "size": size,
            "mtime": mtime,
            "sha256": sha,
            "expected_sha256": str(meta.get("sha256", "")).lower(),
            "silent_args": json.dumps(silent),
            "publisher": meta.get("publisher") or capp.get("publisher", ""),
            "description": meta.get("description") or capp.get("description", ""),
            "license": meta.get("license") or capp.get("license", ""),
            "source_url": meta.get("source_url") or capp.get("homepage", ""),
            "signature_status": (prev or {}).get("signature_status", ""),
        }

    # --- adding / removing -------------------------------------------------------
    def ensure_space(self, needed: int) -> None:
        free = shutil.disk_usage(self.layout.home).free
        reserve = self.ctx.settings.min_free_space_mb * 1024 * 1024
        if free - needed < reserve:
            from ..detection.system_info import human_bytes

            raise InsufficientStorageError(
                f"Not enough space on the SnapCast drive: {human_bytes(needed)} needed, "
                f"{human_bytes(max(0, free - reserve))} available (keeping {self.ctx.settings.min_free_space_mb} MB free).")

    def add_file(self, src: Path, os_family: str, category: str, meta: dict[str, Any] | None = None,
                 cancel: CancelToken | None = None, move: bool = False) -> int:
        """Copy an installer into the library, verify the copy and record it."""
        if category not in LIBRARY_CATEGORIES:
            raise SnapCastError(f"Unknown library category: {category}")
        if not detect_format(src.name, os_family):
            raise SnapCastError(f"{src.name} is not a supported {os_family} package format.")
        safe_filename(src.name)
        dest_dir = safe_join(self.layout.software_for(os_family), category)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if dest.exists() and dest.resolve() != src.resolve():
            raise SnapCastError(f"A file named {src.name} already exists in {category}. "
                                "Rename it or remove the existing item first.")
        src_sha = sha256_file(src, cancel)
        if meta and meta.get("sha256") and meta["sha256"].lower() != src_sha:
            raise IntegrityError(f"{src.name} does not match the publisher checksum you entered.")
        if dest.resolve() != src.resolve():
            self.ensure_space(src.stat().st_size)
            tmp = dest.with_name(dest.name + ".part")
            try:
                shutil.copyfile(src, tmp)
                if sha256_file(tmp, cancel) != src_sha:
                    raise IntegrityError("The copy on the USB drive is corrupted (checksum mismatch). "
                                         "The drive may be failing.")
                os.replace(tmp, dest)
            finally:
                if tmp.exists():
                    tmp.unlink()
            if move:
                src.unlink()
            for ext in (".assert", ".sig", ".asc"):
                companion = src.with_name(src.name[:-5] + ext) if ext == ".assert" and src.name.endswith(".snap") \
                    else src.with_name(src.name + ext)
                if companion.exists():
                    shutil.copyfile(companion, dest_dir / companion.name)
        sidecar = dict(meta or {})
        sidecar.setdefault("added_sha256", src_sha)
        write_sidecar(dest, {k: v for k, v in sidecar.items() if v not in (None, "", [])})
        self.scan()
        rows = [i for i in self.ctx.db.library_items() if i["rel_path"] == self.layout.relative(dest)]
        return int(rows[0]["id"]) if rows else -1

    def remove_item(self, item_id: int) -> None:
        item = self.ctx.db.library_item(item_id)
        if not item:
            return
        path = self.layout.resolve_relative(item["rel_path"])
        if not str(item["rel_path"]).startswith("Software/"):
            raise SnapCastError("Refusing to delete outside the Software library.")
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
        for ext in (SIDECAR_SUFFIX, ".sig", ".asc"):
            c = path.with_name(path.name + ext)
            if c.exists():
                c.unlink()
        if path.name.endswith(".snap"):
            a = path.with_name(path.name[:-5] + ".assert")
            if a.exists():
                a.unlink()
        self.ctx.db.execute("DELETE FROM library_items WHERE id=?", (item_id,))

    def items_for_host(self) -> list[dict[str, Any]]:
        sysinfo = self.ctx.system
        out = []
        for it in self.ctx.db.library_items(sysinfo.os_family.value):
            out.append(it)
        return out

    def compatibility(self, item: dict[str, Any]) -> tuple[bool, str]:
        sysinfo = self.ctx.system
        if item["os"] != sysinfo.os_family.value:
            return False, f"Built for {item['os'].title()}"
        arch = item.get("arch", "any")
        host = sysinfo.arch.value
        if arch in ("any", host):
            return True, ""
        if host == "x64" and arch == "x86" and sysinfo.os_family == OSFamily.WINDOWS:
            return True, "32-bit build (runs under WOW64)"
        if host == "arm64" and arch in ("x64", "x86") and sysinfo.os_family == OSFamily.WINDOWS:
            return True, "Runs under x64 emulation on Windows on ARM"
        return False, f"Built for {arch}, this computer is {host}"
