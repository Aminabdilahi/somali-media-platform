"""SQLite storage on the USB drive.

Removable media can be pulled at any moment, so the database uses the
rollback journal (not WAL, which relies on shared memory files that FAT/exFAT
handle poorly) and ``synchronous=FULL``. All access goes through one
connection guarded by a lock so background workers can share it.
"""

from __future__ import annotations

import json
import logging
import platform
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS catalog_apps (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    category     TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    publisher    TEXT NOT NULL DEFAULT '',
    homepage     TEXT NOT NULL DEFAULT '',
    license      TEXT NOT NULL DEFAULT '',
    icon         TEXT NOT NULL DEFAULT '',
    os_json      TEXT NOT NULL DEFAULT '[]',
    packages_json TEXT NOT NULL DEFAULT '{}',
    configs_json TEXT NOT NULL DEFAULT '{}',
    downloads_json TEXT NOT NULL DEFAULT '[]',
    requirements TEXT NOT NULL DEFAULT '',
    latest_verified_version TEXT NOT NULL DEFAULT '',
    latest_verified_source  TEXT NOT NULL DEFAULT '',
    latest_verified_at      TEXT NOT NULL DEFAULT '',
    origin       TEXT NOT NULL DEFAULT 'builtin'
);
CREATE INDEX IF NOT EXISTS ix_catalog_category ON catalog_apps(category);

