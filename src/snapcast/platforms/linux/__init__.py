from __future__ import annotations

from typing import Any

from ..base import PackageSource


def linux_sources(ctx: Any = None) -> list[PackageSource]:
    from .apt import AptSource
    from .appimage import AppImageSource, DesktopEntrySource
    from .dnf import DnfSource
    from .flatpak import FlatpakSource
    from .snap import SnapSource

    return [AptSource(ctx), DnfSource(ctx), FlatpakSource(ctx), SnapSource(ctx),
            AppImageSource(ctx), DesktopEntrySource(ctx)]
