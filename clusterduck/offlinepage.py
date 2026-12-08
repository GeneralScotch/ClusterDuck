"""The search map as one HTML file that works with no network: the map, the areas where each part
most likely is, and a position for any point tapped. It carries everything it shows. Without
scripts (some phone file viewers run none) it still shows the same maps as pictures, with the
positions written out, and that is also what prints. Alongside it, the same areas for a GPS or a
mapping app as KML and GPX.

A case is a dict: "key", "name", "covers" (other failures that come to the same thing), "note"
and "spots" (searchmap.Spot). info says what the maps are of: see searchpack.describe().
"""

from __future__ import annotations

import base64
import html
import io
import json
import math
from xml.sax.saxutils import escape

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import LineCollection, PathCollection
from matplotlib.figure import Figure
from matplotlib.patches import PathPatch
from matplotlib.patheffects import withStroke
from matplotlib.path import Path
from PIL import Image

from . import gridref, safety
from .basemap import thin
from .searchmap import LEVELS, bearing, compass, latlon, sample_points

# body colours, in the report's order; the nose, the last body, has its own
COLOURS = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#ec4647")
NOSE_COLOUR = "#6a4ce2"
DOTS = 300  # at most this many runs drawn for one body of one case
SQUARES = 12
CAVEATS = (
    "The wind is taken to be the same everywhere across the field: one column of air.",
    "Trees, buildings and water are not modelled: a part may be hanging in a tree.",
    "The drag of the rocket itself under a canopy is ignored.",
    "A canopy is taken to open at once.",
)
# how the base map's features are drawn: colour, width (points on screen), dashes
AREAS = {"built": "#e6e0da", "wood": "#b9d3a4", "scrub": "#d3ddb4", "wetland": "#cfe0d8",
         "bare": "#e9e2cc", "water": "#a9cbe8", "building": "#a79c94"}
LINES = {"stream": ("#6f9fd0", 0.9, ()), "river": ("#5b8fc4", 2.4, ()),
         "coast": ("#3f6f9f", 1.6, ()), "cliff": ("#7a6a58", 1.6, (1, 2)),
         "power": ("#8d8d8d", 0.7, (8, 3, 1, 3)), "rail": ("#3c3c3c", 1.8, (6, 4)),
         "major": ("#b5772a", 3.0, ()), "road": ("#6d6862", 1.9, ()),
         "track": ("#7b5b3a", 1.3, (6, 3)), "path": ("#8a6b4a", 0.9, (2, 3)),
         "hedge": ("#4e7a3a", 1.4, ()), "wall": ("#4d4742", 1.2, ()),
         "fence": ("#6e665f", 0.8, (4, 2))}
LEGEND = (("water", "water"), ("wood", "woods"), ("building", "buildings"), ("road", "roads"),
          ("track", "tracks"), ("wall", "walls"), ("fence", "fences"), ("stream", "streams"))


def colour(body, bodies):
    return NOSE_COLOUR if body == bodies - 1 else COLOURS[body % len(COLOURS)]


def duration(seconds):
    if not math.isfinite(seconds):
        return "unknown"
    minutes, rest = divmod(int(round(seconds)), 60)
    return f"{minutes} min {rest:02d} s" if minutes else f"{rest} s"


def distance_text(metres):
    return f"{metres / 1000:.2f} km" if metres >= 1000 else f"{metres:.0f} m"


def position(site, east, north):
    """The words for a point: grid reference, latitude and longitude, and from the pad."""
    away = f"{distance_text(math.hypot(east, north))} {compass(bearing(east, north))} of the pad " \
           f"(bearing {bearing(east, north):03.0f} deg)"
    if not site:
        return {"ref": "", "latlon": "", "away": away}
    latitude, longitude = (float(v) for v in latlon(site, east, north))
    return {"ref": gridref.grid_ref(latitude, longitude, 8),
            "latlon": f"{latitude:.5f}, {longitude:.5f}", "away": away}


def _sample_points(spot):
    """Up to DOTS of the places the runs put it, to whole metres."""
    return np.round(sample_points(spot, DOTS)).astype(int).tolist()


def _spot_data(spot, site):
    words = position(site, *spot.mode)
    return {
        "body": spot.body, "name": spot.name, "share": round(spot.share, 3),
        "mode": [round(spot.mode[0]), round(spot.mode[1])], **words,
        "time": duration(spot.time), "rate": round(spot.rate, 1),
        "area": [round(spot.areas[s]) for s in LEVELS],
        "outlines": [[thin(np.vstack([line, line[:1]]), 2.0) for line in spot.outlines[s]]
                     for s in LEVELS],
        "dots": _sample_points(spot),
        "square": spot.square,
        "squares": [[q.reference, round(q.share, 4), np.round(q.corners).astype(int).tolist()]
                    for q in spot.squares[:SQUARES]],
    }


# --- pictures -----------------------------------------------------------------

def _figure(width=7.2, height=7.2):
    figure = Figure(figsize=(width, height), dpi=125)
    FigureCanvasAgg(figure)
    return figure


def _png(figure, colours=True):
    packed = io.BytesIO()
    figure.savefig(packed, format="png")
    if colours:  # a map has few enough colours to keep as a palette, a third of the size
        small = io.BytesIO()
        Image.open(packed).convert("RGB").quantize(192, method=Image.Quantize.MEDIANCUT) \
            .save(small, "PNG", optimize=True)
        packed = small
    return base64.b64encode(packed.getvalue()).decode("ascii")


def _compound(rings):
    codes, points = [], []
    for ring in rings:
        points += ring + [ring[0]]
        codes += [Path.MOVETO] + [Path.LINETO] * (len(ring) - 1) + [Path.CLOSEPOLY]
    return Path(points, codes)


def _draw_base(axes, base, half_view):
    if base.shade:
        shade = Image.open(io.BytesIO(base64.b64decode(base.shade)))
        axes.imshow(np.asarray(shade), extent=(-base.half, base.half, -base.half, base.half),
                    interpolation="bilinear", zorder=0)
    index = base.interval * 5
    for heavy, width in ((False, 0.35), (True, 0.8)):
        lines = [line for level, line in base.contours if (level % index == 0) == heavy]
        axes.add_collection(LineCollection(lines, colors="#a88a6a", linewidths=width,
                                           alpha=0.75, zorder=1))
    for kind, fill in AREAS.items():
        shapes = [_compound(rings) for rings in base.areas.get(kind, [])]
        if shapes:
            axes.add_collection(PathCollection(shapes, facecolors=fill, edgecolors="none",
                                               alpha=0.85, zorder=2))
    for kind, (ink, width, dashes) in LINES.items():
        if base.lines.get(kind):
            axes.add_collection(LineCollection(
                base.lines[kind], colors=ink, linewidths=width * 0.55, zorder=3,
                linestyles=(0, dashes) if dashes else "solid"))
    for east, north, name, _ in base.labels:
        if abs(east) < half_view * 0.95 and abs(north) < half_view * 0.95:
            axes.annotate(name, (east, north), fontsize=6.5, color="#4a4038", ha="center",
                          zorder=4, annotation_clip=True,
                          path_effects=[withStroke(linewidth=2, foreground="white")])


