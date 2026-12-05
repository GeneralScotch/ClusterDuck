"""Tab 2: set up the Monte Carlo study, run it and follow its progress."""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from ..files import free_folder
from . import jobs
from .weather_dialog import WeatherDialog
from .widgets import MUTED, Note, px

COLUMNS = (("Monte Carlo", "Ignition"), ("Thrust curve", "Rocket overrides", "Recovery"),
           ("Wind", "Launch"))


class SimulateTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=10)
        self.app = app
        self.job = None
        self._design = None
        self.defaults = jobs.default_form()
        self.vars = {}
        self.hints = {}
        self.boxes = {}      # the entry widget of each setting
        self.weather_note = None
        self.failures = []   # one BooleanVar per motor
        self._motor_names = []
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        columns = ttk.Frame(self)
        columns.grid(row=0, column=0, sticky="ew")
        groups = {}
        for i, names in enumerate(COLUMNS):
            columns.columnconfigure(i, weight=1, uniform="settings")
            column = ttk.Frame(columns)
            column.grid(row=0, column=i, sticky="new", padx=(0 if i == 0 else 8, 0))
            for name in names:
                frame = ttk.LabelFrame(column, text=name, padding=(8, 4, 8, 8))
                frame.pack(fill="x", pady=(0, 8))
                frame.columnconfigure(2, weight=1)
                groups[name] = frame
        for entry in jobs.FIELDS:
            self._field(groups[entry.group], entry)
        self._extras(groups)

        out = ttk.Frame(self)
        out.grid(row=1, column=0, sticky="ew")
        out.columnconfigure(1, weight=1)
        ttk.Label(out, text="Save the report in").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.out = tk.StringVar()
        ttk.Entry(out, textvariable=self.out).grid(row=0, column=1, sticky="ew")
        ttk.Button(out, text="Browse…", command=self.browse_out).grid(row=0, column=2, padx=(8, 0))

        actions = ttk.Frame(self)
        actions.grid(row=2, column=0, sticky="ew", pady=8)
        self.run_button = ttk.Button(actions, text="Run simulation", command=self.run)
        self.run_button.pack(side="left")
        self.cancel_button = ttk.Button(actions, text="Cancel", command=self.cancel,
                                        state="disabled")
        self.cancel_button.pack(side="left", padx=6)
        self.progress = ttk.Progressbar(actions, mode="indeterminate", length=px(self, 220))
        self.status = ttk.Label(actions, text="Import a design first", foreground=MUTED)
        self.status.pack(side="left", padx=6)
        ttk.Button(actions, text="Reset settings", command=self.reset).pack(side="right")

        self.log = Note(self, height=5, monospace=True)
        self.log.grid(row=3, column=0, sticky="nsew")
        for key in ("weather", "wind") + jobs.WEATHER_KEYS:
            self.vars[key].trace_add("write", lambda *a: self.update_weather())
        self.update_hints()
        self.update_weather()

    # --- building the form -------------------------------------------------

    def _field(self, frame, entry):
        row = frame.grid_size()[1]
        ttk.Label(frame, text=entry.label).grid(row=row, column=0, sticky="w", pady=1)
        variable = tk.StringVar(value=self.defaults[entry.key])
        if entry.kind == "choice":
            widget = ttk.Combobox(frame, textvariable=variable, values=jobs.CHOICES[entry.key],
                                  state="readonly", width=11)
            span = 1 if entry.key == "weather" else 2
            widget.grid(row=row, column=1, columnspan=span, sticky="w", padx=(8, 0), pady=1)
        else:
            widget = ttk.Entry(frame, textvariable=variable, width=8)
            widget.grid(row=row, column=1, sticky="w", padx=(8, 0), pady=1)
        self.vars[entry.key] = variable
        self.boxes[entry.key] = widget
        if entry.key == "weather":
            ttk.Style(self).configure("Inline.TButton", padding=(4, 0))
            self.weather_button = ttk.Button(frame, text="Set up…", style="Inline.TButton",
                                             command=self.set_up_weather)
            self.weather_button.grid(row=row, column=2, sticky="w", padx=(6, 0), pady=1)
            self.weather_note = ttk.Label(frame, foreground=MUTED, justify="left",
                                          wraplength=px(self, 300))
            self.weather_note.grid(row=row + 1, column=0, columnspan=3, sticky="w", pady=(0, 2))
        if entry.key == "seed":
            ttk.Style(self).configure("Inline.TButton", padding=(4, 0))
            self.seed_button = ttk.Button(frame, text="Randomise", style="Inline.TButton",
                                          command=self.randomise_seed)
            self.seed_button.grid(row=row, column=2, sticky="w", padx=(6, 0), pady=1)
        if self.defaults[entry.key] == "":
            hint = ttk.Label(frame, foreground=MUTED)
            hint.grid(row=row, column=2, sticky="w", padx=(6, 0))
            self.hints[entry.key] = hint
            variable.trace_add("write", lambda *a: self.update_hints())

    def _check(self, frame, key, text, **grid):
        variable = tk.BooleanVar(value=self.defaults[key])
        ttk.Checkbutton(frame, text=text, variable=variable).grid(sticky="w", **grid)
        self.vars[key] = variable

    def _extras(self, groups):
        for key in jobs.WEATHER_KEYS:  # edited in the weather window
            self.vars[key] = tk.StringVar(value=self.defaults[key])
        self.vars["weather_refresh"] = tk.BooleanVar(value=self.defaults["weather_refresh"])

        frame = groups["Monte Carlo"]
        row = frame.grid_size()[1]
        self._check(frame, "breakdown", "Compare the sources of scatter", row=row, column=0,
                    columnspan=3)
        self._check(frame, "sweep", "Sweep ignition scatter (ms)", row=row + 1, column=0)
        levels = tk.StringVar(value=self.defaults["sweep_levels"])
        ttk.Entry(frame, textvariable=levels, width=14).grid(row=row + 1, column=1, columnspan=2,
                                                             sticky="ew", padx=(8, 0))
        self.vars["sweep_levels"] = levels

        frame = groups["Ignition"]
        row = frame.grid_size()[1]
        ttk.Label(frame, text="Motors forced to fail").grid(row=row, column=0, sticky="nw", pady=1)
        self.failure_box = ttk.Frame(frame)
        self.failure_box.grid(row=row, column=1, columnspan=2, sticky="w", padx=(8, 0))
        self._show_failures([])

        frame = groups["Rocket overrides"]
        self._check(frame, "no_saved_calibration", "Ignore mass and CG saved by OpenRocket",
                    row=frame.grid_size()[1], column=0, columnspan=3)

        frame = groups["Recovery"]
        self._check(frame, "descent", "Fly the descent under the design's parachutes",
                    row=frame.grid_size()[1], column=0, columnspan=3)

    def _show_failures(self, names):
        if names == self._motor_names and self.failure_box.winfo_children():
            return
        self._motor_names = names
        for child in self.failure_box.winfo_children():
            child.destroy()
        self.failures = []
        if not names:
            ttk.Label(self.failure_box, text="(no design)", foreground=MUTED).grid()
        for i, name in enumerate(names):
            variable = tk.BooleanVar()
            ttk.Checkbutton(self.failure_box, text=f"{i + 1} {name}", variable=variable).grid(
                row=i // 2, column=i % 2, sticky="w", padx=(0, 8))
            self.failures.append(variable)

    # --- form values -------------------------------------------------------

    def values(self):
        form = {key: variable.get() for key, variable in self.vars.items()}
        form["fail_motor"] = [i + 1 for i, v in enumerate(self.failures) if v.get()]
        return form

    def randomise_seed(self):
        self.vars["seed"].set(jobs.random_seed(self.vars["seed"].get()))

    def reset(self):
        for key, variable in self.vars.items():
            variable.set(self.defaults[key])
        for variable in self.failures:
            variable.set(False)

    def design_changed(self):
        design = self.app.design
        vehicle = design.vehicle
        self._show_failures([c.designation for c in vehicle.curves] if vehicle else [])
        if design.path != self._design:
            self._design = design.path
            self.suggest_folder()
        if self.job is None:
            self.status.configure(text="Ready to run" if vehicle else "Import a design first")
        self.update_hints()
        self.update_weather()

    def conditions(self):
        """The launch conditions saved in the loaded design."""
        design = getattr(getattr(self, "app", None), "design", None)
        vehicle = design.vehicle if design else None
        return vehicle.rocket.conditions if vehicle else {}

    def update_weather(self):
        """Describe the weather the next run will fly, and grey out the boxes it ignores."""
        form = self.values()
        self.weather_note.configure(text=jobs.weather_summary(form, self.conditions()))
        unused = jobs.UNUSED.get(form["weather"], ())
        for key in {k for keys in jobs.UNUSED.values() for k in keys}:
            self.boxes[key].state(["disabled" if key in unused else "!disabled"])

    def set_up_weather(self):
        dialog = WeatherDialog(self)
        dialog.grab_set()
        return dialog

    def suggest_folder(self):
        if self._design:
            stem = os.path.splitext(os.path.basename(self._design))[0]
            self.out.set(free_folder(jobs.RESULTS, stem))

    def update_hints(self):
        """Say what a blank box will mean for the loaded design."""
        app = getattr(self, "app", None)
        design = getattr(app, "design", None)
        vehicle = design.vehicle if design else None
        saved = vehicle.rocket.conditions if vehicle else {}

        def launch(key, fallback):
            if vehicle is None:
                return "auto"
            return f"{saved.get(key, fallback):.3g} ({'design' if key in saved else 'default'})"

        texts = {"wind": launch("wind", 2.0), "rail_length": launch("rail_length", 1.0),
                 "rail_angle": launch("rail_angle", 0.0), "altitude": launch("altitude", 0.0),
                 "rail_travel": "auto", "dry_mass": "estimated", "dry_cg": "estimated",
                 "cd": "estimated"}
        if vehicle is not None:
            try:
                typed = self.vars["rail_length"].get().strip()
                length = float(typed) if typed else saved.get("rail_length", 1.0)
                texts["rail_travel"] = f"{vehicle.guided_travel(length):.3g} (from lug)"
            except (ValueError, KeyError):
                pass
            texts["dry_mass"] = f"{vehicle.struct_mass * 1000:.0f}"
            texts["dry_cg"] = f"{vehicle.struct_x * 1000:.0f}"
        for key, hint in self.hints.items():
            blank = not self.vars[key].get().strip()
            hint.configure(text=f"blank: {texts.get(key, 'auto')}" if blank else "")

    # --- running -----------------------------------------------------------

    def browse_out(self):
        chosen = filedialog.askdirectory(parent=self, title="Folder for the report",
                                         initialdir=jobs.ROOT)
        if chosen:
            self.out.set(os.path.normpath(chosen))

    def run(self):
        if self.job is not None:
            return
        design = self.app.design
        design.reload_if_changed()
        if design.vehicle is None:
            messagebox.showinfo("No design", "Import a design that loads without errors first.",
                                parent=self)
            self.app.show_design()
            return
        folder = self.out.get().strip()
        if not folder:
            messagebox.showerror("No folder", "Say where the report should be saved.", parent=self)
            return
        folder = os.path.normpath(os.path.join(jobs.ROOT, folder))
        try:
            arguments = jobs.run_arguments(design.path, design.motor_paths, self.app.form(), folder)
            jobs.parse_options(arguments)
        except ValueError as exc:
            messagebox.showerror("Check the settings", str(exc), parent=self)
            return
        if os.path.exists(os.path.join(folder, "report.html")) and not messagebox.askyesno(
                "Replace the report?", f"{folder}\nalready holds a report. Replace it?",
                parent=self, default="no"):
            return
        self.log.set("")
        try:
            self.job = jobs.Job(arguments)
        except OSError as exc:
            messagebox.showerror("Could not start", str(exc), parent=self)
            return
        self.run_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.status.configure(text="Starting…")
        self.progress.pack(side="left", padx=6, before=self.status)  # shown only while running
        self.progress.start(15)
        self._poll()

    def _poll(self):
        if self.job is None:
            return
        lines, code = self.job.poll()
        for line in lines:
            if not line.strip():
                continue
            self.log.add(line)
            text = line.strip()
            if text.startswith("Downloading weather"):
                self.status.configure(text="Downloading weather…")
            elif text.startswith("Simulating:"):
                self.status.configure(text=text)
            elif text.startswith("Extra study:"):
                self.status.configure(text=text)
            elif text.startswith("Drawing charts"):
                self.status.configure(text="Drawing charts…")
        if code is None:
            self.after(150, self._poll)
        else:
            self._finished(code)

    def _finished(self, code):
        job, self.job = self.job, None
        self.progress.stop()
        self.progress.pack_forget()
        self.run_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        if job.cancelled:
            self.status.configure(text="Cancelled")
        elif code == 0 and job.report:
            self.status.configure(text="Done")
            self.suggest_folder()
            self.app.show_report(job.report)
        else:
            self.status.configure(text="The run failed")
            written = [t for t in self.log.get().splitlines() if t.strip()]
            errors = [t for t in written if "error" in t.lower()]
            message = (errors or written or [f"exit code {code}"])[-1]
            messagebox.showerror("The run failed", jobs.friendly(message.strip()), parent=self)

    def cancel(self):
        if self.job is not None:
            self.job.cancel()
            self.status.configure(text="Cancelling…")
