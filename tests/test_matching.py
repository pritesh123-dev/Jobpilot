"""Rule-filter tests. These run with no API key and no network."""

from __future__ import annotations

import pytest

from jobpilot.matching.rules import evaluate
from jobpilot.profile import Identity, Preferences, Profile, Skills
from jobpilot.sources.base import RawJob


@pytest.fixture
def profile() -> Profile:
    return Profile(
        identity=Identity(full_name="Test User", email="t@example.com"),
        preferences=Preferences(
            titles=["backend engineer", "platform engineer"],
            exclude_titles=["intern", "sales"],
            locations=["Bengaluru", "Remote"],
            exclude_companies=["BadCorp"],
            min_salary=3_000_000,
            seniority=["senior"],
        ),
        skills=Skills(
            must_have=["python", "postgresql", "kubernetes"],
            nice_to_have=["go", "kafka"],
            avoid=["php"],
        ),
    )


def job(**kw) -> RawJob:
    base = {
        "company": "GoodCorp",
        "title": "Senior Backend Engineer",
        "url": "https://example.com/1",
        "location": "Bengaluru",
        "description": "We use Python, PostgreSQL and Kubernetes on AWS. Go is a plus.",
    }
    return RawJob(**{**base, **kw})


def test_strong_match_scores_high(profile):
    r = evaluate(job(), profile)
    assert not r.hard_reject
    assert r.score >= 70
    assert set(r.matched_skills) == {"python", "postgresql", "kubernetes"}


def test_excluded_title_is_hard_rejected(profile):
    r = evaluate(job(title="Backend Engineering Intern"), profile)
    assert r.hard_reject and r.score == 0


def test_excluded_company_is_hard_rejected(profile):
    r = evaluate(job(company="BadCorp"), profile)
    assert r.hard_reject


def test_remote_only_rejects_onsite(profile):
    profile.preferences.remote_only = True
    assert evaluate(job(location="Pune", remote=False), profile).hard_reject
    assert not evaluate(job(location="Anywhere", remote=True), profile).hard_reject


def test_salary_ceiling_below_floor_is_rejected(profile):
    r = evaluate(job(salary_max=1_500_000, salary_currency="INR"), profile)
    assert r.hard_reject


def test_avoided_tech_penalised(profile):
    good = evaluate(job(), profile).score
    bad = evaluate(job(description="PHP and WordPress shop, some Python."), profile).score
    assert bad < good


def test_word_boundary_avoids_substring_false_positives(profile):
    """'go' must not match inside 'algorithm' / 'mongodb'."""
    r = evaluate(
        job(description="Algorithms and MongoDB experience required. Python, PostgreSQL, Kubernetes."),
        profile,
    )
    assert "go" not in [s.lower() for s in r.matched_skills]


def test_missing_skills_reported(profile):
    r = evaluate(job(description="Python only shop."), profile)
    assert set(r.missing_skills) == {"postgresql", "kubernetes"}


def test_fingerprint_dedupes_same_role_across_sources():
    a = job()
    b = job(url="https://other.example/9")
    assert a.fingerprint() == b.fingerprint()
    assert job(title="Staff Backend Engineer").fingerprint() != a.fingerprint()
