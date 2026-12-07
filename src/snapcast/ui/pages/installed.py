from __future__ import annotations

import csv
import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QHeaderView, QMenu,
                               QTableView, QVBoxLayout)

from ...catalog.catalog import CATALOG_CATEGORIES
from ...detection.system_info import human_bytes
from ..models import FilterProxy, ObjectTableModel
from ..widgets import Page, SearchBox, button, hbox, label
from .common import app_search_text, installed_columns, run_uninstall_flow, source_label


class AppDetailsDialog(QDialog):
    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.setWindowTitle(app.name)
        self.resize(560, 420)
        lay = QVBoxLayout(self)
        lay.addWidget(label(html.escape(app.name), role="title"))
        rows = [
            ("Version", app.version), ("Publisher", app.publisher), ("Source", source_label(app.source)),
            ("Package / identifier", app.package_id), ("Installation location", app.install_location),
            ("Size", human_bytes(app.size_bytes) if app.size_bytes else "Unknown"),
            ("Architecture", app.arch), ("Category", app.extra.get("category", "")),
            ("Update available", app.update_available or "No"),
            ("Uninstall method", app.uninstall_hint or "Not supported"),
            ("Description", app.extra.get("summary", "")),
        ]
        text = "".join(f"<tr><td style='padding:3px 12px 3px 0;color:gray'>{k}</td><td>{html.escape(str(v))}</td></tr>"
                       for k, v in rows if v)
        lay.addWidget(label(f"<table>{text}</table>", wrap=True, selectable=True))
        lay.addStretch()
        close = button("Close")
        close.clicked.connect(self.accept)
        lay.addWidget(close, alignment=Qt.AlignRight)


class InstalledPage(Page):
    def __init__(self, main):
        super().__init__(main, "Installed Applications",
                         "Everything installed on this computer, from every supported package source.")
        self.btn_scan = self.header.add_action(button("Rescan", icon_name="refresh"))
        self.btn_export = self.header.add_action(button("Export CSV"))
        self.btn_scan.clicked.connect(main.state.rescan)
        self.btn_export.clicked.connect(self.export)

        self.search = SearchBox("Search name, publisher, package id…")
        self.source = QComboBox()
        self.category = QComboBox()
        self.category.addItems(["All categories", *CATALOG_CATEGORIES, "Uncategorized"])
        self.system_pkgs = QCheckBox("Show libraries and system packages")
        self.system_pkgs.setChecked(self.ctx.settings.show_system_packages)
        self.count = label("", role="muted")
        self.root.addLayout(hbox(self.search, self.source, self.category, self.system_pkgs, None, self.count))

        self.model = ObjectTableModel(installed_columns())
        self.proxy = FilterProxy(app_search_text)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setStretchLastSection(False)
        for col, w in enumerate((260, 140, 160, 110, 150, 220, 80, 100, 80)):
            self.table.setColumnWidth(col, w)
        self.table.doubleClicked.connect(self.details)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)
        self.root.addWidget(self.table, 1)

        self.btn_details = button("Details")
        self.btn_remove = button("Uninstall…", kind="danger", icon_name="uninstall")
        self.btn_backup = button("Back up…", icon_name="backup")
        self.btn_details.clicked.connect(lambda: self.details(self.table.currentIndex()))
        self.btn_remove.clicked.connect(self.uninstall_selected)
        self.btn_backup.clicked.connect(self.backup_selected)
        self.root.addLayout(hbox(label("Tip: double-click an application for details.", role="muted"), None,
                                 self.btn_details, self.btn_backup, self.btn_remove))

        self.search.debounced.connect(lambda: (self.proxy.set_search(self.search.text()), self._count()))
        self.source.currentIndexChanged.connect(self._filters)
        self.category.currentIndexChanged.connect(self._filters)
        self.system_pkgs.toggled.connect(self._filters)
        main.state.scan_started.connect(lambda: self.count.setText("Scanning…"))
        main.state.scan_finished.connect(lambda _: self.load())
        self._filters()

    def on_show(self) -> None:
        if self.ctx.scanner.last and not self.model.rows:
            self.load()

    def load(self) -> None:
        res = self.ctx.scanner.last
        if not res:
            self.count.setText("Scan failed." if not self.main.state.scanning else "Scanning…")
            return
        self.model.set_rows(res.apps)
        current = self.source.currentData()
        self.source.blockSignals(True)
        self.source.clear()
        self.source.addItem("All sources", None)
        for key in sorted({a.source for a in res.apps}):
            self.source.addItem(source_label(key), key)
        idx = self.source.findData(current)
        self.source.setCurrentIndex(max(0, idx))
        self.source.blockSignals(False)
        if res.errors:
            self.banner.show_message("Some sources could not be scanned: " +
                                     "; ".join(f"{source_label(k)}: {v}" for k, v in res.errors.items()), "warning")
        else:
            self.banner.hide()
        self._filters()

    def _filters(self) -> None:
        src = self.source.currentData()
        self.proxy.set_predicate("source", (lambda a: a.source == src) if src else None)
        cat = self.category.currentText()
        if cat == "All categories":
            self.proxy.set_predicate("cat", None)
        elif cat == "Uncategorized":
            self.proxy.set_predicate("cat", lambda a: not a.extra.get("category"))
        else:
            self.proxy.set_predicate("cat", lambda a: a.extra.get("category") == cat)
        self.proxy.set_predicate("apps", None if self.system_pkgs.isChecked() else (lambda a: a.is_application))
        self._count()

    def _count(self) -> None:
        self.count.setText(f"{self.proxy.rowCount()} shown · {len(self.model.rows)} total")

    def selected(self):
        rows = {i.row() for i in self.table.selectionModel().selectedRows()}
        return [self.proxy.object_at(self.proxy.index(r, 0)) for r in sorted(rows)]

    def details(self, index) -> None:
        if index.isValid():
            AppDetailsDialog(self.proxy.object_at(index), self).exec()

    def context_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        m = QMenu(self)
        m.addAction("Details", lambda: self.details(idx))
        m.addAction("Back up…", self.backup_selected)
        m.addAction("Uninstall…", self.uninstall_selected)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def uninstall_selected(self) -> None:
        apps = self.selected()
        if not apps:
            self.banner.show_message("Select one or more applications first.", "info")
            return
        run_uninstall_flow(self.main, apps, silent=False)

    def backup_selected(self) -> None:
        apps = self.selected()
        if apps:
            self.main.go("backup")
            self.main.pages["backup"].preselect(apps[0])

    def export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export installed applications", "installed-applications.csv",
                                              "CSV (*.csv)")
        if not path:
            return
        cols = installed_columns()
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow([c.title for c in cols] + ["Package ID"])
            for r in range(self.proxy.rowCount()):
                a = self.proxy.object_at(self.proxy.index(r, 0))
                w.writerow([c.getter(a) for c in cols] + [a.package_id])
        self.main.toast(f"Exported {self.proxy.rowCount()} rows to {path}")
