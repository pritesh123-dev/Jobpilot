"""Remotive aggregator — public JSON API, documented for third-party use.

config/sources.yaml:
  - type: remotive
    params: {search: "python backend", category: "software-dev", limit: 100}
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime

from ..http import client, get_json, html_to_text
from .base import RawJob, SourceAdapter, register_source

API = "https://remotive.com/api/remote-jobs"


@register_source("remotive")
class RemotiveSource(SourceAdapter):
    default_applier = "manual"
    default_mode = "assisted"

    async def discover(self) -> AsyncIterator[RawJob]:
        params = {"limit": self.params.get("limit", 100)}
        if self.params.get("search"):
            params["search"] = self.params["search"]
        if self.params.get("category"):
            params["category"] = self.params["category"]

        async with client() as c:
            data = await get_json(c, API, params=params)

        for job in data.get("jobs", []):
            pub = job.get("publication_date")
            yield RawJob(
                company=job.get("company_name", ""),
                title=job.get("title", ""),
                url=job.get("url", ""),
                apply_url=job.get("url", ""),
                external_id=str(job.get("id", "")),
                location=job.get("candidate_required_location", "") or "Remote",
                remote=True,
                employment_type=job.get("job_type", "") or "",
                description=html_to_text(job.get("description")),
                posted_at=datetime.fromisoformat(pub) if pub else None,
                raw=job,
            )
