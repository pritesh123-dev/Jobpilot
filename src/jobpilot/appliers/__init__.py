"""Auto-import every applier module so the registry is populated on import."""

from __future__ import annotations

import importlib
import pkgutil

from .base import (
    ApplicationPayload,
    ApplicationResult,
    Applier,
    all_appliers,
    get_applier,
    register_applier,
)

__all__ = [
    "ApplicationPayload",
    "ApplicationResult",
    "Applier",
    "all_appliers",
    "get_applier",
    "register_applier",
]


def _autoload() -> None:
    for mod in pkgutil.iter_modules(__path__):
        if mod.name.startswith("_") or mod.name == "base":
            continue
        importlib.import_module(f"{__name__}.{mod.name}")


_autoload()
