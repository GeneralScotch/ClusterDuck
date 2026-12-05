"""Physics and parsing checks.  Run with:  python -m unittest discover tests"""

import math
import os
import sys
import tempfile
import unittest
import zipfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from clusterduck.montecarlo import Settings, run_study  # noqa: E402
from clusterduck.motors import load_library, resolve_motors  # noqa: E402
from clusterduck.ork import load_rocket  # noqa: E402
from clusterduck.rocket import BodySegment, FinSet, make_profile  # noqa: E402
from clusterduck.vehicle import Vehicle  # noqa: E402

DEMO = os.path.join(ROOT, "examples", "demo_cluster.ork")
CURVE = os.path.join(ROOT, "examples", "demo_D12_approx.eng")

QUIET = dict(ignition_sigma=0.0, impulse_sigma=0.0, burn_sigma=0.0, noise_sigma=0.0, wind=0.0)


def demo_vehicle(path=DEMO):
    rocket = load_rocket(path)
    return Vehicle(rocket, resolve_motors(rocket.slots, load_library([CURVE], []), rocket.warnings))


def edited_demo(folder, *replacements):
    """A copy of the demo design with some of its text replaced."""
    with open(DEMO, encoding="utf-8") as handle:
        text = handle.read()
    for old, new in replacements:
        assert old in text, old
        text = text.replace(old, new)
    path = os.path.join(folder, "edited.ork")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def saved_simulation(columns, values):
    """The replacement that gives the demo an up-to-date simulation with one data point."""
    return ("<simulations/>",
            "<simulations><simulation status=\"uptodate\"><conditions>"
            "<configid>7c1d2f0a-3b4e-4c55-9a21-5d0e8f6b1a90</configid></conditions>"
            f"<flightdata><databranch types=\"{columns}\"><datapoint>{values}</datapoint>"
            "</databranch></flightdata></simulation></simulations>")


class Geometry(unittest.TestCase):
    def test_conical_nose_centre_of_pressure(self):
        xs, rs = make_profile("conical", 0, 0.3, 0.0, 0.05, n=2000)
        nose = BodySegment("nosecone", "n", 0.0, 0.3, xs, rs, None)
        area = math.pi * 0.05**2
        self.assertAlmostEqual((0.3 * area - nose.volume) / area, 0.2, places=4)

    def test_trapezoid_fin_matches_barrowman(self):
        cr, ct, sweep, span = 0.10, 0.05, 0.06, 0.08
        fins = FinSet("f", 3, 0, 0, 0.003, "square", 0.0, cr, 0.03,
                      [(0, 0), (sweep, span), (sweep + ct, span), (cr, 0)])
        expected = (sweep / 3) * (cr + 2 * ct) / (cr + ct) + (cr + ct - cr * ct / (cr + ct)) / 6
        self.assertAlmostEqual(fins.x_cp, expected, places=4)
        self.assertAlmostEqual(fins.area, (cr + ct) / 2 * span, places=6)


