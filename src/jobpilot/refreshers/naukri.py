"""Daily Naukri profile refresh.

Naukri's recruiter search sorts heavily on profile freshness, so re-uploading
the resume (or editing the resume headline) bumps you back toward the top. This
does exactly one of those per day — nothing else.

⚠️  Automating Naukri is against its terms of use. Disabled by default.
    Log in once with:  jobpilot login naukri

config/sources.yaml:
  refreshers:
    - type: naukri
      enabled: false
      params:
        method: resume        # resume | headline
        resume_path: config/resume.pdf
        headline_suffix_pool: ["", " "]   # invisible rotation for the headline method
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from ..browser import browser_context, first_visible, human_pause, screenshot
from ..settings import ROOT
from .base import Refresher, RefreshResult, register_refresher

log = logging.getLogger(__name__)

PROFILE_URL = "https://www.naukri.com/mnjuser/profile"


@register_refresher("naukri")
class NaukriRefresher(Refresher):
    async def refresh(self, *, dry_run: bool = False) -> RefreshResult:
        method = self.params.get("method", "resume")

        async with browser_context("naukri") as ctx:
            page = await ctx.new_page()
            await page.goto(PROFILE_URL, wait_until="domcontentloaded")
            await human_pause(2.0, 4.0)

            if "login" in page.url or "nlogin" in page.url:
                return RefreshResult(
                    False, method, "Naukri session expired — run: jobpilot login naukri"
                )

            if dry_run:
                path = await screenshot(page, f"naukri-refresh-dryrun-{datetime.now():%Y%m%d}")
                return RefreshResult(True, method, "dry run: profile page reachable", path)

            if method == "resume":
                result = await self._reupload_resume(page)
            else:
                result = await self._touch_headline(page)

            result.screenshot_path = await screenshot(
                page, f"naukri-refresh-{datetime.now():%Y%m%d-%H%M}"
            )
            return result

    async def _reupload_resume(self, page) -> RefreshResult:
        raw = self.params.get("resume_path", "config/resume.pdf")
        path = Path(raw)
        if not path.is_absolute():
            path = ROOT / path
        if not path.exists():
            return RefreshResult(False, "resume", f"resume not found at {path}")

        upload = await first_visible(
            page, ["input[type=file]#attachCV", "input[type=file][name*='resume' i]"]
        )
        if upload is None:
            # the control is often hidden behind a styled button
            handle = page.locator("input[type=file]").first
            if not await handle.count():
                return RefreshResult(False, "resume", "resume upload control not found")
            upload = handle

        await upload.set_input_files(str(path))
        await human_pause(3.0, 6.0)
        return RefreshResult(True, "resume", f"re-uploaded {path.name}")

    async def _touch_headline(self, page) -> RefreshResult:
        edit = await first_visible(
            page,
            [
                "span.edit.icon:near(:text('Resume headline'))",
                "[data-testid='resumeHeadlineEdit']",
                "text=Resume headline >> xpath=../.. >> css=span.edit",
            ],
        )
        if edit is None:
            return RefreshResult(False, "headline", "resume-headline edit control not found")

        await edit.click()
        await human_pause(1.0, 2.0)

        box = await first_visible(page, ["textarea#resumeHeadlineTxt", "textarea"])
        if box is None:
            return RefreshResult(False, "headline", "headline textarea not found")

        current = (await box.input_value()).rstrip()
        await box.fill(current + " ")
        await human_pause(0.5, 1.2)
        await box.fill(current)
        await human_pause(0.5, 1.2)

        save = await first_visible(
            page, ["button:has-text('Save')", "input[type=submit][value='Save']"]
        )
        if save is None:
            return RefreshResult(False, "headline", "save button not found")
        await save.click()
        await human_pause(2.0, 4.0)
        return RefreshResult(True, "headline", "resume headline re-saved (last-active bumped)")
