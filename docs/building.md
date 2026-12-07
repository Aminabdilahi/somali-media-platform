# Building the executables and the portable distribution

SnapCast is packaged with **PyInstaller** as a one-folder bundle per OS.
PyInstaller can't cross-compile, so the **Windows build has to be made on
Windows** and the **Linux build on Linux**. The two bundles are then combined
into one portable USB distribution.

| Output | Built by | Contents |
|---|---|---|
| `dist/SnapCast/` (Windows) | `packaging\build_windows.ps1` | `SnapCast.exe` (GUI), `snapcast-cli.exe` (console), `_internal\` runtime |
| `dist/SnapCast/` (Linux) | `packaging/build_linux.sh` | `SnapCast` (GUI), `snapcast-cli`, `_internal/` runtime |
| `dist/SnapCast-USB/` + `.zip` | `packaging/make_portable.py` | The drive layout described in [installation.md](installation.md) |
| All of the above | GitHub Actions (`.github/workflows/build.yml`) | Runs on every push: Windows and Linux bundles plus the combined portable distribution, as downloadable artifacts |

One-folder is deliberate. One-file executables unpack themselves into a
temporary folder on every start, which is slow from USB and often flagged by
antivirus heuristics. UPX compression is disabled for the same reason.

## Requirements

- Python 3.10 or newer (from python.org on Windows; the distribution's
  `python3` and `python3-venv` on Linux)
- Internet access to install `requirements-dev.txt` (PySide6-Essentials, PyInstaller, pytest, ruff)

## Linux

```bash
packaging/build_linux.sh
```

The script creates `.venv-build/`, installs the dependencies, runs the test suite,
builds `dist/SnapCast/` and assembles `dist/SnapCast-USB/` and
`dist/SnapCast-USB-<version>.zip`.

The bundle links against the build machine's glibc and runs on that version
**and newer**. To support Debian 12, Ubuntu 22.04, Mint 21 and Fedora 39+ with
one build, build on the oldest of them (for example in a Debian 12 or Ubuntu 22.04
container or VM).

To include a Windows bundle in the same distribution, copy it over first:

```bash
WINDOWS_BUNDLE=/path/to/windows/dist/SnapCast packaging/build_linux.sh
```

## Windows

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
```

Options:
- `-LinuxBundle <path>` also includes a Linux bundle built elsewhere.
- `-SignCert <thumbprint>` Authenticode-signs both executables with `signtool`
  (Windows SDK) and an RFC 3161 timestamp. Signing is strongly recommended. Without
  it, SmartScreen warns users, and SnapCast's own signature check reports the
  program as unsigned.

## Assembling a distribution by hand

```bash
python3 packaging/make_portable.py --bundle linux=dist/SnapCast --bundle windows=/path/to/win/SnapCast --zip
```

With no `--bundle` at all, you get a source-only distribution that starts with
`SnapCast.py` on any computer with Python 3 and PySide6.

`make_portable.py`:
- creates the empty data folders and the `Software/<OS>/<Category>` tree,
- writes a *template* `.snapcast` marker without a `drive_id`, so each drive that
  receives a copy generates its own id on first run,
- copies the engine source, the launchers (with CRLF line endings for `SnapCast.cmd`)
  and the default catalog,
- writes `SHA256SUMS.txt` for every program file.

## Running from source during development

```bash
python3 -m pip install -r requirements-dev.txt
```

```bash
python3 SnapCast.py
```

```bash
python3 -m pytest
```

From a checkout, SnapCast uses `.devroot/SnapCast/` as its drive. Pass
`--home` or set `SNAPCAST_HOME` to use another one.