def _frame_view(points):
    """The middle and half side of a square taking in the pad and the points."""
    points = np.vstack([points, (0.0, 0.0)])
    low, high = points.min(axis=0), points.max(axis=0)
    centre = (low + high) / 2
    half = max(float((high - low).max()) / 2 * 1.18, 150.0)
    return centre, half


def _finish(axes, centre, half, credit):
    axes.set_xlim(centre[0] - half, centre[0] + half)
    axes.set_ylim(centre[1] - half, centre[1] + half)
    axes.set_xticks([])
    axes.set_yticks([])
    halo = [withStroke(linewidth=2.5, foreground="white")]
    axes.plot(0, 0, marker="^", ms=10, color="#111111", mec="white", zorder=9)
    axes.annotate("Pad", (0, 0), (6, -11), textcoords="offset points", fontsize=8, weight="bold",
                  zorder=9, path_effects=halo)
    length = max(n * 10**k for k in range(0, 5) for n in (1, 2, 5) if n * 10**k <= 0.6 * half)
    x, y = centre[0] - half * 0.93, centre[1] - half * 0.9
    axes.plot([x, x + length], [y, y], color="#111111", lw=3, solid_capstyle="butt", zorder=9,
              path_effects=[withStroke(linewidth=5, foreground="white")])
    axes.annotate(distance_text(length), (x + length / 2, y), (0, 5), textcoords="offset points",
                  ha="center", fontsize=8, zorder=9, path_effects=halo)
    axes.annotate("N", (0.955, 0.955), (0.955, 0.875), xycoords="axes fraction", ha="center",
                  va="center", fontsize=10, weight="bold", zorder=9, path_effects=halo,
                  arrowprops={"arrowstyle": "-|>", "color": "#111111"})
    axes.annotate(credit, (0.995, 0.005), xycoords="axes fraction", ha="right", va="bottom",
                  fontsize=4.8, color="#333333", zorder=9, path_effects=halo)


def case_picture(base, case, bodies):
    """One case's map: the areas of every body, its most likely place and the first squares."""
    spots = case["spots"]
    points = [line for s in spots for line in s.outlines[0.95]] or [np.zeros((1, 2))]
    centre, half = _frame_view(np.concatenate(points))
    figure = _figure()
    axes = figure.add_axes((0, 0, 1, 1))
    axes.set_aspect("equal")
    _draw_base(axes, base, half)
    for spot in spots:
        ink = colour(spot.body, bodies)
        for share, alpha, width, style in ((0.95, 0.0, 1.0, (0, (4, 2))), (0.8, 0.10, 1.4, "solid"),
                                           (0.5, 0.22, 2.2, "solid")):
            if spot.outlines[share]:
                shape = _compound([line.tolist() for line in spot.outlines[share]])
                if alpha:
                    axes.add_patch(PathPatch(shape, fc=ink, alpha=alpha, ec="none", zorder=5))
                axes.add_patch(PathPatch(shape, fill=False, ec=ink, lw=width, ls=style, zorder=6,
                                         path_effects=[withStroke(linewidth=width + 1.6,
                                                                  foreground="white")]))
        for rank, square in enumerate(spot.squares[:5], start=1):
            ring = np.vstack([square.corners, square.corners[:1]])
            axes.plot(ring[:, 0], ring[:, 1], color="#222222", lw=0.6, zorder=6.5)
            middle = square.corners.mean(axis=0)
            if np.all(np.abs(middle - centre) < half) and np.ptp(square.corners[:, 0]) > half / 28:
                axes.annotate(str(rank), middle, ha="center", va="center", fontsize=6.5, zorder=7,
                              path_effects=[withStroke(linewidth=2, foreground="white")])
        axes.plot(*spot.mode, marker="o", ms=8, mfc="none", mec="white", mew=3.2, zorder=8)
        axes.plot(*spot.mode, marker="o", ms=8, mfc="none", mec=ink, mew=1.8, zorder=8)
        axes.plot(*spot.mode, marker="+", ms=8, color=ink, mew=1.5, zorder=8)
        axes.annotate(spot.name, spot.mode, (7, 5), textcoords="offset points", fontsize=8,
                      weight="bold", color="#111111", zorder=9,
                      path_effects=[withStroke(linewidth=3, foreground="white")])
    _finish(axes, centre, half, base.credit)
    return _png(figure)


def overview_picture(base, cases, bodies):
    """Every case's most likely places, numbered as the cases are listed."""
    points = [s.mode for case in cases for s in case["spots"]] or [(0.0, 0.0)]
    centre, half = _frame_view(np.array(points))
    figure = _figure()
    axes = figure.add_axes((0, 0, 1, 1))
    axes.set_aspect("equal")
    _draw_base(axes, base, half)
    for number, case in enumerate(cases, start=1):
        for spot in case["spots"]:
            axes.annotate(str(number), spot.mode, ha="center", va="center", fontsize=7,
                          weight="bold", color="white", zorder=8,
                          bbox={"boxstyle": "circle,pad=0.18", "fc": colour(spot.body, bodies),
                                "ec": "white", "lw": 1.0})
    _finish(axes, centre, half, base.credit)
    return _png(figure)


def fallback_picture(fallback, names):
    """Downwind distance against the wind at the ground, one small chart for each case."""
    columns = 3
    rows = max(math.ceil(len(fallback) / columns), 1)
    figure = _figure(7.4, 0.5 + 1.9 * rows)
    top = max((p90 for case in fallback for line in case["bodies"].values()
               for _, _, _, p90 in line), default=1.0)
    for i, case in enumerate(fallback):
        axes = figure.add_subplot(rows, columns, i + 1)
        alone = len(case["bodies"]) == 1
        for name, line in case["bodies"].items():
            speed, middle, low, high = np.array(line).T
            ink = colour(names.index(name), len(names))
            if alone:
                axes.fill_between(speed, low, high, color=ink, alpha=0.15, lw=0)
            axes.plot(speed, middle, color=ink, lw=2, marker="o", ms=3.5, label=name)
        axes.set_title(_wrap(case["name"], 34), fontsize=7.5, color="#191919")
        axes.set_ylim(min(0.0, axes.get_ylim()[0]), top * 1.05)
        axes.grid(color="#e7e7e7", lw=0.6)
        axes.tick_params(labelsize=6.5, colors="#666666", length=0)
        for side in axes.spines.values():
            side.set_color("#c2c2c2")
        if i % columns == 0:
            axes.set_ylabel("m downwind", fontsize=7, color="#666666")
        if i + columns >= len(fallback):
            axes.set_xlabel("wind at the ground, m/s", fontsize=7, color="#666666")
    handles = {}
    for axes in figure.axes:
        for handle, label in zip(*axes.get_legend_handles_labels()):
            handles.setdefault(label, handle)
    if len(handles) > 1:
        figure.legend(handles.values(), handles.keys(), loc="upper center", ncol=len(handles),
                      fontsize=7, frameon=False)
    figure.tight_layout(rect=(0, 0, 1, 0.95 if len(handles) > 1 else 1))
    return _png(figure, colours=False)


