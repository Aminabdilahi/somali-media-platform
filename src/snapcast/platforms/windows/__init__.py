from __future__ import annotations

from typing import Any

from ..base import PackageSource


def windows_sources(ctx: Any = None) -> list[PackageSource]:
    from .appx import AppxSource
    from .registry import RegistrySource
    from .winget import WingetSource

    return [WingetSource(ctx), RegistrySource(ctx), AppxSource(ctx)]
