"""Snap packages."""

from __future__ import annotations

import os
import shutil

from ...core.models import CommandSpec, InstalledApp, OperationPreview, UpdateInfo
from ...security.runner import CancelToken, run_simple
from ...security.validation import validate_identifier
from ..base import PackageSource

SYSTEM_SNAP_NOTES = {"base", "core", "snapd", "gadget", "kernel"}
SYSTEM_SNAP_PREFIXES = ("core", "gnome-", "gtk-common-themes", "kde-frameworks", "bare", "snapd",
                        "mesa-", "gpu-", "cups")


def parse_snap_table(output: str) -> list[dict[str, str]]:
    """Parse ``snap list`` / ``snap refresh --list`` style column tables."""
    lines = [line for line in output.splitlines() if line.strip()]
    if not lines or not lines[0].startswith("Name"):
        return []
    header = lines[0]
    cols = header.split()
    starts = [header.index(c) for c in cols]
    rows = []
    for line in lines[1:]:
        row = {}
        for i, c in enumerate(cols):
            end = starts[i + 1] if i + 1 < len(cols) else None
            row[c.lower()] = line[starts[i]:end].strip() if end else line[starts[i]:].strip()
        # Columns may shift if a value is wider than its header; fall back to split.
        parts = line.split()
        if len(parts) >= len(cols) and row.get("name") != parts[0]:
            row = {c.lower(): parts[i] for i, c in enumerate(cols[:-1])}
            row[cols[-1].lower()] = " ".join(parts[len(cols) - 1:])
        rows.append(row)
    return rows


class SnapSource(PackageSource):
    key = "snap"
    label = "Snap"
    id_kind = "snap"
    supports_install_by_id = True
    supports_updates = True
    supports_download = True

    def available(self) -> bool:
        return shutil.which("snap") is not None

    def describe_integrity(self) -> str:
        return "snapd verifies every snap against signed assertions from the Snap Store."

    def list_installed(self, cancel: CancelToken | None = None) -> list[InstalledApp]:
        res = run_simple(["snap", "list"], timeout=120)
        apps = []
        for r in parse_snap_table(res.output):
            notes = set(r.get("notes", "").split(","))
            is_system = bool(notes & SYSTEM_SNAP_NOTES) or r["name"].startswith(SYSTEM_SNAP_PREFIXES)
            apps.append(InstalledApp(
                name=r["name"], version=r.get("version", ""), source=self.key, package_id=r["name"],
                publisher=r.get("publisher", "").rstrip("✓*"), is_application=not is_system,
                can_uninstall=not (notes & {"snapd", "core", "base", "gadget", "kernel"}),
                uninstall_hint="snap remove", install_location=f"/snap/{r['name']}",
                extra={"revision": r.get("rev", ""), "tracking": r.get("tracking", ""), "notes": r.get("notes", "")}))
        return apps

    def find_installed(self, package_id: str) -> InstalledApp | None:
        validate_identifier("snap", package_id)
        res = run_simple(["snap", "list", package_id], timeout=60)
        rows = parse_snap_table(res.output) if res.returncode == 0 else []
        return InstalledApp(rows[0]["name"], rows[0].get("version", ""), self.key, rows[0]["name"],
                            can_uninstall=True) if rows else None

    def available_version(self, package_id: str) -> str | None:
        validate_identifier("snap", package_id)
        res = run_simple(["snap", "info", package_id], timeout=120)
        if res.returncode != 0:
            return None
        for line in res.output.splitlines():
            s = line.strip()
            if s.startswith("latest/stable:"):
                v = s.split(":", 1)[1].strip().split()
                return v[0] if v and v[0] not in ("^", "--") else "available"
        return "available"

    def preview_install(self, package_id: str, *, silent: bool = False, options: dict | None = None) -> OperationPreview:
        validate_identifier("snap", package_id)
        argv = ["snap", "install", package_id]
        pv = OperationPreview(
            title=f"Install {package_id} (Snap)",
            summary="Install from the Snap Store (stable channel).",
            commands=[], needs_admin=True, integrity=self.describe_integrity(),
            affected_packages=[package_id])
        if options and options.get("classic"):
            argv.append("--classic")
            pv.warnings.append("This snap uses classic confinement: it has full access to your system, "
                               "like a traditionally packaged application.")
        pv.commands = [CommandSpec(argv, f"snap install {package_id}", needs_admin=True)]
        if self.available_version(package_id) is None:
            pv.blocked_reason = f"'{package_id}' was not found in the Snap Store."
        return pv

    def preview_install_file(self, path: str) -> OperationPreview:
        assertion = path[:-5] + ".assert" if path.endswith(".snap") else ""
        pv = OperationPreview(title="Install snap from file", summary=path, needs_admin=True)
        if assertion and os.path.exists(assertion):
            pv.commands = [
                CommandSpec(["snap", "ack", assertion], "Import snap assertion", needs_admin=True),
                CommandSpec(["snap", "install", path], "snap install (verified)", needs_admin=True),
            ]
            pv.integrity = "Verified with the store-signed assertion file shipped next to the snap."
        else:
            pv.blocked_reason = ("This .snap has no matching .assert file, so its origin cannot be verified. "
                                 "SnapCast will not install unverified snaps. Download snaps with "
                                 "SnapCast's Downloads page, which saves the assertion too.")
        return pv

    def preview_uninstall(self, app: InstalledApp, *, silent: bool = False) -> OperationPreview:
        validate_identifier("snap", app.package_id)
        pv = OperationPreview(
            title=f"Remove {app.name}",
            summary="snapd keeps an automatic snapshot of the snap's data for 31 days.",
            commands=[CommandSpec(["snap", "remove", app.package_id], f"snap remove {app.package_id}",
                                  needs_admin=True)],
            affected_packages=[app.package_id], needs_admin=True)
        if not app.can_uninstall:
            pv.blocked_reason = "This is a core/system snap required by other snaps."
        return pv

    def list_updates(self, cancel: CancelToken | None = None) -> list[UpdateInfo]:
        installed = {a.package_id: a.version for a in self.list_installed(cancel)}
        res = run_simple(["snap", "refresh", "--list"], timeout=300)
        return [UpdateInfo(r["name"], self.key, r["name"], installed.get(r["name"], ""), r.get("version", ""))
                for r in parse_snap_table(res.output)]

    def preview_update(self, update: UpdateInfo) -> OperationPreview:
        validate_identifier("snap", update.package_id)
        return OperationPreview(
            title=f"Update {update.app_name}",
            summary=f"{update.current_version} → {update.available_version}",
            commands=[CommandSpec(["snap", "refresh", update.package_id], f"snap refresh {update.package_id}",
                                  needs_admin=True)],
            needs_admin=True, integrity=self.describe_integrity())

    def download_commands(self, package_id: str, dest_dir: str, options: dict | None = None) -> list[CommandSpec]:
        validate_identifier("snap", package_id)
        return [CommandSpec(["snap", "download", package_id], f"Download {package_id}.snap + assertion",
                            cwd=dest_dir, timeout=3600)]
