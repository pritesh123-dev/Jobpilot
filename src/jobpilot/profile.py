"""Candidate profile + source config loading and validation."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from .settings import settings


class Identity(BaseModel):
    full_name: str
    email: str
    phone: str = ""
    location: str = ""
    linkedin: str = ""
    github: str = ""
    portfolio: str = ""


class Preferences(BaseModel):
    titles: list[str] = Field(default_factory=list)
    exclude_titles: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    remote_only: bool = False
    min_salary: float | None = None
    salary_currency: str = "INR"
    seniority: list[str] = Field(default_factory=list)
    company_size: list[str] = Field(default_factory=list)
    exclude_companies: list[str] = Field(default_factory=list)
    require_visa_sponsorship: bool = False
    notice_period_days: int = 30
    earliest_start: str = ""


class Skills(BaseModel):
    must_have: list[str] = Field(default_factory=list)
    nice_to_have: list[str] = Field(default_factory=list)
    avoid: list[str] = Field(default_factory=list)


class Documents(BaseModel):
    base_resume_md: str = "config/resume.md"
    base_resume_pdf: str = "config/resume.pdf"
    cover_letter_template_md: str = "config/cover_letter.md"


class ScreeningAnswers(BaseModel):
    """Canonical answers for the questions every ATS asks."""

    work_authorization: str = ""
    require_sponsorship: str = "No"
    years_of_experience: str = ""
    current_ctc: str = ""
    expected_ctc: str = ""
    notice_period: str = ""
    willing_to_relocate: str = "Yes"
    gender: str = "Prefer not to say"
    ethnicity: str = "Prefer not to say"
    veteran_status: str = "Prefer not to say"
    disability_status: str = "Prefer not to say"
    extra: dict[str, str] = Field(default_factory=dict)


class Profile(BaseModel):
    identity: Identity
    headline: str = ""
    summary: str = ""
    preferences: Preferences = Preferences()
    skills: Skills = Skills()
    documents: Documents = Documents()
    screening: ScreeningAnswers = ScreeningAnswers()
    experience: list[dict] = Field(default_factory=list)
    education: list[dict] = Field(default_factory=list)

    def derived_answers(self) -> dict[str, str]:
        """Answers inferable from structured profile data, no LLM needed.

        Keyed to match `appliers.playwright_form.ANSWER_PATTERNS`. Every ATS
        asks for current employer / title / school / degree, so answering these
        deterministically raises the auto-fill rate and costs nothing.
        """
        out: dict[str, str] = {}
        if self.experience:
            latest = self.experience[0]
            out["current_employer"] = str(latest.get("company", "") or "")
            out["current_title"] = str(latest.get("title", "") or "")
        if self.education:
            first = self.education[0]
            out["school"] = str(first.get("institution", "") or "")
            out["degree"] = str(first.get("degree", "") or "")
        if self.identity.location:
            parts = [p.strip() for p in self.identity.location.split(",") if p.strip()]
            if parts:
                out["country"] = parts[-1]
                out["city"] = parts[0]
        return {k: v for k, v in out.items() if v}

    def resume_text(self) -> str:
        """The stable prompt prefix used for scoring + tailoring (cache-friendly)."""
        path = Path(self.documents.base_resume_md)
        if not path.is_absolute():
            path = settings.profile_path.parent.parent / path
        if path.exists():
            return path.read_text(encoding="utf-8")
        return self.summary


class SourceConfig(BaseModel):
    type: str                       # adapter slug, e.g. "greenhouse"
    name: str = ""                  # instance label, e.g. "stripe"
    enabled: bool = True
    params: dict = Field(default_factory=dict)
    applier: str = ""               # override the adapter's default applier
    mode: str = ""                  # auto | assisted | manual

    @property
    def instance(self) -> str:
        return self.name or self.params.get("board") or self.params.get("company") or "default"


class RefresherConfig(BaseModel):
    type: str
    enabled: bool = False
    params: dict = Field(default_factory=dict)


class SourcesFile(BaseModel):
    sources: list[SourceConfig] = Field(default_factory=list)
    refreshers: list[RefresherConfig] = Field(default_factory=list)


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not found. Copy the .example file next to it and fill it in."
        )
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


@lru_cache(maxsize=1)
def load_profile() -> Profile:
    return Profile.model_validate(_read_yaml(settings.profile_path))


@lru_cache(maxsize=1)
def load_sources() -> SourcesFile:
    return SourcesFile.model_validate(_read_yaml(settings.sources_path))


def reload() -> None:
    load_profile.cache_clear()
    load_sources.cache_clear()
