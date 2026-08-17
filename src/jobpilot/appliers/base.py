"""Applier contract + registry.

Adding a new ATS = drop a module here subclassing `Applier` with
`@register_applier("slug")`, usually by declaring a FIELD_MAP and reusing
`PlaywrightFormApplier`. Discovery and application are separate registries on
purpose: you often discover on an aggregator and apply on a company ATS.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

_REGISTRY: dict[str, type[Applier]] = {}


def register_applier(slug: str):
    def deco(cls: type[Applier]) -> type[Applier]:
        cls.slug = slug
        _REGISTRY[slug] = cls
        return cls

    return deco


def get_applier(slug: str) -> type[Applier]:
    if slug not in _REGISTRY:
        raise KeyError(f"Unknown applier '{slug}'. Known: {sorted(_REGISTRY)}")
    return _REGISTRY[slug]


def all_appliers() -> dict[str, type[Applier]]:
    return dict(_REGISTRY)


@dataclass(slots=True)
class ApplicationPayload:
    """Everything an applier needs to fill a form."""

    job_url: str
    apply_url: str
    company: str
    title: str

    full_name: str
    email: str
    phone: str
    location: str
    linkedin: str = ""
    github: str = ""
    portfolio: str = ""

    resume_path: Path | None = None
    cover_letter_path: Path | None = None
    cover_letter_text: str = ""
    answers: dict[str, str] = field(default_factory=dict)

    @property
    def first_name(self) -> str:
        return self.full_name.split(" ")[0] if self.full_name else ""

    @property
    def last_name(self) -> str:
        parts = self.full_name.split(" ")
        return " ".join(parts[1:]) if len(parts) > 1 else ""


@dataclass(slots=True)
class ApplicationResult:
    ok: bool
    status: str                  # submitted | needs_human | failed | skipped
    detail: str = ""
    screenshot_path: str = ""
    unanswered_questions: list[str] = field(default_factory=list)


class Applier(abc.ABC):
    slug: ClassVar[str] = ""
    #: False for appliers that stop short of pressing submit
    can_submit: ClassVar[bool] = True
    uses_browser: ClassVar[bool] = False

    @abc.abstractmethod
    async def apply(self, payload: ApplicationPayload, *, dry_run: bool = False) -> ApplicationResult:
        ...

    async def probe_questions(self, payload: ApplicationPayload) -> list[str]:
        """Optional: read the form's custom questions so the LLM can answer them."""
        return []
