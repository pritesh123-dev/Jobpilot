"""Naukri job discovery via an authenticated browser session.

⚠️  Naukri's terms prohibit automated access. Disabled by default, ships in
    *assisted* mode (discovers + ranks, never auto-submits), and paces itself.
    Enabling it is your call.

Log in once with:  jobpilot login naukri

config/sources.yaml:
  - type: naukri
    enabled: false
    params:
      keywords: ["python developer", "backend engineer"]
      location: "bangalore"
      experience: 5          # years
      max_pages: 2
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from ..browser import browser_context, human_pause
from ..http import html_to_text
from .base import RawJob, SourceAdapter, register_source


def _slug(text: str) -> str:
    return "-".join(text.lower().split())


@register_source("naukri")
class NaukriSource(SourceAdapter):
    default_applier = "manual"
    default_mode = "assisted"
    uses_browser = True

    def _search_urls(self) -> list[str]:
        loc = _slug(self.params.get("location", ""))
        exp = self.params.get("experience")
        urls = []
        for kw in self.params.get("keywords", []):
            path = f"{_slug(kw)}-jobs"
            if loc:
                path += f"-in-{loc}"
            url = f"https://www.naukri.com/{path}"
            if exp is not None:
                url += f"?experience={exp}"
            urls.append(url)
        return urls

    async def discover(self) -> AsyncIterator[RawJob]:
        max_pages = int(self.params.get("max_pages", 2))

        async with browser_context("naukri") as ctx:
            page = await ctx.new_page()
            for url in self._search_urls():
                for page_no in range(1, max_pages + 1):
                    sep = "&" if "?" in url else "?"
                    await page.goto(f"{url}{sep}pageNo={page_no}", wait_until="domcontentloaded")
                    await human_pause(2.0, 4.0)

                    cards = page.locator("div.srp-jobtuple-wrapper, article.jobTuple")
                    count = await cards.count()
                    if count == 0:
                        break

                    for i in range(count):
                        card = cards.nth(i)
                        try:
                            link = card.locator("a.title").first
                            title = (await link.inner_text()).strip()
                            job_url = (await link.get_attribute("href") or "").split("?")[0]
                            company = (
                                await card.locator("a.comp-name, a.subTitle").first.inner_text()
                            ).strip()
                            location = (
                                await card.locator("span.locWdth, li.location").first.inner_text()
                            ).strip()
                            summary = ""
                            desc = card.locator("span.job-desc, li.job-description")
                            if await desc.count():
                                summary = html_to_text(await desc.first.inner_html())
                        except Exception:
                            continue

                        yield RawJob(
                            company=company,
                            title=title,
                            url=job_url,
                            apply_url=job_url,
                            external_id=job_url.rstrip("/").rsplit("/", 1)[-1],
                            location=location,
                            remote="remote" in location.lower(),
                            description=summary,
                            raw={},
                        )

                    await human_pause(3.0, 6.0)
