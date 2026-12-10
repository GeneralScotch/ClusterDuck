"""Speed levels: what is found about the computer, and the levels worked out from it.  Run with:
python -m unittest discover tests

The arithmetic is tried on pretend computers of many sizes, since only one real one is to hand.
"""

import contextlib
import io
import itertools
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

CONFIG = tempfile.TemporaryDirectory()
os.environ["CLUSTERDUCK_CONFIG_DIR"] = CONFIG.name

from clusterduck import cli, hardware, parallel, safety  # noqa: E402
from clusterduck.hardware import Machine  # noqa: E402

GB = 2**30

try:
    import tkinter

    tkinter.Tk().destroy()
    HAVE_SCREEN = True
except Exception:  # no Tk or no display
    HAVE_SCREEN = False


def offered(logical, physical, gigabytes=16.0):
    memory = None if gigabytes is None else int(gigabytes * GB)
    return [(level.name, level.workers) for level in hardware.levels(Machine(logical, physical, memory))]


class Levels(unittest.TestCase):
    def test_eight_cores(self):
        self.assertEqual(offered(8, 8), [("minimum", 1), ("low", 2), ("medium", 4), ("high", 7),
                                         ("maximum", 8)])

    def test_hyper_threading_counts_a_pair_once_except_for_maximum(self):
        self.assertEqual(offered(16, 8), [("minimum", 1), ("low", 2), ("medium", 4), ("high", 7),
                                          ("maximum", 16)])

    def test_six_and_twelve_cores(self):
        self.assertEqual(offered(6, 6), [("minimum", 1), ("low", 2), ("medium", 3), ("high", 5),
                                         ("maximum", 6)])
        self.assertEqual(offered(12, 12), [("minimum", 1), ("low", 3), ("medium", 6), ("high", 11),
                                           ("maximum", 12)])

    def test_one_core_has_only_one_level(self):
        self.assertEqual(offered(1, 1), [("minimum", 1)])

    def test_two_cores_offer_one_or_both(self):
        self.assertEqual(offered(2, 2), [("minimum", 1), ("maximum", 2)])

    def test_four_cores(self):
        self.assertEqual(offered(4, 4), [("minimum", 1), ("medium", 2), ("high", 3), ("maximum", 4)])

    def test_a_dual_core_with_threads_still_gets_two_workers_by_default(self):
        self.assertEqual(offered(4, 2), [("minimum", 1), ("high", 2), ("maximum", 4)])

    def test_high_leaves_a_core_free(self):
        for cores in range(3, 65):
            level = hardware.resolve("high", Machine(cores, cores, 64 * GB))
            self.assertEqual(level.workers, min(cores - 1, hardware.CEILING), cores)

    def test_no_more_than_windows_can_wait_on(self):
        self.assertEqual(offered(256, 128, 2048), [("minimum", 1), ("low", 32),
                                                   ("maximum", hardware.CEILING)])
        self.assertLessEqual(hardware.CEILING, 61)

    def test_the_levels_on_offer_do_not_depend_on_the_free_memory(self):
        full = offered(16, 8, 64)
        for gigabytes in (None, 0.01, 0.5, 1.0, 1.5, 4, 16):
            self.assertEqual(offered(16, 8, gigabytes), full, gigabytes)

    def test_little_memory_holds_back_all_but_maximum(self):
        small = Machine(16, 8, int(1.5 * GB))  # room for 3 workers
        self.assertEqual(hardware.memory_limit(small), 3)
        got = {name: hardware.workers_for(name, small) for name in hardware.LEVELS}
        self.assertEqual(got, {"minimum": 1, "low": 2, "medium": 3, "high": 3, "maximum": 16})
        nothing = Machine(16, 8, int(0.01 * GB))
        self.assertEqual([hardware.workers_for(n, nothing) for n in hardware.LEVELS],
                         [1, 1, 1, 1, 16])

    def test_plenty_of_memory_holds_nothing_back(self):
        big = Machine(16, 8, 64 * GB)
        for level in hardware.levels(big):
            self.assertEqual(hardware.workers_for(level.name, big), level.workers)
            self.assertEqual(hardware.memory_note(level.name, big), "")
        self.assertEqual(hardware.memory_note("maximum", Machine(16, 8, None)), "")

    def test_the_note_says_what_is_held_back_and_why(self):
        small = Machine(8, 8, int(1.0 * GB))  # room for 2 workers
        note = hardware.memory_note("high", small)
        self.assertIn("1.0 GB", note)
        self.assertIn("2 workers", note)
        self.assertIn("instead of the 7 of high", note)
        warning = hardware.memory_note("maximum", small)
        self.assertIn("8", warning)
        self.assertIn("slow the computer down", warning)
        self.assertEqual(hardware.memory_note("minimum", small), "")
        self.assertEqual(hardware.memory_note("low", small), "")  # 2 fit, 2 asked for

    def test_memory_not_known_is_no_limit(self):
        self.assertEqual(offered(8, 8, None)[-1], ("maximum", 8))

    def test_every_pretend_computer_gets_sensible_levels(self):
        for logical, ratio, gigabytes in itertools.product(
                list(range(1, 33)) + [48, 64, 96, 128, 256], (1, 2), (None, 0.1, 1, 4, 16, 128)):
            physical = max(1, logical // ratio)
            machine = Machine(logical, physical, None if gigabytes is None else int(gigabytes * GB))
            shown = hardware.levels(machine)
            numbers = [level.workers for level in shown]
            where = f"{logical} logical, {physical} physical, {gigabytes} GB"
            self.assertEqual(shown[0].name, "minimum", where)
            self.assertEqual(numbers[0], 1, where)
            self.assertEqual(numbers, sorted(set(numbers)), where)  # rising, none twice
            self.assertEqual(shown, hardware.levels(Machine(logical, physical, None)), where)
            for level in shown:
                self.assertTrue(1 <= level.workers <= min(logical, hardware.CEILING), where)
                used = hardware.workers_for(level.name, machine)
                self.assertTrue(1 <= used <= level.workers, where)
                if level.name != "maximum":
                    self.assertLessEqual(used, hardware.memory_limit(machine), where)
                else:
                    self.assertEqual(used, level.workers, where)
            default = hardware.resolve(hardware.DEFAULT, machine)
            self.assertIn(default, shown, where)
            if physical >= 3:
                self.assertEqual(default.workers, min(physical - 1, hardware.CEILING), where)

    def test_a_level_left_out_gives_the_one_it_comes_to(self):
        machine = Machine(2, 2, 8 * GB)
        self.assertEqual(hardware.resolve("high", machine).name, "minimum")
        self.assertEqual(hardware.resolve("low", machine).name, "minimum")
        self.assertEqual(hardware.resolve("maximum", machine).name, "maximum")

    def test_a_name_not_known_is_the_default(self):
        machine = Machine(8, 8, 16 * GB)
        self.assertEqual(hardware.resolve("warp", machine), hardware.resolve("high", machine))
        self.assertEqual(hardware.workers_for("warp", machine), 7)

    def test_the_words_say_what_a_level_comes_to(self):
        machine = Machine(8, 8, 16 * GB)
        high = hardware.resolve("high", machine)
        self.assertEqual(hardware.label(high, machine), "7 of 8 cores")
        self.assertIn("1 process", hardware.label(hardware.resolve("minimum", machine), machine))
        threaded = Machine(16, 8, 16 * GB)
        self.assertEqual(hardware.label(hardware.resolve("maximum", threaded), threaded),
                         "16 of 16 threads")

    def test_the_description_names_every_level_offered_and_the_default(self):
        machine = Machine(8, 8, 16 * GB)
        text = hardware.describe(machine)
        for level in hardware.levels(machine):
            self.assertIn(level.name, text)
        self.assertEqual(text.count("(the default)"), 1)
        self.assertIn("high     7 of 8 cores  (the default)", text)
        self.assertNotIn("held", text)
        self.assertIn("not known", hardware.describe(Machine(4, 4, None)))

    def test_the_description_says_where_memory_holds_a_level_back(self):
        text = hardware.describe(Machine(8, 8, int(1.0 * GB)))
        self.assertIn("(the default; held to 2 for now by the free memory)", text)
        self.assertIn("maximum  8 of 8 cores  (not held back, but more than the free memory "
                      "holds)", text)
        self.assertNotIn("low      2 of 8 cores  (", text)


class Detection(unittest.TestCase):
    def test_this_computer_is_found(self):
        machine = hardware.detect()
        self.assertTrue(1 <= machine.physical <= machine.logical <= (os.cpu_count() or 1))
        self.assertTrue(machine.memory is None or machine.memory > 0)

    def test_hyper_threading_is_the_ratio_of_cores_to_threads(self):
        with mock.patch.object(hardware.sys, "platform", "win32"), \
                mock.patch.object(hardware, "_windows_cores", return_value=(4, 8)):
            self.assertEqual(hardware._physical(8), 4)
            self.assertEqual(hardware._physical(4), 2)  # a program held to half of the threads
            self.assertEqual(hardware._physical(3), 2)
            self.assertEqual(hardware._physical(1), 1)

    def test_when_the_system_cannot_say_every_processor_is_a_core(self):
        with mock.patch.object(hardware.sys, "platform", "win32"), \
                mock.patch.object(hardware, "_windows_cores", return_value=None):
            self.assertEqual(hardware._physical(8), 8)
        with mock.patch.object(hardware.sys, "platform", "win32"), \
                mock.patch.object(hardware, "_windows_cores", side_effect=OSError):
            self.assertEqual(hardware._physical(6), 6)
        with mock.patch.object(hardware.sys, "platform", "darwin"), \
                mock.patch.object(hardware, "_sysctl", return_value=None):
            self.assertEqual(hardware._physical(8), 8)
        with mock.patch.object(hardware.sys, "platform", "plan9"):
            self.assertEqual(hardware._physical(8), 8)

    def test_a_mac_counts_its_cores_from_sysctl(self):
        answers = {"hw.physicalcpu": 4, "hw.logicalcpu": 8}
        with mock.patch.object(hardware.sys, "platform", "darwin"), \
                mock.patch.object(hardware, "_sysctl", side_effect=answers.get):
            self.assertEqual(hardware._physical(8), 4)

    def test_a_container_limit_holds_the_count_down(self):
        with mock.patch.object(hardware.sys, "platform", "linux"), \
                mock.patch.object(hardware.os, "cpu_count", return_value=32), \
                mock.patch.object(hardware, "_cgroup_processors", return_value=3):
            self.assertLessEqual(hardware._usable(), 3)
            self.assertGreaterEqual(hardware._usable(), 1)

    def test_the_count_is_at_least_one_whatever_is_said(self):
        with mock.patch.object(hardware.os, "cpu_count", return_value=None):
            self.assertGreaterEqual(hardware._usable(), 1)

    def test_free_memory_is_a_positive_number_or_not_known(self):
        free = hardware._free_memory()
        self.assertTrue(free is None or free > 0)

    def test_memory_is_looked_at_again_after_a_minute_not_each_time(self):
        with mock.patch.object(hardware, "_free_memory", return_value=3 * GB) as look:
            hardware._memory = (0.0, None)
            hardware.detect()
            hardware.detect()
            self.assertEqual(look.call_count, 1)
            self.assertEqual(hardware.detect().memory, 3 * GB)
        hardware._memory = (0.0, None)


class Speed(unittest.TestCase):
    def setUp(self):
        self.machine = Machine(8, 8, 16 * GB)
        self.patch = mock.patch.object(hardware, "detect", return_value=self.machine)
        self.patch.start()
        self.old = os.environ.pop(parallel.ENVIRONMENT, None)
        parallel.set_workers(None)
        parallel.set_speed(None)

    def tearDown(self):
        self.patch.stop()
        parallel.set_workers(None)
        parallel.set_speed(None)
        os.environ.pop(parallel.ENVIRONMENT, None)
        if self.old is not None:
            os.environ[parallel.ENVIRONMENT] = self.old

    def test_a_speed_is_held_to_the_free_memory_but_maximum_is_not(self):
        self.machine = Machine(8, 8, int(1.0 * GB))
        with mock.patch.object(hardware, "detect", return_value=self.machine):
            found = {}
            for name in hardware.LEVELS:
                parallel.set_speed(name)
                found[name] = (parallel.workers(), bool(parallel.memory_note()))
            self.assertEqual(found, {"minimum": (1, False), "low": (2, False),
                                     "medium": (2, True), "high": (2, True),
                                     "maximum": (8, True)})
            parallel.set_workers(5)  # an exact number is the user's: used as it is, no note
            self.assertEqual((parallel.workers(), parallel.memory_note()), (5, ""))

    def test_each_speed_is_its_number_of_workers(self):
        found = {}
        for name in hardware.LEVELS:
            parallel.set_speed(name)
            found[name] = parallel.workers()
        self.assertEqual(found, {"minimum": 1, "low": 2, "medium": 4, "high": 7, "maximum": 8})

    def test_no_speed_is_high(self):
        self.assertEqual(parallel.speed(), "high")
        self.assertEqual(parallel.workers(), 7)

    def test_a_speed_not_known_is_high(self):
        parallel.set_speed("warp")
        self.assertEqual(parallel.speed(), "high")

    def test_an_exact_number_is_used_over_the_speed(self):
        parallel.set_speed("minimum")
        parallel.set_workers(3)
        self.assertEqual(parallel.workers(), 3)
        parallel.set_workers(None)
        self.assertEqual(parallel.workers(), 1)

    def test_the_environment_is_used_over_the_speed_but_not_over_an_exact_number(self):
        os.environ[parallel.ENVIRONMENT] = "5"
        parallel.set_speed("low")
        self.assertEqual(parallel.workers(), 5)
        parallel.set_workers(2)
        self.assertEqual(parallel.workers(), 2)

    def test_a_pool_is_remade_when_the_speed_changes_but_not_when_memory_does(self):
        parallel.set_speed("low")
        first = parallel._executor()
        self.assertEqual(parallel._size, 2)
        self.assertIs(parallel._executor(), first)
        self.machine = Machine(8, 8, 2 * GB)  # less memory now, which alone is no reason
        with mock.patch.object(hardware, "detect", return_value=self.machine):
            self.assertIs(parallel._executor(), first)
        parallel.set_speed("medium")
        second = parallel._executor()
        self.assertIsNot(second, first)
        self.assertEqual(parallel._size, 4)
        parallel.shutdown()


class Command(unittest.TestCase):
    def test_the_speeds_are_the_levels(self):
        self.assertEqual(cli.build_parser().parse_args(["--speed", "low"]).speed, "low")
        self.assertIsNone(cli.build_parser().parse_args([]).speed)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.build_parser().parse_args(["--speed", "warp"])

    def test_the_run_says_when_memory_holds_it_back(self):
        short = Machine(8, 8, int(1.0 * GB))
        out = io.StringIO()
        with mock.patch.object(hardware, "detect", return_value=short), \
                contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--speed-info", "--speed", "high"]), 0)
        self.assertIn("In use now: speed high, 2 worker processes", out.getvalue())
        self.assertIn("instead of the 7 of high", out.getvalue())
        parallel.set_speed(None)

    def test_speed_info_says_what_was_found_and_stops(self):
        out = io.StringIO()
        with mock.patch.object(hardware, "detect", return_value=Machine(8, 8, 64 * GB)), \
                contextlib.redirect_stdout(out):
            code = cli.main(["--speed-info", "--speed", "low"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        for name in ("minimum", "maximum"):
            self.assertIn(name, text)
        self.assertIn("(the default)", text)
        self.assertIn("In use now: speed low", text)
        parallel.set_speed(None)


class Window(unittest.TestCase):
    """The drop-down in the Simulate tab: remembered for the computer, not saved with settings."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.before = os.environ["CLUSTERDUCK_CONFIG_DIR"]
        os.environ["CLUSTERDUCK_CONFIG_DIR"] = cls.folder.name
        safety.acknowledge()

    @classmethod
    def tearDownClass(cls):
        os.environ["CLUSTERDUCK_CONFIG_DIR"] = cls.before
        cls.folder.cleanup()

    def setUp(self):
        from clusterduck.gui import prefs
        self.prefs = prefs
        path = os.path.join(self.folder.name, "window.json")
        if os.path.exists(path):
            os.remove(path)

    def tearDown(self):
        parallel.set_speed(None)

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_the_speed_is_chosen_remembered_and_kept_out_of_saved_settings(self):
        from clusterduck.gui import jobs, saved
        from clusterduck.gui.app import App

        offered_here = jobs.CHOICES["speed"]
        other = "minimum" if hardware.resolve("high", jobs.MACHINE).name != "minimum" else None
        app = App()
        app.withdraw()
        try:
            self.assertEqual(app.simulate.vars["speed"].get(),
                             hardware.resolve("high", jobs.MACHINE).name)
            self.assertEqual(tuple(app.simulate.boxes["speed"].cget("values")), offered_here)
            self.assertNotEqual(app.simulate.speed_note.cget("text"), "")
            if other is None:
                self.skipTest("this computer offers one speed only")
            app.simulate.vars["speed"].set(other)
            self.assertEqual(self.prefs.load().get("speed"), other)
            self.assertEqual(parallel.speed(), other)
            self.assertIn(f"--speed={other}", jobs.run_arguments("d.ork", [], app.form(), "out"))

            path = os.path.join(self.folder.name, "s.cdconfig")
            saved.write_settings(path, app.simulate.values())
            self.assertNotIn("speed", saved.read_settings(path))

            app.simulate.apply({"runs": 20, "speed": "maximum"})  # another computer's file
            self.assertEqual(app.simulate.vars["speed"].get(), other)
            app.simulate.reset()
            self.assertEqual(app.simulate.vars["speed"].get(), other)
            self.assertEqual(app.simulate.vars["runs"].get(), app.simulate.defaults["runs"])
        finally:
            app.destroy()
        again = App()
        again.withdraw()
        try:
            self.assertEqual(again.simulate.vars["speed"].get(), other)
        finally:
            again.destroy()

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_the_window_warns_when_memory_is_short_and_not_otherwise(self):
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            tab = app.simulate
            tab.vars["speed"].set("high")
            for gigabytes, expected in ((64, False), (1.0, True)):
                with mock.patch.object(hardware, "detect",
                                       return_value=Machine(8, 8, int(gigabytes * GB))):
                    tab.speed_memory()
                shown = tab.speed_warning.winfo_manager() == "pack"
                self.assertEqual(shown, expected, gigabytes)
                self.assertEqual(bool(tab.speed_warning.cget("text")), expected, gigabytes)
            self.assertIn("instead of the 7 of high", tab.speed_warning.cget("text"))
            tab.vars["speed"].set("maximum")  # looks at this computer's memory, whatever it is
            self.assertEqual(tab.speed_warning.winfo_manager() == "pack",
                             bool(tab.speed_warning.cget("text")))
        finally:
            app.destroy()

    def test_a_speed_remembered_but_not_offered_here_is_the_one_it_comes_to(self):
        from clusterduck.gui import jobs
        self.prefs.save(speed="warp")
        self.assertIn(jobs.default_form()["speed"], jobs.CHOICES["speed"])
        self.assertEqual(jobs.default_form()["speed"], hardware.resolve("high", jobs.MACHINE).name)


if __name__ == "__main__":
    unittest.main()
