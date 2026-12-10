"""The search map on screen: the base map with the areas where each part most likely is. Drag to
move, wheel to zoom, double-click to fit it all in, click for a position.

draw_map() makes the picture with Pillow, twice as large and shrunk, for smooth edges; MapView
shows it. Distances are metres east and north of the pad.
"""

from __future__ import annotations

import base64
import io
import math
import tkinter as tk
from tkinter import ttk

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageTk

from .. import offlinepage, searchmap
from . import theme
from .theme import px

BACKGROUND = (232, 235, 230)
# how strongly the 95, 80 and 50 % areas are filled, and their edges' widths
FILLS = ((0.95, 34, 1.0), (0.8, 48, 1.6), (0.5, 70, 2.2))
ZOOM = (0.01, 40.0)  # screen pixels a metre, least and most


def _rgb(colour, alpha=None):
    out = tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return out if alpha is None else out + (alpha,)


def _font(size, bold=False):
    for name in ("segoeuib.ttf" if bold else "segoeui.ttf", "arialbd.ttf" if bold else "arial.ttf",
                 "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, max(int(round(size)), 6))
        except OSError:
            continue
    return ImageFont.load_default()


class View:
    """Where on the ground a picture of a size looks."""

    def __init__(self, east, north, scale, width, height):
        self.east, self.north, self.scale = east, north, scale
        self.width, self.height = width, height

    def xy(self, points):
        points = np.asarray(points, float)
        x = (points[..., 0] - self.east) * self.scale + self.width / 2
        y = self.height / 2 - (points[..., 1] - self.north) * self.scale
        return np.stack([x, y], axis=-1)

    def point(self, x, y):
        return (self.east + (x - self.width / 2) / self.scale,
                self.north - (y - self.height / 2) / self.scale)

    def box(self):
        """(west, south, east, north) of what is in view."""
        w, n = self.point(0, 0)
        e, s = self.point(self.width, self.height)
        return w, s, e, n


def _boxes(base):
    """The bounding box of every line and shape of a base map, worked out once."""
    if getattr(base, "_boxes", None) is None:
        def box(points):
            a = np.asarray(points, float)
            return (*a.min(axis=0), *a.max(axis=0))

        base._boxes = {
            "contours": [box(line) for _, line in base.contours],
            "areas": {k: [box(np.concatenate(rings)) for rings in v]
                      for k, v in base.areas.items()},
            "lines": {k: [box(line) for line in v] for k, v in base.lines.items()},
        }
    return base._boxes


def _seen(box, view):
    return not (box[0] > view[2] or box[2] < view[0] or box[1] > view[3] or box[3] < view[1])


def _line(draw, points, fill, width, dashes=()):
    """A line through screen points, dashed with lengths (on, off, ...) in pixels."""
    pts = [tuple(p) for p in points]
    if not dashes:
        draw.line(pts, fill=fill, width=max(int(round(width)), 1), joint="curve")
        return
    index, left, on = 0, dashes[0], True
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        length = math.hypot(x1 - x0, y1 - y0)
        done = 0.0
        while done < length:
            step = min(left, length - done)
            if on:
                a, b = done / length, (done + step) / length
                draw.line([(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a),
                           (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)], fill=fill,
                          width=max(int(round(width)), 1))
            done += step
            left -= step
            if left <= 1e-6:
                index = (index + 1) % len(dashes)
                left, on = dashes[index], not on


def _fill(image, draw, rings, fill):
    """Fill rings given in screen points; a ring inside another leaves a hole."""
    rings = [[tuple(p) for p in ring] for ring in rings if len(ring) > 2]
    if len(rings) == 1:
        draw.polygon(rings[0], fill=fill)
        return
    if not rings:
        return
    points = np.concatenate([np.asarray(r) for r in rings])
    x0, y0 = np.maximum(np.floor(points.min(axis=0)), 0).astype(int)
    x1, y1 = np.minimum(np.ceil(points.max(axis=0)) + 1, image.size).astype(int)
    if x1 <= x0 or y1 <= y0:
        return
    mask = Image.new("1", (int(x1 - x0), int(y1 - y0)), 0)
    for ring in rings:
        one = Image.new("1", mask.size, 0)
        ImageDraw.Draw(one).polygon([(x - x0, y - y0) for x, y in ring], fill=1)
        mask = ImageChops.logical_xor(mask, one)
    alpha = fill[3] if len(fill) > 3 else 255
    shade = mask.convert("L").point(lambda v: alpha if v else 0)
    image.paste(Image.new("RGB", mask.size, fill[:3]), (int(x0), int(y0)), shade)


def _place(picture, extent, view, fill=None):
    """picture, covering extent (west, east, south, north), as seen by view."""
    west, east, south, north = extent
    per_x = picture.width / (east - west)
    per_y = picture.height / (north - south)
    left, top = view.point(0, 0)
    data = (per_x / view.scale, 0, (left - west) * per_x,
            0, per_y / view.scale, (north - top) * per_y)
    return picture.transform((view.width, view.height), Image.Transform.AFFINE, data,
                             resample=Image.Resampling.BILINEAR, fillcolor=fill)


def draw_base(base, view, unit, aerial=None):
    """The ground: hill shading or the aerial picture, contour lines and what OpenStreetMap has.
    unit is the number of picture pixels a screen pixel."""
    image = Image.new("RGB", (view.width, view.height), BACKGROUND)
    if base is None:
        return image
    if base.shade:
        if getattr(base, "_shade", None) is None:
            base._shade = Image.open(io.BytesIO(base64.b64decode(base.shade))).convert("RGB")
        image = _place(base._shade, (-base.half, base.half, -base.half, base.half), view,
                       BACKGROUND)
    draw = ImageDraw.Draw(image, "RGBA")
    boxes, box = _boxes(base), view.box()
    index = base.interval * 5
    for (level, line), b in zip(base.contours, boxes["contours"]):
        if _seen(b, box):
            heavy = level % index == 0
            _line(draw, view.xy(line), (168, 138, 106, 190), (1.3 if heavy else 0.7) * unit)
    for kind, colour in offlinepage.AREAS.items():
        for rings, b in zip(base.areas.get(kind, ()), boxes["areas"].get(kind, ())):
            if _seen(b, box):
                _fill(image, draw, [view.xy(r) for r in rings], _rgb(colour, 215))
    if aerial is not None:  # over the drawn ground, which shows beyond its edges
        if getattr(aerial, "_rgba", None) is None:
            pixels = np.asarray(aerial.pixels)
            if pixels.dtype != np.uint8:
                pixels = (np.clip(pixels, 0, 1) * 255).astype(np.uint8)
            aerial._rgba = Image.fromarray(pixels[..., :3]).convert("RGBA")
        over = _place(aerial._rgba, aerial.extent, view, (0, 0, 0, 0))
        image.paste(over, (0, 0), over)
        draw = ImageDraw.Draw(image, "RGBA")
    for kind, (colour, width, dashes) in offlinepage.LINES.items():
        for line, b in zip(base.lines.get(kind, ()), boxes["lines"].get(kind, ())):
            if _seen(b, box):
                _line(draw, view.xy(line), _rgb(colour), width * 0.9 * unit,
                      [d * unit for d in dashes])
    font = _font(11 * unit)
    for east, north, name, _ in base.labels:
        if box[0] <= east <= box[2] and box[1] <= north <= box[3]:
            draw.text(tuple(view.xy((east, north))), name, font=font, fill=(74, 64, 56),
                      anchor="mm", stroke_width=int(2 * unit), stroke_fill=(255, 255, 255))
    return image


def _tag(draw, at, text, font, unit, fill=(17, 17, 17), anchor="lm"):
    draw.text(tuple(at), text, font=font, fill=fill, anchor=anchor,
              stroke_width=int(2.2 * unit), stroke_fill=(255, 255, 255))


def draw_overlay(image, view, scene, unit):
    """Onto the ground: the areas, squares and marks of a search."""
    draw = ImageDraw.Draw(image, "RGBA")
    font, bold = _font(11.5 * unit), _font(12 * unit, bold=True)
    spots = scene.get("spots", ())
    selected = scene.get("selected")
    for spot, colour in spots:
        for share, alpha, width in FILLS:
            rings = [view.xy(line) for line in spot.outlines[share]]
            _fill(image, draw, rings, _rgb(colour, alpha))
            for ring in rings:
                closed = np.vstack([ring, ring[:1]])
                _line(draw, closed, _rgb(colour), width * unit,
                      (6 * unit, 4 * unit) if share == 0.95 else ())
        if scene.get("dots"):
            r = 1.6 * unit
            for x, y in view.xy(searchmap.sample_points(spot)):
                draw.ellipse((x - r, y - r, x + r, y + r), fill=_rgb(colour, 170))
    if scene.get("squares"):
        for spot, colour in spots:
            if spot.body != selected:
                continue
            for rank, square in enumerate(spot.squares[:12], start=1):
                corners = view.xy(square.corners)
                _line(draw, np.vstack([corners, corners[:1]]), (30, 30, 30, 200 if rank <= 5
                      else 110), (1.6 if rank <= 5 else 1.0) * unit)
                if spot.square * view.scale >= 22 * unit:
                    middle = corners.mean(axis=0)
                    _tag(draw, middle, str(rank), font, unit, anchor="mm")
    for kind, east, north, label, extra in scene.get("marks", ()):
        x, y = view.xy((east, north))
        r = 5.5 * unit
        if kind == "sight":
            far = math.hypot(view.width, view.height) / view.scale + math.hypot(east, north)
            a = math.radians(extra)
            end = view.xy((east + far * math.sin(a), north + far * math.cos(a)))
            _line(draw, [(x, y), tuple(end)], (60, 60, 200, 220), 1.8 * unit,
                  (8 * unit, 5 * unit))
            draw.ellipse((x - r * 0.8, y - r * 0.8, x + r * 0.8, y + r * 0.8),
                         fill=(60, 60, 200), outline=(255, 255, 255), width=int(unit))
        elif kind == "found":
            colour = _rgb(extra)
            draw.line([(x, y), (x, y - 3.2 * r)], fill=(20, 20, 20), width=int(2 * unit))
            draw.polygon([(x, y - 3.2 * r), (x + 2.2 * r, y - 2.5 * r), (x, y - 1.8 * r)],
                         fill=colour, outline=(20, 20, 20))
        elif kind == "other":
            draw.polygon([(x, y - r), (x + r, y), (x, y + r), (x - r, y)], fill=(110, 110, 110),
                         outline=(255, 255, 255))
        elif kind == "gps":
            for width, colour in ((4.0, (255, 255, 255)), (2.0, (28, 126, 214))):
                draw.ellipse((x - r * 1.4, y - r * 1.4, x + r * 1.4, y + r * 1.4),
                             outline=colour, width=int(width * unit))
                draw.line((x - r * 2, y, x + r * 2, y), fill=colour, width=int(width * unit / 2))
                draw.line((x, y - r * 2, x, y + r * 2), fill=colour, width=int(width * unit / 2))
        elif kind == "picked":
            for width, colour in ((3.4, (255, 255, 255)), (1.4, (0, 0, 0))):
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    draw.line((x + dx * r * 0.7, y + dy * r * 0.7, x + dx * r * 2, y + dy * r * 2),
                              fill=colour, width=int(width * unit))
        if label:
            _tag(draw, (x + 2.4 * r, y - (2.4 * r if kind == "found" else 0)), label, font, unit)
    for spot, colour in spots:
        x, y = view.xy(spot.mode)
        r = (7.5 if spot.body == selected else 6) * unit
        draw.ellipse((x - r, y - r, x + r, y + r), fill=_rgb(colour), outline=(255, 255, 255),
                     width=int(2 * unit))
        draw.ellipse((x - r / 3, y - r / 3, x + r / 3, y + r / 3), fill=(255, 255, 255))
        _tag(draw, (x + r * 1.4, y), spot.name, bold if spot.body == selected else font, unit)
    x, y = view.xy((0.0, 0.0))
    r = 7 * unit
    draw.polygon([(x, y - r), (x + r, y + r * 0.8), (x - r, y + r * 0.8)], fill=(17, 17, 17),
                 outline=(255, 255, 255))
    _tag(draw, (x + r * 1.2, y + r * 0.6), "Pad", bold, unit)


def draw_furniture(image, view, credit, unit):
    """The scale bar, north arrow and credit."""
    draw = ImageDraw.Draw(image, "RGBA")
    font = _font(11 * unit)
    most = view.width * 0.22 / view.scale
    length = max([n * 10**k for k in range(0, 6) for n in (1, 2, 5) if n * 10**k <= most] or [1])
    x, y = 14 * unit, view.height - 16 * unit
    for width, colour in ((6, (255, 255, 255)), (3, (17, 17, 17))):
        draw.line((x, y, x + length * view.scale, y), fill=colour, width=int(width * unit))
    _tag(draw, (x + length * view.scale / 2, y - 10 * unit), offlinepage.distance_text(length),
         font, unit, anchor="mm")
    x, top = view.width - 18 * unit, 10 * unit
    draw.polygon([(x, top), (x + 7 * unit, top + 20 * unit), (x, top + 15 * unit),
                  (x - 7 * unit, top + 20 * unit)], fill=(17, 17, 17), outline=(255, 255, 255))
    _tag(draw, (x, top + 29 * unit), "N", _font(12 * unit, bold=True), unit, anchor="mm")
    small = _font(9 * unit)
    for i, line in enumerate(reversed(credit)):
        _tag(draw, (view.width - 4 * unit, view.height - (8 + 12 * i) * unit), line, small,
             unit, fill=(60, 60, 60), anchor="rm")


def draw_map(base, scene, view, unit=1.0, aerial=None, factor=2, cache=None):
    """The whole picture of a view (screen pixels), drawn factor times larger and shrunk. cache,
    a dict, keeps the ground drawn last, which is the slow part."""
    large = View(view.east, view.north, view.scale * factor, view.width * factor,
                 view.height * factor)
    key = (id(base), id(aerial), large.east, large.north, large.scale, large.width, large.height)
    ground = None if cache is None else cache.get(key)
    if ground is None:
        ground = draw_base(base, large, unit * factor, aerial)
        if cache is not None:
            cache.clear()
            cache[key] = ground
    image = ground.copy()
    draw_overlay(image, large, scene, unit * factor)
    credit = [text for text in ((aerial.credit if aerial is not None else ""),
                                (base.credit if base is not None else "")) if text]
    draw_furniture(image, large, credit, unit * factor)
    return image.reduce(factor) if factor > 1 else image


def fit_view(scene, width, height):
    """The view taking in the pad, the areas and the marks."""
    points = [np.zeros((1, 2))]
    for spot, _ in scene.get("spots", ()):
        points += [line for line in spot.outlines[0.95]]
        points.append(np.array([spot.mode]))
    for kind, east, north, _, _ in scene.get("marks", ()):
        if kind != "picked":
            points.append(np.array([(east, north)], float))
    points = np.vstack(points)
    low, high = points.min(axis=0), points.max(axis=0)
    wide = np.maximum(high - low, 200.0) * 1.18
    scale = min(max(width / wide[0], 1e-6), height / wide[1]) if width > 1 else 0.2
    centre = (low + high) / 2
    return View(float(centre[0]), float(centre[1]), float(np.clip(scale, *ZOOM)), width, height)


class MapView(ttk.Frame):
    def __init__(self, master, on_pick=None):
        super().__init__(master)
        self.on_pick = on_pick
        self.mirror = None        # a full screen copy that shows whatever this one does
        self.canvas = tk.Canvas(self, highlightthickness=1, borderwidth=0, width=px(self, 520),
                                height=px(self, 380), cursor="crosshair")
        theme.paint(self.canvas, background="surface", highlightbackground="border",
                    highlightcolor="border")
        self.canvas.pack(fill="both", expand=True)
        self.base = self.aerial = None
        self.scene = {}
        self.message = ""
        self.view = None          # None: fit it all in
        self._photo = None
        self._pending = None
        self._drag = None
        self._cache = {}
        self.canvas.bind("<Configure>", lambda e: self._later(60))
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._moved)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Double-Button-1>", lambda e: self.fit())
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Button-4>", self._wheel)
        self.canvas.bind("<Button-5>", self._wheel)
        self.canvas.bind("<Destroy>", lambda e: self._cancel())

    def add_expand(self, title):
        """A Full screen button on the map."""
        from .fullscreen import expand_button, open_map

        self.title = title
        expand_button(self.canvas, lambda: open_map(self.winfo_toplevel(), title, self))

    def show(self, scene, base=None, aerial=None, refit=False, message=""):
        self.scene, self.base, self.aerial, self.message = scene, base, aerial, message
        if self.mirror is not None:
            try:
                self.mirror.show(scene, base, aerial, message=message)
            except tk.TclError:
                self.mirror = None
        if refit:
            self.view = None
        self._later(1)

    def fit(self):
        self.view = None
        self._later(1)

    def theme_changed(self):
        self._later(1)

    def _current(self):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if self.view is None:
            return fit_view(self.scene, width, height)
        v = self.view
        return View(v.east, v.north, v.scale, width, height)

    def _cancel(self):
        if self._pending is not None:
            self.after_cancel(self._pending)
            self._pending = None

    def _later(self, wait):
        self._cancel()
        self._pending = self.after(wait, self.render)

    def render(self):
        self._pending = None
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        self.canvas.delete("all")
        if width < 50 or height < 50:
            return
        if not self.scene.get("spots") and self.base is None:
            self.canvas.create_text(width / 2, height / 2, text=self.message, width=width - 60,
                                    fill=theme.color(self, "muted"), justify="center")
            return
        image = draw_map(self.base, self.scene, self._current(),
                         self.winfo_fpixels("1i") / 96, self.aerial, cache=self._cache)
        self._photo = ImageTk.PhotoImage(image, master=self.canvas)
        self.canvas.create_image(0, 0, anchor="nw", image=self._photo, tags="map")
        if self.message:
            self.canvas.create_rectangle(0, 0, width, px(self, 24), fill=theme.color(self, "warning_bg"),
                                         outline="")
            self.canvas.create_text(width / 2, px(self, 12), text=self.message,
                                    fill=theme.color(self, "warning"))

    def _press(self, event):
        self._drag = [event.x, event.y, event.x, event.y, False]

    def _moved(self, event):
        if self._drag is None:
            return
        x0, y0, x, y, moved = self._drag
        if not moved and math.hypot(event.x - x0, event.y - y0) < px(self, 4):
            return
        self.canvas.move("map", event.x - x, event.y - y)
        self._drag = [x0, y0, event.x, event.y, True]

    def _release(self, event):
        drag, self._drag = self._drag, None
        if drag is None or self.canvas.winfo_width() < 50:
            return
        x0, y0, _, _, moved = drag
        view = self._current()
        if moved:
            view.east -= (event.x - x0) / view.scale
            view.north += (event.y - y0) / view.scale
            self.view = view
            self._later(1)
        elif self.on_pick:
            self.on_pick(*view.point(event.x, event.y))

    def _wheel(self, event):
        closer = event.num == 4 or event.delta > 0
        view = self._current()
        east, north = view.point(event.x, event.y)
        scale = float(np.clip(view.scale * (1.3 if closer else 1 / 1.3), *ZOOM))
        view.east = east - (east - view.east) * view.scale / scale
        view.north = north - (north - view.north) * view.scale / scale
        view.scale = scale
        self.view = view
        self._later(40)
