"""Claude-backed fit scoring and document tailoring.

Design notes:
  * The candidate profile is the *stable* prefix of every prompt and carries a
    cache breakpoint, so repeated scoring calls read the profile from cache
    instead of re-billing it. The job posting goes after the breakpoint.
  * Scoring runs at low effort (it is a judgement call over a short document);
    tailoring runs at medium. Both use the same model.
  * Structured output is enforced with `messages.parse` + a Pydantic schema, so
    there is no JSON parsing or retry loop to maintain.
"""

from __future__ import annotations

import logging
from functools import lru_cache

import anthropic
from pydantic import BaseModel, Field

from ..profile import Profile
from ..settings import settings
from ..sources.base import RawJob

log = logging.getLogger(__name__)


class FitAssessment(BaseModel):
    score: int = Field(description="Fit for this candidate, 0-100.")
    verdict: str = Field(description="One of: strong, good, marginal, poor.")
    summary: str = Field(description="Two sentences on why this score.")
    strengths: list[str] = Field(description="Concrete overlaps between profile and posting.")
    gaps: list[str] = Field(description="Requirements the candidate does not clearly meet.")
    dealbreakers: list[str] = Field(
        description="Hard blockers, e.g. required clearance, wrong country, "
        "seniority mismatch. Empty list if none."
    )
    tailoring_hints: list[str] = Field(
        description="What to emphasise if the candidate applies."
    )


class TailoredApplication(BaseModel):
    resume_markdown: str = Field(
        description="Full tailored resume in Markdown. Reorders and rephrases "
        "existing material only — never invents experience."
    )
    cover_letter_markdown: str = Field(description="Cover letter, 200-320 words, Markdown.")
    headline: str = Field(description="One-line positioning statement for this role.")
    screening_answers: dict[str, str] = Field(
        description="Answers to common application questions, keyed by question text."
    )


SCORING_SYSTEM = """You screen job postings for a single candidate and decide whether \
applying is worth their time.

You will be given the candidate's profile first, then one job posting. Score the \
fit from 0-100 using this scale:
  90-100  near-perfect: they meet essentially every requirement and it advances their goals
  75-89   strong: clear match, minor gaps
  60-74   worth applying: real overlap, some stretch
  40-59   marginal: significant gaps or a preference mismatch
  0-39    poor: wrong role, wrong level, or a stated dealbreaker

Be calibrated and honest. A generous score wastes an application; a harsh one \
loses an opportunity. Weigh the candidate's stated preferences (location, remote, \
salary floor, seniority, technologies to avoid) as heavily as skill overlap — a \
technically perfect role that violates a stated preference is not a good fit.

Put anything that makes the application pointless in `dealbreakers` (wrong \
country with no relocation, security clearance the candidate lacks, a seniority \
level far off). Leave it empty when there are none."""

TAILORING_SYSTEM = """You adapt a candidate's existing resume and write a cover \
letter for one specific job posting.

Absolute rule: never invent, inflate, or imply experience the candidate does not \
have. You may reorder, re-emphasise, re-word, and select from what the profile \
states. You may not add employers, dates, degrees, certifications, or skills that \
are not in the profile. If the posting asks for something the candidate lacks, \
leave it out rather than fabricating it — do not paper over the gap.

The resume should read as the candidate's own writing, keep their factual record \
exactly, and lead with what this posting cares about. The cover letter should be \
specific to the company and role, not a template with the name swapped in.

Answer screening questions from the profile's stated answers. If a question has no \
answer in the profile, return the empty string for it rather than guessing."""


@lru_cache(maxsize=1)
def _client() -> anthropic.Anthropic:
    key = settings.anthropic_api_key or None
    return anthropic.Anthropic(api_key=key)


