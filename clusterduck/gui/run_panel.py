"""The "This run" panel beside the settings: what the next run will do, worked out from the
settings, the design and this computer, and the run's folder, status and log."""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import ttk

from .. import gridref, hardware
from ..weatherdata import age_text
from . import jobs, prefs
from .theme import M, S, XS, px
from .tooltip import attach

LINES = (("runs", "Runs"), ("time", "Time"), ("memory", "Memory"), ("weather", "Weather"),
         ("site", "Site"), ("rail", "Rail"))
KEPT_TIMES = 40  # designs whose last run time is remembered
TIPS = {
    "runs": "How many flights are flown, and on how many of this computer's cores (Speed, "
            "under Monte Carlo).",
    "time": "Worked out from this design's last run on this computer with the same extra "
            "studies, scaled to the runs and cores set now.",
    "memory": "About how much memory the study needs, against what the computer has free now.",
    "weather": "The weather model and what the next run flies with it. Set up… beside Weather "
               "model changes it.",
    "site": "Where the next run flies from, which places the landing map and the weather.",
    "rail": "The launch rail: its length and angle, and how far the rocket is held by it.",
}


def size_text(size):
    return f"{size / 2**20:.0f} MB" if size < 2**30 else f"{size / 2**30:.1f} GB"


def span_text(seconds):
    if seconds < 90:
        return f"{max(seconds, 1):.0f} s"
    if seconds < 90 * 60:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def timing_key(path, form):
    """The runs whose time says something about this one: the same design, flown the same way."""
    flags = "".join("1" if form.get(key) else "0"
                    for key in ("descent", "breakdown", "sweep", "search_pack"))
    return f"{os.path.normcase(os.path.abspath(path))}|{flags}"


def remembered_time(key):
    """(runs, seconds, workers) of the last run flown this way on this computer, or None."""
    kept = prefs.load().get("run_times")
    found = kept.get(key) if isinstance(kept, dict) else None
    if (isinstance(found, list) and len(found) == 3
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
                    for v in found)):
        return tuple(found)
    return None  # never run, or a damaged file


def remember_time(key, runs, seconds, workers):
    kept = prefs.load().get("run_times")
    kept = dict(kept) if isinstance(kept, dict) else {}
    kept.pop(key, None)
    kept[key] = [runs, round(seconds, 1), workers]
    while len(kept) > KEPT_TIMES:  # the oldest go first: a dict keeps the order things went in
        kept.pop(next(iter(kept)))
    prefs.save(run_times=kept)


def site_words(form, conditions, loaded):
    """(chip, line, warning) for the launch site: a few words for the strip, and a line with the
    grid reference for the panel.  chip is None while there is nothing to say."""
    words, warning = jobs.site_summary(form, conditions, loaded)
    latitude, longitude = form.get("lat", "").strip(), form.get("lon", "").strip()
    position, chip = None, None
    if warning:  # the line under the launch site list says it in full
        if "Florida" in words:
            chip, words = "Site: Florida default", "OpenRocket's default, in Florida: pick one"
        elif "no launch site" in words:
            chip, words = "Site: none", "none in the design: pick one"
        else:
            chip = "Site: check latitude and longitude"
    elif latitude or longitude:
        try:
            position = float(latitude), float(longitude)
        except ValueError:
            position = None
        club = jobs.club_site(latitude, longitude)
        chip = f"Site: {club}" if club else f"Site: {latitude}, {longitude}"
        words = club or words
    elif loaded:
        position = jobs.design_site(conditions)[0]
        chip = "Site: the design's"
    line = words[:1].upper() + words[1:]
    if position is not None:
        grid = gridref.system_for(*position)
        if grid is not None:
            line += f"\n{grid.label} {gridref.grid_ref(*position)}"
    return chip, line, warning


