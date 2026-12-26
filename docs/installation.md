# Installation and first run

SnapCast is not installed on a computer: it lives on the USB drive. "Installation"
means putting the portable distribution on a drive.

## 1. Prepare the drive

- **File system:** exFAT is recommended (Windows and Linux can both read and
  write it, and it has no 4 GB file limit). FAT32 also works, but installers
  larger than 4 GB can't be stored on it. NTFS works, but some Linux systems mount
  it read-only. ext4 is Linux-only.
- **Free space:** the program takes about 170 MB per platform bundle. By default,
  SnapCast refuses to fill the drive beyond the last 200 MB (Settings →
  *Backups and storage*).

## 2. Copy the distribution

Download `SnapCast-USB-portable.zip` from the
[latest release](https://github.com/Aminabdilahi/somali-media-platform/releases/latest)
(or build `SnapCast-USB-<version>.zip`, see [building.md](building.md)) and
extract its contents to the root of the drive:

```
<drive>/
  README.txt
  SHA256SUMS.txt
  SnapCast/
    .snapcast            identity marker (the drive gets its own id on first run)
    SnapCast.cmd         Windows launcher
    SnapCast.sh          Linux launcher
    SnapCast.py          source launcher (needs Python 3 + PySide6 on the computer)
    Core/windows/        Windows program bundle
    Core/linux/          Linux program bundle
    Engine/              application source
    Software/  Installers/  Backups/  Configurations/  Database/  Logs/
    Cache/  Settings/  Manifests/
```

You can check the copy against the published checksums. On Linux:

```bash
cd /media/$USER/<drive>/SnapCast && sha256sum -c ../SHA256SUMS.txt --quiet
```

## 3. Start SnapCast

### Windows 10/11

Double-click `SnapCast\SnapCast.cmd`. SmartScreen may warn about an unsigned
executable unless your build is Authenticode-signed (see building.md). This is a
Windows protection, and SnapCast does not try to suppress it.

Actions that need administrator rights (machine-wide installs, MSI, removing
software installed for all users) show a UAC prompt when you confirm them.
SnapCast itself runs without elevation.

### Linux (Ubuntu, Debian, Mint, Fedora)

```bash
cd /media/$USER/<drive>/SnapCast
```

```bash
sh SnapCast.sh
```

USB drives formatted FAT32/exFAT/NTFS are usually mounted with `noexec`, so
programs on them can't be started directly. That's why the launcher is started
with `sh`. If the drive is mounted `noexec`, the launcher explains your options:
remount the drive with exec permission, copy `Core/linux` to the computer and run
it with `SNAPCAST_HOME` pointing at the drive, or fall back to the source version
if Python 3 and PySide6 are installed.

Privileged operations (apt, dnf, system-wide Flatpak, snap) ask for your
password through **pkexec** (polkit) when you confirm them. If pkexec is missing
or no polkit agent is running, SnapCast says so. It never asks for or stores
your password.

System libraries the Qt bundle expects (present on all desktop installations):
`libEGL`, `libGL`, `libxkbcommon`, `libfontconfig`, `libdbus-1`. On a minimal
system, for example Ubuntu/Debian:

```bash
sudo apt install libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3
```

### Source version (any supported OS)

```bash
python3 -m pip install --user PySide6-Essentials
```

```bash
python3 SnapCast.py --home /path/to/drive/SnapCast
```

## 4. Optional: open SnapCast automatically when the drive is plugged in

Modern Windows and Linux do **not** run programs from removable media
automatically (`autorun.inf` is ignored for USB drives), and SnapCast does not try
to get around that. Instead, open SnapCast once from the drive, go to
**USB Auto-start** (second item in the menu; the Dashboard also offers it when it
runs from a flash drive) and press **Turn on automatic start**. After you confirm,
SnapCast:

1. copies a small helper to this computer, **per user**, with no administrator
   rights needed (Windows: `%LOCALAPPDATA%\SnapCastHelper` plus a `SnapCastHelper`
   value under `HKCU\…\Run`; Linux: `~/.local/share/snapcasthelper` plus
   `~/.config/autostart/snapcast-helper.desktop`),
2. starts the helper now, and from then on whenever you sign in (it shows a
   SnapCast icon near the clock; only one copy ever runs),
3. remembers this drive as trusted, with automatic start.

From then on, plugging in that drive opens SnapCast by itself. The helper only
does that for drives you turned this on for, and only while the drive's program
files still match what you allowed. If they changed, it asks you again. Other
SnapCast drives only get a notification you can click.

Do this once on each computer. **USB Auto-start → Turn off for this drive** stops
it for the drive; **Remove helper from this computer** removes the helper
(quit it first from its icon near the clock). The older controls in
**Settings → Computer integration (optional)** still work.

## Uninstalling

Delete the `SnapCast` folder from the drive. If you installed the USB helper,
remove it first from Settings (or delete `%LOCALAPPDATA%\SnapCastHelper` and the
`SnapCastHelper` value under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`
on Windows; `~/.local/share/snapcasthelper` and
`~/.config/autostart/snapcast-helper.desktop` on Linux).
