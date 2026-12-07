"""Portable directory layout.

SnapCast never hard-codes absolute paths. The *home* directory (``SnapCast/`` on
the USB drive) is located at start-up by searching for the ``.snapcast`` marker
file, so drive-letter changes on Windows and mount-point changes on Linux are
handled transparently. Every other path is derived from the home directory.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .errors import UnsafePathError

MARKER_NAME = ".snapcast"
ENV_HOME = "SNAPCAST_HOME"

LIBRARY_CATEGORIES = [
    "Browsers",
    "Development",
    "Graphics",
    "Multimedia",
    "Office",
    "Security",
    "Communication",
    "File Management",
    "Education",
    "Utilities",
]

DATA_DIRS = [
    "Core",
    "Engine",
    "Database",
    "Installers",
    "Backups",
    "Configurations",
    "Logs",
    "Cache",
    "Settings",
    "Manifests",
]


@dataclass(frozen=True)
class Layout:
    home: Path

    # --- well-known locations --------------------------------------------------
    @property
    def marker(self) -> Path:
        return self.home / MARKER_NAME

    @property
    def database_file(self) -> Path:
        return self.home / "Database" / "snapcast.db"

    @property
    def software(self) -> Path:
        return self.home / "Software"

    def software_for(self, os_family: str) -> Path:
        return self.software / ("Windows" if os_family == "windows" else "Linux")

    @property
    def installers(self) -> Path:
        return self.home / "Installers"

    @property
    def backups(self) -> Path:
        return self.home / "Backups"

    @property
    def configurations(self) -> Path:
        return self.home / "Configurations"

    @property
    def logs(self) -> Path:
        return self.home / "Logs"

    @property
    def cache(self) -> Path:
        return self.home / "Cache"

    @property
    def settings_file(self) -> Path:
        return self.home / "Settings" / "settings.json"

    @property
    def manifests(self) -> Path:
        return self.home / "Manifests"

    @property
    def catalog_file(self) -> Path:
        return self.manifests / "catalog.json"

    # --- helpers ---------------------------------------------------------------
    def ensure(self) -> None:
        """Create the directory structure (idempotent)."""
        self.home.mkdir(parents=True, exist_ok=True)
        for d in DATA_DIRS:
            (self.home / d).mkdir(exist_ok=True)
        for osdir in ("Windows", "Linux"):
            for cat in LIBRARY_CATEGORIES:
                (self.software / osdir / cat).mkdir(parents=True, exist_ok=True)
        marker = self.read_marker()
        if not marker.get("drive_id"):
            # Missing, unreadable, or a template shipped with the portable
            # distribution: every drive gets its own identity on first run.
            write_marker(self.home)

    def read_marker(self) -> dict:
        try:
            return json.loads(self.marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    @property
    def drive_id(self) -> str:
        return str(self.read_marker().get("drive_id", ""))

    def relative(self, path: Path | str) -> str:
        """Return *path* relative to home (stored in the DB so it survives remounts)."""
        p = Path(path).resolve()
        return p.relative_to(self.home.resolve()).as_posix()

    def resolve_relative(self, rel: str) -> Path:
        """Turn a stored relative path back into an absolute one, refusing escapes."""
        return safe_join(self.home, rel)


def write_marker(home: Path) -> None:
    data = {
        "product": "SnapCast USB Manager",
        "drive_id": str(uuid.uuid4()),
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "layout_version": 1,
    }
    (home / MARKER_NAME).write_text(json.dumps(data, indent=2), encoding="utf-8")


def safe_join(root: Path, *parts: str) -> Path:
    """Join *parts* onto *root* and guarantee the result stays inside *root*.

    Rejects absolute components, ``..`` traversal and symlink escapes.
    """
    root_r = Path(root).resolve()
    candidate = root_r
    for part in parts:
        if part is None or part == "":
            continue
        pp = Path(part)
        if pp.is_absolute() or pp.drive:
            raise UnsafePathError(f"Absolute path not allowed here: {part}")
        candidate = candidate / pp
    resolved = candidate.resolve()
    if resolved != root_r and root_r not in resolved.parents:
        raise UnsafePathError(f"Path escapes the allowed directory: {candidate}")
    return resolved


def is_within(path: Path | str, root: Path | str) -> bool:
    p = Path(path).resolve()
    r = Path(root).resolve()
    return p == r or r in p.parents


def _search_up(start: Path, max_levels: int = 4) -> Path | None:
    cur = start.resolve()
    for _ in range(max_levels + 1):
        if (cur / MARKER_NAME).is_file():
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def discover_home(explicit: str | None = None) -> Path:
    """Locate the SnapCast home directory.

    Order: explicit argument, ``SNAPCAST_HOME``, next to the frozen executable,
    next to the launcher script, and finally a development root inside the
    source checkout (never the user's profile, to remain portable).
    """
    if explicit:
        return Path(explicit).resolve()
    env = os.environ.get(ENV_HOME)
    if env:
        return Path(env).resolve()

    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).parent)
    if sys.argv and sys.argv[0]:
        candidates.append(Path(sys.argv[0]).resolve().parent)
    candidates.append(Path(__file__).resolve().parent)

    for c in candidates:
        found = _search_up(c)
        if found:
            return found

    # Development fallback: <checkout>/.devroot/SnapCast
    pkg_root = Path(__file__).resolve().parents[3]
    return (pkg_root / ".devroot" / "SnapCast").resolve()


_layout: Layout | None = None


def get_layout(explicit: str | None = None) -> Layout:
    global _layout
    if _layout is None or explicit:
        _layout = Layout(discover_home(explicit))
    return _layout


def set_layout(layout: Layout) -> None:
    """Used by tests and by drive re-detection."""
    global _layout
    _layout = layout


def host_data_dir(app: str = "SnapCast") -> Path:
    """Per-user directory on the *host* (used only for host-side helper state
    and portable applications that the user chose to deploy to this computer)."""
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / app
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / app.lower()


def host_config_dir(app: str = "SnapCast") -> Path:
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / app
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / app.lower()
