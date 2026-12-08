"""Engines end-to-end against an isolated drive, home directory and fake package source."""

import json
import os
import shutil
import zipfile
from collections import namedtuple
from pathlib import Path

import pytest

from snapcast.backup.engine import BackupRequest
from snapcast.catalog.catalog import DEFAULT_CATALOG, validate_entry
from snapcast.core.errors import (DriveDisconnectedError, InsufficientStorageError, IntegrityError,
                                  NetworkUnavailableError)
from snapcast.core.models import InstalledApp, UpdateInfo
from snapcast.core.versions import compare_versions
from snapcast.installer.engine import InstallRequest
from tests.conftest import FakeSource

HOST = "windows" if os.name == "nt" else "linux"           # OS family the tests run on
FOREIGN = "linux" if HOST == "windows" else "windows"
linux_only = pytest.mark.skipif(HOST != "linux", reason="Linux-only package format")


# ------------------------------------------------------------------ catalog / layout
def test_layout_created_and_marker(ctx):
    home = ctx.layout.home
    for d in ("Database", "Software/Windows/Browsers", "Software/Linux/Security", "Backups", "Logs", "Manifests"):
        assert (home / d).is_dir()
    assert ctx.layout.drive_id and ctx.layout.database_file.exists()
    assert ctx.layout.catalog_file.exists()


def test_builtin_catalog_is_valid():
    data = json.loads(DEFAULT_CATALOG.read_text())
    problems = {a["id"]: validate_entry(a) for a in data["apps"]}
    assert not any(problems.values()), problems
    assert len({a["id"] for a in data["apps"]}) == len(data["apps"])


def test_invalid_catalog_entries_are_skipped(ctx):
    data = json.loads(ctx.layout.catalog_file.read_text())
    data["apps"].append({"id": "evil", "name": "Evil", "packages": {"apt": "x; rm -rf /"}})
    data["apps"].append({"id": "bad-url", "name": "Bad", "downloads": [{"url": "http://insecure"}]})
    ctx.layout.catalog_file.write_text(json.dumps(data))
    n, problems = ctx.catalog.load()
    assert len(problems) == 2 and ctx.catalog.get("evil") is None and n > 40


def test_versions():
    assert compare_versions("1.10", "1.9") == 1
    assert compare_versions("1.0rc1", "1.0") == -1
    assert compare_versions("1:2.0", "3.0") == 1
    assert compare_versions("3.0.21", "3.0.21") == 0
    assert compare_versions("2.0.1", "2.0") == 1


# --------------------------------------------------------------------------- library
def _add_appimage(ctx, tmp_path, name="Tool-1.2.0-x86_64.AppImage", meta=None):
    src = tmp_path / name
    src.write_bytes(b"#!/bin/sh\necho tool\n" * 100)
    item_id = ctx.library.add_file(src, "linux", "Utilities", meta or {"name": "Tool"})
    return item_id, ctx.db.library_item(item_id)


def _add_portable(ctx, tmp_path, name="MyTool-2.0.zip", meta=None):
    z = tmp_path / name
    with zipfile.ZipFile(z, "w") as zf:
        info = zipfile.ZipInfo("MyTool/mytool")
        info.external_attr = 0o755 << 16
        zf.writestr(info, "#!/bin/sh\necho hi\n" * 50)
        zf.writestr("MyTool/readme.txt", "x")
    item_id = ctx.library.add_file(z, HOST, "Utilities", meta or {"name": "MyTool"})
    return item_id, ctx.db.library_item(item_id)


def test_library_add_scan_and_remove(ctx, tmp_path):
    item_id, item = _add_appimage(ctx, tmp_path)
    assert item["format"] == "appimage" and item["arch"] == "x64" and len(item["sha256"]) == 64
    assert item["rel_path"] == "Software/Linux/Utilities/Tool-1.2.0-x86_64.AppImage"
    # a file dropped manually is discovered by a rescan
    (ctx.layout.software / "Windows" / "Browsers" / "firefox-setup-x64.exe").write_bytes(b"MZ" * 10)
    st = ctx.library.scan()
    assert st.total == 2 and st.hashed == 1
    win = [i for i in ctx.db.library_items() if i["os"] == "windows"][0]
    assert win["app_id"] == "firefox" and ctx.library.compatibility(win)[0] == (HOST == "windows")
    ctx.library.remove_item(item_id)
    assert not (ctx.layout.software / "Linux/Utilities/Tool-1.2.0-x86_64.AppImage").exists()


