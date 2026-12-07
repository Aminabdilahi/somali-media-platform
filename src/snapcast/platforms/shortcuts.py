"""Start-menu / application-menu launchers for apps SnapCast deploys."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from ..security.privileges import powershell_exe
from ..security.runner import run_simple
from ..security.validation import ps_quote


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _.-]", "_", name).strip() or "App"


def _start_menu_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "SnapCast"


def _linux_desktop_file(name: str) -> Path:
    data_home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(data_home) / "applications" / f"snapcast-{_safe(name).replace(' ', '_')}.desktop"


def create_shortcut(name: str, target: Path, icon: str = "") -> Path | None:
    if sys.platform.startswith("win"):
        d = _start_menu_dir()
        d.mkdir(parents=True, exist_ok=True)
        lnk = d / f"{_safe(name)}.lnk"
        script = (
            "$s = (New-Object -ComObject WScript.Shell).CreateShortcut(" + ps_quote(str(lnk)) + ");"
            "$s.TargetPath = " + ps_quote(str(target)) + ";"
            "$s.WorkingDirectory = " + ps_quote(str(target.parent)) + ";"
            "$s.Save()"
        )
        res = run_simple([powershell_exe(), "-NoProfile", "-NonInteractive", "-Command", script], timeout=60)
        return lnk if res.returncode == 0 else None
    from .linux.desktop import write_desktop_entry

    path = _linux_desktop_file(name)
    write_desktop_entry(path, name, str(target), icon=icon)
    return path


def remove_shortcut(name: str) -> None:
    if sys.platform.startswith("win"):
        p = _start_menu_dir() / f"{_safe(name)}.lnk"
    else:
        p = _linux_desktop_file(name)
        try:
            if p.exists() and "X-SnapCast-Managed=true" not in p.read_text(encoding="utf-8"):
                return
        except OSError:
            return
    try:
        p.unlink()
    except OSError:
        pass
