"""Verify the Claude request/response contract without hitting the network.

A mock transport stands in for the API so we can assert on the exact request
JobPilot builds — model, effort, cache breakpoint placement, structured-output
schema — and confirm the response is parsed into our Pydantic models.
"""

from __future__ import annotations

import json

import anthropic
import httpx
import pytest

from jobpilot.matching import llm
from jobpilot.profile import Identity, Preferences, Profile, Skills
from jobpilot.sources.base import RawJob

FIT = {
    "score": 82,
    "verdict": "strong",
    "summary": "Strong overlap on Python and Kubernetes; Bengaluru-based.",
    "strengths": ["7 years Python", "ran EKS migration"],
    "gaps": ["no Rust"],
    "dealbreakers": [],
    "tailoring_hints": ["lead with the payments platform work"],
}

TAILORED = {
    "resume_markdown": "# Test User\n\n## Experience\n- did things",
    "cover_letter_markdown": "Dear team, ...",
    "headline": "Backend engineer, payments infrastructure",
    "screening_answers": {"Expected CTC": "50,00,000 INR"},
}


def _profile() -> Profile:
    return Profile(
        identity=Identity(full_name="Test User", email="t@example.com", location="Bengaluru"),
        headline="Backend engineer",
        summary="Seven years of backend work.",
        preferences=Preferences(titles=["backend engineer"], min_salary=3_000_000),
        skills=Skills(must_have=["python", "kubernetes"], nice_to_have=["go"]),
    )


def _job() -> RawJob:
    return RawJob(
        company="GoodCorp",
        title="Senior Backend Engineer",
        url="https://example.com/1",
        location="Bengaluru",
        description="Python and Kubernetes on AWS.",
    )


@pytest.fixture
def captured(monkeypatch):
    """Patch in a client whose transport records the request and returns canned JSON."""
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        # Echo back whichever payload matches the requested schema.
        schema = body["output_config"]["format"]["schema"]
        payload = FIT if "verdict" in schema.get("properties", {}) else TAILORED
        return httpx.Response(
            200,
            json={
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": body["model"],
                "content": [{"type": "text", "text": json.dumps(payload)}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 100, "output_tokens": 50},
            },
        )

    client = anthropic.Anthropic(
        api_key="sk-ant-test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(llm, "_client", lambda: client)
    return seen


def test_score_job_builds_expected_request_and_parses(captured):
    fit = llm.score_job(_job(), _profile(), ["title matches"])

    assert fit.score == 82
    assert fit.verdict == "strong"
    assert fit.dealbreakers == []

    body = captured[0]
    assert body["model"] == "claude-opus-5"
    assert body["output_config"]["effort"] == "low"
    # Structured output is enforced by schema, not by prose instructions.
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "score" in body["output_config"]["format"]["schema"]["properties"]


def test_profile_block_carries_the_cache_breakpoint(captured):
    llm.score_job(_job(), _profile())
    system = captured[0]["system"]

    # Two blocks: the frozen instructions, then the profile with the breakpoint.
    assert len(system) == 2
    assert "cache_control" not in system[0]
    assert system[1]["cache_control"] == {"type": "ephemeral"}
    # The posting must live *after* the breakpoint or the cache never hits.
    assert "GoodCorp" not in json.dumps(system)
    assert "GoodCorp" in json.dumps(captured[0]["messages"])


def test_profile_block_is_byte_stable_across_jobs(captured):
    """Any per-job drift in the prefix would silently kill every cache read."""
    llm.score_job(_job(), _profile())
    other = _job()
    other.company = "OtherCorp"
    other.title = "Platform Engineer"
    llm.score_job(other, _profile())

    assert captured[0]["system"] == captured[1]["system"]


def test_tailor_application_parses_and_uses_medium_effort(captured):
    fit = llm.FitAssessment(**FIT)
    out = llm.tailor_application(_job(), _profile(), fit, ["Expected CTC"])

    assert out.resume_markdown.startswith("# Test User")
    assert out.screening_answers["Expected CTC"] == "50,00,000 INR"
    assert captured[0]["output_config"]["effort"] == "medium"


def test_refusal_is_raised_not_silently_parsed(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-5",
                "content": [],
                "stop_reason": "refusal",
                "stop_details": {"type": "refusal", "category": "cyber", "explanation": "nope"},
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 0},
            },
        )

    client = anthropic.Anthropic(
        api_key="sk-ant-test",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(llm, "_client", lambda: client)

    with pytest.raises(RuntimeError, match="declined"):
        llm.score_job(_job(), _profile())
