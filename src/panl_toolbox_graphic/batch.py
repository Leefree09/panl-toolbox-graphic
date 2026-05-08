"""Batch session: options, pause/resume/cancel, decision memory.

Tk-free so the orchestration is unit-testable without a display.
The Tk app holds one ``BatchSession`` while a library batch is in
flight; the worker thread reads the session's events to decide
whether to keep going, wait, stop, or hand a decision back to the
user.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, List, Optional


# ----------------------------------------------------------------------
# Public profile helpers (mirrors panl_toolbox_graphic.profiles, but
# imports lazily so this module stays UI-agnostic and importable in
# tests that patch profiles).
# ----------------------------------------------------------------------


def _profile_names() -> List[str]:
    from . import profiles
    return list(profiles.PROFILES.keys())


# ----------------------------------------------------------------------
# Session state
# ----------------------------------------------------------------------


class BatchState(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    AWAITING_DECISION = "awaiting_decision"
    CANCELED = "canceled"
    COMPLETE = "complete"


# ----------------------------------------------------------------------
# Decision categories
# ----------------------------------------------------------------------


class DecisionCategory(str, Enum):
    """Why the worker is asking the user."""

    BLOAT_RISK     = "bloat-risk"      # estimate predicts the output is bigger
    LOW_SAVINGS    = "low-savings"     # estimate predicts <5% savings
    UNSUPPORTED    = "unsupported"     # CLI can't read the input
    CONVERT_FAIL   = "convert-fail"    # CLI exited non-zero
    AUDIT_FAIL     = "audit-fail"      # convert OK but audit warned/failed
    VALIDATE_FAIL  = "validate-fail"   # convert OK but post-convert validation failed


HUMAN_DECISION_LABELS = {
    DecisionCategory.BLOAT_RISK:    "Estimated output is larger than the input",
    DecisionCategory.LOW_SAVINGS:   "Estimated savings are very small",
    DecisionCategory.UNSUPPORTED:   "Input is not supported by the converter",
    DecisionCategory.CONVERT_FAIL:  "Conversion failed",
    DecisionCategory.AUDIT_FAIL:    "Audit reported warnings or failures",
    DecisionCategory.VALIDATE_FAIL: "Validation failed after conversion",
}


# ----------------------------------------------------------------------
# Decision response
# ----------------------------------------------------------------------


@dataclass
class BatchDecision:
    """User's response to a pause-and-ask prompt.

    The ``profile`` field is only meaningful for ``CHANGE_PROFILE``.
    The ``apply_to_similar`` flag is ``True`` when the user asked
    that the same response be applied to every later case in the
    same ``DecisionCategory`` without prompting again.
    """

    action: str                      # see BatchAction below
    profile: Optional[str] = None    # used when action == "change-profile"
    apply_to_similar: bool = False


class BatchAction(str, Enum):
    CONTINUE        = "continue"          # run with current profile
    CHANGE_PROFILE  = "change-profile"    # pick a different profile + retry
    USE_ORIGINAL    = "original"          # convert with profile=original
    SKIP            = "skip"              # mark canceled, move on
    RETRY           = "retry"             # re-run with same profile
    STOP            = "stop"              # cancel the whole batch


ALL_BATCH_ACTIONS = (
    BatchAction.CONTINUE,
    BatchAction.CHANGE_PROFILE,
    BatchAction.USE_ORIGINAL,
    BatchAction.SKIP,
    BatchAction.RETRY,
    BatchAction.STOP,
)


# ----------------------------------------------------------------------
# Options + session
# ----------------------------------------------------------------------


@dataclass
class BatchOptions:
    input_root: str = ""
    output_root: str = ""
    profile: str = "recommended"
    # "smart" is the GUI's default: pick a worker count that
    # leaves two cores free for the user's desktop / browser
    # / etc, clamped to [1, 16]. Power users can switch to
    # Low/Balanced/Max explicitly in the Library Batch dialog.
    # See widgets/advanced_dialog.CPU_MODES for the full table.
    cpu_mode: str = "smart"
    estimate_first: bool = False
    estimate_only: bool = False
    skip_existing: bool = True
    overwrite: bool = False
    pause_on_warning: bool = False
    pause_on_failure: bool = True
    no_thumbnails: bool = False
    validate_after: bool = True
    # Predicted-savings threshold (percent) below which we pause the
    # batch and ask. 0 disables the check; a typical value is 5.
    low_savings_threshold_pct: float = 0.0
    # If True, also pause when the estimate band predicts the output
    # may be larger than the input.
    pause_on_predicted_bloat: bool = False
    # Reports written to this dir at batch end. Leave blank to skip.
    reports_dir: str = ""


@dataclass
class BatchSession:
    """Runtime state for one library batch run.

    All event signalling is via ``threading.Event`` so the worker
    thread and the Tk thread can communicate without locks.
    """

    options: BatchOptions
    state: BatchState = BatchState.IDLE
    started_at: Optional[float] = None
    finished_at: Optional[float] = None

    # Pause / cancel pipes used by the worker.
    pause_event: threading.Event = field(default_factory=threading.Event)
    cancel_event: threading.Event = field(default_factory=threading.Event)

    # Decision pipe: when the worker needs the user's input it
    # publishes a ``DecisionRequest`` to ``decision_request`` and
    # waits on ``decision_event``. The Tk thread fills
    # ``decision_response`` and sets the event.
    decision_event: threading.Event = field(default_factory=threading.Event)
    decision_request: Optional["DecisionRequest"] = None
    decision_response: Optional[BatchDecision] = None

    # Sticky decisions: if the user clicks "apply to similar cases",
    # the response is cached here keyed by category.
    sticky_decisions: Dict[DecisionCategory, BatchDecision] = field(default_factory=dict)

    # Counters for the control bar.
    total: int = 0
    done: int = 0
    skipped: int = 0
    failed: int = 0
    warned: int = 0

    # ------------------------------------------------------------------
    # External API for the Tk thread.
    # ------------------------------------------------------------------

    def request_pause(self) -> None:
        self.pause_event.set()
        if self.state is BatchState.RUNNING:
            self.state = BatchState.PAUSED

    def resume(self) -> None:
        self.pause_event.clear()
        if self.state is BatchState.PAUSED:
            self.state = BatchState.RUNNING

    def request_cancel(self) -> None:
        self.cancel_event.set()
        # Also clear pause so any waiting thread can exit.
        self.pause_event.clear()
        if self.state not in (BatchState.COMPLETE, BatchState.CANCELED):
            self.state = BatchState.CANCELED

    def is_paused(self) -> bool:
        return self.pause_event.is_set()

    def is_canceled(self) -> bool:
        return self.cancel_event.is_set()

    # ------------------------------------------------------------------
    # Decision protocol used by the worker.
    # ------------------------------------------------------------------

    def request_decision(
        self,
        request: "DecisionRequest",
        *,
        wait: bool = True,
        timeout: Optional[float] = None,
    ) -> Optional[BatchDecision]:
        """Publish a decision request and (optionally) block until
        the Tk thread fills the response. Returns the response (or
        None if cancelled / timed out).

        If ``request.category`` already has a sticky decision, that
        cached response is returned immediately and no UI prompt
        is shown.
        """
        sticky = self.sticky_decisions.get(request.category)
        if sticky is not None:
            return sticky

        self.decision_request = request
        self.decision_response = None
        self.decision_event.clear()
        prev_state = self.state
        self.state = BatchState.AWAITING_DECISION

        if not wait:
            return None

        # Block until the UI either responds or the user cancels
        # the whole batch.
        while not self.decision_event.is_set():
            if self.cancel_event.is_set():
                self.decision_request = None
                return None
            if self.decision_event.wait(timeout=0.1):
                break
            if timeout is not None:
                timeout -= 0.1
                if timeout <= 0:
                    self.decision_request = None
                    return None

        response = self.decision_response
        self.decision_request = None
        self.decision_response = None
        self.decision_event.clear()
        self.state = prev_state if prev_state is not BatchState.AWAITING_DECISION else BatchState.RUNNING

        if response is not None and response.apply_to_similar:
            self.sticky_decisions[request.category] = BatchDecision(
                action=response.action,
                profile=response.profile,
                apply_to_similar=False,  # don't re-prompt
            )

        return response

    def post_decision(self, decision: BatchDecision) -> None:
        """Tk thread side: hand the user's response back to the
        worker."""
        self.decision_response = decision
        self.decision_event.set()


@dataclass
class DecisionRequest:
    """What the worker needs the user to decide."""

    category: DecisionCategory
    job_filename: str
    job_relative_path: str
    summary: str       # short headline shown in the dialog
    detail: str        # multi-line context (estimate report, error text, ...)
    suggested_action: BatchAction = BatchAction.SKIP


# ----------------------------------------------------------------------
# Helper: compute an estimate's ``percent`` band from raw text.
# ----------------------------------------------------------------------


def estimate_band_predicts_bloat(savings_text: str) -> bool:
    """Return True iff the savings band's lower bound is negative
    (i.e. the optimistic side of the prediction is still bigger
    than the input). Heuristic - parses the first signed number
    found in the savings string."""
    if not savings_text:
        return False
    import re
    nums = re.findall(r"[-+]?\d+(?:\.\d+)?", savings_text)
    if not nums:
        return False
    try:
        return float(nums[0]) < 0
    except ValueError:
        return False


def estimate_savings_below(savings_text: str, threshold_pct: float) -> bool:
    """Return True iff the savings band's *upper* bound is below
    ``threshold_pct``. Used to decide whether savings are too small
    to be worth the conversion."""
    if not savings_text or threshold_pct <= 0:
        return False
    import re
    nums = re.findall(r"[-+]?\d+(?:\.\d+)?", savings_text)
    if not nums:
        return False
    try:
        # Last number is the upper bound (e.g. "-3% to +3%" -> 3.0).
        upper = float(nums[-1])
    except ValueError:
        return False
    return upper < threshold_pct


# ----------------------------------------------------------------------
# Re-export a callable typedef for the orchestration glue in app.py.
# ----------------------------------------------------------------------


DecisionCallback = Callable[[DecisionRequest], Optional[BatchDecision]]
