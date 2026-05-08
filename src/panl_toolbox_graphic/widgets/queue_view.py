"""Queue Treeview widget."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, List, Optional

from .. import profiles
from ..queue import Job, JobState


COLUMNS = (
    ("filename",  "File",     320, "w"),
    ("size",      "Size",     90,  "e"),
    ("profile",   "Profile",  110, "w"),
    ("estimate",  "Estimate", 140, "w"),
    ("status",    "Status",   100, "w"),
    ("progress",  "Progress", 160, "w"),
    ("result",    "Result",   180, "w"),
)


class QueueView(ttk.Frame):
    """A Treeview-based queue table with one row per job.

    The widget is read-only; the parent app drives all updates by
    calling :meth:`refresh` after mutating the underlying job list.
    """

    def __init__(
        self,
        master: tk.Misc,
        jobs: List[Job],
        on_select: Optional[Callable[[Optional[Job]], None]] = None,
    ):
        super().__init__(master)
        self._jobs = jobs
        self._on_select = on_select
        self._row_id_to_job: dict = {}

        column_keys = [c[0] for c in COLUMNS]
        self.tree = ttk.Treeview(
            self,
            columns=column_keys,
            show="headings",
            selectmode="browse",
            height=10,
        )
        for key, label, width, anchor in COLUMNS:
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, anchor=anchor, stretch=(key == "filename"))

        vsb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        # Row colour tags by state.
        self.tree.tag_configure("complete", foreground="#0a7f2e")
        self.tree.tag_configure("warning",  foreground="#a07000")
        self.tree.tag_configure("failed",   foreground="#a01010")
        self.tree.tag_configure("active",   foreground="#1050a0")
        # Skipped is neutral grey - not a failure, just "didn't run".
        self.tree.tag_configure("skipped",  foreground="#666666")

        self.tree.bind("<<TreeviewSelect>>", self._handle_select)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def refresh(self) -> None:
        """Rebuild the table from the current ``jobs`` list."""
        selected_job_id = None
        sel = self.tree.selection()
        if sel:
            selected_job_id = self._row_id_to_job.get(sel[0])

        self.tree.delete(*self.tree.get_children(""))
        self._row_id_to_job.clear()

        for job in self._jobs:
            row_values = self._row_for(job)
            tag = self._tag_for(job)
            row_id = self.tree.insert(
                "", "end",
                values=row_values,
                tags=(tag,) if tag else (),
            )
            self._row_id_to_job[row_id] = job.job_id
            if selected_job_id and job.job_id == selected_job_id:
                self.tree.selection_set(row_id)

    def selected_job(self) -> Optional[Job]:
        sel = self.tree.selection()
        if not sel:
            return None
        job_id = self._row_id_to_job.get(sel[0])
        if not job_id:
            return None
        for j in self._jobs:
            if j.job_id == job_id:
                return j
        return None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _row_for(self, job: Job) -> tuple:
        # Estimate column shows savings + recommendation if we have them.
        if job.estimate:
            est = job.estimate
            est_text = est.estimated_savings or est.estimated_size or "ran"
            if est.recommendation:
                est_text = f"{est_text} ({est.recommendation})"
        else:
            est_text = "-"

        # Result column. Includes the per-file elapsed time so the
        # user can see how long each conversion took at a glance,
        # not just how long the in-flight one is taking.
        if job.state is JobState.SKIPPED:
            # Skipped is a normal outcome ("output already exists"),
            # not an error. Don't say "error - see details".
            result_text = "already converted"
        elif job.result:
            saved = job.result.saved_pct or "?"
            elapsed = job.result.elapsed
            if elapsed:
                result_text = f"saved {saved} in {elapsed}"
            else:
                result_text = f"saved {saved}"
        elif job.state is JobState.FAILED and job.error:
            result_text = "error - see details"
        elif job.state is JobState.CANCELED:
            result_text = "canceled"
        else:
            result_text = "-"

        # Progress column.
        if job.state in (JobState.CONVERTING, JobState.AUDITING, JobState.VALIDATING, JobState.ESTIMATING):
            pct = int(job.progress * 100)
            progress_text = f"{pct:3d}%  {job.progress_label}".strip()
        elif job.state in (JobState.COMPLETE, JobState.WARNING, JobState.SKIPPED):
            progress_text = "100%"
        else:
            progress_text = "-"

        # Size column.
        try:
            import os
            size_bytes = os.path.getsize(job.input_path)
            size_text = _fmt_size(size_bytes)
        except OSError:
            size_text = "?"

        return (
            job.display_path,
            size_text,
            profiles.display_name(job.profile),
            est_text,
            job.state_label,
            progress_text,
            result_text,
        )

    def _tag_for(self, job: Job) -> Optional[str]:
        if job.state is JobState.COMPLETE:
            return "complete"
        if job.state is JobState.WARNING:
            return "warning"
        if job.state is JobState.FAILED:
            return "failed"
        if job.state is JobState.CANCELED:
            return "failed"
        if job.state is JobState.SKIPPED:
            return "skipped"
        if job.state in (JobState.CONVERTING, JobState.ESTIMATING,
                         JobState.AUDITING, JobState.VALIDATING):
            return "active"
        return None

    def _handle_select(self, _event=None):
        if self._on_select:
            self._on_select(self.selected_job())


def _fmt_size(n: float) -> str:
    """Local copy of size formatter so the widget doesn't import
    backend (keeps it Tk-only)."""
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(n)} {unit}"
            return f"{n:.2f} {unit}"
        n /= 1024.0
    return f"{n:.2f} TB"
