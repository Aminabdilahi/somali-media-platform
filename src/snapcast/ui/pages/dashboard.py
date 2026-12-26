from __future__ import annotations

from datetime import datetime

from PySide6.QtWidgets import QGridLayout, QListWidget, QListWidgetItem

from ...detection.system_info import human_bytes
from .. import icons
from ..widgets import Card, Page, StatCard, button, hbox, label, pal


def _ago(ts: str) -> str:
    try:
        dt = datetime.fromisoformat(ts)
        return dt.astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ts


class DashboardPage(Page):
    def __init__(self, main):
        super().__init__(main, "Dashboard", "Overview of this computer and your SnapCast drive.")
        self.btn_scan = self.header.add_action(button("Rescan", icon_name="refresh"))
        self.btn_upd = self.header.add_action(button("Check for updates", icon_name="updates"))
        self.btn_scan.clicked.connect(main.state.rescan)
        self.btn_upd.clicked.connect(self._check_updates)

        grid = QGridLayout()
        grid.setSpacing(14)
        self.c_drive = StatCard("usb", "USB storage")
        self.c_os = StatCard("system", "Operating system")
        self.c_installed = StatCard("installed", "Installed applications")
        self.c_library = StatCard("library", "USB software")
        self.c_updates = StatCard("updates", "Pending updates")
        self.c_backups = StatCard("backup", "Backups")
        cards = [self.c_drive, self.c_os, self.c_installed, self.c_library, self.c_updates, self.c_backups]
        for i, c in enumerate(cards):
            grid.addWidget(c, i // 3, i % 3)
        self.root.addLayout(grid)
        self.c_installed.clicked.connect(lambda: main.go("installed"))
        self.c_library.clicked.connect(lambda: main.go("library"))
        self.c_updates.clicked.connect(lambda: main.go("updates"))
        self.c_backups.clicked.connect(lambda: main.go("backup"))
        self.c_os.clicked.connect(lambda: main.go("system"))
        self.c_drive.clicked.connect(lambda: main.go("system"))

        quick = Card()
        quick.lay.addWidget(label("Quick actions", role="section"))
        b1 = button("Install applications", kind="primary", icon_name="install")
        b2 = button("Uninstall applications", icon_name="uninstall")
        b3 = button("Create a backup", icon_name="backup")
        b4 = button("Restore a backup", icon_name="restore")
        b5 = button("Browse software catalog", icon_name="downloads")
        b1.clicked.connect(lambda: main.go("install"))
        b2.clicked.connect(lambda: main.go("uninstall"))
        b3.clicked.connect(lambda: main.go("backup"))
        b4.clicked.connect(lambda: (main.go("backup"), main.pages["backup"].tabs.setCurrentIndex(1)))
        b5.clicked.connect(lambda: main.go("downloads"))
        quick.lay.addLayout(hbox(b1, b2, b3, b4, b5, None))
        self.root.addWidget(quick)

        act = Card()
        act.lay.addLayout(hbox(label("Recent activity", role="section"), None,
                               self._link("View all", lambda: main.go("activity"))))
        self.activity = QListWidget()
        self.activity.setMinimumHeight(160)
        act.lay.addWidget(self.activity)
        self.root.addWidget(act, 1)

        st = main.state
        st.scan_started.connect(lambda: self.c_installed.set("…", "Scanning…"))
        st.scan_finished.connect(lambda _: self.refresh())
        st.updates_changed.connect(lambda _: self.refresh())
        st.library_changed.connect(self.refresh)
        st.backups_changed.connect(self.refresh)
        st.activity_changed.connect(self.refresh_activity)
        self.refresh()

    def _link(self, text, cb):
        b = button(text, kind="ghost")
        b.clicked.connect(cb)
        return b

    def _offer_autostart(self, removable: bool | None) -> None:
        """On a flash drive, point to USB Auto-start until it is on for this computer."""
        if removable is not True or self.banner.isVisible():
            return
        from pathlib import Path

        from ...detection.usb import find_launcher
        from ...notifications import integration
        from ...notifications.authorization import AuthorizationStore

        argv = find_launcher(self.ctx.layout.home)
        status = AuthorizationStore().status(self.ctx.layout.drive_id, Path(argv[-1]) if argv else None)
        if argv and not (status == "trusted-auto" and integration.is_installed()):
            self.banner.show_message("Want SnapCast to open by itself whenever this flash drive is plugged into this "
                                     "computer?", "info", "Set up USB Auto-start", lambda: self.main.go("autostart"))

    def _check_updates(self) -> None:
        self.c_updates.set("…", "Checking package sources…")
        self.main.state.check_updates(on_error=lambda m, d: self.banner.show_message(m, "danger"))

    def on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        ctx = self.ctx
        s = ctx.system
        try:
            d = ctx.drive_info()
            used = d.total_bytes - d.free_bytes
            pct = int(100 * used / d.total_bytes) if d.total_bytes else 0
            rem = {True: "Removable drive", False: "Fixed disk", None: "Drive type unknown"}[d.removable]
            self._offer_autostart(d.removable)
            self.c_drive.set(human_bytes(d.free_bytes), f"free of {human_bytes(d.total_bytes)} · {d.mount_point}\n"
                             f"{d.filesystem} · {rem}", badge=f"{pct}% used",
                             tone="warning" if pct > 90 else None)
        except Exception as e:  # noqa: BLE001
            self.c_drive.set("?", str(e))
        self.c_os.set(s.os_name.replace("Microsoft ", ""), f"{s.os_version} · {s.arch.value}"
                      f"\n{'Administrator' if s.is_admin else 'Standard user'} · "
                      f"{'online' if s.network_online else 'offline'}")
        scan = ctx.scanner.last
        if scan:
            apps = scan.applications
            self.c_installed.set(str(len(apps)), f"{len(scan.apps)} packages in total · {len(ctx.sources)} sources"
                                 + (f"\n{len(scan.errors)} source(s) reported errors" if scan.errors else ""))
        elif not self.main.state.scanning:
            self.c_installed.set("—", "Not scanned yet")
        lib = ctx.library.items_for_host()
        compatible = [i for i in lib if ctx.library.compatibility(i)[0]]
        all_items = ctx.db.library_items()
        self.c_library.set(str(len(compatible)), f"compatible installers on the drive ({len(all_items)} total)\n"
                           f"{len(ctx.catalog.apps(s.os_family))} catalog apps for this OS")
        ups = ctx.updater.cached
        if ups is None:
            self.c_updates.set("—", "Not checked yet. Click to open Updates.")
        else:
            self.c_updates.set(str(len(ups)), "updates available" if ups else "Everything is up to date",
                               tone="warning" if ups else "success")
        bks = ctx.db.backups()
        total = sum(b["size"] for b in bks)
        try:
            free = ctx.drive_info().free_bytes
        except Exception:  # noqa: BLE001
            free = 0
        self.c_backups.set(str(len(bks)), f"{human_bytes(total)} used · {human_bytes(free)} available for backups")
        self.refresh_activity()

    def refresh_activity(self) -> None:
        p = pal()
        self.activity.clear()
        for r in self.ctx.db.recent_activity(12):
            ok = r["status"] in ("ok", "started", "cleaned")
            ic = icons.icon("check" if ok else "alert", p.success if ok else (p.warning if r["status"] == "partial"
                                                                               else p.danger), 16)
            first = (r["detail"] or "").splitlines()[0][:120] if r["detail"] else ""
            it = QListWidgetItem(ic, f"{_ago(r['ts'])}   {r['action']}: {r['target']}   — {r['status']}"
                                     + (f" · {first}" if first else ""))
            it.setToolTip(r["detail"])
            self.activity.addItem(it)
