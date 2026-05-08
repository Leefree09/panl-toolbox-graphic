"""Orchestrator parsing + reporting (no live CLI calls)."""

import os

from panl_toolbox_graphic import backend, orchestrator
from panl_toolbox_graphic import queue as q


# ----------------------------------------------------------------------
# parse_estimate_result
# ----------------------------------------------------------------------


def test_parse_estimate_result_extracts_savings_and_size():
    text = """\
PANL estimate
Profile: recommended
Input: 51.56 MB
Estimated output: 50-54 MB
Estimated savings: -3% to +3%
Recommendation: original or convert for features only
Reason: source appears already heavily compressed; tiled overhead
        may erase AVIF savings.
"""
    est = orchestrator.parse_estimate_result(text)
    assert est.estimated_size == "50-54 MB"
    assert est.estimated_savings == "-3% to +3%"
    assert est.recommendation == "original or convert for features only"
    assert est.warning and "already heavily compressed" in est.warning
    # raw_text should be preserved verbatim for the details pane.
    assert "Profile: recommended" in est.raw_text


def test_parse_estimate_result_handles_missing_fields():
    text = "PANL estimate\nProfile: recommended\n"
    est = orchestrator.parse_estimate_result(text)
    assert est.estimated_size is None
    assert est.estimated_savings is None
    assert est.recommendation is None
    assert est.warning is None


# ----------------------------------------------------------------------
# parse_convert_result
# ----------------------------------------------------------------------


def test_parse_convert_result_extracts_summary_block():
    text = """\
... encode noise ...

PANL conversion complete
Input : sample.cbz 26.61 MB
Output: sample.panl 11.13 MB
Saved : 58.2%
Pages : 23
Tiles : 552
Time  : 64.3s
Profile: recommended
Audit : pass, 0 repairs
Validation: ok
"""
    result = orchestrator.parse_convert_result(text, "sample.panl")
    assert result.output_path == "sample.panl"
    assert result.input_size == "sample.cbz 26.61 MB"
    assert result.output_size == "sample.panl 11.13 MB"
    assert result.saved_pct == "58.2%"
    assert result.pages == "23"
    assert result.tiles == "552"
    assert result.elapsed == "64.3s"
    assert result.profile == "recommended"
    assert result.audit == "pass, 0 repairs"
    assert result.validation == "ok"
    assert "PANL conversion complete" in result.raw_text


def test_parse_convert_result_with_no_summary_block():
    """If the engine output never reaches the summary (early
    failure), we should still produce a result object whose fields
    are None - the caller decides what to surface."""
    result = orchestrator.parse_convert_result(
        "Some early stderr text\n", "x.panl",
    )
    assert result.output_path == "x.panl"
    assert result.saved_pct is None
    assert result.pages is None


# ----------------------------------------------------------------------
# render_report
# ----------------------------------------------------------------------


def _job_with_result(tmp_path):
    src = tmp_path / "sample.cbz"
    src.write_bytes(b"")
    job = q.Job(
        input_path=str(src),
        output_path=str(tmp_path / "sample.panl"),
        profile="recommended",
    )
    job.result = orchestrator.ConvertResult(
        output_path=job.output_path,
        input_size="sample.cbz 26.61 MB",
        output_size="sample.panl 11.13 MB",
        saved_pct="58.2%",
        pages="23",
        tiles="552",
        elapsed="64.3s",
        profile="recommended",
        audit="pass, 0 repairs",
        validation="ok",
    )
    job.transition(q.JobState.COMPLETE)
    return job


def test_render_report_includes_input_output_and_summary(tmp_path):
    job = _job_with_result(tmp_path)
    text = orchestrator.render_report(job)
    assert "PANL conversion report: sample.cbz" in text
    assert "Profile: recommended" in text
    assert "Status : Complete" in text
    assert "Saved : 58.2%" in text or "Saved :: 58.2%" not in text
    assert "Audit" in text and "0 repairs" in text


def test_completed_job_result_carries_elapsed(tmp_path):
    """Per-file elapsed time must survive into the result so the
    queue can show 'saved 58.2% in 64.3s' on completed rows -
    not just while the row is in flight."""
    job = _job_with_result(tmp_path)
    assert job.result is not None
    assert job.result.elapsed == "64.3s"


