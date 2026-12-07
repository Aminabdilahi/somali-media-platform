"""Installed-application discovery across every available package source."""

from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

from ..core.errors import CancelledError
from ..core.models import InstalledApp
from ..platforms.base import package_ref
from ..security.runner import CancelToken

log = logging.getLogger(__name__)


def normalize_name(name: str) -> str:
    n = name.lower()
    n = re.sub(r"\(.*?\)", " ", n)
    n = re.sub(r"\b(x64|x86|64-bit|32-bit|amd64|en-us|version)\b", " ", n)
    n = re.sub(r"\d+(\.\d+)+", " ", n)
    return re.sub(r"[^a-z0-9]+", "", n)


@dataclass
class ScanResult:
    apps: list[InstalledApp] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    duration: float = 0.0
    finished_at: float = 0.0

    @property
    def applications(self) -> list[InstalledApp]:
        return [a for a in self.apps if a.is_application]


class Scanner:
    def __init__(self, ctx):
        self.ctx = ctx
        self.last: ScanResult | None = None
        self._lock = threading.Lock()

    def scan(self, cancel: CancelToken | None = None,
             progress: Callable[[str], None] | None = None) -> ScanResult:
        start = time.monotonic()
        result = ScanResult()
        sources = list(self.ctx.sources.values())
        with ThreadPoolExecutor(max_workers=min(6, max(1, len(sources)))) as pool:
            futures = {pool.submit(s.list_installed, cancel): s for s in sources}
            for fut in as_completed(futures):
                src = futures[fut]
                try:
                    apps = fut.result()
                    result.apps.extend(apps)
                    if progress:
                        progress(f"{src.label}: {len(apps)} entries")
                except CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001 - one failing source must not break the scan
                    log.exception("scan failed for %s", src.key)
                    result.errors[src.key] = getattr(e, "user_message", str(e))
        if cancel:
            cancel.raise_if_cancelled()
        result.apps = self._merge(result.apps)
        self._annotate(result.apps)
        result.duration = time.monotonic() - start
        result.finished_at = time.time()
        with self._lock:
            self.last = result
        self.ctx.db.log_activity("scan", "installed applications", "ok" if not result.errors else "partial",
                                 f"{len(result.apps)} entries in {result.duration:.1f}s"
                                 + (f"; errors: {result.errors}" if result.errors else ""),
                                 self.ctx.system.os_name)
        return result

    def _merge(self, apps: list[InstalledApp]) -> list[InstalledApp]:
        """winget reports the same programs the registry does. Keep the winget
        entry (it supports updates) and copy the registry's richer details."""
        winget = {normalize_name(a.name): a for a in apps if a.source == "winget"}
        out = []
        for a in apps:
            if a.source == "registry":
                w = winget.get(normalize_name(a.name))
                if w:
                    w.publisher = w.publisher or a.publisher
                    w.install_location = w.install_location or a.install_location
                    w.size_bytes = w.size_bytes or a.size_bytes
                    w.extra.setdefault("registry", a.package_id)
                    w.extra.setdefault("registry_values", a.extra.get("values", {}))
                    continue
            out.append(a)
        out.sort(key=lambda a: (not a.is_application, a.name.lower()))
        return out

    def _annotate(self, apps: list[InstalledApp]) -> None:
        catalog = self.ctx.db.catalog_apps()
        index: dict[str, dict] = {}
        for c in catalog:
            for mgr in c.get("packages", {}):
                ids, _ = package_ref(c["packages"], mgr)
                for pid in ids:
                    index[f"{mgr}:{pid}".lower()] = c
        by_name = {normalize_name(c["name"]): c for c in catalog}
        pending = {u.key: u for u in (self.ctx.updater.cached or [])}
        for a in apps:
            c = index.get(a.key.lower()) or by_name.get(normalize_name(a.name))
            if c:
                a.extra["catalog_id"] = c["id"]
                a.extra["category"] = c["category"]
            if a.key in pending and not a.update_available:
                a.update_available = pending[a.key].available_version

    def installed_keys(self) -> set[str]:
        return {a.key for a in (self.last.apps if self.last else [])}

    def find_by_catalog(self, catalog_id: str) -> InstalledApp | None:
        if not self.last:
            return None
        for a in self.last.apps:
            if a.extra.get("catalog_id") == catalog_id:
                return a
        return None