def test_library_rejects_wrong_publisher_checksum(ctx, tmp_path):
    with pytest.raises(IntegrityError):
        _add_appimage(ctx, tmp_path, meta={"name": "Tool", "sha256": "a" * 64})


def test_insufficient_usb_storage(ctx, tmp_path, monkeypatch):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(10**9, 10**9 - 100, 100))
    with pytest.raises(InsufficientStorageError):
        _add_appimage(ctx, tmp_path)


# ------------------------------------------------------------------------- installer
@linux_only
def test_install_appimage_from_library_and_uninstall(ctx, tmp_path):
    from snapcast.platforms.linux.appimage import AppImageSource

    ctx.sources["appimage"] = AppImageSource(ctx)
    item_id, _ = _add_appimage(ctx, tmp_path)
    plan = ctx.installer.plan(InstallRequest("Tool", library_item_id=item_id))
    assert not plan.preview.blocked_reason, plan.preview.blocked_reason
    res = ctx.installer.execute(plan)
    assert res.ok and res.verified
    dest = Path.home() / "Applications" / "Tool-1.2.0-x86_64.AppImage"
    assert dest.exists() and os.access(dest, os.X_OK)
    desktop = list((Path.home() / ".local/share/applications").glob("snapcast-*.desktop"))
    assert desktop and "X-SnapCast-Managed=true" in desktop[0].read_text()

    app = next(a for a in ctx.sources["appimage"].list_installed() if a.name == "Tool")
    up = ctx.uninstaller.plan(app)
    assert not up.preview.blocked_reason
    r = ctx.uninstaller.execute(up)
    assert r.ok and r.verified and not dest.exists() and not desktop[0].exists()


def test_corrupted_installer_is_never_run(ctx, tmp_path):
    from snapcast.platforms.portable import PortableDeploymentSource

    ctx.sources["portable"] = PortableDeploymentSource(ctx)
    item_id, item = _add_portable(ctx, tmp_path)
    path = ctx.layout.resolve_relative(item["rel_path"])
    st = path.stat()
    data = bytearray(path.read_bytes())
    data[-30] ^= 0xFF                       # flip a bit, keep size and mtime
    path.write_bytes(bytes(data))
    os.utime(path, (st.st_atime, st.st_mtime))
    plan = ctx.installer.plan(InstallRequest("MyTool", library_item_id=item_id))
    res = ctx.installer.execute(plan)
    assert not res.ok and "checksum" in res.message.lower()
    assert not ctx.sources["portable"].list_installed()


def test_portable_zip_deploy_and_remove(ctx, tmp_path):
    from snapcast.platforms.portable import PortableDeploymentSource

    ctx.sources["portable"] = PortableDeploymentSource(ctx)
    item_id, _ = _add_portable(ctx, tmp_path)
    plan = ctx.installer.plan(InstallRequest("MyTool", library_item_id=item_id))
    assert plan.stage_src is not None and not plan.preview.blocked_reason
    assert ctx.installer.execute(plan).ok
    dep = ctx.sources["portable"].list_installed()
    assert len(dep) == 1 and (Path(dep[0].package_id) / "MyTool" / "mytool").exists()
    # second deployment of the same app is refused instead of overwriting
    assert ctx.installer.plan(InstallRequest("MyTool", library_item_id=item_id)).preview.blocked_reason
    r = ctx.uninstaller.execute(ctx.uninstaller.plan(dep[0]))
    assert r.ok and not Path(dep[0].package_id).exists()


