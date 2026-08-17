# JobPilot

A 24/7 agent that finds jobs matching your profile, ranks them, tailors a resume
and cover letter for each one, applies where it safely can, and keeps your
profile fresh on the portals recruiters search.

Runs on your Mac. SQLite for state, Playwright for forms, Claude for matching
and tailoring.

---

## Read this before you start

**LinkedIn's and Naukri's terms of use prohibit automated access.** Their
anti-automation systems can restrict or ban accounts that scrape listings or
submit applications programmatically. That risk lands on your account, not on
this code.

So the system splits portals into two classes:

| Class | Examples | What the agent does |
|---|---|---|
| **Company ATS boards** — public JSON APIs, safe to poll | Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee | Full pipeline: discover → rank → tailor → **submit** |
| **Job portals + account-gated ATS** | LinkedIn, Naukri, Workday | Discover and rank, fill the form, then **stop and ask you**. Ship disabled. |

The LinkedIn applier is hard-coded with `can_submit = False` — that is a class
attribute, not a config flag. Everything else is a threshold you own in `.env`.

The tailoring prompt forbids inventing experience: it may reorder, re-emphasise
and re-word what your profile states, and nothing else. If a posting wants
something you lack, it is left out rather than papered over.

---

## Install

```bash
cd jobpilot
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/playwright install chromium
```

Configure:

```bash
cp .env.example .env                              # add ANTHROPIC_API_KEY
cp config/profile.example.yaml config/profile.yaml
cp config/sources.example.yaml config/sources.yaml
cp config/resume.example.md   config/resume.md
```

Then edit those three files — `config/profile.yaml` is the one that matters most.
It holds your preferences, your skills, and the canonical answers to the
questions every ATS asks (notice period, expected CTC, work authorisation).

Check it:

```bash
.venv/bin/jobpilot check
```

---

## Use it

```bash
jobpilot discover                 # poll every enabled source
jobpilot score                    # rank new postings against your profile
jobpilot list --status queued      # see what's waiting
jobpilot prepare 724               # tailor a resume + cover letter for one job
jobpilot apply --dry-run           # fill forms, submit nothing
jobpilot apply                     # submit approved applications
jobpilot web                       # review queue at localhost:8787
jobpilot run                       # the 24/7 scheduler, foreground
```

Typical first session: `discover` → `score` → `web`, then approve a few from the
browser and run `apply`.

### Run it 24/7

```bash
./scripts/install_launchd.sh --web
```

That installs two launchd user agents — the scheduler and the review UI — which
restart on crash and survive reboot. The agent only runs while the Mac is awake,
so for overnight coverage:

```bash
sudo pmset -a sleep 0
```

Logs land in `data/agent.log`. Remove everything with
`./scripts/install_launchd.sh --remove`.

---

## How it works

```
                 ┌──────────── config/sources.yaml ────────────┐
                 │  greenhouse:stripe   lever:spotify   …      │
                 └───────────────────────┬─────────────────────┘
                                         ▼
   discover ──▶ dedupe ──▶ rule filter ──▶ Claude score ──▶ threshold
   (hourly)     (fingerprint)  (free)        (only if plausible)   │
                                                                  ├─ ≥80 + auto source ──▶ submit
                                                                  ├─ ≥60 ─────────────────▶ review queue
                                                                  └─ <60 ─────────────────▶ skipped

   submit = probe the form's questions ──▶ Claude tailors resume,
            cover letter and answers ──▶ fill ──▶ verify ──▶ submit
                                                    └─ anything unanswered? stop, ask you
```

**Why two scoring passes.** The rule filter is free and runs on everything: it
hard-rejects anything violating a stated preference (wrong location, below your
salary floor, excluded title) and scores skill overlap. Only postings it rates
plausible reach Claude. On a real run that was 910 postings discovered, ~30
scored by the model.

