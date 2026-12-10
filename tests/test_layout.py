"""Checks for the window's layout: the strip at the top, and the Set up, Results and Recover
spaces.  Run with:  python -m unittest tests.test_layout"""

import json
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

from clusterduck import safety  # noqa: E402
from clusterduck.gui import jobs, prefs  # noqa: E402

safety.acknowledge()

try:
    import tkinter

    tkinter.Tk().destroy()
    HAVE_SCREEN = True
except Exception:  # no Tk or no display
    HAVE_SCREEN = False

HYDRA = os.path.join(ROOT, "examples", "hydra.ork")
EARS = ("52.2534", "-0.0861")  # a club field in the list


class Pieces(unittest.TestCase):
    """The parts that need no screen."""

    def test_run_times_are_remembered_for_each_design_and_way_of_flying(self):
        from clusterduck.gui import run_panel

        key = run_panel.timing_key(jobs.EXAMPLE, {"descent": True})
        self.assertEqual(key, run_panel.timing_key(jobs.EXAMPLE, {"descent": True}))
        self.assertNotEqual(key, run_panel.timing_key(jobs.EXAMPLE,
                                                      {"descent": True, "sweep": True}))
        self.assertNotEqual(key, run_panel.timing_key(HYDRA, {"descent": True}))
        run_panel.remember_time(key, 300, 61.23, 7)
        self.assertEqual(run_panel.remembered_time(key), (300, 61.2, 7))
        for damaged in ({key: [300, "a minute", 7]}, {key: [300, 0, 7]}, "damaged", None):
            prefs.save(run_times=damaged)
            self.assertIsNone(run_panel.remembered_time(key), damaged)
        for i in range(run_panel.KEPT_TIMES + 5):
            run_panel.remember_time(f"k{i}", 10, 1.0, 1)
        kept = prefs.load()["run_times"]
        self.assertEqual(len(kept), run_panel.KEPT_TIMES)
        self.assertNotIn("k0", kept)  # the oldest went first
        self.assertIn(f"k{run_panel.KEPT_TIMES + 4}", kept)

    def test_site_words(self):
        from clusterduck.gui.run_panel import site_words

        chip, line, warning = site_words({"lat": EARS[0], "lon": EARS[1]}, {}, True)
        self.assertEqual(chip, "Site: EARS, Elsworth, Cambridgeshire")
        self.assertFalse(warning)
        self.assertEqual(len(line.splitlines()), 2)  # the name, then its grid reference
        chip, line, warning = site_words({"lat": "95", "lon": "0"}, {}, True)
        self.assertEqual(chip, "Site: check latitude and longitude")
        self.assertTrue(warning)
        chip, _, warning = site_words({"lat": "", "lon": ""}, {}, False)
        self.assertIsNone(chip)  # nothing to say until a design is loaded
        self.assertFalse(warning)

    def test_the_split_between_design_and_settings(self):
        from clusterduck.gui import setup_space

        for damaged in ("half", True, 5, 0.01, None):
            prefs.save(setup_split=damaged)
            self.assertEqual(setup_space.saved_split(), setup_space.SPLIT, damaged)
        prefs.save(setup_split=0.6)
        self.assertEqual(setup_space.saved_split(), 0.6)

    def test_the_drawing_in_dark_mode(self):
        from PIL import Image

        from clusterduck.gui import theme

        picture = Image.new("RGB", (3, 1))
        picture.putdata([(255, 255, 255), (0, 0, 0), (200, 30, 30)])
        made = theme.darken(picture)
        dark = [made.getpixel((x, 0)) for x in range(3)]
        surface, text = (theme._rgb(theme.DARK[role]) for role in ("surface", "text"))
        for got, want in ((dark[0], surface), (dark[1], text)):
            self.assertTrue(all(abs(a - b) <= 1 for a, b in zip(got, want)), (got, want))
        self.assertGreater(dark[2][0], dark[2][1])  # red stays red


