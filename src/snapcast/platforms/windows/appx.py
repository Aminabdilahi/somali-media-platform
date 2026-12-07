"""Microsoft Store / MSIX packages via PowerShell's Appx module."""

from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from ...core.models import CommandSpec, InstalledApp, OperationPreview
from ...security.privileges import powershell_exe
from ...security.runner import CancelToken, run_simple
from ...security.validation import ps_quote, validate_identifier
from ..base import PackageSource

LIST_SCRIPT = (
    "Get-AppxPackage | Where-Object { -not $_.IsFramework -and -not $_.IsResourcePackage -and "
    "$_.SignatureKind -ne 'System' -and -not $_.NonRemovable } | "
    "Select-Object Name, PackageFullName, Version, Publisher, InstallLocation, SignatureKind, Architecture | "
    "ConvertTo-Json -Compress"
)


def parse_appx_json(text: str) -> list[dict]:
    text = text.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    return [data] if isinstance(data, dict) else list(data)


def manifest_display_name(install_location: str) -> str | None:
    try:
        tree = ET.parse(Path(install_location) / "AppxManifest.xml")
    except (OSError, ET.ParseError):
        return None
    for el in tree.iter():
        if el.tag.endswith("DisplayName") and el.text and not el.text.startswith("ms-resource:"):
            return el.text.strip()
    return None


def humanize(name: str) -> str:
    last = name.split(".")[-1]
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", last)


def ps(script: str) -> list[str]:
    return [powershell_exe(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script]


class AppxSource(PackageSource):
    key = "msstore"
    label = "Microsoft Store / MSIX"
    id_kind = "appx"

    def available(self) -> bool:
        return sys.platform.startswith("win")

    def list_installed(self, cancel: CancelToken | None = None) -> list[InstalledApp]:
        res = run_simple(ps(LIST_SCRIPT), timeout=300)
        apps = []
        for d in parse_appx_json(res.output):
            if cancel:
                cancel.raise_if_cancelled()
            loc = d.get("InstallLocation") or ""
            name = manifest_display_name(loc) or humanize(d.get("Name", ""))
            arch_map = {0: "x86", 5: "arm", 9: "x64", 11: "neutral", 12: "arm64"}
            apps.append(InstalledApp(
                name=name, version=str(d.get("Version", "")), source=self.key, package_id=d["PackageFullName"],
                publisher=_publisher_cn(d.get("Publisher", "")), install_location=loc, can_uninstall=True,
                uninstall_hint="Remove-AppxPackage (current user)",
                arch=arch_map.get(d.get("Architecture"), str(d.get("Architecture", ""))),
                extra={"signature": d.get("SignatureKind"), "family": d.get("Name")}))
        return apps

    def find_installed(self, package_id: str) -> InstalledApp | None:
        validate_identifier("appx", package_id)
        script = (f"Get-AppxPackage | Where-Object {{ $_.PackageFullName -eq {ps_quote(package_id)} }} | "
                  "Select-Object Name, PackageFullName, Version | ConvertTo-Json -Compress")
        rows = parse_appx_json(run_simple(ps(script), timeout=120).output)
        if not rows:
            return None
        return InstalledApp(rows[0].get("Name", ""), str(rows[0].get("Version", "")), self.key, package_id)

    def preview_uninstall(self, app: InstalledApp, *, silent: bool = False) -> OperationPreview:
        validate_identifier("appx", app.package_id)
        script = f"$ErrorActionPreference='Stop'; Remove-AppxPackage -Package {ps_quote(app.package_id)}"
        return OperationPreview(
            title=f"Remove {app.name}",
            summary="Removes the app for the current user. Its app data is deleted by Windows.",
            commands=[CommandSpec(ps(script), f"Remove-AppxPackage {app.package_id}")],
            affected_packages=[app.package_id],
            warnings=["Windows deletes this app's local data when it is removed."])

    def preview_install_file(self, path: str) -> OperationPreview:
        script = f"$ErrorActionPreference='Stop'; Add-AppxPackage -Path {ps_quote(path)}"
        return OperationPreview(
            title="Install MSIX package",
            summary=path,
            commands=[CommandSpec(ps(script), "Add-AppxPackage")],
            integrity="Windows requires MSIX packages to carry a trusted signature and verifies it during install.")


def _publisher_cn(publisher: str) -> str:
    m = re.search(r"CN=([^,]+)", publisher or "")
    return m.group(1).strip('"') if m else publisher
