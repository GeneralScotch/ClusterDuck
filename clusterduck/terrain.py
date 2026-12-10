"""The landscape round the launch site, for the animation: heights from the Terrain Tiles on
Amazon's public data and aerial pictures from Esri World Imagery, or the club picture kept with
ClusterDuck where that covers the flight. Where the club picture was taken from an older release
in Esri's Wayback archive (today's had cloud over the field), the rest comes from that release
too. Fetched when an animation is made and saved beside the report.

The animation flies its run again down onto this landscape, so it lands at the ground's real
height. A recovery search (ohduck.py) does the same, with the heights from fetch_heights().
"""

from __future__ import annotations

import http.client
import io
import math
import os
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
from PIL import Image

from . import siteimage
from .weatherdata import OPENROCKET_DEFAULT_SITE, PADS

FILE = "terrain.npz"
FORMAT = 1
ELEVATION = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
IMAGERY = ("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/"
           "{z}/{y}/{x}")
IMAGERY_CREDIT = "Imagery: Esri, Maxar, Earthstar Geographics, and the GIS User Community"
WAYBACK = ("https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/WMTS/1.0.0/"
           "default028mm/MapServer/tile/{release}/{{z}}/{{y}}/{{x}}")
ELEVATION_CREDIT = "Elevation: Terrain Tiles (SRTM, EU-DEM, Environment Agency and others)"
TILE = 256
EQUATOR = 2 * math.pi * 6378137.0  # m, Web Mercator
CELLS = 256          # cells along each side of the height grid
SMALLEST, LARGEST = 1500.0, 6000.0  # half the side of the square covered, m
WIDE_CELLS = 128     # and of the coarser grid of the country around it
WIDE = 12000.0       # which reaches about this far, or four times the square if that is more
NEAR = 250.0         # about half the side of the sharper square round the pad, m
DETAIL = {"low": (4, 1024), "medium": (2, 2048), "high": (1, 4096)}  # cells a step, picture size
SUN = np.array([0.35, -0.5, 0.8]) / np.linalg.norm([0.35, -0.5, 0.8])


@dataclass
class Terrain:
    half: float                   # m: the square reaches this far east, west, north and south
    heights: np.ndarray           # (CELLS + 1)² m above the pad; row 0 north, column 0 west
    picture: np.ndarray | None    # (n, n, 3) uint8 over the same square, north up
    near_half: float = 0.0        # a sharper picture of the middle, if any
    near: np.ndarray | None = None
    credit: str = ""
    wide_half: float = 0.0        # the country around, coarser, if it could be had
    wide: np.ndarray | None = None          # (WIDE_CELLS + 1)² m above the pad
    wide_picture: np.ndarray | None = None
    pad_height: float = float("nan")  # m above sea level, from fetch_heights(); not saved

    def height(self, east, north):
        """Height of the ground above the pad, m; beyond what there is, that of its edge."""
        east, north = np.asarray(east, float), np.asarray(north, float)
        value = _sample(self.heights, self.half, east, north)
        if self.wide is None:
            return value
        outside = (np.abs(east) > self.half) | (np.abs(north) > self.half)
        return np.where(outside, _sample(self.wide, self.wide_half, east, north), value)

    def save(self, path, token):
        """Write it beside the report whose token this is."""
        stored = {"format": FORMAT, "token": token, "half": self.half, "heights": self.heights,
                  "near_half": self.near_half, "credit": self.credit,
                  "wide_half": self.wide_half}
        if self.wide is not None:
            stored["wide"] = self.wide
        for name, pixels in (("picture", self.picture), ("near", self.near),
                             ("wide_picture", self.wide_picture)):
            if pixels is not None:
                packed = io.BytesIO()
                Image.fromarray(pixels).save(packed, "JPEG", quality=88)
                stored[name] = np.frombuffer(packed.getvalue(), np.uint8)
        part = path + ".part"  # so that a cancelled run leaves no half-written file
        with open(part, "wb") as handle:
            np.savez_compressed(handle, **stored)
        os.replace(part, path)

    @classmethod
    def load(cls, path, token):
        """Read the landscape of the report holding token. Raises ValueError if it cannot."""
        try:
            with np.load(path, allow_pickle=False) as stored:
                if int(stored["format"]) != FORMAT or str(stored["token"]) != token:
                    raise ValueError("it belongs to another report or version")
                pictures = [np.asarray(Image.open(io.BytesIO(stored[name].tobytes()))
                                       .convert("RGB")) if name in stored.files else None
                            for name in ("picture", "near", "wide_picture")]
                return cls(float(stored["half"]), stored["heights"], pictures[0],
                           float(stored["near_half"]), pictures[1], str(stored["credit"]),
                           float(stored["wide_half"]),
                           stored["wide"] if "wide" in stored.files else None, pictures[2])
        except (OSError, ValueError, KeyError, TypeError, EOFError, zipfile.BadZipFile) as exc:
            raise ValueError(f"the map could not be read: {exc}") from exc


