"""Add Library batch-run dialog.

Modal that lets the user pick an input folder + output folder,
choose a profile and CPU mode, opt in to the various batch knobs
(estimate-first/-only, skip-existing, overwrite, pause-on-warning,
pause-on-failure, reports), preview the scan, and start the run.
"""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, ttk
from typing import Callable, Optional

from .. import library
from .. import profiles
from ..batch import BatchOptions
from ..widgets.advanced_dialog import CPU_MODES


class BatchDialog(tk.Toplevel):
    """Configuration dialog for a library batch run."""

    def __init__(
        self,
        master: tk.Misc,
        on_start: Callable[[BatchOptions, library.ScanResult], None],
        initial: Optional[BatchOptions] = None,
    ):
        super().__init__(master)
        self.title("Library Batch Mode")
        self.transient(master)
        self.resizable(True, False)
        self._on_start = on_start
        self._scan: Optional[library.ScanResult] = None

        opts = initial or BatchOptions()
        self._init_vars(opts)

        body = ttk.Frame(self, padding=14)
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(1, weight=1)

        row = 0

        # Input folder
        ttk.Label(body, text="Input folder").grid(row=row, column=0, sticky="w")
        ttk.Entry(body, textvariable=self._input_var, width=60).grid(
            row=row, column=1, sticky="we", padx=(8, 4),
        )
        ttk.Button(body, text="Browse...", command=self._pick_input).grid(
            row=row, column=2, sticky="w",
        )
        row += 1

        # Output folder
        ttk.Label(body, text="Output folder").grid(row=row, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(body, textvariable=self._output_var, width=60).grid(
            row=row, column=1, sticky="we", padx=(8, 4), pady=(6, 0),
        )
        ttk.Button(body, text="Browse...", command=self._pick_output).grid(
            row=row, column=2, sticky="w", pady=(6, 0),
        )
        row += 1

        # Reports folder (optional)
        ttk.Label(body, text="Reports folder").grid(
            row=row, column=0, sticky="w", pady=(6, 0),
        )
        ttk.Entry(body, textvariable=self._reports_var, width=60).grid(
            row=row, column=1, sticky="we", padx=(8, 4), pady=(6, 0),
        )
        ttk.Button(body, text="Browse...", command=self._pick_reports).grid(
            row=row, column=2, sticky="w", pady=(6, 0),
        )
        row += 1

        # Profile + CPU mode (side by side).
        profile_row = ttk.Frame(body)
        profile_row.grid(row=row, column=0, columnspan=3, sticky="w", pady=(12, 0))
        ttk.Label(profile_row, text="Profile").grid(row=0, column=0, sticky="w")
        profile_box = ttk.Combobox(
            profile_row,
            textvariable=self._profile_var,
            values=profiles.all_display_names(),
            state="readonly",
            width=14,
        )
        profile_box.grid(row=0, column=1, sticky="w", padx=(8, 24))

        ttk.Label(profile_row, text="CPU mode").grid(row=0, column=2, sticky="w")
        for i, (value, label) in enumerate(CPU_MODES):
            ttk.Radiobutton(
                profile_row,
                text=label,
                value=value,
                variable=self._cpu_var,
            ).grid(row=0, column=3 + i, sticky="w", padx=(8, 0))
        row += 1

        # Toggles - estimate / output / pause groups.
        toggles = ttk.LabelFrame(body, text="Run options", padding=10)
        toggles.grid(row=row, column=0, columnspan=3, sticky="we", pady=(12, 0))
        toggles.columnconfigure(0, weight=1)
        toggles.columnconfigure(1, weight=1)

        ttk.Checkbutton(
            toggles, text="Run estimate first (then convert)",
            variable=self._estimate_first_var,
        ).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(
            toggles, text="Estimate only (do not convert)",
            variable=self._estimate_only_var,
        ).grid(row=0, column=1, sticky="w")

        ttk.Checkbutton(
            toggles, text="Skip if .panl output already exists",
            variable=self._skip_existing_var,
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Checkbutton(
            toggles, text="Overwrite existing .panl output",
            variable=self._overwrite_var,
        ).grid(row=1, column=1, sticky="w", pady=(4, 0))

        ttk.Checkbutton(
            toggles, text="Pause and ask if audit warns or fails",
            variable=self._pause_warn_var,
        ).grid(row=2, column=0, sticky="w", pady=(4, 0))
        ttk.Checkbutton(
            toggles, text="Pause and ask on conversion failure",
            variable=self._pause_fail_var,
        ).grid(row=2, column=1, sticky="w", pady=(4, 0))

        ttk.Checkbutton(
            toggles, text="Pause and ask if estimate predicts bloat",
            variable=self._pause_bloat_var,
        ).grid(row=3, column=0, sticky="w", pady=(4, 0))
        ttk.Checkbutton(
            toggles, text="Validate after each conversion",
            variable=self._validate_var,
        ).grid(row=3, column=1, sticky="w", pady=(4, 0))

        ttk.Checkbutton(
            toggles, text="Skip thumbnail generation",
            variable=self._no_thumbs_var,
        ).grid(row=4, column=0, sticky="w", pady=(4, 0))

        # Low-savings threshold.
        savings_row = ttk.Frame(toggles)
        savings_row.grid(row=4, column=1, sticky="w", pady=(4, 0))
        ttk.Label(savings_row, text="Pause if savings <").pack(side="left")
        ttk.Spinbox(
            savings_row, from_=0, to=80, increment=1,
            textvariable=self._low_savings_var, width=4,
        ).pack(side="left", padx=4)
        ttk.Label(savings_row, text="%   (0 disables)").pack(side="left")

        row += 1

        # Scan results / footer.
        self._scan_status = tk.StringVar(value="Click Scan to preview the queue.")
        ttk.Label(body, textvariable=self._scan_status, foreground="#444").grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(12, 0),
        )
        row += 1
        ttk.Label(
            body,
            text=library.supported_extensions_help(),
            foreground="#888",
        ).grid(row=row, column=0, columnspan=3, sticky="w", pady=(2, 8))
        row += 1

        # Buttons.
        btns = ttk.Frame(body)
        btns.grid(row=row, column=0, columnspan=3, sticky="e", pady=(8, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(8, 0))
        self._start_btn = ttk.Button(btns, text="Start", command=self._start, state="disabled")
        self._start_btn.pack(side="right", padx=(8, 0))
        ttk.Button(btns, text="Scan", command=self._scan_now).pack(side="right")

        self.bind("<Escape>", lambda _e: self.destroy())
        self.grab_set()
        self.focus_set()
        self.geometry("+%d+%d" % (
            master.winfo_rootx() + 60, master.winfo_rooty() + 60,
        ))

    # ------------------------------------------------------------------
    # Init helpers
    # ------------------------------------------------------------------

    def _init_vars(self, opts: BatchOptions) -> None:
        self._input_var = tk.StringVar(value=opts.input_root)
        self._output_var = tk.StringVar(value=opts.output_root)
        self._reports_var = tk.StringVar(value=opts.reports_dir)
        self._profile_var = tk.StringVar(
            value=profiles.PROFILES.get(opts.profile, profiles.PROFILES["recommended"]).display_name,
        )
        self._cpu_var = tk.StringVar(value=opts.cpu_mode)
        self._estimate_first_var = tk.BooleanVar(value=opts.estimate_first)
        self._estimate_only_var = tk.BooleanVar(value=opts.estimate_only)
        self._skip_existing_var = tk.BooleanVar(value=opts.skip_existing)
        self._overwrite_var = tk.BooleanVar(value=opts.overwrite)
        self._pause_warn_var = tk.BooleanVar(value=opts.pause_on_warning)
        self._pause_fail_var = tk.BooleanVar(value=opts.pause_on_failure)
        self._pause_bloat_var = tk.BooleanVar(value=opts.pause_on_predicted_bloat)
        self._validate_var = tk.BooleanVar(value=opts.validate_after)
        self._no_thumbs_var = tk.BooleanVar(value=opts.no_thumbnails)
        self._low_savings_var = tk.IntVar(value=int(opts.low_savings_threshold_pct))

    # ------------------------------------------------------------------
    # File pickers
    # ------------------------------------------------------------------

    def _pick_input(self) -> None:
        path = filedialog.askdirectory(
            parent=self, title="Choose input library folder",
        )
        if path:
            self._input_var.set(path)
            # Pre-fill an output path if blank. Default to the input
            # folder itself so .panl files land alongside the source
            # .cbz files - matches what most users expect when they
            # pick an input folder and don't think about the output.
            if not self._output_var.get():
                self._output_var.set(path)

    def _pick_output(self) -> None:
        path = filedialog.askdirectory(
            parent=self, title="Choose output folder",
        )
        if path:
            self._output_var.set(path)

    def _pick_reports(self) -> None:
        path = filedialog.askdirectory(
            parent=self, title="Choose reports folder (optional)",
        )
        if path:
            self._reports_var.set(path)

    # ------------------------------------------------------------------
    # Scan + start
    # ------------------------------------------------------------------

    def _build_options(self) -> BatchOptions:
        return BatchOptions(
            input_root=self._input_var.get().strip(),
            output_root=self._output_var.get().strip(),
            profile=profiles.from_display_name(self._profile_var.get()),
            cpu_mode=self._cpu_var.get(),
            estimate_first=bool(self._estimate_first_var.get()),
            estimate_only=bool(self._estimate_only_var.get()),
            skip_existing=bool(self._skip_existing_var.get()),
            overwrite=bool(self._overwrite_var.get()),
            pause_on_warning=bool(self._pause_warn_var.get()),
            pause_on_failure=bool(self._pause_fail_var.get()),
            pause_on_predicted_bloat=bool(self._pause_bloat_var.get()),
            validate_after=bool(self._validate_var.get()),
            no_thumbnails=bool(self._no_thumbs_var.get()),
            low_savings_threshold_pct=float(self._low_savings_var.get() or 0),
            reports_dir=self._reports_var.get().strip(),
        )

    def _scan_now(self) -> None:
        opts = self._build_options()
        if not opts.input_root or not os.path.isdir(opts.input_root):
            self._scan_status.set("Pick a valid input folder first.")
            self._start_btn.configure(state="disabled")
            return
        if not opts.output_root:
            self._scan_status.set("Pick an output folder first.")
            self._start_btn.configure(state="disabled")
            return
        scan = library.scan_library(opts.input_root, opts.output_root)
        self._scan = scan
        if not scan.entries:
            self._scan_status.set(
                f"No supported comics found under {opts.input_root}."
            )
            self._start_btn.configure(state="disabled")
            return
        bytes_total_mb = scan.total_input_bytes / (1024 * 1024)
        skipped_count = len(scan.skipped_unsupported) + len(scan.skipped_inside_output)
        msg = (
            f"Scanned: {scan.count} comic(s), {bytes_total_mb:.1f} MB total."
        )
        if skipped_count:
            msg += f"  Skipped: {skipped_count} (unsupported or inside output)."
        self._scan_status.set(msg)
        self._start_btn.configure(state="normal")

    def _start(self) -> None:
        if self._scan is None or not self._scan.entries:
            self._scan_now()
            if self._scan is None or not self._scan.entries:
                return
        opts = self._build_options()
        self._on_start(opts, self._scan)
        self.destroy()
