from __future__ import annotations


def build_pages(main) -> dict:
    from .activity import ActivityPage
    from .backup import BackupPage
    from .dashboard import DashboardPage
    from .downloads import DownloadsPage
    from .install import InstallPage
    from .installed import InstalledPage
    from .library import LibraryPage
    from .settings import SettingsPage
    from .sysinfo import SystemInfoPage
    from .uninstall import UninstallPage
    from .updates import UpdatesPage

    return {
        "dashboard": DashboardPage(main),
        "installed": InstalledPage(main),
        "library": LibraryPage(main),
        "install": InstallPage(main),
        "uninstall": UninstallPage(main),
        "updates": UpdatesPage(main),
        "backup": BackupPage(main),
        "downloads": DownloadsPage(main),
        "system": SystemInfoPage(main),
        "activity": ActivityPage(main),
        "settings": SettingsPage(main),
    }
