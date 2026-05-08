"""Batch report writers - Markdown, CSV, JSON.

The writers consume a list of ``Job`` objects after a batch run
and emit machine-readable artefacts the user can archive or feed
into other tooling. JSON is the authoritative format; CSV is
spreadsheet-friendly; Markdown is the human summary.

Outputs are written under a chosen directory with a deterministic
``panl-batch-report-YYYYMMDD-HHMMSS.<ext>`` naming scheme so a
nightly batch produces a clean archival trail.
"""

from __future__ import annotations

import csv
import json
import os
from dataclasses import asdict
from datetime import datetime
from typing import List, Sequence, Tuple

from . import __version__
from .queue import Job, JobState


REPORT_BASENAME = "panl-batch-report"
DEFAULT_FORMATS: Tuple[str, ...] = ("md", "csv", "json")


# ----------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------


def save_batch_reports(
    jobs: Sequence[Job],
    dest_dir: str,
    *,
    base_name: str = REPORT_BASENAME,
    formats: Sequence[str] = DEFAULT_FORMATS,
    timestamp: str = "",
    extra: dict = None,
) -> List[str]:
    """Write batch reports in the requested formats. Returns the
    list of paths written (in the same order as ``formats``).

    ``extra`` is dropped into the JSON report under the ``"meta"``
    key; useful for batch-level fields like input/output roots and
    the profile that was selected.
    """
    os.makedirs(dest_dir, exist_ok=True)
    if not timestamp:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")

    written: List[str] = []
    for fmt in formats:
        fmt_l = fmt.lower()
        path = os.path.join(dest_dir, f"{base_name}-{timestamp}.{fmt_l}")
        if fmt_l == "json":
            _write_json(jobs, path, extra=extra, timestamp=timestamp)
        elif fmt_l == "csv":
            _write_csv(jobs, path)
        elif fmt_l in ("md", "markdown"):
            _write_md(jobs, path, extra=extra, timestamp=timestamp)
        else:
            raise ValueError(f"unknown report format: {fmt!r}")
        written.append(path)
    return written


# ----------------------------------------------------------------------
# Per-job structured view
# ----------------------------------------------------------------------


def job_to_record(job: Job) -> dict:
    """Plain dict representation of one job suitable for JSON / CSV.

    Threading internals (events, callbacks) are dropped; only data
    relevant to a post-mortem is kept."""
    rec = {
        "job_id": job.job_id,
        "input_path": job.input_path,
        "output_path": job.output_path,
        "relative_path": job.relative_path or "",
        "profile": job.profile,
        "state": job.state.value,
        "error": job.error or "",
    }
    if job.estimate is not None:
        rec["estimate"] = {
            "estimated_size":   job.estimate.estimated_size or "",
            "estimated_savings": job.estimate.estimated_savings or "",
            "recommendation":   job.estimate.recommendation or "",
            "warning":          job.estimate.warning or "",
        }
    if job.result is not None:
        rec["result"] = {
            "input_size":  job.result.input_size or "",
            "output_size": job.result.output_size or "",
            "saved_pct":   job.result.saved_pct or "",
            "pages":       job.result.pages or "",
            "tiles":       job.result.tiles or "",
            "elapsed":     job.result.elapsed or "",
            "audit":       job.result.audit or "",
            "validation":  job.result.validation or "",
        }
    return rec


# ----------------------------------------------------------------------
# Writers
# ----------------------------------------------------------------------


def _write_json(jobs, path: str, *, extra=None, timestamp: str) -> None:
    payload = {
        "tool": "PANL Toolbox Graphic",
        "tool_version": __version__,
        "generated_at": timestamp,
        "meta": extra or {},
        "summary": _summary(jobs),
        "jobs": [job_to_record(j) for j in jobs],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, default=str)


CSV_FIELDS = (
    "relative_path", "input_path", "output_path",
    "profile", "state",
    "input_size", "output_size", "saved_pct",
    "pages", "tiles", "elapsed",
    "audit", "validation",
    "estimate_savings", "estimate_size", "recommendation",
    "error",
)


