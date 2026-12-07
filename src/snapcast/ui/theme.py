"""Light and dark themes (Qt style sheets generated from a palette)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Palette:
    name: str
    bg: str
    surface: str
    surface2: str
    border: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    accent_text: str
    success: str
    warning: str
    danger: str
    nav_bg: str
    selection: str


DARK = Palette("dark", bg="#0f1218", surface="#161a23", surface2="#1d2330", border="#2a3142", text="#e7eaf0",
               muted="#8d95a8", accent="#4c8dff", accent_hover="#6aa0ff", accent_text="#ffffff",
               success="#2fbf71", warning="#f0a63a", danger="#e5484d", nav_bg="#11151d", selection="#24324d")
LIGHT = Palette("light", bg="#f4f6fa", surface="#ffffff", surface2="#eef1f6", border="#dce1ea", text="#1b2030",
                muted="#5f6779", accent="#2f6bff", accent_hover="#4a7fff", accent_text="#ffffff",
                success="#1e9e5a", warning="#c97d0e", danger="#d03238", nav_bg="#ffffff", selection="#dce7ff")


def palette(name: str) -> Palette:
    return LIGHT if name == "light" else DARK


def _check_image(color: str) -> str:
    """Write a check-mark SVG for checkbox indicators (style sheets need a file URL)."""
    import tempfile
    from pathlib import Path

    d = Path(tempfile.gettempdir()) / "snapcast-ui"
    d.mkdir(exist_ok=True)
    f = d / f"check-{color.lstrip('#')}.svg"
    if not f.exists():
        f.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-7" '
                     f'fill="none" stroke="{color}" stroke-width="2.2" stroke-linecap="round" '
                     'stroke-linejoin="round"/></svg>', encoding="utf-8")
    return f.as_posix()


def apply(app, p: Palette) -> None:
    from PySide6.QtGui import QColor, QPalette

    app.setStyleSheet(stylesheet(p))
    qp = app.palette()
    qp.setColor(QPalette.Link, QColor(p.accent))
    qp.setColor(QPalette.LinkVisited, QColor(p.accent))
    qp.setColor(QPalette.Highlight, QColor(p.accent))
    app.setPalette(qp)


def stylesheet(p: Palette) -> str:
    check = _check_image(p.accent_text)
    return f"""
* {{ font-size: 10pt; }}
QWidget {{ background: {p.bg}; color: {p.text}; }}
QToolTip {{ background: {p.surface2}; color: {p.text}; border: 1px solid {p.border}; padding: 4px; }}
QFrame#sidebar {{ background: {p.nav_bg}; border-right: 1px solid {p.border}; }}
QFrame#sidebar QLabel {{ background: transparent; }}
QLabel#brand {{ font-size: 14pt; font-weight: 700; }}
QLabel#brandSub {{ color: {p.muted}; font-size: 8.5pt; }}
QListWidget#nav {{ background: transparent; border: none; outline: 0; }}
QListWidget#nav::item {{ padding: 9px 12px; margin: 1px 8px; border-radius: 8px; color: {p.muted}; }}
QListWidget#nav::item:hover {{ background: {p.surface2}; color: {p.text}; }}
QListWidget#nav::item:selected {{ background: {p.selection}; color: {p.text}; font-weight: 600; }}
QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-size: 18pt; font-weight: 700; }}
QLabel[role="subtitle"] {{ color: {p.muted}; }}
QLabel[role="section"] {{ font-size: 11.5pt; font-weight: 650; }}
QLabel[role="muted"] {{ color: {p.muted}; }}
QLabel[role="statValue"] {{ font-size: 20pt; font-weight: 700; }}
QLabel[role="statLabel"] {{ color: {p.muted}; font-size: 9pt; text-transform: uppercase; }}
QLabel[role="badge"] {{ border-radius: 9px; padding: 2px 8px; background: {p.surface2}; color: {p.muted};
                        font-size: 8.5pt; font-weight: 600; }}
