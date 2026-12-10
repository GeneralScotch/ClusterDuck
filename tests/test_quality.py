"""Checks for the quality-of-life update of December 2026: plain messages, no 'nan' in the
results, numbers-only spreadsheets, and files that are damaged or odd handled without a crash.

Run with:  python -m unittest discover tests     (nothing here goes online)
"""

import csv
import datetime as dt
import gzip
import http.client
import io
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from unittest import mock

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

CONFIG = tempfile.TemporaryDirectory()
os.environ["CLUSTERDUCK_CONFIG_DIR"] = CONFIG.name

from clusterduck import basemap, cli, hardware, ork, report, terrain  # noqa: E402
from clusterduck import weatherdata as wd  # noqa: E402
from clusterduck.gui import jobs, prefs, saved  # noqa: E402
from clusterduck.montecarlo import Settings, run_study  # noqa: E402
from test_clusterduck import QUIET, demo_vehicle  # noqa: E402

HYDRA = os.path.join(ROOT, "examples", "hydra.ork")


def refused(code, reason, body):
    return urllib.error.HTTPError("https://example.org", code, reason, {}, io.BytesIO(body.encode()))


class Messages(unittest.TestCase):
    def test_a_service_refusal_says_why(self):
        too_far = refused(400, "Bad Request", json.dumps(
            {"error": True, "reason": "Parameter 'start_hour' is out of allowed range"}))
        self.assertIn("16 days", wd.refusal(too_far))
        page = refused(400, "Bad Request", "<html><h1>Unable to retrieve the data</h1></html>")
        self.assertIn("Unable to retrieve the data", wd.refusal(page))
        busy = wd.refusal(refused(503, "Service Unavailable", ""))
        self.assertIn("try again later", busy)

    def test_dates_out_of_reach_are_explained(self):
        now = dt.datetime(2026, 12, 10, 12)
        with self.assertRaisesRegex(wd.WeatherError, "about 16 days"):
            wd.forecast_choices("auto", now + dt.timedelta(days=17), now)
        with self.assertRaisesRegex(wd.WeatherError, "use a forecast"):
            wd.past_choices("auto", now + dt.timedelta(days=1), now)
        with self.assertRaisesRegex(wd.WeatherError, "balloon sounding"):
            wd.past_choices("auto", dt.datetime(2020, 1, 1), now)

    def test_the_window_names_its_own_fields(self):
        text = jobs.friendly("guided for the full rail length (use --rail-travel to shorten it)")
        self.assertNotIn("--", text)
        self.assertIn("Guided travel", text)

    def test_every_option_has_help_and_units(self):
        parser = cli.build_parser()
        self.assertEqual([a.option_strings for a in parser._actions if not a.help], [])
        metavars = {a.option_strings[-1]: a.metavar for a in parser._actions if a.option_strings}
        self.assertEqual(metavars["--ignition-sigma"], "MSEC")
        self.assertEqual(metavars["--min-speed"], "M/S")
        self.assertEqual(metavars["--wind"], "M/S")
        self.assertIn("staged", parser.description)

    def test_a_tilt_limit_of_180_is_taken(self):
        parser = cli.build_parser()
        args = parser.parse_args([HYDRA, "--airstart-max-tilt", "180"])
        cli.validate(parser, args)


