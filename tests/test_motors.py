"""Checks for thrust curve loading and matching.  Run with:  python -m unittest discover tests"""

import os
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from clusterduck import cli, motordb  # noqa: E402
from clusterduck.motors import load_database, load_library, maker_key, match_motor, resolve_motors  # noqa: E402
from clusterduck.ork import load_rocket  # noqa: E402
from clusterduck.rocket import MotorRef  # noqa: E402

DEMO = os.path.join(ROOT, "examples", "demo_cluster.ork")
MIXED = os.path.join(ROOT, "examples", "mixed38_cluster.ork")
HAVE_COPY = os.path.isfile(motordb.BUNDLED)

MAKERS = ((1, "AeroTech", "AeroTech"), (2, "Cesaroni Technology", "Cesaroni"),
          (3, "Estes Industries", "Estes"), (4, "Quest Aerospace", "Quest"))
# id, maker, designation, common name, diameter mm, length mm, listed N s, peak N, burn s
RECORDS = ((1, 1, "I100W", "I100", 38, 200, 200.0, 120.0, 2.0),
           (2, 2, "132G100-14A", "G100", 38, 120, 100.0, 120.0, 1.0),
           (3, 3, "C6", "C6", 18, 70, 10.0, 12.0, 1.0),
           (4, 4, "C6", "C6", 18, 70, 10.0, 12.0, 1.0),
           (5, 1, "M100W", "M100", 38, 200, 200.0, 120.0, 2.0),
           (6, 1, "M100W-PS", "M100", 38, 200, 200.0, 120.0, 2.0))
# id, motor, source, burn s, thrust N (a curve of trapezium shape: impulse = thrust * (burn - 0.1))
CURVES = ((1, 1, "user", 2.1, 100.0), (2, 1, "cert", 2.1, 98.0), (3, 2, "mfr", 1.1, 100.0),
          (4, 3, "cert", 1.1, 5.0), (5, 3, "user", 1.1, 10.0), (6, 4, "cert", 1.1, 10.0),
          (7, 5, "cert", 2.1, 100.0), (8, 6, "cert", 2.1, 100.0))


def points(burn, thrust):
    return ((0.0, 0.0), (0.1, thrust), (burn - 0.1, thrust), (burn, 0.0))


def make_database(path):
    db = sqlite3.connect(path)
    db.executescript("""
        create table manufacturers (id integer primary key, name text, abbrev text);
        create table motors (id integer primary key, manufacturer_id int, designation text,
            common_name text, diameter real, length real, total_impulse real, max_thrust real,
            burn_time real, propellant_weight real, total_weight real);
        create table thrust_curves (id integer primary key, motor_id int, source text);
        create table thrust_data (id integer primary key, curve_id int, time_seconds real,
            force_newtons real);""")
    db.executemany("insert into manufacturers values (?,?,?)", MAKERS)
    db.executemany("insert into motors values (?,?,?,?,?,?,?,?,?,?,?)",
                   [(*r, 50.0, 120.0) for r in RECORDS])
    for curve, motor, source, burn, thrust in CURVES:
        db.execute("insert into thrust_curves values (?,?,?)", (curve, motor, source))
        db.executemany("insert into thrust_data (curve_id, time_seconds, force_newtons) "
                       "values (?,?,?)", [(curve, t, f) for t, f in points(burn, thrust)])
    db.commit()
    db.close()


def write(path, text):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def eng(path, header, thrust):
    lines = [header] + [f"{t} {f}" for t, f in points(2.1, thrust)[1:]]
    write(path, "\n".join(lines) + "\n;\n")


