"""The window that asks which column of a flight log is which, and in what units.

It opens when the log is a table whose headings could not settle that, or whose units had to be
guessed, or when the person wants the log read as another computer's. At the top is the list of the
computers that are known (flightlog/computers.py), the likeliest first: choosing one fills in the
columns and units as that computer writes them, and any of them can still be changed. It starts from the guess, shows the first rows of the file, and says what each guess
rested on. result is a flightlog.generic.Mapping, or None if it was cancelled; remember says
whether to keep it for logs laid out the same.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .. import helptext
from ..flightlog import computers, describe, generic, units
from . import theme
from .theme import M, S, XS, px
from .tooltip import attach

NONE = "(none)"
# the channels worth asking about, in the order a person thinks of them
CHANNELS = ("time", "altitude", "altitude_asl", "pressure", "velocity", "accel", "temperature",
            "latitude", "longitude", "gps_altitude", "battery", "state")
PREVIEW_ROWS = 6


def units_of(channel):
    """The unit keys that make sense for a channel, or () if it has none to choose."""
    kind = generic.KINDS.get(channel)
    return tuple(key for key, (k, _, _) in units.UNITS.items() if k == kind) if kind else ()


def _what(channel):
    if channel == "time":
        return "Time"
    return describe(channel)[0].capitalize()


class MappingDialog(tk.Toplevel):
    def __init__(self, parent, table, mapping, why=""):
        super().__init__(parent)
        self.table, self.mapping = table, mapping
        self.result, self.remember = None, tk.BooleanVar(value=True)
        self.title("Which column is which?")
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        body = ttk.Frame(self, padding=px(self, M))
        body.pack(fill="both", expand=True)
        if why:
            ttk.Label(body, text=why[0].upper() + why[1:] + ".", wraplength=px(self, 560),
                      justify="left").pack(anchor="w")
        pick = ttk.Frame(body)
        pick.pack(fill="x", pady=(px(self, S), 0))
        ttk.Label(pick, text="Flight computer").pack(side="left")
        self.keys = computers.ranked(table) + [computers.OTHER]
        self.computer = ttk.Combobox(pick, state="readonly", width=44, height=len(self.keys),
                                     values=[computers.name_of(k) for k in self.keys])
        named = computers.named(table)
        key = mapping.computer or (named.key if named else computers.OTHER)
        self.computer.current(self.keys.index(key if key in self.keys else computers.OTHER))
        self.computer.pack(side="left", padx=(px(self, S), 0))
        self.computer.bind("<<ComboboxSelected>>", self._computer_picked)
        attach(helptext.SETTINGS["review_computer"], self.computer)
        self.layout_note = ttk.Label(body, style="Muted.TLabel", wraplength=px(self, 560),
                                     justify="left")
        self.layout_note.pack(anchor="w", pady=(px(self, XS), 0))
        ttk.Label(body, text="The first rows of the file:", style="Muted.TLabel").pack(
            anchor="w", pady=(px(self, S), 0))
        self.preview = tk.Text(body, height=PREVIEW_ROWS + 1, width=82, wrap="none",
                               relief="flat", highlightthickness=1, font="TkFixedFont")
        theme.paint(self.preview, background="surface", foreground="text",
                    highlightbackground="border", highlightcolor="border")
        self.preview.pack(fill="x", pady=(px(self, XS), px(self, S)))
        shown = [list(table.header)] + table.rows[:PREVIEW_ROWS]
        self.preview.insert("1.0", "\n".join("  ".join(str(c)[:14].ljust(14) for c in row[:9])
                                             for row in shown))
        self.preview.configure(state="disabled")

        grid = ttk.Frame(body)
        grid.pack(fill="x")
        for i, text in enumerate(("What it is", "Column", "Unit", "")):
            ttk.Label(grid, text=text, style="Muted.TLabel").grid(row=0, column=i, sticky="w",
                                                                  padx=(0, px(self, S)))
        self.columns, self.unit_boxes, self.notes = {}, {}, {}
        headings = [NONE] + [f"{i + 1}: {h}" if h else f"{i + 1}" for i, h in
                             enumerate(table.header)]
        for row, channel in enumerate(CHANNELS, start=1):
            ttk.Label(grid, text=_what(channel)).grid(row=row, column=0, sticky="w",
                                                      pady=px(self, 2))
            column = ttk.Combobox(grid, state="readonly", values=headings, width=28)
            column.grid(row=row, column=1, sticky="w", padx=(0, px(self, S)))
            unit = ttk.Combobox(grid, state="readonly", width=9, values=units_of(channel))
            unit.grid(row=row, column=2, sticky="w", padx=(0, px(self, S)))
            note = ttk.Label(grid, style="Muted.TLabel", wraplength=px(self, 250),
                             justify="left")
            note.grid(row=row, column=3, sticky="w")
            if not units_of(channel):
                unit.configure(state="disabled")
            column.bind("<<ComboboxSelected>>", lambda e, c=channel: self._column_picked(c))
            self.columns[channel], self.unit_boxes[channel], self.notes[channel] = (
                column, unit, note)

        rate = ttk.Frame(body)
        rate.pack(fill="x", pady=(px(self, S), 0))
        ttk.Label(rate, text="No time column? Samples a second:").pack(side="left")
        self.rate = tk.StringVar()
        ttk.Entry(rate, textvariable=self.rate, width=8).pack(side="left", padx=(px(self, S), 0))
        ttk.Checkbutton(body, text="Remember this for logs with the same headings",
                        variable=self.remember).pack(anchor="w", pady=(px(self, S), 0))
        self.error = ttk.Label(body, style="Error.TLabel", wraplength=px(self, 560))
        self.error.pack(anchor="w", pady=(px(self, XS), 0))
        row = ttk.Frame(body)
        row.pack(anchor="e", pady=(px(self, S), 0))
        ttk.Button(row, text="Open the log", style="Accent.TButton",
                   command=self.accept).pack(side="left")
        ttk.Button(row, text="Cancel", command=self.destroy).pack(side="left",
                                                                 padx=(px(self, S), 0))
        self.bind("<Escape>", lambda e: self.destroy())
        self._show(mapping)
        theme.repaint(self)

    def _show(self, mapping):
        """Put a mapping's columns, units and reasons in the boxes."""
        self.mapping = mapping
        for channel in CHANNELS:
            choice = mapping.columns.get(channel)
            self.columns[channel].current(0 if choice is None else choice.column + 1)
            known = choice is not None and choice.unit in units_of(channel)
            self.unit_boxes[channel].set(choice.unit if known else "")
            self.notes[channel].configure(
                text=choice.why if choice is not None and choice.sure < 1.0 else "")
        self.rate.set("" if not mapping.rate else f"{mapping.rate:g}")
        self._say_layout()

    def _say_layout(self):
        """Under the list: whether the layout filled in is known to be right."""
        computer = computers.get(self.key)
        if computer is None:
            text = "The columns and units below are guessed from the headings and the numbers."
        elif not computer.checked:
            text = ("No real file from this computer has been checked: make sure that the columns "
                    "and units below look right.")
        else:
            text = ""
        self.layout_note.configure(text=text)

    @property
    def key(self):
        """The computer chosen, as computers.py calls it."""
        return self.keys[self.computer.current()]

    def _computer_picked(self, event=None):
        self.error.configure(text="")
        self._show(computers.fill(self.key, self.table))

    def _column_picked(self, channel):
        """A new column: its unit is guessed again, from its heading and numbers."""
        index = self.columns[channel].current() - 1
        box = self.unit_boxes[channel]
        self.notes[channel].configure(text="")
        if index < 0 or not units_of(channel):
            box.set("")
            return
        values = self.table.numbers(index, clock=channel == "time")
        _, unit = units.split_heading(self.table.header[index])
        if unit is not None and unit in units_of(channel):
            box.set(unit)
            return
        found, _, why = generic._guess_unit(channel, values, self._defaults())
        if found in units_of(channel):
            box.set(found)
            self.notes[channel].configure(text=why)

    def _defaults(self):
        """The units the chosen computer's software uses."""
        computer = computers.get(self.key)
        return computer.defaults if computer else {}

    def accept(self):
        chosen = generic.Mapping(device=self.mapping.device, pyros=dict(self.mapping.pyros))
        if self.key != computers.OTHER:
            chosen.computer = self.key
        elif computers.recognise(self.table):     # said not to be what it looks like
            chosen.computer = computers.OTHER
        for channel in CHANNELS:
            index = self.columns[channel].current() - 1
            if index < 0:
                continue
            unit = self.unit_boxes[channel].get() or None
            if units_of(channel) and unit is None:
                self.error.configure(text=f"Choose the unit of the {_what(channel).lower()} "
                                          "column.")
                return
            chosen.columns[channel] = generic.Choice(index, unit, 1.0, "chosen")
        if "time" not in chosen.columns:
            try:
                rate = float(self.rate.get())
                if not rate > 0:
                    raise ValueError
            except ValueError:
                self.error.configure(text="Choose the time column, or say how many samples a "
                                          "second it was logged at.")
                return
            chosen.rate = rate
        if not any(k in chosen.columns for k in ("altitude", "altitude_asl", "pressure",
                                                 "velocity", "accel")):
            self.error.configure(text="Choose at least the altitude, pressure, speed or "
                                      "acceleration column.")
            return
        # what the computer's layout says of channels this window does not ask about (the gyros)
        used = {choice.column for choice in chosen.columns.values()}
        for channel, choice in self.mapping.columns.items():
            if channel not in CHANNELS and choice.sure >= 1.0 and choice.column not in used:
                chosen.columns[channel] = choice
        self.result = chosen
        self.destroy()
