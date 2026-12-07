"""Flatpak applications (user and system installations)."""

from __future__ import annotations

import shutil

from ...core.models import CommandSpec, InstalledApp, OperationPreview, UpdateInfo
from ...security.runner import CancelToken, run_simple
from ...security.validation import validate_identifier
from ..base import PackageSource

LIST_COLUMNS = "application,name,version,branch,origin,installation,size,arch"


def parse_size(text: str) -> int | None:
    text = text.replace("\xa0", " ").strip()
    if not text:
        return None
    units = {"bytes": 1, "b": 1, "kb": 1000, "mb": 1000**2, "gb": 1000**3, "tb": 1000**4,
             "kib": 1024, "mib": 1024**2, "gib": 1024**3}
    parts = text.split()
    try:
        if len(parts) == 2:
            return int(float(parts[0].replace(",", ".")) * units.get(parts[1].lower(), 1))
        return int(float(parts[0]))
    except ValueError:
        return None


def parse_flatpak_list(output: str) -> list[dict]:
    rows = []
    for line in output.splitlines():
        p = line.split("\t")
        if len(p) < 6 or "." not in p[0]:
            continue
        p += [""] * (8 - len(p))
        rows.append(dict(app_id=p[0], name=p[1] or p[0], version=p[2], branch=p[3], origin=p[4],
                         installation=p[5] or "system", size=parse_size(p[6]), arch=p[7]))
    return rows


def parse_remote_info_version(output: str) -> str | None:
    for line in output.splitlines():
        s = line.strip()
        if s.lower().startswith("version:"):
            return s.split(":", 1)[1].strip() or None
    return None