def placeholder_site(site):
    """Whether a site is OpenRocket's default launch site, which a design holds when none was
    ever set: a point in Florida, not a real choice."""
    try:
        return (abs(float(site[0]) - OPENROCKET_DEFAULT_SITE[0]) < 0.01
                and abs(float(site[1]) - OPENROCKET_DEFAULT_SITE[1]) < 0.01)
    except (TypeError, ValueError, IndexError):
        return False


def no_map_reason(site):
    """Why the 3D view shows flat ground for a site, in a sentence."""
    if placeholder_site(site):
        return ("No map: the launch site is OpenRocket's default in Florida, which the design "
                "holds when no site was set. Choose a launch site to see the ground.")
    return "No map: the study has no launch site, so the ground is flat."


def real_site(site):
    """(latitude, longitude) to centre a map on, or None: no site, or the one a design holds
    when none was ever set. A club's point is moved to its pad."""
    if site is None or None in site:
        return None
    latitude, longitude = float(site[0]), float(site[1])
    for default in (OPENROCKET_DEFAULT_SITE, (0.0, 0.0)):
        if abs(latitude - default[0]) < 0.01 and abs(longitude - default[1]) < 0.01:
            return None
    if not abs(latitude) < 84:  # the map services stop short of the poles
        return None
    key = siteimage.pad_key((latitude, longitude))
    return PADS[key] if key in PADS else (latitude, longitude)


def needed_half(animation):
    """How far from the pad the map must reach to take in the flight."""
    points = np.vstack([animation.pos.reshape(-1, 3), animation.drop_pos.reshape(-1, 3)])
    points = points[np.isfinite(points).all(axis=1)]
    furthest = float(np.abs(points[:, :2]).max(initial=0.0))
    return float(np.clip(math.ceil((1.25 * furthest + 400) / 250) * 250, SMALLEST, LARGEST))


def _bilinear(values, column, row):
    x = np.clip(column, 0, values.shape[1] - 1.0001)
    y = np.clip(row, 0, values.shape[0] - 1.0001)
    i, j = np.asarray(x, int), np.asarray(y, int)
    fx, fy = x - i, y - j
    return ((values[j, i] * (1 - fx) + values[j, i + 1] * fx) * (1 - fy)
            + (values[j + 1, i] * (1 - fx) + values[j + 1, i + 1] * fx) * fy)


def _sample(heights, half, east, north):
    cells = heights.shape[0] - 1
    column = np.clip((east + half) / (2 * half), 0, 1) * cells
    row = np.clip((half - north) / (2 * half), 0, 1) * cells
    return _bilinear(heights, column, row)


