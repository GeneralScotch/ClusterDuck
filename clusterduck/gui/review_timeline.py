"""The Review tab's pictures of a flight: the events of the log above the events of the
simulation along a line of time since liftoff, and the logged height under it.

An event is the same shape as on the OhDuck timeline. The logged ones can be clicked, dragged to
when they really happened, or added to by double-clicking on the line; the simulated ones can be
clicked to pair them with the logged one that is picked.
"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import font as tkfont

import numpy as np

from . import theme
from .theme import px
from .timeline_view import COLOURS, TICKS, TimelineView, _seconds, short_label

SURE = 0.6   # an event found with less confidence than this is drawn with a question mark


def _label_of(event):
    return short_label(event, False) or event.label


def _end_of(rows):
    times = [t for line in rows for t in line if np.isfinite(t)]
    return max(times + [5.0]) * 1.06


class _Fonts:
    def small(self, master):
        small = tkfont.nametofont("TkDefaultFont", root=master).actual()
        small["size"] = small["size"] - 1 if small["size"] > 0 else small["size"] + 1
        return tkfont.Font(root=master, **small)


class ReviewTimeline(tk.Canvas):
    def __init__(self, master, on_pick, on_move, on_add, on_pick_sim=None):
        super().__init__(master, highlightthickness=1, borderwidth=0, height=px(master, 150),
                         width=px(master, 300))
        theme.paint(self, background="surface", highlightbackground="border",
                    highlightcolor="border")
        self.on_pick, self.on_move, self.on_add = on_pick, on_move, on_add
        self.on_pick_sim = on_pick_sim
        self.logged, self.sim, self.pairing = [], [], None
        self.selected = self.selected_sim = None
        self.message = "Open a flight log to see its events here."
        self.font = _Fonts().small(master)
        self._at = {}       # ("log" or "sim", key) -> (x, y)
        self._hover = None
        self._drag = None   # [key, x where it began, whether it has moved]
        self._g = (0, 1, 0, 1, 5.0)
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._over(None))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._dragged)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Double-Button-1>", self._double)

    # --- what to show ---------------------------------------------------------------

    def show(self, logged, sim=None, pairing=None, selected=None, selected_sim=None,
             message=""):
        """logged: (LoggedEvent, s after liftoff) pairs; sim: SimEvents; pairing: the Pairing
        of them, for the lines between."""
        self.logged, self.sim, self.pairing = list(logged), list(sim or []), pairing
        self.selected, self.selected_sim = selected, selected_sim
        self.message = message or self.message
        self.draw()

    def clear(self, message):
        self.logged, self.sim, self.pairing = [], [], None
        self.selected = self.selected_sim = None
        self.message = message
        self.draw()

    def theme_changed(self):
        self.draw()

    def lines(self):
        """The names of the rows drawn, top first."""
        return ["Flight log"] + (["Simulation"] if self.sim else [])

    # --- geometry --------------------------------------------------------------------

    def _geometry(self):
        width, height = self.winfo_width(), self.winfo_height()
        left = max(self.font.measure(n) for n in ("Flight log", "Simulation")) + px(self, 22)
        right = width - px(self, 18)
        top, bottom = px(self, 22), height - px(self, 24)
        end = _end_of([[s for _, s in self.logged], [e.time for e in self.sim]])
        return left, right, top, bottom, end

    def _x(self, time):
        left, right, _, _, end = self._g
        return left + (right - left) * math.sqrt(min(max(time, 0.0) / end, 1.0))

    def time_at(self, x):
        """Seconds after liftoff at a horizontal position."""
        left, right, _, _, end = self._g
        share = min(max((x - left) / max(right - left, 1), 0.0), 1.0)
        return end * share ** 2

    # --- drawing ------------------------------------------------------------------------

    def draw(self):
        self.delete("all")
        self._at = {}
        width, height = self.winfo_width(), self.winfo_height()
        if width < 60 or height < 40:
            return
        muted, text = theme.color(self, "muted"), theme.color(self, "text")
        if not self.logged and not self.sim:
            self.create_text(width / 2, height / 2, text=self.message, fill=muted,
                             width=width - px(self, 40), justify="center")
            return
        self._g = left, right, top, bottom, end = self._geometry()
        border = theme.color(self, "border")
        names = self.lines()
        tall = (bottom - top) / len(names)
        rows = {}
        for i, name in enumerate(names):
            y = top + tall * (i + 0.5)
            rows["log" if i == 0 else "sim"] = y
            self.create_line(left, y, right, y, fill=border, width=px(self, 2))
            self.create_text(px(self, 8), y, text=name, anchor="w", fill=muted, font=self.font)
        self._axis(bottom, muted, border)
        shown = {}
        step = min(px(self, 11), tall / 3.5)
        for line, items in (("log", [(e, s) for e, s in self.logged]),
                            ("sim", [(e, e.time) for e in self.sim])):
            if line not in rows:
                continue
            self._place(line, items, rows[line], step, shown)
        self._connect(shown)
        taken = []
        for (line, key), (event, x, y) in shown.items():
            self._marker(line, event, x, y)
            r = px(self, 7)
            taken.append((x - r, y - r, x + r, y + r))
            self._at[(line, key)] = (x, y)
        self._labels(shown, taken, text, muted)
        self._info()

    def _place(self, line, items, y, step, shown):
        """Events that happen together are stacked above and below the line."""
        wide = px(self, 11)
        levels = [0, -1, 1, -2, 2, -3, 3]
        used = []
        for event, time in sorted(items, key=lambda item: item[1]):
            if not np.isfinite(time):
                continue
            x = self._x(time)
            while True:
                busy = {lv for ux, lv in used if abs(ux - x) < wide}
                free = [lv for lv in levels if lv not in busy]
                if free:
                    break
                x += wide
            level = free[0]
            used.append((x, level))
            shown[(line, event.key)] = (event, x, y + level * step)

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
            self.create_text(x, bottom + px(self, 14), text=_seconds(tick), fill=muted,
                             font=self.font)

    def _connect(self, shown):
        """A line from each logged event to the simulated one it is paired with."""
        if self.pairing is None:
            return
        border = theme.color(self, "border")
        accent = theme.color(self, "accent")
        for pair in self.pairing.matched:
            a, b = shown.get(("log", pair.logged.key)), shown.get(("sim", pair.sim.key))
            if a is None or b is None:
                continue
            chosen = pair.logged.key == self.selected or pair.sim.key == self.selected_sim
            self.create_line(a[1], a[2], b[1], b[2], fill=accent if chosen else border,
                             width=px(self, 2 if chosen else 1), dash=() if chosen else (2, 3))

    def _marker(self, line, event, x, y):
        r = px(self, 6)
        surface = theme.color(self, "surface")
        if line == "log":
            colour = COLOURS.get(event.kind) or theme.color(self, "muted")
            selected = event.key == self.selected
        else:
            colour = theme.color(self, "muted")
            selected = event.key == self.selected_sim
        if selected:
            self.create_oval(x - 1.9 * r, y - 1.9 * r, x + 1.9 * r, y + 1.9 * r,
                             outline=theme.color(self, "accent"), width=px(self, 2))
        TimelineView._shape(self, event.kind, x, y, r, colour, surface)
        if line == "log":
            if event.sure < SURE:
                self.create_text(x + r, y - r, text="?", fill=theme.color(self, "error"),
                                 font=self.font)
            if event.source == "hand" or event.edited:   # put there or moved by a person
                self.create_oval(x - 2, y + r + 1, x + 2, y + r + 5,
                                 fill=theme.color(self, "accent"), outline="")

    def _labels(self, shown, taken, text, muted):
        width, height = self.winfo_width(), self._g[3] + px(self, 2)
        line = self.font.metrics("linespace")
        order = sorted(shown.items(), key=lambda item: (item[0][0] != "log",
                                                        item[0][1] != self.selected))
        for (which, key), (event, x, y) in order:
            label = _label_of(event)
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
                self.create_text(left, top, text=label, anchor="nw", font=self.font,
                                 fill=text if which == "log" else muted)
                taken.append(box)
                break

    # --- the line of words in the corner -------------------------------------------------

    def describe(self, line, key, time=None):
        if line == "log":
            event, since = next((e, s) for e, s in self.logged if e.key == key)
            time = since if time is None else time
            words = [event.label, f"{time:.1f} s after liftoff"]
            if np.isfinite(event.altitude):
                words.append(f"{max(event.altitude, 0):.0f} m up")
            how = {"computer": "from the computer", "hand": "added by hand"}.get(event.source,
                                                                                "found in the data")
            words.append(how + (", moved" if event.edited and event.source != "hand" else ""))
            if event.source == "found" or event.sure < 1.0:
                words.append(f"{event.sure * 100:.0f}% sure")
            pair = self.pairing.of_logged(key) if self.pairing else None
            if pair is not None and pair.sim is not None:
                words.append(f"{pair.dt:+.1f} s from the simulation")
            return " · ".join(words)
        event = next(e for e in self.sim if e.key == key)
        words = [event.label, f"{event.time:.1f} s after liftoff (simulated)"]
        pair = self.pairing.of_sim(key) if self.pairing else None
        if pair is not None and pair.logged is not None:
            words.append(f"{-pair.dt:+.1f} s from the log")
        return " · ".join(words)

    def _info(self):
        self.delete("info")
        which = self._hover or (("log", self.selected) if self.selected else None) \
            or (("sim", self.selected_sim) if self.selected_sim else None)
        if which is None or which not in self._at:
            words = ("Click an event to pick it, drag it to when it happened, or double-click "
                     "the line to add one")
            ink = "muted"
        else:
            words, ink = self.describe(*which), "text"
        self.create_text(self.winfo_width() - px(self, 8), px(self, 3), anchor="ne", text=words,
                         fill=theme.color(self, ink), font=self.font, tags="info")

    # --- the mouse -------------------------------------------------------------------------

    def _near(self, x, y):
        found = [(math.hypot(x - ex, y - ey), which) for which, (ex, ey) in self._at.items()]
        close = [(d, which) for d, which in found if d <= px(self, 10)]
        return min(close)[1] if close else None

    def _over(self, which):
        if which != self._hover:
            self._hover = which
            self.configure(cursor="hand2" if which else "")
            self._info()

    def _motion(self, event):
        if self._drag is None:
            self._over(self._near(event.x, event.y))

    def _press(self, event):
        which = self._near(event.x, event.y)
        if which is not None:
            self._drag = [which, event.x, False]

    def _dragged(self, event):
        if self._drag is None:
            return
        (line, key), start, moved = self._drag
        if line != "log" or (not moved and abs(event.x - start) < px(self, 5)):
            return
        self._drag[2] = True
        self.delete("ghost")
        x, y = self._at[(line, key)]
        to = self.time_at(event.x)
        gx, r = self._x(to), px(self, 6)
        accent = theme.color(self, "accent")
        self.create_line(x, y, gx, y, fill=accent, dash=(3, 3), tags="ghost")
        self.create_oval(gx - r, y - r, gx + r, y + r, outline=accent, width=px(self, 2),
                         tags="ghost")
        self.delete("info")
        self.create_text(self.winfo_width() - px(self, 8), px(self, 3), anchor="ne",
                         text=self.describe("log", key, to), fill=accent, font=self.font,
                         tags="info")

    def _release(self, event):
        drag, self._drag = self._drag, None
        self.delete("ghost")
        if drag is None:
            return
        (line, key), _, moved = drag
        if line == "log":
            self.selected = key
            if moved:
                self.on_move(key, self.time_at(event.x))
            else:
                self.draw()
                self.on_pick(key)
        else:
            self.selected_sim = key
            self.draw()
            if self.on_pick_sim is not None:
                self.on_pick_sim(key)

    def _double(self, event):
        """Double-click on the logged line where there is no event: add one there."""
        left, right, top, bottom, _ = self._g
        tall = (bottom - top) / len(self.lines())
        if self._near(event.x, event.y) is None and left <= event.x <= right \
                and top <= event.y < top + tall:
            self.on_add(self.time_at(event.x))


class TraceView(tk.Canvas):
    """The logged height against time since liftoff, with the events marked on it. Clicking it
    says a time, which is what an event added by hand is put at."""

    def __init__(self, master, on_time):
        super().__init__(master, highlightthickness=1, borderwidth=0, height=px(master, 160),
                         width=px(master, 300), cursor="crosshair")
        theme.paint(self, background="surface", highlightbackground="border",
                    highlightcolor="border")
        self.on_time = on_time
        self.font = _Fonts().small(master)
        self.curve = None       # (times since liftoff, heights)
        self.events = []        # (LoggedEvent, since)
        self.sim = None         # (times, heights) of the simulated flight, if it has them
        self.picked = None
        self.message = "The logged height will be drawn here."
        self._g = None
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<ButtonPress-1>", self._click)

    def show(self, times, heights, events, sim=None, picked=None):
        keep = np.isfinite(heights)
        times, heights = np.asarray(times)[keep], np.asarray(heights)[keep]
        if times.size > 4000:     # no more points than the picture has room for
            at = np.linspace(0, times.size - 1, 4000).astype(int)
            times, heights = times[at], heights[at]
        self.curve, self.events, self.sim, self.picked = (times, heights), list(events), sim, picked
        self.draw()

    def clear(self, message):
        self.curve, self.events, self.sim, self.picked = None, [], None, None
        self.message = message
        self.draw()

    def theme_changed(self):
        self.draw()

    def _x(self, time):
        left, right, lo, hi = self._g[:4]
        return left + (right - left) * (time - lo) / max(hi - lo, 1e-9)

    def time_at(self, x):
        left, right, lo, hi = self._g[:4]
        return lo + (hi - lo) * min(max((x - left) / max(right - left, 1), 0.0), 1.0)

    def draw(self):
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width < 60 or height < 40:
            return
        muted, text = theme.color(self, "muted"), theme.color(self, "text")
        if self.curve is None or not self.curve[0].size:
            self.create_text(width / 2, height / 2, text=self.message, fill=muted)
            return
        times, heights = self.curve
        lo = min(float(times[0]), -1.0 if times[0] < 0 else 0.0)
        hi = float(times[-1])
        top_h = max(float(heights.max()), 1.0)
        left, right = px(self, 52), width - px(self, 14)
        top, bottom = px(self, 14), height - px(self, 24)
        self._g = (left, right, lo, hi, top, bottom, top_h)
        border = theme.color(self, "border")

        def y_of(value):
            return bottom - (bottom - top) * min(max(value / (top_h * 1.05), 0.0), 1.0)

        for i in range(5):
            value = top_h * 1.05 * i / 4
            y = y_of(value)
            self.create_line(left, y, right, y, fill=border)
            self.create_text(left - px(self, 6), y, text=f"{value:.0f} m", anchor="e",
                             fill=muted, font=self.font)
        for tick in _ticks(lo, hi):
            x = self._x(tick)
            self.create_line(x, bottom, x, bottom + px(self, 4), fill=muted)
            self.create_text(x, bottom + px(self, 13), text=_seconds(tick) if tick >= 0
                             else f"{tick:g} s", fill=muted, font=self.font)
        if self.sim is not None and len(self.sim[0]):
            points = [c for t, h in zip(*self.sim) if lo <= t <= hi
                      for c in (self._x(t), y_of(h))]
            if len(points) >= 4:
                self.create_line(points, fill=muted, dash=(4, 3), width=px(self, 1))
        points = [c for t, h in zip(times, heights) for c in (self._x(t), y_of(h))]
        if len(points) >= 4:
            self.create_line(points, fill=theme.color(self, "accent"), width=px(self, 2))
        for event, since in self.events:
            if not (lo <= since <= hi):
                continue
            x = self._x(since)
            colour = COLOURS.get(event.kind) or muted
            self.create_line(x, top, x, bottom, fill=colour, dash=(2, 3))
            r = px(self, 4)
            height_here = float(np.interp(since, times, heights))
            self.create_oval(x - r, y_of(height_here) - r, x + r, y_of(height_here) + r,
                             fill=colour, outline=theme.color(self, "surface"))
        if self.picked is not None and lo <= self.picked <= hi:
            x = self._x(self.picked)
            self.create_line(x, top, x, bottom, fill=theme.color(self, "accent"),
                             width=px(self, 2))
            self.create_text(x + px(self, 4), top, text=f"{self.picked:.2f} s", anchor="nw",
                             fill=theme.color(self, "accent"), font=self.font)

    def _click(self, event):
        if self._g is None or self.curve is None:
            return
        self.picked = self.time_at(event.x)
        self.draw()
        self.on_time(self.picked)


def _ticks(lo, hi):
    span = hi - lo
    for step in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800):
        if span / step <= 9:
            break
    first = math.ceil(lo / step) * step
    return [first + k * step for k in range(int(span / step) + 1) if first + k * step <= hi]
