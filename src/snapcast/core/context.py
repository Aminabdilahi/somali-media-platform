"""Application context: wires the portable layout, settings, database,
host detection and all engines together. Both the GUI and the CLI use it."""

from __future__ import annotations

import logging
from pathlib import Path

from .config import SettingsStore
from .errors import DriveDisconnectedError
from .logging_setup import setup_logging
from .models import SystemInfo
from .paths import Layout

log = logging.getLogger(__name__)


class AppContext:
    def __init__(self, layout: Layout, *, check_network: bool = True, sources=None):
        layout.ensure()
        self.layout = layout
        self.settings_store = SettingsStore(layout.settings_file)
        setup_logging(layout.logs, self.settings.log_level)

        from ..database.db import Database

        self.db = Database(layout.database_file)
        self.system: SystemInfo = self._detect(check_network)

        from ..platforms import build_sources

        self.sources = sources if sources is not None else build_sources(self.system.os_family, self)

        from ..backup.engine import BackupEngine
        from ..catalog.catalog import CatalogService
        from ..catalog.library import LibraryService
        from ..catalog.downloads import DownloadService
        from ..installer.engine import InstallerEngine
        from ..scanner.scanner import Scanner
        from ..uninstaller.engine import UninstallerEngine
        from ..updater.engine import UpdateEngine

        self.catalog = CatalogService(self)
        self.catalog_count, self.catalog_problems = self.catalog.load()
        self.library = LibraryService(self)
        self.scanner = Scanner(self)
        self.installer = InstallerEngine(self)
        self.uninstaller = UninstallerEngine(self)
        self.updater = UpdateEngine(self)
        self.backup = BackupEngine(self)
        self.downloads = DownloadService(self)
        self.db.log_activity("session", self.system.hostname, "started",
                             f"{self.system.os_name} {self.system.os_version} {self.system.arch.value}",
                             self.system.os_name)

    @property
    def settings(self):
        return self.settings_store.settings

    def _detect(self, check_network: bool) -> SystemInfo:
        from ..detection.system_info import detect_system

        s = self.settings
        return detect_system(s.network_check_host, s.network_check_port, check_net=check_network)

    def refresh_system(self, check_network: bool = True) -> SystemInfo:
        self.system = self._detect(check_network)
        return self.system

    def drive_present(self) -> bool:
        try:
            return self.layout.marker.exists()
        except OSError:
            return False

    def require_drive(self) -> None:
        if not self.drive_present():
            raise DriveDisconnectedError(
                "The SnapCast USB drive is no longer available. Reconnect it and restart SnapCast.")

    def drive_info(self):
        from ..detection.usb import drive_info

        return drive_info(self.layout)

    def close(self) -> None:
        try:
            self.db.close()
        except Exception:  # pragma: no cover
            pass


def create_context(home: str | Path | None = None, **kw) -> AppContext:
    from .paths import get_layout

    layout = get_layout(str(home) if home else None)
    return AppContext(layout, **kw)
