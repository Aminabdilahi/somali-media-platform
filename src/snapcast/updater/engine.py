"""Update detection and application.

Updates come from two places:

* package managers (winget, APT, DNF, Flatpak, Snap) - the authoritative,
  signed channels;
* the USB library - when the drive carries a newer installer for an
  application that is installed on this computer.
"""

from __future__ import annotations

import logging
from functools import cmp_to_key
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

from ..core.errors import CancelledError, SnapCastError
from ..core.models import CommandSpec, OperationPreview, OperationResult, UpdateInfo
from ..core.versions import compare_versions, is_newer
from ..platforms.base import execute_preview
from ..security import runner
from ..security.runner import CancelToken

log = logging.getLogger(__name__)


@dataclass
class UpdateCheck:
    updates: list[UpdateInfo] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)


@dataclass
class UpdatePlan:
    update: UpdateInfo
    preview: OperationPreview
    install_plan: object | None = None    # for library-based updates


class UpdateEngine:
    def __init__(self, ctx):
        self.ctx = ctx
        self.cached: list[UpdateInfo] | None = None

    def refresh_commands(self) -> list[CommandSpec]:
        cmds = []
        for s in self.ctx.sources.values():
            c = s.refresh_metadata_command()
            if c:
                cmds.append(c)
        return cmds

    def refresh_metadata(self, cancel: CancelToken | None = None, on_output: Callable[[str], None] | None = None) -> OperationResult:
        """Refresh package indexes (needs admin on APT/DNF; asked via polkit)."""
        failures = []
        for cmd in self.refresh_commands():
            try:
                res = runner.run(cmd, cancel=cancel, on_output=on_output)
                if res.returncode != 0:
                    failures.append(f"{cmd.description}: exit code {res.returncode}")
            except SnapCastError as e:
                failures.append(f"{cmd.description}: {e.user_message}")
        ok = not failures
        self.ctx.db.log_activity("refresh", "package metadata", "ok" if ok else "failed", "\n".join(failures))
        return OperationResult(ok, "Package lists refreshed." if ok else "Some package lists could not be refreshed.",
                               "\n".join(failures))

    def check(self, cancel: CancelToken | None = None, progress: Callable[[str], None] | None = None) -> UpdateCheck:
        result = UpdateCheck()
        sources = [s for s in self.ctx.sources.values() if s.supports_updates]
        with ThreadPoolExecutor(max_workers=max(1, len(sources))) as pool:
            futs = {pool.submit(s.list_updates, cancel): s for s in sources}
            for f in as_completed(futs):
                s = futs[f]
                try:
                    ups = f.result()
                    result.updates.extend(ups)
                    if progress:
                        progress(f"{s.label}: {len(ups)} update(s)")
                except CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001
                    log.exception("update check failed for %s", s.key)
                    result.errors[s.key] = getattr(e, "user_message", str(e))
        result.updates.extend(self._library_updates())
        # Only report user-facing apps first; keep library packages too (users may want them).
        installed = {a.key: a for a in (self.ctx.scanner.last.apps if self.ctx.scanner.last else [])}
        for u in result.updates:
            a = installed.get(u.key)
            if a and a.name and u.app_name == u.package_id:
                u.app_name = a.name
        result.updates.sort(key=lambda u: (u.source.startswith("library"), u.app_name.lower()))
        self.cached = result.updates
        self.ctx.db.log_activity("update-check", "all sources", "ok" if not result.errors else "partial",
                                 f"{len(result.updates)} update(s) available"
                                 + (f"; errors: {result.errors}" if result.errors else ""))
        return result

    def _library_updates(self) -> list[UpdateInfo]:
        scan = self.ctx.scanner.last
        if not scan:
            return []
        out = []
        by_catalog: dict[str, list] = {}
        for item in self.ctx.library.items_for_host():
            ok, _ = self.ctx.library.compatibility(item)
            if ok and item.get("app_id") and item.get("version"):
                by_catalog.setdefault(item["app_id"], []).append(item)
        for app in scan.apps:
            cid = app.extra.get("catalog_id")
            if not cid or cid not in by_catalog or not app.version:
                continue
            best = max(by_catalog[cid], key=cmp_to_key(lambda a, b: compare_versions(a["version"], b["version"])))
            if is_newer(best["version"], app.version):
                out.append(UpdateInfo(app.name, f"library:{best['id']}", app.package_id, app.version,
                                      best["version"], release_notes_url=best.get("source_url", "")))
        return out

    def plan(self, update: UpdateInfo) -> UpdatePlan:
        if update.source.startswith("library:"):
            from ..installer.engine import InstallRequest

            item_id = int(update.source.split(":", 1)[1])
            ip = self.ctx.installer.plan(InstallRequest(update.app_name, library_item_id=item_id))
            ip.preview.title = f"Update {update.app_name} from the USB library"
            return UpdatePlan(update, ip.preview, ip)
        src = self.ctx.sources.get(update.source)
        if not src:
            return UpdatePlan(update, OperationPreview(f"Update {update.app_name}", "",
                                                       blocked_reason="Source unavailable."))
        return UpdatePlan(update, src.preview_update(update))

    def execute(self, plan: UpdatePlan, cancel: CancelToken | None = None,
                on_output: Callable[[str], None] | None = None) -> OperationResult:
        u = plan.update
        out = on_output or (lambda s: None)
        if plan.install_plan is not None:
            result = self.ctx.installer.execute(plan.install_plan, cancel, out)
        elif plan.preview.blocked_reason:
            result = OperationResult(False, plan.preview.blocked_reason)
        else:
            try:
                execute_preview(plan.preview, cancel, out)
                src = self.ctx.sources.get(u.source)
                after = src.find_installed(u.package_id) if src else None
                verified = after is not None and (not after.version or after.version != u.current_version)
                result = OperationResult(True, f"{u.app_name} updated" + (f" to {after.version}." if after else "."),
                                         verified=verified)
            except CancelledError as e:
                result = OperationResult(False, e.user_message)
            except SnapCastError as e:
                result = OperationResult(False, e.user_message, e.detail)
            except Exception as e:  # noqa: BLE001
                log.exception("update failed")
                result = OperationResult(False, f"Unexpected error: {e}")
        self.ctx.db.log_update(u.app_name, u.source, u.package_id, u.current_version, u.available_version,
                               "ok" if result.ok else "failed")
        self.ctx.db.log_activity("update", u.app_name, "ok" if result.ok else "failed", result.message)
        if result.ok and self.cached:
            self.cached = [x for x in self.cached if x.key != u.key]
        return result
