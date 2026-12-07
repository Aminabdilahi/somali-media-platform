"""Windows Package Manager (winget)."""

from __future__ import annotations

import shutil
import sys
import unicodedata

from ...core.models import CommandSpec, InstalledApp, OperationPreview, UpdateInfo
from ...security.runner import CancelToken, run_simple
from ...security.validation import validate_identifier
from ..base import PackageSource

COMMON = ["--disable-interactivity"]


def _display_width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _slice_by_width(line: str, start: int, end: int | None) -> str:
    """Slice *line* by display columns (winget pads using display width)."""
    out, col = [], 0
    for c in line:
        w = 2 if unicodedata.east_asian_width(c) in "WF" else 1
        if col >= start and (end is None or col < end):
            out.append(c)
        col += w
    return "".join(out).strip()


def parse_winget_table(output: str) -> list[dict[str, str]]:
    """Parse winget's fixed-width tables (``list``, ``upgrade``, ``search``)."""
    lines = [line.rstrip() for line in output.replace("\r", "\n").splitlines()]
    # winget prints progress spinners before the table; find the header line.
    hdr_idx = None
    for i, line in enumerate(lines):
        if i + 1 < len(lines) and set(lines[i + 1].strip()) == {"-"} and "Id" in line.split():
            hdr_idx = i
            break
    if hdr_idx is None:
        return []
    header = lines[hdr_idx].lstrip("﻿")
    names = header.split()
    starts: list[int] = []
    pos = 0
    for n in names:
        idx = header.index(n, pos)
        starts.append(_display_width(header[:idx]))
        pos = idx + len(n)
    rows = []
    for line in lines[hdr_idx + 2:]:
        if not line.strip() or set(line.strip()) == {"-"}:
            continue
        if line[0].isdigit() and ("upgrade" in line.lower() or "package" in line.lower()) and "  " not in line:
            continue  # footer such as "3 upgrades available."
        row = {}
        for i, n in enumerate(names):
            end = starts[i + 1] if i + 1 < len(names) else None
            row[n.lower()] = _slice_by_width(line, starts[i], end)
        if row.get("id"):
            rows.append(row)
    return rows


class WingetSource(PackageSource):
    key = "winget"
    label = "winget"
    id_kind = "winget"
    supports_install_by_id = True
    supports_updates = True
    supports_download = True

    def available(self) -> bool:
        return sys.platform.startswith("win") and shutil.which("winget") is not None

    def describe_integrity(self) -> str:
        return ("winget downloads from the publisher's URL recorded in the reviewed community manifest and "
                "verifies the installer's SHA-256 hash before running it.")

    def _agreements(self) -> list[str]:
        s = getattr(self.ctx, "settings", None)
        return ["--accept-source-agreements"] if s and getattr(s, "winget_accept_source_agreements", False) else []

    def list_installed(self, cancel: CancelToken | None = None) -> list[InstalledApp]:
        res = run_simple(["winget", "list", *COMMON, *self._agreements()], timeout=300)
        apps = []
        for r in parse_winget_table(res.output):
            src = r.get("source", "")
            if src not in ("winget", "msstore"):
                continue  # ARP-only entries are reported by the registry source
            apps.append(InstalledApp(
                name=r.get("name", r["id"]), version=r.get("version", ""), source=self.key, package_id=r["id"],
                can_uninstall=True, uninstall_hint=f"winget uninstall ({src})",
                update_available=r.get("available", ""), extra={"winget_source": src}))
        return apps

    def find_installed(self, package_id: str) -> InstalledApp | None:
        validate_identifier("winget", package_id)
        res = run_simple(["winget", "list", "--id", package_id, "--exact", *COMMON, *self._agreements()], timeout=180)
        for r in parse_winget_table(res.output):
            if r["id"].lower() == package_id.lower():
                return InstalledApp(r.get("name", package_id), r.get("version", ""), self.key, r["id"],
                                    can_uninstall=True)
        return None

    def available_version(self, package_id: str) -> str | None:
        validate_identifier("winget", package_id)
        res = run_simple(["winget", "show", "--id", package_id, "--exact", "--source", "winget", *COMMON,
                          *self._agreements()], timeout=180)
        if res.returncode != 0:
            return None
        for line in res.output.splitlines():
            s = line.strip()
            if s.lower().startswith("version:"):
                return s.split(":", 1)[1].strip()
        return "available"

    def _base_install(self, verb: str, package_id: str, silent: bool) -> list[str]:
        argv = ["winget", verb, "--id", package_id, "--exact", "--source", "winget",
                "--accept-package-agreements", *COMMON, *self._agreements()]
        argv.append("--silent" if silent else "--interactive")
        return argv

    def preview_install(self, package_id: str, *, silent: bool = False, options: dict | None = None) -> OperationPreview:
        validate_identifier("winget", package_id)
        version = self.available_version(package_id)
        pv = OperationPreview(
            title=f"Install {package_id} (winget)",
            summary=f"Version {version} from the winget community repository." if version else "",
            commands=[CommandSpec(self._base_install("install", package_id, silent), f"winget install {package_id}")],
            affected_packages=[package_id],
            supports_silent=True,
            integrity=self.describe_integrity(),
            warnings=["By continuing you accept the license agreement of this package "
                      "(passed to winget as --accept-package-agreements). Review it on the publisher's website."],
        )
        if version is None:
            pv.blocked_reason = (f"winget could not find '{package_id}'. If this is the first use of winget, "
                                 "enable 'Accept winget source agreements' in Settings after reviewing them.")
        return pv

    def preview_uninstall(self, app: InstalledApp, *, silent: bool = False) -> OperationPreview:
        validate_identifier("winget", app.package_id)
        argv = ["winget", "uninstall", "--id", app.package_id, "--exact", *COMMON, *self._agreements()]
        argv.append("--silent" if silent else "--interactive")
        return OperationPreview(
            title=f"Remove {app.name}",
            summary="winget runs the uninstaller registered by the application.",
            commands=[CommandSpec(argv, f"winget uninstall {app.package_id}")],
            affected_packages=[app.package_id], supports_silent=True)

    def list_updates(self, cancel: CancelToken | None = None) -> list[UpdateInfo]:
        res = run_simple(["winget", "upgrade", "--source", "winget", *COMMON, *self._agreements()], timeout=300)
        out = []
        for r in parse_winget_table(res.output):
            if r.get("available"):
                out.append(UpdateInfo(r.get("name", r["id"]), self.key, r["id"], r.get("version", ""), r["available"]))
        return out

    def preview_update(self, update: UpdateInfo) -> OperationPreview:
        validate_identifier("winget", update.package_id)
        silent = bool(getattr(getattr(self.ctx, "settings", None), "allow_silent_install", False))
        return OperationPreview(
            title=f"Update {update.app_name}",
            summary=f"{update.current_version} → {update.available_version}",
            commands=[CommandSpec(self._base_install("upgrade", update.package_id, silent),
                                  f"winget upgrade {update.package_id}")],
            integrity=self.describe_integrity(), supports_silent=True)

    def download_commands(self, package_id: str, dest_dir: str, options: dict | None = None) -> list[CommandSpec]:
        validate_identifier("winget", package_id)
        return [CommandSpec(["winget", "download", "--id", package_id, "--exact", "--source", "winget",
                             "--download-directory", dest_dir, "--accept-package-agreements", *COMMON,
                             *self._agreements()],
                            f"Download installer for {package_id} (winget verifies its hash)", timeout=3600)]
