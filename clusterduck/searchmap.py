"""Where each part of a rocket most likely is, from where the runs of a search put it down.

Each landing is spread into a small round hill whose width follows how close its neighbours are,
so that a tight group stays tight and two separate groups stay apart. The 50, 80 and 95 %
areas are the smallest areas holding that much of the hills; the search order ranks the squares
of the national grid by how much each holds. Distances are in metres east and north of the pad.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import contourpy
import numpy as np

from . import gridref
from .siteimage import EARTH_RADIUS

LEVELS = (0.5, 0.8, 0.95)
SMOOTH = 0.6          # of the distance to the neighbours, the width of a landing's hill
LEAST = 8.0           # m: no narrower than this, for what no model of a flight catches
CELLS = 360           # at most, along the longer side of the map's grid
COMPASS = ("north", "north-east", "east", "south-east", "south", "south-west", "west",
           "north-west")


def latlon(site, east, north):
    """Latitude and longitude (degrees) of points east and north of the pad at site, taking the
    ground as flat, which is well under a metre out within a few kilometres."""
    latitude = site[0] + np.degrees(np.asarray(north, float) / EARTH_RADIUS)
    longitude = site[1] + np.degrees(np.asarray(east, float) / EARTH_RADIUS
                                     / math.cos(math.radians(site[0])))
    return latitude, longitude


def east_north(site, latitude, longitude):
    """And back: metres east and north of the pad."""
    east = np.radians(np.asarray(longitude, float) - site[1]) * math.cos(math.radians(site[0]))
    north = np.radians(np.asarray(latitude, float) - site[0])
    return east * EARTH_RADIUS, north * EARTH_RADIUS


def bearing(east, north):
    """Compass bearing from the pad, degrees from true north."""
    return float(np.degrees(np.arctan2(east, north)) % 360)


def compass(degrees):
    return COMPASS[int((degrees + 22.5) // 45) % 8]


def quantile(values, weights, q):
    """The weighted quantile q (0 to 1) of the values that are numbers."""
    ok = np.isfinite(values) & (weights > 0)
    if not ok.any():
        return np.nan
    order = np.argsort(values[ok])
    v, w = values[ok][order], weights[ok][order]
    middle = (np.cumsum(w) - 0.5 * w) / w.sum()
    return float(np.interp(q, middle, v))


def _widths(points, weight):
    """How wide to make each landing's hill: by the distance within which the weight of it and
    its neighbours comes to what about the square root of the runs would hold."""
    count = 1.0 / np.sum(weight**2)  # the number of runs the weights are worth
    target = min(max(1.0 / math.sqrt(count), float(weight.max())), 1.0) - 1e-12
    out = np.empty(len(weight))
    for first in range(0, len(weight), 256):
        block = points[first:first + 256]
        away = np.hypot(block[:, None, 0] - points[None, :, 0],
                        block[:, None, 1] - points[None, :, 1])
        order = np.argsort(away, axis=1)
        reached = np.argmax(np.cumsum(weight[order], axis=1) >= target, axis=1)
        out[first:first + 256] = away[np.arange(len(block)), order[np.arange(len(block)), reached]]
    return np.maximum(SMOOTH * out, LEAST)


@dataclass
class Density:
    x: np.ndarray       # m east of the middle of each column
    y: np.ndarray       # m north of the middle of each row
    z: np.ndarray       # (rows, columns) share of the weight per m²

    @property
    def cell(self):
        return float(self.x[1] - self.x[0])

    def levels(self, shares=LEVELS):
        """The density at the edge of the smallest area holding each share."""
        values = np.sort(self.z, axis=None)[::-1]
        held = np.cumsum(values) * self.cell**2
        return [float(values[min(int(np.searchsorted(held, s * held[-1])), len(values) - 1)])
                for s in shares]

    def outlines(self, level):
        """The edges of the area at or above a density, as arrays of (east, north)."""
        lines = contourpy.contour_generator(self.x, self.y, self.z).lines(level)
        return [np.asarray(line, float) for line in lines if len(line) > 2]

    def mode(self):
        j, i = np.unravel_index(int(np.argmax(self.z)), self.z.shape)
        return float(self.x[i]), float(self.y[j])


def density(east, north, weight):
    """The landings spread into hills on a grid that takes them all in."""
    weight = np.asarray(weight, float) / np.sum(weight)
    points = np.column_stack([east, north]).astype(float)
    width = _widths(points, weight)
    low = (points - 3 * width[:, None]).min(axis=0)
    high = (points + 3 * width[:, None]).max(axis=0)
    cell = max(float((high - low).max()) / CELLS, 1.0)
    x = np.arange(low[0], high[0] + cell, cell)
    y = np.arange(low[1], high[1] + cell, cell)
    z = np.zeros((len(y), len(x)))
    for (px, py), s, w in zip(points, width, weight):
        i0, i1 = np.searchsorted(x, (px - 4 * s, px + 4 * s))
        j0, j1 = np.searchsorted(y, (py - 4 * s, py + 4 * s))
        across = np.exp(-0.5 * ((x[i0:i1] - px) / s) ** 2)
        up = np.exp(-0.5 * ((y[j0:j1] - py) / s) ** 2)
        total = across.sum() * up.sum()
        if total > 0:
            z[j0:j1, i0:i1] += w / total / cell**2 * np.outer(up, across)
        else:  # narrower than the grid
            z[min(max(j0, 0), len(y) - 1), min(max(i0, 0), len(x) - 1)] += w / cell**2
    return Density(x, y, z)


@dataclass
class Square:
    reference: str   # grid reference, or latitude and longitude where there is no grid
    share: float     # of the probability that falls in it
    east: float      # its middle, m from the pad
    north: float
    corners: np.ndarray  # (4, 2) m from the pad


def search_order(spread, site, size=None, limit=25):
    """The squares of the national grid (a grid of metres from the pad where there is none),
    the likeliest first, and their side in m."""
    if size is None:
        wide = np.count_nonzero(spread.z >= spread.levels((0.8,))[0]) * spread.cell**2
        size = 100.0 if wide >= 4e4 else 50.0
    east, north = np.meshgrid(spread.x, spread.y)
    mass = (spread.z * spread.cell**2).ravel()
    east, north = east.ravel(), north.ravel()
    keep = mass > mass.max() * 1e-6
    east, north, mass = east[keep], north[keep], mass[keep]
    grid = gridref.system_for(*site) if site else None
    if grid is None:
        first, second = east, north
    else:
        first, second = gridref.to_grid(*latlon(site, east, north), grid)
    keys = np.column_stack([np.floor(first / size), np.floor(second / size)]).astype(np.int64)
    squares, which = np.unique(keys, axis=0, return_inverse=True)
    share = np.bincount(which.ravel(), weights=mass, minlength=len(squares))
    order = np.argsort(-share)[:limit]
    out = []
    for i in order:
        e0, n0 = squares[i] * size
        corners = np.array([(e0, n0), (e0 + size, n0), (e0 + size, n0 + size), (e0, n0 + size)],
                           float)
        if grid is not None:
            corners = np.column_stack(east_north(site, *gridref.from_grid(corners[:, 0],
                                                                         corners[:, 1], grid)))
        middle = corners.mean(axis=0)
        if grid is not None:  # a 100 m square has its own name; a 50 m one is given by its corner
            where = gridref.reference(e0 + 0.5, n0 + 0.5, grid, 6 if size == 100 else 8)
        elif site:
            where = "{:.5f}, {:.5f}".format(*latlon(site, *middle))
        else:
            where = f"{middle[0]:+.0f} m east, {middle[1]:+.0f} m north"
        out.append(Square(where, float(share[i]), float(middle[0]), float(middle[1]), corners))
    return out, size


@dataclass
class Spot:
    """One body's search map."""
    body: int
    name: str
    share: float          # of the runs (by weight) in which it comes down as a body of its own
    count: int            # runs that put it down
    effective: float      # the number of runs the weights are worth
    east: np.ndarray      # where each of those runs put it
    north: np.ndarray
    weight: np.ndarray    # adding up to 1
    mode: tuple           # (east, north) of the most likely place
    time: float           # s after launch it is down, the middle of the runs
    rate: float           # m/s it comes down at
    outlines: dict        # share -> list of (east, north) lines
    areas: dict           # share -> m²
    squares: list         # search_order()
    square: float         # their side, m

    @property
    def distance(self):
        return float(np.hypot(*self.mode))

    @property
    def bearing(self):
        return bearing(*self.mode)


