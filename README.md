# SnapCast USB Manager

A portable application manager for **Windows 10/11** and **Linux** (Ubuntu, Debian,
Linux Mint, Fedora) that runs from a USB drive. On whichever computer the drive is
plugged into, it shows that computer's system, lists its installed applications,
installs software from the drive's own software library or from official package
repositories, uninstalls and updates applications, and backs up applications and
their settings to the drive.

It is built with Python 3, PySide6 (Qt 6) and SQLite. Everything it knows about the
drive is stored on the drive, using paths relative to the drive. A different drive
letter or mount point doesn't matter.

## What it does

| Area | What actually happens |
|---|---|
| **System information** | OS name/version/architecture, CPU, RAM, storage, package managers, administrator rights, network, plus details of the USB drive. |
| **Installed applications** | Windows: registry uninstall entries (HKLM/HKCU, 32/64-bit), winget, Microsoft Store (Appx) packages. Linux: APT/dpkg, DNF/RPM, Flatpak, Snap, AppImages, desktop entries, portable apps deployed by SnapCast. Search, filter, sort and categories are included. |
| **Software library** | `SnapCast/Software/<Windows\|Linux>/<Category>/` on the drive. Files are indexed in SQLite with format, architecture, OS compatibility, size and a SHA-256 checksum (from the publisher if available, otherwise recorded when the file was added). |
| **Install** | EXE, MSI, MSIX/Appx, winget, portable ZIPs (Windows). DEB, RPM, Flatpak (including offline bundles), Snap, AppImage, portable archives (Linux). Every install is reviewed first. Checksums and signatures are verified on a staged copy before anything runs. |
| **Uninstall** | Only through the application's supported mechanism: its registered uninstaller, `msiexec /x`, winget, Appx removal, apt/dnf/flatpak/snap. You see what will be removed (dependencies included) before confirming, and the result is verified afterwards. |
| **Updates** | Package-manager upgrades (apt, dnf, flatpak, snap, winget), plus newer versions of installed applications found in the drive's library. All updates are recorded in an update history. |
| **Backup & restore** | Clearly separates *reinstallable references*, *offline package copies*, *original installers*, *configuration files* and *complete portable applications*. SnapCast never claims that copying an installed program's folder recreates the installation. Backups carry a manifest with per-file SHA-256 and are verified before restoring. Credentials are excluded by default. |
| **Downloads** | Only from package managers (`winget download`, `apt-get download`, `dnf download`, `snap download`) or from HTTPS URLs declared in the catalog, with the expected SHA-256 enforced. License and integrity information is shown before downloading. |
| **Remote support** | Works with the free SnapCast website (<https://aminabdilahi.github.io/somali-media-platform/>): a helper you invite sees your screen and, once you allow it in SnapCast, can use your mouse and keyboard (Windows; Linux on X11) and manage apps. Install, remove, update and backup still open SnapCast's review dialog on your screen. A red bar with **Stop remote control** stays visible. Local-only, paired with a one-time code. See [docs/user-guide.md](docs/user-guide.md#remote-support). |
| **USB Auto-start** | One button (**USB Auto-start → Turn on automatic start**) makes SnapCast open by itself whenever that flash drive is plugged into this computer: it installs a per-user helper (no administrator rights; UDisks2 on Linux, device notifications on Windows) and trusts the drive. It opens SnapCast only for drives you trusted, and only while the drive's program files are unchanged; other drives get a notification. Download the flash-drive package: [SnapCast-USB-portable.zip](https://github.com/Aminabdilahi/somali-media-platform/releases/latest/download/SnapCast-USB-portable.zip). SnapCast **does not use `autorun.inf`** and does not get around any OS restriction on removable media. |

## Quick start

From a portable distribution copied to a USB drive:

- **Windows:** open `SnapCast` on the drive and double-click `SnapCast.cmd` (or `Core\windows\SnapCast.exe`).
- **Linux:** in a terminal in the drive's `SnapCast` folder, run `sh SnapCast.sh`.

From source (any OS, Python 3.10+):

```bash
python3 -m pip install -r requirements.txt
```

```bash
python3 SnapCast.py
```

Run from a checkout, SnapCast uses `.devroot/SnapCast/` as its "drive". Pass
`--home /path/to/SnapCast` or set `SNAPCAST_HOME` to use a real drive.

Command-line interface (the same engines, no GUI):

```bash
python3 SnapCast.py cli info
```

```bash
python3 SnapCast.py cli install vlc --via flatpak
```

Run `python3 SnapCast.py cli --help` for all commands: `info`, `scan`, `library`,
`catalog`, `updates`, `backups`, `verify-backup`, `install` and `uninstall`.

## Documentation

- [Installation & first run](docs/installation.md)
- [User guide](docs/user-guide.md)
- [Building the executables and the portable distribution](docs/building.md)
- [Architecture](docs/architecture.md)
- [Security model](docs/security.md)
- [Testing & test matrix](docs/testing.md)

## Repository layout

```
SnapCast.py              launcher (source mode)
src/snapcast/            application package (see docs/architecture.md)
tests/                   pytest suite (engines, parsers, security, offscreen GUI)
packaging/               PyInstaller spec, build scripts, launchers, portable-distribution assembler
docs/                    documentation
```
