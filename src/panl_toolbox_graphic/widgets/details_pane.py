"""Details pane shown beneath the queue."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Optional

from ..queue import Job


class DetailsPane(ttk.LabelFrame):
    """Read-only multi-line text widget showing the selected job's
    estimate, error, or final report."""

    def __init__(self, master: tk.Misc):
        super().__init__(master, text="Details")
        self._text = tk.Text(
            self, wrap="word", height=10,
            background="#f7f7f7", borderwidth=0, padx=8, pady=6,
            state="disabled", font=("TkFixedFont",),
        )
        vsb = ttk.Scrollbar(self, orient="vertical", command=self._text.yview)
        self._text.configure(yscrollcommand=vsb.set)
        self._text.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self._set_message(
            "Add files using the toolbar above. Select a row to view its "
            "estimate, conversion report, or error details here."
        )

    def show_job(self, job: Optional[Job]) -> None:
        if job is None:
            self._set_message(
                "No file selected. Click a queue row to see its details."
            )
            return
        # Late import to avoid circular dependency at module load.
        from .. import orchestrator
        self._set_message(orchestrator.render_report(job))

    def _set_message(self, text: str) -> None:
        self._text.configure(state="normal")
        self._text.delete("1.0", "end")
        self._text.insert("1.0", text)
        self._text.configure(state="disabled")
