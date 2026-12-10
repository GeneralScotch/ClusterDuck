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
from clusterduck.gui import jobs, recent  # noqa: E402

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
    def test_landing_switches_and_the_heatmap_chart(self):
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            tab = app.reports
            self.assertTrue(tab.open_report(self.path))
            names = [c[2] for c in tab.charts]
            self.assertIn("landing_heatmap", names)  # a chart of its own, after the map
            self.assertGreater(names.index("landing_heatmap"), names.index("landing_map"))
            tab.show_chart(names.index("flight_boost"))
            self.assertEqual(str(tab.heatmap_box.cget("state")), "disabled")
            self.assertEqual(str(tab.switches["sigma"][1].cget("state")), "disabled")

            tab.show_chart(names.index("landing_map"))
            usable = {key for key, (_, box) in tab.switches.items()
                      if str(box.cget("state")) == "normal"}
            self.assertEqual(usable, {"sigma"})
            self.assertEqual(str(tab.heatmap_box.cget("state")), "disabled")
            usual = tab.picture.original.tobytes()
            tab.switches["sigma"][1].invoke()
            self.assertNotEqual(tab.picture.original.tobytes(), usual)
            tab.switches["sigma"][1].invoke()

            tab.show_chart(names.index("landing_heatmap"))
            self.assertEqual(str(tab.switches["sigma"][1].cget("state")), "disabled")
            self.assertEqual(str(tab.heatmap_box.cget("state")), "readonly")
            self.assertEqual(list(tab.heatmap_box.cget("values")), ["Rocket"])
            tab.heatmap_box.current(0)
            tab.heatmap_box.event_generate("<<ComboboxSelected>>")
            self.assertEqual(tab.layers.heatmap, 0)
            self.assertNotEqual(tab.picture.original.tobytes(), usual)
        finally:
            app.destroy()

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_window_opens_the_report(self):
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            self.assertTrue(app.reports.open_report(self.path))
            # the five shown as cards are left out of the list under them
            self.assertEqual(len(app.reports.headline.rows), 12)
            self.assertEqual(len(app.reports.cards.cards), 5)
            app.reports.pages.select(1)
            before = app.reports.chart_box.current()
            app.reports.arrow(1, app.reports.picture.canvas)
            self.assertEqual(app.reports.chart_box.current(), before + 1)
            app.reports.arrow(-1, app.reports.chart_box)  # the list keeps its own arrows
            self.assertEqual(app.reports.chart_box.current(), before + 1)
            app.reports.arrow(-1, app.reports.picture.canvas)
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
            app.reports.pages.select(app.reports.runs)
            app.update()
            self.assertEqual(len(app.reports.runs.rows), 7)
        finally:
            app.destroy()


