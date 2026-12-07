"""Freedesktop ``.desktop`` entry parsing."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class DesktopEntry:
    path: str
    name: str
    exec: str = ""
    icon: str = ""
    comment: str = ""
    categories: list[str] | None = None
    no_display: bool = False
    hidden: bool = False
    entry_type: str = "Application"
    terminal: bool = False


def parse_desktop_entry(text: str, path: str = "") -> DesktopEntry | None:
    in_main = False
    vals: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            in_main = line == "[Desktop Entry]"
            continue
        if in_main and "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            if k not in vals:  # unlocalised keys come first in practice; keep first
                vals[k] = v.strip()
    if not vals.get("Name"):
        return None
    return DesktopEntry(
        path=path,
        name=vals["Name"],
        exec=vals.get("Exec", ""),
        icon=vals.get("Icon", ""),
        comment=vals.get("Comment", ""),
        categories=[c for c in vals.get("Categories", "").split(";") if c],
        no_display=vals.get("NoDisplay", "").lower() == "true",
        hidden=vals.get("Hidden", "").lower() == "true",
        entry_type=vals.get("Type", "Application"),
        terminal=vals.get("Terminal", "").lower() == "true",
    )


def application_dirs() -> list[Path]:
    data_home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    data_dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    dirs = [Path(data_home) / "applications"] + [Path(d) / "applications" for d in data_dirs if d]
    seen: list[Path] = []
    for d in dirs:
        if d not in seen:
            seen.append(d)
    return seen


def load_entries(dirs: list[Path] | None = None) -> list[DesktopEntry]:
    out: list[DesktopEntry] = []
    for d in dirs or application_dirs():
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.desktop")):
            try:
                e = parse_desktop_entry(f.read_text(encoding="utf-8", errors="replace"), str(f))
            except OSError:
                continue
            if e and e.entry_type == "Application" and not e.hidden:
                out.append(e)
    return out


SYSTEM_DESKTOP_DIRS = ("/usr/share/applications", "/usr/local/share/applications")


def system_desktop_files() -> list[str]:
    files: list[str] = []
    for d in SYSTEM_DESKTOP_DIRS:
        p = Path(d)
        if p.is_dir():
            files.extend(str(f) for f in sorted(p.glob("*.desktop")))
    return files


def write_desktop_entry(path: Path, name: str, exec_path: str, icon: str = "", comment: str = "") -> None:
    def esc(s: str) -> str:
        return s.replace("\n", " ").replace("\r", " ")

    # Exec quoting per the Desktop Entry spec: double-quote, escape \ " ` $
    q = '"' + "".join("\\" + c if c in '\\"`$' else c for c in exec_path) + '"'
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={esc(name)}\n"
        f"Exec={q} %U\n"
        + (f"Icon={esc(icon)}\n" if icon else "")
        + (f"Comment={esc(comment)}\n" if comment else "")
        + "Terminal=false\n"
        "X-SnapCast-Managed=true\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
