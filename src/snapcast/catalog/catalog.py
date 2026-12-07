"""Software catalog: metadata for applications SnapCast can install, download
or back up. The catalog lives on the USB drive (``Manifests/catalog.json``) so
users can extend it; the built-in copy is only used to seed a new drive."""

from __future__ import annotations

import json
import logging
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.models import OSFamily
from ..platforms.base import PackageSource, package_ref
from ..security.runner import CancelToken
from ..security.validation import is_valid_identifier

log = logging.getLogger(__name__)

DEFAULT_CATALOG = Path(__file__).with_name("default_catalog.json")

CATALOG_CATEGORIES = [
    "Browsers", "Programming and Development", "Graphic Design", "Video Editing", "Audio Production",
    "Multimedia", "Office Applications", "Cybersecurity Tools", "System Utilities", "Communication",
    "File Management", "Education",
]

# Catalog category -> USB library folder (Software/<OS>/<folder>)
LIBRARY_FOLDER = {
    "Browsers": "Browsers",
    "Programming and Development": "Development",
    "Graphic Design": "Graphics",
    "Video Editing": "Multimedia",
    "Audio Production": "Multimedia",
    "Multimedia": "Multimedia",
    "Office Applications": "Office",
    "Cybersecurity Tools": "Security",
    "System Utilities": "Utilities",
    "Communication": "Communication",
    "File Management": "File Management",
    "Education": "Education",
}

LINUX_PREFERENCE = ["apt", "dnf", "flatpak", "snap"]
WINDOWS_PREFERENCE = ["winget"]

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._\-]{0,63}$")


@dataclass
class InstallMethod:
    source_key: str
    label: str
    candidates: list[str]
    options: dict[str, Any]


CATALOG_MANAGERS = ("apt", "dnf", "flatpak", "snap", "winget")


def validate_entry(app: dict[str, Any], kinds: dict[str, str] | None = None) -> list[str]:
    """Return a list of problems with a catalog entry (empty when it is usable).

    ``kinds`` maps a package-manager key to its identifier-validation pattern; the
    catalog's own managers are always known, extra package sources add their own.
    """
    known = {m: m for m in CATALOG_MANAGERS}
    known.update({k: v for k, v in (kinds or {}).items() if v})
    problems = []
    if not isinstance(app.get("id"), str) or not _ID_RE.match(app["id"]):
        problems.append(f"invalid id {app.get('id')!r}")
    if not app.get("name"):
        problems.append("missing name")
    for mgr, _ in (app.get("packages") or {}).items():
        ids, _opts = package_ref(app["packages"], mgr)
        kind = known.get(mgr)
        if kind is None:
            problems.append(f"unknown package manager {mgr!r}")
            continue
        for pid in ids:
            if not is_valid_identifier(kind, pid):
                problems.append(f"invalid {mgr} id {pid!r}")
    for dl in app.get("downloads") or []:
        url = str(dl.get("url", ""))
        if not url.startswith("https://"):
            problems.append(f"download URL must be https: {url}")
        if dl.get("sha256") and not re.fullmatch(r"[0-9a-fA-F]{64}", dl["sha256"]):
            problems.append("malformed sha256")
    return problems


class CatalogService:
    def __init__(self, ctx):
        self.ctx = ctx

    @property
    def file(self) -> Path:
        return self.ctx.layout.catalog_file

    def ensure_file(self) -> None:
        if not self.file.exists():
            self.file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(DEFAULT_CATALOG, self.file)

    def load(self) -> tuple[int, list[str]]:
        """Load the drive's catalog into the database. Returns (count, problems)."""
        self.ensure_file()
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            origin = "usb"
        except (OSError, ValueError) as e:
            log.error("catalog on drive unreadable (%s); using built-in catalog", e)
            data = json.loads(DEFAULT_CATALOG.read_text(encoding="utf-8"))
            origin = "builtin"
        problems: list[str] = []
        keep: set[str] = set()
        kinds = {k: getattr(src, "id_kind", "") for k, src in (self.ctx.sources or {}).items()}
        for app in data.get("apps", []):
            errs = validate_entry(app, kinds)
            if errs:
                problems.append(f"{app.get('id', '?')}: " + "; ".join(errs))
                continue
            self.ctx.db.upsert_catalog_app(app, origin=origin)
            keep.add(app["id"])
        self.ctx.db.delete_catalog_apps_except(keep)
        for p in problems:
            log.warning("catalog entry skipped: %s", p)
        return len(keep), problems

    def apps(self, os_family: OSFamily | None = None) -> list[dict[str, Any]]:
        apps = self.ctx.db.catalog_apps()
        if os_family:
            apps = [a for a in apps if os_family.value in a["os"]]
        return apps

    def get(self, app_id: str) -> dict[str, Any] | None:
        return self.ctx.db.catalog_app(app_id)

    def install_methods(self, app: dict[str, Any], sources: dict[str, PackageSource]) -> list[InstallMethod]:
        """Installation channels usable on this host, in preference order."""
        order = WINDOWS_PREFERENCE if self.ctx.system.os_family == OSFamily.WINDOWS else LINUX_PREFERENCE
        out = []
        for key in order:
            src = sources.get(key)
            if not src or not src.supports_install_by_id:
                continue
            ids, opts = package_ref(app.get("packages", {}), key)
            if ids:
                out.append(InstallMethod(key, src.label, ids, opts))
        return out

    def match_installed(self, app: dict[str, Any], installed_keys: set[str]) -> str | None:
        """Return the installed key ("source:pkg") matching this catalog app, if any."""
        for mgr in app.get("packages", {}):
            ids, _ = package_ref(app["packages"], mgr)
            for pid in ids:
                for key in (f"{mgr}:{pid}",):
                    if key in installed_keys:
                        return key
                    lowered = {k.lower(): k for k in installed_keys}
                    if key.lower() in lowered:
                        return lowered[key.lower()]
        return None

    def refresh_verified_version(self, app: dict[str, Any], sources: dict[str, PackageSource],
                                 cancel: CancelToken | None = None) -> tuple[str, str] | None:
        """Ask the preferred trusted channel for the latest version and record it."""
        for m in self.install_methods(app, sources):
            if cancel:
                cancel.raise_if_cancelled()
            src = sources[m.source_key]
            for pid in m.candidates:
                try:
                    v = src.available_version(pid)
                except Exception:  # noqa: BLE001 - network or tool failure: try next channel
                    log.debug("version lookup failed for %s via %s", pid, m.source_key, exc_info=True)
                    v = None
                if v:
                    self.ctx.db.set_verified_version(app["id"], v, f"{m.label} ({pid})")
                    return v, m.source_key
        return None

    def downloads_for_host(self, app: dict[str, Any]) -> list[dict[str, Any]]:
        sysinfo = self.ctx.system
        return [d for d in app.get("downloads", [])
                if d.get("os") == sysinfo.os_family.value and d.get("arch", "any") in ("any", sysinfo.arch.value)]

    @staticmethod
    def library_folder(category: str) -> str:
        return LIBRARY_FOLDER.get(category, "Utilities")