class Parsing(unittest.TestCase):
    def test_demo_design(self):
        v = demo_vehicle()
        self.assertEqual(v.n_motors, 3)
        self.assertAlmostEqual(float(v.y.sum()), 0.0, places=9)
        self.assertAlmostEqual(float(v.z.sum()), 0.0, places=9)
        np.testing.assert_allclose(np.hypot(v.y, v.z), 0.025 * 1.15 / math.sqrt(3), rtol=1e-9)
        summary = v.static_summary()["liftoff"]
        self.assertTrue(0.25 < summary["mass"] < 0.8, summary)
        self.assertTrue(1.0 < summary["margin"] < 3.5, summary)
        self.assertFalse(v.curves[0].generic)

    def test_zipped_file_reads_the_same(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "zipped.ork")
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.write(DEMO, "rocket.ork")
            self.assertEqual(len(load_rocket(path).slots), 3)

    def test_saved_mass_and_cg_under_both_column_names(self):
        estimate = demo_vehicle().static_summary()["liftoff"]
        mass, cg = estimate["mass"] * 1.05, estimate["cg"] + 0.01
        for columns in ("Time,Mass,CG location", "time,mass,cg_location"):  # file format 1.11: second
            with self.subTest(columns=columns), tempfile.TemporaryDirectory() as folder:
                v = demo_vehicle(edited_demo(folder, saved_simulation(columns, f"0,{mass},{cg}")))
                summary = v.static_summary()["liftoff"]
                self.assertAlmostEqual(summary["mass"], mass, places=9)
                self.assertAlmostEqual(summary["cg"], cg, places=9)
                self.assertIn("saved OpenRocket simulation", v.mass_source)

    def test_unrecognised_saved_columns_are_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            rocket = load_rocket(edited_demo(folder, saved_simulation("Zeit,Masse", "0,0.5")))
        self.assertIsNone(rocket.saved_launch_mass)
        self.assertTrue(any("not recognised" in w for w in rocket.warnings), rocket.warnings)

    def test_surface_finish_of_each_part_sets_skin_friction(self):
        def drag(v):
            return float(v.drag_coefficient(0.3, 100.0, 1.2, 1.8e-5, 0.0))

        body = ("<finish>normal</finish>", "<finish>smooth</finish>")
        fins = ("<name>Fins</name>", "<name>Fins</name><finish>polished</finish>")
        found = {}
        for label, replacements in (("body", [body]), ("fins", [fins]), ("both", [body, fins])):
            with tempfile.TemporaryDirectory() as folder:
                found[label] = demo_vehicle(edited_demo(folder, *replacements))
        painted, both = demo_vehicle(), found["both"]
        self.assertEqual([s.roughness for s in both.rocket.segments], [20e-6, 20e-6])
        self.assertEqual(both.rocket.fins[0].roughness, 2e-6)
        self.assertEqual(painted.rocket.fins[0].roughness, 60e-6)  # none given: ordinary paint
        gain_body, gain_fins = drag(painted) - drag(found["body"]), drag(painted) - drag(found["fins"])
        self.assertGreater(gain_body, 0)
        self.assertGreater(gain_fins, 0)
        self.assertAlmostEqual(drag(painted) - drag(both), gain_body + gain_fins, places=12)

    def test_unknown_surface_finish_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            rocket = load_rocket(edited_demo(folder, ("<finish>normal</finish>",
                                                      "<finish>velvet</finish>")))
        self.assertEqual(rocket.segments[0].roughness, 60e-6)
        self.assertTrue(any("velvet" in w for w in rocket.warnings), rocket.warnings)


