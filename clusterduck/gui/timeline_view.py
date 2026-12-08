"""The flight's events along a line: a lane for each body, time along the bottom (stretched out at
the start, where things happen quickly) with the height under it.

Each event is a shape. Click one to say what happened to it; one that can happen at another moment
can be dragged there. An event that cannot happen because of what is marked is greyed.
"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import font as tkfont

import numpy as np

from .. import ohduck
from ..timeline import DEAD, MAYBE
from . import theme
from .theme import px

COLOURS = {"liftoff": None, "rail": None, "ignition": "#f08c00", "burnout": "#f08c00",
           "charge": "#e8590c", "separation": "#7950f2", "apogee": "#1c7ed6",
           "deploy": "#2f9e44", "cord": "#a0522d", "landing": None}
# the order labels are placed in, the most telling first
ORDER = ("deploy", "charge", "separation", "cord", "apogee", "ignition", "landing", "liftoff")
TICKS = (0, 1, 2, 3, 5, 7, 10, 15, 20, 30, 45, 60, 90, 120, 150, 180, 240, 300, 420, 600, 900,
         1200, 1800)


def _seconds(value):
    if value < 200:
        return f"{value:g} s"
    minutes, rest = divmod(int(round(value)), 60)
    return f"{minutes}:{rest:02d}"


def short_label(event, many_motors):
    if event.kind == "ignition":
        return f"M{event.number + 1}" if many_motors else "Lights"
    if event.kind == "deploy":
        name = event.label.removesuffix(" opens")
        return name if len(name) <= 18 else name[:17] + "…"
    return {"charge": "Charge", "separation": "Separates", "cord": "Cord", "apogee": "Apogee",
            "landing": "Lands", "liftoff": "Liftoff"}.get(event.kind, "")


class TimelineView(tk.Canvas):
    def __init__(self, master, on_pick, on_move):
        super().__init__(master, highlightthickness=1, borderwidth=0, height=px(master, 150),
                         width=px(master, 600))
        theme.paint(self, background="surface", highlightbackground="border",
                    highlightcolor="border")
        self.on_pick, self.on_move = on_pick, on_move
        self.planned = self.flown = None
        self.marks = {}
        self.selected = None
        self.offset = 0.0
        self.message = ""
        self.room = None     # the most height it may take, so that the map keeps its share
        self._at = {}        # key -> (x, y) of its shape
        self._hover = None
        self._drag = None    # [key, x where it began, whether it has moved]
        small = tkfont.nametofont("TkDefaultFont", root=master).actual()
        size = small["size"]
        small["size"] = size - 1 if size > 0 else size + 1
        self.font = tkfont.Font(root=master, **small)
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._over(None))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._dragged)
        self.bind("<ButtonRelease-1>", self._release)

    # --- what to show ------------------------------------------------------------

    def show(self, planned, flown=None, marks=None, offset=0.0, selected=None):
        """planned is the timeline of the flight as planned, flown the one of what is marked
        (its times are drawn; the planned ones where it has none)."""
        self.planned, self.flown = planned, flown or planned
        self.marks = marks or {}
        self.offset, self.selected = offset, selected
        self._size()
        self.draw()

    def limit(self, room):
        """Keep to about this much height, px, closing the lanes up when it is short."""
        if room != self.room:
            self.room = room
            self._size()

    def _size(self):
        if self.planned is None:
            return
        lanes = len(self.lanes())
        height, least = (px(self, min(max(each * lanes + 56, 122), 270)) for each in (46, 30))
        if self.room is not None:
            height = max(min(height, self.room), least)
        self.configure(height=height)

    def event(self, key):
        """The event of a key, as planned or as flown, or None."""
        for line in (self.planned, self.flown):
            if line is not None and key in line:
                return line[key]
        return None

    def events(self):
        """The planned events, and any that only what is marked brings about."""
        return self.planned.events + [e for e in self.flown.events if e.key not in self.planned]

    def lanes(self):
        """The bodies with something to show on their line: the nose only once it comes away."""
        used = {e.lane for e in self.events() if np.isfinite(self.time_of(e))}
        return [(body, name) for body, name in self.planned.lanes if body in used]

    def clear(self, message=""):
        self.planned = self.flown = None
        self.message = message
        self.draw()

    def theme_changed(self):
        self.draw()

    def time_of(self, event):
        """When an event is drawn, s after liftoff."""
        mark = self.marks.get(event.key)
        if mark is not None and mark.state == ohduck.MOVED:
            if mark.at_apogee:
                return self.flown.apogee_time
            if mark.altitude is not None:
                return self.flown.time_down_to(mark.altitude)
            if mark.time is not None:
                return max(mark.time - self.offset, 0.0)
        if event.key in self.flown:
            time = self.flown[event.key].time
            if np.isfinite(time):
                return time
        return event.time

    # --- geometry ----------------------------------------------------------------

    def _geometry(self):
        width, height = self.winfo_width(), self.winfo_height()
        names = [name for _, name in self.lanes()]
        left = max([self.font.measure(n) for n in names] + [px(self, 40)]) + px(self, 18)
        right = width - px(self, 18)
        top, bottom = px(self, 20), height - px(self, 36)
        times = [self.time_of(e) for e in self.events()]
        times += [e.high for e in self.flown.events]
        end = max([t for t in times if np.isfinite(t)] + [5.0]) * 1.06
        return left, right, top, bottom, end

    def _x(self, time):
        left, right, _, _, end = self._g
        return left + (right - left) * math.sqrt(min(max(time, 0.0) / end, 1.0))

    def _time(self, x):
        left, right, _, _, end = self._g
        share = min(max((x - left) / max(right - left, 1), 0.0), 1.0)
        return end * share**2

    # --- drawing --------------------------------------------------------------------

    def draw(self):
        self.delete("all")
        self._at = {}
        width, height = self.winfo_width(), self.winfo_height()
        if width < 60 or height < 40:
            return
        muted, text = theme.color(self, "muted"), theme.color(self, "text")
        if self.planned is None:
            self.create_text(width / 2, height / 2, text=self.message, fill=muted,
                             width=width - px(self, 40), justify="center")
            return
        self._g = left, right, top, bottom, end = self._geometry()
        border = theme.color(self, "border")
        lanes = self.lanes()
        tall = (bottom - top) / max(len(lanes), 1)
        rows = {}
        for i, (body, name) in enumerate(lanes):
            y = top + tall * (i + 0.5)
            rows[body] = y
            self.create_line(left, y, right, y, fill=border, width=px(self, 2))
            self.create_text(px(self, 8), y, text=name, anchor="w", fill=muted, font=self.font)
        self._axis(bottom, muted, border)

        status = self.planned.status(self.marks)
        taken = []  # boxes labels must not cover
        shown = {}
        # events that happen together are stacked above and below the line, and when that is
        # full (a large cluster lighting) in further columns, so each can still be clicked
        wide, step = px(self, 11), min(px(self, 11), tall / 3.5)
        fit = max(int((tall / 2 - px(self, 6)) // step), 1)
        levels = [0] + [sign * k for k in range(1, min(fit, 3) + 1) for sign in (-1, 1)]
        for body, y in rows.items():
            events = sorted((e for e in self.events() if e.lane == body
                             and np.isfinite(self.time_of(e))), key=self.time_of)
            used = []  # (x, level) of the shapes placed
            for event in events:
                x = self._x(self.time_of(event))
                level = 0
                if event.kind not in ("burnout", "rail"):
                    while True:
                        busy = {lv for ux, lv in used if abs(ux - x) < wide}
                        free = [lv for lv in levels if lv not in busy]
                        if free:
                            break
                        x += wide
                    level = free[0]
                    used.append((x, level))
                shown[event.key] = (event, (x, y + level * step))
        for key, (event, (x, y)) in shown.items():
            self._spread(event, y, status.get(key))
        for key, (event, (x, y)) in sorted(shown.items(),
                                            key=lambda item: item[1][0].kind != "burnout"):
            self._marker(event, x, y, status.get(key))
            r = px(self, 7)
            taken.append((x - r, y - r, x + r, y + r))
            self._at[key] = (x, y)
        self._labels(shown, status, taken, text, muted)
        self._info()

    def _axis(self, bottom, muted, border):
        left, right, _, _, end = self._g
        self.create_line(left, bottom + px(self, 2), right, bottom + px(self, 2), fill=border)
        last = -1e9
        for tick in TICKS:
            if tick > end:
                break
            x = self._x(tick)
            if x - last < px(self, 46):
                continue
            last = x
            self.create_line(x, bottom + px(self, 2), x, bottom + px(self, 6), fill=muted)
            self.create_text(x, bottom + px(self, 12), text=_seconds(tick), fill=muted,
                             font=self.font)
            height = self.flown.height_at(tick)
            if math.isfinite(height):
                self.create_text(x, bottom + px(self, 25), text=f"{max(height, 0):.0f} m",
                                 fill=muted, font=self.font)

    def _spread(self, event, y, status):
        """The span most runs put the event in."""
        if status in (ohduck.FAILED, DEAD) or event.kind in ("burnout", "rail", "liftoff"):
            return
        found = self.flown[event.key] if event.key in self.flown else event
        low, high = found.low, found.high
        mark = self.marks.get(event.key)
        if mark is not None and mark.state == ohduck.MOVED:
            time = self.time_of(event)
            if mark.altitude is not None:
                spread = ohduck.height_spread(mark.altitude) if mark.spread is None else mark.spread
                low = self.flown.time_down_to(mark.altitude + spread)
                high = self.flown.time_down_to(max(mark.altitude - spread, 0.0))
            else:
                spread = ohduck.TIME_SPREAD if mark.spread is None else mark.spread
                low, high = time - spread, time + spread
        if np.isfinite(low) and np.isfinite(high) and high - low > 0.2:
            self.create_line(self._x(low), y, self._x(high), y, width=px(self, 5),
                             fill=theme.color(self, "disabled"), capstyle="round")

    def _marker(self, event, x, y, status):
        kind = event.kind
        colour = COLOURS.get(kind) or theme.color(self, "muted")
        surface = theme.color(self, "surface")
        error = theme.color(self, "error")
        faded = status in (DEAD, MAYBE, ohduck.FAILED)
        if faded:
            colour = theme.color(self, "disabled")
        selected = event.key == self.selected
        r = px(self, 6)
        if selected:
            self.create_oval(x - 1.9 * r, y - 1.9 * r, x + 1.9 * r, y + 1.9 * r,
                             outline=theme.color(self, "accent"), width=px(self, 2))
        mark = self.marks.get(event.key)
        if mark is not None and mark.state == ohduck.MOVED and np.isfinite(event.time):
            planned = self._x(event.time)
            if abs(planned - x) > r:
                self.create_line(planned, y, x, y, fill=colour, dash=(3, 3), width=px(self, 1))
                self.create_oval(planned - r / 2, y - r / 2, planned + r / 2, y + r / 2,
                                 outline=colour)
        self._shape(kind, x, y, r, colour, surface)
        if status == ohduck.FAILED:
            for dx in (-1, 1):
                self.create_line(x - r, y - dx * r, x + r, y + dx * r, fill=error,
                                 width=px(self, 2), capstyle="round")
        elif status == ohduck.DAMAGED or (mark is not None and mark.state == ohduck.MOVED
                                          and mark.drag < 1):
            self.create_line(x - r, y + r, x + r, y - r, fill=error, width=px(self, 2))
        if status in (ohduck.UNKNOWN, MAYBE):
            self.create_text(x + r, y - r, text="?", fill=error, font=self.font)

    def _shape(self, kind, x, y, r, colour, surface):
        if kind == "liftoff":
            self.create_polygon(x, y - r, x + r, y + r, x - r, y + r, fill=colour, outline=surface)
        elif kind == "rail":
            self.create_line(x, y - r / 1.5, x, y + r / 1.5, fill=colour, width=px(self, 2))
        elif kind == "ignition":
            self.create_polygon(x - r * 0.7, y - r, x + r, y, x - r * 0.7, y + r, fill=colour,
                                outline=surface)
        elif kind == "burnout":
            self.create_oval(x - r / 2, y - r / 2, x + r / 2, y + r / 2, fill=surface,
                             outline=colour, width=px(self, 2))
        elif kind == "separation":
            self.create_rectangle(x - r * 0.8, y - r * 0.8, x + r * 0.8, y + r * 0.8,
                                  fill=colour, outline=surface)
        elif kind == "charge":
            self.create_polygon(x, y - r, x + r, y, x, y + r, x - r, y, fill=colour,
                                outline=surface)
        elif kind == "apogee":
            points = []
            for i in range(10):
                a = math.pi * i / 5
                far = r * (1.25 if i % 2 == 0 else 0.55)
                points += [x + far * math.sin(a), y - far * math.cos(a)]
            self.create_polygon(points, fill=colour, outline=surface)
        elif kind == "deploy":  # a canopy and its lines
            self.create_arc(x - r * 1.15, y - r * 1.1, x + r * 1.15, y + r * 1.1, start=0,
                            extent=180, fill=colour, outline=colour, style="chord")
            for dx in (-r, 0, r):
                self.create_line(x + dx, y, x, y + r, fill=colour)
        elif kind == "cord":
            for dx in (-r * 0.45, r * 0.45):
                self.create_oval(x + dx - r * 0.6, y - r * 0.55, x + dx + r * 0.6, y + r * 0.55,
                                 outline=colour, width=px(self, 2))
        else:  # landing
            self.create_polygon(x, y + r, x + r, y - r, x - r, y - r, fill=colour, outline=surface)

    def _labels(self, shown, status, taken, text, muted):
        many = sum(1 for e in self.planned.events if e.kind == "ignition") > 1
        width, height = self.winfo_width(), self._g[3] + px(self, 2)

        def rank(item):
            key, (event, _) = item
            return (key != self.selected, key not in self.marks,
                    ORDER.index(event.kind) if event.kind in ORDER else len(ORDER))

        line = self.font.metrics("linespace")
        for key, (event, (x, y)) in sorted(shown.items(), key=rank):
            label = short_label(event, many)
            if not label:
                continue
            wide = self.font.measure(label)
            gap = px(self, 9)
            places = ((x + gap, y - line / 2), (x - gap - wide, y - line / 2),
                      (x - wide / 2, y - gap - line), (x - wide / 2, y + gap))
            for left, top in places:
                box = (left, top, left + wide, top + line)
                if left < px(self, 2) or box[2] > width - px(self, 2) or top < 0 or box[3] > height:
                    continue
                if any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3]
                       for b in taken):
                    continue
                dead = status.get(key) in (DEAD, MAYBE, ohduck.FAILED)
                self.create_text(left, top, text=label, anchor="nw", font=self.font,
                                 fill=muted if dead else text)
                taken.append(box)
                break

    def describe(self, key, time=None):
        """A line about an event, for the corner of the picture."""
        event = self.event(key)
        time = self.time_of(event) if time is None else time
        words = [event.label]
        if np.isfinite(time):
            clock = f" ({time + self.offset:.1f} s on your clock)" if self.offset else ""
            height = self.flown.height_at(time)
            words.append(f"{time:.1f} s{clock}, {max(height, 0):.0f} m up")
        status = self.planned.status(self.marks).get(key)
        said = {ohduck.FAILED: "marked: did not happen", ohduck.MOVED: "marked: moved",
                ohduck.DAMAGED: "marked: damaged", ohduck.UNKNOWN: "marked: not known",
                DEAD: "cannot happen", MAYBE: "may not happen"}.get(status)
        if said:
            words.append(said)
        return " · ".join(words)

    def _info(self):
        self.delete("info")
        if self.planned is None:
            return
        key = self._hover or self.selected
        if key is None or self.event(key) is None:
            words, ink = "Click an event to say what happened to it, or drag it to when it did", "muted"
        else:
            words, ink = self.describe(key), "text"
        self.create_text(self.winfo_width() - px(self, 8), px(self, 3), anchor="ne", text=words,
                         fill=theme.color(self, ink), font=self.font, tags="info")

    # --- the mouse ------------------------------------------------------------------

    def _near(self, x, y):
        found = [(math.hypot(x - ex, y - ey), key) for key, (ex, ey) in self._at.items()]
        close = [(d, key) for d, key in found if d <= px(self, 10)]
        if not close:
            return None
        # of those on top of each other, one that can be changed comes first
        return min(close, key=lambda item: (not self.event(item[1]).states, item[0]))[1]

    def _over(self, key):
        if key != self._hover:
            self._hover = key
            self.configure(cursor="hand2" if key else "")
            if self.planned is not None:
                self._info()

    def _motion(self, event):
        if self.planned is not None and self._drag is None:
            self._over(self._near(event.x, event.y))

    def _press(self, event):
        if self.planned is None:
            return
        key = self._near(event.x, event.y)
        if key is not None:
            self._drag = [key, event.x, False]

    def _dragged(self, event):
        if self._drag is None:
            return
        key, start, moved = self._drag
        if not moved and abs(event.x - start) < px(self, 5):
            return
        if ohduck.MOVED not in self.event(key).states:
            return
        self._drag[2] = True
        self.delete("ghost")
        x, y = self._at[key]
        to = self._time(event.x)
        gx = self._x(to)
        r = px(self, 6)
        accent = theme.color(self, "accent")
        self.create_line(x, y, gx, y, fill=accent, dash=(3, 3), tags="ghost")
        self.create_oval(gx - r, y - r, gx + r, y + r, outline=accent, width=px(self, 2),
                         tags="ghost")
        self.delete("info")
        self.create_text(self.winfo_width() - px(self, 8), px(self, 3), anchor="ne",
                         text=self.describe(key, to), fill=accent, font=self.font, tags="info")

    def _release(self, event):
        drag, self._drag = self._drag, None
        self.delete("ghost")
        if drag is None:
            return
        key, _, moved = drag
        if moved:
            self.selected = key
            self.on_move(key, self._time(event.x))
        else:
            self.selected = key
            self.draw()
            self.on_pick(key)
