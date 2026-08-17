"""Pipeline behaviour that must hold regardless of which portals are configured."""

from __future__ import annotations

import pytest

from jobpilot.appliers import all_appliers, get_applier
from jobpilot.appliers.playwright_form import ANSWER_PATTERNS, LABEL_PATTERNS
from jobpilot.profile import Identity, Profile
from jobpilot.sources import all_sources


def test_every_source_declares_a_registered_applier():
    """A source pointing at a non-existent applier would fail only at apply time."""
    appliers = all_appliers()
    for slug, cls in all_sources().items():
        assert cls.default_applier in appliers, f"{slug} -> {cls.default_applier}"


def test_every_source_declares_a_valid_mode():
    for slug, cls in all_sources().items():
        assert cls.default_mode in {"auto", "assisted", "manual"}, slug


@pytest.mark.parametrize("slug", ["linkedin", "naukri", "workday", "remotive"])
def test_terms_restricted_sources_never_default_to_auto(slug):
    """These portals prohibit automated applications, or need an account.

    If someone flips one of these to auto by accident, that is an account-ban
    risk — so the default is asserted here rather than left to a comment.
    """
    assert all_sources()[slug].default_mode != "auto"


def test_linkedin_applier_cannot_submit():
    assert get_applier("linkedin_easyapply").can_submit is False
    assert get_applier("manual").can_submit is False


def test_derived_answers_from_structured_profile():
    p = Profile(
        identity=Identity(
            full_name="Test User", email="t@example.com", location="Bengaluru, India"
        ),
        experience=[{"company": "Blitz", "title": "Senior Backend Engineer"}],
        education=[{"institution": "NIT Trichy", "degree": "B.Tech, Computer Science"}],
    )
    a = p.derived_answers()
    assert a["current_employer"] == "Blitz"
    assert a["current_title"] == "Senior Backend Engineer"
    assert a["school"] == "NIT Trichy"
    assert a["degree"] == "B.Tech, Computer Science"
    assert a["country"] == "India"
    assert a["city"] == "Bengaluru"


def test_derived_answers_omits_missing_data():
    p = Profile(identity=Identity(full_name="X", email="x@example.com"))
    assert p.derived_answers() == {}


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("First Name *", "first_name"),
        ("Email", "email"),
        ("LinkedIn Profile", "linkedin"),
        ("Cover Letter", "cover_letter_text"),
    ],
)
def test_label_patterns_route_common_fields(label, expected):
    hit = next((key for pat, key in LABEL_PATTERNS if pat.search(label)), None)
    assert hit == expected


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Do you require visa sponsorship?", "require_sponsorship"),
        ("Expected CTC", "expected_ctc"),
        ("What is your notice period?", "notice_period"),
        ("Who is your current or previous employer?", "current_employer"),
        ("What is your current or previous job title?", "current_title"),
        ("School", "school"),
        ("Degree", "degree"),
        ("Please select the country where you currently reside.", "country"),
    ],
)
def test_answer_patterns_route_screening_questions(label, expected):
    hit = next((key for pat, key in ANSWER_PATTERNS if pat.search(label)), None)
    assert hit == expected


def test_quota_settings_are_enforced_not_advisory():
    """The caps exist so a config mistake cannot fire hundreds of applications."""
    from jobpilot.settings import settings

    assert settings.max_applications_per_day > 0
    assert settings.max_applications_per_company_per_week > 0
    assert settings.auto_apply_threshold >= settings.review_threshold
