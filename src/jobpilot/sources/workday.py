"""Workday (CXS) career sites — the endpoint every enterprise careers page uses.

Find the three params by opening the company's careers page and watching the
POST to /wday/cxs/... in devtools. Example for a site at
https://acme.wd1.myworkdayjobs.com/en-US/External:
    host: acme.wd1.myworkdayjobs.com
    tenant: acme
    site: External

config/sources.yaml:
  - type: workday
    name: acme
    params:
      host: acme.wd1.myworkdayjobs.com
      tenant: acme
      site: External
      company: Acme
      search_text: "software engineer"
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from ..http import client, html_to_text, post_json
from .base import RawJob, SourceAdapter, register_source

LIST = "https://{host}/wday/cxs/{tenant}/{site}/jobs"
DETAIL = "https://{host}/wday/cxs/{tenant}/{site}{path}"


@register_source("workday")
class WorkdaySource(SourceAdapter):
    # Workday applications need an account per tenant, so we never auto-submit.
    default_applier = "manual"
    default_mode = "assisted"

    async def discover(self) -> AsyncIterator[RawJob]:
        host = self.params["host"]
        tenant = self.params["tenant"]
        site = self.params["site"]
        company = self.params.get("company") or tenant.title()
        search_text = self.params.get("search_text", "")
        page_size = int(self.params.get("page_size", 20))
        max_pages = int(self.params.get("max_pages", 5))
        fetch_detail = bool(self.params.get("fetch_detail", True))

        url = LIST.format(host=host, tenant=tenant, site=site)
        async with client() as c:
            offset = 0
            for _ in range(max_pages):
                body = {
                    "appliedFacets": self.params.get("applied_facets", {}),
                    "limit": page_size,
                    "offset": offset,
                    "searchText": search_text,
                }
                page = await post_json(
                    c, url, body, headers={"Content-Type": "application/json"}
                )
                postings = page.get("jobPostings") or []
                if not postings:
                    break

                for post in postings:
                    path = post.get("externalPath", "")
                    public_url = f"https://{host}/en-US/{site}{path}"
                    description = ""
                    if fetch_detail and path:
                        try:
                            detail = (
                                await c.get(DETAIL.format(host=host, tenant=tenant,
                                                          site=site, path=path))
                            ).json()
                            description = html_to_text(
                                (detail.get("jobPostingInfo") or {}).get("jobDescription")
                            )
                        except Exception:
                            description = ""

                    yield RawJob(
                        company=company,
                        title=post.get("title", ""),
                        url=public_url,
                        apply_url=public_url,
                        external_id=post.get("bulletFields", [""])[0] or path,
                        location=post.get("locationsText", "") or "",
                        remote="remote" in (post.get("locationsText", "") or "").lower(),
                        description=description,
                        raw=post,
                    )

                offset += len(postings)
                if offset >= int(page.get("total", 0)):
                    break