**Why the form is probed before tailoring.** Asking the form what it wants, then
having the model answer those exact questions, is what makes auto-fill work. On
Stripe's real application form this took unanswered required fields from 14 down
to 2 — and the two that remain are genuinely company-specific ("Have you ever
been employed by Stripe?").

**The agent stops rather than guessing.** If a required field can't be answered,
or the submit button can't be found, or no confirmation appears after submitting,
the application is parked in the review queue with a full-page screenshot. It
never submits a half-empty form.

### Guard rails

| Guard | Default | Why |
|---|---|---|
| `max_applications_per_day` | 25 | A config mistake can't fire 400 applications |
| `max_applications_per_company_per_week` | 2 | Don't carpet-bomb one employer |
| `auto_apply_threshold` | 80 | Below this, a human looks first |
| Browser sources run serially, with jitter | — | Politeness, and not looking like a bot |
| `--dry-run` on every apply path | — | Fill everything, submit nothing |

---

## Adding a portal

This is the part built to scale. Three independent registries — **sources**
(discovery), **appliers** (submission), **refreshers** (profile freshness) — each
auto-loading every module in its package. Adding a portal means adding one file.

A new ATS with a public API:

```python
# src/jobpilot/sources/myats.py
from ..http import client, get_json, html_to_text
from .base import RawJob, SourceAdapter, register_source

@register_source("myats")
class MyATSSource(SourceAdapter):
    default_applier = "playwright_form"   # the generic form engine
    default_mode = "auto"

    async def discover(self):
        async with client() as c:
            data = await get_json(c, f"https://api.myats.com/{self.params['board']}/jobs")
        for job in data["jobs"]:
            yield RawJob(
                company=self.params["company"],
                title=job["title"],
                url=job["url"],
                description=html_to_text(job["description"]),
                external_id=str(job["id"]),
            )
```

Then in `config/sources.yaml`:

```yaml
- type: myats
  name: acme
  params: {board: acme, company: Acme}
```

`jobpilot adapters` will now list it. If its application form needs specific
selectors, add a subclass with a `FIELD_MAP` in `appliers/ats.py` — the two-pass
fill engine (declared selectors, then label-matching heuristics) is shared, so
that is usually a dozen lines.

Discovery and application are deliberately separate registries: you often find a
job on an aggregator and apply on the company's own ATS.

### Deduplication

Jobs are fingerprinted on `company + title + location + external_id`, not on
URL, so the same role found on a company board and on an aggregator collapses to
one row. The richer of the two descriptions wins.

---

## The daily profile refresh

Recruiter search on Naukri and LinkedIn ranks partly on how recently your
profile changed, so a daily touch keeps you visible. Enable one in
`config/sources.yaml` under `refreshers:` and log in once:

```bash
jobpilot login naukri
```

The browser session persists in `data/browser/naukri`, so this is a one-time
step. The Naukri refresher either re-uploads your resume or re-saves your resume
headline — one action, once a day. The LinkedIn one verifies the session and
re-asserts "open to work"; it deliberately does nothing more.

Both are disabled by default, for the reasons at the top of this file.

---

## Cost

Two Claude calls per application that gets that far: one scoring call (low
effort, short) and one tailoring call (medium effort, longer). Your profile is
the stable prefix of both prompts and carries a cache breakpoint, so repeated
scoring reads it from cache rather than re-billing it — `test_llm_contract.py`
asserts that the prefix stays byte-identical across jobs, because any per-job
drift there would silently kill every cache hit.

To run with no API calls at all:

```bash
JOBPILOT_LLM_ENABLED=false jobpilot cycle
```

You get rule-based ranking and untailored documents — useful for testing, and
for deciding whether the ranking is worth paying to improve.

---

## Layout

```
src/jobpilot/
  pipeline.py       discover → score → tailor → apply → record
  scheduler.py      the 24/7 loop (APScheduler)
  matching/         rules.py (free filter) + llm.py (Claude scoring/tailoring)
  sources/          one module per job source
  appliers/         playwright_form.py engine + per-ATS field maps
  refreshers/       daily profile-freshness tasks
  documents/        Markdown → PDF (WeasyPrint, ReportLab fallback)
  web/              review queue UI
  models.py db.py settings.py profile.py notify.py
config/             profile.yaml, sources.yaml, resume.md
data/               SQLite db, browser profiles, generated PDFs, screenshots
```

PDF rendering tries WeasyPrint first and falls back to ReportLab, which is
pip-only — so resumes render as real PDFs with no system libraries installed.
For nicer typography: `brew install pango`.

---

## Tests

```bash
.venv/bin/python -m pytest        # 36 tests, no network, no API key
.venv/bin/ruff check src tests
```

The LLM tests use a mock transport, so they assert the exact request shape —
model, effort, cache-breakpoint placement, structured-output schema, refusal
handling — without spending a token.
