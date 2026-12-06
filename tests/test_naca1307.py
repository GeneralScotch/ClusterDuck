"""NACA 1307 fin-body interference.  Run with:  python -m unittest discover tests"""

import math
import os
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from clusterduck import aero, naca1307  # noqa: E402
from clusterduck.rocket import BodySegment, FinSet, make_profile  # noqa: E402
from clusterduck.vehicle import _Fin  # noqa: E402
from test_clusterduck import demo_vehicle  # noqa: E402

RADIUS = 0.0205


def tube(x, length, radius=RADIUS):
    xs, rs = make_profile("conical", 0.0, length, radius, radius)
    return BodySegment("bodytube", "tube", x, length, xs, rs, 0.001)


def houdini_fins(tip=0.015, sweep=0.0, elliptical=False, afterbody=0.0585):
    """Four fins: root 30 mm, tip 15 mm, span 47.5 mm, on a 41 mm tube ending 58.5 mm behind them."""
    body = tube(0.15, 0.565)
    root, span = 0.03, 0.0475
    x_root = body.x + body.length - afterbody - root
    if elliptical:
        theta = np.linspace(0, math.pi, 91)
        points, tip, sweep = list(zip(root / 2 * (1 - np.cos(theta)), span * np.sin(theta))), None, None
    else:
        points = [(0, 0), (sweep, span), (sweep + tip, span), (root, 0)]
    fins = FinSet("Fins", 4, 0.0, 0.0, 0.003, "square", x_root, root, RADIUS,
                  np.array(points, dtype=float), tip_chord=tip, sweep_length=sweep, parent=body)
    return _Fin(fins, math.pi * RADIUS**2, [body])


class Factors(unittest.TestCase):
    def test_wing_in_body_runs_from_one_to_two(self):
        self.assertEqual(naca1307.wing_in_body(0.0), 1.0)
        self.assertAlmostEqual(naca1307.wing_in_body(0.5), 1.4503, places=4)  # eq. 14
        taus = np.linspace(0.001, 0.95, 200)
        values = np.array([naca1307.wing_in_body(t) for t in taus])
        self.assertTrue((np.diff(values) > 0).all())
        self.assertTrue(((values > 1) & (values < 2)).all())

    def test_slender_body_parts_add_up_to_one_plus_tau_squared(self):
        for tau in (0.1, 0.3, 0.5):
            total = naca1307.wing_in_body(tau) + naca1307.body_from_wing_slender(tau)
            self.assertAlmostEqual(total, (1 + tau) ** 2, places=12)

    def test_angle_weight(self):
        weight = naca1307.angle_weight(np.sin(np.radians([0, 10, 15, 20, 40])))
        np.testing.assert_allclose(weight, [1, 1, 0.5, 0, 0], atol=1e-12)


class Houdini(unittest.TestCase):
    """Against OpenRocket 26.11 beta 1's saved flight of the Houdini dual deploy design (I500,
    Mach 1.72): its total CNa less 2.0 for the nose, and the fins' share of the CP."""

    @classmethod
    def setUpClass(cls):
        cls.fin = houdini_fins()

    def cna(self, mach, sine=0.0):
        return float(self.fin.lift_slope(np.array([mach]), sine)[0]) * self.fin.kavg

    def test_used_for_these_fins(self):
        self.assertIsNotNone(self.fin.naca)
        self.assertAlmostEqual(self.fin.naca.x_end, 0.0885, places=9)

    def test_lift_matches_openrocket(self):
        for mach, expected in ((0.853, 14.56), (1.055, 16.71), (1.254, 12.49), (1.366, 8.46),
                               (1.580, 5.06), (1.720, 4.37)):
            self.assertAlmostEqual(self.cna(mach) / expected, 1.0, delta=0.01, msg=mach)

    def test_subsonic_factor_is_one_plus_tau_squared(self):
        tau = self.fin.naca.tau
        isolated = float(self.fin._isolated(np.array([0.5]), 0.0)[0]) * self.fin.kavg
        self.assertAlmostEqual(self.cna(0.5) / isolated, (1 + tau) ** 2, places=9)

    def test_centre_of_pressure_matches_openrocket(self):
        # OpenRocket: total CP 468 mm with CNa 6.37, nose 2.0 at 75 mm
        x = float(self.fin.centre(np.array([1.72]))[0])
        self.assertAlmostEqual(x, (6.37 * 0.468 - 2.0 * 0.075) / 4.37, delta=0.0015)

    def test_smooth_through_the_transonic_range(self):
        mach = np.linspace(0.6, 2.5, 1901)
        cna = self.fin.lift_slope(mach)
        x = self.fin.centre(mach)
        self.assertLess(np.abs(np.diff(cna)).max(), 0.02 * cna.max())
        self.assertLess(np.abs(np.diff(x)).max(), 2e-4)

    def test_classical_factor_past_twenty_degrees(self):
        sine = math.sin(math.radians(25))
        for mach in (0.5, 1.2, 1.8):
            m = np.array([mach])
            classical = float(self.fin._isolated(m, sine)[0]) * self.fin.interference
            self.assertAlmostEqual(float(self.fin.lift_slope(m, sine)[0]), classical, places=12)
            fin_x = self.fin.x_cp + (aero.fin_cp_fraction(m, self.fin.aspect)[0] - 0.25) * self.fin.mac
            self.assertAlmostEqual(float(self.fin.centre(m, sine)[0]), float(fin_x), places=12)

    def test_roll_keeps_the_classical_factor(self):
        m = np.array([1.72])
        normal, roll = self.fin.lift_slopes(m)
        self.assertAlmostEqual(float(roll[0]),
                               float(self.fin._isolated(m, 0.0)[0]) * self.fin.interference, places=12)
        self.assertGreater(float(normal[0]), float(roll[0]))


class Applicability(unittest.TestCase):
    def test_not_for_other_fins(self):
        self.assertIsNone(houdini_fins(elliptical=True).naca)
        self.assertIsNone(houdini_fins(tip=0.02, sweep=0.015).naca)  # trailing edge swept back
        self.assertIsNone(houdini_fins(tip=0.01, sweep=0.0).naca)  # taper under 0.5, unswept edge
        self.assertIsNone(demo_vehicle().fins[0].naca)  # trailing edge swept back

    def test_fins_at_the_end_of_the_body(self):
        fin = houdini_fins(afterbody=0.0)
        self.assertIsNotNone(fin.naca)
        cna = fin.lift_slope(np.linspace(0.3, 3.0, 300))
        self.assertTrue(np.isfinite(cna).all() and (cna > 0).all())
        # less body behind the fins carries less lift at supersonic speed
        self.assertLess(float(fin.lift_slope(np.array([2.0]))[0]),
                        float(houdini_fins().lift_slope(np.array([2.0]))[0]))


if __name__ == "__main__":
    unittest.main()
