"""Aerial images of the club launch pads, fetched once and kept with ClusterDuck.

Each image in clusterduck/sites/ has a JSON file beside it, written by
the fetch_site_image.py tool (kept with the developer files): the latitude and longitude of the image's centre, its ground
scale in metres per pixel, and the credit the image source asks for. Nothing is downloaded
when a report is made.
"""
import json
import math
import os
from dataclasses import dataclass

import numpy as np

from .weatherdata import PADS, SITES

FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sites")
MATCH = 1e-4  # degrees: a typed position this close to a club point is that club's site
EARTH_RADIUS = 6371008.8  # m, mean


@dataclass
class PadImage:
    name: str  # the club site
    pixels: np.ndarray
    extent: tuple  # (west, east, south, north) edges in m from the pad, as imshow wants
    credit: str


def pad_key(site):
    """Short name of the club site whose club point or pad is at site (latitude, longitude),
    or None."""
    if site is None or None in site:
        return None
    latitude, longitude = site
    for key, (_, lat, lon) in SITES.items():
        points = [(lat, lon)] + ([PADS[key]] if key in PADS else [])
        if any(abs(latitude - a) < MATCH and abs(longitude - b) < MATCH for a, b in points):
            return key
    return None


def offset(origin, point):
    """(east, north) in m of point from origin, both (latitude, longitude): flat ground,
    which is well under a metre out over a few kilometres."""
    east = math.radians(point[1] - origin[1]) * math.cos(math.radians(origin[0]))
    north = math.radians(point[0] - origin[0])
    return east * EARTH_RADIUS, north * EARTH_RADIUS


def wayback(site, folder=FOLDER):
    """(release, credit) of the Esri Wayback release the saved image of the club pad at site was
    taken from, or None if there is no saved image or it is today's imagery. The animation takes
    the country around from the same release, so that the two match."""
    key = pad_key(site)
    if key not in PADS:
        return None
    path = os.path.join(folder, f"{key}.json")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as handle:
        meta = json.load(handle)
    return (meta["release"], meta["credit"]) if "release" in meta else None


def load(site, folder=FOLDER):
    """The aerial image of the pad a run was launched from, or None if the site is not a club
    site with a known pad and a saved image. Launches typed at the club's point are taken to
    be from its pad."""
    key = pad_key(site)
    if key not in PADS:
        return None
    path = os.path.join(folder, f"{key}.json")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as handle:
        meta = json.load(handle)
    from matplotlib.image import imread
    pixels = imread(os.path.join(folder, meta["image"]))
    height, width = pixels.shape[:2]
    scale = meta["metres_per_pixel"]
    east, north = offset(PADS[key], (meta["centre_lat"], meta["centre_lon"]))
    extent = (east - width * scale / 2, east + width * scale / 2,
              north - height * scale / 2, north + height * scale / 2)
    return PadImage(SITES[key][0], pixels, extent, meta["credit"])
