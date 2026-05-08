"""Worker function for a library batch run.

Iterates over the queue's batch jobs, honours pause/cancel events,
runs estimate/convert via the orchestrator, and surfaces decision
prompts back to the Tk thread when something needs attention.

Tk-free: this module is a pure dependency-injected function. The
caller supplies an ``on_update`` callback (which the Tk app uses
to refresh the queue) and a ``request_decision`` callback (which
the app hooks up to ``DecisionDialog`` via the cross-thread queue).
"""

from __future__ import annotations

import os
import time
from typing import Callable, List, Optional

from . import orchestrator
from . import reports
from .batch import (
    BatchAction,
    BatchOptions,
    BatchSession,
    BatchState,
    DecisionCategory,
    DecisionRequest,
    estimate_band_predicts_bloat,
    estimate_savings_below,
)
from .queue import Job, JobState


JobUpdate = Callable[[Job], None]
DecisionRequester = Callable[[DecisionRequest], None]


def run_batch(
    session: BatchSession,
    jobs: List[Job],
    on_update: JobUpdate,
    request_decision: DecisionRequester,
    on_session_update: Optional[Callable[[BatchSession], None]] = None,
) -> None:
    """Drive a batch session through the supplied job list.

    ``on_update``        - invoked after every per-job mutation.
    ``request_decision`` - asynchronously dispatches a DecisionRequest
                           to the Tk thread; the worker then waits on
                           ``session.decision_event`` for the response.
    ``on_session_update`` - optional, fires when batch counters change.
    """
    opts = session.options
    session.state = BatchState.RUNNING
    session.started_at = time.monotonic()
    session.total = len(jobs)
    if on_session_update:
        on_session_update(session)

    try:
        for job in jobs:
            if session.is_canceled():
                break
            _wait_while_paused(session)
            if session.is_canceled():
                break

            # Skip-existing. Distinct from CANCELED (user stop):
            # this is "the comic was already converted earlier" and
            # the user opted into skipping via the checkbox.
            if opts.skip_existing and os.path.exists(job.output_path) and not opts.overwrite:
                job.transition(JobState.SKIPPED)
                job.error = ""
                job.progress = 1.0
                job.progress_label = "Already converted"
                session.skipped += 1
                on_update(job)
                if on_session_update:
                    on_session_update(session)
                continue

            ok = _process_one(
                session, job, opts, on_update, request_decision, on_session_update,
            )

            # Counters.
            if job.state is JobState.COMPLETE:
                session.done += 1
            elif job.state is JobState.WARNING:
                session.warned += 1
                session.done += 1
            elif job.state is JobState.FAILED:
                session.failed += 1
            elif job.state in (JobState.CANCELED, JobState.SKIPPED):
                session.skipped += 1
            if on_session_update:
                on_session_update(session)

            if not ok and session.is_canceled():
                break

    finally:
        session.finished_at = time.monotonic()
        if not session.is_canceled():
            session.state = BatchState.COMPLETE
        if on_session_update:
            on_session_update(session)
        if opts.reports_dir:
            try:
                reports.save_batch_reports(
                    jobs, opts.reports_dir,
                    extra={
                        "input_root": opts.input_root,
                        "output_root": opts.output_root,
                        "profile": opts.profile,
                    },
                )
            except OSError:
                # Non-fatal: batch is done; report failure is loggable
                # but we don't escalate to the user mid-cleanup.
                pass


# ----------------------------------------------------------------------
# Per-job dispatch
# ----------------------------------------------------------------------


