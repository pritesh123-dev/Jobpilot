"""Generic Playwright form-filling engine.

Most ATS application forms are the same twelve fields in a different skin. This
applier fills them in two passes:

  1. **Declarative pass** — a per-ATS `FIELD_MAP` of CSS selectors. Subclasses
     override just the map; the engine is shared.
  2. **Heuristic pass** — for anything the map missed, read each control's own
     label/placeholder/aria-label and match it against `LABEL_PATTERNS`. This is
     what lets an unmapped ATS still work.

Anything still unfilled and marked required stops the run and hands the
application back to you rather than submitting a half-empty form.
"""

from __future__ import annotations

import contextlib
import logging
import re
from typing import ClassVar

from playwright.async_api import Page

from ..browser import browser_context, human_pause, screenshot
from ..documents import slugify
from .base import ApplicationPayload, ApplicationResult, Applier, register_applier

log = logging.getLogger(__name__)

#: label regex -> attribute on ApplicationPayload (or a key in payload.answers)
LABEL_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bfirst\s*name\b", re.I), "first_name"),
    (re.compile(r"\blast\s*name|surname|family name\b", re.I), "last_name"),
    (re.compile(r"\b(full|your)\s*name\b|^name$", re.I), "full_name"),
    (re.compile(r"\be-?mail\b", re.I), "email"),
    (re.compile(r"\bphone|mobile|contact number\b", re.I), "phone"),
    (re.compile(r"\blinked\s*-?in\b", re.I), "linkedin"),
    (re.compile(r"\bgithub\b", re.I), "github"),
    (re.compile(r"\bportfolio|personal (web)?site|website\b", re.I), "portfolio"),
    (re.compile(r"\b(city|location|where are you based)\b", re.I), "location"),
    (re.compile(r"\bcover letter\b", re.I), "cover_letter_text"),
]

#: label regex -> key in profile.screening (routed through payload.answers)
ANSWER_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"authoriz|authoris|right to work|work permit", re.I), "work_authorization"),
    (re.compile(r"sponsor", re.I), "require_sponsorship"),
    (re.compile(r"years? of (relevant )?experience|total experience", re.I), "years_of_experience"),
    (re.compile(r"current (ctc|salary|compensation)", re.I), "current_ctc"),
    (re.compile(r"expected (ctc|salary|compensation)|salary expectation", re.I), "expected_ctc"),
    (re.compile(r"notice period|when can you (start|join)|availability", re.I), "notice_period"),
    (re.compile(r"relocat", re.I), "willing_to_relocate"),
    (re.compile(r"\bgender\b", re.I), "gender"),
    (re.compile(r"race|ethnic", re.I), "ethnicity"),
    (re.compile(r"veteran", re.I), "veteran_status"),
    (re.compile(r"disab", re.I), "disability_status"),
    # derived from structured profile data — see Profile.derived_answers()
    (re.compile(r"(current|previous|most recent).*(employer|company)", re.I), "current_employer"),
    (re.compile(r"(current|previous|most recent).*(job )?title|^title$", re.I), "current_title"),
    (re.compile(r"\bschool|university|college|institution\b", re.I), "school"),
    (re.compile(r"\bdegree|qualification\b", re.I), "degree"),
    (re.compile(r"\bcountry\b", re.I), "country"),
]

#: clicked when the landing page is a description, not a form
APPLY_SELECTORS = [
    "a:has-text('Apply for this role')",
    "button:has-text('Apply for this role')",
    "a:has-text('Apply now')",
    "button:has-text('Apply now')",
    "a#apply_button",
    "a[href*='application']",
    "a[href*='/apply']",
    "button:has-text('Apply')",
    "a:has-text('Apply')",
]

#: presence of >= 2 of these means we are looking at an application form
FORM_MARKERS = [
    "input[type=file]",
    "input[name*='first_name' i], input[id*='first_name' i]",
    "input[name*='last_name' i], input[id*='last_name' i]",
    "input[type=email], input[name*='email' i]",
    "form[action*='application' i], #application_form, #application",
    "input[name='resume'], input[id*='resume' i]",
]

