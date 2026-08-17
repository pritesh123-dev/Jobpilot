"""Ashby job boards.

Public endpoint, no auth:
  https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true

config/sources.yaml:
  - type: ashby
    name: linear
    params: {board: linear, company: Linear}
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime

from ..http import client, get_json, html_to_text
from .base import RawJob, SourceAdapter, register_source

API = "https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true"


def _comp(job: dict) -> tuple[float | None, float | None, str]:
    comp = job.get("compensation") or {}
    for tier in comp.get("compensationTiers") or []:
        for component in tier.get("components") or []:
            if component.get("compensationType") == "Salary":
                return (
                    component.get("minValue"),
                    component.get("maxValue"),
                    component.get("currencyCode", "") or "",
                )
    return None, None, ""


@register_source("ashby")
class AshbySource(SourceAdapter):
    default_applier = "ashby"
    default_mode = "auto"

    async def discover(self) -> AsyncIterator[RawJob]:
        board = self.params["board"]
        company = self.params.get("company") or board.replace("-", " ").title()
        async with client() as c:
            data = await get_json(c, API.format(board=board))

        for job in data.get("jobs", []):
            lo, hi, cur = _comp(job)
            published = job.get("publishedAt")
            yield RawJob(
                company=company,
                title=job.get("title", ""),
                url=job.get("jobUrl", ""),
                apply_url=job.get("applyUrl") or job.get("jobUrl", ""),
                external_id=str(job.get("id", "")),
                location=job.get("location", "") or "",
                remote=bool(job.get("isRemote")),
                employment_type=job.get("employmentType", "") or "",
                description=job.get("descriptionPlain")
                or html_to_text(job.get("descriptionHtml")),
                salary_min=lo,
                salary_max=hi,
                salary_currency=cur,
                posted_at=(
                    datetime.fromisoformat(published.replace("Z", "+00:00"))
                    if published
                    else None
                ),
                raw=job,
            )
