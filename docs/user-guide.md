# User guide

SnapCast's window has twelve pages, listed on the left. Every action that changes
the computer goes through the same two steps:

1. **Review.** A dialog lists exactly what will happen: the commands that will run,
   packages that will be added or removed (dependencies included), whether
   administrator rights are needed, integrity information, and any warnings.
   Operations that can't proceed are shown with the reason and are skipped.
   Destructive operations ask you to tick an acknowledgement.
2. **Run.** The operations run in the background with live output. **Cancel**
   stops the running step safely (the whole process tree is terminated) and skips
   the rest. The result of each operation is verified (for example, "is the
   package really installed now?") and recorded in *Activity History*.

If the USB drive is removed while SnapCast is open, the window is disabled until
the drive comes back. Nothing is written to a missing drive.

## Dashboard
A summary of the computer and the drive: OS, architecture, RAM, free space,
administrator status, network, number of installed applications, pending updates,
library size, recent backups and recent activity. Its buttons open the
corresponding pages or start a scan or update check.

## USB Auto-start
Makes SnapCast open by itself whenever this flash drive is plugged into this
computer. **Turn on automatic start** installs the per-user helper (no
administrator rights), starts it, and trusts this drive. The page shows whether
the helper is installed and running and whether this drive opens automatically.
If the program on the drive changes, it shows **Needs your approval again**. Use
**Turn off for this drive** or **Remove helper from this computer** to undo it.
See [installation.md](installation.md#4-optional-open-snapcast-automatically-when-the-drive-is-plugged-in).

## Installed Applications
Every application SnapCast found on the computer, from all sources (registry,
winget, Store, APT, DNF, Flatpak, Snap, AppImage, desktop entries, SnapCast
portable deployments). Columns: name, version, publisher, source, size, location,
and whether an update or uninstall is available. Search matches every word you
type. You can filter by source and category, and sort by any column. System
packages and libraries are hidden unless *Show system packages* is enabled in
Settings. A source that fails to scan is reported in the status line, and the
others are still shown.

## Software Library
The installers and portable applications stored on the drive under
`SnapCast/Software/<Windows|Linux>/<Category>/`. **Add files…** copies files into
the library. You can enter the publisher's SHA-256 if you have it. If you don't,
SnapCast records the checksum at that moment and from then on detects any
change to the file. Each item shows whether it is compatible with this
computer (OS, architecture, format). Installing from here first copies the file to
a temporary folder on the computer and verifies it there, so the drive being
removed mid-install can't corrupt anything.

A sidecar file `<installer>.snapcast.json` next to an installer can carry metadata:
name, version, publisher, `sha256`, the vendor's documented `silent_args`, license
and homepage.

## Install Applications
Two tabs:
- **From the library:** installs files from the drive, as above.
- **From the catalog:** curated applications (`SnapCast/Manifests/catalog.json`).
  For each one SnapCast offers the methods available on this computer, for example
  winget on Windows, or apt/dnf/Flatpak/Snap on Linux. The version that would be
  installed is looked up live and never guessed.

*Silent installation* is offered only when the installer officially supports it
(winget, MSI, package managers, or vendor-documented switches in the library
metadata), **and** you enabled it in Settings, **and** you tick it for that
installation.

## Uninstall Applications
Select one or more applications and review. The review shows the supported
removal mechanism that will be used, what else will be removed, and the
consequences. Applications without a supported uninstaller are shown as such.
SnapCast never deletes program folders or registry keys directly. After removal,
SnapCast checks that the application is really gone.

## Updates
**Check for updates** queries every package manager and the drive's library. Select
updates and review them as above. Every update is written to the update history
(shown on the same page).

## Backup and Restore
**Create backup** asks which applications to include and which components to save
for each:

| Component | What it is | What restoring does |
|---|---|---|
| Reinstallable package reference | The package id and source (e.g. `flatpak:org.videolan.VLC`) | Reinstalls the current version from that source |
| Offline package copy | The package file (.deb/.rpm/.snap/Flatpak bundle) or a winget download | Installs that exact copy, without network |
| Original installer | The installer from the library | Runs the installer again |
| Configuration files | The application's settings folders (from the catalog) | Copies them back after creating a safety copy of the current ones |
| Complete portable application | A portable app's whole folder | Places the folder back. It's portable, so this is a complete restore |

A backup is written to a temporary folder and only appears once complete. It
contains a manifest with the SHA-256 of every file. **Verify** checks it at any
time, and restore refuses to use a damaged backup. Configuration files are restored
only on the same OS family. A Windows profile can't be meaningfully
restored on Linux, and SnapCast explains this instead of trying. Files that
look like credentials (browser logins/cookies, SSH keys, tokens, `.netrc`, password
databases, files containing `password=` and similar) are excluded unless you turn
that protection off in Settings.

Existing backups are never overwritten. Each backup gets a new folder.

## Downloads
Software to download onto the drive's library, by category. Each entry shows
the license, the official homepage and how the download is obtained:
- through the package manager (`winget download`, `apt-get download`,
  `dnf download`, `snap download`), which verifies the package with the
  manager's own signatures, or
- from an HTTPS URL declared in the catalog with a SHA-256 checksum, which is
  enforced. Redirects to non-HTTPS URLs are refused. On Windows the file must also
  carry a valid Authenticode signature.

Downloads run in a background queue and can be cancelled.

## System Information
Everything SnapCast detected about the computer and the drive. It can be copied as
text, for example for a support request.

## Activity History
Every operation (scan, install, uninstall, update, backup, restore, download,
settings change) with time, result and details. It can be filtered and exported to
CSV. Detailed logs are in `SnapCast/Logs/`.

## Remote Support
Lets someone you trust see your screen and help you through the free SnapCast website
(<https://aminabdilahi.github.io/somali-media-platform/>; the **Open the SnapCast website**
button on this page opens it), with your permission at every step.

1. On the website, press **Bilow wadaagista** (share my screen) and share your **entire
   screen**, then send the invitation link or QR code to the helper.
2. In SnapCast, open **Remote Support** and switch on **Allow remote support**.
   SnapCast shows a 6-digit pairing code.
3. Type that code on the website under **Maamul fog** and press **Ku xir SnapCast**
   (connect SnapCast). The code works once. After five wrong codes a new one is made.
4. When the helper presses **Codso maamul** (request control), SnapCast asks you: **Allow access**
   or **Decline**. Nothing is controlled before you allow it.
5. While control is on, a red bar stays on top of the screen with **Stop remote
   control**. The helper's mouse, keyboard and typed text reach your computer.
6. The helper can also read system information, the installed apps, the catalog and
   available updates. **Installing, removing, updating and backing up** each open the
   normal review dialog on your screen first, titled with who asked. Nothing runs
   unless you confirm it there.

Remote control ends when you press **Stop remote control**, switch remote support
off, stop sharing your screen, close the website, unplug the drive or close
SnapCast. Held keys and mouse buttons are released when it ends.

Limits:
- **Linux with Wayland:** the helper can watch and use the services, but mouse and
  keyboard control needs an X11 session (choose "Ubuntu on Xorg" or similar at login).
- Administrator prompts (UAC on Windows, password dialogs on Linux) and the lock
  screen can't be controlled remotely. The person at the computer answers them.
- With several monitors, the helper controls the main one; share that screen.
- Some networks block direct connections; the website then needs a TURN server.

## Settings
- **Appearance:** dark or light theme.
- **Installation and security:** allow silent installation (off by default);
  verify digital signatures; Flatpak scope (user/system) and remote; accept the
  winget source agreements (off by default. Winget can't be used
  non-interactively until you agree to its terms).
- **Scanning and updates:** scan on start, check updates on start, show system
  packages, network-check host.
- **Backups and storage:** exclude sensitive files; space to keep free on the drive.
- **Logging:** log level.
- **Computer integration (optional):** install/remove the USB helper; trust or revoke
  this drive.
- **Software catalog:** open the folder containing `catalog.json` to add your own entries.

## Command line
`SnapCast.py cli <command>` (or `snapcast-cli` in the bundles) uses the same
engines. Commands that change the computer show the same preview and require typing
`yes` (or `--yes`). Add `--json` for machine-readable output.

## Adding catalog entries
Each entry in `Manifests/catalog.json`:

```json
{
  "id": "vlc",
  "name": "VLC media player",
  "category": "Multimedia",
  "os": ["windows", "linux"],
  "publisher": "VideoLAN",
  "license": "GPL-2.0",
  "homepage": "https://www.videolan.org/vlc/",
  "packages": {"winget": "VideoLAN.VLC", "apt": "vlc", "dnf": "vlc",
               "flatpak": "org.videolan.VLC", "snap": "vlc"},
  "configs": {"windows": ["%APPDATA%/vlc/vlcrc"], "linux": ["~/.config/vlc/vlcrc"]}
}
```

Package ids are validated against each package manager's naming rules. Entries
that fail validation are skipped and reported in the log. Optional `downloads`
entries must use `https://` and may carry a `sha256`.
