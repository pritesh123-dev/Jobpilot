"""Playwright session management.

One persistent browser profile per portal, stored under data/browser/<portal>.
You log in once by hand (`jobpilot login <portal>`), the cookies persist, and
every later run reuses that session instead of re-authenticating.

Note on pacing: portal automation is rate-limited and jittered deliberately.
Hammering a job portal is both rude and the fastest way to get an account
flagged. Do not lower these numbers to "make it faster".
"""

from __future__ import annotations

import asyncio
import random
from contextlib import asynccontextmanager
from pathlib import Path

from playwright.async_api import BrowserContext, Page, async_playwright

from ..settings import settings


def state_dir(portal: str) -> Path:
    p = settings.browser_state_dir / portal
    p.mkdir(parents=True, exist_ok=True)
    return p


@asynccontextmanager
async def browser_context(portal: str, headless: bool | None = None):
    """Persistent-profile context so logins survive across runs."""
    headless = settings.headless if headless is None else headless
    async with async_playwright() as pw:
        ctx: BrowserContext = await pw.chromium.launch_persistent_context(
            user_data_dir=str(state_dir(portal)),
            headless=headless,
            slow_mo=settings.slow_mo_ms,
            viewport={"width": 1440, "height": 900},
            locale="en-US",
            args=["--disable-blink-features=AutomationControlled"],
        )
        ctx.set_default_timeout(settings.nav_timeout_ms)
        try:
            yield ctx
        finally:
            await ctx.close()


async def human_pause(lo: float = 0.6, hi: float = 2.2) -> None:
    await asyncio.sleep(random.uniform(lo, hi))


async def type_like_human(page: Page, selector: str, text: str) -> None:
    await page.click(selector)
    await page.fill(selector, "")
    for chunk in text:
        await page.type(selector, chunk, delay=random.uniform(25, 90))
    await human_pause(0.2, 0.6)


async def first_visible(page: Page, selectors: list[str]):
    """Return the first locator in `selectors` that is actually on screen."""
    for sel in selectors:
        loc = page.locator(sel).first
        try:
            if await loc.count() and await loc.is_visible():
                return loc
        except Exception:
            continue
    return None


async def screenshot(page: Page, name: str) -> str:
    path = settings.artifacts_dir / f"{name}.png"
    try:
        await page.screenshot(path=str(path), full_page=True)
        return str(path)
    except Exception:
        return ""
