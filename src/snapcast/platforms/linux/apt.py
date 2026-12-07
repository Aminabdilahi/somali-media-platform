"""Debian/Ubuntu/Mint: dpkg + APT."""

from __future__ import annotations

import re
import shutil

from ...core.models import CommandSpec, InstalledApp, OperationPreview, UpdateInfo
from ...security.runner import CancelToken, run_simple
from ...security.validation import validate_identifier
from ..base import PackageSource
from .desktop import load_entries, system_desktop_files

DPKG_FORMAT = ("${Package}\\t${Version}\\t${Architecture}\\t${Installed-Size}\\t${Maintainer}\\t"
               "${db:Status-Abbrev}\\t${binary:Summary}\\n")

_UPGRADABLE = re.compile(r"^(?P<name>[^/\s]+)/\S+\s+(?P<new>\S+)\s+(?P<arch>\S+)\s+\[upgradable from: (?P<old>[^\]]+)\]")
_SIM_INST = re.compile(r"^Inst (?P<name>\S+)(?: \[(?P<old>[^\]]+)\])? \((?P<new>\S+)")
_SIM_REMV = re.compile(r"^Remv (?P<name>\S+)")


def parse_dpkg_query(output: str) -> list[dict]:
    rows = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        name, version, arch, size_kb, maint, status, summary = parts[:7]
        if not status.startswith("ii"):
            continue
        try:
            size = int(size_kb) * 1024 if size_kb else None
        except ValueError:
            size = None
        rows.append(dict(name=name, version=version, arch=arch, size=size,
                         maintainer=maint, summary=summary))
    return rows


def parse_dpkg_search(output: str) -> dict[str, str]:
    """``dpkg-query -S`` output -> {desktop_file: package}."""
    owners: dict[str, str] = {}
    for line in output.splitlines():
        if ": " not in line or line.startswith("dpkg-query:"):
            continue
        pkgs, path = line.split(": ", 1)
        pkg = pkgs.split(",")[0].strip().split(":")[0]
        owners[path.strip()] = pkg
    return owners


def parse_upgradable(output: str) -> list[tuple[str, str, str]]:
    out = []
    for line in output.splitlines():
        m = _UPGRADABLE.match(line.strip())
        if m:
            out.append((m["name"], m["old"].strip(), m["new"]))
    return out


def parse_simulation(output: str) -> tuple[list[str], list[str]]:
    installs, removals = [], []
    for line in output.splitlines():
        m = _SIM_INST.match(line)
        if m:
            installs.append(f"{m['name']} {m['new']}" + (f" (upgrade from {m['old']})" if m["old"] else ""))
            continue
        m = _SIM_REMV.match(line)
        if m:
            removals.append(m["name"])
    return installs, removals


def parse_policy_candidate(output: str) -> str | None:
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("Candidate:"):
            v = line.split(":", 1)[1].strip()
            return None if v in ("(none)", "") else v
    return None