QLabel[tone="success"] {{ color: {p.success}; }}
QLabel[tone="warning"] {{ color: {p.warning}; }}
QLabel[tone="danger"] {{ color: {p.danger}; }}
QFrame#card {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px; }}
QFrame#card QLabel, QFrame#card QCheckBox {{ background: transparent; }}
QFrame#banner {{ border-radius: 10px; padding: 2px; }}
QFrame#banner[tone="info"] {{ background: {p.selection}; }}
QFrame#banner[tone="success"] {{ background: {_mix(p.success, p.bg)}; }}
QFrame#banner[tone="warning"] {{ background: {_mix(p.warning, p.bg)}; }}
QFrame#banner[tone="danger"] {{ background: {_mix(p.danger, p.bg)}; }}
QFrame#banner QLabel {{ background: transparent; }}
QPushButton {{ background: {p.surface2}; border: 1px solid {p.border}; border-radius: 8px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {p.accent}; }}
QPushButton:disabled {{ color: {p.muted}; background: {p.surface}; border-color: {p.surface2}; }}
QPushButton[kind="primary"] {{ background: {p.accent}; color: {p.accent_text}; border: 1px solid {p.accent};
                               font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {p.accent_hover}; }}
QPushButton[kind="primary"]:disabled {{ background: {p.surface2}; color: {p.muted}; border-color: {p.border}; }}
QPushButton[kind="danger"] {{ background: {p.danger}; color: #ffffff; border: 1px solid {p.danger}; font-weight: 600; }}
QPushButton[kind="danger"]:disabled {{ background: {p.surface2}; color: {p.muted}; border-color: {p.border}; }}
QPushButton[kind="ghost"] {{ background: transparent; border: none; color: {p.accent}; padding: 4px 6px; }}
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit, QTextBrowser {{
    background: {p.surface}; border: 1px solid {p.border}; border-radius: 8px; padding: 6px 8px;
    selection-background-color: {p.accent}; selection-color: {p.accent_text}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {p.accent}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {p.surface}; border: 1px solid {p.border};
                               selection-background-color: {p.selection}; selection-color: {p.text}; }}
QPlainTextEdit#log {{ font-family: "JetBrains Mono", "Cascadia Mono", "DejaVu Sans Mono", monospace; font-size: 9pt; }}
QTableView, QTreeView, QListView, QListWidget {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 10px;
    gridline-color: {p.surface2}; selection-background-color: {p.selection}; selection-color: {p.text};
    alternate-background-color: {p.surface2}; }}
QTableView::item, QTreeView::item {{ padding: 4px; }}
QHeaderView::section {{ background: {p.surface}; color: {p.muted}; border: none; border-bottom: 1px solid {p.border};
                        padding: 7px 6px; font-weight: 600; }}
QTableCornerButton::section {{ background: {p.surface}; border: none; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {p.muted}; padding: 8px 14px; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {p.text}; border-bottom: 2px solid {p.accent}; font-weight: 600; }}
QProgressBar {{ background: {p.surface2}; border: none; border-radius: 6px; height: 10px; text-align: center;
                color: {p.text}; font-size: 8pt; }}
QProgressBar::chunk {{ background: {p.accent}; border-radius: 6px; }}
QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator, QTableView::indicator, QListView::indicator {{ width: 16px; height: 16px;
    border: 1.5px solid {p.muted}; border-radius: 4px; background: {p.surface}; }}
QCheckBox::indicator:hover, QTableView::indicator:hover {{ border-color: {p.accent}; }}
QCheckBox::indicator:checked, QTableView::indicator:checked, QListView::indicator:checked {{
    background: {p.accent}; border-color: {p.accent}; image: url("{check}"); }}
QCheckBox::indicator:disabled {{ background: {p.surface2}; border-color: {p.border}; }}
QCheckBox:disabled {{ color: {p.muted}; }}
QListWidget::item {{ padding: 5px 8px; border-radius: 6px; }}
QGroupBox {{ border: 1px solid {p.border}; border-radius: 10px; margin-top: 14px; padding: 12px; background: {p.surface}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {p.muted}; }}
QScrollArea {{ border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p.border}; border-radius: 4px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p.border}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QStatusBar {{ background: {p.nav_bg}; color: {p.muted}; border-top: 1px solid {p.border}; }}
QSplitter::handle {{ background: {p.border}; }}
QMenu {{ background: {p.surface}; border: 1px solid {p.border}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {p.selection}; }}
"""


def _mix(color: str, bg: str, alpha: float = 0.16) -> str:
    c = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(bg[i:i + 2], 16) for i in (1, 3, 5)]
    m = [round(b[i] + (c[i] - b[i]) * alpha) for i in range(3)]
    return "#" + "".join(f"{v:02x}" for v in m)
