# Architecture

```
            ┌───────────────────────────── ui/ (PySide6) ─────────────────────────────┐
            │ main_window · pages/* · dialogs (Review → Operation) · workers (QThreadPool)│
            └───────────────┬─────────────────────────────────────────────────────────┘
                            │  same API as the CLI (__main__.py)
                   ┌────────▼────────┐
                   │ core/context.py │  AppContext: wires everything for one drive
                   └────────┬────────┘
   ┌──────────┬────────────┼────────────┬──────────────┬─────────────┬────────────┐
scanner/   installer/   uninstaller/   updater/      backup/      catalog/
   │          │            │             │              │         (catalog, library,
   │          │            │             │              │          downloads)
   └──────────┴────────────┴─────┬───────┴──────────────┴─────────────┘
                                 │ PackageSource interface (platforms/base.py)
            ┌────────────────────┼──────────────────────────────┐
     platforms/windows/     platforms/linux/            platforms/portable.py
     registry · winget ·    apt · dnf · flatpak ·       (apps deployed by SnapCast)
     appx · cmdline         snap · appimage · desktop
                                 │
               security/ (runner, validation, privileges, integrity)
               database/ (SQLite)   detection/ (system, USB)   notifications/ (helper)
```

## Modules

| Package | Responsibility |
|---|---|
| `core/` | Data models (`InstalledApp`, `OperationPreview`, `CommandSpec`, …), errors with user-facing messages, the drive layout and path-safety helpers (`paths.py`), settings, logging, version comparison, `AppContext`. |
| `detection/` | Host detection (OS, version, arch, CPU, RAM, storage, package managers, admin rights, network) and USB drive detection (mount points, removable flag, SnapCast drives). |
| `platforms/` | One `PackageSource` per inventory or package manager. A source **describes** operations (`preview_install`, `preview_uninstall`, `preview_update`, `download_commands`) and never executes them itself. |
| `scanner/` | Runs every available source in parallel, merges duplicates (winget ↔ registry), annotates catalog matches and categories, and reports per-source failures without losing the other results. |
| `installer/` | Plans installs from the library, the catalog or a file. It stages library files to the host, verifies checksums and signatures, runs the reviewed commands, then verifies the result. Format handlers: EXE, MSI, MSIX/Appx, winget, ZIP portable, DEB, RPM, Flatpak bundle/ref, Snap, AppImage, tar portable. `extract.py` does archive extraction that is safe against zip-slip and symlinks. |
| `uninstaller/` | Plans removal with the source's supported mechanism, executes it and verifies it. |
| `updater/` | Collects updates from sources and the library, plans them (library updates reuse the installer) and keeps the update history. |
| `backup/` | Component-based backups with a manifest and SHA-256 per file, atomic creation, verification, restore checks (OS family, integrity, presence), restore with a safety copy, and detection of sensitive files. |
| `catalog/` | The curated catalog (validated JSON on the drive), the USB software library (scan, add, sidecar metadata, compatibility, free-space guard) and the download service. |
| `database/` | SQLite on the drive: catalog, library items, activity log, update history, backups, deployments. Journal mode `DELETE` with `synchronous=FULL`, because WAL files don't suit removable media. |
| `security/` | The command runner, identifier validation, elevation, and checksum and signature checks. See [security.md](security.md). |
| `notifications/` | The optional per-user USB helper: drive watcher, drive authorization store, tray/notification UI and autostart integration. |
| `remote/` | Remote support: a local agent on `127.0.0.1` (`agent.py`) that the SnapCast website pairs with, mouse/keyboard injection (`injector.py`: Windows `SendInput`, Linux X11 XTest; Wayland refused), the physical-key table (`keymap.py`) and the read/write services (`services.py`). |
| `ui/` | Main window, 12 pages, theme (generated QSS, dark and light), icons (inline SVG), table models with filter proxies, background workers. |

## The operation pipeline

Every change to the computer follows the same path. Each step is a separate
function, so the GUI, the CLI and the tests all exercise the same code:

```
source.preview_*()  →  OperationPreview      (commands as argv lists + in-process actions,
                                              packages to add/remove, needs_admin, warnings,
                                              integrity, blocked_reason)
engine.plan()       →  *Plan                  (preview + staging/verification details)
ReviewDialog        →  explicit confirmation  (blocked items are skipped; destructive ones need
                                              an acknowledgement)
engine.execute()    →  platforms.base.execute_preview() → security.runner.run()
                    →  verification          (source.find_installed(), file checks)
                    →  database activity log / update history
```

`OperationPreview.blocked_reason` is how an engine says *no*: incompatible OS or
architecture, a missing package manager, an integrity failure, the drive missing,
or no supported uninstaller. The UI shows the reason and doesn't offer to run it.

## Portability

- The drive's `SnapCast/` folder is found from its `.snapcast` marker, searching upwards
  from the executable or launcher (`core.paths.discover_home`). `--home` and
  `SNAPCAST_HOME` override this.
- Every path stored in the database is relative to that folder, and is resolved
  through `safe_join` (which refuses traversal and symlink escapes) when it's used.
- The marker carries a random `drive_id` (assigned on first run). It identifies the
  drive for the helper and for backups, whatever its drive letter or mount point.
- While the GUI runs, it checks every 2 s that the drive is still present. If the
  drive is gone it disables the window, and engines check `require_drive()` before
  writing.
- No bytecode caches are written to the drive (`sys.dont_write_bytecode`).

## Threading

All slow work (scans, previews that query package managers, installs, downloads,
backups) runs on `QThreadPool` workers (`ui/workers.py`) and reports back through
Qt signals. Each worker has a `CancelToken`. Cancelling kills the running child
process tree and stops at the next checkpoint. The SQLite connection is shared
behind a re-entrant lock.

## Extending

- **A new package manager:** subclass `PackageSource`, add an identifier pattern to
  `security/validation.py`, and register it in `platforms/__init__.py:build_sources`.
- **New catalog applications:** edit `Manifests/catalog.json` on the drive (validated
  on load), or `src/snapcast/catalog/default_catalog.json` for the built-in default.
