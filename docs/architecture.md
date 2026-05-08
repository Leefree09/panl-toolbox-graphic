# Architecture

PANL Toolbox Graphic is a deliberately thin Tk-based GUI on top of
PANL Toolbox Terminal. This document explains the layering and
why each piece is where it is.

## Three layers

```
+-----------------------------------------------------------------+
|  app.py - Tk shell                                              |
|    - toolbar, queue view, details pane, advanced dialog         |
|    - drives one worker thread at a time                         |
+-----------------------------------------------------------------+
|  orchestrator.py - per-job step runners                         |
|    - run_estimate(job, on_update)                               |
|    - run_convert(job, on_update, ...)                           |
|    - parse engine summary into ConvertResult / EstimateResult   |
+-----------------------------------------------------------------+
|  backend.py - subprocess interface                              |
|    - find_cli(), run_panl(), build_*_args()                     |
|    - parse_page_progress(), parse_summary_kv()                  |
|    - cli_version() probe used at startup                        |
+-----------------------------------------------------------------+
|  PANL Toolbox Terminal CLI (`panl ...`)                          |
+-----------------------------------------------------------------+
|  reference engine (KpowReader/Writer, encoder, validator)       |
+-----------------------------------------------------------------+
```

The bottom two layers live in their own repos. The GUI only
crosses the top boundary.

## Concurrency model

- **Tk main thread** owns the UI. All widget calls happen here.
- **One worker thread at a time** runs CLI subprocesses. The
  worker is created by `app._spawn_worker(target, jobs)` and
  iterates over its job list, calling `orchestrator.run_estimate`
  / `run_convert` for each.
- **Cross-thread communication** uses a `queue.Queue` of
  closures. The worker calls `app._post_ui_update(fn)`; the main
  loop drains the queue every 100 ms via `Tk.after`. This avoids
  the trap of touching Tk widgets from a non-main thread.
- **Cancellation** is cooperative. Each `Job` carries a
  `threading.Event`; `backend.run_panl` checks it per output
  line and terminates the subprocess on set.

## Why subprocess instead of in-process?

Three reasons:

1. **The CLI is the contract.** Every encoder/validator/audit
   improvement that ships in PANL Toolbox Terminal automatically
   reaches the GUI - no glue code to update, no version skew.
2. **Stability isolation.** A bug in the encoder (libavif crash,
   Pillow oddity) cannot bring the GUI down. The subprocess
   exits with a non-zero code; the GUI surfaces the error.
3. **Future engine swaps.** When the underlying engine is
   eventually renamed/repackaged, only `backend.find_cli` needs
   to learn the new entry point.

The cost is per-job process startup, which is negligible against
multi-second encode times.

## Why Tkinter

- Ships with Python on Windows/macOS, available everywhere via a
  one-line `apt install` on Linux. Zero install friction matches
  the project's "first-pass GUI" mandate.
- The widget set (Button, Combobox, Treeview, Toplevel, Text) is
  exactly what this app needs. No custom widget work.
- A future port to Qt, GTK, or web (Tauri / Flask + browser) is
  a layer-by-layer change - swap `app.py` and `widgets/`, leave
  `backend.py` and `orchestrator.py` alone.

`tkinterdnd2` is an optional extra that adds OS-native
drag-and-drop. The GUI works without it; the drop-zone label
just changes wording and only the file picker adds files.

## Data flow for a Convert click

```
User clicks Convert
    |
    v
app.convert_selected()
    - validates engine availability + idle worker
    - picks the targets (selected job, or all pending)
    - app._spawn_worker(_convert_worker, targets)
    |
    v  (worker thread)
orchestrator.run_convert(job, on_update, ...)
    - transitions job to CONVERTING
    - builds argv via backend.build_convert_args(input, opts)
    - backend.run_panl(args, on_progress=..., on_stdout_line=...)
        - spawns `panl convert ...`
        - reads stdout line by line
        - on each line: parse_page_progress() -> on_progress
        - on each line: pattern match for audit/validate phases
        - on cancel_check: terminate
    - on success: parse_convert_result(stdout, output_path)
    - transitions job to COMPLETE / WARNING based on audit text
    - on_update(job)
    |
    v  (each on_update -> _post_ui_update enqueues a closure)
queue.Queue
    |
    v  (Tk main thread, every 100 ms)
app._drain_events()
    - calls each closure
    - closures call queue_view.refresh() and details_pane.show_job()
```

## Boundaries the GUI must not cross

- **Don't import `kpow` or any reference engine module.** The
  GUI talks only to `panl ...` via subprocess.
- **Don't parse engine output as authoritative.** The summary
  parser is best-effort; treat unparseable text as "show in
  details pane" and rely on the engine's own exit code for
  pass/fail.
- **Don't expose internal profile names in the main UI.** Only
  the five public profile labels appear in the dropdown.
- **Don't add new encoder knobs to Advanced.** Keep the dialog
  to settings that change run-time behaviour (CPU mode, overwrite,
  validate-after, no-thumbnails, log retention). Encoder tuning
  belongs in `panl experimental`.

## Test surface

- `tests/test_backend.py` - argv builders, output-path defaulting,
  progress parser, summary parser, command quoting. No Tk.
- `tests/test_queue.py` - Job lifecycle, state transitions,
  duplicate-add suppression, cancel semantics. No Tk.
- `tests/test_profiles.py` - public profile names, display
  formatting, round-trip mapping. No Tk.
- `tests/test_orchestrator.py` - report rendering, result
  parsing. Uses fakes for the backend so we don't need the
  engine. No Tk.

There are no UI tests; rendering correctness is verified by the
launch smoke test (run the app, see it draw, exit). Tk widget
geometry is not load-bearing logic worth testing.
