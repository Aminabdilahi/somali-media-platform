from __future__ import annotations

import html

from PySide6.QtWidgets import QApplication, QGridLayout, QScrollArea, QWidget

from ...detection.system_info import human_bytes
from ...security.privileges import elevation_description
from ..widgets import Card, Page, button, label
from ..workers import submit


class SystemInfoPage(Page):
    def __init__(self, main):
        super().__init__(main, "System Information", "What SnapCast detected about this computer and the drive.")
        b_ref = self.header.add_action(button("Refresh", icon_name="refresh"))
        b_copy = self.header.add_action(button("Copy report"))
        b_ref.clicked.connect(self.refresh)
        b_copy.clicked.connect(lambda: (QApplication.clipboard().setText(self.report()),
                                        main.toast("System report copied to the clipboard.")))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        self.grid = QGridLayout(inner)
        self.grid.setSpacing(14)
        scroll.setWidget(inner)
        self.root.addWidget(scroll, 1)
        self.cards: dict[str, tuple[Card, object]] = {}
        for i, key in enumerate(("Operating system", "Hardware", "Storage", "Package management",
                                 "Privileges", "Network", "SnapCast drive", "SnapCast")):
            c = Card()
            c.lay.addWidget(label(key, role="section"))
            body = label("", wrap=True, selectable=True)
            c.lay.addWidget(body)
            c.lay.addStretch()
            self.grid.addWidget(c, i // 2, i % 2)
            self.cards[key] = (c, body)
        self.fill()

    def _rows(self, rows) -> str:
        return "<table>" + "".join(
            f"<tr><td style='padding:2px 14px 2px 0;opacity:.7'>{html.escape(k)}</td>"
            f"<td>{html.escape(str(v))}</td></tr>" for k, v in rows) + "</table>"

    def sections(self) -> dict[str, list[tuple[str, str]]]:
        s = self.ctx.system
        d = self.ctx.drive_info()
        from ... import __version__

        return {
            "Operating system": [("Name", s.os_name), ("Version", s.os_version), ("Build / kernel", s.os_build),
                                 ("Distribution ID", s.distro_id or "—"), ("Desktop", s.desktop or "—"),
                                 ("Computer name", s.hostname)],
            "Hardware": [("Architecture", s.arch.value), ("Processor", s.cpu_model), ("Logical cores", s.cpu_cores),
                         ("Memory", human_bytes(s.ram_total_bytes)),
                         ("Available memory", human_bytes(s.ram_available_bytes))],
            "Storage": [("System drive total", human_bytes(s.host_storage_total)),
                        ("System drive free", human_bytes(s.host_storage_free))],
            "Package management": [("Detected", ", ".join(s.package_managers) or "None"),
                                   ("Usable by SnapCast", ", ".join(self.ctx.sources) or "None")],
            "Privileges": [("Administrator", "Yes" if s.is_admin else "No"), ("Elevation", elevation_description())],
            "Network": [("Connectivity", "Online" if s.network_online else "Offline"),
                        ("Check target", f"{self.ctx.settings.network_check_host}:{self.ctx.settings.network_check_port}")],
            "SnapCast drive": [("Home", d.root), ("Mount point / drive", d.mount_point), ("Device", d.device or "—"),
                               ("Label", d.label or "—"), ("File system", d.filesystem or "—"),
                               ("Removable", {True: "Yes", False: "No", None: "Unknown"}[d.removable]),
                               ("Capacity", human_bytes(d.total_bytes)), ("Free", human_bytes(d.free_bytes)),
                               ("Drive ID", d.drive_id)],
            "SnapCast": [("Version", __version__), ("Python", s.python_version),
                         ("Database", str(self.ctx.layout.database_file)),
                         ("Catalog entries", str(len(self.ctx.catalog.apps())))],
        }

    def fill(self) -> None:
        for k, rows in self.sections().items():
            self.cards[k][1].setText(self._rows(rows))

    def refresh(self) -> None:
        submit(lambda t, o, p: self.ctx.refresh_system(), on_done=lambda _: (self.fill(),
                                                                             self.main.toast("System information refreshed.")))

    def report(self) -> str:
        out = []
        for k, rows in self.sections().items():
            out.append(f"[{k}]")
            out += [f"  {a}: {b}" for a, b in rows]
        return "\n".join(out)
