"""The pipeline: discover -> dedupe -> score -> tailor -> apply -> record.

Each stage is independently runnable from the CLI and independently scheduled,
so a failure in one source or one application never stalls the rest.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from . import notify
from .appliers import ApplicationPayload, get_applier
from .db import session_scope
from .documents import build_documents
from .matching import evaluate
from .models import Application, Job, JobStatus, ProfileRefresh, RunLog, Score, SourceCursor
from .profile import Profile, SourceConfig, load_profile, load_sources
from .refreshers import get_refresher
from .settings import settings
from .sources import RawJob, get_source

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _now() -> datetime:
    return datetime.now(UTC)


class _Run:
    """Context manager that records a RunLog row for a stage."""

    def __init__(self, task: str):
        self.task = task
        self.stats: dict = {}
        self._id: int | None = None

    def __enter__(self) -> _Run:
        with session_scope() as s:
            row = RunLog(task=self.task)
            s.add(row)
            s.flush()
            self._id = row.id
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        with session_scope() as s:
            row = s.get(RunLog, self._id)
            if row:
                row.finished_at = _now()
                row.ok = exc is None
                row.stats = self.stats
                row.error = "" if exc is None else f"{exc_type.__name__}: {exc}"[:2000]
        return False


def _to_raw(job: Job) -> RawJob:
    return RawJob(
        company=job.company,
        title=job.title,
        url=job.url,
        external_id=job.external_id,
        location=job.location,
        remote=job.remote,
        employment_type=job.employment_type,
        apply_url=job.apply_url,
        description=job.description,
        salary_min=job.salary_min,
        salary_max=job.salary_max,
        salary_currency=job.salary_currency,
        posted_at=job.posted_at,
        raw=job.raw or {},
        source=job.source,
        source_instance=job.source_instance,
    )


# --------------------------------------------------------------------------- #
# stage 1: discovery
# --------------------------------------------------------------------------- #

async def _discover_one(cfg: SourceConfig) -> tuple[int, int, str]:
    """Run one configured source. Returns (seen, inserted, error)."""
    seen = inserted = 0
    try:
        adapter = get_source(cfg.type)(cfg.instance, cfg.params)
        async for raw in adapter.discover():
            seen += 1
            raw.source = cfg.type
            raw.source_instance = cfg.instance
            if _upsert(raw):
                inserted += 1
        error = ""
    except Exception as exc:
        log.warning("source %s:%s failed: %s", cfg.type, cfg.instance, exc)
        error = f"{type(exc).__name__}: {exc}"[:1000]

    with session_scope() as s:
        cursor = s.scalar(
            select(SourceCursor).where(
                SourceCursor.source == cfg.type, SourceCursor.instance == cfg.instance
            )
        )
        if cursor is None:
            cursor = SourceCursor(source=cfg.type, instance=cfg.instance)
            s.add(cursor)
        cursor.last_run_at = _now()
        cursor.last_error = error
    return seen, inserted, error


def _upsert(raw: RawJob) -> bool:
    """Insert if new. Returns True when a row was created."""
    fp = raw.fingerprint()
    with session_scope() as s:
        existing = s.scalar(select(Job).where(Job.fingerprint == fp))
        if existing:
            # keep the richer description if a second source has more detail
            if len(raw.description or "") > len(existing.description or ""):
                existing.description = raw.description
            if raw.apply_url and not existing.apply_url:
                existing.apply_url = raw.apply_url
            return False
        s.add(
            Job(
                fingerprint=fp,
                source=raw.source,
                source_instance=raw.source_instance,
                external_id=raw.external_id,
                company=raw.company,
                title=raw.title,
                location=raw.location,
                remote=raw.remote,
                employment_type=raw.employment_type,
                url=raw.url,
                apply_url=raw.apply_url,
                description=raw.description,
                salary_min=raw.salary_min,
                salary_max=raw.salary_max,
                salary_currency=raw.salary_currency,
                posted_at=raw.posted_at,
                status=JobStatus.NEW,
                raw=raw.raw,
            )
        )
    return True


async def discover(only: str | None = None) -> dict:
    """Poll every enabled source. Browser sources run serially, APIs in parallel."""
    with _Run("discover") as run:
        configs = [c for c in load_sources().sources if c.enabled]
        if only:
            configs = [c for c in configs if c.type == only or c.instance == only]

        api_cfgs, browser_cfgs = [], []
        for cfg in configs:
            (browser_cfgs if get_source(cfg.type).uses_browser else api_cfgs).append(cfg)

        results = await asyncio.gather(
            *(_discover_one(c) for c in api_cfgs), return_exceptions=True
        )
        for cfg in browser_cfgs:  # one browser at a time — these are rate-limited
            results.append(await _discover_one(cfg))

        seen = inserted = 0
        errors = []
        for cfg, res in zip(api_cfgs + browser_cfgs, results, strict=True):
            if isinstance(res, Exception):
                errors.append(f"{cfg.type}:{cfg.instance}: {res}")
                continue
            s, i, err = res
            seen += s
            inserted += i
            if err:
                errors.append(f"{cfg.type}:{cfg.instance}: {err}")

        run.stats = {
            "sources": len(configs),
            "seen": seen,
            "new": inserted,
            "errors": errors,
        }
        log.info("discover: %s sources, %s seen, %s new", len(configs), seen, inserted)
        return run.stats


# --------------------------------------------------------------------------- #
# stage 2: scoring
# --------------------------------------------------------------------------- #

def _score_one(job: Job, profile: Profile) -> Score:
    raw = _to_raw(job)
    rule = evaluate(raw, profile)

    score = Score(
        job_id=job.id,
        rule_score=rule.score,
        final_score=rule.score,
        summary="; ".join(rule.reasons),
        strengths=rule.matched_skills,
        gaps=rule.missing_skills,
    )

    if rule.hard_reject:
        score.verdict = "rejected"
        score.dealbreakers = rule.reasons
        score.final_score = 0
        return score

    # Only spend tokens on jobs the cheap filter thinks are plausible.
    if settings.llm_enabled and rule.score >= max(30, settings.review_threshold - 25):
        try:
            from .matching import score_job  # imported lazily: needs an API key

            fit = score_job(raw, profile, rule.reasons)
            score.llm_score = fit.score
            # The LLM reads the whole posting; weight it accordingly.
            score.final_score = round(0.75 * fit.score + 0.25 * rule.score)
            score.verdict = fit.verdict
            score.summary = fit.summary
            score.strengths = fit.strengths
            score.gaps = fit.gaps
            score.dealbreakers = fit.dealbreakers
            if fit.dealbreakers:
                score.final_score = min(score.final_score, 35)
            job.raw = {**(job.raw or {}), "tailoring_hints": fit.tailoring_hints}
        except Exception as exc:
            log.warning("LLM scoring failed for job %s: %s", job.id, exc)
            score.summary = f"[rule-only: LLM scoring failed: {exc}] {score.summary}"
    else:
        score.verdict = "rule-only"

    return score


async def score(limit: int = 100) -> dict:
    with _Run("score") as run:
        profile = load_profile()
        scored = queued = skipped = 0

        with session_scope() as s:
            jobs = list(
                s.scalars(
                    select(Job)
                    .where(Job.status == JobStatus.NEW)
                    .order_by(Job.discovered_at.desc())
                    .limit(limit)
                )
            )

            for job in jobs:
                row = _score_one(job, profile)
                s.merge(row)
                scored += 1

                if row.final_score >= settings.review_threshold:
                    job.status = JobStatus.QUEUED
                    queued += 1
                else:
                    job.status = JobStatus.SKIPPED
                    skipped += 1

        run.stats = {"scored": scored, "queued": queued, "skipped": skipped}
        log.info("score: %s scored, %s queued, %s skipped", scored, queued, skipped)
        return run.stats


# --------------------------------------------------------------------------- #
# stage 3: prepare + apply
# --------------------------------------------------------------------------- #

def _applier_for(job: Job) -> tuple[str, str]:
    """Resolve (applier_slug, mode) from source config, with adapter defaults."""
    for cfg in load_sources().sources:
        if cfg.type == job.source and cfg.instance == job.source_instance:
            adapter = get_source(cfg.type)
            return (
                cfg.applier or adapter.default_applier,
                cfg.mode or adapter.default_mode,
            )
    adapter = get_source(job.source)
    return adapter.default_applier, adapter.default_mode


def _quota_ok(session, company: str) -> tuple[bool, str]:
    day_ago = _now() - timedelta(days=1)
    week_ago = _now() - timedelta(days=7)

    today = session.scalar(
        select(func.count(Application.id)).where(
            Application.status == "submitted", Application.submitted_at >= day_ago
        )
    )
    if today >= settings.max_applications_per_day:
        return False, f"daily cap reached ({settings.max_applications_per_day})"

    per_company = session.scalar(
        select(func.count(Application.id))
        .join(Job, Job.id == Application.job_id)
        .where(
            Job.company == company,
            Application.status == "submitted",
            Application.submitted_at >= week_ago,
        )
    )
    if per_company >= settings.max_applications_per_company_per_week:
        return False, f"weekly cap for {company} reached"
    return True, ""


def _prepare(job: Job, profile: Profile, questions: list[str] | None = None) -> Application:
    """Tailor documents and build the Application row (does not submit)."""
    raw = _to_raw(job)
    applier_slug, mode = _applier_for(job)

    resume_md = profile.resume_text()
    cover_md = ""
    # Precedence: derived facts < stated screening answers < per-question extras.
    answers = (
        profile.derived_answers()
        | profile.screening.model_dump(exclude={"extra"})
        | profile.screening.extra
    )

    if settings.llm_enabled:
        try:
            from .matching import FitAssessment, tailor_application

            sc = job.score
            assessment = FitAssessment(
                score=sc.final_score if sc else 0,
                verdict=sc.verdict if sc else "",
                summary=sc.summary if sc else "",
                strengths=list(sc.strengths) if sc else [],
                gaps=list(sc.gaps) if sc else [],
                dealbreakers=list(sc.dealbreakers) if sc else [],
                tailoring_hints=(job.raw or {}).get("tailoring_hints", []),
            )
            tailored = tailor_application(raw, profile, assessment, questions)
            resume_md = tailored.resume_markdown
            cover_md = tailored.cover_letter_markdown
            answers = {**answers, **tailored.screening_answers}
        except Exception as exc:
            log.warning("tailoring failed for job %s (%s); using base documents", job.id, exc)

    resume_path, cover_path = build_documents(job.company, job.title, resume_md, cover_md)

    return Application(
        job_id=job.id,
        applier=applier_slug,
        mode=mode,
        status="prepared",
        resume_path=str(resume_path),
        cover_letter_path=str(cover_path),
        answers=answers,
    )


def _payload(job: Job, profile: Profile, app: Application | None = None) -> ApplicationPayload:
    cover_text = ""
    if app and app.cover_letter_path:
        md = Path(app.cover_letter_path).with_name("cover_letter.md")
        if md.exists():
            cover_text = md.read_text(encoding="utf-8")

    return ApplicationPayload(
        job_url=job.url,
        apply_url=job.apply_url or job.url,
        company=job.company,
        title=job.title,
        full_name=profile.identity.full_name,
        email=profile.identity.email,
        phone=profile.identity.phone,
        location=profile.identity.location,
        linkedin=profile.identity.linkedin,
        github=profile.identity.github,
        portfolio=profile.identity.portfolio,
        resume_path=Path(app.resume_path) if app and app.resume_path else None,
        cover_letter_path=(
            Path(app.cover_letter_path) if app and app.cover_letter_path else None
        ),
        cover_letter_text=cover_text,
        answers=(app.answers if app else None) or {},
    )


async def _probe_questions(job: Job, profile: Profile) -> list[str]:
    """Read the form's own custom questions so the model can answer them.

    Without this the tailoring step guesses at what a form asks; with it, the
    model answers the actual questions and the auto-fill rate jumps.
    """
    applier_slug, _ = _applier_for(job)
    cls = get_applier(applier_slug)
    if not cls.uses_browser or not settings.llm_enabled:
        return []
    try:
        return await cls().probe_questions(_payload(job, profile))
    except Exception as exc:
        log.debug("question probe failed for job %s: %s", job.id, exc)
        return []


async def _submit(job: Job, app: Application, profile: Profile, dry_run: bool):
    applier = get_applier(app.applier)()
    return await applier.apply(_payload(job, profile, app), dry_run=dry_run)


async def apply(limit: int = 10, dry_run: bool = False, include_queued: bool = False) -> dict:
    """Apply to APPROVED jobs, plus auto-mode jobs above the auto threshold."""
    with _Run("apply") as run:
        profile = load_profile()
        submitted = needs_human = failed = blocked = 0

        with session_scope() as s:
            candidates = list(
                s.scalars(
                    select(Job)
                    .join(Score, Score.job_id == Job.id)
                    .where(Job.status.in_([JobStatus.APPROVED, JobStatus.QUEUED]))
                    .order_by(Score.final_score.desc())
                    .limit(limit * 4)
                )
            )

            picked: list[Job] = []
            for job in candidates:
                if len(picked) >= limit:
                    break
                if job.status == JobStatus.APPROVED:
                    picked.append(job)
                    continue
                if not include_queued:
                    continue
                _, mode = _applier_for(job)
                sc = job.score
                if (
                    mode == "auto"
                    and sc
                    and sc.final_score >= settings.auto_apply_threshold
                    and not sc.dealbreakers
                ):
                    picked.append(job)

            for job in picked:
                ok, why = _quota_ok(s, job.company)
                if not ok:
                    blocked += 1
                    log.info("skipping %s — %s", job.company, why)
                    continue

                app = job.application
                if not _documents_present(app):
                    # Ask the form what it wants before writing the answers.
                    questions = await _probe_questions(job, profile)
                    fresh = _prepare(job, profile, questions)
                    if app is None:
                        app = fresh
                    else:
                        app.resume_path = fresh.resume_path
                        app.cover_letter_path = fresh.cover_letter_path
                        app.answers = fresh.answers
                        app.applier = fresh.applier
                        app.mode = fresh.mode
                app.attempts += 1
                job.status = JobStatus.APPLYING
                s.merge(app)
                s.flush()

                try:
                    result = await _submit(job, app, profile, dry_run)
                except Exception as exc:
                    result = None
                    app.status = "failed"
                    app.error = f"{type(exc).__name__}: {exc}"[:2000]
                    job.status = JobStatus.FAILED
                    failed += 1
                    log.exception("apply failed for job %s", job.id)

                if result is not None:
                    app.status = result.status
                    app.error = result.detail if not result.ok else ""
                    app.screenshot_path = result.screenshot_path
                    if result.unanswered_questions:
                        app.answers = {
                            **(app.answers or {}),
                            "_unanswered": result.unanswered_questions,
                        }
                    if result.status == "submitted":
                        app.submitted_at = _now()
                        job.status = JobStatus.APPLIED
                        submitted += 1
                    elif result.status == "needs_human":
                        job.status = JobStatus.QUEUED
                        needs_human += 1
                    else:
                        job.status = JobStatus.FAILED
                        failed += 1

        run.stats = {
            "submitted": submitted,
            "needs_human": needs_human,
            "failed": failed,
            "blocked_by_quota": blocked,
        }
        log.info(
            "apply: %s submitted, %s need a human, %s failed", submitted, needs_human, failed
        )
        if submitted:
            notify.notify("JobPilot", f"Submitted {submitted} application(s).")
        if needs_human:
            notify.notify_review_queue(needs_human)
        return run.stats


def _documents_present(app: Application | None) -> bool:
    return bool(
        app
        and app.resume_path
        and Path(app.resume_path).exists()
        and app.cover_letter_path
        and Path(app.cover_letter_path).exists()
    )


def prepare_job(job_id: int, force: bool = False) -> Application:
    """Tailor documents for one job on demand (used by the review UI).

    Regenerates when the stored paths no longer exist — otherwise a cleared
    artifacts directory would leave the row pointing at missing files forever.
    """
    profile = load_profile()
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise KeyError(f"job {job_id} not found")

        existing = job.application
        if existing and not force and _documents_present(existing):
            return existing

        fresh = _prepare(job, profile)
        if existing:
            existing.resume_path = fresh.resume_path
            existing.cover_letter_path = fresh.cover_letter_path
            existing.answers = fresh.answers
            existing.applier = fresh.applier
            existing.mode = fresh.mode
            if existing.status in ("prepared", "failed", "needs_human"):
                existing.status = "prepared"
            return existing

        s.merge(fresh)
        return fresh


# --------------------------------------------------------------------------- #
# stage 4: daily profile refresh
# --------------------------------------------------------------------------- #

async def refresh_profiles(dry_run: bool = False) -> dict:
    with _Run("refresh") as run:
        results = {}
        for cfg in load_sources().refreshers:
            if not cfg.enabled:
                continue
            try:
                refresher = get_refresher(cfg.type)(cfg.params)
                res = await refresher.refresh(dry_run=dry_run)
            except Exception as exc:
                log.exception("refresher %s failed", cfg.type)
                res = None
                with session_scope() as s:
                    s.add(
                        ProfileRefresh(
                            portal=cfg.type, ok=False, detail=f"{type(exc).__name__}: {exc}"[:1000]
                        )
                    )
                results[cfg.type] = f"error: {exc}"
                continue

            with session_scope() as s:
                s.add(
                    ProfileRefresh(
                        portal=cfg.type, ok=res.ok, action=res.action, detail=res.detail[:1000]
                    )
                )
            results[cfg.type] = f"{'ok' if res.ok else 'FAILED'}: {res.detail}"
            if not res.ok:
                notify.notify(f"JobPilot: {cfg.type} refresh failed", res.detail)

        run.stats = results
        log.info("refresh: %s", results)
        return results


# --------------------------------------------------------------------------- #
# full cycle
# --------------------------------------------------------------------------- #

async def cycle(dry_run: bool = False) -> dict:
    stats = {"discover": await discover()}
    stats["score"] = await score()
    stats["apply"] = await apply(dry_run=dry_run, include_queued=True)
    return stats
