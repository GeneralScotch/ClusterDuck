"""The window that asks what was seen, for OhDuck."""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk

from .. import evidence, searchday
from . import theme
from .theme import M, S, XS, px

# kind -> (key, label, whether it may be left blank)
FIELDS = {
    searchday.GPS: (("position", "Where", False), ("height", "Height above the pad (m)", False),
                    ("time", "Time of the fix (s)", False)),
    "apogee": (("value", "Height above the pad (m)", False), ("spread", "Give or take (m)", True)),
    "apogee_time": (("value", "Seconds from liftoff to apogee", False),
                    ("spread", "Give or take (s)", True)),
    "rate_early": (("value", "Descent rate (m/s)", False), ("spread", "Give or take (m/s)", True)),
    "rate_late": (("value", "Descent rate (m/s)", False), ("spread", "Give or take (m/s)", True)),
    "landing_time": (("value", "Time it landed (s)", False), ("spread", "Give or take (s)", True)),
    "canopy_time": (("value", "Seconds under a canopy", False), ("spread", "Give or take (s)", True)),
    "lost_sight": (("time", "Time you lost sight of it (s)", False),
                   ("bearing", "Compass bearing to it (deg)", False),
                   ("elevation", "Angle above the horizon (deg)", True),
                   ("position", "Where you stood (blank: the pad)", True),
                   ("spread", "Give or take (deg)", True)),
    "ground_wind": (("value", "Wind speed (m/s)", False), ("direction", "From (compass deg)", True),
                    ("spread", "Give or take (m/s)", True)),
    "found": (("body", "Part found", False), ("position", "Where", False),
              ("spread", "Give or take (m)", True)),
    "other_landing": (("position", "Where it came down", False), ("apogee", "How high it flew (m)", False),
                      ("rate", "Its descent rate (m/s)", False), ("main_at", "Slower below (m)", True),
                      ("main_rate", "At (m/s)", True), ("spread", "Give or take (m)", True)),
}
HINTS = {
    searchday.GPS: "The flights are taken up from here, so this is worth more than anything else.",
    "apogee": "As the altimeter beeped or logged it.",
    "apogee_time": "From an altimeter log, or a video.",
    "rate_early": "Between apogee and the main parachute, from an altimeter log or tracker.",
    "rate_late": "Just before landing.",
    "landing_time": "From a video, a tracker going quiet, or when it was heard to land.",
    "canopy_time": "From the first opening to landing.",
    "lost_sight": "Stand where you were and take a compass bearing to where you last saw it.",
    "ground_wind": "Measured at the pad around the launch.",
    "found": "A part that has been picked up: the others are then likelier near where the same "
             "winds would put them.",
    "other_landing": "A rocket flown just before or after yours shows what the wind did.",
}
RANGES = {"height": (0, 100000), "time": (0, 7200), "value": (0, 100000), "bearing": (0, 360),
          "elevation": (-10, 90), "direction": (0, 360), "spread": (1e-3, 100000),
          "apogee": (1, 100000), "rate": (0.3, 500), "main_at": (1, 100000), "main_rate": (0.3, 500)}
POSITION_HINT = "A grid reference, latitude and longitude, or such as 450 m 070 from the pad."