class FlatpakSource(PackageSource):
    key = "flatpak"
    label = "Flatpak"
    id_kind = "flatpak"
    supports_install_by_id = True
    supports_updates = True
    supports_download = False

    def available(self) -> bool:
        return shutil.which("flatpak") is not None

    def describe_integrity(self) -> str:
        return "Flatpak verifies every download with the remote's OSTree GPG signature."

    @property
    def scope(self) -> str:
        s = getattr(getattr(self.ctx, "settings", None), "flatpak_scope", "user")
        return "--system" if s == "system" else "--user"

    @property
    def remote(self) -> str:
        r = getattr(getattr(self.ctx, "settings", None), "flatpak_remote", "flathub")
        validate_identifier("remote", r)
        return r

    def list_installed(self, cancel: CancelToken | None = None) -> list[InstalledApp]:
        res = run_simple(["flatpak", "list", "--app", f"--columns={LIST_COLUMNS}"], timeout=120)
        return [self._to_app(r) for r in parse_flatpak_list(res.output)]

    def _to_app(self, r: dict) -> InstalledApp:
        return InstalledApp(
            name=r["name"], version=r["version"] or r["branch"], source=self.key, package_id=r["app_id"],
            publisher=r["origin"], size_bytes=r["size"], can_uninstall=True,
            uninstall_hint=f"flatpak uninstall ({r['installation']})", arch=r["arch"],
            install_location=f"{r['installation']} installation",
            extra={"installation": r["installation"], "origin": r["origin"], "branch": r["branch"]})

    def available_version(self, package_id: str) -> str | None:
        validate_identifier("flatpak", package_id)
        for scope in (self.scope, "--system", "--user"):
            res = run_simple(["flatpak", "remote-info", scope, self.remote, package_id], timeout=120)
            if res.returncode == 0:
                return parse_remote_info_version(res.output) or "available"
        return None

    def preview_install(self, package_id: str, *, silent: bool = False, options: dict | None = None) -> OperationPreview:
        validate_identifier("flatpak", package_id)
        argv = ["flatpak", "install", self.scope, "-y", "--noninteractive", self.remote, package_id]
        pv = OperationPreview(
            title=f"Install {package_id} (Flatpak)",
            summary=f"Install from the '{self.remote}' remote into the {self.scope[2:]} installation. "
                    "Required runtimes are installed automatically.",
            commands=[CommandSpec(argv, f"flatpak install {package_id}", timeout=3600)],
            affected_packages=[package_id],
            needs_admin=False,
            integrity=self.describe_integrity(),
        )
        if self.scope == "--system":
            pv.warnings.append("System-wide installation: your desktop may ask for authorization (polkit).")
        if self.available_version(package_id) is None:
            pv.blocked_reason = (f"'{package_id}' was not found on the '{self.remote}' remote. "
                                 "Check the remote is configured: flatpak remote-add --if-not-exists flathub "
                                 "https://dl.flathub.org/repo/flathub.flatpakrepo")
        return pv

    def preview_install_file(self, path: str) -> OperationPreview:
        flag = "--bundle" if path.endswith(".flatpak") else "--from"
        return OperationPreview(
            title="Install Flatpak from file",
            summary=f"Install {path}",
            commands=[CommandSpec(["flatpak", "install", self.scope, "-y", "--noninteractive", flag, path],
                                  "flatpak install file", timeout=3600)],
            integrity="Flatpak verifies the bundle/ref signature where the file provides one.",
        )

    def preview_uninstall(self, app: InstalledApp, *, silent: bool = False) -> OperationPreview:
        validate_identifier("flatpak", app.package_id)
        inst = app.extra.get("installation", "user")
        scope = "--system" if inst == "system" else "--user"
        return OperationPreview(
            title=f"Remove {app.name}",
            summary=f"Remove the Flatpak application from the {inst} installation. "
                    "Application data in ~/.var/app is kept.",
            commands=[CommandSpec(["flatpak", "uninstall", scope, "-y", "--noninteractive", app.package_id],
                                  f"flatpak uninstall {app.package_id}")],
            affected_packages=[app.package_id],
            warnings=["Unused runtimes are not removed automatically; run 'flatpak uninstall --unused' later."],
        )

    def list_updates(self, cancel: CancelToken | None = None) -> list[UpdateInfo]:
        installed = {a.package_id: a for a in self.list_installed(cancel)}
        updates: dict[str, UpdateInfo] = {}
        for scope in ("--user", "--system"):
            res = run_simple(["flatpak", "remote-ls", scope, "--updates", "--app",
                              "--columns=application,version"], timeout=300)
            for line in res.output.splitlines():
                p = line.split("\t")
                if not p or p[0] not in installed:
                    continue
                cur = installed[p[0]]
                new = p[1] if len(p) > 1 and p[1] else "newer build"
                updates[p[0]] = UpdateInfo(cur.name, self.key, p[0], cur.version, new)
        return list(updates.values())

    def preview_update(self, update: UpdateInfo) -> OperationPreview:
        validate_identifier("flatpak", update.package_id)
        return OperationPreview(
            title=f"Update {update.app_name}",
            summary=f"{update.current_version or '?'} → {update.available_version}",
            commands=[CommandSpec(["flatpak", "update", "-y", "--noninteractive", update.package_id],
                                  f"flatpak update {update.package_id}", timeout=3600)],
            integrity=self.describe_integrity(),
        )

    def usb_export_commands(self, package_id: str, mount_path: str, dest_repo_rel: str) -> list[CommandSpec]:
        """``flatpak create-usb`` - the official offline-transfer mechanism."""
        validate_identifier("flatpak", package_id)
        return [CommandSpec(["flatpak", "create-usb", f"--destination-repo={dest_repo_rel}", mount_path, package_id],
                            f"Export {package_id} for offline install", timeout=3600)]

    def sideload_install_command(self, package_id: str, repo_path: str) -> CommandSpec:
        validate_identifier("flatpak", package_id)
        return CommandSpec(["flatpak", "install", self.scope, "-y", "--noninteractive",
                            f"--sideload-repo={repo_path}", self.remote, package_id],
                           f"Install {package_id} from USB repository", timeout=3600)
