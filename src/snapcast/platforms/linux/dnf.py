"""Fedora/RHEL family: RPM + DNF (dnf4 or dnf5)."""

from __future__ import annotations

import re
import shutil

from ...core.models import CommandSpec, InstalledApp, OperationPreview, UpdateInfo
from ...security.runner import CancelToken, run_simple
from ...security.validation import validate_identifier
from ..base import PackageSource
from .desktop import load_entries, system_desktop_files

RPM_QF = "%{NAME}\\t%{EPOCHNUM}:%{VERSION}-%{RELEASE}\\t%{ARCH}\\t%{SIZE}\\t%{VENDOR}\\t%{SUMMARY}\\n"
_ARCHES = {"x86_64", "noarch", "i686", "aarch64", "armv7hl", "ppc64le", "s390x", "src"}


def parse_rpm_qa(output: str) -> list[dict]:
    rows = []
    for line in output.splitlines():
        p = line.split("\t")
        if len(p) < 6 or p[0].startswith("gpg-pubkey"):
            continue
        version = p[1][2:] if p[1].startswith("0:") else p[1]
        try:
            size = int(p[3])
        except ValueError:
            size = None
        rows.append(dict(name=p[0], version=version, arch=p[2], size=size,
                         vendor="" if p[4] == "(none)" else p[4], summary=p[5]))
    return rows


def parse_check_update(output: str) -> list[tuple[str, str, str]]:
    """Return (name, new_version, repo) from ``dnf check-update`` output."""
    out = []
    for line in output.splitlines():
        if not line or line.startswith((" ", "Last metadata", "Obsoleting", "Security:")):
            if line.startswith("Obsoleting"):
                break
            continue
        parts = line.split()
        if len(parts) != 3 or "." not in parts[0]:
            continue
        name, arch = parts[0].rsplit(".", 1)
        if arch not in _ARCHES:
            continue
        out.append((name, parts[1], parts[2]))
    return out


_TXN_ROW = re.compile(r"^\s+(?P<name>[A-Za-z0-9_+.\-]+)\s+(?P<arch>\S+)\s+(?P<ver>\S+)\s+(?P<repo>\S+)\s+\S+")


def parse_transaction(output: str) -> tuple[list[str], list[str]]:
    installs, removals = [], []
    mode = None
    for line in output.splitlines():
        low = line.strip().lower()
        if low.startswith(("installing", "upgrading", "installing dependencies", "installing weak")):
            mode = "i"
            continue
        if low.startswith(("removing", "erasing", "removing dependent", "removing unused")):
            mode = "r"
            continue
        if low.startswith(("transaction summary", "transaction summary:")):
            break
        m = _TXN_ROW.match(line)
        if m and mode:
            (installs if mode == "i" else removals).append(f"{m['name']} {m['ver']}")
    return installs, removals


