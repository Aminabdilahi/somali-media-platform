"""USB insertion detection for the helper.

* Linux: listens to UDisks2 D-Bus signals (via ``gdbus monitor``) and rescans
  mounted volumes when one arrives; polls as a fallback.
* Windows: receives ``WM_DEVICECHANGE`` (DBT_DEVICEARRIVAL / REMOVECOMPLETE)
  through a native event filter; polls as a fallback.
"""

from __future__ import annotations

import logging
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QProcess, QTimer, Signal

from ..detection.usb import find_snapcast_homes

log = logging.getLogger(__name__)

WM_DEVICECHANGE = 0x0219
DBT_DEVICEARRIVAL = 0x8000
DBT_DEVICEREMOVECOMPLETE = 0x8004


class _WinDeviceFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, event_type, message):  # noqa: N802 - Qt API
        if event_type in (b"windows_generic_MSG", "windows_generic_MSG"):
            try:
                import ctypes.wintypes

                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == WM_DEVICECHANGE and msg.wParam in (DBT_DEVICEARRIVAL, DBT_DEVICEREMOVECOMPLETE):
                    self.callback()
            except Exception:  # pragma: no cover - defensive
                log.debug("native event parse failed", exc_info=True)
        return False, 0


class DriveWatcher(QObject):
    arrived = Signal(str, dict)      # home path, marker data
    removed = Signal(str)            # drive id

    def __init__(self, parent=None, poll_ms: int = 4000):
        super().__init__(parent)
        self.present: dict[str, Path] = {}
        self._debounce = QTimer(self, singleShot=True, interval=1200)
        self._debounce.timeout.connect(self.rescan)
        self._poll = QTimer(self, interval=poll_ms)
        self._poll.timeout.connect(self.rescan)
        self._proc: QProcess | None = None
        self._filter = None

    def start(self, app, announce_existing: bool = True) -> None:
        if sys.platform.startswith("linux") and shutil.which("gdbus"):
            self._proc = QProcess(self)
            self._proc.readyReadStandardOutput.connect(self._on_udisks)
            self._proc.start("gdbus", ["monitor", "--system", "--dest", "org.freedesktop.UDisks2"])
            log.info("watching UDisks2 for device events")
        elif sys.platform.startswith("win"):
            self._filter = _WinDeviceFilter(self.trigger)
            app.installNativeEventFilter(self._filter)
        self._poll.start()
        self.rescan(initial=True, announce=announce_existing)

    def trigger(self) -> None:
        self._debounce.start()

    def _on_udisks(self) -> None:
        data = bytes(self._proc.readAllStandardOutput()).decode(errors="replace")
        if "InterfacesAdded" in data or "MountPoints" in data or "InterfacesRemoved" in data:
            self.trigger()

    def rescan(self, initial: bool = False, announce: bool = True) -> None:
        found = {str(d.get("drive_id")): (home, d) for home, d in find_snapcast_homes() if d.get("drive_id")}
        for did, (home, data) in found.items():
            if did not in self.present:
                self.present[did] = home
                # Also announce drives already connected when the helper starts
                # (e.g. the user signed in with the drive plugged in).
                if announce:
                    self.arrived.emit(str(home), data)
        for did in list(self.present):
            if did not in found:
                del self.present[did]
                self.removed.emit(did)

    def stop(self) -> None:
        if self._proc:
            self._proc.kill()
            self._proc.waitForFinished(2000)
