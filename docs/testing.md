# Testing

## Automated tests

```bash
python3 -m pip install -r requirements-dev.txt
```

```bash
python3 -m pytest
```

The suite runs on any OS without changing the machine. Engines are exercised
against an isolated home directory, a temporary "drive" and an in-memory
`FakeSource` package manager (`tests/conftest.py`). The GUI tests use Qt's
`offscreen` platform.

| File | Covers |
|---|---|
| `tests/test_parsers.py` | Output parsers for dpkg/apt, rpm/dnf, flatpak, snap, winget, the registry, Appx, Windows command lines and MSI product codes, desktop entries, os-release, `/proc/mounts`, and library file-name heuristics. These are pure functions, so the Windows parsers are tested on Linux too. |
| `tests/test_security.py` | `safe_join` traversal/symlink escapes, identifier validation (option and shell injection), PowerShell quoting, file-name sanitizing, the runner (no shell, streaming, exit codes, missing programs, timeouts, cancellation that kills the process tree), SHA-256 verification, zip-slip, drive-authorization fingerprinting. |
| `tests/test_engines.py` | Layout and marker, catalog validation, version comparison, library add/scan/remove, install/uninstall/update/backup/restore/download flows (see the scenario table below). |
| `tests/test_remote.py` | The remote-support agent over its real HTTP interface: loopback only and Host-header check, CORS and Private Network Access preflight, pairing code limits, token and origin checks, nothing controlled before the owner approves, input validation, held keys released on stop, write services wait for the owner, services still work without input control, the pairing code is never readable by the website. |
| `tests/test_ui.py` | The main window builds and all 12 pages open; the review dialog blocks when nothing can run and requires the acknowledgement; the operation dialog runs jobs and reports failures. |

### Specification scenarios → tests

