"""Ordnance Survey and Irish Grid references.  Run with:  python -m unittest discover tests"""

import math
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from clusterduck import gridref  # noqa: E402


def degrees(d, m, s):
    return d + m / 60 + s / 3600


# the worked example of the OS guide to coordinate systems in Great Britain, on its own datum
OS_LAT, OS_LON = degrees(52, 39, 27.2531), degrees(1, 43, 4.5177)
OS_EAST, OS_NORTH = 651409.903, 313177.270


class GridReferences(unittest.TestCase):
    def test_projection_matches_the_os_worked_example(self):
        east, north = gridref.project(OS_LAT, OS_LON, gridref.OSGB)
        self.assertAlmostEqual(float(east), OS_EAST, delta=0.002)
        self.assertAlmostEqual(float(north), OS_NORTH, delta=0.002)
        lat, lon = gridref.unproject(OS_EAST, OS_NORTH, gridref.OSGB)
        self.assertAlmostEqual(float(lat), OS_LAT, delta=1e-7)
        self.assertAlmostEqual(float(lon), OS_LON, delta=1e-7)

    def test_a_gps_position_of_that_point_comes_within_the_shift_s_error(self):
        east, north = gridref.to_grid(degrees(52, 39, 28.72), degrees(1, 42, 57.79), gridref.OSGB)
        self.assertLess(math.hypot(float(east) - OS_EAST, float(north) - OS_NORTH), 5.0)

    def test_known_places(self):
        for place, lat, lon, expected in (
                ("Ben Nevis", 56.7969, -5.0035, "NN 16 71"),
                ("Snowdon", 53.0685, -4.0763, "SH 60 54"),
                ("the Tower of London", 51.5081, -0.0759, "TQ 33 80"),
                ("Slieve Donard", 54.1802, -5.9209, "J 35 27")):
            self.assertEqual(gridref.grid_ref(lat, lon, 4), expected, place)

    def test_which_grid(self):
        self.assertIs(gridref.system_for(55.73, -4.81), gridref.OSGB)   # Ayrshire
        self.assertIs(gridref.system_for(54.30, -5.58), gridref.IRISH)  # Bishopscourt
        self.assertIs(gridref.system_for(54.72, -7.23), gridref.IRISH)  # Gortin
        self.assertIs(gridref.system_for(55.44, -5.69), gridref.OSGB)   # Machrihanish
        self.assertIsNone(gridref.system_for(28.6, -80.6))
        self.assertEqual(gridref.grid_ref(28.6, -80.6), "")

    def test_typed_references_come_back_to_the_same_place(self):
        for lat, lon in ((55.72661, -4.81158), (52.2534, -0.0861), (54.3040, -5.5820),
                         (60.15, -1.15), (50.07, -5.71)):
            reference = gridref.grid_ref(lat, lon, 10)
            back = gridref.parse(reference)
            self.assertAlmostEqual(back[0], lat, delta=3e-5, msg=reference)
            self.assertAlmostEqual(back[1], lon, delta=5e-5, msg=reference)
        self.assertEqual(gridref.parse("55.5, -4.25"), (55.5, -4.25))
        for text in ("ZZ 12 34", "NS 123", "hello", "95, 0"):
            with self.assertRaises(ValueError):
                gridref.parse(text)


if __name__ == "__main__":
    unittest.main()
