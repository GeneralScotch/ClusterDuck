"""The "Set up…" window of the weather model.

Only the settings the chosen model and source use are shown. What is typed is checked as each
box is left, and a line at the bottom says what the next run will fly. The checks themselves
are in jobs.py.
"""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .. import helptext
from ..weatherdata import SITES, STATIONS, nearest_station, parse_levels, parse_time
from . import jobs
from . import theme
from .datepicker import DateBox
from .theme import px
from .tooltip import attach

MODEL_CHOICES = (
    ("auto", "Auto", "follow the design"),
    ("basic", "Basic", "one wind at every height"),
    ("multilayer", "Multilayer", "wind levels at several heights, as in OpenRocket"),
    ("advanced", "Advanced", "forecast, balloon or file: wind and air over height"),
)
SOURCE_HELP = {
    "forecast": "Open-Meteo: the Met Office UKV up to 2 days ahead, its global model up to 7, "
                "then NOAA GFS.",
    "ensemble": "Many forecasts at once; each run of the simulation flies one of them.",
    "past": "What was forecast for a time in the past, back to 23 March 2021.",
    "sounding": "A University of Wyoming balloon ascent at 00 or 12 UTC.",
    "custom": "A CSV file with altitude_m (above sea level) and any of temperature_c, "
              "pressure_hpa, wind_speed_ms with wind_from_deg.",
    "saved": "The weather.json that an earlier run left in its results folder.",
    "standard": "The standard atmosphere with no wind. There is nothing to set.",
}
FILE_LABELS = {"custom": "CSV file", "saved": "weather.json", "sounding": "Or a file or web address"}
FILE_TYPES = {"custom": ("CSV files", "*.csv"), "saved": ("Saved weather", "*.json"),
              "sounding": ("Saved sounding pages", "*.txt *.htm *.html")}
ONLINE_NOTE = ("This is downloaded when the simulation runs; the site and time asked for are sent "
               "to the weather service.")
REFERENCES = {"": "automatic", "msl": "above sea level", "agl": "above the ground"}
DESIGN_SITE = "The design's site"
TYPED_SITE = "As typed below"
NEAREST = "Nearest to the launch site"
LEVEL_HEADINGS = ("Altitude (m)", "Speed (m/s)", "From (deg)", "Turbulence (m/s)")


