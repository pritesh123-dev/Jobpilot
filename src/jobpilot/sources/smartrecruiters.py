"""SmartRecruiters postings.

Public endpoints, no auth:
  https://api.smartrecruiters.com/v1/companies/{company}/postings?limit=100&offset=N
  https://api.smartrecruiters.com/v1/companies/{company}/postings/{id}   (full text)

config/sources.yaml:
  - type: smartrecruiters
    name: bosch
    params: {company_id: BoschGroup, company: Bosch, fetch_detail: true}
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime

from ..http import client, get_json, html_to_text
from .base import RawJob, SourceAdapter, register_source

LIST = "https://api.smartrecruiters.com/v1/companies/{cid}/postings?limit={limit}&offset={offset}"
DETAIL = "https://api.smartrecruiters.com/v1/companies/{cid}/postings/{pid}"


def _sections(detail: dict) -> str:
    ad = (detail.get("jobAd") or {}).get("sections") or {}
    parts = []
    for key in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
        text = (ad.get(key) or {}).get("text")
        if text:
            parts.append(html_to_text(text))
    return "\n\n".join(parts)


async def _fetch_detail(c, cid: str, pid: str, gate: asyncio.Semaphore) -> dict:
    """One posting's full text. Never raises — a missing detail is not fatal."""
    async with gate:
        try:
            return await get_json(c, DETAIL.format(cid=cid, pid=pid))
        except Exception:
            return {}


@register_source("smartrecruiters")
class SmartRecruitersSource(SourceAdapter):
    default_applier = "playwright_form"
    default_mode = "auto"

    async def discover(self) -> AsyncIterator[RawJob]:
        cid = self.params["company_id"]
        company = self.params.get("company") or cid
        fetch_detail = bool(self.params.get("fetch_detail", True))
        max_pages = int(self.params.get("max_pages", 5))
        # Bound concurrency: a page is 100 postings, and firing 100 detail
        # requests at once is both rude and likely to get us throttled.
        gate = asyncio.Semaphore(int(self.params.get("concurrency", 6)))

        async with client() as c:
            offset = 0
            for _ in range(max_pages):
                page = await get_json(c, LIST.format(cid=cid, limit=100, offset=offset))
                items = page.get("content") or []
                if not items:
                    break

                details: dict[str, dict] = {}
                if fetch_detail:
                    ids = [str(i["id"]) for i in items]
                    fetched = await asyncio.gather(
                        *(_fetch_detail(c, cid, pid, gate) for pid in ids)
                    )
                    details = dict(zip(ids, fetched, strict=True))

                for item in items:
                    pid = str(item.get("id", ""))
                    detail = details.get(pid, {})
                    loc = item.get("location") or {}
                    where = ", ".join(
                        x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x
                    )
                    released = item.get("releasedDate")
                    url = (
                        detail.get("applyUrl")
                        or item.get("applyUrl")
                        or f"https://jobs.smartrecruiters.com/{cid}/{pid}"
                    )
                    yield RawJob(
                        company=company,
                        title=item.get("name", ""),
                        url=url,
                        apply_url=url,
                        external_id=pid,
                        location=where,
                        remote=bool(loc.get("remote")),
                        employment_type=(item.get("typeOfEmployment") or {}).get("label", ""),
                        description=_sections(detail),
                        posted_at=(
                            datetime.fromisoformat(released.replace("Z", "+00:00"))
                            if released
                            else None
                        ),
                        raw=item,
                    )

                offset += len(items)
                if offset >= int(page.get("totalFound", 0)):
                    break
