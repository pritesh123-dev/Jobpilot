"""Shared async HTTP client + tiny HTML-to-text helper."""

from __future__ import annotations

import html
import re
from contextlib import asynccontextmanager

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 jobpilot/0.1"
)

_TAG = re.compile(r"<[^>]+>")
_BR = re.compile(r"<\s*(br|/p|/div|/li|/h[1-6])\s*/?>", re.I)
_BLANK = re.compile(r"\n{3,}")


def html_to_text(raw: str | None) -> str:
    if not raw:
        return ""
    s = html.unescape(raw)
    s = _BR.sub("\n", s)
    s = _TAG.sub(" ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    return _BLANK.sub("\n\n", s).strip()


@asynccontextmanager
async def client(**kwargs):
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(30.0, connect=10.0),
        follow_redirects=True,
        headers={"User-Agent": UA, "Accept": "application/json, text/plain, */*"},
        **kwargs,
    ) as c:
        yield c


class RetryableStatus(httpx.HTTPStatusError):
    """A 429/5xx worth retrying. A 404 board that moved ATS is not."""


def _raise(r: httpx.Response) -> None:
    if r.status_code == 429 or r.status_code >= 500:
        raise RetryableStatus(
            f"retryable {r.status_code} from {r.request.url}", request=r.request, response=r
        )
    r.raise_for_status()


_RETRY = {
    "reraise": True,
    "stop": stop_after_attempt(3),
    "wait": wait_exponential(multiplier=1, min=1, max=10),
    "retry": retry_if_exception_type((httpx.TransportError, RetryableStatus)),
}


@retry(**_RETRY)
async def get_json(c: httpx.AsyncClient, url: str, **kwargs):
    r = await c.get(url, **kwargs)
    _raise(r)
    return r.json()


@retry(**_RETRY)
async def post_json(c: httpx.AsyncClient, url: str, json: dict, **kwargs):
    r = await c.post(url, json=json, **kwargs)
    _raise(r)
    return r.json()