@unittest.skipUnless(HAVE_SCREEN, "needs a display")
class Window(unittest.TestCase):
    def setUp(self):
        from clusterduck.gui.app import App

        self.errors = []
        self.app = App()
        self.app.report_callback_exception = lambda *e: self.errors.append(e)
        self.app.withdraw()

    def tearDown(self):
        self.app.destroy()

    def pump(self, seconds=0.3):
        self.pump_app(self.app, seconds)

    @staticmethod
    def pump_app(app, seconds=0.3):
        end = time.time() + seconds
        while time.time() < end:
            app.update()
            time.sleep(0.02)

    def test_three_spaces_and_the_strip(self):
        app, header = self.app, self.app.header
        self.assertEqual([app.spaces.tab(t, "text").split(None, 1)[1].strip()
                          for t in app.spaces.tabs()],
                         ["Set up", "Results", "Recover: OhDuck!"])
        self.assertIn("new layout", app.title())
        self.assertTrue(header.run.instate(["disabled"]))  # nothing to run yet
        app.design.import_design(HYDRA)
        self.pump()
        self.assertEqual(header.name.cget("text"), "hydra.ork")
        self.assertEqual(header.motors.cget("text"), "18 motors")
        self.assertFalse(header.run.instate(["disabled"]))
        self.assertEqual(str(header.run.cget("text")), "Run simulation")
        self.assertEqual(header.site.cget("text"), "Site: Florida default")
        self.assertTrue(str(header.site.cget("style")).startswith("Warn."))
        self.assertTrue(header.weather.cget("text").startswith("Weather: "))
        app.simulate.vars["lat"].set(EARS[0])
        app.simulate.vars["lon"].set(EARS[1])
        self.pump(0.5)
        self.assertEqual(header.site.cget("text"), "Site: EARS, Elsworth, Cambridgeshire")
        self.assertFalse(str(header.site.cget("style")).startswith("Warn."))
        app.show_reports()
        self.assertTrue(header.site.bind("<Button-1>"))  # a click on the chip shows the site
        app.show_site()
        self.pump()
        self.assertEqual(app.spaces.select(), str(app.setup))
        self.assertEqual(app.help_topic(), "simulate")
        for key, space in (("1", app.setup), ("2", app.reports), ("3", app.ohduck)):
            self.assertTrue(app.bind_all(f"<Control-Key-{key}>"))
        self.assertFalse(app.bind_all("<Control-Key-5>"))
        self.assertEqual(self.errors, [])

    def test_set_up(self):
        app, design, simulate = self.app, self.app.design, self.app.simulate
        book = app.setup.book
        self.assertEqual([book.tab(t, "text") for t in book.tabs()],
                         ["Settings", "Motors", "Rocket data", "Thrust curves", "Log"])
        self.assertEqual(book.tab(simulate.log, "state"), "hidden")
        simulate.show_log(True)
        self.assertEqual(book.select(), str(simulate.log))
        simulate.show_log(False)
        self.assertEqual(book.tab(simulate.log, "state"), "hidden")

        design.import_design(HYDRA)
        self.pump()
        tree = design.motors.tree
        mounts = tree.get_children()
        self.assertEqual(len(mounts), 4)
        self.assertEqual(sum(len(tree.get_children(m)) for m in mounts), 18)
        # more than eight motors: each mount starts folded to a line saying what it holds
        self.assertFalse(any(tree.item(m, "open") for m in mounts))
        self.assertIn("3 × I200W", tree.item(mounts[0], "values"))
        self.assertEqual(len(design.motors.rows), 18)
        self.assertIn(os.path.basename(HYDRA), design.file_box.get())
        self.assertIn("thing", design.notes.get())  # the checks line counts them
        self.assertEqual(design.cards.cards["Motors"].value.cget("text"), "18")
        values = simulate.panel.values
        self.assertTrue(values["runs"].cget("text").startswith(
            f"{int(simulate.vars['runs'].get()):,} on "))
        self.assertIn("first run", values["time"].cget("text"))
        self.assertIn("free", values["memory"].cget("text"))
        self.assertIn("m long", values["rail"].cget("text"))
        self.assertEqual(self.errors, [])

    def test_the_time_is_learned_from_a_run(self):
        from clusterduck import hardware
        from clusterduck.gui.run_panel import remember_time, timing_key

        app, simulate = self.app, self.app.simulate
        app.design.import_design(jobs.EXAMPLE)
        self.pump()
        form = app.form()
        workers = hardware.workers_for(form.get("speed", hardware.DEFAULT), hardware.detect())
        runs = int(simulate.vars["runs"].get())
        remember_time(timing_key(app.design.path, form), runs, 600.0, workers)
        simulate.panel.update()
        self.assertIn("about 10 min", simulate.panel.values["time"].cget("text"))
        remember_time(timing_key(app.design.path, form), runs * 2, 600.0, workers)
        simulate.panel.update()
        self.assertIn("about 5 min", simulate.panel.values["time"].cget("text"))

    def test_recover_lays_its_controls_out_in_two_cards(self):
        ohduck = self.app.ohduck
        self.app.show_ohduck()
        self.pump()
        self.assertEqual(ohduck.bar.grid_info(), {})  # no row of controls above nothing
        for widget, card in ((ohduck.prepare_button, ohduck.before_card),
                             (ohduck.use_button, ohduck.after_card),
                             (ohduck.open_button, ohduck.after_card)):
            self.assertEqual(str(widget.pack_info()["in"]), str(card.buttons))
        self.assertEqual(str(ohduck.site.pack_info()["in"]), str(ohduck.shared))
        ohduck._place_controls(True)  # as when a search is open
        self.assertEqual(str(ohduck.use_button.pack_info()["in"]), str(ohduck.bar))
        self.assertNotEqual(ohduck.bar.grid_info(), {})
        ohduck._place_controls(False)
        self.assertEqual(str(ohduck.use_button.pack_info()["in"]), str(ohduck.after_card.buttons))
        self.assertEqual(self.errors, [])

    def test_the_replay_stops_when_its_space_is_left(self):
        tab = self.app.animation
        self.app.show_animation()
        self.pump()
        tab.playing = True  # as if playing: no animation is needed to see it stop
        for leave in (self.app.show_setup, self.app.show_ohduck):
            tab.playing = True
            leave()
            self.pump()
            self.assertFalse(tab.playing, leave.__name__)
            self.app.show_animation()
            self.pump()
        self.assertEqual(self.errors, [])

    def test_old_settings_still_open_and_only_new_keys_are_added(self):
        """The usual ClusterDuck shares the settings folder: what it saved must still be read,
        and nothing it reads may be changed into a type it does not expect."""
        from clusterduck.gui.app import App

        before = {"dark": True, "search_detail": 2}
        prefs.save(**before)
        self.app.destroy()
        app = App()
        app.withdraw()
        app.report_callback_exception = lambda *e: self.errors.append(e)
        try:
            self.pump_app(app)
            self.assertTrue(app.dark.get())
            app.setup._line_moved()
        finally:
            app.close()
            self.app = App()  # for tearDown
            self.app.withdraw()
        # the folder in use now: other test files may have set their own
        with open(os.path.join(safety.config_folder(), "window.json"), encoding="utf-8") as handle:
            saved = json.load(handle)
        for key, value in before.items():
            self.assertEqual(saved[key], value, key)
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
