"""System-tray helper: notices SnapCast drives being connected and offers to
open SnapCast. Runs from the host (installed via Settings → Computer
integration), never from autorun."""

from __future__ import annotations

import logging
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QLabel, QMenu,
                               QMessageBox, QSystemTrayIcon, QVBoxLayout)

from ..detection.usb import find_launcher, find_snapcast_homes
from .authorization import AuthorizationStore, fingerprint
from .watcher import DriveWatcher

log = logging.getLogger(__name__)


def launch(home: Path) -> bool:
    argv = find_launcher(home)
    if not argv:
        return False
    return QProcess.startDetached(argv[0], argv[1:], str(home))[0]


class TrustDialog(QDialog):
    def __init__(self, home: Path, launcher: Path, changed: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("SnapCast drive connected")
        lay = QVBoxLayout(self)
        text = (f"<b>A SnapCast drive was connected.</b><br><br>Location: {home}<br>"
                f"Program: {launcher.name}<br>SHA-256: <code>{fingerprint(launcher)[:32]}…</code><br><br>")
        if changed:
            text += ("<span style='color:#d9534f'><b>The program on this drive changed since you last "
                     "authorized it.</b> Only continue if you updated SnapCast yourself.</span><br><br>")
        text += "Open SnapCast from this drive?"
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lay.addWidget(lbl)
        self.remember = QCheckBox("Trust this drive on this computer")
        self.auto = QCheckBox("Open SnapCast automatically when this drive is connected")
        self.auto.setEnabled(False)
        self.remember.toggled.connect(self.auto.setEnabled)
        lay.addWidget(self.remember)
        lay.addWidget(self.auto)
        bb = QDialogButtonBox()
        bb.addButton("Open SnapCast", QDialogButtonBox.AcceptRole)
        bb.addButton(QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class Helper(QObject):
    def __init__(self, app: QApplication, announce_existing: bool = True):
        super().__init__()
        self.app = app
        self.store = AuthorizationStore()
        self.watcher = DriveWatcher(self)
        self.watcher.arrived.connect(self.on_arrived)
        self.pending: tuple[Path, dict] | None = None
        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(app.style().standardIcon(app.style().StandardPixmap.SP_DriveFDIcon), self)
            self.tray.setToolTip("SnapCast Helper")
            menu = QMenu()
            act_open = QAction("Open SnapCast", menu)
            act_open.triggered.connect(self.open_any)
            act_quit = QAction("Quit helper", menu)
            act_quit.triggered.connect(app.quit)
            menu.addAction(act_open)
            menu.addSeparator()
            menu.addAction(act_quit)
            self.tray.setContextMenu(menu)
            self.tray.messageClicked.connect(self.on_message_clicked)
            self.tray.show()
        self._menu = None
        self.watcher.start(app, announce_existing=announce_existing)

    def notify(self, title: str, text: str) -> None:
        if self.tray:
            self.tray.showMessage(title, text, QSystemTrayIcon.Information, 15000)
            return
        if shutil.which("notify-send"):
            proc = QProcess(self)
            proc.finished.connect(lambda *_: self._notify_action(proc))
            proc.start("notify-send", ["-a", "SnapCast", "-i", "drive-removable-media", "-A", "open=Open SnapCast",
                                       "-w", title, text])

    def _notify_action(self, proc: QProcess) -> None:
        if bytes(proc.readAllStandardOutput()).decode().strip() == "open":
            self.on_message_clicked()

    def on_arrived(self, home: str, marker: dict) -> None:
        homep = Path(home)
        argv = find_launcher(homep)
        launcher = Path(argv[-1]) if argv else None
        status = self.store.status(str(marker.get("drive_id")), launcher)
        log.info("SnapCast drive at %s: %s", home, status)
        if status == "trusted-auto":
            if launch(homep):
                self.notify("SnapCast", "Opening SnapCast from your trusted drive…")
            return
        self.pending = (homep, marker)
        self.notify("SnapCast drive connected", "Click here to open SnapCast USB Manager.")

    def on_message_clicked(self) -> None:
        if not self.pending:
            return
        home, marker = self.pending
        self.pending = None
        self.confirm_and_launch(home, marker)

    def confirm_and_launch(self, home: Path, marker: dict) -> None:
        argv = find_launcher(home)
        if not argv:
            QMessageBox.warning(None, "SnapCast", f"No SnapCast program for this operating system was found on {home}.")
            return
        launcher = Path(argv[-1])
        drive_id = str(marker.get("drive_id"))
        status = self.store.status(drive_id, launcher)
        if status in ("trusted", "trusted-auto"):
            launch(home)
            return
        dlg = TrustDialog(home, launcher, changed=(status == "changed"))
        if dlg.exec() != QDialog.Accepted:
            return
        if dlg.remember.isChecked():
            self.store.authorize(drive_id, launcher, auto_launch=dlg.auto.isChecked(),
                                 label=str(marker.get("label", "")))
        elif status == "changed":
            self.store.revoke(drive_id)
        launch(home)

    def open_any(self) -> None:
        homes = find_snapcast_homes()
        if not homes:
            QMessageBox.information(None, "SnapCast", "No SnapCast drive is connected.")
            return
        self.confirm_and_launch(*homes[0])


def run_helper(open_drive: bool = False, quiet_start: bool = False) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("SnapCast Helper")
    lock = None
    if not open_drive:
        from PySide6.QtCore import QLockFile

        from .integration import lock_path

        lock = QLockFile(str(lock_path()))
        if not lock.tryLock(0):
            log.info("the SnapCast helper is already running")
            return 0
    helper = Helper(app, announce_existing=not quiet_start)
    helper._lock = lock                     # held for the helper's lifetime
    if open_drive:
        # Started from the application menu: open SnapCast, then exit (the
        # autostarted helper instance keeps watching for drives).
        helper.watcher.stop()
        helper.open_any()
        return 0
    return app.exec()
