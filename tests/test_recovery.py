"""Recovery: reading parachutes and streamers, ejection charges, deployment and descent.
Run with:  python -m unittest discover tests"""

import math
import os
import sys
import tempfile
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clusterduck.flight import G0  # noqa: E402
from clusterduck.montecarlo import Settings, draw_ejection_delays, run_study  # noqa: E402
from clusterduck.ork import load_rocket  # noqa: E402
from clusterduck.weather import atmosphere  # noqa: E402
from test_clusterduck import QUIET, demo_vehicle, edited_demo  # noqa: E402

CONFIG = "7c1d2f0a-3b4e-4c55-9a21-5d0e8f6b1a90"
DIAMETER = "<diameter>0.45</diameter>"


def descent(**extra):
    return Settings(**{**QUIET, "descent": True, "runs": 1, **extra})


class Reading(unittest.TestCase):
    def test_demo_parachute_and_ejection_delays(self):
        rocket = load_rocket(os.path.join(ROOT, "examples", "demo_cluster.ork"))
        self.assertEqual(len(rocket.recovery), 1)
        chute = rocket.recovery[0]
        self.assertAlmostEqual(chute.area, math.pi * 0.225**2, places=9)
        self.assertEqual((chute.cd, chute.cd_auto), (0.8, True))  # OpenRocket's Parachute.DEFAULT_CD
        self.assertEqual((chute.deploy_event, chute.deploy_delay), ("ejection", 0.0))
        self.assertEqual([s.ejection_delay for s in rocket.slots], [5.0] * 3)

    def test_own_drag_coefficient_and_configuration_override(self):
        override = (f"{DIAMETER}<cd>1.2</cd><deployevent>apogee</deployevent>"
                    f"<deploymentconfiguration configid=\"{CONFIG}\"><deployevent>altitude"
                    "</deployevent><deployaltitude>100</deployaltitude><deploydelay>0.5"
                    "</deploydelay></deploymentconfiguration>")
        with tempfile.TemporaryDirectory() as folder:
            chute = load_rocket(edited_demo(folder, (DIAMETER, override))).recovery[0]
        self.assertEqual((chute.cd, chute.cd_auto), (1.2, False))
        self.assertEqual((chute.deploy_event, chute.deploy_altitude, chute.deploy_delay),
                         ("altitude", 100.0, 0.5))

    def test_streamer_automatic_drag_coefficient(self):
        with tempfile.TemporaryDirectory() as folder:
            path = edited_demo(folder, ("<parachute>", "<streamer>"), ("</parachute>", "</streamer>"),
                               (DIAMETER, "<striplength>1.0</striplength><stripwidth>0.1</stripwidth>"))
            streamer = load_rocket(path).recovery[0]
        expected = 0.034 * ((0.067 + 0.025) / 0.105) * (1.0 + 1) / 1.0  # Streamer.getComponentCD
        self.assertAlmostEqual(streamer.cd, expected, places=9)
        self.assertAlmostEqual(streamer.area, 0.1, places=9)

    def test_plugged_motor_has_no_charge(self):
        with tempfile.TemporaryDirectory() as folder:
            rocket = load_rocket(edited_demo(folder, ("<delay>5.0</delay>", "<delay>none</delay>")))
        self.assertEqual([s.ejection_delay for s in rocket.slots], [None] * 3)