class WeatherDialog(tk.Toplevel):
    def __init__(self, tab):
        super().__init__(tab)
        self.tab = tab
        self.title("Weather")
        self.transient(tab.winfo_toplevel())
        self.resizable(False, False)
        values = tab.values()
        self.conditions = tab.conditions()
        self.loaded = tab.app.design.vehicle is not None
        values["weather_source"] = jobs.effective_source(values)
        if values["weather_model"] == "auto":
            values["weather_model"] = ""
        self.vars = {key: tk.StringVar(value=values[key])
                     for key in ("weather",) + jobs.WEATHER_KEYS if key != "wind_levels"}
        self.redownload = tk.BooleanVar(value=values["weather_refresh"])
        self.left = set()       # boxes the user has finished with: their mistakes are shown
        self.level_cells = []   # four StringVars for each wind level
        self.level_entries = []
        self.notes = {}
        self.entries = {}

        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Frame(body, width=px(self, 560), height=0).pack()  # keeps the width steady

        choices = ttk.LabelFrame(body, text="Weather model", padding=8)
        choices.pack(fill="x")
        for row, (value, name, meaning) in enumerate(MODEL_CHOICES):
            ttk.Radiobutton(choices, text=name, value=value, variable=self.vars["weather"]).grid(
                row=row, column=0, sticky="w")
            ttk.Label(choices, text=meaning, style="Muted.TLabel").grid(row=row, column=1, sticky="w",
                                                                    padx=(12, 0))

        holder = ttk.Frame(body)
        holder.pack(fill="x", pady=(10, 0))
        self.panels = {"auto": self._plain(holder, "Auto"), "basic": self._plain(holder, "Basic"),
                       "multilayer": self._multilayer(holder, values["wind_levels"]),
                       "advanced": self._advanced(holder, values["launch_date"])}

        self.summary = ttk.Label(body, wraplength=px(self, 550), justify="left")
        self.summary.pack(fill="x", pady=(10, 0))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(buttons, text="OK", command=self.accept).pack(side="right", padx=6)
        ttk.Button(buttons, text="Help", command=lambda: tab.app.show_help("weather")).pack(
            side="right")
        self.problem_line = ttk.Label(buttons, style="Error.TLabel")
        self.problem_line.pack(side="left")
        self.bind("<Escape>", lambda e: self.destroy())
        theme.dress(self)

        for variable in self.vars.values():
            variable.trace_add("write", lambda *a: self.update_view())
        self.update_view()

    # --- building blocks -----------------------------------------------------

    def _note(self, parent, key, row, column=1, columnspan=3):
        """A line under a box for a hint, a warning or a mistake."""
        label = ttk.Label(parent, justify="left", wraplength=px(self, 380))
        label.grid(row=row, column=column, columnspan=columnspan, sticky="w", padx=(8, 0))
        label.grid_remove()
        self.notes[key] = label

    def say(self, key, hint="", warning="", error=""):
        label = self.notes[key]
        text = error or warning or hint
        label.configure(text=text, style="Error.TLabel" if error
                        else "Warning.TLabel" if warning else "Muted.TLabel")
        if text:
            label.grid()
        else:
            label.grid_remove()

    def _entry(self, parent, key, width=12, variable=None):
        entry = ttk.Entry(parent, textvariable=variable or self.vars[key], width=width)
        entry.bind("<FocusOut>", lambda e: self.leave(key))
        self.entries[key] = entry
        attach(helptext.SETTINGS.get(key, ""), entry)
        return entry

    def _choice(self, parent, key, names, width):
        """A list showing names, kept in step with a setting that holds the short value."""
        box = ttk.Combobox(parent, state="readonly", width=width, values=list(names.values()))

        def show(*_):
            current = names if key != "weather_model" else self.model_names()
            box.configure(values=list(current.values()))
            box.set(current.get(self.vars[key].get(), self.vars[key].get()))

        def pick(_):
            current = names if key != "weather_model" else self.model_names()
            self.vars[key].set(next(k for k, v in current.items() if v == box.get()))

        box.bind("<<ComboboxSelected>>", pick)
        attach(helptext.SETTINGS.get(key, ""), box)
        self.vars[key].trace_add("write", show)
        box.show = show
        show()
        return box

    def model_names(self):
        return jobs.MODEL_NAMES.get(self.vars["weather_source"].get(), jobs.MODEL_NAMES["forecast"])

    def leave(self, key):
        self.left.add(key)
        if key == "launch_date" and not self.date.get().strip():
            self.hour.set("")
        self.update_view()

    # --- the panels ----------------------------------------------------------

    def _plain(self, holder, name):
        frame = ttk.LabelFrame(holder, text=name, padding=8)
        label = ttk.Label(frame, wraplength=px(self, 530), justify="left")
        label.pack(fill="x")
        frame.text = label
        return frame

    def _multilayer(self, holder, levels):
        frame = ttk.LabelFrame(holder, text="Wind levels", padding=8)
        table = ttk.Frame(frame)
        table.grid(row=0, column=0, columnspan=4, sticky="w")
        headings = ttk.Frame(table)
        headings.grid(row=0, column=0, sticky="w")
        for column, text in enumerate(LEVEL_HEADINGS):
            headings.columnconfigure(column, minsize=px(self, 116))
            ttk.Label(headings, text=text).grid(row=0, column=column, sticky="w")
        self.canvas = tk.Canvas(table, highlightthickness=0, height=px(self, 150),
                                width=px(self, 500))
        theme.paint(self.canvas, background="bg")
        self.canvas.grid(row=1, column=0, sticky="w")
        bar = ttk.Scrollbar(table, orient="vertical", command=self.canvas.yview)
        bar.grid(row=1, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=bar.set, yscrollincrement=px(self, 13))
        self.grid_frame = ttk.Frame(self.canvas)
        for column in range(len(LEVEL_HEADINGS)):
            self.grid_frame.columnconfigure(column, minsize=px(self, 116))
        self.canvas.create_window(0, 0, anchor="nw", window=self.grid_frame)
        self.grid_frame.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=(0, 0, e.width, max(e.height, self.canvas.winfo_height()))))
        self.canvas.bind("<MouseWheel>", self.scroll_levels)
        self._note(frame, "levels", 1, column=0, columnspan=4)
        self.notes["levels"].configure(wraplength=px(self, 530))
        self.notes["levels"].grid_configure(padx=0)

        buttons = ttk.Frame(frame)
        buttons.grid(row=2, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Button(buttons, text="Add row", command=self.add_level).pack(side="left")
        self.copy_button = ttk.Button(buttons, text="Copy from design", command=self.copy_design)
        self.copy_button.pack(side="left", padx=6)
        if not self.conditions.get("wind_levels"):
            self.copy_button.state(["disabled"])
        ttk.Button(buttons, text="Load CSV…", command=self.load_levels).pack(side="left")
        ttk.Button(buttons, text="Clear", command=lambda: self.set_levels("")).pack(side="left",
                                                                                    padx=6)

        ttk.Label(frame, text="Level altitudes are").grid(row=3, column=0, sticky="w", pady=(8, 0))
        self._choice(frame, "altitude_ref", REFERENCES, 18).grid(row=3, column=1, sticky="w",
                                                                 padx=(8, 0), pady=(8, 0))
        self._note(frame, "altitude_ref", 4)
        for row, (key, label) in zip((5, 7), (("launch_temp", "Launch temperature (°C)"),
                                              ("launch_pressure", "Launch pressure (hPa)"))):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=(4, 0))
            self._entry(frame, key).grid(row=row, column=1, sticky="w", padx=(8, 0), pady=(4, 0))
            self._note(frame, key, row + 1)
        self.set_levels(levels)
        return frame

    def _advanced(self, holder, launch_date):
        frame = ttk.LabelFrame(holder, text="Weather over height", padding=8)
        frame.columnconfigure(1, weight=1)
        self.rows = {}  # name -> the widgets shown or hidden together

        def row(name, number, text, widget, note=None):
            label = ttk.Label(frame, text=text)
            label.grid(row=number, column=0, sticky="w", pady=2)
            widget.grid(row=number, column=1, sticky="w", padx=(8, 0), pady=2)
            self.rows[name] = [label, widget]
            if note:
                self._note(frame, note, number + 1)

        row("source", 0, "Source", self._choice(frame, "weather_source", jobs.SOURCE_NAMES, 34),
            "weather_source")
        self.notes["weather_source"].grid_configure(pady=(0, 4))

        date, hour = jobs.split_date(launch_date)
        self.date, self.hour = tk.StringVar(value=date), tk.StringVar(value=hour)
        when = ttk.Frame(frame)
        self.date_box = DateBox(when, self.date, limits=lambda: jobs.date_limits(self.values()),
                                today=lambda: jobs.utc_now().date())
        self.date_box.bind("<FocusOut>", lambda e: self.leave("launch_date"), add="+")
        self.entries["launch_date"] = self.date_box
        attach(helptext.SETTINGS["launch_date"], self.date_box)
        self.date_box.pack(side="left")
        ttk.Label(when, text="hour").pack(side="left", padx=(8, 4))
        self.hour_box = ttk.Spinbox(when, textvariable=self.hour, from_=0, to=23, format="%02.0f",
                                    wrap=True, width=4)
        self.hour_box.bind("<FocusOut>", lambda e: self.leave("launch_date"))
        attach(helptext.SETTINGS["launch_date"], self.hour_box)
        self.hour_box.pack(side="left")
        self.now_button = ttk.Button(when, text="Now", width=6, command=self.use_now)
        self.now_button.pack(side="left", padx=(8, 0))
        row("date", 2, "Date and time (UTC)", when, "launch_date")
        self.date.trace_add("write", lambda *a: self.date_changed())
        self.hour.trace_add("write", lambda *a: self.hour_changed())

        self.site = ttk.Combobox(frame, state="readonly", width=38,
                                 values=[DESIGN_SITE] + [v[0] for v in SITES.values()]
                                 + [TYPED_SITE])
        self.site.bind("<<ComboboxSelected>>", lambda e: self.pick_site())
        attach("Pick a UK club field, the design's own site, or type a latitude and longitude "
               "below.", self.site)
        row("site", 4, "Launch site", self.site, "site")
        row("lat", 6, "Latitude", self._entry(frame, "lat"), "lat")
        row("lon", 8, "Longitude (east +)", self._entry(frame, "lon"), "lon")

        row("model", 10, "Forecast model",
            self._choice(frame, "weather_model", jobs.MODEL_NAMES["forecast"], 40),
            "weather_model")
        self.model_box = self.rows["model"][1]

        stations = {"": NEAREST}
        stations.update({n: f"{v[0]} ({n})" for n, v in STATIONS.items()})
        row("station", 12, "Balloon station", self._choice(frame, "station", stations, 38),
            "station")

        files = ttk.Frame(frame)
        self._entry(files, "weather_file", 38).pack(side="left")
        ttk.Button(files, text="Browse…", command=self.browse).pack(side="left", padx=(6, 0))
        row("file", 14, "File", files, "weather_file")

        self.refresh_box = ttk.Checkbutton(
            frame, text="Download again, even if this weather is already saved",
            variable=self.redownload)
        self.refresh_box.grid(row=16, column=0, columnspan=3, sticky="w", pady=(4, 0))
        attach(helptext.SETTINGS["weather_refresh"], self.refresh_box)
        self.online = ttk.Label(frame, text=ONLINE_NOTE, style="Muted.TLabel",
                                wraplength=px(self, 530), justify="left")
        self.online.grid(row=17, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.rows["refresh"] = [self.refresh_box, self.online]
        return frame

    # --- wind levels ---------------------------------------------------------

    def set_levels(self, text):
        rows = jobs.split_levels(text) or [[""] * 4]
        self.level_cells = [[self.cell(value) for value in row] for row in rows]
        self.left = {k for k in self.left if not isinstance(k, tuple)}
        self.draw_levels()

    def cell(self, value=""):
        variable = tk.StringVar(master=self, value=value)
        variable.trace_add("write", lambda *a: self.update_view())
        return variable

    def draw_levels(self):
        for child in self.grid_frame.winfo_children():
            child.destroy()
        self.level_entries = []
        for number, row in enumerate(self.level_cells):
            entries = []
            for column, variable in enumerate(row):
                entry = ttk.Entry(self.grid_frame, textvariable=variable, width=11)
                entry.grid(row=number, column=column, sticky="w", pady=1)
                entry.bind("<FocusIn>", lambda e, n=number: self.enter_level(n))
                entry.bind("<FocusOut>", lambda e, n=number, c=column: self.leave((n, c)))
                entry.bind("<MouseWheel>", self.scroll_levels)
                entries.append(entry)
            remove = ttk.Button(self.grid_frame, text="✕", width=3,
                                command=lambda n=number: self.remove_level(n))
            remove.grid(row=number, column=len(row), padx=(2, 0))
            remove.bind("<MouseWheel>", self.scroll_levels)
            self.level_entries.append(entries)
        if "levels" in self.notes and hasattr(self, "summary"):
            self.update_view()

    def scroll_levels(self, event):
        if self.grid_frame.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(-event.delta // 60, "units")

    def enter_level(self, number):
        """Moving to another row means the earlier ones are finished; keep this one in view."""
        for other in range(len(self.level_cells)):
            if other != number and ("in", other) in self.left:
                self.left.add(("row", other))
        self.left.add(("in", number))
        self.update_view()
        entry = self.level_entries[number][0]
        total, shown = self.grid_frame.winfo_height(), self.canvas.winfo_height()
        top = self.canvas.canvasy(0)
        if total > shown and entry.winfo_height() > 1:
            if entry.winfo_y() < top:
                self.canvas.yview_moveto(entry.winfo_y() / total)
            elif entry.winfo_y() + entry.winfo_height() > top + shown:
                self.canvas.yview_moveto((entry.winfo_y() + entry.winfo_height() - shown) / total)

    def add_level(self):
        self.level_cells.append([self.cell() for _ in LEVEL_HEADINGS])
        self.draw_levels()
        self.update_idletasks()
        self.canvas.yview_moveto(1.0)
        self.level_entries[-1][0].focus_set()

    def remove_level(self, number):
        del self.level_cells[number]
        if not self.level_cells:
            self.level_cells.append([self.cell() for _ in LEVEL_HEADINGS])
        self.left = {k for k in self.left if not isinstance(k, tuple)}
        self.draw_levels()

    def level_rows(self):
        return [[variable.get() for variable in row] for row in self.level_cells]

    def level_text(self):
        return jobs.join_levels(self.level_rows())

    def copy_design(self):
        saved = self.conditions.get("wind_levels")
        if not saved:
            return
        self.set_levels("\n".join(",".join(f"{v:g}" for v in level) for level in saved))
        self.vars["altitude_ref"].set(self.conditions.get("altitude_ref", "msl"))
        if "temperature" in self.conditions:
            self.vars["launch_temp"].set(f"{self.conditions['temperature'] - 273.15:.2f}")
        if "pressure" in self.conditions:
            self.vars["launch_pressure"].set(f"{self.conditions['pressure'] / 100:.2f}")

    def load_levels(self):
        path = filedialog.askopenfilename(parent=self, title="Wind levels",
                                          filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        try:
            levels = parse_levels([path])
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not read the levels", str(exc), parent=self)
            return
        self.set_levels("\n".join(",".join(f"{v:g}" for v in level) for level in levels))

    # --- date, site and file -------------------------------------------------

    def date_changed(self):
        self.vars["launch_date"].set(jobs.join_date(self.date.get(), self.hour.get()))

    def hour_changed(self):
        if self.hour.get().strip() and not self.date.get().strip():
            self.date.set(f"{jobs.utc_now():%Y-%m-%d}")  # an hour means nothing without a day
        else:
            self.date_changed()

    def use_now(self):
        self.hour.set("")
        self.date.set("")

    def pick_site(self):
        chosen = next((v for v in SITES.values() if v[0] == self.site.get()), None)
        if chosen:
            self.vars["lat"].set(f"{chosen[1]:g}")
            self.vars["lon"].set(f"{chosen[2]:g}")
        elif self.site.get() == DESIGN_SITE:
            self.vars["lat"].set("")
            self.vars["lon"].set("")
        else:
            self.entries["lat"].focus_set()

    def browse(self):
        source = self.vars["weather_source"].get()
        folder = jobs.RESULTS if source == "saved" and os.path.isdir(jobs.RESULTS) else jobs.ROOT
        path = filedialog.askopenfilename(
            parent=self, title="Weather file", initialdir=folder,
            filetypes=[FILE_TYPES.get(source, ("All files", "*.*")), ("All files", "*.*")])
        if path:
            self.vars["weather_file"].set(os.path.normpath(path))

    # --- keeping the window up to date ---------------------------------------

    def values(self):
        form = {key: variable.get() for key, variable in self.vars.items()}
        form["wind_levels"] = self.level_text()
        form["weather_refresh"] = self.redownload.get()
        return form

    def shown_rows(self, form):
        """The rows of the advanced panel that the chosen source has a use for."""
        source = form["weather_source"]
        shown = {"source"}
        if source in jobs.MODEL_NAMES:  # forecast, ensemble, past
            shown |= {"date", "site", "lat", "lon", "model", "refresh"}
        elif source == "sounding":
            shown |= {"date", "station", "file", "refresh"}
            if not form["station"] and not form["weather_file"].strip():
                shown |= {"site", "lat", "lon"}  # needed to find the nearest station
        elif source in ("custom", "saved"):
            shown.add("file")
        return shown

    def problems(self, form):
        """{box: mistake} for everything the chosen model would send."""
        found = {}
        if form["weather"] == "multilayer":
            for number, row in enumerate(self.level_rows()):
                problem = jobs.level_row_problem(row)
                if problem:
                    found[("row", number)] = problem
            keys = ("launch_temp", "launch_pressure")
        elif form["weather"] == "advanced":
            keys = tuple(k for k in ("launch_date", "lat", "lon") if k in jobs.source_settings(form))
        else:
            keys = ()
        for key in keys:
            problem = jobs.field_problem(key, form)
            if problem:
                found[key] = problem
        return found

    def update_view(self):
        if not hasattr(self, "summary"):
            return  # still being built
        source = self.vars["weather_source"].get()
        if source in jobs.MODEL_NAMES and self.vars["weather_model"].get() not in self.model_names():
            self.vars["weather_model"].set("")  # not offered by this source; this calls back here
            return
        form = self.values()
        model = form["weather"]
        for name, panel in self.panels.items():
            if name == model:
                panel.pack(fill="x")
            else:
                panel.pack_forget()
        found = self.problems(form)
        if model in ("auto", "basic"):
            self.panels[model].text.configure(text=self.plain_text(model))
        elif model == "multilayer":
            self.update_levels(form, found)
        else:
            self.update_advanced(form, found)
        full = dict(self.tab.values(), **form)
        self.summary.configure(
            text="The next run will fly: " + jobs.weather_summary(full, self.conditions, True))
        if not found:
            self.problem_line.configure(text="")

    def plain_text(self, model):
        wind = "Set its speed and direction in the Wind boxes on the Simulate tab."
        if model == "basic":
            return f"One wind at every height. {wind} There is nothing to set here."
        if not self.loaded:
            return ("No design is loaded. Auto flies the design's multi-level wind if it saves "
                    "one, and otherwise basic weather.")
        if self.conditions.get("wind_model") != "multilevel":
            return f"This design saves no multi-level wind, so Auto flies basic weather. {wind}"
        count = len(self.conditions.get("wind_levels", ()))
        if str(self.tab.values().get("wind", "")).strip():
            return (f"This design saves {count} wind levels, but a mean speed is typed on the "
                    "Simulate tab, so Auto flies basic weather.")
        return f"This design saves a multi-level wind, so Auto flies its {count} wind levels."

    def update_levels(self, form, found):
        shown = ""
        for number, entries in enumerate(self.level_entries):
            row = self.level_rows()[number]
            problem = found.get(("row", number), "")
            for column, entry in enumerate(entries):
                # a wrong value shows once its box is left, a missing one once the row is
                typed = (number, column) in self.left and row[column].strip()
                visible = problem and (("row", number) in self.left
                                       or typed and not problem.startswith("needs"))
                entry.configure(style="Error.TEntry" if visible else "TEntry")
                if visible and not shown:
                    shown = f"Row {number + 1}: {problem}"
        saved = len(self.conditions.get("wind_levels", ()))
        typed = len(jobs.level_lines(form["wind_levels"]))
        hint = warning = ""
        if typed:
            hint = f"{typed} level{'' if typed == 1 else 's'} typed. Turbulence may be left empty."
        elif saved:
            hint = f"Empty: the design's {saved} level{'' if saved == 1 else 's'} will be flown."
        else:
            warning = "The design holds no wind levels: type at least one, or load a CSV file."
        self.say("levels", hint, warning, shown)
        design_ref = REFERENCES[self.conditions.get("altitude_ref", "msl")]
        automatic = ""
        if not form["altitude_ref"]:
            automatic = ("typed levels count as above sea level" if typed else
                         f"the design's levels are {design_ref}" if saved else "")
        self.say("altitude_ref", automatic)
        for key, unit, convert in (("launch_temp", "°C", lambda v: v - 273.15),
                                   ("launch_pressure", "hPa", lambda v: v / 100)):
            saved_key = "temperature" if key == "launch_temp" else "pressure"
            if saved_key in self.conditions:
                hint = f"empty = the design's {convert(self.conditions[saved_key]):.4g} {unit}"
            else:
                hint = "empty = the standard atmosphere's"
            self.say(key, "" if form[key].strip() else hint,
                     error=found.get(key, "") if key in self.left else "")

    def update_advanced(self, form, found):
        source = form["weather_source"]
        shown = self.shown_rows(form)
        for name, widgets in self.rows.items():
            for widget in widgets:
                if name in shown:
                    widget.grid()
                else:
                    widget.grid_remove()
        for name, note in (("date", "launch_date"), ("site", "site"), ("lat", "lat"),
                           ("lon", "lon"), ("model", "weather_model"), ("station", "station"),
                           ("file", "weather_file")):
            if name not in shown:
                self.say(note)
        self.say("weather_source", SOURCE_HELP.get(source, ""))
        if "model" in shown:
            self.model_box.show()  # the list depends on the source
            self.say("weather_model", *jobs.model_note(form))
        file = form["weather_file"].strip()
        web = file.lower().startswith(("http://", "https://"))
        from_file = source == "sounding" and bool(file)
        if "date" in shown:
            self.update_date(form, found, from_file)
        if "site" in shown:
            self.update_site(form, found)
        if "station" in shown:
            self.update_station(form, from_file)
        if "file" in shown:
            self.rows["file"][0].configure(text=FILE_LABELS[source])
            hint = warning = ""
            if not file:
                if source == "sounding":
                    hint = "empty = download the balloon for the date and station above"
                else:
                    warning = "choose a file"
            elif web and source != "sounding":
                warning = "this source needs a file on this computer"
            elif not web and not os.path.isfile(os.path.join(jobs.ROOT, file)):
                warning = "there is no file with that name"
            elif from_file:
                hint = "the date and station are not used while this is filled in"
            self.say("weather_file", hint, warning)
        if "refresh" in shown:
            if from_file and not web:  # a saved page: nothing is downloaded
                self.refresh_box.grid_remove()
                self.online.grid_remove()

    def update_date(self, form, found, from_file):
        for widget in (self.date_box, self.hour_box):
            widget.state(["disabled" if from_file else "!disabled"])
        past = form["weather_source"] == "past"
        self.now_button.state(["disabled" if from_file or past else "!disabled"])
        if from_file:
            self.say("launch_date")
            return
        text = form["launch_date"]
        error = found.get("launch_date", "") if "launch_date" in self.left else ""
        hint = ""
        if not text:
            latest = form["weather_source"] == "sounding"
            hint = "empty = the latest balloon" if latest else "empty = now, when the run starts"
        elif "launch_date" not in found:
            when = parse_time(text)
            local, zone = jobs.uk_time(when)
            hint = f"{when:%a %d %b, %H}:00 UTC is {local:%H}:00 UK time ({zone})"
        self.say("launch_date", hint, jobs.date_warning(form), error)

    def update_site(self, form, found):
        latitude, longitude = form["lat"].strip(), form["lon"].strip()
        typed = bool(latitude or longitude)
        self.site.set(jobs.club_site(latitude, longitude)
                      or (TYPED_SITE if typed else DESIGN_SITE))
        design, why = jobs.design_site(self.conditions, self.loaded)
        hint = warning = ""
        if jobs.club_site(latitude, longitude):
            hint = "the point may be a postcode or village near the field, not the field itself"
        elif not typed:
            if design:
                hint = f"the design's site: {design[0]:.4f}, {design[1]:.4f}"
            else:
                warning = f"{why[0].upper()}{why[1:]}. Pick a club site or type your own."
        self.say("site", hint, warning)
        for index, key in enumerate(("lat", "lon")):
            hint = ""
            if not form[key].strip() and design and not typed:
                hint = f"empty = the design's {design[index]:.4f}"
            self.say(key, hint, error=found.get(key, "") if key in self.left else "")

    def update_station(self, form, from_file):
        box = self.rows["station"][1]
        box.state(["disabled" if from_file else "!disabled"])
        hint = ""
        if not form["station"] and not from_file:
            site = jobs.design_site(self.conditions)[0]
            if form["lat"].strip() or form["lon"].strip():
                try:
                    site = float(form["lat"]), float(form["lon"])
                except ValueError:
                    site = None
            if site:
                hint = f"nearest: {STATIONS[nearest_station(*site)][0]}"
        self.say("station", hint)

    # --- closing -------------------------------------------------------------

    def accept(self):
        form = self.values()
        found = self.problems(form)
        if found:
            self.left.update(found)
            self.update_view()
            self.problem_line.configure(text="Correct what is marked in red first.")
            first = next(iter(found))
            if isinstance(first, tuple):
                self.level_entries[first[1]][0].focus_set()
            else:
                self.entries[first].focus_set()
            return
        try:
            jobs.parse_options(jobs.weather_arguments(form))
        except ValueError as exc:
            messagebox.showerror("Check the weather", str(exc), parent=self)
            return
        for key, value in form.items():
            self.tab.vars[key].set(value)
        self.destroy()
