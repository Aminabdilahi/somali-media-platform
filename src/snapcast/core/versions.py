"""Loose version comparison for versions from many different ecosystems."""

from __future__ import annotations

import re

_SPLIT = re.compile(r"(\d+|[A-Za-z]+)")
_PRE = {"dev": -4, "alpha": -3, "a": -3, "beta": -2, "b": -2, "rc": -1, "pre": -1}


def _key(v: str) -> list[tuple[int, int | str]]:
    v = v.strip().lower()
    if ":" in v and v.split(":", 1)[0].isdigit():      # Debian/RPM epoch
        epoch, v = v.split(":", 1)
    else:
        epoch = "0"
    v = v.split("+", 1)[0] if "+" in v and not v.startswith("+") else v
    parts: list[tuple[int, int | str]] = [(0, int(epoch))]
    for tok in _SPLIT.findall(v):
        if tok.isdigit():
            parts.append((0, int(tok)))
        elif tok in _PRE:
            parts.append((-1, _PRE[tok]))
        else:
            parts.append((1, tok))
    return parts


def compare_versions(a: str, b: str) -> int:
    """Return -1, 0 or 1. Unknown/empty versions compare as equal.

    Missing components count as zero, and pre-release tags sort below zero, so
    ``1.0 == 1.0.0``, ``1.0rc1 < 1.0`` and ``1.0.1 > 1.0``.
    """
    if not a or not b:
        return 0
    ka, kb = _key(a), _key(b)
    n = max(len(ka), len(kb))
    ka += [(0, 0)] * (n - len(ka))
    kb += [(0, 0)] * (n - len(kb))
    for x, y in zip(ka, kb, strict=True):
        if x == y:
            continue
        if x[0] != y[0]:
            return -1 if x[0] < y[0] else 1
        return -1 if x[1] < y[1] else 1  # type: ignore[operator]
    return 0


def is_newer(candidate: str, current: str) -> bool:
    return compare_versions(candidate, current) > 0
