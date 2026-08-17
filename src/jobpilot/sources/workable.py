"""Workable-hosted boards.

Public endpoint, no auth:
  https://apply.workable.com/api/v1/widget/accounts/{account}?details=true

config/sources.yaml:
  - type: workable
    name: acme
    params: {account: acme, company: Acme}
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time

from ..http import client, get_json, html_to_text
from .base import RawJob, SourceAdapter, register_source

API = "https://apply.workable.com/api/v1/widget/accounts/{account}?details=true"


def _published(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.combine(date.fromisoformat(value[:10]), time.min, tzinfo=UTC)
    except ValueError:
        return None


@register_source("workable")
class WorkableSource(SourceAdapter):
    default_applier = "playwright_form"
    default_mode = "auto"

    async def discover(self) -> AsyncIterator[RawJob]:
        account = self.params["account"]
        async with client() as c:
            data = await get_json(c, API.format(account=account))

        company = self.params.get("company") or data.get("name") or account
        for job in data.get("jobs", []):
            loc = job.get("location") or {}
            where = ", ".join(
                x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x
            )
            url = job.get("url") or job.get("application_url") or ""
            yield RawJob(
                company=company,
                title=job.get("title", ""),
                url=url,
                apply_url=job.get("application_url") or url,
                external_id=str(job.get("shortcode") or job.get("id") or ""),
                location=where,
                remote=bool(loc.get("telecommuting") or job.get("telecommuting")),
                employment_type=job.get("employment_type", "") or "",
                description=html_to_text(
                    (job.get("description") or "") + (job.get("requirements") or "")
                ),
                posted_at=_published(job.get("published_on")),
                raw=job,
            )
