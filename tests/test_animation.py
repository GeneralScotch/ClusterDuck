"""The data behind the animation: what a study saves, which run is picked, and the frames and
events of that run flown again.  Run with:  python -m unittest discover tests"""

import contextlib
import io
import os
import re
import sys
import tempfile
import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clusterduck import animation, cli, files, flight, replay  # noqa: E402
from clusterduck.montecarlo import Settings, draw_inputs, run_study  # noqa: E402
from clusterduck.motors import load_library, resolve_motors  # noqa: E402
from clusterduck.ork import load_rocket  # noqa: E402
from clusterduck.report import unacceptable  # noqa: E402
from clusterduck.vehicle import Vehicle  # noqa: E402
from clusterduck.weather import Advanced, Level, Multilayer, Profile, make_field  # noqa: E402
from test_boosters import assembly, core_text  # noqa: E402
from test_clusterduck import CURVE, QUIET  # noqa: E402
from test_staging import two_stage_text  # noqa: E402

SCATTER = dict(ignition_sigma=0.02, impulse_sigma=0.03, burn_sigma=0.03, noise_sigma=0.05,
               wind=3.0, wind_sigma=1.0, wind_dir_sigma=20.0, turbulence=0.1,
               separation_sigma=0.05)

_folder = tempfile.TemporaryDirectory()


def tearDownModule():
    _folder.cleanup()


