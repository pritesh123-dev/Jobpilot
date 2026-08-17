"""Pure-Python Markdown -> PDF, used when WeasyPrint's native libs are absent.

WeasyPrint gives better typography but needs pango/cairo installed system-wide.
ReportLab is pip-only and always available, so resume PDFs never silently
degrade to a .md file an ATS won't accept.

Handles the subset of Markdown a resume actually uses: h1-h3, bullets, bold,
italic, links, horizontal rules and paragraphs.
"""

from __future__ import annotations

import re
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    ListFlowable,
    ListItem,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
)

INK = HexColor("#16181d")
MUTED = HexColor("#545a66")
RULE = HexColor("#c8ccd4")

BODY = ParagraphStyle(
    "body", fontName="Helvetica", fontSize=9.8, leading=13.2, textColor=INK,
    spaceAfter=3, alignment=TA_LEFT,
)
H1 = ParagraphStyle(
    "h1", parent=BODY, fontName="Helvetica-Bold", fontSize=17, leading=20,
    spaceAfter=2, spaceBefore=0,
)
H2 = ParagraphStyle(
    "h2", parent=BODY, fontName="Helvetica-Bold", fontSize=10.5, leading=13,
    spaceBefore=11, spaceAfter=3, textColor=INK,
)
H3 = ParagraphStyle(
    "h3", parent=BODY, fontName="Helvetica-Bold", fontSize=10, leading=13,
    spaceBefore=7, spaceAfter=1,
)
META = ParagraphStyle("meta", parent=BODY, textColor=MUTED, fontSize=9, spaceAfter=6)

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITAL = re.compile(r"(?<!\*)\*([^*]+?)\*(?!\*)")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_CODE = re.compile(r"`([^`]+)`")


def _inline(text: str) -> str:
    """Markdown inline -> ReportLab's mini-HTML."""
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = _LINK.sub(r'<link href="\2" color="#16181d">\1</link>', text)
    text = _BOLD.sub(r"<b>\1</b>", text)
    text = _ITAL.sub(r"<i>\1</i>", text)
    text = _CODE.sub(r'<font face="Courier">\1</font>', text)
    return text


def _flush_bullets(buf: list[str], flow: list) -> None:
    if not buf:
        return
    flow.append(
        ListFlowable(
            [ListItem(Paragraph(_inline(b), BODY), leftIndent=10) for b in buf],
            bulletType="bullet",
            bulletFontSize=7,
            bulletOffsetY=-1.5,
            leftIndent=11,
            spaceAfter=5,
        )
    )
    buf.clear()


def _flush_para(buf: list[str], flow: list, style: ParagraphStyle) -> None:
    """Join wrapped Markdown lines into one paragraph, as Markdown specifies."""
    if not buf:
        return
    flow.append(Paragraph(_inline(" ".join(buf)), style))
    buf.clear()


def markdown_to_pdf(md: str, out_path: Path, title: str = "") -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=title,
        author="",
    )

    flow: list = []
    bullets: list[str] = []
    para: list[str] = []
    #: paragraphs immediately under the name render as muted contact metadata
    after_name = False

    def flush_all() -> None:
        _flush_para(para, flow, META if after_name else BODY)
        _flush_bullets(bullets, flow)

    for line in md.splitlines():
        stripped = line.strip()

        if not stripped:
            flush_all()
            continue

        if stripped.startswith("### "):
            flush_all()
            after_name = False
            flow.append(Paragraph(_inline(stripped[4:]), H3))
        elif stripped.startswith("## "):
            flush_all()
            after_name = False
            flow.append(Paragraph(_inline(stripped[3:]).upper(), H2))
            flow.append(HRFlowable(width="100%", thickness=0.5, color=RULE, spaceAfter=4))
        elif stripped.startswith("# "):
            flush_all()
            after_name = True
            flow.append(Paragraph(_inline(stripped[2:]), H1))
        elif stripped in ("---", "***", "___"):
            flush_all()
            flow.append(HRFlowable(width="100%", thickness=0.5, color=RULE, spaceAfter=6))
        elif re.match(r"^([-*+]|\d+[.)])\s+", stripped):
            _flush_para(para, flow, META if after_name else BODY)
            after_name = False
            bullets.append(re.sub(r"^([-*+]|\d+[.)])\s+", "", stripped))
        else:
            _flush_bullets(bullets, flow)
            # A line opening with bold is a "**Label** value" row (skills,
            # contact details). Markdown would fold it into the previous line;
            # in a resume it is always meant to stand alone.
            if stripped.startswith("**") and para:
                _flush_para(para, flow, META if after_name else BODY)
                after_name = False
            para.append(stripped)

    flush_all()
    if not flow:
        flow.append(Spacer(1, 1))

    doc.build(flow)
    return out_path