class Results(unittest.TestCase):
    def test_no_nan_in_the_headline(self):
        label, value, detail = report._tidy("Tilt", "nan deg", "nominal nan deg; at nan m")
        self.assertEqual(value, "-")
        self.assertNotIn("nan", detail)

    def test_runs_csv_holds_only_numbers(self):
        vehicle = demo_vehicle()
        study = run_study(vehicle, Settings(runs=3, force_fail=(1,), **QUIET))
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "runs.csv")
            report.write_csv(path, vehicle, study)
            with open(path, newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
        self.assertEqual({row["motor1_lit"] for row in rows[1:]}, {"0"})
        self.assertEqual({row["motor1_ignition_s"] for row in rows[1:]}, {""})
        for row in rows:
            for key, cell in row.items():
                if key.startswith("motor"):
                    if cell:
                        float(cell)  # raises if text crept in

    def test_stages_with_one_name_are_numbered(self):
        rocket = type("R", (), {})()
        rocket.stages = [type("S", (), {"label": n})() for n in ("Sustainer", "Booster", "Booster")]
        self.assertEqual(report.stage_names(rocket),
                         ["Sustainer", "Booster (stage 2)", "Booster (stage 3)"])

    def test_an_unnamed_configuration_is_named_by_its_motors(self):
        rocket = ork.load_rocket(HYDRA)
        self.assertNotIn("-", rocket.config_name)
        self.assertIn("I200W", rocket.config_name)
        self.assertEqual(jobs.list_configurations(HYDRA)[0][1], rocket.config_name)


class Memory(unittest.TestCase):
    def test_a_study_too_big_for_the_memory_is_warned_about(self):
        small = hardware.Machine(8, 4, 4 * 2**30)
        self.assertIsNone(hardware.memory_warning(300, True, small))
        self.assertIn("GB", hardware.memory_warning(20000, True, small))
        self.assertIsNone(hardware.memory_warning(20000, True, hardware.Machine(8, 4, None)))


class DamagedFiles(unittest.TestCase):
    def test_a_download_cut_off_is_tried_again(self):
        answers = [http.client.IncompleteRead(b"", 10), b"{}"]

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                answer = answers.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return answer

        with mock.patch.object(urllib.request, "urlopen", lambda *a, **k: Response()), \
                mock.patch.object(time, "sleep", lambda s: None):
            self.assertEqual(wd.fetch("https://example.org/x"), "{}")

    def test_a_download_always_cut_off_gives_a_message(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                raise http.client.IncompleteRead(b"", 10)

        with mock.patch.object(urllib.request, "urlopen", lambda *a, **k: Response()), \
                mock.patch.object(time, "sleep", lambda s: None):
            with self.assertRaisesRegex(wd.WeatherError, "cut off"):
                wd.fetch("https://example.org/x")

    def test_a_damaged_map_download_is_fetched_again(self):
        site, base = (52.0, -1.0), basemap.BaseMap(500.0, "", 10.0, [])
        with tempfile.TemporaryDirectory() as cache:
            name = f"osm_{site[0]:.5f}_{site[1]:.5f}_500.json.gz"
            with open(os.path.join(cache, name), "wb") as handle:
                handle.write(gzip.compress(b'{"elements": []}')[:12])  # cut short
            asked = []

            def post(url, query):
                asked.append(url)
                return b'{"elements": []}'

            basemap.fetch_features(base, site, post=post, cache=cache)
            self.assertEqual(len(asked), 1)
            with gzip.open(os.path.join(cache, name)) as handle:
                self.assertEqual(json.loads(handle.read()), {"elements": []})

    def test_odd_window_settings_are_ignored(self):
        from clusterduck.gui import animation_tab
        prefs.save(graphics={"quality": [], "terrain": "no"}, dark="no")
        graphics, chosen = animation_tab.saved_graphics()
        self.assertFalse(chosen)
        self.assertEqual(graphics["quality"], "high")
        self.assertTrue(all(isinstance(v, bool) for k, v in graphics.items() if k != "quality"))
        self.assertIsNot(prefs.load().get("dark"), True)

    def test_saved_weather_with_text_heights_is_refused_plainly(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "weather.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"clusterduck_weather": wd.SAVED_FORMAT, "source": "x", "elevation": "high",
                           "request": {"source": "forecast"}, "members": []}, handle)
            with self.assertRaisesRegex(wd.WeatherError, "elevation is not a number"):
                wd.load(path)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"clusterduck_weather": wd.SAVED_FORMAT}, handle)
            with self.assertRaisesRegex(wd.WeatherError, "damaged or is not ClusterDuck"):
                wd.load(path)

    def test_a_simulation_file_missing_a_part_says_which(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "missing.cdsim")
            document = {"clusterduck": "simulation", "version": saved.VERSION,
                        "design": "other.ork", "settings": {}}
            with zipfile.ZipFile(path, "w") as bundle:
                bundle.writestr(saved._INSIDE, json.dumps(document))
            with self.assertRaises(ValueError) as caught:
                saved.open_simulation(path, parent=folder)
            self.assertIn("other.ork is not in it", str(caught.exception))
            self.assertNotIn("There is no item", str(caught.exception))

    def test_the_florida_default_site_is_named_in_the_view(self):
        self.assertIn("Florida", terrain.no_map_reason(wd.OPENROCKET_DEFAULT_SITE))
        self.assertIn("no launch site", terrain.no_map_reason(None))


if __name__ == "__main__":
    unittest.main()
