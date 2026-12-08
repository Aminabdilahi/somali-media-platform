"""Shared flows: plan in background → review → execute → refresh."""

from __future__ import annotations

from typing import Callable

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QMessageBox

from ...core.models import InstalledApp, OperationPreview
from ...detection.system_info import human_bytes
from ..dialogs import OperationDialog, ReviewDialog, run_with_busy
from ..models import Column
from ..widgets import pal

SOURCE_LABELS = {"apt": "APT", "dnf": "DNF", "flatpak": "Flatpak", "snap": "Snap", "appimage": "AppImage",
                 "desktop": "Desktop entry", "portable": "SnapCast portable", "winget": "winget",
                 "registry": "Windows Programs", "msstore": "Store / MSIX"}


def source_label(key: str) -> str:
    if key.startswith("library:"):
        return "USB library"
    return SOURCE_LABELS.get(key, key)


def installed_columns() -> list[Column]:
    return [
        Column("Name", lambda a: a.name, tooltip=lambda a: a.extra.get("summary") or a.name),
        Column("Version", lambda a: a.version),
        Column("Publisher", lambda a: a.publisher),
        Column("Source", lambda a: source_label(a.source)),
        Column("Category", lambda a: a.extra.get("category", "")),
        Column("Location", lambda a: a.install_location, tooltip=lambda a: a.install_location),
        Column("Size", lambda a: human_bytes(a.size_bytes) if a.size_bytes else "", sort=lambda a: a.size_bytes or 0),
        Column("Update", lambda a: a.update_available,
               foreground=lambda a: QColor(pal().success) if a.update_available else None),
        Column("Removable", lambda a: "Yes" if a.can_uninstall else "No", tooltip=lambda a: a.uninstall_hint),
    ]


def app_search_text(a: InstalledApp) -> str:
    return f"{a.name} {a.package_id} {a.publisher} {a.source} {a.extra.get('category', '')}"


def _show_error(parent, msg, detail=""):
    QMessageBox.warning(parent, "SnapCast", msg + (f"\n\n{detail[-1200:]}" if detail else ""))


# on_finished(ok, message) reports the outcome to whoever asked (e.g. a remote helper).
Finished = Callable[[bool, str], None]


def _fail(parent, msg, detail, on_finished: Finished | None) -> None:
    if on_finished:
        on_finished(False, msg)
    _show_error(parent, msg, detail)


def run_install_flow(main, requests, silent: bool, title: str = "Review installation",
                     on_finished: Finished | None = None) -> None:
    ctx = main.ctx

    def plan_all(token, out, progress):
        plans = []
        for r in requests:
            token.raise_if_cancelled()
            out(f"Preparing {r.name}…")
            try:
                plans.append(ctx.installer.plan(r, silent=silent))
            except Exception as e:  # noqa: BLE001 - shown as a blocked item
                from ...installer.engine import InstallPlan

                plans.append(InstallPlan(r, OperationPreview(f"Install {r.name}", "",
                                                             blocked_reason=getattr(e, "user_message", str(e))),
                                         silent))
        return plans

    def planned(plans):
        dlg = ReviewDialog(title, [(p.preview.title, p.preview) for p in plans], "Install")
        if dlg.exec() != ReviewDialog.Accepted:
            for p in plans:
                ctx.installer.discard(p)
            if on_finished:
                on_finished(False, "The person at the computer declined.")
            return
        jobs = [(p.request.name, (lambda pl: lambda tok, out: ctx.installer.execute(pl, tok, out))(p))
                for p in plans if not p.preview.blocked_reason]
        for p in plans:
            if p.preview.blocked_reason:
                ctx.installer.discard(p)
        _run_jobs(main, "Installing applications", jobs, on_finished=on_finished, plans=plans)

    run_with_busy(main, "Preparing installation plan (checking dependencies and sources)…", plan_all, planned,
                  lambda m, d: _fail(main, m, d, on_finished))


def run_uninstall_flow(main, apps: list[InstalledApp], silent: bool, title: str = "Review removal",
                       on_finished: Finished | None = None) -> None:
    ctx = main.ctx

    def plan_all(token, out, progress):
        plans = []
        for a in apps:
            token.raise_if_cancelled()
            out(f"Checking what removing {a.name} affects…")
            plans.append(ctx.uninstaller.plan(a, silent=silent))
        return plans

    def planned(plans):
        dlg = ReviewDialog(title, [(p.preview.title, p.preview) for p in plans], "Remove", danger=True,
                           acknowledgement="I understand that the applications listed above will be removed "
                                           "from this computer.")
        if dlg.exec() != ReviewDialog.Accepted:
            if on_finished:
                on_finished(False, "The person at the computer declined.")
            return
        jobs = [(p.app.name, (lambda pl: lambda tok, out: ctx.uninstaller.execute(pl, tok, out))(p))
                for p in plans if not p.preview.blocked_reason]
        _run_jobs(main, "Removing applications", jobs, on_finished=on_finished, plans=plans)

    run_with_busy(main, "Analysing removal consequences…", plan_all, planned, lambda m, d: _fail(main, m, d, on_finished))


def run_update_flow(main, updates, title: str = "Review updates", on_finished: Finished | None = None) -> None:
    ctx = main.ctx

    def plan_all(token, out, progress):
        res = []
        for u in updates:
            token.raise_if_cancelled()
            out(f"Preparing update of {u.app_name}…")
            res.append(ctx.updater.plan(u))
        return res

    def planned(plans):
        dlg = ReviewDialog(title, [(p.preview.title, p.preview) for p in plans], "Update")
        if dlg.exec() != ReviewDialog.Accepted:
            if on_finished:
                on_finished(False, "The person at the computer declined.")
            return
        jobs = [(p.update.app_name, (lambda pl: lambda tok, out: ctx.updater.execute(pl, tok, out))(p))
                for p in plans if not p.preview.blocked_reason]
        _run_jobs(main, "Updating applications", jobs, refresh_updates=True, on_finished=on_finished, plans=plans)

    run_with_busy(main, "Preparing updates…", plan_all, planned, lambda m, d: _fail(main, m, d, on_finished))


def _run_jobs(main, title, jobs, refresh_updates: bool = False, on_finished: Finished | None = None,
              plans=None) -> None:
    if not jobs:
        if on_finished:
            reasons = "; ".join(p.preview.blocked_reason for p in (plans or []) if p.preview.blocked_reason)
            on_finished(False, reasons or "Nothing to do: the operation was blocked.")
        QMessageBox.information(main, "SnapCast", "Nothing to do: every selected operation was blocked.")
        return
    dlg = OperationDialog(title, jobs, main)

    def after(results):
        ok = sum(1 for _, r in results if r.ok)
        main.toast(f"{title}: {ok}/{len(results)} succeeded.")
        main.state.rescan()
        main.state.activity_changed.emit()
        if refresh_updates:
            main.state.updates_changed.emit(None)
        if on_finished:
            on_finished(ok == len(results), "; ".join(f"{name}: {r.message}" for name, r in results))

    dlg.completed.connect(after)
    dlg.exec()
