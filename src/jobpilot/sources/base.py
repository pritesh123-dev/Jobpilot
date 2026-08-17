"""Source adapter contract + registry.

Adding a portal = drop a module in this package that subclasses `SourceAdapter`
and decorates it with `@register_source("slug")`. Nothing else to wire up:
`jobpilot.sources.__init__` imports every module in the package at import time,
and `config/sources.yaml` selects which adapters run and with what params.
"""

from __future__ import annotations

import abc
import hashlib
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar

_REGISTRY: dict[str, type[SourceAdapter]] = {}


def register_source(slug: str):
    def deco(cls: type[SourceAdapter]) -> type[SourceAdapter]:
        cls.slug = slug
        _REGISTRY[slug] = cls
        return cls

    return deco


def get_source(slug: str) -> type[SourceAdapter]:
    if slug not in _REGISTRY:
        raise KeyError(f"Unknown source adapter '{slug}'. Known: {sorted(_REGISTRY)}")
    return _REGISTRY[slug]


def all_sources() -> dict[str, type[SourceAdapter]]:
    return dict(_REGISTRY)


_WS = re.compile(r"\s+")


def _norm(s: str) -> str:
    return _WS.sub(" ", (s or "").strip().lower())


@dataclass(slots=True)
class RawJob:
    """Normalized posting, source-agnostic."""

    company: str
    title: str
    url: str
    external_id: str = ""
    location: str = ""
    remote: bool = False
    employment_type: str = ""
    apply_url: str = ""
    description: str = ""
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str = ""
    posted_at: datetime | None = None
    raw: dict = field(default_factory=dict)

    # filled in by the adapter driver
    source: str = ""
    source_instance: str = ""

    def fingerprint(self) -> str:
        """Stable identity across sources so the same role found twice dedupes.

        Deliberately excludes the source: the same job on a company board and on
        an aggregator should collapse to one row.
        """
        key = f"{_norm(self.company)}|{_norm(self.title)}|{_norm(self.location)}"
        if self.external_id:
            key += f"|{_norm(self.external_id)}"
        return hashlib.sha256(key.encode()).hexdigest()[:32]


class SourceAdapter(abc.ABC):
    """Discovers postings. Stateless; one instance per config entry per run."""

    slug: ClassVar[str] = ""
    #: applier slug used when the config doesn't override it
    default_applier: ClassVar[str] = "manual"
    #: "auto" adapters may submit without human approval (see settings thresholds)
    default_mode: ClassVar[str] = "auto"
    #: adapters that drive a real browser session are rate-limited harder
    uses_browser: ClassVar[bool] = False

    def __init__(self, instance: str, params: dict):
        self.instance = instance
        self.params = params

    @abc.abstractmethod
    async def discover(self) -> AsyncIterator[RawJob]:
        """Yield postings. Implementations should be tolerant of partial failures."""
        raise NotImplementedError
        yield  # pragma: no cover - makes the abstract method an async generator

    def describe(self) -> str:
        return f"{self.slug}:{self.instance}"