def _wrap(text, width):
    words, lines = text.split(), [""]
    for word in words:
        if lines[-1] and len(lines[-1]) + len(word) + 1 > width:
            lines.append("")
        lines[-1] = f"{lines[-1]} {word}".strip()
    return "\n".join(lines[:3])


# --- the page ------------------------------------------------------------------

def _table(rows, head=()):
    cells = lambda row, tag: "".join(f"<{tag}>{html.escape(str(v))}</{tag}>" for v in row)
    top = f"<tr>{cells(head, 'th')}</tr>" if head else ""
    body = "".join(f"<tr>{cells(row, 'td')}</tr>" for row in rows)
    return f"<div class=scroll><table>{top}{body}</table></div>"


def _spot_rows(site, case):
    rows = []
    for spot in case["spots"]:
        words = position(site, *spot.mode)
        share = "" if spot.share > 0.995 else f" (on its own in {100 * spot.share:.0f} % of runs)"
        rows.append((spot.name + share, words["ref"] or "-", words["latlon"] or "-", words["away"],
                     f"after {duration(spot.time)} at {spot.rate:.1f} m/s"))
    return rows


def _order_rows(case):
    rows = []
    for spot in case["spots"]:
        rows.append((spot.name, f"{spot.square:.0f} m squares",
                     ", ".join(f"{q.reference} ({100 * q.share:.0f} %)" for q in spot.squares[:8])))
    return rows


def _static(info, base, cases, fallback, names):
    """Everything as text and pictures: what prints, and what shows without scripts."""
    out = ["<section class=cover><h2>What these maps are of</h2>",
           _table(info["facts"]),
           f"<h2>{html.escape(safety.TITLE)}</h2><p>{html.escape(safety.SHORT)}</p><ul>",
           "".join(f"<li>{html.escape(p)}</li>" for p in safety.POINTS),
           "</ul><h2>What the maps leave out</h2><ul>",
           "".join(f"<li>{html.escape(c)}</li>" for c in CAVEATS)]
    out += [f"<li>{html.escape(note)}</li>" for note in info.get("notes", [])]
    out.append("</ul></section>")
    site = info.get("site")
    head = ("Part", "Grid reference", "Latitude, longitude", "From the pad", "Down")
    if len(cases) > 1:
        listed = [(i, case["name"], "; ".join(case.get("covers", [])))
                  for i, case in enumerate(cases, start=1)]
        out += ["<section><h2>Every case's most likely places</h2>",
                f"<img class=picture alt='Overview map' "
                f"src='data:image/png;base64,{overview_picture(base, cases, len(names))}'>",
                _table(listed, ("No.", "Case", "Also covers")), "</section>"]
    for number, case in enumerate(cases, start=1):
        title = f"{number}. {case['name']}" if len(cases) > 1 else case["name"]
        out.append(f"<section class=case><h2>{html.escape(title)}</h2>")
        if case.get("covers"):
            out.append(f"<p>Also what happens if: {html.escape('; '.join(case['covers']))}.</p>")
        if case.get("note"):
            out.append(f"<p class=warn>{html.escape(case['note'])}</p>")
        out += [f"<img class=picture alt='{html.escape(case['name'])}' "
                f"src='data:image/png;base64,{case_picture(base, case, len(names))}'>",
                "<p class=key>Solid thick: 50 % area. Solid: 80 %. Dashed: 95 %. "
                "Numbered squares: where to look first.</p>",
                _table(_spot_rows(site, case), head),
                "<h3>Search order</h3>",
                _table(_order_rows(case), ("Part", "Size", "Likeliest first (share)")),
                "</section>"]
    if fallback:
        speeds = sorted({row[0] for case in fallback for line in case["bodies"].values()
                         for row in line})
        rows = []
        for case in fallback:
            for name, line in case["bodies"].items():
                at = {row[0]: row for row in line}
                rows.append((case["name"], name,
                             *(f"{at[s][1]:.0f} ({at[s][2]:.0f} to {at[s][3]:.0f})" if s in at else "-"
                               for s in speeds)))
        out += ["<section><h2>If the wind on the day is not the forecast</h2>",
                f"<p>{html.escape(info.get('fallback_note', ''))}</p>",
                f"<img class='picture chart' alt='Drift against ground wind' "
                f"src='data:image/png;base64,{fallback_picture(fallback, names)}'>",
                "<p>Metres downwind of the pad, the middle run (and the 10th to 90th percentile), "
                "for each wind at the ground:</p>",
                _table(rows, ("Case", "Part", *(f"{s:g} m/s" for s in speeds))),
                "</section>"]
    return "".join(out)


def page(info, base, cases, names, fallback=()):
    """The whole page, as text. names are the record's bodies, in its order."""
    site = info.get("site")
    grid = gridref.system_for(*site) if site else None
    data = {
        "site": site,
        "grid": None if grid is None else {
            "name": grid.name, "ellipsoid": grid.ellipsoid, "shift": grid.shift,
            "scale": grid.scale, "lat0": grid.lat0, "lon0": grid.lon0,
            "e0": grid.easting0, "n0": grid.northing0},
        "letters": gridref.LETTERS,
        "half": base.half, "shade": base.shade, "interval": base.interval,
        "contours": base.contours, "areas": base.areas, "lines": base.lines,
        "labels": base.labels, "credit": base.credit,
        "areaStyle": AREAS, "lineStyle": LINES,
        "colours": [colour(i, len(names)) for i in range(len(names))],
        "bodies": list(names),
        "cases": [{"key": case["key"], "name": case["name"], "covers": case.get("covers", []),
                   "note": case.get("note", ""),
                   "spots": [_spot_data(s, site) for s in case["spots"]]} for case in cases],
    }
    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    title = html.escape(info["title"])
    return (TEMPLATE.replace("__TITLE__", title)
            .replace("__SUBTITLE__", html.escape(info.get("subtitle", "")))
            .replace("__WARNING__", html.escape(safety.SHORT))
            .replace("__STATIC__", _static(info, base, cases, fallback, names))
            .replace("__DATA__", blob))


