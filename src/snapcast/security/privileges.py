"""Administrative privilege detection and OS-supported elevation.

SnapCast never bypasses UAC or polkit. When an operation needs elevated
rights it asks the operating system's own consent mechanism (UAC on Windows,
``pkexec``/polkit on Linux) *after* the user confirmed in SnapCast's UI.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from ..core.errors import PermissionRequiredError
from .validation import ps_quote


def is_admin() -> bool:
    if sys.platform.startswith("win"):
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except Exception:
            return False
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False


def elevation_available() -> bool:
    if sys.platform.startswith("win"):
        return True  # UAC
    return shutil.which("pkexec") is not None


def elevation_description() -> str:
    if is_admin():
        return "Running with administrator rights."
    if sys.platform.startswith("win"):
        return "Windows will show a User Account Control (UAC) prompt."
    if shutil.which("pkexec"):
        return "Your desktop will ask for your password via polkit (pkexec)."
    return ("No graphical elevation tool (pkexec) was found. Start SnapCast with "
            "'sudo' or install polkit to perform administrative operations.")


def wrap_for_elevation(argv: list[str]) -> tuple[list[str], bool]:
    """Return (argv, output_captured).

    On Linux the command is prefixed with ``pkexec``; output is still captured.
    On Windows the command is launched through ``Start-Process -Verb RunAs`` so
    UAC shows its consent prompt; output of the elevated process cannot be
    captured, only its exit code.
    """
    if is_admin():
        return argv, True
    if sys.platform.startswith("win"):
        exe = argv[0]
        args = subprocess.list2cmdline(argv[1:])
        script = (
            "$ErrorActionPreference='Stop';"
            f"$p = Start-Process -FilePath {ps_quote(exe)} "
            + (f"-ArgumentList {ps_quote(args)} " if args else "")
            + "-Verb RunAs -Wait -PassThru; exit $p.ExitCode"
        )
        return [powershell_exe(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-Command", script], False
    pk = shutil.which("pkexec")
    if not pk:
        raise PermissionRequiredError(elevation_description())
    # pkexec resets the environment; pass a minimal, explicit one via env(1).
    env_prefix = ["env", "DEBIAN_FRONTEND=noninteractive", "LC_ALL=C"]
    return [pk, *env_prefix, *argv], True


def powershell_exe() -> str:
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    candidate = os.path.join(sysroot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return candidate if os.path.exists(candidate) else "powershell.exe"
