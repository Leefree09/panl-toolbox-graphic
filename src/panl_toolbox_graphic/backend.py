"""Subprocess backend that talks to PANL Toolbox Terminal.

The GUI never imports the engine directly. It builds an argv list,
spawns ``panl ...`` (preferring the installed console script,
falling back to ``python -m panl_toolbox_terminal``), and streams
output back to the caller through line-oriented callbacks.

The backend is intentionally Tk-free so it can be tested in
isolation.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Callable, Iterable, List, Optional, Sequence

from . import profiles


SUPPORTED_INPUT_EXTENSIONS = (
    ".cbz", ".cbr", ".pdf", ".zip", ".rar",
)


# How many cores the GUI keeps free for the rest of the user's
# system when running in "smart" CPU mode. Two cores is enough
# headroom on most modern boxes for the desktop, browser, and
# whatever else they're doing without making the encode crawl.
SMART_RESERVE_CORES = 2

# Hard cap on worker count for "smart" mode. AVIF encoding scales
# near-linearly up to ~16 outer workers; past that the engine
# clamps internal threads down to 1 and gains taper off. Matches
# the engine's own ``balanced`` mode cap.
SMART_MAX_JOBS = 16


def smart_job_count(
    reserve_cores: int = SMART_RESERVE_CORES,
    *,
    cpu_count: Optional[int] = None,
    cap: int = SMART_MAX_JOBS,
) -> int:
    """Return a safe outer-worker count for the current machine.

    Heuristic:
      - Detect the host's logical core count.
      - Subtract ``reserve_cores`` to leave the rest of the
        system responsive (browser, desktop, music, etc).
      - Clamp the result to at least 1 so we never propose 0
        workers, and at most ``cap`` so we never propose more
        than the engine can usefully drive.

    Examples (default ``reserve_cores=2``, ``cap=16``):
      |   cores |  jobs |
      |       1 |     1 |
      |       2 |     1 |  (reserve still leaves 1)
      |       4 |     2 |
      |       8 |     6 |
      |      10 |     8 |
      |      12 |    10 |
      |      16 |    14 |
      |      24 |    16 |  (cap)

    The function is deterministic for a given (cpu_count,
    reserve_cores, cap) tuple - callers can override
    ``cpu_count`` for tests.
    """
    if cpu_count is None:
        cpu_count = os.cpu_count() or 1
    target = cpu_count - max(reserve_cores, 0)
    target = max(target, 1)
    target = min(target, cap)
    return target


# ----------------------------------------------------------------------
# CLI invocation
# ----------------------------------------------------------------------


def find_cli() -> List[str]:
    """Locate the ``panl`` entry point.

    Preference order:
    1. ``panl`` on PATH (the installed console script).
    2. ``panl-toolbox`` on PATH (the secondary alias).
    3. ``python -m panl_toolbox_terminal`` (works without an install
       as long as the package is importable).
    """
    for binary in ("panl", "panl-toolbox"):
        path = shutil.which(binary)
        if path:
            return [path]
    return [sys.executable, "-m", "panl_toolbox_terminal"]


def supports_extension(path: str) -> bool:
    return path.lower().endswith(SUPPORTED_INPUT_EXTENSIONS)


def default_output_path(input_path: str, output_dir: Optional[str] = None) -> str:
    """Mirror the CLI's default-output-path logic so the queue can
    show "input.panl" before the conversion actually runs."""
    base, _ = os.path.splitext(os.path.basename(input_path))
    target_dir = output_dir or os.path.dirname(os.path.abspath(input_path))
    return os.path.join(target_dir, base + ".panl")


# ----------------------------------------------------------------------
# Argument builders (testable in isolation)
# ----------------------------------------------------------------------


@dataclass
class ConvertOptions:
    profile: str = profiles.DEFAULT_PROFILE  # cli name (lower case)
    output_path: Optional[str] = None
    overwrite: bool = False
    validate: bool = True
    cpu_mode: Optional[str] = None           # "low" / "balanced" / "max"
    no_thumbnails: bool = False
    extra_args: Sequence[str] = field(default_factory=tuple)


def build_convert_args(input_path: str, opts: ConvertOptions) -> List[str]:
    """Return the argv list (excluding the ``panl`` prefix) that
    ``ConvertOptions`` should produce.

    The ``smart`` cpu_mode is resolved here into a concrete
    ``--jobs N`` value via :func:`smart_job_count`. Everything
    else passes through to the engine's own ``--cpu-mode`` knob.
    """
    args: List[str] = ["convert", input_path]
    if opts.output_path:
        args.append(opts.output_path)
    args.extend(["--profile", opts.profile])
    if opts.overwrite:
        args.append("--overwrite")
    if opts.validate:
        args.append("--validate")
    if opts.cpu_mode == "smart":
        args.extend(["--jobs", str(smart_job_count())])
    elif opts.cpu_mode:
        args.extend(["--cpu-mode", opts.cpu_mode])
    if opts.no_thumbnails:
        args.append("--no-thumbnails")
    args.extend(opts.extra_args)
    return args


def build_estimate_args(
    input_path: str, profile: str = profiles.DEFAULT_PROFILE,
    sample_pages: Optional[int] = None,
    json_out: Optional[str] = None,
) -> List[str]:
    args: List[str] = ["estimate", input_path, "--profile", profile]
    if sample_pages is not None:
        args.extend(["--sample-pages", str(sample_pages)])
    if json_out:
        args.extend(["--json", json_out])
    return args


def build_validate_args(panl_path: str, strict: bool = False) -> List[str]:
    args: List[str] = ["validate", panl_path]
    if strict:
        args.append("--strict")
    return args


def build_info_args(panl_path: str) -> List[str]:
    return ["info", panl_path]


# ----------------------------------------------------------------------
# Progress parsing
# ----------------------------------------------------------------------


# Engine progress lines from convert look like:
#   page 16/23 avg=2.7s elapsed=44s eta=19s selected[mixed=16]
# Engine progress lines from estimate look like:
#   sampling 7/20 (book index 7)
# We accept both shapes so the GUI can drive a single progress bar.
_PAGE_PROGRESS = re.compile(
    r"page\s+(\d+)\s*/\s*(\d+)"
    r"(?:\s+avg=(\S+))?"
    r"(?:\s+elapsed=(\S+))?"
    r"(?:\s+eta=(\S+))?"
)
_SAMPLING_PROGRESS = re.compile(
    r"sampling\s+(\d+)\s*/\s*(\d+)"
)


@dataclass
class PageProgress:
    page: int
    total: int
    avg: Optional[str] = None
    elapsed: Optional[str] = None
    eta: Optional[str] = None

    @property
    def fraction(self) -> float:
        if not self.total:
            return 0.0
        return self.page / self.total


def parse_page_progress(line: str) -> Optional[PageProgress]:
    m = _PAGE_PROGRESS.search(line)
    if m:
        return PageProgress(
            page=int(m.group(1)), total=int(m.group(2)),
            avg=m.group(3) or None,
            elapsed=m.group(4) or None,
            eta=m.group(5) or None,
        )
    m = _SAMPLING_PROGRESS.search(line)
    if m:
        return PageProgress(
            page=int(m.group(1)), total=int(m.group(2)),
        )
    return None


# Audit / final summary lines emitted by the engine.
_KV_LINE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 _/.()+\-]*)\s*:\s+(.+?)\s*$")


def parse_summary_kv(text: str) -> dict:
    """Parse the engine's tail-end key/value summary into a dict.

    Example input lines:
      ``Saved : 58.2%``
      ``Output: sample.panl 11.13 MB``
      ``Profile: recommended``

    Both the underlying engine and the public CLI wrapper emit
    Input/Output lines; the wrapper's lines (which come last and
    carry both the path and the size) are the ones we want, so
    later occurrences overwrite earlier ones. Unknown lines are
    ignored.
    """
    out: dict = {}
    for line in text.splitlines():
        m = _KV_LINE.match(line)
        if not m:
            continue
        key = m.group(1).strip().rstrip()
        value = m.group(2).strip()
        out[key] = value
    return out


# ----------------------------------------------------------------------
# Subprocess runner
# ----------------------------------------------------------------------


@dataclass
class CompletedJob:
    args: List[str]
    returncode: int
    stdout: str
    stderr: str


LineCallback = Callable[[str], None]
ProgressCallback = Callable[[PageProgress], None]


def run_panl(
    args: Iterable[str],
    *,
    on_stdout_line: Optional[LineCallback] = None,
    on_stderr_line: Optional[LineCallback] = None,
    on_progress: Optional[ProgressCallback] = None,
    cwd: Optional[str] = None,
    env_override: Optional[dict] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> CompletedJob:
    """Run ``panl <args>`` and stream output to optional callbacks.

    The function blocks until the subprocess exits. It is intended
    to be called from a background thread.

    ``cancel_check`` is polled per line; when it returns True the
    process is terminated and the function returns with a non-zero
    return code.
    """
    cmd = find_cli() + list(args)
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUNBUFFERED", "1")
    if env_override:
        env.update(env_override)

    # The reference engine writes its per-page progress to stderr
    # and reserves stdout for the final summary. If we read the two
    # pipes sequentially (stdout first, then stderr) progress lines
    # don't reach the callback until the whole convert is done -
    # the GUI bar appears stuck. Merging stderr into stdout via
    # subprocess.STDOUT keeps lines interleaved in real time so
    # the on_progress callback fires as each line arrives.
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        cwd=cwd,
        env=env,
    )

    out_buf: List[str] = []

    if proc.stdout is not None:
        for line in proc.stdout:
            if cancel_check and cancel_check():
                proc.terminate()
                break
            out_buf.append(line)
            if on_stdout_line is not None:
                on_stdout_line(line)
            # The merged stream may carry the engine's stderr lines
            # too; route them through the stderr callback when one
            # is supplied, so existing callers keep working.
            elif on_stderr_line is not None:
                on_stderr_line(line)
            if on_progress is not None:
                p = parse_page_progress(line)
                if p is not None:
                    on_progress(p)

    rc = proc.wait()
    return CompletedJob(
        args=cmd,
        returncode=rc,
        stdout="".join(out_buf),
        stderr="",
    )


# ----------------------------------------------------------------------
# High-level helpers used by the GUI
# ----------------------------------------------------------------------


def cli_version() -> Optional[str]:
    """Return the ``panl --version`` string, or None if the CLI
    can't be found / fails. The GUI uses this to surface engine
    availability at startup."""
    cmd = find_cli() + ["--version"]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    output = (proc.stdout or "") + (proc.stderr or "")
    return output.strip() or None


def quote_command(args: Iterable[str]) -> str:
    """Render an argv list as a copy/pasteable shell command for
    error messages and details panels."""
    return " ".join(shlex.quote(a) for a in args)
