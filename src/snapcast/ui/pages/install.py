from __future__ import annotations

import html

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHeaderView, QSplitter, QTableView,
                               QTabWidget, QVBoxLayout, QWidget)

from ...catalog.catalog import CATALOG_CATEGORIES
from ...catalog.library import FORMAT_LABELS
from ...detection.system_info import human_bytes
from ...installer.engine import InstallRequest
from ..models import Column, FilterProxy, ObjectTableModel
from ..widgets import Card, Page, SearchBox, button, hbox, label, pal
from .common import run_install_flow
from .library import integrity_text


def _table(model, proxy) -> QTableView:
    proxy.setSourceModel(model)
    t = QTableView()
    t.setModel(proxy)
    t.setSortingEnabled(True)
    t.sortByColumn(0, Qt.AscendingOrder)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.verticalHeader().hide()
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    return t


class InstallPage(Page):
    def __init__(self, main):
        super().__init__(main, "Install Applications",
                         "Choose applications from your USB library or from trusted package sources, review the "
                         "plan, then install.")
        self.methods: dict[str, str] = {}      # catalog id -> chosen source key
        self.tabs = QTabWidget()

        # --- USB library tab -----------------------------------------------------
        lib_w = QWidget()
        ll = QVBoxLayout(lib_w)
        ll.setContentsMargins(0, 8, 0, 0)
        self.lib_search = SearchBox("Search USB library…")
        ll.addLayout(hbox(self.lib_search, None))
        lib = self.ctx.library
        self.lib_model = ObjectTableModel([
            Column("Name", lambda i: i["name"]), Column("Version", lambda i: i["version"]),
            Column("Format", lambda i: FORMAT_LABELS.get(i["format"], i["format"])),
            Column("Arch", lambda i: i["arch"]), Column("Size", lambda i: human_bytes(i["size"]), sort=lambda i: i["size"]),
            Column("Integrity", integrity_text),
            Column("Status", lambda i: lib.compatibility(i)[1] or "Ready",
                   foreground=lambda i: QColor(pal().muted if not lib.compatibility(i)[0] else pal().text)),
        ], checkable=True)
        self.lib_model.check_enabled = lambda i: lib.compatibility(i)[0]
        self.lib_proxy = FilterProxy(lambda i: f"{i['name']} {i['category']} {i['publisher']}")
        self.lib_table = _table(self.lib_model, self.lib_proxy)
        for c, w in enumerate((240, 90, 190, 60, 80, 130)):
            self.lib_table.setColumnWidth(c, w)
        ll.addWidget(self.lib_table, 1)
        self.lib_empty = label("No installers for this operating system are on the drive. Use the Downloads page "
                               "to fetch some, or the Software Library page to add files.", role="muted", wrap=True)
        ll.addWidget(self.lib_empty)
        self.tabs.addTab(lib_w, "From USB library")

        # --- Catalog tab -----------------------------------------------------------
        cat_w = QWidget()
        cl = QVBoxLayout(cat_w)
        cl.setContentsMargins(0, 8, 0, 0)
        self.cat_search = SearchBox("Search catalog…")
        self.cat_filter = QComboBox()
        self.cat_filter.addItems(["All categories", *CATALOG_CATEGORIES])
        self.hide_installed = QCheckBox("Hide installed")
        cl.addLayout(hbox(self.cat_search, self.cat_filter, self.hide_installed, None))
        split = QSplitter()
        self.cat_model = ObjectTableModel([
            Column("Name", lambda a: a["name"]),
            Column("Category", lambda a: a["category"]),
            Column("Installed", lambda a: self._installed_version(a),
                   foreground=lambda a: QColor(pal().success) if self._installed_version(a) else None),
            Column("Method", lambda a: self._method_label(a)),
        ], checkable=True)
        self.cat_model.check_enabled = lambda a: bool(self._methods(a))
        self.cat_proxy = FilterProxy(lambda a: f"{a['name']} {a['category']} {a['description']} {a['publisher']}")
        self.cat_table = _table(self.cat_model, self.cat_proxy)
        for c, w in enumerate((240, 170, 130)):
            self.cat_table.setColumnWidth(c, w)
        split.addWidget(self.cat_table)
        self.detail = Card()
        self.d_title = label("", role="section", wrap=True)
        self.d_body = label("", wrap=True, selectable=True)
        self.d_body.setOpenExternalLinks(True)
        self.d_method = QComboBox()
        self.detail.lay.addWidget(self.d_title)
        self.detail.lay.addWidget(self.d_body)
        self.detail.lay.addWidget(label("Installation method", role="muted"))
        self.detail.lay.addWidget(self.d_method)
        self.detail.lay.addStretch()
        self.detail.setMinimumWidth(320)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        cl.addWidget(split, 1)
        self.tabs.addTab(cat_w, "From trusted sources")
        self.root.addWidget(self.tabs, 1)

        self.silent = QCheckBox("Use silent installation where officially supported")
        self.go_btn = button("Review && install", kind="primary", icon_name="install")
        self.go_btn.clicked.connect(self.review)
        self.root.addLayout(hbox(self.silent, None, self.go_btn))

        self.lib_search.debounced.connect(lambda: self.lib_proxy.set_search(self.lib_search.text()))
        self.cat_search.debounced.connect(lambda: self.cat_proxy.set_search(self.cat_search.text()))
        self.cat_filter.currentIndexChanged.connect(self._cat_filters)
        self.hide_installed.toggled.connect(self._cat_filters)
        self.cat_table.selectionModel().currentRowChanged.connect(self._show_detail)
        self.d_method.currentIndexChanged.connect(self._method_changed)
        self.lib_model.dataChanged.connect(self._update_btn)
        self.cat_model.dataChanged.connect(self._update_btn)
        self.tabs.currentChanged.connect(self._update_btn)
        main.state.library_changed.connect(self.load_library)
        main.state.scan_finished.connect(lambda _: self.cat_model.layoutChanged.emit())
        main.state.settings_changed.connect(self._silent_state)
        self._silent_state()
        self.load_library()
        self.load_catalog()

    # -- data ------------------------------------------------------------------
    def _methods(self, app):
        return self.ctx.catalog.install_methods(app, self.ctx.sources)

    def _method_label(self, app) -> str:
        ms = self._methods(app)
        if not ms:
            return "Not available here"
        key = self.methods.get(app["id"], ms[0].source_key)
        return next((m.label for m in ms if m.source_key == key), ms[0].label)

    def _installed_version(self, app) -> str:
        a = self.ctx.scanner.find_by_catalog(app["id"])
        return a.version or "Installed" if a else ""

    def _silent_state(self) -> None:
        allowed = self.ctx.settings.allow_silent_install
        self.silent.setEnabled(allowed)
        if not allowed:
            self.silent.setChecked(False)
        self.silent.setToolTip("" if allowed else "Silent installation is disabled. Enable it in Settings.")

    def on_show(self) -> None:
        self.load_library()
        self.cat_model.layoutChanged.emit()

    def load_library(self) -> None:
        items = self.ctx.library.items_for_host()
        self.lib_model.set_rows(items)
        self.lib_empty.setVisible(not items)
        self._update_btn()

    def load_catalog(self) -> None:
        self.cat_model.set_rows(self.ctx.catalog.apps(self.ctx.system.os_family))
        self._cat_filters()

    def _cat_filters(self) -> None:
        c = self.cat_filter.currentText()
        self.cat_proxy.set_predicate("cat", None if c == "All categories" else (lambda a: a["category"] == c))
        self.cat_proxy.set_predicate("inst", (lambda a: not self._installed_version(a))
                                     if self.hide_installed.isChecked() else None)

    def _show_detail(self, current, _prev=None) -> None:
        if not current.isValid():
            return
        a = self.cat_proxy.object_at(current)
        self._detail_app = a
        self.d_title.setText(html.escape(a["name"]))
        ver = a.get("latest_verified_version")
        body = (f"{html.escape(a['description'])}<br><br>"
                f"<b>Publisher:</b> {html.escape(a['publisher'])}<br>"
                f"<b>License:</b> {html.escape(a['license'])}<br>"
                f"<b>Website:</b> <a href='{html.escape(a['homepage'])}'>{html.escape(a['homepage'])}</a><br>"
                + (f"<b>Requirements:</b> {html.escape(a['requirements'])}<br>" if a.get("requirements") else "")
                + (f"<b>Latest verified version:</b> {html.escape(ver)} ({html.escape(a['latest_verified_source'])})<br>"
                   if ver else ""))
        inst = self.ctx.scanner.find_by_catalog(a["id"])
        if inst:
            body += f"<br><b>Installed:</b> {html.escape(inst.version)} via {html.escape(inst.source)}"
        self.d_body.setText(body)
        self.d_method.blockSignals(True)
        self.d_method.clear()
        ms = self._methods(a)
        for m in ms:
            self.d_method.addItem(f"{m.label} — {', '.join(m.candidates)}", m.source_key)
        if not ms:
            self.d_method.addItem("No supported method on this computer", None)
        key = self.methods.get(a["id"])
        if key:
            self.d_method.setCurrentIndex(max(0, self.d_method.findData(key)))
        self.d_method.blockSignals(False)

    def _method_changed(self) -> None:
        a = getattr(self, "_detail_app", None)
        if a and self.d_method.currentData():
            self.methods[a["id"]] = self.d_method.currentData()
            self.cat_model.layoutChanged.emit()

    def _update_btn(self, *a) -> None:
        n = len(self.lib_model.checked) + len(self.cat_model.checked)
        self.go_btn.setEnabled(n > 0)
        self.go_btn.setText(f"Review && install ({n})" if n else "Review && install")

    def review(self) -> None:
        reqs = [InstallRequest(i["name"], library_item_id=i["id"]) for i in self.lib_model.checked_objects()]
        for a in self.cat_model.checked_objects():
            ms = self._methods(a)
            if ms:
                reqs.append(InstallRequest(a["name"], catalog_id=a["id"],
                                           source_key=self.methods.get(a["id"], ms[0].source_key)))
        if reqs:
            run_install_flow(self.main, reqs, silent=self.silent.isChecked())
