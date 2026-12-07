"""Shared data models used across engines and the UI."""

from __future__ import annotations

import enum
from dataclasses import asdict, dataclass, field
from typing import Any


class OSFamily(str, enum.Enum):
    WINDOWS = "windows"
    LINUX = "linux"
    UNKNOWN = "unknown"


class Arch(str, enum.Enum):
    X64 = "x64"
    X86 = "x86"
    ARM64 = "arm64"
    ARM = "arm"
    UNKNOWN = "unknown"


@dataclass
class SystemInfo:
    os_family: OSFamily
    os_name: str
    os_version: str
    os_build: str
    arch: Arch
    hostname: str
    cpu_model: str
    cpu_cores: int
    ram_total_bytes: int
    ram_available_bytes: int
    host_storage_total: int
    host_storage_free: int
    package_managers: list[str]
    is_admin: bool
    network_online: bool
    distro_id: str = ""          # e.g. "ubuntu", "fedora" (Linux only)
    distro_like: list[str] = field(default_factory=list)
    desktop: str = ""
    python_version: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["os_family"] = self.os_family.value
        d["arch"] = self.arch.value
        return d


@dataclass
class DriveInfo:
    root: str                 # SnapCast home directory on the drive
    mount_point: str          # drive letter or mount point
    device: str               # device node / volume name where known
    filesystem: str
    removable: bool | None    # None = could not determine
    total_bytes: int
    free_bytes: int
    drive_id: str             # stable UUID from the drive marker file
    label: str = ""


@dataclass
class InstalledApp:
    """One application as discovered by a scanner source."""

    name: str
    version: str
    source: str               # source key: "registry", "winget", "apt", "flatpak", ...
    package_id: str           # identifier understood by the source (pkg name, winget id, ...)
    publisher: str = ""
    install_location: str = ""
    size_bytes: int | None = None
    is_application: bool = True     # False for libraries / system packages
    can_uninstall: bool = False
    uninstall_hint: str = ""        # human-readable description of the uninstall method
    update_available: str = ""      # newer version string, if known
    arch: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.source}:{self.package_id}"


@dataclass
class CommandSpec:
    """A command to run. Always an argv list - never a shell string."""

    argv: list[str]
    description: str
    needs_admin: bool = False
    timeout: float | None = 3600
    env: dict[str, str] | None = None
    cwd: str | None = None
    ok_returncodes: tuple[int, ...] = (0,)


@dataclass
class OperationPreview:
    """What will happen if the user confirms an operation."""

    title: str
    summary: str
    commands: list[CommandSpec] = field(default_factory=list)
    affected_packages: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    needs_admin: bool = False
    supports_silent: bool = False
    integrity: str = ""        # human-readable integrity status
    blocked_reason: str = ""   # non-empty => operation cannot proceed
    # In-process steps run after ``commands`` (file copies, deletions of files
    # SnapCast itself manages). Each is (description, callable).
    actions: list[tuple[str, Any]] = field(default_factory=list)


@dataclass
class OperationResult:
    ok: bool
    message: str
    detail: str = ""
    verified: bool | None = None    # post-operation verification outcome


@dataclass
class UpdateInfo:
    app_name: str
    source: str
    package_id: str
    current_version: str
    available_version: str
    release_notes_url: str = ""

    @property
    def key(self) -> str:
        return f"{self.source}:{self.package_id}"
