"""Batch report writer tests - MD/CSV/JSON shape + content."""

import csv
import json
import os

import pytest

from panl_toolbox_graphic import orchestrator, reports
from panl_toolbox_graphic import queue as q


# ----------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------


def _make_complete_job(tmp_path, name="Hawkeye.cbz"):
    src = tmp_path / name
    src.write_bytes(b"")
    job = q.Job(
        input_path=str(src),
        output_path=str(tmp_path / (name.rsplit(".", 1)[0] + ".panl")),
        profile="recommended",
        relative_path=os.path.join("Marvel", "Hawkeye", name),
    )
    job.result = orchestrator.ConvertResult(
        output_path=job.output_path,
        input_size="Hawkeye.cbz 26.61 MB",
        output_size="Hawkeye.panl 11.13 MB",
        saved_pct="58.2%",
        pages="23", tiles="552",
        elapsed="64.3s", profile="recommended",
        audit="pass, 0 repairs", validation="ok",
    )
    job.transition(q.JobState.COMPLETE)
    return job


def _make_failed_job(tmp_path, name="bad.cbz"):
    src = tmp_path / name
    src.write_bytes(b"")
    job = q.Job(
        input_path=str(src),
        output_path=str(tmp_path / "bad.panl"),
        profile="recommended",
        relative_path=name,
    )
    job.transition(q.JobState.FAILED)
    job.error = "engine: missing libavif"
    return job


# ----------------------------------------------------------------------
# JSON
# ----------------------------------------------------------------------


def test_save_reports_json_shape(tmp_path):
    jobs = [_make_complete_job(tmp_path, "a.cbz"),
            _make_failed_job(tmp_path, "b.cbz")]
    written = reports.save_batch_reports(
        jobs, str(tmp_path / "reports"), formats=("json",),
        extra={"profile": "recommended", "input_root": "/in"},
    )
    assert len(written) == 1
    payload = json.loads(open(written[0], encoding="utf-8").read())
    assert payload["tool"] == "PANL Toolbox Graphic"
    assert payload["meta"]["profile"] == "recommended"
    assert payload["meta"]["input_root"] == "/in"
    assert payload["summary"]["total"] == 2
    assert payload["summary"]["complete"] == 1
    assert payload["summary"]["failed"] == 1
    assert len(payload["jobs"]) == 2
    rec = payload["jobs"][0]
    assert rec["state"] == "complete"
    assert rec["result"]["saved_pct"] == "58.2%"


# ----------------------------------------------------------------------
# CSV
# ----------------------------------------------------------------------


def test_save_reports_csv_columns(tmp_path):
    jobs = [_make_complete_job(tmp_path)]
    written = reports.save_batch_reports(
        jobs, str(tmp_path / "reports"), formats=("csv",),
    )
    assert len(written) == 1
    with open(written[0], encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1
    row = rows[0]
    assert row["state"] == "complete"
    assert row["saved_pct"] == "58.2%"
    assert row["audit"] == "pass, 0 repairs"
    assert "Marvel" in row["relative_path"]


# ----------------------------------------------------------------------
# Markdown
# ----------------------------------------------------------------------


def test_save_reports_md_includes_summary_and_table(tmp_path):
    jobs = [_make_complete_job(tmp_path), _make_failed_job(tmp_path)]
    written = reports.save_batch_reports(
        jobs, str(tmp_path / "reports"), formats=("md",),
    )
    text = open(written[0], encoding="utf-8").read()
    assert "# PANL batch report" in text
    assert "## Summary" in text
    assert "- Total jobs: 2" in text
    assert "- Complete: 1" in text
    assert "- Failed: 1" in text
    assert "## Files" in text
    # The failure section should explain what went wrong.
    assert "engine: missing libavif" in text


def test_save_reports_md_escapes_pipe_in_filename(tmp_path):
    """Markdown table cells with raw '|' would corrupt the row.
    The writer should escape them.

    Windows filenames can't contain '|' so we set the relative_path
    directly instead of creating a real file with that name."""
    job = _make_complete_job(tmp_path, "weird-name.cbz")
    job.relative_path = "Marvel|Hawkeye|weird-name.cbz"
    written = reports.save_batch_reports(
        [job], str(tmp_path / "reports"), formats=("md",),
    )
    text = open(written[0], encoding="utf-8").read()
    # Pipe in cell must be escaped so the table still parses.
    assert "Marvel\\|Hawkeye\\|weird-name.cbz" in text


# ----------------------------------------------------------------------
# Multi-format
# ----------------------------------------------------------------------


def test_save_reports_default_writes_three_files(tmp_path):
    jobs = [_make_complete_job(tmp_path)]
    written = reports.save_batch_reports(jobs, str(tmp_path / "reports"))
    exts = {os.path.splitext(p)[1] for p in written}
    assert exts == {".json", ".csv", ".md"}


def test_save_reports_unknown_format_rejected(tmp_path):
    with pytest.raises(ValueError):
        reports.save_batch_reports(
            [], str(tmp_path / "out"), formats=("toml",),
        )


def test_save_reports_creates_dest_dir(tmp_path):
    dest = tmp_path / "deep" / "report-folder"
    reports.save_batch_reports(
        [], str(dest), formats=("json",),
    )
    assert dest.is_dir()
