"""AppImage applications in the usual per-user locations."""

from __future__ import annotations

import os
import re
from pathlib import Path

from ...core.models import InstalledApp, OperationPreview
from ...security.runner import CancelToken
from ..base import PackageSource
from .desktop import application_dirs, parse_desktop_entry

_VERSION_RE = re.compile(r"[-_ ]v?(\d+(?:\.\d+)+[A-Za-z0-9.\-]*)")


def appimage_dirs() -> list[Path]:
    home = Path.home()
    return [home / "Applications", home / "AppImages", home / ".local" / "bin", home / "Downloads", Path("/opt")]


def user_appimage_dir() -> Path:
    return Path.home() / "Applications"


def name_version_from_filename(filename: str) -> tuple[str, str]:
    stem = re.sub(r"\.appimage$", "", filename, flags=re.I)
    stem = re.sub(r"[-_.](x86_64|amd64|aarch64|arm64|i686|x64)$", "", stem, flags=re.I)
    m = _VERSION_RE.search(stem)
    if m:
        return stem[: m.start()].replace("_", " ").replace("-", " ").strip() or stem, m.group(1)
    return stem.replace("_", " ").replace("-", " "), ""


def snapcast_desktop_file(appimage: Path) -> Path:
    data_home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", appimage.stem)
    return Path(data_home) / "applications" / f"snapcast-{safe}.desktop"


class AppImageSource(PackageSource):
    key = "appimage"
    label = "AppImage"
    id_kind = ""

    def available(self) -> bool:
        return True

    def list_installed(self, cancel: CancelToken | None = None) -> list[InstalledApp]:
        apps: list[InstalledApp] = []
        seen: set[str] = set()
        for d in appimage_dirs():
            if not d.is_dir():
                continue
            depth_iter = d.glob("*") if d != Path("/opt") else d.glob("*/*")
            for f in depth_iter:
                if cancel:
                    cancel.raise_if_cancelled()
                if not f.is_file() or not f.name.lower().endswith(".appimage"):
                    continue
                real = str(f.resolve())
                if real in seen:
                    continue
                seen.add(real)
                name, version = name_version_from_filename(f.name)
                in_home = Path.home() in f.resolve().parents
                apps.append(InstalledApp(
                    name=name, version=version, source=self.key, package_id=real,
                    install_location=str(f.parent), size_bytes=f.stat().st_size,
                    can_uninstall=in_home,
                    uninstall_hint="Delete the AppImage file" if in_home else "Remove manually (outside your home folder)",
                ))
        return apps

    def find_installed(self, package_id: str) -> InstalledApp | None:
        p = Path(package_id)
        if not p.is_file():
            return None
        name, version = name_version_from_filename(p.name)
        return InstalledApp(name, version, self.key, str(p), can_uninstall=True)

    def preview_uninstall(self, app: InstalledApp, *, silent: bool = False) -> OperationPreview:
        p = Path(app.package_id)
        pv = OperationPreview(
            title=f"Remove {app.name}",
            summary=f"AppImages are single files. SnapCast will delete:\n{p}",
            affected_packages=[str(p)],
            warnings=["Application settings in your home folder are kept."],
            actions=[(f"Delete {p.name}", lambda: self.remove_file(app))],
        )
        desktop = snapcast_desktop_file(p)
        if desktop.exists():
            pv.summary += f"\nand the launcher it created: {desktop}"
        if not app.can_uninstall or Path.home() not in p.resolve().parents:
            pv.blocked_reason = "Only AppImages inside your home folder can be removed by SnapCast."
        elif not p.name.lower().endswith(".appimage"):
            pv.blocked_reason = "Refusing to delete a file that is not an AppImage."
        return pv

    def remove_file(self, app: InstalledApp) -> None:
        p = Path(app.package_id)
        if Path.home() not in p.resolve().parents or not p.name.lower().endswith(".appimage"):
            raise PermissionError("Refusing to delete this file.")
        p.unlink()
        self.post_uninstall(app)

    def post_uninstall(self, app: InstalledApp) -> None:
        desktop = snapcast_desktop_file(Path(app.package_id))
        try:
            if desktop.exists() and "X-SnapCast-Managed=true" in desktop.read_text(encoding="utf-8"):
                desktop.unlink()
        except OSError:
            pass


class DesktopEntrySource(PackageSource):
    """Locally installed launchers (``~/.local/share/applications``) that no
    package manager owns. Informational: SnapCast cannot know how to remove
    them safely."""

    key = "desktop"
    label = "Desktop entry"

    def available(self) -> bool:
        return True

    def list_installed(self, cancel: CancelToken | None = None) -> list[InstalledApp]:
        user_dir = application_dirs()[0]
        apps = []
        if not user_dir.is_dir():
            return apps
        for f in sorted(user_dir.glob("*.desktop")):
            if f.name.startswith("snapcast-"):
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            e = parse_desktop_entry(text, str(f))
            if not e or e.no_display or e.hidden:
                continue
            # Skip exports of flatpak/snap/appimage tools; those are listed elsewhere.
            if any(k in e.exec for k in ("flatpak run", "/snap/bin/", ".AppImage", ".appimage")):
                continue
            apps.append(InstalledApp(name=e.name, version="", source=self.key, package_id=str(f),
                                     install_location=str(f.parent), can_uninstall=False,
                                     uninstall_hint="Manual (no package manager owns this application)",
                                     extra={"exec": e.exec}))
        return apps
