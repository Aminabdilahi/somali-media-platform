"""Input validation for identifiers that end up on command lines.

Commands are always executed as argv lists (no shell), so classic shell
injection is impossible; these checks additionally stop *option injection*
(an identifier starting with ``-`` being parsed as a flag) and reject values
that no legitimate package manager would produce.
"""

from __future__ import annotations

import re

from ..core.errors import SnapCastError

_PATTERNS: dict[str, re.Pattern[str]] = {
    # Debian package names: lowercase alnum, + - . ; optional :arch
    "apt": re.compile(r"^[a-z0-9][a-z0-9+.\-]*(:[a-z0-9]+)?$"),
    "dnf": re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_+.\-]*$"),
    "flatpak": re.compile(r"^[A-Za-z][A-Za-z0-9_\-]*(\.[A-Za-z0-9_\-]+){2,}(//[A-Za-z0-9_.\-]+)?$"),
    "snap": re.compile(r"^[a-z0-9][a-z0-9\-]{0,39}$"),
    "winget": re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+\-]{0,127}$"),
    "msi_product": re.compile(r"^\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}$"),
    "appx": re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-~]{0,254}$"),
    "remote": re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$"),
}


class ValidationError(SnapCastError):
    pass


def validate_identifier(kind: str, value: str) -> str:
    pat = _PATTERNS.get(kind)
    if pat is None:
        raise ValueError(f"Unknown identifier kind: {kind}")
    if not isinstance(value, str) or not pat.match(value):
        raise ValidationError(f"Invalid {kind} identifier: {value!r}")
    return value


def is_valid_identifier(kind: str, value: str) -> bool:
    try:
        validate_identifier(kind, value)
        return True
    except ValidationError:
        return False


def ps_quote(value: str) -> str:
    """Quote a string as a PowerShell single-quoted literal."""
    if "\x00" in value:
        raise ValidationError("NUL byte in PowerShell argument")
    return "'" + value.replace("'", "''") + "'"


_SAFE_FILENAME = re.compile(r"^[^<>:\"/\\|?*\x00-\x1f]{1,200}$")


def safe_filename(name: str) -> str:
    """Validate a single file name component (no separators, no traversal)."""
    if name in (".", "..") or not _SAFE_FILENAME.match(name) or name.endswith((" ", ".")):
        raise ValidationError(f"Unsafe file name: {name!r}")
    return name


def sanitize_filename(name: str, fallback: str = "item") -> str:
    """Produce a safe file name from arbitrary text (for generated names)."""
    cleaned = re.sub(r"[<>:\"/\\|?*\x00-\x1f]+", "_", name).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)[:120]
    return cleaned or fallback
