"""Headless launch smoke test.

Imports app.py, constructs the Tk root + PanlGraphicApp, drains
the event queue once, then closes the window. Any wiring error
(missing module, bad widget reference, threading mistake) shows
up here without needing a human at the keyboard.
"""

import os
import sys

# Allow running directly from the repo without an install.
ROOT = os.path.abspath(os.path.dirname(__file__))
SRC = os.path.abspath(os.path.join(ROOT, "..", "src"))
sys.path.insert(0, SRC)

import tkinter as tk

# Try the optional DnD root just like app.run() does.
try:
    from tkinterdnd2 import TkinterDnD  # type: ignore
    root = TkinterDnD.Tk()
except ImportError:
    root = tk.Tk()

from panl_toolbox_graphic.app import PanlGraphicApp

app = PanlGraphicApp(root)
print("[smoke] Tk root created")
print(f"[smoke] geometry         : {root.geometry()}")
print(f"[smoke] title            : {root.title()}")
print(f"[smoke] engine version   : {app._cli_version!r}")
print(f"[smoke] queue rows       : {len(app.jobs)}")
print(f"[smoke] profile dropdown : {app._profile_var.get()}")
print(f"[smoke] output value     : {app._output_var.get()}")

# Drain pending events, paint once, then close. update_idletasks
# is enough to layout the widgets without entering mainloop.
root.update_idletasks()
root.update()
print("[smoke] one paint cycle  : OK")

# Tear down. ``destroy`` must succeed without raising.
root.destroy()
print("[smoke] root destroyed   : OK")
print("[smoke] PASS")