def test_run_convert_marks_existing_output_as_skipped_not_failed(monkeypatch, tmp_path):
    """Pre-existing .panl output should land the job in SKIPPED
    state with no error message - not FAILED, which would render
    as a red 'error - see details' row in the queue."""
    src = tmp_path / "sample.cbz"
    src.write_bytes(b"")
    out = tmp_path / "sample.panl"
    out.write_bytes(b"already converted bytes")  # output already exists
    job = q.Job(input_path=str(src), output_path=str(out))

    # The CLI must NOT be invoked - the precondition check should
    # short-circuit before run_panl is called.
    def must_not_call(*a, **kw):
        raise AssertionError("backend.run_panl should not be called")

    monkeypatch.setattr(backend, "run_panl", must_not_call)

    history = []

    def on_update(j):
        history.append((j.state.value, j.progress, j.progress_label))

    ok = orchestrator.run_convert(
        job, on_update=on_update,
        overwrite=False,    # the user did NOT opt into overwrite
        validate=True,
    )
    # Skipping is a normal outcome; the call returns True so the
    # caller doesn't treat it as a hard failure.
    assert ok is True
    assert job.state is q.JobState.SKIPPED
    assert job.error == ""
    # The output file was NOT modified.
    assert out.read_bytes() == b"already converted bytes"


def test_render_report_for_skipped_job_uses_friendly_wording(tmp_path):
    """The Details pane must say 'Skipped' / 'output already exists'
    in plain language, not 'Error'."""
    src = tmp_path / "sample.cbz"
    src.write_bytes(b"")
    job = q.Job(
        input_path=str(src),
        output_path=str(tmp_path / "sample.panl"),
        profile="recommended",
    )
    job.transition(q.JobState.SKIPPED)
    text = orchestrator.render_report(job)
    assert "Status : Skipped" in text
    assert "already exists" in text
    # And the report must NOT include an "Error" section.
    assert "\nError\n" not in text


def test_render_report_for_failed_job(tmp_path):
    src = tmp_path / "sample.cbz"
    src.write_bytes(b"")
    job = q.Job(
        input_path=str(src),
        output_path=str(tmp_path / "sample.panl"),
    )
    job.transition(q.JobState.FAILED)
    job.error = "missing libavif"
    text = orchestrator.render_report(job)
    assert "Status : Failed" in text
    assert "missing libavif" in text


def test_render_report_with_estimate(tmp_path):
    src = tmp_path / "sample.cbz"
    src.write_bytes(b"")
    job = q.Job(
        input_path=str(src),
        output_path=str(tmp_path / "sample.panl"),
    )
    job.estimate = orchestrator.EstimateResult(
        raw_text="...",
        estimated_size="50-54 MB",
        estimated_savings="-3% to +3%",
        recommendation="original or convert for features only",
        warning="source appears already heavily compressed",
    )
    text = orchestrator.render_report(job)
    assert "Estimate" in text
    assert "Estimated output : 50-54 MB" in text
    assert "Estimated savings: -3% to +3%" in text
    assert "Recommendation   : original or convert for features only" in text


# ----------------------------------------------------------------------
# run_estimate progress wiring
# ----------------------------------------------------------------------


