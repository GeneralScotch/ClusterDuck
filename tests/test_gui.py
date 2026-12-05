"""Checks for the window and the code behind it.  Run with:  python -m unittest discover tests"""

import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# the window keeps its settings in a folder of its own while testing, with the safety notice
# already accepted, so it does not wait for an answer
CONFIG = tempfile.TemporaryDirectory()
os.environ["CLUSTERDUCK_CONFIG_DIR"] = CONFIG.name

from clusterduck import cli, files, safety  # noqa: E402
from clusterduck.gui import jobs  # noqa: E402

safety.acknowledge()

try:
    import tkinter

    tkinter.Tk().destroy()
    HAVE_SCREEN = True
except Exception:  # no Tk or no display
    HAVE_SCREEN = False


def run_job(arguments, limit=240):
    job = jobs.Job(arguments)
    lines, deadline = [], time.time() + limit
    while True:
        new, code = job.poll()
        lines += new
        if code is not None:
            return job, lines, code
        if time.time() > deadline:
            job.cancel()
            raise AssertionError("the run took too long:\n" + "\n".join(lines))
        time.sleep(0.1)


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class Finding(unittest.TestCase):
    def test_finds_designs_but_not_in_system_folders(self):
        with tempfile.TemporaryDirectory() as root:
            for name in ("a.ork", "deep/er/B.ORK", "AppData/c.ork", ".hidden/d.ork", "notes.txt"):
                write(os.path.join(root, *name.split("/")))
            found = sorted(os.path.basename(d.path) for d in files.find_designs(root))
            self.assertEqual(found, ["B.ORK", "a.ork"])
            self.assertEqual(list(files.find_designs(root, stop=lambda: True)), [])


class Form(unittest.TestCase):
    def test_untouched_form_matches_the_command_line(self):
        arguments = jobs.run_arguments(jobs.EXAMPLE, [], jobs.default_form(), "out")
        filled = jobs.parse_options(arguments)
        plain = cli.build_parser().parse_args([jobs.EXAMPLE])
        for key, value in vars(plain).items():
            if key != "out":
                self.assertEqual(getattr(filled, key), value, key)

    def test_typed_values_reach_the_program(self):
        form = jobs.default_form()
        form.update(runs="20", wind="3.5", wind_from="-90", dry_mass="450", fail_motor=[1, 3],
                    breakdown=False, sweep=True, sweep_levels="0, 80", config="1")
        args = jobs.parse_options(jobs.run_arguments("d.ork", ["m1", "m 2"], form, "out dir"))
        self.assertEqual((args.design, args.out, args.config), ("d.ork", "out dir", "1"))
        self.assertEqual((args.runs, args.wind, args.wind_from, args.dry_mass), (20, 3.5, -90, 450))
        self.assertEqual((args.fail_motor, args.sweep, args.no_breakdown), ([1, 3], [0, 80], True))
        self.assertEqual((args.motors, args.nearby_motors), (["m1", "m 2"], True))

    def test_random_seed_is_new_and_usable(self):
        form = jobs.default_form()
        for _ in range(20):
            previous = form["seed"]
            form["seed"] = jobs.random_seed(previous)
            self.assertNotEqual(form["seed"], previous)
            args = jobs.parse_options(jobs.run_arguments("d.ork", [], form, "out"))
            self.assertEqual(args.seed, int(form["seed"]))

    def test_bad_values_are_named_as_on_the_form(self):
        for key, value, expected in (("wind", "windy", "Mean speed"),
                                     ("runs", "2.5", "Number of runs"),
                                     ("runs", "0", "Number of runs"),
                                     ("fail_prob", "150", "Chance a motor fails"),
                                     ("sweep_levels", "10 x", "Sweep levels")):
            form = jobs.default_form()
            form.update({"sweep": True, key: value})
            with self.assertRaises(ValueError) as caught:
                jobs.parse_options(jobs.run_arguments("d.ork", [], form, "out"))
            self.assertIn(expected, str(caught.exception))


