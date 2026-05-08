"""Batch session and decision-memory tests."""

import threading
import time

import pytest

from panl_toolbox_graphic import batch as batch_mod
from panl_toolbox_graphic.batch import (
    BatchAction,
    BatchDecision,
    BatchOptions,
    BatchSession,
    BatchState,
    DecisionCategory,
    DecisionRequest,
    estimate_band_predicts_bloat,
    estimate_savings_below,
)


# ----------------------------------------------------------------------
# State machine
# ----------------------------------------------------------------------


def make_session(**opts):
    options = BatchOptions(**opts) if opts else BatchOptions()
    return BatchSession(options=options)


def test_new_session_is_idle():
    s = make_session()
    assert s.state is BatchState.IDLE
    assert s.is_paused() is False
    assert s.is_canceled() is False
    assert s.total == 0
    assert s.done == 0


def test_default_cpu_mode_is_smart():
    """Regression: the GUI defaults must leave room for the rest of
    the user's system. ``smart`` resolves to a host-aware worker
    count that leaves two cores free; bumping this back to
    'balanced' / 'max' would peg every core on a click of Convert."""
    opts = BatchOptions()
    assert opts.cpu_mode == "smart"


def test_advanced_settings_default_cpu_mode_is_smart():
    """Same regression for the single-file Advanced dialog."""
    from panl_toolbox_graphic.widgets.advanced_dialog import AdvancedSettings
    assert AdvancedSettings().cpu_mode == "smart"


def test_request_pause_then_resume():
    s = make_session()
    s.state = BatchState.RUNNING
    s.request_pause()
    assert s.is_paused()
    assert s.state is BatchState.PAUSED
    s.resume()
    assert not s.is_paused()
    assert s.state is BatchState.RUNNING


def test_request_cancel_clears_pause_and_marks_canceled():
    s = make_session()
    s.state = BatchState.RUNNING
    s.request_pause()
    s.request_cancel()
    assert s.is_canceled()
    assert not s.is_paused()
    assert s.state is BatchState.CANCELED


def test_cancel_after_complete_does_not_reset_state():
    s = make_session()
    s.state = BatchState.COMPLETE
    s.request_cancel()
    # is_canceled is still True, but state stays COMPLETE.
    assert s.is_canceled() is True
    assert s.state is BatchState.COMPLETE


# ----------------------------------------------------------------------
# Decision protocol
# ----------------------------------------------------------------------


def test_request_decision_returns_user_response():
    """The worker (thread A) calls request_decision and waits.
    Tk thread (thread B) calls post_decision. The worker unblocks
    with the response."""
    s = make_session()
    request = DecisionRequest(
        category=DecisionCategory.AUDIT_FAIL,
        job_filename="x.cbz", job_relative_path="x.cbz",
        summary="audit failed", detail="...",
    )

    # Run the worker in a background thread.
    response_holder = {}

    def worker():
        response_holder["resp"] = s.request_decision(request)

    t = threading.Thread(target=worker, daemon=True)
    t.start()

    # Give the worker a moment to register the request.
    time.sleep(0.05)
    assert s.state is BatchState.AWAITING_DECISION

    s.post_decision(BatchDecision(action=BatchAction.SKIP.value))
    t.join(timeout=2)
    assert response_holder["resp"].action == BatchAction.SKIP.value


def test_request_decision_uses_sticky_when_present():
    s = make_session()
    s.sticky_decisions[DecisionCategory.LOW_SAVINGS] = BatchDecision(
        action=BatchAction.USE_ORIGINAL.value,
    )
    request = DecisionRequest(
        category=DecisionCategory.LOW_SAVINGS,
        job_filename="x.cbz", job_relative_path="x.cbz",
        summary="low", detail="",
    )
    response = s.request_decision(request)
    assert response.action == BatchAction.USE_ORIGINAL.value
    # No event should have been triggered.
    assert s.state is BatchState.IDLE


def test_request_decision_caches_when_apply_to_similar():
    s = make_session()
    request = DecisionRequest(
        category=DecisionCategory.BLOAT_RISK,
        job_filename="x.cbz", job_relative_path="x.cbz",
        summary="bloat", detail="",
    )

    response_holder = {}

    def worker():
        response_holder["resp"] = s.request_decision(request)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    time.sleep(0.05)
    s.post_decision(BatchDecision(
        action=BatchAction.USE_ORIGINAL.value,
        apply_to_similar=True,
    ))
    t.join(timeout=2)

    assert DecisionCategory.BLOAT_RISK in s.sticky_decisions
    cached = s.sticky_decisions[DecisionCategory.BLOAT_RISK]
    assert cached.action == BatchAction.USE_ORIGINAL.value
    # The cached entry doesn't itself trigger more "apply to similar"
    # responses on lookup.
    assert cached.apply_to_similar is False


def test_request_decision_unblocks_on_cancel():
    s = make_session()
    request = DecisionRequest(
        category=DecisionCategory.CONVERT_FAIL,
        job_filename="x.cbz", job_relative_path="x.cbz",
        summary="failed", detail="",
    )

    holder = {}

    def worker():
        holder["resp"] = s.request_decision(request)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    time.sleep(0.05)
    s.request_cancel()
    t.join(timeout=2)
    # Cancellation returns None (no response collected).
    assert holder["resp"] is None


# ----------------------------------------------------------------------
# Estimate-band heuristics
# ----------------------------------------------------------------------


@pytest.mark.parametrize("text,expected", [
    ("",                           False),
    ("+58%",                       False),
    ("+10% to +20%",               False),
    ("-3% to +3%",                 True),
    ("-15% to -5%",                True),
    ("0% to 5%",                   False),
])
def test_estimate_band_predicts_bloat(text, expected):
    assert estimate_band_predicts_bloat(text) is expected


def test_estimate_savings_below_threshold():
    assert estimate_savings_below("-3% to +3%", 5) is True
    assert estimate_savings_below("+10% to +20%", 5) is False
    # When threshold is 0, the check is disabled.
    assert estimate_savings_below("-50% to -40%", 0) is False
    # Empty text returns False.
    assert estimate_savings_below("", 5) is False


def test_human_decision_labels_cover_every_category():
    """The dialog renders one of these labels as the headline; if a
    new category is added, the label table must grow with it."""
    for cat in DecisionCategory:
        assert cat in batch_mod.HUMAN_DECISION_LABELS, (
            f"missing human label for DecisionCategory.{cat.name}"
        )
