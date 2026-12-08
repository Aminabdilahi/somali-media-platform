# Security model

SnapCast runs from removable media and installs and removes software, so it is
designed to do nothing that the user hasn't seen and confirmed. It works
**within** operating-system restrictions and never tries to get around them.

## Requirements and how they are met

| Requirement | Implementation |
|---|---|
| Never execute unknown files automatically | Nothing runs without a Review dialog and explicit confirmation. SnapCast doesn't use `autorun.inf`. The optional helper only *notifies*. It auto-starts SnapCast only for a drive the user trusted, and only while the drive's program files match the trusted fingerprint (`notifications/authorization.py`: SHA-256 over the launcher, `Engine/**/*.py` and the `Core/<os>` bundle). If anything changed, the user is asked again. |
| Verify checksums | Library files: the SHA-256 from the publisher (sidecar metadata) or the baseline recorded when the file was added. Verification happens on the **staged copy on the host** immediately before execution, so the file can't change between check and use (no time-of-check/time-of-use gap on the USB drive). Direct downloads: the catalog's SHA-256 is enforced and mismatching files are deleted. Backups: SHA-256 per file in the manifest, checked before restore. |
| Validate digital signatures | Windows: `Get-AuthenticodeSignature`. An invalid signature blocks the install, and unsigned files show a warning. Direct downloads on Windows must be validly signed. Linux: detached GPG signatures (`.sig`/`.asc`) are verified when present. Packages installed through APT/DNF/Flatpak/Snap are verified by the package manager's own signature checks. |
| Confirmation for privileged operations | The Review dialog marks operations that need administrator rights. Elevation happens per operation with the OS's own mechanism: **UAC** (`Start-Process -Verb RunAs`) on Windows and **pkexec/polkit** on Linux. SnapCast never asks for, stores or passes passwords. Without pkexec, it explains what's needed instead of trying anything else. |
| No plaintext secrets | SnapCast stores no passwords or tokens. Backups exclude credential files by name and by content (`backup/configs.py`) unless the user turns this off. The helper's trust store is created with mode `0600` on Linux. |
| Prevent command injection | Commands are argv lists run with `shell=False`. Package ids are validated against strict per-manager patterns (`security/validation.py`). Ids starting with `-` can't pass, which prevents option injection. Values embedded in PowerShell are single-quoted with `ps_quote`. Windows uninstall strings are parsed with the Windows command-line rules (`platforms/windows/cmdline.py`), never passed to a shell. |
| Validate paths | `core.paths.safe_join` resolves paths and refuses absolute components, `..` traversal and symlink escapes. All paths stored in the database go through it. Archive extraction rejects zip-slip entries, absolute paths, and links that point outside the target. File names from metadata or URLs are sanitized. |
| Protect backups from overwriting | Every backup gets a new id and folder. It is written under `.partial-<id>` and renamed atomically when complete. Restoring configuration files first creates a safety copy of the files it would replace. |
| Keep logs | `SnapCast/Logs/snapcast.log` (rotating) and the `activity_log` and `update_history` tables. Every command is logged before it runs. |
| Safe cancellation | `CancelToken` terminates the whole child process tree (`killpg` on Linux, `taskkill /T` on Windows). Engines check for cancellation between steps, and partial outputs (staging folders, `.partial-*` backups, temporary downloads) are removed. |
| Warn about destructive operations | Uninstall and restore reviews list everything that will be removed or overwritten, and need an explicit acknowledgement. |

## Other measures

- **Silent installation** is off by default. It is used only when the method
  officially supports it (package managers, winget, `msiexec /qn`, or switches the
  vendor documents, recorded in the library metadata) **and** the user enabled it
  in Settings **and** ticked it for that operation.
- **Winget source agreements** are never accepted on the user's behalf. Winget
  operations that need them stay blocked until the user agrees in Settings.
- **HTTPS only** for direct downloads, including every redirect. Downloads are
  written to a temporary file and moved into the library only after verification.
- **Uninstalling** always uses the application's supported mechanism. SnapCast never
  deletes program directories or registry keys itself. The only files it deletes
  directly are portable applications that it deployed itself and recorded in its
  database.
- **Child processes** get `stdin` from `/dev/null` (they can't hang waiting for
  input), a timeout, and a predictable environment (UTF-8 C locale and
  non-interactive frontends on Linux, so output can be parsed and no tool waits
  for a prompt).
- **Library installers are executed from the host**, never from the drive. They are
  staged to a temporary folder and verified there first.
- **No bytecode** is written to the drive.

## Threat model and limits

- SnapCast protects the computer from **accidental or silent** execution of
  unreviewed code, and from tampered library files or backups. It can't protect
  against a user who knowingly confirms a malicious installer. Signature
  information is shown to help with that decision.
- Anyone with write access to the drive can change SnapCast itself. The helper's
  fingerprint check detects this for trusted drives. Users who start SnapCast
  manually should obtain it from a trusted source and can check `SHA256SUMS.txt`.
- On Windows the output of an elevated (UAC) process can't be captured, only
  its exit code. SnapCast says so in the operation log.
- `-ExecutionPolicy Bypass` is passed only to the inline elevation command that
  SnapCast generates itself. No script file is run.

## Remote support

The **Remote Support** page lets a helper control the computer through the SnapCast
website. It is off until the user switches it on and is never started automatically.

- The agent listens on `127.0.0.1` only, and refuses requests whose `Host` header is
  not the loopback address (protection against DNS rebinding).
- A website must first send the 6-digit pairing code shown in SnapCast. Codes are
  random, single use, and replaced after five wrong attempts. Only `https` origins
  (and `http://localhost` for development) can pair.
- After pairing, every request needs the 256-bit session token and must come from the
  same origin. The pairing code itself is never returned to the website.
- Nothing is controlled until the person at the computer approves the session in a
  SnapCast dialog. A red always-on-top bar with **Stop remote control** is shown for
  the whole session.
- Input is checked against a fixed list: pointer positions between 0 and 1, the three
  mouse buttons, the wheel, a fixed table of physical keys, and text up to 2000
  characters. There is no command execution; unknown event types are refused.
- Read services (system info, apps, catalog, update check) answer directly. Install,
  uninstall, update and backup go through the same review dialogs as local use and
  only run if the person at the computer confirms.
- Ending the session releases any held keys and mouse buttons. Switching off,
  closing SnapCast or removing the drive closes the port.
- SnapCast does not bypass UAC, the lock screen or Wayland's input protection.

## Reporting problems

Include `SnapCast/Logs/snapcast.log` and the *System Information* report (the
**Copy report** button). Neither contains passwords. Check them for personal
paths before sharing.
