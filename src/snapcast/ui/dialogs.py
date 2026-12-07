"""Confirmation and progress dialogs.

Every operation that changes the computer goes through :class:`ReviewDialog`
(shows exactly what will run, with what privileges, what is affected and how
integrity is verified) and then :class:`OperationDialog` (runs the confirmed
operations in the background with live output and safe cancellation).
"""

from __future__ import annotations

import html
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QProgressBar, QScrollArea, QVBoxLayout, QWidget)

from ..core.models import OperationPreview, OperationResult
from ..security.privileges import elevation_description, is_admin
from . import icons
from .widgets import Card, button, label, pal
from .workers import submit


def _preview_card(title: str, pv: OperationPreview) -> Card:
    p = pal()
    card = Card(spacing=6)
    head = QHBoxLayout()
    ic = QLabel()
    ic.setPixmap(icons.pixmap("alert" if pv.blocked_reason else "box",
                              p.danger if pv.blocked_reason else p.accent, 18))
    head.addWidget(ic)
    head.addWidget(label(f"<b>{html.escape(title)}</b>"), 1)
    if pv.needs_admin:
        head.addWidget(label("Administrator", role="badge"))
    card.lay.addLayout(head)
    if pv.blocked_reason:
        card.lay.addWidget(label("Cannot proceed: " + html.escape(pv.blocked_reason).replace("\n", "<br>"),
                                 tone="danger", wrap=True, selectable=True))
        return card
    if pv.summary:
        card.lay.addWidget(label(html.escape(pv.summary).replace("\n", "<br>"), wrap=True, selectable=True))
    if pv.commands or pv.actions:
        lines = [" ".join(c.argv) for c in pv.commands] + [f"[SnapCast] {d}" for d, _ in pv.actions]
        txt = QPlainTextEdit("\n".join(lines))
        txt.setObjectName("log")
        txt.setReadOnly(True)
        txt.setMaximumHeight(min(110, 26 + 18 * len(lines)))
        card.lay.addWidget(label("Will run:", role="muted"))
        card.lay.addWidget(txt)
    if pv.affected_packages:
        n = len(pv.affected_packages)
        shown = ", ".join(pv.affected_packages[:25]) + (f" … and {n - 25} more" if n > 25 else "")
        card.lay.addWidget(label(f"Affected ({n}): {html.escape(shown)}", role="muted", wrap=True, selectable=True))
    if pv.integrity:
        card.lay.addWidget(label("🛡 " + html.escape(pv.integrity).replace("\n", "<br>🛡 "), tone="success", wrap=True))
    for w in pv.warnings:
        card.lay.addWidget(label("⚠ " + html.escape(w), tone="warning", wrap=True, selectable=True))
    return card


class ReviewDialog(QDialog):
    """Shows previews; accept() only if the user explicitly confirms."""

    def __init__(self, title: str, items: list[tuple[str, OperationPreview]], confirm_text: str,
                 danger: bool = False, acknowledgement: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.addWidget(label(title, role="title"))
        runnable = [t for t, pv in items if not pv.blocked_reason]
        blocked = len(items) - len(runnable)
        sub = f"{len(runnable)} operation(s) ready" + (f", {blocked} cannot proceed and will be skipped" if blocked else "")
        lay.addWidget(label(sub, role="subtitle"))
        if any(pv.needs_admin for _, pv in items if not pv.blocked_reason) and not is_admin():
            lay.addWidget(label("🔒 Administrator rights are required. " + elevation_description(),
                                tone="warning", wrap=True))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setSpacing(10)
        for t, pv in items:
            il.addWidget(_preview_card(t, pv))
        il.addStretch()
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)
        self.ack = None
        if acknowledgement and runnable:
            self.ack = QCheckBox(acknowledgement)
            lay.addWidget(self.ack)
        row = QHBoxLayout()
        row.addStretch()
        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok = button(confirm_text, kind="danger" if danger else "primary")
        self.ok.clicked.connect(self.accept)
        self.ok.setEnabled(bool(runnable) and self.ack is None)
        if self.ack:
            self.ack.toggled.connect(lambda v: self.ok.setEnabled(v))
        row.addWidget(cancel)
        row.addWidget(self.ok)
        lay.addLayout(row)
        cancel.setFocus()


Job = tuple[str, Callable]  # (name, fn(token, output) -> OperationResult)


