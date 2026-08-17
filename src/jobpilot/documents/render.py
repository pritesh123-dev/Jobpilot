"""Render tailored Markdown into the PDF/text files an ATS will accept."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from markdown_it import MarkdownIt

from ..settings import settings

log = logging.getLogger(__name__)

CSS = """
@page { size: A4; margin: 16mm 15mm; }
body { font-family: "Helvetica Neue", Helvetica, Arial, sans-serif;
       font-size: 10.5pt; line-height: 1.42; color: #16181d; }
h1 { font-size: 19pt; margin: 0 0 2pt; letter-spacing: -0.2pt; }
h2 { font-size: 11.5pt; margin: 14pt 0 4pt; text-transform: uppercase;
     letter-spacing: 0.6pt; border-bottom: 0.6pt solid #c8ccd4; padding-bottom: 2pt; }
h3 { font-size: 10.5pt; margin: 8pt 0 1pt; }
p, li { margin: 0 0 3pt; }
ul { margin: 2pt 0 6pt; padding-left: 15pt; }
a { color: #16181d; text-decoration: none; }
em { color: #545a66; font-style: normal; }
"""

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def slugify(*parts: str) -> str:
    return _SAFE.sub("-", "-".join(p.strip() for p in parts if p)).strip("-")[:120]


def markdown_to_html(md: str, title: str = "") -> str:
    body = MarkdownIt("commonmark", {"breaks": True}).render(md)
    return (
        f"<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{title}</title><style>{CSS}</style></head><body>{body}</body></html>"
    )


def write_pdf(md: str, out_path: Path, title: str = "") -> Path:
    """Markdown -> PDF.

    WeasyPrint first (better typography), ReportLab second (pip-only, always
    works). An ATS will not accept a .md file, so we only fall back to Markdown
    if both renderers are somehow unavailable.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        from weasyprint import HTML  # lazy: needs native pango/cairo

        HTML(string=markdown_to_html(md, title)).write_pdf(str(out_path))
        return out_path
    except Exception as exc:
        log.debug("WeasyPrint unavailable (%s); using the ReportLab renderer", exc)

    try:
        from .pdf_fallback import markdown_to_pdf

        return markdown_to_pdf(md, out_path, title)
    except Exception as exc:  # pragma: no cover - environment dependent
        log.warning("PDF rendering failed (%s); writing Markdown instead", exc)
        fallback = out_path.with_suffix(".md")
        fallback.write_text(md, encoding="utf-8")
        return fallback


def build_documents(
    company: str, title: str, resume_md: str, cover_md: str
) -> tuple[Path, Path]:
    """Write the per-application resume + cover letter, return their paths."""
    stem = slugify(company, title)
    folder = settings.artifacts_dir / stem
    resume = write_pdf(resume_md, folder / f"{stem}-resume.pdf", f"{company} — Resume")
    cover = write_pdf(cover_md, folder / f"{stem}-cover-letter.pdf", f"{company} — Cover Letter")
    (folder / "resume.md").write_text(resume_md, encoding="utf-8")
    (folder / "cover_letter.md").write_text(cover_md, encoding="utf-8")
    return resume, cover
