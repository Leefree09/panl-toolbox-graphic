"""PANL Toolbox Graphic - desktop GUI for the PANL container format.

This package is a thin Tk-based front end on top of PANL Toolbox
Terminal. It does not contain converter logic; it shells out to
``panl convert`` / ``panl estimate`` / ``panl validate`` for the
heavy lifting and renders progress, results, and errors.
"""

__version__ = "0.1.0"
APP_NAME = "PANL Toolbox Graphic"
APP_ID = "panl-toolbox-graphic"