class Reports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        out = os.path.join(cls.folder.name, "demo")
        form = jobs.default_form()
        form.update(runs="6", breakdown=False)
        cls.job, cls.lines, cls.code = run_job(jobs.run_arguments(jobs.EXAMPLE, [], form, out))
        cls.path = os.path.join(out, "report.html")

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_run_gives_progress_and_the_report_path(self):
        self.assertEqual(self.code, 0, "\n".join(self.lines))
        self.assertIn("Simulating: 7/7 runs", [line.strip() for line in self.lines])
        self.assertTrue(os.path.samefile(self.job.report, self.path))
        self.assertIn(f"{safety.TITLE}: {safety.SHORT}", [line.strip() for line in self.lines])

    def test_report_carries_the_safety_notice(self):
        self.assertEqual(files.parse_report(self.path).safety, list(safety.POINTS))

    def test_report_reads_back(self):
        report = files.parse_report(self.path)
        self.assertTrue(report.design)
        self.assertEqual(len(report.headline), 17)  # 12, and 5 for the parachute's descent
        self.assertTrue(all(result and value for result, value, _ in report.headline))
        charts = report.charts()
        self.assertIn("flight_boost", [c[2] for c in charts])
        self.assertTrue({"descent", "ejection_timing", "landing_map"} <= {c[2] for c in charts})
        for _, _, name, source in charts:
            self.assertTrue(report.chart_bytes(name, source).startswith(b"\x89PNG"), name)
        header, motors = report.table("The rocket", 1)
        self.assertEqual((header[1], len(motors)), ("motor", 3))
        self.assertEqual(dict(report.table("Settings")[1])["runs"], "6")
        self.assertEqual(report.table("Ten worst runs")[0][0], "run")
        self.assertEqual(len(files.read_runs(os.path.join(report.folder, "runs.csv"))[1]), 7)

    def test_report_is_listed_and_not_overwritten(self):
        self.assertEqual([e.name for e in files.find_reports([self.folder.name])], ["demo"])
        self.assertEqual(files.free_folder(self.folder.name, "demo"),
                         os.path.join(self.folder.name, "demo_2"))

    def test_other_web_pages_are_refused(self):
        path = os.path.join(self.folder.name, "other.html")
        write(path, "<html><title>Hello</title><h1>Hi</h1></html>")
        self.assertIsNone(files.report_entry(path))
        with self.assertRaises(ValueError):
            files.parse_report(path)

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_switches_redraw_the_charts_over_time(self):
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            tab = app.reports
            self.assertTrue(tab.open_report(self.path))
            names = [c[2] for c in tab.charts]

            def usable():
                return {key for key, (_, box) in tab.switches.items()
                        if str(box.cget("state")) == "normal"}

            def picture():
                return tab.picture.original.tobytes()

            def click(key):
                tab.switches[key][1].invoke()
                return picture()

            tab.show_chart(names.index("flight_boost"))
            everything = {"band", "min_max", "median", "nominal", "worst", "rail", "limits"}
            self.assertEqual(usable(), everything)  # the demo never gets too fast
            self.assertIn("no run gets that fast", tab.speed_note.cget("text"))
            usual = picture()

            without_worst = click("worst")
            self.assertEqual(tab.view_box.get(), "Hide worst case line")
            self.assertNotEqual(without_worst, usual)
            without_median = click("median")
            self.assertEqual(tab.view_box.get(), "Custom")
            self.assertNotIn(without_median, (usual, without_worst))
            self.assertEqual(click("median"), without_worst)
            self.assertEqual(click("worst"), usual)

            tab.slider.set(5)  # the middle 50 %
            deadline = time.time() + 30
            while tab._pending and time.time() < deadline:
                app.update()
                time.sleep(0.02)
            self.assertEqual(tab.layers.band_low, 25)
            self.assertEqual(tab.band_text.cget("text"), "25th to 75th (middle 50 %)")
            narrow = picture()
            self.assertNotEqual(narrow, usual)
            click("rail")

            tab.show_chart(names.index("flight_ascent"))  # the choices come along
            self.assertFalse(tab.switches["rail"][0].get())
            self.assertEqual(tab.layers.band_low, 25)
            tab.show_chart(names.index("worst_run"))
            self.assertEqual(usable(), {"rail"})
            self.assertIn("never gets that fast", tab.speed_note.cget("text"))
            self.assertEqual(str(tab.view_box.cget("state")), "disabled")
            tab.show_chart(names.index("thrust"))
            self.assertEqual(usable(), everything - {"limits"})
            tab.show_chart(names.index("distributions"))
            self.assertEqual(usable(), set())
            self.assertTrue(tab.slider.instate(["disabled"]))
            self.assertEqual(tab.view_box.get(), "Show all results")

            tab.show_chart(names.index("flight_boost"))
            click("rail")
            click("band")
            self.assertTrue(tab.slider.instate(["disabled"]))  # no band to move
            click("band")
            self.assertFalse(tab.slider.instate(["disabled"]))
            self.assertEqual(picture(), narrow)

            with open(self.path, encoding="utf-8") as handle:
                text = handle.read()
            old = os.path.join(os.path.dirname(self.path), "older.html")
            write(old, text.replace("name=chart-data", "name=something-else"))
            self.addCleanup(os.remove, old)
            self.assertTrue(tab.open_report(old))
            tab.show_chart(names.index("flight_boost"))
            self.assertEqual(usable(), set())
            self.assertIn("without chart data", tab.switch_note.cget("text"))
            self.assertEqual(picture(), usual)  # its own picture, as it was written
            tab.view_box.current(2)
            tab.view_box.event_generate("<<ComboboxSelected>>")
            self.assertEqual(picture(), without_worst)
        finally:
            app.destroy()

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_window_opens_the_report(self):
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            self.assertTrue(app.reports.open_report(self.path))
            self.assertEqual(len(app.reports.headline.rows), 17)
            self.assertGreaterEqual(len(app.reports.charts), 8)
            app.reports.step_chart(-1)
            self.assertIsNotNone(app.reports.picture.original)
            names = [c[2] for c in app.reports.charts]
            app.reports.show_chart(names.index("flight_boost"))
            menu = app.reports.view_box
            self.assertEqual(str(menu.cget("state")), "readonly")

            def choose(index):
                menu.current(index)
                menu.event_generate("<<ComboboxSelected>>")
                return app.reports.picture.original.tobytes()

            usual, no_percentiles, no_worst, median = (choose(i) for i in range(4))
            self.assertEqual(len({usual, no_percentiles, no_worst, median}), 4)
            app.reports.show_chart(names.index("layout"))  # nothing to hide on this one
            self.assertEqual(str(menu.cget("state")), "disabled")
            app.reports.show_chart(names.index("flight_boost"))  # the choice is remembered
            self.assertEqual(app.reports.picture.original.tobytes(), median)
            self.assertEqual(choose(0), usual)
            app.reports.pages.select(4)  # all runs
            app.update()
            self.assertEqual(len(app.reports.runs.rows), 7)
        finally:
            app.destroy()


