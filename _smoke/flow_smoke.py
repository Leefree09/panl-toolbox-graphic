"""End-to-end smoke: orchestrator drives a real conversion.

This bypasses Tk and exercises the data path the GUI relies on.
The Tk launch smoke test in launch_smoke.py covers the UI side.
"""

import os
import sys

ROOT = os.path.abspath(os.path.dirname(__file__))
SRC = os.path.abspath(os.path.join(ROOT, "..", "src"))
sys.path.insert(0, SRC)

from panl_toolbox_graphic import backend, orchestrator
from panl_toolbox_graphic.queue import Job, JobState

SAMPLE = os.path.abspath(
    os.path.join(ROOT, "..", "..", "panl-toolbox-terminal", "_smoke", "sample.cbz")
)
OUT = os.path.join(ROOT, "flow_sample.panl")

if not os.path.exists(SAMPLE):
    print(f"[smoke] sample CBZ missing at {SAMPLE}; skipping")
    raise SystemExit(0)

if os.path.exists(OUT):
    os.remove(OUT)

job = Job(input_path=SAMPLE, output_path=OUT, profile="recommended")
print(f"[smoke] input  : {SAMPLE}")
print(f"[smoke] output : {OUT}")

updates = []


def on_update(j):
    updates.append((j.state.value, j.progress, j.progress_label))


print("[smoke] starting convert...")
ok = orchestrator.run_convert(
    job, on_update=on_update,
    overwrite=True,
    cpu_mode="balanced",
    validate=True,
)

print(f"[smoke] convert ok       : {ok}")
print(f"[smoke] final state      : {job.state_label}")
print(f"[smoke] update events    : {len(updates)}")
print(f"[smoke] last 3 events    : {updates[-3:]}")
if job.result:
    print(f"[smoke] saved             : {job.result.saved_pct}")
    print(f"[smoke] output size       : {job.result.output_size}")
    print(f"[smoke] pages / tiles     : {job.result.pages} / {job.result.tiles}")
    print(f"[smoke] audit             : {job.result.audit}")
    print(f"[smoke] validation        : {job.result.validation}")
if job.error:
    print(f"[smoke] error             : {job.error}")
print(f"[smoke] output exists     : {os.path.exists(OUT)}  ({os.path.getsize(OUT) if os.path.exists(OUT) else 0} bytes)")
print(f"[smoke] {'PASS' if ok and job.state in (JobState.COMPLETE, JobState.WARNING) else 'FAIL'}")
