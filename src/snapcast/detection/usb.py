"""SnapCast drive detection: which volume SnapCast runs from, whether it is
removable, and enumeration of connected volumes carrying a SnapCast home."""

from __future__ import annotations

import json
import logging
import os
import shutil
import string
import sys
from pathlib import Path

from ..core.models import DriveInfo
from ..core.paths import MARKER_NAME, Layout

log = logging.getLogger(__name__)

LINUX_MOUNT_ROOTS = ("/media", "/run/media", "/mnt")


def _unescape_mount(s: str) -> str:
    return s.replace("\\040", " ").replace("\\011", "\t").replace("\\012", "\n").replace("\\134", "\\")


def parse_mounts(text: str) -> list[tuple[str, str, str]]:
    """Parse /proc/self/mounts -> [(device, mount_point, fstype)]."""
    out = []
    for line in text.splitlines():
        p = line.split()
        if len(p) >= 3:
            out.append((_unescape_mount(p[0]), _unescape_mount(p[1]), p[2]))
    return out


def linux_mount_for(path: Path, mounts: list[tuple[str, str, str]] | None = None) -> tuple[str, str, str]:
    if mounts is None:
        try:
            mounts = parse_mounts(Path("/proc/self/mounts").read_text())
        except OSError:
            mounts = []
    # Mount points are POSIX paths. Only resolve on POSIX: on Windows, resolve()
    # would turn "/media/x" into "C:\\media\\x" and nothing would match.
    p = str(path.resolve()) if os.name == "posix" else path.as_posix()
    best = ("", "/", "")
    for dev, mp, fs in mounts:
        if (p == mp or p.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(best[1]):
            best = (dev, mp, fs)
    return best


def linux_is_removable(device: str) -> bool | None:
    if not device.startswith("/dev/"):
        return None
    name = os.path.basename(os.path.realpath(device))
    sys_block = Path("/sys/class/block") / name
    if not sys_block.exists():
        return None
    # Partition -> parent disk
    disk = sys_block.resolve()
    if (disk / "partition").exists():
        disk = disk.parent
    try:
        if (disk / "removable").read_text().strip() == "1":
            return True
    except OSError:
        pass
    # USB-attached SSD/HDD report removable=0 but sit on the USB bus.
    return "/usb" in str((disk / "device").resolve()) if (disk / "device").exists() else False


def _win_drive_type(root: str) -> int:
    import ctypes

    return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))  # type: ignore[attr-defined]


def _win_volume(root: str) -> tuple[str, str]:
    import ctypes

    label = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(  # type: ignore[attr-defined]
        ctypes.c_wchar_p(root), label, 261, None, None, None, fs, 261)
    return (label.value, fs.value) if ok else ("", "")


DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3


def drive_info(layout: Layout) -> DriveInfo:
    home = layout.home
    try:
        du = shutil.disk_usage(home)
        total, free = du.total, du.free
    except OSError:
        total = free = 0
    if sys.platform.startswith("win"):
        root = os.path.splitdrive(str(home.resolve()))[0] + "\\"
        try:
            dtype = _win_drive_type(root)
            label, fs = _win_volume(root)
        except Exception:
            dtype, label, fs = 0, "", ""
        removable = True if dtype == DRIVE_REMOVABLE else (False if dtype == DRIVE_FIXED else None)
        return DriveInfo(str(home), root, root, fs, removable, total, free, layout.drive_id, label)
    dev, mp, fs = linux_mount_for(home)
    label = ""
    by_label = Path("/dev/disk/by-label")
    if by_label.is_dir() and dev:
        for link in by_label.iterdir():
            try:
                if os.path.realpath(link) == os.path.realpath(dev):
                    label = link.name.replace("\\x20", " ")
            except OSError:
                pass
    return DriveInfo(str(home), mp, dev, fs, linux_is_removable(dev), total, free, layout.drive_id, label)


def candidate_roots() -> list[Path]:
    """Mounted volumes that might carry a SnapCast drive."""
    roots: list[Path] = []
    if sys.platform.startswith("win"):
        try:
            import ctypes

            mask = ctypes.windll.kernel32.GetLogicalDrives()  # type: ignore[attr-defined]
        except Exception:
            mask = 0
        for i, letter in enumerate(string.ascii_uppercase):
            if mask & (1 << i):
                root = f"{letter}:\\"
                try:
                    if _win_drive_type(root) in (DRIVE_REMOVABLE, DRIVE_FIXED):
                        roots.append(Path(root))
                except Exception:
                    continue
        return roots
    try:
        mounts = parse_mounts(Path("/proc/self/mounts").read_text())
    except OSError:
        mounts = []
    for _dev, mp, _fs in mounts:
        if mp.startswith(LINUX_MOUNT_ROOTS):
            roots.append(Path(mp))
    return roots


def find_snapcast_homes(roots: list[Path] | None = None) -> list[tuple[Path, dict]]:
    """Return [(home_dir, marker_data)] for every connected SnapCast drive."""
    found = []
    for r in roots if roots is not None else candidate_roots():
        for home in (r / "SnapCast", r):
            marker = home / MARKER_NAME
            try:
                if marker.is_file():
                    data = json.loads(marker.read_text(encoding="utf-8"))
                    found.append((home, data))
                    break
            except (OSError, ValueError):
                continue
    return found


def find_launcher(home: Path) -> list[str] | None:
    """Command that starts SnapCast from *home* on this OS, or None."""
    if sys.platform.startswith("win"):
        for exe in (home / "Core" / "windows" / "SnapCast.exe", home / "SnapCast.exe"):
            if exe.is_file():
                return [str(exe)]
        py = home / "SnapCast.py"
        if py.is_file():
            pyw = Path(sys.executable).with_name("pythonw.exe")
            return [str(pyw if pyw.exists() else sys.executable), str(py)]
        return None
    for p in (home / "Core" / "linux" / "SnapCast", home / "SnapCast-linux", home / "SnapCast.AppImage"):
        if p.is_file() and os.access(p, os.X_OK):
            return [str(p)]
    py = home / "SnapCast.py"
    if py.is_file():
        return [sys.executable if not getattr(sys, "frozen", False) else "python3", str(py)]
    return None
