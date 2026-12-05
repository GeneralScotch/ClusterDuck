"""Aerial images of the club launch pads under the landing map.
Run with:  python -m unittest discover tests"""

import json
import os
import sys
import tempfile
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clusterduck import siteimage  # noqa: E402
from clusterduck.cli import build_parser, make_settings, validate  # noqa: E402
from clusterduck.montecarlo import Settings, run_study  # noqa: E402
from clusterduck.report import figure_landing_map  # noqa: E402
from clusterduck.weatherdata import OPENROCKET_DEFAULT_SITE, PADS, SITES  # noqa: E402
from test_clusterduck import QUIET, demo_vehicle  # noqa: E402

SARA = SITES["sara"][1:]


class Matching(unittest.TestCase):
    def test_club_point_and_pad_both_name_the_site(self):
        self.assertEqual(siteimage.pad_key(SARA), "sara")
        self.assertEqual(siteimage.pad_key(PADS["sara"]), "sara")
        self.assertIsNone(siteimage.pad_key((SARA[0] + 0.01, SARA[1])))
        self.assertIsNone(siteimage.pad_key(OPENROCKET_DEFAULT_SITE))
        self.assertIsNone(siteimage.pad_key(None))

    def test_sara_pad_is_the_given_position(self):
        # 55°43'35.8"N 4°48'41.7"W
        self.assertAlmostEqual(PADS["sara"][0], 55 + 43 / 60 + 35.8 / 3600, places=6)
        self.assertAlmostEqual(PADS["sara"][1], -(4 + 48 / 60 + 41.7 / 3600), places=6)

    def test_offset_on_flat_ground(self):
        east, north = siteimage.offset((55.0, -4.0), (55.001, -4.0))
        self.assertAlmostEqual(north, 111.2, delta=0.1)
        self.assertAlmostEqual(east, 0.0)
        east, _ = siteimage.offset((55.0, -4.0), (55.0, -3.999))
        self.assertAlmostEqual(east, 111.2 * np.cos(np.radians(55.0)), delta=0.1)


class Loading(unittest.TestCase):
    def test_saved_sara_image_is_centred_on_the_pad(self):
        image = siteimage.load(SARA)
        self.assertIsNotNone(image)
        west, east, south, north = image.extent
        self.assertLess(abs(west + east), 2.0)  # within a pixel or so
        self.assertLess(abs(south + north), 2.0)
        self.assertGreater(east - west, 2500)
        self.assertIn("Esri", image.credit)

    def test_image_off_the_pad_is_shifted(self):
        with tempfile.TemporaryDirectory() as folder:
            from PIL import Image
            Image.new("RGB", (100, 50)).save(os.path.join(folder, "sara.png"))
            lat, lon = PADS["sara"]
            meta = {"image": "sara.png", "centre_lat": lat + 0.001, "centre_lon": lon,
                    "metres_per_pixel": 2.0, "credit": "test"}
            with open(os.path.join(folder, "sara.json"), "w") as handle:
                json.dump(meta, handle)
            image = siteimage.load(SARA, folder)
        west, east, south, north = image.extent
        self.assertAlmostEqual(east - west, 200.0)
        self.assertAlmostEqual(north - south, 100.0)
        self.assertAlmostEqual((south + north) / 2, 111.2, delta=0.1)

    def test_no_image_without_a_known_pad_or_file(self):
        self.assertIsNone(siteimage.load(SITES["ears"][1:]))  # no exact pad yet
        self.assertIsNone(siteimage.load((51.0, 0.0)))
        self.assertIsNone(siteimage.load(None))
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(siteimage.load(SARA, folder))


class OnTheMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.study = run_study(demo_vehicle(), Settings(**{**QUIET, "runs": 4, "descent": True,
                                                          "wind": 4.0}))

    def test_plain_map_without_a_site(self):
        self.study.settings.site = None
        ax = figure_landing_map(self.study).axes[0]
        self.assertEqual(len(ax.images), 0)
        self.assertEqual(ax.get_title(loc="left"), "Landing positions")

    def test_image_under_the_points_at_sara(self):
        self.study.settings.site = SARA
        ax = figure_landing_map(self.study).axes[0]
        self.assertEqual(len(ax.images), 1)
        self.assertEqual(ax.images[0].get_zorder(), 0)
        self.assertIn("SARA", ax.get_title(loc="left"))
        self.assertTrue(any("Esri" in t.get_text() for t in ax.texts))
        low, high = ax.get_xlim()
        self.assertGreaterEqual(high - low, 500.0)  # some ground around a tight spread


class FromTheCommandLine(unittest.TestCase):
    def settings(self, *extra):
        parser = build_parser()
        args = parser.parse_args([os.path.join(ROOT, "examples", "demo_cluster.ork"), *extra])
        validate(parser, args)
        from clusterduck.ork import load_rocket
        return make_settings(args, load_rocket(args.design))

    def test_site_reaches_the_settings(self):
        self.assertEqual(self.settings("--site", "sara").site, SARA)
        self.assertEqual(self.settings("--lat", "55.726611", "--lon", "-4.811583").site,
                         PADS["sara"])


if __name__ == "__main__":
    unittest.main()
