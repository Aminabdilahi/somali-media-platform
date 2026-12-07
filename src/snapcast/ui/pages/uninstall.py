from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QCheckBox, QComboBox, QHeaderView, QTableView

from ..models import Column, FilterProxy, ObjectTableModel
from ..widgets import Page, SearchBox, button, hbox, label
from .common import app_search_text, run_uninstall_flow, source_label


class UninstallPage(Page):
    def __init__(self, main):
        super().__init__(main, "Uninstall Applications",
                         "Remove applications with their own supported uninstall mechanism. You will see exactly "
                         "what will be removed before anything happens.")
        self.btn_scan = self.header.add_action(button("Rescan", icon_name="refresh"))
        self.btn_scan.clicked.connect(main.state.rescan)
        self.search = SearchBox("Search applications…")
        self.source = QComboBox()
        self.only_removable = QCheckBox("Only removable")
        self.only_removable.setChecked(True)
        self.system_pkgs = QCheckBox("Include system packages")
        self.silent = QCheckBox("Silent removal where supported")
        self.count = label("", role="muted")
        self.root.addLayout(hbox(self.search, self.source, self.only_removable, self.system_pkgs, None, self.count))

        cols = [Column("Name", lambda a: a.name), Column("Version", lambda a: a.version),
                Column("Source", lambda a: source_label(a.source)), Column("Publisher", lambda a: a.publisher),
                Column("Removal method", lambda a: a.uninstall_hint or "Not supported", tooltip=lambda a: a.uninstall_hint)]
        self.model = ObjectTableModel(cols, checkable=True)
        self.model.check_enabled = lambda a: a.can_uninstall
        self.proxy = FilterProxy(app_search_text)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for c, w in enumerate((300, 160, 140, 200, 260)):
            self.table.setColumnWidth(c, w)
        self.root.addWidget(self.table, 1)
        self.model.dataChanged.connect(self._update_btn)
        self.table.clicked.connect(self._toggle)

        clear = button("Clear selection")
        clear.clicked.connect(lambda: (self.model.set_all_checked(False), self._update_btn()))
        self.go_btn = button("Review removal", kind="danger", icon_name="uninstall")
        self.go_btn.clicked.connect(self.review)
        self.root.addLayout(hbox(self.silent, None, clear, self.go_btn))
        self.silent.setEnabled(self.ctx.settings.allow_silent_install)
        self.silent.setToolTip("Enable silent operations in Settings first." if not self.silent.isEnabled() else
                               "Uses the publisher's documented quiet uninstall where available.")

        self.search.debounced.connect(lambda: (self.proxy.set_search(self.search.text()), self._count()))
        self.source.currentIndexChanged.connect(self._filters)
        self.only_removable.toggled.connect(self._filters)
        self.system_pkgs.toggled.connect(self._filters)
        main.state.scan_finished.connect(lambda _: self.load())
        main.state.settings_changed.connect(lambda: self.silent.setEnabled(self.ctx.settings.allow_silent_install))
        self._filters()
        self._update_btn()

    def _toggle(self, index) -> None:
        if index.column() != 0:
            src = self.proxy.mapToSource(index)
            obj = self.model.rows[src.row()]
            if self.model.check_enabled(obj):
                cur = src.row() in self.model.checked
                self.model.setData(self.model.index(src.row(), 0), 0 if cur else 2, Qt.CheckStateRole)

    def on_show(self) -> None:
        if self.ctx.scanner.last and not self.model.rows:
            self.load()

    def load(self) -> None:
        res = self.ctx.scanner.last
        if not res:
            return
        self.model.set_rows(res.apps)
        self.source.blockSignals(True)
        self.source.clear()
        self.source.addItem("All sources", None)
        for key in sorted({a.source for a in res.apps}):
            self.source.addItem(source_label(key), key)
        self.source.blockSignals(False)
        self._filters()
        self._update_btn()

    def _filters(self) -> None:
        src = self.source.currentData()
        self.proxy.set_predicate("source", (lambda a: a.source == src) if src else None)
        self.proxy.set_predicate("rm", (lambda a: a.can_uninstall) if self.only_removable.isChecked() else None)
        self.proxy.set_predicate("apps", None if self.system_pkgs.isChecked() else (lambda a: a.is_application))
        self._count()

    def _count(self) -> None:
        self.count.setText(f"{self.proxy.rowCount()} shown")

    def _update_btn(self, *a) -> None:
        n = len(self.model.checked)
        self.go_btn.setEnabled(n > 0)
        self.go_btn.setText(f"Review removal ({n})" if n else "Review removal")

    def review(self) -> None:
        apps = self.model.checked_objects()
        if apps:
            run_uninstall_flow(self.main, apps, silent=self.silent.isChecked())
