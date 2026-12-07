from __future__ import annotations

import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QHeaderView, QListWidget,
                               QProgressBar, QSplitter, QTableView, QVBoxLayout)

from ...catalog.catalog import CATALOG_CATEGORIES
from ...installer.engine import InstallRequest
from .. import icons
from ..models import Column, FilterProxy, ObjectTableModel
from ..widgets import Card, Page, SearchBox, button, hbox, label, pal
from ..workers import submit
from .common import run_install_flow


class DownloadRow(QFrame):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        self.title = label(title)
        self.title.setMinimumWidth(240)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.status = label("Starting…", role="muted")
        self.status.setMinimumWidth(260)
        self.cancel = button("Cancel", kind="ghost")
        lay.addWidget(self.title)
        lay.addWidget(self.bar, 1)
        lay.addWidget(self.status)
        lay.addWidget(self.cancel)

    def progress(self, done: int, total: int) -> None:
        if total:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(1000 * done / total))
            self.status.setText(f"{done / 1048576:.1f} / {total / 1048576:.1f} MB")
        else:
            self.status.setText(f"{done / 1048576:.1f} MB")

    def finish(self, ok: bool, msg: str) -> None:
        self.bar.setRange(0, 1)
        self.bar.setValue(1 if ok else 0)
        p = pal()
        self.status.setText(("✓ " if ok else "✗ ") + msg[:120])
        self.status.setToolTip(msg)
        self.status.setStyleSheet(f"color: {p.success if ok else p.danger}")
        self.cancel.setText("Dismiss")