def wide_half(half):
    """How far the country around a square reaching half is taken: about WIDE, and such that the
    square's edges fall on lines of the coarser grid."""
    lines = max(int(WIDE_CELLS / 2 * half // max(WIDE, 4 * half)), 1)  # from middle to edge
    return WIDE_CELLS / 2 * half / lines


def _download(url):
    for attempt in (1, 2, 3):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                return response.read()
        except (OSError, http.client.HTTPException) as exc:
            if attempt == 3:
                raise ValueError(f"{url.split('/')[2]} could not be reached: {exc}") from exc


def _pixels(centre, east, north, zoom):
    """Where points east and north of centre (m) fall on the map of the world at a zoom."""
    latitude = centre[0] + np.degrees(np.asarray(north, float) / siteimage.EARTH_RADIUS)
    longitude = centre[1] + np.degrees(np.asarray(east, float) / siteimage.EARTH_RADIUS
                                       / math.cos(math.radians(centre[0])))
    world = TILE * 2 ** zoom
    y = np.log(np.tan(math.pi / 4 + np.radians(latitude) / 2))
    return (longitude + 180) / 360 * world, (1 - y / math.pi) / 2 * world


def _zoom(metres, latitude, tiles):
    """The finest zoom at which about this many tiles side by side cover the distance."""
    around = EQUATOR * math.cos(math.radians(latitude))
    return int(np.clip(math.floor(math.log2(tiles * around / metres)), 1, 18))


def _mosaic(template, zoom, left, top, right, bottom, get):
    """The tiles covering a rectangle of the world's pixels, joined, and where it starts."""
    x0, x1 = int(left) // TILE, int(math.ceil(right)) // TILE
    y0, y1 = int(top) // TILE, int(math.ceil(bottom)) // TILE
    wanted = [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
    canvas = Image.new("RGB", ((x1 - x0 + 1) * TILE, (y1 - y0 + 1) * TILE))
    with ThreadPoolExecutor(8) as pool:
        found = pool.map(lambda at: get(template.format(z=zoom, x=at[0] % 2 ** zoom, y=at[1])),
                         wanted)
        for (x, y), data in zip(wanted, found):
            try:
                tile = Image.open(io.BytesIO(data)).convert("RGB")
            except OSError as exc:
                raise ValueError(f"a map tile could not be read: {exc}") from exc
            canvas.paste(tile, ((x - x0) * TILE, (y - y0) * TILE))
    return canvas, x0 * TILE, y0 * TILE


def _heights(centre, half, cells, tiles, get):
    """Heights above sea level on a grid of cells reaching half from centre."""
    zoom = min(_zoom(2 * half, centre[0], tiles), 13)  # finer than 13 adds nothing
    east, north = np.meshgrid(np.linspace(-half, half, cells + 1),
                              np.linspace(half, -half, cells + 1))
    x, y = _pixels(centre, east, north, zoom)
    x, y = x - 0.5, y - 0.5  # to the middles of the pixels
    canvas, left, top = _mosaic(ELEVATION, zoom, x.min(), y.min(), x.max() + 1, y.max() + 1, get)
    colours = np.asarray(canvas, np.float64)
    metres = colours[..., 0] * 256 + colours[..., 1] + colours[..., 2] / 256 - 32768
    return _bilinear(metres, x - left, y - top)


def _aerial(centre, half, size, tiles, get, imagery=IMAGERY):
    """The aerial picture of the square reaching half from centre, size dots across, from the
    tiles at the address imagery."""
    zoom = _zoom(2 * half, centre[0], tiles)
    x, y = _pixels(centre, (-half, half), (half, -half), zoom)
    canvas, left, top = _mosaic(imagery, zoom, x[0], y[0], x[1], y[1], get)
    area = (x[0] - left, y[0] - top, x[1] - left, y[1] - top)
    return np.asarray(canvas.resize((size, size), Image.Resampling.BILINEAR, box=area))


def _club_picture(centre, half):
    """The saved picture of a club pad, cut to the square, if it covers it."""
    saved = siteimage.load(centre)
    if saved is None:
        return None
    west, east, south, north = saved.extent
    if west > -half + 1 or east < half - 1 or south > -half + 1 or north < half - 1:
        return None
    pixels = np.asarray(saved.pixels)
    if pixels.dtype != np.uint8:
        pixels = np.round(255 * pixels).astype(np.uint8)
    height, width = pixels.shape[:2]
    area = (max((-half - west) / (east - west) * width, 0),
            max((north - half) / (north - south) * height, 0),
            min((half - west) / (east - west) * width, width),
            min((north + half) / (north - south) * height, height))
    cut = Image.fromarray(pixels[..., :3]).resize((2048, 2048), Image.Resampling.BILINEAR,
                                                  box=area)
    return np.asarray(cut), saved.credit


def fetch_heights(site, half, get=_download):
    """Only the heights round a site, reaching half metres each way, for flights that are to come
    down on the real ground. get(url) gives the bytes at an address. Raises ValueError if they
    cannot be had."""
    cells = CELLS * (2 if half > 4000 else 1)
    ground = _heights(site, half, cells, 8, get)
    pad = ground[cells // 2, cells // 2]
    return Terrain(half, np.asarray(ground - pad, np.float32), None, credit=ELEVATION_CREDIT,
                   pad_height=float(pad))


HEIGHTS_FILE = "terrain_heights.npz"


def cached_heights(site, half, folder, get=_download, say=None):
    """fetch_heights(), kept in folder so that flying the same site again does not download it
    again. A kept file for another site, reach or version is ignored and replaced. A folder that
    cannot be written to only means no cache."""
    say = say or (lambda text: None)
    path = os.path.join(folder, HEIGHTS_FILE) if folder else None
    key = f"{FORMAT}:{float(site[0]):.5f}:{float(site[1]):.5f}:{float(half):.0f}"
    if path and os.path.exists(path):
        try:
            with np.load(path, allow_pickle=False) as stored:
                if str(stored["key"]) == key:
                    return Terrain(float(stored["half"]), stored["heights"], None,
                                   credit=ELEVATION_CREDIT, pad_height=float(stored["pad"]))
        except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
            pass  # unreadable: downloaded again
    say("Downloading the terrain heights")
    land = fetch_heights(site, half, get)
    if path:
        part = path + ".part"
        try:
            os.makedirs(folder, exist_ok=True)
            with open(part, "wb") as handle:
                np.savez_compressed(handle, key=key, half=land.half, heights=land.heights,
                                    pad=land.pad_height)
            os.replace(part, path)
        except OSError:
            pass
    return land


def fetch(site, half, get=_download, say=None):
    """The landscape round a site, reaching half metres each way. get(url) gives the bytes at an
    address. Raises ValueError if a map cannot be had."""
    say = say or (lambda text: None)
    say("Map: downloading the heights")
    ground = _heights(site, half, CELLS, 6, get)
    pad = ground[CELLS // 2, CELLS // 2]
    land = Terrain(half, np.asarray(ground - pad, np.float32), None)
    imagery, imagery_credit = IMAGERY, IMAGERY_CREDIT
    archived = siteimage.wayback(site)
    if archived:  # the club picture is from an older, clearer release: match it
        imagery, imagery_credit = WAYBACK.format(release=archived[0]), archived[1]
    club = _club_picture(site, half)
    if club:
        say("Map: using the saved picture of the club's pad")
        land.picture, credit = club
    else:
        say("Map: downloading the aerial picture")
        land.picture, credit = _aerial(site, half, 4096, 12, get, imagery), imagery_credit
        # the middle square ends on lines of the coarsest height grid, so that the two join
        step = 4 * 2 * half / CELLS
        land.near_half = step * max(round(NEAR / step), 1)
        land.near = _aerial(site, land.near_half, 2048, 6, get, imagery)
    try:  # only to look better: the animation does without it
        say("Map: downloading the country around")
        reach = wide_half(half)
        around = _heights(site, reach, WIDE_CELLS, 4, get)
        land.wide_half, land.wide = reach, np.asarray(around - pad, np.float32)
        land.wide_picture = _aerial(site, reach, 2048, 12, get, imagery)
        if imagery_credit not in credit:
            credit = f"{credit}. {imagery_credit}"
    except ValueError as exc:
        say(f"Map: not all of the country around could be had ({exc})")
    land.credit = f"{credit}. {ELEVATION_CREDIT}"
    return land


def layers(terrain, quality="high", hills=True, picture=True):
    """The meshes of the landscape for the view, as Renderer.set_ground takes them: the country
    around, the square with the flight, and over the middle of it the sharper picture."""
    step, largest = DETAIL[quality]
    cells = terrain.heights.shape[0] - 1
    at = np.arange(0, cells + 1, step)
    z = (np.array(terrain.heights[np.ix_(at, at)], np.float32) if hills
         else np.zeros((len(at), len(at)), np.float32))
    east = -terrain.half + 2 * terrain.half * at / cells
    sharp = (picture and quality != "low" and terrain.near is not None
             and terrain.near_half < terrain.half)
    out = []
    if terrain.wide is not None:
        count = terrain.wide.shape[0] - 1
        across = np.linspace(-terrain.wide_half, terrain.wide_half, count + 1)
        far = np.array(terrain.wide, np.float32) if hills else np.zeros_like(terrain.wide)
        lines = int(round(terrain.half / (2 * terrain.wide_half / count)))
        first, last = count // 2 - lines, count // 2 + lines  # the square's edges
        # the square's edge takes the heights of the coarser sheet, so that the two join
        edge = across[first:last + 1]
        z[0] = np.interp(east, edge, far[first, first:last + 1])
        z[-1] = np.interp(east, edge, far[last, first:last + 1])
        z[:, 0] = np.interp(east, edge, far[first:last + 1, first])
        z[:, -1] = np.interp(east, edge, far[first:last + 1, last])
        keep = np.ones((count, count), bool)
        keep[first:last, first:last] = False
        out.append(_layer(across, -across, far, terrain.wide_half, keep,
                          _picture(terrain.wide_picture, largest) if picture else None,
                          ("wide", quality)))
    keep = None
    if sharp:  # leave a hole for the middle
        middle = np.abs(east) <= terrain.near_half + 1e-6
        inside = middle[:-1] & middle[1:]
        keep = ~(inside[:, None] & inside[None, :])
    out.append(_layer(east, -east, z, terrain.half, keep,
                      _picture(terrain.picture, largest) if picture else None, ("map", quality)))
    if sharp:
        across = np.linspace(-terrain.near_half, terrain.near_half, 97)
        column = (across + terrain.half) / (2 * terrain.half) * (len(at) - 1)
        row = (terrain.half + across) / (2 * terrain.half) * (len(at) - 1)
        # heights taken from the coarser sheet, so the edges meet exactly
        fine = _bilinear(z, column[None, :], row[:, None])
        out.append(_layer(across, -across, fine, terrain.near_half, None,
                          _picture(terrain.near, largest), ("near", quality)))
    return out


def _picture(pixels, largest):
    if pixels is None:
        return None
    image = Image.fromarray(pixels)
    if image.width > largest:
        image = image.resize((largest, largest), Image.Resampling.BOX)
    return image


def _layer(east, north, z, half, keep, picture, key):
    """One sheet: vertices, picture coordinates, shading, triangles, name and picture."""
    x, y = np.meshgrid(east, north)
    vertices = np.stack([x, y, z], -1).reshape(-1, 3).astype(np.float32)
    coordinates = np.stack([(x + half) / (2 * half), (half - y) / (2 * half)], -1)
    # slopes facing away from the sun are drawn darker
    down, right = np.gradient(z, -north, east)
    normals = np.stack([-right, down, np.ones_like(z)], -1)
    normals /= np.linalg.norm(normals, axis=-1, keepdims=True)
    lit = normals @ SUN
    if picture is not None:  # the picture has shadows of its own: only a little more
        colours = np.clip(0.68 + 0.4 * lit, 0.55, 1.0)[..., None] * (255, 255, 255)
    else:  # the shading and a paler tint up high are all that shows the hills
        high = np.clip((z + 150.0) / 500.0, 0.0, 1.0)[..., None]
        tint = (1 - high) * (112, 132, 90) + high * (160, 150, 124)
        colours = np.clip(0.15 + 1.07 * lit, 0.35, 1.15)[..., None] * tint
    colours = np.clip(np.concatenate([colours, np.full((*z.shape, 1), 255.0)], -1),
                      0, 255).astype(np.uint8)
    index = np.arange(z.size).reshape(z.shape)
    a, b = index[:-1, :-1], index[:-1, 1:]
    c, d = index[1:, :-1], index[1:, 1:]
    quads = np.stack([a, c, b, b, c, d], -1)
    triangles = (quads if keep is None else quads[keep]).reshape(-1).astype(np.uint32)
    return (vertices, coordinates.reshape(-1, 2).astype(np.float32), colours.reshape(-1, 4),
            triangles, key, picture)
