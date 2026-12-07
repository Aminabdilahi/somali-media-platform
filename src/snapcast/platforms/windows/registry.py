"""Installed programs from the Windows "Uninstall" registry keys (Apps & Features)."""

from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path

from ...core.models import CommandSpec, InstalledApp, OperationPreview
from ...security.runner import CancelToken
from ..base import PackageSource
from .cmdline import msi_product_code, parse_uninstall_string

log = logging.getLogger(__name__)

UNINSTALL_PATH = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"


def entry_is_listable(values: dict) -> bool:
    """Apply the same filtering rules Apps & Features uses."""
    if not values.get("DisplayName"):
        return False
    if int(values.get("SystemComponent") or 0) == 1:
        return False
    if values.get("ParentKeyName") or values.get("ParentDisplayName"):
        return False  # patches / sub-components
    if str(values.get("ReleaseType", "")).lower() in ("update", "hotfix", "security update", "service pack"):
        return False
    return bool(values.get("UninstallString") or values.get("QuietUninstallString")
                or int(values.get("WindowsInstaller") or 0) == 1)


def build_uninstall(values: dict, key_name: str, *, silent: bool, hive: str) -> tuple[list[CommandSpec], str, bool]:
    """Return (commands, method_description, supports_silent)."""
    needs_admin = hive == "HKLM"
    is_msi = int(values.get("WindowsInstaller") or 0) == 1
    product = msi_product_code(key_name) if is_msi else None
    if product is None and "msiexec" in str(values.get("UninstallString", "")).lower():
        product = msi_product_code(values.get("UninstallString", ""))
    if product:
        argv = ["msiexec.exe", "/x", product, "/norestart"]
        if silent:
            argv.append("/qn")
        return ([CommandSpec(argv, f"Windows Installer uninstall {product}", needs_admin=needs_admin,
                             ok_returncodes=(0, 1605, 3010))],
                "Windows Installer (msiexec /x)", True)
    quiet = values.get("QuietUninstallString")
    source = quiet if (silent and quiet) else values.get("UninstallString") or quiet
    argv = parse_uninstall_string(str(source or ""))
    if not argv:
        return [], "No uninstall command registered", False
    return ([CommandSpec(argv, f"Run uninstaller {Path(argv[0]).name}", needs_admin=needs_admin,
                         ok_returncodes=(0, 3010))],
            "Publisher's uninstaller" + (" (quiet mode registered by the publisher)" if silent and quiet else ""),
            bool(quiet))


class RegistrySource(PackageSource):
    key = "registry"
    label = "Windows Programs"
    id_kind = ""

    def available(self) -> bool:
        return sys.platform.startswith("win")

    def _iter_keys(self):
        import winreg  # type: ignore[import-not-found]

        targets = [
            ("HKLM", winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY, "64"),
            ("HKLM", winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY, "32"),
            ("HKCU", winreg.HKEY_CURRENT_USER, 0, "user"),
        ]
        for hive_name, hive, view, view_name in targets:
            try:
                root = winreg.OpenKey(hive, UNINSTALL_PATH, 0, winreg.KEY_READ | view)
            except OSError:
                continue
            with root:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(root, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(root, sub) as k:
                            values = {}
                            j = 0
                            while True:
                                try:
                                    name, val, _ = winreg.EnumValue(k, j)
                                except OSError:
                                    break
                                values[name] = val
                                j += 1
                    except OSError:
                        continue
                    yield hive_name, view_name, sub, values

    def list_installed(self, cancel: CancelToken | None = None) -> list[InstalledApp]:
        apps: dict[str, InstalledApp] = {}
        for hive, view, sub, v in self._iter_keys():
            if cancel:
                cancel.raise_if_cancelled()
            if not entry_is_listable(v):
                continue
            pid = f"{hive}\\{view}\\{sub}"
            size = v.get("EstimatedSize")
            app = InstalledApp(
                name=str(v.get("DisplayName")).strip(),
                version=str(v.get("DisplayVersion") or ""),
                source=self.key,
                package_id=pid,
                publisher=str(v.get("Publisher") or ""),
                install_location=str(v.get("InstallLocation") or "").strip('"'),
                size_bytes=int(size) * 1024 if isinstance(size, int) else None,
                can_uninstall=int(v.get("NoRemove") or 0) != 1,
                uninstall_hint="Windows Installer" if int(v.get("WindowsInstaller") or 0) == 1 else "Publisher's uninstaller",
                arch="x86" if view == "32" else ("x64" if view == "64" else ""),
                extra={"hive": hive, "key": sub, "values": {k: v[k] for k in (
                    "UninstallString", "QuietUninstallString", "WindowsInstaller", "DisplayIcon") if k in v}},
            )
            dedupe = f"{app.name.lower()}|{app.version}"
            apps.setdefault(dedupe, app)
        return list(apps.values())

    def find_installed(self, package_id: str) -> InstalledApp | None:
        for a in self.list_installed():
            if a.package_id == package_id:
                return a
        return None

    def preview_uninstall(self, app: InstalledApp, *, silent: bool = False) -> OperationPreview:
        values = app.extra.get("values", {})
        hive = app.extra.get("hive", "HKLM")
        cmds, method, supports_silent = build_uninstall(values, app.extra.get("key", ""), silent=silent, hive=hive)
        pv = OperationPreview(
            title=f"Remove {app.name}",
            summary=f"Method: {method}.",
            commands=cmds,
            affected_packages=[f"{app.name} {app.version}".strip()],
            needs_admin=hive == "HKLM",
            supports_silent=supports_silent,
        )
        if not cmds:
            pv.blocked_reason = "The application did not register an uninstall command."
        elif cmds[0].argv[0].lower() not in ("msiexec.exe",) and not os.path.exists(cmds[0].argv[0]):
            pv.blocked_reason = f"The registered uninstaller was not found: {cmds[0].argv[0]}"
        elif not app.can_uninstall:
            pv.blocked_reason = "The publisher marked this program as not removable (NoRemove)."
        if not silent:
            pv.warnings.append("The publisher's uninstaller window will open. Follow its prompts.")
        return pv


def looks_like_guid(s: str) -> bool:
    return bool(re.fullmatch(r"\{[0-9A-Fa-f\-]{36}\}", s))
