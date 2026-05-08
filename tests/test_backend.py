"""Backend layer tests: argv builders, parsing helpers, naming."""

import os

import pytest

from panl_toolbox_graphic import backend


# ----------------------------------------------------------------------
# default_output_path
# ----------------------------------------------------------------------


def test_default_output_path_replaces_extension():
    out = backend.default_output_path("/tmp/Hawkeye 001.cbz")
    assert out.endswith("Hawkeye 001.panl")


def test_default_output_path_respects_chosen_dir(tmp_path):
    out = backend.default_output_path(
        str(tmp_path / "src.cbz"),
        output_dir=str(tmp_path / "out"),
    )
    assert os.path.dirname(out).endswith("out")
    assert out.endswith("src.panl")


def test_supports_extension():
    assert backend.supports_extension("foo.cbz")
    assert backend.supports_extension("FOO.CBR")
    assert backend.supports_extension("foo.pdf")
    assert not backend.supports_extension("foo.png")
    assert not backend.supports_extension("foo")


# ----------------------------------------------------------------------
# build_*_args
# ----------------------------------------------------------------------


def test_build_convert_args_default_options():
    opts = backend.ConvertOptions()
    args = backend.build_convert_args("input.cbz", opts)
    assert args[0] == "convert"
    assert "input.cbz" in args
    # The default options pass --profile recommended and --validate.
    assert "--profile" in args
    profile_idx = args.index("--profile")
    assert args[profile_idx + 1] == "recommended"
    assert "--validate" in args
    # Output path is omitted when None - the CLI defaults to .panl.
    assert "--overwrite" not in args


def test_build_convert_args_explicit_output_path():
    opts = backend.ConvertOptions(output_path="dest.panl")
    args = backend.build_convert_args("src.cbz", opts)
    assert args[:3] == ["convert", "src.cbz", "dest.panl"]


def test_build_convert_args_overwrite_and_cpu_mode():
    opts = backend.ConvertOptions(
        overwrite=True, cpu_mode="balanced", no_thumbnails=True,
    )
    args = backend.build_convert_args("a.cbz", opts)
    assert "--overwrite" in args
    cpu_idx = args.index("--cpu-mode")
    assert args[cpu_idx + 1] == "balanced"
    assert "--no-thumbnails" in args


def test_build_convert_args_extra_args_appended_verbatim():
    opts = backend.ConvertOptions(extra_args=("--quiet", "--cool=on"))
    args = backend.build_convert_args("a.cbz", opts)
    assert args[-2:] == ["--quiet", "--cool=on"]


def test_build_estimate_args():
    args = backend.build_estimate_args("foo.cbz", profile="recommended")
    assert args == ["estimate", "foo.cbz", "--profile", "recommended"]


def test_build_estimate_args_with_sample_pages_and_json(tmp_path):
    json_path = str(tmp_path / "out.json")
    args = backend.build_estimate_args(
        "foo.cbz", profile="archival", sample_pages=12, json_out=json_path,
    )
    assert "--sample-pages" in args
    assert "12" in args
    assert "--json" in args
    assert json_path in args


def test_build_validate_args():
    assert backend.build_validate_args("a.panl") == ["validate", "a.panl"]
    assert backend.build_validate_args("a.panl", strict=True) == \
        ["validate", "a.panl", "--strict"]


def test_build_info_args():
    assert backend.build_info_args("a.panl") == ["info", "a.panl"]


# ----------------------------------------------------------------------
# parse_page_progress
# ----------------------------------------------------------------------


def test_parse_page_progress_full_line():
    line = "  page 16/23 avg=2.7s elapsed=44s eta=19s selected[mixed=16]"
    p = backend.parse_page_progress(line)
    assert p is not None
    assert p.page == 16
    assert p.total == 23
    assert p.avg == "2.7s"
    assert p.elapsed == "44s"
    assert p.eta == "19s"
    assert 0.69 < p.fraction < 0.70


def test_parse_page_progress_minimal_line():
    p = backend.parse_page_progress("page 1/10")
    assert p is not None
    assert p.page == 1
    assert p.total == 10
    assert p.fraction == 0.1


def test_parse_page_progress_unrelated_line_returns_none():
    assert backend.parse_page_progress("Conversion complete") is None
    assert backend.parse_page_progress("") is None


def test_parse_page_progress_recognises_estimate_sampling_lines():
    """The estimate command emits ``sampling N/M (book index X)``
    lines instead of ``page N/M``; the parser must match both so
    the GUI's progress bar can advance during estimate."""
    p = backend.parse_page_progress("  sampling 7/20 (book index 7)")
    assert p is not None
    assert p.page == 7
    assert p.total == 20
    assert 0.34 < p.fraction < 0.36
    # The sampling format does not carry avg/elapsed/eta.
    assert p.avg is None
    assert p.elapsed is None
    assert p.eta is None