class Database(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls.folder.name, "motors.db")
        make_database(cls.path)
        cls.library = load_database(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def find(self, *ref):
        return match_motor(MotorRef(*ref), self.library)

    def test_every_curve_loads(self):
        self.assertEqual(len(self.library), len(CURVES))
        self.assertEqual(motordb.count(self.path), (len(RECORDS), len(CURVES)))
        self.assertTrue(all(c.database and c.digest for c in self.library))

    def test_certification_curve_is_preferred(self):
        curve, remark = self.find("I100W", "AeroTech", 0.038, 0.2)
        self.assertEqual((curve.source, remark), ("OpenRocket: certification data", ""))
        self.assertAlmostEqual(curve.total_impulse, 196.0)

    def test_certification_curve_far_from_listed_impulse_is_not(self):
        curve, remark = self.find("C6", "Estes", 0.018, 0.07)
        self.assertEqual((curve.source, remark), ("OpenRocket: user-contributed data", ""))

    def test_digest_picks_the_curve_the_design_was_saved_with(self):
        other = next(c for c in self.library
                     if c.designation == "I100W" and "user" in c.source)
        curve, remark = self.find("I100W", "AeroTech", 0.038, 0.2, other.digest)
        self.assertEqual((curve.digest, curve.source, remark),
                         (other.digest, "OpenRocket: curve saved in design", ""))
        self.assertNotEqual(other.source, curve.source)  # the shared library is left alone

    def test_unknown_digest_falls_back_to_the_name_and_says_so(self):
        curve, remark = self.find("I100W", "AeroTech", 0.038, 0.2, "0" * 32)
        self.assertEqual(curve.designation, "I100W")
        self.assertIn("matched by name", remark)

    def test_common_name_and_long_maker_name(self):
        curve, remark = self.find("G100", "Cesaroni Technology Inc.", 0.038, 0.12)
        self.assertEqual((curve.designation, remark), ("132G100-14A", ""))

    def test_full_designation_beats_one_that_only_reads_alike(self):
        for name in ("M100W", "M100W-PS"):
            self.assertEqual(self.find(name, "AeroTech", 0.038, 0.2)[0].designation, name)

    def test_other_maker_is_reported(self):
        curve, remark = self.find("I100W", "Cesaroni", 0.038, 0.2)
        self.assertEqual(curve.designation, "I100W")
        self.assertIn("no Cesaroni curve", remark)

    def test_no_maker_given(self):
        curve, remark = self.find("C6", "", 0.018, 0.07)
        self.assertEqual(curve.manufacturer, "Estes")
        self.assertIn("several manufacturers", remark)

    def test_wrong_diameter_is_never_used(self):
        self.assertEqual(self.find("I100W", "AeroTech", 0.054, 0.2), (None, ""))

    def test_your_own_file_comes_first(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "mine.eng")
            eng(path, "I100W 38 200 0 0.05 0.12 AT-RMS", 77.0)
            library = load_library([path, self.path], [])
        digest = next(c for c in self.library if c.designation == "I100W").digest
        for ref in (MotorRef("I100W", "AeroTech", 0.038, 0.2),
                    MotorRef("I100W", "AeroTech", 0.038, 0.2, digest)):
            curve, remark = match_motor(ref, library)
            self.assertEqual((curve.source, remark), ("mine.eng", ""))

    def test_your_file_from_another_maker_does_not_take_over(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "other.eng")
            eng(path, "I100W 38 200 0 0.05 0.12 Cesaroni", 77.0)
            library = load_library([path, self.path], [])
        curve = match_motor(MotorRef("I100W", "AeroTech", 0.038, 0.2), library)[0]
        self.assertTrue(curve.database)

    def test_folders_with_unrelated_databases_load_quietly(self):
        with tempfile.TemporaryDirectory() as folder:
            write(os.path.join(folder, "Thumbs.db"), "not a database")
            warnings = []
            self.assertEqual(load_library([folder], warnings), [])
            self.assertEqual(warnings, [])
            load_library([os.path.join(folder, "Thumbs.db")], warnings)
            self.assertEqual(len(warnings), 1)

    def test_import_keeps_the_old_copy_when_the_new_one_is_bad(self):
        with tempfile.TemporaryDirectory() as folder:
            copy = os.path.join(folder, "copy", "motors.db")
            self.assertEqual(motordb.import_database(self.path, copy), (6, 8))
            bad = os.path.join(folder, "bad.db")
            write(bad, "nonsense")
            for source in (bad, os.path.join(folder, "missing.db")):
                with self.assertRaises(ValueError):
                    motordb.import_database(source, copy)
            self.assertEqual(motordb.count(copy), (6, 8))
            self.assertEqual(os.listdir(os.path.dirname(copy)), ["motors.db"])


class Makers(unittest.TestCase):
    def test_spellings(self):
        for names in (("Cesaroni Technology Inc.", "Cesaroni", "CTI"),
                      ("AeroTech", "AT", "AT-RMS"), ("Animal Motor Works", "AMW"),
                      ("Estes Industries", "Estes", "E"), ("R.A.T.T. Works", "RATT"),
                      ("ZEVETA Bojkovice, a.s.", "ZEVETA")):
            self.assertEqual(len({maker_key(n) for n in names}), 1, names)


class DesignFile(unittest.TestCase):
    def test_digest_is_read_from_the_design(self):
        with open(DEMO, encoding="utf-8") as handle:
            text = handle.read()
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "d.ork")
            write(path, text.replace("<designation>", "<digest>abc123</digest><designation>"))
            self.assertEqual({s.motor.digest for s in load_rocket(path).slots}, {"abc123"})


@unittest.skipUnless(HAVE_COPY, "needs motors/openrocket_motors.db (--update-motors)")
class OpenRocketCopy(unittest.TestCase):
    def test_fingerprint_matches_openrocket(self):
        # the digest OpenRocket itself wrote into its 'Clustered motors' example design
        ref = MotorRef("C6", "Estes", 0.018, 0.07, "2967cd7a160b396ef96f09695429d8e9")
        curve, _ = match_motor(ref, load_database(motordb.BUNDLED))
        self.assertEqual(curve.source, "OpenRocket: curve saved in design")

    def test_38mm_cluster_gets_real_curves(self):
        args = cli.build_parser().parse_args([MIXED])
        _, vehicle = cli.load_vehicle(args)
        impulse = {c.designation: c.total_impulse for c in vehicle.curves}
        self.assertEqual(sorted(impulse), ["I1299N", "I284W", "I600R"])
        self.assertFalse(any(c.generic for c in vehicle.curves))
        for name, expected in (("I1299N", 424.5), ("I600R", 640.1), ("I284W", 590.8)):
            self.assertAlmostEqual(impulse[name], expected, delta=0.5)

    def test_database_can_be_switched_off(self):
        args = cli.build_parser().parse_args([MIXED, "--no-motor-database"])
        rocket, vehicle = cli.load_vehicle(args)
        self.assertTrue(all(c.generic for c in vehicle.curves))
        self.assertTrue(any("GENERIC" in w for w in vehicle.warnings))

    def test_generic_guess_still_covers_unknown_motors(self):
        rocket = load_rocket(DEMO, fill_motor="D12345")
        curves = resolve_motors(rocket.slots, load_database(motordb.BUNDLED), rocket.warnings)
        self.assertTrue(all(c.generic for c in curves))


if __name__ == "__main__":
    unittest.main()
