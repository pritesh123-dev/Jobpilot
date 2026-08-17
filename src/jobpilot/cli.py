"""jobpilot — command line entry point."""

from __future__ import annotations

import asyncio
import contextlib
import logging

import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table
from sqlalchemy import desc, select

from . import pipeline
from .appliers import all_appliers
from .browser import browser_context
from .db import init_db, session_scope
from .models import Application, Job, JobStatus, RunLog, Score
from .profile import load_profile, load_sources
from .refreshers import all_refreshers
from .settings import settings
from .sources import all_sources

app = typer.Typer(add_completion=False, help="24/7 job discovery and application agent.")
console = Console()


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
        datefmt="[%X]",
        handlers=[RichHandler(console=console, rich_tracebacks=True, show_path=False)],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v")):
    _setup_logging(verbose)
    init_db()


# --------------------------------------------------------------------- setup

@app.command()
def check():
    """Validate config, list registered adapters, and show what will run."""
    ok = True
    try:
        profile = load_profile()
        console.print(f"[green]✓[/] profile: {profile.identity.full_name} <{profile.identity.email}>")
    except Exception as exc:
        ok = False
        console.print(f"[red]✗[/] profile: {exc}")
        profile = None

    try:
        cfg = load_sources()
        enabled = [s for s in cfg.sources if s.enabled]
        console.print(f"[green]✓[/] sources: {len(enabled)} enabled of {len(cfg.sources)}")
        for s in cfg.sources:
            mark = "[green]on [/]" if s.enabled else "[dim]off[/]"
            console.print(f"    {mark} {s.type}:{s.instance}")
        for r in cfg.refreshers:
            mark = "[green]on [/]" if r.enabled else "[dim]off[/]"
            console.print(f"    {mark} refresher {r.type}")
    except Exception as exc:
        ok = False
        console.print(f"[red]✗[/] sources: {exc}")

    if settings.llm_enabled:
        import os

        if settings.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY"):
            console.print(f"[green]✓[/] Anthropic key present · model {settings.model}")
        else:
            ok = False
            console.print("[red]✗[/] ANTHROPIC_API_KEY not set (or set JOBPILOT_LLM_ENABLED=false)")

    if profile:
        resume = profile.resume_text()
        if len(resume) < 200:
            console.print("[yellow]![/] resume text looks empty — check documents.base_resume_md")
        else:
            console.print(f"[green]✓[/] resume loaded ({len(resume)} chars)")

    console.print(f"\nregistered: {len(all_sources())} sources, "
                  f"{len(all_appliers())} appliers, {len(all_refreshers())} refreshers")
    raise typer.Exit(0 if ok else 1)


@app.command()
def adapters():
    """List every registered source, applier and refresher."""
    t = Table("kind", "slug", "detail")
    for slug, cls in sorted(all_sources().items()):
        t.add_row("source", slug, f"applier={cls.default_applier} mode={cls.default_mode}")
    for slug, cls in sorted(all_appliers().items()):
        t.add_row("applier", slug, f"can_submit={cls.can_submit}")
    for slug in sorted(all_refreshers()):
        t.add_row("refresher", slug, "")
    console.print(t)


@app.command()
def login(portal: str = typer.Argument(..., help="linkedin | naukri | greenhouse | ...")):
    """Open a visible browser so you can log in once; the session is then reused."""

    async def _go():
        console.print(f"[bold]Opening {portal}[/] — log in, then close the window.")
        async with browser_context(portal, headless=False) as ctx:
            page = await ctx.new_page()
            urls = {
                "linkedin": "https://www.linkedin.com/login",
                "naukri": "https://www.naukri.com/nlogin/login",
            }
            await page.goto(urls.get(portal, "https://www.google.com"))
            console.print("Waiting for you to finish… (close the browser window when done)")
            with contextlib.suppress(Exception):
                await page.wait_for_event("close", timeout=0)
        console.print(f"[green]✓[/] session stored for {portal}")

    asyncio.run(_go())


# ------------------------------------------------------------------ pipeline

@app.command()
def discover(source: str = typer.Option(None, help="Limit to one source type or instance")):
    """Poll job sources and store new postings."""
    console.print(asyncio.run(pipeline.discover(only=source)))


