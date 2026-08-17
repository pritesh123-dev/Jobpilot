"""Profile-refresh contract + registry.

Recruiter search on Naukri and LinkedIn ranks partly on profile freshness, so a
daily touch keeps you visible. Same registry pattern as sources/appliers.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass
from typing import ClassVar

_REGISTRY: dict[str, type[Refresher]] = {}


def register_refresher(slug: str):
    def deco(cls: type[Refresher]) -> type[Refresher]:
        cls.slug = slug
        _REGISTRY[slug] = cls
        return cls

    return deco


def get_refresher(slug: str) -> type[Refresher]:
    if slug not in _REGISTRY:
        raise KeyError(f"Unknown refresher '{slug}'. Known: {sorted(_REGISTRY)}")
    return _REGISTRY[slug]


def all_refreshers() -> dict[str, type[Refresher]]:
    return dict(_REGISTRY)


@dataclass(slots=True)
class RefreshResult:
    ok: bool
    action: str = ""
    detail: str = ""
    screenshot_path: str = ""


class Refresher(abc.ABC):
    slug: ClassVar[str] = ""

    def __init__(self, params: dict):
        self.params = params

    @abc.abstractmethod
    async def refresh(self, *, dry_run: bool = False) -> RefreshResult:
        ...
