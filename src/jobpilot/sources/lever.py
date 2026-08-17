"""Lever postings.

Public endpoint, no auth:
  https://api.lever.co/v0/postings/{site}?mode=json

config/sources.yaml:
  - type: lever
    name: netflix
    params: {site: netflix, company: Netflix}
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

from ..http import client, get_json, html_to_text
from .base import RawJob, SourceAdapter, register_source

API = "https://api.lever.co/v0/postings/{site}?mode=json"


@register_source("lever")
class LeverSource(SourceAdapter):
    default_applier = "lever"
    default_mode = "auto"

    async def discover(self) -> AsyncIterator[RawJob]:
        site = self.params["site"]
        company = self.params.get("company") or site.replace("-", " ").title()
        async with client() as c:
            data = await get_json(c, API.format(site=site))

        for job in data:
            cats = job.get("categories") or {}
            loc = cats.get("location", "") or ""
            workplace = (job.get("workplaceType") or "").lower()
            created = job.get("createdAt")
            body = job.get("descriptionPlain") or html_to_text(job.get("description"))
            extras = "\n\n".join(
                f"{lst.get('text', '')}\n{html_to_text(lst.get('content'))}"
                for lst in (job.get("lists") or [])
            )
            yield RawJob(
                company=company,
                title=job.get("text", ""),
                url=job.get("hostedUrl", ""),
                apply_url=job.get("applyUrl") or job.get("hostedUrl", ""),
                external_id=str(job.get("id", "")),
                location=loc,
                remote=workplace == "remote" or "remote" in loc.lower(),
                employment_type=cats.get("commitment", "") or "",
                description=f"{body}\n\n{extras}".strip(),
                posted_at=(
                    datetime.fromtimestamp(created / 1000, tz=UTC) if created else None
                ),
                raw=job,
            )
