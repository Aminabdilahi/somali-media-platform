from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from snapcast.core.models import CommandSpec, InstalledApp, OperationPreview, UpdateInfo  # noqa: E402
from snapcast.platforms.base import PackageSource  # noqa: E402


class FakeSource(PackageSource):
    """In-memory package source used to exercise the engines."""

    key = "fake"
    label = "Fake PM"
    id_kind = "apt"
    supports_install_by_id = True
    supports_updates = True

    def __init__(self, ctx=None, apps=None, updates=None, fail_scan=False):
        super().__init__(ctx)
        self.apps = {a.package_id: a for a in (apps or [])}
        self.updates = updates or []
        self.fail_scan = fail_scan

    def available(self):
        return True

    def list_installed(self, cancel=None):
        if self.fail_scan:
            raise RuntimeError("database locked")
        return list(self.apps.values())

    def find_installed(self, package_id):
        return self.apps.get(package_id)

    def preview_install(self, package_id, *, silent=False, options=None):
        def do():
            self.apps[package_id] = InstalledApp(package_id, "1.0", self.key, package_id, can_uninstall=True)
        return OperationPreview(f"Install {package_id}", "fake", actions=[("fake install", do)])

    def preview_uninstall(self, app, *, silent=False):
        return OperationPreview(f"Remove {app.name}", "fake",
                                actions=[("fake remove", lambda: self.apps.pop(app.package_id, None))])

    def list_updates(self, cancel=None):
        return list(self.updates)

    def preview_update(self, update):
        def do():
            self.apps[update.package_id].version = update.available_version
        return OperationPreview(f"Update {update.app_name}", "", actions=[("fake update", do)])


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Isolated user home + SnapCast drive."""
    user_home = tmp_path / "userhome"
    user_home.mkdir()
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("XDG_DATA_HOME", str(user_home / ".local" / "share"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(user_home / ".config"))
    # Windows equivalents, so nothing is written to the real user profile.
    monkeypatch.setenv("USERPROFILE", str(user_home))
    monkeypatch.setenv("APPDATA", str(user_home / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(user_home / "AppData" / "Local"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user_home))
    drive = tmp_path / "usb" / "SnapCast"
    return drive


@pytest.fixture
def ctx(home):
    from snapcast.core.context import AppContext
    from snapcast.core.paths import Layout

    fake = FakeSource()
    c = AppContext(Layout(home), check_network=False, sources={"fake": fake})
    fake.ctx = c
    c.settings.min_free_space_mb = 0
    yield c
    c.close()


def make_cmd(*argv: str) -> CommandSpec:
    return CommandSpec(list(argv), " ".join(argv), timeout=30)


__all__ = ["FakeSource", "make_cmd", "UpdateInfo"]
