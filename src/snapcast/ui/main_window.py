"""Main window: sidebar navigation, page stack, drive monitoring, shared state."""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QStackedWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from ..detection.system_info import human_bytes
from . import icons, theme
from .widgets import Banner, label, set_palette
from .workers import cancel_all, submit

log = logging.getLogger(__name__)


class AppState(QObject):
    scan_started = Signal()
    scan_finished = Signal(object)        # ScanResult
    updates_changed = Signal(object)      # UpdateCheck or None
    library_changed = Signal()
    backups_changed = Signal()
    activity_changed = Signal()
    settings_changed = Signal()

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.scanning = False
        self.last_update_check = None

    # Background refreshers used by several pages ------------------------------
    def rescan(self) -> None:
        if self.scanning:
            return
        self.scanning = True
        self.scan_started.emit()

        def done(res):
            self.scanning = False
            self.scan_finished.emit(res)
            self.activity_changed.emit()

        def err(msg, detail):
            self.scanning = False
            log.error("scan failed: %s", msg)
            self.scan_finished.emit(None)

        submit(lambda t, o, p: self.ctx.scanner.scan(t, o), on_done=done, on_error=err)

    def rescan_library(self) -> None:
        submit(lambda t, o, p: self.ctx.library.scan(t, o),
               on_done=lambda _: self.library_changed.emit(),
               on_error=lambda m, d: log.error("library scan failed: %s", m))

    def sync_backups(self) -> None:
        submit(lambda t, o, p: self.ctx.backup.sync(), on_done=lambda _: self.backups_changed.emit())

    def check_updates(self, on_done=None, on_error=None) -> None:
        def done(res):
            self.last_update_check = res
            self.updates_changed.emit(res)
            self.activity_changed.emit()
            if on_done:
                on_done(res)

        submit(lambda t, o, p: self.ctx.updater.check(t, o), on_done=done, on_error=on_error)


NAV = [
    ("dashboard", "Dashboard"),
    ("autostart", "USB Auto-start"),
    ("installed", "Installed Applications"),
    ("library", "Software Library"),
    ("install", "Install Applications"),
    ("uninstall", "Uninstall Applications"),
    ("updates", "Updates"),
    ("backup", "Backup and Restore"),
    ("downloads", "Downloads"),
    ("system", "System Information"),
    ("activity", "Activity History"),
    ("remote", "Remote Support"),
    ("settings", "Settings"),
]