def test_parse_page_progress_estimate_first_and_last_sample():
    first = backend.parse_page_progress("sampling 1/20 (book index 0)")
    last = backend.parse_page_progress("sampling 20/20 (book index 22)")
    assert first.fraction == 0.05
    assert last.fraction == 1.0


# ----------------------------------------------------------------------
# parse_summary_kv
# ----------------------------------------------------------------------


def test_parse_summary_kv_picks_up_known_fields():
    text = """\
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
    kv = backend.parse_summary_kv(text)
    assert kv["Input"] == "sample.cbz 26.61 MB"
    assert kv["Output"] == "sample.panl 11.13 MB"
    assert kv["Saved"] == "58.2%"
    assert kv["Pages"] == "23"
    assert kv["Tiles"] == "552"
    assert kv["Time"] == "64.3s"
    assert kv["Profile"] == "recommended"
    assert kv["Audit"] == "pass, 0 repairs"
    assert kv["Validation"] == "ok"


def test_parse_summary_kv_ignores_garbage_lines():
    text = "Not a kv line\nFoo: bar\n  page 1/2 avg=...\n"
    kv = backend.parse_summary_kv(text)
    assert kv == {"Foo": "bar"}


# ----------------------------------------------------------------------
# misc helpers
# ----------------------------------------------------------------------


def test_quote_command_renders_safe_argv():
    out = backend.quote_command(["panl", "convert", "with space.cbz", "out.panl"])
    assert "with space.cbz" in out
    # quoted, not naked
    assert "'with space.cbz'" in out or '"with space.cbz"' in out


# ----------------------------------------------------------------------
# Smart cpu-mode resolution
# ----------------------------------------------------------------------


@pytest.mark.parametrize("cores,reserve,cap,expected", [
    # Single-core box: clamped to 1.
    (1, 2, 16, 1),
    # Two cores, reserve 2: still clamped to 1 minimum.
    (2, 2, 16, 1),
    # Four cores: reserve 2 -> 2 workers.
    (4, 2, 16, 2),
    # Eight cores: reserve 2 -> 6 workers.
    (8, 2, 16, 6),
    # Ten cores - the user's case in the bug report.
    (10, 2, 16, 8),
    # Twelve cores -> 10 workers.
    (12, 2, 16, 10),
    # Sixteen cores -> 14 workers.
    (16, 2, 16, 14),
    # Big workstation hits the cap.
    (24, 2, 16, 16),
    (64, 2, 16, 16),
    # Overriding reserve_cores.
    (10, 0, 16, 10),    # no reservation
    (10, 4, 16, 6),     # leave 4 free
    # Overriding cap.
    (10, 2, 4, 4),
])
def test_smart_job_count(cores, reserve, cap, expected):
    assert backend.smart_job_count(
        reserve_cores=reserve, cpu_count=cores, cap=cap,
    ) == expected


def test_smart_job_count_uses_real_cpu_count_when_unset():
    """No-arg call should consult os.cpu_count() and return a
    sensible value for whatever box the test is running on."""
    n = backend.smart_job_count()
    assert isinstance(n, int)
    assert n >= 1
    assert n <= backend.SMART_MAX_JOBS


def test_smart_job_count_never_returns_zero_even_with_huge_reserve():
    """Defensive: a misconfigured reserve must not produce 0
    workers (which would deadlock the encode)."""
    assert backend.smart_job_count(reserve_cores=999, cpu_count=10) == 1


# ----------------------------------------------------------------------
# build_convert_args + smart mode
# ----------------------------------------------------------------------


def test_build_convert_args_smart_mode_emits_jobs_not_cpu_mode():
    """When cpu_mode is 'smart', the GUI should resolve a concrete
    --jobs N value rather than passing --cpu-mode smart (which the
    engine wouldn't understand)."""
    opts = backend.ConvertOptions(cpu_mode="smart")
    args = backend.build_convert_args("input.cbz", opts)
    assert "--cpu-mode" not in args
    assert "--jobs" in args
    jobs_idx = args.index("--jobs")
    n = int(args[jobs_idx + 1])
    assert n >= 1
    assert n <= backend.SMART_MAX_JOBS


def test_build_convert_args_named_modes_still_pass_through():
    """Backward compat: low/balanced/max still flow as
    --cpu-mode <name> for users who picked them explicitly."""
    for mode in ("low", "balanced", "max"):
        opts = backend.ConvertOptions(cpu_mode=mode)
        args = backend.build_convert_args("input.cbz", opts)
        assert "--jobs" not in args, f"{mode} should not emit --jobs"
        idx = args.index("--cpu-mode")
        assert args[idx + 1] == mode


def test_find_cli_returns_a_runnable_form():
    """The function must always return *something* callable - either
    an installed binary or the python -m fallback."""
    cmd = backend.find_cli()
    assert isinstance(cmd, list)
    assert cmd
    # The fallback is python -m panl_toolbox_terminal.
    if len(cmd) > 1:
        assert cmd[-1] == "panl_toolbox_terminal" or cmd[-1].endswith("panl")
