# PANL Toolbox Graphic

A desktop GUI for converting comics to the **PANL** open container
format. Drop in CBZ/CBR/PDF files, pick a profile, click Convert.
Under the hood it shells out to **PANL Toolbox Terminal** (the
public `panl` CLI), so the converter logic stays in one place and
the GUI is intentionally thin.

## What this app does

- Add files via "Add Files..." or drag-and-drop (when the optional
  `tkinterdnd2` extra is installed).
- **Add an entire library** with "Add Library..." - point at an
  input folder + output folder, scan recursively, batch-convert
  everything while preserving the input tree under the output
  folder. See [Library Batch Mode](#library-batch-mode) below.
- Show a queue with one row per file (input size, profile,
  estimate, status, progress, result).
- Run **Estimate** on selected files to preview output size,
  savings %, and a recommendation before committing the encode.
- Run **Convert** with the chosen profile. Live progress per page
  + audit + validation.
- Display a per-file conversion report you can copy to the
  clipboard.
- Open the output folder in the host file manager.

It deliberately does **not**:

- Render or read PANL pages itself (use Kpow Flip, or any future
  PANL reader, for that).
- Re-implement encoder logic - the CLI is the engine.
- Expose every experimental flag. Power users get those via
  `panl experimental` from a terminal.

## Requirements

- **Python 3.9+** with Tkinter (ships with the standard installer
  on Windows/macOS; on Linux install `python3-tk` or your
  distribution's equivalent).
- **PANL Toolbox Terminal** on PATH, or importable as
  `panl_toolbox_terminal`. The GUI's first action at startup is
  `panl --version`; if that fails the app surfaces a clear error.
- **Optional**: `tkinterdnd2` for native drag-and-drop.

## Install

```bash
pip install panl-toolbox-graphic            # main package
pip install "panl-toolbox-graphic[dnd]"     # adds drag-and-drop
```

This installs the GUI and pulls in `panl-toolbox-terminal` as a
dependency, which in turn pulls in the reference engine.

## Run

After install:

```bash
panl-graphic
# or
panl-toolbox-graphic
```

Without an install (running directly from this repo):

```bash
cd panl-toolbox-graphic
PYTHONPATH=src python -m panl_toolbox_graphic
```

## Build

This is a pure-Python package. A standard wheel build works:

```bash
python -m build
```

For a single-file desktop bundle on a specific OS, package the
wheel with [PyInstaller](https://pyinstaller.org/) or
[Briefcase](https://beeware.org/project/projects/tools/briefcase/);
the GUI has no native dependencies beyond Tk itself.

## Profiles

The dropdown shows five user-facing profiles, in this order:

| Profile       | What it's for                                                                  |
|---------------|--------------------------------------------------------------------------------|
| **Recommended** | Default. Best balance of size, speed, and visual quality. 512 tiled pages, AVIF speed=6 cq=20 4:2:0, decode-only candidate gate, adaptive risky-tile audit + targeted repair, streamable layout, EDIT/extensions enabled. |
| Fast          | Quicker conversion with a lighter audit pass. Lower assurance.                |
| Compact       | Smaller output. Adds palette + WebP-lossless candidates on top of AVIF. Slower than Recommended. |
| Archival      | Strictest audit, slowest, maximum confidence. Long-term storage.              |
| Original      | Preserve source bytes verbatim inside a PANL container.                       |

Internal engineering profile names (e.g. `reader-balanced-tiled-smart`)
are intentionally hidden in the GUI. They remain accessible via
the CLI for benchmark traceability.

## Layout

```
panl-toolbox-graphic/
  README.md
  LICENSE
  pyproject.toml
  src/
    panl_toolbox_graphic/
      __init__.py
      __main__.py            entry-point launcher
      app.py                 Tk shell (toolbar, queue, details, advanced dialog)
      backend.py             subprocess wrapper around `panl`; argv builders;
                             progress + summary parsing
      orchestrator.py        per-job estimate / convert step runners
      profiles.py            display labels for the 5 public profiles
      queue.py               Job dataclass + state machine
      widgets/
        queue_view.py        Treeview-backed queue widget
        details_pane.py      read-only text pane for the selected job
        advanced_dialog.py   modal advanced settings (CPU mode + toggles)
  assets/
  tests/
    test_backend.py
    test_orchestrator.py
    test_profiles.py
    test_queue.py
  docs/
    user-guide.md
    architecture.md
```

## Architecture summary

- **One worker thread at a time.** The Tk main loop runs the UI;
  the worker thread iterates over selected jobs and calls into
  `orchestrator.run_estimate` / `run_convert`, which in turn
  shells out to `panl ...` via `backend.run_panl`.
- **Cross-thread updates** go through a `queue.Queue`; the main
  loop drains it on a 100 ms `Tk.after` cycle.
- **Cancellation** is cooperative: a per-job `threading.Event` is
  polled per output line; on set, the subprocess is terminated.
- **No engine logic in the GUI.** Every conversion / validation
  decision routes through the CLI, so the GUI inherits future CLI
  improvements automatically.

See [docs/architecture.md](docs/architecture.md) for the longer
version.

## Library Batch Mode

For converting a whole comic library at once. Click
**Add Library...** in the toolbar to open the batch dialog:

- Pick an **Input folder** (your existing CBZ/CBR/PDF library).
- Pick an **Output folder** (where the `.panl` mirror will live).
- Optionally pick a **Reports folder** (Markdown + CSV + JSON
  saved automatically when the batch finishes).
- Choose a profile and CPU mode.
- Toggle batch knobs:
  - **Run estimate first** - estimate every file before converting.
  - **Estimate only** - run estimate without actually converting.
  - **Skip if .panl output already exists** (default on).
  - **Overwrite existing .panl output**.
  - **Pause and ask if audit warns or fails**.
  - **Pause and ask on conversion failure** (default on).
  - **Pause and ask if estimate predicts bloat**.
  - **Validate after each conversion** (default on).
  - **Pause if savings < N%** - threshold check.
- Click **Scan** for a preview ("Scanned: 218 comics, 12.4 GB
  total. Skipped: 8 unsupported.") then **Start**.

The output tree mirrors the input tree exactly, with each input
file's extension swapped to `.panl`:

```
Input  : C:/Comics/DC/Batman/Hush/Batman.cbz
Output : D:/PANL Library/DC/Batman/Hush/Batman.panl
```

Once running, a Batch control bar appears below the queue:

```
Batch [Running]  3/218 done | 0 failed | 1 skipped | 0 warning  ETA 28m
                                       [Save Reports...] [Pause] [Resume] [Stop Batch]
```

When something needs your attention (estimate predicts bloat,
audit warns, conversion fails, ...), the batch pauses and a
**Decision** dialog asks what to do:

- Continue with current profile
- Change profile and retry (with a profile picker)
- Use Original profile (no re-encode)
- Skip this file
- Retry with current profile
- Stop the whole batch
- **Apply this choice to similar cases for the rest of the batch**

The "apply to similar" checkbox caches your response by category
(bloat-risk / low-savings / audit-fail / convert-fail / ...) so
you only see the same prompt once.

### Safety guarantees

- **Source files are never modified.** The CLI only reads them.
- **Output writes are atomic.** Each file is encoded to
  `<name>.panl.tmp` and renamed onto `<name>.panl` only on
  success - a crash or cancel mid-encode leaves the previous
  `.panl` (or no file) intact.
- **No self-ingestion.** If the output folder sits inside the
  input folder, the scanner refuses to pick up files under it,
  so a re-run never converts its own output.
- **Reports** are written to the chosen reports folder as
  `panl-batch-report-YYYYMMDD-HHMMSS.{md,csv,json}`.

## Known limitations

- **One job at a time.** The queue serialises jobs; we don't
  parallelise across files in this release.
- **Estimate output is parsed heuristically.** When the CLI's
  estimate format changes, the GUI falls back to showing the raw
  text in the Details pane.
- **No live PANL preview.** This app only converts. Use a PANL
  reader (e.g. Kpow Flip) to view the result.
- **PDF input** depends on what the underlying CLI supports at
  the time of writing; the GUI just forwards the path.
- **Drag-and-drop** needs the optional `tkinterdnd2` package.
  Without it, files are added via the file picker.

## License

Apache-2.0. See [LICENSE](LICENSE).

The PANL spec, JSON Schemas, conformance vectors, and docs live
in [panl-format/](../panl-format/) under CC BY 4.0.