def spot(record, body, site=None, weights=None):
    """The search map of one body of a record, or None if no run puts it down on its own.
    weights, one for each run, say how well each run matches what was seen."""
    ok, east, north = record.landed(body)
    weights = np.ones(record.runs) if weights is None else np.asarray(weights, float)
    use = ok & (weights > 0)
    if not use.any():
        return None
    everyone = np.ones(record.runs, bool)
    everyone[0] = False  # the run with nothing scattered is not one of the chances
    w = weights[use] / weights[use].sum()
    e, n = east[use].astype(float), north[use].astype(float)
    spread = density(e, n, w)
    levels = spread.levels()
    outlines = {s: spread.outlines(level) for s, level in zip(LEVELS, levels)}
    areas = {s: float(np.count_nonzero(spread.z >= level) * spread.cell**2)
             for s, level in zip(LEVELS, levels)}
    squares, size = search_order(spread, site)
    land = record["land"][use, body]
    return Spot(body, record.bodies[body], float(weights[use].sum() / weights[everyone].sum()),
                int(use.sum()), float(1.0 / np.sum(w**2)), e, n, w, spread.mode(),
                quantile(land[:, 2].astype(float), w, 0.5),
                quantile(land[:, 3].astype(float), w, 0.5), outlines, areas, squares, size)


def spots(record, site=None, weights=None):
    """The search maps of every body that comes down."""
    out = [spot(record, body, site, weights) for body in range(len(record.bodies))]
    return [s for s in out if s is not None]


def sample_points(spot_, most=300):
    """Up to most of the places the runs put a body, (east, north), each as likely to be among
    them as its weight."""
    if len(spot_.weight) <= most and np.ptp(spot_.weight) < 1e-12:
        chosen = np.arange(len(spot_.weight))
    else:
        marks = (np.arange(most) + 0.5) / most
        chosen = np.minimum(np.searchsorted(np.cumsum(spot_.weight), marks),
                            len(spot_.weight) - 1)
    return np.column_stack([spot_.east[chosen], spot_.north[chosen]])


def inside(spot_, east, north, share=0.8):
    """Whether a point is inside one of a spot's areas (an odd number of its edges round it)."""
    crossings = 0
    for line in spot_.outlines[share]:
        x, y = line[:, 0], line[:, 1]
        x2, y2 = np.roll(x, -1), np.roll(y, -1)
        cross = (y > north) != (y2 > north)
        at = x + (north - y) / np.where(y2 == y, 1.0, y2 - y) * (x2 - x)
        crossings += int(np.sum(cross & (east < at)))
    return crossings % 2 == 1