def post_drop(hwnd, paths):
    """Send a window the message Explorer sends when files are dropped on it."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = (ctypes.c_void_p,)
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = (ctypes.c_void_p,)
    user32 = ctypes.WinDLL("user32")
    user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    names = ("\0".join(paths) + "\0\0").encode("utf-16-le")
    header = 20  # DROPFILES: offset of the names, drop point, non-client flag, wide flag
    memory = kernel32.GlobalAlloc(0x0042, header + len(names))  # moveable, zeroed
    data = kernel32.GlobalLock(memory)
    ctypes.memmove(data, (ctypes.c_uint32 * 5)(header, 0, 0, 0, 1), header)
    ctypes.memmove(data + header, names, len(names))
    kernel32.GlobalUnlock(memory)
    user32.PostMessageW(hwnd, 0x0233, memory, 0)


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

    def test_open_example_lets_you_choose(self):
        from unittest import mock

        from clusterduck.gui import design_tab

        picked = os.path.join(jobs.EXAMPLES, "starter_G80T.ork")
        with mock.patch.object(design_tab.filedialog, "askopenfilename",
                               return_value=picked) as ask:
            self.app.design.open_example()
        self.assertEqual(ask.call_args.kwargs["initialdir"], jobs.EXAMPLES)
        self.assertEqual(self.app.design.path, os.path.abspath(picked))
        with mock.patch.object(design_tab.filedialog, "askopenfilename", return_value=""):
            self.app.design.open_example()  # cancelled: the design stays as it was
        self.assertEqual(self.app.design.path, os.path.abspath(picked))

    def test_every_example_loads(self):
        designs = [os.path.join(jobs.EXAMPLES, name)
                   for name in sorted(os.listdir(jobs.EXAMPLES)) if name.endswith(".ork")]
        self.assertGreaterEqual(len(designs), 8)
        for path in designs:
            with self.subTest(design=os.path.basename(path)):
                self.app.design.import_design(path)
                self.assertIsNotNone(self.app.design.vehicle)

    def test_unreadable_file_is_explained(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "broken.ork")
            write(path, "not a rocket")
            self.app.design.import_design(path)
        self.assertIsNone(self.app.design.vehicle)
        self.assertIn("could not be loaded", self.app.design.notes.get())

    @unittest.skipUnless(sys.platform == "win32", "Windows drag and drop")
    def test_dropped_files_are_imported(self):
        design = self.app.design
        with tempfile.TemporaryDirectory() as folder:
            curve = os.path.join(folder, "mine.eng")
            write(curve, "; empty\n")
            post_drop(design.drawing.canvas.winfo_id(), [jobs.EXAMPLE, curve])
            deadline = time.time() + 10
            while design.vehicle is None and time.time() < deadline:
                self.app.update()
                time.sleep(0.02)
        self.assertEqual(design.path, os.path.abspath(jobs.EXAMPLE))
        self.assertIn(os.path.abspath(curve), design.motor_paths)
        self.assertIsNotNone(design.vehicle)

    def test_dropped_files_are_sorted(self):
        from clusterduck.gui.dropfiles import sort_dropped

        folders = {"C:/motors"}
        self.assertEqual(sort_dropped(["a.ORK", "b.eng", "C:/motors", "c.rse", "notes.txt", "m.db"],
                                      folders.__contains__),
                         (["a.ORK"], ["b.eng", "C:/motors", "c.rse", "m.db"], ["notes.txt"]))

    def test_randomise_button_changes_the_seed(self):
        before = self.app.form()["seed"]
        self.app.simulate.seed_button.invoke()
        after = self.app.form()["seed"]
        self.assertNotEqual(after, before)
        self.assertTrue(after.isdigit())
        self.app.simulate.reset()
        self.assertEqual(self.app.form()["seed"], before)

    def test_strip_follows_the_design(self):
        header = self.app.header
        self.assertEqual(header.name.cget("text"), "No design loaded")
        self.assertTrue(header.run.instate(["disabled"]))
        self.app.design.import_design(jobs.EXAMPLE)
        self.assertEqual(header.name.cget("text"), "demo_cluster.ork")
        self.assertEqual(header.motors.cget("text"), "3 motors")
        self.assertIn("1.57 cal", header.margin.cget("text"))
        self.assertTrue(header.run.instate(["!disabled"]))
        self.app.simulate.vars["dry_mass"].set("900")
        self.assertIn("Settings changed", header.margin.cget("text"))
        self.app.design.reload_if_changed()
        self.assertIn("Static margin", header.margin.cget("text"))

    def test_strip_warns_of_a_low_margin(self):
        self.app.simulate.vars["dry_cg"].set("560")
        self.app.design.import_design(jobs.EXAMPLE)
        self.assertIn("below 1", self.app.header.margin.cget("text"))
        self.assertEqual(str(self.app.header.margin.cget("style")), "Warning.Strip.TLabel")

    def test_opened_designs_are_remembered(self):
        self.app.design.import_design(jobs.EXAMPLE)
        self.assertEqual(recent.designs()[0], os.path.abspath(jobs.EXAMPLE))
        self.app.fill_recent()
        self.assertIn("demo_cluster.ork", self.app.recent_menu.entrycget(0, "label"))

    def test_run_is_offered_only_with_a_design(self):
        self.app._set_run_menu()
        self.assertEqual(str(self.app.run_menu.entrycget("Run simulation", "state")), "disabled")
        self.app.design.import_design(jobs.EXAMPLE)
        self.app._set_run_menu()
        self.assertEqual(str(self.app.run_menu.entrycget("Run simulation", "state")), "normal")

    def test_dark_mode_is_grey_and_remembered(self):
        from tkinter import ttk

        from clusterduck.gui import prefs, theme

        self.addCleanup(prefs.save, dark=False)
        self.app.design.import_design(jobs.EXAMPLE)
        self.app.toggle_dark()
        self.assertTrue(prefs.load()["dark"])
        self.assertEqual(ttk.Style(self.app).theme_use(), "clam")
        back = theme.DARK["bg"]
        self.assertNotEqual(back, "#000000")
        self.assertEqual(self.app.cget("background"), back)
        self.assertEqual(self.app.design.drawing.canvas.cget("background"), theme.DARK["surface"])
        dialog = self.app.simulate.set_up_weather()
        self.assertEqual(dialog.canvas.cget("background"), back)
        dialog.destroy()
        self.app.toggle_dark()
        self.assertFalse(prefs.load()["dark"])
        self.assertEqual(ttk.Style(self.app).theme_use(), self.app.native_theme)
        self.assertEqual(self.app.design.drawing.canvas.cget("background"), "#ffffff")
        self.app.toggle_dark()  # a second time round must not trip over its own styles
        self.app.toggle_dark()

    def test_cards_show_the_key_numbers(self):
        self.app.design.import_design(jobs.EXAMPLE)
        cards = self.app.design.cards.cards
        self.assertEqual(cards["Mass at liftoff"].value.cget("text"), "380 g")
        self.assertEqual(cards["Margin at liftoff"].value.cget("text"), "1.57 cal")
        self.assertFalse(cards["Margin at liftoff"].warning)
        self.app.simulate.vars["dry_cg"].set("560")
        self.app.design.reload_if_changed()
        self.assertTrue(self.app.design.cards.cards["Margin at liftoff"].warning)

    def test_folded_headings_count_changed_settings(self):
        simulate = self.app.simulate
        section = simulate.sections["Thrust curve"]
        self.assertFalse(section.opened)
        self.assertEqual(section.badge, "")
        simulate.vars["noise"].set("9")
        self.assertEqual(section.badge, "1 changed")
        self.app.design.import_design(jobs.EXAMPLE)
        simulate.failures[0].set(True)
        simulate.update_badges()
        self.assertEqual(simulate.sections["Ignition"].badge, "1 changed")
        simulate.reset()
        self.assertEqual((section.badge, simulate.sections["Ignition"].badge), ("", ""))

    def test_progress_follows_the_run(self):
        simulate = self.app.simulate
        simulate._started = time.monotonic() - 10
        simulate.follow("  Simulating: 250/501 runs")
        self.assertEqual(str(simulate.progress.cget("mode")), "determinate")
        self.assertEqual(float(simulate.progress.cget("value")), 250)
        self.assertIn("about 10 s of runs left", simulate.status.cget("text"))
        simulate.follow("  Extra study: ignition scatter only")
        self.assertEqual(str(simulate.progress.cget("mode")), "indeterminate")
        simulate.progress.stop()

    def test_log_is_hidden_until_asked_for(self):
        simulate = self.app.simulate
        self.assertFalse(simulate.log_shown)
        simulate.log_button.invoke()
        self.assertTrue(simulate.log_shown)

    def test_overrides_reread_the_design(self):
        self.app.design.import_design(jobs.EXAMPLE)
        self.app.simulate.vars["dry_mass"].set("900")
        self.app.design.reload_if_changed()
        self.assertAlmostEqual(self.app.design.vehicle.struct_mass, 0.9, places=6)


if __name__ == "__main__":
    unittest.main()


class RunProgress(unittest.TestCase):
    def test_only_progress_lines_are_counted(self):
        self.assertEqual(jobs.run_progress("  Simulating: 250/301 runs"), (250, 301))
        for line in ("  Drawing charts...", "Simulating: 5/0 runs", "Simulating: 9/3 runs"):
            self.assertIsNone(jobs.run_progress(line), line)

    def test_time_left(self):
        self.assertEqual(jobs.time_left(100, 400, 10), "about 30 s of runs left")
        self.assertEqual(jobs.time_left(100, 1000, 60), "about 9 min of runs left")
        self.assertEqual(jobs.time_left(301, 301, 5), "")


class RecentDesigns(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.saved = os.environ["CLUSTERDUCK_CONFIG_DIR"]
        os.environ["CLUSTERDUCK_CONFIG_DIR"] = self.folder.name

    def tearDown(self):
        os.environ["CLUSTERDUCK_CONFIG_DIR"] = self.saved
        self.folder.cleanup()

    def test_newest_first_without_repeats_or_missing_files(self):
        paths = [os.path.join(self.folder.name, f"{i}.ork") for i in range(recent.LIMIT + 2)]
        for path in paths:
            write(path)
            recent.add(path)
        recent.add(paths[-3])
        found = recent.designs()
        self.assertEqual(found[0], paths[-3])
        self.assertEqual(len(found), recent.LIMIT)
        self.assertEqual(len(set(found)), recent.LIMIT)
        os.remove(paths[-3])
        self.assertNotIn(paths[-3], recent.designs())

    def test_a_damaged_list_is_ignored(self):
        for text in ("not json", "5", "[1, 2]"):
            write(os.path.join(self.folder.name, "recent.json"), text)
            self.assertEqual(recent.designs(), [], text)


class SavedFiles(unittest.TestCase):
    """Settings files and whole simulation files, without the window."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.dir = self.folder.name

    def tearDown(self):
        self.folder.cleanup()

    def test_settings_round_trip_without_the_design_choices(self):
        from clusterduck.gui import saved

        form = jobs.default_form()
        form.update(runs="77", weather="multilayer", descent=False, fail_motor=[2],
                    dry_mass="1234", config="3", motor="F15")
        path = os.path.join(self.dir, "a.cdconfig")
        saved.write_settings(path, form)
        settings = saved.read_settings(path)
        self.assertNotIn("config", settings)
        self.assertNotIn("motor", settings)
        shown, notes = saved.apply_settings(settings, jobs.default_form(), 3)
        self.assertEqual(notes, [])
        for key in ("runs", "weather", "descent", "fail_motor", "dry_mass"):
            self.assertEqual(shown[key], form[key], key)

    def test_missing_unknown_and_bad_settings(self):
        from clusterduck.gui import saved

        defaults = jobs.default_form()
        shown, notes = saved.apply_settings(
            {"runs": 50, "from_the_future": 1, "weather": "hurricane", "descent": "yes",
             "fail_motor": [1, 4]}, defaults, 3)
        self.assertEqual(shown["runs"], "50")
        self.assertNotIn("from_the_future", shown)
        self.assertEqual(shown["seed"], defaults["seed"])
        self.assertEqual(shown["weather"], defaults["weather"])
        self.assertEqual(shown["descent"], defaults["descent"])
        self.assertEqual(shown["fail_motor"], [1])
        self.assertEqual(len(notes), 3)

    def test_damaged_files_are_refused(self):
        from clusterduck.gui import saved

        for name, text in (("a.cdconfig", "not json"), ("b.cdconfig", "[1]"),
                           ("c.cdconfig", '{"clusterduck": "settings", "version": 99, '
                                          '"settings": {}}')):
            path = os.path.join(self.dir, name)
            write(path, text)
            with self.assertRaises(ValueError, msg=name):
                saved.read_settings(path)
        path = os.path.join(self.dir, "d.cdsim")
        write(path, "PK not really a zip")
        with self.assertRaises(ValueError):
            saved.open_simulation(path, os.path.join(self.dir, "opened"))

    def test_simulation_carries_the_design_curves_and_weather(self):
        from clusterduck.gui import saved

        source = os.path.join(self.dir, "source")
        design = os.path.join(source, "rocket.ork")
        write(design, "design")
        write(os.path.join(source, "near.eng"), "; near")
        write(os.path.join(self.dir, "mine", "own.rse"), "<engines/>")
        write(os.path.join(self.dir, "mine", "openrocket_motors.db"), "big")
        weather = os.path.join(self.dir, "wind.csv")
        write(weather, "altitude,speed")
        form = jobs.default_form()
        form.update(runs="12", config="2", weather_file=weather)
        path = os.path.join(self.dir, "trip.cdsim")
        saved.write_simulation(path, form, design, [os.path.join(self.dir, "mine")])

        opened = os.path.join(self.dir, "opened")
        found, settings, choices, folder = saved.open_simulation(path, opened)
        self.assertEqual(found, os.path.join(opened, "trip", "rocket.ork"))
        self.assertEqual(sorted(os.listdir(folder)),
                         ["near.eng", "own.rse", "rocket.ork", "weather"])
        self.assertEqual(settings["runs"], "12")
        self.assertEqual(choices["config"], "2")
        with open(settings["weather_file"], encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "altitude,speed")
        # opened again: the same folder is reused; a different file gets its own
        self.assertEqual(saved.open_simulation(path, opened)[3], folder)
        write(os.path.join(source, "near.eng"), "; changed")
        saved.write_simulation(path, form, design, [])
        self.assertEqual(saved.open_simulation(path, opened)[3], folder + "_2")

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_window_saves_and_loads_a_simulation(self):
        from clusterduck.gui import saved
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            app.design.import_design(jobs.EXAMPLE)
            app.simulate.vars["runs"].set("33")
            app.simulate.failures[1].set(True)
            path = os.path.join(self.dir, "demo.cdsim")
            saved.write_simulation(path, app.form(), app.design.path, app.design.motor_paths)
            settings = os.path.join(self.dir, "demo.cdconfig")
            saved.write_settings(settings, app.simulate.values())

            app.simulate.reset()
            app.design.path = None
            app.design.vehicle = None
            original, saved.OPENED = saved.OPENED, os.path.join(self.dir, "opened")
            try:
                app.open_simulation(path)
            finally:
                saved.OPENED = original
            self.assertIsNotNone(app.design.vehicle)
            self.assertTrue(app.design.path.startswith(os.path.join(self.dir, "opened")))
            self.assertEqual(app.form()["runs"], "33")
            self.assertEqual(app.form()["fail_motor"], [2])

            app.simulate.reset()
            self.assertEqual(app.simulate.apply(saved.read_settings(settings)), [])
            self.assertEqual(app.form()["runs"], "33")
        finally:
            app.destroy()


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


