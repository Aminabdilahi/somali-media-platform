"""Configuration-path tokens and sensitive-data filtering."""

from __future__ import annotations

import fnmatch
import os
import re
import sys
from pathlib import Path

# Never copied when "exclude sensitive data" is on (the default).
SENSITIVE_NAMES = [
    "key3.db", "key4.db", "logins.json", "logins-backup.json", "cookies.sqlite*", "Cookies", "Cookies-journal",
    "Login Data*", "Web Data*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "id_ecdsa*",
    ".netrc", "_netrc", "credentials*", ".git-credentials", "*token*", "*secret*", "*.kdbx", "storage.json",
    "state.vscdb*", "Local State",
]
_CREDENTIAL_CONTENT = re.compile(
    rb"(_authtoken\s*=|_auth\s*=|_password\s*=|password\s*=|passwd\s*=|secret\s*=|api[_-]?key\s*[=:]|"
    rb"access[_-]?token\s*[=:]|BEGIN [A-Z ]*PRIVATE KEY)", re.I)
MAX_SCAN = 512 * 1024


def resolve_token(token: str, env: dict[str, str] | None = None, home: Path | None = None) -> Path:
    """Expand ``~`` and ``%VAR%`` for *this* host. Raises KeyError for unknown vars."""
    env = env if env is not None else dict(os.environ)
    home = home or Path.home()
    t = token.replace("\\", "/")
    if t == "~" or t.startswith("~/"):
        return home / t[2:] if t != "~" else home

    def sub(m: re.Match) -> str:
        key = m.group(1)
        for k, v in env.items():
            if k.upper() == key.upper():
                return v.replace("\\", "/")
        if key.upper() == "USERPROFILE":
            return str(home).replace("\\", "/")
        raise KeyError(key)

    expanded = re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%", sub, t)
    p = Path(expanded)
    if not p.is_absolute():
        raise KeyError(f"token does not resolve to an absolute path: {token}")
    return p


def token_applies(token: str) -> bool:
    is_win_token = "%" in token
    return is_win_token == sys.platform.startswith("win") or token.startswith("~")


def is_sensitive_name(name: str) -> bool:
    low = name.lower()
    return any(fnmatch.fnmatch(low, pat.lower()) for pat in SENSITIVE_NAMES)


def contains_credentials(path: Path) -> bool:
    try:
        if path.stat().st_size > MAX_SCAN:
            return False
        data = path.read_bytes()
    except OSError:
        return False
    if b"\x00" in data[:4096]:
        return False  # binary file: name-based rules apply
    return bool(_CREDENTIAL_CONTENT.search(data))


def collect(root: Path, exclude_sensitive: bool) -> tuple[list[Path], list[tuple[str, str]]]:
    """Return (files_to_copy, skipped[(path, reason)]) for a file or directory."""
    files: list[Path] = []
    skipped: list[tuple[str, str]] = []
    candidates = [root] if root.is_file() else [p for p in root.rglob("*") if p.is_file()]
    for f in candidates:
        if f.is_symlink():
            skipped.append((str(f), "symbolic link"))
            continue
        if exclude_sensitive and is_sensitive_name(f.name):
            skipped.append((str(f), "may contain passwords, keys or session data"))
            continue
        if exclude_sensitive and contains_credentials(f):
            skipped.append((str(f), "appears to contain credentials"))
            continue
        if any(part.lower() in ("cache", "caches", "cachedata", "gpucache", "code cache", "crashpad",
                                "logs", "tmp") for part in f.relative_to(root).parts[:-1] if root.is_dir()):
            continue
        files.append(f)
    return files, skipped
