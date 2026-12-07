#!/usr/bin/env python3
"""Assemble the portable USB distribution of SnapCast USB Manager.

Result (default ``dist/SnapCast-USB/``)::

    SnapCast-USB/
      README.txt                   how to start SnapCast on Windows and Linux
      SnapCast/
        .snapcast                  marker; the drive's own id is assigned on first run
        SnapCast.cmd               Windows launcher  (starts Core/windows/SnapCast.exe)
        SnapCast.sh                Linux launcher    (starts Core/linux/SnapCast)
        SnapCast.py                source launcher   (system Python 3 + PySide6)
        Core/windows/              PyInstaller bundle built on Windows   (--bundle windows=...)
        Core/linux/                PyInstaller bundle built on Linux     (--bundle linux=...)
        Engine/snapcast/           Python source of the application     (always included)
        Software/{Windows,Linux}/<category>/, Installers/, Backups/, Configurations/,
        Database/, Logs/, Cache/, Settings/, Manifests/catalog.json, ...

Copy the *contents* of ``SnapCast-USB`` to the root of a USB drive.

Each PyInstaller bundle has to be built on its own operating system
(PyInstaller does not cross-compile); run this script once per platform with the
bundles you have, or copy one platform's ``Core/<os>`` folder into an existing
distribution later. A ``SHA256SUMS.txt`` covering every program file is written so
the copy on the drive can be checked.

Usage::

    python packaging/make_portable.py [--out dist/SnapCast-USB]
        [--bundle linux=dist/SnapCast] [--bundle windows=path/to/SnapCast] [--zip]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from snapcast import __version__  # noqa: E402
from snapcast.core.paths import DATA_DIRS, LIBRARY_CATEGORIES, MARKER_NAME  # noqa: E402

README = """SnapCast USB Manager {version}
===============================

Starting SnapCast
-----------------
Windows 10/11 : open the SnapCast folder and double-click SnapCast.cmd
                (or Core\\windows\\SnapCast.exe).
Linux         : open a terminal in the SnapCast folder and run:  sh SnapCast.sh
                (USB drives formatted FAT32/exFAT are usually mounted "noexec",
                which is why the launcher is started through "sh".)

SnapCast never starts by itself when the drive is plugged in: modern Windows and
Linux block programs from running automatically from removable media, and SnapCast
does not try to get around that. If you want a notification (and, optionally, an
automatic start that you authorize per drive), open Settings > "USB helper" inside
SnapCast and install the small helper for your user account. You can remove it
again from the same place.

Program files can be checked against SHA256SUMS.txt, e.g.
  Linux:   cd SnapCast && sha256sum -c ../SHA256SUMS.txt --quiet
  Windows: Get-FileHash -Algorithm SHA256 <file>

Documentation: docs/ in the source distribution, or the README shipped with it.
"""


def _ignore(_dir: str, names: list[str]) -> set[str]:
    return {n for n in names if n in ("__pycache__",) or n.endswith((".pyc", ".pyo"))}


def _make_writable(func, path, _exc):
    os.chmod(path, stat.S_IWRITE)
    func(path)


def build(out: Path, bundles: dict[str, Path], make_zip: bool) -> Path:
    if out.exists():
        shutil.rmtree(out, onerror=_make_writable)
    home = out / "SnapCast"
    home.mkdir(parents=True)

    for d in DATA_DIRS:
        (home / d).mkdir(exist_ok=True)
    for osdir in ("Windows", "Linux"):
        for cat in LIBRARY_CATEGORIES:
            (home / "Software" / osdir / cat).mkdir(parents=True, exist_ok=True)

    # Template marker: no drive_id, so each drive receives its own on first run.
    (home / MARKER_NAME).write_text(json.dumps({
        "product": "SnapCast USB Manager",
        "layout_version": 1,
        "distribution_version": __version__,
    }, indent=2), encoding="utf-8")

    shutil.copytree(SRC / "snapcast", home / "Engine" / "snapcast", ignore=_ignore)
    shutil.copy2(ROOT / "SnapCast.py", home / "SnapCast.py")
    shutil.copy2(SRC / "snapcast" / "catalog" / "default_catalog.json", home / "Manifests" / "catalog.json")
    for name in ("SnapCast.cmd", "SnapCast.sh"):
        shutil.copy2(ROOT / "packaging" / "launchers" / name, home / name)
    # The .cmd must have CRLF line endings for cmd.exe.
    cmd = home / "SnapCast.cmd"
    cmd.write_bytes(cmd.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    (home / "SnapCast.sh").chmod(0o755)

    for os_name, src in bundles.items():
        exe = src / ("SnapCast.exe" if os_name == "windows" else "SnapCast")
        if not exe.is_file():
            raise SystemExit(f"{src} does not look like a PyInstaller SnapCast bundle (missing {exe.name})")
        shutil.copytree(src, home / "Core" / os_name, symlinks=False)

    for name in ("README.md", "LICENSE"):
        if (ROOT / name).is_file():
            shutil.copy2(ROOT / name, out / name)
    (out / "README.txt").write_text(README.format(version=__version__), encoding="utf-8")

    # Checksums of every program file (not of the data folders, which change).
    launchers = {"SnapCast.py", "SnapCast.cmd", "SnapCast.sh"}
    lines = []
    for p in sorted(home.rglob("*")):
        rel = p.relative_to(home)
        if p.is_file() and (rel.parts[0] in ("Core", "Engine") or rel.as_posix() in launchers):
            lines.append(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {rel.as_posix()}")
    (out / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    if make_zip:
        archive = shutil.make_archive(str(out.parent / f"SnapCast-USB-{__version__}"), "zip", out)
        print(f"archive: {archive}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=ROOT / "dist" / "SnapCast-USB")
    ap.add_argument("--bundle", action="append", default=[], metavar="OS=PATH",
                    help="PyInstaller one-folder bundle to include: linux=PATH or windows=PATH")
    ap.add_argument("--zip", action="store_true", help="also write dist/SnapCast-USB-<version>.zip")
    args = ap.parse_args(argv)
    bundles: dict[str, Path] = {}
    for b in args.bundle:
        os_name, _, path = b.partition("=")
        if os_name not in ("linux", "windows") or not path:
            ap.error(f"--bundle expects linux=PATH or windows=PATH, got {b!r}")
        bundles[os_name] = Path(path).resolve()
    out = build(args.out.resolve(), bundles, args.zip)
    print(f"portable distribution: {out}")
    print("platform bundles: " + (", ".join(sorted(bundles)) or "none (source launcher only)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
