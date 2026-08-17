"""Notifications: macOS desktop banner and/or Telegram."""

from __future__ import annotations

import logging
import shutil
import subprocess

import httpx

from .settings import settings

log = logging.getLogger(__name__)


def _desktop(title: str, message: str) -> None:
    if not settings.notify_desktop or not shutil.which("osascript"):
        return
    safe_t = title.replace('"', "'")
    safe_m = message.replace('"', "'")[:400]
    try:
        subprocess.run(
            ["osascript", "-e", f'display notification "{safe_m}" with title "{safe_t}"'],
            check=False,
            timeout=10,
        )
    except Exception as exc:  # pragma: no cover
        log.debug("desktop notification failed: %s", exc)


def _telegram(text: str) -> None:
    if not (settings.telegram_bot_token and settings.telegram_chat_id):
        return
    try:
        httpx.post(
            f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
            json={
                "chat_id": settings.telegram_chat_id,
                "text": text[:4000],
                "parse_mode": "Markdown",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
    except Exception as exc:  # pragma: no cover
        log.debug("telegram notification failed: %s", exc)


def notify(title: str, message: str) -> None:
    log.info("%s — %s", title, message)
    _desktop(title, message)
    _telegram(f"*{title}*\n{message}")


def notify_review_queue(count: int) -> None:
    if count:
        notify(
            "JobPilot: applications waiting",
            f"{count} application(s) need your approval — "
            f"http://{settings.web_host}:{settings.web_port}",
        )
