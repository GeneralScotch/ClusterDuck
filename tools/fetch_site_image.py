"""Fetch the aerial image of a club launch pad once, for the landing map.

    python tools/fetch_site_image.py sara [--size 3000] [--zoom 16]

Downloads Esri World Imagery tiles around the pad listed in weatherdata.PADS, stitches them,
crops a square centred on the pad and writes clusterduck/sites/<site>.jpg with a JSON file
beside it (see clusterduck/siteimage.py). Run it again only to refresh an image or add a pad.
"""
import argparse
import datetime
import io
import json
import math
import os
import sys
import urllib.request

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clusterduck.siteimage import FOLDER  # noqa: E402
from clusterduck.weatherdata import PADS, SITES  # noqa: E402

TILE = 256
URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
CREDIT = "Imagery: Esri, Maxar, Earthstar Geographics, and the GIS User Community"
EQUATOR = 2 * math.pi * 6378137.0  # m, Web Mercator


def to_pixel(lat, lon, zoom):
    """Global Web Mercator pixel position of a point at a zoom level."""
    world = TILE * 2 ** zoom
    y = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    return (lon + 180) / 360 * world, (1 - y / math.pi) / 2 * world


def to_degrees(x, y, zoom):
    world = TILE * 2 ** zoom
    lon = x / world * 360 - 180
    lat = math.degrees(2 * math.atan(math.exp(math.pi * (1 - 2 * y / world))) - math.pi / 2)
    return lat, lon


def tile(z, x, y):
    request = urllib.request.Request(URL.format(z=z, x=x, y=y),
                                     headers={"User-Agent": "ClusterDuck site image fetch"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return Image.open(io.BytesIO(response.read())).convert("RGB")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("site", choices=sorted(PADS))
    parser.add_argument("--size", type=float, default=3000.0, help="side of the square, m")
    parser.add_argument("--zoom", type=int, default=16)
    args = parser.parse_args()
    lat, lon = PADS[args.site]
    scale = EQUATOR * math.cos(math.radians(lat)) / (TILE * 2 ** args.zoom)  # m per pixel
    half = round(args.size / 2 / scale)
    px, py = to_pixel(lat, lon, args.zoom)
    left, top = round(px) - half, round(py) - half
    first = left // TILE, top // TILE
    last = (left + 2 * half - 1) // TILE, (top + 2 * half - 1) // TILE
    count = (last[0] - first[0] + 1) * (last[1] - first[1] + 1)
    print(f"{SITES[args.site][0]}: {count} tiles at zoom {args.zoom}, {scale:.2f} m per pixel")
    canvas = Image.new("RGB", ((last[0] - first[0] + 1) * TILE, (last[1] - first[1] + 1) * TILE))
    for tx in range(first[0], last[0] + 1):
        for ty in range(first[1], last[1] + 1):
            canvas.paste(tile(args.zoom, tx, ty), ((tx - first[0]) * TILE, (ty - first[1]) * TILE))
    x0, y0 = left - first[0] * TILE, top - first[1] * TILE
    image = canvas.crop((x0, y0, x0 + 2 * half, y0 + 2 * half))
    os.makedirs(FOLDER, exist_ok=True)
    name = f"{args.site}.jpg"
    image.save(os.path.join(FOLDER, name), quality=85, optimize=True)
    centre = to_degrees(left + half, top + half, args.zoom)
    meta = {"image": name, "centre_lat": round(centre[0], 7), "centre_lon": round(centre[1], 7),
            "metres_per_pixel": scale, "zoom": args.zoom, "credit": CREDIT,
            "fetched": datetime.date.today().isoformat()}
    with open(os.path.join(FOLDER, f"{args.site}.json"), "w", encoding="utf-8") as handle:
        json.dump(meta, handle, indent=2)
        handle.write("\n")
    size = os.path.getsize(os.path.join(FOLDER, name)) / 1e6
    print(f"wrote {name}: {image.width} x {image.height} px, {size:.1f} MB")


if __name__ == "__main__":
    main()
