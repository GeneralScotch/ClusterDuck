"""Recover (OhDuck!): the recovery went wrong, so where is the rocket?

A view of a searchday.Search. Mark on the timeline what happened, add anything that was seen, and
the map shows where each part most likely is. The flights are flown in the background, on a copy
of the search, and taken up when they are done.
"""

from __future__ import annotations

import datetime as dt
import math
import os
import pathlib
import queue
import re
import threading
import time
import tkinter as tk
import traceback
import webbrowser
from tkinter import filedialog, messagebox, ttk

from .. import (evidence, gridref, helptext, offlinepage, ohduck, searchday, searchpack,
                siteimage, terrain, timeline)
from ..ork import OrkError
from ..weatherdata import SITES, parse_time, utc_now
from . import forecast_age, jobs, prefs, theme
from .mapview import MapView
from .ohduck_dialog import ObservationDialog
from .theme import L, M, S, XS, px
from .timeline_view import TimelineView
from .tooltip import attach
from .widgets import Note, ScrollFrame, Table

FALLS = (("either", "not known"), ("nose", "falls nose first"), ("tumble", "tumbles"))
STATES = ((ohduck.PLANNED, "As planned"), (ohduck.FAILED, "Did not happen"),
          (ohduck.MOVED, "Happened at another moment"), (ohduck.DAMAGED, "Opened damaged"),
          (ohduck.UNKNOWN, "Not known"))
DESIGN_SITE = "As in Set up"
AS_DESCRIBED = "As marked on the timeline"
CAVEATS = "Not modelled: trees, buildings, water, or wind that differs across the field."


class _Cancelled(Exception):
    pass


class _Task:
    """Work in the background. Its progress and result are read from the window's thread."""

    def __init__(self, label, work, done=None):
        self.label, self.done = label, done
        self.said, self.progress = label, None
        self.cancelled = False
        self.started = time.monotonic()
        self.result = queue.Queue()
        threading.Thread(target=self._run, args=(work,), daemon=True).start()

    def _check(self):
        if self.cancelled:
            raise _Cancelled

    def _progress(self, done, total):
        self._check()
        self.progress = (done, total)

    def _say(self, text):
        self._check()
        self.said, self.progress = text, None

    def _run(self, work):
        try:
            self.result.put(("done", work(self._progress, self._say)))
        except _Cancelled:
            self.result.put(("cancelled", None))
        except (OrkError, ValueError, OSError) as exc:
            self.result.put(("error", jobs.friendly(str(exc))))
        except Exception:  # shown rather than lost with the thread
            self.result.put(("error", traceback.format_exc()[-1500:]))


def about(count):
    """A number of runs to two figures, such as 250 for 249."""
    if count < 100:
        return str(count)
    figures = 10 ** (len(str(count)) - 2)
    return f"{int(round(count / figures)) * figures:,}"


def safe_name(name):
    return re.sub(r"[^\w .()+-]", "_", name).strip(" .") or "rocket"


def with_site(arguments, text):
    """The options with the launch site chosen in Recover in place of Set up's. Raises
    ValueError for one that cannot be read."""
    text = text.strip()
    if not text or text == DESIGN_SITE:
        return list(arguments)
    out = [a for a in arguments if not a.startswith(("--lat=", "--lon=", "--site="))]
    key = next((k for k, (name, _, _) in SITES.items() if name == text), None)
    if key:
        return out + [f"--site={key}"]
    latitude, longitude = gridref.parse(text)
    return out + [f"--lat={latitude:.6f}", f"--lon={longitude:.6f}"]


def search_arguments(arguments, form, when, pack, now=None):
    """The options for a search or a search pack: Set up's, with the launch time given in
    Recover. With the weather on automatic, a time means the weather of that time. Set up's own
    tick for a pack is dropped: Recover says which is wanted."""
    out = [a for a in arguments if a not in ("--search-pack", "--study-too")]
    if when:
        moment = parse_time(when)
        out = [a for a in out if not a.startswith("--launch-date=")] + [f"--launch-date={when}"]
        if not pack and form.get("weather", "auto") in ("", "auto") and not form.get("wind_levels"):
            past = moment < (now or utc_now()) - dt.timedelta(hours=1)
            out += ["--weather=advanced", f"--weather-source={'past' if past else 'forecast'}"]
    if pack:
        out.append("--search-pack")
    return out


class OhDuckTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=px(app, S))
        self.app = app
        self.search = None
        self.task = None        # flying or saving
        self.side = None        # working out what else would help, never in the way
        self.job = None         # a search pack being made by the command line
        self.selected = None    # the event being changed
        self.body = 0           # the part whose search order shows
        self.hidden = set()     # parts switched off on the map
        self.picked = None      # (east, north) clicked on the map
        self._flown = None      # flight_key of the runs shown
        self._refit = True
        self._polling = self._job_polling = None
        self._lines = []
        # how many runs are flown, from fast to detailed: kept on this computer
        self.detail = ohduck.detail_level(prefs.load().get("search_detail"))
        self._detail_after = None
        self._sliding = False
        self._build()
        self._show_state()
        self.bind("<Destroy>", self._destroyed, add="+")

    # --- the widgets -----------------------------------------------------------

    def _build(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)
        self._build_toolbar()
        self._build_busy()
        self.work = ttk.Frame(self)
        self.work.columnconfigure(0, weight=1)
        self.work.rowconfigure(3, weight=1)
        self._build_marks()
        self.timeline = TimelineView(self.work, self.pick_event, self.drag_event)
        self.timeline.grid(row=2, column=0, sticky="ew", pady=(px(self, XS), px(self, S)))
        # in a small window the map matters more than room between the lanes
        self.work.bind("<Configure>", lambda e: self.timeline.limit(int(e.height * 0.36)))
        pane = ttk.PanedWindow(self.work, orient="horizontal")
        pane.grid(row=3, column=0, sticky="nsew")
        left = ttk.Frame(pane)
        pane.add(left, weight=3)
        self._build_map(left)
        right = ScrollFrame(pane)
        right.canvas.configure(width=px(self, 390))
        pane.add(right, weight=0)
        side = right.body
        side.columnconfigure(0, weight=1)
        self._build_editor(side)
        self._build_results(side)
        self._build_seen(side)

    def _build_toolbar(self):
        """One set of controls, laid out in the two cards while no search is open and in a row
        above the search once one is (see _place_controls).  They are made after the cards and
        the row so that they show above them."""
        self.bar = ttk.Frame(self)
        self.bar.grid(row=0, column=0, sticky="ew")
        self._build_empty()
        self.use_button = ttk.Button(self, text="Search for this design", style="Accent.TButton",
                                     command=self.use_design)
        attach(helptext.SETTINGS["ohduck_design"], self.use_button)
        self.open_button = ttk.Button(self, text="Open search pack…", command=self.open_pack)
        attach(helptext.SETTINGS["ohduck_open"], self.open_button)
        self.site_label = ttk.Label(self, text="Site")
        self.site = ttk.Combobox(self, width=30,
                                 values=[DESIGN_SITE] + [v[0] for v in SITES.values()])
        self.site.set(DESIGN_SITE)
        attach(helptext.SETTINGS["ohduck_site"], self.site_label, self.site)
        self.when_label = ttk.Label(self, text="Launch (UTC)")
        self.when = ttk.Entry(self, width=17)
        attach(helptext.SETTINGS["ohduck_time"], self.when_label, self.when)
        self.prepare_button = ttk.Button(self, text="Prepare for launch day", command=self.prepare)
        attach(helptext.SETTINGS["ohduck_prepare"], self.prepare_button)
        self._build_detail()
        self._controls_in_row = None

        head = self.head = ttk.Frame(self)
        head.grid(row=1, column=0, sticky="ew", pady=(px(self, S), 0))
        head.columnconfigure(0, weight=1)
        self.heading = ttk.Label(head, style="Title.TLabel")
        self.heading.grid(row=0, column=0, sticky="w")
        self.subtitle = ttk.Label(head, style="Muted.TLabel")
        self.subtitle.grid(row=1, column=0, sticky="w")
        self.view_button = ttk.Button(head, text="Best flight in 3D", command=self.view_best)
        self.view_button.grid(row=0, column=1, rowspan=2, padx=(px(self, S), 0))
        attach(helptext.SETTINGS["ohduck_view"], self.view_button)
        self.export_button = ttk.Button(head, text="Export maps…", command=self.export)
        self.export_button.grid(row=0, column=2, rowspan=2, padx=(px(self, S), 0))
        attach(helptext.SETTINGS["ohduck_export"], self.export_button)
        self.incident_button = ttk.Button(head, text="Save incident record", command=self.incident)
        self.incident_button.grid(row=0, column=3, rowspan=2, padx=(px(self, S), 0))
        attach(helptext.SETTINGS["ohduck_incident"], self.incident_button)

    def _build_detail(self):
        """The slider from fast to detailed, which sets how many runs are flown."""
        group = self.detail_group = ttk.Frame(self)
        fast = ttk.Label(group, text="Fast")
        fast.grid(row=0, column=0, padx=(0, px(self, XS)))
        self.detail_scale = ttk.Scale(group, from_=1, to=len(ohduck.DETAIL), length=px(self, 110),
                                      value=self.detail)
        self.detail_scale.grid(row=0, column=1)
        detailed = ttk.Label(group, text="Detailed")
        detailed.grid(row=0, column=2, padx=(px(self, XS), 0))
        self.detail_note = ttk.Label(group, style="Muted.TLabel")
        self.detail_note.grid(row=1, column=0, columnspan=3)
        self.detail_scale.bind("<ButtonPress-1>", lambda e: setattr(self, "_sliding", True),
                               add="+")
        self.detail_scale.bind("<ButtonRelease-1>", lambda e: self._detail_settled(), add="+")
        attach(helptext.SETTINGS["ohduck_detail"], fast, self.detail_scale, detailed,
               self.detail_note)
        self._show_detail()
        self.detail_scale.configure(command=self._detail_slid)

    def _build_busy(self):
        self.busy = ttk.Frame(self)
        self.busy.grid(row=2, column=0, sticky="ew", pady=(px(self, XS), 0))
        self.progress = ttk.Progressbar(self.busy, length=px(self, 260))
        self.progress.pack(side="left")
        self.status = ttk.Label(self.busy, style="Muted.TLabel")
        self.status.pack(side="left", padx=px(self, S))
        self.cancel_button = ttk.Button(self.busy, text="Cancel", style="Inline.TButton",
                                        command=self.cancel)
        self.cancel_button.pack(side="right")
        self.busy.grid_remove()

    def _build_empty(self):
        """With no search open: the two things OhDuck! is for, a card each, under the launch
        site, time and detail that both use."""
        self.empty = ttk.Frame(self)
        inner = ttk.Frame(self.empty)
        inner.place(relx=0.5, rely=0.4, anchor="center")
        inner.columnconfigure((0, 1), weight=1, uniform="card")
        self.shared = ttk.Frame(inner)
        self.shared.grid(row=0, column=0, columnspan=2, pady=(0, px(self, M)))
        self.before_card = self._card(inner, 0, "Before launch: prepare for launch day", (
            "Makes a search map for every way the recovery could fail, as a pack that opens on "
            "a phone with no network. Set the site and launch time first."))
        self.after_card = self._card(inner, 1, "After landing: where did it come down?", (
            "Say what happened and what you saw, and OhDuck! maps where each part most likely "
            "is, with the squares to search first."))
        wide = px(self, 640)
        ttk.Label(inner, style="Muted.TLabel", justify="center", wraplength=wide, text=(
            "It helps look for a rocket. It does not predict failures or say whether a flight is "
            "safe.")).grid(row=2, column=0, columnspan=2, pady=(px(self, L), 0))
        self.empty_note = ttk.Label(inner, style="Muted.TLabel", justify="center",
                                    wraplength=wide)
        self.empty_note.grid(row=3, column=0, columnspan=2, pady=px(self, S))

    def _card(self, master, column, title, text):
        """A card with a heading, a few lines on what it is for, and room for its buttons."""
        card = tk.Frame(master, highlightthickness=1, borderwidth=0)
        theme.paint(card, background="surface", highlightbackground="border",
                    highlightcolor="border")
        card.grid(row=1, column=column, sticky="nsew", padx=px(self, S))
        ttk.Label(card, text=title, style="Head.Card.TLabel").pack(
            anchor="w", padx=px(self, M), pady=(px(self, M), px(self, XS)))
        ttk.Label(card, text=text, style="Body.Card.TLabel", justify="left",
                  wraplength=px(self, 320)).pack(anchor="w", padx=px(self, M))
        card.buttons = tk.Frame(card)
        theme.paint(card.buttons, background="surface")
        card.buttons.pack(anchor="w", padx=px(self, M), pady=px(self, M))
        return card

    def _place_controls(self, in_row):
        """Put the controls in the row above an open search, or in the cards."""
        if self._controls_in_row == in_row:
            return
        self._controls_in_row = in_row
        moving = (self.use_button, self.open_button, self.site_label, self.site,
                  self.when_label, self.when, self.prepare_button, self.detail_group)
        for widget in moving:
            widget.pack_forget()
        gap = {name: px(self, size) for name, size in (("XS", XS), ("S", S), ("M", M), ("L", L))}
        if in_row:
            self.bar.grid()
            for widget, padx in ((self.use_button, (0, 0)), (self.open_button, (gap["S"], 0)),
                                 (self.site_label, (gap["M"], gap["XS"])), (self.site, (0, 0)),
                                 (self.when_label, (gap["M"], gap["XS"])), (self.when, (0, 0)),
                                 (self.prepare_button, (gap["M"], 0))):
                widget.pack(in_=self.bar, side="left", padx=padx)
            self.detail_group.pack(in_=self.bar, side="right", padx=(gap["M"], 0))
        else:
            self.bar.grid_remove()
            for widget, padx in ((self.site_label, (0, gap["XS"])), (self.site, (0, 0)),
                                 (self.when_label, (gap["M"], gap["XS"])), (self.when, (0, 0))):
                widget.pack(in_=self.shared, side="left", padx=padx)
            self.detail_group.pack(in_=self.shared, side="left", padx=(gap["L"], 0))
            self.prepare_button.pack(in_=self.before_card.buttons, side="left")
            self.use_button.pack(in_=self.after_card.buttons, side="left")
            self.open_button.pack(in_=self.after_card.buttons, side="left", padx=(gap["S"], 0))
        for widget in moving:
            widget.lift()

    def _build_marks(self):
        row = ttk.Frame(self.work)
        row.grid(row=0, column=0, sticky="ew", pady=(px(self, S), 0))
        label = ttk.Label(row, text="What happened")
        label.pack(side="left", padx=(0, px(self, XS)))
        self.case_box = ttk.Combobox(row, state="readonly", width=44)
        self.case_box.pack(side="left")
        self.case_box.bind("<<ComboboxSelected>>", self._case_picked)
        attach(helptext.SETTINGS["ohduck_case"], label, self.case_box)
        label = ttk.Label(row, text="With nothing open it")
        label.pack(side="left", padx=(px(self, M), px(self, XS)))
        self.fall_box = ttk.Combobox(row, state="readonly", width=16,
                                     values=[words for _, words in FALLS])
        self.fall_box.pack(side="left")
        self.fall_box.bind("<<ComboboxSelected>>", self._fall_picked)
        attach(helptext.SETTINGS["ohduck_fall"], label, self.fall_box)
        label = ttk.Label(row, text="My clock reads")
        label.pack(side="left", padx=(px(self, M), px(self, XS)))
        self.clock_value = ttk.Entry(row, width=7)
        self.clock_value.pack(side="left")
        self.clock_value.bind("<Return>", lambda e: self.set_clock())
        said = ttk.Label(row, text="s at")
        said.pack(side="left", padx=px(self, XS))
        self.clock_event = ttk.Combobox(row, state="readonly", width=8, values=("liftoff", "apogee"))
        self.clock_event.set("liftoff")
        self.clock_event.pack(side="left")
        set_button = ttk.Button(row, text="Set", style="Inline.TButton", command=self.set_clock)
        set_button.pack(side="left", padx=(px(self, XS), 0))
        attach(helptext.SETTINGS["ohduck_clock"], label, self.clock_value, self.clock_event,
               set_button)
        self.bias_row = ttk.Frame(self.work)
        self.bias_row.grid(row=1, column=0, sticky="w")
        self.bias_var = tk.BooleanVar()
        self.bias_box = ttk.Checkbutton(self.bias_row, variable=self.bias_var,
                                        command=self._bias_picked)
        self.bias_box.pack(side="left")
        attach(helptext.SETTINGS["ohduck_bias"], self.bias_box)

    def _build_map(self, parent):
        parent.rowconfigure(0, weight=1)
        parent.columnconfigure(0, weight=1)
        self.map = MapView(parent, self.pick_point)
        self.map.grid(row=0, column=0, sticky="nsew", padx=(0, px(self, S)))
        self.map.add_expand("Search map")
        row = ttk.Frame(parent)
        row.grid(row=1, column=0, sticky="ew")
        self.squares_var = tk.BooleanVar(value=True)
        self.dots_var = tk.BooleanVar(value=False)
        self.aerial_var = tk.BooleanVar(value=False)
        for text, variable, key in (("Search squares", self.squares_var, "ohduck_squares"),
                                    ("Runs", self.dots_var, "ohduck_dots")):
            box = ttk.Checkbutton(row, text=text, variable=variable, command=self._draw_map)
            box.pack(side="left", padx=(0, px(self, M)))
            attach(helptext.SETTINGS[key], box)
        self.aerial_box = ttk.Checkbutton(row, text="Aerial photo", variable=self.aerial_var,
                                          command=self._draw_map)
        attach(helptext.SETTINGS["ohduck_aerial"], self.aerial_box)
        ttk.Button(row, text="Fit", style="Inline.TButton", command=self.map.fit).pack(side="right")
        self.parts_row = ttk.Frame(parent)  # its own line, shown when there are parts to switch
        row = ttk.Frame(parent)
        row.grid(row=3, column=0, sticky="ew")
        self.point = ttk.Label(row, text="Click the map for the position of a point.",
                               style="Muted.TLabel")
        self.point.pack(side="left")
        self.copy_point = ttk.Button(row, text="Copy", style="Inline.TButton",
                                     command=self._copy_point)
        caveats = ttk.Label(parent, text=CAVEATS, style="Muted.TLabel")
        caveats.grid(row=4, column=0, sticky="w")
        attach(" ".join(offlinepage.CAVEATS), caveats)

    def _build_editor(self, side):
        box = ttk.LabelFrame(side, text="The event picked on the timeline", padding=px(self, S))
        box.grid(row=0, column=0, sticky="ew", padx=(0, px(self, XS)), pady=(0, px(self, S)))
        box.columnconfigure(0, weight=1)
        self.editor = box
        self.event_name = ttk.Label(box, style="Heading.TLabel", wraplength=px(self, 290))
        self.event_name.grid(row=0, column=0, sticky="w")
        done = ttk.Button(box, text="Done", style="Inline.TButton", command=self.close_event)
        done.grid(row=0, column=1, sticky="ne")
        self.event_hint = ttk.Label(box, style="Muted.TLabel", wraplength=px(self, 350),
                                    justify="left")
        self.event_hint.grid(row=1, column=0, columnspan=2, sticky="w")
        self.state_var = tk.StringVar()
        self.state_frame = ttk.Frame(box)
        self.state_frame.grid(row=2, column=0, sticky="w")
        self.state_buttons = {}
        for i, (state, words) in enumerate(STATES):
            button = ttk.Radiobutton(self.state_frame, text=words, value=state,
                                     variable=self.state_var, command=self._state_picked)
            button.grid(row=i, column=0, sticky="w")
            self.state_buttons[state] = button
        details = self.details = ttk.Frame(box)
        details.grid(row=3, column=0, sticky="w", pady=(px(self, XS), 0))
        self.how_var = tk.StringVar(value="time")
        self.how_frame = ttk.Frame(details)
        self.how_frame.grid(row=0, column=0, columnspan=3, sticky="w")
        self.how_buttons = {}
        for column, (how, words) in enumerate((("time", "at a time"), ("height", "at a height"),
                                               ("apogee", "at apogee"))):
            button = ttk.Radiobutton(self.how_frame, text=words, value=how, variable=self.how_var,
                                     command=self._how_picked)
            button.grid(row=0, column=column, padx=(0, px(self, S)))
            self.how_buttons[how] = button
        self.entries = {}
        for row, (key, words) in enumerate((("value", "Time (s)"), ("spread", "Give or take"),
                                            ("drag", "Drag left (%)")), start=1):
            label = ttk.Label(details, text=words)
            entry = ttk.Entry(details, width=9)
            label.grid(row=row, column=0, sticky="w")
            entry.grid(row=row, column=1, sticky="w", padx=(px(self, S), 0), pady=1)
            entry.bind("<Return>", lambda e: self.apply_mark())
            self.entries[key] = (label, entry)
            if key == "drag":
                attach(helptext.SETTINGS["ohduck_drag"], label, entry)
            elif key == "spread":
                attach(helptext.SETTINGS["ohduck_spread"], label, entry)
        self.takes_label = ttk.Label(details, text="Parachutes went with")
        self.takes = ttk.Combobox(details, state="readonly", width=12,
                                  values=("not known", "the body", "the nose"))
        self.takes_label.grid(row=4, column=0, sticky="w")
        self.takes.grid(row=4, column=1, sticky="w", padx=(px(self, S), 0), pady=1)
        self.takes.bind("<<ComboboxSelected>>", lambda e: self.apply_mark())
        attach(helptext.SETTINGS["ohduck_takes"], self.takes_label, self.takes)
        self.apply_button = ttk.Button(details, text="Apply", command=self.apply_mark)
        self.apply_button.grid(row=5, column=1, sticky="w", padx=(px(self, S), 0),
                               pady=(px(self, XS), 0))

    def _build_seen(self, side):
        box = ttk.LabelFrame(side, text="What was seen", padding=px(self, S))
        box.grid(row=2, column=0, sticky="ew", padx=(0, px(self, XS)), pady=(px(self, S), 0))
        box.columnconfigure(0, weight=1)
        self.seen = Table(box, ("What", "Reading"), widths=(150, 190), height=2)
        self.seen.grid(row=1, column=0, sticky="ew", pady=(px(self, XS), 0))
        self.seen.tree.bind("<Double-1>", lambda e: self.edit_observation())
        self.seen.tree.bind("<Delete>", lambda e: self.remove_observation())
        row = ttk.Frame(box)
        row.grid(row=0, column=0, sticky="w")
        add = ttk.Button(row, text="Add…", command=self.add_observation)
        add.pack(side="left")
        attach(helptext.SETTINGS["ohduck_observations"], add)
        ttk.Button(row, text="Edit…", command=self.edit_observation).pack(
            side="left", padx=px(self, XS))
        ttk.Button(row, text="Remove", command=self.remove_observation).pack(side="left")

    def _build_results(self, side):
        box = ttk.LabelFrame(side, text="Where to look", padding=px(self, S))
        box.grid(row=1, column=0, sticky="ew", padx=(0, px(self, XS)))
        box.columnconfigure(0, weight=1)
        self.notes = Note(box, height=3, warning=True, auto_bar=True)
        self.notes.grid(row=0, column=0, sticky="ew", pady=(0, px(self, XS)))
        self.notes.grid_remove()
        self.results = Table(box, ("Part", "Most likely", "From the pad"), widths=(88, 112, 140),
                             height=1)
        self.results.grid(row=1, column=0, sticky="ew")
        self.results.tree.bind("<<TreeviewSelect>>", self._result_picked)
        self.order = Note(box, height=7, auto_bar=True)
        self.order.grid(row=2, column=0, sticky="ew", pady=(px(self, XS), 0))
        row = ttk.Frame(box)
        row.grid(row=3, column=0, sticky="w", pady=(px(self, XS), 0))
        ttk.Button(row, text="Copy position", command=self._copy_result).pack(side="left")
        self.suggest = ttk.Label(box, wraplength=px(self, 350), justify="left")
        self.suggest.grid(row=4, column=0, sticky="w", pady=(px(self, XS), 0))

    # --- showing ---------------------------------------------------------------

    def _show_state(self):
        """The message or the search, and which buttons work."""
        loaded = self.search is not None and self.search.timeline is not None
        self._place_controls(loaded)
        if loaded:
            self.empty.grid_remove()
            self.work.grid(row=3, column=0, sticky="nsew")
            self.head.grid()
        else:
            self.work.grid_remove()
            self.head.grid_remove()
            self.empty.grid(row=3, column=0, sticky="nsew")
        running = self.task is not None or self.job is not None
        ready = loaded and self.search.record is not None and bool(self.search.spots)
        for button, on in ((self.use_button, self.job is None), (self.open_button, self.job is None),
                           (self.prepare_button, not running),
                           (self.view_button, ready and not running),
                           (self.export_button, ready and not running),
                           (self.incident_button, ready and not running)):
            button.state(["!disabled"] if on else ["disabled"])

    # --- how much detail -------------------------------------------------------------

    def _stages(self):
        """The stages of the design searched for, or else of the one open in Set up."""
        if self.search is not None:
            return self.search.vehicle.n_stages
        design = self.app.design
        return design.vehicle.n_stages if design is not None and design.vehicle else 1

    def _show_detail(self):
        """What the slider comes to, in runs."""
        stages = self._stages()
        live, _ = searchday.live_runs(stages, self.detail)
        pack = searchpack.scaled(searchpack.PACK_RUNS.get(stages, 200), self.detail)
        self.detail_note.configure(text=f"{about(live)} runs a search, {pack:,} a pack case")

    def _detail_slid(self, value):
        """The slider moved: it stops only at the levels on offer."""
        level = min(max(int(round(float(value))), 1), len(ohduck.DETAIL))
        if abs(float(value) - level) > 1e-6:
            self.detail_scale.set(level)
        if level == self.detail:
            return
        self.detail = level
        prefs.save(search_detail=level)
        self._show_detail()
        if not self._sliding:  # the keyboard, or the program: no release to wait for
            if self._detail_after is not None:
                self.after_cancel(self._detail_after)
            self._detail_after = self.after(500, self._detail_settled)

    def _detail_settled(self):
        """The slider has come to rest: fly what is shown again with that many runs."""
        self._sliding = False
        self._detail_after = None
        search = self.search
        if search is None or search.detail == self.detail:
            return
        if self.task is not None and self.task.done == self._opened:
            return  # the search being set up takes the level when it is ready
        search.set_detail(self.detail)
        if search.timeline is not None:
            self._changed()

    def refresh(self):
        """The tab has come to the front."""
        self._show_detail()
        design = self.app.design
        if self.search is None:
            self.empty_note.configure(
                text="Open a design in Set up first, or open a search pack."
                if design is None or design.vehicle is None else
                f"Press Search for this design to search for {design.vehicle.rocket.name}.")

    def _title(self):
        search = self.search
        source = "Search pack" if search.pack else "Searching"
        self.heading.configure(text=f"{source}: {search.name}")
        site = (searchpack.site_text(search.site) if search.site
                else "no launch site set: positions are from the pad")
        launch = f"launch {search.when}" if search.when else ""
        self.subtitle.configure(text="  ·  ".join(filter(None, (site, launch))))

    def _draw_all(self):
        self._draw_timeline()
        self._show_editor()
        self._show_marks_row()
        self._show_observations()
        self._show_results()
        self._draw_map()
        self._show_state()

    def _flown_timeline(self):
        search = self.search
        if search.record is None:
            return search.timeline
        return timeline.build(search.vehicle, search.record)

    def _draw_timeline(self):
        search = self.search
        self.timeline.show(search.timeline, self._flown_timeline(), search.marks, search.offset,
                           self.selected)

    def _show_marks_row(self):
        search = self.search
        names = [case.name for case in search.cases]
        preset = search.preset()
        self.case_box.configure(values=names)
        self.case_box.set(preset.name if preset is not None else AS_DESCRIBED)
        self.fall_box.set(dict(FALLS)[search.fall])
        learned = search.learned()
        if learned is None:
            self.bias_row.grid_remove()
        else:
            shift, turn, count = learned
            self.bias_box.configure(text=(
                f"Apply the wind correction from {count} past find{'s' if count != 1 else ''} "
                f"here ({shift:+.1f} m/s, {turn:+.0f}°)"))
            self.bias_var.set(search.use_bias)
            self.bias_row.grid()

    def _show_observations(self):
        search = self.search
        chosen = self.seen.selected()
        self.seen.tree.configure(height=min(max(len(search.observations), 2), 6))
        self.seen.fill(search.observation_text(item) for item in search.observations)
        if chosen is not None:
            self.seen.select(min(chosen, len(search.observations) - 1))

    def _show_results(self):
        search = self.search
        spots = search.spots
        if spots and self.body not in [s.body for s in spots]:
            self.body = spots[0].body
        rows = []
        for spot in spots:
            words = offlinepage.position(search.site, *spot.mode)
            away = f"{offlinepage.distance_text(spot.distance)}, {spot.bearing:03.0f}°"
            rows.append((spot.name, words["ref"] or words["latlon"] or away, away))
        self.results.tree.configure(height=min(max(len(rows), 1), 4))
        self.results.fill(rows)
        index = next((i for i, s in enumerate(spots) if s.body == self.body), None)
        if index is not None:
            self.results.select(index)
        self._show_order()
        self._show_parts()
        doubts = [] if search.record is None else search.doubts()
        note = "" if search.record is None else search.case_note()
        if self.search.record is not None and not spots:
            doubts.insert(0, "No run came down: check what is marked.")
        text = "\n".join(doubts + ([note] if note else []))
        if text:
            self.notes.set(text)
            self.notes.grid()
        else:
            self.notes.grid_remove()

    def _show_order(self):
        search = self.search
        spot = next((s for s in search.spots if s.body == self.body), None)
        if spot is None:
            self.order.set("")
            return
        words = offlinepage.position(search.site, *spot.mode)
        lines = [f"{spot.name}: down after {offlinepage.duration(spot.time)} at about "
                 f"{spot.rate:.0f} m/s. 80 % within {spot.areas[0.8] / 1e4:.1f} ha."]
        if words["latlon"]:
            lines.append(words["latlon"])
        if spot.share < 0.99:
            lines.append(f"It comes down on its own in {100 * spot.share:.0f} % of runs.")
        lines.append(f"Search these {spot.square:.0f} m squares first:")
        lines += [f"  {i}. {q.reference}   {100 * q.share:.0f} %"
                  for i, q in enumerate(spot.squares[:8], start=1)]
        self.order.set("\n".join(lines))

    def _show_parts(self):
        """A box for each part on the map, to switch it off."""
        spots = self.search.spots
        names = [(s.body, s.name) for s in spots]
        if names == getattr(self, "_part_names", None):
            return
        self._part_names = names
        for child in self.parts_row.winfo_children():
            child.destroy()
        if len(names) < 2:
            self.parts_row.grid_remove()
            return
        self.parts_row.grid(row=2, column=0, sticky="w")
        for body, name in names:
            variable = tk.BooleanVar(value=body not in self.hidden)
            box = ttk.Checkbutton(self.parts_row, text=name, variable=variable,
                                  command=lambda b=body, v=variable: self._show_part(b, v.get()))
            box.variable = variable
            box.pack(side="left", padx=(0, px(self, S)))

    def _show_part(self, body, shown):
        if shown:
            self.hidden.discard(body)
        else:
            self.hidden.add(body)
        self._draw_map()

    def _scene(self):
        search = self.search
        count = len(search.planned.bodies)
        marks = []
        for item in search.observations:
            kind = item["kind"]
            if kind == searchday.GPS:
                marks.append(("gps", item["east"], item["north"], "GPS fix", None))
            elif kind == "lost_sight":
                marks.append(("sight", item["east"], item["north"], "", item["bearing"]))
            elif kind == "found":
                body = item.get("body", 0)
                marks.append(("found", item["east"], item["north"],
                              f"{search.planned.bodies[body]} found",
                              offlinepage.colour(body, count)))
            elif kind == "other_landing":
                marks.append(("other", item["east"], item["north"], "other rocket", None))
        if self.picked is not None:
            marks.append(("picked", *self.picked, "", None))
        return {"spots": [(s, offlinepage.colour(s.body, count)) for s in search.spots
                          if s.body not in self.hidden],
                "selected": self.body, "squares": self.squares_var.get(),
                "dots": self.dots_var.get(), "marks": marks}

    def _aerial(self):
        site = self.search.site
        if not hasattr(self, "_aerials"):
            self._aerials = {}
        if site not in self._aerials:
            try:
                self._aerials[site] = siteimage.load(site) if site else None
            except (OSError, ValueError, KeyError):
                self._aerials[site] = None
        return self._aerials[site]

    def _draw_map(self):
        if self.search is None:
            return
        aerial = self._aerial()
        if aerial is None:
            self.aerial_box.pack_forget()
        else:
            self.aerial_box.pack(side="left", padx=(0, px(self, M)))
        message = ""
        if self.task is not None and self._flown != self.search.flight_key():
            message = "Flying what is marked: the map still shows the last one."
        self.map.show(self._scene(), self.search.base,
                      aerial if self.aerial_var.get() else None, self._refit, message)
        self._refit = False

    # --- getting a search ---------------------------------------------------------

    def _run_options(self, folder, pack=False):
        """The arguments for the design open in Set up, or None (the reason has been told)."""
        design = self.app.design
        design.reload_if_changed()
        if design.vehicle is None:
            messagebox.showinfo("No design", "Open a design that loads without errors in Set up "
                                             "first.", parent=self)
            self.app.show_design()
            return None
        form = self.app.form()
        try:
            arguments = jobs.run_arguments(design.path, design.motor_paths, form, folder)
            arguments = with_site(arguments, self.site.get())
            arguments = search_arguments(arguments, form, self.when.get().strip(), pack)
            args = jobs.parse_options(arguments)
        except ValueError as exc:
            messagebox.showerror("Check the settings", str(exc), parent=self)
            return None
        fresh = forecast_age.ask(self, args, design.vehicle.rocket)
        if fresh is None:
            return None  # the run was called off
        if fresh:
            arguments.append("--weather-refresh")
            args.weather_refresh = True
        return arguments, args

    def _folder(self, name):
        return os.path.join(jobs.RESULTS, safe_name(name))

    def use_design(self):
        design = self.app.design
        stem = pathlib.Path(design.path).stem if design.path else "rocket"
        folder = os.path.join(self._folder(stem), "search")
        found = self._run_options(folder)
        if found is None:
            return
        _, args = found
        when = self.when.get().strip()
        when = f"{when} UTC" if when else ""

        def work(progress, say):
            return searchday.Search.from_design(args, folder, stem, when, say, progress)

        self._start("Setting up the search", work, self._opened)

    def open_pack(self):
        path = filedialog.askopenfilename(
            parent=self, title="Open a search pack", initialdir=jobs.RESULTS,
            filetypes=[("Search pack", searchpack.PACK), ("All files", "*.*")])
        if path:
            self.load_pack(path)

    def load_pack(self, path):
        detail = self.detail
        self._start("Opening the search pack",
                    lambda progress, say: searchday.Search.from_pack(path, detail), self._opened)

    def _opened(self, search):
        search.set_detail(self.detail)  # it may have been moved while this was being set up
        self.search = search
        self._show_detail()
        self.selected, self.body, self.picked = None, 0, None
        self.hidden = set()
        self._part_names = None
        self._flown, self._refit = None, True
        self.clock_value.delete(0, "end")
        self.clock_event.set("liftoff")
        self.copy_point.pack_forget()
        self.point.configure(text="Click the map for the position of a point.")
        self.suggest.configure(text="")
        self._title()
        if search.pack and search.record is not None:
            self._flown = search.flight_key()
            self._draw_all()
            self._ask_suggestions()
        else:
            self._changed()

    # --- flying what is marked -------------------------------------------------------

    def _changed(self):
        """Something was marked or seen: fly what is needed, or only weigh the runs again."""
        search = self.search
        key = search.flight_key()
        if key == self._flown and search.record is not None:
            search.reweigh()
            self._draw_all()
            self._more()
            return
        if search.pack and search.pack_record() is not None:
            self._stop()
            search.fly()
            self._flown = key
            self._draw_all()
            self._more()
            return
        copy = search.snapshot()

        def work(progress, say):
            if copy.pack_record() is None:
                say("Flying what is marked")
            copy.fly(progress)
            copy.ensure_base(say)
            return copy

        def done(result):
            if self.search is not search:
                return
            search.take(result)
            self._flown = key
            self._draw_all()
            self._more()

        self._start("Flying what is marked", work, done)
        self._draw_all()

    def _more(self):
        """Where few runs match what was seen, fly more near those that do."""
        search = self.search
        if not search.needs_more():
            self._ask_suggestions()
            return
        copy = search.snapshot()
        key = search.seen_key()

        def work(progress, say):
            say("Flying more runs near the ones that match")
            copy.fly_more(progress)
            return copy

        def done(result):
            if self.search is search and search.seen_key() == key:
                search.take_more(result)
                self._draw_all()
                self._ask_suggestions()

        self._start("Flying more runs near the ones that match", work, done)

    def _ask_suggestions(self):
        """What else would narrow it down, worked out out of the way."""
        search = self.search
        self.suggest.configure(text="")
        if search.record is None or not search.spots:
            return
        copy = search.snapshot()
        key = search.seen_key()
        if self.side is not None:
            self.side.cancelled = True

        def done(ranked):
            if self.search is not search or search.seen_key() != key or not ranked:
                return
            bodies = search.planned.bodies
            lines = []
            for kind, body, share in ranked[:3]:
                name = (f"finding the {bodies[body].lower()}" if kind == "found"
                        else evidence.NAMES[kind][0].lower() + evidence.NAMES[kind][1:])
                lines.append(f"• {name}: about {100 * (1 - share):.0f} % smaller")
            self.suggest.configure(text="What would narrow it down most:\n" + "\n".join(lines))

        self.side = _Task("suggestions", lambda progress, say: copy.suggestions(), done)
        self._poll_soon()

    # --- the background -----------------------------------------------------------

    def _start(self, label, work, done):
        self._stop()
        self.task = _Task(label, work, done)
        self.busy.grid()
        self.progress.configure(mode="indeterminate", value=0)
        self.progress.start(15)
        self.status.configure(text=f"{label}…")
        self.cancel_button.state(["!disabled"])
        self._show_state()
        self._poll_soon()

    def _stop(self):
        """Give up the task running, if any: its result is not wanted."""
        if self.task is not None:
            self.task.cancelled = True
            self.task = None
            self._idle()

    def _idle(self):
        self.progress.stop()
        self.busy.grid_remove()
        self._show_state()

    def _poll_soon(self):
        if self._polling is None:
            self._polling = self.after(100, self._poll)

    def _poll(self):
        self._polling = None
        task = self.task
        if task is not None:
            self._report(task)
            if not task.result.empty():
                outcome, value = task.result.get()
                self.task = None
                self._idle()
                if outcome != "cancelled" and time.monotonic() - task.started > 20:
                    self.app.alert_done()  # a long search: say so if the window is behind
                if outcome == "done":
                    task.done(value)
                elif outcome == "error":
                    self._failed(value)
        side = self.side
        if side is not None and not side.result.empty():
            outcome, value = side.result.get()
            self.side = None
            if outcome == "done":
                side.done(value)
        if self.task is not None or self.side is not None:
            self._poll_soon()

    def _report(self, task):
        if task.progress:
            done, total = task.progress
            if str(self.progress.cget("mode")) != "determinate":
                self.progress.stop()
                self.progress.configure(mode="determinate")
            self.progress.configure(maximum=total, value=done)
            left = jobs.time_left(done, total, time.monotonic() - task.started)
            self.status.configure(text=f"{task.said}: {left}" if left else task.said)
        else:
            if str(self.progress.cget("mode")) != "indeterminate":
                self.progress.configure(mode="indeterminate")
                self.progress.start(15)
            self.status.configure(text=f"{task.said}…")

    def _failed(self, message):
        self._flown = None
        if self.search is not None:
            self._draw_all()
        messagebox.showerror("OhDuck could not do that", message, parent=self)

    def cancel(self):
        if self.job is not None:
            self.job.cancel()
        self._stop()
        if self.search is not None:
            self._draw_all()

    # --- marking ------------------------------------------------------------------

    def pick_event(self, key):
        self.selected = key
        self._show_editor()

    def close_event(self):
        self.selected = None
        self._draw_timeline()
        self._show_editor()

    def _device(self, key):
        kind, _, number = key.partition(":")
        if kind != "deploy":
            return None
        return self.search.vehicle.rocket.recovery[int(number)]

    def drag_event(self, key, seconds):
        """An event dragged along the timeline to another moment."""
        search = self.search
        self.selected = key
        mark = search.marks.get(key)
        drag = mark.drag if mark is not None else 1.0
        takes = mark.takes if mark is not None else "either"
        device = self._device(key)
        if device is not None and device.deploy_event == "altitude":
            height = self._flown_timeline().height_at(seconds)
            search.marks[key] = ohduck.Mark(ohduck.MOVED, altitude=round(max(height, 1.0)),
                                            drag=drag)
        else:
            search.marks[key] = ohduck.Mark(ohduck.MOVED, time=round(seconds + search.offset, 1),
                                            drag=drag, takes=takes)
        self._changed()
        self._draw_timeline()
        self._show_editor()

    def _show_editor(self):
        search = self.search
        key = self.selected
        details = self.details
        event = None if key is None else self.timeline.event(key)
        if event is None:
            self.editor.grid_remove()
            return
        self.editor.grid()
        mark = search.marks.get(key)
        state = mark.state if mark is not None else ohduck.PLANNED
        self.event_name.configure(text=event.label)
        self.event_hint.configure(text=self._hint(event))
        if not event.states:
            self.state_frame.grid_remove()
            details.grid_remove()
            return
        self.state_frame.grid()
        self.state_var.set(state)
        cord = event.kind == "cord"
        words = {ohduck.FAILED: "Broke" if cord else
                 "Did not open" if event.kind == "deploy" else "Did not happen",
                 ohduck.MOVED: "Broke at a known moment" if cord else "Happened at another moment",
                 ohduck.PLANNED: "Held" if cord else "As planned"}
        for name, button in self.state_buttons.items():
            button.configure(text=words.get(name, dict(STATES)[name]))
            if name == ohduck.PLANNED or name in event.states:
                button.grid()
            else:
                button.grid_remove()
        self._show_details(event, mark, state)

    def _hint(self, event):
        search = self.search
        status = search.timeline.status(search.marks).get(event.key)
        if status in ("dead", "maybe"):
            waits = [search.timeline[k].label for k in event.needs if k in search.timeline]
            can = "cannot happen" if status == "dead" else "may not happen"
            return f"It {can}: it waits for {' or '.join(waits) or 'something that failed'}."
        if not event.states:
            return "Shown for reference: it follows from what happens before it."
        if event.kind == "cord":
            return "The cord between the body and the nose cone."
        planned = event.time
        if math.isfinite(planned):
            return f"Planned {planned:.1f} s after liftoff, {max(event.altitude, 0):.0f} m up."
        return ""

    def _show_details(self, event, mark, state):
        device = self._device(event.key)
        moved = state == ohduck.MOVED
        damaged = state == ohduck.DAMAGED
        cord = event.kind == "cord" and state != ohduck.PLANNED
        if not (moved or damaged or cord):
            self.details.grid_remove()
            return
        self.details.grid()
        for widget in (self.how_frame, *self.entries["value"], *self.entries["spread"],
                       *self.entries["drag"], self.takes_label, self.takes):
            widget.grid_remove()
        if moved:
            self.how_frame.grid()
            for how in ("height", "apogee"):
                if how == "height" and event.kind != "deploy":
                    self.how_buttons[how].grid_remove()
                elif how == "apogee" and event.kind not in ("deploy", "cord"):
                    self.how_buttons[how].grid_remove()
                else:
                    self.how_buttons[how].grid()
            how = "time"
            if mark is not None and mark.at_apogee:
                how = "apogee"
            elif mark is not None and mark.altitude is not None:
                how = "height"
            elif (mark is None or mark.time is None) and device is not None \
                    and device.deploy_event == "altitude":
                how = "height"
            self.how_var.set(how)
            self._fill_moved(event, mark, how)
        if damaged or (moved and event.kind == "deploy"):
            label, entry = self.entries["drag"]
            label.grid()
            entry.grid()
            drag = mark.drag if mark is not None and mark.drag < 1 else (0.5 if damaged else 1.0)
            entry.delete(0, "end")
            entry.insert(0, f"{100 * drag:.0f}")
        if cord:
            self.takes_label.grid()
            self.takes.grid()
            takes = mark.takes if mark is not None else "either"
            self.takes.set({"either": "not known", "body": "the body", "nose": "the nose"}[takes])
        if moved or damaged:
            self.apply_button.grid()
        else:
            self.apply_button.grid_remove()

    def _fill_moved(self, event, mark, how):
        search = self.search
        label, entry = self.entries["value"]
        spread_label, spread = self.entries["spread"]
        entry.delete(0, "end")
        spread.delete(0, "end")
        if how == "apogee":
            for widget in (label, entry, spread_label, spread):
                widget.grid_remove()
            return
        for widget in (label, entry, spread_label, spread):
            widget.grid()
        flown = self._flown_timeline()
        ran = flown[event.key] if event.key in flown else event

        def known(first, second):  # what did not happen in these runs has no time of its own
            return first if math.isfinite(first) else second

        if how == "height":
            label.configure(text="Height (m)")
            spread_label.configure(text="Give or take (m)")
            value = (mark.altitude if mark is not None and mark.altitude is not None
                     else known(ran.altitude, event.altitude))
        else:
            label.configure(text="Time (s)" + (" on your clock" if search.offset else ""))
            spread_label.configure(text="Give or take (s)")
            if mark is not None and mark.time is not None:
                value = mark.time
            else:
                value = known(ran.time, event.time) + search.offset
        if math.isfinite(value):
            entry.insert(0, f"{value:.0f}" if how == "height" else f"{value:.1f}")
        if mark is not None and mark.spread is not None:
            spread.insert(0, f"{mark.spread:g}")

    def _how_picked(self):
        if self.selected is not None and self.selected in self.search.timeline:
            self._fill_moved(self.search.timeline[self.selected],
                             self.search.marks.get(self.selected), self.how_var.get())

    def _state_picked(self):
        key, state = self.selected, self.state_var.get()
        search = self.search
        if key is None:
            return
        event = search.timeline[key]
        if state == ohduck.PLANNED:
            if search.marks.pop(key, None) is None:
                self._show_details(event, None, state)
                return
        elif state in (ohduck.FAILED, ohduck.UNKNOWN):
            search.marks[key] = ohduck.Mark(state, takes=self._takes())
        else:  # more is needed first: Apply makes the mark
            self._show_details(event, search.marks.get(key), state)
            return
        self._changed()
        self._show_details(event, search.marks.get(key), state)

    def _takes(self):
        return {"the body": "body", "the nose": "nose"}.get(self.takes.get(), "either")

    def _number(self, key, name, low, high, required=True):
        text = self.entries[key][1].get().strip()
        if not text:
            if required:
                raise ValueError(f"{name}: fill this in")
            return None
        try:
            value = float(text)
        except ValueError:
            raise ValueError(f"{name}: '{text}' is not a number") from None
        if not low <= value <= high:
            raise ValueError(f"{name}: must be between {low:g} and {high:g}")
        return value

    def apply_mark(self):
        key, state = self.selected, self.state_var.get()
        search = self.search
        if key is None or key not in search.timeline:
            return
        event = search.timeline[key]
        old = search.marks.get(key)
        try:
            mark = ohduck.Mark(state)
            if event.kind == "cord":
                mark.takes = self._takes()
            if state == ohduck.MOVED:
                how = self.how_var.get()
                if how == "apogee":
                    mark.at_apogee = True
                elif how == "height":
                    mark.altitude = self._number("value", "Height", 0, 100000)
                    mark.spread = self._number("spread", "Give or take", 0, 10000, False)
                else:
                    mark.time = self._number("value", "Time", 0, 7200)
                    mark.spread = self._number("spread", "Give or take", 0, 600, False)
            if state == ohduck.DAMAGED or (state == ohduck.MOVED and event.kind == "deploy"):
                mark.drag = self._number("drag", "Drag left", 1, 100) / 100
        except ValueError as exc:
            messagebox.showerror("Check what is typed", str(exc), parent=self)
            return
        if old is not None and old.to_dict() == mark.to_dict():
            return
        search.marks[key] = mark
        self._changed()
        self._show_details(event, mark, state)

    def _case_picked(self, event=None):
        self.case_box.selection_clear()
        index = self.case_box.current()
        if index < 0:
            return
        self.search.set_case(self.search.cases[index])
        self.selected = None
        self._changed()
        self._draw_timeline()
        self._show_editor()

    def _fall_picked(self, event=None):
        self.fall_box.selection_clear()
        self.search.fall = FALLS[self.fall_box.current()][0]
        self._changed()

    def set_clock(self):
        text = self.clock_value.get().strip()
        search = self.search
        if not text:
            anchor = None
        else:
            try:
                value = float(text)
            except ValueError:
                messagebox.showerror("Check the clock", f"'{text}' is not a number of seconds",
                                     parent=self)
                return
            anchor = (self.clock_event.get(), value)
        if anchor == search.anchor:
            return
        search.anchor = anchor
        self._changed()
        self._draw_timeline()
        self._show_editor()

    def _bias_picked(self):
        self.search.use_bias = self.bias_var.get()
        self._changed()

    # --- what was seen ----------------------------------------------------------------

    def add_observation(self, item=None):
        item = ObservationDialog(self, self.search, item, self.picked).wait()
        if item is None:
            return
        search = self.search
        if item["kind"] == searchday.GPS:  # there is only one last fix
            search.observations = [o for o in search.observations if o["kind"] != searchday.GPS]
        search.observations.append(item)
        self._changed()

    def edit_observation(self):
        index = self.seen.selected()
        if index is None:
            return
        item = ObservationDialog(self, self.search, self.search.observations[index],
                                 self.picked).wait()
        if item is not None:
            self.search.observations[index] = item
            self._changed()

    def remove_observation(self):
        index = self.seen.selected()
        if index is None:
            return
        del self.search.observations[index]
        self._changed()

    # --- the map ---------------------------------------------------------------------

    def pick_point(self, east, north):
        self.picked = (float(east), float(north))
        words = offlinepage.position(self.search.site, east, north)
        self.point.configure(text="  ·  ".join(filter(None, (words["ref"], words["latlon"],
                                                            words["away"]))))
        self.copy_point.pack(side="left", padx=(px(self, S), 0))
        self._draw_map()

    def _copy(self, east, north):
        words = offlinepage.position(self.search.site, east, north)
        text = "  ".join(filter(None, (words["ref"], words["latlon"]))) or words["away"]
        self.clipboard_clear()
        self.clipboard_append(text)

    def _copy_point(self):
        if self.picked is not None:
            self._copy(*self.picked)

    def _copy_result(self):
        spot = next((s for s in self.search.spots if s.body == self.body), None)
        if spot is not None:
            self._copy(*spot.mode)

    def _result_picked(self, event=None):
        index = self.results.selected()
        if index is None or self.search is None or index >= len(self.search.spots):
            return
        body = self.search.spots[index].body
        if body != self.body:
            self.body = body
            self._show_order()
            self._draw_map()

    # --- taking it away ------------------------------------------------------------

    def export(self):
        folder = self._folder(self.search.name)
        os.makedirs(folder, exist_ok=True)
        folder = filedialog.askdirectory(parent=self, title="Folder for the search map",
                                         initialdir=folder)
        if not folder:
            return
        folder = os.path.normpath(folder)
        if os.path.exists(os.path.join(folder, searchpack.PAGE)) and not messagebox.askyesno(
                "Replace the map?", f"{folder}\nalready holds a search map. Replace it?",
                parent=self, default="no"):
            return
        copy = self.search.snapshot()

        def work(progress, say):
            say("Writing the maps")
            return copy.export(folder, say)

        def done(page):
            if messagebox.askyesno("Search map saved", f"{page}\n\nCopy it to a phone to use it "
                                   "with no network. Open it now?", parent=self):
                webbrowser.open(pathlib.Path(page).as_uri())

        self._start("Writing the maps", work, done)

    def incident(self):
        copy = self.search.snapshot()
        root = self._folder(copy.name)

        def work(progress, say):
            say("Saving the incident record")
            return copy.save_incident(root, say)

        def done(folder):
            found = any(o["kind"] == "found" for o in copy.observations)
            extra = ("\n\nThe wind your find points to is remembered for this site." if found
                     else "\n\nAdd where each part was found, and save again, to keep that too.")
            self._show_marks_row()
            messagebox.showinfo("Incident record saved", folder + extra, parent=self)

        self._start("Saving the incident record", work, done)

    def view_best(self):
        copy = self.search.snapshot()

        def work(progress, say):
            say("Flying the run that fits best")
            flight = copy.best_flight()
            land = None
            if copy.site:
                try:
                    land = terrain.fetch(copy.site, terrain.needed_half(flight), say=say)
                except (ValueError, OSError):
                    land = copy.ground  # no pictures to be had: the heights alone
            return flight, land

        def done(result):
            flight, land = result
            self.app.animation.show_flight(flight, copy.vehicle, land,
                                           f"{copy.name}: {copy.case().name}")
            self.app.show_animation()

        self._start("Flying the run that fits best", work, done)

    # --- the search pack -------------------------------------------------------------

    def prepare(self):
        """Make the search pack for the design open in Set up (the command line's work, in
        its own process)."""
        design = self.app.design
        stem = pathlib.Path(design.path).stem if design.path else "rocket"
        folder = self._folder(stem)
        found = self._run_options(folder, pack=True)
        if found is None:
            return
        arguments, _ = found
        if not self.when.get().strip() and not messagebox.askyesno(
                "No launch time", "No launch time is set, so the pack uses the weather set in "
                "Set up. For the forecast of the day, type the launch time first.\n\nMake it "
                "anyway?", parent=self):
            return
        pack = os.path.join(folder, "search_pack")
        if os.path.exists(os.path.join(pack, searchpack.PACK)) and not messagebox.askyesno(
                "Replace the search pack?", f"{pack}\nalready holds a search pack. Replace it?",
                parent=self, default="yes"):
            return
        self._stop()
        self._lines = []
        try:
            self.job = jobs.Job(arguments)
        except OSError as exc:
            messagebox.showerror("Could not start", str(exc), parent=self)
            return
        self._pack_folder = pack
        self.busy.grid()
        self.progress.configure(mode="indeterminate", value=0)
        self.progress.start(15)
        self.status.configure(text="Making the search pack: this takes a few minutes")
        self._started = time.monotonic()
        self._show_state()
        self._poll_job()

    def _poll_job(self):
        self._job_polling = None
        if self.job is None:
            return
        lines, code = self.job.poll()
        for line in lines:
            text = line.strip()
            if not text:
                continue
            self._lines.append(text)
            found = jobs.run_progress(text)
            if found:
                done, total = found
                if str(self.progress.cget("mode")) != "determinate":
                    self.progress.stop()
                    self.progress.configure(mode="determinate")
                self.progress.configure(maximum=total, value=done)
                left = jobs.time_left(done, total, time.monotonic() - self._started)
                self.status.configure(text=f"Making the search pack: {left}" if left
                                      else "Making the search pack")
            elif text.startswith(("Case ", "The wind fallback", "Map:", "Writing the maps",
                                  "Downloading the terrain")):
                self.status.configure(text=text)
        if code is None:
            self._job_polling = self.after(150, self._poll_job)
            return
        job, self.job = self.job, None
        self._idle()
        if job.cancelled:
            return
        self.app.alert_done()
        if code:
            error = next((t for t in reversed(self._lines) if "error" in t.lower()),
                         self._lines[-1] if self._lines else f"it stopped with code {code}")
            messagebox.showerror("The search pack could not be made", jobs.friendly(error),
                                 parent=self)
            return
        page = os.path.join(self._pack_folder, searchpack.PAGE)
        if messagebox.askyesno("Search pack ready", f"{page}\n\nCopy it to your phone before you "
                               "go: it works with no network. Open it now?", parent=self):
            webbrowser.open(pathlib.Path(page).as_uri())
        self.load_pack(self._pack_folder)

    def _destroyed(self, event):
        if event.widget is not self:
            return
        for name in ("_polling", "_job_polling", "_detail_after"):
            if getattr(self, name) is not None:
                try:
                    self.after_cancel(getattr(self, name))
                except tk.TclError:
                    pass
                setattr(self, name, None)
        self.close()

    def close(self):
        """Stop whatever is running: the window is closing."""
        if self.task is not None:
            self.task.cancelled = True
        if self.side is not None:
            self.side.cancelled = True
        if self.job is not None:
            self.job.cancel()
