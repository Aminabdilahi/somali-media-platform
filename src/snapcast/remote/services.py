"""SnapCast services a remote helper can use during an approved session.

Read services return data straight away. Write services are only *resolved* here
(turned into the same requests the local pages use); the user interface then shows
the usual review dialog to the person at the computer, who decides.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..core.errors import SnapCastError
from ..detection.system_info import human_bytes
from .agent import ServiceRequest

MAX_APPS = 2000


def _app_dict(a) -> dict[str, Any]:
    return {"key": a.key, "name": a.name, "version": a.version, "publisher": a.publisher, "source": a.source,
            "size": human_bytes(a.size_bytes) if a.size_bytes else "", "can_uninstall": a.can_uninstall,
            "update": a.update_available or ""}


def run_read(ctx, req: ServiceRequest) -> Any:
    if req.action == "system.info":
        s = ctx.system
        return {
            "os": f"{s.os_name} {s.os_version}".strip(), "arch": s.arch.value, "hostname": s.hostname,
            "cpu": s.cpu_model, "cores": s.cpu_cores, "ram": human_bytes(s.ram_total_bytes),
            "ram_free": human_bytes(s.ram_available_bytes), "disk_free": human_bytes(s.host_storage_free),
            "disk_total": human_bytes(s.host_storage_total),
            "admin": s.is_admin, "network": s.network_online, "package_managers": list(s.package_managers),
        }
    if req.action == "apps.list":
        if not ctx.scanner.last:
            ctx.scanner.scan()
        apps = sorted(ctx.scanner.last.applications, key=lambda a: a.name.lower())[:MAX_APPS]
        return {"apps": [_app_dict(a) for a in apps]}
    if req.action == "catalog.list":
        out = []
        for app in ctx.catalog.apps(ctx.system.os_family):
            methods = ctx.catalog.install_methods(app, ctx.sources)
            if methods:
                out.append({"id": app["id"], "name": app["name"], "category": app.get("category", ""),
                            "methods": [{"source": m.source_key, "label": m.label} for m in methods]})
        return {"apps": out}
    if req.action == "updates.check":
        chk = ctx.updater.check()
        return {"updates": [{"key": u.key, "name": u.app_name, "current": u.current_version,
                             "available": u.available_version, "source": u.source} for u in chk.updates],
                "errors": chk.errors}
    raise SnapCastError(f"Unknown service: {req.action}")


@dataclass
class WriteTarget:
    kind: str            # install | uninstall | update | backup
    description: str     # shown to the person at the computer
    target: Any          # InstallRequest | InstalledApp | UpdateInfo | BackupRequest


def _installed(ctx, key: str):
    if not ctx.scanner.last:
        ctx.scanner.scan()
    for a in ctx.scanner.last.apps:
        if a.key == key:
            return a
    raise SnapCastError("That application is no longer installed on this computer.")


def resolve_write(ctx, req: ServiceRequest) -> WriteTarget:
    p = req.params
    if req.action == "apps.install":
        from ..installer.engine import InstallRequest

        app = ctx.catalog.get(str(p.get("catalog_id", "")))
        if not app:
            raise SnapCastError("That application is not in the SnapCast catalog.")
        methods = {m.source_key: m for m in ctx.catalog.install_methods(app, ctx.sources)}
        source = str(p.get("source") or next(iter(methods), ""))
        if source not in methods:
            raise SnapCastError(f"{app['name']} can't be installed with {source or 'any package manager'} here.")
        return WriteTarget("install", f"install {app['name']} ({methods[source].label})",
                           InstallRequest(app["name"], catalog_id=app["id"], source_key=source))
    if req.action == "apps.uninstall":
        a = _installed(ctx, str(p.get("key", "")))
        if not a.can_uninstall:
            raise SnapCastError(f"{a.name} has no supported uninstaller.")
        return WriteTarget("uninstall", f"remove {a.name}", a)
    if req.action == "updates.apply":
        key = str(p.get("key", ""))
        pending = ctx.updater.cached or ctx.updater.check().updates
        for u in pending:
            if u.key == key:
                return WriteTarget("update", f"update {u.app_name} to {u.available_version}", u)
        raise SnapCastError("That update is no longer available. Check for updates again.")
    if req.action == "backup.create":
        from ..backup.engine import BackupRequest

        a = _installed(ctx, str(p.get("key", "")))
        catalog_id = a.extra.get("catalog_id")
        opts = ctx.backup.options_for(a, catalog_id)
        return WriteTarget("backup", f"back up {a.name} to the SnapCast drive",
                           BackupRequest(a, catalog_id, a.name, package_reference=opts.package_reference,
                                         configuration=any(ex for _, _, ex in opts.config_paths),
                                         portable=bool(opts.portable_path)))
    raise SnapCastError(f"Unknown service: {req.action}")
