"""Portable settings stored as JSON on the USB drive."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, fields
from pathlib import Path


@dataclass
class Settings:
    theme: str = "dark"                       # "dark" | "light"
    allow_silent_install: bool = False        # user must opt in
    flatpak_scope: str = "user"               # "user" | "system"
    flatpak_remote: str = "flathub"
    network_check_host: str = "dns.google"
    network_check_port: int = 443
    show_system_packages: bool = False
    verify_signatures: bool = True
    check_updates_on_start: bool = False
    scan_on_start: bool = True
    log_level: str = "INFO"
    backup_exclude_sensitive: bool = True
    min_free_space_mb: int = 200              # refuse to fill the drive completely
    winget_accept_source_agreements: bool = False   # explicit user consent required


class SettingsStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self.settings = self._load()

    def _load(self) -> Settings:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return Settings()
        known = {f.name: f for f in fields(Settings)}
        kwargs = {}
        defaults = Settings()
        for k, v in raw.items():
            if k in known and isinstance(v, type(getattr(defaults, k))):
                kwargs[k] = v
        return Settings(**kwargs)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(asdict(self.settings), indent=2), encoding="utf-8")
            os.replace(tmp, self.path)

    def update(self, **changes) -> None:
        for k, v in changes.items():
            if not hasattr(self.settings, k):
                raise KeyError(k)
            setattr(self.settings, k, v)
        self.save()
