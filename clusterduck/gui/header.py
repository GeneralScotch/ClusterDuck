"""The strip above the tabs: which design is loaded, its stability, and the Run button."""

from __future__ import annotations

import os
from tkinter import ttk

from .theme import L, M, S, px

LOW_MARGIN = 1.0  # calibres


class Header(ttk.Frame):
    def __init__(self, app):
        super().__init__(app, style="Strip.TFrame", padding=(px(app, M), px(app, S)))
        self.app = app
        self.columnconfigure(3, weight=1)
        self.name = ttk.Label(self, style="Title.Strip.TLabel")
        self.name.grid(row=0, column=0, sticky="w")
        self.motors = ttk.Label(self, style="Muted.Strip.TLabel")
        self.motors.grid(row=0, column=1, sticky="w", padx=(px(self, L), 0))
        self.margin = ttk.Label(self, style="Strip.TLabel")
        self.margin.grid(row=0, column=2, sticky="w", padx=(px(self, L), 0))
        self.run = ttk.Button(self, style="Accent.TButton", command=app.run_simulation)
        self.run.grid(row=0, column=4, sticky="e")
        ttk.Checkbutton(self, text="Dark mode", style="Strip.TCheckbutton", variable=app.dark,
                        command=app.dark_changed).grid(row=0, column=3, sticky="e",
                                                       padx=(0, px(self, L)))
        self._vehicle = self._liftoff = None
        self.refresh()

    def refresh(self):
        design, job = self.app.design, self.app.simulate.job
        vehicle = design.vehicle
        name = os.path.basename(design.path) if design.path else "No design loaded"
        self.name.configure(text=name)
        if vehicle is None:
            self.motors.configure(text="could not be loaded" if design.path else "")
            self.margin.configure(text="", style="Strip.TLabel")
        else:
            count = vehicle.n_motors
            self.motors.configure(text=f"{count} motor{'' if count == 1 else 's'}")
            self._show_margin(vehicle, design.out_of_date())
        self.run.configure(text="Running…" if job is not None else "Run simulation")
        self.run.state(["!disabled" if vehicle is not None and job is None else "disabled"])

    def _show_margin(self, vehicle, out_of_date):
        if out_of_date:
            self.margin.configure(text="Settings changed: margin updates when the design is re-read",
                                  style="Muted.Strip.TLabel")
            return
        if vehicle is not self._vehicle:  # worked out once for each reading of the design
            self._vehicle = vehicle
            self._liftoff = vehicle.static_summary()["liftoff"]["margin"]
        low = self._liftoff < LOW_MARGIN
        text = f"Static margin at liftoff {self._liftoff:.2f} cal"
        if low:
            text += f"  (below {LOW_MARGIN:g})"
        self.margin.configure(text=text, style="Warning.Strip.TLabel" if low else "Strip.TLabel")