@unittest.skipUnless(HAVE_SCREEN, "needs a display")
class AnimationScreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        out = os.path.join(cls.folder.name, "stages")
        form = jobs.default_form()
        form.update(runs="3", breakdown=False)
        design = os.path.join(jobs.EXAMPLES, "two_stage_I435T_I284W.ork")
        run_job(jobs.run_arguments(design, [], form, out))
        cls.path = os.path.join(out, "report.html")

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def setUp(self):
        from clusterduck.gui.app import App

        self.app = App()
        self.errors = []
        self.app.report_callback_exception = lambda *error: self.errors.append(error)

    def tearDown(self):
        self.app.destroy()

    def pump(self, seconds=0.2, until=None):
        end = time.time() + seconds
        while time.time() < end and not (until and until()):
            self.app.update()
            time.sleep(0.02)

    def test_it_is_made_only_when_asked_for(self):
        app, tab = self.app, self.app.animation
        self.assertTrue(app.bind_all("<Control-Key-4>"))
        app.show_animation()
        self.pump()
        self.assertTrue(app.on_view())  # the 3D view page of the report in Results
        self.assertEqual(app.help_topic(), "animation")
        self.assertEqual(tab.heading.cget("text"), "No report open")
        self.assertTrue(app.reports.open_report(self.path))
        tab.refresh()
        self.assertEqual(str(tab.button.cget("text")), "Create animation")
        self.assertIn("flat", tab.text.cget("text"))  # the design has no launch site
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.path),
                                                     "animation.npz")))
        self.assertEqual(self.errors, [])

    def test_making_and_watching_one(self):
        app, tab = self.app, self.app.animation
        self.assertTrue(app.reports.open_report(self.path))
        app.show_animation()
        self.pump()
        if not os.path.exists(os.path.join(os.path.dirname(self.path), "animation.npz")):
            tab.create()
            self.pump(240, until=lambda: tab.job is None)
        self.pump(0.5)
        if tab.scene is None and "cannot be shown" in tab.heading.cget("text"):
            self.skipTest("no OpenGL here")
        self.assertIsNotNone(tab.scene, tab.text.cget("text"))
        cameras = list(tab.camera_box.cget("values"))
        self.assertEqual(cameras, ["Follow Sustainer", "Follow Booster", "From the pad",
                                   "Overview of the flight"])
        self.assertGreater(len(tab.events.rows), 5)
        # without a map there is nothing for its two switches to hide
        self.assertEqual(tab.graphics_menu.entrycget("Hills", "state"), "disabled")
        for index in range(len(cameras)):
            tab.camera_box.current(index)
            tab._camera_picked()
            tab.render()

        start = tab.time
        tab.step(1)
        self.assertGreater(tab.time, start)
        tab.step(-1)
        self.assertEqual(tab.time, start)
        tab.space(tab.view)  # the space bar plays, unless a button has it
        self.assertTrue(tab.playing)
        self.pump(0.6)
        self.assertGreater(tab.time, start + 0.2)
        tab.space(tab.play_button)
        self.assertTrue(tab.playing)
        tab.toggle()
        self.assertFalse(tab.playing)
        tab.restart()
        self.assertEqual(tab.time, tab.scene.playback.start)
        # from the start, so that however far playing got, the event is not the one marked
        self.pump()
        tab.events.tree.selection_set("3")
        self.pump()
        self.assertAlmostEqual(tab.time, tab.scene.animation.events[3]["t"])

        tab.graphics_menu.invoke("Information bar")
        tab.graphics_menu.invoke("Name labels")
        self.assertEqual((tab.graphics["bar"], tab.graphics["labels"], tab.graphics["paths"]),
                         (False, False, True))
        tab.graphics_menu.invoke("Low quality")
        self.pump()
        tab.render()
        self.assertEqual(tab.graphics["quality"], "low")
        from clusterduck.gui.animation_tab import saved_graphics

        self.assertEqual(saved_graphics(), (tab.graphics, True))
        app.toggle_dark()
        self.pump()
        tab.render()
        app.toggle_dark()

        tab.play()
        app.reports.pages.select(0)  # another page of the report
        self.pump()
        self.assertFalse(tab.playing)  # not left running out of sight
        app.show_animation()
        self.pump()
        tab.play()
        app.show_setup()  # another space
        self.pump()
        self.assertFalse(tab.playing)
        app.show_animation()
        self.pump()
        self.assertIsNotNone(tab.view)
        self.assertEqual(self.errors, [])
        from clusterduck.gui import prefs

        prefs.save(graphics={})


