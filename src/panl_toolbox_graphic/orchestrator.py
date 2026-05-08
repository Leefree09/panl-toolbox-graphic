"""Glue between the queue and the backend.

The Tk app calls these functions from a worker thread. They drive
a single ``Job`` through estimate / convert / validate, updating
the job's state via callbacks so the UI can refresh its row.

No Tk imports here - keeps the orchestration unit-testable.
"""

from __future__ import annotations

import os
from typing import Callable, Optional

from . import backend
from .queue import (
    ConvertResult,
    EstimateResult,
    Job,
    JobState,
)


JobUpdate = Callable[[Job], None]


# ----------------------------------------------------------------------
# Result parsers
# ----------------------------------------------------------------------


def _value(kv: dict, *names: str) -> Optional[str]:
    for n in names:
        if n in kv:
            return kv[n]
    return None


def parse_convert_result(stdout: str, output_path: str) -> ConvertResult:
    kv = backend.parse_summary_kv(stdout)
    return ConvertResult(
        output_path=output_path,
        input_size=_value(kv, "Input"),
        output_size=_value(kv, "Output"),
        saved_pct=_value(kv, "Saved"),
        pages=_value(kv, "Pages"),
        tiles=_value(kv, "Tiles"),
        elapsed=_value(kv, "Time"),
        profile=_value(kv, "Profile"),
        audit=_value(kv, "Audit"),
        validation=_value(kv, "Validation"),
        raw_text=stdout,
    )


def parse_estimate_result(stdout: str) -> EstimateResult:
    """Cheap heuristic parser. The CLI's estimate output is
    human-formatted; we pick out the obvious lines and dump the
    rest into ``raw_text`` so the UI can show the full report
    in a details panel."""
    estimated_size = None
    estimated_savings = None
    recommendation = None
    warning = None

    for line in stdout.splitlines():
        s = line.strip()
        low = s.lower()
        if low.startswith("estimated output"):
            _, _, value = s.partition(":")
            estimated_size = value.strip() or None
        elif low.startswith("estimated savings"):
            _, _, value = s.partition(":")
            estimated_savings = value.strip() or None
        elif low.startswith("recommendation"):
            _, _, value = s.partition(":")
            recommendation = value.strip() or None
        elif low.startswith("reason") or low.startswith("warning"):
            _, _, value = s.partition(":")
            warning = (value or s).strip() or None
    return EstimateResult(
        raw_text=stdout,
        estimated_savings=estimated_savings,
        estimated_size=estimated_size,
        recommendation=recommendation,
        warning=warning,
    )


# ----------------------------------------------------------------------
# Step runners
# ----------------------------------------------------------------------


def run_estimate(
    job: Job,
    on_update: JobUpdate,
    *,
    sample_pages: Optional[int] = None,
) -> bool:
    """Run estimate against ``job.input_path``. Returns True on
    successful completion (regardless of recommendation).

    The CLI's estimate runs the smart-tile selector on a subset of
    pages and emits the same ``page N/M`` progress lines as a real
    convert. We hook the same parser so the GUI's progress bar
    advances per sampled page instead of staying at 0% for the
    whole estimate.
    """
    job.transition(JobState.ESTIMATING)
    job.progress = 0.0
    job.progress_label = "Sampling pages..."
    on_update(job)

    def on_progress(p):
        job.progress = max(job.progress, p.fraction)
        job.progress_label = f"Sampling page {p.page}/{p.total}"
        if p.eta:
            job.progress_label += f"   ETA {p.eta}"
        on_update(job)

    args = backend.build_estimate_args(
        job.input_path, profile=job.profile, sample_pages=sample_pages,
    )
    completed = backend.run_panl(
        args,
        on_progress=on_progress,
        cancel_check=job.cancel_event.is_set,
    )

    if job.cancel_event.is_set():
        job.error = "Canceled by user"
        on_update(job)
        return False

    if completed.returncode != 0:
        job.transition(JobState.FAILED)
        job.error = (completed.stderr or completed.stdout or "estimate failed").strip()
        on_update(job)
        return False

    job.estimate = parse_estimate_result(completed.stdout)
    # Estimate isn't a terminal state; bounce back to pending so
    # the UI can let the user click Convert.
    job.state = JobState.PENDING
    job.progress = 0.0
    job.progress_label = ""
    on_update(job)
    return True


