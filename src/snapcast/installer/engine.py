"""Universal installation engine.

Two kinds of installation are supported:

* **Catalog installs** go through a trusted package manager (winget, APT, DNF,
  Flatpak, Snap), which downloads from the official channel and verifies
  signatures/hashes itself.
* **Library installs** use an installer file from the USB drive. The file is
  first copied to a private temporary directory on the host, its SHA-256 is
  verified *on that copy* (so the bytes that run are the bytes that were
  checked), its signature is checked where the platform supports it, and only
  then is it executed with the appropriate tool.

Nothing runs without an :class:`InstallPlan` the user has reviewed.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..core.errors import (CancelledError, IntegrityError, InsufficientStorageError, SnapCastError)
from ..core.models import CommandSpec, OperationPreview, OperationResult, OSFamily
from ..core.paths import safe_join
from ..platforms.base import execute_preview
from ..platforms.portable import portable_root
from ..security.integrity import check_signature, sha256_file
from ..security.runner import CancelToken
from ..security.validation import sanitize_filename

log = logging.getLogger(__name__)

Output = Callable[[str], None]


@dataclass
class InstallRequest:
    name: str
    catalog_id: str | None = None
    source_key: str | None = None        # chosen channel for catalog installs
    library_item_id: int | None = None
    package_id: str | None = None        # explicit package id (used by restore)
    package_options: dict = field(default_factory=dict)
    local_file: str | None = None        # explicit installer path (used by restore)
    local_format: str | None = None
    expected_sha256: str = ""


@dataclass
class InstallPlan:
    request: InstallRequest
    preview: OperationPreview
    silent: bool
    stage_src: Path | None = None
    stage_dir: Path | None = None
    staged_path: Path | None = None
    expected_sha256: str = ""
    baseline_sha256: str = ""
    library_item_id: int | None = None
    verify: Callable[[], bool] | None = None


class InstallerEngine:
    def __init__(self, ctx):
        self.ctx = ctx

    # ------------------------------------------------------------------ planning
    def plan(self, req: InstallRequest, *, silent: bool = False) -> InstallPlan:
        silent = silent and self.ctx.settings.allow_silent_install
        if req.library_item_id is not None or req.local_file:
            return self._plan_file(req, silent)
        return self._plan_package(req, silent)

    def _plan_package(self, req: InstallRequest, silent: bool) -> InstallPlan:
        src = self.ctx.sources.get(req.source_key or "")
        if src is None or not src.supports_install_by_id:
            pv = OperationPreview(title=f"Install {req.name}", summary="",
                                  blocked_reason=f"The installation method '{req.source_key}' is not available "
                                                 "on this computer.")
            return InstallPlan(req, pv, silent)
        pid = req.package_id
        options = dict(req.package_options)
        if pid is None and req.catalog_id:
            app = self.ctx.catalog.get(req.catalog_id)
            method = next((m for m in self.ctx.catalog.install_methods(app, self.ctx.sources)
                           if m.source_key == src.key), None) if app else None
            if method is None:
                pv = OperationPreview(title=f"Install {req.name}", summary="",
                                      blocked_reason=f"{req.name} is not available through {src.label}.")
                return InstallPlan(req, pv, silent)
            pid = src.resolve_id(method.candidates)
            options.update(method.options)
            if pid is None:
                pv = OperationPreview(title=f"Install {req.name}", summary="",
                                      blocked_reason=f"None of {method.candidates} is available from {src.label}. "
                                                     "Refresh package lists or choose another method.")
                return InstallPlan(req, pv, silent)
        if not pid:
            raise SnapCastError("No package identifier given.")
        pv = src.preview_install(pid, silent=silent, options=options)
        pv.title = f"Install {req.name}"
        existing = self.ctx.scanner.find_by_catalog(req.catalog_id) if req.catalog_id else None
        if existing:
            pv.warnings.insert(0, f"{existing.name} {existing.version} is already installed "
                                  f"(via {existing.source}).")
        captured_pid = pid
        return InstallPlan(req, pv, silent, verify=lambda: src.find_installed(captured_pid) is not None)

    def _plan_file(self, req: InstallRequest, silent: bool) -> InstallPlan:
        if req.library_item_id is not None:
            item = self.ctx.db.library_item(req.library_item_id)
            if not item:
                raise SnapCastError("The selected library item no longer exists. Rescan the library.")
            ok, why = self.ctx.library.compatibility(item)
            path = self.ctx.layout.resolve_relative(item["rel_path"])
            fmt = item["format"]
            expected = item.get("expected_sha256", "")
            baseline = item.get("sha256", "")
            silent_args = json.loads(item.get("silent_args") or "[]")
            name = item["name"]
        else:
            item, ok, why = None, True, ""
            path = Path(req.local_file or "")
            fmt = req.local_format or ""
            expected, baseline, silent_args, name = req.expected_sha256, "", [], req.name

        pv = OperationPreview(title=f"Install {name}", summary=f"Installer: {path.name}")
        plan = InstallPlan(req, pv, silent, expected_sha256=expected, baseline_sha256=baseline,
                           library_item_id=req.library_item_id)
        if not ok:
            pv.blocked_reason = f"Not compatible with this computer: {why}."
            return plan
        if why:
            pv.warnings.append(why)
        if not path.exists():
            pv.blocked_reason = f"Installer file is missing: {path}"
            return plan

        # Integrity description (the checksum itself is verified at execution time on the staged copy).
        if expected:
            pv.integrity = "Publisher SHA-256 will be verified before running."
        elif baseline:
            pv.integrity = ("SHA-256 recorded when the file was added to the library will be verified. "
                            "No publisher checksum is recorded.")
        else:
            pv.integrity = "No checksum recorded."
            pv.warnings.append("This installer has no recorded checksum; its integrity cannot be confirmed.")

        windows_fmt = fmt in ("exe", "msi", "msix")
        if self.ctx.settings.verify_signatures and path.is_file() and fmt in ("exe", "msi", "msix", "deb", "rpm",
                                                                               "appimage"):
            sig = check_signature(path)
            if item is not None:
                self.ctx.db.execute("UPDATE library_items SET signature_status=? WHERE id=?",
                                    (sig.status, item["id"]))
            if sig.status == "valid":
                pv.integrity += f"\nDigital signature valid: {sig.signer}"
            elif sig.status == "invalid":
                pv.blocked_reason = ("The installer's digital signature could not be accepted: "
                                     f"{sig.detail or 'verification failed'}\nSnapCast will not run it.")
                return plan
            elif sig.status == "unsigned":
                if windows_fmt:
                    pv.warnings.append("The installer is not digitally signed. Only continue if you trust its source.")
            elif windows_fmt or sig.detail:
                pv.warnings.append(f"Signature could not be checked: {sig.detail}")

        if fmt in ("exe", "msi", "msix", "deb", "rpm", "snap", "flatpak-bundle", "flatpakref",
                   "portable-zip", "portable-tar"):
            plan.stage_src = path
            plan.stage_dir = Path(tempfile.mkdtemp(prefix="snapcast-"))
            plan.staged_path = plan.stage_dir / path.name

        staged = str(plan.staged_path) if plan.staged_path else str(path)
        handler = getattr(self, f"_fmt_{fmt.replace('-', '_')}", None)
        if handler is None:
            pv.blocked_reason = f"Unsupported installer format: {fmt}"
            return plan
        handler(plan, Path(staged), path, name, silent_args, silent)
        return plan

    # -- per-format handlers ------------------------------------------------------
    def _fmt_exe(self, plan, staged: Path, orig: Path, name, silent_args, silent):
        pv = plan.preview
        argv = [str(staged)]
        pv.supports_silent = bool(silent_args)
        if silent and silent_args:
            argv += silent_args
            pv.summary += "\nSilent mode with the publisher's documented switches: " + " ".join(silent_args)
        else:
            pv.summary += "\nThe installer's own setup wizard will open."
            if silent:
                pv.warnings.append("No documented silent switches are recorded for this installer; "
                                   "it will run interactively.")
        pv.commands = [CommandSpec(argv, f"Run {orig.name}", timeout=7200, ok_returncodes=(0, 3010, 1641))]
        pv.needs_admin = True
        pv.warnings.append("Windows may show a User Account Control prompt.")

    def _fmt_msi(self, plan, staged: Path, orig: Path, name, silent_args, silent):
        pv = plan.preview
        log_file = self.ctx.layout.logs / f"msi-{time.strftime('%Y%m%d-%H%M%S')}.log"
        argv = ["msiexec.exe", "/i", str(staged), "/norestart", "/l*v", str(log_file)]
        if silent:
            argv.append("/qn")
        pv.supports_silent = True
        pv.needs_admin = True
        pv.commands = [CommandSpec(argv, f"Windows Installer: {orig.name}", timeout=7200,
                                   ok_returncodes=(0, 3010, 1641))]
        pv.summary += f"\nInstaller log: {log_file.name}"

    def _fmt_msix(self, plan, staged: Path, orig: Path, name, silent_args, silent):
        src = self.ctx.sources.get("msstore")
        if not src:
            plan.preview.blocked_reason = "MSIX packages require Windows 10 or later."
            return
        sub = src.preview_install_file(str(staged))
        plan.preview.commands = sub.commands
        plan.preview.integrity += "\n" + sub.integrity

    def _fmt_deb(self, plan, staged: Path, orig: Path, name, silent_args, silent):
        self._linux_file(plan, "apt", staged, "Debian packages need APT (Debian, Ubuntu, Linux Mint).")

    def _fmt_rpm(self, plan, staged: Path, orig: Path, name, silent_args, silent):
        self._linux_file(plan, "dnf", staged, "RPM packages need DNF (Fedora, RHEL and derivatives).")

    def _fmt_snap(self, plan, staged: Path, orig: Path, name, silent_args, silent):
        src = self.ctx.sources.get("snap")
        if not src:
            plan.preview.blocked_reason = "snapd is not installed on this computer."
            return
        assertion = orig.with_name(orig.name[:-5] + ".assert")
        if not assertion.exists():
            plan.preview.blocked_reason = ("This .snap has no matching .assert file, so its origin cannot be "
                                           "verified. SnapCast will not install unverified snaps.")
            return
        staged_assert = str(staged)[:-5] + ".assert"
        plan.preview.commands = [
            CommandSpec(["snap", "ack", staged_assert], "Import snap assertion", needs_admin=True),
            CommandSpec(["snap", "install", str(staged)], "snap install (verified by assertion)", needs_admin=True),
        ]
        plan.preview.needs_admin = True
        plan.preview.integrity += "\nsnapd verifies the snap against its store-signed assertion."

    def _fmt_flatpak_bundle(self, plan, staged: Path, orig: Path, name, silent_args, silent):
        self._flatpak_file(plan, staged)

    def _fmt_flatpakref(self, plan, staged: Path, orig: Path, name, silent_args, silent):
        self._flatpak_file(plan, staged)

    def _flatpak_file(self, plan, staged: Path):
        src = self.ctx.sources.get("flatpak")
        if not src:
            plan.preview.blocked_reason = "Flatpak is not installed on this computer."
            return
        sub = src.preview_install_file(str(staged))
        plan.preview.commands = sub.commands
        plan.preview.integrity += "\n" + sub.integrity

    def _linux_file(self, plan, source_key: str, staged: Path, missing_msg: str):
        src = self.ctx.sources.get(source_key)
        if not src:
            plan.preview.blocked_reason = missing_msg
            return
        # The staged copy does not exist yet; simulate against the original file.
        sim = src.preview_install_file(str(plan.stage_src))
        plan.preview.affected_packages = sim.affected_packages
        plan.preview.warnings += sim.warnings
        plan.preview.needs_admin = True
        if sim.blocked_reason:
            plan.preview.blocked_reason = sim.blocked_reason
        plan.preview.commands = [CommandSpec([*c.argv[:-1], str(staged)], c.description, needs_admin=c.needs_admin,
                                             timeout=c.timeout) for c in sim.commands]

    def _fmt_appimage(self, plan, staged: Path, orig: Path, name, silent_args, silent):
        from ..platforms.linux.appimage import snapcast_desktop_file, user_appimage_dir

        dest = user_appimage_dir() / orig.name
        pv = plan.preview
        pv.summary += f"\nCopy to {dest}, mark executable and add an application-menu entry."
        if dest.exists():
            pv.warnings.append(f"{dest} already exists and will be replaced.")

        def install() -> None:
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".part")
            shutil.copyfile(orig, tmp)
            self._verify_file(plan, tmp)
            os.replace(tmp, dest)
            dest.chmod(dest.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            from ..platforms.linux.desktop import write_desktop_entry

            write_desktop_entry(snapcast_desktop_file(dest), name, str(dest), comment="Installed by SnapCast")

        pv.actions.append((f"Install AppImage to {dest}", install))
        plan.verify = lambda: dest.exists()

    def _fmt_portable_zip(self, plan, staged: Path, orig: Path, name, silent_args, silent):
        self._portable(plan, staged, name, "zip")

    def _fmt_portable_tar(self, plan, staged: Path, orig: Path, name, silent_args, silent):
        self._portable(plan, staged, name, "tar")

    def _fmt_portable_dir(self, plan, staged: Path, orig: Path, name, silent_args, silent):
        self._portable(plan, orig, name, "dir")

    def _portable(self, plan, source: Path, name: str, kind: str):
        from .extract import extract_tar, extract_zip, find_entry_point, single_top_dir

        dest = safe_join(portable_root(), sanitize_filename(name, "app"))
        pv = plan.preview
        pv.summary += f"\nDeploy portable application to {dest} and create a menu shortcut."
        if dest.exists():
            pv.blocked_reason = (f"{dest} already exists. Remove the existing deployment first "
                                 "(Uninstall page, source 'SnapCast portable').")
            return
        windows = self.ctx.system.os_family == OSFamily.WINDOWS
        hint = ""
        if kind == "dir":
            try:
                hint = json.loads((source / "snapcast-portable.json").read_text(encoding="utf-8")).get("entry", "")
            except (OSError, ValueError):
                hint = ""

        def deploy() -> None:
            tmp = dest.with_name(dest.name + ".partial")
            if tmp.exists():
                shutil.rmtree(tmp)
            try:
                if kind == "zip":
                    extract_zip(source, tmp)
                elif kind == "tar":
                    extract_tar(source, tmp)
                else:
                    shutil.copytree(source, tmp, symlinks=False)
                os.replace(tmp, dest)
            finally:
                if tmp.exists():
                    shutil.rmtree(tmp, ignore_errors=True)
            root = single_top_dir(dest)
            entry = find_entry_point(root, windows, hint)
            self.ctx.db.add_deployment(name, str(dest), plan.library_item_id)
            if entry:
                from ..platforms.shortcuts import create_shortcut

                create_shortcut(name, entry)

        pv.actions.append((f"Deploy {name}", deploy))
        plan.verify = lambda: dest.exists()

    # ----------------------------------------------------------------- execution
    def _verify_file(self, plan: InstallPlan, path: Path, cancel: CancelToken | None = None) -> None:
        actual = sha256_file(path, cancel)
        if plan.expected_sha256:
            if actual != plan.expected_sha256.lower():
                raise IntegrityError("Publisher checksum mismatch: the installer is corrupted or was modified. "
                                     "It was NOT run.", detail=f"expected {plan.expected_sha256}\nactual {actual}")
        elif plan.baseline_sha256:
            if actual != plan.baseline_sha256:
                raise IntegrityError("The installer no longer matches the checksum recorded in the library. "
                                     "It was NOT run. If you replaced the file intentionally, rescan the library.")
        elif plan.library_item_id is not None:
            self.ctx.db.execute("UPDATE library_items SET sha256=? WHERE id=?", (actual, plan.library_item_id))

    def _stage(self, plan: InstallPlan, cancel: CancelToken | None, out: Output) -> None:
        assert plan.stage_src and plan.staged_path
        size = plan.stage_src.stat().st_size
        free = shutil.disk_usage(plan.stage_dir).free
        if free < size + 50 * 1024 * 1024:
            raise InsufficientStorageError("Not enough free space on this computer's temporary drive to stage "
                                           "the installer.")
        out(f"Copying {plan.stage_src.name} from the USB drive…")
        with open(plan.stage_src, "rb") as fi, open(plan.staged_path, "wb") as fo:
            while True:
                if cancel:
                    cancel.raise_if_cancelled()
                buf = fi.read(1024 * 1024)
                if not buf:
                    break
                fo.write(buf)
        out("Verifying checksum…")
        self._verify_file(plan, plan.staged_path, cancel)
        out("Checksum OK.")
        if plan.stage_src.name.endswith(".snap"):
            assertion = plan.stage_src.with_name(plan.stage_src.name[:-5] + ".assert")
            if assertion.exists():
                shutil.copyfile(assertion, plan.stage_dir / assertion.name)

    def execute(self, plan: InstallPlan, cancel: CancelToken | None = None, on_output: Output | None = None) -> OperationResult:
        out = on_output or (lambda s: None)
        name = plan.request.name
        if plan.preview.blocked_reason:
            return OperationResult(False, plan.preview.blocked_reason)
        try:
            self.ctx.require_drive()
            if plan.stage_src:
                self._stage(plan, cancel, out)
            def restart_note(rc: int) -> None:
                if rc in (3010, 1641):
                    out("A restart is required to complete the installation.")

            execute_preview(plan.preview, cancel, out, restart_note)
            verified = None
            if plan.verify:
                out("Verifying installation…")
                try:
                    verified = bool(plan.verify())
                except Exception:  # noqa: BLE001
                    log.debug("verification failed", exc_info=True)
                    verified = None
            msg = f"{name} installed." if verified is not False else \
                f"{name}: the installer finished but the application was not detected afterwards."
            result = OperationResult(verified is not False, msg, verified=verified)
        except CancelledError as e:
            result = OperationResult(False, e.user_message)
        except SnapCastError as e:
            result = OperationResult(False, e.user_message, e.detail)
        except OSError as e:
            if not self.ctx.drive_present():
                result = OperationResult(False, "The USB drive was disconnected during the operation. "
                                                "Reconnect it and try again.", str(e))
            else:
                result = OperationResult(False, f"File operation failed: {e}")
        except Exception as e:  # noqa: BLE001
            log.exception("install failed")
            result = OperationResult(False, f"Unexpected error: {e}")
        finally:
            if plan.stage_dir:
                shutil.rmtree(plan.stage_dir, ignore_errors=True)
        self.ctx.db.log_activity("install", name, "ok" if result.ok else "failed",
                                 result.message + ("\n" + result.detail if result.detail else ""),
                                 self.ctx.system.os_name)
        return result

    def discard(self, plan: InstallPlan) -> None:
        """Release resources of a plan the user did not confirm."""
        if plan.stage_dir:
            shutil.rmtree(plan.stage_dir, ignore_errors=True)
