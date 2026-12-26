"""USB Auto-start: page states, the one-click flow, and the helper's single instance / quiet start."""

import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from snapcast.notifications import integration  # noqa: E402
from snapcast.notifications.authorization import AuthorizationStore  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from snapcast.ui import theme
    from snapcast.ui.widgets import set_palette

    p = theme.palette("dark")
    set_palette(p)
    theme.apply(app, p)
    return app


@pytest.fixture
def page(qapp, ctx, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtCore import QThreadPool

    from snapcast.ui.pages.autostart import AutoStartPage

    monkeypatch.setattr(integration, "lock_path", lambda: tmp_path / "helper.lock")
    (ctx.layout.home / "SnapCast.py").write_text("print('SnapCast')\n")      # a launcher for this OS
    p = AutoStartPage(SimpleNamespace(ctx=ctx))
    yield p
    QThreadPool.globalInstance().waitForDone(10000)
    qapp.processEvents()
    p.deleteLater()


def wait(qapp, cond, seconds=10):
    import time

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def test_page_shows_off_on_and_changed(page, ctx):
    assert page.state_title.text() == "Automatic start is off" and page.b_on.isEnabled()
    launcher = ctx.layout.home / "SnapCast.py"
    AuthorizationStore().authorize(ctx.layout.drive_id, launcher, auto_launch=True)
    page.refresh()
    if integration.is_installed():
        assert page.state_title.text() == "Automatic start is on"
    assert page.items["trusted"][2].text().startswith("Yes")
    launcher.write_text("print('changed')\n")                               # program on the drive changed
    page.refresh()
    assert page.state_title.text() == "Needs your approval again" and page.b_on.text() == "Turn on again"


def test_turn_on_installs_helper_and_trusts_this_drive(page, ctx, qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    if sys.platform.startswith("win"):                  # never touch the real HKCU\...\Run in tests
        state = {"installed": False}
        monkeypatch.setattr(integration, "install", lambda: state.update(installed=True) or "installed")
        monkeypatch.setattr(integration, "is_installed", lambda: state["installed"])
    started = []
    monkeypatch.setattr(integration, "start_now", lambda: started.append(True) or True)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "clickedButton",
                        lambda self: next(b for b in self.buttons() if b.text() == "Turn on"))
    page.turn_on()
    assert wait(qapp, lambda: page.state_title.text() == "Automatic start is on"), page.state_title.text()
    assert integration.is_installed() and started == [True]
    assert AuthorizationStore().status(ctx.layout.drive_id, ctx.layout.home / "SnapCast.py") == "trusted-auto"
    if not sys.platform.startswith("win"):
        assert integration._command_file().is_file() and integration._autostart_file().is_file()
    page.turn_off()
    assert AuthorizationStore().status(ctx.layout.drive_id, ctx.layout.home / "SnapCast.py") == "unknown"
    assert page.state_title.text() == "Automatic start is off"


def test_helper_runs_once(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QLockFile

    from snapcast.notifications.helper import run_helper

    monkeypatch.setattr(integration, "lock_path", lambda: tmp_path / "helper.lock")
    assert not integration.is_running()
    held = QLockFile(str(tmp_path / "helper.lock"))
    assert held.tryLock(0)
    try:
        assert integration.is_running()
        assert run_helper() == 0                          # a second helper exits at once
    finally:
        held.unlock()


def test_quiet_start_ignores_drives_already_connected(qapp, monkeypatch, tmp_path):
    from snapcast.notifications import watcher as wmod

    drives = [(tmp_path / "a", {"drive_id": "A"})]
    monkeypatch.setattr(wmod, "find_snapcast_homes", lambda: list(drives))
    w = wmod.DriveWatcher()
    seen = []
    w.arrived.connect(lambda home, data: seen.append(data["drive_id"]))
    w.rescan(initial=True, announce=False)
    assert seen == []                                     # the drive SnapCast runs from is not reopened
    drives.append((tmp_path / "b", {"drive_id": "B"}))
    w.rescan()
    assert seen == ["B"]                                  # drives plugged in later are announced
