"""The package-source abstraction.

Every package manager / application inventory SnapCast understands is a
:class:`PackageSource`. Engines (scanner, installer, uninstaller, updater,
backup) only talk to this interface, so supporting a new operating system or
package manager means adding one class and registering it - nothing else
changes.

Sources *describe* operations as :class:`CommandSpec` lists and previews; the
engines decide when (and whether) to execute them, after user confirmation.
"""

from __future__ import annotations

import abc
import logging
from typing import Any, Callable

from ..core.errors import SnapCastError
from ..core.models import CommandSpec, InstalledApp, OperationPreview, UpdateInfo
from ..security import runner
from ..security.runner import CancelToken

log = logging.getLogger(__name__)


def execute_preview(preview: OperationPreview, cancel: CancelToken | None = None,
                    out: Callable[[str], None] | None = None,
                    on_returncode: Callable[[int], None] | None = None) -> None:
    """Run a reviewed preview: its commands in order, then its in-process actions.

    Raises :class:`SnapCastError` on the first failing command (nothing after it
    runs) and :class:`CancelledError` if cancelled between steps.
    """
    say = out or (lambda s: None)
    for cmd in preview.commands:
        if cancel:
            cancel.raise_if_cancelled()
        say(f"$ {' '.join(cmd.argv)}")
        res = runner.run(cmd, cancel=cancel, on_output=say)
        if res.returncode not in cmd.ok_returncodes:
            raise SnapCastError(f"{cmd.description} failed (exit code {res.returncode}).",
                                detail=res.output[-4000:])
        if on_returncode:
            on_returncode(res.returncode)
    for desc, action in preview.actions:
        if cancel:
            cancel.raise_if_cancelled()
        say(desc)
        action()


def package_ref(packages: dict[str, Any], manager: str) -> tuple[list[str], dict[str, Any]]:
    """Normalise a catalog ``packages`` entry.

    Values may be ``"id"``, ``["id1", "id2"]`` (alternatives, e.g. firefox /
    firefox-esr) or ``{"id": "code", "classic": true}``.
    Returns (candidate_ids, options).
    """
    v = packages.get(manager)
    if v is None:
        return [], {}
    if isinstance(v, str):
        return [v], {}
    if isinstance(v, list):
        return [str(x) for x in v], {}
    if isinstance(v, dict):
        ids = v.get("id")
        ids = [ids] if isinstance(ids, str) else list(ids or [])
        return ids, {k: val for k, val in v.items() if k != "id"}
    return [], {}


class PackageSource(abc.ABC):
    key: str = ""            # stable identifier stored in DB/backups
    label: str = ""          # user-facing name
    id_kind: str = ""        # validation pattern name (see security.validation)
    supports_install_by_id = False
    supports_updates = False
    supports_download = False

    def __init__(self, ctx: Any = None):
        self.ctx = ctx       # AppContext (settings, db, layout) - may be None in tests

    # --- discovery -------------------------------------------------------------
    @abc.abstractmethod
    def available(self) -> bool: ...

    @abc.abstractmethod
    def list_installed(self, cancel: CancelToken | None = None) -> list[InstalledApp]: ...

    def find_installed(self, package_id: str) -> InstalledApp | None:
        for app in self.list_installed():
            if app.package_id == package_id:
                return app
        return None

    # --- install ---------------------------------------------------------------
    def resolve_id(self, candidates: list[str]) -> str | None:
        """Pick the first candidate the source can actually install."""
        return candidates[0] if candidates else None

    def preview_install(self, package_id: str, *, silent: bool = False, options: dict | None = None) -> OperationPreview:
        raise NotImplementedError

    # --- uninstall -------------------------------------------------------------
    def preview_uninstall(self, app: InstalledApp, *, silent: bool = False) -> OperationPreview:
        return OperationPreview(
            title=f"Remove {app.name}",
            summary="",
            blocked_reason=f"{self.label} applications cannot be removed by SnapCast. "
                           "Use the method recommended by the application's publisher.",
        )

    def post_uninstall(self, app: InstalledApp) -> None:
        """Hook for cleanup of SnapCast-created artefacts (e.g. desktop entries)."""

    # --- updates ---------------------------------------------------------------
    def list_updates(self, cancel: CancelToken | None = None) -> list[UpdateInfo]:
        return []

    def preview_update(self, update: UpdateInfo) -> OperationPreview:
        raise NotImplementedError

    def refresh_metadata_command(self) -> CommandSpec | None:
        """Command that refreshes package indexes (e.g. ``apt-get update``)."""
        return None

    def available_version(self, package_id: str) -> str | None:
        return None

    # --- downloads (installer packages for the USB library / backups) ----------
    def download_commands(self, package_id: str, dest_dir: str, options: dict | None = None) -> list[CommandSpec]:
        return []

    def describe_integrity(self) -> str:
        return ""

    def __repr__(self) -> str:  # pragma: no cover
        return f"<{type(self).__name__} {self.key}>"