@unittest.skipUnless(HAVE_SCREEN, "needs a display")
class DesignScreen(unittest.TestCase):
    def setUp(self):
        from clusterduck.gui.app import App

        self.app = App()
        self.app.withdraw()

    def tearDown(self):
        self.app.destroy()

    def test_import_shows_the_rocket(self):
        self.app.design.import_design(jobs.EXAMPLE)
        self.assertIsNotNone(self.app.design.vehicle)
        self.assertEqual(len(self.app.design.motors.rows), 3)
        self.assertEqual(len(self.app.simulate.failures), 3)
        self.assertTrue(self.app.simulate.out.get().startswith(
            os.path.join(jobs.RESULTS, "demo_cluster")))

    def test_unreadable_file_is_explained(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "broken.ork")
            write(path, "not a rocket")
            self.app.design.import_design(path)
        self.assertIsNone(self.app.design.vehicle)
        self.assertIn("could not be loaded", self.app.design.notes.get())

    def test_randomise_button_changes_the_seed(self):
        before = self.app.form()["seed"]
        self.app.simulate.seed_button.invoke()
        after = self.app.form()["seed"]
        self.assertNotEqual(after, before)
        self.assertTrue(after.isdigit())
        self.app.simulate.reset()
        self.assertEqual(self.app.form()["seed"], before)

    def test_overrides_reread_the_design(self):
        self.app.design.import_design(jobs.EXAMPLE)
        self.app.simulate.vars["dry_mass"].set("900")
        self.app.design.reload_if_changed()
        self.assertAlmostEqual(self.app.design.vehicle.struct_mass, 0.9, places=6)


if __name__ == "__main__":
    unittest.main()


class SafetyNotice(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.saved = os.environ["CLUSTERDUCK_CONFIG_DIR"]
        os.environ["CLUSTERDUCK_CONFIG_DIR"] = self.folder.name

    def tearDown(self):
        os.environ["CLUSTERDUCK_CONFIG_DIR"] = self.saved
        self.folder.cleanup()

    def test_acceptance_is_remembered(self):
        self.assertFalse(safety.acknowledged())
        safety.acknowledge()
        self.assertTrue(safety.acknowledged())

    def test_an_older_or_damaged_acceptance_asks_again(self):
        for text in ('{"version": 0}', "not json", "[1]"):
            write(os.path.join(self.folder.name, "safety.json"), text)
            self.assertFalse(safety.acknowledged(), text)

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_window_asks_once(self):
        from clusterduck.gui.app import App
        from clusterduck.gui.safety_dialog import SafetyDialog

        app = App()
        app.withdraw()
        try:
            app.update()
            time.sleep(0.3)
            app.update()
            notices = [w for w in app.winfo_children() if isinstance(w, SafetyDialog)]
            self.assertEqual(len(notices), 1)
            self.assertTrue(notices[0].first)
            notices[0].accept()
            self.assertTrue(safety.acknowledged())
        finally:
            app.destroy()
        app = App()
        app.withdraw()
        try:
            app.update()
            time.sleep(0.3)
            app.update()
            self.assertFalse([w for w in app.winfo_children() if isinstance(w, SafetyDialog)])
        finally:
            app.destroy()
