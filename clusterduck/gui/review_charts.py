"""The Review tab's charts of a logged flight against a simulated one.

Height, vertical speed, acceleration, Mach number and descent rate are drawn against the time
since liftoff, with the events of both flights marked; the ground track is drawn east against
north. The logged flight is a solid line in the accent colour and the simulated one a dashed
grey line. Pointing at a chart reads off both flights at that time.
"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import font as tkfont

import numpy as np

from .. import review
from . import theme
from .theme import px

CHARTS = (("altitude", "Height"), ("speed", "Vertical speed"), ("accel", "Acceleration"),
          ("mach", "Mach number"), ("descent", "Descent rate"), ("track", "Ground track"))
UNITS = {"altitude": "m", "speed": "m/s", "accel": "g", "mach": "", "descent": "m/s",
         "track": "m"}
DIGITS = {"altitude": 0, "speed": 0, "accel": 1, "mach": 2, "descent": 1, "track": 0}
MARKED = {"burnout": "burnout", "separation": "separation", "apogee": "apogee",
          "deploy": "deploy", "landing": "landing"}


def nice_ticks(lo, hi, count=5):
    """About count round values from lo to hi."""
    span = max(hi - lo, 1e-9)
    raw = span / max(count, 1)
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    first = math.ceil(lo / step - 1e-9) * step
    out, value = [], first
    while value <= hi + step * 1e-9:
        out.append(round(value, 10))
        value += step
    return out, step


def curve(series, kind):
    """(x, y) of a series for a chart, or None if it cannot be drawn."""
    if series is None:
        return None
    if kind == "track":
        if series.east is None or not np.isfinite(series.east).any():
            return None
        return series.east, series.north
    if kind == "descent":
        if not series.has("altitude"):
            return None
        top = review._apogee(series)[1]
        down = -review.slope(series.t, series.altitude)
        keep = series.t >= (top if np.isfinite(top) else 0.0)
        return series.t[keep], down[keep]
    if not series.has(kind):
        return None
    y = getattr(series, kind)
    return series.t, (y / review.G if kind == "accel" else y)


def _value_at(x, y, at):
    """The value of a curve at a time, or NaN outside where it is known."""
    keep = np.isfinite(x) & np.isfinite(y)
    if keep.sum() < 2 or not (x[keep][0] <= at <= x[keep][-1]):
        return np.nan
    return float(np.interp(at, x[keep], y[keep]))


class CompareChart(tk.Canvas):
    def __init__(self, master):
        super().__init__(master, highlightthickness=1, borderwidth=0, height=px(master, 260),
                         width=px(master, 360), cursor="crosshair")
        theme.paint(self, background="surface", highlightbackground="border",
                    highlightcolor="border")
        small = tkfont.nametofont("TkDefaultFont", root=master).actual()
        small["size"] = small["size"] - 1 if small["size"] > 0 else small["size"] + 1
        self.font = tkfont.Font(root=master, **small)
        self.kind = "altitude"
        self.logged = self.sim = None
        self.message = "Open a flight log and choose what to compare it with."
        self._g = None
        self._curves = {}
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self.delete("reading"))

    def show(self, logged, sim, kind=None, message=""):
        self.logged, self.sim = logged, sim
        if kind:
            self.kind = kind
        if message:
            self.message = message
        self.draw()

    def theme_changed(self):
        self.draw()

    # --- drawing --------------------------------------------------------------------

    def _colours(self):
        return theme.color(self, "accent"), theme.color(self, "muted")

    def draw(self):
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width < 120 or height < 80:
            return
        text, muted = theme.color(self, "text"), theme.color(self, "muted")
        self._curves = {name: curve(s, self.kind) for name, s in
                        (("log", self.logged), ("sim", self.sim))}
        drawn = {k: v for k, v in self._curves.items() if v is not None
                 and np.isfinite(v[0]).any() and np.isfinite(v[1]).any()}
        if not drawn:
            self.create_text(width / 2, height / 2, text=self._empty(), fill=muted,
                             width=width - px(self, 40), justify="center")
            self._g = None
            return
        track = self.kind == "track"
        xs = np.concatenate([v[0][np.isfinite(v[0]) & np.isfinite(v[1])] for v in drawn.values()])
        ys = np.concatenate([v[1][np.isfinite(v[0]) & np.isfinite(v[1])] for v in drawn.values()])
        left, right = px(self, 58), width - px(self, 14)
        top, bottom = px(self, 26), height - px(self, 38)
        if track:
            xs, ys = np.append(xs, 0.0), np.append(ys, 0.0)
            x_lo, x_hi, y_lo, y_hi = self._square(xs, ys, right - left, bottom - top)
        else:
            x_lo, x_hi = min(float(xs.min()), 0.0), float(xs.max())
            y_lo, y_hi = float(ys.min()), float(ys.max())
            pad = max((y_hi - y_lo) * 0.06, 1e-6)
            y_lo, y_hi = (0.0 if y_lo >= 0 and self.kind in ("altitude", "mach") else y_lo - pad,
                          y_hi + pad)
            if self.kind in ("altitude", "mach", "descent"):
                y_lo = min(y_lo, 0.0)
        self._g = (left, right, top, bottom, x_lo, x_hi, y_lo, y_hi)
        border = theme.color(self, "border")

        def px_of(value):
            return left + (right - left) * (value - x_lo) / max(x_hi - x_lo, 1e-9)

        def py_of(value):
            return bottom - (bottom - top) * (value - y_lo) / max(y_hi - y_lo, 1e-9)

        self._to = (px_of, py_of)
        ticks, _ = nice_ticks(y_lo, y_hi, 5)
        digits = DIGITS[self.kind]
        for value in ticks:
            y = py_of(value)
            self.create_line(left, y, right, y, fill=border)
            self.create_text(left - px(self, 6), y, text=f"{value:,.{digits}f}", anchor="e",
                             fill=muted, font=self.font)
        ticks, _ = nice_ticks(x_lo, x_hi, 7)
        for value in ticks:
            x = px_of(value)
            self.create_line(x, bottom, x, bottom + px(self, 4), fill=muted)
            self.create_text(x, bottom + px(self, 13), text=f"{value:g}", fill=muted,
                             font=self.font)
        unit = UNITS[self.kind]
        self.create_text(left, px(self, 12), anchor="w", fill=text, font=self.font,
                         text=dict(CHARTS)[self.kind] + (f" ({unit})" if unit else ""))
        self.create_text((left + right) / 2, bottom + px(self, 25), fill=muted, font=self.font,
                         text="metres east of the pad" if track else "seconds after liftoff")
        if not track:
            self._marks(px_of, top, bottom, x_lo, x_hi)
        accent, grey = self._colours()
        for name, colour, extra in (("sim", grey, {"dash": (5, 3)}), ("log", accent, {})):
            if name not in drawn:
                continue
            x, y = drawn[name]
            keep = np.isfinite(x) & np.isfinite(y)
            x, y = x[keep], y[keep]
            if x.size > 3000:
                at = np.linspace(0, x.size - 1, 3000).astype(int)
                x, y = x[at], y[at]
            points = [c for a, b in zip(x, y) for c in (px_of(a), py_of(b))]
            if len(points) >= 4:
                self.create_line(points, fill=colour, width=px(self, 2 if name == "log" else 1.5),
                                 **extra)
        if track:
            self._pad_and_landings(px_of, py_of, drawn)
        self._legend(right, top, drawn)

    def _empty(self):
        if self.logged is None and self.sim is None:
            return self.message
        names = {"accel": "no acceleration", "mach": "no speed to work a Mach number from",
                 "track": "no GPS track", "descent": "no height", "altitude": "no height",
                 "speed": "no height or speed"}
        gone = [n for n, s in (("the log", self.logged), ("the simulation", self.sim))
                if s is not None and curve(s, self.kind) is None]
        return (f"{' and '.join(gone) or 'Neither'} has {names[self.kind]} to draw."
                if gone else self.message)

    @staticmethod
    def _square(xs, ys, width, height):
        """Limits with the same metres per pixel across and up."""
        x_lo, x_hi, y_lo, y_hi = float(xs.min()), float(xs.max()), float(ys.min()), float(ys.max())
        x_mid, y_mid = (x_lo + x_hi) / 2, (y_lo + y_hi) / 2
        half_x, half_y = max((x_hi - x_lo) / 2, 5.0) * 1.12, max((y_hi - y_lo) / 2, 5.0) * 1.12
        scale = max(half_x / max(width / 2, 1), half_y / max(height / 2, 1))   # m per pixel
        return (x_mid - scale * width / 2, x_mid + scale * width / 2,
                y_mid - scale * height / 2, y_mid + scale * height / 2)

    def _marks(self, px_of, top, bottom, x_lo, x_hi):
        muted = theme.color(self, "muted")
        accent, grey = self._colours()
        for series, colour, dash in ((self.sim, grey, (2, 3)), (self.logged, accent, (4, 3))):
            if series is None:
                continue
            for kind, name in MARKED.items():
                for time in series.times(kind):
                    if not (x_lo <= time <= x_hi):
                        continue
                    x = px_of(time)
                    self.create_line(x, top, x, bottom, fill=colour, dash=dash)
                    if series is self.logged:
                        self.create_text(x + px(self, 2), top + px(self, 2), text=name, angle=90,
                                         anchor="ne", fill=muted, font=self.font)

    def _pad_and_landings(self, px_of, py_of, drawn):
        accent, grey = self._colours()
        r = px(self, 5)
        x, y = px_of(0.0), py_of(0.0)
        self.create_polygon(x, y - r, x - r, y + r, x + r, y + r, fill=theme.color(self, "text"),
                            outline="")
        for name, colour in (("sim", grey), ("log", accent)):
            if name not in drawn:
                continue
            east, north = drawn[name]
            ok = np.isfinite(east) & np.isfinite(north)
            if ok.any():
                a, b = px_of(float(east[ok][-1])), py_of(float(north[ok][-1]))
                self.create_oval(a - r, b - r, a + r, b + r, fill=colour,
                                 outline=theme.color(self, "surface"))
        self.create_text(px_of(0.0) + r + px(self, 3), py_of(0.0), anchor="w",
                         text="pad", fill=theme.color(self, "text"), font=self.font)

    def _legend(self, right, top, drawn):
        accent, grey = self._colours()
        x = right - px(self, 4)
        for name, colour, label, dash in (("sim", grey, self.sim and self.sim.name, (5, 3)),
                                          ("log", accent, self.logged and self.logged.name, ())):
            if name not in drawn or not label:
                continue
            width = self.font.measure(label)
            self.create_text(x, px(self, 12), text=label, anchor="e", fill=theme.color(self, "text"),
                             font=self.font)
            x -= width + px(self, 6)
            self.create_line(x - px(self, 24), px(self, 12), x, px(self, 12), fill=colour,
                             width=px(self, 2), **({"dash": dash} if dash else {}))
            x -= px(self, 36)

    # --- reading a value off -----------------------------------------------------------

    def _motion(self, event):
        self.delete("reading")
        if self._g is None:
            return
        left, right, top, bottom, x_lo, x_hi, y_lo, y_hi = self._g
        if not (left <= event.x <= right):
            return
        accent, grey = self._colours()
        text = theme.color(self, "text")
        if self.kind == "track":
            east = x_lo + (x_hi - x_lo) * (event.x - left) / max(right - left, 1)
            north = y_hi - (y_hi - y_lo) * (event.y - top) / max(bottom - top, 1)
            self._reading(left, top, f"{east:,.0f} m east, {north:,.0f} m north")
            return
        at = x_lo + (x_hi - x_lo) * (event.x - left) / max(right - left, 1)
        self.create_line(event.x, top, event.x, bottom, fill=text, tags="reading")
        digits, unit = DIGITS[self.kind], UNITS[self.kind]
        parts = [f"{at:.2f} s"]
        for name, label in (("log", "log"), ("sim", "sim")):
            found = self._curves.get(name)
            value = np.nan if found is None else _value_at(found[0], found[1], at)
            if np.isfinite(value):
                parts.append(f"{label} {value:,.{digits}f}{' ' + unit if unit else ''}")
        self._reading(left, top, "   ".join(parts))

    def _reading(self, left, top, line):
        """The values read off, on a patch of the chart's background so they can be read."""
        at = self.create_text(left + px(self, 8), top + px(self, 6), text=line, anchor="nw",
                              fill=theme.color(self, "text"), font=self.font, tags="reading")
        x0, y0, x1, y1 = self.bbox(at)
        patch = self.create_rectangle(x0 - px(self, 3), y0 - px(self, 1), x1 + px(self, 3),
                                      y1 + px(self, 1), fill=theme.color(self, "surface"),
                                      outline=theme.color(self, "border"), tags="reading")
        self.tag_lower(patch, at)