class AptSource(PackageSource):
    key = "apt"
    label = "APT (deb)"
    id_kind = "apt"
    supports_install_by_id = True
    supports_updates = True
    supports_download = True

    def available(self) -> bool:
        return bool(shutil.which("dpkg-query") and shutil.which("apt-get"))

    def describe_integrity(self) -> str:
        return "Packages are verified by APT using the repository's GPG signing keys."

    def list_installed(self, cancel: CancelToken | None = None) -> list[InstalledApp]:
        res = run_simple(["dpkg-query", "-W", "-f", DPKG_FORMAT], timeout=120)
        rows = parse_dpkg_query(res.output)
        # Map .desktop files to their owning package to tell apps from libraries.
        owners: dict[str, str] = {}
        files = system_desktop_files()
        if files:
            owners = parse_dpkg_search(run_simple(["dpkg-query", "-S", *files], timeout=120).output)
        entries = {e.path: e for e in load_entries()}
        display: dict[str, str] = {}
        for path, pkg in owners.items():
            e = entries.get(path)
            if e and not e.no_display and pkg not in display:
                display[pkg] = e.name
        apps = []
        for r in rows:
            if cancel:
                cancel.raise_if_cancelled()
            is_app = r["name"] in display
            apps.append(InstalledApp(
                name=display.get(r["name"], r["name"]),
                version=r["version"],
                source=self.key,
                package_id=r["name"],
                publisher=r["maintainer"],
                size_bytes=r["size"],
                is_application=is_app,
                can_uninstall=True,
                uninstall_hint="apt-get remove",
                arch=r["arch"],
                extra={"summary": r["summary"]},
            ))
        return apps

    def find_installed(self, package_id: str) -> InstalledApp | None:
        validate_identifier("apt", package_id)
        res = run_simple(["dpkg-query", "-W", "-f", DPKG_FORMAT, package_id], timeout=60)
        rows = parse_dpkg_query(res.output)
        if not rows:
            return None
        r = rows[0]
        return InstalledApp(name=r["name"], version=r["version"], source=self.key, package_id=r["name"],
                            publisher=r["maintainer"], size_bytes=r["size"], can_uninstall=True, arch=r["arch"])

    def resolve_id(self, candidates: list[str]) -> str | None:
        for c in candidates:
            if self.available_version(c):
                return c
        return None

    def available_version(self, package_id: str) -> str | None:
        validate_identifier("apt", package_id)
        return parse_policy_candidate(run_simple(["apt-cache", "policy", package_id], timeout=60).output)

    # -- install ---------------------------------------------------------------
    def _install_preview(self, target: str, title: str) -> OperationPreview:
        sim = run_simple(["apt-get", "install", "-s", "-y", target], timeout=180)
        installs, removals = parse_simulation(sim.output)
        pv = OperationPreview(
            title=title,
            summary=f"{len(installs)} package(s) will be installed or upgraded.",
            commands=[CommandSpec(["apt-get", "install", "-y", target], f"apt-get install {target}", needs_admin=True)],
            affected_packages=installs,
            needs_admin=True,
            integrity=self.describe_integrity() if not target.startswith("/") else
            "Local .deb file: checksum verified against the USB library record.",
        )
        if removals:
            pv.warnings.append("This will REMOVE: " + ", ".join(removals))
        if sim.returncode != 0:
            pv.blocked_reason = "APT cannot satisfy this installation:\n" + _tail(sim.output)
        return pv

    def preview_install(self, package_id: str, *, silent: bool = False, options: dict | None = None) -> OperationPreview:
        validate_identifier("apt", package_id)
        return self._install_preview(package_id, f"Install {package_id} (APT)")

    def preview_install_file(self, path: str) -> OperationPreview:
        return self._install_preview(path, "Install local .deb package")

    # -- uninstall -------------------------------------------------------------
    def preview_uninstall(self, app: InstalledApp, *, silent: bool = False) -> OperationPreview:
        validate_identifier("apt", app.package_id)
        sim = run_simple(["apt-get", "remove", "-s", app.package_id], timeout=180)
        _, removals = parse_simulation(sim.output)
        pv = OperationPreview(
            title=f"Remove {app.name}",
            summary=f"{len(removals)} package(s) will be removed. Configuration files are kept (no purge).",
            commands=[CommandSpec(["apt-get", "remove", "-y", app.package_id], f"apt-get remove {app.package_id}",
                                  needs_admin=True)],
            affected_packages=removals,
            needs_admin=True,
        )
        others = [r for r in removals if r != app.package_id]
        if others:
            pv.warnings.append(f"{len(others)} dependent package(s) will also be removed: " + ", ".join(others[:30]))
        if "essential" in sim.output.lower() and "WARNING" in sim.output:
            pv.blocked_reason = "APT reports that essential system packages would be removed. Refusing."
        elif sim.returncode != 0:
            pv.blocked_reason = "APT cannot remove this package:\n" + _tail(sim.output)
        if len(others) > 25:
            pv.warnings.append("Removing this package affects many others. Review the list carefully.")
        return pv

    # -- updates ---------------------------------------------------------------
    def refresh_metadata_command(self) -> CommandSpec:
        return CommandSpec(["apt-get", "update"], "Refresh APT package lists", needs_admin=True, timeout=900)

    def list_updates(self, cancel: CancelToken | None = None) -> list[UpdateInfo]:
        res = run_simple(["apt", "list", "--upgradable"], timeout=180)
        return [UpdateInfo(name, self.key, name, old, new) for name, old, new in parse_upgradable(res.output)]

    def preview_update(self, update: UpdateInfo) -> OperationPreview:
        validate_identifier("apt", update.package_id)
        pv = self._install_preview(update.package_id, f"Update {update.app_name}")
        pv.commands = [CommandSpec(["apt-get", "install", "--only-upgrade", "-y", update.package_id],
                                   f"apt-get upgrade {update.package_id}", needs_admin=True)]
        return pv

    # -- download --------------------------------------------------------------
    def download_commands(self, package_id: str, dest_dir: str, options: dict | None = None) -> list[CommandSpec]:
        validate_identifier("apt", package_id)
        return [CommandSpec(["apt-get", "download", package_id], f"Download {package_id}.deb", cwd=dest_dir,
                            timeout=1800)]


def _tail(text: str, n: int = 15) -> str:
    return "\n".join(text.strip().splitlines()[-n:])
