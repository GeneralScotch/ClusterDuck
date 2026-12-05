"""Transonic and supersonic checks.  Run with:  python -m unittest discover tests"""

import copy
import math
import os
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from clusterduck import aero  # noqa: E402
from clusterduck.montecarlo import Settings, run_study  # noqa: E402
from clusterduck.rocket import BodySegment, make_profile  # noqa: E402
from clusterduck.vehicle import Vehicle  # noqa: E402
from test_clusterduck import QUIET, demo_vehicle  # noqa: E402

SHAPES = (("conical", 0.0), ("ogive", 1.0), ("ogive", 0.4), ("ellipsoid", 0.0), ("power", 0.1),
          ("power", 0.5), ("power", 0.9), ("parabolic", 0.3), ("parabolic", 1.0), ("haack", 0.0),
          ("haack", 1 / 3))
MACH = np.linspace(0.05, 5.0, 4951)  # 0.001 apart


def segment(shape, param, length, fore, aft, x=0.0):
    xs, rs = make_profile(shape, param, length, fore, aft)
    return BodySegment("transition", "t", x, length, xs, rs, None, shape, param)


def pressure(part, ref_radius, mach):
    return aero.body_pressure_drag([part], math.pi * ref_radius**2, np.asarray(mach, dtype=float))


class Fins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vehicle = demo_vehicle()
        cls.fin = cls.vehicle.fins[0]

    def test_subsonic_lift_is_diederich_and_does_not_depend_on_angle(self):
        f = self.fin
        for mach in (0.0, 0.3, 0.8, 0.9):
            slender = math.sqrt(1 - mach**2) * f.span**2 / (f.area * f.cos_mid)
            expected = (2 * math.pi * f.span**2 / f.ref_area / (1 + math.sqrt(1 + slender**2))
                        * f.interference)
            for sine in (0.0, 0.2):
                self.assertAlmostEqual(float(f.lift_slope(np.array([mach]), sine)[0]), expected, places=12)

    def test_supersonic_lift_follows_busemann(self):
        f = self.fin
        for mach in (1.5, 2.0, 3.0):
            first_order = f.area / f.ref_area * 2 / math.sqrt(mach**2 - 1) * f.interference
            self.assertAlmostEqual(float(f.lift_slope(np.array([mach]))[0]), first_order, places=10)
        self.assertGreater(float(f.lift_slope(np.array([2.0]), 0.1)[0]),
                           float(f.lift_slope(np.array([2.0]))[0]))
        falling = f.lift_slope(np.linspace(1.2, 4.0, 200))
        self.assertTrue((np.diff(falling) < 0).all())

    def test_centre_of_pressure_moves_aft_from_the_quarter_chord(self):
        np.testing.assert_array_equal(aero.fin_cp_fraction(np.array([0.0, 0.3, 0.5]), 2.0), 0.25)
        for aspect in (2.0, 3.5):
            x = aspect * math.sqrt(2.5**2 - 1)
            self.assertAlmostEqual(float(aero.fin_cp_fraction(np.array([2.5]), aspect)[0]),
                                   (x - 0.67) / (2 * x - 1), places=12)
        for aspect in (0.2, 0.45, 0.55, 0.8, 2.0, 8.0):  # including long, low fins
            fraction = aero.fin_cp_fraction(MACH, aspect)
            self.assertTrue((fraction >= 0.25 - 1e-12).all() and (fraction < 0.5).all(), aspect)
            self.assertTrue((np.diff(fraction) >= -1e-12).all(), aspect)  # never moves back forward
            slope = np.diff(fraction) / np.diff(MACH)
            self.assertLess(np.abs(np.diff(slope)).max(), 0.01, aspect)  # no corners

    def test_the_flight_uses_the_moving_centre_of_pressure(self):
        v = self.vehicle
        slow, fast = v.fin_x_cp(0.3)[0, 0], v.fin_x_cp(2.0)[0, 0]
        self.assertEqual(slow, self.fin.x_cp)
        self.assertGreater(fast, slow + 0.1 * self.fin.mac)


