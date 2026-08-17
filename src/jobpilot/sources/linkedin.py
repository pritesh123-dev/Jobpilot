"""LinkedIn job discovery via an authenticated browser session.

⚠️  LinkedIn's User Agreement prohibits automated scraping. This adapter is
    disabled by default and ships in *assisted* mode: it discovers and ranks
    postings, but never submits an application without your approval. It also
    paces itself heavily (a handful of pages, human-like delays) rather than
    crawling. Turn it on knowing the account risk is yours.

Log in once with:  jobpilot login linkedin

config/sources.yaml:
  - type: linkedin
    enabled: false
    params:
      keywords: ["backend engineer", "platform engineer"]
      location: "India"
      time_posted: r86400      # seconds; r86400 = last 24h
      max_pages: 2
      easy_apply_only: true
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from urllib.parse import urlencode

from ..browser import browser_context, human_pause
from ..http import html_to_text
from .base import RawJob, SourceAdapter, register_source

SEARCH = "https://www.linkedin.com/jobs/search/?"


@register_source("linkedin")
class LinkedInSource(SourceAdapter):
    default_applier = "linkedin_easyapply"
    default_mode = "assisted"          # never auto-submits
    uses_browser = True

    def _search_urls(self) -> list[str]:
        urls = []
        for kw in self.params.get("keywords", []):
            q = {
                "keywords": kw,
                "location": self.params.get("location", ""),
                "f_TPR": self.params.get("time_posted", "r86400"),
                "sortBy": "DD",
            }
            if self.params.get("easy_apply_only", True):
                q["f_AL"] = "true"
            if self.params.get("remote_only"):
                q["f_WT"] = "2"
            urls.append(SEARCH + urlencode({k: v for k, v in q.items() if v}))
        return urls

    async def discover(self) -> AsyncIterator[RawJob]:
        max_pages = int(self.params.get("max_pages", 2))

        async with browser_context("linkedin") as ctx:
            page = await ctx.new_page()
            for url in self._search_urls():
                for page_no in range(max_pages):
                    await page.goto(f"{url}&start={page_no * 25}", wait_until="domcontentloaded")
                    await human_pause(2.0, 4.0)

                    if "/authwall" in page.url or "/login" in page.url:
                        raise RuntimeError(
                            "LinkedIn session expired. Run: jobpilot login linkedin"
                        )

                    cards = page.locator("div.job-card-container, li.jobs-search-results__list-item")
                    count = await cards.count()
                    if count == 0:
                        break

                    for i in range(count):
                        card = cards.nth(i)
                        try:
                            await card.click()
                            await human_pause(1.2, 2.6)

                            title = (await card.locator("a.job-card-list__title").inner_text()).strip()
                            company = (
                                await card.locator(
                                    ".job-card-container__primary-description, "
                                    ".artdeco-entity-lockup__subtitle"
                                ).first.inner_text()
                            ).strip()
                            location = (
                                await card.locator(
                                    ".job-card-container__metadata-item"
                                ).first.inner_text()
                            ).strip()
                            href = await card.locator("a.job-card-list__title").get_attribute("href")
                            job_url = f"https://www.linkedin.com{href.split('?')[0]}" if href else ""
                            job_id = job_url.rstrip("/").rsplit("/", 1)[-1]

                            body = ""
                            pane = page.locator("#job-details, .jobs-description__content")
                            if await pane.count():
                                body = html_to_text(await pane.first.inner_html())
                        except Exception:
                            continue

                        yield RawJob(
                            company=company,
                            title=title,
                            url=job_url,
                            apply_url=job_url,
                            external_id=job_id,
                            location=location,
                            remote="remote" in location.lower(),
                            description=body,
                            raw={"easy_apply": bool(self.params.get("easy_apply_only", True))},
                        )

                    await human_pause(3.0, 6.0)
