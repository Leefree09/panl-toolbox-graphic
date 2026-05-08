"""Tk application shell for PANL Toolbox Graphic.

The shell glues together: backend, queue, orchestrator, and the
queue / details / advanced widgets. UI work happens on the main
thread; one job runs at a time on a background thread, posting
updates back via a thread-safe queue drained by ``Tk.after``.
"""

from __future__ import annotations

import os
import queue as stdlib_queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import List, Optional

from . import APP_NAME, __version__
from . import backend
from . import batch as batch_mod
from . import batch_worker
from . import library
from . import orchestrator
from . import profiles
from . import reports as reports_mod
from .queue import (
    Job,
    JobState,
    add_input,
    has_active_job,
)
from .widgets.advanced_dialog import AdvancedDialog, AdvancedSettings
from .widgets.batch_dialog import BatchDialog
from .widgets.decision_dialog import DecisionDialog
from .widgets.details_pane import DetailsPane
from .widgets.queue_view import QueueView


REFRESH_INTERVAL_MS = 100


class PanlGraphicApp:
    """Top-level Tk application."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_NAME)
        self.root.geometry("1024x680")
        self.root.minsize(840, 520)

        self.jobs: List[Job] = []
        self.advanced = AdvancedSettings()
        self.output_dir: Optional[str] = None  # None = next to source

        # Thread-safe queue used by the worker thread to post UI
        # update events. The queue holds plain callables (closures)
        # which are invoked on the main thread.
        self._ui_events: stdlib_queue.Queue = stdlib_queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._cli_version: Optional[str] = None

        # Library batch session (None when not running). The Tk
        # thread reads its counters every refresh; the worker
        # thread mutates them via the cross-thread events queue.
        self._batch: Optional[batch_mod.BatchSession] = None
        self._last_batch_options: Optional[batch_mod.BatchOptions] = None
        self._batch_jobs: List[Job] = []

        self._build_ui()
        self._refresh_engine_status()
        self.root.after(REFRESH_INTERVAL_MS, self._drain_events)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        # Toolbar at the top.
        toolbar = ttk.Frame(self.root, padding=(10, 8))
        toolbar.grid(row=0, column=0, sticky="ew")

        ttk.Button(toolbar, text="Add Files...", command=self.add_files).pack(side="left")
        ttk.Button(toolbar, text="Add Library...", command=self.add_library).pack(side="left", padx=(4, 0))
        ttk.Button(toolbar, text="Remove", command=self.remove_selected).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="Clear", command=self.clear_queue).pack(side="left", padx=(4, 0))

        # Profile selector.
        ttk.Label(toolbar, text="Profile").pack(side="left", padx=(20, 4))
        self._profile_var = tk.StringVar(value=profiles.PROFILES[profiles.DEFAULT_PROFILE].display_name)
        profile_box = ttk.Combobox(
            toolbar,
            textvariable=self._profile_var,
            values=profiles.all_display_names(),
            state="readonly",
            width=14,
        )
        profile_box.pack(side="left")
        profile_box.bind("<<ComboboxSelected>>", self._on_profile_changed)

        # Output folder selector.
        ttk.Label(toolbar, text="Output").pack(side="left", padx=(20, 4))
        self._output_var = tk.StringVar(value="(next to source)")
        ttk.Entry(toolbar, textvariable=self._output_var, width=24, state="readonly").pack(side="left")
        ttk.Button(toolbar, text="Choose...", command=self.choose_output_dir).pack(side="left", padx=(4, 0))
        ttk.Button(toolbar, text="Reset", command=self.reset_output_dir).pack(side="left", padx=(4, 0))

        # Right-side action buttons.
        right = ttk.Frame(toolbar)
        right.pack(side="right")
        ttk.Button(right, text="Advanced...", command=self.open_advanced).pack(side="right", padx=(8, 0))
        self._convert_btn = ttk.Button(right, text="Convert", command=self.convert_selected)
        self._convert_btn.pack(side="right", padx=(8, 0))
        self._estimate_btn = ttk.Button(right, text="Estimate", command=self.estimate_selected)
        self._estimate_btn.pack(side="right")

        # Status row above the queue.
        status_row = ttk.Frame(self.root, padding=(10, 0))
        status_row.grid(row=1, column=0, sticky="ew")

        self._status_var = tk.StringVar(value="Ready")
        ttk.Label(
            status_row,
            textvariable=self._status_var,
            foreground="#444444",
        ).pack(side="left")
        self._engine_var = tk.StringVar(value="")
        ttk.Label(
            status_row,
            textvariable=self._engine_var,
            foreground="#666666",
        ).pack(side="right")

        # Drop-zone hint above the queue. We wire OS-native DnD
        # only when tkinterdnd2 is available; otherwise this just
        # tells the user to use the Add Files button.
        self._drop_label = ttk.Label(
            self.root,
            text="Drop comic files here, or click 'Add Files...' to select.",
            anchor="center",
            foreground="#888888",
            padding=10,
        )
        self._drop_label.grid(row=2, column=0, sticky="ew", padx=10)
        self._maybe_enable_drag_and_drop()

        # Queue view + details pane in a paned window so the user
        # can resize the split.
        paned = ttk.PanedWindow(self.root, orient="vertical")
        paned.grid(row=3, column=0, sticky="nsew", padx=10, pady=(0, 10))

        self.queue_view = QueueView(
            paned, self.jobs, on_select=self._on_select_job,
        )
        paned.add(self.queue_view, weight=3)
        self.details_pane = DetailsPane(paned)
        paned.add(self.details_pane, weight=2)

        # Batch control bar - hidden until a library batch is running.
        self._batch_bar = ttk.Frame(self.root, padding=(10, 6, 10, 0))
        self._batch_status_var = tk.StringVar(value="")
        self._batch_status_label = ttk.Label(
            self._batch_bar, textvariable=self._batch_status_var, foreground="#1050a0",
        )
        self._batch_status_label.pack(side="left")
        self._batch_pause_btn = ttk.Button(
            self._batch_bar, text="Pause", command=self.pause_batch,
        )
        self._batch_resume_btn = ttk.Button(
            self._batch_bar, text="Resume", command=self.resume_batch,
        )
        self._batch_stop_btn = ttk.Button(
            self._batch_bar, text="Stop Batch", command=self.cancel_batch,
        )
        self._batch_stop_btn.pack(side="right")
        self._batch_resume_btn.pack(side="right", padx=(0, 4))
        self._batch_pause_btn.pack(side="right", padx=(0, 4))
        self._batch_save_reports_btn = ttk.Button(
            self._batch_bar, text="Save Reports...", command=self.save_batch_reports_now,
        )
        self._batch_save_reports_btn.pack(side="right", padx=(0, 8))

        # Bottom action bar (open output / report buttons).
        action_bar = ttk.Frame(self.root, padding=(10, 0, 10, 10))
        action_bar.grid(row=5, column=0, sticky="ew")
        ttk.Button(
            action_bar, text="Open Output Folder", command=self.open_output_folder,
        ).pack(side="left")
        ttk.Button(
            action_bar, text="Copy Report", command=self.copy_report,
        ).pack(side="left", padx=(8, 0))
        ttk.Button(
            action_bar, text="Cancel Current", command=self.cancel_current,
        ).pack(side="right")

        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(3, weight=1)

    def _maybe_enable_drag_and_drop(self):
        """Wire OS-native drag-and-drop when tkinterdnd2 is present."""
        try:
            from tkinterdnd2 import DND_FILES  # type: ignore
        except ImportError:
            return
        try:
            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind("<<Drop>>", self._handle_drop)
        except (AttributeError, tk.TclError):
            # The mainloop is not a TkinterDnD root - the optional
            # dependency wasn't initialised. Fall through silently.
            return
        self._drop_label.configure(
            text="Drop comic files here. Or click 'Add Files...'."
        )

    # ------------------------------------------------------------------
    # Engine availability
    # ------------------------------------------------------------------

    def _refresh_engine_status(self):
        version = backend.cli_version()
        self._cli_version = version
        if version:
            self._engine_var.set(f"Engine: {version}")
        else:
            self._engine_var.set("Engine: NOT FOUND")
            messagebox.showwarning(
                "PANL Toolbox Terminal not found",
                "Could not run `panl --version`.\n\n"
                "PANL Toolbox Graphic relies on the PANL Toolbox Terminal "
                "CLI to do the conversion work. Install it (or make sure "
                "the `panl` command is on PATH), then restart this app.",
                parent=self.root,
            )

    # ------------------------------------------------------------------
    # File ingestion
    # ------------------------------------------------------------------

    def _current_profile(self) -> str:
        return profiles.from_display_name(self._profile_var.get())

    def add_files(self):
        types = [
            ("Comic archives", "*.cbz *.cbr *.zip *.rar *.pdf"),
            ("CBZ archives",   "*.cbz"),
            ("CBR archives",   "*.cbr"),
            ("PDFs",           "*.pdf"),
            ("All files",      "*.*"),
        ]
        paths = filedialog.askopenfilenames(
            parent=self.root, title="Add comic files", filetypes=types,
        )
        if not paths:
            return
        added = self._ingest_paths(paths)
        if added == 0:
            self._set_status("No new files added (already in the queue).")

    def _handle_drop(self, event):
        # tkinterdnd2 packs a single space-separated string of paths;
        # paths with spaces are wrapped in {curly braces}.
        raw = event.data or ""
        paths = self.root.tk.splitlist(raw)
        self._ingest_paths(paths)

    def _ingest_paths(self, paths) -> int:
        added = 0
        skipped: List[str] = []
        for raw in paths:
            path = raw.strip("{}").strip()
            if not path:
                continue
            if not os.path.isfile(path):
                skipped.append(f"{path}: not a file")
                continue
            if not backend.supports_extension(path):
                skipped.append(f"{os.path.basename(path)}: unsupported extension")
                continue
            job = add_input(
                self.jobs, path,
                output_dir=self.output_dir,
                profile=self._current_profile(),
            )
            if job is not None:
                added += 1
        self.queue_view.refresh()
        if added:
            self._set_status(f"Added {added} file(s).")
        if skipped:
            messagebox.showwarning(
                "Some files were skipped",
                "\n".join(skipped),
                parent=self.root,
            )
        return added

    # ------------------------------------------------------------------
    # Queue management
    # ------------------------------------------------------------------

    def remove_selected(self):
        job = self.queue_view.selected_job()
        if not job:
            return
        if job.state in (JobState.CONVERTING, JobState.ESTIMATING,
                         JobState.AUDITING, JobState.VALIDATING):
            messagebox.showinfo(
                "In progress",
                "This file is currently being processed. Cancel it before "
                "removing it from the queue.",
                parent=self.root,
            )
            return
        self.jobs.remove(job)
        self.queue_view.refresh()
        self.details_pane.show_job(self.queue_view.selected_job())

    def clear_queue(self):
        if has_active_job(self.jobs):
            messagebox.showinfo(
                "In progress",
                "A file is currently being processed. Cancel it before "
                "clearing the queue.",
                parent=self.root,
            )
            return
        if self.jobs and not messagebox.askyesno(
            "Clear queue",
            f"Remove all {len(self.jobs)} file(s) from the queue?",
            parent=self.root,
        ):
            return
        self.jobs.clear()
        self.queue_view.refresh()
        self.details_pane.show_job(None)

    def _on_select_job(self, job: Optional[Job]) -> None:
        self.details_pane.show_job(job)

    def _on_profile_changed(self, _event=None):
        new_profile = self._current_profile()
        for job in self.jobs:
            if not job.is_terminal:
                job.profile = new_profile
                job.output_path = backend.default_output_path(
                    job.input_path, self.output_dir,
                )
        self.queue_view.refresh()

    def choose_output_dir(self):
        path = filedialog.askdirectory(
            parent=self.root, title="Choose output folder",
        )
        if not path:
            return
        self.output_dir = path
        self._output_var.set(path)
        for job in self.jobs:
            if not job.is_terminal:
                job.output_path = backend.default_output_path(
                    job.input_path, self.output_dir,
                )
        self.queue_view.refresh()

    def reset_output_dir(self):
        self.output_dir = None
        self._output_var.set("(next to source)")
        for job in self.jobs:
            if not job.is_terminal:
                job.output_path = backend.default_output_path(
                    job.input_path, None,
                )
        self.queue_view.refresh()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def estimate_selected(self):
        if not self._engine_available():
            return
        if has_active_job(self.jobs):
            self._set_status("Another job is in progress.")
            return
        targets = self._jobs_to_run(only_pending=True)
        if not targets:
            messagebox.showinfo(
                "Nothing to estimate",
                "Select one or more pending files in the queue first.",
                parent=self.root,
            )
            return
        self._spawn_worker(self._estimate_worker, targets)

    def convert_selected(self):
        if not self._engine_available():
            return
        if has_active_job(self.jobs):
            self._set_status("Another job is in progress.")
            return
        targets = self._jobs_to_run(only_pending=True)
        if not targets:
            messagebox.showinfo(
                "Nothing to convert",
                "Select one or more pending files in the queue first.",
                parent=self.root,
            )
            return
        self._spawn_worker(self._convert_worker, targets)

    def cancel_current(self):
        for job in self.jobs:
            if job.state in (JobState.CONVERTING, JobState.ESTIMATING,
                             JobState.AUDITING, JobState.VALIDATING):
                job.request_cancel()
                self._set_status(f"Cancel requested for {job.filename}.")
                self._post_ui_update(lambda j=job: self._on_job_update(j))
                return
        self._set_status("No active job to cancel.")

    def open_output_folder(self):
        job = self.queue_view.selected_job()
        target = None
        if job and os.path.exists(job.output_path):
            target = os.path.dirname(os.path.abspath(job.output_path))
        elif self.output_dir:
            target = self.output_dir
        elif self.jobs:
            target = os.path.dirname(os.path.abspath(self.jobs[0].input_path))
        if not target or not os.path.isdir(target):
            messagebox.showinfo(
                "No output yet",
                "Convert a file first, or choose an output folder.",
                parent=self.root,
            )
            return
        _open_folder(target)

    def copy_report(self):
        job = self.queue_view.selected_job()
        if not job:
            messagebox.showinfo(
                "No file selected", "Click a queue row first.",
                parent=self.root,
            )
            return
        report = orchestrator.render_report(job)
        self.root.clipboard_clear()
        self.root.clipboard_append(report)
        self._set_status(f"Report for {job.filename} copied to clipboard.")

    def open_advanced(self):
        AdvancedDialog(self.root, self.advanced, on_apply=self._apply_advanced)

    def _apply_advanced(self, settings: AdvancedSettings) -> None:
        self.advanced = settings
        self._set_status("Advanced settings applied.")

    # ------------------------------------------------------------------
    # Library batch mode
    # ------------------------------------------------------------------

    def add_library(self):
        if not self._engine_available():
            return
        if self._batch is not None and self._batch.state in (
            batch_mod.BatchState.RUNNING,
            batch_mod.BatchState.PAUSED,
            batch_mod.BatchState.AWAITING_DECISION,
        ):
            messagebox.showinfo(
                "Batch already running",
                "A library batch is already in progress. Cancel it before "
                "starting another.",
                parent=self.root,
            )
            return
        BatchDialog(
            self.root,
            on_start=self._start_batch,
            initial=self._last_batch_options,
        )

    def _start_batch(self, opts: batch_mod.BatchOptions, scan: library.ScanResult) -> None:
        self._last_batch_options = opts
        # Build one Job per scan entry, preserving the relative path
        # so the queue and reports show the input-tree layout.
        new_jobs: List[Job] = []
        for entry in scan.entries:
            job = Job(
                input_path=entry.input_path,
                output_path=entry.output_path,
                profile=opts.profile,
                relative_path=entry.relative_path,
            )
            new_jobs.append(job)
            self.jobs.append(job)
        self._batch_jobs = new_jobs

        if scan.skipped_unsupported:
            self._set_status(
                f"Library scan: {len(new_jobs)} queued, "
                f"{len(scan.skipped_unsupported)} unsupported skipped."
            )
        else:
            self._set_status(f"Library scan: {len(new_jobs)} queued.")
        self.queue_view.refresh()

        # Pre-create output parent dirs so the convert calls don't
        # race on mkdir under high concurrency.
        try:
            library.ensure_parent_dirs(scan.entries)
        except OSError as exc:
            messagebox.showerror(
                "Could not prepare output folders",
                f"{exc}\n\nThe batch was not started.",
                parent=self.root,
            )
            return

        self._batch = batch_mod.BatchSession(options=opts)
        self._show_batch_bar()
        self._update_batch_bar()

        thread = threading.Thread(
            target=self._batch_worker_thread,
            args=(self._batch, list(new_jobs)),
            daemon=True,
        )
        self._worker = thread
        thread.start()

    def _batch_worker_thread(self, session: batch_mod.BatchSession, jobs: List[Job]) -> None:
        try:
            batch_worker.run_batch(
                session,
                jobs,
                on_update=lambda j: self._post_ui_update(lambda j=j: self._on_job_update(j)),
                request_decision=lambda req: self._post_ui_update(
                    lambda r=req: self._present_decision(r)
                ),
                on_session_update=lambda s: self._post_ui_update(self._update_batch_bar),
            )
        finally:
            self._post_ui_update(self._on_batch_finished)

    # ------------------------------------------------------------------
    # Decision dialog plumbing
    # ------------------------------------------------------------------

    def _present_decision(self, request: batch_mod.DecisionRequest) -> None:
        # Pre-existing dialogs (from a stuck Tk loop) shouldn't stack.
        if getattr(self, "_decision_dialog", None) is not None:
            try:
                self._decision_dialog.destroy()
            except Exception:
                pass
        self._decision_dialog = DecisionDialog(
            self.root, request,
            on_decision=self._on_decision_response,
        )

    def _on_decision_response(self, decision: batch_mod.BatchDecision) -> None:
        self._decision_dialog = None
        if self._batch is None:
            return
        # Hand the response to the worker thread.
        self._batch.decision_response = decision
        self._batch.decision_event.set()

    # ------------------------------------------------------------------
    # Batch control bar
    # ------------------------------------------------------------------

    def _show_batch_bar(self) -> None:
        self._batch_bar.grid(row=4, column=0, sticky="ew")

    def _hide_batch_bar(self) -> None:
        self._batch_bar.grid_forget()

    def _update_batch_bar(self) -> None:
        if self._batch is None:
            self._hide_batch_bar()
            return
        s = self._batch
        state_label = s.state.value.replace("_", " ").title()
        is_finished = s.state in (
            batch_mod.BatchState.COMPLETE, batch_mod.BatchState.CANCELED,
        )

        # Elapsed since the batch started; freezes at finished_at
        # once the batch ends so the user can read off the total.
        elapsed_secs = 0.0
        if s.started_at is not None:
            end = s.finished_at if (is_finished and s.finished_at) else time.monotonic()
            elapsed_secs = max(end - s.started_at, 0.0)

        # ETA: compute from the per-file rate so far. Hidden when
        # we don't have data yet, or when the batch is over.
        eta = ""
        if not is_finished and s.done > 0 and s.total > 0:
            avg = elapsed_secs / max(s.done, 1)
            remaining = max(s.total - s.done - s.skipped - s.failed, 0)
            if remaining and avg > 0:
                eta = f"  ETA {_fmt_seconds(avg * remaining)}"

        time_field = (
            f"  Total {_fmt_seconds(elapsed_secs)}"
            if is_finished
            else f"  Elapsed {_fmt_seconds(elapsed_secs)}"
        )

        if is_finished:
            # Final summary: include bytes saved + per-file rate so
            # the user can read off the whole run's headline numbers
            # without opening the report files.
            extras = self._final_summary_text()
            self._batch_status_var.set(
                f"Batch [{state_label}]  "
                f"{s.done}/{s.total} done | "
                f"{s.failed} failed | {s.skipped} skipped | "
                f"{s.warned} warning"
                + time_field
                + extras
            )
        else:
            self._batch_status_var.set(
                f"Batch [{state_label}]  "
                f"{s.done}/{s.total} done | "
                f"{s.failed} failed | {s.skipped} skipped | "
                f"{s.warned} warning"
                + time_field + eta
            )

        # Toggle Pause/Resume buttons by state.
        if s.state is batch_mod.BatchState.PAUSED:
            self._batch_pause_btn.configure(state="disabled")
            self._batch_resume_btn.configure(state="normal")
        elif is_finished:
            self._batch_pause_btn.configure(state="disabled")
            self._batch_resume_btn.configure(state="disabled")
            self._batch_stop_btn.configure(state="disabled")
        else:
            self._batch_pause_btn.configure(state="normal")
            self._batch_resume_btn.configure(state="disabled")
            self._batch_stop_btn.configure(state="normal")

    def _final_summary_text(self) -> str:
        """Compute headline stats for the batch-bar's completed view:
        total input/output bytes and rolled-up per-file rate."""
        if not self._batch_jobs:
            return ""
        in_bytes = 0
        out_bytes = 0
        for j in self._batch_jobs:
            try:
                in_bytes += os.path.getsize(j.input_path)
            except OSError:
                pass
            if j.result and os.path.exists(j.output_path):
                try:
                    out_bytes += os.path.getsize(j.output_path)
                except OSError:
                    pass
        if in_bytes <= 0:
            return ""
        if out_bytes > 0:
            saved_pct = (in_bytes - out_bytes) * 100.0 / in_bytes
            return (
                f"  |  {_fmt_bytes(in_bytes)} -> {_fmt_bytes(out_bytes)}  "
                f"({saved_pct:+.1f}%)"
            )
        return f"  |  input {_fmt_bytes(in_bytes)}"

    def pause_batch(self) -> None:
        if self._batch is None:
            return
        self._batch.request_pause()
        self._update_batch_bar()
        self._set_status("Batch paused.")

    def resume_batch(self) -> None:
        if self._batch is None:
            return
        self._batch.resume()
        self._update_batch_bar()
        self._set_status("Batch resumed.")

    def cancel_batch(self) -> None:
        if self._batch is None:
            return
        if not messagebox.askyesno(
            "Stop batch",
            "Stop the running batch? Files in progress will be left "
            "as-is; pending files will be skipped.",
            parent=self.root,
        ):
            return
        self._batch.request_cancel()
        # If a decision dialog is open, close it so the worker can
        # exit its decision-wait loop cleanly.
        if getattr(self, "_decision_dialog", None) is not None:
            try:
                self._decision_dialog.destroy()
            except Exception:
                pass
            self._decision_dialog = None
        self._update_batch_bar()
        self._set_status("Batch stop requested.")

    def _on_batch_finished(self) -> None:
        if self._batch is None:
            return
        s = self._batch
        self._update_batch_bar()
        total_secs = 0.0
        if s.started_at and s.finished_at:
            total_secs = max(s.finished_at - s.started_at, 0.0)
        self._set_status(
            f"Batch finished in {_fmt_seconds(total_secs)}: "
            f"{s.done} ok, {s.failed} failed, "
            f"{s.skipped} skipped, {s.warned} warning."
        )

    def save_batch_reports_now(self) -> None:
        if not self._batch_jobs:
            messagebox.showinfo(
                "No batch jobs",
                "There are no batch jobs to report on.",
                parent=self.root,
            )
            return
        dest = filedialog.askdirectory(
            parent=self.root, title="Save batch reports to folder",
        )
        if not dest:
            return
        try:
            written = reports_mod.save_batch_reports(
                self._batch_jobs, dest,
                extra={
                    "input_root":  self._last_batch_options.input_root if self._last_batch_options else "",
                    "output_root": self._last_batch_options.output_root if self._last_batch_options else "",
                    "profile":     self._last_batch_options.profile if self._last_batch_options else "",
                },
            )
        except OSError as exc:
            messagebox.showerror(
                "Could not save reports", str(exc), parent=self.root,
            )
            return
        self._set_status(
            f"Saved {len(written)} report file(s) to {dest}."
        )

    # ------------------------------------------------------------------
    # Worker thread
    # ------------------------------------------------------------------

    def _engine_available(self) -> bool:
        if self._cli_version is None:
            self._cli_version = backend.cli_version()
            if self._cli_version is None:
                messagebox.showerror(
                    "PANL Toolbox Terminal not found",
                    "PANL Toolbox Terminal is not available on PATH.\n"
                    "Install it before running estimate or convert.",
                    parent=self.root,
                )
                return False
            self._engine_var.set(f"Engine: {self._cli_version}")
        return True

    def _jobs_to_run(self, only_pending: bool = True) -> List[Job]:
        sel = self.queue_view.selected_job()
        if sel and (not only_pending or not sel.is_terminal):
            return [sel]
        return [j for j in self.jobs if not only_pending or not j.is_terminal]

    def _spawn_worker(self, target, jobs: List[Job]) -> None:
        if self._worker and self._worker.is_alive():
            self._set_status("Another job is in progress.")
            return
        self._worker = threading.Thread(
            target=target, args=(jobs,), daemon=True,
        )
        self._worker.start()

    def _estimate_worker(self, jobs: List[Job]) -> None:
        for job in jobs:
            if job.cancel_event.is_set():
                continue
            self._post_status(f"Estimating {job.filename}...")
            orchestrator.run_estimate(
                job,
                on_update=lambda j: self._post_ui_update(lambda j=j: self._on_job_update(j)),
            )
        self._post_status("Estimate finished.")

    def _convert_worker(self, jobs: List[Job]) -> None:
        for job in jobs:
            if job.cancel_event.is_set():
                continue
            self._post_status(f"Converting {job.filename}...")
            orchestrator.run_convert(
                job,
                on_update=lambda j: self._post_ui_update(lambda j=j: self._on_job_update(j)),
                overwrite=self.advanced.overwrite_existing,
                cpu_mode=self.advanced.cpu_mode,
                no_thumbnails=self.advanced.no_thumbnails,
                validate=self.advanced.validate_after,
            )
        self._post_status("Conversion finished.")

    # ------------------------------------------------------------------
    # Cross-thread communication
    # ------------------------------------------------------------------

    def _post_ui_update(self, fn) -> None:
        self._ui_events.put(fn)

    def _post_status(self, message: str) -> None:
        self._post_ui_update(lambda: self._set_status(message))

    def _drain_events(self) -> None:
        try:
            while True:
                fn = self._ui_events.get_nowait()
                try:
                    fn()
                except Exception as exc:  # pragma: no cover - defensive
                    self._set_status(f"UI update error: {exc}")
        except stdlib_queue.Empty:
            pass
        self.root.after(REFRESH_INTERVAL_MS, self._drain_events)

    def _on_job_update(self, _job: Job) -> None:
        self.queue_view.refresh()
        sel = self.queue_view.selected_job()
        if sel:
            self.details_pane.show_job(sel)

    def _set_status(self, message: str) -> None:
        self._status_var.set(message)


def _fmt_seconds(s: float) -> str:
    s = int(s)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        m = s // 60
        return f"{m}m{s % 60:02d}s"
    h = s // 3600
    m = (s % 3600) // 60
    return f"{h}h{m:02d}m"


def _fmt_bytes(n: float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(n)} {unit}"
            return f"{n:.2f} {unit}"
        n /= 1024.0
    return f"{n:.2f} TB"


def _open_folder(path: str) -> None:
    """Reveal ``path`` in the host OS file manager."""
    try:
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
        elif __import__("sys").platform == "darwin":
            __import__("subprocess").run(["open", path], check=False)
        else:
            __import__("subprocess").run(["xdg-open", path], check=False)
    except OSError:
        pass


def run(_argv=None) -> int:
    """Create the Tk root and run the main loop. Returns 0 on a
    clean exit."""
    # Use TkinterDnD2's Tk if available (enables OS-native DnD).
    try:
        from tkinterdnd2 import TkinterDnD  # type: ignore
        root = TkinterDnD.Tk()
    except ImportError:
        root = tk.Tk()

    PanlGraphicApp(root)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        return 130
    return 0