def test_unsupported_and_incompatible_formats(ctx, tmp_path):
    # An installer for the other operating system is never offered.
    folder, name, fmt = (("Windows", "tool.msi", "msi") if HOST == "linux" else ("Linux", "tool_1.0_amd64.deb", "deb"))
    (ctx.layout.software / folder / "Utilities" / name).write_bytes(b"x")
    ctx.library.scan()
    item = [i for i in ctx.db.library_items() if i["format"] == fmt][0]
    plan = ctx.installer.plan(InstallRequest("tool", library_item_id=item["id"]))
    assert "Not compatible" in plan.preview.blocked_reason
    assert not ctx.installer.execute(plan).ok


@linux_only
def test_snap_without_assertion_is_blocked(ctx, tmp_path):
    ctx.sources["snap"] = FakeSource(ctx)
    src = tmp_path / "foo_12.snap"
    src.write_bytes(b"hsqs")
    item_id = ctx.library.add_file(src, "linux", "Utilities", {"name": "foo"})
    plan = ctx.installer.plan(InstallRequest("foo", library_item_id=item_id))
    assert "cannot be verified" in plan.preview.blocked_reason


def test_catalog_install_via_package_source(ctx):
    data = json.loads(ctx.layout.catalog_file.read_text())
    data["apps"].append({"id": "demo", "name": "Demo", "category": "Education", "os": ["linux", "windows"],
                         "packages": {"fake": "demo"}})
    ctx.layout.catalog_file.write_text(json.dumps(data))
    ctx.catalog.load()
    import snapcast.catalog.catalog as cat

    old = list(cat.LINUX_PREFERENCE), list(cat.WINDOWS_PREFERENCE)
    cat.LINUX_PREFERENCE.append("fake")
    cat.WINDOWS_PREFERENCE.append("fake")
    try:
        plan = ctx.installer.plan(InstallRequest("Demo", catalog_id="demo", source_key="fake"))
        res = ctx.installer.execute(plan)
        assert res.ok and res.verified
        rows = ctx.db.recent_activity(5)
        assert rows[0]["action"] == "install" and rows[0]["status"] == "ok"
    finally:
        cat.LINUX_PREFERENCE[:], cat.WINDOWS_PREFERENCE[:] = old


def test_drive_disconnection_aborts_operations(ctx, tmp_path):
    from snapcast.platforms.portable import PortableDeploymentSource

    ctx.sources["portable"] = PortableDeploymentSource(ctx)
    item_id, _ = _add_portable(ctx, tmp_path)
    plan = ctx.installer.plan(InstallRequest("MyTool", library_item_id=item_id))
    assert not plan.preview.blocked_reason, plan.preview.blocked_reason
    ctx.layout.marker.unlink()                      # simulate the drive disappearing
    res = ctx.installer.execute(plan)
    assert not res.ok and "drive" in res.message.lower()
    with pytest.raises(DriveDisconnectedError):
        ctx.require_drive()


# ------------------------------------------------------------- scanner / uninstall / updates
def test_scanner_isolates_failing_source_and_merges(ctx):
    ok = FakeSource(ctx, apps=[InstalledApp("Firefox", "1", "fake", "firefox", can_uninstall=True)])
    broken = FakeSource(ctx, fail_scan=True)
    broken.key = "broken"
    ctx.sources = {"fake": ok, "broken": broken}
    res = ctx.scanner.scan()
    assert [a.name for a in res.apps] == ["Firefox"] and "broken" in res.errors


def test_winget_registry_merge(ctx):
    from snapcast.scanner.scanner import Scanner

    apps = [InstalledApp("Mozilla Firefox (x64 en-US)", "125.0", "registry", "HKLM\\64\\Firefox", publisher="Mozilla",
                         install_location="C:\\Program Files\\Mozilla Firefox"),
            InstalledApp("Mozilla Firefox", "125.0", "winget", "Mozilla.Firefox")]
    merged = Scanner(ctx)._merge(apps)
    assert len(merged) == 1 and merged[0].source == "winget" and merged[0].publisher == "Mozilla"


def test_uninstall_reports_failure_if_still_installed(ctx):
    app = InstalledApp("Stubborn", "1", "fake", "stubborn", can_uninstall=True)
    src = FakeSource(ctx, apps=[app])
    src.preview_uninstall = lambda a, silent=False: __import__(
        "snapcast.core.models", fromlist=["OperationPreview"]).OperationPreview("Remove", "")
    ctx.sources["fake"] = src
    r = ctx.uninstaller.execute(ctx.uninstaller.plan(app))
    assert not r.ok and r.verified is False


