"""Checks for what the charts show.  Run with:  python -m unittest discover tests"""

import os
import re
import sys
import tempfile
import unittest
from dataclasses import replace

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from clusterduck import chartdata, cli, files  # noqa: E402
from clusterduck.chartdata import SUPERSONIC_MACH, TRANSONIC_MACH, ChartData  # noqa: E402
from clusterduck.montecarlo import breakdown, run_study, sweep  # noqa: E402
from clusterduck.report import (SPEED_SHADES, draw_time_chart, figure_cot,  # noqa: E402
                                figure_distributions, figure_flight, figure_thrust, figure_worst, plt,
                                write_report)
from matplotlib.colors import to_rgb  # noqa: E402

BANDS = {"thrust", "centre_of_thrust", "flight_boost", "flight_ascent"}
PERCENTILES = BANDS | {"distributions", "breakdown", "ignition_sweep"}
MIN_MAX, PERCENTILE_BAND = "all runs (min to max)", "5th to 95th percentile"
NOMINAL = "no scatter (nominal)"


def labels(axes):
    return [a.get_label() for a in (*axes.get_lines(), *axes.collections, *axes.patches)]


def has_worst(axes):
    return any(label.startswith("worst run") for label in labels(axes))


def line(axes, label):
    return next(l for l in axes.get_lines() if l.get_label() == label).get_ydata()


def shown(figure):
    """Every visible line, shading and spread of every panel, as (panel, label, points)."""
    out = []
    for number, axes in enumerate(figure.axes):
        for artist in axes.get_lines():
            if artist.get_visible():
                out.append((number, artist.get_label(), np.asarray(artist.get_xydata(), float)))
        for artist in axes.collections:
            points = np.concatenate([p.vertices for p in artist.get_paths()])
            out.append((number, artist.get_label(), points))
        for artist in axes.patches:
            points = artist.get_patch_transform().transform(artist.get_path().vertices)
            out.append((number, artist.get_label(), points))
    return out


def named(label):
    """Line and annotation labels matplotlib makes up differ from figure to figure."""
    return "" if label.startswith("_") else label


def limits(figure):
    return np.array([axes.get_xlim() + axes.get_ylim() for axes in figure.axes])


class InTheReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        args = cli.build_parser().parse_args(
            [os.path.join(ROOT, "examples", "demo_cluster.ork"), "-n", "40", "--fail-prob", "6"])
        rocket, cls.vehicle = cli.load_vehicle(args)
        settings = cli.make_settings(args, rocket)
        settings.rail_travel = cls.vehicle.guided_travel(settings.rail_length)
        cls.study = run_study(cls.vehicle, settings)
        cls.data = ChartData.from_study(cls.vehicle, cls.study)
        # the same, made to look fast: transonic for half the runs or more from 1 s and a few from
        # 2 to 3 s, supersonic likewise from 3.2 s; the worst run one after the other from 1.5 s
        t = cls.data.times
        cls.fast = replace(cls.data,
                           transonic_half=(t >= 1) & (t < 2), transonic_some=(t >= 1) & (t < 3),
                           transonic_worst=(t >= 1.5) & (t < 1.8),
                           supersonic_half=(t >= 3.2) & (t < 3.4),
                           supersonic_some=(t >= 3.2) & (t < 3.6),
                           supersonic_worst=(t >= 1.8) & (t < 2))

    def figure(self, function, *arguments):
        figure = function(*arguments)
        self.addCleanup(plt.close, figure)
        return figure

    def draw(self, function, *arguments):
        return self.figure(function, *arguments).axes

    def flight(self, view):
        return self.draw(figure_flight, self.data, 2.0, "Boost",
                         files.apply_view(files.Layers(), view))

    def assert_same(self, one, other):
        self.assertEqual([(n, named(label)) for n, label, _ in one],
                         [(n, named(label)) for n, label, _ in other])
        for (n, label, a), (_, _, b) in zip(one, other):
            np.testing.assert_allclose(a, b, err_msg=f"panel {n}, {label}")

    def test_each_choice_shows_what_it_should(self):
        every, narrow, calm, median = (self.flight(view) for view in
                                       ("all", "without_percentiles", "without_worst",
                                        "median_only"))
        for full, two, spread, one in zip(every, narrow, calm, median):
            self.assertTrue(has_worst(full))
            self.assertTrue({MIN_MAX, PERCENTILE_BAND, NOMINAL} <= set(labels(full)))

            self.assertFalse(has_worst(spread))
            self.assertTrue({MIN_MAX, PERCENTILE_BAND, NOMINAL} <= set(labels(spread)))

            for axes in (two, one):  # no spread and no worst run
                self.assertFalse(has_worst(axes))
                self.assertEqual(len(axes.collections), 0, labels(axes))
                np.testing.assert_array_equal(line(axes, "median run"), line(full, "median run"))
            self.assertIn(NOMINAL, labels(two))
            self.assertNotIn(NOMINAL, labels(one))

    def test_axes_close_in_on_the_lines_left(self):
        every = self.flight("all")
        for view in ("without_percentiles", "median_only"):
            narrow = self.flight(view)
            self.assertLess(narrow[0].get_ylim()[1], 0.5 * every[0].get_ylim()[1])  # angle of attack
            for axes in narrow:
                low, high = sorted(axes.get_ylim())
                values = line(axes, "median run")
                values = values[np.isfinite(values)]
                self.assertTrue(low <= values.min() and values.max() <= high, axes.get_title())

    def test_motor_face(self):
        for view, _ in files.VIEWS:
            face = self.draw(figure_cot, self.data, files.apply_view(files.Layers(), view))[0]
            self.assertEqual(has_worst(face), view == "all", view)
            self.assertEqual("nominal" in labels(face), view != "median_only", view)
            self.assertEqual("runs, after release" in labels(face), view != "median_only", view)
            self.assertEqual("median" in labels(face), view == "median_only", view)

    def test_median_thrust_has_no_single_run_panel(self):
        for view, _ in files.VIEWS:
            axes = self.draw(figure_thrust, self.data, files.apply_view(files.Layers(), view))
            self.assertEqual(len(axes), 1 if view == "median_only" else 2, view)

    def test_histogram_markers(self):
        for view, expected in (("all", ["nominal", "percentile"]),
                               ("without_percentiles", ["nominal"]),
                               ("median_only", ["median"])):
            for axes in self.draw(figure_distributions, self.study, view):
                found = [l.get_label().split()[-1] for l in axes.get_lines()]
                self.assertEqual(found, expected, view)

    def test_each_switch_hides_only_its_own_parts(self):
        every = self.figure(figure_flight, self.fast, 4.0, "Boost")
        before = shown(every)
        worst = f"worst run (#{self.fast.worst_number})"
        own = {"band": {PERCENTILE_BAND}, "min_max": {MIN_MAX}, "median": {"median run"},
               "nominal": {NOMINAL}, "worst": {worst},
               "rail": {"held by the rail", "runs leaving the rail (5th to 95th percentile)"},
               "transonic": {"transonic (half the runs or more)", "transonic (some runs)"},
               "supersonic": {"supersonic (half the runs or more)", "supersonic (some runs)"}}
        for switch, gone in own.items():
            figure = self.figure(figure_flight, self.fast, 4.0, "Boost",
                                 files.Layers(**{switch: False}))
            self.assertTrue(gone <= {label for _, label, _ in before}, switch)
            self.assert_same(shown(figure), [part for part in before if part[1] not in gone])
            legend = {text.get_text() for text in figure.legends[0].get_texts()}
            self.assertFalse(legend & gone, switch)
            self.assertEqual(len(legend), len(every.legends[0].get_texts()) - len(gone), switch)
            if switch in ("rail", "transonic", "supersonic"):  # highlights leave the axes alone
                np.testing.assert_array_equal(limits(figure), limits(every))

        figure = self.figure(figure_flight, self.fast, 4.0, "Boost", files.Layers(limits=False))
        np.testing.assert_array_equal(limits(figure), limits(every))
        hidden = len(before) - len(shown(figure))
        self.assertEqual(hidden, 3)  # the angle of attack limit, 1 calibre and neutral
        self.assertFalse(any(t.get_visible() for t in figure.axes[0].texts))

    def test_everything_can_be_switched_off(self):
        nothing = files.Layers(**{key: False for key in files.CONTROLS["flight_boost"]})
        for name in files.CONTROLS:
            self.figure(draw_time_chart, name, self.fast, nothing).canvas.draw()

    def test_the_band_moves_in_steps_of_five(self):
        sel = self.data.times <= 2.0
        runs = self.study.records["tilt"][1:, sel]
        full = np.isfinite(runs).all(axis=0)
        times = self.data.times[sel][full]
        wide = self.figure(figure_flight, self.data, 2.0, "Boost")
        for low in range(5, 50, 5):
            figure = self.figure(figure_flight, self.data, 2.0, "Boost", files.Layers(band_low=low))
            label = f"{low}th to {100 - low}th percentile"
            points = next(p for n, said, p in shown(figure) if n == 1 and said == label)
            expected = np.percentile(runs[:, full], [low, 100 - low], axis=0)
            for k in (0, len(times) // 2, len(times) - 1):
                at = points[np.isclose(points[:, 0], times[k]), 1]
                for edge in expected[:, k]:
                    self.assertLess(np.abs(at - edge).min(), 1e-3, (low, times[k]))
            # nothing else moves, the axes included, while the min to max band is shown
            self.assert_same([p for p in shown(figure) if p[1] != label],
                             [p for p in shown(wide) if p[1] != PERCENTILE_BAND])
            np.testing.assert_array_equal(limits(figure), limits(wide))
        alone = [self.figure(figure_flight, self.data, 2.0, "Boost",
                             files.Layers(band_low=low, min_max=False, median=False,
                                          nominal=False, worst=False)) for low in (5, 45)]
        self.assertLess(alone[1].axes[0].get_ylim()[1], alone[0].axes[0].get_ylim()[1])

    def test_where_it_is_transonic_and_supersonic(self):
        study = replace(self.study, records=dict(self.study.records))
        t = study.times
        mach = np.full_like(study.records["mach"], 0.3)
        mach[1:, (t >= 1) & (t < 2)] = 0.9                    # every random run transonic
        mach[1:4, (t >= 3) & (t < 4)] = 1.8                   # three of them supersonic
        mach[0, (t >= 5) & (t < 6)] = 0.9                     # the nominal run alone
        mach[1:, (t >= 6) & (t < 7)] = SUPERSONIC_MACH        # on the boundary: still transonic
        mach[:, (t >= 7) & (t < 8)] = TRANSONIC_MACH - 0.01   # not quite
        study.records["mach"] = mach
        data = ChartData.from_study(self.vehicle, study)
        every = ((t >= 1) & (t < 2)) | ((t >= 6) & (t < 7))
        np.testing.assert_array_equal(data.transonic_half, every)
        np.testing.assert_array_equal(data.transonic_some, every | ((t >= 5) & (t < 6)))
        np.testing.assert_array_equal(data.supersonic_some, (t >= 3) & (t < 4))
        self.assertFalse(data.supersonic_half.any())
        axes = self.draw(figure_flight, data, float(t[-1]), "Ascent")[0]
        spans = {}
        for patch in axes.patches:
            label = patch.get_label()
            regime = next((r for r in SPEED_SHADES if patch.get_facecolor()[:3]
                           == to_rgb(SPEED_SHADES[r])), None)
            if regime:
                spans.setdefault((regime, round(float(patch.get_alpha()), 2)), []).append(
                    (round(patch.get_x()), round(patch.get_x() + patch.get_width())))
        self.assertEqual(spans, {("transonic", 0.17): [(1, 2), (6, 7)], ("transonic", 0.08): [(5, 6)],
                                 ("supersonic", 0.08): [(3, 4)]})

        for regime in SPEED_SHADES:  # the demo is slow
            self.assertFalse(self.data.reaches(regime, float(self.data.times[-1])))
        for name in files.CONTROLS:
            figure = self.figure(draw_time_chart, name, self.data)
            self.assertFalse(any("sonic" in label for _, label, _ in shown(figure)), name)

    def test_the_worst_run_is_marked_for_itself(self):
        axes = self.draw(figure_worst, self.fast)
        motors = self.draw(figure_thrust, self.fast)[1]
        for panel in [*axes, motors]:
            for regime, start in (("transonic", 1.5), ("supersonic", 1.8)):
                found = [p for p in panel.patches if p.get_label().startswith(regime)]
                self.assertEqual(len(found), 1)
                self.assertAlmostEqual(found[0].get_x(), start, places=1)

    def test_saved_data_draws_the_same_charts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, chartdata.FILE)
            self.fast.save(path, "abc")
            again = ChartData.load(path, "abc")
            for name in files.CONTROLS:
                for view, _ in files.VIEWS:
                    layers = files.apply_view(files.Layers(band_low=20), view)
                    one = self.figure(draw_time_chart, name, self.fast, layers)
                    two = self.figure(draw_time_chart, name, again, layers)
                    self.assert_same(shown(one), shown(two))
                    np.testing.assert_allclose(limits(one), limits(two))
                    plt.close(one)
                    plt.close(two)
            with self.assertRaises(ValueError):
                ChartData.load(path, "another report")
            # a file from before transonic and supersonic were told apart
            with np.load(path) as stored:
                old = {k: stored[k] for k in stored.files if k not in chartdata.FLAGS}
            old["format"] = np.array(1)
            slow = np.zeros(len(self.fast.times), dtype=bool)
            old.update(fast_some=slow, fast_half=slow, fast_worst=slow)
            np.savez(path, **old)
            self.assertFalse(ChartData.load(path, "abc").reaches("transonic", 100.0))
            old["fast_some"] = ~slow  # it was fast, but there is no telling how fast
            np.savez(path, **old)
            with self.assertRaises(ValueError):
                ChartData.load(path, "abc")
            np.savez(path, format=np.array([{"a": 1}], dtype=object))  # would need a pickle
            with self.assertRaises(ValueError):
                ChartData.load(path, "abc")
            with open(path, "wb") as handle:
                handle.write(b"not a data file")
            with self.assertRaises(ValueError):
                ChartData.load(path, "abc")

    def test_when_the_report_picture_will_do(self):
        usual = files.Layers()
        for view, _ in files.VIEWS:
            layers = files.apply_view(usual, view)
            self.assertEqual(files.menu_view(layers), view)
            self.assertEqual(files.stored_view("flight_boost", layers), view)
        self.assertIsNone(files.menu_view(replace(usual, median=False)))
        for changed in (dict(band_low=25), dict(rail=False), dict(limits=False), dict(transonic=False),
                        dict(supersonic=False)):
            self.assertIsNone(files.stored_view("flight_boost", replace(usual, **changed)), changed)
        self.assertEqual(files.stored_view("thrust", replace(usual, limits=False)), "all")
        self.assertEqual(files.stored_view("worst_run", replace(usual, band_low=25, worst=False)),
                         "all")
        kept = files.apply_view(replace(usual, band_low=25, rail=False), "median_only")
        self.assertEqual((kept.band_low, kept.rail), (25, False))  # the menu leaves these be

    def test_every_form_is_written_and_read_back(self):
        s = self.study.settings
        variants = breakdown(self.vehicle, s, 6)
        levels = sweep(self.vehicle, s, [0.0, 0.1], 6)
        with tempfile.TemporaryDirectory() as folder:
            path = write_report(folder, self.vehicle, self.study, variants, levels)
            report = files.parse_report(path)
            names = [c[2] for c in report.charts()]
            self.assertFalse(any("without_" in n or "median" in n for n in names))
            offered = {view for view, _ in files.VIEWS[1:]}
            self.assertEqual(report.views(), offered)
            for view, expected in (("without_percentiles", PERCENTILES), ("without_worst", BANDS),
                                   ("median_only", PERCENTILES)):
                self.assertEqual({n for n in names if report.variant(n, view)}, expected, view)
                for name in expected:
                    other = report.variant(name, view)
                    self.assertTrue(report.chart_bytes(*other).startswith(b"\x89PNG"))
                    self.assertTrue(os.path.isfile(os.path.join(folder, other[0] + ".png")))
            self.assertIsNone(report.variant("thrust", "all"))
            self.assertEqual(len(report.headline), 17)  # 12, and 5 for the descent
            saved = report.chart_data()
            self.assert_same(shown(self.figure(draw_time_chart, "flight_boost", saved)),
                             shown(self.figure(draw_time_chart, "flight_boost", self.data)))
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            for view, said in files.VIEWS:
                self.assertIn(f"<option value={view}>{said}</option>", text)
            for view in offered:  # the browser has a rule for every choice
                self.assertIn(f"img.has-{view}", text)

            # earlier reports: one without the newest choice, one that also dropped runs
            for old, views in (("data-median-only=", offered - {"median_only"}),
                               (r"data-(without-\w+|median-only)=", set())):
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(re.sub(old, "data-replaces=", text))
                older = files.parse_report(path)
                self.assertEqual(older.views(), views)
                self.assertEqual([c[2] for c in older.charts()], names)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text.replace("name=chart-data", "name=something-else"))
            with self.assertRaises(ValueError):  # a report from before the data was saved
                files.parse_report(path).chart_data()
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.remove(os.path.join(folder, chartdata.FILE))
            with self.assertRaises(ValueError):
                files.parse_report(path).chart_data()


if __name__ == "__main__":
    unittest.main()