def _write_csv(jobs, path: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for job in jobs:
            rec = job_to_record(job)
            est = rec.get("estimate", {}) or {}
            res = rec.get("result", {}) or {}
            writer.writerow({
                "relative_path":     rec["relative_path"],
                "input_path":        rec["input_path"],
                "output_path":       rec["output_path"],
                "profile":           rec["profile"],
                "state":             rec["state"],
                "input_size":        res.get("input_size", ""),
                "output_size":       res.get("output_size", ""),
                "saved_pct":         res.get("saved_pct", ""),
                "pages":             res.get("pages", ""),
                "tiles":             res.get("tiles", ""),
                "elapsed":           res.get("elapsed", ""),
                "audit":             res.get("audit", ""),
                "validation":        res.get("validation", ""),
                "estimate_savings":  est.get("estimated_savings", ""),
                "estimate_size":     est.get("estimated_size", ""),
                "recommendation":    est.get("recommendation", ""),
                "error":             rec["error"],
            })


def _write_md(jobs, path: str, *, extra=None, timestamp: str) -> None:
    summary = _summary(jobs)
    lines = []
    lines.append("# PANL batch report")
    lines.append("")
    lines.append(f"_Generated_: {timestamp}")
    lines.append(f"_Tool_: PANL Toolbox Graphic {__version__}")
    if extra:
        for k, v in extra.items():
            lines.append(f"_{k}_: {v}")
    lines.append("")

    lines.append("## Summary")
    lines.append("")
    lines.append(f"- Total jobs: {summary['total']}")
    lines.append(f"- Complete: {summary['complete']}")
    lines.append(f"- Warning: {summary['warning']}")
    lines.append(f"- Failed: {summary['failed']}")
    lines.append(f"- Skipped/canceled: {summary['skipped']}")
    if summary["bytes_input"] > 0:
        lines.append(f"- Total input bytes: {summary['bytes_input']:,}")
    lines.append("")

    lines.append("## Files")
    lines.append("")
    lines.append("| File | Status | Saved | Output | Audit | Validation |")
    lines.append("|------|--------|-------|--------|-------|------------|")
    for job in jobs:
        rec = job_to_record(job)
        res = rec.get("result", {}) or {}
        rel = rec["relative_path"] or os.path.basename(rec["input_path"])
        saved = res.get("saved_pct", "") or "-"
        output_size = res.get("output_size", "") or "-"
        audit = res.get("audit", "") or "-"
        validation = res.get("validation", "") or "-"
        # Markdown: pipe characters in cells must be escaped.
        rel_escaped = rel.replace("|", "\\|")
        lines.append(
            f"| {rel_escaped} | {rec['state']} | {saved} | {output_size} | "
            f"{audit} | {validation} |"
        )
    lines.append("")

    failed_jobs = [j for j in jobs if j.state in (JobState.FAILED, JobState.WARNING)]
    if failed_jobs:
        lines.append("## Failures and warnings")
        lines.append("")
        for job in failed_jobs:
            rel = job.relative_path or os.path.basename(job.input_path)
            lines.append(f"### {rel}  *(`{job.state.value}`)*")
            lines.append("")
            if job.error:
                lines.append("```")
                lines.append(job.error)
                lines.append("```")
                lines.append("")
            if job.result and (job.result.audit or job.result.validation):
                if job.result.audit:
                    lines.append(f"- Audit: {job.result.audit}")
                if job.result.validation:
                    lines.append(f"- Validation: {job.result.validation}")
                lines.append("")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def _summary(jobs) -> dict:
    total = len(jobs)
    complete = sum(1 for j in jobs if j.state is JobState.COMPLETE)
    warning  = sum(1 for j in jobs if j.state is JobState.WARNING)
    failed   = sum(1 for j in jobs if j.state is JobState.FAILED)
    # Skipped covers both explicit user cancel and the "output
    # already exists" precondition. Both are non-failures.
    skipped  = sum(
        1 for j in jobs
        if j.state in (JobState.CANCELED, JobState.SKIPPED)
    )
    bytes_input = 0
    for j in jobs:
        try:
            bytes_input += os.path.getsize(j.input_path)
        except OSError:
            pass
    return {
        "total":    total,
        "complete": complete,
        "warning":  warning,
        "failed":   failed,
        "skipped":  skipped,
        "bytes_input": bytes_input,
    }