@unittest.skipUnless(HAVE_SCREEN, "needs a display")
class OhDuckDetail(unittest.TestCase):
    """The slider on the OhDuck tab, from fast to detailed."""

    def setUp(self):
        from clusterduck.gui import prefs
        from clusterduck.gui.app import App

        prefs.save(search_detail=None)
        self.app = App()
        self.errors = []
        self.app.report_callback_exception = lambda *error: self.errors.append(error)

    def tearDown(self):
        self.app.destroy()
        self.assertEqual(self.errors, [])

    def pump(self, seconds, until):
        end = time.time() + seconds
        while time.time() < end and not until():
            self.app.update()
            time.sleep(0.02)

    def test_it_stops_at_the_levels_is_remembered_and_flies_again(self):
        from clusterduck import searchday
        from clusterduck.gui import prefs

        tab = self.app.ohduck
        self.assertEqual(tab.detail, 1)
        self.assertIn("250 runs a search, 400 a pack case", tab.detail_note.cget("text"))
        tab.detail_scale.set(2.4)
        self.app.update()
        self.assertEqual(float(tab.detail_scale.get()), 2.0)
        self.assertEqual(tab.detail, 2)
        self.assertEqual(prefs.load()["search_detail"], 2)
        self.assertIn("500 runs a search, 800 a pack case", tab.detail_note.cget("text"))
        self.assertEqual(self.app.form()["search_detail"], 2)

        args = cli.build_parser().parse_args([os.path.join(jobs.EXAMPLES, "starter_G80T.ork")])
        rocket, vehicle = cli.load_vehicle(args)
        search = searchday.Search("starter", vehicle, cli.flight_settings(
            args, rocket, vehicle, CONFIG.name), detail=tab.detail)
        search.timeline = {}  # as though set up
        tab.search, flown = search, []
        tab._changed = lambda: flown.append(tab.search.runs)
        tab.detail_scale.set(4)
        self.pump(3, lambda: flown)
        self.assertEqual(flown, [1992])
        self.assertEqual(search.detail, 4)
        self.assertIn("2,000 runs a search, 3,200 a pack case", tab.detail_note.cget("text"))


