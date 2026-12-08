"""Offscreen GUI tests: the window builds, every page opens, and the confirmation dialogs behave."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from snapcast.core.models import CommandSpec, OperationPreview, OperationResult  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from snapcast.ui import theme
    from snapcast.ui.widgets import set_palette

    p = theme.palette("dark")
    set_palette(p)
    theme.apply(app, p)
    yield app


def pump(app, seconds=0.0, until=None):
    end = time.monotonic() + seconds
    while True:
        app.processEvents()
        if until is not None and until():
            return True
        if time.monotonic() >= end:
            return until() if until is not None else True
        time.sleep(0.02)


def _drain(app):
    from PySide6.QtCore import QThreadPool

    from snapcast.ui.workers import cancel_all

    cancel_all()
    QThreadPool.globalInstance().waitForDone(10000)
    pump(app, 0.1)


def test_review_dialog_requires_runnable_items_and_acknowledgement(qapp):
    from snapcast.ui.dialogs import ReviewDialog

    blocked = OperationPreview("Install X", "", blocked_reason="Not compatible with this system.")
    d = ReviewDialog("Review", [("X", blocked)], "Install")
    assert not d.ok.isEnabled()

    ready = OperationPreview("Remove Y", "", commands=[CommandSpec(["true"], "noop")])
    d = ReviewDialog("Review", [("X", blocked), ("Y", ready)], "Remove", danger=True,
                     acknowledgement="I understand")
    assert not d.ok.isEnabled()
    d.ack.setChecked(True)
    assert d.ok.isEnabled()


def test_operation_dialog_runs_jobs_and_reports_failures(qapp):
    from snapcast.ui.dialogs import OperationDialog

    def good(token, out):
        out("working")
        return OperationResult(True, "done")

    def bad(token, out):
        raise RuntimeError("boom")

    d = OperationDialog("Ops", [("good", good), ("bad", bad)])
    assert pump(qapp, 10, until=lambda: d.close_btn.isEnabled())
    assert [r.ok for _, r in d.results] == [True, False]
    assert "boom" in d.results[1][1].message
    assert "working" in d.log.toPlainText()
    _drain(qapp)


def test_main_window_builds_and_every_page_opens(qapp, ctx):
    from snapcast.ui.main_window import NAV, MainWindow

    w = MainWindow(ctx)
    w.show()
    try:
        pump(qapp, 1.0)
        for i, (key, _label) in enumerate(NAV):
            w.nav.setCurrentRow(i)
            pump(qapp, 0.1)
            assert w.pages[key].isVisible(), key
        assert len(NAV) == 12
    finally:
        _drain(qapp)
        w.close()
        pump(qapp, 0.1)


def test_remote_support_page_switches_the_agent_on_and_off(qapp, ctx):
    from snapcast.ui.main_window import MainWindow

    w = MainWindow(ctx)
    try:
        page = w.pages["remote"]
        assert not page.agent.enabled and page.code.text() == ""
        page.toggle()
        assert page.agent.enabled and page.agent.port
        code = page.agent.snapshot()["pair_code"]
        assert page.code.text().replace(" ", "") == code
        page.toggle()
        assert not page.agent.enabled and page.code.text() == ""
        page.toggle()
        page.shutdown()                      # closing SnapCast closes the port
        assert not page.agent.enabled
    finally:
        _drain(qapp)
        w.close()
        pump(qapp, 0.1)
