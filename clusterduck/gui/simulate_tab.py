"""The settings of the Monte Carlo study, on the Settings page of the Set up space, and running
it: the "This run" panel beside the page says what it will do, and the strip at the top of the
window shows how it is going."""

from __future__ import annotations

import os
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .. import hardware, helptext, parallel, sites_store
from ..files import free_folder
from . import forecast_age, jobs, prefs, saved
from .run_panel import RunPanel, remember_time, timing_key
from .site_dialog import SiteBox
from .tooltip import attach
from .weather_dialog import WeatherDialog
from .widgets import Note, ScrollFrame, Section, px

# the settings most studies change, always in view; the rest fold away by group. "site" is the
# launch site, which fills in the latitude and longitude under Launch.
ESSENTIALS = (("runs", "seed", "ignition_sigma"), ("weather", "site", "rail_length", "rail_angle"))
COLUMNS = (("Monte Carlo", "Ignition", "Thrust curve", "Wind"),
           ("Launch", "Rocket overrides", "Recovery", "Uncertainty"))
DESIGN_SITE = "The design's site"
TYPED_SITE = "Typed under Launch"
FIXED_SITES = ((DESIGN_SITE, "The one saved in the design"),
               (TYPED_SITE, "Type your own latitude and longitude, without adding a site"))


