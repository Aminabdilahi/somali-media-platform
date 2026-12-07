"""Reusable UI building blocks."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout,
                               QWidget)

from ..detection.system_info import human_bytes
from . import icons

_theme = {"palette": None}


def set_palette(p) -> None:
    _theme["palette"] = p


def pal():
    return _theme["palette"]


def label(text: str = "", role: str | None = None, tone: str | None = None, wrap: bool = False,
          selectable: bool = False) -> QLabel:
    lbl = QLabel(text)
    if role:
        lbl.setProperty("role", role)
    if tone:
        lbl.setProperty("tone", tone)
    lbl.setWordWrap(wrap)
    if selectable:
        lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lbl


def set_tone(lbl: QWidget, tone: str | None) -> None:
    lbl.setProperty("tone", tone or "")
    lbl.style().unpolish(lbl)
    lbl.style().polish(lbl)


def button(text: str, kind: str | None = None, icon_name: str | None = None, tooltip: str = "") -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if icon_name:
        color = "#ffffff" if kind in ("primary", "danger") else (pal().text if pal() else "#888")
        b.setIcon(icons.icon(icon_name, color, 16))
        b.setIconSize(QSize(16, 16))
    if tooltip:
        b.setToolTip(tooltip)
    b.setCursor(Qt.PointingHandCursor)
    return b


class Card(QFrame):
    def __init__(self, parent=None, margins: int = 16, spacing: int = 10):
        super().__init__(parent)
        self.setObjectName("card")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(margins, margins, margins, margins)
        self.lay.setSpacing(spacing)


class StatCard(Card):
    clicked = Signal()

    def __init__(self, icon_name: str, title: str, parent=None):
        super().__init__(parent, margins=16, spacing=4)
        top = QHBoxLayout()
        self.icon = QLabel()
        self.icon.setPixmap(icons.pixmap(icon_name, pal().accent if pal() else "#4c8dff", 22))
        top.addWidget(self.icon)
        top.addStretch()
        self.badge = label("", role="badge")
        self.badge.hide()
        top.addWidget(self.badge)
        self.lay.addLayout(top)
        self.value = label("—", role="statValue")
        self.title = label(title, role="statLabel")
        self.sub = label("", role="muted", wrap=True)
        self.lay.addWidget(self.value)
        self.lay.addWidget(self.title)
        self.lay.addWidget(self.sub)
        self.setMinimumWidth(190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)

    def set(self, value: str, sub: str = "", badge: str = "", tone: str | None = None) -> None:
        self.value.setText(value)
        self.sub.setText(sub)
        self.badge.setVisible(bool(badge))
        self.badge.setText(badge)
        set_tone(self.value, tone)

    def mouseReleaseEvent(self, e):  # noqa: N802
        self.clicked.emit()
        super().mouseReleaseEvent(e)


class Banner(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("banner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 8, 8)
        self.icon = QLabel()
        self.text = label("", wrap=True)
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.action = button("", kind="ghost")
        self.action.hide()
        close = button("✕", kind="ghost")
        close.setFixedWidth(28)
        close.clicked.connect(self.hide)
        lay.addWidget(self.icon)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.action)
        lay.addWidget(close)
        self.hide()
        self._cb = None
        self.action.clicked.connect(lambda: self._cb and self._cb())

    def show_message(self, text: str, tone: str = "info", action_text: str = "", action=None) -> None:
        p = pal()
        color = {"success": p.success, "warning": p.warning, "danger": p.danger}.get(tone, p.accent) if p else "#888"
        name = {"success": "check", "warning": "alert", "danger": "alert"}.get(tone, "shield")
        self.icon.setPixmap(icons.pixmap(name, color, 18))
        self.setProperty("tone", tone)
        self.style().unpolish(self)
        self.style().polish(self)
        self.text.setText(text)
        self.action.setVisible(bool(action_text))
        self.action.setText(action_text)
        self._cb = action
        self.show()


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str = "", parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(label(title, role="title"))
        self.subtitle = label(subtitle, role="subtitle", wrap=True)
        col.addWidget(self.subtitle)
        lay.addLayout(col, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        lay.addLayout(self.actions)

    def add_action(self, w: QWidget) -> QWidget:
        self.actions.addWidget(w)
        return w


class SearchBox(QLineEdit):
    def __init__(self, placeholder: str = "Search…", parent=None):
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(True)
        if pal():
            self.addAction(icons.icon("search", pal().muted, 16), QLineEdit.LeadingPosition)
        self.setMinimumWidth(240)
        self._t = QTimer(self, singleShot=True, interval=180)
        self.textChanged.connect(lambda: self._t.start())

    @property
    def debounced(self):
        return self._t.timeout


class Page(QWidget):
    """Base class for navigation pages."""

    def __init__(self, main, title: str, subtitle: str = ""):
        super().__init__()
        self.main = main
        self.ctx = main.ctx
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(28, 24, 28, 20)
        self.root.setSpacing(14)
        self.header = PageHeader(title, subtitle)
        self.root.addWidget(self.header)
        self.banner = Banner()
        self.root.addWidget(self.banner)

    def on_show(self) -> None:
        """Called whenever the page becomes visible."""


def hbox(*widgets, spacing: int = 8, stretch_last: bool = False) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    for w in widgets:
        if w is None:
            lay.addStretch()
        elif isinstance(w, QWidget):
            lay.addWidget(w)
        else:
            lay.addLayout(w)
    if stretch_last:
        lay.addStretch()
    return lay


__all__ = ["label", "button", "Card", "StatCard", "Banner", "PageHeader", "SearchBox", "Page", "hbox", "human_bytes",
           "set_tone", "pal"]
