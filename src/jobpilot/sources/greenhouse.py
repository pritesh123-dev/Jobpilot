"""Greenhouse job boards.

Public endpoint, no auth:
  https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true

config/sources.yaml:
  - type: greenhouse
    name: stripe
    params: {board: stripe, company: Stripe}
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime

from ..http import client, get_json, html_to_text
from .base import RawJob, SourceAdapter, register_source

API = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


@register_source("greenhouse")
class GreenhouseSource(SourceAdapter):
    default_applier = "greenhouse"
    default_mode = "auto"

    async def discover(self) -> AsyncIterator[RawJob]:
        board = self.params["board"]
        company = self.params.get("company") or board.replace("-", " ").title()
        async with client() as c:
            data = await get_json(c, API.format(board=board))

        for job in data.get("jobs", []):
            loc = (job.get("location") or {}).get("name", "")
            yield RawJob(
                company=company,
                title=job.get("title", ""),
                url=job.get("absolute_url", ""),
                apply_url=job.get("absolute_url", ""),
                external_id=str(job.get("id", "")),
                location=loc,
                remote="remote" in loc.lower(),
                description=html_to_text(job.get("content")),
                posted_at=_parse_dt(job.get("updated_at") or job.get("first_published")),
                raw=job,
            )
