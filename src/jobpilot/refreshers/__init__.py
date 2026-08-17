"""Auto-import every refresher module so the registry is populated on import."""

from __future__ import annotations

import importlib
import pkgutil

from .base import Refresher, RefreshResult, all_refreshers, get_refresher, register_refresher

__all__ = [
    "RefreshResult",
    "Refresher",
    "all_refreshers",
    "get_refresher",
    "register_refresher",
]


def _autoload() -> None:
    for mod in pkgutil.iter_modules(__path__):
        if mod.name.startswith("_") or mod.name == "base":
            continue
        importlib.import_module(f"{__name__}.{mod.name}")


_autoload()
