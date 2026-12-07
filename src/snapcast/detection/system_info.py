"""Host operating-system and hardware detection (standard library only)."""

from __future__ import annotations

import logging
import os
import platform
import shutil
import socket
import sys
from pathlib import Path

from ..core.models import Arch, OSFamily, SystemInfo
from ..security.privileges import is_admin

log = logging.getLogger(__name__)

# Package managers SnapCast knows how to drive, in preference order.
LINUX_MANAGERS = ["apt", "dnf", "flatpak", "snap"]
WINDOWS_MANAGERS = ["winget", "msiexec", "powershell"]


def current_os_family() -> OSFamily:
    if sys.platform.startswith("win"):
        return OSFamily.WINDOWS
    if sys.platform.startswith("linux"):
        return OSFamily.LINUX
    return OSFamily.UNKNOWN


def normalize_arch(machine: str | None = None) -> Arch:
    m = (machine or platform.machine() or "").lower()
    if sys.platform.startswith("win"):
        # A 32-bit Python on 64-bit Windows reports x86; ask the OS.
        native = os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE")
        if native and machine is None:
            m = native.lower()
    if m in ("x86_64", "amd64", "x64"):
        return Arch.X64
    if m in ("i386", "i486", "i586", "i686", "x86"):
        return Arch.X86
    if m in ("aarch64", "arm64", "armv8l"):
        return Arch.ARM64
    if m.startswith("arm"):
        return Arch.ARM
    return Arch.UNKNOWN


def parse_os_release(text: str) -> dict[str, str]:
    data: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        data[k.strip()] = v
    return data


def _linux_os() -> tuple[str, str, str, str, list[str]]:
    for p in ("/etc/os-release", "/usr/lib/os-release"):
        try:
            d = parse_os_release(Path(p).read_text(encoding="utf-8"))
            break
        except OSError:
            continue
    else:
        d = {}
    name = d.get("NAME", "Linux")
    version = d.get("VERSION", d.get("VERSION_ID", ""))
    return name, version, platform.release(), d.get("ID", ""), d.get("ID_LIKE", "").split()


def _windows_os() -> tuple[str, str, str]:
    name, display, build = "Windows", "", platform.version()
    try:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
            def get(v: str) -> str:
                try:
                    return str(winreg.QueryValueEx(k, v)[0])
                except OSError:
                    return ""
            name = get("ProductName") or name
            display = get("DisplayVersion") or get("ReleaseId")
            cb = get("CurrentBuild") or get("CurrentBuildNumber")
            ubr = get("UBR")
            if cb:
                build = f"{cb}.{ubr}" if ubr else cb
                # ProductName still says "Windows 10" on Windows 11 builds.
                if cb.isdigit() and int(cb) >= 22000 and "Windows 10" in name:
                    name = name.replace("Windows 10", "Windows 11")
    except Exception:  # pragma: no cover - non-Windows
        log.debug("registry OS lookup failed", exc_info=True)
    return name, display, build


def _cpu_model() -> str:
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.lower().startswith(("model name", "hardware", "cpu model")):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    if sys.platform.startswith("win"):
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        except Exception:
            pass
    return platform.processor() or "Unknown processor"


def _memory() -> tuple[int, int]:
    if sys.platform.startswith("linux"):
        try:
            info = {}
            for line in Path("/proc/meminfo").read_text().splitlines():
                k, v = line.split(":", 1)
                info[k] = int(v.strip().split()[0]) * 1024
            return info.get("MemTotal", 0), info.get("MemAvailable", info.get("MemFree", 0))
        except (OSError, ValueError):
            return 0, 0
    if sys.platform.startswith("win"):
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))  # type: ignore[attr-defined]
            return int(st.ullTotalPhys), int(st.ullAvailPhys)
        except Exception:
            return 0, 0
    return 0, 0


def detect_package_managers(os_family: OSFamily) -> list[str]:
    found: list[str] = []
    if os_family == OSFamily.LINUX:
        if shutil.which("apt-get") and shutil.which("dpkg-query"):
            found.append("apt")
        if shutil.which("dnf") or shutil.which("dnf5"):
            found.append("dnf")
        elif shutil.which("rpm"):
            found.append("rpm")
        if shutil.which("flatpak"):
            found.append("flatpak")
        if shutil.which("snap"):
            found.append("snap")
    elif os_family == OSFamily.WINDOWS:
        if shutil.which("winget"):
            found.append("winget")
        found.append("msiexec")
        found.append("powershell")
    return found


def check_network(host: str = "dns.google", port: int = 443, timeout: float = 3.0) -> bool:
    """TCP reachability check. Works through no proxy; treated as a hint only."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        pass
    # Behind an HTTPS proxy direct TCP may be blocked while the network works.
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy:
        try:
            from urllib.parse import urlparse

            u = urlparse(proxy)
            if u.hostname:
                with socket.create_connection((u.hostname, u.port or 8080), timeout=timeout):
                    return True
        except (OSError, ValueError):
            pass
    return False


def detect_system(network_host: str = "dns.google", network_port: int = 443,
                  storage_path: str | None = None, check_net: bool = True) -> SystemInfo:
    fam = current_os_family()
    distro_id, distro_like = "", []
    if fam == OSFamily.LINUX:
        name, version, build, distro_id, distro_like = _linux_os()
    elif fam == OSFamily.WINDOWS:
        name, version, build = _windows_os()
    else:
        name, version, build = platform.system(), platform.release(), platform.version()

    total, avail = _memory()
    sys_drive = storage_path or (os.environ.get("SystemDrive", "C:") + "\\" if fam == OSFamily.WINDOWS else "/")
    try:
        du = shutil.disk_usage(sys_drive)
        st_total, st_free = du.total, du.free
    except OSError:
        st_total = st_free = 0

    return SystemInfo(
        os_family=fam,
        os_name=name,
        os_version=version,
        os_build=build,
        arch=normalize_arch(),
        hostname=platform.node(),
        cpu_model=_cpu_model(),
        cpu_cores=os.cpu_count() or 1,
        ram_total_bytes=total,
        ram_available_bytes=avail,
        host_storage_total=st_total,
        host_storage_free=st_free,
        package_managers=detect_package_managers(fam),
        is_admin=is_admin(),
        network_online=check_network(network_host, network_port) if check_net else False,
        distro_id=distro_id,
        distro_like=distro_like,
        desktop=os.environ.get("XDG_CURRENT_DESKTOP", "") if fam == OSFamily.LINUX else "Windows Shell",
        python_version=platform.python_version(),
    )


def human_bytes(n: int | float | None) -> str:
    if n is None:
        return "—"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"