def run_convert(
    job: Job,
    on_update: JobUpdate,
    *,
    overwrite: bool = False,
    cpu_mode: Optional[str] = None,
    no_thumbnails: bool = False,
    validate: bool = True,
) -> bool:
    """Run conversion. Returns True on success (validation passed if
    requested), False on failure or cancellation.

    The CLI writes to a sibling ``<output>.panl.tmp`` first; on
    success the temp file is atomically renamed onto the final
    path. This way a crash mid-encode never half-overwrites an
    existing ``<output>.panl`` and a partial file isn't visible
    to other readers (e.g. a library scanner running in another
    window).
    """
    if os.path.exists(job.output_path) and not overwrite:
        # Not a failure: the comic was already converted earlier.
        # Mark the row Skipped (not Failed) and keep the run going
        # so a multi-job worker doesn't report "errors" for files
        # the user already has.
        job.transition(JobState.SKIPPED)
        job.error = ""
        job.progress = 1.0
        job.progress_label = "Already converted"
        on_update(job)
        return True

    # Make sure the parent dir exists - batch mode mirrors the
    # input tree, so we may need new directories.
    parent = os.path.dirname(job.output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    temp_path = job.output_path + ".tmp"
    # Clean up a stale temp from a previous failed run before we
    # ask the CLI to write over it.
    if os.path.exists(temp_path):
        try:
            os.remove(temp_path)
        except OSError as exc:
            job.transition(JobState.FAILED)
            job.error = f"could not remove stale temp file {temp_path}: {exc}"
            on_update(job)
            return False

    job.transition(JobState.CONVERTING)
    job.progress = 0.0
    job.progress_label = "Starting..."
    on_update(job)

    opts = backend.ConvertOptions(
        profile=job.profile,
        output_path=temp_path,
        overwrite=True,        # we own the temp path; safe to overwrite
        validate=validate,
        cpu_mode=cpu_mode,
        no_thumbnails=no_thumbnails,
    )
    args = backend.build_convert_args(job.input_path, opts)

    # Phase machine for the convert run. We can't rely on substring
    # matches against the engine's stderr alone: the engine prints
    # an early line like 'Visual audit: risky-only (repair on)'
    # during setup, which used to trip an instant jump to AUDITING.
    # Instead we drive transitions off concrete signals:
    #   encoding:  page-progress events. Bar moves with p.fraction.
    #   auditing:  page == total (encode done). Bar pinned at 100%.
    #   validating: a late 'Validation' summary line (only the
    #              public CLI wrapper prints this, after the audit).
    phase = "encoding"

    def _enter_audit_phase():
        nonlocal phase
        if phase == "encoding":
            phase = "auditing"
            job.transition(JobState.AUDITING)
            job.progress = 1.0
            job.progress_label = "Auditing..."
            on_update(job)

    def on_progress(p):
        if phase == "encoding":
            job.progress = max(job.progress, p.fraction)
            job.progress_label = f"Page {p.page}/{p.total}"
            if p.eta:
                job.progress_label += f"   ETA {p.eta}"
            on_update(job)
            if p.total and p.page >= p.total:
                _enter_audit_phase()

    def on_stdout_line(line: str):
        nonlocal phase
        s = line.strip()
        # 'Visual audit time:' only appears in the post-encode
        # summary block; safe as a fallback in case page-progress
        # never delivered a final 'page N/N' line.
        if phase == "encoding" and s.startswith("Visual audit time"):
            _enter_audit_phase()
        # The public wrapper prints 'Validation:' at the very end
        # of the summary. Earlier engine output never starts a line
        # with that token.
        if phase != "validating" and s.startswith("Validation"):
            phase = "validating"
            job.transition(JobState.VALIDATING)
            job.progress = 1.0
            job.progress_label = "Validating..."
            on_update(job)

    completed = backend.run_panl(
        args,
        on_stdout_line=on_stdout_line,
        on_progress=on_progress,
        cancel_check=job.cancel_event.is_set,
    )

    if job.cancel_event.is_set():
        # Best-effort cleanup of the temp file.
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        job.error = "Canceled by user"
        on_update(job)
        return False

    if completed.returncode != 0:
        job.transition(JobState.FAILED)
        job.error = (completed.stderr or completed.stdout or "conversion failed").strip()
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        on_update(job)
        return False

    # Conversion succeeded; atomically swap the temp file in.
    try:
        os.replace(temp_path, job.output_path)
    except OSError as exc:
        job.transition(JobState.FAILED)
        job.error = f"could not finalise output: {exc}"
        on_update(job)
        return False

    job.result = parse_convert_result(completed.stdout, job.output_path)
    # If audit recorded any failures or repairs, escalate to WARNING.
    audit = (job.result.audit or "").lower()
    repairs = "repair" in audit and "0 repair" not in audit
    failures = "fail" in audit and "0 fail" not in audit
    if repairs or failures or "warn" in audit:
        job.transition(JobState.WARNING)
    else:
        job.transition(JobState.COMPLETE)
    job.progress = 1.0
    job.progress_label = "Done"
    on_update(job)
    return True


def render_report(job: Job) -> str:
    """Build a copy/pasteable text report for one job."""
    lines = [f"PANL conversion report: {job.filename}"]
    lines.append(f"Input  : {job.input_path}")
    lines.append(f"Output : {job.output_path}")
    lines.append(f"Profile: {job.profile}")
    lines.append(f"Status : {job.state_label}")

    if job.state is JobState.SKIPPED:
        # Skipped is a normal outcome. Show a friendly note instead
        # of the "Error" block so the Details pane doesn't read as
        # a failure.
        lines.append("")
        lines.append("Skipped")
        lines.append(
            f"  The output file already exists; this comic was not "
            f"reconverted."
        )
        lines.append(
            f"  Enable 'Overwrite existing files' in Advanced "
            f"settings to replace it."
        )
        return "\n".join(lines)

    if job.estimate:
        lines.append("")
        lines.append("Estimate")
        if job.estimate.estimated_size:
            lines.append(f"  Estimated output : {job.estimate.estimated_size}")
        if job.estimate.estimated_savings:
            lines.append(f"  Estimated savings: {job.estimate.estimated_savings}")
        if job.estimate.recommendation:
            lines.append(f"  Recommendation   : {job.estimate.recommendation}")
        if job.estimate.warning:
            lines.append(f"  Note             : {job.estimate.warning}")
    if job.result:
        lines.append("")
        lines.append("Conversion")
        for label, value in (
            ("Input ",     job.result.input_size),
            ("Output",     job.result.output_size),
            ("Saved ",     job.result.saved_pct),
            ("Pages ",     job.result.pages),
            ("Tiles ",     job.result.tiles),
            ("Time  ",     job.result.elapsed),
            ("Profile",    job.result.profile),
            ("Audit ",     job.result.audit),
            ("Validation", job.result.validation),
        ):
            if value:
                lines.append(f"  {label}: {value}")
    if job.error and job.state is JobState.FAILED:
        lines.append("")
        lines.append("Error")
        lines.append(f"  {job.error}")
    return "\n".join(lines)