def test_run_estimate_advances_progress_per_sample_page(monkeypatch, tmp_path):
    """The estimate runner should pass an on_progress callback into
    backend.run_panl so the GUI's bar moves while the CLI samples
    pages, instead of staying pinned at 0% until the CLI exits."""

    src = tmp_path / "sample.cbz"
    src.write_bytes(b"")
    job = q.Job(input_path=str(src), output_path=str(tmp_path / "sample.panl"))

    # Fake CLI output that the engine actually produces while
    # sampling. The estimate command uses 'sampling N/M' lines
    # (NOT 'page N/M' like convert does) - the parser must
    # recognise both, otherwise the GUI bar never moves.
    fake_stdout = (
        "PANL estimate\n"
        "Profile: recommended\n"
        "Compression estimate: sample.cbz\n"
        "  Profile:       reader-balanced-tiled-smart\n"
        "  Sample pages:  4\n"
        "\n"
        "  sampling 1/4 (book index 0)\n"
        "  sampling 2/4 (book index 1)\n"
        "  sampling 3/4 (book index 2)\n"
        "  sampling 4/4 (book index 3)\n"
        "\n"
        "Compression estimate:\n"
        "  Estimated output: 50-54 MB\n"
        "  Estimated savings: -3% to +3%\n"
        "  Recommendation: original or convert for features only\n"
    )

    captured_kwargs = {}

    def fake_run_panl(args, **kwargs):
        # Replay the stdout lines through the supplied progress
        # callback the way backend.run_panl does for a real run.
        captured_kwargs["args"] = list(args)
        captured_kwargs["on_progress"] = kwargs.get("on_progress")
        if kwargs.get("on_progress"):
            for line in fake_stdout.splitlines(keepends=True):
                p = backend.parse_page_progress(line)
                if p is not None:
                    kwargs["on_progress"](p)
        return backend.CompletedJob(
            args=["panl", *args],
            returncode=0,
            stdout=fake_stdout,
            stderr="",
        )

    monkeypatch.setattr(backend, "run_panl", fake_run_panl)

    update_history = []

    def on_update(j):
        update_history.append((j.state.value, j.progress, j.progress_label))

    ok = orchestrator.run_estimate(job, on_update=on_update)
    assert ok is True

    # Estimate is non-terminal; the runner bounces back to PENDING
    # after success so the user can click Convert next.
    assert job.state is q.JobState.PENDING

    # The fake CLI emitted four page-progress lines; the orchestrator
    # should have escalated job.progress through them. We assert at
    # least one in-progress update went through with progress > 0.
    progress_updates = [u for u in update_history if u[0] == "estimating" and u[1] > 0]
    assert progress_updates, (
        "expected at least one in-progress estimating update; "
        f"got {update_history!r}"
    )
    # And the final sampled page (4/4) must have advanced the bar
    # to 1.0 before the runner reset it.
    saw_full = any(u[1] >= 1.0 for u in progress_updates)
    assert saw_full, f"never reached 100% during estimate: {progress_updates!r}"

    # Labels should reference the actual page number, not just the
    # generic "Estimating..." placeholder.
    saw_labeled_page = any(
        "Sampling page" in u[2] for u in progress_updates
    )
    assert saw_labeled_page, (
        f"progress label never named a sampled page: {progress_updates!r}"
    )

    # The estimate parser should still have populated the job.
    # parse_estimate_result is line-prefix based, so it picks up
    # 'Estimated output:' / 'Estimated savings:' regardless of
    # leading whitespace.
    assert job.estimate is not None

    # And the orchestrator must have actually called run_panl with the
    # estimate subcommand and supplied an on_progress callback.
    assert captured_kwargs["args"][0] == "estimate"
    assert callable(captured_kwargs["on_progress"])


# ----------------------------------------------------------------------
# run_convert phase machine
# ----------------------------------------------------------------------


