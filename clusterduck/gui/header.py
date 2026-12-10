"""The strip above the spaces: which design is loaded, its stability, where and in what weather the
next run flies, and the one Run button, with the run's progress under it while it goes on."""

from __future__ import annotations

import os
from tkinter import ttk

from .theme import L, M, S, px
from .tooltip import attach

LOW_MARGIN = 1.0  # calibres


class Header(ttk.Frame):
    def __init__(self, app):
        super().__init__(app, style="Strip.TFrame", padding=(px(app, M), px(app, S)))
        self.app = app
        self.columnconfigure(5, weight=1)
        self.name = ttk.Label(self, style="Title.Strip.TLabel")
        self.name.grid(row=0, column=0, sticky="w")
        self.motors = ttk.Label(self, style="Muted.Strip.TLabel")
        self.motors.grid(row=0, column=1, sticky="w", padx=(px(self, L), 0))
        self.margin = ttk.Label(self, style="Strip.TLabel")
        self.margin.grid(row=0, column=2, sticky="w", padx=(px(self, L), 0))
        # where and in what weather the next run flies: a click opens the settings
        self.site = ttk.Label(self, style="Chip.Strip.TLabel", cursor="hand2")
        self.site.grid(row=0, column=3, sticky="w", padx=(px(self, L), 0))
        self.site.bind("<Button-1>", lambda e: app.show_site())
        self.weather = ttk.Label(self, style="Chip.Strip.TLabel", cursor="hand2")
        self.weather.grid(row=0, column=4, sticky="w", padx=(px(self, S), 0))
        self.weather.bind("<Button-1>", lambda e: app.show_simulation())
        self.run = ttk.Button(self, style="Accent.TButton", command=app.run_or_cancel,
                              width=15)
        self.run.grid(row=0, column=6, sticky="e", padx=(px(self, M), 0))
        attach("Where the next run flies from. Click to change it under Launch site.", self.site)
        attach("The weather the next run flies, and how old a kept forecast is. Click to "
               "change it.", self.weather)
        attach("Run the study (Ctrl+R) from wherever you are. While it runs, this cancels it.",
               self.run)

        # the run's progress, on a line of its own while a run goes on, whatever space is shown
        self.running = ttk.Frame(self, style="Strip.TFrame")
        self.running.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(self.running)
        self.progress.grid(row=0, column=0, sticky="ew")
        self.status = ttk.Label(self.running, style="Muted.Strip.TLabel")
        self.status.grid(row=0, column=1, sticky="e", padx=(px(self, M), 0))
        self.running.grid(row=1, column=0, columnspan=7, sticky="ew", pady=(px(self, S), 0))
        self.running.grid_remove()

        self._vehicle = self._liftoff = None
        self.set_chips(None, None)
        self.refresh()

    def set_chips(self, site, weather):
        """site and weather are (words, warning), or None to leave the chip out."""
        for chip, said in ((self.site, site), (self.weather, weather)):
            if said is None:
                chip.grid_remove()
                continue
            words, warning = said
            chip.configure(text=words,
                           style="Warn.Chip.Strip.TLabel" if warning else "Chip.Strip.TLabel")
            chip.grid()

    def refresh(self):
        design, simulate = self.app.design, self.app.simulate
        if design is None or simulate is None:
            return  # still being built
        job, vehicle = simulate.job, design.vehicle
        name = os.path.basename(design.path) if design.path else "No design loaded"
        self.name.configure(text=name)
        if vehicle is None:
            self.motors.configure(text="could not be loaded" if design.path else "")
            self.margin.configure(text="", style="Strip.TLabel")
        else:
            count = vehicle.n_motors
            self.motors.configure(text=f"{count} motor{'' if count == 1 else 's'}")
            self._show_margin(vehicle, design.out_of_date())
        self.run.configure(text="Cancel run" if job is not None else "Run simulation",
                           style="TButton" if job is not None else "Accent.TButton")
        self.run.state(["!disabled" if vehicle is not None or job is not None else "disabled"])
        if job is not None:
            self.running.grid()
        else:
            self.running.grid_remove()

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
