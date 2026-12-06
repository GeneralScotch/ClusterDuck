"""The safety notice: shown once when the window is first opened, and again on request."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .. import safety
from .theme import dress
from .widgets import px


class SafetyDialog(tk.Toplevel):
    """first: the user must accept the notice or quit; otherwise it is only shown."""

    def __init__(self, app, first=False):
        super().__init__(app)
        self.app, self.first = app, first
        self.title(f"ClusterDuck - {safety.TITLE}")
        self.transient(app)
        self.resizable(False, False)
        body = ttk.Frame(self, padding=px(self, 18))
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=safety.TITLE, style="Heading.TLabel").pack(anchor="w")
        for point in safety.POINTS:
            ttk.Label(body, text="•  " + point, wraplength=px(self, 520),
                      justify="left").pack(anchor="w", pady=(px(self, 8), 0))
        buttons = ttk.Frame(body)
        buttons.pack(anchor="e", pady=(px(self, 16), 0))
        if first:
            ttk.Button(buttons, text="Quit", command=self.quit_app).pack(side="right")
            accept = ttk.Button(buttons, text="I understand", command=self.accept)
            accept.pack(side="right", padx=(0, px(self, 8)))
            self.protocol("WM_DELETE_WINDOW", self.quit_app)
        else:
            accept = ttk.Button(buttons, text="Close", command=self.destroy)
            accept.pack(side="right")
        accept.focus_set()
        self.bind("<Return>", lambda e: accept.invoke())
        dress(self)
        self.update_idletasks()
        x = app.winfo_rootx() + (app.winfo_width() - self.winfo_reqwidth()) // 2
        y = app.winfo_rooty() + (app.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        try:
            self.grab_set()
        except tk.TclError:
            pass  # the window is not viewable yet; the notice still shows

    def accept(self):
        safety.acknowledge()
        self.destroy()

    def quit_app(self):
        self.destroy()
        self.app.destroy()