class Drag(unittest.TestCase):
    def test_nothing_jumps_or_overflows(self):
        with np.errstate(all="raise", under="ignore"):
            for aspect in (0.3, 2.0, 6.0):
                aero.fin_cp_fraction(MACH, aspect)
            aero.fin_lift_slope(MACH, 0.3, 0.08, 0.006, 0.9, 0.002)
            parts = [segment(shape, param, 0.2, 0.0, 0.03) for shape, param in SHAPES]
            parts += [segment("ogive", 1.0, 0.1, 0.03, 0.04), segment("conical", 0.0, 0.05, 0.03, 0.02),
                      segment("power", 0.5, 0.01, 0.0, 0.03), segment("haack", 0.0, 0.6, 0.0, 0.03)]
            curves = [pressure(part, 0.04, MACH) for part in parts]
            vehicle = demo_vehicle()
            n = len(MACH)
            curves.append(vehicle.drag_coefficient(MACH, MACH * 340, np.full(n, 1.2),
                                                   np.full(n, 1.8e-5), np.zeros(n)))
        for curve in curves:
            self.assertTrue(np.isfinite(curve).all() and (curve >= 0).all())
            self.assertLess(np.abs(np.diff(curve)).max(), 0.02)  # per 0.001 of Mach

    def test_pieces_join_up(self):
        for function in (aero.base_cd, aero.rounded_edge_cd, aero.stagnation_cd,
                         lambda m: aero.skin_friction(1e7, 0.003, m)):
            for mach in (0.9, 1.0, 1.1):
                below, above = function(np.array([mach - 1e-9, mach + 1e-9]))
                self.assertAlmostEqual(below, above, delta=0.006)

    def test_nose_drag_matches_the_measurements_it_comes_from(self):
        # fineness 3 is what the tables hold: von Karman nose, 0.1 m long and 1/30 m across
        nose = segment("haack", 0.0, 0.1, 0.0, 0.1 / 6)
        for mach, value in ((1.2, 0.081), (1.4, 0.095), (2.0, 0.091)):
            self.assertAlmostEqual(float(pressure(nose, 0.1 / 6, [mach])[0]), value, places=9)
        cone = segment("conical", 0.0, 0.1, 0.0, 0.1 / 6)
        sine = math.sin(math.atan(1 / 6))
        self.assertAlmostEqual(float(pressure(cone, 0.1 / 6, [1.0])[0]), sine, places=9)
        self.assertAlmostEqual(float(pressure(cone, 0.1 / 6, [2.0])[0]),
                               2.1 * sine**2 + 0.5 * sine / math.sqrt(3), places=6)

    def test_slender_noses_have_less_drag(self):
        for shape, param in SHAPES:
            short = pressure(segment(shape, param, 0.09, 0.0, 0.03), 0.03, [1.5])[0]
            long = pressure(segment(shape, param, 0.30, 0.0, 0.03), 0.03, [1.5])[0]
            self.assertLess(long, short, (shape, param))

    def test_boattail_acts_as_less_of_a_base_the_longer_it_is(self):
        area = (0.04**2 - 0.03**2) / 0.04**2
        for length, share in ((0.015, 1.0), (0.04, 0.5), (0.08, 0.0)):  # fineness 0.75, 2, 4
            tail = segment("conical", 0.0, length, 0.04, 0.03)
            self.assertAlmostEqual(float(pressure(tail, 0.04, [2.0])[0]), share * area * 0.125, places=9)

    def test_drag_rises_through_mach_one_then_falls(self):
        vehicle = demo_vehicle()
        mach = np.array([0.8, 1.1, 3.0])
        cd = vehicle.drag_coefficient(mach, mach * 340, np.full(3, 1.2), np.full(3, 1.8e-5), np.zeros(3))
        self.assertGreater(cd[1], 1.15 * cd[0])
        self.assertLess(cd[2], 0.75 * cd[1])

    def test_nose_shape_is_read_from_the_design(self):
        nose = demo_vehicle().rocket.segments[0]
        self.assertEqual((nose.kind, nose.shape), ("nosecone", demo_vehicle().rocket.nose_shape))


def boosted_vehicle(factor):
    """The demo rocket with the same motors pushing `factor` times as hard."""
    vehicle = demo_vehicle()
    curves = []
    for original in vehicle.curves:
        curve = copy.copy(original)
        curve.f = original.f * factor
        curves.append(curve)
    return Vehicle(vehicle.rocket, curves)


class FastFlight(unittest.TestCase):
    def test_supersonic_flight_reaches_apogee_and_is_converged(self):
        vehicle = boosted_vehicle(10.0)  # about Mach 1.4
        study = run_study(vehicle, Settings(runs=1, **QUIET))
        fine = run_study(vehicle, Settings(runs=1, dt_burn=0.001, dt_coast=0.001, **QUIET))
        self.assertGreater(np.nanmax(study.records["mach"]), 1.2)
        self.assertEqual(int(study.metrics["status"][0]), 1)
        self.assertAlmostEqual(study.metrics["apogee"][0] / fine.metrics["apogee"][0], 1.0, delta=0.005)


if __name__ == "__main__":
    unittest.main()
