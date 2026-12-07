from __future__ import annotations

from datetime import datetime

from PySide6.QtWidgets import QAbstractItemView, QCheckBox, QHeaderView, QTableView, QTabWidget, QVBoxLayout, QWidget

from ..dialogs import OperationDialog, ReviewDialog
from ..models import Column, FilterProxy, ObjectTableModel
from ..widgets import Page, SearchBox, button, hbox, label
from .common import run_update_flow, source_label


def _table(model, proxy=None):
    t = QTableView()
    if proxy:
        proxy.setSourceModel(model)
        t.setModel(proxy)
    else:
        t.setModel(model)
    t.setSortingEnabled(proxy is not None)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.verticalHeader().hide()
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    return t


class UpdatesPage(Page):
    def __init__(self, main):
        super().__init__(main, "Updates",
                         "Updates come from each application's package manager or trusted vendor channel, and from "
                         "newer installers in your USB library.")
        self.b_refresh = self.header.add_action(button("Refresh package lists", icon_name="refresh",
                                                       tooltip="Downloads fresh package indexes (APT/DNF need "
                                                               "administrator rights)."))
        self.b_check = self.header.add_action(button("Check for updates", kind="primary", icon_name="updates"))
        self.b_refresh.clicked.connect(self.refresh_lists)
        self.b_check.clicked.connect(self.check)

        self.tabs = QTabWidget()
        avail = QWidget()
        al = QVBoxLayout(avail)
        al.setContentsMargins(0, 8, 0, 0)
        self.search = SearchBox("Search updates…")
        self.apps_only = QCheckBox("Only applications")
        self.apps_only.setChecked(True)
        self.apps_only.setToolTip("Hide library and system package updates (they are still listed when unchecked).")
        self.status = label("Not checked yet.", role="muted")
        al.addLayout(hbox(self.search, self.apps_only, None, self.status))
        self.model = ObjectTableModel([
            Column("Application", lambda u: u.app_name),
            Column("Installed version", lambda u: u.current_version),
            Column("Available version", lambda u: u.available_version),
            Column("Source", lambda u: source_label(u.source)),
            Column("Package", lambda u: u.package_id),
        ], checkable=True)
        self.proxy = FilterProxy(lambda u: f"{u.app_name} {u.package_id} {u.source}")
        self.table = _table(self.model, self.proxy)
        for c, w in enumerate((280, 180, 180, 120)):
            self.table.setColumnWidth(c, w)
        al.addWidget(self.table, 1)
        sel_all = button("Select all shown")
        sel_all.clicked.connect(lambda: self.model.set_all_checked(True, self.proxy.visible_source_rows()))
        self.go_btn = button("Update selected", kind="primary", icon_name="updates")
        self.go_btn.clicked.connect(self.update_selected)
        al.addLayout(hbox(None, sel_all, self.go_btn))
        self.tabs.addTab(avail, "Available updates")

        hist = QWidget()
        hl = QVBoxLayout(hist)
        hl.setContentsMargins(0, 8, 0, 0)
        self.hmodel = ObjectTableModel([
            Column("Date", lambda h: datetime.fromisoformat(h["ts"]).astimezone().strftime("%Y-%m-%d %H:%M")),
            Column("Application", lambda h: h["app_name"]),
            Column("From", lambda h: h["from_version"]), Column("To", lambda h: h["to_version"]),
            Column("Source", lambda h: source_label(h["source"])), Column("Result", lambda h: h["status"]),
            Column("Computer", lambda h: h["host"]),
        ])
        self.htable = _table(self.hmodel)
        for c, w in enumerate((140, 240, 150, 150, 110, 80)):
            self.htable.setColumnWidth(c, w)
        hl.addWidget(self.htable)
        self.tabs.addTab(hist, "Update history")
        self.root.addWidget(self.tabs, 1)

        self.search.debounced.connect(lambda: self.proxy.set_search(self.search.text()))
        self.apps_only.toggled.connect(self._filters)
        self.model.dataChanged.connect(self._btn)
        main.state.updates_changed.connect(self._on_updates)
        main.state.scan_finished.connect(lambda _: self._filters())
        self._filters()
        self._btn()

    def on_show(self) -> None:
        self.hmodel.set_rows(self.ctx.db.update_history())
        if self.ctx.updater.cached is not None and not self.model.rows:
            self._on_updates(None)

    def _filters(self) -> None:
        scan = self.ctx.scanner.last
        if self.apps_only.isChecked() and scan:
            apps = {a.key for a in scan.apps if a.is_application}
            self.proxy.set_predicate("apps", lambda u: u.key in apps or u.source.startswith("library:")
                                     or u.source in ("flatpak", "snap", "winget"))
        else:
            self.proxy.set_predicate("apps", None)
        self._btn()

    def _btn(self, *a) -> None:
        n = len(self.model.checked)
        self.go_btn.setEnabled(n > 0)
        self.go_btn.setText(f"Update selected ({n})" if n else "Update selected")
        if self.ctx.updater.cached is not None:
            self.status.setText(f"{len(self.model.rows)} update(s) found · {self.proxy.rowCount()} shown")

    def check(self) -> None:
        if not self.ctx.system.network_online:
            self.banner.show_message("This computer appears to be offline. Results may be incomplete.", "warning")
        self.status.setText("Checking all sources…")
        self.b_check.setEnabled(False)

        def err(m, d):
            self.b_check.setEnabled(True)
            self.banner.show_message(m, "danger")

        if not self.ctx.scanner.last:
            self.main.state.rescan()
        self.main.state.check_updates(on_error=err)

    def _on_updates(self, res) -> None:
        self.b_check.setEnabled(True)
        if res is not None and res.errors:
            self.banner.show_message("Some sources could not be checked: " +
                                     "; ".join(f"{source_label(k)}: {v}" for k, v in res.errors.items()), "warning")
        self.model.set_rows(self.ctx.updater.cached or [])
        self.hmodel.set_rows(self.ctx.db.update_history())
        self._filters()

    def refresh_lists(self) -> None:
        cmds = self.ctx.updater.refresh_commands()
        if not cmds:
            self.banner.show_message("The package sources on this computer refresh automatically.", "info")
            return
        from ...core.models import OperationPreview

        pv = OperationPreview("Refresh package lists", "Download the latest package indexes from the configured "
                              "repositories. No software is installed or changed.", commands=cmds,
                              needs_admin=any(c.needs_admin for c in cmds))
        if ReviewDialog("Refresh package lists", [(pv.title, pv)], "Refresh").exec() != ReviewDialog.Accepted:
            return
        dlg = OperationDialog("Refreshing package lists",
                              [("Package lists", lambda tok, out: self.ctx.updater.refresh_metadata(tok, out))], self)
        dlg.completed.connect(lambda _: self.check())
        dlg.exec()

    def update_selected(self) -> None:
        ups = self.model.checked_objects()
        if ups:
            run_update_flow(self.main, ups)
