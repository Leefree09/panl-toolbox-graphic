"""Format helpers in app.py - small but the batch bar relies on them
to display the total batch time and bytes correctly."""

import pytest

# These helpers don't need Tk; they're plain functions.
from panl_toolbox_graphic import app as app_mod


# ----------------------------------------------------------------------
# _fmt_seconds
# ----------------------------------------------------------------------


@pytest.mark.parametrize("seconds,expected", [
    (0, "0s"),
    (1, "1s"),
    (59, "59s"),
    (60, "1m00s"),
    (61, "1m01s"),
    (615, "10m15s"),
    (3600, "1h00m"),
    (3661, "1h01m"),
    (5400, "1h30m"),
    (7800, "2h10m"),
])
def test_fmt_seconds(seconds, expected):
    assert app_mod._fmt_seconds(seconds) == expected


# ----------------------------------------------------------------------
# _fmt_bytes
# ----------------------------------------------------------------------


@pytest.mark.parametrize("size,expected_unit", [
    (0, "B"),
    (512, "B"),
    (1024, "KB"),
    (1024 * 1024, "MB"),
    (1024 * 1024 * 1024, "GB"),
    (5 * 1024 * 1024 * 1024 * 1024, "TB"),
])
def test_fmt_bytes_picks_right_unit(size, expected_unit):
    out = app_mod._fmt_bytes(size)
    assert out.endswith(expected_unit)


def test_fmt_bytes_includes_two_decimals_above_a_KB():
    assert app_mod._fmt_bytes(1024) == "1.00 KB"
    assert app_mod._fmt_bytes(1024 * 1024 * 26.61) == "26.61 MB"


def test_fmt_bytes_uses_int_for_bytes():
    assert app_mod._fmt_bytes(512) == "512 B"
    assert app_mod._fmt_bytes(1023) == "1023 B"
