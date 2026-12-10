"""The base map of a search: hill shading and contour lines from the terrain heights, and what
OpenStreetMap has round the pad (water, woods, walls, fences, tracks, buildings).

Only these go into the offline pages. They may be kept on a phone and passed on (OpenStreetMap
under the Open Database Licence, with its credit), which the aerial pictures ClusterDuck shows
on screen may not. Everything is in metres east and north of the pad.
"""

from __future__ import annotations

import base64
import gzip
import http.client
import io
import json
import math
import os
import re
import time
import urllib.parse
import urllib.request
import zlib
from dataclasses import asdict, dataclass, field

import contourpy
import numpy as np
from PIL import Image

from .searchmap import east_north, latlon
from .terrain import ELEVATION_CREDIT

OVERPASS = "https://overpass-api.de/api/interpreter"
AGENT = "rocket-recovery-search/1.0"  # says what is asking, and nothing about whom
OSM_CREDIT = "Map data (c) OpenStreetMap contributors (openstreetmap.org/copyright)"
QUERY = """[out:json][timeout:60][bbox:{box}];
(
  way["highway"]; way["waterway"]; way["railway"="rail"]; way["power"="line"];
  way["natural"~"^(water|wood|scrub|wetland|heath|cliff|coastline|bare_rock|scree|sand|beach)$"];
  way["landuse"~"^(forest|reservoir|quarry|residential|farmyard)$"];
  way["barrier"~"^(wall|fence|hedge)$"]; way["building"];
  relation["natural"~"^(water|wood)$"]; relation["landuse"="forest"];
  node["natural"="peak"]; node["place"];
);
out geom qt;"""
SHADE = 768  # dots across the hill shading
FRESH = 30   # days a saved OpenStreetMap download is used without asking again


@dataclass
class BaseMap:
    half: float                 # m: the map reaches this far each way
    shade: str = ""             # the hill shading of that square, north up: a PNG in base64
    interval: float = 10.0      # m between contour lines
    contours: list = field(default_factory=list)  # (height above sea level, line)
    areas: dict = field(default_factory=dict)     # kind -> shapes, each a list of rings
    lines: dict = field(default_factory=dict)     # kind -> lines
    labels: list = field(default_factory=list)    # (east, north, text, kind)
    credit: str = ""
    missing: list = field(default_factory=list)   # what could not be had, said on the map

    def to_json(self):
        return json.dumps(asdict(self), separators=(",", ":"))

    @classmethod
    def from_json(cls, text):
        return cls(**json.loads(text))


def thin(points, tolerance):
    """The line with the points that change it by less than tolerance left out (Douglas-Peucker),
    to whole metres."""
    points = np.asarray(points, float)
    keep = np.zeros(len(points), bool)
    keep[[0, -1]] = True
    spans = [(0, len(points) - 1)]
    while spans:
        first, last = spans.pop()
        if last - first < 2:
            continue
        a, b = points[first], points[last]
        along = b - a
        length = math.hypot(*along)
        middle = points[first + 1:last] - a
        if length < 1e-9:
            off = np.hypot(middle[:, 0], middle[:, 1])
        else:
            off = np.abs(middle[:, 0] * along[1] - middle[:, 1] * along[0]) / length
        i = int(np.argmax(off))
        if off[i] > tolerance:
            at = first + 1 + i
            keep[at] = True
            spans += [(first, at), (at, last)]
    out = np.round(points[keep]).astype(int)
    changed = np.r_[True, np.any(np.diff(out, axis=0) != 0, axis=1)]
    return out[changed].tolist()


def relief(terrain, say=None):
    """A map with the hill shading and contour lines of the heights (terrain.fetch_heights)."""
    pad = terrain.pad_height if math.isfinite(terrain.pad_height) else 0.0
    heights = np.asarray(terrain.heights, float) + pad  # row 0 north
    n = heights.shape[0]
    cell = 2 * terrain.half / (n - 1)
    east_slope = np.gradient(heights, cell, axis=1)
    north_slope = -np.gradient(heights, cell, axis=0)
    light = np.array([-0.55, 0.55, 0.63])
    normal = np.dstack([-2.5 * east_slope, -2.5 * north_slope, np.ones_like(heights)])
    normal /= np.linalg.norm(normal, axis=2, keepdims=True)
    lit = np.clip(normal @ (light / np.linalg.norm(light)), 0, 1)
    low, high = np.percentile(heights, [2, 98])
    share = np.clip((heights - low) / max(high - low, 60.0), 0, 1)[..., None]
    colour = (1 - share) * np.array([222, 232, 204]) + share * np.array([228, 214, 186])
    colour = np.clip(colour * (0.62 + 0.55 * lit[..., None]), 0, 255)
    colour[heights <= 0.3] = (188, 212, 232)  # the sea and the shore it washes
    picture = Image.fromarray(colour.astype(np.uint8)).resize((SHADE, SHADE),
                                                               Image.Resampling.BILINEAR)
    packed = io.BytesIO()
    picture.save(packed, "PNG", optimize=True)

    spread = high - low
    interval = 5.0 if spread < 60 else 10.0 if spread < 400 else 25.0
    x = np.linspace(-terrain.half, terrain.half, n)
    generator = contourpy.contour_generator(x, x, heights[::-1])
    contours = []
    for level in np.arange(max(math.ceil(low / interval) - 1, 1) * interval,
                           float(heights.max()), interval):
        for line in generator.lines(float(level)):
            if len(line) > 3:
                contours.append((float(level), thin(line, 4.0)))
    return BaseMap(float(terrain.half), base64.b64encode(packed.getvalue()).decode("ascii"),
                   interval, contours, credit=ELEVATION_CREDIT)