def written(text, name):
    path = os.path.join(_folder.name, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def studied(path, **extra):
    """A study of a design, and what it would save to have its runs flown again."""
    rocket = load_rocket(path)
    vehicle = Vehicle(rocket, resolve_motors(rocket.slots, load_library([CURVE], []),
                                             rocket.warnings))
    study = run_study(vehicle, Settings(**{**QUIET, "descent": True, **extra}))
    with open(path, "rb") as handle:
        source = replay.Source(handle.read())
    return study, replay.Replay.from_study(source, vehicle, study, unacceptable(study))


def flown(saved, run=None, progress=None):
    choice = replay.pick_run(saved)
    if run is not None:
        choice = replace(choice, run=run)
    return animation.record(saved, choice, progress)


def kinds(result, body=None):
    return [e["kind"] for e in result.events if body is None or e["body"] == body]


class TwoStages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = written(two_stage_text(), "two.ork")
        cls.study, cls.saved = studied(path, runs=12, seed=3, batch=5, **SCATTER)
        cls.flight = flown(cls.saved, 7)

    def test_a_run_flown_again_is_the_run_of_the_study(self):
        info = self.study.info
        for run in (0, 4, 7, 12):  # in different batches
            with self.subTest(run=run):
                result = flown(self.saved, run)
                self.assertEqual(result.warnings, [])
                np.testing.assert_allclose(result.pos[-1, :2],
                                           (info["land_east"][run], info["land_north"][run]),
                                           atol=0.01)
                self.assertAlmostEqual(float(result.pos[:, 2].max()), info["apogee"][run],
                                       delta=0.1)
                lands = [e["t"] for e in result.events if e["kind"] == "landing" and not e["body"]]
                self.assertAlmostEqual(lands[0], info["land_time"][run], places=6)

    def test_it_lands_on_ground_that_is_not_at_the_pads_height(self):
        class Slope:  # rises 0.05 m for every metre east, and so is below the pad to the west
            @staticmethod
            def height(east, north):
                return 0.05 * np.asarray(east, float) + 0.0 * np.asarray(north, float)

        choice = replace(replay.pick_run(self.saved), run=7)
        result = animation.record(self.saved, choice, ground=Slope)
        east, height = result.pos[-1, 0], result.pos[-1, 2]
        self.assertGreater(abs(east), 10.0)  # drifted far enough for the slope to matter
        self.assertAlmostEqual(height, 0.05 * east, places=3)
        landed = result.drop_state == animation.LANDED  # a part that landed is on the ground too
        self.assertTrue(landed.any())
        for k, frame in zip(*np.nonzero(landed)):
            part = result.drop_pos[k, frame]
            self.assertAlmostEqual(float(part[2]), 0.05 * float(part[0]), places=3)

    def test_the_events_of_both_stages_are_listed_in_order(self):
        events = self.flight.events
        times = [e["t"] for e in events]
        self.assertEqual(times, sorted(times))
        for kind in ("ignition", "rail", "burnout", "separation", "apogee", "deploy", "landing"):
            self.assertIn(kind, kinds(self.flight))
        self.assertEqual(kinds(self.flight).count("ignition"), 2)  # booster, then the air-start
        self.assertEqual([e["text"] for e in events if e["kind"] == "separation"],
                         ["Booster separates"])
        for body in (0, 1):  # the sustainer and the booster each open a parachute and land
            self.assertIn("deploy", kinds(self.flight, body))
            self.assertIn("landing", kinds(self.flight, body))
        self.assertEqual(sorted(e["text"].split(" opens")[0] for e in events
                                if e["kind"] == "deploy"), ["Booster chute", "Sustainer chute"])
        self.assertNotIn("tumble", kinds(self.flight))  # stable, and its chute opens at apogee
        info, run = self.study.info, 7
        when = [e["t"] for e in events if e["kind"] == "separation"][0]
        self.assertAlmostEqual(when, info["sep_time"][run, 0], places=6)

    def test_the_frames_follow_the_flight(self):
        f = self.flight
        self.assertEqual(f.t[0], 0.0)
        self.assertTrue(np.all(np.diff(f.t) > 0))
        self.assertEqual((f.state[0], f.state[-1]), (animation.RAIL, animation.LANDED))
        self.assertIn(animation.CANOPY, f.state)
        self.assertEqual((f.mask[0], f.mask[-1]), (3, 1))
        self.assertGreater(f.thrust[:, 1].max(), 5.0)
        self.assertEqual(float(f.thrust[-1].sum()), 0.0)
        left = f.mask == 1
        self.assertTrue(np.all(f.thrust[left, 1] == 0.0))  # the booster's motor went with it
        part = f.drop_state[0]
        self.assertTrue(np.all((part == animation.ABOARD) == ~left))
        self.assertEqual(part[-1], animation.LANDED)
        self.assertTrue(np.all(np.isnan(f.drop_pos[0][~left])))
        self.assertTrue(np.all(np.isfinite(f.drop_pos[0][left])))
        self.assertEqual(int(f.drop_members[0]), 2)
        first = np.flatnonzero(left)[0]
        self.assertLess(np.linalg.norm(f.drop_pos[0][first] - f.pos[first]), 1.0)
        self.assertEqual(f.drop_pos.shape, (1, len(f.t), 3))
        self.assertEqual(f.deployed.shape, (len(f.t), 2))
        self.assertTrue(f.deployed[-1, 0] and not f.deployed[-1, 1])  # its own chute only
        self.assertTrue(f.drop_deployed[0, -1, 1] and not f.drop_deployed[0, -1, 0])

    def test_the_rocket_does_not_jump_when_a_stage_leaves(self):
        f = self.flight
        moved = np.linalg.norm(np.diff(f.origin.astype(float), axis=0), axis=1)
        speed = np.linalg.norm(f.vel, axis=1)
        allowed = np.maximum(speed[:-1], speed[1:]) * np.diff(f.t) + 0.1
        self.assertTrue(np.all(moved <= allowed), float((moved - allowed).max()))

    def test_progress_is_told(self):
        said = []
        flown(self.saved, 7, said.append)
        self.assertGreater(len(said), 5)
        self.assertEqual(said, sorted(said))
        self.assertLess(said[-1], 1.0)

    def test_the_facts_for_drawing_are_kept(self):
        meta = self.flight.meta
        self.assertEqual([s["name"] for s in meta["stages"]], ["Sustainer", "Booster"])
        self.assertEqual([m["stage"] for m in meta["motors"]], [0, 1])
        self.assertEqual([d["kind"] for d in meta["devices"]], ["parachute", "parachute"])
        self.assertFalse(meta["descent_added"])
        self.assertEqual(meta["run"], 7)

    def test_what_a_study_saves_is_read_back(self):
        path = os.path.join(_folder.name, "two_replay.npz")
        self.saved.save(path, "abc")
        again = replay.Replay.load(path, "abc")
        self.assertEqual(again.settings, self.saved.settings)
        self.assertEqual(again.source, self.saved.source)
        self.assertEqual(sorted(again.runs), sorted(self.saved.runs))
        for name, values in self.saved.runs.items():
            np.testing.assert_array_equal(again.runs[name], values)
        for ours, theirs in zip(again.curves, self.saved.curves):
            np.testing.assert_array_equal(ours.f, theirs.f)
            self.assertEqual(ours.designation, theirs.designation)
        vehicle = again.vehicle()
        self.assertEqual((vehicle.n_motors, vehicle.n_stages), (2, 2))
        np.testing.assert_array_equal(draw_inputs(vehicle, again.settings).ignition,
                                      self.study.inputs.ignition)
        with self.assertRaisesRegex(ValueError, "another report"):
            replay.Replay.load(path, "xyz")
        self.assertEqual(flown(again, 7).events, self.flight.events)

    def test_an_animation_is_read_back(self):
        path = os.path.join(_folder.name, "two_animation.npz")
        self.flight.save(path, "abc")
        again = animation.Animation.load(path, "abc")
        self.assertEqual(again.events, self.flight.events)
        self.assertEqual(again.meta, self.flight.meta)
        self.assertEqual(again.choice["run"], 7)
        for name in ("t", "origin", "quat", "thrust", "drop_pos", "drop_state"):
            np.testing.assert_array_equal(getattr(again, name), getattr(self.flight, name))
        self.assertFalse(os.path.exists(path + ".part"))
        with self.assertRaisesRegex(ValueError, "another report"):
            animation.Animation.load(path, "xyz")

    def test_a_difference_from_the_report_is_said(self):
        runs = {name: values.copy() for name, values in self.saved.runs.items()}
        runs["apogee"][7] += 40.0
        result = flown(replace(self.saved, runs=runs), 7)
        self.assertIn("differs from run 7", result.warnings[0])
        self.assertTrue(any(w.startswith("apogee:") for w in result.warnings[1:]))


class SideBoosters(unittest.TestCase):
    def fly(self, sets, name, **extra):
        study, saved = studied(written(core_text(sets), name), runs=4, seed=2, wind=3.0, **extra)
        return study, flown(saved)

    def test_two_boosters_of_their_own_leave_and_land_separately(self):
        sets = (assembly(count=1, angle=0.0, parts="left")
                + assembly(count=1, angle=180.0, parts="right"))
        study, f = self.fly(sets, "pair.ork", separation_sigma=0.05)
        self.assertEqual(f.warnings, [])
        self.assertEqual(f.drop_pos.shape[0], 2)
        self.assertEqual([int(v) for v in f.drop_members], [2, 4])
        self.assertEqual(sorted(e["text"] for e in f.events if e["kind"] == "separation"),
                         ["Left separates", "Right separates"])
        for body in (1, 2):
            self.assertIn("landing", kinds(f, body))
        self.assertTrue(np.all(f.drop_state[:, -1] == animation.LANDED))
        self.assertEqual(len([e for e in f.events if e["kind"] == "ignition"]), 3)
        # a booster has no fins: it is said to tumble when the simulation says it started to
        tumbles = {e["body"]: e for e in f.events if e["kind"] == "tumble"}
        self.assertEqual(sorted(e["text"] for e in tumbles.values()),
                         ["Left starts to tumble", "Right starts to tumble"])
        for body, event in tumbles.items():
            self.assertAlmostEqual(event["t"],
                                   study.info["drop_tumble_time"][f.meta["run"], body - 1])
        self.assertIn(animation.FLYING, f.drop_state[0])
        self.assertIn(animation.TUMBLING, f.drop_state[0])

    def test_the_copies_of_one_set_leave_as_one(self):
        study, f = self.fly(assembly(count=2), "set.ork")
        self.assertEqual(f.warnings, [])
        self.assertEqual(f.drop_pos.shape[0], 1)
        self.assertEqual([e["text"] for e in f.events if e["kind"] == "separation"],
                         ["Boosters (x2) separates"])
        ignitions = [e for e in f.events if e["kind"] == "ignition"]
        self.assertEqual(sorted(len(e["motors"]) for e in ignitions), [1, 2])


class OtherFlights(unittest.TestCase):
    def test_a_study_that_stopped_at_apogee_still_shows_the_way_down(self):
        study, saved = studied(written(two_stage_text(), "up.ork"), runs=4, seed=5, wind=3.0,
                               descent=False)
        self.assertNotIn("land_east", saved.runs)
        f = flown(saved)
        self.assertEqual(f.warnings, [])
        self.assertTrue(f.meta["descent_added"])
        self.assertIn("deploy", kinds(f))
        self.assertIn("landing", kinds(f))
        self.assertAlmostEqual(float(f.pos[:, 2].max()), study.info["apogee"][f.meta["run"]],
                               delta=0.5)

    def test_a_motor_that_does_not_light_is_listed(self):
        study, saved = studied(written(two_stage_text(), "dud.ork"), runs=3, seed=1,
                               force_fail=(1,))
        f = flown(saved)
        failed = [e for e in f.events if e["kind"] == "failed"]
        self.assertEqual([e["text"] for e in failed], ["Sustainer: motor 1 does not light"])
        self.assertGreater(failed[0]["t"], 1.0)  # when it was due, not at lift-off
        self.assertNotIn(0, [e["stage"] for e in f.events if e["kind"] == "ignition"])

    def test_an_air_start_held_off_by_the_tilt_limit_is_listed(self):
        study, saved = studied(written(two_stage_text(), "held.ork"), runs=3, seed=1,
                               rail_angle=12.0, airstart_max_tilt=5.0)
        f = flown(saved)
        held = [e for e in f.events if e["kind"] == "held"]
        self.assertEqual(len(held), 1)
        self.assertRegex(held[0]["text"], r"^Sustainer: motor 1 is not lit: .*tilted \d+ deg")

    def test_a_rocket_without_parachutes_comes_down_all_the_same(self):
        bare = re.sub(r"<parachute>.*?</parachute>", "", two_stage_text(), flags=re.S)
        study, saved = studied(written(bare, "bare.ork"), runs=3, seed=1, descent=False)
        f = flown(saved)
        self.assertEqual(f.warnings, [])
        self.assertEqual(f.deployed.shape[1], 0)
        self.assertNotIn(animation.CANOPY, f.state)
        self.assertEqual(kinds(f).count("landing"), 2)

    def test_a_rocket_that_never_leaves_the_rail(self):
        study, saved = studied(written(two_stage_text(), "stuck.ork"), runs=3, seed=1,
                               force_fail=(2,))
        f = flown(saved)
        self.assertEqual(f.warnings, [])
        self.assertEqual((f.state[0], f.state[-1]), (animation.RAIL, animation.ENDED))
        self.assertEqual(f.events[-1]["text"], "The rocket never leaves the rail")
        self.assertNotIn("rail", kinds(f))

    def test_a_single_stage_has_no_other_bodies(self):
        from test_clusterduck import DEMO
        study, saved = studied(DEMO, runs=3, seed=2, descent=True)
        f = flown(saved)
        self.assertEqual(f.drop_pos.shape, (0, len(f.t), 3))
        self.assertEqual(f.warnings, [])
        self.assertTrue(all(e["body"] == 0 for e in f.events))
        self.assertIn("3 motors ignite", [e["text"] for e in f.events])
        self.assertNotIn("separation", kinds(f))


class NoCue(unittest.TestCase):
    def test_a_dud_whose_cue_never_came_is_listed_when_that_was_held_off(self):
        # three stages: the middle one is held at 2 s, so its ejection charge never fires, and
        # the top one, waiting for that charge, had failed anyway
        vehicle = SimpleNamespace(
            motor_stage=np.array([0, 1, 2]), stage_parent=[None, 0, 1], n_stages=3, n_motors=3,
            rocket=SimpleNamespace(slots=[SimpleNamespace(ignition_delay=0.5)] * 3))
        batch = SimpleNamespace(
            kind=np.array([flight.BELOW_EJECTION, flight.BELOW_BURNOUT, flight.PAD]),
            lit=np.array([[False, True, True]]), ignition=np.array([[np.inf, 2.0, 0.0]]),
            ends=np.array([[np.inf, 3.0, 1.5]]), charge_stage=np.array([[np.inf] * 3]))
        self.assertEqual(animation._due(vehicle, batch, 0, 0), 2.0)


class Picking(unittest.TestCase):
    def runs(self, apogee, **extra):
        n = len(apogee)
        out = {"failed": np.zeros(n, bool), "lit": np.ones((n, 2), bool), "held": np.zeros(n),
               "status": np.ones(n, int), "apogee": np.asarray(apogee, float),
               "end_time": np.full(n, 10.0), "end_east": np.zeros(n), "end_north": np.zeros(n)}
        out.update(extra)
        return replay.Replay(None, [], None, out)

    def test_the_run_nearest_the_medians_is_picked_and_the_nominal_run_is_not(self):
        picked = replay.pick_run(self.runs([500, 480, 530, 499, 510, 470]))
        self.assertEqual(picked.run, 3)  # run 0 is the nominal flight
        self.assertEqual((picked.runs, picked.flew, picked.typical), (5, 5, 5))
        self.assertEqual(picked.medians["apogee"], 499.0)

    def test_failed_runs_are_left_out(self):
        saved = self.runs([500, 300, 301, 600, 610, 620],
                          failed=np.array([False, True, True, False, False, False]))
        picked = replay.pick_run(saved)
        self.assertEqual((picked.run, picked.flew), (4, 3))

    def test_a_run_with_the_usual_events_is_picked(self):
        lit = np.ones((6, 2), bool)
        lit[3, 1] = False  # the run on the median has a motor out
        picked = replay.pick_run(self.runs([500, 480, 530, 500, 510, 470], lit=lit))
        self.assertNotEqual(picked.run, 3)
        self.assertEqual(picked.typical, 4)

    def test_the_landing_point_counts(self):
        east = np.array([0.0, 100.0, 5.0, 300.0, 110.0, 90.0])
        picked = replay.pick_run(self.runs(np.full(6, 500.0), land_east=east,
                                           land_north=np.zeros(6)))
        self.assertEqual(picked.run, 1)

    def test_a_study_where_every_run_failed_still_has_one(self):
        saved = self.runs([5, 5, 5], failed=np.ones(3, bool), status=np.full(3, 4))
        self.assertIn(replay.pick_run(saved).run, (1, 2))


class Weather(unittest.TestCase):
    def check(self, weather):
        settings = Settings(runs=3, weather=weather, wind_sigma=1.0, turbulence=0.1,
                            site=(52.25, -0.09), force_fail=(2,))
        empty = replay.Replay(replay.Source(b"x", "1", "D12", 0.4, 0.3, 0.6, False), [], settings,
                              {"status": np.zeros(4)})
        path = os.path.join(_folder.name, f"{weather.name}.npz")
        empty.save(path, "t")
        again = replay.Replay.load(path, "t")
        self.assertEqual(again.source, empty.source)
        self.assertEqual((again.settings.site, again.settings.force_fail), ((52.25, -0.09), (2,)))
        from test_clusterduck import demo_vehicle
        inputs = draw_inputs(demo_vehicle(), settings)
        ids = np.arange(4)
        ours = make_field(again.settings, inputs, ids)
        theirs = make_field(settings, inputs, ids)
        for height in (0.0, 150.0, 900.0):
            at = np.full(4, height)
            np.testing.assert_array_equal(ours.wind(2.0, at), theirs.wind(2.0, at))
            np.testing.assert_array_equal(ours.atmosphere(at)[0], theirs.atmosphere(at)[0])

    def test_multilayer_weather_is_saved_whole(self):
        self.check(Multilayer((Level(0, 3, 270, 0.5), Level(500, 8, 300, 1.0)), "agl", 280.0,
                              99000.0, "test"))

    def test_advanced_weather_is_saved_whole(self):
        height = [0.0, 500.0, 2000.0]
        profiles = tuple(Profile(height, [285, 282, 272], [101000, 95000, 79000],
                                 [east, 2 * east, 3 * east], [1, 1, 1], f"member {east}")
                         for east in (2.0, 4.0))
        self.check(Advanced(profiles, "test", "yesterday"))


class OnTheCommandLine(unittest.TestCase):
    def test_a_study_run_from_the_command_line_can_be_animated(self):
        design = written(two_stage_text(), "cli.ork")
        out = os.path.join(_folder.name, "report")
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main([design, "--motors", CURVE, "--no-motor-database", "--runs", "4",
                      "--no-breakdown", "--wind", "3", "--out", out])
        self.assertTrue(os.path.isfile(os.path.join(out, replay.FILE)))
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(cli.main(["--animate", out]), 0)
        self.assertIn("Animating:", said.getvalue())
        self.assertIn("Animation:", said.getvalue())
        report = files.parse_report(os.path.join(out, "report.html"))
        result = report.animation()
        self.assertEqual(result.warnings, [])
        self.assertIn("landing", kinds(result))

        # the design may change or go: the report holds its own copy
        os.remove(design)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--animate", os.path.join(out, "report.html")]), 0)

        os.remove(os.path.join(out, replay.FILE))  # a report from before this was saved
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(SystemExit, "run the study again"):
                cli.main(["--animate", out])

    def test_a_folder_without_a_report_is_refused(self):
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(SystemExit, "no report"):
                cli.main(["--animate", os.path.join(_folder.name, "nowhere")])


if __name__ == "__main__":
    unittest.main()
