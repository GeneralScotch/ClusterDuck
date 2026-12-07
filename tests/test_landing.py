"""The landing map's 1 and 2 sigma areas and heatmaps.  Run with:  python -m unittest discover tests"""

import math
import os
import sys
import tempfile
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from matplotlib.contour import ContourSet  # noqa: E402
from matplotlib.patches import Ellipse  # noqa: E402

from clusterduck import chartdata, files  # noqa: E402
from clusterduck.chartdata import ChartData, landing_of  # noqa: E402
from clusterduck.report import (HEAT_LEVELS, SIGMA_SHARE, figure_landing_heatmap,  # noqa: E402
                                figure_landing_map, landing_density, plt, sigma_ellipse,
                                stage_colour, write_report)
from matplotlib.colors import to_rgb  # noqa: E402
from test_staging import fly, two_stage  # noqa: E402


def inside(east, north, shape):
    (x, y), width, height, angle = shape
    t = math.radians(angle)
    u = (east - x) * math.cos(t) + (north - y) * math.sin(t)
    v = -(east - x) * math.sin(t) + (north - y) * math.cos(t)
    return (u / (width / 2)) ** 2 + (v / (height / 2)) ** 2 <= 1


class TheAreas(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(3)
        turn = math.radians(30)
        along, across = 80 * rng.standard_normal(20000), 20 * rng.standard_normal(20000)
        self.east = 300 + along * math.cos(turn) - across * math.sin(turn)
        self.north = -50 + along * math.sin(turn) + across * math.cos(turn)

    def test_the_shares_are_those_of_a_spread_in_two_directions(self):
        self.assertAlmostEqual(SIGMA_SHARE[1], 39.35, places=1)
        self.assertAlmostEqual(SIGMA_SHARE[2], 86.47, places=1)

    def test_the_ellipse_follows_the_spread(self):
        (x, y), width, height, angle = sigma_ellipse(self.east, self.north, 1)
        self.assertAlmostEqual(x, 300, delta=2)
        self.assertAlmostEqual(y, -50, delta=2)
        self.assertAlmostEqual(width, 160, delta=4)
        self.assertAlmostEqual(height, 40, delta=1)
        self.assertAlmostEqual(angle % 180, 30, delta=1)
        self.assertAlmostEqual(sigma_ellipse(self.east, self.north, 2)[1], 2 * width)

    def test_each_area_holds_its_share_of_a_bell_shaped_spread(self):
        for k in (1, 2):
            share = 100 * inside(self.east, self.north, sigma_ellipse(self.east, self.north, k)).mean()
            self.assertAlmostEqual(share, SIGMA_SHARE[k], delta=1.0)

    def test_none_without_enough_points_or_any_spread(self):
        self.assertIsNone(sigma_ellipse(np.array([1.0, 2.0]), np.array([1.0, 2.0]), 1))
        self.assertIsNone(sigma_ellipse(np.full(5, 3.0), np.full(5, 4.0), 1))

    def test_the_heatmap_is_densest_where_most_land(self):
        density = landing_density(self.east, self.north, (-200, 800, -550, 450), bins=100)
        self.assertEqual(density.max(), 1.0)
        row, column = np.unravel_index(np.argmax(density), density.shape)
        self.assertAlmostEqual(-200 + (column + 0.5) * 10, 300, delta=30)  # rows run south up
        self.assertAlmostEqual(-550 + (row + 0.5) * 10, -50, delta=30)
        self.assertIsNone(landing_density(self.east[:2], self.north[:2], (0, 1, 0, 1)))


class TwoStages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vehicle = two_stage()
        cls.study = fly(cls.vehicle, runs=30, seed=4, descent=True, wind=5.0, wind_sigma=2.0,
                        wind_dir_sigma=25.0)
        cls.landing = landing_of(cls.vehicle, cls.study)

    def tearDown(self):
        plt.close("all")

    def outlines(self, ax):
        return [p for p in ax.patches if isinstance(p, Ellipse) and not p.get_fill()]

    def test_each_stage_is_named_and_landed(self):
        self.assertEqual(list(self.landing.names), ["Sustainer", "Booster"])
        for k in (0, 1):
            self.assertGreater(len(self.landing.stage(k)[0]), 10)

    def test_both_areas_of_each_stage_in_its_own_colour(self):
        ax = figure_landing_map(self.landing).axes[0]
        outlines = self.outlines(ax)
        self.assertEqual(len(outlines), 4)
        for k in (0, 1):
            mine = [p for p in outlines if p.get_edgecolor()[:3] == to_rgb(stage_colour(k))]
            self.assertEqual(sorted(p.get_linestyle() for p in mine), ["-", "--"])
        # every 2 sigma area lies under every 1 sigma one
        fills = [p for p in ax.patches if isinstance(p, Ellipse) and p.get_fill()]
        wide = [p.get_zorder() for p in fills if p.get_alpha() < 0.2]
        narrow = [p.get_zorder() for p in fills if p.get_alpha() > 0.2]
        self.assertLess(max(wide), min(narrow))
        texts = [t.get_text() for t in ax.texts]
        self.assertIn("Sustainer", texts)
        self.assertIn("Booster", texts)
        legend = [t.get_text() for t in ax.get_legend().get_texts()]
        self.assertIn("Booster 1σ area (≈39 % of landings)", legend)
        self.assertIn("Sustainer 2σ area (≈86 % of landings)", legend)

    def test_the_areas_can_be_switched_off(self):
        ax = figure_landing_map(self.landing, sigma=False).axes[0]
        self.assertFalse([p for p in ax.patches if isinstance(p, Ellipse)])
        self.assertFalse([t for t in ax.get_legend().get_texts() if "σ" in t.get_text()])

    def test_the_landing_map_has_no_heatmap(self):
        ax = figure_landing_map(self.landing).axes[0]
        self.assertFalse(ax.images)
        self.assertFalse([c for c in ax.collections if isinstance(c, ContourSet)])

    def test_a_graded_heatmap_chart_for_each_stage(self):
        for k in (0, 1):
            fig = figure_landing_heatmap(self.landing, k)
            ax, scale = fig.axes  # the map and its colour scale
            bands = [c for c in ax.collections if isinstance(c, ContourSet) and c.filled]
            self.assertEqual(len(bands), 1)
            np.testing.assert_allclose(bands[0].levels, HEAT_LEVELS)
            low, high = bands[0].cmap(0.0)[:3], bands[0].cmap(1.0)[:3]
            self.assertGreater(sum(low), sum(high) + 1.0)  # light where few land, dark where most
            self.assertIn("concentration", scale.get_ylabel())
            self.assertEqual(ax.get_title(loc="left"), f"{self.landing.names[k]} landing concentration")
            # no landing points over the shading: only the nominal landing and the pad
            legend = [t.get_text() for t in ax.get_legend().get_texts()]
            self.assertEqual(legend, [f"{self.landing.names[k]} nominal landing", "launch pad"])
            self.assertEqual(ax.get_aspect(), 1.0)

    def test_the_landing_positions_are_saved_with_the_chart_data(self):
        data = ChartData.from_study(self.vehicle, self.study)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, chartdata.FILE)
            data.save(path, "token")
            back = ChartData.load(path, "token").landing
        self.assertEqual(list(back.names), ["Sustainer", "Booster"])
        np.testing.assert_array_equal(back.drop_east, self.landing.drop_east)
        np.testing.assert_array_equal(back.kind, self.landing.kind)

    def test_the_report_has_the_areas_and_a_heatmap_for_each_stage(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write_report(folder, self.vehicle, self.study)
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            for name in ("landing_heatmap", "landing_heatmap_1"):
                self.assertTrue(os.path.isfile(os.path.join(folder, f"{name}.png")))
            self.assertIn("alt='landing_heatmap_1' data-heatmap='landing_heatmap'", text)
            self.assertIn("<h2>Landing concentration</h2>", text)
            self.assertIn("about 39 % of each stage's landings (1σ)", text)
            names = [c[2] for c in files.parse_report(path).charts()]
        self.assertIn("landing_map", names)
        self.assertIn("landing_heatmap", names)  # the GUI redraws it for the booster
        self.assertNotIn("landing_heatmap_1", names)

    def test_only_the_usual_map_is_stored_in_the_report(self):
        layers = files.Layers()
        self.assertEqual(files.stored_view("landing_map", layers), "all")
        self.assertIsNone(files.stored_view("landing_map", files.Layers(sigma=False)))
        self.assertEqual(files.stored_view("landing_map", files.Layers(heatmap=1)), "all")
        self.assertEqual(files.stored_view("landing_heatmap", layers), "all")
        self.assertIsNone(files.stored_view("landing_heatmap", files.Layers(heatmap=1)))


class OneStage(unittest.TestCase):
    def test_a_single_stage_is_not_named(self):
        from test_clusterduck import demo_vehicle
        vehicle = demo_vehicle()
        study = fly(vehicle, runs=12, descent=True, wind=4.0, wind_sigma=2.0)
        landing = landing_of(vehicle, study)
        self.assertEqual(list(landing.names), [""])
        ax = figure_landing_map(landing).axes[0]
        legend = [t.get_text() for t in ax.get_legend().get_texts()]
        self.assertIn("1σ area (≈39 % of landings)", legend)
        self.assertFalse(ax.texts)
        heat = figure_landing_heatmap(landing).axes[0]
        self.assertEqual(heat.get_title(loc="left"), "Landing concentration")
        self.assertIn("nominal landing", [t.get_text() for t in heat.get_legend().get_texts()])
        plt.close("all")

    def test_no_landing_data_without_the_descent(self):
        from test_clusterduck import demo_vehicle
        vehicle = demo_vehicle()
        self.assertIsNone(landing_of(vehicle, fly(vehicle, runs=2)))


if __name__ == "__main__":
    unittest.main()