class SimulateTab(ttk.Frame):
    def __init__(self, master, app, panel):
        """master is the notebook of the Set up space, which shows this as its Settings page and
        the log as a page of its own; panel is where the "This run" panel goes."""
        super().__init__(master, padding=(px(app, 8), px(app, 8), 0, 0))
        self.app = app
        self.book = master
        self.job = None
        self._facts = None   # (timing key, runs, workers) of the run going on
        self._design = None
        self.defaults = jobs.default_form()
        self.vars = {}
        self.hints = {}
        self.boxes = {}      # the entry widget of each setting
        self.weather_note = None
        self.failures = []   # one BooleanVar per motor
        self._motor_names = []
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.sections = {}   # group name -> its folding Section
        self._keys = {}      # group name -> the settings folded away in it
        self._started = 0.0
        self._spinning = False

        self.page = ScrollFrame(self)
        self.page.grid(row=0, column=0, sticky="nsew")
        body = self.page.body
        body.columnconfigure(0, weight=1)
        essentials = ttk.LabelFrame(body, text="Essentials", padding=(8, 4, 8, 8))
        essentials.grid(row=0, column=0, sticky="ew")
        fields = {entry.key: entry for entry in jobs.FIELDS}
        for i, keys in enumerate(ESSENTIALS):
            essentials.columnconfigure(i, weight=1, uniform="essentials")
            side = ttk.Frame(essentials)
            side.grid(row=0, column=i, sticky="new", padx=(0 if i == 0 else 16, 0))
            side.columnconfigure(2, weight=1)
            for key in keys:
                if key == "site":
                    self._site_list(side)
                else:
                    self._field(side, fields[key])

        ttk.Label(body, text="More settings", style="Heading.TLabel").grid(row=1, column=0,
                                                                          sticky="w", pady=(12, 4))
        columns = ttk.Frame(body)
        columns.grid(row=2, column=0, sticky="ew")
        groups = {}
        for i, names in enumerate(COLUMNS):
            columns.columnconfigure(i, weight=1, uniform="settings")
            column = ttk.Frame(columns)
            column.grid(row=0, column=i, sticky="new", padx=(0 if i == 0 else 8, 0))
            for name in names:
                section = self.sections[name] = Section(
                    column, name, on_help=lambda name=name: self.app.show_help("simulate", name))
                section.pack(fill="x", pady=(0, 4))
                section.body.columnconfigure(2, weight=1)
                groups[name] = section.body
                self._keys[name] = []
        shown = {key for keys in ESSENTIALS for key in keys}
        for entry in jobs.FIELDS:
            if entry.key not in shown:
                self._field(groups[entry.group], entry)
                self._keys[entry.group].append(entry.key)
        self._extras(groups)

        # beside the page: what the run will do, its folder and how it is going; the strip at
        # the top of the window has the Run button and the progress bar
        self.panel = RunPanel(panel, self)  # makes .out, .status, .timing and .log_button
        self.panel.pack(fill="both", expand=True)
        self.progress = app.header.progress
        self.log = Note(self.book, height=8, monospace=True)
        self.book.add(self.log, text="Log")
        self.show_log(False)
        for key in ("weather", "wind", "lat", "lon") + jobs.WEATHER_KEYS:
            self.vars[key].trace_add("write", lambda *a: self.update_weather())
        for key in ("lat", "lon"):
            self.vars[key].trace_add("write", lambda *a: self.update_site())
        for variable in self.vars.values():
            variable.trace_add("write", lambda *a: self.update_badges())
            variable.trace_add("write", lambda *a: self.panel.update_later())
        self.update_hints()
        self.update_weather()
        self.update_site()
        self.update_badges()
        self.panel.update_later()
        for key in ("no_saved_calibration", *jobs.OVERRIDES):
            self.vars[key].trace_add("write", lambda *a: self.app.state_changed())

    def show_log(self, shown):
        """The log is a page of its own beside the settings, there only when asked for."""
        self.log_shown = shown
        if shown:
            self.book.add(self.log)  # brings back a hidden page
            self.book.select(self.log)
        else:
            self.book.hide(self.log)
        self.log_button.configure(text="Hide log" if shown else "Show log")

    def say(self, text):
        """The run's status, in the panel and on the strip at the top of the window."""
        self.status.configure(text=text)
        self.app.header.status.configure(text=text)

    def update_badges(self):
        """Say on each folded heading how many of its settings differ from the usual ones."""
        for name, section in self.sections.items():
            changed = sum(self.vars[key].get() != self.defaults[key] for key in self._keys[name])
            if name == "Ignition":
                changed += sum(bool(variable.get()) for variable in self.failures)
            section.set_badge(f"{changed} changed" if changed else "")

    # --- building the form -------------------------------------------------

    def _field(self, frame, entry):
        row = frame.grid_size()[1]
        label = ttk.Label(frame, text=entry.label)
        label.grid(row=row, column=0, sticky="w", pady=1)
        variable = tk.StringVar(value=self.defaults[entry.key])
        if entry.kind == "choice":
            widget = ttk.Combobox(frame, textvariable=variable, values=jobs.CHOICES[entry.key],
                                  state="readonly", width=11)
            span = 1 if entry.key == "weather" else 2
            widget.grid(row=row, column=1, columnspan=span, sticky="w", padx=(8, 0), pady=1)
        else:
            width = 10 if entry.key in ("lat", "lon") else 8  # 55.436028 fits
            widget = ttk.Entry(frame, textvariable=variable, width=width)
            widget.grid(row=row, column=1, sticky="w", padx=(8, 0), pady=1)
        self.vars[entry.key] = variable
        self.boxes[entry.key] = widget
        attach(helptext.SETTINGS.get(entry.key, ""), label, widget)
        if entry.key == "weather":
            self.weather_button = ttk.Button(frame, text="Set up…", style="Inline.TButton",
                                             command=self.set_up_weather)
            self.weather_button.grid(row=row, column=2, sticky="w", padx=(6, 0), pady=1)
            self.weather_note = ttk.Label(frame, style="Muted.TLabel", justify="left",
                                          wraplength=px(self, 300))
            self.weather_note.grid(row=row + 1, column=0, columnspan=3, sticky="w", pady=(0, 2))
        if entry.key == "speed":
            self.speed_note = ttk.Label(frame, style="Muted.TLabel")
            self.speed_note.grid(row=row, column=2, sticky="w", padx=(6, 0), pady=1)
            holder = ttk.Frame(frame)  # takes no room until there is a warning to show
            holder.grid(row=row + 1, column=0, columnspan=3, sticky="w")
            self.speed_warning = ttk.Label(holder, style="Muted.TLabel", justify="left",
                                           wraplength=px(self, 300))
            variable.set(self._remembered_speed())
            variable.trace_add("write", lambda *a: self.speed_changed())
            self.speed_changed(remember=False)
        if entry.key == "seed":
            self.seed_button = ttk.Button(frame, text="Randomise", style="Inline.TButton",
                                          command=self.randomise_seed)
            self.seed_button.grid(row=row, column=2, sticky="w", padx=(6, 0), pady=1)
        if self.defaults[entry.key] == "":
            hint = ttk.Label(frame, style="Muted.TLabel")
            hint.grid(row=row, column=2, sticky="w", padx=(6, 0))
            self.hints[entry.key] = hint
            variable.trace_add("write", lambda *a: self.update_hints())

    def _site_list(self, frame):
        """The launch site: the design's, one picked in the launch site window, or typed. It only
        fills in Latitude and Longitude under Launch, which every weather model flies at."""
        row = frame.grid_size()[1]
        label = ttk.Label(frame, text="Launch site")
        label.grid(row=row, column=0, sticky="w", pady=1)
        self.site = SiteBox(frame, FIXED_SITES, on_pick=self.pick_site, on_close=self.sites_changed,
                            on_help=lambda: self.app.show_help("simulate", "Launch site"))
        self.site.grid(row=row, column=1, columnspan=2, sticky="w", padx=(8, 0), pady=1)
        attach(helptext.SETTINGS["site"], label, self.site.entry, self.site.button)
        self.site_note = ttk.Label(frame, style="Muted.TLabel", justify="left",
                                   wraplength=px(self, 300))
        self.site_note.grid(row=row + 1, column=0, columnspan=3, sticky="w", pady=(0, 2))

    def _check(self, frame, key, text, **grid):
        variable = tk.BooleanVar(value=self.defaults[key])
        box = ttk.Checkbutton(frame, text=text, variable=variable)
        box.grid(sticky="w", **grid)
        attach(helptext.SETTINGS.get(key, ""), box)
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
        sweep_box = ttk.Entry(frame, textvariable=levels, width=14)
        sweep_box.grid(row=row + 1, column=1, columnspan=2, sticky="ew", padx=(8, 0))
        attach(helptext.SETTINGS["sweep_levels"], sweep_box)
        self.vars["sweep_levels"] = levels
        self._keys["Monte Carlo"] += ["breakdown", "sweep", "sweep_levels"]

        frame = groups["Ignition"]
        row = frame.grid_size()[1]
        fail_label = ttk.Label(frame, text="Motors forced to fail")
        fail_label.grid(row=row, column=0, sticky="nw", pady=1)
        attach(helptext.SETTINGS["fail_motor"], fail_label)
        self.failure_box = ttk.Frame(frame)
        self.failure_box.grid(row=row, column=1, columnspan=2, sticky="w", padx=(8, 0))
        self._show_failures([])

        frame = groups["Rocket overrides"]
        self._check(frame, "no_saved_calibration", "Ignore mass and CG saved by OpenRocket",
                    row=frame.grid_size()[1], column=0, columnspan=3)
        self._check(frame, "base_drag_cut", jobs.LABELS["base_drag_cut"],
                    row=frame.grid_size()[1], column=0, columnspan=3)
        self._check(frame, "airframe_drag", jobs.LABELS["airframe_drag"],
                    row=frame.grid_size()[1], column=0, columnspan=3)
        self._keys["Rocket overrides"] += ["no_saved_calibration", "base_drag_cut", "airframe_drag"]

        frame = groups["Recovery"]
        self._check(frame, "descent", "Fly the descent under the design's parachutes",
                    row=frame.grid_size()[1], column=0, columnspan=3)
        self._check(frame, "search_pack", "Make a search pack too, for OhDuck",
                    row=frame.grid_size()[1], column=0, columnspan=3)
        self._check(frame, "terrain", "Land on the real terrain round the launch site",
                    row=frame.grid_size()[1], column=0, columnspan=3)
        self._keys["Recovery"] += ["descent", "search_pack", "terrain"]

    def _show_failures(self, names):
        if names == self._motor_names and self.failure_box.winfo_children():
            return
        self._motor_names = names
        for child in self.failure_box.winfo_children():
            child.destroy()
        self.failures = []
        if not names:
            ttk.Label(self.failure_box, text="(no design)", style="Muted.TLabel").grid()
        for i, name in enumerate(names):
            variable = tk.BooleanVar()
            ttk.Checkbutton(self.failure_box, text=f"{i + 1} {name}", variable=variable,
                            command=self.update_badges).grid(
                row=i // 2, column=i % 2, sticky="w", padx=(0, 8))
            self.failures.append(variable)

    # --- form values -------------------------------------------------------

    def values(self):
        form = {key: variable.get() for key, variable in self.vars.items()}
        form["fail_motor"] = [i + 1 for i, v in enumerate(self.failures) if v.get()]
        return form

    def apply(self, settings):
        """Show saved settings. Returns notes on any that could not be used."""
        form, notes = saved.apply_settings(settings, self.defaults, len(self.failures))
        for key, variable in self.vars.items():
            if key not in saved.MACHINE_KEYS:  # the computer's, not the settings file's
                variable.set(form[key])
        for i, variable in enumerate(self.failures):
            variable.set(i + 1 in form["fail_motor"])
        self.update_badges()
        return notes

    def _remembered_speed(self):
        """The speed last chosen on this computer, as one of those it offers."""
        name = prefs.load().get("speed")
        return hardware.resolve(name if name in hardware.LEVELS else hardware.DEFAULT,
                                jobs.MACHINE).name

    def speed_changed(self, remember=True):
        """Show what the speed comes to, use it for the work done in this window, and keep it."""
        level = hardware.resolve(self.vars["speed"].get(), jobs.MACHINE)
        self.speed_note.configure(text=hardware.label(level, jobs.MACHINE))
        parallel.set_speed(level.name)
        self.speed_memory()
        if remember:
            prefs.save(speed=level.name)

    def speed_memory(self):
        """Say so under the speed when the free memory holds the workers back, or when maximum
        asks for more than it holds. The memory is looked at now, not when the window opened."""
        text = hardware.memory_note(parallel.speed(), hardware.detect())
        self.speed_warning.configure(text=text)
        if text:
            self.speed_warning.pack(anchor="w", pady=(0, 2))
        else:
            self.speed_warning.pack_forget()

    def randomise_seed(self):
        self.vars["seed"].set(jobs.random_seed(self.vars["seed"].get()))

    def reset(self):
        for key, variable in self.vars.items():
            if key not in saved.MACHINE_KEYS:
                variable.set(self.defaults[key])
        for variable in self.failures:
            variable.set(False)
        self.update_badges()

    def design_changed(self):
        design = self.app.design
        vehicle = design.vehicle
        self._show_failures([c.designation for c in vehicle.curves] if vehicle else [])
        self.update_badges()
        if design.path != self._design:
            self._design = design.path
            self.suggest_folder()
        if self.job is None:
            self.say("Ready to run" if vehicle else "Import a design first")
        self.update_hints()
        self.update_weather()
        self.update_site()
        self.panel.update_later()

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

    def loaded(self):
        design = getattr(getattr(self, "app", None), "design", None)
        return bool(design and design.vehicle is not None)

    def pick_site(self):
        """Fill in Latitude and Longitude for the site picked."""
        picked = self.site.get()
        chosen = sites_store.named(picked)
        if chosen:  # the first box filled in changes what .site shows until the second is
            self.vars["lat"].set(str(chosen.latitude))
            self.vars["lon"].set(str(chosen.longitude))
        elif picked == DESIGN_SITE:
            self.vars["lat"].set("")
            self.vars["lon"].set("")
        else:  # typed: open the boxes to type in
            self.book.select(self)
            self.sections["Launch"].set_open(True)
            self.page.see(self.boxes["lon"])
            self.boxes["lat"].focus_set()

    def sites_changed(self):
        """The launch site window has closed: what it calls the site in use may have changed."""
        self.vars["lat"].set(self.vars["lat"].get())

    def update_site(self):
        """Show the site the two boxes hold, and say under it where that is."""
        form = self.values()
        latitude, longitude = form["lat"].strip(), form["lon"].strip()
        self.site.set(jobs.club_site(latitude, longitude)
                      or (TYPED_SITE if latitude or longitude else DESIGN_SITE))
        words, warning = jobs.site_summary(form, self.conditions(), self.loaded())
        self.site_note.configure(text=words, style="Warning.TLabel" if warning else "Muted.TLabel")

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

        gusts = (f"{100 * saved['turbulence']:.3g} (design)" if "turbulence" in saved else
                 "0 (default)") if vehicle is not None else "auto"
        aimed = ("into wind (design)" if vehicle is not None and saved.get("into_wind")
                 else launch("rail_azimuth", 0.0))
        texts = {"wind": launch("wind", 2.0), "rail_length": launch("rail_length", 1.0),
                 "wind_from": launch("wind_from", 270.0), "turbulence": gusts,
                 "rail_azimuth": aimed,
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
        site = jobs.design_site(saved)[0] if vehicle is not None else None
        for index, key in enumerate(("lat", "lon")):
            texts[key] = (f"{site[index]:.4f} (design)" if site
                          else "none" if vehicle is not None else "design's")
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
        self.speed_memory()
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
            args = jobs.parse_options(arguments)
        except ValueError as exc:
            self.app.show_simulation()  # the run may have been started from another space
            for section in self.sections.values():  # the mistake may be folded away
                if section.badge:
                    section.set_open(True)
            messagebox.showerror("Check the settings", str(exc), parent=self)
            return
        if os.path.exists(os.path.join(folder, "report.html")) and not messagebox.askyesno(
                "Replace the report?", f"{folder}\nalready holds a report. Replace it?",
                parent=self, default="no"):
            return
        if not (args.search_pack and not args.study_too):
            heavy = hardware.memory_warning(args.runs, not args.no_descent
                                            and bool(design.vehicle.rocket.recovery),
                                            hardware.detect())
            if heavy and not messagebox.askyesno("Not much memory free", f"{heavy}\n\nRun anyway?",
                                                 parent=self, default="no"):
                return
        fresh = forecast_age.ask(self, args, design.vehicle.rocket)
        if fresh is None:
            return
        if fresh:
            arguments.append("--weather-refresh")
        self.log.set("")
        try:
            self.job = jobs.Job(arguments)
        except OSError as exc:
            messagebox.showerror("Could not start", str(exc), parent=self)
            return
        form = self.app.form()
        self._facts = (timing_key(design.path, form), args.runs,
                       hardware.workers_for(form.get("speed", hardware.DEFAULT), hardware.detect()))
        self.say("Starting…")
        self._started = time.monotonic()
        self._busy()
        self.app.state_changed()
        self._poll()

    def _busy(self):
        """Something is happening that cannot be counted."""
        if not self._spinning:
            self.progress.configure(mode="indeterminate", value=0)
            self.progress.start(15)
            self._spinning = True

    def _counted(self, done, total):
        self.progress.stop()
        self._spinning = False
        self.progress.configure(mode="determinate", maximum=total, value=done)

    def follow(self, line):
        """Move the status and progress bar on for a line the run printed."""
        text = line.strip()
        found = jobs.run_progress(text)
        if found:
            done, total = found
            self._counted(done, total)
            left = jobs.time_left(done, total, time.monotonic() - self._started)
            self.say(f"{text}, {left}" if left else text)
        elif text.startswith("Downloading weather"):
            self._busy()
            self.say("Downloading weather…")
        elif text == "Downloading the terrain heights":
            self._busy()
            self.say("Downloading the terrain…")
        elif text.startswith("Extra study:"):
            self._busy()
            self.say(text)
        elif text.startswith("Drawing charts"):
            self._busy()
            self.say("Drawing charts…")
        elif text.startswith(("Case ", "The wind fallback", "Map:", "Writing the maps",
                              "Downloading the terrain")):
            self._busy()
            self.say(f"Search pack: {text}")

    def _poll(self):
        if self.job is None:
            return
        lines, code = self.job.poll()
        for line in lines:
            if line.strip():
                self.log.add(jobs.friendly(line))
                self.follow(line)
        if code is None:
            self.timing.configure(text=f"({time.monotonic() - self._started:.0f} s so far)")
            self.after(150, self._poll)
        else:
            self._finished(code)

    def _finished(self, code):
        job, self.job = self.job, None
        self.progress.stop()
        self._spinning = False
        took = time.monotonic() - self._started
        self.timing.configure(text="")
        self.app.state_changed()  # the strip takes its progress bar away
        if not job.cancelled:
            self.app.alert_done()
        if job.cancelled:
            self.say("Cancelled")
        elif code == 0 and job.report:
            self.say(f"Done in {took:.0f} s")
            if self._facts:  # for the time the panel expects the next run like it to take
                key, runs, workers = self._facts
                remember_time(key, runs, took, workers)
            self.suggest_folder()
            self.panel.update_later()
            self.app.show_report(job.report)
        else:
            self.say("The run failed")
            self.show_log(True)
            written = [t for t in self.log.get().splitlines() if t.strip()]
            errors = [t for t in written if "error" in t.lower()]
            message = (errors or written or [f"exit code {code}"])[-1]
            messagebox.showerror("The run failed", jobs.friendly(message.strip()), parent=self)

    def cancel(self):
        if self.job is not None:
            self.job.cancel()
            self.say("Cancelling…")
