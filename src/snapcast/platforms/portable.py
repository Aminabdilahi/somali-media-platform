"""Portable applications that SnapCast deployed to this computer.

Deployments are tracked in the USB database per host, and always live under
SnapCast's per-user host directory, so removal can be done safely by deleting
exactly the directory SnapCast created - never anything else.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from ..core.models import InstalledApp, OperationPreview
from ..core.paths import host_data_dir, is_within
from ..security.runner import CancelToken
from .base import PackageSource


def portable_root() -> Path:
    return host_data_dir() / "Portable"


class PortableDeploymentSource(PackageSource):
    key = "portable"
    label = "SnapCast portable"

    def available(self) -> bool:
        return self.ctx is not None and getattr(self.ctx, "db", None) is not None

    def list_installed(self, cancel: CancelToken | None = None) -> list[InstalledApp]:
        apps = []
        for d in self.ctx.db.deployments_for_host():
            p = Path(d["path"])
            if not p.exists():
                continue
            size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size
            apps.append(InstalledApp(
                name=d["app_name"], version="", source=self.key, package_id=str(p), install_location=str(p),
                size_bytes=size, can_uninstall=True, uninstall_hint="Delete the deployed portable folder",
                extra={"library_item": d.get("library_item")}))
        return apps

    def find_installed(self, package_id: str) -> InstalledApp | None:
        return next((a for a in self.list_installed() if a.package_id == package_id), None)

    def preview_uninstall(self, app: InstalledApp, *, silent: bool = False) -> OperationPreview:
        p = Path(app.package_id)
        pv = OperationPreview(
            title=f"Remove {app.name}",
            summary=f"Delete the portable application folder SnapCast created:\n{p}",
            affected_packages=[str(p)],
            warnings=["Any files you saved inside this folder will be deleted."],
            actions=[(f"Delete {p}", lambda: self._remove(app))],
        )
        if not is_within(p, portable_root()) or p.resolve() == portable_root().resolve():
            pv.blocked_reason = "This folder is outside SnapCast's portable directory; refusing to delete it."
        return pv

    def _remove(self, app: InstalledApp) -> None:
        p = Path(app.package_id)
        if not is_within(p, portable_root()) or p.resolve() == portable_root().resolve():
            raise PermissionError("Refusing to delete outside the portable directory.")
        shutil.rmtree(p) if p.is_dir() else p.unlink()
        self.ctx.db.remove_deployment(str(p))
        _remove_shortcut(app.name)


def _remove_shortcut(name: str) -> None:
    from .shortcuts import remove_shortcut

    remove_shortcut(name)
