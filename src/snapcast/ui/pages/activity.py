from __future__ import annotations

import csv
from datetime import datetime

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import QAbstractItemView, QComboBox, QFileDialog, QHeaderView, QTableView

from ..models import Column, FilterProxy, ObjectTableModel
from ..widgets import Page, SearchBox, button, hbox, label, pal


def _ts(ts: str) -> str:
    try:
        return datetime.fromisoformat(ts).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return ts


class ActivityPage(Page):
    def __init__(self, main):
        super().__init__(main, "Activity History", "Every operation SnapCast performed, on any computer, recorded on "
                                                   "the drive.")
        b_exp = self.header.add_action(button("Export CSV"))
        b_logs = self.header.add_action(button("Open log folder", icon_name="folder"))
        b_exp.clicked.connect(self.export)
        b_logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.layout.logs))))
        self.search = SearchBox("Search activity…")
        self.status = QComboBox()
        self.status.addItems(["All results", "Succeeded", "Failed / partial"])
        self.count = label("", role="muted")
        self.root.addLayout(hbox(self.search, self.status, None, self.count))
        self.model = ObjectTableModel([
            Column("Time", lambda r: _ts(r["ts"]), sort=lambda r: r["ts"]),
            Column("Action", lambda r: r["action"]),
            Column("Target", lambda r: r["target"]),
            Column("Result", lambda r: r["status"], foreground=lambda r: QColor(
                pal().success if r["status"] in ("ok", "started") else
                (pal().warning if r["status"] in ("partial", "cleaned") else pal().danger))),
            Column("Computer", lambda r: r["host"]),
            Column("Details", lambda r: (r["detail"] or "").splitlines()[0][:200] if r["detail"] else "",
                   tooltip=lambda r: r["detail"][-3000:] if r["detail"] else None),
        ])
        self.proxy = FilterProxy(lambda r: f"{r['action']} {r['target']} {r['status']} {r['detail']} {r['host']}")
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.DescendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        for c, w in enumerate((150, 120, 240, 80, 120)):
            self.table.setColumnWidth(c, w)
        self.root.addWidget(self.table, 1)
        self.search.debounced.connect(lambda: (self.proxy.set_search(self.search.text()), self._count()))
        self.status.currentIndexChanged.connect(self._filters)
        main.state.activity_changed.connect(self.load)
        self.load()

    def on_show(self) -> None:
        self.load()

    def load(self) -> None:
        self.model.set_rows(self.ctx.db.recent_activity(5000))
        self._count()

    def _filters(self) -> None:
        i = self.status.currentIndex()
        self.proxy.set_predicate("st", None if i == 0 else (
            (lambda r: r["status"] in ("ok", "started")) if i == 1 else (lambda r: r["status"] not in ("ok", "started"))))
        self._count()

    def _count(self) -> None:
        self.count.setText(f"{self.proxy.rowCount()} entries")

    def export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export activity", "snapcast-activity.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["time", "action", "target", "status", "host", "os", "detail"])
            for r in range(self.proxy.rowCount()):
                o = self.proxy.object_at(self.proxy.index(r, 0))
                w.writerow([o["ts"], o["action"], o["target"], o["status"], o["host"], o["os"], o["detail"]])
        self.main.toast(f"Exported to {path}")
