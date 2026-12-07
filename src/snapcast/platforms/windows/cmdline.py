"""Windows command-line parsing (``CommandLineToArgvW`` semantics).

Uninstall strings in the registry are free-form command lines written by
installers. They are split into an argv list here so they can be executed
*without* a shell. Common malformed cases (unquoted paths containing spaces)
are repaired by locating the executable extension.
"""

from __future__ import annotations

import os
import re


def split_windows_cmdline(cmd: str) -> list[str]:
    """Split like ``CommandLineToArgvW`` (MSVCRT 2008+ rules)."""
    args: list[str] = []
    buf: list[str] = []
    in_quotes = False
    i, n = 0, len(cmd)
    have_token = False
    # The program name follows simpler rules: quotes delimit, no escaping.
    while i < n and cmd[i] in " \t":
        i += 1
    if i < n:
        if cmd[i] == '"':
            j = cmd.find('"', i + 1)
            j = n if j == -1 else j
            args.append(cmd[i + 1:j])
            i = j + 1
        else:
            j = i
            while j < n and cmd[j] not in " \t":
                j += 1
            args.append(cmd[i:j])
            i = j
    while i < n:
        c = cmd[i]
        if c == "\\":
            bs = 0
            while i < n and cmd[i] == "\\":
                bs += 1
                i += 1
            if i < n and cmd[i] == '"':
                buf.append("\\" * (bs // 2))
                if bs % 2:
                    buf.append('"')
                    i += 1
                have_token = True
            else:
                buf.append("\\" * bs)
                have_token = True
            continue
        if c == '"':
            if in_quotes and i + 1 < n and cmd[i + 1] == '"':
                buf.append('"')
                i += 2
                continue
            in_quotes = not in_quotes
            have_token = True
            i += 1
            continue
        if c in " \t" and not in_quotes:
            if have_token or buf:
                args.append("".join(buf))
                buf = []
                have_token = False
            i += 1
            continue
        buf.append(c)
        have_token = True
        i += 1
    if have_token or buf:
        args.append("".join(buf))
    return args


_EXE_RE = re.compile(r"^(?P<exe>.+?\.(?:exe|cmd|bat|com))(?=\s|$)(?P<rest>.*)$", re.I)


def parse_uninstall_string(cmd: str, exists=os.path.exists) -> list[str]:
    """Turn a registry UninstallString into argv.

    Handles ``"C:\\Path\\uninst.exe" /S``, ``MsiExec.exe /X{GUID}`` and the
    malformed-but-common ``C:\\Program Files\\App\\uninst.exe /S``.
    """
    cmd = os.path.expandvars(cmd.strip())
    if not cmd:
        return []
    argv = split_windows_cmdline(cmd)
    if argv and not cmd.startswith('"') and " " in cmd:
        # Unquoted path with spaces: argv[0] would be "C:\Program".
        first = argv[0]
        if not exists(first) and not re.search(r"\.(exe|cmd|bat|com)$", first, re.I):
            m = _EXE_RE.match(cmd)
            if m and (exists(m["exe"]) or "\\" in m["exe"]):
                return [m["exe"]] + split_windows_cmdline("x " + m["rest"].strip())[1:]
    return argv


_GUID = re.compile(r"\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}")


def msi_product_code(text: str) -> str | None:
    m = _GUID.search(text or "")
    return m.group(0).upper() if m else None