class RunPanel(ttk.Frame):
    def __init__(self, master, simulate):
        super().__init__(master, padding=(px(master, M), 0, px(master, S), 0))
        self.simulate = simulate
        self.app = simulate.app
        self._pending = None
        self.columnconfigure(1, weight=1)
        ttk.Label(self, text="This run", style="Heading.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, px(self, XS)))
        self.values = {}
        for row, (key, caption) in enumerate(LINES, start=1):
            ttk.Label(self, text=caption, style="Muted.TLabel").grid(
                row=row, column=0, sticky="nw", padx=(0, px(self, S)), pady=1)
            value = ttk.Label(self, justify="left")
            value.grid(row=row, column=1, sticky="ew", pady=1)
            self.values[key] = value
            attach(TIPS[key], value)
        row = len(LINES) + 1
        ttk.Label(self, text="Save in", style="Muted.TLabel").grid(
            row=row, column=0, sticky="w", padx=(0, px(self, S)), pady=(px(self, XS), 0))
        out = ttk.Frame(self)
        out.grid(row=row, column=1, sticky="ew", pady=(px(self, XS), 0))
        out.columnconfigure(0, weight=1)
        simulate.out = tk.StringVar()
        ttk.Entry(out, textvariable=simulate.out, width=8).grid(row=0, column=0, sticky="ew")
        ttk.Button(out, text="Browse…", command=simulate.browse_out).grid(row=0, column=1,
                                                                         padx=(px(self, XS), 0))
        ttk.Separator(self).grid(row=row + 1, column=0, columnspan=2, sticky="ew",
                                 pady=px(self, S))

        # how the run is going: the strip at the top shows the bar
        going = ttk.Frame(self)
        going.grid(row=row + 2, column=0, columnspan=2, sticky="ew")
        going.columnconfigure(0, weight=1)
        simulate.status = ttk.Label(going, text="Import a design first", justify="left")
        simulate.status.grid(row=0, column=0, sticky="ew")
        simulate.timing = ttk.Label(going, style="Muted.TLabel")
        simulate.timing.grid(row=0, column=1, sticky="ne", padx=(px(self, XS), 0))
        buttons = ttk.Frame(self)
        buttons.grid(row=row + 3, column=0, columnspan=2, sticky="ew", pady=(px(self, S), 0))
        simulate.log_button = ttk.Button(buttons,
                                         command=lambda: simulate.show_log(not simulate.log_shown))
        simulate.log_button.pack(side="left")
        ttk.Button(buttons, text="Reset settings", command=simulate.reset).pack(
            side="left", padx=px(self, XS))
        ttk.Button(buttons, text="Help",
                   command=lambda: self.app.show_help("simulate")).pack(side="left")
        self.bind("<Configure>", self._wrap)

    def _wrap(self, event):
        width = max(event.width - px(self, 90), px(self, 120))
        for value in self.values.values():
            value.configure(wraplength=width)
        self.simulate.status.configure(wraplength=max(event.width - px(self, 110), px(self, 120)))

    def update_later(self):
        """Work it out again once the settings stop changing."""
        if self._pending:
            self.after_cancel(self._pending)
        self._pending = self.after(250, self.update)

    def update(self):
        self._pending = None
        simulate, design = self.simulate, self.app.design
        if design is None:
            return
        form = simulate.values()
        vehicle = design.vehicle
        conditions = vehicle.rocket.conditions if vehicle else {}
        machine = hardware.detect()
        level = hardware.resolve(form.get("speed", hardware.DEFAULT), jobs.MACHINE)
        workers = hardware.workers_for(level.name, machine)
        try:
            runs = int(form["runs"])
            runs = runs if runs > 0 else None
        except (KeyError, ValueError):
            runs = None
        descent = bool(form.get("descent")) and bool(vehicle and vehicle.rocket.recovery)
        said = {}
        said["runs"] = (f"{runs:,} on {hardware.label(level, jobs.MACHINE)}" if runs
                        else "type a whole number of runs"), runs is None
        said["time"] = self._time(design, form, runs, workers), False
        said["memory"] = self._memory(runs, descent, machine)
        said["weather"], weather_chip = self._weather(design, form, conditions)
        site_chip, line, warning = site_words(form, conditions, vehicle is not None)
        said["site"] = line, warning
        said["rail"] = self._rail(vehicle, form, conditions), False
        for key, (text, warn) in said.items():
            self.values[key].configure(text=text, style="Warning.TLabel" if warn else "TLabel")
        self.app.header.set_chips(None if site_chip is None else (site_chip, warning),
                                  weather_chip)

    def _time(self, design, form, runs, workers):
        if not design.path or runs is None:
            return "-"
        found = remembered_time(timing_key(design.path, form))
        if found is None:
            return "known after this design's first run here"
        last_runs, seconds, last_workers = found
        guess = seconds * runs / last_runs * last_workers / workers
        return f"about {span_text(guess)}, by this design's last run"

    @staticmethod
    def _memory(runs, descent, machine):
        if runs is None:
            return "-", False
        need = hardware.study_memory(runs, descent)
        text = f"about {size_text(need)}"
        if machine.memory is not None:
            text += f" of {size_text(machine.memory)} free"
        return text, hardware.memory_warning(runs, descent, machine) is not None

    def _weather(self, design, form, conditions):
        """((line, warning), chip) for the weather the run will fly."""
        line = jobs.weather_summary(form, conditions)
        model = form.get("weather", "auto")
        if model == "auto":
            short = line.split(",")[0].replace("auto: ", "")
        elif model in ("basic", "multilayer"):
            short = model
        else:
            short = line.split(",")[0]
        missing = any(words in line for words in ("needs ", "choose a file", "no wind levels"))
        age = self._forecast_age(design)
        if age:
            line += f"\nDownloaded {age} ago and kept: the run asks whether to fetch it again"
            short += f", kept {age}"
        return (line, missing), (f"Weather: {short}", missing)

    def _forecast_age(self, design):
        """How old the forecast the run would fly is, if one is kept; else ""."""
        vehicle = design.vehicle
        if vehicle is None or self.app.form().get("weather") != "advanced":
            return ""
        try:
            args = jobs.parse_options(jobs.run_arguments(design.path, design.motor_paths,
                                                         self.app.form(), jobs.RESULTS))
            found = jobs.stored_forecast(args, vehicle.rocket)
        except Exception:  # a setting the run itself will explain
            return ""
        return age_text(found[2]) if found else ""

    @staticmethod
    def _rail(vehicle, form, conditions):
        if vehicle is None:
            return "-"
        words = []
        for key, fallback, unit in (("rail_length", 1.0, " m"), ("rail_angle", 0.0, "°")):
            typed = form.get(key, "").strip()
            try:
                value = float(typed) if typed else conditions.get(key, fallback)
            except ValueError:
                return "check the rail length and angle"
            words.append(f"{value:g}{unit}")
        text = f"{words[0]} long at {words[1]}"
        if not form.get("rail_length", "").strip() and not form.get("rail_angle", "").strip():
            text += " (design)"
        try:
            typed = form.get("rail_travel", "").strip()
            length = float(form.get("rail_length", "").strip() or conditions.get("rail_length", 1.0))
            travel = float(typed) if typed else vehicle.guided_travel(length)
            text += f", guided for {travel:.2g} m"
        except ValueError:
            pass
        return text