def _post(url, query):
    """The bytes a server gives for a query, tried three times."""
    request = urllib.request.Request(url, data=urllib.parse.urlencode({"data": query}).encode(),
                                     headers={"User-Agent": AGENT})
    for attempt in (1, 2, 3):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return response.read()
        except (OSError, http.client.HTTPException) as exc:
            if attempt == 3:
                raise ValueError(f"{url.split('/')[2]} could not be reached: {exc}") from exc
            time.sleep(4 * attempt)  # it is often only busy


def _kind(tags):
    """(kind, whether it is an area) of an OpenStreetMap way or relation, or None."""
    if "building" in tags:
        return "building", True
    natural, landuse = tags.get("natural"), tags.get("landuse")
    if natural == "water" or landuse == "reservoir":
        return "water", True
    if natural == "wood" or landuse == "forest":
        return "wood", True
    if natural in ("scrub", "heath"):
        return "scrub", True
    if natural == "wetland":
        return "wetland", True
    if natural in ("bare_rock", "scree", "sand", "beach") or landuse == "quarry":
        return "bare", True
    if landuse in ("residential", "farmyard"):
        return "built", True
    if natural == "coastline":
        return "coast", False
    if natural == "cliff":
        return "cliff", False
    if "waterway" in tags:
        return ("river" if tags["waterway"] in ("river", "canal") else "stream"), False
    if tags.get("barrier") in ("wall", "fence", "hedge"):
        return tags["barrier"], False
    if "highway" in tags:
        way = tags["highway"]
        if way == "track":
            return "track", False
        if way in ("footway", "path", "bridleway", "cycleway", "steps", "pedestrian"):
            return "path", False
        if way.split("_")[0] in ("motorway", "trunk", "primary", "secondary", "tertiary"):
            return "major", False
        return "road", False
    if tags.get("railway") == "rail":
        return "rail", False
    if tags.get("power") == "line":
        return "power", False
    return None


def _rings(parts):
    """Closed rings joined from the ways that make up the edge of an area."""
    parts = [list(p) for p in parts if len(p) > 1]
    rings = []
    while parts:
        ring = parts.pop(0)
        while ring[0] != ring[-1]:
            for i, part in enumerate(parts):
                if part[0] == ring[-1]:
                    ring += parts.pop(i)[1:]
                    break
                if part[-1] == ring[-1]:
                    ring += parts.pop(i)[::-1][1:]
                    break
            else:
                break  # the rest of it is off the map: close it as it is
        if len(ring) > 2:
            rings.append(ring)
    return rings


def _pieces(line, reach):
    """The stretches of a line that come within reach of the pad."""
    near = np.all(np.abs(line) <= reach, axis=1)
    near = near | np.r_[near[1:], False] | np.r_[False, near[:-1]]
    edges = np.flatnonzero(np.diff(np.r_[False, near, False].astype(int)))
    return [line[a:b] for a, b in zip(edges[::2], edges[1::2]) if b - a > 1]