CREATE TABLE IF NOT EXISTS library_items (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    rel_path       TEXT NOT NULL UNIQUE,
    os             TEXT NOT NULL,
    category       TEXT NOT NULL,
    app_id         TEXT,
    name           TEXT NOT NULL,
    version        TEXT NOT NULL DEFAULT '',
    arch           TEXT NOT NULL DEFAULT 'any',
    format         TEXT NOT NULL,
    size           INTEGER NOT NULL DEFAULT 0,
    mtime          REAL NOT NULL DEFAULT 0,
    sha256         TEXT NOT NULL DEFAULT '',
    expected_sha256 TEXT NOT NULL DEFAULT '',
    silent_args    TEXT NOT NULL DEFAULT '',
    publisher      TEXT NOT NULL DEFAULT '',
    description    TEXT NOT NULL DEFAULT '',
    license        TEXT NOT NULL DEFAULT '',
    source_url     TEXT NOT NULL DEFAULT '',
    signature_status TEXT NOT NULL DEFAULT '',
    added_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_library_os ON library_items(os);

CREATE TABLE IF NOT EXISTS activity_log (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT NOT NULL,
    action  TEXT NOT NULL,
    target  TEXT NOT NULL,
    status  TEXT NOT NULL,
    detail  TEXT NOT NULL DEFAULT '',
    host    TEXT NOT NULL DEFAULT '',
    os      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_activity_ts ON activity_log(ts);

CREATE TABLE IF NOT EXISTS update_history (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL,
    app_name     TEXT NOT NULL,
    source       TEXT NOT NULL,
    package_id   TEXT NOT NULL,
    from_version TEXT NOT NULL DEFAULT '',
    to_version   TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL,
    host         TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS backups (
    id         TEXT PRIMARY KEY,
    rel_path   TEXT NOT NULL UNIQUE,
    app_name   TEXT NOT NULL,
    kinds      TEXT NOT NULL,
    os         TEXT NOT NULL,
    arch       TEXT NOT NULL,
    created    TEXT NOT NULL,
    size       INTEGER NOT NULL DEFAULT 0,
    manifest_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deployments (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    host      TEXT NOT NULL,
    app_name  TEXT NOT NULL,
    path      TEXT NOT NULL,
    library_item INTEGER,
    created   TEXT NOT NULL,
    UNIQUE(host, path)
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False, timeout=30,
                                     isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=DELETE")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    # --- infrastructure --------------------------------------------------------
    def _migrate(self) -> None:
        with self._lock:
            # executescript() commits implicitly; every statement is idempotent.
            self._conn.executescript(SCHEMA)
            self._conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)",
                               (str(SCHEMA_VERSION),))
        integrity = self._conn.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            log.error("Database integrity check failed: %s", integrity)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def execute(self, sql: str, params: tuple | dict = ()) -> int:
        with self._lock:
            cur = self._conn.execute(sql, params)
            return cur.lastrowid or cur.rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- activity log ----------------------------------------------------------
    def log_activity(self, action: str, target: str, status: str, detail: str = "", os_name: str = "") -> None:
        try:
            self.execute(
                "INSERT INTO activity_log(ts, action, target, status, detail, host, os) VALUES(?,?,?,?,?,?,?)",
                (utcnow(), action, target, status, detail[:8000], platform.node(), os_name),
            )
        except sqlite3.Error:
            log.exception("could not write activity log")

    def recent_activity(self, limit: int = 200, search: str = "") -> list[dict[str, Any]]:
        if search:
            like = f"%{search}%"
            rows = self.query(
                "SELECT * FROM activity_log WHERE action LIKE ? OR target LIKE ? OR status LIKE ? "
                "ORDER BY id DESC LIMIT ?", (like, like, like, limit))
        else:
            rows = self.query("SELECT * FROM activity_log ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    # --- update history --------------------------------------------------------
    def log_update(self, app_name: str, source: str, package_id: str, from_v: str, to_v: str, status: str) -> None:
        self.execute(
            "INSERT INTO update_history(ts, app_name, source, package_id, from_version, to_version, status, host) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (utcnow(), app_name, source, package_id, from_v, to_v, status, platform.node()),
        )

    def update_history(self, limit: int = 500) -> list[dict[str, Any]]:
        return [dict(r) for r in self.query("SELECT * FROM update_history ORDER BY id DESC LIMIT ?", (limit,))]

    # --- catalog ---------------------------------------------------------------
    def upsert_catalog_app(self, app: dict[str, Any], origin: str = "builtin") -> None:
        self.execute(
            """INSERT INTO catalog_apps(id, name, category, description, publisher, homepage, license, icon,
                   os_json, packages_json, configs_json, downloads_json, requirements, origin)
               VALUES(:id, :name, :category, :description, :publisher, :homepage, :license, :icon,
                   :os_json, :packages_json, :configs_json, :downloads_json, :requirements, :origin)
               ON CONFLICT(id) DO UPDATE SET name=excluded.name, category=excluded.category,
                   description=excluded.description, publisher=excluded.publisher,
                   homepage=excluded.homepage, license=excluded.license, icon=excluded.icon,
                   os_json=excluded.os_json, packages_json=excluded.packages_json,
                   configs_json=excluded.configs_json, downloads_json=excluded.downloads_json,
                   requirements=excluded.requirements,
                   origin=excluded.origin""",
            {
                "id": app["id"],
                "name": app["name"],
                "category": app.get("category", "Utilities"),
                "description": app.get("description", ""),
                "publisher": app.get("publisher", ""),
                "homepage": app.get("homepage", ""),
                "license": app.get("license", ""),
                "icon": app.get("icon", ""),
                "os_json": json.dumps(app.get("os", [])),
                "packages_json": json.dumps(app.get("packages", {})),
                "configs_json": json.dumps(app.get("configs", {})),
                "downloads_json": json.dumps(app.get("downloads", [])),
                "requirements": app.get("requirements", ""),
                "origin": origin,
            },
        )

    def set_verified_version(self, app_id: str, version: str, source: str) -> None:
        self.execute(
            "UPDATE catalog_apps SET latest_verified_version=?, latest_verified_source=?, latest_verified_at=? WHERE id=?",
            (version, source, utcnow(), app_id),
        )

    def catalog_apps(self) -> list[dict[str, Any]]:
        out = []
        for r in self.query("SELECT * FROM catalog_apps ORDER BY category, name COLLATE NOCASE"):
            d = dict(r)
            d["os"] = json.loads(d.pop("os_json"))
            d["packages"] = json.loads(d.pop("packages_json"))
            d["configs"] = json.loads(d.pop("configs_json"))
            d["downloads"] = json.loads(d.pop("downloads_json"))
            out.append(d)
        return out

    def catalog_app(self, app_id: str) -> dict[str, Any] | None:
        for a in self.catalog_apps():
            if a["id"] == app_id:
                return a
        return None

    def delete_catalog_apps_except(self, keep_ids: set[str]) -> None:
        for r in self.query("SELECT id FROM catalog_apps"):
            if r["id"] not in keep_ids:
                self.execute("DELETE FROM catalog_apps WHERE id=?", (r["id"],))

    # --- library ---------------------------------------------------------------
    def library_items(self, os_family: str | None = None) -> list[dict[str, Any]]:
        if os_family:
            rows = self.query("SELECT * FROM library_items WHERE os=? ORDER BY category, name COLLATE NOCASE", (os_family,))
        else:
            rows = self.query("SELECT * FROM library_items ORDER BY os, category, name COLLATE NOCASE")
        return [dict(r) for r in rows]

    def library_item(self, item_id: int) -> dict[str, Any] | None:
        rows = self.query("SELECT * FROM library_items WHERE id=?", (item_id,))
        return dict(rows[0]) if rows else None

    def upsert_library_item(self, item: dict[str, Any]) -> int:
        cols = ["rel_path", "os", "category", "app_id", "name", "version", "arch", "format", "size", "mtime",
                "sha256", "expected_sha256", "silent_args", "publisher", "description", "license",
                "source_url", "signature_status"]
        values = {c: item.get(c, "" if c not in ("size", "mtime") else 0) for c in cols}
        values["app_id"] = item.get("app_id")
        values["added_at"] = utcnow()
        sets = ", ".join(f"{c}=excluded.{c}" for c in cols if c != "rel_path")
        self.execute(
            f"INSERT INTO library_items({', '.join(cols)}, added_at) VALUES({', '.join(':' + c for c in cols)}, :added_at) "
            f"ON CONFLICT(rel_path) DO UPDATE SET {sets}",
            values,
        )
        rows = self.query("SELECT id FROM library_items WHERE rel_path=?", (values["rel_path"],))
        return int(rows[0]["id"])

    def remove_library_items_except(self, keep_rel_paths: set[str]) -> int:
        removed = 0
        for r in self.query("SELECT id, rel_path FROM library_items"):
            if r["rel_path"] not in keep_rel_paths:
                self.execute("DELETE FROM library_items WHERE id=?", (r["id"],))
                removed += 1
        return removed

    # --- backups ---------------------------------------------------------------
    def add_backup(self, manifest: dict[str, Any], rel_path: str, size: int) -> None:
        self.execute(
            "INSERT OR REPLACE INTO backups(id, rel_path, app_name, kinds, os, arch, created, size, manifest_json) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (manifest["id"], rel_path, manifest["app"]["name"], ",".join(manifest["kinds"]),
             manifest["origin"]["os_family"], manifest["origin"]["arch"], manifest["created"], size,
             json.dumps(manifest)),
        )

    def backups(self) -> list[dict[str, Any]]:
        out = []
        for r in self.query("SELECT * FROM backups ORDER BY created DESC"):
            d = dict(r)
            d["manifest"] = json.loads(d.pop("manifest_json"))
            out.append(d)
        return out

    def delete_backup(self, backup_id: str) -> None:
        self.execute("DELETE FROM backups WHERE id=?", (backup_id,))

    def replace_backups(self, entries: list[tuple[dict[str, Any], str, int]]) -> None:
        with self.transaction() as c:
            c.execute("DELETE FROM backups")
        for manifest, rel, size in entries:
            self.add_backup(manifest, rel, size)

    # --- deployments (portable apps copied to a host) --------------------------
    def add_deployment(self, app_name: str, path: str, library_item: int | None) -> None:
        self.execute(
            "INSERT OR REPLACE INTO deployments(host, app_name, path, library_item, created) VALUES(?,?,?,?,?)",
            (platform.node(), app_name, path, library_item, utcnow()),
        )

    def deployments_for_host(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.query("SELECT * FROM deployments WHERE host=?", (platform.node(),))]

    def remove_deployment(self, path: str) -> None:
        self.execute("DELETE FROM deployments WHERE host=? AND path=?", (platform.node(), path))