| Scenario | Automated test(s) |
|---|---|
| Insufficient USB storage | `test_insufficient_usb_storage`, `test_backup_insufficient_space` |
| USB drive disconnection during an operation | `test_drive_disconnection_aborts_operations` (plus the GUI's 2-second drive monitor, manual test M7) |
| Corrupted / tampered installer | `test_corrupted_installer_is_never_run`, `test_library_rejects_wrong_publisher_checksum` |
| Unsupported installer formats / wrong OS or architecture | `test_unsupported_and_incompatible_formats`, `test_snap_without_assertion_is_blocked` |
| Network interruption during download | `test_network_interruption_is_reported_and_cleaned` |
| Checksum mismatch on download, non-HTTPS URLs | `test_direct_download_checksum_enforced`, `test_direct_download_requires_https` |
| Failed / incomplete uninstallation | `test_uninstall_reports_failure_if_still_installed` |
| A package source failing during a scan | `test_scanner_isolates_failing_source_and_merges` |
| Damaged backup | `test_damaged_backup_is_not_restored` |
| Interrupted backup | `test_interrupted_backup_is_cleaned_up` |
| Restoring a backup on another OS | `test_backup_from_other_os_is_explained` |
| Backup → verify → restore round trip | `test_backup_create_verify_restore` |
| Install, deploy and remove portable apps / AppImages | `test_install_appimage_from_library_and_uninstall`, `test_portable_zip_deploy_and_remove` |
| Updates from package managers and from the library | `test_updates_from_sources_and_library` |
| Permission denied / cancelled elevation | Runner exit-code handling (`test_runner_streams_output_and_check`); real UAC/polkit prompts: manual test M5 |
| Command injection, path traversal | `tests/test_security.py` |

## Manual test plan

Run on each target system with a real USB drive (exFAT unless stated otherwise).
Record results in the matrix below.

| # | Test | Expected result |
|---|---|---|
| M1 | Copy the portable distribution to the drive and start it with the launcher | The window opens and the Dashboard shows the correct OS, version, architecture, RAM, CPU, storage, package managers, admin status and network. `.snapcast` gets a `drive_id`. |
| M2 | Plug the drive into a second computer where it gets a different drive letter or mount point | Library, backups and history are intact. No paths are broken. |
| M3 | Installed Applications: scan, search, filter by source, sort | All sources present on the system are listed. A failing source is reported and the others are still shown. |
| M4 | Install from the catalog through each available package manager (Windows: winget; Linux: apt/dnf, Flatpak, Snap) | The review shows the live version and the dependencies. The install succeeds and is reported as verified. |
| M5 | Repeat M4, but cancel the UAC/polkit prompt | The operation reports that administrator permission was refused. Nothing else changes. |
| M6 | Install from the library: EXE, MSI, MSIX (Windows); DEB, RPM, AppImage, portable tar (Linux) | The checksum is verified on the staged copy, the signature is shown, and the install succeeds. Silent mode is offered only when enabled and supported. |
| M7 | Remove the drive during a long operation (large copy or backup) | The operation fails cleanly with a "drive disconnected" message, the window is disabled until the drive returns, and there are no partial backups or library items. |
| M8 | Modify one byte of a library installer, then install it | Blocked with an integrity error. The installer never runs. |
| M9 | Fill the drive to less than the reserve, then add to the library or back up | Refused with the required and available space shown. |
| M10 | Uninstall: registry/MSI/winget/Store apps (Windows); apt/dnf/flatpak/snap (Linux) | The review lists everything that will be removed. The app is gone afterwards and the result is verified. |
| M11 | Check for updates and apply one | Listed with the current and new version, applied, and written to the update history. |
| M12 | Back up an app with all components, verify, then restore on a clean machine of the same OS | The app is reinstalled from the reference or offline copy, configs are restored, and a safety copy of the replaced configs exists. |
| M13 | Restore a Windows backup on Linux (and the reverse) | Configs are refused with an explanation. Reinstallation is offered where the app exists on that OS. |
| M14 | Download through a package manager and through an HTTPS catalog URL; unplug the network midway | Successful downloads land in the library with their checksums. An interrupted one is reported and leaves no partial file. |
| M15 | Install the USB helper, then plug in the drive (untrusted, trusted, trusted with auto-start, after changing a file in `Engine/`) | Notification only / prompt / automatic start / asked again. Removing the helper removes the autostart entry. |
| M16 | Light and dark theme, 100% and 150–200% display scaling | Everything is readable and nothing is clipped. |
| M17 | FAT32 drive with a file over 4 GB; Linux drive mounted `noexec` | Clear error / the launcher explains the options. |

### Test matrix

| System | Automated suite | M1–M17 | Notes |
|---|---|---|---|
| Windows 10 22H2 (x64) | not run | not run | |
| Windows 11 23H2/24H2 (x64) | not run | not run | |
| Ubuntu 24.04 LTS (x64) | **passed (71 tests)** | partially (see below) | Container, no desktop session, no physical USB drive |
| Debian 12 | not run | not run | |
| Linux Mint 21/22 | not run | not run | |
| Fedora 40/41 | not run | not run | |

### Verified so far (development environment: Ubuntu 24.04 container)

- Full automated suite: 71 passed.
- Real APT/dpkg: a scan listed 842 packages and desktop entries, the update check
  returned live results, `htop` was installed through apt with the review →
  execute → verify flow, and the uninstall preview was correct.
- The PyInstaller Linux bundle was built (`packaging/snapcast.spec`) and the portable
  distribution was assembled with `make_portable.py`. The frozen `snapcast-cli`
  correctly detected the portable home from the marker and assigned a `drive_id`.
  The frozen GUI started through `SnapCast.sh` and completed a package scan.
- Every GUI page was rendered offscreen in both themes and checked visually.

**Not verified here:** anything on Windows at run time (registry, winget,
Appx, UAC, Authenticode, the device-notification watcher, the Windows build),
DNF/Fedora, Flatpak and Snap on a real system, UDisks2 hot-plug events, polkit
prompts, and behaviour with a physical USB drive. These need the manual test
plan above.
