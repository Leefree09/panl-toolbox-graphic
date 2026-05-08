"""End-to-end smoke for Library Batch Mode.

Stages a tiny mock input tree with a real CBZ at one path,
runs the batch worker against it, and verifies the output
landed at the mirrored relative path. Bypasses Tk and uses a
direct callback for decisions (auto-skip on any prompt).
"""

import os
import shutil
import sys
import threading
import time

ROOT = os.path.abspath(os.path.dirname(__file__))
SRC = os.path.abspath(os.path.join(ROOT, "..", "src"))
sys.path.insert(0, SRC)

from panl_toolbox_graphic import batch as batch_mod
from panl_toolbox_graphic import batch_worker, library, reports
from panl_toolbox_graphic.queue import Job, JobState


SAMPLE = os.path.abspath(
    os.path.join(ROOT, "..", "..", "panl-toolbox-terminal", "_smoke", "sample.cbz")
)
WORK = os.path.join(ROOT, "batch_work")
INPUT_ROOT  = os.path.join(WORK, "Input Library")
OUTPUT_ROOT = os.path.join(WORK, "PANL Library")
REPORTS_DIR = os.path.join(WORK, "reports")

if not os.path.exists(SAMPLE):
    print(f"[smoke] sample CBZ missing: {SAMPLE}; skipping")
    raise SystemExit(0)

# Wipe and stage a tree:
#   Input Library/
#       Marvel/Hawkeye/Hawkeye 001.cbz
#       DC/Batman/Hush/Batman.cbz
#       junk/notes.txt
if os.path.exists(WORK):
    shutil.rmtree(WORK)
nested_a = os.path.join(INPUT_ROOT, "Marvel", "Hawkeye")
nested_b = os.path.join(INPUT_ROOT, "DC", "Batman", "Hush")
junk     = os.path.join(INPUT_ROOT, "junk")
os.makedirs(nested_a)
os.makedirs(nested_b)
os.makedirs(junk)
shutil.copyfile(SAMPLE, os.path.join(nested_a, "Hawkeye 001.cbz"))
shutil.copyfile(SAMPLE, os.path.join(nested_b, "Batman.cbz"))
with open(os.path.join(junk, "notes.txt"), "w") as f:
    f.write("This isn't a comic.")

print(f"[smoke] input  : {INPUT_ROOT}")
print(f"[smoke] output : {OUTPUT_ROOT}")

scan = library.scan_library(INPUT_ROOT, OUTPUT_ROOT)
print(f"[smoke] scanned: {scan.count} comics, "
      f"{len(scan.skipped_unsupported)} unsupported skipped")
for entry in scan.entries:
    print(f"        - {entry.relative_path}  ->  {entry.output_path}")

# Build jobs.
jobs = [
    Job(input_path=e.input_path,
        output_path=e.output_path,
        profile="recommended",
        relative_path=e.relative_path)
    for e in scan.entries
]
library.ensure_parent_dirs(scan.entries)

opts = batch_mod.BatchOptions(
    input_root=INPUT_ROOT,
    output_root=OUTPUT_ROOT,
    profile="recommended",
    cpu_mode="balanced",
    overwrite=True,
    validate_after=True,
    pause_on_warning=False,
    pause_on_failure=False,
    pause_on_predicted_bloat=False,
    reports_dir=REPORTS_DIR,
)
session = batch_mod.BatchSession(options=opts)


# Decision auto-responder: any prompt -> skip. We don't expect
# prompts in this run since pause flags are False, but it's a
# safety net in case the engine surfaces something.
def auto_decide(request):
    print(f"[smoke] decision auto-skip: {request.category.value}")
    session.decision_response = batch_mod.BatchDecision(
        action=batch_mod.BatchAction.SKIP.value,
    )
    session.decision_event.set()


def on_update(job):
    if job.state in (JobState.COMPLETE, JobState.WARNING, JobState.FAILED):
        print(f"[smoke] {job.relative_path}: {job.state_label}")


def on_session(s):
    pass


t0 = time.monotonic()
batch_worker.run_batch(
    session, jobs,
    on_update=on_update,
    request_decision=auto_decide,
    on_session_update=on_session,
)
elapsed = time.monotonic() - t0

print(f"[smoke] batch state    : {session.state.value}")
print(f"[smoke] elapsed         : {elapsed:.1f}s")
print(f"[smoke] total/done/fail : {session.total}/{session.done}/{session.failed}")

# Verify each output landed at the mirrored path.
all_ok = True
for j in jobs:
    exists = os.path.exists(j.output_path)
    print(f"[smoke] {j.relative_path}: state={j.state.value}, output_exists={exists}")
    if j.state is not JobState.COMPLETE or not exists:
        all_ok = False

# Verify report files were saved.
report_files = sorted(os.listdir(REPORTS_DIR)) if os.path.isdir(REPORTS_DIR) else []
print(f"[smoke] reports written : {report_files}")
report_ok = (
    any(p.endswith(".json") for p in report_files) and
    any(p.endswith(".csv") for p in report_files) and
    any(p.endswith(".md")  for p in report_files)
)

print(f"[smoke] {'PASS' if all_ok and report_ok else 'FAIL'}")