def _profile_block(profile: Profile) -> dict:
    """Stable, cache-breakpointed prefix. Do not interpolate per-job data here."""
    prefs = profile.preferences
    text = f"""<candidate_profile>
Name: {profile.identity.full_name}
Location: {profile.identity.location}
Headline: {profile.headline}

Summary:
{profile.summary}

Preferences:
- Target titles: {', '.join(prefs.titles) or 'unspecified'}
- Seniority: {', '.join(prefs.seniority) or 'unspecified'}
- Locations: {', '.join(prefs.locations) or 'unspecified'}
- Remote only: {prefs.remote_only}
- Salary floor: {prefs.min_salary or 'unspecified'} {prefs.salary_currency}
- Notice period: {prefs.notice_period_days} days
- Needs visa sponsorship: {prefs.require_visa_sponsorship}
- Will not consider: {', '.join(prefs.exclude_titles) or 'none stated'}

Skills:
- Core: {', '.join(profile.skills.must_have)}
- Secondary: {', '.join(profile.skills.nice_to_have)}
- Prefers to avoid: {', '.join(profile.skills.avoid) or 'none'}

Resume:
{profile.resume_text()}
</candidate_profile>"""
    return {"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}


def _posting_text(job: RawJob, rule_notes: list[str] | None = None) -> str:
    desc = (job.description or "")[:24_000]
    notes = ""
    if rule_notes:
        notes = "\n\nDeterministic pre-filter observations:\n" + "\n".join(
            f"- {n}" for n in rule_notes
        )
    salary = ""
    if job.salary_min or job.salary_max:
        salary = f"\nSalary: {job.salary_min or '?'}-{job.salary_max or '?'} {job.salary_currency}"
    return f"""<job_posting>
Company: {job.company}
Title: {job.title}
Location: {job.location}{' (remote)' if job.remote else ''}
Employment type: {job.employment_type or 'unspecified'}{salary}
URL: {job.url}

{desc}
</job_posting>{notes}"""


def score_job(job: RawJob, profile: Profile, rule_notes: list[str] | None = None) -> FitAssessment:
    """Ask Claude how well this posting fits the candidate."""
    resp = _client().messages.parse(
        model=settings.model,
        max_tokens=4096,
        output_config={"effort": settings.score_effort},
        system=[{"type": "text", "text": SCORING_SYSTEM}, _profile_block(profile)],
        messages=[
            {
                "role": "user",
                "content": f"{_posting_text(job, rule_notes)}\n\nScore this posting.",
            }
        ],
        output_format=FitAssessment,
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"Model declined to score: {resp.stop_details}")
    assessment = resp.parsed_output
    if assessment is None:
        raise RuntimeError("Model returned no parseable assessment")
    log.debug(
        "scored %s @ %s -> %s (cache read %s tok)",
        job.title,
        job.company,
        assessment.score,
        resp.usage.cache_read_input_tokens,
    )
    return assessment


def tailor_application(
    job: RawJob, profile: Profile, assessment: FitAssessment, questions: list[str] | None = None
) -> TailoredApplication:
    """Produce a resume variant + cover letter + screening answers for one job."""
    q_block = ""
    if questions:
        q_block = "\n\nApplication questions to answer:\n" + "\n".join(
            f"- {q}" for q in questions
        )

    known = profile.screening
    known_answers = f"""
<candidate_stated_answers>
Work authorization: {known.work_authorization}
Requires sponsorship: {known.require_sponsorship}
Years of experience: {known.years_of_experience}
Current compensation: {known.current_ctc}
Expected compensation: {known.expected_ctc}
Notice period: {known.notice_period}
Willing to relocate: {known.willing_to_relocate}
Other: {known.extra}
</candidate_stated_answers>"""

    resp = _client().messages.parse(
        model=settings.model,
        max_tokens=16_000,
        output_config={"effort": settings.tailor_effort},
        system=[{"type": "text", "text": TAILORING_SYSTEM}, _profile_block(profile)],
        messages=[
            {
                "role": "user",
                "content": (
                    f"{_posting_text(job)}\n"
                    f"{known_answers}\n\n"
                    f"Fit assessment: {assessment.summary}\n"
                    f"Emphasise: {'; '.join(assessment.tailoring_hints)}\n"
                    f"Known gaps (do not paper over): {'; '.join(assessment.gaps)}"
                    f"{q_block}\n\n"
                    "Produce the tailored resume, cover letter and screening answers."
                ),
            }
        ],
        output_format=TailoredApplication,
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"Model declined to tailor: {resp.stop_details}")
    tailored = resp.parsed_output
    if tailored is None:
        raise RuntimeError("Model returned no parseable application")
    return tailored
