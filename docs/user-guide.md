# PANL Toolbox Graphic - User Guide

A short walkthrough for converting comics to `.panl` with the
desktop app.

## Window layout

```
+--------------------------------------------------------------+
| [Add Files] [Remove] [Clear]   Profile [Recommended v]       |
| Output [(next to source)] [Choose...] [Reset]                |
|                                  [Estimate] [Convert] [Adv.] |
+--------------------------------------------------------------+
| Status                                          Engine: panl |
+--------------------------------------------------------------+
| Drop comic files here, or click 'Add Files...' to select.    |
+--------------------------------------------------------------+
| File          Size   Profile    Estimate   Status   Progress |
| --- queue rows ---                                           |
+--------------------------------------------------------------+
| Details                                                      |
| (text pane: estimate / report / error for the selected row)  |
+--------------------------------------------------------------+
| [Open Output Folder] [Copy Report]            [Cancel]       |
+--------------------------------------------------------------+
```

## Workflow

1. **Add files.** Click "Add Files..." and pick one or more
   `.cbz` / `.cbr` / `.zip` / `.rar` / `.pdf` files. Or, if
   `tkinterdnd2` is installed, drop them onto the window.

2. **Pick a profile.** The dropdown defaults to Recommended.

   - **Recommended** is the right answer for most comics.
   - **Fast** when you want a quick `.panl` for previewing.
   - **Compact** when on-disk size matters and you can spare
     a longer encode.
   - **Archival** for one-time strict-quality conversions.
   - **Original** when the source has little compression headroom
     (already-tight scans) and you only want PANL features
     (metadata, EDIT, panel layouts) without re-encoding pages.

3. **Optional: choose an output folder.** "Choose..." sets a
   destination directory; "Reset" returns to the default of
   placing each `.panl` next to its source.

4. **Optional: estimate first.** Selecting one or more files and
   clicking **Estimate** runs `panl estimate`. The Estimate
   column updates with a savings figure plus a recommendation
   (e.g. "convert", "borderline", "use Original or skip"). Use
   this when you're unsure whether a particular source is worth
   re-encoding.

5. **Convert.** With no selection the Convert button processes
   every pending file; with a row selected it processes only
   that one. Progress is shown per page in the Progress column;
   the Status column transitions Pending -> Converting ->
   Auditing -> Validating -> Complete.

6. **Inspect results.** Click a finished row to see its full
   report in the Details pane. Use **Open Output Folder** to
   reveal the `.panl`, or **Copy Report** to put the report on
   the clipboard.

## Status badges

| Badge        | Meaning                                                       |
|--------------|---------------------------------------------------------------|
| Pending      | Queued, waiting for an action.                                |
| Estimating   | `panl estimate` is running.                                   |
| Converting   | Encode is in progress; the Progress column shows page x/N.    |
| Auditing     | The risky-tile audit is running after the encode.             |
| Validating   | `panl validate` is running on the produced `.panl`.           |
| Complete     | Finished with no audit/validation issues.                     |
| Warning      | Finished but the audit reported warnings or a repair fired.   |
| Failed       | The job stopped with an error - see the Details pane.         |
| Canceled     | The user canceled the job.                                    |

## Advanced settings

Click **Advanced...** to open a modal dialog with:

- **CPU mode**: Low impact (background-friendly), Balanced
  (default, safe on most machines), Maximum speed (saturates the
  box).
- **Overwrite existing .panl files** (default off; the GUI fails
  the job if the output already exists).
- **Validate after conversion** (default on; runs `panl validate`
  after the encode and surfaces the result in the report).
- **Skip thumbnail generation** (default off).
- **Keep intermediate logs in the Details pane**.

Experimental encoder knobs (mixed candidates, JXL, delta
compression, archive-smallest, deep ladders, AVIF tuning) are
**not** in this dialog. They live behind `panl experimental ...`
in the CLI.

## Engine status indicator

The right side of the status bar shows the engine version, e.g.
`Engine: PANL Toolbox Terminal 1.0.0`. If the GUI can't find or
run the CLI it shows `Engine: NOT FOUND` and pops up a guidance
dialog with install instructions.

## Cancellation

Click **Cancel** to stop the current job. Cancellation is
cooperative: the worker thread observes the request between lines
of CLI output and terminates the subprocess. A canceled job moves
to the Canceled state; you can re-add or right-click to retry it
in a future release.

## Errors you might see

- **"PANL Toolbox Terminal not found"** - the CLI is not on PATH
  and `python -m panl_toolbox_terminal` failed to import. Install
  the CLI from the `panl-toolbox-terminal` repository.
- **"Some files were skipped: <name>: unsupported extension"** -
  the file's extension isn't one the CLI accepts. The current
  list is `.cbz`, `.cbr`, `.zip`, `.rar`, `.pdf`.
- **"output already exists"** - a `.panl` with the target name
  is already on disk. Either rename the input, change the output
  folder, or enable **Overwrite existing .panl files** in
  Advanced settings.
- **Warning state** - the conversion succeeded but the audit
  reported issues. Open the Details pane: the engine's audit
  summary lists the affected pages/tiles.
- **Failed state** - the report shows the engine's stderr.
  Common causes: corrupt source archive, missing codec library
  (Pillow plugin for AVIF/JXL), output folder not writable.

## Tips

- The estimate is a fast preview, not a guarantee. It samples 20
  pages by default; on books with strongly varying content the
  full conversion may differ by a few percent.
- The Recommended profile is locked. If you find yourself wanting
  a different default, that's a signal to pick `Compact` (smaller)
  or `Archival` (stricter), not to chase encoder flags through
  Advanced.
- On a laptop, **CPU mode = Low impact** keeps the rest of the
  system responsive at a small wall-clock cost.