class DownloadsPage(Page):
    def __init__(self, main):
        super().__init__(main, "Downloads",
                         "Software catalog with official sources. Download installers to your USB drive for "
                         "offline use, or install directly from trusted channels.")
        b_reload = self.header.add_action(button("Reload catalog", icon_name="refresh"))
        b_reload.clicked.connect(self.reload_catalog)

        self.search = SearchBox("Search catalog…")
        self.os_filter = QComboBox()
        self.os_filter.addItem("For this computer", self.ctx.system.os_family.value)
        self.os_filter.addItem("All operating systems", None)
        self.os_filter.addItem("Windows", "windows")
        self.os_filter.addItem("Linux", "linux")
        self.root.addLayout(hbox(self.search, self.os_filter, None))

        split = QSplitter()
        self.cats = QListWidget()
        self.cats.setMaximumWidth(230)
        self.cats.addItem("All categories")
        for c in CATALOG_CATEGORIES:
            self.cats.addItem(c)
        self.cats.setCurrentRow(0)
        split.addWidget(self.cats)

        self.model = ObjectTableModel([
            Column("Application", lambda a: a["name"]),
            Column("Category", lambda a: a["category"]),
            Column("Platforms", lambda a: ", ".join(o.title() for o in a["os"])),
            Column("License", lambda a: a["license"]),
            Column("Installed", self._installed),
        ])
        self.proxy = FilterProxy(lambda a: f"{a['name']} {a['description']} {a['publisher']} {a['category']}")
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        for c, w in enumerate((210, 170, 120, 150)):
            self.table.setColumnWidth(c, w)
        split.addWidget(self.table)

        self.card = Card()
        self.card.setMinimumWidth(340)
        self.d_icon = label()
        self.d_title = label("Select an application", role="section", wrap=True)
        self.d_body = label("", wrap=True, selectable=True)
        self.d_body.setOpenExternalLinks(True)
        self.d_version = label("", role="muted", wrap=True)
        self.b_version = button("Check latest verified version", icon_name="shield")
        self.b_install = button("Install on this computer", kind="primary", icon_name="install")
        self.pm_combo = QComboBox()
        self.b_pm = button("Download to USB", icon_name="downloads")
        self.dl_combo = QComboBox()
        self.b_dl = button("Download official installer", icon_name="downloads")
        self.card.lay.addLayout(hbox(self.d_icon, self.d_title, None))
        for w in (self.d_body, self.d_version, self.b_version, self.b_install,
                  label("Download via package manager (verified)", role="muted"), self.pm_combo, self.b_pm,
                  label("Official direct download", role="muted"), self.dl_combo, self.b_dl):
            self.card.lay.addWidget(w)
        self.card.lay.addStretch()
        split.addWidget(self.card)
        split.setStretchFactor(1, 3)
        split.setStretchFactor(2, 2)
        self.root.addWidget(split, 1)

        q = Card(margins=10, spacing=4)
        q.lay.addWidget(label("Download queue", role="section"))
        self.queue = QVBoxLayout()
        self.queue_empty = label("No downloads yet. Downloads continue in the background while you use other pages.",
                                 role="muted")
        self.queue.addWidget(self.queue_empty)
        q.lay.addLayout(self.queue)
        self.root.addWidget(q)

        self.search.debounced.connect(lambda: self.proxy.set_search(self.search.text()))
        self.os_filter.currentIndexChanged.connect(self._filters)
        self.cats.currentRowChanged.connect(self._filters)
        self.table.selectionModel().currentRowChanged.connect(self._selected)
        self.b_version.clicked.connect(self.check_version)
        self.b_install.clicked.connect(self.install)
        self.b_pm.clicked.connect(self.download_pm)
        self.b_dl.clicked.connect(self.download_direct)
        main.state.scan_finished.connect(lambda _: self.model.layoutChanged.emit())
        self._app = None
        self.load()
        self._show(None)

    def _installed(self, a) -> str:
        inst = self.ctx.scanner.find_by_catalog(a["id"])
        return (inst.version or "Installed") if inst else ""

    def load(self) -> None:
        self.model.set_rows(self.ctx.catalog.apps())
        self._filters()

    def reload_catalog(self) -> None:
        n, problems = self.ctx.catalog.load()
        self.ctx.catalog_problems = problems
        self.load()
        if problems:
            self.banner.show_message(f"Catalog reloaded: {n} applications, {len(problems)} invalid entries skipped "
                                     "(see Settings → Catalog).", "warning")
        else:
            self.banner.show_message(f"Catalog reloaded: {n} applications.", "success")

    def _filters(self) -> None:
        os_ = self.os_filter.currentData()
        self.proxy.set_predicate("os", (lambda a: os_ in a["os"]) if os_ else None)
        row = self.cats.currentRow()
        cat = None if row <= 0 else self.cats.item(row).text()
        self.proxy.set_predicate("cat", (lambda a: a["category"] == cat) if cat else None)

    def _selected(self, cur, _prev=None) -> None:
        self._show(self.proxy.object_at(cur) if cur.isValid() else None)

    def _show(self, a) -> None:
        self._app = a
        for w in (self.b_version, self.b_install, self.pm_combo, self.b_pm, self.dl_combo, self.b_dl):
            w.setEnabled(False)
        if a is None:
            self.d_body.setText("")
            self.d_version.setText("")
            return
        a = self.ctx.catalog.get(a["id"]) or a
        self._app = a
        p = pal()
        self.d_icon.setPixmap(icons.pixmap("box", p.accent, 26))
        self.d_title.setText(html.escape(a["name"]))
        pk = ", ".join(f"{k}: {v if isinstance(v, str) else (v[0] if isinstance(v, list) else v.get('id'))}"
                       for k, v in a["packages"].items())
        self.d_body.setText(
            f"{html.escape(a['description'])}<br><br><b>Publisher:</b> {html.escape(a['publisher'])}<br>"
            f"<b>License:</b> {html.escape(a['license'])}<br>"
            f"<b>Supported:</b> {', '.join(o.title() for o in a['os'])}<br>"
            f"<b>Official source:</b> <a href='{html.escape(a['homepage'])}'>{html.escape(a['homepage'])}</a><br>"
            + (f"<b>Requirements:</b> {html.escape(a['requirements'])}<br>" if a.get("requirements") else "")
            + f"<b>Trusted packages:</b> {html.escape(pk) or '—'}<br>"
            f"<b>Integrity:</b> verified by the package manager's signatures; direct downloads are checked against "
            f"the publisher's checksum and digital signature.")
        v = a.get("latest_verified_version")
        self.d_version.setText(f"Latest verified version: {v} — {a['latest_verified_source']}" if v else
                               "Latest version not checked yet.")
        here = self.ctx.system.os_family.value in a["os"]
        methods = self.ctx.catalog.install_methods(a, self.ctx.sources) if here else []
        self.b_install.setEnabled(bool(methods))
        self.b_version.setEnabled(bool(methods) and self.ctx.system.network_online)
        self.pm_combo.clear()
        for key, lbl in (self.ctx.downloads.package_manager_options(a) if here else []):
            self.pm_combo.addItem(lbl, key)
        self.pm_combo.setEnabled(self.pm_combo.count() > 0)
        self.b_pm.setEnabled(self.pm_combo.count() > 0)
        if not self.pm_combo.count():
            self.pm_combo.addItem("Not available on this computer")
        self.dl_combo.clear()
        for d in a.get("downloads", []):
            self.dl_combo.addItem(f"{d['os'].title()} {d.get('arch', 'any')} · {d.get('filename') or d['url']}", d)
        self.dl_combo.setEnabled(self.dl_combo.count() > 0)
        self.b_dl.setEnabled(self.dl_combo.count() > 0)
        if not self.dl_combo.count():
            self.dl_combo.addItem("No direct download listed in the catalog")

    def check_version(self) -> None:
        a = self._app
        self.d_version.setText("Querying trusted sources…")

        def done(res):
            if res:
                self._show(self.ctx.catalog.get(a["id"]))
            else:
                self.d_version.setText("No trusted source reported a version for this application.")

        submit(lambda t, o, p: self.ctx.catalog.refresh_verified_version(a, self.ctx.sources, t), on_done=done,
               on_error=lambda m, d: self.d_version.setText(m))

    def install(self) -> None:
        a = self._app
        methods = self.ctx.catalog.install_methods(a, self.ctx.sources)
        if methods:
            run_install_flow(self.main, [InstallRequest(a["name"], catalog_id=a["id"], source_key=methods[0].source_key)],
                             silent=False)

    def _add_row(self, title: str) -> DownloadRow:
        self.queue_empty.hide()
        row = DownloadRow(title)
        self.queue.addWidget(row)
        return row

    def _run(self, row: DownloadRow, fn, name: str) -> None:
        def done(res):
            row.finish(res.ok, res.message + (f" {res.detail[-300:]}" if res.detail and not res.ok else ""))
            if res.ok:
                self.main.state.library_changed.emit()
            self.main.state.activity_changed.emit()
            self.main.toast(f"{name}: {res.message}")

        w = submit(fn, on_done=done, on_error=lambda m, d: row.finish(False, m), on_progress=row.progress,
                   on_output=lambda s: row.status.setText(s[-80:]), on_cancel=lambda: row.finish(False, "Cancelled"))
        row.cancel.clicked.connect(lambda: w.cancel() if row.cancel.text() == "Cancel" else row.deleteLater())

    def download_pm(self) -> None:
        a, key = self._app, self.pm_combo.currentData()
        if not a or not key:
            return
        row = self._add_row(f"{a['name']} ({key})")
        self._run(row, lambda t, o, p: self.ctx.downloads.via_package_manager(a, key, t, o), a["name"])

    def download_direct(self) -> None:
        a, d = self._app, self.dl_combo.currentData()
        if not a or not d:
            return
        if not self.ctx.system.network_online:
            self.banner.show_message("This computer appears to be offline.", "warning")
        row = self._add_row(f"{a['name']} · {d.get('filename', '')}")
        self._run(row, lambda t, o, p: self.ctx.downloads.direct(a, d, t, p, o), a["name"])