class DnfSource(PackageSource):
    key = "dnf"
    label = "DNF (rpm)"
    id_kind = "dnf"
    supports_install_by_id = True
    supports_updates = True
    supports_download = True

    @property
    def dnf(self) -> str:
        return shutil.which("dnf") or shutil.which("dnf5") or "dnf"

    def available(self) -> bool:
        return bool(shutil.which("rpm") and (shutil.which("dnf") or shutil.which("dnf5")))

    def describe_integrity(self) -> str:
        return "Packages are verified by DNF using the repository's GPG signing keys."

    def list_installed(self, cancel: CancelToken | None = None) -> list[InstalledApp]:
        rows = parse_rpm_qa(run_simple(["rpm", "-qa", "--queryformat", RPM_QF], timeout=120).output)
        files = system_desktop_files()
        display: dict[str, str] = {}
        if files:
            res = run_simple(["rpm", "-qf", "--queryformat", "%{NAME}\\n", *files], timeout=120)
            entries = {e.path: e for e in load_entries()}
            for path, owner in zip(files, res.output.splitlines(), strict=False):
                owner = owner.strip()
                if not owner or " " in owner:   # "file ... is not owned by any package"
                    continue
                e = entries.get(path)
                if e and not e.no_display and owner not in display:
                    display[owner] = e.name
        apps = []
        for r in rows:
            if cancel:
                cancel.raise_if_cancelled()
            apps.append(InstalledApp(
                name=display.get(r["name"], r["name"]), version=r["version"], source=self.key,
                package_id=r["name"], publisher=r["vendor"], size_bytes=r["size"],
                is_application=r["name"] in display, can_uninstall=True, uninstall_hint="dnf remove",
                arch=r["arch"], extra={"summary": r["summary"]}))
        return apps

    def find_installed(self, package_id: str) -> InstalledApp | None:
        validate_identifier("dnf", package_id)
        res = run_simple(["rpm", "-q", "--queryformat", RPM_QF, package_id], timeout=60)
        rows = parse_rpm_qa(res.output) if res.returncode == 0 else []
        if not rows:
            return None
        r = rows[0]
        return InstalledApp(r["name"], r["version"], self.key, r["name"], publisher=r["vendor"], can_uninstall=True)

    def available_version(self, package_id: str) -> str | None:
        validate_identifier("dnf", package_id)
        res = run_simple([self.dnf, "repoquery", "-q", "--latest-limit", "1", "--qf", "%{version}-%{release}\\n",
                          package_id], timeout=180)
        lines = [line.strip() for line in res.output.splitlines() if line.strip()]
        return lines[-1] if res.returncode == 0 and lines else None

    def resolve_id(self, candidates: list[str]) -> str | None:
        for c in candidates:
            if self.available_version(c):
                return c
        return None

    def _preview(self, verb: str, target: str, title: str, needs_confirm_word: str) -> OperationPreview:
        sim = run_simple([self.dnf, verb, "--assumeno", target], timeout=300)
        installs, removals = parse_transaction(sim.output)
        pv = OperationPreview(
            title=title,
            summary="",
            commands=[CommandSpec([self.dnf, verb, "-y", target], f"dnf {verb} {target}", needs_admin=True)],
            needs_admin=True,
        )
        if verb == "remove":
            pv.affected_packages = removals
            pv.summary = f"{len(removals)} package(s) will be removed."
            if len(removals) > 1:
                pv.warnings.append("Dependent packages will also be removed: " + ", ".join(removals[:30]))
            if "protected" in sim.output.lower():
                pv.blocked_reason = "DNF refuses: the package is protected by the system."
        else:
            pv.affected_packages = installs
            pv.summary = f"{len(installs)} package(s) will be {needs_confirm_word}."
            pv.integrity = self.describe_integrity()
            if removals:
                pv.warnings.append("This will REMOVE: " + ", ".join(removals))
        if not pv.blocked_reason and ("No match for argument" in sim.output or "Error:" in sim.output) and \
                not (installs or removals):
            pv.blocked_reason = "DNF reported a problem:\n" + "\n".join(sim.output.strip().splitlines()[-12:])
        return pv

    def preview_install(self, package_id: str, *, silent: bool = False, options: dict | None = None) -> OperationPreview:
        validate_identifier("dnf", package_id)
        return self._preview("install", package_id, f"Install {package_id} (DNF)", "installed")

    def preview_install_file(self, path: str) -> OperationPreview:
        pv = self._preview("install", path, "Install local .rpm package", "installed")
        pv.integrity = ("Local .rpm file: checksum verified against the USB library record; "
                        "DNF additionally checks the package GPG signature if the key is imported.")
        return pv

    def preview_uninstall(self, app: InstalledApp, *, silent: bool = False) -> OperationPreview:
        validate_identifier("dnf", app.package_id)
        return self._preview("remove", app.package_id, f"Remove {app.name}", "removed")

    def refresh_metadata_command(self) -> CommandSpec:
        return CommandSpec([self.dnf, "makecache"], "Refresh DNF metadata", needs_admin=True, timeout=900)

    def list_updates(self, cancel: CancelToken | None = None) -> list[UpdateInfo]:
        res = run_simple([self.dnf, "check-update", "-q"], timeout=600)
        if res.returncode not in (0, 100):
            return []
        installed = {}
        for r in parse_rpm_qa(run_simple(["rpm", "-qa", "--queryformat", RPM_QF], timeout=120).output):
            installed[r["name"]] = r["version"]
        return [UpdateInfo(n, self.key, n, installed.get(n, ""), v) for n, v, _ in parse_check_update(res.output)]

    def preview_update(self, update: UpdateInfo) -> OperationPreview:
        validate_identifier("dnf", update.package_id)
        return self._preview("upgrade", update.package_id, f"Update {update.app_name}", "upgraded")

    def download_commands(self, package_id: str, dest_dir: str, options: dict | None = None) -> list[CommandSpec]:
        validate_identifier("dnf", package_id)
        return [CommandSpec([self.dnf, "download", "--destdir", dest_dir, package_id],
                            f"Download {package_id}.rpm", timeout=1800)]
