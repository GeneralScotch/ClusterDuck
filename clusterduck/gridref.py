"""Ordnance Survey and Irish Grid references, worked out offline.

Latitude and longitude as a phone or a GPS gives them (WGS84) are moved to the datum of the grid
with one seven-parameter (Helmert) shift and projected with the Transverse Mercator formulae of
the OS guide to coordinate systems. The OS puts the error of that shift at about 3 m in Great
Britain, which is plenty for a search; the exact OSTN15 transformation is not used. The Irish
Grid (TM65, EPSG 29902), for the sites in Northern Ireland, is done the same way with the EPSG
shift, and has no published test points to be checked against.

Everything takes numbers or numpy arrays.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np

WGS84 = (6378137.0, 6356752.314245)  # semi-major and semi-minor axes, m
LETTERS = "ABCDEFGHJKLMNOPQRSTUVWXYZ"  # the grids leave I out


@dataclass(frozen=True)
class Grid:
    name: str
    label: str            # what a reference in it is called
    ellipsoid: tuple      # (a, b), m
    shift: tuple          # from WGS84: tx, ty, tz (m), rx, ry, rz (arcseconds), scale (ppm)
    scale: float          # on the central meridian
    lat0: float           # true origin, degrees
    lon0: float
    easting0: float       # the true origin's grid coordinates, m
    northing0: float


OSGB = Grid("OSGB", "OS grid", (6377563.396, 6356256.909),
            (-446.448, 125.157, -542.060, -0.1502, -0.2470, -0.8421, 20.4894),
            0.9996012717, 49.0, -2.0, 400000.0, -100000.0)
IRISH = Grid("Irish", "Irish grid", (6377340.189, 6356034.447),
             (-482.5, 130.6, -564.6, 1.042, 0.214, 0.631, -8.15),
             1.000035, 53.5, -8.0, 200000.0, 250000.0)
GRIDS = {grid.name: grid for grid in (OSGB, IRISH)}

# the island of Ireland and its waters, as (longitude, latitude): a line drawn down the North
# Channel and the Irish Sea
_IRELAND = ((-11.0, 51.2), (-5.9, 51.2), (-5.5, 52.5), (-5.2, 54.3), (-5.3, 54.7), (-5.9, 55.15),
            (-6.1, 55.28), (-6.6, 55.45), (-11.0, 55.55))


def _inside(lon, lat, polygon):
    inside = False
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) / (y2 - y1) * (x2 - x1):
            inside = not inside
    return inside


def system_for(latitude, longitude):
    """The grid used at a place, or None outside Great Britain and Ireland."""
    if _inside(float(longitude), float(latitude), _IRELAND):
        return IRISH
    if 49.8 <= latitude <= 61.1 and -8.8 <= longitude <= 1.9:
        return OSGB
    return None


# --- datum shift -------------------------------------------------------------

def _to_xyz(lat, lon, height, ellipsoid):
    a, b = ellipsoid
    e2 = 1 - (b / a) ** 2
    nu = a / np.sqrt(1 - e2 * np.sin(lat) ** 2)
    return ((nu + height) * np.cos(lat) * np.cos(lon), (nu + height) * np.cos(lat) * np.sin(lon),
            ((1 - e2) * nu + height) * np.sin(lat))


def _from_xyz(x, y, z, ellipsoid):
    a, b = ellipsoid
    e2 = 1 - (b / a) ** 2
    p = np.hypot(x, y)
    lat = np.arctan2(z, p * (1 - e2))
    for _ in range(8):
        nu = a / np.sqrt(1 - e2 * np.sin(lat) ** 2)
        lat = np.arctan2(z + e2 * nu * np.sin(lat), p)
    nu = a / np.sqrt(1 - e2 * np.sin(lat) ** 2)
    return lat, np.arctan2(y, x), p / np.cos(lat) - nu


def helmert(x, y, z, shift):
    """Cartesian coordinates moved by a seven-parameter shift (position vector convention)."""
    tx, ty, tz, rx, ry, rz, ppm = shift
    rx, ry, rz = (math.radians(r / 3600) for r in (rx, ry, rz))
    s = 1 + ppm * 1e-6
    return (tx + s * x - rz * y + ry * z, ty + rz * x + s * y - rx * z,
            tz - ry * x + rx * y + s * z)


# --- Transverse Mercator ------------------------------------------------------

def _meridian(lat, grid):
    """The distance along the central meridian from the true origin to a latitude, m."""
    a, b = grid.ellipsoid
    n = (a - b) / (a + b)
    lat0 = math.radians(grid.lat0)
    less, more = lat - lat0, lat + lat0
    return b * grid.scale * (
        (1 + n + 1.25 * n**2 + 1.25 * n**3) * less
        - (3 * n + 3 * n**2 + 21 / 8 * n**3) * np.sin(less) * np.cos(more)
        + (15 / 8 * n**2 + 15 / 8 * n**3) * np.sin(2 * less) * np.cos(2 * more)
        - 35 / 24 * n**3 * np.sin(3 * less) * np.cos(3 * more))


def _radii(lat, grid):
    a, b = grid.ellipsoid
    e2 = 1 - (b / a) ** 2
    root = 1 - e2 * np.sin(lat) ** 2
    nu = a * grid.scale / np.sqrt(root)
    rho = a * grid.scale * (1 - e2) / root**1.5
    return nu, rho, nu / rho - 1


def project(lat, lon, grid):
    """Easting and northing of a latitude and longitude (degrees) on the grid's own datum."""
    lat, lon = np.radians(lat), np.radians(lon)
    nu, rho, eta2 = _radii(lat, grid)
    sin, cos, tan2 = np.sin(lat), np.cos(lat), np.tan(lat) ** 2
    d = lon - math.radians(grid.lon0)
    north = (_meridian(lat, grid) + grid.northing0 + nu / 2 * sin * cos * d**2
             + nu / 24 * sin * cos**3 * (5 - tan2 + 9 * eta2) * d**4
             + nu / 720 * sin * cos**5 * (61 - 58 * tan2 + tan2**2) * d**6)
    east = (grid.easting0 + nu * cos * d + nu / 6 * cos**3 * (nu / rho - tan2) * d**3
            + nu / 120 * cos**5 * (5 - 18 * tan2 + tan2**2 + 14 * eta2 - 58 * tan2 * eta2) * d**5)
    return east, north


