"""The main window: Design, Simulate and Reports tabs."""

from __future__ import annotations

import os
import sys
import tkinter as tk
import traceback
from tkinter import font as tkfont
from tkinter import messagebox, ttk

from .. import safety
from . import jobs
from .design_tab import DesignTab
from .reports_tab import ReportsTab
from .safety_dialog import SafetyDialog
from .simulate_tab import SimulateTab
from .widgets import MUTED, px

ASSETS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "assets"))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("ClusterDuck - cluster ignition Monte Carlo")
        self._set_icon()
        screen_width, screen_height = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(px(self, 1200), int(screen_width * 0.97))
        height = min(px(self, 780), int(screen_height * 0.90))
        self.geometry(f"{width}x{height}+{(screen_width - width) // 2}"
                      f"+{max((screen_height - height) // 2 - px(self, 24), 0)}")
        self.minsize(min(px(self, 1100), width), min(px(self, 640), height))
        line = tkfont.nametofont("TkDefaultFont").metrics("linespace")
        ttk.Style(self).configure("Treeview", rowheight=line + px(self, 6))

        footer = ttk.Frame(self, padding=(8, 0, 8, 4))
        footer.pack(side="bottom", fill="x")
        ttk.Label(footer, text=safety.SHORT, foreground=MUTED).pack(side="left")
        link = ttk.Label(footer, text="Safety notice", foreground="#0b5cad", cursor="hand2")
        link.pack(side="left", padx=(8, 0))
        link.bind("<Button-1>", lambda e: self.show_safety())

        self.design = self.simulate = self.reports = None
        self.tabs = ttk.Notebook(self, padding=4)
        self.tabs.pack(fill="both", expand=True)
        self.design = DesignTab(self.tabs, self)
        self.simulate = SimulateTab(self.tabs, self)
        self.reports = ReportsTab(self.tabs, self)
        self.tabs.add(self.design, text="  1  Design  ")
        self.tabs.add(self.simulate, text="  2  Simulate  ")
        self.tabs.add(self.reports, text="  3  Reports  ")
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)
        self.bind_all("<Control-o>", lambda e: (self.show_design(), self.design.browse()))
        self.protocol("WM_DELETE_WINDOW", self.close)
        if not safety.acknowledged():
            self.after(200, self.show_safety, True)

    # --- links between the tabs --------------------------------------------

    def form(self):
        """Every setting, from whichever tab holds it."""
        form = self.simulate.values() if self.simulate else jobs.default_form()
        form.update(self.design.choices())
        return form

    def design_changed(self):
        if self.simulate:
            self.simulate.design_changed()

    def show_design(self):
        self.tabs.select(self.design)

    def show_simulation(self):
        self.tabs.select(self.simulate)

    def show_report(self, path):
        self.reports.refresh()
        if self.reports.open_report(path):
            self.reports.pages.select(0)
            self.tabs.select(self.reports)

    def _tab_changed(self, event):
        if self.tabs.select() == str(self.design):
            self.design.reload_if_changed()  # rocket overrides may have been edited
        elif self.tabs.select() == str(self.reports):
            self.reports.refresh()

    def show_safety(self, first=False):
        """The safety notice; the first time, the window cannot be used until it is accepted."""
        return SafetyDialog(self, first=first)

    # --- housekeeping ------------------------------------------------------

    def _set_icon(self):
        """The duck in the title bar and taskbar; windows opened later get it too."""
        try:
            if sys.platform == "win32":
                self.iconbitmap(default=os.path.join(ASSETS, "clusterduck.ico"))
            else:
                self._icon = tk.PhotoImage(file=os.path.join(ASSETS, "clusterduck-logo-256.png"))
                self.iconphoto(True, self._icon)
        except tk.TclError:
            pass  # icon file missing or unreadable: keep the default one

    def close(self):
        if self.simulate.job is not None:
            if not messagebox.askyesno("Simulation running",
                                       "Stop the running simulation and close?", parent=self):
                return
            self.simulate.cancel()
        self.destroy()

    def report_callback_exception(self, kind, value, trace):
        """Without a console, an unexpected error has to be shown in a box."""
        text = "".join(traceback.format_exception(kind, value, trace))
        if sys.stderr:
            sys.stderr.write(text)
        messagebox.showerror("Unexpected error", text[-1500:], parent=self)


def _sharp_text():
    """Tell Windows not to stretch (blur) the window on scaled displays."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass


def _own_taskbar_button():
    """Give the window its own taskbar button, showing the duck rather than Python's icon."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ClusterDuck")
        except (AttributeError, OSError):
            pass


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    _sharp_text()
    _own_taskbar_button()
    app = App()
    if argv and os.path.isfile(argv[0]):  # a design dropped onto the launcher
        app.after(100, app.design.import_design, argv[0])
    app.mainloop()
    return 0
