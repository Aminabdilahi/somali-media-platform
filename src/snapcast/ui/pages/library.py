from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QFormLayout, QHeaderView,
                               QLineEdit, QMessageBox, QTableView, QVBoxLayout)

from ...catalog.library import FORMAT_LABELS, detect_format, guess_arch, guess_name_version
from ...core.paths import LIBRARY_CATEGORIES
from ...detection.system_info import human_bytes
from ..dialogs import run_with_busy
from ..models import Column, FilterProxy, ObjectTableModel
from ..widgets import Page, SearchBox, button, hbox, label, pal


def integrity_text(i: dict) -> str:
    if i.get("expected_sha256"):
        return "Publisher checksum"
    if i.get("sha256"):
        return "Recorded checksum"
    return "None"


class AddInstallerDialog(QDialog):
    def __init__(self, path: Path, os_family: str, catalog: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add installer to the USB library")
        self.resize(560, 420)
        lay = QVBoxLayout(self)
        lay.addWidget(label(f"<b>{path.name}</b>", wrap=True))
        lay.addWidget(label(FORMAT_LABELS.get(detect_format(path.name, os_family) or "", "Unknown format")
                            + f" · {human_bytes(path.stat().st_size)}", role="muted"))
        form = QFormLayout()
        name, version = guess_name_version(path.name)
        self.os = QComboBox()
        self.os.addItem("Windows", "windows")
        self.os.addItem("Linux", "linux")
        self.os.setCurrentIndex(0 if os_family == "windows" else 1)
        self.category = QComboBox()
        self.category.addItems(LIBRARY_CATEGORIES)
        self.app = QComboBox()
        self.app.addItem("(not linked to the catalog)", None)
        for a in catalog:
            self.app.addItem(a["name"], a["id"])
        self.name = QLineEdit(name)
        self.version = QLineEdit(version)
        self.arch = QComboBox()
        self.arch.addItems(["any", "x64", "x86", "arm64"])
        self.arch.setCurrentText(guess_arch(path.name))
        self.publisher = QLineEdit()
        self.sha = QLineEdit()
        self.sha.setPlaceholderText("Optional: SHA-256 published by the vendor (strongly recommended)")
        self.silent = QLineEdit()
        self.silent.setPlaceholderText('Optional: documented silent switches, e.g. /S or --mode unattended')
        self.url = QLineEdit()
        self.url.setPlaceholderText("Official download page")
        for t, w in (("Operating system", self.os), ("Category", self.category), ("Catalog application", self.app),
                     ("Name", self.name), ("Version", self.version), ("Architecture", self.arch),
                     ("Publisher", self.publisher), ("Publisher SHA-256", self.sha), ("Silent switches", self.silent),
                     ("Source URL", self.url)):
            form.addRow(t, w)
        lay.addLayout(form)
        lay.addWidget(label("The file is copied to the drive and verified after copying. Its checksum is "
                            "re-verified before every installation.", role="muted", wrap=True))
        row = hbox(None)
        cancel = button("Cancel")
        ok = button("Add to library", kind="primary")
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)
        self.app.currentIndexChanged.connect(self._link)

    def _link(self) -> None:
        if self.app.currentData():
            self.name.setText(self.app.currentText())

    def meta(self) -> dict:
        silent = self.silent.text().strip()
        return {"name": self.name.text().strip(), "version": self.version.text().strip(),
                "app_id": self.app.currentData(), "arch": self.arch.currentText(),
                "publisher": self.publisher.text().strip(), "sha256": self.sha.text().strip().lower(),
                "silent_args": silent.split() if silent else [], "source_url": self.url.text().strip()}


