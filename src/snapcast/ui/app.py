"""GUI bootstrap: start-up screen while the host is analysed, then the main window."""

from __future__ import annotations

import sys
import traceback

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QMessageBox, QProgressBar, QVBoxLayout

from .. import APP_NAME, __version__
from . import icons, theme
from .widgets import set_palette
from .workers import submit


class Splash(QFrame):
    def __init__(self, p):
        super().__init__()
        self.setWindowFlags(Qt.SplashScreen | Qt.FramelessWindowHint)
        self.setObjectName("card")
        self.setFixedSize(420, 220)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 26, 28, 22)
        logo = QLabel()
        logo.setPixmap(icons.pixmap("usb", p.accent, 40))
        lay.addWidget(logo)
        t = QLabel("SnapCast USB Manager")
        t.setProperty("role", "title")
        lay.addWidget(t)
        self.msg = QLabel("Detecting this computer…")
        self.msg.setProperty("role", "muted")
        lay.addWidget(self.msg)
        bar = QProgressBar()
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        lay.addWidget(bar)
        v = QLabel(f"v{__version__}")
        v.setProperty("role", "muted")
        lay.addWidget(v, alignment=Qt.AlignRight)


def run_gui(home: str | None = None) -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")

    # Read the theme preference before the full context exists.
    from ..core.config import SettingsStore
    from ..core.paths import get_layout

    layout = get_layout(home)
    try:
        pref = SettingsStore(layout.settings_file).settings.theme
    except Exception:  # noqa: BLE001
        pref = "dark"
    p = theme.palette(pref)
    set_palette(p)
    theme.apply(app, p)
    app.setWindowIcon(icons.icon("usb", p.accent, 64))

    splash = Splash(p)
    splash.show()
    holder: dict = {}

    def build(token, out, progress):
        from ..core.context import AppContext

        out("Analysing operating system, hardware and package managers…")
        return AppContext(layout)

    def ready(ctx):
        from .main_window import MainWindow

        win = MainWindow(ctx)
        holder["win"] = win
        splash.close()
        win.show()

    def failed(msg, detail):
        splash.close()
        QMessageBox.critical(None, APP_NAME, f"SnapCast could not start.\n\n{msg}\n\n{detail[-1500:]}")
        app.exit(1)

    try:
        submit(build, on_done=ready, on_error=failed, on_output=splash.msg.setText)
    except Exception:  # pragma: no cover
        QMessageBox.critical(None, APP_NAME, traceback.format_exc())
        return 1
    return app.exec()