def test_updates_from_sources_and_library(ctx, tmp_path):
    app = InstalledApp("Tool", "1.0.0", "fake", "tool", can_uninstall=True)
    src = FakeSource(ctx, apps=[app], updates=[UpdateInfo("tool", "fake", "tool", "1.0.0", "1.1.0")])
    ctx.sources["fake"] = src
    data = json.loads(ctx.layout.catalog_file.read_text())
    data["apps"].append({"id": "tool", "name": "Tool", "category": "System Utilities", "os": ["linux", "windows"],
                         "packages": {"fake": "tool"}})
    ctx.layout.catalog_file.write_text(json.dumps(data))
    ctx.catalog.load()
    _add_portable(ctx, tmp_path, "Tool-1.2.0.zip", meta={"name": "Tool", "app_id": "tool", "version": "1.2.0"})
    ctx.scanner.scan()
    chk = ctx.updater.check()
    sources = sorted(u.source.split(":")[0] for u in chk.updates)
    assert sources == ["fake", "library"]
    pm = next(u for u in chk.updates if u.source == "fake")
    res = ctx.updater.execute(ctx.updater.plan(pm))
    assert res.ok and src.apps["tool"].version == "1.1.0"
    assert ctx.db.update_history()[0]["to_version"] == "1.1.0"


# --------------------------------------------------------------------------- backup
@pytest.fixture
def config_app(ctx):
    # Where the catalog entry below says DemoApp keeps its settings on this OS.
    cfg = (Path(os.environ["APPDATA"]) if HOST == "windows" else Path.home() / ".config") / "demoapp"
    cfg.mkdir(parents=True)
    (cfg / "settings.json").write_text('{"theme": "dark"}')
    (cfg / "logins.json").write_text('{"password": "hunter2"}')
    (cfg / "tokens.ini").write_text("api_key = 123")
    (cfg / "plain.ini").write_text("password = secret")
    (cfg / "Cache").mkdir()
    (cfg / "Cache" / "blob").write_text("cache")
    data = json.loads(ctx.layout.catalog_file.read_text())
    data["apps"].append({"id": "demoapp", "name": "DemoApp", "category": "Education", "os": ["linux", "windows"],
                         "packages": {"fake": "demoapp"}, "configs": {"linux": ["~/.config/demoapp"],
                                                                      "windows": ["%APPDATA%/demoapp"]}})
    ctx.layout.catalog_file.write_text(json.dumps(data))
    ctx.catalog.load()
    app = InstalledApp("DemoApp", "2.0", "fake", "demoapp", can_uninstall=True, extra={"catalog_id": "demoapp"})
    ctx.sources["fake"].apps["demoapp"] = app
    return app, cfg


def test_backup_create_verify_restore(ctx, config_app):
    app, cfg = config_app
    opts = ctx.backup.options_for(app, "demoapp")
    assert opts.package_reference and opts.config_paths[0][2]
    m = ctx.backup.create(BackupRequest(app, "demoapp", "DemoApp", configuration=True))
    assert m["kinds"] == ["package-reference", "configuration"]
    skipped = {Path(s["path"]).name for s in m["skipped"]}
    assert skipped == {"logins.json", "tokens.ini", "plain.ini"}       # credentials never copied
    backups = ctx.backup.sync()
    assert len(backups) == 1 and not ctx.backup.verify(backups[0])
    with zipfile.ZipFile(ctx.backup.path_of(backups[0]) / "configuration.zip") as zf:
        names = zf.namelist()
    assert "config/0/settings.json" in names and not any("Cache" in n for n in names)

    # restore after the app was "removed" and config changed
    ctx.sources["fake"].apps.pop("demoapp")
    (cfg / "settings.json").write_text('{"theme": "light"}')
    rc = ctx.backup.check_restore(backups[0])
    assert rc.compatible and rc.can_restore_configs and rc.methods[0][0] == "pm:fake:demoapp"
    res = ctx.backup.restore(backups[0], rc.methods[0][0], configs=True)
    assert res.ok, res.message
    assert json.loads((cfg / "settings.json").read_text()) == {"theme": "dark"}
    assert "demoapp" in ctx.sources["fake"].apps
    safety = list(ctx.backup.path_of(backups[0]).glob("pre-restore-*.zip"))
    assert safety, "existing configuration must be preserved before overwriting"