def unproject(east, north, grid):
    """Latitude and longitude (degrees, on the grid's datum) of an easting and northing."""
    east, north = np.asarray(east, float), np.asarray(north, float)
    a = grid.ellipsoid[0]
    lat = (north - grid.northing0) / (a * grid.scale) + math.radians(grid.lat0)
    for _ in range(10):
        lat = lat + (north - grid.northing0 - _meridian(lat, grid)) / (a * grid.scale)
    nu, rho, eta2 = _radii(lat, grid)
    tan, sec = np.tan(lat), 1 / np.cos(lat)
    d = east - grid.easting0
    seven = tan / (2 * rho * nu)
    eight = tan / (24 * rho * nu**3) * (5 + 3 * tan**2 + eta2 - 9 * tan**2 * eta2)
    nine = tan / (720 * rho * nu**5) * (61 + 90 * tan**2 + 45 * tan**4)
    ten = sec / nu
    eleven = sec / (6 * nu**3) * (nu / rho + 2 * tan**2)
    twelve = sec / (120 * nu**5) * (5 + 28 * tan**2 + 24 * tan**4)
    thirteen = sec / (5040 * nu**7) * (61 + 662 * tan**2 + 1320 * tan**4 + 720 * tan**6)
    lat = lat - seven * d**2 + eight * d**4 - nine * d**6
    lon = math.radians(grid.lon0) + ten * d - eleven * d**3 + twelve * d**5 - thirteen * d**7
    return np.degrees(lat), np.degrees(lon)