class MainWindow(QMainWindow):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.state = AppState(ctx)
        self.palette_ = theme.palette(ctx.settings.theme)
        set_palette(self.palette_)
        self.setWindowTitle(f"{APP_NAME}")
        self.resize(1320, 840)
        self.setMinimumSize(1060, 680)

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.sidebar = self._build_sidebar()
        root.addWidget(self.sidebar)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        self.global_banner = Banner()
        gb_wrap = QWidget()
        gbl = QVBoxLayout(gb_wrap)
        gbl.setContentsMargins(16, 10, 16, 0)
        gbl.addWidget(self.global_banner)
        right.addWidget(gb_wrap)
        self.stack = QStackedWidget()
        right.addWidget(self.stack, 1)
        root.addLayout(right, 1)
        self.setCentralWidget(central)

        from .pages import build_pages

        self.pages = build_pages(self)
        for key, _ in NAV:
            self.stack.addWidget(self.pages[key])
        self.nav.currentRowChanged.connect(self._on_nav)
        self.nav.setCurrentRow(0)

        self._build_statusbar()
        self.drive_timer = QTimer(self, interval=2000)
        self.drive_timer.timeout.connect(self._check_drive)
        self.drive_timer.start()
        self._drive_lost = False

        if ctx.catalog_problems:
            self.global_banner.show_message(
                f"{len(ctx.catalog_problems)} catalog entr(ies) on the drive were invalid and skipped. "
                "See Settings → Catalog.", "warning")
        QTimer.singleShot(50, self._initial_jobs)

    # ------------------------------------------------------------------ layout
    def _build_sidebar(self) -> QFrame:
        p = self.palette_
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(248)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(8, 18, 8, 12)
        lay.setSpacing(6)
        brand = QHBoxLayout()
        brand.setContentsMargins(12, 0, 0, 8)
        logo = QLabel()
        logo.setPixmap(icons.pixmap("usb", p.accent, 30))
        brand.addWidget(logo)
        col = QVBoxLayout()
        col.setSpacing(0)
        b = QLabel("SnapCast")
        b.setObjectName("brand")
        s = QLabel(f"USB Manager · v{__version__}")
        s.setObjectName("brandSub")
        col.addWidget(b)
        col.addWidget(s)
        brand.addLayout(col)
        brand.addStretch()
        lay.addLayout(brand)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setIconSize(QSize(18, 18))
        for key, title in NAV:
            it = QListWidgetItem(icons.icon(key, p.muted, 18), title)
            it.setData(Qt.UserRole, key)
            it.setSizeHint(QSize(220, 40))
            self.nav.addItem(it)
        lay.addWidget(self.nav, 1)
        self.drive_label = label("", role="muted", wrap=True)
        self.drive_label.setContentsMargins(14, 0, 10, 0)
        lay.addWidget(self.drive_label)
        return side

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        s = self.ctx.system
        self.sb_os = QLabel(f"{s.os_name} {s.os_version} · {s.arch.value}")
        self.sb_admin = QLabel("Administrator" if s.is_admin else "Standard user")
        self.sb_net = QLabel("Online" if s.network_online else "Offline")
        for w in (self.sb_os, self.sb_admin, self.sb_net):
            w.setContentsMargins(8, 0, 8, 0)
            sb.addPermanentWidget(w)
        self._update_drive_label()

    def _update_drive_label(self) -> None:
        try:
            d = self.ctx.drive_info()
            removable = {True: "removable", False: "fixed disk", None: "unknown type"}[d.removable]
            self.drive_label.setText(f"Drive {d.label or d.mount_point}\n{human_bytes(d.free_bytes)} free of "
                                     f"{human_bytes(d.total_bytes)} · {removable}")
        except Exception:  # noqa: BLE001
            self.drive_label.setText("Drive information unavailable")

    def _on_nav(self, row: int) -> None:
        key = NAV[row][0]
        p = self.palette_
        for i in range(self.nav.count()):
            k = self.nav.item(i).data(Qt.UserRole)
            self.nav.item(i).setIcon(icons.icon(k, p.accent if i == row else p.muted, 18))
        self.stack.setCurrentIndex(row)
        self.pages[key].on_show()

    def go(self, key: str) -> None:
        for i, (k, _) in enumerate(NAV):
            if k == key:
                self.nav.setCurrentRow(i)
                return

    def toast(self, text: str, ms: int = 6000) -> None:
        self.statusBar().showMessage(text, ms)

    # ------------------------------------------------------------- lifecycle
    def _initial_jobs(self) -> None:
        self.state.sync_backups()
        self.state.rescan_library()
        if self.ctx.settings.scan_on_start:
            self.state.rescan()
        if self.ctx.settings.check_updates_on_start and self.ctx.system.network_online:
            QTimer.singleShot(3000, self.state.check_updates)

    def _check_drive(self) -> None:
        present = self.ctx.drive_present()
        if not present and not self._drive_lost:
            self._drive_lost = True
            cancel_all()
            remote = self.pages.get("remote")
            if remote:
                remote.shutdown()           # nobody keeps controlling a computer SnapCast can't manage
            self.stack.setEnabled(False)
            self.global_banner.show_message(
                "The SnapCast USB drive was disconnected. Running operations were cancelled. "
                "Reconnect the drive and restart SnapCast.", "danger")
            QMessageBox.critical(self, APP_NAME, "The SnapCast USB drive was disconnected.\n\n"
                                 "Operations in progress have been cancelled. Reconnect the drive and start "
                                 "SnapCast again from it.")
        elif present and self._drive_lost:
            self._drive_lost = False
            self.stack.setEnabled(True)
            self.global_banner.show_message("The SnapCast drive is available again. Restarting SnapCast from the "
                                            "drive is recommended.", "warning")
        if present and self.isVisible():
            self._update_drive_label()

    def apply_theme(self, name: str) -> None:
        self.palette_ = theme.palette(name)
        set_palette(self.palette_)
        theme.apply(QApplication.instance(), self.palette_)
        self._on_nav(self.nav.currentRow())

    def closeEvent(self, e):  # noqa: N802
        from .workers import _active

        if _active:
            r = QMessageBox.question(self, APP_NAME, "Operations are still running. Cancel them and quit?")
            if r != QMessageBox.Yes:
                e.ignore()
                return
            cancel_all()
        self.drive_timer.stop()
        remote = self.pages.get("remote")
        if remote:
            remote.shutdown()
        self.ctx.close()
        super().closeEvent(e)