# --- for a GPS or a mapping app --------------------------------------------------

def _kml_colour(ink, alpha):
    return f"{alpha:02x}{ink[5:7]}{ink[3:5]}{ink[1:3]}"  # KML says alpha, blue, green, red


def kml(info, cases, names):
    """The areas and places of every case as KML, a folder for each. None without a site."""
    site = info.get("site")
    if not site:
        return None

    def ring(points):
        latitude, longitude = latlon(site, points[:, 0], points[:, 1])
        text = " ".join(f"{b:.6f},{a:.6f},0" for a, b in zip(latitude, longitude))
        return f"<LinearRing><coordinates>{text}</coordinates></LinearRing>"

    def point(name, at, style="", about=""):
        latitude, longitude = latlon(site, *at)
        return (f"<Placemark><name>{escape(name)}</name>{style}"
                f"<description>{escape(about)}</description><Point><coordinates>"
                f"{float(longitude):.6f},{float(latitude):.6f},0</coordinates></Point></Placemark>")

    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
           f"<name>{escape(info['title'])}</name>",
           f"<description>{escape(safety.SHORT)}</description>"]
    for i in range(len(names)):
        ink = colour(i, len(names))
        for share, width, alpha in ((50, 3, 0x66), (80, 2, 0x33), (95, 1, 0x14)):
            out.append(f'<Style id="b{i}-{share}"><LineStyle><color>{_kml_colour(ink, 255)}</color>'
                       f"<width>{width}</width></LineStyle><PolyStyle>"
                       f"<color>{_kml_colour(ink, alpha)}</color></PolyStyle></Style>")
    out.append(point("Launch pad", (0.0, 0.0)))
    for case in cases:
        out.append(f"<Folder><name>{escape(case['name'])}</name>"
                   f"<visibility>{1 if case is cases[0] else 0}</visibility>")
        hidden = "" if case is cases[0] else "<visibility>0</visibility>"
        for spot in case["spots"]:
            words = position(site, *spot.mode)
            about = f"{words['ref']} {words['latlon']}, {words['away']}"
            out.append(point(f"{spot.name}: most likely", spot.mode, hidden, about))
            for share in LEVELS:
                for line in spot.outlines[share]:
                    out.append(f"<Placemark><name>{escape(spot.name)}: {share:.0%} area</name>"
                               f"{hidden}<styleUrl>#b{spot.body}-{int(share * 100)}</styleUrl>"
                               f"<Polygon><outerBoundaryIs>{ring(np.vstack([line, line[:1]]))}"
                               "</outerBoundaryIs></Polygon></Placemark>")
        out.append("</Folder>")
    out.append("</Document></kml>")
    return "\n".join(out)


def gpx(info, cases):
    """Waypoints for the pad, each most likely place and the first squares to search, and the
    80 % areas of the first case as tracks. None without a site."""
    site = info.get("site")
    if not site:
        return None

    def at(east, north):
        latitude, longitude = latlon(site, east, north)
        return f'lat="{float(latitude):.6f}" lon="{float(longitude):.6f}"'

    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<gpx version="1.1" creator="rocket search map" '
           'xmlns="http://www.topografix.com/GPX/1/1">',
           f"<metadata><name>{escape(info['title'])}</name></metadata>",
           f"<wpt {at(0.0, 0.0)}><name>Pad</name></wpt>"]
    for number, case in enumerate(cases, start=1):
        label = f"{number} " if len(cases) > 1 else ""
        for spot in case["spots"]:
            out.append(f"<wpt {at(*spot.mode)}><name>{escape(label + spot.name)}</name>"
                       f"<desc>{escape(case['name'])}</desc></wpt>")
    if cases:
        for spot in cases[0]["spots"]:
            for rank, square in enumerate(spot.squares[:5], start=1):
                out.append(f"<wpt {at(square.east, square.north)}>"
                           f"<name>{escape(spot.name)} search {rank}</name>"
                           f"<desc>{escape(square.reference)} {square.share:.0%}</desc></wpt>")
        for spot in cases[0]["spots"]:
            out.append(f"<trk><name>{escape(spot.name)} 80% area</name>")
            for line in spot.outlines[0.8]:
                closed = np.vstack([line, line[:1]])
                points = "".join(f"<trkpt {at(e, n)}/>" for e, n in closed)
                out.append(f"<trkseg>{points}</trkseg>")
            out.append("</trk>")
    out.append("</gpx>")
    return "\n".join(out)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>__TITLE__</title>
