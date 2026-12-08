"""Backup and restore.

SnapCast is explicit about what a backup contains. A backup is made of one or
more *components*:

``package-reference``  Record of the package manager and package id so the
                       application can be **reinstalled** from its trusted
                       channel. Optionally includes an offline copy of the
                       package (``.deb``/``.rpm``/``.snap``+assertion, winget
                       installer, or a Flatpak USB repository).
``installer``          The original installer file from the USB library.
``configuration``      Selected configuration files (from the catalog's list
                       of known-safe paths), with credentials excluded.
``portable``           A complete copy of a portable application. This is the
                       only kind that is a genuine copy of the application
                       itself.

Copying an installed program's folder does **not** recreate an installation
(registry entries, services, shared libraries and package-database records
would be missing), so SnapCast never offers that.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..core.errors import (CancelledError, IncompatibleBackupError, InsufficientStorageError, IntegrityError,
                           SnapCastError)
from ..core.models import InstalledApp, OperationResult
from ..core.paths import is_within, safe_join
from ..platforms.base import package_ref
from ..security import runner
from ..security.integrity import sha256_file
from ..security.runner import CancelToken
from ..security.validation import sanitize_filename
from .configs import collect, resolve_token

log = logging.getLogger(__name__)

FORMAT = "snapcast-backup"
FORMAT_VERSION = 1
Output = Callable[[str], None]

KIND_LABELS = {
    "package-reference": "Reinstallable package reference",
    "offline-package": "Offline package copy",
    "installer": "Original installer",
    "configuration": "Configuration files",
    "portable": "Complete portable application",
}

FILE_FORMATS = {".deb": "deb", ".rpm": "rpm", ".snap": "snap", ".exe": "exe", ".msi": "msi", ".msix": "msix",
                ".msixbundle": "msix", ".appimage": "appimage", ".zip": "portable-zip", ".flatpak": "flatpak-bundle"}


@dataclass
class BackupOptions:
    """What can be backed up for an application on this computer."""
    app_name: str
    catalog_id: str | None
    package_reference: bool = False
    package_reference_note: str = ""
    offline_package: bool = False
    offline_note: str = ""
    library_items: list[dict] = field(default_factory=list)
    config_paths: list[tuple[str, Path, bool]] = field(default_factory=list)  # token, path, exists
    portable_path: str | None = None


@dataclass
class BackupRequest:
    app: InstalledApp | None
    catalog_id: str | None
    name: str
    package_reference: bool = True
    offline_package: bool = False
    library_item_id: int | None = None
    configuration: bool = False
    portable: bool = False
    include_sensitive: bool = False


@dataclass
class RestoreCheck:
    compatible: bool
    reasons: list[str] = field(default_factory=list)
    methods: list[tuple[str, str]] = field(default_factory=list)   # (key, description)
    missing: list[str] = field(default_factory=list)
    config_targets: list[tuple[str, str, bool]] = field(default_factory=list)  # token, resolved, exists
    can_restore_configs: bool = False
    config_note: str = ""


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def dir_size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


class BackupEngine:
    def __init__(self, ctx):
        self.ctx = ctx

    @property
    def root(self) -> Path:
        return self.ctx.layout.backups

    # ------------------------------------------------------------- options
    def options_for(self, app: InstalledApp | None, catalog_id: str | None) -> BackupOptions:
        cat = self.ctx.catalog.get(catalog_id) if catalog_id else None
        name = app.name if app else (cat["name"] if cat else "Application")
        opts = BackupOptions(name, catalog_id)
        src = self.ctx.sources.get(app.source) if app else None
        if app and src and src.supports_install_by_id:
            opts.package_reference = True
            opts.package_reference_note = f"Reinstall {app.package_id} through {src.label}."
        elif cat and self.ctx.catalog.install_methods(cat, self.ctx.sources):
            opts.package_reference = True
            opts.package_reference_note = "Reinstall through the catalog's trusted channels."
        else:
            opts.package_reference_note = ("This application was not installed through a package manager SnapCast "
                                           "can reinstall from.")
        if app and src and (src.supports_download or src.key == "flatpak"):
            opts.offline_package = True
            opts.offline_note = {"flatpak": "Exports the app and its runtime with 'flatpak create-usb'.",
                                 "snap": "Downloads the .snap with its signed assertion.",
                                 "winget": "Downloads the installer; winget verifies its hash.",
                                 }.get(src.key, f"Downloads the package file with {src.label}.")
        else:
            opts.offline_note = "No offline package download is available for this source."
        if catalog_id:
            opts.library_items = [i for i in self.ctx.db.library_items() if i.get("app_id") == catalog_id]
        if cat:
            for token in cat.get("configs", {}).get(self.ctx.system.os_family.value, []):
                try:
                    p = resolve_token(token)
                except KeyError:
                    continue
                opts.config_paths.append((token, p, p.exists()))
        if app and app.source == "portable":
            opts.portable_path = app.package_id
        return opts

    # -------------------------------------------------------------- create
    def create(self, req: BackupRequest, cancel: CancelToken | None = None, on_output: Output | None = None) -> dict:
        out = on_output or (lambda s: None)
        self.ctx.require_drive()
        opts = self.options_for(req.app, req.catalog_id)
        bid = str(uuid.uuid4())
        folder = f"{utc_stamp()}_{sanitize_filename(req.name, 'app')[:40].replace(' ', '_')}_{bid[:8]}"
        final = safe_join(self.root, folder)
        work = safe_join(self.root, f".partial-{bid}")
        if final.exists():
            raise SnapCastError("Backup destination already exists; refusing to overwrite.")

        # Space estimate for the parts whose size is known in advance.
        estimate = 1024 * 1024       # manifest and metadata, even when nothing else is copied
        lib_item = self.ctx.db.library_item(req.library_item_id) if req.library_item_id else None
        if lib_item:
            estimate += lib_item["size"]
        if req.configuration:
            estimate += sum(dir_size(p) for _, p, ex in opts.config_paths if ex)
        if req.portable and opts.portable_path:
            estimate += dir_size(Path(opts.portable_path))
        self._ensure_space(estimate)

        sysinfo = self.ctx.system
        manifest: dict[str, Any] = {
            "format": FORMAT, "format_version": FORMAT_VERSION, "id": bid,
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "kinds": [],
            "app": {
                "name": req.name, "catalog_id": req.catalog_id,
                "version": req.app.version if req.app else "",
                "source": req.app.source if req.app else "",
                "package_id": req.app.package_id if req.app else "",
                "publisher": req.app.publisher if req.app else "",
            },
            "origin": {"os_family": sysinfo.os_family.value, "os_name": sysinfo.os_name,
                       "os_version": sysinfo.os_version, "distro_id": sysinfo.distro_id,
                       "arch": sysinfo.arch.value, "hostname": sysinfo.hostname,
                       "package_managers": sysinfo.package_managers},
            "reinstall": [],
            "configs": [],
            "skipped": [],
            "files": [],
            "notes": [],
        }
        work.mkdir(parents=True)
        try:
            if req.package_reference and opts.package_reference:
                self._add_reference(manifest, req)
            if req.offline_package and opts.offline_package and req.app:
                self._add_offline(manifest, req.app, work, cancel, out)
            if lib_item:
                self._add_installer(manifest, lib_item, work, cancel, out)
            if req.configuration:
                self._add_configs(manifest, opts, work, req.include_sensitive, cancel, out)
            if req.portable and opts.portable_path:
                self._add_portable(manifest, Path(opts.portable_path), work, cancel, out)
            if not manifest["kinds"]:
                raise SnapCastError("Nothing was selected that can be backed up for this application.")
            manifest["notes"].append(self._honesty_note(manifest["kinds"]))
            out("Computing checksums…")
            for f in sorted(p for p in work.rglob("*") if p.is_file()):
                if cancel:
                    cancel.raise_if_cancelled()
                manifest["files"].append({"path": f.relative_to(work).as_posix(), "size": f.stat().st_size,
                                          "sha256": sha256_file(f, cancel)})
            (work / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            os.replace(work, final)
        except BaseException as e:
            shutil.rmtree(work, ignore_errors=True)
            if isinstance(e, OSError) and getattr(e, "errno", None) == 28:
                raise InsufficientStorageError("The USB drive ran out of space during the backup. "
                                               "The incomplete backup was removed.") from e
            if isinstance(e, OSError) and not self.ctx.drive_present():
                from ..core.errors import DriveDisconnectedError

                raise DriveDisconnectedError("The USB drive was disconnected during the backup.") from e
            raise
        size = dir_size(final)
        self.ctx.db.add_backup(manifest, self.ctx.layout.relative(final), size)
        self.ctx.db.log_activity("backup", req.name, "ok", f"{', '.join(manifest['kinds'])} → {folder}",
                                 sysinfo.os_name)
        out(f"Backup saved to Backups/{folder}")
        return manifest

    def _ensure_space(self, needed: int) -> None:
        free = shutil.disk_usage(self.ctx.layout.home).free
        reserve = self.ctx.settings.min_free_space_mb * 1024 * 1024
        if needed + reserve > free:
            from ..detection.system_info import human_bytes

            raise InsufficientStorageError(
                f"Not enough space on the USB drive for this backup ({human_bytes(needed)} needed, "
                f"{human_bytes(max(0, free - reserve))} usable).")

    @staticmethod
    def _honesty_note(kinds: list[str]) -> str:
        if "portable" in kinds:
            return "Contains a complete copy of a portable application."
        return ("This is a reinstallable backup: the application is reinstalled from its package or installer, "
                "then supported configuration files are restored. It is not a copy of the installed program files.")

    def _add_reference(self, manifest: dict, req: BackupRequest) -> None:
        entry: dict[str, Any] = {"method": "package-manager"}
        app = req.app
        src = self.ctx.sources.get(app.source) if app else None
        if app and src and src.supports_install_by_id:
            entry.update(source=app.source, package_id=app.package_id, version=app.version)
            if req.catalog_id:
                cat = self.ctx.catalog.get(req.catalog_id) or {}
                _, entry["options"] = package_ref(cat.get("packages", {}), app.source)
        if req.catalog_id:
            cat = self.ctx.catalog.get(req.catalog_id)
            if cat:
                entry["catalog_packages"] = cat.get("packages", {})
        manifest["reinstall"].append(entry)
        manifest["kinds"].append("package-reference")

    def _add_offline(self, manifest: dict, app: InstalledApp, work: Path, cancel, out: Output) -> None:
        src = self.ctx.sources.get(app.source)
        pkg_dir = work / "packages"
        pkg_dir.mkdir(exist_ok=True)
        if not self.ctx.system.network_online:
            out("Network appears to be offline; the download may fail.")
        if app.source == "flatpak":
            repo_parent = pkg_dir / "flatpak"
            repo_parent.mkdir()
            cmds = src.usb_export_commands(app.package_id, str(repo_parent), "repo")
            entry_extra = {"flatpak_repo": "packages/flatpak/repo"}
        else:
            cmds = src.download_commands(app.package_id, str(pkg_dir))
            entry_extra = {}
        for cmd in cmds:
            out(f"$ {' '.join(cmd.argv)}")
            res = runner.run(cmd, cancel=cancel, on_output=out)
            if res.returncode != 0:
                manifest["notes"].append(f"Offline package could not be created: {cmd.description} "
                                         f"(exit code {res.returncode}). The package reference is still recorded.")
                shutil.rmtree(pkg_dir, ignore_errors=True)
                return
        files = [p for p in pkg_dir.rglob("*") if p.is_file()]
        main = None
        for p in files:
            fmt = FILE_FORMATS.get(p.suffix.lower())
            if fmt and p.suffix.lower() != ".yaml":
                main = (p, fmt)
                break
        entry: dict[str, Any] = {"method": "offline-package", "source": app.source, "package_id": app.package_id,
                                 "version": app.version, **entry_extra}
        if main:
            entry.update(file=main[0].relative_to(work).as_posix(), format=main[1])
        manifest["reinstall"].append(entry)
        manifest["kinds"].append("offline-package")

    def _add_installer(self, manifest: dict, item: dict, work: Path, cancel, out: Output) -> None:
        src = self.ctx.layout.resolve_relative(item["rel_path"])
        dest_dir = work / "installer"
        dest_dir.mkdir(exist_ok=True)
        out(f"Copying installer {src.name}…")
        if src.is_dir():
            shutil.copytree(src, dest_dir / src.name, symlinks=False)
        else:
            shutil.copyfile(src, dest_dir / src.name)
            for comp in (src.with_name(src.name + ".snapcast.json"), src.with_name(src.name[:-5] + ".assert")):
                if comp.exists() and comp != src:
                    shutil.copyfile(comp, dest_dir / comp.name)
        manifest["reinstall"].append({
            "method": "installer-file", "file": f"installer/{src.name}", "format": item["format"],
            "name": item["name"], "version": item["version"], "arch": item["arch"],
            "os_family": item["os"], "silent_args": json.loads(item.get("silent_args") or "[]"),
            "expected_sha256": item.get("expected_sha256", ""),
        })
        manifest["kinds"].append("installer")

    def _add_configs(self, manifest: dict, opts: BackupOptions, work: Path, include_sensitive: bool,
                     cancel, out: Output) -> None:
        exclude = not include_sensitive and self.ctx.settings.backup_exclude_sensitive
        zpath = work / "configuration.zip"
        added = 0
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, (token, path, exists) in enumerate(opts.config_paths):
                if not exists:
                    continue
                files, skipped = collect(path, exclude)
                manifest["skipped"].extend({"path": p, "reason": r} for p, r in skipped)
                for f in files:
                    if cancel:
                        cancel.raise_if_cancelled()
                    rel = f.relative_to(path).as_posix() if path.is_dir() else f.name
                    arc = f"config/{idx}/{rel}"
                    zf.write(f, arc)
                    added += 1
                manifest["configs"].append({"token": token, "index": idx,
                                            "type": "dir" if path.is_dir() else "file",
                                            "name": path.name})
                out(f"Configuration: {token} ({len(files)} file(s))")
        if added == 0:
            zpath.unlink()
            manifest["notes"].append("No configuration files were found to back up.")
            manifest["configs"] = []
            return
        manifest["kinds"].append("configuration")
        if manifest["skipped"]:
            manifest["notes"].append(f"{len(manifest['skipped'])} file(s) were skipped because they may contain "
                                     "passwords, keys or session data.")

    def _add_portable(self, manifest: dict, path: Path, work: Path, cancel, out: Output) -> None:
        out(f"Archiving portable application {path.name}…")
        zpath = work / "portable.zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in path.rglob("*"):
                if cancel:
                    cancel.raise_if_cancelled()
                if f.is_file() and not f.is_symlink():
                    zf.write(f, f"{path.name}/{f.relative_to(path).as_posix()}")
        manifest["reinstall"].append({"method": "portable", "file": "portable.zip", "format": "portable-zip"})
        manifest["kinds"].append("portable")

    # ---------------------------------------------------------------- listing
    def sync(self) -> list[dict]:
        """Rebuild the backup index from the drive and remove interrupted backups."""
        entries = []
        if not self.root.is_dir():
            return []
        for d in sorted(self.root.iterdir()):
            if d.name.startswith(".partial-") and d.is_dir():
                log.warning("removing interrupted backup %s", d)
                shutil.rmtree(d, ignore_errors=True)
                self.ctx.db.log_activity("backup", d.name, "cleaned", "Removed an interrupted backup.")
                continue
            mf = d / "manifest.json"
            if not mf.is_file():
                continue
            try:
                m = json.loads(mf.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if m.get("format") != FORMAT:
                continue
            entries.append((m, self.ctx.layout.relative(d), dir_size(d)))
        self.ctx.db.replace_backups(entries)
        return self.ctx.db.backups()

    def path_of(self, backup: dict) -> Path:
        return self.ctx.layout.resolve_relative(backup["rel_path"])

    def delete(self, backup: dict) -> None:
        p = self.path_of(backup)
        if not is_within(p, self.root) or p == self.root.resolve():
            raise SnapCastError("Refusing to delete outside the Backups folder.")
        shutil.rmtree(p)
        self.ctx.db.delete_backup(backup["id"])
        self.ctx.db.log_activity("backup-delete", backup["app_name"], "ok", backup["rel_path"])

    def verify(self, backup: dict, cancel: CancelToken | None = None) -> list[str]:
        """Return a list of problems (empty = intact)."""
        base = self.path_of(backup)
        problems = []
        for f in backup["manifest"].get("files", []):
            try:
                p = safe_join(base, f["path"])
            except SnapCastError:
                problems.append(f"unsafe path in manifest: {f['path']}")
                continue
            if not p.is_file():
                problems.append(f"missing: {f['path']}")
            elif sha256_file(p, cancel) != f["sha256"]:
                problems.append(f"checksum mismatch: {f['path']}")
        return problems

    # ---------------------------------------------------------------- restore
    def check_restore(self, backup: dict) -> RestoreCheck:
        m = backup["manifest"]
        sysinfo = self.ctx.system
        origin = m["origin"]
        rc = RestoreCheck(compatible=True)
        same_os = origin["os_family"] == sysinfo.os_family.value
        sources = self.ctx.sources

        for i, entry in enumerate(m.get("reinstall", [])):
            meth = entry.get("method")
            if meth in ("installer-file", "offline-package", "portable") and entry.get("file"):
                fmt = entry.get("format", "")
                need = {"deb": "apt", "rpm": "dnf", "snap": "snap", "flatpak-bundle": "flatpak",
                        "msix": "msstore"}.get(fmt)
                win_fmt = fmt in ("exe", "msi", "msix")
                if (win_fmt and sysinfo.os_family.value != "windows") or \
                        (fmt in ("deb", "rpm", "snap", "appimage") and sysinfo.os_family.value != "linux"):
                    rc.reasons.append(f"{entry['file']}: built for {origin['os_family'].title()}.")
                    continue
                if fmt == "portable-zip" and not same_os:
                    rc.reasons.append("Portable application was built for another operating system.")
                    continue
                arch = entry.get("arch") or origin["arch"]
                if arch not in ("any", sysinfo.arch.value) and not (
                        sysinfo.os_family.value == "windows" and arch == "x86" and sysinfo.arch.value == "x64"):
                    rc.reasons.append(f"{entry['file']}: built for {arch}, this computer is {sysinfo.arch.value}.")
                    continue
                if need and need not in sources:
                    rc.missing.append(f"{fmt} packages need {need}, which is not available here.")
                    continue
                rc.methods.append((f"file:{i}", f"Install from backed-up file {Path(entry['file']).name}"))
            if meth == "offline-package" and entry.get("flatpak_repo"):
                if "flatpak" in sources:
                    rc.methods.append((f"flatpak-repo:{i}", f"Install {entry['package_id']} from the Flatpak "
                                                            "repository in the backup (offline)"))
                else:
                    rc.missing.append("Flatpak is not installed on this computer.")
            if meth in ("package-manager", "offline-package") and entry.get("source"):
                if entry["source"] in sources and sources[entry["source"]].supports_install_by_id:
                    rc.methods.append((f"pm:{entry['source']}:{entry['package_id']}",
                                       f"Reinstall {entry['package_id']} with {sources[entry['source']].label}"))
            for mgr in (entry.get("catalog_packages") or {}):
                if mgr in sources and sources[mgr].supports_install_by_id and mgr != entry.get("source"):
                    ids, _ = package_ref(entry["catalog_packages"], mgr)
                    if ids:
                        key = f"pm:{mgr}:{ids[0]}"
                        if key not in [k for k, _ in rc.methods]:
                            rc.methods.append((key, f"Reinstall with {sources[mgr].label} ({ids[0]})"))
        if m.get("reinstall") and not rc.methods:
            rc.missing.append("No compatible way to reinstall this application on this computer.")

        if m.get("configs"):
            if same_os:
                rc.can_restore_configs = True
                for c in m["configs"]:
                    try:
                        p = resolve_token(c["token"])
                        rc.config_targets.append((c["token"], str(p), p.exists()))
                    except KeyError:
                        rc.config_targets.append((c["token"], "(cannot resolve on this computer)", False))
                if any(ex for _, _, ex in rc.config_targets):
                    rc.config_note = ("Existing files will be replaced. SnapCast saves a safety copy of them "
                                      "in the backup folder first.")
            else:
                rc.config_note = (f"Configuration was saved on {origin['os_family'].title()}; configuration "
                                  "formats and locations differ between operating systems, so it is not restored "
                                  "automatically.")
        rc.compatible = bool(rc.methods) or rc.can_restore_configs
        if not rc.compatible and not rc.reasons:
            rc.reasons.append("Nothing in this backup can be restored on this computer.")
        return rc

    def plan_reinstall(self, backup: dict, method_key: str):
        """Build an InstallPlan for the chosen reinstall method."""
        from ..installer.engine import InstallRequest

        m = backup["manifest"]
        base = self.path_of(backup)
        name = m["app"]["name"]
        if method_key.startswith("pm:"):
            _, src, pid = method_key.split(":", 2)
            opts = {}
            for e in m.get("reinstall", []):
                if e.get("source") == src and e.get("options"):
                    opts = e["options"]
                cp = e.get("catalog_packages") or {}
                if src in cp:
                    _, opts2 = package_ref(cp, src)
                    opts = opts or opts2
            return self.ctx.installer.plan(InstallRequest(name, catalog_id=m["app"].get("catalog_id"),
                                                          source_key=src, package_id=pid, package_options=opts))
        idx = int(method_key.split(":", 1)[1])
        entry = m["reinstall"][idx]
        if method_key.startswith("flatpak-repo:"):
            from ..core.models import OperationPreview
            from ..installer.engine import InstallPlan

            src = self.ctx.sources["flatpak"]
            repo = safe_join(base, entry["flatpak_repo"])
            cmd = src.sideload_install_command(entry["package_id"], str(repo))
            pv = OperationPreview(title=f"Restore {name}", summary="Offline install from the backup's Flatpak "
                                  "repository.", commands=[cmd], integrity=src.describe_integrity())
            pid = entry["package_id"]
            return InstallPlan(InstallRequest(name), pv, False, verify=lambda: src.find_installed(pid) is not None)
        path = safe_join(base, entry["file"])
        expected = ""
        for f in m.get("files", []):
            if f["path"] == entry["file"]:
                expected = f["sha256"]
        return self.ctx.installer.plan(InstallRequest(name, local_file=str(path), local_format=entry["format"],
                                                      expected_sha256=expected))

    def restore_configs(self, backup: dict, cancel: CancelToken | None = None, on_output: Output | None = None) -> OperationResult:
        out = on_output or (lambda s: None)
        m = backup["manifest"]
        base = self.path_of(backup)
        rc = self.check_restore(backup)
        if not rc.can_restore_configs:
            return OperationResult(False, rc.config_note or "Configuration cannot be restored here.")
        problems = [p for p in self.verify(backup, cancel) if "configuration.zip" in p]
        if problems:
            raise IntegrityError("The configuration archive in this backup is damaged: " + "; ".join(problems))
        zpath = base / "configuration.zip"
        safety = base / f"pre-restore-{utc_stamp()}.zip"
        restored = 0
        with zipfile.ZipFile(zpath) as zf:
            names = zf.namelist()
            # 1) safety copy of everything that will be overwritten
            with zipfile.ZipFile(safety, "w", zipfile.ZIP_DEFLATED) as sz:
                for c in m["configs"]:
                    target = resolve_token(c["token"])
                    if target.is_file():
                        sz.write(target, f"config/{c['index']}/{target.name}")
                    elif target.is_dir():
                        for f in target.rglob("*"):
                            if f.is_file() and not f.is_symlink():
                                sz.write(f, f"config/{c['index']}/{f.relative_to(target).as_posix()}")
            out(f"Safety copy of current configuration saved: {safety.name}")
            # 2) extract
            for c in m["configs"]:
                if cancel:
                    cancel.raise_if_cancelled()
                target = resolve_token(c["token"])
                prefix = f"config/{c['index']}/"
                for n in names:
                    if not n.startswith(prefix) or n.endswith("/"):
                        continue
                    rel = n[len(prefix):]
                    if c["type"] == "file":
                        dest = target
                    else:
                        dest = safe_join(target, rel)
                    if c["type"] == "dir" and not is_within(dest, target):
                        raise SnapCastError(f"Unsafe path in backup: {n}")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dest.with_name(dest.name + ".snapcast-tmp")
                    with zf.open(n) as src, open(tmp, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    os.replace(tmp, dest)
                    restored += 1
                out(f"Restored {c['token']}")
        self.ctx.db.log_activity("restore-config", m["app"]["name"], "ok", f"{restored} file(s); safety copy {safety.name}")
        return OperationResult(True, f"Restored {restored} configuration file(s). A safety copy of the previous "
                                     f"files is in the backup folder ({safety.name}).")

    def restore(self, backup: dict, method_key: str | None, configs: bool, cancel: CancelToken | None = None,
                on_output: Output | None = None, install_plan=None) -> OperationResult:
        out = on_output or (lambda s: None)
        name = backup["manifest"]["app"]["name"]
        messages = []
        ok = True
        try:
            self.ctx.require_drive()
            problems = self.verify(backup, cancel)
            if problems:
                raise IntegrityError("The backup is damaged and was not restored: " + "; ".join(problems[:5]))
            if method_key:
                plan = install_plan or self.plan_reinstall(backup, method_key)
                res = self.ctx.installer.execute(plan, cancel, out)
                messages.append(res.message)
                ok = ok and res.ok
            if configs and ok:
                res = self.restore_configs(backup, cancel, out)
                messages.append(res.message)
                ok = ok and res.ok
        except CancelledError as e:
            return OperationResult(False, e.user_message)
        except (SnapCastError, IncompatibleBackupError) as e:
            self.ctx.db.log_activity("restore", name, "failed", e.user_message)
            return OperationResult(False, e.user_message, e.detail)
        self.ctx.db.log_activity("restore", name, "ok" if ok else "failed", "\n".join(messages))
        return OperationResult(ok, "\n".join(messages) or "Nothing to do.")
