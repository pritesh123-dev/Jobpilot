"""Recruitee careers sites.

Public endpoint, no auth:
  https://{company}.recruitee.com/api/offers/

config/sources.yaml:
  - type: recruitee
    name: acme
    params: {subdomain: acme, company: Acme}
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime

from ..http import client, get_json, html_to_text
from .base import RawJob, SourceAdapter, register_source

API = "https://{sub}.recruitee.com/api/offers/"


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


@register_source("recruitee")
class RecruiteeSource(SourceAdapter):
    default_applier = "playwright_form"
    default_mode = "auto"

    async def discover(self) -> AsyncIterator[RawJob]:
        sub = self.params["subdomain"]
        company = self.params.get("company") or sub.title()
        async with client() as c:
            data = await get_json(c, API.format(sub=sub))

        for offer in data.get("offers", []):
            where = ", ".join(
                x for x in (offer.get("city"), offer.get("state_code"), offer.get("country")) if x
            )
            url = offer.get("careers_url") or offer.get("careers_apply_url") or ""
            yield RawJob(
                company=company,
                title=offer.get("title", ""),
                url=url,
                apply_url=offer.get("careers_apply_url") or url,
                external_id=str(offer.get("id", "")),
                location=where or (offer.get("location") or ""),
                remote=bool(offer.get("remote")),
                employment_type=offer.get("employment_type_code", "") or "",
                description=html_to_text(
                    (offer.get("description") or "") + (offer.get("requirements") or "")
                ),
                posted_at=_dt(offer.get("published_at")),
                raw=offer,
            )