def _process_one(
    session: BatchSession,
    job: Job,
    opts: BatchOptions,
    on_update: JobUpdate,
    request_decision: DecisionRequester,
    on_session_update,
) -> bool:
    """Run estimate (if requested) then convert. Decision prompts
    can change the profile, swap to Original, skip, retry, or stop
    the batch. Returns False if the batch was canceled."""

    # Optional estimate first.
    if opts.estimate_first or opts.estimate_only:
        ok = orchestrator.run_estimate(job, on_update=on_update)
        if not ok:
            if session.is_canceled():
                return False
            # Estimate itself failed - treat as convert failure.
            decision = _ask_or_default(
                session, request_decision, job,
                category=DecisionCategory.UNSUPPORTED,
                summary="Estimate failed for this file.",
                detail=job.error or "(no detail)",
                suggested=BatchAction.SKIP,
                pause=opts.pause_on_failure,
            )
            return _apply_decision(session, job, decision, opts)

        # Bloat / low-savings checks.
        savings = job.estimate.estimated_savings if job.estimate else ""
        if opts.pause_on_predicted_bloat and estimate_band_predicts_bloat(savings):
            decision = _ask_or_default(
                session, request_decision, job,
                category=DecisionCategory.BLOAT_RISK,
                summary=(
                    f"Estimated savings band: {savings or '(unknown)'}.  "
                    f"The output may be larger than the input."
                ),
                detail=job.estimate.raw_text if job.estimate else "",
                suggested=BatchAction.USE_ORIGINAL,
                pause=True,
            )
            keep_going = _apply_decision(session, job, decision, opts)
            if not keep_going:
                return False

        if opts.low_savings_threshold_pct > 0 and \
                estimate_savings_below(savings, opts.low_savings_threshold_pct):
            decision = _ask_or_default(
                session, request_decision, job,
                category=DecisionCategory.LOW_SAVINGS,
                summary=(
                    f"Estimated savings band: {savings or '(unknown)'}.  "
                    f"Below {opts.low_savings_threshold_pct:.0f}% threshold."
                ),
                detail=job.estimate.raw_text if job.estimate else "",
                suggested=BatchAction.SKIP,
                pause=True,
            )
            keep_going = _apply_decision(session, job, decision, opts)
            if not keep_going:
                return False

        if opts.estimate_only:
            # Mark the job as Complete so reports show it ran.
            if job.state is JobState.PENDING:
                job.transition(JobState.COMPLETE)
                on_update(job)
            return True

    # Convert step. Loop here so RETRY can re-run.
    while True:
        if session.is_canceled():
            return False
        _wait_while_paused(session)
        if session.is_canceled():
            return False

        ok = orchestrator.run_convert(
            job, on_update=on_update,
            overwrite=opts.overwrite,
            cpu_mode=opts.cpu_mode,
            no_thumbnails=opts.no_thumbnails,
            validate=opts.validate_after,
        )

        if session.is_canceled():
            return False

        if not ok:
            decision = _ask_or_default(
                session, request_decision, job,
                category=DecisionCategory.CONVERT_FAIL,
                summary="Conversion failed.",
                detail=job.error or "(no detail)",
                suggested=BatchAction.SKIP,
                pause=opts.pause_on_failure,
            )
            keep = _apply_decision(session, job, decision, opts)
            if not keep:
                return False
            if decision is not None and decision.action == BatchAction.RETRY.value:
                job.reset_to_pending()
                continue
            return True

        # Audit / validation hooks.
        if job.state is JobState.WARNING and opts.pause_on_warning:
            audit_note = (job.result.audit if job.result else "") or "(no audit detail)"
            decision = _ask_or_default(
                session, request_decision, job,
                category=DecisionCategory.AUDIT_FAIL,
                summary="Conversion finished with audit warnings.",
                detail=audit_note,
                suggested=BatchAction.CONTINUE,
                pause=True,
            )
            keep = _apply_decision(session, job, decision, opts)
            if not keep:
                return False
            if decision is not None and decision.action == BatchAction.RETRY.value:
                job.reset_to_pending()
                continue

        return True


# ----------------------------------------------------------------------
# Decision plumbing
# ----------------------------------------------------------------------


def _ask_or_default(
    session: BatchSession,
    request_decision: DecisionRequester,
    job: Job,
    *,
    category: DecisionCategory,
    summary: str,
    detail: str,
    suggested: BatchAction,
    pause: bool,
):
    """If pause is False, return None (caller treats this as auto-skip
    semantics). Otherwise check sticky-decision cache; if missing,
    ask the user via request_decision and block on the session's
    decision_event."""
    if not pause:
        return None
    sticky = session.sticky_decisions.get(category)
    if sticky is not None:
        return sticky

    request = DecisionRequest(
        category=category,
        job_filename=job.filename,
        job_relative_path=job.display_path,
        summary=summary,
        detail=detail,
        suggested_action=suggested,
    )
    session.decision_request = request
    session.decision_response = None
    session.decision_event.clear()
    session.state = BatchState.AWAITING_DECISION
    request_decision(request)

    while not session.decision_event.is_set():
        if session.is_canceled():
            session.decision_request = None
            return None
        if session.decision_event.wait(timeout=0.1):
            break

    response = session.decision_response
    session.decision_request = None
    session.decision_response = None
    session.decision_event.clear()
    if session.state is BatchState.AWAITING_DECISION:
        session.state = BatchState.RUNNING

    if response is not None and response.apply_to_similar:
        sticky_copy = type(response)(
            action=response.action,
            profile=response.profile,
            apply_to_similar=False,
        )
        session.sticky_decisions[category] = sticky_copy

    return response


def _apply_decision(
    session: BatchSession,
    job: Job,
    decision,
    opts: BatchOptions,
) -> bool:
    """Adjust ``job`` based on the decision (or fall back to skip
    when no decision was returned). Returns False if the user
    asked to stop the batch entirely."""
    if decision is None:
        # No prompt was shown; preserve whatever state run_convert
        # left the job in. Caller continues with the next job.
        return True
    action = decision.action
    if action == BatchAction.STOP.value:
        session.request_cancel()
        return False
    if action == BatchAction.SKIP.value:
        if job.state not in (JobState.COMPLETE, JobState.WARNING):
            job.transition(JobState.CANCELED)
            job.error = "skipped by user decision"
        return True
    if action == BatchAction.CONTINUE.value:
        # Whatever happened stays as-is.
        return True
    if action == BatchAction.RETRY.value:
        return True
    if action == BatchAction.CHANGE_PROFILE.value and decision.profile:
        job.profile = decision.profile
        job.reset_to_pending()
        return True
    if action == BatchAction.USE_ORIGINAL.value:
        job.profile = "original"
        job.reset_to_pending()
        return True
    return True


# ----------------------------------------------------------------------
# Pause helper
# ----------------------------------------------------------------------


def _wait_while_paused(session: BatchSession) -> None:
    while session.is_paused() and not session.is_canceled():
        time.sleep(0.1)