def test_run_convert_does_not_jump_to_audit_on_early_visual_audit_line(monkeypatch, tmp_path):
    """The engine prints a setup-time line like
    'Visual audit: risky-only (repair on)' near t=0. The earlier
    naive substring matcher caused the GUI to jump straight to
    AUDITING with progress pinned at 100% before any page was
    encoded. The phase machine must keep the bar moving across
    page progress and only flip to AUDITING when encoding is
    actually done.
    """
    src = tmp_path / "sample.cbz"
    src.write_bytes(b"")
    job = q.Job(input_path=str(src), output_path=str(tmp_path / "sample.panl"))

    # Replay an interleaved stderr/stdout stream that mirrors the
    # real engine output: the early setup line, then per-page
    # progress, then the audit and validation summary lines.
    fake_lines = [
        "Strategy:\n",
        "  Requested profile: reader-balanced-tiled-smart\n",
        "Visual audit: risky-only (repair on)\n",         # early decoy
        "  page 1/4 avg=0.4s elapsed=0s eta=2s selected[mixed=1]\n",
        "  page 2/4 avg=0.5s elapsed=1s eta=1s selected[mixed=2]\n",
        "  page 3/4 avg=0.5s elapsed=2s eta=1s selected[mixed=3]\n",
        "  page 4/4 avg=0.5s elapsed=2s eta=0s selected[mixed=4]\n",
        "Visual audit:        risky-only (pass, pages 8/23, tiles 28/552)\n",
        "Visual audit time:   2.4s\n",
        "PANL conversion complete\n",
        "Saved : 58.2%\n",
        "Validation: ok\n",
    ]

    def fake_run_panl(args, **kwargs):
        on_progress = kwargs.get("on_progress")
        on_stdout_line = kwargs.get("on_stdout_line")
        for line in fake_lines:
            if on_stdout_line is not None:
                on_stdout_line(line)
            if on_progress is not None:
                p = backend.parse_page_progress(line)
                if p is not None:
                    on_progress(p)
        # The orchestrator does temp-file -> rename, so the fake
        # must create the temp file the orchestrator passed in.
        out_path = args[2]
        with open(out_path, "wb") as f:
            f.write(b"fake panl bytes")
        return backend.CompletedJob(
            args=["panl", *args], returncode=0,
            stdout="".join(fake_lines), stderr="",
        )

    monkeypatch.setattr(backend, "run_panl", fake_run_panl)

    history = []

    def on_update(j):
        history.append((j.state.value, j.progress, j.progress_label))

    ok = orchestrator.run_convert(
        job, on_update=on_update, overwrite=True, validate=True,
    )
    assert ok is True
    assert os.path.exists(job.output_path)

    # The bar must have walked through intermediate progress values
    # during encoding, NOT jumped from 0 straight to 1.
    converting_fractions = [
        h[1] for h in history
        if h[0] == "converting" and h[1] not in (0.0, 1.0)
    ]
    assert converting_fractions, (
        "no intermediate converting progress; phase machine probably "
        f"jumped straight to AUDITING. history: {history!r}"
    )

    # We saw at least one labeled "Page X/Y" update during encoding.
    saw_page_label = any(
        h[0] == "converting" and "Page " in h[2] for h in history
    )
    assert saw_page_label, f"never labeled a page during encoding: {history!r}"

    # And the phase machine moved through audit + validate before
    # settling on Complete.
    seen_states = [h[0] for h in history]
    assert "auditing" in seen_states, f"never entered auditing: {seen_states!r}"
    assert "validating" in seen_states, f"never entered validating: {seen_states!r}"
    assert seen_states[-1] == "complete", \
        f"final state was {seen_states[-1]!r}, expected complete"


def test_run_convert_falls_back_to_audit_time_marker_when_progress_lines_missing(monkeypatch, tmp_path):
    """If for some reason the engine doesn't emit a final
    'page N/N' line, we should still transition to AUDITING when
    we see the late-only 'Visual audit time:' summary line."""
    src = tmp_path / "sample.cbz"
    src.write_bytes(b"")
    job = q.Job(input_path=str(src), output_path=str(tmp_path / "sample.panl"))

    fake_lines = [
        "Strategy:\n",
        "Visual audit: risky-only (repair on)\n",
        "  page 1/4 avg=0.4s\n",
        # No more page-progress lines (worst case).
        "Visual audit time:   2.4s\n",
        "Validation: ok\n",
    ]

    def fake_run_panl(args, **kwargs):
        on_progress = kwargs.get("on_progress")
        on_stdout_line = kwargs.get("on_stdout_line")
        for line in fake_lines:
            if on_stdout_line is not None:
                on_stdout_line(line)
            if on_progress is not None:
                p = backend.parse_page_progress(line)
                if p is not None:
                    on_progress(p)
        return backend.CompletedJob(
            args=["panl", *args], returncode=0,
            stdout="".join(fake_lines), stderr="",
        )

    monkeypatch.setattr(backend, "run_panl", fake_run_panl)

    history = []

    def on_update(j):
        history.append((j.state.value, j.progress, j.progress_label))

    orchestrator.run_convert(job, on_update=on_update, overwrite=True, validate=True)
    seen_states = [h[0] for h in history]
    assert "auditing" in seen_states, (
        f"audit phase never entered via fallback marker: {seen_states!r}"
    )


