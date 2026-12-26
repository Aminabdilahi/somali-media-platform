from __future__ import annotations


def build_pages(main) -> dict:
    from .activity import ActivityPage
    from .autostart import AutoStartPage
    from .backup import BackupPage
    from .dashboard import DashboardPage
    from .downloads import DownloadsPage
    from .install import InstallPage
    from .installed import InstalledPage
    from .library import LibraryPage
    from .remote import RemotePage
    from .settings import SettingsPage
    from .sysinfo import SystemInfoPage
    from .uninstall import UninstallPage
    from .updates import UpdatesPage

    return {
        "dashboard": DashboardPage(main),
        "autostart": AutoStartPage(main),
        "installed": InstalledPage(main),
        "library": LibraryPage(main),
        "install": InstallPage(main),
        "uninstall": UninstallPage(main),
        "updates": UpdatesPage(main),
        "backup": BackupPage(main),
        "downloads": DownloadsPage(main),
        "system": SystemInfoPage(main),
        "activity": ActivityPage(main),
        "remote": RemotePage(main),
        "settings": SettingsPage(main),
    }
