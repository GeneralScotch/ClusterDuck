"""OhDuck: failures, search maps, what was seen and the search pack.  Run with:
python -m unittest discover tests

Nothing is downloaded: the ground is flat and OpenStreetMap is empty.
"""

import contextlib
import datetime
import io
import json
import math
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ElementTree
from types import SimpleNamespace
from unittest import mock

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

CONFIG = tempfile.TemporaryDirectory()
os.environ["CLUSTERDUCK_CONFIG_DIR"] = CONFIG.name

from clusterduck import (cli, evidence, offlinepage, ohduck, searchday, searchmap,  # noqa: E402
                         searchpack, terrain, timeline)
from clusterduck.replay import Source  # noqa: E402

SITE = (52.6639, -1.5274)


def flat(site, half):
    side = terrain.CELLS + 1
    return terrain.Terrain(float(half), np.zeros((side, side), np.float32), None, credit="flat",
                           pad_height=0.0)


def empty_map(url, query):
    return json.dumps({"elements": []}).encode()


def design(name, *options):
    path = os.path.join(ROOT, "examples", name + ".ork")
    args = cli.build_parser().parse_args([path, "--wind=4", "--wind-from=270",
                                          f"--lat={SITE[0]}", f"--lon={SITE[1]}", *options])
    rocket, vehicle = cli.load_vehicle(args)
    settings = cli.flight_settings(args, rocket, vehicle, CONFIG.name)
    return args, vehicle, settings


def case_of(vehicle, key):
    return next(c for c in ohduck.cases(vehicle) if c.key == key)


class Cases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.args, cls.vehicle, cls.settings = design("dual_deploy_K1100T")

    def test_every_way_the_recovery_can_fail_is_listed(self):
        keys = [case.key for case in ohduck.cases(self.vehicle)]
        self.assertEqual(keys, ["planned", "device-0", "device-1", "early-1", "cord",
                                "ballistic-nose", "ballistic-tumble"])

    def test_one_parachute_failing_is_the_ballistic_fall(self):
        _, vehicle, _ = design("starter_G80T")
        cases = ohduck.cases(vehicle)
        self.assertEqual([c.key for c in cases], ["planned", "cord", "ballistic-nose",
                                                  "ballistic-tumble"])
        self.assertIn("Ejection charge did not fire", cases[-1].covers)

    def test_marks_in_words(self):
        marks = {"deploy:0": ohduck.Mark(ohduck.FAILED),
                 "deploy:1": ohduck.Mark(ohduck.MOVED, altitude=120, drag=0.5)}
        self.assertEqual(searchday.describe_marks(self.vehicle, marks),
                         "Drogue 0.6 m did not open; Main 1.8 m opened at 120 m, damaged "
                         "(50 % drag)")
        self.assertEqual(searchday.describe_marks(self.vehicle, {}), "As planned")

    def test_a_failure_given_on_the_command_line(self):
        args = cli.build_parser().parse_args(["x.ork", "--fail-device", "main:drag=0.4",
                                              "1:apogee", "--cord-broke", "12s"])
        case = cli.failure_case(self.vehicle, args)
        self.assertEqual((case.marks["deploy:1"].state, case.marks["deploy:1"].drag),
                         (ohduck.DAMAGED, 0.4))
        self.assertTrue(case.marks["deploy:0"].at_apogee)
        self.assertEqual((case.marks["cord"].state, case.marks["cord"].time), (ohduck.MOVED, 12.0))
        args = cli.build_parser().parse_args(["x.ork", "--fail-device", "parachute"])
        with self.assertRaisesRegex(ValueError, "there is no one recovery device"):
            cli.failure_case(self.vehicle, args)

    def test_what_waits_for_a_failed_event_cannot_happen(self):
        _, vehicle, settings = design("starter_G80T")
        record = ohduck.study(vehicle, settings, ohduck.cases(vehicle)[0], 20)
        line = timeline.build(vehicle, record)
        status = line.status({"charge:0": ohduck.Mark(ohduck.FAILED)})
        self.assertEqual(status["deploy:0"], timeline.DEAD)
        status = line.status({"charge:0": ohduck.Mark(ohduck.UNKNOWN)})
        self.assertEqual(status["deploy:0"], timeline.MAYBE)
        self.assertEqual(line.status({})["deploy:0"], ohduck.PLANNED)