class ObservationDialog(tk.Toplevel):
    """result is the observation as a dict, or None if it was cancelled."""

    def __init__(self, parent, search, item=None, picked=None):
        super().__init__(parent)
        self.search, self.picked = search, picked
        self.result = None
        self.title("What was seen")
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        body = ttk.Frame(self, padding=px(self, M))
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text="What").grid(row=0, column=0, sticky="w", pady=px(self, XS))
        self.kinds = list(searchday.ALL_KINDS)
        self.kind = ttk.Combobox(body, state="readonly", width=40,
                                 values=[searchday.NAMES[k] for k in self.kinds])
        self.kind.grid(row=0, column=1, sticky="ew", padx=(px(self, S), 0))
        self.kind.current(self.kinds.index(item["kind"]) if item else self.kinds.index("apogee"))
        self.kind.bind("<<ComboboxSelected>>", lambda e: self._fill())
        self.hint = ttk.Label(body, style="Muted.TLabel", wraplength=px(self, 400), justify="left")
        self.hint.grid(row=1, column=0, columnspan=2, sticky="w", pady=(px(self, XS), px(self, S)))
        self.form = ttk.Frame(body)
        self.form.grid(row=2, column=0, columnspan=2, sticky="ew")
        self.form.columnconfigure(1, weight=1)
        self.error = ttk.Label(body, style="Error.TLabel", wraplength=px(self, 400))
        self.error.grid(row=3, column=0, columnspan=2, sticky="w", pady=(px(self, XS), 0))
        row = ttk.Frame(body)
        row.grid(row=4, column=0, columnspan=2, sticky="e", pady=(px(self, S), 0))
        ttk.Button(row, text="OK", style="Accent.TButton", command=self.accept).pack(side="left")
        ttk.Button(row, text="Cancel", command=self.destroy).pack(side="left", padx=(px(self, S), 0))
        self.bind("<Return>", lambda e: self.accept())
        self.bind("<Escape>", lambda e: self.destroy())
        self.vars = {}
        self._start = item
        self._fill()
        theme.repaint(self)

    @property
    def chosen(self):
        return self.kinds[self.kind.current()]

    def _shown(self, key):
        """What an observation being edited shows in a box."""
        item = self._start
        if not item or item["kind"] != self.chosen:
            return ""
        if key == "position":
            if item.get("east") is None:
                return ""
            if self.chosen == "lost_sight" and math.hypot(item["east"], item["north"]) < 1:
                return ""
            return searchday.position_text(self.search.site, item["east"], item["north"])
        value = item.get(key)
        return "" if value is None else f"{value:g}"

    def _fill(self):
        for child in self.form.winfo_children():
            child.destroy()
        kind = self.chosen
        offset = self.search.offset
        hint = HINTS[kind]
        if offset and (kind == "landing_time" or any(k == "time" for k, _, _ in FIELDS[kind])):
            hint += f" Times are on your clock, which reads {offset:g} s at liftoff."
        self.hint.configure(text=hint)
        self.error.configure(text="")
        self.vars = {}
        row = 0
        for key, label, optional in FIELDS[kind]:
            ttk.Label(self.form, text=label).grid(row=row, column=0, sticky="w",
                                                  pady=px(self, 2))
            if key == "body":
                bodies = list(self.search.planned.bodies)
                widget = ttk.Combobox(self.form, state="readonly", values=bodies, width=24)
                item = self._start
                widget.current(item.get("body", 0) if item and item["kind"] == kind else 0)
                self.vars[key] = widget
            else:
                variable = tk.StringVar(value=self._shown(key))
                self.vars[key] = variable
                width = 28 if key == "position" else 12
                widget = ttk.Entry(self.form, textvariable=variable, width=width)
            widget.grid(row=row, column=1, sticky="w", padx=(px(self, S), 0), pady=px(self, 2))
            row += 1
            if key == "position":
                words = POSITION_HINT if self.search.site else \
                    "Such as 450 m 070 from the pad (the launch site is not set)."
                ttk.Label(self.form, text=words, style="Muted.TLabel",
                          wraplength=px(self, 400)).grid(row=row, column=0, columnspan=2, sticky="w")
                row += 1
                if self.picked is not None:
                    ttk.Button(self.form, text="Use the point clicked on the map",
                               style="Inline.TButton", command=self._use_picked).grid(
                        row=row, column=1, sticky="w", padx=(px(self, S), 0))
                    row += 1
        self.after_idle(self._focus_first)

    def _focus_first(self):
        if not self.form.winfo_exists():
            return
        entries = [w for w in self.form.winfo_children() if w.winfo_class() == "TEntry"]
        if entries:
            entries[0].focus_set()

    def _use_picked(self):
        self.vars["position"].set(searchday.position_text(self.search.site, *self.picked))

    def read(self):
        """The observation typed. Raises ValueError saying what is wrong."""
        kind = self.chosen
        out = {"kind": kind}
        for key, label, optional in FIELDS[kind]:
            if key == "body":
                out["body"] = self.vars[key].current()
                continue
            text = self.vars[key].get().strip()
            if not text:
                if key == "position" and kind == "lost_sight":
                    out["east"] = out["north"] = 0.0
                    continue
                if not optional:
                    raise ValueError(f"{label}: fill this in")
                continue
            if key == "position":
                out["east"], out["north"] = searchday.parse_position(text, self.search.site)
                continue
            try:
                value = float(text)
            except ValueError:
                raise ValueError(f"{label}: '{text}' is not a number") from None
            low, high = RANGES[key]
            if not (math.isfinite(value) and low <= value <= high):
                raise ValueError(f"{label}: must be between {low:g} and {high:g}")
            out[key] = value
        if kind == "other_landing" and (("main_at" in out) != ("main_rate" in out)):
            raise ValueError("give both the height it slowed at and the slower rate, or neither")
        if kind != searchday.GPS:
            evidence.Observation.from_dict(out).check()
        return out

    def accept(self):
        try:
            self.result = self.read()
        except ValueError as exc:
            self.error.configure(text=str(exc))
            return
        self.destroy()

    def wait(self):
        """Show it over the window and return the result."""
        self.update_idletasks()
        top = self.master.winfo_toplevel()
        self.geometry(f"+{top.winfo_rootx() + px(self, 200)}+{top.winfo_rooty() + px(self, 120)}")
        self.grab_set()
        self.wait_window()
        return self.result