class Delays(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vehicle = demo_vehicle()

    def draw(self, runs=4000, **extra):
        return draw_ejection_delays(self.vehicle, Settings(runs=runs, **extra), runs + 1)

    def test_no_scatter_gives_the_rated_delays(self):
        np.testing.assert_array_equal(self.draw(runs=50), 5.0)

    def test_scatter_follows_the_distribution(self):
        normal = self.draw(delay_sigma=1.0)
        np.testing.assert_array_equal(normal[0], 5.0)  # the nominal run
        self.assertAlmostEqual(float(normal[1:].std()), 1.0, delta=0.03)
        self.assertAlmostEqual(float(normal[1:].mean()), 5.0, delta=0.03)
        uniform = self.draw(delay_sigma=1.0, delay_dist="uniform")
        self.assertTrue(((uniform >= 4.0) & (uniform <= 6.0)).all())
        self.assertAlmostEqual(float(uniform[1:].std()), 1 / math.sqrt(3), delta=0.02)
        percent = self.draw(delay_sigma=10.0, delay_units="pct")
        self.assertAlmostEqual(float(percent[1:].std()), 0.5, delta=0.02)
        lognormal = self.draw(delay_sigma=1.0, delay_dist="lognormal")
        self.assertAlmostEqual(float(np.median(lognormal[1:])), 5.0, delta=0.05)
        self.assertTrue((self.draw(delay_sigma=20.0) >= 0).all())

    def test_failed_charges(self):
        delays = self.draw(runs=20, charge_fail=1.0)
        np.testing.assert_array_equal(delays[0], 5.0)
        self.assertTrue(np.isnan(delays[1:]).all())

    def test_scatter_does_not_change_the_other_draws(self):
        plain = run_study(self.vehicle, Settings(runs=3))
        scattered = run_study(self.vehicle, Settings(runs=3, delay_sigma=2.0, charge_fail=0.5))
        np.testing.assert_array_equal(plain.inputs.ignition, scattered.inputs.ignition)
        np.testing.assert_array_equal(plain.metrics["apogee"], scattered.metrics["apogee"])


class Descent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vehicle = demo_vehicle()
        cls.study = run_study(cls.vehicle, descent())

    def test_lands_under_the_parachute(self):
        m = self.study.metrics
        self.assertEqual(int(m["landing"][0]), 1)
        self.assertGreater(m["landing_time"][0], m["deploy_time_1"][0])
        self.assertTrue(np.isfinite(self.study.track["altitude"][0]).any())

    def test_terminal_descent_rate(self):
        mass = self.vehicle.static_summary()["burnout"]["mass"]
        rho = atmosphere(np.array([0.0]))[0][0]
        chute = self.vehicle.rocket.recovery[0]
        expected = math.sqrt(2 * mass * G0 / (rho * chute.cda))
        self.assertAlmostEqual(self.study.metrics["landing_rate"][0], expected, delta=0.01 * expected)

    def test_deploys_at_the_first_charge(self):
        m, curve = self.study.metrics, self.vehicle.curves[0]
        self.assertAlmostEqual(m["eject_time"][0], curve.burn_time + 5.0, places=6)
        self.assertAlmostEqual(m["deploy_time_1"][0], m["eject_time"][0] + 0.001, delta=0.0011)

    def test_no_charge_means_no_recovery(self):
        study = run_study(self.vehicle, descent(runs=3, charge_fail=1.0))
        landing = study.metrics["landing"]
        self.assertEqual(int(landing[0]), 1)
        self.assertTrue((landing[1:] == 2).all(), landing)
        self.assertTrue(np.isnan(study.metrics["deploy_time_1"][1:]).all())

    def test_failed_motor_never_fires_its_charge(self):
        study = run_study(self.vehicle, descent(runs=6, force_fail=(1,), delay_sigma=1.0))
        motors = study.metrics["eject_motor"][1:]
        self.assertTrue(np.isin(motors, (2, 3)).all(), motors)

    def test_deploying_under_thrust_stops_the_flight(self):
        with tempfile.TemporaryDirectory() as folder:
            path = edited_demo(folder, (DIAMETER, f"{DIAMETER}<deployevent>launch</deployevent>"))
            vehicle = demo_vehicle(path)
        study = run_study(vehicle, descent())
        self.assertEqual(int(study.metrics["landing"][0]), 3)

    def test_apogee_deployment_opens_at_apogee(self):
        with tempfile.TemporaryDirectory() as folder:
            path = edited_demo(folder, (DIAMETER, f"{DIAMETER}<deployevent>apogee</deployevent>"))
            vehicle = demo_vehicle(path)
        m = run_study(vehicle, descent()).metrics
        self.assertAlmostEqual(m["deploy_time_1"][0], m["apogee_time"][0] + 0.001, delta=0.0011)
        self.assertAlmostEqual(m["deploy_altitude_1"][0], m["apogee"][0], delta=0.5)

    def test_altitude_deployment_opens_going_down(self):
        drogue = f"{DIAMETER}<deployevent>altitude</deployevent><deployaltitude>150</deployaltitude>"
        with tempfile.TemporaryDirectory() as folder:
            vehicle = demo_vehicle(edited_demo(folder, (DIAMETER, drogue)))
        m = run_study(vehicle, descent()).metrics
        self.assertGreater(m["deploy_time_1"][0], m["apogee_time"][0])
        self.assertAlmostEqual(m["deploy_altitude_1"][0], 150.0, delta=1.0)

    def test_ascent_only_study_has_no_descent(self):
        study = run_study(self.vehicle, Settings(runs=1, **QUIET))
        self.assertNotIn("landing", study.metrics)
        self.assertIsNone(study.track)


if __name__ == "__main__":
    unittest.main()