class Flying(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.args, cls.vehicle, cls.settings = design("dual_deploy_K1100T")

        def study(case):
            return ohduck.study(cls.vehicle, cls.settings, case, 60)

        cls.planned = study(case_of(cls.vehicle, "planned"))
        cls.no_main = study(case_of(cls.vehicle, "device-1"))
        cls.cord = study(case_of(cls.vehicle, "cord"))
        cls.low = study(ohduck.Case("low", "Main opened low",
                                    {"deploy:1": ohduck.Mark(ohduck.MOVED, altitude=80.0,
                                                             spread=1.0)}))

    def median(self, record, column, body=0):
        return float(np.nanmedian(record["land"][1:, body, column]))

    def test_a_main_that_stays_shut_comes_down_faster_and_nearer(self):
        self.assertTrue(np.isnan(self.no_main["deploy_time"][:, 1]).all())
        self.assertGreater(self.median(self.no_main, 3), 2 * self.median(self.planned, 3))
        self.assertLess(self.median(self.no_main, 0), self.median(self.planned, 0))

    def test_a_main_moved_to_another_height_opens_there(self):
        self.assertAlmostEqual(float(np.median(self.low["deploy_altitude"][1:, 1])), 80.0, delta=5)

    def test_a_broken_cord_lets_the_nose_go(self):
        nose = len(self.cord.bodies) - 1
        self.assertEqual(self.cord.bodies[nose], "Nose cone")
        self.assertTrue(self.cord.landed(nose)[0].all() or self.cord.landed(nose)[0][1:].all())
        self.assertFalse(self.planned.landed(nose)[0].any())
        line = timeline.build(self.vehicle, self.cord)
        self.assertIn(f"landing:{nose}", line)
        self.assertNotIn(f"landing:{nose}", timeline.build(self.vehicle, self.planned))

    def test_flights_taken_up_from_a_fix_land_below_it(self):
        s, inputs = ohduck.prepare(self.vehicle, self.settings, case_of(self.vehicle, "planned"),
                                   30, fix=(800.0, -300.0, 40.0, 150.0))
        record = ohduck.fly(self.vehicle, s, inputs)
        ok, east, north = record.landed(0)
        self.assertTrue(ok[1:].all())
        self.assertLess(float(np.median(np.hypot(east[ok] - 800, north[ok] + 300))), 80)

    def test_wind_table_matches_flying_the_speeds_one_at_a_time(self):
        cases = [case_of(self.vehicle, "device-1"), case_of(self.vehicle, "planned")]
        together = ohduck.drift_fallback(self.vehicle, self.settings, cases, 2000.0,
                                         speeds=(3.0, 8.0), each=8)
        alone = ohduck.drift_fallback(self.vehicle, self.settings, cases[1:], 2000.0,
                                      speeds=(8.0,), each=8)
        self.assertEqual(len(together), 2)
        slow, fast = together[1]["Rocket"]
        self.assertGreater(fast[1], 2 * slow[1])
        self.assertGreater(together[1]["Rocket"][1][1], together[0]["Rocket"][1][1])
        self.assertAlmostEqual(alone[0]["Rocket"][0][1], fast[1], delta=0.1 * fast[1])


class Maps(unittest.TestCase):
    def record(self, east, north):
        runs = len(east) + 1
        land = np.full((runs, 1, 5), np.nan, np.float32)
        land[1:, 0, 0], land[1:, 0, 1] = east, north
        land[1:, 0, 2:4] = 100.0, 6.0
        return ohduck.Record(("Rocket",), {"land": land, "apogee": np.zeros(runs)})

    def test_areas_hold_their_share_of_where_it_could_be(self):
        rng = np.random.default_rng(1)
        spot = searchmap.spot(self.record(rng.normal(300, 80, 1500), rng.normal(-100, 50, 1500)),
                              0, SITE)
        east, north = rng.normal(300, 80, 4000), rng.normal(-100, 50, 4000)
        for share in searchmap.LEVELS:
            held = np.mean([searchmap.inside(spot, e, n, share) for e, n in zip(east, north)])
            self.assertAlmostEqual(held, share, delta=0.06)
        self.assertLess(math.hypot(spot.mode[0] - 300, spot.mode[1] + 100), 40)
        self.assertAlmostEqual(spot.areas[0.5], 2 * math.log(2) * math.pi * 80 * 50,
                               delta=0.25 * 17000)

    def test_two_groups_stay_apart_and_squares_are_ranked(self):
        rng = np.random.default_rng(2)
        east = np.concatenate([rng.normal(0, 20, 300), rng.normal(900, 20, 100)])
        spot = searchmap.spot(self.record(east, rng.normal(0, 20, 400)), 0, SITE)
        self.assertGreaterEqual(len(spot.outlines[0.8]), 2)
        self.assertFalse(searchmap.inside(spot, 450.0, 0.0, 0.95))
        shares = [q.share for q in spot.squares]
        self.assertEqual(shares, sorted(shares, reverse=True))
        self.assertTrue(spot.squares[0].reference.startswith("SK "))


class Seen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.args, cls.vehicle, cls.settings = design("starter_G80T")
        cls.planned = case_of(cls.vehicle, "planned")
        cls.record = ohduck.study(cls.vehicle, cls.settings, cls.planned, 249)
        cls.truths = ohduck.study(cls.vehicle, cls.settings, cls.planned, 200, tag=77)

    def observed(self, truth, rng):
        """What might be seen of a flight, with the errors the observations allow for."""
        record = self.truths
        apogee = evidence.Observation("apogee", float(record["apogee"][truth]))
        landing = evidence.Observation("landing_time", float(record["land"][truth, 0, 2]))
        for item in (apogee, landing):
            item.value += rng.normal(0, item.default_spread())
        return [apogee, landing]

    def test_calibration_the_80_percent_area_holds_about_80_percent(self):
        spot = searchmap.spot(self.record, 0, SITE)
        ok, east, north = self.truths.landed(0)
        held = np.mean([searchmap.inside(spot, e, n) for e, n in zip(east[ok], north[ok])])
        self.assertGreater(held, 0.72)
        self.assertLess(held, 0.9)
        rng = np.random.default_rng(5)
        seen = []
        for truth in range(1, 61):
            weights = evidence.weigh(self.record, self.observed(truth, rng))
            narrowed = searchmap.spot(self.record, 0, SITE, weights)
            seen.append(searchmap.inside(narrowed, float(east[truth]), float(north[truth])))
        self.assertGreater(np.mean(seen), 0.68)

    def test_runs_that_match_count_for_more(self):
        high = float(np.percentile(self.record["apogee"][1:], 90))
        weights = evidence.weigh(self.record, [evidence.Observation("apogee", high, spread=3.0)])
        self.assertEqual(weights[0], 0.0)
        self.assertAlmostEqual(float(weights.sum()), 1.0)
        self.assertAlmostEqual(float(np.sum(weights * self.record["apogee"])), high, delta=8)
        self.assertLess(evidence.worth(weights), 150)
        self.assertEqual(evidence.doubts(self.record, [evidence.Observation("apogee", high)]), [])
        self.assertTrue(evidence.doubts(self.record, [evidence.Observation("apogee", 3 * high)]))

    def test_extra_runs_near_the_matches_keep_the_same_answer(self):
        ok, east, north = self.record.landed(0)
        target = (float(np.percentile(east[ok], 85)), float(np.percentile(north[ok], 50)))
        seen = [evidence.Observation("found", east=target[0], north=target[1], spread=40.0)]
        before = evidence.weigh(self.record, seen)
        record, after = evidence.more(self.vehicle, self.settings, self.planned, self.record, seen,
                                      runs=250)
        self.assertGreater(evidence.worth(after), 1.5 * evidence.worth(before))
        for column, where in ((0, target[0]), (1, target[1])):
            mean = float(np.nansum(after * record["land"][:, 0, column]))
            self.assertAlmostEqual(mean, where, delta=40)

    def test_what_would_narrow_it_down_leaves_out_the_part_it_finds(self):
        _, vehicle, settings = design("dual_deploy_K1100T")
        record = ohduck.study(vehicle, settings, case_of(vehicle, "cord"), 99)
        weights = np.ones(record.runs)
        weights[0] = 0.0
        ranked = evidence.suggest(record, [], weights / weights.sum())
        kinds = {kind for kind, _, _ in ranked}
        self.assertIn("found", kinds)
        nose = len(record.bodies) - 1
        found = next(left for kind, body, left in ranked if kind == "found" and body == nose)
        self.assertGreater(found, 0.3)  # the rocket's area, not the nose's, is what is left

    def test_the_wind_a_find_points_to_is_remembered_for_the_site(self):
        self.assertIsNone(evidence.learned_bias((0.0, 0.0)))
        evidence.remember_bias((0.0, 0.0), (1.0, 10.0), "one")
        evidence.remember_bias((0.0, 0.0), (2.0, 20.0), "two")
        evidence.remember_bias((0.0, 0.0), (3.0, 30.0), "two")  # the same flight saved again
        speed, turn, count = evidence.learned_bias((0.0, 0.0))
        self.assertEqual(count, 2)
        # the mean of 1 and 3 m/s, held back by half while there are only two
        self.assertAlmostEqual(speed, 1.0)
        self.assertAlmostEqual(turn, 10.0)


class Positions(unittest.TestCase):
    def test_typed_positions(self):
        self.assertAlmostEqual(searchday.parse_position("450 m 090", None)[0], 450.0)
        east, north = searchday.parse_position("1.2 km north-east", None)
        self.assertAlmostEqual(east, north)
        east, north = searchday.parse_position(searchday.position_text(SITE, 300.0, -200.0), SITE)
        self.assertAlmostEqual(east, 300.0, delta=10)
        self.assertAlmostEqual(north, -200.0, delta=10)
        for text, why in (("somewhere", "not a latitude"), ("500 m up", "compass bearing"),
                          ("51.0, 0.0", "km from the pad"), ("", "give a grid reference")):
            with self.assertRaisesRegex(ValueError, why):
                searchday.parse_position(text, SITE)
        with self.assertRaisesRegex(ValueError, "launch site is not set"):
            searchday.parse_position("SK 32 07", None)


class Pack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        args, vehicle, settings = design("starter_G80T")
        cls.out = os.path.join(cls.folder.name, "search_pack")
        cls.lines = []
        cls.page = searchpack.build(vehicle, settings, cls.out, "starter", 40,
                                    "2026-07-12 13:00 UTC", Source.of(args), cls.lines.append,
                                    heights=flat, post=empty_map)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def read(self, name):
        with open(os.path.join(self.out, name), encoding="utf-8") as handle:
            return handle.read()

    def test_the_page_needs_no_network(self):
        text = self.read(searchpack.PAGE)
        for word in ('src="http', "src='http", 'href="http', "url(http", "fetch(", "<link "):
            self.assertNotIn(word, text)
        for words in ("Nothing opened: falls nose first", "Shock cord broke",
                      "If the wind on the day is not the forecast", offlinepage.CAVEATS[0]):
            self.assertIn(words, text)

    def test_kml_and_gpx_are_well_formed(self):
        for name in (searchpack.KML, searchpack.GPX):
            root = ElementTree.fromstring(self.read(name).encode())
            self.assertGreater(len(list(root.iter())), 20)

    def test_opens_again_and_searches(self):
        search = searchday.Search.from_pack(self.out)
        self.assertEqual([c.key for c in search.cases],
                         ["planned", "cord", "ballistic-nose", "ballistic-tumble"])
        self.assertEqual(search.preset().key, "planned")
        planned = search.spots[0]
        search.marks = {"deploy:0": ohduck.Mark(ohduck.FAILED)}
        self.assertIsNotNone(search.pack_record())  # nose first and tumbling, from the pack
        search.fly()
        self.assertEqual(search.record.runs, 81)
        self.assertLess(search.spots[0].distance, planned.distance)
        self.assertIn("did not open", search.case().name)
        run = search.record.runs - 3
        truth = search.record["land"][run, 0]
        search.anchor = ("liftoff", 100.0)  # a clock that started 100 s early
        search.observations = [{"kind": "landing_time", "value": float(truth[2]) + 100.0,
                                "spread": 1.0}]
        search.reweigh()
        self.assertAlmostEqual(float(np.sum(search.weights * search.record["land"][:, 0, 2])),
                               float(truth[2]), delta=3)
        flight = search.best_flight()
        best = search.best_run()
        self.assertAlmostEqual(float(flight.t[-1]), float(search.record["land"][best, 0, 2]),
                               delta=1.0)
        away = flight.pos[-1][:2] - search.record["land"][best, 0, :2]
        self.assertLess(float(math.hypot(*away)), 3.0)

    def test_export_and_incident_record(self):
        search = searchday.Search.from_pack(self.out)
        search.observations = [{"kind": "found", "body": 0, "east": 120.0, "north": 5.0}]
        search.reweigh()
        folder = search.save_incident(self.folder.name)
        self.assertEqual(sorted(os.listdir(folder)),
                         sorted([searchpack.PAGE, searchpack.KML, searchpack.GPX,
                                 "incident.json"]))
        with open(os.path.join(folder, "incident.json"), encoding="utf-8") as handle:
            record = json.load(handle)
        self.assertEqual(record["found"][0]["part"], "Rocket")
        self.assertTrue(record["found"][0]["grid"].startswith("SK "))
        self.assertIsNotNone(record["wind_correction"])
        self.assertIsNotNone(evidence.learned_bias(search.site))


class Detail(unittest.TestCase):
    """How many runs are flown, from fast to detailed."""

    def test_the_fast_end_flies_the_standard_runs(self):
        self.assertEqual(ohduck.detail_level(None), ohduck.STANDARD_DETAIL)
        self.assertEqual(ohduck.STANDARD_DETAIL, 1)
        for stages, live, extra, pack in ((1, 249, 499, 400), (2, 149, 249, 300),
                                          (3, 99, 199, 200)):
            for detail in (None, 1):
                self.assertEqual(searchday.live_runs(stages, detail), (live, extra))
                self.assertEqual(searchpack.runs_for(SimpleNamespace(n_stages=stages),
                                                     detail=detail), pack)
        self.assertEqual(searchpack.drift_each(), searchpack.DRIFT_EACH)

    def test_each_level_flies_more(self):
        one = SimpleNamespace(n_stages=1)
        self.assertEqual([searchpack.runs_for(one, detail=level) for level in range(1, 5)],
                         [400, 800, 1600, 3200])
        self.assertEqual([searchday.live_runs(1, level)[0] for level in range(1, 5)],
                         [249, 498, 996, 1992])
        self.assertEqual(searchpack.drift_each(4), 8 * searchpack.DRIFT_EACH)
        self.assertEqual(searchpack.runs_for(one, 60, detail=4), 60)  # an exact number wins

    def test_a_level_not_on_offer_is_brought_in(self):
        self.assertEqual(ohduck.detail_level(0), 1)
        self.assertEqual(ohduck.detail_level(9), len(ohduck.DETAIL))
        self.assertEqual(ohduck.detail_level("3"), 3)
        self.assertEqual(ohduck.detail_level("lots"), ohduck.STANDARD_DETAIL)

    def test_a_search_flies_again_when_the_detail_changes(self):
        _, vehicle, settings = design("starter_G80T")
        search = searchday.Search("starter", vehicle, settings)
        self.assertEqual((search.detail, search.runs, search.extra_runs), (1, 249, 499))
        before = search.flight_key()
        search.set_detail(3)
        self.assertEqual((search.runs, search.extra_runs), (996, 1996))
        self.assertNotEqual(search.flight_key(), before)
        self.assertEqual(search.snapshot().runs, 996)
        made = searchday.Search("starter", vehicle, settings, detail=2)
        self.assertEqual(made.runs, 498)

    def test_the_command_line_passes_it_to_the_pack(self):
        parse = cli.build_parser().parse_args
        self.assertIsNone(parse(["x.ork"]).search_detail)
        with contextlib.redirect_stderr(io.StringIO()):
            for wrong in ("0", str(len(ohduck.DETAIL) + 1)):
                with self.assertRaises(SystemExit):
                    parse(["x.ork", "--search-detail", wrong])
        args = parse(["x.ork", "--search-pack", "--search-detail", "3"])
        given = {}

        def build(*arguments, **options):
            given.update(options, runs=arguments[4])
            return "page.html"

        with mock.patch.object(searchpack, "build", build):
            with contextlib.redirect_stdout(io.StringIO()):
                cli.ohduck_maps(args, None, None, CONFIG.name, "x", None, None, None)
        self.assertEqual((given["detail"], given["runs"]), (3, None))


class Window(unittest.TestCase):
    """The parts of the OhDuck tab that need no screen."""

    def test_the_site_and_time_given_on_the_tab_replace_the_simulate_tab_s(self):
        from clusterduck.gui import ohduck_tab

        arguments = ["d.ork", "--lat=1", "--lon=2", "--search-pack", "--study-too", "--out=o"]
        self.assertEqual(ohduck_tab.with_site(arguments, ohduck_tab.DESIGN_SITE), arguments)
        chosen = ohduck_tab.with_site(arguments, "SARA, Fairlie Moor, Ayrshire")
        self.assertIn("--site=sara", chosen)
        self.assertNotIn("--lat=1", chosen)
        typed = ohduck_tab.with_site(arguments, "NS 235 517")
        self.assertTrue(any(a.startswith("--lat=55.72") for a in typed))
        now = datetime.datetime(2026, 7, 1, 12, 0)
        found = ohduck_tab.search_arguments(arguments, {"weather": "auto"}, "2026-07-12 13:00",
                                            False, now)
        self.assertIn("--weather-source=forecast", found)
        self.assertNotIn("--search-pack", found)
        past = ohduck_tab.search_arguments(arguments, {}, "2026-06-01 13:00", False, now)
        self.assertIn("--weather-source=past", past)
        pack = ohduck_tab.search_arguments(arguments, {}, "2026-07-12 13:00", True, now)
        self.assertEqual(pack.count("--search-pack"), 1)
        self.assertNotIn("--study-too", pack)
        self.assertNotIn("--weather=advanced", pack)  # the pack picks the ensemble itself

    def test_the_simulate_tab_tick_makes_a_pack_after_the_study(self):
        from clusterduck.gui import jobs

        form = jobs.default_form()
        form["search_pack"] = True
        args = jobs.parse_options(jobs.run_arguments("d.ork", [], form, "out"))
        self.assertTrue(args.search_pack and args.study_too)

    def test_the_tab_s_detail_goes_to_the_job_but_not_into_a_settings_file(self):
        from clusterduck.gui import jobs, ohduck_tab, saved

        form = jobs.default_form()
        for standard in (None, ohduck.STANDARD_DETAIL):
            form["search_detail"] = standard
            arguments = jobs.run_arguments("d.ork", [], form, "out")
            self.assertFalse([a for a in arguments if a.startswith("--search-detail")])
        form["search_detail"] = 4
        arguments = ohduck_tab.search_arguments(jobs.run_arguments("d.ork", [], form, "out"),
                                                form, "", True)
        self.assertEqual(jobs.parse_options(arguments).search_detail, 4)
        self.assertNotIn("search_detail", saved.settings_of(form))

    def test_runs_in_two_figures(self):
        from clusterduck.gui.ohduck_tab import about

        self.assertEqual([about(n) for n in (99, 149, 249, 498, 996, 1992)],
                         ["99", "150", "250", "500", "1,000", "2,000"])


if __name__ == "__main__":
    unittest.main()
