# PyInstaller spec for SnapCast USB Manager.
#
# Produces a one-folder bundle ``dist/SnapCast/`` with two executables sharing
# the same runtime:
#   SnapCast[.exe]      - the GUI (windowed, no console on Windows)
#   snapcast-cli[.exe]  - the command-line interface (console)
#
# One-folder (not one-file) is deliberate: one-file builds unpack themselves to
# a temporary directory on every start, which is slow from a USB stick and is
# frequently flagged by antivirus heuristics.
#
# Build with:  pyinstaller --noconfirm --clean packaging/snapcast.spec

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent  # noqa: F821 - SPECPATH is injected by PyInstaller
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from snapcast import __version__  # noqa: E402

IS_WIN = sys.platform.startswith("win")

hidden = collect_submodules("snapcast")
datas = [(str(SRC / "snapcast" / "catalog" / "default_catalog.json"), "snapcast/catalog")]

# Qt modules SnapCast never uses - keeps the bundle (and the USB copy) small.
excludes = [
    "tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQml", "PySide6.QtQuick",
    "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtPdf", "PySide6.QtBluetooth", "PySide6.QtPositioning", "PySide6.QtSql", "PySide6.QtTest",
]

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(SRC)],
    datas=datas,
    hiddenimports=hidden,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821

version_file = None
if IS_WIN:
    version_file = str(ROOT / "build" / "version_info.txt")
    Path(version_file).parent.mkdir(exist_ok=True)
    parts = (__version__.split(".") + ["0", "0", "0"])[:4]
    Path(version_file).write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({','.join(parts)}), prodvers=({','.join(parts)})),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('ProductName', 'SnapCast USB Manager'),
    StringStruct('FileDescription', 'SnapCast USB Manager'),
    StringStruct('FileVersion', '{__version__}'),
    StringStruct('ProductVersion', '{__version__}'),
    StringStruct('OriginalFilename', 'SnapCast.exe')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])])
""", encoding="utf-8")

gui = EXE(  # noqa: F821
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="SnapCast",
    console=False,
    upx=False,                # UPX-packed binaries trigger antivirus false positives
    version=version_file,
)
cli = EXE(  # noqa: F821
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="snapcast-cli",
    console=True,
    upx=False,
    version=version_file,
)
coll = COLLECT(gui, cli, a.binaries, a.datas, strip=not IS_WIN, upx=False, name="SnapCast")  # noqa: F821