def to_grid(latitude, longitude, grid, height=0.0):
    """Easting and northing in a grid of a WGS84 latitude and longitude (degrees)."""
    x, y, z = _to_xyz(np.radians(latitude), np.radians(longitude), height, WGS84)
    lat, lon, _ = _from_xyz(*helmert(x, y, z, grid.shift), grid.ellipsoid)
    return project(np.degrees(lat), np.degrees(lon), grid)


def from_grid(east, north, grid):
    """WGS84 latitude and longitude (degrees) of a grid easting and northing."""
    lat, lon = unproject(east, north, grid)
    x, y, z = _to_xyz(np.radians(lat), np.radians(lon), 0.0, grid.ellipsoid)
    back = tuple(-value for value in grid.shift)
    lat, lon, _ = _from_xyz(*helmert(x, y, z, back), WGS84)
    return np.degrees(lat), np.degrees(lon)


# --- references --------------------------------------------------------------

def reference(east, north, grid, figures=8):
    """The grid reference of the square an easting and northing are in, with that many figures:
    6 for a 100 m square, 8 for 10 m, 10 for 1 m. "" off the grid."""
    half = figures // 2
    east, north = float(east), float(north)
    e100, n100 = math.floor(east / 1e5), math.floor(north / 1e5)
    if grid is OSGB:
        if not (0 <= e100 <= 6 and 0 <= n100 <= 12):
            return ""
        first = (19 - n100) - (19 - n100) % 5 + (e100 + 10) // 5
        second = (19 - n100) * 5 % 25 + e100 % 5
        letters = LETTERS[first] + LETTERS[second]
    else:
        if not (0 <= e100 <= 4 and 0 <= n100 <= 4):
            return ""
        letters = LETTERS[(4 - n100) * 5 + e100]
    step = 10 ** (5 - half)
    e = int((east - e100 * 1e5) // step)
    n = int((north - n100 * 1e5) // step)
    return f"{letters} {e:0{half}d} {n:0{half}d}"


def grid_ref(latitude, longitude, figures=8):
    """The OS or Irish grid reference of a WGS84 position, or "" where neither grid is used."""
    grid = system_for(latitude, longitude)
    if grid is None:
        return ""
    east, north = to_grid(latitude, longitude, grid)
    return reference(east, north, grid, figures)


def parse(text):
    """(latitude, longitude) of what someone typed: "55.7266, -4.8116", or an OS or Irish grid
    reference such as "NS 2345 5432" or "J 339 740" (the middle of the square it names).
    Raises ValueError if it is neither."""
    text = text.strip()
    match = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)\s*[, ]\s*([+-]?\d+(?:\.\d+)?)\s*", text)
    if match:
        latitude, longitude = float(match[1]), float(match[2])
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("the latitude must be within 90 and the longitude within 180")
        return latitude, longitude
    compact = re.sub(r"\s+", "", text).upper()
    match = re.fullmatch(r"([A-HJ-Z]{1,2})(\d{2,10})", compact)
    if not match or len(match[2]) % 2:
        raise ValueError(f"'{text}' is not a latitude and longitude or a grid reference")
    letters, digits = match[1], match[2]
    half = len(digits) // 2
    step = 10 ** (5 - half)
    e, n = int(digits[:half]) * step + step / 2, int(digits[half:]) * step + step / 2
    if len(letters) == 2:
        grid = OSGB
        first, second = LETTERS.index(letters[0]), LETTERS.index(letters[1])
        e100 = (first - 2) % 5 * 5 + second % 5
        n100 = (19 - first // 5 * 5) - second // 5
        if not (0 <= e100 <= 6 and 0 <= n100 <= 12):
            raise ValueError(f"'{letters}' is not a square of the National Grid")
    else:
        grid = IRISH
        index = LETTERS.index(letters)
        e100, n100 = index % 5, 4 - index // 5
    latitude, longitude = from_grid(e100 * 1e5 + e, n100 * 1e5 + n, grid)
    return float(latitude), float(longitude)
