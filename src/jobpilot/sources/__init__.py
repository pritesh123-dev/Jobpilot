"""Auto-import every adapter module so the registry is populated on import."""

from __future__ import annotations

import importlib
import pkgutil

from .base import RawJob, SourceAdapter, all_sources, get_source, register_source

__all__ = ["RawJob", "SourceAdapter", "all_sources", "get_source", "register_source"]


def _autoload() -> None:
    for mod in pkgutil.iter_modules(__path__):
        if mod.name.startswith("_") or mod.name == "base":
            continue
        importlib.import_module(f"{__name__}.{mod.name}")


_autoload()