def add_features(base, site, data):
    """Put what an Overpass reply holds onto a map round site."""
    def metres(geometry):
        values = np.array([(p["lat"], p["lon"]) for p in geometry if p], float)
        return np.column_stack(east_north(site, values[:, 0], values[:, 1]))

    for element in data.get("elements", []):
        tags = element.get("tags", {})
        if element["type"] == "node":
            name = tags.get("name", "")
            if tags.get("natural") == "peak":
                height = tags.get("ele", "").split(".")[0]
                name = f"{name} {height} m".strip() if height.isdigit() else name
                kind = "peak"
            else:
                kind = "place"
            east, north = east_north(site, element["lat"], element["lon"])
            if name and abs(east) <= base.half and abs(north) <= base.half:
                base.labels.append((int(round(float(east))), int(round(float(north))), name, kind))
            continue
        found = _kind(tags)
        if found is None:
            continue
        kind, area = found
        if element["type"] == "relation":
            members = [m.get("geometry") for m in element.get("members", []) if m.get("geometry")]
            ways = [[(p["lat"], p["lon"]) for p in g if p] for g in members]
            rings = [thin(np.column_stack(east_north(site, *np.array(r).T)), 3.0)
                     for r in _rings(ways)]
        else:
            geometry = element.get("geometry")
            if not geometry or len(geometry) < 2:
                continue
            line = metres(geometry)
            if not area:
                for piece in _pieces(line, 1.2 * base.half):
                    base.lines.setdefault(kind, []).append(thin(piece, 2.0))
                continue
            rings = [thin(line, 1.5)]
        rings = [r for r in rings if len(r) > 2]
        if rings and np.abs(np.concatenate(rings)).min(axis=0).max() <= 1.5 * base.half:
            base.areas.setdefault(kind, []).append(rings)
    return base


def _saved(cache, site, half):
    """The path of the smallest saved download that takes in a square, or None."""
    if not cache or not os.path.isdir(cache):
        return None
    found = []
    for name in os.listdir(cache):
        match = re.fullmatch(r"osm_(-?[\d.]+)_(-?[\d.]+)_(\d+)\.json\.gz", name)
        if (match and abs(float(match[1]) - site[0]) < 1e-4
                and abs(float(match[2]) - site[1]) < 1e-4 and int(match[3]) >= half - 1):
            found.append((int(match[3]), os.path.join(cache, name)))
    return min(found)[1] if found else None


def _reply(raw):
    data = json.loads(raw)
    remark = data.get("remark", "")
    if "error" in remark:
        raise ValueError(remark)
    return data


def _read_kept(path):
    """What a kept download holds, or None if it is damaged (cut short when the window was
    closed or the disk was full, say), in which case it is deleted so that a fresh one is had."""
    try:
        with gzip.open(path) as handle:
            return _reply(handle.read())
    except (OSError, EOFError, zlib.error, ValueError, KeyError, TypeError):
        try:
            os.remove(path)
        except OSError:
            pass
        return None


def fetch_features(base, site, post=_post, cache=None):
    """Put what OpenStreetMap has within a map's square onto it: from a download kept in the
    folder cache if there is a recent one, otherwise downloaded (and kept). An older one will
    do if the server cannot be reached. Raises ValueError if it cannot be had."""
    south, west = latlon(site, -base.half, -base.half)
    north, east = latlon(site, base.half, base.half)
    box = ",".join(f"{float(v):.6f}" for v in (south, west, north, east))
    kept = _saved(cache, site, base.half)
    try:
        data = None
        if kept and time.time() - os.path.getmtime(kept) < FRESH * 86400:
            data = _read_kept(kept)
        if data is None:
            try:
                raw = post(OVERPASS, QUERY.format(box=box))
                data = _reply(raw)
            except ValueError:
                data = _read_kept(kept) if kept and os.path.exists(kept) else None
                if data is None:
                    raise
            else:
                if cache:
                    name = f"osm_{site[0]:.5f}_{site[1]:.5f}_{base.half:.0f}.json.gz"
                    target = os.path.join(cache, name)
                    partial = f"{target}.{os.getpid()}.part"
                    try:  # whole or not at all: a half-written file would be read next time
                        os.makedirs(cache, exist_ok=True)
                        with gzip.open(partial, "wb") as handle:
                            handle.write(raw)
                        os.replace(partial, target)
                    except OSError:
                        pass  # only the next time is the poorer for it
                    finally:
                        if os.path.exists(partial):
                            try:
                                os.remove(partial)
                            except OSError:
                                pass
        add_features(base, site, data)
    except (KeyError, TypeError, OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"the map data could not be read: {exc}") from exc
    base.credit = f"{OSM_CREDIT}. {base.credit}" if base.credit else OSM_CREDIT
    return base


def build(site, half, terrain=None, post=_post, say=None, cache=None):
    """The base map round a site reaching half metres each way, from the terrain heights (if
    they were had) and OpenStreetMap. What cannot be had is left off and noted."""
    say = say or (lambda text: None)
    if terrain is not None:
        say("Map: drawing the hills and contour lines")
        base = relief(terrain)
    else:
        base = BaseMap(float(half), missing=["heights"])
    if site:
        try:
            say("Map: getting OpenStreetMap round the pad")
            fetch_features(base, site, post, cache)
        except ValueError as exc:
            say(f"Map: {exc}")
            base.missing.append("OpenStreetMap")
    return base
