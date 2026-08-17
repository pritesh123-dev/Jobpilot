"""The 24/7 loop.

Four independent jobs on an AsyncIOScheduler:
  discover  every N minutes   poll every enabled source
  score     5 min after each discover pass
  apply     every M minutes   submit approved + high-confidence auto jobs
  refresh   once daily        bump the resume/profile on each portal

`coalesce=True` + `max_instances=1` means a laptop that slept through six
scheduled runs does one catch-up pass, not six stacked ones.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from . import pipeline
from .db import init_db
from .notify import notify
from .settings import settings

log = logging.getLogger(__name__)


async def _discover_then_score() -> None:
    await pipeline.discover()
    await asyncio.sleep(5)
    await pipeline.score()


def build_scheduler(dry_run: bool = False) -> AsyncIOScheduler:
    sched = AsyncIOScheduler(timezone="localtime")
    common = {"coalesce": True, "max_instances": 1, "misfire_grace_time": 900}

    sched.add_job(
        _discover_then_score,
        IntervalTrigger(minutes=settings.discover_interval_minutes),
        id="discover",
        name="discover + score",
        **common,
    )
    sched.add_job(
        pipeline.apply,
        IntervalTrigger(minutes=settings.apply_interval_minutes),
        id="apply",
        name="apply",
        kwargs={"dry_run": dry_run, "include_queued": True},
        **common,
    )
    sched.add_job(
        pipeline.refresh_profiles,
        CronTrigger(hour=settings.refresh_hour, minute=settings.refresh_minute),
        id="refresh",
        name="daily profile refresh",
        kwargs={"dry_run": dry_run},
        **common,
    )
    return sched


async def run_forever(dry_run: bool = False) -> None:
    init_db()
    sched = build_scheduler(dry_run=dry_run)
    sched.start()

    log.info(
        "JobPilot running. discover=%smin apply=%smin refresh=%02d:%02d daily%s",
        settings.discover_interval_minutes,
        settings.apply_interval_minutes,
        settings.refresh_hour,
        settings.refresh_minute,
        " (DRY RUN)" if dry_run else "",
    )
    notify("JobPilot started", "Agent is running. Review queue: "
           f"http://{settings.web_host}:{settings.web_port}")

    # First pass immediately rather than waiting a full interval. Hold the
    # reference — a bare create_task() can be garbage-collected mid-flight.
    first_pass = asyncio.create_task(_discover_then_score())

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # non-POSIX
            loop.add_signal_handler(sig, stop.set)

    await stop.wait()
    log.info("shutting down")
    first_pass.cancel()
    sched.shutdown(wait=True)
