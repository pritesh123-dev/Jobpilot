"""Per-ATS field maps.

Each class is a thin subclass of the shared form engine. Adding support for a
new ATS is normally just another class in this file — selectors, portal name,
done.
"""

from __future__ import annotations

from typing import ClassVar

from .base import register_applier
from .playwright_form import PlaywrightFormApplier


@register_applier("greenhouse")
class GreenhouseApplier(PlaywrightFormApplier):
    PORTAL = "greenhouse"
    FIELD_MAP: ClassVar[dict[str, list[str]]] = {
        "first_name": ["#first_name", "input[name='first_name']", "input[autocomplete='given-name']"],
        "last_name": ["#last_name", "input[name='last_name']", "input[autocomplete='family-name']"],
        "email": ["#email", "input[name='email']", "input[type='email']"],
        "phone": ["#phone", "input[name='phone']", "input[type='tel']"],
        "linkedin": ["input[name*='linkedin' i]", "input[id*='linkedin' i]"],
        "portfolio": ["input[name*='website' i]", "input[id*='website' i]"],
        "cover_letter_text": ["#cover_letter_text", "textarea[name*='cover' i]"],
    }
    RESUME_SELECTORS: ClassVar[list[str]] = [
        "input#resume",
        "input[name='resume']",
        "input[type=file][id*='resume' i]",
        "input[type=file]",
    ]


@register_applier("lever")
class LeverApplier(PlaywrightFormApplier):
    PORTAL = "lever"
    FIELD_MAP: ClassVar[dict[str, list[str]]] = {
        "full_name": ["input[name='name']", "#name"],
        "email": ["input[name='email']", "#email"],
        "phone": ["input[name='phone']", "#phone"],
        "location": ["input[name='location']", "#location"],
        "linkedin": ["input[name*='urls[LinkedIn]']", "input[name*='linkedin' i]"],
        "github": ["input[name*='urls[GitHub]']", "input[name*='github' i]"],
        "portfolio": ["input[name*='urls[Portfolio]']", "input[name*='portfolio' i]"],
        "cover_letter_text": ["textarea[name='comments']", "textarea[name*='cover' i]"],
    }
    RESUME_SELECTORS: ClassVar[list[str]] = [
        "input[name='resume']",
        "input[type=file]",
    ]


@register_applier("ashby")
class AshbyApplier(PlaywrightFormApplier):
    PORTAL = "ashby"
    FIELD_MAP: ClassVar[dict[str, list[str]]] = {
        "full_name": ["input[name='_systemfield_name']", "input[aria-label='Name']"],
        "email": ["input[name='_systemfield_email']", "input[type='email']"],
        "phone": ["input[name='_systemfield_phone']", "input[type='tel']"],
        "linkedin": ["input[name*='linkedin' i]"],
        "github": ["input[name*='github' i]"],
    }
    RESUME_SELECTORS: ClassVar[list[str]] = [
        "input[name='_systemfield_resume']",
        "input[type=file]",
    ]


@register_applier("workable_form")
class WorkableApplier(PlaywrightFormApplier):
    PORTAL = "workable"
    FIELD_MAP: ClassVar[dict[str, list[str]]] = {
        "first_name": ["input[name='firstname']", "#firstname"],
        "last_name": ["input[name='lastname']", "#lastname"],
        "email": ["input[name='email']", "#email"],
        "phone": ["input[name='phone']", "#phone"],
        "cover_letter_text": ["textarea[name='cover_letter']"],
    }


@register_applier("linkedin_easyapply")
class LinkedInEasyApplyApplier(PlaywrightFormApplier):
    """Assist-only by design: fills the Easy Apply modal, never presses submit.

    LinkedIn's terms prohibit automated applications, and their anti-automation
    systems act on accounts that submit programmatically. This applier stops at
    the review step and hands you a filled form.
    """

    PORTAL = "linkedin"
    can_submit = False
    FIELD_MAP: ClassVar[dict[str, list[str]]] = {
        "email": ["input[type='email']"],
        "phone": ["input[type='tel']", "input[id*='phoneNumber' i]"],
    }
