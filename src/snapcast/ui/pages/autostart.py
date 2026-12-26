"""USB Auto-start page: open SnapCast automatically when this drive is connected to this computer.

Windows and Linux never run programs from a USB drive by themselves (``autorun.inf`` is ignored for
removable drives), and SnapCast does not get around that. Instead, with the user's consent, a small
per-user helper is copied to this computer. It starts at sign-in, watches for SnapCast drives, and
opens SnapCast only from drives the user trusted here, and only while the program on the drive is
unchanged.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QScrollArea, QVBoxLayout, QWidget

from ...detection.usb import find_launcher
from ...notifications import integration
from ...notifications.authorization import AuthorizationStore
from .. import icons
from ..widgets import Card, Page, button, label, pal, set_tone
from ..workers import submit

log = logging.getLogger(__name__)


def _dir_size_mb(path: Path) -> float:
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total / 1e6


class AutoStartPage(Page):
    def __init__(self, main):
        super().__init__(main, "USB Auto-start",
                         "Open SnapCast by itself whenever this flash drive is plugged into this computer.")
        self.store = AuthorizationStore()
        self._busy = False
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        body = QVBoxLayout(inner)
        body.setContentsMargins(0, 0, 4, 0)
        body.setSpacing(14)
        scroll.setWidget(inner)
        self.root.addWidget(scroll, 1)

        # ---------------------------------------------------------- main status
        hero = Card(margins=22, spacing=12)
        top = QGridLayout()
        top.setHorizontalSpacing(16)
        self.state_icon = QLabel()
        self.state_icon.setAlignment(Qt.AlignTop)
        top.addWidget(self.state_icon, 0, 0, 2, 1)
        self.state_title = label("", role="title")
        top.addWidget(self.state_title, 0, 1)
        self.state_text = label("", role="muted", wrap=True)
        top.addWidget(self.state_text, 1, 1)
        top.setColumnStretch(1, 1)
        hero.lay.addLayout(top)
        row = self._row()
        self.b_on = button("Turn on automatic start", kind="primary", icon_name="check")
        self.b_on.clicked.connect(self.turn_on)
        self.b_off = button("Turn off for this drive", kind="danger", icon_name="stop")
        self.b_off.clicked.connect(self.turn_off)
        row.addWidget(self.b_on)
        row.addWidget(self.b_off)
        row.addStretch()
        hero.lay.addLayout(row)
        body.addWidget(hero)

        # ----------------------------------------------------------- checklist
        check = Card()
        check.lay.addWidget(label("On this computer", role="section"))
        self.items: dict[str, tuple[QLabel, QLabel, QLabel]] = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        for i, (key, title) in enumerate([
            ("helper", "SnapCast helper installed"),
            ("running", "Helper running now"),
            ("trusted", "This drive opens automatically"),
        ]):
            ic, t, d = QLabel(), label(title, role="section"), label("", role="muted", wrap=True, selectable=True)
            grid.addWidget(ic, i * 2, 0, 2, 1, Qt.AlignTop)
            grid.addWidget(t, i * 2, 1)
            grid.addWidget(d, i * 2 + 1, 1)
            self.items[key] = (ic, t, d)
        grid.setColumnStretch(1, 1)
        check.lay.addLayout(grid)
        row = self._row()
        self.b_start = button("Start helper now", icon_name="refresh")
        self.b_start.clicked.connect(self.start_helper)
        self.b_remove = button("Remove helper from this computer", icon_name="uninstall")
        self.b_remove.clicked.connect(self.remove_helper)
        row.addWidget(self.b_start)
        row.addWidget(self.b_remove)
        row.addStretch()
        check.lay.addLayout(row)
        body.addWidget(check)

        # ---------------------------------------------------------- this drive
        drive = Card()
        drive.lay.addWidget(label("This flash drive", role="section"))
        self.drive_text = label("", wrap=True, selectable=True)
        drive.lay.addWidget(self.drive_text)
        body.addWidget(drive)

        # -------------------------------------------------------- how it works
        how = Card()
        how.lay.addWidget(label("How it works", role="section"))
        how.lay.addWidget(label(
            "1. Plug in the flash drive and open SnapCast once (SnapCast.cmd on Windows, SnapCast.sh on Linux).\n"
            "2. Press “Turn on automatic start” and confirm.\n"
            "3. From now on, when you plug this drive into this computer, SnapCast opens by itself.\n\n"
            "• Windows and Linux never start programs from a USB drive on their own (autorun.inf is ignored), "
            "and SnapCast does not get around that. A small helper on this computer does it instead, with your "
            "permission.\n"
            "• The helper is installed for your user only, with no administrator rights. It starts when you sign "
            "in and shows a SnapCast icon near the clock.\n"
            "• It opens SnapCast only from drives you turned this on for. If the program on the drive changes, "
            "it asks you again instead of starting it.\n"
            "• Other SnapCast drives only show a notification you can click.\n"
            "• Turn it on separately on each computer you use. Remove it here at any time.", wrap=True))
        body.addWidget(how)
        body.addStretch()
        self.refresh()

    @staticmethod
    def _row() -> QHBoxLayout:
        r = QHBoxLayout()
        r.setSpacing(8)
        return r

    def on_show(self) -> None:
        self.refresh()

    # ------------------------------------------------------------------ state
    def _launcher(self) -> Path | None:
        argv = find_launcher(self.ctx.layout.home)
        return Path(argv[-1]) if argv else None

    def _set_item(self, key: str, ok: bool | None, detail: str) -> None:
        ic, _t, d = self.items[key]
        p = pal()
        name, color = ("check", p.success) if ok else (("alert", p.warning) if ok is False else ("stop", p.muted))
        ic.setPixmap(icons.pixmap(name, color, 20))
        d.setText(detail)

    def refresh(self) -> None:
        p = pal()
        launcher = self._launcher()
        drive_id = self.ctx.layout.drive_id
        installed = integration.is_installed()
        running = integration.is_running() if installed else False
        status = self.store.status(drive_id, launcher) if drive_id else "unknown"
        on = installed and status == "trusted-auto"

        self._set_item("helper", True if installed else None, f"Installed in {integration.helper_dir()}" if installed
                       else "Not installed yet. It is copied to this computer when you turn automatic start on.")
        self._set_item("running", running if installed else None,
                       "Running: drives are being watched." if running else
                       ("Not running. It starts when you sign in, or press “Start helper now”." if installed
                        else "Starts after the helper is installed."))
        self._set_item("trusted", True if status == "trusted-auto" else (False if status == "changed" else None), {
            "trusted-auto": "Yes: SnapCast opens by itself when this drive is connected.",
            "trusted": "Trusted, but opens only after you click the notification.",
            "changed": "The program on the drive changed since you allowed it. Turn automatic start on again.",
        }.get(status, "Not yet."))

        if not launcher:
            title, text, icon_name, color = ("Not available here",
                                             "No SnapCast program for this operating system was found on the drive "
                                             "(SnapCast/Core/windows or SnapCast/Core/linux).", "alert", p.warning)
        elif on:
            title = "Automatic start is on"
            text = ("SnapCast opens by itself when this flash drive is plugged into this computer."
                    + ("" if running else " The helper starts at your next sign-in (or press “Start helper now”)."))
            icon_name, color = "check", p.success
        elif status == "changed":
            title, text, icon_name, color = ("Needs your approval again",
                                             "The SnapCast program on this drive changed, so it won't start "
                                             "automatically until you turn it on again.", "alert", p.warning)
        else:
            title, text, icon_name, color = ("Automatic start is off",
                                             "Turn it on to open SnapCast by itself every time this flash drive is "
                                             "plugged into this computer.", "usb", p.muted)
        self.state_icon.setPixmap(icons.pixmap(icon_name, color, 44))
        self.state_title.setText(title)
        set_tone(self.state_title, "success" if on else ("warning" if status == "changed" or not launcher else None))
        self.state_text.setText(text)
        self.b_on.setVisible(not on)
        self.b_on.setEnabled(bool(launcher and drive_id) and not self._busy)
        self.b_on.setText("Turn on again" if status == "changed" else "Turn on automatic start")
        self.b_off.setVisible(status in ("trusted", "trusted-auto"))
        self.b_start.setVisible(installed and not running)
        self.b_remove.setVisible(installed)
        self.b_remove.setEnabled(not self._busy)

        marker = self.ctx.layout.read_marker()
        name = marker.get("label") or self.ctx.layout.home.parent.name or str(self.ctx.layout.home)
        self.drive_text.setText(f"Name: {name}\nLocation: {self.ctx.layout.home}\nDrive id: {drive_id or '—'}\n"
                                f"Program: {launcher or 'not found for this system'}")

    # ---------------------------------------------------------------- actions
    def turn_on(self) -> None:
        launcher = self._launcher()
        drive_id = self.ctx.layout.drive_id
        if not launcher or not drive_id:
            return
        installed = integration.is_installed()
        copy_note = ""
        if not installed:
            src = Path(sys.executable).parent if getattr(sys, "frozen", False) else None
            size = f" (about {_dir_size_mb(src):.0f} MB)" if src else ""
            copy_note = f"• Copy the SnapCast helper{size} to {integration.helper_dir()}\n" \
                        "• Start it now and whenever you sign in to this computer\n"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Turn on automatic start")
        box.setText("Open SnapCast automatically when this flash drive is plugged into this computer?")
        box.setInformativeText(
            "SnapCast will:\n" + copy_note
            + "• Open SnapCast by itself when THIS drive is connected\n"
            "• Ask you again if the program on the drive changes\n\n"
            "No administrator rights are needed. You can turn it off on this page at any time.")
        yes = box.addButton("Turn on", QMessageBox.AcceptRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not yes:
            return

        label_text = str(self.ctx.layout.read_marker().get("label", ""))

        def work(token, out, progress):
            msg = ""
            if not integration.is_installed():
                out("Copying the helper to this computer…")
                msg = integration.install()
            self.store.authorize(drive_id, launcher, auto_launch=True, label=label_text)
            return msg

        def done(msg):
            self._busy = False
            started = integration.start_now()
            self.ctx.db.log_activity("integration", "usb auto-start on", "ok",
                                     (msg + " " if msg else "") + f"drive {drive_id}; helper started={started}")
            self.banner.show_message("Automatic start is on. Next time you plug in this flash drive, SnapCast "
                                     "opens by itself.", "success")
            self.refresh()

        def failed(message, detail):
            self._busy = False
            log.error("auto-start failed: %s\n%s", message, detail)
            self.ctx.db.log_activity("integration", "usb auto-start on", "failed", message)
            self.banner.show_message(f"Could not turn on automatic start: {message}", "danger")
            self.refresh()

        self._busy = True
        self.banner.show_message("Setting up automatic start…", "info")
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        submit(work, on_done=lambda m: (QGuiApplication.restoreOverrideCursor(), done(m)),
               on_error=lambda m, d: (QGuiApplication.restoreOverrideCursor(), failed(m, d)))
        self.refresh()

    def turn_off(self) -> None:
        self.store.revoke(self.ctx.layout.drive_id)
        self.ctx.db.log_activity("integration", "usb auto-start off", "ok", f"drive {self.ctx.layout.drive_id}")
        self.banner.show_message("Automatic start is off for this drive. The helper still shows a notification "
                                 "when a SnapCast drive is connected; remove it below if you don't want that.", "info")
        self.refresh()

    def start_helper(self) -> None:
        ok = integration.start_now()
        self.banner.show_message("The helper is running." if ok else "The helper could not be started.",
                                 "success" if ok else "warning")
        self.refresh()

    def remove_helper(self) -> None:
        if QMessageBox.question(self, "Remove helper", "Remove the SnapCast helper from this computer?\n\n"
                                "SnapCast will no longer open or notify you when a drive is connected.") \
                != QMessageBox.Yes:
            return
        if integration.is_running():
            self.banner.show_message("The helper is running. Quit it first: right-click the SnapCast icon near the "
                                     "clock → “Quit helper”, then press Remove again.", "warning")
            return
        try:
            msg = integration.uninstall()
            self.ctx.db.log_activity("integration", "helper", "ok", msg)
            self.banner.show_message(msg, "success")
        except Exception as e:  # noqa: BLE001
            self.banner.show_message(f"Could not remove the helper: {e}", "danger")
        self.refresh()