class OperationDialog(QDialog):
    """Runs confirmed jobs sequentially in the background."""

    completed = Signal(list)

    def __init__(self, title: str, jobs: list[Job], parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 600)
        self.jobs = jobs
        self.results: list[tuple[str, OperationResult]] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.addWidget(label(title, role="title"))
        self.current = label("Starting…", role="subtitle")
        lay.addWidget(self.current)
        self.bar = QProgressBar()
        self.bar.setRange(0, len(jobs))
        self.bar.setFormat("%v / %m")
        lay.addWidget(self.bar)
        self.sub = QProgressBar()
        self.sub.setRange(0, 0)
        self.sub.setTextVisible(False)
        self.sub.setMaximumHeight(4)
        lay.addWidget(self.sub)
        self.list = QListWidget()
        self.list.setMaximumHeight(150)
        lay.addWidget(self.list)
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        lay.addWidget(self.log, 1)
        row = QHBoxLayout()
        row.addStretch()
        self.cancel_btn = button("Cancel", icon_name="stop")
        self.cancel_btn.clicked.connect(self._cancel)
        self.close_btn = button("Close", kind="primary")
        self.close_btn.setEnabled(False)
        self.close_btn.clicked.connect(self.accept)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.close_btn)
        lay.addLayout(row)
        self.worker = None
        self._start()

    def _start(self) -> None:
        def run(token, out, progress):
            results = []
            for i, (name, fn) in enumerate(self.jobs):
                if token.cancelled:
                    results.append((name, OperationResult(False, "Skipped (cancelled).")))
                    continue
                out(f"\x00START {i} {name}")
                try:
                    res = fn(token, out)
                except Exception as e:  # noqa: BLE001 - reported per job
                    res = OperationResult(False, getattr(e, "user_message", str(e)), getattr(e, "detail", ""))
                results.append((name, res))
                out(f"\x00END {i}")
            return results

        self.worker = submit(run, on_done=self._done, on_error=self._error, on_output=self._out)

    def _out(self, line: str) -> None:
        if line.startswith("\x00START "):
            _, idx, name = line.split(" ", 2)
            self.current.setText(f"Working on: {name}")
            self.log.appendPlainText(f"──── {name} ────")
            return
        if line.startswith("\x00END "):
            self.bar.setValue(int(line.split()[1]) + 1)
            return
        self.log.appendPlainText(line)

    def _done(self, results) -> None:
        p = pal()
        self.results = results
        for name, r in results:
            it = QListWidgetItem(icons.icon("check" if r.ok else "alert", p.success if r.ok else p.danger, 16),
                                 f"{name}: {r.message}")
            if r.detail:
                it.setToolTip(r.detail[-2000:])
                self.log.appendPlainText(f"\n[{name}] {r.message}\n{r.detail}")
            self.list.addItem(it)
        ok = sum(1 for _, r in results if r.ok)
        self.current.setText(f"Finished: {ok} succeeded, {len(results) - ok} failed.")
        self._finish()

    def _error(self, msg: str, detail: str) -> None:
        self.current.setText(msg)
        self.log.appendPlainText(detail)
        self._finish()

    def _finish(self) -> None:
        self.sub.setRange(0, 1)
        self.sub.setValue(1)
        self.cancel_btn.setEnabled(False)
        self.close_btn.setEnabled(True)
        self.completed.emit(self.results)

    def _cancel(self) -> None:
        if self.worker:
            self.current.setText("Cancelling… (the running step is being stopped safely)")
            self.cancel_btn.setEnabled(False)
            self.worker.cancel()

    def reject(self) -> None:
        if self.close_btn.isEnabled():
            super().reject()
        else:
            self._cancel()


class BusyDialog(QDialog):
    """Modal 'please wait' while plans are prepared (may query package managers)."""

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("SnapCast")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 18)
        self.text = label(text, wrap=True)
        lay.addWidget(self.text)
        bar = QProgressBar()
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        lay.addWidget(bar)
        self.detail = label("", role="muted", wrap=True)
        lay.addWidget(self.detail)
        self.cancel_btn = button("Cancel")
        lay.addWidget(self.cancel_btn, alignment=Qt.AlignRight)
        self.setMinimumWidth(420)


def run_with_busy(parent, text: str, fn, on_done, on_error=None) -> None:
    """Run fn(token, out, progress) with a modal busy dialog."""
    dlg = BusyDialog(text, parent)
    holder = {}

    def done(result):
        dlg.accept()
        on_done(result)

    def err(msg, detail):
        dlg.reject()
        if on_error:
            on_error(msg, detail)

    w = submit(fn, on_done=done, on_error=err, on_output=dlg.detail.setText, on_cancel=dlg.reject)
    holder["w"] = w
    dlg.cancel_btn.clicked.connect(w.cancel)
    dlg.rejected.connect(w.cancel)
    dlg.open()
