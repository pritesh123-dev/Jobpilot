"""Daily LinkedIn touch.

Deliberately minimal: it verifies the session is alive and re-asserts the
"Open to work" recruiter signal. It does not post, message, or edit content —
LinkedIn's terms prohibit automated activity, and anything more than this is a
meaningful account risk for very little ranking benefit.

⚠️  Disabled by default. Log in once with:  jobpilot login linkedin
"""

from __future__ import annotations

from datetime import datetime

from ..browser import browser_context, first_visible, human_pause, screenshot
from .base import Refresher, RefreshResult, register_refresher

JOBS_PREFS = "https://www.linkedin.com/jobs/opportunities/job-opportunities/onboarding/"


@register_refresher("linkedin")
class LinkedInRefresher(Refresher):
    async def refresh(self, *, dry_run: bool = False) -> RefreshResult:
        async with browser_context("linkedin") as ctx:
            page = await ctx.new_page()
            await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
            await human_pause(2.0, 4.0)

            if "/login" in page.url or "/authwall" in page.url:
                return RefreshResult(
                    False, "session", "LinkedIn session expired — run: jobpilot login linkedin"
                )

            if dry_run:
                path = await screenshot(page, f"linkedin-refresh-dryrun-{datetime.now():%Y%m%d}")
                return RefreshResult(True, "session", "dry run: session alive", path)

            if not self.params.get("reassert_open_to_work", True):
                path = await screenshot(page, f"linkedin-refresh-{datetime.now():%Y%m%d}")
                return RefreshResult(True, "session", "session alive; no action requested", path)

            await page.goto(JOBS_PREFS, wait_until="domcontentloaded")
            await human_pause(2.0, 4.0)
            save = await first_visible(
                page, ["button:has-text('Save')", "button:has-text('Update')"]
            )
            path = await screenshot(page, f"linkedin-refresh-{datetime.now():%Y%m%d-%H%M}")
            if save is None:
                return RefreshResult(
                    True, "session", "session alive; open-to-work form not presented", path
                )
            await save.click()
            await human_pause(1.5, 3.0)
            return RefreshResult(True, "open_to_work", "re-saved job-seeking preferences", path)
