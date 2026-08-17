"""Manual applier — prepares everything, submits nothing.

Used for portals where automated submission is prohibited or unreliable
(Workday account flows, LinkedIn, Naukri, unknown ATSs). The tailored resume and
cover letter are already on disk; this just parks the job in the review queue
with a direct link.
"""

from __future__ import annotations

from .base import ApplicationPayload, ApplicationResult, Applier, register_applier


@register_applier("manual")
class ManualApplier(Applier):
    can_submit = False
    uses_browser = False

    async def apply(
        self, payload: ApplicationPayload, *, dry_run: bool = False
    ) -> ApplicationResult:
        return ApplicationResult(
            ok=True,
            status="needs_human",
            detail=(
                f"Documents prepared. Apply at {payload.apply_url or payload.job_url} "
                f"({payload.company} — {payload.title})."
            ),
        )
