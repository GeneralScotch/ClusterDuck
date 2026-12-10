"""Terrain in the main flight run.  Run with: python -m unittest tests.test_terrain

Nothing is downloaded: the tiles come from a function that draws a hillside.
"""

import io
import os
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

CONFIG = tempfile.TemporaryDirectory()
os.environ["CLUSTERDUCK_CONFIG_DIR"] = CONFIG.name

from clusterduck import cli, terrain  # noqa: E402
from clusterduck.montecarlo import run_study  # noqa: E402
from clusterduck.weatherdata import OPENROCKET_DEFAULT_SITE  # noqa: E402

SITE = (52.6639, -1.5274)
RISE = 0.5  # m of height for every pixel of a tile, going east (about 4 %)


class Tiles:
    """Terrarium tiles of ground that climbs to the east, and how many were asked for."""

    def __init__(self, fail=False):
        self.asked, self.fail = 0, fail

    def __call__(self, url):
        self.asked += 1
        if self.fail:
            raise ValueError("no internet")
        zoom, x = int(url.split("/")[-3]), int(url.split("/")[-2])
        column = x * terrain.TILE + np.arange(terrain.TILE) - terrain._pixels(SITE, 0, 0, zoom)[0]
        metres = 100.0 + RISE * column + 32768.0
        red, rest = np.floor(metres / 256), metres % 256
        green, blue = np.floor(rest), np.floor((rest % 1) * 256)
        pixels = np.stack([np.tile(c, (terrain.TILE, 1)) for c in (red, green, blue)], axis=-1)
        packed = io.BytesIO()
        Image.fromarray(pixels.astype(np.uint8)).save(packed, "PNG")
        return packed.getvalue()


def settings_for(*options):
    path = os.path.join(ROOT, "examples", "starter_G80T.ork")
    args = cli.build_parser().parse_args([path, "--wind=3", f"--lat={SITE[0]}",
                                          f"--lon={SITE[1]}", "--runs=8", *options])
    rocket, vehicle = cli.load_vehicle(args)
    return args, rocket, vehicle, cli.flight_settings(args, rocket, vehicle, CONFIG.name)


class Download(unittest.TestCase):
    def test_a_second_flight_reads_the_kept_heights(self):
        with tempfile.TemporaryDirectory() as folder:
            tiles = Tiles()
            first = terrain.cached_heights(SITE, 3000.0, folder, tiles)
            asked = tiles.asked
            self.assertGreater(asked, 0)
            second = terrain.cached_heights(SITE, 3000.0, folder, tiles)
            self.assertEqual(tiles.asked, asked)
            np.testing.assert_allclose(first.heights, second.heights)
            self.assertAlmostEqual(first.pad_height, second.pad_height)
            terrain.cached_heights(SITE, 4000.0, folder, tiles)  # another reach: downloaded
            self.assertGreater(tiles.asked, asked)

    def test_the_ground_climbs_east_of_the_pad(self):
        with tempfile.TemporaryDirectory() as folder:
            land = terrain.cached_heights(SITE, 3000.0, folder, Tiles())
        self.assertAlmostEqual(float(land.height(0, 0)), 0.0, delta=0.5)
        self.assertGreater(float(land.height(2000, 0)), float(land.height(-2000, 0)) + 5)


class MainRun(unittest.TestCase):
    def test_the_settings_get_the_ground(self):
        args, rocket, vehicle, settings = settings_for()
        with tempfile.TemporaryDirectory() as folder:
            said = []
            note = cli.add_terrain(args, rocket, settings, folder, vehicle.warnings,
                                   said.append, Tiles())
        self.assertIsNotNone(settings.ground)
        self.assertIn("Terrain", note)
        self.assertIn("Downloading the terrain heights", said)

    def test_no_terrain_leaves_the_ground_flat(self):
        args, rocket, vehicle, settings = settings_for("--no-terrain")
        tiles = Tiles()
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(cli.add_terrain(args, rocket, settings, folder, vehicle.warnings,
                                              lambda text: None, tiles))
        self.assertIsNone(settings.ground)
        self.assertEqual(tiles.asked, 0)

    def test_no_site_means_no_download(self):
        path = os.path.join(ROOT, "examples", "starter_G80T.ork")
        args = cli.build_parser().parse_args([path])
        rocket, vehicle = cli.load_vehicle(args)
        settings = cli.flight_settings(args, rocket, vehicle, CONFIG.name)
        settings.site = OPENROCKET_DEFAULT_SITE  # Florida: what a design holds when none was set
        tiles = Tiles()
        self.assertIsNone(cli.add_terrain(args, rocket, settings, CONFIG.name, [],
                                          lambda text: None, tiles))
        self.assertEqual(tiles.asked, 0)

    def test_a_failed_download_is_a_warning_and_flat_ground(self):
        args, rocket, vehicle, settings = settings_for()
        warnings = []
        with tempfile.TemporaryDirectory() as folder:
            note = cli.add_terrain(args, rocket, settings, folder, warnings,
                                   lambda text: None, Tiles(fail=True))
        self.assertIsNone(note)
        self.assertIsNone(settings.ground)
        self.assertTrue(warnings and warnings[0].startswith("flown over flat ground"))

    def test_the_flights_land_on_it(self):
        args, rocket, vehicle, flat = settings_for("--wind=6", "--wind-from=270")
        _, _, _, hill = settings_for("--wind=6", "--wind-from=270")
        with tempfile.TemporaryDirectory() as folder:
            cli.add_terrain(args, rocket, hill, folder, [], lambda text: None, Tiles())
        self.assertIsNotNone(hill.ground)
        for s in (flat, hill):
            s.descent = True
        before, after = run_study(vehicle, flat), run_study(vehicle, hill)
        east = np.asarray(after.info["land_east"], float)
        height = np.asarray(after.info["land_height"], float)
        landed = np.isfinite(east)
        self.assertTrue(landed.any())
        np.testing.assert_allclose(height[landed], hill.ground.height(
            east[landed], np.asarray(after.info["land_north"], float)[landed]), atol=0.5)
        # a wind from the west carries it east, up the slope: it lands sooner than on flat ground
        self.assertLess(np.nanmedian(after.info["land_time"]), np.nanmedian(before.info["land_time"]))
        self.assertEqual(cli.outside_terrain(before), 0)


if __name__ == "__main__":
    unittest.main()
