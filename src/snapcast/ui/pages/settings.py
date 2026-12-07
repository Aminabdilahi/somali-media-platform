from __future__ import annotations

import html

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox, QLineEdit, QListWidget, QMessageBox,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from ... import APP_NAME, __version__
from ...notifications import integration
from ...notifications.authorization import AuthorizationStore
from ..widgets import Page, button, hbox, label


class SettingsPage(Page):
    def __init__(self, main):
        super().__init__(main, "Settings", "Stored on the SnapCast drive, so they travel with you.")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setSpacing(14)
        scroll.setWidget(inner)
        self.root.addWidget(scroll, 1)
        s = self.ctx.settings

        # Appearance
        g = QGroupBox("Appearance")
        f = QFormLayout(g)
        self.theme = QComboBox()
        self.theme.addItem("Dark", "dark")
        self.theme.addItem("Light", "light")
        self.theme.setCurrentIndex(0 if s.theme == "dark" else 1)
        f.addRow("Theme", self.theme)
        lay.addWidget(g)

        # Installation & security
        g = QGroupBox("Installation and security")
        f = QFormLayout(g)
        self.silent = QCheckBox("Allow silent installation/removal (only with the publisher's documented switches)")
        self.silent.setChecked(s.allow_silent_install)
        self.verify_sig = QCheckBox("Check digital signatures of installers before running them")
        self.verify_sig.setChecked(s.verify_signatures)
        self.flatpak_scope = QComboBox()
        self.flatpak_scope.addItem("Current user (no administrator rights)", "user")
        self.flatpak_scope.addItem("System-wide (all users)", "system")
        self.flatpak_scope.setCurrentIndex(0 if s.flatpak_scope == "user" else 1)
        self.flatpak_remote = QLineEdit(s.flatpak_remote)
        self.winget_agree = QCheckBox("I have read and accept the winget source agreements")
        self.winget_agree.setChecked(s.winget_accept_source_agreements)
        f.addRow(self.silent)
        f.addRow(self.verify_sig)
        f.addRow("Flatpak installation", self.flatpak_scope)
        f.addRow("Flatpak remote", self.flatpak_remote)
        f.addRow(self.winget_agree)
        f.addRow(label("winget's community and Microsoft Store sources have terms of use. Run <code>winget source "
                       "list</code> to see them. SnapCast passes <code>--accept-source-agreements</code> only if "
                       "you tick the box above.", role="muted", wrap=True))
        lay.addWidget(g)

        # Scanning & updates
        g = QGroupBox("Scanning and updates")
        f = QFormLayout(g)
        self.scan_start = QCheckBox("Scan installed applications when SnapCast starts")
        self.scan_start.setChecked(s.scan_on_start)
        self.upd_start = QCheckBox("Check for updates when SnapCast starts")
        self.upd_start.setChecked(s.check_updates_on_start)
        self.sys_pkgs = QCheckBox("Show libraries and system packages by default")
        self.sys_pkgs.setChecked(s.show_system_packages)
        self.net_host = QLineEdit(s.network_check_host)
        self.net_port = QSpinBox()
        self.net_port.setRange(1, 65535)
        self.net_port.setValue(s.network_check_port)
        f.addRow(self.scan_start)
        f.addRow(self.upd_start)
        f.addRow(self.sys_pkgs)
        f.addRow("Connectivity check host", self.net_host)
        f.addRow("Connectivity check port", self.net_port)
        lay.addWidget(g)

        # Backups
        g = QGroupBox("Backups and storage")
        f = QFormLayout(g)
        self.excl = QCheckBox("Exclude files that may contain passwords, keys or cookies (recommended)")
        self.excl.setChecked(s.backup_exclude_sensitive)
        self.reserve = QSpinBox()
        self.reserve.setRange(0, 100000)
        self.reserve.setSuffix(" MB")
        self.reserve.setValue(s.min_free_space_mb)
        f.addRow(self.excl)
        f.addRow("Always keep free on the drive", self.reserve)
        lay.addWidget(g)

        # Logging
        g = QGroupBox("Logging")
        f = QFormLayout(g)
        self.log_level = QComboBox()
        self.log_level.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        self.log_level.setCurrentText(s.log_level)
        f.addRow("Log level", self.log_level)
        lay.addWidget(g)

        save = button("Save settings", kind="primary")
        save.clicked.connect(self.save)
        lay.addLayout(hbox(None, save))

        # Computer integration
        g = QGroupBox("Computer integration (optional)")
        gl = QVBoxLayout(g)
        gl.addWidget(label(
            "The SnapCast helper runs on this computer and shows a notification when a SnapCast drive is connected. "
            "It never runs programs from a drive you have not trusted, and asks again if the program on the drive "
            "changes. It uses the standard per-user startup mechanism (Windows Run key, or XDG autostart on Linux) "
            "and needs no administrator rights. Windows and Linux do not run programs from USB drives "
            "automatically, and SnapCast does not try to get around that.", role="muted", wrap=True))
        self.helper_status = label("")
        self.b_helper = button("")
        self.b_helper.clicked.connect(self.toggle_helper)
        gl.addLayout(hbox(self.helper_status, None, self.b_helper))
        gl.addWidget(label("Trusted drives on this computer", role="muted"))
        self.trusted = QListWidget()
        self.trusted.setMaximumHeight(110)
        gl.addWidget(self.trusted)
        b_revoke = button("Revoke trust")
        b_trust = button("Trust this drive…")
        b_revoke.clicked.connect(self.revoke)
        b_trust.clicked.connect(self.trust_this)
        gl.addLayout(hbox(None, b_trust, b_revoke))
        lay.addWidget(g)

        # Catalog
        g = QGroupBox("Software catalog")
        gl = QVBoxLayout(g)
        gl.addWidget(label(f"The catalog is stored on the drive at {html.escape(str(self.ctx.layout.catalog_file))} "
                           "and can be extended with your own entries.", role="muted", wrap=True))
        self.problems = label("", wrap=True, selectable=True)
        gl.addWidget(self.problems)
        b_cat = button("Open Manifests folder", icon_name="folder")
        b_cat.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.layout.manifests))))
        gl.addLayout(hbox(None, b_cat))
        lay.addWidget(g)

        g = QGroupBox("About")
        gl = QVBoxLayout(g)
        gl.addWidget(label(f"<b>{APP_NAME}</b> {__version__}<br>Drive home: {html.escape(str(self.ctx.layout.home))}",
                           wrap=True, selectable=True))
        lay.addWidget(g)
        lay.addStretch()
        self.refresh_integration()

    def on_show(self) -> None:
        self.refresh_integration()
        probs = self.ctx.catalog_problems
        self.problems.setText("No problems in the catalog." if not probs else
                              "Skipped entries:<br>" + "<br>".join(html.escape(p) for p in probs))

    def save(self) -> None:
        old_theme = self.ctx.settings.theme
        host = self.net_host.text().strip() or "dns.google"
        remote = self.flatpak_remote.text().strip() or "flathub"
        from ...security.validation import is_valid_identifier

        if not is_valid_identifier("remote", remote):
            QMessageBox.warning(self, "Settings", "The Flatpak remote name is not valid.")
            return
        self.ctx.settings_store.update(
            theme=self.theme.currentData(), allow_silent_install=self.silent.isChecked(),
            verify_signatures=self.verify_sig.isChecked(), flatpak_scope=self.flatpak_scope.currentData(),
            flatpak_remote=remote, winget_accept_source_agreements=self.winget_agree.isChecked(),
            scan_on_start=self.scan_start.isChecked(), check_updates_on_start=self.upd_start.isChecked(),
            show_system_packages=self.sys_pkgs.isChecked(), network_check_host=host,
            network_check_port=self.net_port.value(), backup_exclude_sensitive=self.excl.isChecked(),
            min_free_space_mb=self.reserve.value(), log_level=self.log_level.currentText())
        import logging

        logging.getLogger().setLevel(self.log_level.currentText())
        if not self.verify_sig.isChecked():
            self.banner.show_message("Signature checks are off. Checksums are still verified.", "warning")
        else:
            self.banner.show_message("Settings saved to the drive.", "success")
        self.ctx.db.log_activity("settings", "settings", "ok", "Settings updated")
        if self.theme.currentData() != old_theme:
            self.main.apply_theme(self.theme.currentData())
        self.main.state.settings_changed.emit()

    # -- integration ------------------------------------------------------------
    def refresh_integration(self) -> None:
        installed = integration.is_installed()
        self.helper_status.setText("Helper is installed on this computer." if installed else
                                   "Helper is not installed on this computer.")
        self.b_helper.setText("Remove helper" if installed else "Install helper on this computer")
        self.trusted.clear()
        for did, rec in AuthorizationStore().load().items():
            tag = " · opens automatically" if rec.get("auto_launch") else ""
            mark = " (this drive)" if did == self.ctx.layout.drive_id else ""
            self.trusted.addItem(f"{did}{mark} — trusted {rec.get('authorized_at', '')}{tag}")

    def toggle_helper(self) -> None:
        try:
            if integration.is_installed():
                msg = integration.uninstall()
            else:
                if QMessageBox.question(self, "Install helper", "Install the SnapCast helper on this computer?\n\n"
                                        f"Files will be copied to {integration.helper_dir()} and it will start when "
                                        "you sign in.") != QMessageBox.Yes:
                    return
                msg = integration.install()
            self.ctx.db.log_activity("integration", "helper", "ok", msg)
            self.banner.show_message(msg, "success")
        except Exception as e:  # noqa: BLE001
            self.banner.show_message(f"Could not change the helper: {e}", "danger")
        self.refresh_integration()

    def trust_this(self) -> None:
        from ...detection.usb import find_launcher
        from pathlib import Path

        argv = find_launcher(self.ctx.layout.home)
        if not argv:
            QMessageBox.information(self, "Trust drive", "No SnapCast launcher for this OS was found on the drive.")
            return
        auto = QMessageBox.question(self, "Trust this drive",
                                    "Trust this SnapCast drive on this computer?\n\nChoose Yes to also open SnapCast "
                                    "automatically when it is connected (requires the helper), or No to only skip "
                                    "the confirmation prompt.", QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
        if auto == QMessageBox.Cancel:
            return
        AuthorizationStore().authorize(self.ctx.layout.drive_id, Path(argv[-1]), auto_launch=auto == QMessageBox.Yes)
        self.ctx.db.log_activity("integration", "trust drive", "ok", f"auto_launch={auto == QMessageBox.Yes}")
        self.refresh_integration()

    def revoke(self) -> None:
        it = self.trusted.currentItem()
        if not it:
            return
        did = it.text().split(" ", 1)[0]
        AuthorizationStore().revoke(did)
        self.refresh_integration()
