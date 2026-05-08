"""Pause-and-ask dialog for batch decisions."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from .. import profiles
from ..batch import (
    ALL_BATCH_ACTIONS,
    BatchAction,
    BatchDecision,
    DecisionRequest,
    HUMAN_DECISION_LABELS,
)


# Display label per action - lower-case keys for the Tk Variable.
_ACTION_LABELS = {
    BatchAction.CONTINUE.value:        "Continue with current profile",
    BatchAction.CHANGE_PROFILE.value:  "Change profile and retry",
    BatchAction.USE_ORIGINAL.value:    "Use Original profile (no re-encode)",
    BatchAction.SKIP.value:            "Skip this file",
    BatchAction.RETRY.value:           "Retry with current profile",
    BatchAction.STOP.value:            "Stop the whole batch",
}


class DecisionDialog(tk.Toplevel):
    """Modal dialog asking the user how to handle a problem case
    during a batch run. Submits a ``BatchDecision`` to the supplied
    callback when the user clicks Apply (or hits Escape, which is
    treated as Skip).
    """

    def __init__(
        self,
        master: tk.Misc,
        request: DecisionRequest,
        on_decision: Callable[[BatchDecision], None],
    ):
        super().__init__(master)
        self._on_decision = on_decision
        self._request = request

        self.title("Batch decision needed")
        self.transient(master)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self._cancel_as_skip)
        self.bind("<Escape>", lambda _e: self._cancel_as_skip())

        body = ttk.Frame(self, padding=16)
        body.grid(row=0, column=0, sticky="nsew")

        # Headline.
        category_label = HUMAN_DECISION_LABELS.get(
            request.category, str(request.category.value),
        )
        ttk.Label(
            body,
            text=category_label,
            font=("TkDefaultFont", 11, "bold"),
        ).grid(row=0, column=0, sticky="w", columnspan=2)

        ttk.Label(
            body,
            text=request.job_relative_path or request.job_filename,
            foreground="#444444",
        ).grid(row=1, column=0, sticky="w", columnspan=2, pady=(2, 12))

        if request.summary:
            ttk.Label(
                body, text=request.summary, justify="left",
                wraplength=520,
            ).grid(row=2, column=0, sticky="w", columnspan=2, pady=(0, 8))

        # Detail / context.
        if request.detail:
            detail_box = tk.Text(
                body, wrap="word", height=8, width=72,
                background="#f7f7f7", borderwidth=0, padx=8, pady=6,
                font=("TkFixedFont",),
            )
            detail_box.insert("1.0", request.detail)
            detail_box.configure(state="disabled")
            detail_box.grid(row=3, column=0, sticky="we", columnspan=2, pady=(0, 12))

        # Action choice.
        ttk.Label(
            body, text="What should the batch do?",
            font=("TkDefaultFont", 10, "bold"),
        ).grid(row=4, column=0, sticky="w", columnspan=2, pady=(0, 4))

        self._action_var = tk.StringVar(value=request.suggested_action.value)
        actions_frame = ttk.Frame(body)
        actions_frame.grid(row=5, column=0, sticky="w", columnspan=2)
        for i, action in enumerate(ALL_BATCH_ACTIONS):
            ttk.Radiobutton(
                actions_frame,
                text=_ACTION_LABELS[action.value],
                value=action.value,
                variable=self._action_var,
                command=self._on_action_change,
            ).grid(row=i, column=0, sticky="w")

        # Profile picker (only enabled when "change profile" is chosen).
        ttk.Label(body, text="New profile:").grid(
            row=6, column=0, sticky="w", pady=(8, 0),
        )
        self._profile_var = tk.StringVar(
            value=profiles.PROFILES["recommended"].display_name,
        )
        self._profile_box = ttk.Combobox(
            body,
            textvariable=self._profile_var,
            values=profiles.all_display_names(),
            state="disabled",
            width=14,
        )
        self._profile_box.grid(row=6, column=1, sticky="w", pady=(8, 0))

        # Apply-to-similar.
        self._apply_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            body,
            text="Apply this choice to similar cases for the rest of the batch",
            variable=self._apply_var,
        ).grid(row=7, column=0, sticky="w", columnspan=2, pady=(12, 0))

        # Buttons.
        btns = ttk.Frame(body)
        btns.grid(row=8, column=0, sticky="e", columnspan=2, pady=(16, 0))
        ttk.Button(btns, text="Cancel", command=self._cancel_as_skip).pack(
            side="right", padx=(8, 0),
        )
        ttk.Button(btns, text="Apply", command=self._apply).pack(side="right")

        self.grab_set()
        self.focus_set()

    def _on_action_change(self) -> None:
        if self._action_var.get() == BatchAction.CHANGE_PROFILE.value:
            self._profile_box.configure(state="readonly")
        else:
            self._profile_box.configure(state="disabled")

    def _apply(self) -> None:
        action = self._action_var.get()
        profile_cli_name: Optional[str] = None
        if action == BatchAction.CHANGE_PROFILE.value:
            profile_cli_name = profiles.from_display_name(self._profile_var.get())
        decision = BatchDecision(
            action=action,
            profile=profile_cli_name,
            apply_to_similar=bool(self._apply_var.get()),
        )
        self._on_decision(decision)
        self.destroy()

    def _cancel_as_skip(self) -> None:
        self._on_decision(BatchDecision(
            action=BatchAction.SKIP.value,
            apply_to_similar=False,
        ))
        self.destroy()