class ForecastQuestion(unittest.TestCase):
    """The question asked before a run that would fly a forecast an earlier run kept."""

    def setUp(self):
        import datetime as dt

        from clusterduck import weather as wx, weatherdata as wd
        from clusterduck.gui.app import App

        self.wd, self.wx = wd, wx
        self.app = App()
        self.app.withdraw()
        self.errors = []
        self.app.report_callback_exception = lambda *error: self.errors.append(error)
        self.app.design.import_design(jobs.EXAMPLE)
        self.tab = self.app.simulate
        launch = wd.utc_now() + dt.timedelta(days=1)
        self.form = jobs.default_form()
        self.form.update(weather="advanced", weather_source="forecast", lat="52.9", lon="-1.2",
                         launch_date=f"{launch:%Y-%m-%d %H}:00")
        self.arguments = jobs.run_arguments(jobs.EXAMPLE, [], self.form, self.tab.out.get())
        rocket = self.app.design.vehicle.rocket
        self.request = cli.weather_request(jobs.parse_options(self.arguments), rocket)
        fetched = wd.utc_now() - dt.timedelta(hours=3, minutes=12)
        self.kept = wd.Advanced((wx.standard_profile(),), "Met Office UKV 2 km forecast (test)",
                                f"{fetched:%Y-%m-%d %H:%M} UTC")
        wd.keep(self.request, self.kept, 100.0)

    def tearDown(self):
        os.remove(os.path.join(self.wd.store_folder(), self.wd._store_name(self.request)))
        self.app.destroy()
        self.assertEqual(self.errors, [])

    def run_with(self, answer):
        """Press Run, answering the question with answer; returns (what was asked, the
        arguments of the job started or None)."""
        from unittest import mock

        from clusterduck.gui import forecast_age, simulate_tab

        started = []

        def job(arguments):
            started.append(arguments)
            raise OSError("stopped by the test")

        with (mock.patch.object(self.app, "form", return_value=self.form),
              mock.patch.object(forecast_age.messagebox, "askyesnocancel",
                                return_value=answer) as asked,
              mock.patch.object(simulate_tab.jobs, "Job", job),
              mock.patch.object(simulate_tab.messagebox, "showerror")):
            self.tab.run()
        return asked, (started[0] if started else None)

    def test_it_says_how_old_the_forecast_is(self):
        asked, _ = self.run_with(False)
        title, text = asked.call_args.args
        self.assertIn("fresh forecast", title)
        self.assertIn("3 h 12 min", text)
        self.assertIn("Met Office UKV 2 km forecast (test)", text)

    def test_yes_downloads_a_fresh_one_no_flies_the_kept_one_cancel_stops(self):
        _, arguments = self.run_with(True)
        self.assertIn("--weather-refresh", arguments)
        _, arguments = self.run_with(False)
        self.assertIsNotNone(arguments)
        self.assertNotIn("--weather-refresh", arguments)
        _, arguments = self.run_with(None)
        self.assertIsNone(arguments)  # no run was started

    def test_ohduck_asks_too_for_a_search_and_for_a_pack(self):
        from unittest import mock

        from clusterduck.gui import forecast_age

        tab = self.app.ohduck
        tab.when.delete(0, "end")
        tab.when.insert(0, self.form["launch_date"])
        for pack in (False, True):
            with (mock.patch.object(self.app, "form", return_value=self.form),
                  mock.patch.object(forecast_age.messagebox, "askyesnocancel",
                                    return_value=True) as asked):
                arguments, args = tab._run_options(self.tab.out.get(), pack)
            self.assertEqual(asked.call_count, 1, pack)
            self.assertIn("--weather-refresh", arguments)
            self.assertTrue(args.weather_refresh)
            with (mock.patch.object(self.app, "form", return_value=self.form),
                  mock.patch.object(forecast_age.messagebox, "askyesnocancel",
                                    return_value=False)):
                arguments, args = tab._run_options(self.tab.out.get(), pack)
            self.assertNotIn("--weather-refresh", arguments)
            self.assertFalse(args.weather_refresh)
            with (mock.patch.object(self.app, "form", return_value=self.form),
                  mock.patch.object(forecast_age.messagebox, "askyesnocancel",
                                    return_value=None)):
                self.assertIsNone(tab._run_options(self.tab.out.get(), pack))

    def test_it_is_not_asked_when_nothing_is_kept_or_a_download_was_asked_for(self):
        self.form["weather_refresh"] = True  # "Download again" is ticked
        asked, arguments = self.run_with(None)
        asked.assert_not_called()
        self.assertIsNotNone(arguments)
        self.form["weather_refresh"] = False
        self.form["lat"] = "53.9"  # a site nothing is kept for
        asked, arguments = self.run_with(None)
        asked.assert_not_called()
        self.assertIsNotNone(arguments)


