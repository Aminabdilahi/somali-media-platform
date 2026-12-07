"""Application removal through each application's supported mechanism.

SnapCast never deletes program directories or registry keys itself. It runs
the package manager's remove command or the publisher's registered
uninstaller. The only files SnapCast deletes directly are ones it created
(AppImages it placed in ~/Applications and portable deployments).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

from ..core.errors import CancelledError, SnapCastError
from ..core.models import InstalledApp, OperationPreview, OperationResult
from ..platforms.base import execute_preview
from ..security.runner import CancelToken

log = logging.getLogger(__name__)


@dataclass
class UninstallPlan:
    app: InstalledApp
    preview: OperationPreview
    silent: bool


class UninstallerEngine:
    def __init__(self, ctx):
        self.ctx = ctx

    def plan(self, app: InstalledApp, *, silent: bool = False) -> UninstallPlan:
        silent = silent and self.ctx.settings.allow_silent_install
        src = self.ctx.sources.get(app.source)
        if src is None:
            pv = OperationPreview(title=f"Remove {app.name}", summary="",
                                  blocked_reason=f"The source '{app.source}' is not available on this computer.")
            return UninstallPlan(app, pv, silent)
        pv = src.preview_uninstall(app, silent=silent)
        if not app.can_uninstall and not pv.blocked_reason:
            pv.blocked_reason = app.uninstall_hint or "This application cannot be removed by SnapCast."
        return UninstallPlan(app, pv, silent)

    def execute(self, plan: UninstallPlan, cancel: CancelToken | None = None,
                on_output: Callable[[str], None] | None = None) -> OperationResult:
        out = on_output or (lambda s: None)
        app = plan.app
        if plan.preview.blocked_reason:
            return OperationResult(False, plan.preview.blocked_reason)
        try:
            execute_preview(plan.preview, cancel, out)
            src = self.ctx.sources.get(app.source)
            out("Verifying removal…")
            still = None
            try:
                still = src.find_installed(app.package_id) if src else None
            except Exception:  # noqa: BLE001
                log.debug("verification query failed", exc_info=True)
            if still is None:
                if src:
                    src.post_uninstall(app)
                result = OperationResult(True, f"{app.name} was removed.", verified=True)
            else:
                result = OperationResult(False, f"The uninstaller finished, but {app.name} is still installed. "
                                                "It may have been cancelled in the uninstaller window, or a "
                                                "restart may be required.", verified=False)
        except CancelledError as e:
            result = OperationResult(False, e.user_message)
        except SnapCastError as e:
            result = OperationResult(False, e.user_message, e.detail)
        except Exception as e:  # noqa: BLE001
            log.exception("uninstall failed")
            result = OperationResult(False, f"Unexpected error: {e}")
        self.ctx.db.log_activity("uninstall", f"{app.name} ({app.source})", "ok" if result.ok else "failed",
                                 result.message + ("\n" + result.detail if result.detail else ""),
                                 self.ctx.system.os_name)
        return result
