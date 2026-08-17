"""Local review queue.

Everything the agent will not auto-submit lands here. One page, three actions:
approve (queue for submission), skip, or open the tailored documents.
"""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Form, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import desc, func, select
from starlette.requests import Request

from .. import pipeline
from ..db import init_db, session_scope
from ..models import Application, Job, JobStatus, ProfileRefresh, RunLog, Score
from ..settings import settings

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

app = FastAPI(title="JobPilot")


@app.on_event("startup")
def _startup() -> None:
    init_db()


@app.get("/", response_class=HTMLResponse)
def index(request: Request, status: str = "queued"):
    wanted = {
        "queued": [JobStatus.QUEUED],
        "approved": [JobStatus.APPROVED, JobStatus.APPLYING],
        "applied": [JobStatus.APPLIED],
        "failed": [JobStatus.FAILED],
        "skipped": [JobStatus.SKIPPED],
    }.get(status, [JobStatus.QUEUED])

    with session_scope() as s:
        rows = list(
            s.execute(
                select(Job, Score, Application)
                .outerjoin(Score, Score.job_id == Job.id)
                .outerjoin(Application, Application.job_id == Job.id)
                .where(Job.status.in_(wanted))
                .order_by(desc(Score.final_score), desc(Job.discovered_at))
                .limit(300)
            )
        )
        counts = {
            k: s.scalar(select(func.count(Job.id)).where(Job.status.in_(v)))
            for k, v in {
                "queued": [JobStatus.QUEUED],
                "approved": [JobStatus.APPROVED, JobStatus.APPLYING],
                "applied": [JobStatus.APPLIED],
                "failed": [JobStatus.FAILED],
                "skipped": [JobStatus.SKIPPED],
            }.items()
        }
        runs = list(s.scalars(select(RunLog).order_by(desc(RunLog.started_at)).limit(8)))
        refreshes = list(
            s.scalars(select(ProfileRefresh).order_by(desc(ProfileRefresh.ran_at)).limit(5))
        )

    return TEMPLATES.TemplateResponse(
        request,
        "index.html",
        {
            "rows": rows,
            "counts": counts,
            "status": status,
            "runs": runs,
            "refreshes": refreshes,
            "settings": settings,
        },
    )


@app.post("/job/{job_id}/approve")
def approve(job_id: int, background: BackgroundTasks, prepare: str = Form("1")):
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise HTTPException(404, "job not found")
        job.status = JobStatus.APPROVED
    if prepare == "1":
        background.add_task(_prepare_async, job_id)
    return RedirectResponse("/", status_code=303)


@app.post("/job/{job_id}/skip")
def skip(job_id: int):
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise HTTPException(404, "job not found")
        job.status = JobStatus.SKIPPED
    return RedirectResponse("/", status_code=303)


@app.post("/job/{job_id}/prepare")
def prepare_now(job_id: int, background: BackgroundTasks):
    background.add_task(_prepare_async, job_id, True)
    return RedirectResponse("/", status_code=303)


@app.post("/run/{stage}")
def run_stage(stage: str, background: BackgroundTasks):
    fn = {
        "discover": pipeline.discover,
        "score": pipeline.score,
        "apply": pipeline.apply,
        "refresh": pipeline.refresh_profiles,
    }.get(stage)
    if fn is None:
        raise HTTPException(404, "unknown stage")
    background.add_task(lambda: asyncio.run(fn()))
    return RedirectResponse("/", status_code=303)


@app.get("/artifact")
def artifact(path: str):
    """Serve a generated resume/cover letter, confined to the artifacts dir."""
    target = Path(path).resolve()
    root = settings.artifacts_dir.resolve()
    if not target.is_relative_to(root) or not target.exists():
        raise HTTPException(404, "not found")
    return FileResponse(target)


def _prepare_async(job_id: int, force: bool = False) -> None:
    # Failure surfaces in the UI as a missing document rather than a 500.
    with contextlib.suppress(Exception):  # pragma: no cover
        pipeline.prepare_job(job_id, force=force)


def serve() -> None:
    import uvicorn

    uvicorn.run(app, host=settings.web_host, port=settings.web_port, log_level="info")
