"""Entry point for ``python -m panl_toolbox_graphic`` and the
``panl-graphic`` / ``panl-toolbox-graphic`` console scripts."""

from __future__ import annotations

import sys


def main(argv=None) -> int:
    # Lazy import: importing ``app`` pulls in tkinter, which is fine
    # on most systems but can be missing on minimal Linux installs.
    # Showing a clean error here beats a stack trace.
    try:
        from .app import run
    except ImportError as exc:
        print(
            f"PANL Toolbox Graphic could not start: {exc}\n"
            f"This GUI needs Python's tkinter module. On Linux, install\n"
            f"the python3-tk package (or the equivalent for your distro).",
            file=sys.stderr,
        )
        return 2
    return run(argv)


if __name__ == "__main__":
    raise SystemExit(main())
