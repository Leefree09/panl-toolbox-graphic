"""Reproduce a convert through the GUI's backend and count
progress events. This bypasses Tk to isolate whether the
problem is wiring (orchestrator) or plumbing (subprocess /
stdout buffering / regex).
"""

import os
import sys
import time

ROOT = os.path.abspath(os.path.dirname(__file__))
SRC = os.path.abspath(os.path.join(ROOT, "..", "src"))
sys.path.insert(0, SRC)

from panl_toolbox_graphic import backend

SAMPLE = os.path.abspath(
    os.path.join(ROOT, "..", "..", "panl-toolbox-terminal", "_smoke", "sample.cbz")
)
OUT = os.path.join(ROOT, "diag_sample.panl")
if os.path.exists(OUT):
    os.remove(OUT)

opts = backend.ConvertOptions(
    profile="recommended", output_path=OUT,
    overwrite=True, validate=False,
    cpu_mode="balanced",
)
args = backend.build_convert_args(SAMPLE, opts)
print(f"argv: panl {' '.join(args)}")

events = []
matched_lines = []
unmatched_progress_like = []

t0 = time.monotonic()


def on_stdout_line(line):
    s = line.rstrip("\n")
    # Catalogue any line that mentions "page" or "/" to spot
    # progress-shaped output that didn't match our regex.
    if " page " in s or s.lstrip().startswith("page ") or "sampling " in s:
        if backend.parse_page_progress(s) is None:
            unmatched_progress_like.append(s)


def on_progress(p):
    events.append((time.monotonic() - t0, p.page, p.total))


completed = backend.run_panl(
    args,
    on_stdout_line=on_stdout_line,
    on_progress=on_progress,
)

print(f"return code           : {completed.returncode}")
print(f"progress events fired : {len(events)}")
if events:
    print(f"first event           : t={events[0][0]:.1f}s  page {events[0][1]}/{events[0][2]}")
    print(f"last event            : t={events[-1][0]:.1f}s  page {events[-1][1]}/{events[-1][2]}")
print(f"unmatched 'page'-like : {len(unmatched_progress_like)}")
for line in unmatched_progress_like[:8]:
    print(f"  unmatched: {line!r}")

# Show a sample of stdout for sanity.
sample_lines = [
    l for l in completed.stdout.splitlines()
    if "page " in l or "Saved" in l or "complete" in l
][:10]
print("stdout sample:")
for l in sample_lines:
    print(f"  {l!r}")
