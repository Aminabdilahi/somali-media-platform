"""Platform registry: returns the package sources for the running OS."""

from __future__ import annotations

from typing import Any

from ..core.models import OSFamily
from .base import PackageSource


def build_sources(os_family: OSFamily, ctx: Any = None) -> dict[str, PackageSource]:
    sources: list[PackageSource] = []
    if os_family == OSFamily.LINUX:
        from .linux import linux_sources

        sources = linux_sources(ctx)
    elif os_family == OSFamily.WINDOWS:
        from .windows import windows_sources

        sources = windows_sources(ctx)
    from .portable import PortableDeploymentSource

    sources.append(PortableDeploymentSource(ctx))
    return {s.key: s for s in sources if s.available()}
