"""Advanced settings modal dialog.

Keeps the main window uncluttered while still giving power users
access to the CPU mode, overwrite policy, validate-after-convert
toggle, and a few audit tweaks.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from dataclasses import dataclass


# Mode names map onto how the GUI talks to the engine:
#   smart    -> --jobs N where N = cores - 2, clamped to [1, 16].
#               Detected at runtime from os.cpu_count(). The default
#               so a normal user clicking Convert always leaves a
#               couple of cores free for their desktop / browser.
#   low      -> --cpu-mode low  (engine: ~cores/4, capped 4)
#   balanced -> --cpu-mode balanced  (engine: min(cores, 16))
#   max      -> --cpu-mode max  (engine: every core)
CPU_MODES = (
    ("smart",    "Smart (default - leaves 2 cores free, scales with your box)"),
    ("low",      "Low impact (background-friendly, ~cores/4)"),
    ("balanced", "Balanced (uses up to 16 cores)"),
    ("max",      "Maximum speed (saturates the box)"),
)


@dataclass
class AdvancedSettings:
    cpu_mode: str = "smart"
    overwrite_existing: bool = False
    validate_after: bool = True
    no_thumbnails: bool = False
    keep_logs: bool = False


class AdvancedDialog(tk.Toplevel):
    """Modal dialog editing a copy of ``AdvancedSettings``.

    The caller passes in the current settings and an ``on_apply``
    callback. The dialog mutates a draft and returns it through
    the callback when the user clicks Apply.
    """

    def __init__(self, master: tk.Misc, settings: AdvancedSettings, on_apply):
        super().__init__(master)
        self.title("Advanced settings")
        self.transient(master)
        self.resizable(False, False)
        self._on_apply = on_apply

        self._cpu_var = tk.StringVar(value=settings.cpu_mode)
        self._overwrite_var = tk.BooleanVar(value=settings.overwrite_existing)
        self._validate_var = tk.BooleanVar(value=settings.validate_after)
        self._no_thumbs_var = tk.BooleanVar(value=settings.no_thumbnails)
        self._keep_logs_var = tk.BooleanVar(value=settings.keep_logs)

        body = ttk.Frame(self, padding=12)
        body.grid(row=0, column=0, sticky="nsew")

        # CPU mode.
        ttk.Label(body, text="CPU mode").grid(row=0, column=0, sticky="w")
        cpu_frame = ttk.Frame(body)
        cpu_frame.grid(row=1, column=0, sticky="w", pady=(0, 12))
        for i, (value, label) in enumerate(CPU_MODES):
            ttk.Radiobutton(
                cpu_frame, text=label, value=value, variable=self._cpu_var,
            ).grid(row=i, column=0, sticky="w")

        # Boolean toggles.
        ttk.Checkbutton(
            body, text="Overwrite existing .panl files",
            variable=self._overwrite_var,
        ).grid(row=2, column=0, sticky="w", pady=(0, 4))
        ttk.Checkbutton(
            body, text="Validate after conversion",
            variable=self._validate_var,
        ).grid(row=3, column=0, sticky="w", pady=(0, 4))
        ttk.Checkbutton(
            body, text="Skip thumbnail generation",
            variable=self._no_thumbs_var,
        ).grid(row=4, column=0, sticky="w", pady=(0, 4))
        ttk.Checkbutton(
            body, text="Keep intermediate logs (Details pane)",
            variable=self._keep_logs_var,
        ).grid(row=5, column=0, sticky="w", pady=(0, 4))

        # Footnote.
        ttk.Label(
            body,
            text=(
                "Experimental encoder flags are not exposed here. Use\n"
                "PANL Toolbox Terminal (`panl experimental ...`) for those."
            ),
            foreground="#666666",
            justify="left",
        ).grid(row=6, column=0, sticky="w", pady=(12, 12))

        # Buttons.
        btns = ttk.Frame(body)
        btns.grid(row=7, column=0, sticky="e")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(
            side="right", padx=(8, 0)
        )
        ttk.Button(btns, text="Apply", command=self._apply).pack(side="right")

        self.bind("<Escape>", lambda _e: self.destroy())
        self.grab_set()

    def _apply(self) -> None:
        new = AdvancedSettings(
            cpu_mode=self._cpu_var.get(),
            overwrite_existing=self._overwrite_var.get(),
            validate_after=self._validate_var.get(),
            no_thumbnails=self._no_thumbs_var.get(),
            keep_logs=self._keep_logs_var.get(),
        )
        self._on_apply(new)
        self.destroy()