class Flight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vehicle = demo_vehicle()

    def test_symmetric_cluster_flies_straight(self):
        vehicle = demo_vehicle()
        vehicle.struct_y = vehicle.struct_z = 0.0  # remove the launch lug's off-axis mass
        study = run_study(vehicle, Settings(runs=1, **QUIET))
        self.assertEqual(int(study.metrics["status"][0]), 1)
        self.assertLess(study.metrics["max_aoa_boost"][0], 0.001)
        self.assertLess(study.metrics["peak_cot_offset"][0], 0.001)
        self.assertTrue(100 < study.metrics["apogee"][0] < 900, study.metrics["apogee"][0])

    def test_launch_lug_offsets_the_centre_of_gravity(self):
        offset = math.hypot(self.vehicle.struct_y, self.vehicle.struct_z)
        self.assertTrue(1e-6 < offset < 1e-4, offset)
        study = run_study(self.vehicle, Settings(runs=1, **QUIET))
        self.assertLess(study.metrics["max_aoa_boost"][0], 0.2)

    def test_failed_motor_moves_centre_of_thrust(self):
        study = run_study(self.vehicle, Settings(runs=1, force_fail=(1,), **QUIET))
        ring = math.hypot(self.vehicle.y[0], self.vehicle.z[0]) * 1000
        k = int(np.argmin(np.abs(study.times - 0.6)))
        cot = math.hypot(study.records["cot_y"][1, k], study.records["cot_z"][1, k])
        self.assertAlmostEqual(cot, ring / 2, delta=0.01)
        self.assertGreater(study.metrics["max_tilt"][1], 5)
        self.assertLess(study.metrics["apogee"][1], study.metrics["apogee"][0])

    def test_rail_holds_attitude_despite_wind_and_uneven_thrust(self):
        settings = Settings(runs=1, force_fail=(1,), rail_angle=5.0, **{**QUIET, "wind": 6.0})
        study = run_study(self.vehicle, settings)
        release = study.info["exit_time"][1]
        held = study.times < release
        self.assertGreater(held.sum(), 10)
        rec = study.records
        np.testing.assert_allclose(rec["tilt"][1, held], 5.0, atol=1e-3)
        np.testing.assert_allclose(rec["rate"][1, held], 0.0, atol=1e-6)
        self.assertTrue(np.isnan(rec["aoa"][1, held]).all())
        self.assertGreater(np.nanmax(rec["moment"][1, held]), 0.05)  # twist exists, rail takes it
        self.assertGreater(rec["rate"][1, ~held & np.isfinite(rec["rate"][1])].max(), 1.0)

    def test_twisting_metrics_start_at_release(self):
        study = run_study(self.vehicle, Settings(runs=1, force_fail=(1,), **QUIET))
        free = study.times >= study.info["exit_time"][1]
        moment = study.records["moment"][1]
        self.assertAlmostEqual(float(study.metrics["peak_moment"][1]),
                               float(np.nanmax(moment[free])), places=6)
        self.assertAlmostEqual(float(study.metrics["rail_moment"][1]),
                               float(np.nanmax(moment[~free])), places=6)

    def test_launch_lug_sets_the_release_point(self):
        # Fin tips at 0.735 m are the lowest point; the lug's aft end is at 0.530 m.
        self.assertAlmostEqual(self.vehicle.guide_setback, 0.205, places=6)
        self.assertAlmostEqual(self.vehicle.guided_travel(1.0), 0.795, places=6)
        short = run_study(self.vehicle, Settings(runs=1, **QUIET))
        full = run_study(self.vehicle, Settings(runs=1, rail_travel=1.0, **QUIET))
        self.assertLess(short.info["exit_speed"][0], full.info["exit_speed"][0])

    def test_release_is_timed_inside_the_step(self):
        coarse = run_study(self.vehicle, Settings(runs=1, dt_burn=0.004, **QUIET))
        fine = run_study(self.vehicle, Settings(runs=1, dt_burn=0.001, **QUIET))
        for key in ("exit_time", "exit_speed"):
            self.assertAlmostEqual(coarse.info[key][0], fine.info[key][0], delta=2e-2 if key == "exit_speed" else 1e-3)

    def test_stability_figures_include_fin_stall(self):
        v = self.vehicle
        sine = math.sin(math.radians(30))
        fins = sum(v.fin_cna(0.1)[0, j] * f.kavg for j, f in enumerate(v.fins))
        crossflow = v.crossflow_k * v.planform_area / v.area * sine
        small = v.stability_terms(0.1, 0.0, 0.4)[0][0]
        large = v.stability_terms(0.1, sine, 0.4)[0][0]
        lost = fins * (1 - (1 + (sine / math.sin(math.radians(20))) ** 4) ** -0.25)
        self.assertGreater(lost, 0)
        self.assertAlmostEqual(large, small - lost + crossflow, places=9)

    def test_wind_gives_angle_of_attack_and_weathercocking(self):
        study = run_study(self.vehicle, Settings(runs=1, **{**QUIET, "wind": 3.0}))
        self.assertGreater(study.metrics["exit_aoa"][0], 3)
        self.assertLess(study.info["end_east"][0], 0)  # wind from the west: turns into it

    def test_more_ignition_scatter_is_worse(self):
        base = {**QUIET, "runs": 40}
        small = run_study(self.vehicle, Settings(**{**base, "ignition_sigma": 0.01}))
        large = run_study(self.vehicle, Settings(**{**base, "ignition_sigma": 0.12}))
        self.assertGreater(np.nanmedian(large.metrics["max_aoa_boost"][1:]),
                           np.nanmedian(small.metrics["max_aoa_boost"][1:]))

    def test_reproducible_and_independent_of_batch_size(self):
        a = run_study(self.vehicle, Settings(runs=8, batch=250, turbulence=0.1))
        b = run_study(self.vehicle, Settings(runs=8, batch=3, turbulence=0.1))
        np.testing.assert_allclose(a.metrics["apogee"], b.metrics["apogee"], rtol=1e-9)

    def test_time_step_convergence(self):
        settings = dict(runs=10, ignition_sigma=0.05, noise_sigma=0.0, wind=2.0)
        a = run_study(self.vehicle, Settings(**settings))
        b = run_study(self.vehicle, Settings(dt_burn=0.001, dt_coast=0.005, **settings))
        np.testing.assert_allclose(a.metrics["apogee"], b.metrics["apogee"], rtol=0.02)


if __name__ == "__main__":
    unittest.main()
