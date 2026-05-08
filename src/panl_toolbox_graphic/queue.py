"""Job queue model.

A ``Job`` represents one input file the user has added. It moves
through a small state machine as the GUI runs estimate / convert /
validate against it. The queue itself is a plain list - the GUI
holds the canonical copy and updates it directly.

The state machine is intentionally tiny so the UI can render a
status badge for every row without tracking implementation
details.
"""

from __future__ import annotations

import os
import threading
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from . import backend


class JobState(str, Enum):
    PENDING    = "pending"
    ESTIMATING = "estimating"
    CONVERTING = "converting"
    AUDITING   = "auditing"
    VALIDATING = "validating"
    COMPLETE   = "complete"
    WARNING    = "warning"
    FAILED     = "failed"
    CANCELED   = "canceled"
    # Distinct from CANCELED (which is "user stopped this job") and
    # FAILED (which is "the converter exited non-zero"). SKIPPED is
    # "didn't run because a precondition wasn't met" - typically the
    # output file already exists. Treated as a success-ish outcome
    # in totals; not coloured as an error.
    SKIPPED    = "skipped"


# Display labels for the status column. Keep them short so a narrow
# Treeview column still shows them in full.
STATE_LABELS = {
    JobState.PENDING:    "Pending",
    JobState.ESTIMATING: "Estimating",
    JobState.CONVERTING: "Converting",
    JobState.AUDITING:   "Auditing",
    JobState.VALIDATING: "Validating",
    JobState.COMPLETE:   "Complete",
    JobState.WARNING:    "Warning",
    JobState.FAILED:     "Failed",
    JobState.CANCELED:   "Canceled",
    JobState.SKIPPED:    "Skipped",
}


# Terminal states - no further transitions allowed without an
# explicit reset.
_TERMINAL = frozenset({
    JobState.COMPLETE, JobState.WARNING, JobState.FAILED,
    JobState.CANCELED, JobState.SKIPPED,
})


@dataclass
class EstimateResult:
    raw_text: str = ""
    estimated_savings: Optional[str] = None  # e.g. "+58%"
    estimated_size: Optional[str] = None
    recommendation: Optional[str] = None
    warning: Optional[str] = None


@dataclass
class ConvertResult:
    output_path: str = ""
    input_size: Optional[str] = None
    output_size: Optional[str] = None
    saved_pct: Optional[str] = None
    pages: Optional[str] = None
    tiles: Optional[str] = None
    elapsed: Optional[str] = None
    profile: Optional[str] = None
    audit: Optional[str] = None
    validation: Optional[str] = None
    raw_text: str = ""


@dataclass
class Job:
    input_path: str
    output_path: str
    profile: str = "recommended"
    state: JobState = JobState.PENDING
    progress: float = 0.0   # 0.0 .. 1.0
    progress_label: str = ""
    estimate: Optional[EstimateResult] = None
    result: Optional[ConvertResult] = None
    error: str = ""
    job_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    cancel_event: threading.Event = field(default_factory=threading.Event)

    # Set when the job came from a library batch scan; preserves the
    # input-tree relative path for display + reporting. Free-form
    # single-file jobs leave this empty.
    relative_path: str = ""

    @property
    def filename(self) -> str:
        return os.path.basename(self.input_path)

    @property
    def display_path(self) -> str:
        """What the queue shows in the File column."""
        if self.relative_path:
            return self.relative_path.replace(os.sep, "/")
        return self.filename

    @property
    def state_label(self) -> str:
        return STATE_LABELS.get(self.state, self.state.value)

    @property
    def is_terminal(self) -> bool:
        return self.state in _TERMINAL

    def transition(self, target: JobState) -> None:
        """Move the job into a new state.

        Same-state transitions are no-ops. Once terminal, the job
        only moves on a manual reset (``reset_to_pending``).
        """
        if self.state is target:
            return
        if self.is_terminal:
            return
        self.state = target

    def reset_to_pending(self) -> None:
        self.state = JobState.PENDING
        self.progress = 0.0
        self.progress_label = ""
        self.error = ""
        self.result = None
        self.estimate = None
        self.cancel_event = __import__("threading").Event()

    def request_cancel(self) -> None:
        self.cancel_event.set()
        if not self.is_terminal:
            # Mark canceled now; the worker thread will observe the
            # event and stop on the next line of output.
            self.state = JobState.CANCELED


# ----------------------------------------------------------------------
# Queue helpers
# ----------------------------------------------------------------------


def add_input(jobs: list, input_path: str, output_dir: Optional[str] = None,
              profile: str = "recommended") -> Optional[Job]:
    """Append a job for ``input_path`` if not already in the queue.

    Returns the new job, or None if the input already had a job
    (matched on absolute path)."""
    abs_in = os.path.abspath(input_path)
    for j in jobs:
        if os.path.abspath(j.input_path) == abs_in:
            return None
    out_path = backend.default_output_path(input_path, output_dir)
    job = Job(input_path=input_path, output_path=out_path, profile=profile)
    jobs.append(job)
    return job


def find_job(jobs: list, job_id: str) -> Optional[Job]:
    for j in jobs:
        if j.job_id == job_id:
            return j
    return None


def pending_jobs(jobs: list) -> list:
    return [j for j in jobs if j.state is JobState.PENDING]


def has_active_job(jobs: list) -> bool:
    return any(
        j.state in (JobState.ESTIMATING, JobState.CONVERTING,
                    JobState.AUDITING, JobState.VALIDATING)
        for j in jobs
    )