SUBMIT_SELECTORS = [
    "button#submit_app",
    "button[type=submit]:has-text('Submit')",
    "input[type=submit][value*='Submit' i]",
    "button:has-text('Submit application')",
    "button:has-text('Submit Application')",
    "button:has-text('Send application')",
    "button:has-text('Apply')",
]

CONFIRMATION_MARKERS = [
    "text=/thank you for applying/i",
    "text=/application (has been )?(received|submitted)/i",
    # both apostrophe forms appear on real confirmation pages
    "text=/we(\u2019|')?ve received your application/i",
    "text=/your application was submitted/i",
]


def _value_for(payload: ApplicationPayload, key: str) -> str:
    if hasattr(payload, key):
        return str(getattr(payload, key) or "")
    return str(payload.answers.get(key, "") or "")


@register_applier("playwright_form")
class PlaywrightFormApplier(Applier):
    """Selector map is empty here; subclasses fill it in for a specific ATS."""

    uses_browser = True
    can_submit = True

    #: payload attribute / answers key -> candidate CSS selectors
    FIELD_MAP: ClassVar[dict[str, list[str]]] = {}
    RESUME_SELECTORS: ClassVar[list[str]] = ["input[type=file]"]
    #: portal name for the persistent browser profile
    PORTAL: ClassVar[str] = "ats"

    # ------------------------------------------------------- reaching the form

    async def _marker_count(self, root) -> int:
        found = 0
        for sel in FORM_MARKERS:
            try:
                if await root.locator(sel).first.count():
                    found += 1
            except Exception:
                continue
        return found

    async def _click_apply(self, page: Page) -> bool:
        """Company career pages often show a description with an Apply button."""
        for sel in APPLY_SELECTORS:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    await loc.scroll_into_view_if_needed()
                    await human_pause(0.4, 1.0)
                    await loc.click()
                    return True
            except Exception:
                continue
        return False

    async def _form_root(self, page: Page):
        """Find the Page or Frame that actually holds the form.

        Handles the three real-world shapes: the form is on the page; the form
        is one click away behind an Apply button; the form is inside an embedded
        ATS iframe (Greenhouse/Lever embeds on company career sites).
        """
        if await self._marker_count(page) >= 2:
            return page

        for frame in page.frames:
            if frame is page.main_frame:
                continue
            try:
                if await self._marker_count(frame) >= 2:
                    return frame
            except Exception:
                continue

        if await self._click_apply(page):
            await human_pause(2.0, 4.0)
            with contextlib.suppress(Exception):
                await page.wait_for_load_state("domcontentloaded", timeout=15_000)
            if await self._marker_count(page) >= 2:
                return page
            for frame in page.frames:
                if frame is page.main_frame:
                    continue
                try:
                    if await self._marker_count(frame) >= 2:
                        return frame
                except Exception:
                    continue
        return None

    # ------------------------------------------------------------------ fill

    async def _fill_declared(self, page, payload: ApplicationPayload) -> set[str]:
        filled: set[str] = set()
        for key, selectors in self.FIELD_MAP.items():
            value = _value_for(payload, key)
            if not value:
                continue
            for sel in selectors:
                loc = page.locator(sel).first
                try:
                    if await loc.count() and await loc.is_visible():
                        await loc.fill(value)
                        filled.add(sel)
                        await human_pause(0.15, 0.45)
                        break
                except Exception:
                    continue
        return filled

    async def _label_text(self, root, handle) -> str:
        """Best-effort label for one control."""
        try:
            return await root.evaluate(
                """(el) => {
                    const byFor = el.id
                        ? document.querySelector(`label[for="${CSS.escape(el.id)}"]`)
                        : null;
                    const wrapper = el.closest('label');
                    // A container's label only describes this control when the
                    // container holds exactly one control — otherwise sibling
                    // fields all inherit the same wrong label.
                    const group = el.closest(
                        '.field,.form-group,fieldset,[class*=question],[class*=Field]'
                    );
                    let groupLabel = null;
                    if (group) {
                        const controls = group.querySelectorAll(
                            'input:not([type=hidden]),textarea,select'
                        );
                        if (controls.length === 1) {
                            groupLabel = group.querySelector('label,legend');
                        }
                    }
                    return (
                        (byFor && byFor.innerText) ||
                        (wrapper && wrapper.innerText) ||
                        (groupLabel && groupLabel.innerText) ||
                        el.getAttribute('aria-label') ||
                        el.getAttribute('placeholder') ||
                        el.getAttribute('name') ||
                        ''
                    ).trim().replace(/\\s*\\*\\s*$/, '');
                }""",
                handle,
            )
        except Exception:
            return ""

    async def _fill_heuristic(self, root, payload: ApplicationPayload) -> list[str]:
        """Fill whatever the declarative pass missed; return unanswered required labels."""
        unanswered: list[str] = []
        controls = await root.query_selector_all(
            "input:not([type=hidden]):not([type=file]):not([type=submit]), textarea, select"
        )

        for el in controls:
            try:
                if not await el.is_visible() or not await el.is_editable():
                    continue
                tag = (await el.evaluate("e => e.tagName")).lower()
                current = await el.evaluate("e => e.value || ''")
                required = await el.evaluate(
                    "e => e.required || e.getAttribute('aria-required') === 'true'"
                )
                if current.strip():
                    continue

                label = await self._label_text(root, el)
                if not label:
                    continue

                value = ""
                for pattern, key in LABEL_PATTERNS:
                    if pattern.search(label):
                        value = _value_for(payload, key)
                        break
                if not value:
                    for pattern, key in ANSWER_PATTERNS:
                        if pattern.search(label):
                            value = payload.answers.get(key, "")
                            break
                if not value:
                    # exact-question match from the LLM-generated answer set
                    value = payload.answers.get(label.strip(), "")

                if not value:
                    if required:
                        unanswered.append(label.strip()[:200])
                    continue

                if tag == "select":
                    if not await self._select_option(el, value) and required:
                        unanswered.append(f"{label.strip()[:180]} (no matching option)")
                else:
                    await el.fill(value)
                await human_pause(0.15, 0.4)
            except Exception:
                continue

        # one entry per distinct question, even when several controls share a label
        seen, unique = set(), []
        for label in unanswered:
            if label.lower() not in seen:
                seen.add(label.lower())
                unique.append(label)
        return unique

    async def _select_option(self, el, value: str) -> bool:
        """Pick the closest option by label; dropdowns rarely match exactly."""
        try:
            options = await el.evaluate(
                "e => Array.from(e.options).map(o => ({v: o.value, t: o.text}))"
            )
        except Exception:
            return False
        wanted = value.strip().lower()
        for opt in options:
            if opt["t"].strip().lower() == wanted:
                await el.select_option(value=opt["v"])
                return True
        for opt in options:
            if wanted and (wanted in opt["t"].lower() or opt["t"].lower() in wanted):
                await el.select_option(value=opt["v"])
                return True
        return False

    async def _upload_resume(self, root, payload: ApplicationPayload) -> bool:
        if not payload.resume_path or not payload.resume_path.exists():
            return False
        for sel in self.RESUME_SELECTORS:
            loc = root.locator(sel).first
            try:
                if await loc.count():
                    await loc.set_input_files(str(payload.resume_path))
                    await human_pause(1.0, 2.0)
                    return True
            except Exception:
                continue
        return False

    # ----------------------------------------------------------------- apply

    async def probe_questions(self, payload: ApplicationPayload) -> list[str]:
        """Open the form and read its custom questions without filling anything."""
        questions: list[str] = []
        async with browser_context(self.PORTAL) as ctx:
            page = await ctx.new_page()
            await page.goto(payload.apply_url or payload.job_url, wait_until="domcontentloaded")
            await human_pause(1.5, 3.0)
            root = await self._form_root(page)
            if root is None:
                return []
            controls = await root.query_selector_all(
                "input:not([type=hidden]):not([type=file]), textarea, select"
            )
            for el in controls:
                try:
                    if await el.is_visible():
                        label = await self._label_text(root, el)
                        if label and len(label) > 4:
                            questions.append(label.strip()[:250])
                except Exception:
                    continue
        seen, out = set(), []
        for q in questions:
            if q.lower() not in seen:
                seen.add(q.lower())
                out.append(q)
        return out

    async def apply(
        self, payload: ApplicationPayload, *, dry_run: bool = False
    ) -> ApplicationResult:
        shot_name = slugify(payload.company, payload.title, self.slug)

        async with browser_context(self.PORTAL) as ctx:
            page = await ctx.new_page()
            try:
                await page.goto(
                    payload.apply_url or payload.job_url, wait_until="domcontentloaded"
                )
            except Exception as exc:
                return ApplicationResult(False, "failed", f"could not open form: {exc}")

            await human_pause(1.5, 3.0)
            await self._dismiss_overlays(page)

            root = await self._form_root(page)
            if root is None:
                path = await screenshot(page, f"{shot_name}-no-form")
                return ApplicationResult(
                    False,
                    "needs_human",
                    "no application form found — the posting may be closed, "
                    "gated behind a login, or hosted somewhere this applier "
                    "does not recognise",
                    path,
                )

            await self._fill_declared(root, payload)
            uploaded = await self._upload_resume(root, payload)
            unanswered = await self._fill_heuristic(root, payload)

            if not uploaded:
                unanswered.append("resume upload field not found")

            if unanswered:
                path = await screenshot(page, f"{shot_name}-needs-human")
                return ApplicationResult(
                    False,
                    "needs_human",
                    f"{len(unanswered)} field(s) could not be answered automatically",
                    path,
                    unanswered,
                )

            if dry_run or not self.can_submit:
                path = await screenshot(page, f"{shot_name}-dry-run")
                return ApplicationResult(
                    True, "needs_human", "form filled; submission left to you", path
                )

            submitted = await self._click_submit(root)
            if not submitted:
                path = await screenshot(page, f"{shot_name}-no-submit")
                return ApplicationResult(False, "needs_human", "submit button not found", path)

            await human_pause(2.5, 5.0)
            confirmed = await self._confirmed(page)
            path = await screenshot(page, f"{shot_name}-{'submitted' if confirmed else 'unconfirmed'}")
            if confirmed:
                return ApplicationResult(True, "submitted", "confirmation detected", path)
            return ApplicationResult(
                False, "needs_human", "submitted but no confirmation detected — verify", path
            )

    async def _dismiss_overlays(self, page: Page) -> None:
        for sel in [
            "button:has-text('Accept all')",
            "button:has-text('Accept cookies')",
            "button#onetrust-accept-btn-handler",
            "[aria-label='Close'] >> visible=true",
        ]:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    await loc.click(timeout=3000)
                    await human_pause(0.4, 1.0)
            except Exception:
                continue

    async def _click_submit(self, root) -> bool:
        for sel in SUBMIT_SELECTORS:
            try:
                loc = root.locator(sel).first
                if await loc.count() and await loc.is_visible() and await loc.is_enabled():
                    await loc.scroll_into_view_if_needed()
                    await human_pause(0.5, 1.2)
                    await loc.click()
                    return True
            except Exception:
                continue
        return False

    async def _confirmed(self, page: Page) -> bool:
        for sel in CONFIRMATION_MARKERS:
            try:
                if await page.locator(sel).first.count():
                    return True
            except Exception:
                continue
        return "confirmation" in page.url.lower() or "thanks" in page.url.lower()
