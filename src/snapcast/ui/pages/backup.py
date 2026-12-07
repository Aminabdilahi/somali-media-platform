from __future__ import annotations

import html
from datetime import datetime

from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHeaderView, QMessageBox, QScrollArea,
                               QSplitter, QTableView, QTabWidget, QVBoxLayout, QWidget)

from ...backup.engine import KIND_LABELS, BackupRequest
from ...core.models import OperationPreview
from ...detection.system_info import human_bytes
from ..dialogs import OperationDialog, ReviewDialog, run_with_busy
from ..models import Column, FilterProxy, ObjectTableModel
from ..widgets import Card, Page, SearchBox, button, hbox, label, pal
from .common import app_search_text, source_label


def _table(model, proxy):
    proxy.setSourceModel(model)
    t = QTableView()
    t.setModel(proxy)
    t.setSortingEnabled(True)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.verticalHeader().hide()
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    return t


def _fmt_ts(ts: str) -> str:
    try:
        return datetime.fromisoformat(ts).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ts


class BackupPage(Page):
    def __init__(self, main):
        super().__init__(main, "Backup and Restore",
                         "Save what is needed to bring an application back on another computer: its package or "
                         "installer and its supported configuration files.")
        b_open = self.header.add_action(button("Open backups folder", icon_name="folder"))
        b_open.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.layout.backups))))
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_create(), "Create backup")
        self.tabs.addTab(self._build_restore(), "Restore")
        self.root.addWidget(self.tabs, 1)
        main.state.scan_finished.connect(lambda _: self.load_apps())
        main.state.backups_changed.connect(self.load_backups)
        self.load_apps()
        self.load_backups()

    # ================================================================== create
    def _build_create(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 0)
        self.app_search = SearchBox("Search installed applications…")
        self.only_catalog = QCheckBox("Only applications with backup profiles")
        lay.addLayout(hbox(self.app_search, self.only_catalog, None))
        split = QSplitter()
        self.app_model = ObjectTableModel([
            Column("Application", lambda a: a.name), Column("Version", lambda a: a.version),
            Column("Source", lambda a: source_label(a.source)),
            Column("Profile", lambda a: "Yes" if a.extra.get("catalog_id") else "",
                   foreground=lambda a: QColor(pal().success)),
        ])
        self.app_proxy = FilterProxy(app_search_text)
        self.app_proxy.set_predicate("apps", lambda a: a.is_application)
        self.app_table = _table(self.app_model, self.app_proxy)
        for c, wd in enumerate((260, 130, 120)):
            self.app_table.setColumnWidth(c, wd)
        split.addWidget(self.app_table)

        self.opt_card = Card()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.opt_card)
        scroll.setMinimumWidth(380)
        self.o_title = label("Select an application", role="section", wrap=True)
        self.o_ref = QCheckBox(KIND_LABELS["package-reference"])
        self.o_ref_note = label("", role="muted", wrap=True)
        self.o_off = QCheckBox(KIND_LABELS["offline-package"])
        self.o_off_note = label("", role="muted", wrap=True)
        self.o_inst = QCheckBox(KIND_LABELS["installer"])
        self.o_inst_combo = QComboBox()
        self.o_cfg = QCheckBox(KIND_LABELS["configuration"])
        self.o_cfg_note = label("", role="muted", wrap=True)
        self.o_sens = QCheckBox("Include files that may contain passwords or keys")
        self.o_sens_note = label("Not recommended: anyone with the USB drive could read them.", tone="warning",
                                 wrap=True)
        self.o_port = QCheckBox(KIND_LABELS["portable"])
        self.o_honest = label("SnapCast does not copy installed program folders: that does not recreate a working "
                              "installation. Backups reinstall the application from its package or installer, then "
                              "restore supported settings.", role="muted", wrap=True)
        self.o_space = label("", role="muted")
        self.o_go = button("Create backup", kind="primary", icon_name="backup")
        for wd in (self.o_title, self.o_ref, self.o_ref_note, self.o_off, self.o_off_note, self.o_inst,
                   self.o_inst_combo, self.o_cfg, self.o_cfg_note, self.o_sens, self.o_sens_note, self.o_port,
                   self.o_honest, self.o_space):
            self.opt_card.lay.addWidget(wd)
        self.opt_card.lay.addStretch()
        self.opt_card.lay.addWidget(self.o_go)
        split.addWidget(scroll)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        lay.addWidget(split, 1)
        self.app_search.debounced.connect(lambda: self.app_proxy.set_search(self.app_search.text()))
        self.only_catalog.toggled.connect(lambda v: self.app_proxy.set_predicate(
            "cat", (lambda a: bool(a.extra.get("catalog_id"))) if v else None))
        self.app_table.selectionModel().currentRowChanged.connect(self._app_selected)
        self.o_cfg.toggled.connect(lambda v: (self.o_sens.setEnabled(v)))
        self.o_sens.toggled.connect(self.o_sens_note.setVisible)
        self.o_go.clicked.connect(self.create)
        self._current_app = None
        self._set_options(None)
        return w

    def load_apps(self) -> None:
        res = self.ctx.scanner.last
        self.app_model.set_rows(res.apps if res else [])

    def preselect(self, app) -> None:
        self.tabs.setCurrentIndex(0)
        self.app_search.setText(app.name)
        self.app_proxy.set_search(app.name)
        for r in range(self.app_proxy.rowCount()):
            if self.app_proxy.object_at(self.app_proxy.index(r, 0)) is app:
                self.app_table.selectRow(r)
                break

    def _app_selected(self, current, _prev=None) -> None:
        self._set_options(self.app_proxy.object_at(current) if current.isValid() else None)

    def _set_options(self, app) -> None:
        self._current_app = app
        widgets = (self.o_ref, self.o_off, self.o_inst, self.o_inst_combo, self.o_cfg, self.o_sens, self.o_port,
                   self.o_go)
        if app is None:
            for wd in widgets:
                wd.setEnabled(False)
            self.o_sens_note.hide()
            return
        opts = self.ctx.backup.options_for(app, app.extra.get("catalog_id"))
        self._opts = opts
        self.o_title.setText(html.escape(f"{app.name} {app.version}"))
        self.o_ref.setEnabled(opts.package_reference)
        self.o_ref.setChecked(opts.package_reference)
        self.o_ref_note.setText(opts.package_reference_note)
        self.o_off.setEnabled(opts.offline_package)
        self.o_off.setChecked(False)
        self.o_off_note.setText(opts.offline_note)
        self.o_inst_combo.clear()
        for it in opts.library_items:
            self.o_inst_combo.addItem(f"{it['name']} {it['version']} ({it['os']}, {it['format']})", it["id"])
        self.o_inst.setEnabled(bool(opts.library_items))
        self.o_inst_combo.setEnabled(bool(opts.library_items))
        self.o_inst.setChecked(False)
        if not opts.library_items:
            self.o_inst_combo.addItem("No matching installer in the USB library")
        existing = [(t, p) for t, p, ex in opts.config_paths if ex]
        self.o_cfg.setEnabled(bool(existing))
        self.o_cfg.setChecked(bool(existing))
        if opts.config_paths:
            self.o_cfg_note.setText("<br>".join(("✓ " if ex else "– ") + html.escape(t)
                                                for t, _, ex in opts.config_paths))
        else:
            self.o_cfg_note.setText("No configuration profile is known for this application.")
        self.o_sens.setEnabled(bool(existing))
        self.o_sens.setChecked(False)
        self.o_sens_note.hide()
        self.o_port.setEnabled(bool(opts.portable_path))
        self.o_port.setChecked(bool(opts.portable_path))
        self.o_go.setEnabled(any(x.isEnabled() for x in (self.o_ref, self.o_off, self.o_inst, self.o_cfg, self.o_port)))
        try:
            self.o_space.setText(f"Free space on drive: {human_bytes(self.ctx.drive_info().free_bytes)}")
        except Exception:  # noqa: BLE001
            pass

    def create(self) -> None:
        app = self._current_app
        if not app:
            return
        req = BackupRequest(app=app, catalog_id=app.extra.get("catalog_id"), name=app.name,
                            package_reference=self.o_ref.isChecked() and self.o_ref.isEnabled(),
                            offline_package=self.o_off.isChecked() and self.o_off.isEnabled(),
                            library_item_id=self.o_inst_combo.currentData() if self.o_inst.isChecked() else None,
                            configuration=self.o_cfg.isChecked() and self.o_cfg.isEnabled(),
                            portable=self.o_port.isChecked() and self.o_port.isEnabled(),
                            include_sensitive=self.o_sens.isChecked())
        if not any((req.package_reference, req.offline_package, req.library_item_id, req.configuration, req.portable)):
            self.banner.show_message("Select at least one thing to back up.", "info")
            return
        if req.include_sensitive and QMessageBox.warning(
                self, "Sensitive data", "The backup will include files that may contain passwords, keys or session "
                "cookies, stored unencrypted on the USB drive.\n\nContinue?",
                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return

        def job(tok, out):
            from ...core.models import OperationResult

            m = self.ctx.backup.create(req, tok, out)
            kinds = ", ".join(KIND_LABELS.get(k, k) for k in m["kinds"])
            return OperationResult(True, f"Backup created: {kinds}.", "\n".join(m["notes"]))

        dlg = OperationDialog(f"Backing up {app.name}", [(app.name, job)], self)
        dlg.completed.connect(lambda _: (self.main.state.sync_backups(), self.main.state.activity_changed.emit()))
        dlg.exec()

    # ================================================================= restore
    def _build_restore(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 0)
        self.bk_search = SearchBox("Search backups…")
        self.compat_only = QCheckBox("Only compatible with this computer")
        lay.addLayout(hbox(self.bk_search, self.compat_only, None))
        split = QSplitter()
        self.bk_model = ObjectTableModel([
            Column("Application", lambda b: b["app_name"]),
            Column("Created", lambda b: _fmt_ts(b["created"]), sort=lambda b: b["created"]),
            Column("From", lambda b: f"{b['manifest']['origin'].get('os_name', b['os'])} · {b['arch']}"),
            Column("Contents", lambda b: ", ".join(KIND_LABELS.get(k, k) for k in b["kinds"].split(","))),
            Column("Size", lambda b: human_bytes(b["size"]), sort=lambda b: b["size"]),
        ])
        self.bk_proxy = FilterProxy(lambda b: f"{b['app_name']} {b['kinds']} {b['os']}")
        self.bk_table = _table(self.bk_model, self.bk_proxy)
        for c, wd in enumerate((200, 130, 200, 260)):
            self.bk_table.setColumnWidth(c, wd)
        split.addWidget(self.bk_table)
        card = Card()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(card)
        scroll.setMinimumWidth(380)
        self.r_title = label("Select a backup", role="section", wrap=True)
        self.r_info = label("", wrap=True, selectable=True)
        self.r_method = QComboBox()
        self.r_cfg = QCheckBox("Restore configuration files")
        self.r_cfg_note = label("", role="muted", wrap=True)
        self.r_verify = button("Verify integrity", icon_name="shield")
        self.r_delete = button("Delete…", icon_name="uninstall")
        self.r_go = button("Restore…", kind="primary", icon_name="restore")
        for wd in (self.r_title, self.r_info, label("Reinstall method", role="muted"), self.r_method, self.r_cfg,
                   self.r_cfg_note):
            card.lay.addWidget(wd)
        card.lay.addStretch()
        card.lay.addLayout(hbox(self.r_verify, self.r_delete, None, self.r_go))
        split.addWidget(scroll)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        lay.addWidget(split, 1)
        self.bk_search.debounced.connect(lambda: self.bk_proxy.set_search(self.bk_search.text()))
        self.compat_only.toggled.connect(lambda v: self.bk_proxy.set_predicate(
            "compat", (lambda b: self.ctx.backup.check_restore(b).compatible) if v else None))
        self.bk_table.selectionModel().currentRowChanged.connect(self._backup_selected)
        self.r_verify.clicked.connect(self.verify)
        self.r_delete.clicked.connect(self.delete)
        self.r_go.clicked.connect(self.restore)
        self._backup = None
        self._show_backup(None)
        return w

    def load_backups(self) -> None:
        self.bk_model.set_rows(self.ctx.db.backups())
        self._show_backup(None)

    def _backup_selected(self, current, _prev=None) -> None:
        self._show_backup(self.bk_proxy.object_at(current) if current.isValid() else None)

    def _show_backup(self, b) -> None:
        self._backup = b
        for wd in (self.r_method, self.r_cfg, self.r_verify, self.r_delete, self.r_go):
            wd.setEnabled(b is not None)
        if b is None:
            self.r_title.setText("Select a backup")
            self.r_info.setText("")
            self.r_cfg_note.setText("")
            self.r_method.clear()
            return
        m = b["manifest"]
        rc = self.ctx.backup.check_restore(b)
        o = m["origin"]
        p = pal()
        info = (f"<b>Created:</b> {_fmt_ts(m['created'])} on {html.escape(o.get('hostname', ''))}<br>"
                f"<b>Origin:</b> {html.escape(o.get('os_name', ''))} {html.escape(o.get('os_version', ''))} "
                f"({o.get('arch')})<br><b>Version:</b> {html.escape(m['app'].get('version') or '—')}<br>"
                f"<b>Contains:</b> {', '.join(KIND_LABELS.get(k, k) for k in m['kinds'])}<br>")
        for n in m.get("notes", []):
            info += f"<br><i>{html.escape(n)}</i>"
        if m.get("skipped"):
            info += f"<br><span style='color:{p.warning}'>{len(m['skipped'])} sensitive file(s) were not included.</span>"
        status_color = p.success if rc.compatible else p.danger
        info += (f"<br><br><b style='color:{status_color}'>"
                 f"{'Compatible with this computer' if rc.compatible else 'Not restorable on this computer'}</b>")
        for r in rc.reasons + rc.missing:
            info += f"<br>• {html.escape(r)}"
        self.r_title.setText(html.escape(m["app"]["name"]))
        self.r_info.setText(info)
        self.r_method.clear()
        self.r_method.addItem("Do not reinstall (configuration only)", None)
        for key, desc in rc.methods:
            self.r_method.addItem(desc, key)
        if rc.methods:
            self.r_method.setCurrentIndex(1)
        self.r_cfg.setEnabled(rc.can_restore_configs)
        self.r_cfg.setChecked(rc.can_restore_configs)
        targets = "<br>".join(f"{'⚠ replaces ' if ex else '→ '}{html.escape(res)}" for _, res, ex in rc.config_targets)
        self.r_cfg_note.setText((html.escape(rc.config_note) + "<br>" if rc.config_note else "") + targets)
        self.r_go.setEnabled(rc.compatible)

    def verify(self) -> None:
        b = self._backup
        run_with_busy(self.main, "Verifying backup checksums…", lambda t, o, p: self.ctx.backup.verify(b, t),
                      lambda probs: self.banner.show_message(
                          "Backup is intact: every file matches its checksum." if not probs else
                          "Backup is damaged: " + "; ".join(probs[:6]), "success" if not probs else "danger"),
                      lambda m, d: self.banner.show_message(m, "danger"))

    def delete(self) -> None:
        b = self._backup
        if QMessageBox.question(self, "Delete backup", f"Permanently delete the backup of {b['app_name']} created "
                                f"{_fmt_ts(b['created'])}?\n\nThis cannot be undone.") != QMessageBox.Yes:
            return
        try:
            self.ctx.backup.delete(b)
        except Exception as e:  # noqa: BLE001
            self.banner.show_message(str(e), "danger")
        self.main.state.sync_backups()
        self.main.state.activity_changed.emit()

    def restore(self) -> None:
        b = self._backup
        method = self.r_method.currentData()
        configs = self.r_cfg.isChecked() and self.r_cfg.isEnabled()
        if not method and not configs:
            self.banner.show_message("Choose a reinstall method or configuration restore.", "info")
            return

        def plan(t, o, p):
            return self.ctx.backup.plan_reinstall(b, method) if method else None

        def planned(install_plan):
            items = []
            if install_plan is not None:
                items.append((install_plan.preview.title, install_plan.preview))
            if configs:
                rc = self.ctx.backup.check_restore(b)
                items.append(("Restore configuration", OperationPreview(
                    "Restore configuration", "Files will be restored to:\n" +
                    "\n".join(r for _, r, _ in rc.config_targets),
                    warnings=[rc.config_note] if rc.config_note else [],
                    integrity="Every file in the backup is verified against its SHA-256 before restoring.")))
            if ReviewDialog("Review restore", items, "Restore").exec() != ReviewDialog.Accepted:
                if install_plan is not None:
                    self.ctx.installer.discard(install_plan)
                return
            if install_plan is not None and install_plan.preview.blocked_reason:
                job_method = None
                self.ctx.installer.discard(install_plan)
            else:
                job_method = method
            job = lambda tok, out: self.ctx.backup.restore(b, job_method, configs, tok, out,  # noqa: E731
                                                           install_plan=install_plan)
            dlg = OperationDialog(f"Restoring {b['app_name']}", [(b["app_name"], job)], self)
            dlg.completed.connect(lambda _: (self.main.state.rescan(), self.main.state.activity_changed.emit()))
            dlg.exec()

        run_with_busy(self.main, "Preparing restore…", plan, planned, lambda m, d: self.banner.show_message(m, "danger"))
