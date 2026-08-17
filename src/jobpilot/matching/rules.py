"""Deterministic pre-filter.

Runs on every discovered job before the LLM sees it. Two jobs here:
  1. hard-reject anything that violates a stated preference (free, instant)
  2. produce a cheap 0-100 signal so we only spend tokens on plausible matches
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..profile import Profile
from ..sources.base import RawJob


@dataclass(slots=True)
class RuleResult:
    score: int
    hard_reject: bool = False
    reasons: list[str] = field(default_factory=list)
    matched_skills: list[str] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)


def _contains(haystack: str, needle: str) -> bool:
    """Word-boundary match so 'go' doesn't match 'algorithm'."""
    return re.search(rf"(?<![a-z0-9+#]){re.escape(needle.lower())}(?![a-z0-9+#])", haystack) is not None


def evaluate(job: RawJob, profile: Profile) -> RuleResult:
    prefs = profile.preferences
    skills = profile.skills
    title = (job.title or "").lower()
    company = (job.company or "").lower()
    location = (job.location or "").lower()
    body = f"{title}\n{job.description or ''}".lower()

    reasons: list[str] = []

    # --- hard rejects -----------------------------------------------------
    for bad in prefs.exclude_titles:
        if bad.lower() in title:
            return RuleResult(0, True, [f"title contains excluded term '{bad}'"])

    for bad in prefs.exclude_companies:
        if bad.lower() in company:
            return RuleResult(0, True, [f"company on exclusion list ('{bad}')"])

    if prefs.remote_only and not job.remote and "remote" not in location:
        return RuleResult(0, True, ["remote-only preference, posting is not remote"])

    if prefs.min_salary and job.salary_max and job.salary_max < prefs.min_salary:
        return RuleResult(
            0, True, [f"max salary {job.salary_max:,.0f} below floor {prefs.min_salary:,.0f}"]
        )

    # --- scoring ----------------------------------------------------------
    score = 0

    title_hits = [t for t in prefs.titles if t.lower() in title]
    if title_hits:
        score += 30
        reasons.append(f"title matches {title_hits[0]!r}")
    elif prefs.titles:
        # not a titled match, but keep it alive — the LLM may still see a fit
        score += 5
        reasons.append("title outside preferred list")

    seniority_hits = [s for s in prefs.seniority if s.lower() in title]
    if seniority_hits:
        score += 8
        reasons.append(f"seniority matches {seniority_hits[0]!r}")

    if skills.must_have:
        matched = [s for s in skills.must_have if _contains(body, s)]
        missing = [s for s in skills.must_have if s not in matched]
        coverage = len(matched) / len(skills.must_have)
        score += int(35 * coverage)
        reasons.append(f"{len(matched)}/{len(skills.must_have)} must-have skills present")
    else:
        matched, missing = [], []
        score += 20

    nice = [s for s in skills.nice_to_have if _contains(body, s)]
    if nice:
        score += min(12, 3 * len(nice))
        reasons.append(f"nice-to-have: {', '.join(nice[:4])}")

    avoid = [s for s in skills.avoid if _contains(body, s)]
    if avoid:
        score -= min(25, 8 * len(avoid))
        reasons.append(f"contains avoided tech: {', '.join(avoid)}")

    if job.remote:
        score += 8
        reasons.append("remote")
    elif prefs.locations and any(loc.lower() in location for loc in prefs.locations):
        score += 8
        reasons.append("location matches preference")
    elif prefs.locations and location:
        score -= 10
        reasons.append("location outside preferences")

    if prefs.min_salary and job.salary_min and job.salary_min >= prefs.min_salary:
        score += 7
        reasons.append("salary floor met")

    if not job.description or len(job.description) < 200:
        score -= 5
        reasons.append("thin job description")

    return RuleResult(
        score=max(0, min(100, score)),
        hard_reject=False,
        reasons=reasons,
        matched_skills=matched,
        missing_skills=missing,
    )