def test_damaged_backup_is_not_restored(ctx, config_app):
    app, cfg = config_app
    ctx.backup.create(BackupRequest(app, "demoapp", "DemoApp", configuration=True))
    b = ctx.backup.sync()[0]
    z = ctx.backup.path_of(b) / "configuration.zip"
    z.write_bytes(z.read_bytes()[:-10] + b"0123456789")
    assert ctx.backup.verify(b)
    res = ctx.backup.restore(b, None, configs=True)
    assert not res.ok and "damaged" in res.message


def test_backup_from_other_os_is_explained(ctx, config_app):
    app, _ = config_app
    ctx.backup.create(BackupRequest(app, "demoapp", "DemoApp", configuration=True))
    b = ctx.backup.sync()[0]
    mf = ctx.backup.path_of(b) / "manifest.json"
    m = json.loads(mf.read_text())
    m["origin"]["os_family"] = "windows" if ctx.system.os_family.value == "linux" else "linux"
    m["reinstall"].append({"method": "installer-file", "file": "installer/x.msi", "format": "msi"})
    mf.write_text(json.dumps(m))
    b = ctx.backup.sync()[0]
    rc = ctx.backup.check_restore(b)
    assert not rc.can_restore_configs and "not restored automatically" in rc.config_note


def test_interrupted_backup_is_cleaned_up(ctx):
    partial = ctx.layout.backups / ".partial-1234"
    partial.mkdir()
    (partial / "junk").write_text("x")
    ctx.backup.sync()
    assert not partial.exists()
    assert ctx.db.recent_activity(1)[0]["status"] == "cleaned"


def test_backup_insufficient_space(ctx, config_app, monkeypatch):
    app, _ = config_app
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(10**9, 10**9, 0))
    with pytest.raises(InsufficientStorageError):
        ctx.backup.create(BackupRequest(app, "demoapp", "DemoApp", configuration=True))
    assert not list(ctx.layout.backups.glob(".partial-*"))


# ------------------------------------------------------------------------- downloads
def test_direct_download_requires_https(ctx):
    app = ctx.catalog.get("firefox")
    res = ctx.downloads.direct(app, {"url": "http://example.com/x.exe", "os": "windows", "filename": "x.exe"})
    assert not res.ok and "HTTPS" in res.message


def test_network_interruption_is_reported_and_cleaned(ctx, monkeypatch):
    import urllib.error

    import snapcast.catalog.downloads as dl

    class Boom:
        def open(self, *a, **k):
            raise urllib.error.URLError("Network is unreachable")

    monkeypatch.setattr(dl, "_opener", lambda: Boom())
    app = ctx.catalog.get("firefox")
    res = ctx.downloads.direct(app, app["downloads"][0])
    assert not res.ok and "network" in res.message.lower()
    assert not list(ctx.layout.cache.glob("dl-*"))
    assert NetworkUnavailableError  # exported type used by the service


def test_direct_download_checksum_enforced(ctx, monkeypatch):
    import io

    import snapcast.catalog.downloads as dl

    class Resp(io.BytesIO):
        headers = {"Content-Length": "7"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class Opener:
        def open(self, *a, **k):
            return Resp(b"payload")

    monkeypatch.setattr(dl, "_opener", lambda: Opener())
    app = ctx.catalog.get("google-chrome")
    d = dict(app["downloads"][0], sha256="b" * 64)
    res = ctx.downloads.direct(app, d)
    assert not res.ok and "mismatch" in res.message.lower()
    import hashlib

    d["sha256"] = hashlib.sha256(b"payload").hexdigest()
    res = ctx.downloads.direct(app, d)
    assert res.ok, res.message
    item = [i for i in ctx.db.library_items() if i["name"] == "Google Chrome"][0]
    assert item["expected_sha256"] == d["sha256"] and item["category"] == "Browsers"