@app.command()
def score(limit: int = 100):
    """Rank unscored postings against the profile."""
    console.print(asyncio.run(pipeline.score(limit=limit)))


@app.command("apply")
def apply_cmd(
    limit: int = 10,
    dry_run: bool = typer.Option(False, "--dry-run", help="Fill forms but never submit"),
    auto: bool = typer.Option(
        False, "--auto", help="Also submit high-confidence auto-mode jobs, not just approved ones"
    ),
):
    """Submit approved applications."""
    console.print(
        asyncio.run(pipeline.apply(limit=limit, dry_run=dry_run, include_queued=auto))
    )


@app.command()
def refresh(dry_run: bool = typer.Option(False, "--dry-run")):
    """Run the daily profile/resume refresh on each enabled portal."""
    console.print(asyncio.run(pipeline.refresh_profiles(dry_run=dry_run)))


@app.command()
def cycle(dry_run: bool = typer.Option(False, "--dry-run")):
    """One full pass: discover, score, apply."""
    console.print(asyncio.run(pipeline.cycle(dry_run=dry_run)))


@app.command()
def run(dry_run: bool = typer.Option(False, "--dry-run")):
    """Start the 24/7 scheduler in the foreground."""
    asyncio.run(pipeline_run(dry_run))


async def pipeline_run(dry_run: bool) -> None:
    from .scheduler import run_forever

    await run_forever(dry_run=dry_run)


@app.command()
def web():
    """Serve the review queue UI."""
    from .web import serve

    console.print(f"Review queue: http://{settings.web_host}:{settings.web_port}")
    serve()


# --------------------------------------------------------------------- views

@app.command("list")
def list_jobs(
    status: str = typer.Option("queued", help="new|scored|queued|approved|applied|failed|skipped"),
    limit: int = 25,
):
    """Show stored jobs by status."""
    try:
        wanted = JobStatus(status)
    except ValueError as exc:
        raise typer.BadParameter(f"unknown status '{status}'") from exc

    t = Table("score", "company", "title", "location", "source", "url")
    with session_scope() as s:
        rows = s.execute(
            select(Job, Score)
            .outerjoin(Score, Score.job_id == Job.id)
            .where(Job.status == wanted)
            .order_by(desc(Score.final_score), desc(Job.discovered_at))
            .limit(limit)
        )
        for job, sc in rows:
            t.add_row(
                str(sc.final_score if sc else "-"),
                job.company[:28],
                job.title[:44],
                (job.location or "")[:22],
                job.source,
                job.url[:52],
            )
    console.print(t)


@app.command()
def status():
    """Counts by status, recent runs, and today's application total."""
    with session_scope() as s:
        t = Table("status", "jobs")
        for st in JobStatus:
            n = len(list(s.scalars(select(Job.id).where(Job.status == st))))
            t.add_row(st.value, str(n))
        console.print(t)

        submitted = len(
            list(s.scalars(select(Application.id).where(Application.status == "submitted")))
        )
        console.print(f"\napplications submitted: [bold]{submitted}[/]")

        r = Table("task", "when", "ok", "stats")
        for row in s.scalars(select(RunLog).order_by(desc(RunLog.started_at)).limit(10)):
            r.add_row(
                row.task,
                row.started_at.strftime("%d %b %H:%M"),
                "✓" if row.ok else "✗",
                str(row.stats)[:70],
            )
        console.print(r)


@app.command()
def approve(job_id: int):
    """Mark a job approved so the next apply pass submits it."""
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise typer.BadParameter(f"job {job_id} not found")
        job.status = JobStatus.APPROVED
        console.print(f"[green]✓[/] approved: {job.company} — {job.title}")


@app.command()
def prepare(
    job_id: int,
    force: bool = typer.Option(False, "--force", help="Regenerate even if documents exist"),
):
    """Tailor resume + cover letter for one job without applying."""
    a = pipeline.prepare_job(job_id, force=force)
    console.print(f"[green]✓[/] {a.resume_path}\n[green]✓[/] {a.cover_letter_path}")


if __name__ == "__main__":
    app()