class HelpPages(unittest.TestCase):
    """The help topics and the line of help for each setting."""

    def test_every_topic_has_a_page(self):
        from clusterduck import helptext

        for topic in helptext.topic_ids():
            self.assertTrue(helptext.read(topic).startswith("# "), topic)
        files = {name[:-3] for name in os.listdir(helptext.FOLDER) if name.endswith(".md")}
        self.assertEqual(files, set(helptext.topic_ids()))

    def test_links_go_to_pages_that_exist(self):
        from clusterduck import helptext

        for topic in helptext.topic_ids():
            for target in helptext.links(topic):
                self.assertIn(target, helptext.TITLES, f"{topic} links to {target}")

    def test_every_setting_has_help(self):
        from clusterduck import helptext

        keys = [f.key for f in jobs.FIELDS] + list(jobs.WEATHER_KEYS) + [
            "breakdown", "sweep", "sweep_levels", "fail_motor", "no_saved_calibration",
            "descent", "weather_refresh", "terrain"]
        for key in keys:
            self.assertTrue(helptext.SETTINGS.get(key, "").strip(), f"no help for {key}")
        listing = helptext.page("simulate")
        for field in jobs.FIELDS:
            self.assertIn(field.label, listing)
        self.assertNotIn("{{settings}}", listing)

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_f1_opens_the_page_for_the_tab(self):
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            for show, topic in ((app.show_design, "design"), (app.show_simulation, "simulate"),
                                (app.show_reports, "reports"),
                                (app.show_animation, "animation")):
                show()
                app.update()
                app.update()
                self.assertTrue(app.bind_all("<F1>"))  # a hidden window cannot be sent keys
                window = app.show_help()
                self.assertIsNotNone(window)
                self.assertEqual(window.topic, topic)
            self.assertEqual(len([w for w in app.winfo_children()
                                  if w.winfo_class() == "Toplevel"
                                  and w.title() == "ClusterDuck - Help"]), 1)
            window.close()
            self.assertIsNone(app.help_window)
        finally:
            app.destroy()

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_the_window_shows_every_page_in_both_modes(self):
        from clusterduck import helptext
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            window = app.show_help("start")
            for dark in (False, True):
                app.dark.set(dark)
                app.dark_changed()
                for topic in helptext.topic_ids():
                    window.show(topic)
                    app.update()
                    self.assertIn(helptext.TITLES[topic].split()[0],
                                  window.text.get("1.0", "end"))
                    self.assertNotIn("{{", window.text.get("1.0", "end"))
            window.show("start")
            window.follow("help:glossary")
            self.assertEqual(window.topic, "glossary")
            window.back()
            self.assertEqual(window.topic, "start")
            window.query.set("tilt")
            app.update()
            self.assertIn("staging", window.visible)
            self.assertNotIn("glossary", window.visible)
            window.query.set("qqqqq")
            self.assertEqual(window.visible, [])
        finally:
            app.destroy()

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_a_group_help_button_scrolls_to_its_group(self):
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            app.show_simulation()
            window = app.show_help("simulate", "Ignition")
            app.update()
            self.assertIn("ignition", window.anchors)
            self.assertEqual(window.topic, "simulate")
        finally:
            app.destroy()

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_f1_in_the_weather_window_opens_the_weather_page(self):
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            app.show_simulation()
            dialog = app.simulate.set_up_weather()
            app.update()
            self.assertEqual(app.help_topic(), "weather")
            window = app.show_help()
            self.assertEqual(window.topic, "weather")
            window.close()
            self.assertIs(app.grab_current(), dialog)  # the dialog is modal again
            dialog.destroy()
        finally:
            app.destroy()

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_tips_appear_and_go(self):
        from clusterduck import helptext
        from clusterduck.gui.app import App
        from clusterduck.gui.tooltip import Tooltip

        app = App()
        app.show_simulation()
        try:
            app.update()
            box = app.simulate.boxes["runs"]
            tip = Tooltip(box, helptext.SETTINGS["runs"])
            tip.show()
            self.assertIsNotNone(tip.tip)
            tip.hide()
            self.assertIsNone(tip.tip)
        finally:
            app.destroy()