class LibraryPage(Page):
    def __init__(self, main):
        super().__init__(main, "Software Library",
                         "Installers and portable applications stored on your SnapCast drive.")
        b_add = self.header.add_action(button("Add installer…", kind="primary", icon_name="plus"))
        b_scan = self.header.add_action(button("Rescan library", icon_name="refresh"))
        b_open = self.header.add_action(button("Open folder", icon_name="folder"))
        b_add.clicked.connect(self.add)
        b_scan.clicked.connect(self.rescan)
        b_open.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.layout.software))))

        self.search = SearchBox("Search library…")
        self.os = QComboBox()
        self.os.addItem("This computer's OS", self.ctx.system.os_family.value)
        self.os.addItem("All operating systems", None)
        self.os.addItem("Windows", "windows")
        self.os.addItem("Linux", "linux")
        self.cat = QComboBox()
        self.cat.addItems(["All categories", *LIBRARY_CATEGORIES])
        self.count = label("", role="muted")
        self.root.addLayout(hbox(self.search, self.os, self.cat, None, self.count))

        lib = self.ctx.library
        cols = [
            Column("Name", lambda i: i["name"], tooltip=lambda i: i["description"] or i["rel_path"]),
            Column("Version", lambda i: i["version"]),
            Column("OS", lambda i: i["os"].title()),
            Column("Arch", lambda i: i["arch"]),
            Column("Format", lambda i: FORMAT_LABELS.get(i["format"], i["format"])),
            Column("Category", lambda i: i["category"]),
            Column("Size", lambda i: human_bytes(i["size"]), sort=lambda i: i["size"]),
            Column("Integrity", integrity_text, tooltip=lambda i: f"SHA-256: {i['sha256'] or '—'}\n"
                   f"Publisher: {i['expected_sha256'] or '—'}\nSignature: {i['signature_status'] or 'not checked'}"),
            Column("Compatible", lambda i: "Yes" if lib.compatibility(i)[0] else "No",
                   tooltip=lambda i: lib.compatibility(i)[1],
                   foreground=lambda i: QColor(pal().success if lib.compatibility(i)[0] else pal().muted)),
        ]
        self.model = ObjectTableModel(cols)
        self.proxy = FilterProxy(lambda i: f"{i['name']} {i['version']} {i['category']} {i['publisher']} {i['format']}")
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
        for c, w in enumerate((240, 100, 80, 60, 200, 120, 90, 140, 90)):
            self.table.setColumnWidth(c, w)
        self.root.addWidget(self.table, 1)
        self.empty = label("The library is empty. Add installers with “Add installer…”, download them from the "
                           "Downloads page, or copy files into the Software folder on the drive and rescan.",
                           role="muted", wrap=True)
        self.root.addWidget(self.empty)

        b_install = button("Install selected", kind="primary", icon_name="install")
        b_remove = button("Remove from library…", icon_name="uninstall")
        b_install.clicked.connect(self.install_selected)
        b_remove.clicked.connect(self.remove_selected)
        self.root.addLayout(hbox(None, b_remove, b_install))

        self.search.debounced.connect(lambda: (self.proxy.set_search(self.search.text()), self._count()))
        self.os.currentIndexChanged.connect(self._filters)
        self.cat.currentIndexChanged.connect(self._filters)
        main.state.library_changed.connect(self.load)
        self.load()

    def on_show(self) -> None:
        self.load()

    def load(self) -> None:
        self.model.set_rows(self.ctx.db.library_items())
        self.empty.setVisible(not self.model.rows)
        self._filters()

    def _filters(self) -> None:
        os_ = self.os.currentData()
        self.proxy.set_predicate("os", (lambda i: i["os"] == os_) if os_ else None)
        cat = self.cat.currentText()
        self.proxy.set_predicate("cat", None if cat == "All categories" else (lambda i: i["category"] == cat))
        self._count()

    def _count(self) -> None:
        self.count.setText(f"{self.proxy.rowCount()} shown · {len(self.model.rows)} on drive")

    def selected(self) -> list[dict]:
        rows = {i.row() for i in self.table.selectionModel().selectedRows()}
        return [self.proxy.object_at(self.proxy.index(r, 0)) for r in sorted(rows)]

    def rescan(self) -> None:
        run_with_busy(self.main, "Scanning the USB software library (new files are checksummed)…",
                      lambda t, o, p: self.ctx.library.scan(t, o),
                      lambda st: (self.main.state.library_changed.emit(),
                                  self.main.toast(f"Library: {st.total} item(s), {st.hashed} new checksum(s).")),
                      lambda m, d: self.banner.show_message(m, "danger"))

    def add(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose an installer or package")
        if not path:
            return
        p = Path(path)
        os_family = "windows" if p.suffix.lower() in (".exe", ".msi", ".msix", ".msixbundle", ".appx") else "linux"
        if not detect_format(p.name, os_family):
            QMessageBox.warning(self, "SnapCast", f"{p.name} is not a supported installer or package format.")
            return
        dlg = AddInstallerDialog(p, os_family, self.ctx.catalog.apps(), self)
        if dlg.exec() != QDialog.Accepted:
            return
        meta = dlg.meta()
        if meta["sha256"] and (len(meta["sha256"]) != 64 or any(c not in "0123456789abcdef" for c in meta["sha256"])):
            QMessageBox.warning(self, "SnapCast", "The SHA-256 checksum must be 64 hexadecimal characters.")
            return
        target_os, category = dlg.os.currentData(), dlg.category.currentText()

        def work(t, o, pr):
            o("Copying and verifying…")
            return self.ctx.library.add_file(p, target_os, category, meta, cancel=t)

        def done(_):
            self.ctx.db.log_activity("library-add", meta["name"], "ok", p.name)
            self.main.state.library_changed.emit()
            self.main.state.activity_changed.emit()
            self.banner.show_message(f"{p.name} was added to the library and verified.", "success")

        def err(m, d):
            self.banner.show_message(m, "danger")

        run_with_busy(self.main, f"Adding {p.name} to the USB library…", work, done, err)

    def remove_selected(self) -> None:
        items = self.selected()
        if not items:
            return
        names = "\n".join(f"• {i['name']} ({Path(i['rel_path']).name})" for i in items)
        if QMessageBox.question(self, "Remove from library",
                                f"Permanently delete these files from the SnapCast drive?\n\n{names}\n\n"
                                "Installed applications are not affected.") != QMessageBox.Yes:
            return
        for i in items:
            try:
                self.ctx.library.remove_item(i["id"])
                self.ctx.db.log_activity("library-remove", i["name"], "ok", i["rel_path"])
            except Exception as e:  # noqa: BLE001
                self.banner.show_message(f"Could not remove {i['name']}: {e}", "danger")
        self.main.state.library_changed.emit()
        self.main.state.activity_changed.emit()

    def install_selected(self) -> None:
        items = self.selected()
        if not items:
            self.banner.show_message("Select installers to install.", "info")
            return
        from ...installer.engine import InstallRequest
        from .common import run_install_flow

        reqs = [InstallRequest(i["name"], library_item_id=i["id"]) for i in items]
        silent = self.ctx.settings.allow_silent_install and any(json.loads(i["silent_args"] or "[]") for i in items)
        run_install_flow(self.main, reqs, silent=silent)
