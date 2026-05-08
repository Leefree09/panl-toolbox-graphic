"""User-facing profile metadata for the GUI.

The CLI is the authority on which profiles exist and what each
maps to internally. This module re-exports the public profile names
plus GUI-friendly display strings (title case, longer description
text) so the UI doesn't have to embed copy.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import NamedTuple


class GuiProfile(NamedTuple):
    cli_name: str       # the value passed via `panl convert --profile`
    display_name: str   # title-cased label shown in the dropdown
    short_help: str     # one-liner under the dropdown
    long_help: str      # tooltip / Advanced panel description


PROFILES = OrderedDict([
    ("recommended", GuiProfile(
        cli_name="recommended",
        display_name="Recommended",
        short_help="Best balance of size, speed, and visual quality.",
        long_help=(
            "The default profile. 512 tiled pages, AVIF speed=6 cq=20 "
            "with chroma 4:2:0 and AV1 autotiling, decode-only "
            "candidate selection, adaptive risky-tile audit with "
            "targeted repair, streamable layout, EDIT/extensions "
            "enabled. Use this unless you have a specific reason "
            "not to."
        ),
    )),
    ("fast", GuiProfile(
        cli_name="fast",
        display_name="Fast",
        short_help="Quicker conversion, lower assurance.",
        long_help=(
            "Faster encode with a lighter audit pass. Good for "
            "previews and bulk imports where the file will be "
            "re-converted later. Audit coverage is reduced compared "
            "to Recommended."
        ),
    )),
    ("compact", GuiProfile(
        cli_name="compact",
        display_name="Compact",
        short_help="Smaller output. Slower than Recommended.",
        long_help=(
            "More aggressive visually-lossless settings: palette + "
            "WebP-lossless candidates added on top of AVIF. Produces "
            "smaller files than Recommended on books with low-color "
            "or flat regions, at the cost of encode time."
        ),
    )),
    ("archival", GuiProfile(
        cli_name="archival",
        display_name="Archival",
        short_help="Strictest audit. Slowest. Maximum confidence.",
        long_help=(
            "Strict audit ladder, deepest quality gate, exhaustive "
            "candidate evaluation. Expect 5-7x Recommended runtime. "
            "Use for long-term storage or when source quality is "
            "uncertain."
        ),
    )),
    ("original", GuiProfile(
        cli_name="original",
        display_name="Original",
        short_help="Preserve source bytes inside a PANL container.",
        long_help=(
            "No re-encoding. Source images are stored verbatim "
            "inside the PANL container. Useful for sources with "
            "little compression headroom or when you want PANL "
            "metadata/EDIT extensions without changing the imagery."
        ),
    )),
])

DEFAULT_PROFILE = "recommended"


def display_name(cli_name: str) -> str:
    """Map a CLI profile name to its display label, falling back to
    title-casing unknown names."""
    spec = PROFILES.get(cli_name)
    if spec:
        return spec.display_name
    return cli_name.replace("-", " ").title()


def from_display_name(label: str) -> str:
    """Inverse of ``display_name``: take what the UI shows in the
    dropdown and return the CLI value to send."""
    for spec in PROFILES.values():
        if spec.display_name == label:
            return spec.cli_name
    return label.lower()


def all_display_names() -> list:
    return [spec.display_name for spec in PROFILES.values()]
