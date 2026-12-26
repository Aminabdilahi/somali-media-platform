"""Remote Support page: let a SnapCast live session view and control this computer, with consent."""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMessageBox, QPushButton, QWidget

from ...remote.agent import AgentHooks, RemoteAgent, ServiceRequest
from ...remote.injector import create_injector
from ...remote.services import resolve_write, run_read
from ..dialogs import OperationDialog
from ..widgets import Card, Page, button, label
from .common import run_install_flow, run_uninstall_flow, run_update_flow

log = logging.getLogger(__name__)

# The free public SnapCast website (live screen sharing and remote help).
SITE_URL = "https://aminabdilahi.github.io/somali-media-platform/"


class _Bridge(QObject):
    """Moves agent callbacks (from its HTTP threads) onto the Qt main thread."""

    session_requested = Signal(str)
    service_requested = Signal(object)
    state_changed = Signal()


def _primary_screen_px() -> tuple[int, int, int, int]:
    scr = QGuiApplication.primaryScreen()
    g, r = scr.geometry(), scr.devicePixelRatio()
    return round(g.x() * r), round(g.y() * r), round(g.width() * r), round(g.height() * r)


class ControlBanner(QWidget):
    """Always-on-top notice while someone controls this computer, with a Stop button."""

    def __init__(self, on_stop):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setStyleSheet("QWidget{background:#c62828;color:white;border-radius:8px;}"
                           "QPushButton{background:white;color:#c62828;font-weight:600;border-radius:6px;"
                           "padding:6px 14px;}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 8, 8)
        self.text = QLabel()
        self.text.setStyleSheet("font-weight:600;")
        lay.addWidget(self.text)
        stop = QPushButton("Stop remote control")
        stop.clicked.connect(on_stop)
        lay.addWidget(stop)

    def show_for(self, guest: str, control: bool) -> None:
        what = "viewing and controlling" if control else "viewing and managing (no mouse/keyboard)"
        self.text.setText(f"● {guest} is {what} this computer")
        self.adjustSize()
        g = QGuiApplication.primaryScreen().availableGeometry()
        self.move(g.x() + (g.width() - self.width()) // 2, g.y() + 8)
        self.show()
        self.raise_()


class RemotePage(Page):
    def __init__(self, main):
        super().__init__(main, "Remote Support",
                         "Let someone you trust see and control this computer from a SnapCast live session.")
        self.bridge = _Bridge()
        self.agent = RemoteAgent(
            AgentHooks(session_requested=self.bridge.session_requested.emit,
                       service_requested=self.bridge.service_requested.emit,
                       run_read_service=lambda req: run_read(self.ctx, req),
                       state_changed=self.bridge.state_changed.emit),
            injector_factory=lambda: create_injector(self._screen_px))
        self._screen_px = _primary_screen_px()
        self.bridge.session_requested.connect(self._ask_session)
        self.bridge.service_requested.connect(self._handle_service)
        self.bridge.state_changed.connect(self.refresh)
        self.banner = ControlBanner(lambda: self.agent.end_session())

        how = Card()
        how.lay.addWidget(label("How it works", role="section"))
        how.lay.addWidget(label(
            "1. Switch remote support on below. SnapCast shows a pairing code.\n"
            "2. Open the SnapCast website (button below), press “Bilow wadaagista” (share my screen), choose your "
            "entire screen, and enter the pairing code under “Maamul fog” → “Ku xir SnapCast”.\n"
            "3. Send the invitation link (or QR code) to the person helping you. When they ask for control, SnapCast asks you "
            "first. Installs, removals, updates and backups they request are each shown to you for approval.\n"
            "4. A red bar stays on top of the screen while they have control. Click “Stop remote control” at any "
            "time.", wrap=True))
        site = button("Open the SnapCast website", icon_name="network")
        site.setToolTip(SITE_URL)
        site.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(SITE_URL)))
        site_row = QHBoxLayout()
        site_row.addWidget(site)
        site_row.addWidget(label(SITE_URL, selectable=True))
        site_row.addStretch()
        how.lay.addLayout(site_row)
        self.root.addWidget(how)

        status = Card()
        status.lay.addWidget(label("Status", role="section"))
        self.status = label("", wrap=True, selectable=True)
        status.lay.addWidget(self.status)
        self.code = label("", role="title", selectable=True)
        status.lay.addWidget(self.code)
        row = QHBoxLayout()
        self.b_toggle = button("Allow remote support", kind="primary", icon_name="network")
        self.b_toggle.clicked.connect(self.toggle)
        self.b_end = button("Stop remote control", kind="danger", icon_name="stop")
        self.b_end.clicked.connect(lambda: self.agent.end_session())
        row.addWidget(self.b_toggle)
        row.addWidget(self.b_end)
        row.addStretch()
        status.lay.addLayout(row)
        self.root.addWidget(status)

        note = Card()
        note.lay.addWidget(label("Good to know", role="section"))
        note.lay.addWidget(label(
            "• Only accept requests from people you know. They can do anything you could do with the mouse and "
            "keyboard while control is active.\n"
            "• Windows never lets remote input reach administrator (UAC) prompts or the lock screen; you have to "
            "answer those yourself.\n"
            "• On Linux, full mouse/keyboard control needs an X11 (“Xorg”) session; Wayland sessions allow viewing "
            "and SnapCast management only.\n"
            "• Remote support switches off when SnapCast closes.", wrap=True))
        self.root.addWidget(note)
        self.root.addStretch()
        self.refresh()

    # ----------------------------------------------------------------- toggling
    def toggle(self) -> None:
        if self.agent.enabled:
            self.agent.stop()
            self.ctx.db.log_activity("remote", "Remote support", "ok", "switched off")
            return
        self._screen_px = _primary_screen_px()
        try:
            port = self.agent.start()
        except OSError as e:
            QMessageBox.warning(self, "SnapCast", f"Remote support could not start: {e}")
            return
        self.ctx.db.log_activity("remote", "Remote support", "ok", f"switched on (127.0.0.1:{port})")

    def refresh(self) -> None:
        s = self.agent.snapshot()
        self.b_toggle.setText("Switch remote support off" if s["enabled"] else "Allow remote support")
        self.b_end.setVisible(s["session"] == "active")
        if not s["enabled"]:
            self.status.setText("Remote support is off. Nobody can connect to this computer through SnapCast.")
            self.code.setText("")
        elif not s["paired"]:
            self.status.setText("Waiting for the SnapCast website on this computer to connect. Enter this pairing "
                                f"code there (local port {s['port']}):")
            self.code.setText(_spaced(s["pair_code"]))
        else:
            lines = [f"Connected to {s['origin']}."]
            if s["session"] == "active":
                lines.append(f"{s['guest']} has remote access now.")
                if s["control_error"]:
                    lines.append("Mouse and keyboard control is unavailable: " + s["control_error"])
            elif s["session"] == "requested":
                lines.append(f"{s['guest']} is asking for remote access…")
            else:
                lines.append("No one is controlling this computer.")
            lines.append(f"To connect a different browser, use pairing code {_spaced(s['pair_code'])}.")
            self.status.setText("\n".join(lines))
            self.code.setText("")
        if s["session"] == "active":
            self.banner.show_for(s["guest"], not s["control_error"])
        else:
            self.banner.hide()

    # ------------------------------------------------------------- consent flow
    def _ask_session(self, guest: str) -> None:
        self.main.showNormal()
        self.main.raise_()
        self.main.activateWindow()
        box = QMessageBox(QMessageBox.Warning, "Remote access request",
                          f"{guest} is asking to view and control this computer through your SnapCast live "
                          "session.\n\nWhile access is on they can use the mouse and keyboard and ask SnapCast to "
                          "install, remove, update or back up applications (you approve each of those separately)."
                          "\n\nOnly allow this if you know and trust this person.", parent=self)
        allow = box.addButton("Allow access", QMessageBox.AcceptRole)
        box.addButton("Decline", QMessageBox.RejectRole)
        box.setDefaultButton(box.buttons()[-1])
        box.exec()
        allowed = box.clickedButton() is allow
        self.agent.approve_session(allowed)
        self.ctx.db.log_activity("remote", guest, "ok" if allowed else "declined",
                                 "remote access allowed" if allowed else "remote access declined")

    def _handle_service(self, req: ServiceRequest) -> None:
        try:
            target = resolve_write(self.ctx, req)
        except Exception as e:  # noqa: BLE001
            self.agent.service_finished(req.id, False, getattr(e, "user_message", None) or str(e))
            return

        def finished(ok: bool, message: str) -> None:
            self.agent.service_finished(req.id, ok, message)
            self.ctx.db.log_activity("remote", req.guest, "ok" if ok else "failed",
                                     f"{target.description}: {message}"[:500])

        title = f"{req.guest} asks to {target.description}"
        self.main.raise_()
        self.main.activateWindow()
        if target.kind == "install":
            run_install_flow(self.main, [target.target], silent=False, title=title, on_finished=finished)
        elif target.kind == "uninstall":
            run_uninstall_flow(self.main, [target.target], silent=False, title=title, on_finished=finished)
        elif target.kind == "update":
            run_update_flow(self.main, [target.target], title=title, on_finished=finished)
        elif target.kind == "backup":
            r = QMessageBox.question(self, "Remote request", f"{title}?\n\nThe backup is written to this "
                                     "SnapCast drive.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                finished(False, "The person at the computer declined.")
                return

            def job(token, out):
                from ...core.models import OperationResult

                m = self.ctx.backup.create(target.target, token, out)
                return OperationResult(True, f"Backup {m.get('id', '')} created.")

            dlg = OperationDialog("Creating backup", [(target.target.name, job)], self.main)
            dlg.completed.connect(lambda results: finished(all(r.ok for _, r in results),
                                                           "; ".join(r.message for _, r in results)))
            dlg.exec()
            self.main.state.backups_changed.emit()

    def shutdown(self) -> None:
        if self.agent.enabled:
            self.agent.stop()
        self.banner.close()


def _spaced(code: str) -> str:
    return f"{code[:3]} {code[3:]}" if len(code) == 6 else code

