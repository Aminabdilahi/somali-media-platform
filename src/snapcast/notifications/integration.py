"""Optional host integration: install/remove the SnapCast helper so that it
starts at login and can notify the user when a SnapCast drive is connected.

Uses only documented, per-user mechanisms (no administrator rights):
* Windows: ``HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run``
* Linux:   XDG autostart (``~/.config/autostart``) and an application-menu entry.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from ..core.paths import host_data_dir

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "SnapCastHelper"


def helper_dir() -> Path:
    return host_data_dir("SnapCastHelper")


def _package_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def _autostart_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "autostart" / "snapcast-helper.desktop"


def _menu_file() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "applications" / "snapcast-helper.desktop"


def _copy_runtime() -> list[str]:
    """Copy the helper runtime to the host and return its command line."""
    dest = helper_dir()
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    if getattr(sys, "frozen", False):
        bundle = Path(sys.executable).parent
        shutil.copytree(bundle, dest / "runtime", symlinks=True)
        return [str(dest / "runtime" / Path(sys.executable).name), "--helper"]
    shutil.copytree(_package_dir(), dest / "snapcast", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    launcher = dest / "snapcast_helper.py"
    launcher.write_text("import sys, os\nsys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))\n"
                        "from snapcast.__main__ import main\nsys.exit(main(['--helper']))\n", encoding="utf-8")
    py = sys.executable
    if sys.platform.startswith("win"):
        pyw = Path(py).with_name("pythonw.exe")
        py = str(pyw) if pyw.exists() else py
    return [py, str(launcher)]


def is_installed() -> bool:
    if sys.platform.startswith("win"):
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, RUN_VALUE)
                return True
        except OSError:
            return False
    return _autostart_file().exists()


def install() -> str:
    argv = _copy_runtime()
    if sys.platform.startswith("win"):
        import subprocess
        import winreg  # type: ignore[import-not-found]

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, subprocess.list2cmdline(argv))
        return "The SnapCast helper will start when you sign in to Windows."
    from ..platforms.linux.desktop import parse_desktop_entry  # noqa: F401 (keeps module import-checked)

    exec_line = " ".join('"' + a.replace('"', '\\"') + '"' for a in argv)
    common = ("[Desktop Entry]\nType=Application\nName={name}\nExec={exec}\nIcon=drive-removable-media\n"
              "Terminal=false\nX-SnapCast-Managed=true\n")
    _autostart_file().parent.mkdir(parents=True, exist_ok=True)
    _autostart_file().write_text(common.format(name="SnapCast Helper", exec=exec_line)
                                 + "X-GNOME-Autostart-enabled=true\nNoDisplay=true\n", encoding="utf-8")
    _menu_file().parent.mkdir(parents=True, exist_ok=True)
    _menu_file().write_text(common.format(name="SnapCast USB Manager", exec=exec_line + " --open-drive")
                            + "Categories=System;Utility;\nComment=Open SnapCast from a connected drive\n",
                            encoding="utf-8")
    return "The SnapCast helper will start when you log in, and SnapCast is in your application menu."


def uninstall() -> str:
    if sys.platform.startswith("win"):
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, RUN_VALUE)
        except OSError:
            pass
    else:
        for f in (_autostart_file(), _menu_file()):
            try:
                f.unlink()
            except OSError:
                pass
    shutil.rmtree(helper_dir(), ignore_errors=True)
    return "The SnapCast helper was removed from this computer."