<style>
:root { --ink:#191919; --muted:#5e5e5e; --line:#d6d6d6; --surface:#ffffff; --panel:#f5f5f3; }
* { box-sizing: border-box; }
body { margin:0; font:15px/1.4 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
       color:var(--ink); background:var(--surface); }
header { padding:10px 14px 6px; }
h1 { font-size:18px; margin:0; } h2 { font-size:17px; margin:18px 0 6px; }
h3 { font-size:15px; margin:12px 0 4px; }
header p { margin:2px 0; color:var(--muted); font-size:13px; }
.warnline { color:#8a3b00; font-size:12px; }
section { padding:0 14px 8px; }
table { border-collapse:collapse; font-size:13px; margin:4px 0 8px; }
td, th { border:1px solid var(--line); padding:3px 7px; text-align:left; vertical-align:top; }
th { background:var(--panel); font-weight:600; }
.scroll { overflow-x:auto; }
.picture { display:block; width:100%; max-width:760px; height:auto; border:1px solid var(--line); }
.chart { border:0; }
.key { color:var(--muted); font-size:12px; margin:4px 0; }
.warn { color:#8a3b00; font-weight:600; }
#app { display:none; }
.js #app { display:block; }
.js section.case, .js #static > section:not(.cover) { display:none; }
.js.all section.case, .js.all #static > section:not(.cover) { display:block; }
.js section.cover { display:none; }
.js.all section.cover { display:block; }
#bar { display:flex; flex-wrap:wrap; gap:6px; padding:4px 14px; align-items:center; }
select, button { font:inherit; min-height:34px; border:1px solid var(--line); border-radius:6px;
                 background:var(--surface); color:var(--ink); padding:4px 10px; }
#case { flex:1 1 220px; max-width:520px; }
.chip { display:inline-flex; align-items:center; gap:6px; font-size:13px; min-height:30px;
        padding:2px 10px; border:1px solid var(--line); border-radius:15px; cursor:pointer; }
.chip.off { opacity:.42; }
.swatch { width:11px; height:11px; border-radius:50%; display:inline-block; flex:none; }
#mapbox { position:relative; height:68vh; min-height:320px; border-top:1px solid var(--line);
          border-bottom:1px solid var(--line); overflow:hidden; }
#map { width:100%; height:100%; display:block; touch-action:none; cursor:grab; }
#tools { position:absolute; right:8px; bottom:26px; display:flex; flex-direction:column; gap:6px; }
#tools button { width:40px; height:40px; font-size:19px; padding:0; background:rgba(255,255,255,.93); }
#tap { padding:8px 14px; background:var(--panel); font-size:14px; min-height:62px; }
#tap b { font-size:15px; }
.row { display:flex; flex-wrap:wrap; gap:6px; margin-top:6px; }
#results { padding:6px 14px 14px; }
.card { border:1px solid var(--line); border-radius:8px; padding:8px 10px; margin:8px 0;
        max-width:760px; }
.card h3 { margin:0 0 4px; display:flex; align-items:center; gap:7px; }
.card p { margin:2px 0; font-size:13px; }
.big { font-size:17px !important; font-weight:600; }
ol { margin:4px 0; padding-left:22px; font-size:13px; }
ol li { cursor:pointer; padding:2px 0; }
#more { margin:6px 14px 18px; }
@media print {
  #app, #more { display:none !important; }
  .js section.case, .js #static > section:not(.cover), .js section.cover { display:block; }
  section.case, #static > section { break-before:page; }
  #static > section.cover { break-before:auto; }
  .picture { max-width:100%; max-height:62vh; width:auto; }
}
</style>
</head>
<body>
<script>document.documentElement.className = "js";</script>
<header>
  <h1>__TITLE__</h1>
  <p>__SUBTITLE__</p>
  <p class="warnline">__WARNING__</p>
</header>
<div id="app">
  <div id="bar"><select id="case" aria-label="What went wrong"></select></div>
  <div id="bar2" class="row" style="padding:0 14px 6px"></div>
  <div id="mapbox">
    <canvas id="map"></canvas>
    <div id="tools">
      <button id="zin" aria-label="Zoom in">+</button>
      <button id="zout" aria-label="Zoom out">&minus;</button>
      <button id="fit" aria-label="Show it all">&#9974;</button>
    </div>
  </div>
  <div id="tap">Tap the map for a position.</div>
  <div id="results"></div>
</div>
<button id="more" hidden>Show the cover page, every map and the wind table</button>
<div id="static">__STATIC__</div>
<script id="data" type="application/json">__DATA__</script>
<script>
"use strict";
(function () {
const D = JSON.parse(document.getElementById("data").textContent);
const R = 6371008.8, LEVEL = ["50 %", "80 %", "95 %"];
const canvas = document.getElementById("map"), ctx = canvas.getContext("2d");
const view = {x: 0, y: 0, s: 0.2};
const shown = {bodies: D.bodies.map(() => true), levels: [true, true, true], squares: true,
               dots: false, base: true};
let caseIndex = 0, tapped = null, shade = null;
if (D.shade) { shade = new Image(); shade.onload = draw; shade.src = "data:image/png;base64," + D.shade; }

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

/* ---- positions ---- */
function latlon(e, n) {
  return [D.site[0] + n / R * 180 / Math.PI,
          D.site[1] + e / R / Math.cos(D.site[0] * Math.PI / 180) * 180 / Math.PI];
}
function toXYZ(lat, lon, ell) {
  const a = ell[0], e2 = 1 - (ell[1] / a) ** 2, nu = a / Math.sqrt(1 - e2 * Math.sin(lat) ** 2);
  return [nu * Math.cos(lat) * Math.cos(lon), nu * Math.cos(lat) * Math.sin(lon),
          (1 - e2) * nu * Math.sin(lat)];
}
function fromXYZ(x, y, z, ell) {
  const a = ell[0], e2 = 1 - (ell[1] / a) ** 2, p = Math.hypot(x, y);
  let lat = Math.atan2(z, p * (1 - e2));
  for (let i = 0; i < 8; i++) {
    const nu = a / Math.sqrt(1 - e2 * Math.sin(lat) ** 2);
    lat = Math.atan2(z + e2 * nu * Math.sin(lat), p);
  }
  return [lat, Math.atan2(y, x)];
}
function helmert(c, s) {
  const [x, y, z] = c, rad = r => r / 3600 * Math.PI / 180;
  const rx = rad(s[3]), ry = rad(s[4]), rz = rad(s[5]), k = 1 + s[6] * 1e-6;
  return [s[0] + k * x - rz * y + ry * z, s[1] + rz * x + k * y - rx * z,
          s[2] - ry * x + rx * y + k * z];
}
function toGrid(latitude, longitude) {
  const g = D.grid, rad = Math.PI / 180;
  const xyz = helmert(toXYZ(latitude * rad, longitude * rad, [6378137.0, 6356752.314245]), g.shift);
  const [lat, lon] = fromXYZ(xyz[0], xyz[1], xyz[2], g.ellipsoid);
  const a = g.ellipsoid[0], b = g.ellipsoid[1], n = (a - b) / (a + b), lat0 = g.lat0 * rad;
  const less = lat - lat0, more = lat + lat0;
  const M = b * g.scale * ((1 + n + 1.25 * n * n + 1.25 * n ** 3) * less
    - (3 * n + 3 * n * n + 21 / 8 * n ** 3) * Math.sin(less) * Math.cos(more)
    + (15 / 8 * n * n + 15 / 8 * n ** 3) * Math.sin(2 * less) * Math.cos(2 * more)
    - 35 / 24 * n ** 3 * Math.sin(3 * less) * Math.cos(3 * more));
  const e2 = 1 - (b / a) ** 2, root = 1 - e2 * Math.sin(lat) ** 2;
  const nu = a * g.scale / Math.sqrt(root), rho = a * g.scale * (1 - e2) / root ** 1.5;
  const eta2 = nu / rho - 1, sin = Math.sin(lat), cos = Math.cos(lat), t2 = Math.tan(lat) ** 2;
  const d = lon - g.lon0 * rad;
  const north = M + g.n0 + nu / 2 * sin * cos * d ** 2
    + nu / 24 * sin * cos ** 3 * (5 - t2 + 9 * eta2) * d ** 4
    + nu / 720 * sin * cos ** 5 * (61 - 58 * t2 + t2 * t2) * d ** 6;
  const east = g.e0 + nu * cos * d + nu / 6 * cos ** 3 * (nu / rho - t2) * d ** 3
    + nu / 120 * cos ** 5 * (5 - 18 * t2 + t2 * t2 + 14 * eta2 - 58 * t2 * eta2) * d ** 5;
  return [east, north];
}
function gridRef(latitude, longitude) {
  if (!D.grid) return "";
  const [east, north] = toGrid(latitude, longitude), L = D.letters;
  const e1 = Math.floor(east / 1e5), n1 = Math.floor(north / 1e5);
  let letters;
  if (D.grid.name === "OSGB") {
    if (e1 < 0 || e1 > 6 || n1 < 0 || n1 > 12) return "";
    const first = (19 - n1) - (19 - n1) % 5 + Math.floor((e1 + 10) / 5);
    letters = L[first] + L[(19 - n1) * 5 % 25 + e1 % 5];
  } else {
    if (e1 < 0 || e1 > 4 || n1 < 0 || n1 > 4) return "";
    letters = L[(4 - n1) * 5 + e1];
  }
  const pad = v => String(Math.floor(v / 10)).padStart(4, "0");
  return letters + " " + pad(east - e1 * 1e5) + " " + pad(north - n1 * 1e5);
}
function words(e, n) {
  const d = Math.hypot(e, n), b = (Math.atan2(e, n) * 180 / Math.PI + 360) % 360;
  const names = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"];
  return (d >= 1000 ? (d / 1000).toFixed(2) + " km " : Math.round(d) + " m ")
    + names[Math.floor((b + 22.5) / 45) % 8] + " of the pad (bearing "
    + String(Math.round(b) % 360).padStart(3, "0") + " deg)";
}
function copy(text, button) {
  const done = () => { const was = button.textContent; button.textContent = "Copied";
                       setTimeout(() => { button.textContent = was; }, 1200); };
  const old = () => {
    const box = el("textarea"); box.value = text; document.body.appendChild(box); box.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    box.remove();
    if (ok) done(); else window.prompt("Copy this:", text);
  };
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, old);
  else old();
}
function copyButton(label, text) {
  const b = el("button", label);
  b.onclick = () => copy(text, b);
  return b;
}

/* ---- the map ---- */
function pathOf(lines, close) {
  const p = new Path2D();
  for (const line of lines) {
    if (!line.length) continue;
    p.moveTo(line[0][0], line[0][1]);
    for (let i = 1; i < line.length; i++) p.lineTo(line[i][0], line[i][1]);
    if (close) p.closePath();
  }
  return p;
}
const basePaths = {
  areas: Object.keys(D.areaStyle).filter(k => D.areas[k]).map(
    k => [D.areaStyle[k], pathOf([].concat(...D.areas[k]), true)]),
  lines: Object.keys(D.lineStyle).filter(k => D.lines[k]).map(
    k => [D.lineStyle[k], pathOf(D.lines[k], false)]),
  contours: [pathOf(D.contours.filter(c => c[0] % (D.interval * 5)).map(c => c[1]), false),
             pathOf(D.contours.filter(c => !(c[0] % (D.interval * 5))).map(c => c[1]), false)],
};
function size() {
  const box = canvas.parentNode.getBoundingClientRect(), r = window.devicePixelRatio || 1;
  canvas.width = Math.round(box.width * r);
  canvas.height = Math.round(box.height * r);
  return [box.width, box.height, r];
}
let W = 300, H = 300, ratio = 1;
const sx = e => (e - view.x) * view.s + W / 2;
const sy = n => (view.y - n) * view.s + H / 2;
function world(on) {
  if (on) ctx.setTransform(ratio * view.s, 0, 0, -ratio * view.s,
                           ratio * (W / 2 - view.x * view.s), ratio * (H / 2 + view.y * view.s));
  else ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
}
function label(text, x, y, font, align) {
  ctx.font = font; ctx.textAlign = align || "left"; ctx.lineJoin = "round";
  ctx.lineWidth = 3.5; ctx.strokeStyle = "rgba(255,255,255,.92)"; ctx.strokeText(text, x, y);
  ctx.fillStyle = "#161616"; ctx.fillText(text, x, y);
}
function spotsShown() {
  if (D.cases[caseIndex] === undefined) return [];
  return D.cases[caseIndex].spots.filter(s => shown.bodies[s.body]);
}
function draw() {
  world(false);
  ctx.fillStyle = "#e9e7e1"; ctx.fillRect(0, 0, W, H);
  const px = 1 / view.s;
  if (shown.base && shade && shade.complete)
    ctx.drawImage(shade, sx(-D.half), sy(D.half), 2 * D.half * view.s, 2 * D.half * view.s);
  world(true);
  if (shown.base) {
    ctx.strokeStyle = "rgba(160,128,96,.7)";
    ctx.lineWidth = 0.6 * px; if (view.s > 0.12) ctx.stroke(basePaths.contours[0]);
    ctx.lineWidth = 1.4 * px; ctx.stroke(basePaths.contours[1]);
    ctx.globalAlpha = 0.85;
    for (const [fill, path] of basePaths.areas) { ctx.fillStyle = fill; ctx.fill(path, "evenodd"); }
    ctx.globalAlpha = 1;
    for (const [style, path] of basePaths.lines) {
      ctx.strokeStyle = style[0]; ctx.lineWidth = style[1] * px;
      ctx.setLineDash(style[2].map(v => v * px)); ctx.stroke(path);
    }
    ctx.setLineDash([]);
  }
  const cs = D.cases[caseIndex];
  if (cs) {
    for (const spot of spotsShown()) {
      const ink = D.colours[spot.body];
      for (const i of [2, 1, 0]) {
        if (!shown.levels[i]) continue;
        const path = pathOf(spot.outlines[i], true);
        if (i < 2) { ctx.globalAlpha = i === 0 ? 0.22 : 0.11; ctx.fillStyle = ink; ctx.fill(path, "evenodd"); ctx.globalAlpha = 1; }
        ctx.setLineDash(i === 2 ? [7 * px, 4 * px] : []);
        ctx.strokeStyle = "rgba(255,255,255,.9)"; ctx.lineWidth = [5, 3.8, 3][i] * px; ctx.stroke(path);
        ctx.strokeStyle = ink; ctx.lineWidth = [2.8, 1.8, 1.3][i] * px; ctx.stroke(path);
        ctx.setLineDash([]);
      }
      if (shown.dots) {
        ctx.fillStyle = ink; ctx.globalAlpha = 0.55;
        for (const [e, n] of spot.dots) { ctx.beginPath(); ctx.arc(e, n, 2.2 * px, 0, 7); ctx.fill(); }
        ctx.globalAlpha = 1;
      }
      if (shown.squares) {
        ctx.strokeStyle = "rgba(20,20,20,.75)"; ctx.lineWidth = 0.9 * px;
        ctx.stroke(pathOf(spot.squares.map(q => q[2]), true));
      }
    }
  }
  world(false);
  if (shown.base && view.s > 0.18)
    for (const [e, n, name] of D.labels) label(name, sx(e), sy(n), "11px system-ui, sans-serif", "center");
  if (cs) {
    for (const spot of spotsShown()) {
      if (shown.squares && spot.square * view.s > 22)
        spot.squares.forEach((q, i) => {
          const e = (q[2][0][0] + q[2][2][0]) / 2, n = (q[2][0][1] + q[2][2][1]) / 2;
          label(String(i + 1), sx(e), sy(n) + 4, "11px system-ui, sans-serif", "center");
        });
      mark(spot.mode, D.colours[spot.body]);
      label(spot.name, sx(spot.mode[0]) + 10, sy(spot.mode[1]) - 8, "bold 13px system-ui, sans-serif");
    }
  } else {
    D.cases.forEach((c, i) => {
      for (const spot of c.spots) {
        if (!shown.bodies[spot.body]) continue;
        const x = sx(spot.mode[0]), y = sy(spot.mode[1]);
        ctx.beginPath(); ctx.arc(x, y, 10, 0, 7); ctx.fillStyle = D.colours[spot.body]; ctx.fill();
        ctx.lineWidth = 1.5; ctx.strokeStyle = "#fff"; ctx.stroke();
        ctx.font = "bold 11px system-ui, sans-serif"; ctx.textAlign = "center"; ctx.fillStyle = "#fff";
        ctx.fillText(String(i + 1), x, y + 4);
      }
    });
  }
  const px0 = sx(0), py0 = sy(0);
  ctx.beginPath(); ctx.moveTo(px0, py0 - 8); ctx.lineTo(px0 + 7, py0 + 6); ctx.lineTo(px0 - 7, py0 + 6);
  ctx.closePath(); ctx.fillStyle = "#111"; ctx.fill(); ctx.lineWidth = 1.5; ctx.strokeStyle = "#fff"; ctx.stroke();
  label("Pad", px0 + 9, py0 + 12, "bold 12px system-ui, sans-serif");
  if (tapped) mark(tapped, "#c4122f");
  furniture();
}
function mark(at, ink) {
  const x = sx(at[0]), y = sy(at[1]);
  for (const [w, c] of [[5, "#fff"], [2.4, ink]]) {
    ctx.lineWidth = w; ctx.strokeStyle = c;
    ctx.beginPath(); ctx.arc(x, y, 8, 0, 7); ctx.moveTo(x - 5, y); ctx.lineTo(x + 5, y);
    ctx.moveTo(x, y - 5); ctx.lineTo(x, y + 5); ctx.stroke();
  }
}
function furniture() {
  let length = 1;
  for (const k of [1, 10, 100, 1000, 10000]) for (const n of [1, 2, 5]) if (n * k * view.s <= 120) length = n * k;
  const x = 10, y = H - 12;
  ctx.lineWidth = 6; ctx.strokeStyle = "#fff"; ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x + length * view.s, y); ctx.stroke();
  ctx.lineWidth = 3; ctx.strokeStyle = "#111"; ctx.stroke();
  label(length >= 1000 ? length / 1000 + " km" : length + " m", x + length * view.s / 2, y - 7, "12px system-ui, sans-serif", "center");
  const nx = W - 22, ny = 20;
  ctx.beginPath(); ctx.moveTo(nx, ny - 12); ctx.lineTo(nx + 6, ny + 6); ctx.lineTo(nx, ny + 2); ctx.lineTo(nx - 6, ny + 6);
  ctx.closePath(); ctx.fillStyle = "#111"; ctx.fill(); ctx.lineWidth = 1.2; ctx.strokeStyle = "#fff"; ctx.stroke();
  label("N", nx, ny + 19, "bold 12px system-ui, sans-serif", "center");
  ctx.font = "9px system-ui, sans-serif"; ctx.textAlign = "right";
  const credit = D.credit.length > W / 4.6 ? D.credit.slice(0, Math.floor(W / 4.6)) + "..." : D.credit;
  ctx.fillStyle = "rgba(255,255,255,.8)"; const w = ctx.measureText(credit).width;
  ctx.fillRect(W - w - 6, H - 12, w + 6, 12); ctx.fillStyle = "#333"; ctx.fillText(credit, W - 3, H - 3);
}
function fit() {
  let points = [[0, 0]];
  const cs = D.cases[caseIndex];
  const list = cs ? spotsShown() : [];
  for (const spot of list) for (const line of spot.outlines[2]) points = points.concat(line);
  if (!cs) D.cases.forEach(c => c.spots.forEach(s => points.push(s.mode)));
  const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  view.x = (x0 + x1) / 2; view.y = (y0 + y1) / 2;
  view.s = Math.min(W / Math.max(x1 - x0, 250), H / Math.max(y1 - y0, 250)) * 0.82;
  draw();
}
function zoom(factor, x, y) {
  const e = view.x + (x - W / 2) / view.s, n = view.y - (y - H / 2) / view.s;
  view.s = Math.min(Math.max(view.s * factor, 0.02), 20);
  view.x = e - (x - W / 2) / view.s; view.y = n + (y - H / 2) / view.s;
  draw();
}

/* ---- touch and mouse ---- */
const fingers = new Map();
let travelled = 0, spread = 0;
const where = ev => { const r = canvas.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
canvas.addEventListener("pointerdown", ev => {
  canvas.setPointerCapture(ev.pointerId);
  fingers.set(ev.pointerId, where(ev));
  if (fingers.size === 1) travelled = 0;
  if (fingers.size === 2) { const [a, b] = [...fingers.values()]; spread = Math.hypot(a[0] - b[0], a[1] - b[1]); travelled = 99; }
});
canvas.addEventListener("pointermove", ev => {
  if (!fingers.has(ev.pointerId)) return;
  const was = fingers.get(ev.pointerId), now = where(ev);
  fingers.set(ev.pointerId, now);
  if (fingers.size === 1) {
    travelled += Math.hypot(now[0] - was[0], now[1] - was[1]);
    view.x -= (now[0] - was[0]) / view.s; view.y += (now[1] - was[1]) / view.s;
    draw();
  } else if (fingers.size === 2) {
    const [a, b] = [...fingers.values()], apart = Math.hypot(a[0] - b[0], a[1] - b[1]);
    if (spread > 0 && apart > 0) zoom(apart / spread, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
    spread = apart;
  }
});
function lift(ev) {
  if (!fingers.has(ev.pointerId)) return;
  const at = fingers.get(ev.pointerId);
  fingers.delete(ev.pointerId);
  if (ev.type === "pointerup" && !fingers.size && travelled < 8)
    tap(view.x + (at[0] - W / 2) / view.s, view.y - (at[1] - H / 2) / view.s);
}
canvas.addEventListener("pointerup", lift);
canvas.addEventListener("pointercancel", lift);
canvas.addEventListener("wheel", ev => {
  ev.preventDefault();
  const [x, y] = where(ev);
  zoom(Math.exp(-ev.deltaY * 0.0015), x, y);
}, {passive: false});

function within(rings, e, n) {
  let inside = false;
  for (const ring of rings)
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [xi, yi] = ring[i], [xj, yj] = ring[j];
      if ((yi > n) !== (yj > n) && e < (xj - xi) * (n - yi) / (yj - yi) + xi) inside = !inside;
    }
  return inside;
}
function tap(e, n) {
  tapped = [e, n];
  const box = document.getElementById("tap");
  box.textContent = "";
  const row = el("div", undefined, "row");
  if (D.site) {
    const [lat, lon] = latlon(e, n), ref = gridRef(lat, lon), text = lat.toFixed(5) + ", " + lon.toFixed(5);
    box.appendChild(el("b", (ref ? ref + "   " : "") + text));
    if (ref) row.appendChild(copyButton("Copy grid reference", ref));
    row.appendChild(copyButton("Copy latitude, longitude", text));
  }
  box.appendChild(el("div", words(e, n)));
  const found = [];
  for (const spot of spotsShown()) {
    const level = [0, 1, 2].find(i => within(spot.outlines[i], e, n));
    if (level !== undefined) found.push(spot.name + " " + LEVEL[level] + " area");
  }
  box.appendChild(el("div", found.length ? "Inside: " + found.join(", ") : "Outside every area shown."));
  box.appendChild(row);
  draw();
}

/* ---- the lists ---- */
const select = document.getElementById("case");
D.cases.forEach((c, i) => select.appendChild(new Option((D.cases.length > 1 ? (i + 1) + ". " : "") + c.name, i)));
if (D.cases.length > 1) select.appendChild(new Option("All cases: most likely places", D.cases.length));
function chips() {
  const bar = document.getElementById("bar2");
  bar.textContent = "";
  const add = (text, on, flip, ink) => {
    const c = el("button", undefined, "chip" + (on ? "" : " off"));
    c.setAttribute("aria-pressed", on);
    if (ink) { const s = el("span", undefined, "swatch"); s.style.background = ink; c.appendChild(s); }
    c.appendChild(el("span", text));
    c.onclick = () => { flip(); chips(); draw(); };
    bar.appendChild(c);
  };
  const present = new Set();
  D.cases.forEach(c => c.spots.forEach(s => present.add(s.body)));
  if (present.size > 1)
    D.bodies.forEach((name, i) => { if (present.has(i)) add(name, shown.bodies[i], () => { shown.bodies[i] = !shown.bodies[i]; }, D.colours[i]); });
  LEVEL.forEach((t, i) => add(t, shown.levels[i], () => { shown.levels[i] = !shown.levels[i]; }));
  add("Search squares", shown.squares, () => { shown.squares = !shown.squares; });
  add("Runs", shown.dots, () => { shown.dots = !shown.dots; });
  add("Base map", shown.base, () => { shown.base = !shown.base; });
}
function results() {
  const box = document.getElementById("results");
  box.textContent = "";
  const cs = D.cases[caseIndex];
  if (!cs) {
    const list = el("ol");
    D.cases.forEach((c, i) => {
      const item = el("li", c.name);
      item.onclick = () => { select.value = i; choose(); window.scrollTo(0, 0); };
      list.appendChild(item);
    });
    box.appendChild(el("p", "Each number on the map is a case in this list: tap one to open it."));
    box.appendChild(list);
    return;
  }
  if (cs.covers.length) box.appendChild(el("p", "Also what happens if: " + cs.covers.join("; ") + "."));
  if (cs.note) box.appendChild(el("p", cs.note, "warn"));
  for (const spot of cs.spots) {
    const card = el("div", undefined, "card"), head = el("h3");
    const s = el("span", undefined, "swatch"); s.style.background = D.colours[spot.body];
    head.appendChild(s); head.appendChild(el("span", spot.name)); card.appendChild(head);
    if (spot.share < 0.995) card.appendChild(el("p", "Comes down on its own in " + Math.round(spot.share * 100) + " % of runs."));
    if (spot.ref) card.appendChild(el("p", spot.ref, "big"));
    if (spot.latlon) card.appendChild(el("p", spot.latlon));
    card.appendChild(el("p", "Most likely " + spot.away + "."));
    card.appendChild(el("p", "Down " + spot.time + " after launch, at " + spot.rate + " m/s."));
    card.appendChild(el("p", "Areas: " + spot.area.map((a, i) => LEVEL[i] + " " + (a >= 1e5 ? (a / 1e6).toFixed(2) + " km²" : (a / 1e4).toFixed(1) + " ha")).join(", ")));
    const row = el("div", undefined, "row");
    if (spot.ref) row.appendChild(copyButton("Copy grid reference", spot.ref));
    if (spot.latlon) row.appendChild(copyButton("Copy latitude, longitude", spot.latlon));
    const go = el("button", "Show on map");
    go.onclick = () => { view.x = spot.mode[0]; view.y = spot.mode[1]; view.s = Math.max(view.s, 0.8); window.scrollTo(0, 0); draw(); };
    row.appendChild(go); card.appendChild(row);
    card.appendChild(el("p", "Search these " + spot.square + " m squares, likeliest first:"));
    const list = el("ol");
    for (const [ref, share, corners] of spot.squares) {
      const item = el("li", ref + "  (" + Math.max(1, Math.round(share * 100)) + " %)");
      item.onclick = () => { view.x = (corners[0][0] + corners[2][0]) / 2; view.y = (corners[0][1] + corners[2][1]) / 2;
                             view.s = Math.max(view.s, 1.4); shown.squares = true; chips(); window.scrollTo(0, 0); draw(); };
      list.appendChild(item);
    }
    card.appendChild(list); box.appendChild(card);
  }
}
function choose() {
  caseIndex = Number(select.value);
  tapped = null;
  document.getElementById("tap").textContent = "Tap the map for a position.";
  results();
  fit();
}
select.onchange = choose;
document.getElementById("zin").onclick = () => zoom(1.6, W / 2, H / 2);
document.getElementById("zout").onclick = () => zoom(1 / 1.6, W / 2, H / 2);
document.getElementById("fit").onclick = fit;
const more = document.getElementById("more");
more.hidden = false;
more.onclick = () => {
  const on = document.documentElement.classList.toggle("all");
  more.textContent = on ? "Hide the cover page and pictures" : "Show the cover page, every map and the wind table";
};
window.addEventListener("resize", () => { [W, H, ratio] = size(); draw(); });
[W, H, ratio] = size();
chips();
choose();
window.searchMap = {gridRef, latlon, view, draw};  /* for checking the page */
})();
</script>
</body>
</html>
"""
