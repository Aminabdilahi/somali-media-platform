"""Host-side record of SnapCast drives the user trusts.

Automatic launch from removable media is a classic malware vector, which is
why Windows and Linux disable autorun. SnapCast's helper therefore never runs
anything from a drive the user has not explicitly authorized on *this*
computer, and re-checks the launcher's SHA-256 every time: if the program on
the drive changed since authorization, it asks again.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import hashlib
import sys

from ..core.paths import host_config_dir


_BUNDLE_SUFFIXES = {"", ".exe", ".dll", ".so", ".pyd", ".zip", ".pyz", ".py"}


def _drive_home(launcher: Path) -> Path:
    """The SnapCast folder (the one holding ``.snapcast``) containing *launcher*."""
    for d in [launcher.parent, *launcher.parent.parents]:
        if (d / ".snapcast").is_file():
            return d
    return launcher.parent


def fingerprint(launcher: Path) -> str:
    """SHA-256 over everything that runs when SnapCast starts from a drive:
    the launcher, the engine source (source mode) and the platform's program
    bundle (frozen mode: executables, libraries and Python archives)."""
    home = _drive_home(launcher)
    files = {launcher}
    engine = home / "Engine"
    if engine.is_dir():
        files.update(engine.rglob("*.py"))
    core = home / "Core" / ("windows" if sys.platform.startswith("win") else "linux")
    if core.is_dir():
        files.update(f for f in core.rglob("*") if f.is_file() and not f.is_symlink()
                     and (f.suffix.lower() in _BUNDLE_SUFFIXES or ".so." in f.name))
    h = hashlib.sha256()
    for f in sorted(files, key=lambda f: f.relative_to(home).as_posix()):
        h.update(f.relative_to(home).as_posix().encode() + b"\0")
        with open(f, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
    return h.hexdigest()


def store_path() -> Path:
    return host_config_dir("SnapCastHelper") / "authorized_drives.json"


class AuthorizationStore:
    def __init__(self, path: Path | None = None):
        self.path = path or store_path()

    def load(self) -> dict[str, dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self, data: dict[str, dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
        if os.name != "nt":
            os.chmod(self.path, 0o600)

    def authorize(self, drive_id: str, launcher: Path, *, auto_launch: bool, label: str = "") -> None:
        data = self.load()
        data[drive_id] = {
            "launcher_sha256": fingerprint(launcher),
            "launcher_name": launcher.name,
            "auto_launch": auto_launch,
            "label": label,
            "authorized_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self.save(data)

    def revoke(self, drive_id: str) -> None:
        data = self.load()
        data.pop(drive_id, None)
        self.save(data)

    def status(self, drive_id: str, launcher: Path | None) -> str:
        """'unknown' | 'changed' | 'trusted' | 'trusted-auto'."""
        rec = self.load().get(drive_id)
        if not rec or launcher is None:
            return "unknown"
        try:
            if fingerprint(launcher) != rec.get("launcher_sha256"):
                return "changed"
        except OSError:
            return "unknown"
        return "trusted-auto" if rec.get("auto_launch") else "trusted"
