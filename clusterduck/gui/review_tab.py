"""Review: a flight computer's log, its events, and how they compare with the simulation.

Open a log (or drop it here); its events are found and drawn along a line, with the logged
height under it. Events the computer logged are taken as they are; the rest are found from the
data, each with how sure that is. Any of them can be dragged to when it really happened, given
another kind or deleted, and ones that were missed can be added. When a simulated flight is
given (set_simulated), its events are drawn under the logged ones and matched with them.
"""

from __future__ import annotations

import os
import queue
import shutil
import tempfile
import tkinter as tk
from dataclasses import replace
from tkinter import filedialog, messagebox, ttk

import numpy as np

from .. import flightlog, helptext, review, reviewsearch
from ..flightlog import LogError, NeedsMapping, animate, computers
from ..flightlog.eventset import EventSet
from ..flightlog.generic import Mapping
from ..flightlog.events import KINDS
from . import jobs, review_source, reviewfile, saved, theme
from .dropfiles import accept_drops
from .review_charts import CHARTS, CompareChart
from .review_mapping import MappingDialog
from .review_timeline import ReviewTimeline, TraceView
from .tasks import Cancelled, Task
from .theme import M, S, XS, px
from .tooltip import attach
from .widgets import Table

FILE_TYPES = (("Flight logs", "*.csv *.txt *.tsv *.log *.dat *.pf2 *.pfa *.fbb"),
              ("All files", "*.*"))
COLUMNS = ("Event", "Time (s)", "Height (m)", "Found by", "Sim (s)")
WIDTHS = (150, 62, 72, 112, 62)
DROP_HINT = ("Open the log a flight computer wrote (a CSV from its own software), or drag it "
             "here.")
FOUND_BY = {"computer": "the computer", "found": "the data", "hand": "you"}
SOURCES = ("Nothing", "The design in Set up", "A saved simulation…", "A finished report…",
           "The OhDuck search")
SEARCH = SOURCES.index("The OhDuck search")
NO_SEARCH = ("There is no search set up in OhDuck: go to Recover: OhDuck! and use your design "
             "or open a search pack.")
RANK_HINT = ("Which of the ways the search knows of going wrong would give what this log shows? "
             "Set up a search in Recover: OhDuck!, open the log, and press the button.")
FLY_TEXT, RANK_TEXT = "Fly again", "Which failure fits?"
SIMULATION_TYPES = (("Saved simulations", "*.cdsim"), ("All files", "*.*"))
REPORT_TYPES = (("Reports", "report.html *.html"), ("All files", "*.*"))
REVIEW_TYPES = (("Reviews", f"*{reviewfile.EXT}"), ("All files", "*.*"))
MEASURES = ("Measure", "Log", "Sim", "Diff", "%", "Pctl")
MEASURE_WIDTHS = (190, 60, 60, 60, 48, 40)
GYROS = (("auto", "Gyros: find the nose"), ("+x", "Gyros: nose is +X"),
         ("-x", "Gyros: nose is -X"), ("+y", "Gyros: nose is +Y"), ("-y", "Gyros: nose is -Y"),
         ("+z", "Gyros: nose is +Z"), ("-z", "Gyros: nose is -Z"),
         ("ignore", "Don't use the gyros"))
GYRO_CHANNELS = ("gyro_x", "gyro_y", "gyro_z")
SUGGEST = ("What the differences suggest (estimates only: nothing is changed in your design)")


class ReviewTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=px(master, S))
        self.app = app
        self.logs, self.log, self.events = [], None, None
        self.path = ""
        self.sim, self.sim_title, self.sim_curve = [], "", None
        self.pairing = None
        self.selected = self.selected_sim = None
        self.flight = None        # the review.SimFlight compared with
        self.task = None          # a simulation being flown, or failures being ranked
        self.ranking = None       # reviewsearch.Ranking of the log
        self._task_done = self._task_button = None
        self._search_key = self._rank_key = None      # the search as it was when flown
        self._pending_key = None
        self._rank_columns = None
        self.logged_series = None
        self.compare_rows, self.estimates = [], []
        self._source_index = 0
        self._scratch = None
        self._polling = None
        self._columns = None
        self.source_path = ""
        self._source_title = None      # what to call a simulation that came out of a review
        self._keys = []            # the event of each row of the table
        self._kinds = [k for k, _ in KINDS]
        self._build()
        self._show_empty()
        self.drops = accept_drops(self.timeline, self.drop)
        self.bind("<Destroy>", self._destroyed, add="+")

    # --- the window ---------------------------------------------------------------

    def _build(self):
        bar = ttk.Frame(self)
        bar.pack(side="top", fill="x")
        self.open_button = ttk.Button(bar, text="Open flight log…", style="Accent.TButton",
                                      command=self.open_log)
        self.open_button.pack(side="left")
        attach(helptext.SETTINGS["review_open"],
               self.open_button)
        self.title = ttk.Label(bar, text="", style="Heading.TLabel")
        self.title.pack(side="left", padx=(px(self, M), 0))
        self.flights = ttk.Combobox(bar, state="readonly", width=34)
        self.flights.bind("<<ComboboxSelected>>", self._flight_picked)
        attach(helptext.SETTINGS["review_flights"], self.flights)
        self.read_as_box = ttk.Frame(bar)       # shown once a log is open
        ttk.Label(self.read_as_box, text="Read as").pack(side="left")
        self._computers = [c.key for c in computers.COMPUTERS] + [computers.OTHER]
        self.read_as = ttk.Combobox(self.read_as_box, state="readonly", width=40,
                                    height=len(self._computers),
                                    values=[computers.name_of(k) for k in self._computers])
        self.read_as.pack(side="left", padx=(px(self, XS), 0))
        self.read_as.bind("<<ComboboxSelected>>", self._computer_picked)
        attach(helptext.SETTINGS["review_computer"], self.read_as)

        self._build_source_bar()
        self.pages = ttk.Notebook(self)
        self.pages.pack(side="top", fill="both", expand=True, pady=(px(self, S), 0))
        body = ttk.Frame(self.pages, padding=px(self, XS))
        self.pages.add(body, text="  Events  ")
        compare = ttk.Frame(self.pages, padding=px(self, XS))
        self.pages.add(compare, text="  Compare  ")
        self._build_compare(compare)
        fits = ttk.Frame(self.pages, padding=px(self, XS))
        self.pages.add(fits, text="  Which failure?  ")
        self._build_ranking(fits)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2, minsize=px(self, 340))
        body.rowconfigure(0, weight=1)
        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nsew")
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        self.timeline = ReviewTimeline(left, self._picked, self._moved, self._added_at,
                                       self._sim_picked)
        self.timeline.grid(row=0, column=0, sticky="ew")
        self.trace = TraceView(left, self._trace_time)
        self.trace.grid(row=1, column=0, sticky="nsew", pady=(px(self, S), 0))
        attach(helptext.SETTINGS["review_trace"], self.trace)

        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew", padx=(px(self, M), 0))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        self.about = tk.Text(right, height=7, width=36, wrap="word", relief="flat",
                             highlightthickness=1, padx=px(self, 6), pady=px(self, 4),
                             cursor="arrow", font="TkDefaultFont")
        theme.paint(self.about, background="surface", foreground="text",
                    highlightbackground="border", highlightcolor="border")
        self.about.tag_configure("muted", foreground=theme.color(self, "muted"))
        self.about.grid(row=0, column=0, sticky="ew")
        self.table = Table(right, COLUMNS, WIDTHS, height=8)
        self.table.grid(row=1, column=0, sticky="nsew", pady=(px(self, S), 0))
        self.table.tree.bind("<<TreeviewSelect>>", self._row_picked)
        self._controls(right).grid(row=2, column=0, sticky="ew", pady=(px(self, S), 0))

    def _controls(self, master):
        box = ttk.Frame(master)
        box.columnconfigure(1, weight=1)
        row = ttk.Frame(box)
        row.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.kind = ttk.Combobox(row, state="readonly", width=22, values=[n for _, n in KINDS])
        self.kind.current(self._kinds.index("deploy"))
        self.kind.pack(side="left")
        self.when = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.when, width=8)
        entry.pack(side="left", padx=(px(self, XS), 0))
        ttk.Label(row, text="s", style="Muted.TLabel").pack(side="left", padx=(px(self, 2), 0))
        self.add_button = ttk.Button(row, text="Add event", command=self.add)
        self.add_button.pack(side="left", padx=(px(self, S), 0))
        self.retype_button = ttk.Button(row, text="Set kind", command=self.retype)
        self.retype_button.pack(side="left", padx=(px(self, XS), 0))
        attach(helptext.SETTINGS["review_add"], self.kind, entry, self.add_button,
               self.retype_button)
        row = ttk.Frame(box)
        row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(px(self, XS), 0))
        self.delete_button = ttk.Button(row, text="Delete", command=self.delete)
        self.delete_button.pack(side="left")
        self.undo_button = ttk.Button(row, text="Undo edits", command=self.undo)
        self.undo_button.pack(side="left", padx=(px(self, XS), 0))
        self.again_button = ttk.Button(row, text="Find events again", command=self.find_again)
        self.again_button.pack(side="left", padx=(px(self, XS), 0))
        attach(helptext.SETTINGS["review_delete"],
               self.delete_button)
        attach(helptext.SETTINGS["review_undo"],
               self.undo_button)
        attach(helptext.SETTINGS["review_again"],
               self.again_button)
        row = ttk.Frame(box)
        row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(px(self, XS), 0))
        ttk.Label(row, text="Liftoff taken as").pack(side="left")
        self.offset = tk.StringVar(value="0.00")
        spin = ttk.Spinbox(row, from_=-10, to=10, increment=0.05, width=6,
                           textvariable=self.offset, command=self._offset_changed)
        spin.pack(side="left", padx=(px(self, XS), 0))
        spin.bind("<Return>", lambda e: self._offset_changed())
        spin.bind("<FocusOut>", lambda e: self._offset_changed())
        ttk.Label(row, text="s later").pack(side="left", padx=(px(self, XS), 0))
        attach(helptext.SETTINGS["review_offset"], spin)
        self.pair_button = ttk.Button(row, text="Pair", command=self.pair)
        self.pair_button.pack(side="left", padx=(px(self, M), 0))
        self.unpair_button = ttk.Button(row, text="Unpair", command=self.unpair)
        self.unpair_button.pack(side="left", padx=(px(self, XS), 0))
        attach(helptext.SETTINGS["review_pair"], self.pair_button)
        attach(helptext.SETTINGS["review_unpair"], self.unpair_button)
        return box

    def _build_source_bar(self):
        bar = ttk.Frame(self)
        bar.pack(side="top", fill="x", pady=(px(self, S), 0))
        ttk.Label(bar, text="Compare with").pack(side="left")
        self.source = ttk.Combobox(bar, state="readonly", width=21, values=SOURCES)
        self.source.current(0)
        self.source.pack(side="left", padx=(px(self, XS), 0))
        self.source.bind("<<ComboboxSelected>>", self._source_picked)
        attach(helptext.SETTINGS["review_source"], self.source)
        ttk.Label(bar, text="Weather").pack(side="left", padx=(px(self, M), 0))
        self.weather = ttk.Combobox(bar, state="readonly", width=16,
                                    values=review_source.WEATHER)
        self.weather.current(0)
        self.weather.pack(side="left", padx=(px(self, XS), 0))
        ttk.Label(bar, text="Launched (UTC)").pack(side="left", padx=(px(self, M), 0))
        self.launch = tk.StringVar()
        self.launch_entry = ttk.Entry(bar, textvariable=self.launch, width=16)
        self.launch_entry.pack(side="left", padx=(px(self, XS), 0))
        self.fly_button = ttk.Button(bar, text=FLY_TEXT, command=self.fly)
        self.fly_button.pack(side="left", padx=(px(self, M), 0))
        self.replay_button = ttk.Button(bar, text="3D replay", command=self.replay_3d)
        self.replay_button.pack(side="left", padx=(px(self, XS), 0))
        attach(helptext.SETTINGS["review_replay"],
               self.replay_button)
        self.gyros = ttk.Combobox(bar, state="readonly", width=22, values=[n for _, n in GYROS])
        self.gyros.current(0)
        self.gyros.pack(side="left", padx=(px(self, XS), 0))
        attach(helptext.SETTINGS["review_gyros"], self.gyros)
        attach(helptext.SETTINGS["review_weather"],
               self.weather, self.launch_entry)
        attach(helptext.SETTINGS["review_fly"],
               self.fly_button)
        self.status = ttk.Label(self, text="", style="Muted.TLabel", anchor="w")
        self.status.pack(side="top", fill="x", pady=(px(self, XS), 0))
        self.fly_button.state(["disabled"])
        self.replay_button.state(["disabled"])
        self.gyros.state(["disabled"])

    def _build_ranking(self, page):
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        top = ttk.Frame(page)
        top.grid(row=0, column=0, sticky="ew")
        self.rank_button = ttk.Button(top, text=RANK_TEXT, command=self.rank)
        self.rank_button.pack(side="left")
        attach(helptext.SETTINGS["review_rank"], self.rank_button)
        self.rank_note = ttk.Label(top, text="", style="Muted.TLabel")
        self.rank_note.pack(side="left", padx=(px(self, M), 0))
        self.ranks = Table(page, height=8, horizontal=True)
        self.ranks.grid(row=1, column=0, sticky="nsew", pady=(px(self, S), 0))
        self.rank_text = tk.Text(page, height=8, width=60, wrap="word", relief="flat",
                                 highlightthickness=1, padx=px(self, 6), pady=px(self, 4),
                                 cursor="arrow", font="TkDefaultFont")
        theme.paint(self.rank_text, background="surface", foreground="text",
                    highlightbackground="border", highlightcolor="border")
        self.rank_text.tag_configure("muted", foreground=theme.color(self, "muted"))
        self.rank_text.tag_configure("head", font="TkHeadingFont")
        self.rank_text.grid(row=2, column=0, sticky="ew", pady=(px(self, S), 0))
        self.rank_button.state(["disabled"])

    def _build_compare(self, page):
        page.columnconfigure(0, weight=3)
        page.columnconfigure(1, weight=2, minsize=px(self, 380))
        page.rowconfigure(0, weight=1)
        left = ttk.Frame(page)
        left.grid(row=0, column=0, sticky="nsew")
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        pick = ttk.Frame(left)
        pick.grid(row=0, column=0, sticky="ew")
        ttk.Label(pick, text="Chart").pack(side="left")
        self.chart_kind = ttk.Combobox(pick, state="readonly", width=18,
                                       values=[name for _, name in CHARTS])
        self.chart_kind.current(0)
        self.chart_kind.pack(side="left", padx=(px(self, XS), 0))
        self.chart_kind.bind("<<ComboboxSelected>>", self._chart_picked)
        attach(helptext.SETTINGS["review_chart"], self.chart_kind)
        self.chart = CompareChart(left)
        self.chart.grid(row=1, column=0, sticky="nsew", pady=(px(self, S), 0))
        right = ttk.Frame(page)
        right.grid(row=0, column=1, sticky="nsew", padx=(px(self, M), 0))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=3)
        right.rowconfigure(2, weight=2)
        self.numbers = Table(right, MEASURES, MEASURE_WIDTHS, height=10)
        self.numbers.grid(row=0, column=0, sticky="nsew")
        self.numbers.tree.bind("<<TreeviewSelect>>", self._measure_picked)
        self.measure_note = ttk.Label(right, text="", style="Muted.TLabel", wraplength=px(self, 360),
                                      anchor="w", justify="left")
        self.measure_note.grid(row=1, column=0, sticky="ew", pady=(px(self, XS), 0))
        self.suggest = tk.Text(right, height=8, width=36, wrap="word", relief="flat",
                               highlightthickness=1, padx=px(self, 6), pady=px(self, 4),
                               cursor="arrow", font="TkDefaultFont")
        theme.paint(self.suggest, background="surface", foreground="text",
                    highlightbackground="border", highlightcolor="border")
        self.suggest.tag_configure("muted", foreground=theme.color(self, "muted"))
        self.suggest.tag_configure("head", font="TkHeadingFont")
        self.suggest.grid(row=2, column=0, sticky="nsew", pady=(px(self, S), 0))
        buttons = ttk.Frame(right)
        buttons.grid(row=3, column=0, sticky="ew", pady=(px(self, S), 0))
        self.csv_button = ttk.Button(buttons, text="Save table…", command=self.save_table)
        self.csv_button.pack(side="left")
        self.png_button = ttk.Button(buttons, text="Save charts…", command=self.save_charts)
        self.png_button.pack(side="left", padx=(px(self, XS), 0))
        attach(helptext.SETTINGS["review_save_table"], self.csv_button)
        attach(helptext.SETTINGS["review_save_charts"],
               self.png_button)
        for button in (self.csv_button, self.png_button):
            button.state(["disabled"])

    # --- opening a log -----------------------------------------------------------------

    def open_log(self):
        path = filedialog.askopenfilename(parent=self, title="Open a flight log",
                                          filetypes=FILE_TYPES)
        if path:
            self.load_path(path)

    def drop(self, paths):
        files = [p for p in paths if os.path.isfile(p)]
        if not files:
            return
        if files[0].lower().endswith(reviewfile.EXT):
            self.open_review(files[0])
        else:
            self.load_path(files[0])

    def load_path(self, path, mapping=None):
        """Read a log. A table whose columns cannot be told apart asks which is which."""
        try:
            logs = flightlog.load(path, mapping=mapping)
        except NeedsMapping as exc:
            return self._ask_columns(path, *exc.guess, str(exc))
        except LogError as exc:
            messagebox.showerror("Flight log", str(exc), parent=self)
            return False
        self.path, self.logs = path, logs
        self._fill_flights()
        self.show_log(logs[0])
        return True

    def _ask_columns(self, path, table, guess, why):
        """Ask which computer and columns it is, and read the log so. False if it was not."""
        dialog = MappingDialog(self, table, guess, why)
        dialog.grab_set()
        self.wait_window(dialog)
        if dialog.result is None:
            return False
        if dialog.remember.get():
            flightlog.remember(table, dialog.result)
        return self.load_path(path, dialog.result)

    def _computer_picked(self, event=None):
        """Read the open log as another computer's: as the file says by itself if that is the one
        picked, else with that computer's columns, shown first to be checked."""
        key = self._computers[self.read_as.current()]
        if key == self.log.meta.get("computer"):
            self._show_computer()
            return
        eset = self.events
        if (eset.edits or eset.hand or eset.offset or eset.manual) and not messagebox.askyesno(
                "Read as another computer", "The events are found again when the log is read as "
                "another computer's, and your changes to them are lost. Go on?", parent=self):
            self._show_computer()
            return
        try:
            table = flightlog.table_of(self.path)
            if computers.recognise(table) == key:
                flightlog.forget(table)
                self.load_path(self.path)
            else:
                self._ask_columns(self.path, table, computers.fill(key, table),
                                  f"to read this log as {computers.name_of(key)}, check which "
                                  "column is which")
        except LogError as exc:
            messagebox.showerror("Flight log", str(exc), parent=self)
        self._show_computer()

    def _show_computer(self):
        """Which computer the log was read as, and whether the file said so itself."""
        meta = self.log.meta
        how = "recognised" if meta.get("recognised") else "chosen"
        key = meta.get("computer", computers.OTHER)
        if key == computers.OTHER:
            name = self.log.device or "Unknown computer"
            self.read_as.set(f"{name} (from its headings)")
        else:
            self.read_as.set(f"{computers.name_of(key)} ({how})")
        self.read_as.selection_clear()
        self.read_as_box.pack(side="left", padx=(px(self, M), 0))

    def _fill_flights(self):
        if len(self.logs) < 2:
            self.flights.pack_forget()
            return
        names = []
        for i, log in enumerate(self.logs, 1):
            number = log.meta.get("flight")
            names.append(f"{i} of {len(self.logs)}: "
                         + (f"flight {number}" if number is not None else f"part {i}")
                         + f", {log.duration:.0f} s")
        self.flights.configure(values=names)
        self.flights.current(0)
        self.flights.pack(side="left", padx=(px(self, S), 0))

    def _flight_picked(self, event=None):
        self.show_log(self.logs[self.flights.current()])

    def show_log(self, log):
        self.log = log
        self.events = EventSet(log)
        self.selected = self.selected_sim = None
        self.offset.set("0.00")
        self.title.configure(text=os.path.basename(self.path))
        self.ranking = self._rank_key = None
        self._show_computer()
        when = review_source.launch_time(log, self.events.zero())
        self.launch.set(when)
        self.weather.set(review_source.LAUNCH_DAY if when else review_source.AS_SET_UP)
        self.refresh()

    def set_simulated(self, events, title="", curve=None):
        """The simulated flight to compare with: its SimEvents, a name for it, and optionally
        its height curve as (seconds after liftoff, metres)."""
        self.sim, self.sim_title, self.sim_curve = list(events or []), title, curve
        self.selected_sim = None
        self.refresh()

    # --- showing it ---------------------------------------------------------------------

    def _show_empty(self):
        self.timeline.clear(DROP_HINT if getattr(self, "drops", True) else
                            "Open the log a flight computer wrote (a CSV from its own "
                            "software).")
        self.trace.clear("")
        self._write_about([("No flight log is open.", None)])
        self.table.fill([])
        for button in (self.add_button, self.retype_button, self.delete_button,
                       self.undo_button, self.again_button, self.pair_button,
                       self.unpair_button):
            button.state(["disabled"])
        self._update_compare()

    def refresh(self):
        if self.events is None:
            self._show_empty()
            return
        eset = self.events
        events = eset.events()
        self.pairing = eset.pairing(self.sim) if self.sim else None
        since = {e.key: eset.since_launch(e) for e in events}
        if self.selected not in since:
            self.selected = None
        logged = [(e, since[e.key]) for e in events]
        self.timeline.show(logged, self.sim, self.pairing, self.selected, self.selected_sim,
                           message=DROP_HINT)
        self._draw_trace(logged)
        self._fill_table(events, since)
        self._write_log_notes()
        self._set_buttons()
        self._update_compare()

    def _draw_trace(self, logged):
        log, eset = self.log, self.events
        if not log.has("altitude"):
            self.trace.clear("This log has no height to draw.")
            return
        times, heights = log.valid("altitude")
        zero = eset.zero() or 0.0
        sim = self.sim_curve
        self.trace.show(times - zero, heights, logged, sim, self.trace.picked)

    def _fill_table(self, events, since):
        rows, self._keys = [], []
        for event in events:
            pair = self.pairing.of_logged(event.key) if self.pairing else None
            diff = "" if pair is None or pair.sim is None else f"{pair.dt:+.2f}"
            height = "" if not np.isfinite(event.altitude) else f"{max(event.altitude, 0):.0f}"
            rows.append((event.label + (" *" if event.edited else ""),
                         f"{since[event.key]:.2f}", height,
                         FOUND_BY.get(event.source, event.source)
                         + ("" if event.source != "found" else f", {event.sure * 100:.0f}%"),
                         diff))
            self._keys.append(event.key)
        self.table.fill(rows)
        if self.selected in self._keys:
            self.table.select(self._keys.index(self.selected))

    def _write_about(self, parts):
        self.about.configure(state="normal")
        self.about.delete("1.0", "end")
        for text, tag in parts:
            self.about.insert("end", text + "\n", tag or ())
        self.about.configure(state="disabled")

    def _write_log_notes(self):
        log = self.log
        made = log.device or "An unknown flight computer"
        parts = [(f"{made}: {log.t.size} samples over {log.duration:.0f} s", None),
                 ("Channels: " + ", ".join(log.channels()), "muted")]
        if not log.checked:
            parts.append(("This format has not yet been checked against a real file from "
                          "this computer: check the units and events.", "muted"))
        parts += [(f"Assumed: {text}", "muted") for text in log.assumed]
        parts += [(f"Note: {text}", "muted") for text in log.warnings]
        parts += [(f"Note: {text}", "muted") for text in self.events.warnings]
        if self.sim_title:
            parts.append((f"Compared with: {self.sim_title}", None))
        deleted = self.events.deleted()
        if deleted:
            parts.append((f"{len(deleted)} found event(s) deleted: Undo edits brings them back.",
                          "muted"))
        self._write_about(parts)

    def _set_buttons(self):
        picked = self.selected is not None
        for button, on in ((self.add_button, True), (self.again_button, True),
                           (self.retype_button, picked), (self.delete_button, picked),
                           (self.undo_button, True),
                           (self.pair_button, picked and self.selected_sim is not None),
                           (self.unpair_button, picked and self.pairing is not None)):
            button.state(["!disabled" if on else "disabled"])

    # --- picking ------------------------------------------------------------------------

    def _row_picked(self, event=None):
        row = self.table.selected()
        if row is not None and row < len(self._keys) and self._keys[row] != self.selected:
            self.selected = self._keys[row]
            self.refresh()

    def _picked(self, key):
        self.selected = key
        event = self.events.get(key)
        if event is not None:
            self.kind.current(self._kinds.index(event.kind))
        self.refresh()

    def _sim_picked(self, key):
        self.selected_sim = key
        self.refresh()

    def _trace_time(self, since):
        self.when.set(f"{since:.2f}")

    def _added_at(self, since):
        self.when.set(f"{since:.2f}")
        self.add()

    # --- editing -------------------------------------------------------------------------

    def _kind(self):
        return self._kinds[self.kind.current()]

    def _log_time(self, since):
        zero = self.events.zero()
        return since + (zero if zero is not None else 0.0)

    def add(self):
        try:
            since = float(self.when.get())
        except ValueError:
            messagebox.showinfo("Add event", "Say when it happened, in seconds after liftoff: "
                                "type it, click the height curve, or double-click the line of "
                                "the log.", parent=self)
            return
        self.selected = self.events.add(self._kind(), self._log_time(since))
        self.refresh()

    def retype(self):
        if self.selected is not None:
            self.events.retype(self.selected, self._kind())
            self.refresh()

    def delete(self):
        if self.selected is not None:
            self.events.delete(self.selected)
            self.selected = None
            self.refresh()

    def undo(self):
        """Put the picked event back as found; with none picked, bring back what was deleted."""
        if self.selected is not None and self.selected in {e.key for e in self.events.found}:
            self.events.restore(self.selected)
        else:
            for event in self.events.deleted():
                self.events.restore(event.key)
        self.refresh()

    def find_again(self):
        self.events.redetect()
        self.refresh()

    def _moved(self, key, since):
        self.events.move(key, self._log_time(since))
        self.selected = key
        self.refresh()

    def _offset_changed(self):
        if self.events is None:
            return
        try:
            value = float(self.offset.get())
        except ValueError:
            self.offset.set(f"{self.events.offset:.2f}")
            return
        if value != self.events.offset:
            self.events.offset = value
            self.refresh()

    def pair(self):
        if self.selected is not None and self.selected_sim is not None:
            self.events.pair_with(self.selected, self.selected_sim)
            self.refresh()

    def unpair(self):
        if self.selected is not None:
            self.events.pair_with(self.selected, None)
            self.refresh()

    # --- comparing ------------------------------------------------------------------------

    def _scratch_folder(self):
        if self._scratch is None:
            self._scratch = tempfile.mkdtemp(prefix="clusterduck-review-")
        return self._scratch

    def _design_ready(self):
        design = getattr(self.app, "design", None)
        return design is not None and design.vehicle is not None

    def _source_picked(self, event=None):
        index = self.source.current()
        self.source_path = ""
        self._source_title = None
        if index == 0:
            self._source_index = 0
            self._source_state()
            self._clear_flight()
            self._say("")
            self.fly_button.state(["disabled"])
            return
        if index == SEARCH and self._live_search() is None:
            messagebox.showinfo("No search", NO_SEARCH, parent=self)
            self.source.current(self._source_index)
            return
        if index == 1 and not self._design_ready():
            messagebox.showinfo("No design", "Import a design that loads without errors in the "
                                "Set up tab first.", parent=self)
            self.source.current(self._source_index)
            return
        if index in (2, 3):
            path = filedialog.askopenfilename(
                parent=self, title="Open a saved simulation" if index == 2 else "Open a report",
                filetypes=SIMULATION_TYPES if index == 2 else REPORT_TYPES)
            if not path:
                self.source.current(self._source_index)
                return
            self.source_path = path
        self._source_index = index
        self._source_state()
        self.fly()

    def _source_state(self):
        """A search brings its own weather and launch time."""
        state = ["disabled"] if self._source_index == SEARCH else ["!disabled"]
        self.weather.state(state)
        self.launch_entry.state(state)

    def _live_search(self):
        """The search set up in OhDuck, or None."""
        tab = getattr(self.app, "ohduck", None)
        search = None if tab is None else tab.search
        return None if search is None or search.timeline is None else search

    @staticmethod
    def _key_of(search):
        return None if search is None else (id(search), search.seen_key())

    def _say(self, text, error=False):
        self.status.configure(text=text, style="Error.TLabel" if error else "Muted.TLabel")

    def _work(self, index, scratch, weather, when, site):
        """The work of flying the simulation chosen, and what to call it while it goes on."""
        path = self.source_path
        if index == SEARCH:
            live = self._live_search()
            if live is None:
                raise ValueError(NO_SEARCH)
            search, self._pending_key = self.app.ohduck.search_to_review(), self._key_of(live)

            def work(progress, say):
                return reviewsearch.flight_of_search(search, progress, _fraction(progress), say)

            return work, "Flying the run that fits best"
        if index == 3:
            return (lambda progress, say: review.fly_report(path, say, _fraction(progress)),
                    "Flying the report's nominal run")
        if index == 1:
            design = self.app.design
            design.reload_if_changed()
            if design.vehicle is None:
                raise ValueError("Import a design that loads without errors in the Set up tab "
                                 "first.")
            form, title, origin = self.app.form(), "the Set up tab", "setup"

            def options(chosen):
                return review_source.options(design.path, design.motor_paths, form, scratch,
                                             chosen, when, site), []
        else:
            title, origin = self._source_title or os.path.basename(path), "simulation"

            def options(chosen):
                return review_source.from_simulation(path, scratch, chosen, when, site)

        def work(progress, say):
            try:
                args, notes = options(weather)
                flight = review.fly_options(args, scratch, title, origin, say, _fraction(progress))
            except (ValueError, OSError) as exc:
                if weather != review_source.LAUNCH_DAY:
                    raise
                say("The weather of the launch day could not be used: flying with Set up's")
                args, notes = options(review_source.AS_SET_UP)
                flight = review.fly_options(args, scratch, title, origin, say,
                                            _fraction(progress))
                flight.warnings.append("The weather of the launch day could not be used ("
                                       f"{jobs.friendly(str(exc))}): Set up's weather was used.")
            flight.warnings += notes
            return flight

        return work, "Flying the nominal run"

    def fly(self):
        """Fly the simulation chosen and compare the log with it (or stop it while it flies)."""
        if self.task is not None:
            self.task.cancelled = True
            self._say("Stopping…")
            return
        if self._source_index == 0:
            return
        site = ""
        if self.log is not None and self.events is not None:
            site = review_source.pad_site(self.log, self.events.zero() or 0.0)
        try:
            work, label = self._work(self._source_index, self._scratch_folder(),
                                     self.weather.get(), self.launch.get().strip(), site)
        except (ValueError, OSError) as exc:
            self._say(jobs.friendly(str(exc)), error=True)
            return
        self._start_task(label, work, self._finished, self.fly_button)

    def rank(self):
        """Hold every failure the search knows of against the log (or stop doing it)."""
        if self.task is not None:
            self.task.cancelled = True
            self._say("Stopping…")
            return
        live, logged = self._live_search(), self.logged_series
        if live is None or logged is None:
            return
        search, self._pending_key = self.app.ohduck.search_to_review(), self._key_of(live)

        def work(progress, say):
            return reviewsearch.rank(search, logged, progress, say)

        self._start_task("Ranking the failures", work, self._ranked, self.rank_button)

    def _start_task(self, label, work, done, button):
        self.task = Task(label, work)
        self._task_done, self._task_button = done, button
        button.configure(text="Cancel")
        button.state(["!disabled"])
        other = self.rank_button if button is self.fly_button else self.fly_button
        other.state(["disabled"])
        self._poll_task()

    def _poll_task(self):
        task = self.task
        if task is None:
            return
        try:
            outcome, value = task.result.get_nowait()
        except queue.Empty:
            percent = ""
            if task.progress and task.progress[1]:
                percent = f" {100 * task.progress[0] // task.progress[1]}%"
            self._say(f"{task.said}{percent}…")
            self._polling = self.after(150, self._poll_task)
            return
        self.task = self._polling = None
        self.fly_button.configure(text=FLY_TEXT)
        self.rank_button.configure(text=RANK_TEXT)
        self.fly_button.state(["!disabled" if self._source_index else "disabled"])
        if outcome == "done":
            self._task_done(value)
        elif outcome == "cancelled":
            self._say("Stopped: the simulation was not flown.")
        else:
            self._say(value, error=True)
        self._set_rank_button()

    def _finished(self, flight):
        self.flight = flight
        searched = flight.origin == reviewsearch.ORIGIN
        if searched:
            self._search_key = self._pending_key
        title = f"{flight.title} ({'best matching run' if searched else 'nominal run'})"
        self._say(" · ".join([f"Compared with {title}", *flight.notes]))
        self.set_simulated(flight.events, title, (flight.series.t, flight.series.altitude))
        self.pages.select(1)

    def _ranked(self, ranking):
        self.ranking, self._rank_key = ranking, self._pending_key
        self._fill_ranking()
        self._say("The failures are ranked against the log.")
        self.pages.select(2)

    def _set_rank_button(self):
        if self.task is not None:
            return
        logged = self.logged_series
        ready = (logged is not None and logged.has("altitude")
                 and self._live_search() is not None)
        self.rank_button.state(["!disabled" if ready else "disabled"])
        self.rank_note.configure(text=self._rank_stale())

    def _rank_stale(self):
        """Why the failures ranked may no longer hold, or ''."""
        if self.ranking is None or self.logged_series is None:
            return ""
        now = {r.kind: r.value for r in reviewsearch.readings_of_log(self.logged_series)[0]}
        then = {r["kind"]: r["value"] for r in self.ranking.readings}
        if now.keys() != then.keys() or any(
                kind != "found" and abs(now[kind] - then[kind]) > 0.05 for kind in now):
            return "The log's events have changed since: press the button to rank again."
        live = self._live_search()
        if self._rank_key is None:
            return "Ranked when the review was saved."
        if self._key_of(live) != self._rank_key:
            return "The search has changed since: press the button to rank again."
        return ""

    def shown(self):
        """The tab has been brought to the front: OhDuck may have moved on."""
        self._set_rank_button()
        flight = self.flight
        if self.task is not None or flight is None or flight.origin != reviewsearch.ORIGIN:
            return
        live = self._live_search()
        if live is None:
            self._say("No search is set up in OhDuck now: this is the comparison flown before.")
        elif self._search_key is None:
            self._say("This comparison was saved with the review: Fly again compares with the "
                      "search now in OhDuck.")
        elif self._key_of(live) != self._search_key:
            self._say("The search has changed since this comparison was flown: press Fly again to "
                      "bring it up to date.")

    def _fill_ranking(self):
        box, ranking = self.rank_text, self.ranking
        box.configure(state="normal")
        box.delete("1.0", "end")
        if ranking is None:
            self.ranks.fill([])
            box.insert("end", RANK_HINT, "muted")
            box.configure(state="disabled")
            return
        kinds = [r["kind"] for r in ranking.readings]
        columns = ("Failure", "Fit") + tuple(
            f"{reviewsearch.READINGS[k][0]} ({reviewsearch.READINGS[k][1]})" for k in kinds)
        if columns != self._rank_columns:
            self.ranks.set_columns(columns, (300, 90) + (120,) * len(kinds))
            self._rank_columns = columns

        def text(kind, value):
            return "—" if not np.isfinite(value) else f"{value:.{reviewsearch.READINGS[kind][2]}f}"

        rows = [("Your log", "") + tuple("—" if r["kind"] == "found"
                                         else text(r["kind"], r["value"])
                                         for r in ranking.readings)]
        for row in ranking.rows:
            name = row.name + ("  (marked in OhDuck)" if row.marked else "")
            rows.append((name, row.verdict)
                        + tuple(text(k, row.values.get(k, np.nan)) for k in kinds))
        self.ranks.fill(rows)
        box.insert("end", ranking.summary + "\n", "head")
        for note in ranking.notes:
            box.insert("end", f"•  {note}\n", "muted")
        box.insert("end", "•  Each number is what a case's runs usually give. Fit compares the "
                          "cases with one another; it is not the chance of a failure.\n", "muted")
        box.configure(state="disabled")

    def _clear_flight(self):
        self.flight = None
        self.set_simulated([], "", None)

    def _chart_picked(self, event=None):
        self.chart.show(self.logged_series, self.flight.series if self.flight else None,
                        CHARTS[self.chart_kind.current()][0])

    def _update_compare(self):
        """Redo the charts, the table and the estimates for the log as it now is."""
        self.logged_series = None
        if self.log is not None and self.events is not None:
            self.logged_series = review.series_of_log(self.log, self.events)
        logged, flight = self.logged_series, self.flight
        sim = flight.series if flight else None
        self.compare_rows, self.estimates = [], []
        if logged is not None and sim is not None:
            self.compare_rows = review.compare(logged, sim, self.pairing, flight.spread)
            if not sim.begins:
                self.estimates = review.estimate_corrections(logged, sim)
        self.chart.show(logged, sim, CHARTS[self.chart_kind.current()][0],
                        "Open a flight log, then choose what to compare it with."
                        if logged is None else "Choose what to compare the flight with.")
        self._fill_numbers(bool(flight and flight.spread))
        self._write_suggestions()
        self.csv_button.state(["!disabled" if self.compare_rows else "disabled"])
        self.png_button.state(["!disabled" if logged is not None else "disabled"])
        can = (logged is not None and logged.has("altitude") and flight is not None
               and flight.vehicle is not None)
        self.replay_button.state(["!disabled" if can else "disabled"])
        has = self.log is not None and all(self.log.has(name) for name in GYRO_CHANNELS)
        self.gyros.state(["!disabled" if has else "disabled"])
        self._fill_ranking()
        self._set_rank_button()

    def _fill_numbers(self, percentiles):
        columns = MEASURES if percentiles else MEASURES[:-1]
        if columns != self._columns:
            self.numbers.set_columns(columns, MEASURE_WIDTHS[:len(columns)])
            self._columns = columns
        rows = []
        for r in self.compare_rows:
            row = [r.label + (f" ({r.unit})" if r.unit else ""), r.text(r.logged),
                   r.text(r.simulated),
                   f"{r.diff:+.{r.digits}f}" if np.isfinite(r.diff) else "",
                   f"{r.percent:+.0f}%" if np.isfinite(r.percent) else ""]
            if percentiles:
                row.append(f"{r.percentile:.0f}" if np.isfinite(r.percentile) else "")
            rows.append(tuple(row))
        self.numbers.fill(rows)
        self.measure_note.configure(text="")

    def _measure_picked(self, event=None):
        row = self.numbers.selected()
        note = self.compare_rows[row].note if row is not None and row < len(self.compare_rows) \
            else ""
        self.measure_note.configure(text=note)

    def _write_suggestions(self):
        box = self.suggest
        box.configure(state="normal")
        box.delete("1.0", "end")
        if self.logged_series is None or self.flight is None:
            box.insert("end", "Nothing to compare yet.\n", "muted")
        else:
            box.insert("end", SUGGEST + "\n", "head")
            for estimate in self.estimates:
                box.insert("end", f"•  {estimate.text}\n")
            if not self.estimates:
                box.insert("end", "Nothing can be said: it needs a burnout and an apogee in both "
                                  "flights, and the log's acceleration helps.\n", "muted")
            notes = [*self.flight.warnings, *self.flight.notes,
                     *(f"log {name}: {text}" for name, text in self.logged_series.notes.items())]
            if notes:
                box.insert("end", "\nNotes\n", "head")
                for note in notes:
                    box.insert("end", f"•  {note}\n", "muted")
            if self.flight.origin == reviewsearch.ORIGIN:
                box.insert("end", "\nThis is the run of the OhDuck search that fits best what you "
                                  "marked and saw. The percentiles place the log among all its "
                                  "runs.\n", "muted")
            elif self.flight.origin != "report":
                box.insert("end", "\nThis is the nominal run: nothing is scattered, so no "
                                  "spread is shown. Compare with a report to see how usual "
                                  "the flight was.\n", "muted")
        box.configure(state="disabled")

    def save_table(self):
        if not self.compare_rows:
            return
        stem = os.path.splitext(os.path.basename(self.path))[0] or "flight"
        path = filedialog.asksaveasfilename(
            parent=self, title="Save the comparison", defaultextension=".csv",
            initialfile=f"{stem}-comparison.csv", filetypes=(("CSV", "*.csv"),))
        if not path:
            return
        try:
            runs = "search" if self.flight.origin == reviewsearch.ORIGIN else "report"
            review.write_csv(path, self.compare_rows, "Flight log", self.flight.series.name, runs)
        except OSError as exc:
            messagebox.showerror("Save the comparison", str(exc), parent=self)

    def save_charts(self):
        if self.logged_series is None:
            return
        stem = os.path.splitext(os.path.basename(self.path))[0] or "flight"
        path = filedialog.asksaveasfilename(
            parent=self, title="Save the charts", defaultextension=".png",
            initialfile=f"{stem}-charts.png", filetypes=(("PNG picture", "*.png"),))
        if not path:
            return
        try:
            review.save_charts(path, self.logged_series,
                               self.flight.series if self.flight else None,
                               os.path.basename(self.path))
        except OSError as exc:
            messagebox.showerror("Save the charts", str(exc), parent=self)

    def replay_3d(self):
        """The flight in the 3D view, with the simulation beside it as a ghost."""
        flight = self.flight
        if flight is None or self.logged_series is None or flight.vehicle is None:
            return
        try:
            made, notes = animate.animation_of_log(self.logged_series, flight.animation,
                                                   self.pairing, log=self.log,
                                                   nose=GYROS[self.gyros.current()][0])
        except ValueError as exc:
            messagebox.showinfo("3D replay", f"{str(exc)[:1].upper()}{str(exc)[1:]}.",
                                parent=self)
            return
        name = os.path.basename(self.path)
        view = self.app.animation
        view.show_flight(replace(made, warnings=notes), flight.vehicle, None,
                         f"{name}: flight log and simulation", ghost=flight.animation,
                         back=self.app.show_review,
                         said="The flight log, with the simulation as the pale ghost, matched "
                              "at liftoff.")
        self.app.show_animation()

    # --- saving and opening a review -------------------------------------------------------

    def can_save_review(self):
        return self.log is not None and os.path.isfile(self.path)

    def save_review(self, path=None):
        """Keep the log, the events as edited and what it is compared with in one file."""
        if not self.can_save_review():
            messagebox.showinfo("Save review", "Open a flight log first.", parent=self)
            return False
        if path is None:
            os.makedirs(reviewfile.FOLDER, exist_ok=True)
            stem = os.path.splitext(os.path.basename(self.path))[0]
            path = filedialog.asksaveasfilename(
                parent=self, title="Save the review", defaultextension=reviewfile.EXT,
                initialdir=reviewfile.FOLDER, initialfile=stem + reviewfile.EXT,
                filetypes=REVIEW_TYPES)
            if not path:
                return False
        temp, simulation, report, source = None, None, None, self._source_index
        kept = None
        try:
            if source == 1:         # the Set up tab: carried as a simulation of its own
                design = self.app.design
                if design.vehicle is None:
                    raise ValueError("The design the log is compared with is not loaded in Set "
                                     "up any more: load it, or choose another to compare with.")
                handle = tempfile.NamedTemporaryFile(suffix=saved.SIMULATION_EXT, delete=False)
                handle.close()
                temp = simulation = handle.name
                saved.write_simulation(temp, self.app.form(), design.path, design.motor_paths)
                source = 2
            elif source == 2 and os.path.isfile(self.source_path):
                simulation = self.source_path
            elif source == 3 and self.source_path:
                report = self.source_path
            elif (source == SEARCH and self.flight is not None
                    and self.flight.origin == reviewsearch.ORIGIN):
                kept = tempfile.mkdtemp(prefix="clusterduck-review-")
                reviewsearch.save_flight(kept, self.flight)
            if simulation is None and report is None and kept is None:
                source = 0
            compare = {"source": source, "weather": self.weather.get(),
                       "launch": self.launch.get().strip(),
                       "gyros": GYROS[self.gyros.current()][0],
                       "chart": CHARTS[self.chart_kind.current()][0]}
            reviewfile.write(path, self.path, self.logs.index(self.log),
                             self.log.meta.get("mapping_json"), self.events.to_json(), compare,
                             simulation, report, kept,
                             None if self.ranking is None else self.ranking.to_dict())
        except (OSError, ValueError) as exc:
            messagebox.showerror("Save the review", str(exc), parent=self)
            return False
        finally:
            if temp and os.path.exists(temp):
                os.remove(temp)
            if kept:
                shutil.rmtree(kept, ignore_errors=True)
        self._say(f"Review saved as {path}")
        return True

    def open_review_dialog(self):
        os.makedirs(reviewfile.FOLDER, exist_ok=True)
        path = filedialog.askopenfilename(parent=self, title="Open a review",
                                          initialdir=reviewfile.FOLDER, filetypes=REVIEW_TYPES)
        if path:
            self.open_review(path)

    def open_review(self, path):
        """Open a saved review: the log, the events as they were left and the comparison."""
        if self.task is not None:
            messagebox.showinfo("Open a review", "A simulation is being flown: wait for it, or "
                                "cancel it, first.", parent=self)
            return False
        try:
            review = reviewfile.read(path)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Open a review", str(exc), parent=self)
            return False
        try:
            mapping = Mapping.from_json(review.mapping) if review.mapping else None
        except (TypeError, ValueError, AttributeError):
            mapping = None
        if not self.load_path(review.log, mapping=mapping):
            return False
        if 0 < review.flight < len(self.logs):
            self.flights.current(review.flight)
            self.show_log(self.logs[review.flight])
        notes = []
        if review.events:
            try:
                self.events = EventSet.from_json(self.log, review.events)
                self.offset.set(f"{self.events.offset:.2f}")
            except (KeyError, TypeError, ValueError, AttributeError):
                notes.append("the events you edited could not be restored")
        compare = review.compare
        if compare.get("weather") in review_source.WEATHER:
            self.weather.set(compare["weather"])
        if "launch" in compare:
            self.launch.set(compare["launch"])
        for box, options, key in ((self.gyros, GYROS, "gyros"), (self.chart_kind, CHARTS, "chart")):
            keys = [k for k, _ in options]
            if compare.get(key) in keys:
                box.current(keys.index(compare[key]))
        self.refresh()
        source = compare.get("source", 0)
        if source != SEARCH and self._source_index == SEARCH:
            self._source_index = 0      # the last review's search is not this one's
            self.source.current(0)
            self._clear_flight()
        if review.search:
            try:
                flight = reviewsearch.load_flight(review.search)
            except (ValueError, OSError) as exc:
                notes.append(jobs.friendly(str(exc)))
            else:
                self.source.current(SEARCH)
                self._source_index, self.source_path, self._search_key = SEARCH, "", None
                self._pending_key = None
                self.fly_button.configure(text=FLY_TEXT)
                self.fly_button.state(["!disabled"])
                self._finished(flight)
        if review.ranking:
            try:
                self.ranking = reviewsearch.Ranking.from_dict(review.ranking)
            except ValueError as exc:
                notes.append(str(exc))
            else:
                self._rank_key = None
                self._fill_ranking()
        self._source_state()
        self._set_rank_button()
        if review.simulation:
            self._start_source(2, review.simulation, "the simulation saved with the review")
        elif source == 3 and review.report:
            if os.path.isfile(review.report):
                self._start_source(3, review.report)
            else:
                notes.append(f"the report it was compared with is no longer at {review.report}")
        if notes:
            self._say("Opened, but " + "; ".join(notes) + ".", error=True)
        return True

    def _start_source(self, index, path, title=None):
        self.source.current(index)
        self._source_index, self.source_path, self._source_title = index, path, title
        self.fly()

    def _destroyed(self, event):
        if event.widget is not self:
            return
        if self.task is not None:
            self.task.cancelled = True
        if self._polling:
            self.after_cancel(self._polling)
        if self._scratch:
            shutil.rmtree(self._scratch, ignore_errors=True)

    # --- the window around it -------------------------------------------------------------

    def theme_changed(self):
        for box in (self.about, self.suggest, self.rank_text):
            box.tag_configure("muted", foreground=theme.color(self, "muted"))


def _fraction(progress):
    """A progress callback of a Task, as the one-number one the simulation reports to."""
    return lambda part: progress(int(100 * part), 100)
