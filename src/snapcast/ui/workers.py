"""Background execution: keeps the UI responsive during scans, installs, etc."""

from __future__ import annotations

import logging
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from ..core.errors import CancelledError, SnapCastError
from ..security.runner import CancelToken

log = logging.getLogger(__name__)


class WorkerSignals(QObject):
    output = Signal(str)          # log lines
    progress = Signal(int, int)   # done, total (total 0 = indeterminate)
    finished = Signal(object)     # return value
    failed = Signal(str, str)     # user message, detail
    cancelled = Signal()
    done = Signal()               # always emitted last


class Worker(QRunnable):
    """Run ``fn(token, output, progress)`` in the global thread pool."""

    def __init__(self, fn: Callable[[CancelToken, Callable[[str], None], Callable[[int, int], None]], Any]):
        super().__init__()
        self.fn = fn
        self.token = CancelToken()
        self.signals = WorkerSignals()
        self.setAutoDelete(True)

    def run(self) -> None:  # noqa: D401 - Qt API
        s = self.signals
        try:
            result = self.fn(self.token, s.output.emit, s.progress.emit)
        except CancelledError:
            s.cancelled.emit()
        except SnapCastError as e:
            s.failed.emit(e.user_message, e.detail)
        except Exception as e:  # noqa: BLE001
            log.exception("background task failed")
            s.failed.emit(f"Unexpected error: {e}", traceback.format_exc())
        else:
            s.finished.emit(result)
        finally:
            s.done.emit()

    def cancel(self) -> None:
        self.token.cancel()


_active: set[Worker] = set()


def submit(fn, *, on_done: Callable[[Any], None] | None = None, on_error: Callable[[str, str], None] | None = None,
           on_output: Callable[[str], None] | None = None, on_progress: Callable[[int, int], None] | None = None,
           on_cancel: Callable[[], None] | None = None) -> Worker:
    w = Worker(fn)
    if on_done:
        w.signals.finished.connect(on_done)
    if on_error:
        w.signals.failed.connect(on_error)
    if on_output:
        w.signals.output.connect(on_output)
    if on_progress:
        w.signals.progress.connect(on_progress)
    if on_cancel:
        w.signals.cancelled.connect(on_cancel)
    _active.add(w)
    w.signals.done.connect(lambda: _active.discard(w))
    QThreadPool.globalInstance().start(w)
    return w


def cancel_all() -> None:
    for w in list(_active):
        w.cancel()
