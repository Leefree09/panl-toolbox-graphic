"""Job + queue model: state transitions, dedup, cancel."""

import os
import threading

import pytest

from panl_toolbox_graphic import queue as q


# ----------------------------------------------------------------------
# Job lifecycle
# ----------------------------------------------------------------------


def make_job(tmp_path, name="sample.cbz"):
    src = tmp_path / name
    src.write_bytes(b"")
    return q.Job(
        input_path=str(src),
        output_path=str(tmp_path / "sample.panl"),
    )


def test_new_job_is_pending(tmp_path):
    job = make_job(tmp_path)
    assert job.state is q.JobState.PENDING
    assert job.is_terminal is False
    assert job.progress == 0.0
    assert job.filename == "sample.cbz"


def test_state_label_is_human_friendly(tmp_path):
    job = make_job(tmp_path)
    assert job.state_label == "Pending"
    job.state = q.JobState.CONVERTING
    assert job.state_label == "Converting"


def test_transition_normal_path(tmp_path):
    job = make_job(tmp_path)
    job.transition(q.JobState.ESTIMATING)
    assert job.state is q.JobState.ESTIMATING
    job.transition(q.JobState.CONVERTING)
    assert job.state is q.JobState.CONVERTING
    job.transition(q.JobState.COMPLETE)
    assert job.state is q.JobState.COMPLETE
    assert job.is_terminal is True


def test_transition_locked_after_terminal(tmp_path):
    job = make_job(tmp_path)
    job.transition(q.JobState.COMPLETE)
    job.transition(q.JobState.CONVERTING)
    assert job.state is q.JobState.COMPLETE


def test_reset_to_pending_unlocks_terminal_state(tmp_path):
    job = make_job(tmp_path)
    job.transition(q.JobState.FAILED)
    job.error = "something broke"
    job.reset_to_pending()
    assert job.state is q.JobState.PENDING
    assert job.error == ""
    assert job.cancel_event.is_set() is False


# ----------------------------------------------------------------------
# Cancellation
# ----------------------------------------------------------------------


def test_skipped_state_label_is_skipped(tmp_path):
    """SKIPPED must be a distinct state from FAILED + CANCELED so
    'output already exists' doesn't show up to the user as an
    error."""
    job = make_job(tmp_path)
    assert q.JobState.SKIPPED in q.STATE_LABELS
    assert q.STATE_LABELS[q.JobState.SKIPPED] == "Skipped"
    job.state = q.JobState.SKIPPED
    assert job.state_label == "Skipped"
    assert job.is_terminal is True


def test_request_cancel_sets_event_and_marks_canceled(tmp_path):
    job = make_job(tmp_path)
    job.transition(q.JobState.CONVERTING)
    job.request_cancel()
    assert job.cancel_event.is_set()
    assert job.state is q.JobState.CANCELED


def test_request_cancel_after_completion_does_not_change_state(tmp_path):
    job = make_job(tmp_path)
    job.transition(q.JobState.COMPLETE)
    job.request_cancel()
    # Event still flips, but the job remains Complete.
    assert job.cancel_event.is_set()
    assert job.state is q.JobState.COMPLETE


# ----------------------------------------------------------------------
# add_input
# ----------------------------------------------------------------------


def test_add_input_appends_new_job(tmp_path):
    jobs = []
    src = tmp_path / "a.cbz"
    src.write_bytes(b"")
    job = q.add_input(jobs, str(src))
    assert job is not None
    assert jobs == [job]
    assert job.output_path.endswith("a.panl")


def test_add_input_dedups_by_absolute_path(tmp_path):
    jobs = []
    src = tmp_path / "a.cbz"
    src.write_bytes(b"")
    first = q.add_input(jobs, str(src))
    second = q.add_input(jobs, os.path.join(str(tmp_path), "a.cbz"))
    assert first is not None
    assert second is None
    assert len(jobs) == 1


def test_add_input_uses_chosen_output_dir(tmp_path):
    jobs = []
    src = tmp_path / "a.cbz"
    src.write_bytes(b"")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    job = q.add_input(jobs, str(src), output_dir=str(out_dir))
    assert os.path.dirname(job.output_path) == str(out_dir)


# ----------------------------------------------------------------------
# Bulk helpers
# ----------------------------------------------------------------------


def test_pending_jobs_filters_terminal_states(tmp_path):
    jobs = []
    a = q.add_input(jobs, str((tmp_path / "a.cbz").resolve().with_suffix(".cbz")))
    (tmp_path / "a.cbz").write_bytes(b"")
    b_path = tmp_path / "b.cbz"
    b_path.write_bytes(b"")
    b = q.add_input(jobs, str(b_path))

    a.transition(q.JobState.COMPLETE)
    pending = q.pending_jobs(jobs)
    assert pending == [b]


def test_has_active_job_detects_in_flight_states(tmp_path):
    jobs = []
    src = tmp_path / "a.cbz"
    src.write_bytes(b"")
    job = q.add_input(jobs, str(src))
    assert q.has_active_job(jobs) is False
    job.transition(q.JobState.CONVERTING)
    assert q.has_active_job(jobs) is True
    job.transition(q.JobState.COMPLETE)
    assert q.has_active_job(jobs) is False


# ----------------------------------------------------------------------
# Sanity: cancel_event is a threading.Event
# ----------------------------------------------------------------------


def test_cancel_event_is_threading_event(tmp_path):
    job = make_job(tmp_path)
    assert isinstance(job.cancel_event, threading.Event)
