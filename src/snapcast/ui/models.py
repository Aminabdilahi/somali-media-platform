"""Qt item models for tables (sortable, filterable, checkable)."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt

SORT_ROLE = Qt.UserRole + 1
OBJ_ROLE = Qt.UserRole + 2


class Column:
    def __init__(self, title: str, getter: Callable[[Any], Any], sort: Callable[[Any], Any] | None = None,
                 tooltip: Callable[[Any], str] | None = None, align: Qt.AlignmentFlag | None = None,
                 decoration: Callable[[Any], Any] | None = None, foreground: Callable[[Any], Any] | None = None):
        self.title = title
        self.getter = getter
        self.sort = sort
        self.tooltip = tooltip
        self.align = align
        self.decoration = decoration
        self.foreground = foreground


class ObjectTableModel(QAbstractTableModel):
    def __init__(self, columns: list[Column], checkable: bool = False, parent=None):
        super().__init__(parent)
        self.columns = columns
        self.rows: list[Any] = []
        self.checkable = checkable
        self.checked: set[int] = set()
        self.check_enabled: Callable[[Any], bool] = lambda o: True

    def set_rows(self, rows: list[Any]) -> None:
        self.beginResetModel()
        self.rows = list(rows)
        self.checked.clear()
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):  # noqa: N802
        return len(self.columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.columns[section].title
        return None

    def flags(self, index):
        f = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if self.checkable and index.column() == 0 and self.check_enabled(self.rows[index.row()]):
            f |= Qt.ItemIsUserCheckable
        return f

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        obj = self.rows[index.row()]
        col = self.columns[index.column()]
        if role == Qt.DisplayRole:
            v = col.getter(obj)
            return "" if v is None else str(v)
        if role == SORT_ROLE:
            v = col.sort(obj) if col.sort else col.getter(obj)
            return v.lower() if isinstance(v, str) else (v if v is not None else -1)
        if role == OBJ_ROLE:
            return obj
        if role == Qt.ToolTipRole:
            return col.tooltip(obj) if col.tooltip else None
        if role == Qt.TextAlignmentRole and col.align is not None:
            return int(col.align | Qt.AlignVCenter)
        if role == Qt.DecorationRole and col.decoration:
            return col.decoration(obj)
        if role == Qt.ForegroundRole and col.foreground:
            return col.foreground(obj)
        if role == Qt.CheckStateRole and self.checkable and index.column() == 0:
            if not self.check_enabled(obj):
                return None
            return Qt.Checked if index.row() in self.checked else Qt.Unchecked
        return None

    def setData(self, index, value, role=Qt.EditRole):  # noqa: N802
        if role == Qt.CheckStateRole and self.checkable and index.column() == 0:
            checked = value in (Qt.Checked, Qt.Checked.value, 2)
            (self.checked.add if checked else self.checked.discard)(index.row())
            self.dataChanged.emit(index, index, [Qt.CheckStateRole])
            return True
        return False

    def checked_objects(self) -> list[Any]:
        return [self.rows[i] for i in sorted(self.checked)]

    def set_all_checked(self, value: bool, visible_rows: list[int] | None = None) -> None:
        rows = visible_rows if visible_rows is not None else range(len(self.rows))
        for r in rows:
            if self.check_enabled(self.rows[r]):
                (self.checked.add if value else self.checked.discard)(r)
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, 0), [Qt.CheckStateRole])


class FilterProxy(QSortFilterProxyModel):
    """Free-text search across the given text function plus arbitrary predicates."""

    def __init__(self, text_of: Callable[[Any], str], parent=None):
        super().__init__(parent)
        self.text_of = text_of
        self.needle = ""
        self.predicates: dict[str, Callable[[Any], bool]] = {}
        self.setSortRole(SORT_ROLE)
        self.setDynamicSortFilter(True)

    def _refilter(self, change) -> None:
        # Qt >= 6.9 replaces invalidateFilter() with begin/endFilterChange().
        if hasattr(self, "beginFilterChange"):
            self.beginFilterChange()
            change()
            self.endFilterChange()
        else:
            change()
            self.invalidateFilter()

    def set_search(self, text: str) -> None:
        self._refilter(lambda: setattr(self, "needle", text.strip().lower()))

    def set_predicate(self, name: str, fn: Callable[[Any], bool] | None) -> None:
        def change() -> None:
            if fn is None:
                self.predicates.pop(name, None)
            else:
                self.predicates[name] = fn
        self._refilter(change)

    def filterAcceptsRow(self, row, parent):  # noqa: N802
        obj = self.sourceModel().rows[row]
        if self.needle and not all(tok in self.text_of(obj).lower() for tok in self.needle.split()):
            return False
        return all(p(obj) for p in self.predicates.values())

    def visible_source_rows(self) -> list[int]:
        return [self.mapToSource(self.index(r, 0)).row() for r in range(self.rowCount())]

    def object_at(self, proxy_index):
        return self.sourceModel().rows[self.mapToSource(proxy_index).row()]
