"""Checks for the weather models.  Run with:  python -m unittest discover tests

Nothing here goes online: downloads are answered by stand-ins.
"""

import contextlib
import datetime as dt
import io
import json
import math
import os
import sys
import tempfile
import types
import unittest
import urllib.parse
from unittest import mock

import matplotlib.pyplot as plt
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clusterduck import cli, files, weather as wx, weatherdata as wd  # noqa: E402
from clusterduck import report as charts  # noqa: E402
from clusterduck.gui import jobs  # noqa: E402
from clusterduck.montecarlo import Settings, breakdown, draw_inputs, run_study  # noqa: E402
from test_clusterduck import QUIET, demo_vehicle, edited_demo  # noqa: E402
from test_gui import HAVE_SCREEN  # noqa: E402

NOW = dt.datetime(2026, 6, 14, 9, 0)


def one_level(speed=3.0, source=270.0, deviation=0.0):
    return wx.Multilayer((wx.Level(0.0, speed, source, deviation),))


def field_for(settings, runs=1, gusts=True):
    inputs = draw_inputs(demo_vehicle(), settings)
    return wx.make_field(settings, inputs, np.arange(runs), gusts)


def wind_from(vector):
    return math.hypot(vector[0], vector[1]), math.degrees(math.atan2(-vector[0], -vector[1])) % 360


def profile(speed=5.0, source=270.0, top=2000.0, label=""):
    z = np.linspace(0.0, top, 41)
    temp, pressure = wx.standard(z)
    angle = math.radians(source)
    return wx.Profile(z, temp, pressure, np.full(z.size, -speed * math.sin(angle)),
                      np.full(z.size, -speed * math.cos(angle)), label)


def open_meteo(when, levels=(1000, 925, 850, 700), heights=(), members=0, elevation=100.0,
               missing=False):
    """An answer shaped like Open-Meteo's, one hour long."""
    hourly = {"time": [f"{when:%Y-%m-%dT%H}:00"]}
    for m in range(members + 1):
        suffix = f"_member{m:02d}" if m else ""

        def put(name, value):
            hourly[name + suffix] = [None if missing else value]

        for name, value in (("temperature_2m", 10.0), ("surface_pressure", 1000.0),
                            ("wind_speed_10m", 2.0 + m), ("wind_direction_10m", 270)):
            put(name, value)
        altitude = {1000: 30.0, 925: 780.0, 850: 1500.0, 700: 3000.0, 500: 5600.0, 300: 9200.0}
        for level in levels:
            put(f"temperature_{level}hPa", 15.0 - altitude[level] * 0.0065)
            put(f"wind_speed_{level}hPa", 6.0 + m)
            put(f"wind_direction_{level}hPa", 250)
            put(f"geopotential_height_{level}hPa", altitude[level])
        for height in heights:
            put(f"temperature_{height}m", 10.0 - height * 0.0065)
            put(f"wind_speed_{height}m", 4.0 + m)
            put(f"wind_direction_{height}m", 260)
    return json.dumps({"elevation": elevation, "hourly": hourly})


class Service:
    """Stands in for the weather services; remembers what was asked."""

    def __init__(self, when, ukv_covers=True, ukmo_aloft=True):
        self.when, self.ukv_covers, self.ukmo_aloft, self.urls = when, ukv_covers, ukmo_aloft, []

    def __call__(self, url):
        self.urls.append(url)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        model = query["models"][0]
        if model == "ukmo_uk_deterministic_2km":
            return open_meteo(self.when, levels=(), heights=(50, 200, 1000, 3000, 6000),
                              missing=not self.ukv_covers)
        if model == "ukmo_global_deterministic_10km" and not self.ukmo_aloft:
            return open_meteo(self.when, levels=())  # ground values only, as in its old archive
        members = 3 if "ensemble" in url else 0
        return open_meteo(self.when, levels=(925, 850, 700, 500, 300), members=members)


class Atmosphere(unittest.TestCase):
    def test_standard_values(self):
        for height, temp, pressure in ((0, 288.15, 101325), (11000, 216.65, 22632),
                                       (20000, 216.65, 5475), (32000, 228.65, 868.0),
                                       (47000, 270.65, 110.9), (71000, 214.65, 3.956)):
            t, p = wx.standard(np.float64(height))
            self.assertAlmostEqual(float(t), temp, delta=0.01)
            self.assertAlmostEqual(float(p) / pressure, 1.0, delta=0.002)
        heights = np.linspace(0, 84000, 3000)
        temp, pressure = wx.standard(heights)
        self.assertTrue(np.all(np.diff(pressure) < 0))
        self.assertLess(np.max(np.abs(np.diff(temp))), 0.2)  # 28 m steps: no jumps between layers

    def test_extended_standard_passes_through_the_launch_conditions(self):
        for site in (0.0, 350.0):
            air = wx.extended_standard(site, 278.15, 99000.0)
            temp, pressure = air(np.float64(site))
            self.assertAlmostEqual(float(temp), 278.15, places=6)
            self.assertAlmostEqual(float(pressure), 99000.0, places=3)
            self.assertAlmostEqual(float(air(np.float64(15000))[0]), 216.65, places=6)
        standard_site = wx.standard(np.float64(200))
        same = wx.extended_standard(200.0, float(standard_site[0]), float(standard_site[1]))
        for height in (200.0, 1500.0, 5000.0):
            for a, b in zip(same(np.float64(height)), wx.standard(np.float64(height))):
                self.assertAlmostEqual(float(a) / float(b), 1.0, delta=0.002)

    def test_a_cold_day_lowers_the_speed_of_sound(self):
        s = Settings(runs=1, weather=wx.Multilayer((wx.Level(0, 0, 0),), temperature=273.15), **QUIET)
        _, sound, _ = field_for(s).atmosphere(np.zeros(1))
        self.assertAlmostEqual(float(sound[0]), 331.3, delta=0.1)


class Multilayer(unittest.TestCase):
    def test_levels_are_blended_as_vectors_and_held_beyond_the_ends(self):
        levels = (wx.Level(100, 4.0, 270), wx.Level(300, 4.0, 180))
        s = Settings(runs=1, weather=wx.Multilayer(levels, "agl"), altitude=500.0, **QUIET)
        field = field_for(s)
        for height, speed, source in ((0, 4, 270), (100, 4, 270), (200, math.sqrt(8), 225),
                                      (300, 4, 180), (5000, 4, 180)):
            got = wind_from(field.wind(0.0, np.array([float(height)]))[0])
            self.assertAlmostEqual(got[0], speed, places=9)
            self.assertAlmostEqual(got[1], source, places=9)

    def test_altitudes_above_sea_level_count_from_the_site(self):
        levels = (wx.Level(500, 2.0, 270), wx.Level(700, 6.0, 270))
        s = Settings(runs=1, weather=wx.Multilayer(levels, "msl"), altitude=500.0, **QUIET)
        self.assertAlmostEqual(field_for(s).wind(0.0, np.array([100.0]))[0][0], 4.0)

    def test_pink_noise_matches_openrocket_scaling(self):
        noise = wx.pink_noise(np.random.default_rng(1).standard_normal((200000, 2)))
        self.assertEqual(noise.shape, (200000 - 10, 2))
        np.testing.assert_allclose(noise.std(axis=0), 1.0, rtol=0.04)
        lag = np.corrcoef(noise[1:, 0], noise[:-1, 0])[0, 1]
        self.assertAlmostEqual(lag, 0.8955, delta=0.01)  # the filter's own correlation

    def test_turbulence_is_along_the_wind_and_leaves_run_zero_alone(self):
        s = Settings(runs=3, weather=one_level(5.0, 270, 1.0), **QUIET)
        field = field_for(s, runs=4)
        winds = np.stack([field.wind(t, np.full(4, 50.0)) for t in np.arange(0, 20, 0.5)])
        np.testing.assert_allclose(winds[:, 0, 0], 5.0)
        self.assertGreater(winds[:, 1, 0].std(), 0.4)
        np.testing.assert_allclose(winds[:, 1:, 1], 0.0, atol=1e-9)  # no cross-wind part

    def test_one_level_flies_like_basic(self):
        vehicle = demo_vehicle()
        basic = run_study(vehicle, Settings(runs=2, **{**QUIET, "wind": 3.0}))
        layered = run_study(vehicle, Settings(runs=2, weather=one_level(3.0), **{**QUIET, "wind": 3.0}))
        for key in ("east", "altitude", "aoa"):
            np.testing.assert_allclose(layered.records[key], basic.records[key], atol=1e-6)
        np.testing.assert_allclose(layered.inputs.wind_speed, 3.0)

    def test_scatter_moves_every_level(self):
        s = Settings(runs=50, wind_sigma=1.0, wind_dir_sigma=10.0,
                     weather=wx.Multilayer((wx.Level(0, 5, 270), wx.Level(100, 9, 270)), "agl"))
        inputs = draw_inputs(demo_vehicle(), s)
        field = wx.make_field(s, inputs, np.arange(51), gusts=False)
        low, high = (field.wind(0.0, np.full(51, h)) for h in (0.0, 100.0))
        np.testing.assert_allclose(np.hypot(*high[:, :2].T) - np.hypot(*low[:, :2].T), 4.0, atol=1e-9)
        self.assertGreater(inputs.wind_speed.std(), 0.5)
        self.assertAlmostEqual(inputs.wind_speed[0], 5.4)  # the 10 m wind, unscattered

    def test_batches_do_not_change_turbulence(self):
        vehicle = demo_vehicle()
        weather = wx.Multilayer((wx.Level(0, 4, 270, 1), wx.Level(200, 8, 300, 2)), "agl")
        a = run_study(vehicle, Settings(runs=7, batch=250, weather=weather))
        b = run_study(vehicle, Settings(runs=7, batch=3, weather=weather))
        np.testing.assert_allclose(a.info["apogee"], b.info["apogee"], rtol=1e-12)

    def test_levels_are_checked(self):
        for levels in ((), (wx.Level(0, 1, 0), wx.Level(0, 2, 0)), (wx.Level(0, -1, 0),)):
            with self.assertRaises(ValueError):
                wx.Multilayer(levels)


class FromTheDesign(unittest.TestCase):
    SIMULATION = (
        "<simulations/>",
        "<simulations><simulation status=\"notsimulated\"><conditions>"
        "<configid>7c1d2f0a-3b4e-4c55-9a21-5d0e8f6b1a90</configid>"
        "<launchaltitude>120.0</launchaltitude><launchlatitude>52.9</launchlatitude>"
        "<launchlongitude>-1.2</launchlongitude>"
        "<wind model=\"average\"><speed>7.0</speed><direction>1.5707963267948966</direction>"
        "<standarddeviation>0.7</standarddeviation></wind>"
        "<wind model=\"multilevel\" altituderef=\"agl\">"
        "<windlevel altitude=\"300.0\" speed=\"6.0\" direction=\"3.141592653589793\" "
        "standarddeviation=\"0.5\"/>"
        "<windlevel altitude=\"0.0\" speed=\"2.0\" direction=\"1.5707963267948966\" "
        "standarddeviation=\"0.2\"/></wind>"
        "<windmodeltype>MultiLevel</windmodeltype>"
        "<atmosphere model=\"extendedisa\"><basetemperature>280.15</basetemperature>"
        "<basepressure>100200.0</basepressure></atmosphere>"
        "</conditions></simulation></simulations>")

    def load(self, folder, *options):
        path = edited_demo(folder, self.SIMULATION)
        args = cli.build_parser().parse_args([path, *options])
        rocket, vehicle = cli.load_vehicle(args)
        return args, rocket

    def test_multilevel_wind_and_atmosphere_are_read_and_chosen(self):
        with tempfile.TemporaryDirectory() as folder:
            args, rocket = self.load(folder)
            s = cli.make_settings(args, rocket)
        self.assertEqual(s.weather.name, "multilayer")
        self.assertEqual(s.weather.altitude_ref, "agl")
        low, high = s.weather.levels
        self.assertEqual((low.altitude, low.speed, low.deviation), (0.0, 2.0, 0.2))
        self.assertAlmostEqual(low.direction, 90.0)
        self.assertAlmostEqual(high.direction, 180.0)
        self.assertEqual((s.weather.temperature, s.weather.pressure), (280.15, 100200.0))
        self.assertEqual((rocket.conditions["latitude"], rocket.conditions["longitude"]), (52.9, -1.2))

    def test_options_override_the_design(self):
        with tempfile.TemporaryDirectory() as folder:
            for options, expected in ((("--wind", "3"), "basic"), (("--weather", "basic"), "basic")):
                args, rocket = self.load(folder, *options)
                self.assertIsNone(cli.make_settings(args, rocket).weather, expected)
            args, rocket = self.load(folder, "--wind-levels", "0,1,0", "100,2,90,0.5",
                                     "--launch-temp", "5", "--altitude-ref", "msl")
            weather = cli.make_settings(args, rocket).weather
        self.assertEqual([level.speed for level in weather.levels], [1.0, 2.0])
        self.assertAlmostEqual(weather.temperature, 278.15)
        self.assertEqual(weather.altitude_ref, "msl")

    def test_multilayer_without_levels_is_refused(self):
        args = cli.build_parser().parse_args([jobs.EXAMPLE, "--weather", "multilayer"])
        rocket, _ = cli.load_vehicle(args)
        with self.assertRaisesRegex(ValueError, "wind levels"):
            cli.make_settings(args, rocket)

    def test_basic_ignores_the_designs_levels_and_atmosphere(self):
        with tempfile.TemporaryDirectory() as folder:
            args, rocket = self.load(folder, "--weather", "basic")
            s = cli.make_settings(args, rocket)
        self.assertEqual((s.wind, s.wind_from, s.weather), (7.0, 270.0, None))


class Files(unittest.TestCase):
    def test_wind_levels_from_text_and_csv(self):
        expected = ((0.0, 3.0, 270.0, 0.0), (500.0, 6.0, 280.0, 0.6))
        self.assertEqual(wd.parse_levels(["0,3,270", "500,6,280,0.6"]), expected)
        self.assertEqual(wd.parse_levels(["0 3 270; 500 6 280 0.6"]), expected)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "levels.csv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("altitude_m,speed,from,sd\n0,3,270\n500,6,280,0.6\n")
            self.assertEqual(wd.parse_levels([path]), expected)
        for bad in (["0,3"], ["0,three,270"], ["0,-1,270"], [""]):
            with self.assertRaises(wd.WeatherError):
                wd.parse_levels(bad)

    def test_custom_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "day.csv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("altitude_m,temperature_c,wind_speed_ms,wind_from_deg\n"
                             "1000,0,10,270\n0,0,2,270\n")
            p = wd.read_custom(path)
        np.testing.assert_allclose(p.altitude, [0, 1000])
        np.testing.assert_allclose(p.temperature, 273.15)  # zero degrees is a value, not a blank
        np.testing.assert_allclose(p.pressure, wx.standard(p.altitude)[1])
        np.testing.assert_allclose(p.east, [2, 10])
        temp, pressure, east, _ = p.on_grid(np.array([500.0, 1000.0, 2500.0, 9000.0]))
        np.testing.assert_allclose(east, [6, 10, 10, 10])  # the wind is held above the data
        self.assertAlmostEqual(temp[-1], float(wx.standard(np.float64(9000))[0]))  # air returns
        self.assertAlmostEqual(temp[1], 273.15)

    def test_sounding_page(self):
        def line(*cells):
            return "".join(f"{c:>7}" for c in cells)

        for speed_name, unit, factor in (("SPED", "m/s", 1.0), ("SKNT", "knot", 0.514444)):
            page = "\n".join([
                "<html><h2>Observations for Station 03354 at 12 UTC 04 Dec 2026</h2><pre>",
                "-" * 77, line("PRES", "HGHT", "TEMP", "DWPT", "RELH", "MIXR", "DRCT", speed_name),
                line("hPa", "m", "C", "C", "%", "g/kg", "deg", unit), "-" * 77,
                line(1022.0, 119, 8.9, 8.9, 100, 7.01, 180, 2.0),
                line(1000.0, 300, 7.0, "", "", "", "", ""),  # no wind on this line
                line(900.0, 1150, 3.0, 1.0, 80, 5.0, 180, 10.0), "</pre></html>"])
            p, heading = wd.parse_sounding(page)
            self.assertEqual(heading, "balloon sounding from Watnall, Nottingham at 12 UTC 04 Dec 2026")
            np.testing.assert_allclose(p.altitude, [119, 300, 1150])
            np.testing.assert_allclose(p.pressure, [102200, 100000, 90000])
            self.assertAlmostEqual(p.north[0], 2.0 * factor, places=6)  # from the south
            self.assertTrue(2.0 * factor < p.north[1] < 10.0 * factor)
        with self.assertRaises(wd.WeatherError):
            wd.parse_sounding("<html>Can't get observations</html>")

    def test_forecast_answer(self):
        data = json.loads(open_meteo(NOW, levels=(1000, 925, 850, 700), members=2))
        profiles, elevation = wd.parse_open_meteo(data, NOW, levels=(1000, 925, 850, 700))
        self.assertEqual(elevation, 100.0)
        self.assertEqual([p.label for p in profiles], ["control", "member 1", "member 2"])
        np.testing.assert_allclose(profiles[0].altitude, [110, 780, 1500, 3000])  # 1000 hPa is underground
        self.assertAlmostEqual(math.hypot(profiles[2].east[0], profiles[2].north[0]), 4.0)
        with self.assertRaisesRegex(wd.WeatherError, "nothing for"):
            wd.parse_open_meteo(data, NOW + dt.timedelta(hours=1), levels=(925,))


class Downloads(unittest.TestCase):
    def request(self, source="forecast", model="auto", hours=20, **extra):
        when = NOW + dt.timedelta(hours=hours)
        return wd.Request(source, model, f"{when:%Y-%m-%d %H}:00", 52.9, -1.2, **extra), when

    def test_near_forecast_joins_the_ukv_and_global_models(self):
        request, when = self.request()
        service, warnings = Service(when), []
        weather, elevation = wd.download(request, warnings, service, NOW)
        self.assertIn("UKV", weather.source)
        self.assertIn("global model above 6 km", weather.source)
        self.assertEqual((elevation, warnings), (100.0, []))
        altitude = weather.profiles[0].altitude
        self.assertEqual(list(altitude), sorted(altitude))
        self.assertIn(6000.0, altitude)

    def test_outside_the_ukv_the_global_model_is_used(self):
        request, when = self.request()
        weather, _ = wd.download(request, warnings := [], Service(when, ukv_covers=False), NOW)
        self.assertIn("global 10 km", weather.source)
        self.assertIn("UKV", warnings[0])

    def test_model_follows_the_lead_time(self):
        for hours, expected in ((20, ("ukv", "ukmo")), (100, ("ukmo", "gfs")), (300, ("gfs",))):
            self.assertEqual(wd.forecast_choices("auto", NOW + dt.timedelta(hours=hours), NOW),
                             expected)
        with self.assertRaisesRegex(wd.WeatherError, "past"):
            wd.forecast_choices("auto", NOW - dt.timedelta(days=9), NOW)

    def test_ensemble_and_past(self):
        request, when = self.request("ensemble")
        service = Service(when)
        weather, _ = wd.download(request, [], service, NOW)
        self.assertEqual(weather.members, 4)
        self.assertIn("ecmwf_ifs025_ensemble", service.urls[0])
        request, when = self.request("past", hours=-2000)
        service = Service(when)
        wd.download(request, [], service, NOW)
        self.assertIn("historical-forecast-api", service.urls[0])
        self.assertIn("start_date", service.urls[0])
        with self.assertRaisesRegex(wd.WeatherError, "balloon"):
            wd.download(self.request("past", hours=-60000)[0], [], service, NOW)

    def test_past_forecasts_before_the_met_office_archive_use_gfs(self):
        cut = wd.PAST_FROM["ukmo"]
        self.assertEqual(wd.past_choices("auto", cut, NOW), ("ukmo", "gfs"))
        self.assertEqual(wd.past_choices("auto", cut - dt.timedelta(hours=1), NOW), ("gfs",))
        self.assertEqual(wd.past_choices("gfs", wd.PAST_START, NOW), ("gfs",))
        with self.assertRaisesRegex(wd.WeatherError, "2024-08-12 06:00 UTC"):
            wd.past_choices("ukmo", cut - dt.timedelta(hours=1), NOW)
        with self.assertRaisesRegex(wd.WeatherError, "balloon"):
            wd.past_choices("auto", wd.PAST_START - dt.timedelta(hours=1), NOW)
        with self.assertRaisesRegex(wd.WeatherError, "ukmo or gfs"):
            wd.past_choices("ukv", cut, NOW)

        when = dt.datetime(2023, 6, 10, 12)  # the Met Office archive has only ground values
        request = wd.Request("past", "auto", f"{when:%Y-%m-%d %H}:00", 52.9, -1.2)
        service, warnings = Service(when, ukmo_aloft=False), []
        weather, _ = wd.download(request, warnings, service, NOW)
        self.assertEqual(len(service.urls), 1)  # straight to GFS
        self.assertIn("gfs_global", service.urls[0])
        self.assertIn("NOAA GFS past forecast", weather.source)
        self.assertEqual(warnings, [])

    def test_a_past_forecast_with_nothing_aloft_falls_back_to_gfs(self):
        request, when = self.request("past", hours=-2000)
        service, warnings = Service(when, ukmo_aloft=False), []
        weather, _ = wd.download(request, warnings, service, NOW)
        self.assertEqual([("ukmo_global" in u, "gfs_global" in u) for u in service.urls],
                         [(True, False), (False, True)])
        self.assertIn("NOAA GFS", weather.source)
        self.assertIn("not used: Met Office global 10 km", warnings[0])
        with self.assertRaisesRegex(wd.WeatherError, "no upper-air data"):
            wd.download(wd.Request("past", "ukmo", request.time, 52.9, -1.2), [], service, NOW)

    def test_a_download_is_kept_and_reused(self):
        request, when = self.request()
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as store:
            service, said = Service(when), []
            first, _ = wd.obtain(request, folder, [], say=said.append, get=service, now=NOW,
                                 store=store)
            asked = len(service.urls)
            again, elevation = wd.obtain(request, folder, [], say=said.append, get=service,
                                         now=NOW, store=store)
            self.assertEqual(len(service.urls), asked)
            self.assertIn("already saved", said[-1])
            self.assertIn("under a minute ago", said[-1])
            np.testing.assert_allclose(again.profiles[0].east, first.profiles[0].east, atol=1e-4)
            self.assertEqual((again.source, elevation), (first.source, 100.0))
            wd.obtain(request, folder, [], refresh=True, say=said.append, get=service, now=NOW,
                      store=store)
            self.assertEqual(len(service.urls), 2 * asked)
            saved = os.path.join(folder, wd.SAVED)
            with tempfile.TemporaryDirectory() as other:
                reread, _ = wd.obtain(wd.Request("saved", file=saved), other, [])
                self.assertEqual(reread.source, first.source)
                self.assertTrue(os.path.isfile(os.path.join(other, wd.SAVED)))

    def test_a_download_is_shared_between_results_folders(self):
        request, when = self.request()
        with (tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second,
              tempfile.TemporaryDirectory() as store):
            service, said = Service(when), []
            wd.obtain(request, first, [], say=said.append, get=service, now=NOW, store=store)
            asked = len(service.urls)
            later = NOW + dt.timedelta(hours=5, minutes=12)
            weather, elevation = wd.obtain(request, second, [], say=said.append, get=service,
                                           now=later, store=store)
            self.assertEqual(len(service.urls), asked)  # nothing was downloaded
            self.assertIn("kept from an earlier run", said[-1])
            self.assertIn("5 h 12 min ago", said[-1])
            self.assertIn("--weather-refresh", said[-1])  # a live forecast says how to renew it
            self.assertEqual(elevation, 100.0)
            self.assertTrue(os.path.isfile(os.path.join(second, wd.SAVED)))  # the folder has it too
            # a new download goes to the store, and the next folder gets that one
            wd.obtain(request, second, [], refresh=True, say=said.append, get=service, now=later,
                      store=store)
            self.assertEqual(len(service.urls), 2 * asked)
            with tempfile.TemporaryDirectory() as third:
                newer, _ = wd.obtain(request, third, [], say=said.append, get=service, now=later,
                                     store=store)
            self.assertEqual(newer.fetched, f"{later:%Y-%m-%d %H:%M} UTC")
            self.assertEqual(len(service.urls), 2 * asked)

    def test_a_different_request_is_not_taken_for_a_kept_one(self):
        request, when = self.request()
        with tempfile.TemporaryDirectory() as store:
            wd.keep(request, wd.Advanced((wx.standard_profile(),), "a", f"{NOW:%Y-%m-%d %H:%M} UTC"),
                    100.0, store, NOW)
            near = wd.Request(**{**request.__dict__, "latitude": 52.90004})  # about 4 m away
            far = wd.Request(**{**request.__dict__, "latitude": 52.91})
            other_hour = wd.Request(**{**request.__dict__, "time": f"{when + dt.timedelta(hours=1):%Y-%m-%d %H}:00"})
            other_model = wd.Request(**{**request.__dict__, "model": "gfs"})
            self.assertIsNotNone(wd.stored_forecast(request, store, NOW))
            self.assertIsNotNone(wd.stored_forecast(near, store, NOW))
            for different in (far, other_hour, other_model):
                self.assertIsNone(wd.stored_forecast(different, store, NOW))

    def test_only_live_forecasts_are_asked_about(self):
        with tempfile.TemporaryDirectory() as store:
            for source, hours in (("forecast", 20), ("ensemble", 20), ("past", -2000)):
                request, when = self.request(source, hours=hours)
                self.assertIsNone(wd.stored_forecast(request, store, NOW))  # nothing kept yet
                service = Service(when)
                wd.obtain(request, tempfile.mkdtemp(dir=store), [], say=lambda text: None,
                          get=service, now=NOW, store=store)
                asked = len(service.urls)
                weather, age = wd.stored_forecast(request, store, NOW + dt.timedelta(hours=3)) or (None, None)
                if source == "past":
                    self.assertIsNone(weather)  # never changes: reused without asking
                else:
                    self.assertEqual(age, dt.timedelta(hours=3))
                wd.obtain(request, tempfile.mkdtemp(dir=store), [], say=lambda text: None,
                          get=service, now=NOW, store=store)
                self.assertEqual(len(service.urls), asked, source)  # all three are reused

    def test_a_damaged_kept_file_is_downloaded_again(self):
        request, when = self.request()
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as store:
            service = Service(when)
            wd.obtain(request, folder, [], say=lambda text: None, get=service, now=NOW, store=store)
            asked = len(service.urls)
            for name in os.listdir(store):
                with open(os.path.join(store, name), "w", encoding="utf-8") as handle:
                    handle.write('{"clusterduck_weather": 1, "memb')  # cut off
            os.remove(os.path.join(folder, wd.SAVED))
            self.assertIsNone(wd.stored_forecast(request, store, NOW))
            wd.obtain(request, folder, [], say=lambda text: None, get=service, now=NOW, store=store)
            self.assertEqual(len(service.urls), 2 * asked)
            self.assertIsNotNone(wd.stored_forecast(request, store, NOW))  # mended

    def test_an_old_results_folder_feeds_the_store(self):
        request, when = self.request()
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as store:
            service, said = Service(wd.parse_time(request.time), ), []
            wd.obtain(request, folder, [], say=said.append, get=service, now=NOW,
                      store=tempfile.mkdtemp(dir=store))  # as an earlier version left it
            asked = len(service.urls)
            wd.obtain(request, folder, [], say=said.append, get=service, now=NOW, store=store)
            self.assertEqual(len(service.urls), asked)
            self.assertIn("already saved", said[-1])
            self.assertIsNotNone(wd.stored_forecast(request, store, NOW))

    def test_old_live_forecasts_are_deleted_but_not_past_ones(self):
        weather = wd.Advanced((wx.standard_profile(),), "a", f"{NOW:%Y-%m-%d %H:%M} UTC")
        with tempfile.TemporaryDirectory() as store:
            def keep(source, days):
                when = NOW + dt.timedelta(days=days)
                request = wd.Request(source, "auto", f"{when:%Y-%m-%d %H}:00", 52.9, -1.2)
                wd.keep(request, weather, 100.0, store, NOW)
                return request

            gone = [keep("forecast", -8), keep("ensemble", -9)]
            kept = [keep("forecast", -6), keep("forecast", 2), keep("past", -400)]
            leftover = os.path.join(store, "forecast_2026060100_0.json.123.part")
            with open(leftover, "w", encoding="utf-8") as handle:
                handle.write("{")
            os.utime(leftover, (0, 0))
            wd.keep(kept[0], weather, 100.0, store, NOW)
            self.assertFalse(os.path.exists(leftover))
            self.assertEqual(len(os.listdir(store)), len(kept))
            for request in gone:
                self.assertIsNone(wd._stored(request, store))
            for request in kept:
                self.assertIsNotNone(wd._stored(request, store))

    def test_a_store_that_cannot_be_written_does_not_fail_a_run(self):
        request, when = self.request()
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as parent:
            blocked = os.path.join(parent, "file")
            with open(blocked, "w", encoding="utf-8") as handle:
                handle.write("not a folder")
            weather, _ = wd.obtain(request, folder, [], say=lambda text: None, get=Service(when),
                                   now=NOW, store=blocked)
            self.assertIn("forecast", weather.source)
            self.assertTrue(os.path.isfile(os.path.join(folder, wd.SAVED)))

    def test_ages_are_worded_for_people(self):
        for minutes, words in ((0, "under a minute"), (1, "1 minute"), (45, "45 minutes"),
                               (60, "1 h 0 min"), (5 * 60 + 12, "5 h 12 min"),
                               (47 * 60 + 59, "47 h 59 min"), (50 * 60, "2 days 2 h")):
            self.assertEqual(wd.age_text(dt.timedelta(minutes=minutes)), words)
        self.assertEqual(wd.age_text(dt.timedelta(minutes=-5)), "under a minute")  # a clock set back
        self.assertEqual(wd.parse_fetched("2026-06-14 09:00 UTC"), NOW)
        self.assertIsNone(wd.parse_fetched(""))
        self.assertIsNone(wd.parse_fetched("yesterday"))

    def test_the_window_asks_about_a_kept_forecast(self):
        request, when = self.request()
        design = types.SimpleNamespace(conditions={"latitude": 52.9, "longitude": -1.2})
        form = jobs.default_form()
        form.update(weather="advanced", weather_source="forecast", lat="52.9", lon="-1.2",
                    launch_date=f"{when:%Y-%m-%d %H}:00")
        arguments = jobs.run_arguments("d.ork", [], form, "out")
        args = jobs.parse_options(arguments)
        with tempfile.TemporaryDirectory() as store, mock.patch.dict(
                os.environ, {"CLUSTERDUCK_CONFIG_DIR": store}):
            now = NOW + dt.timedelta(hours=2)
            self.assertIsNone(jobs.stored_forecast(args, design, now))  # nothing kept
            wd.keep(request, wd.Advanced((wx.standard_profile(),), "a",
                                         f"{NOW:%Y-%m-%d %H:%M} UTC"), 100.0, now=NOW)
            found = jobs.stored_forecast(args, design, now)
            self.assertEqual((found[0], found[2]), (request, dt.timedelta(hours=2)))
            args.weather_refresh = True  # "Download again" is ticked: no question
            self.assertIsNone(jobs.stored_forecast(args, design, now))
            form["weather"] = "basic"  # a model that downloads nothing: no question
            self.assertIsNone(jobs.stored_forecast(jobs.parse_options(
                jobs.run_arguments("d.ork", [], form, "out")), design, now))

    def test_sounding_time_and_station(self):
        self.assertEqual(wd.nearest_station(52.9, -1.2), "03354")
        self.assertEqual(wd.nearest_station(50.1, -5.2), "03808")
        past = dt.datetime(2026, 6, 10, 15)
        self.assertEqual(wd.sounding_time(past, NOW), dt.datetime(2026, 6, 10, 12))
        self.assertEqual(wd.sounding_time(NOW, NOW), dt.datetime(2026, 6, 14, 0))
        with self.assertRaises(wd.WeatherError):
            wd.sounding_time(NOW + dt.timedelta(days=3), NOW)

    def test_only_web_addresses_are_fetched(self):
        with self.assertRaisesRegex(wd.WeatherError, "web address"):
            wd.fetch("file:///etc/passwd")

    def test_times(self):
        self.assertEqual(wd.parse_time("2026-06-14 13:40"), dt.datetime(2026, 6, 14, 14))
        self.assertEqual(wd.parse_time("2026-06-14T13:00Z"), dt.datetime(2026, 6, 14, 13))
        self.assertEqual(wd.parse_time("2026-06-14"), dt.datetime(2026, 6, 14, 12))
        with self.assertRaises(wd.WeatherError):
            wd.parse_time("tomorrow")


class Advanced(unittest.TestCase):
    def test_constant_profile_flies_like_basic(self):
        vehicle = demo_vehicle()
        basic = run_study(vehicle, Settings(runs=1, **{**QUIET, "wind": 5.0}))
        advanced = run_study(vehicle, Settings(runs=1, weather=wx.Advanced((profile(5.0),)), **QUIET))
        np.testing.assert_allclose(advanced.info["apogee"], basic.info["apogee"], rtol=1e-4)
        np.testing.assert_allclose(advanced.info["end_east"], basic.info["end_east"], rtol=1e-3)

    def test_scatter_and_gusts(self):
        s = Settings(runs=20, wind_sigma=1.0, wind_dir_sigma=20.0, turbulence=0.1,
                     weather=wx.Advanced((profile(5.0),)))
        inputs = draw_inputs(demo_vehicle(), s)
        field = wx.make_field(s, inputs, np.arange(21))
        winds = np.stack([field.wind(t, np.full(21, 100.0)) for t in np.arange(0, 10, 0.5)])
        np.testing.assert_allclose(winds[:, 0, 0], 5.0, atol=1e-9)
        speed, source = wx.reference_wind(s, inputs)
        self.assertGreater(speed.std(), 0.5)
        self.assertGreater(np.degrees(source).std(), 8)

    def test_each_run_flies_one_ensemble_member(self):
        members = tuple(profile(speed, label=f"m{speed}") for speed in (2.0, 5.0, 9.0))
        s = Settings(runs=7, weather=wx.Advanced(members), **QUIET)
        vehicle = demo_vehicle()
        study = run_study(vehicle, s)
        np.testing.assert_array_equal(study.inputs.member, [0, 1, 2, 0, 1, 2, 0, 1])
        np.testing.assert_allclose(study.inputs.wind_speed, np.array([2, 5, 9])[study.inputs.member])
        np.testing.assert_allclose(study.metrics["weather_member"], study.inputs.member)
        for _, quiet in breakdown(vehicle, s, 3):
            np.testing.assert_array_equal(quiet.inputs.member, 0)


class Chart(unittest.TestCase):
    def flown(self, weather, runs=8, **settings):
        s = Settings(runs=runs, weather=weather, **{**QUIET, **settings})
        return charts.WeatherSpread.of(run_study(demo_vehicle(), s))

    def drawn(self, spread, view="all"):
        """The legend and the words in the panels of the weather chart."""
        figure = charts.figure_weather(spread, view)
        legend = [t.get_text() for t in figure.legends[0].get_texts()]
        words = [t.get_text() for axis in figure.axes for t in axis.texts]
        plt.close(figure)
        return legend, words

    def test_without_scatter_there_is_no_spread(self):
        spread = self.flown(one_level(5.0, 270.0))
        self.assertFalse(spread.varies)
        self.assertIn("no spread", spread.explanation())
        nominal, (_, median, _) = spread.lines["speed"]
        np.testing.assert_allclose([nominal, median], 5.0)
        np.testing.assert_allclose(spread.lines["direction"][0], 270.0)
        self.assertAlmostEqual(spread.lines["temperature"][0][0], 15.0, places=6)
        self.assertNotIn("5th to 95th percentile", self.drawn(spread)[0])

    def test_each_choice_of_the_display_menu(self):
        spread = self.flown(one_level(5.0, 270.0), runs=30, wind_sigma=1.0, wind_dir_sigma=10.0)
        self.assertTrue(spread.varies)
        self.assertNotIn("no spread", spread.explanation())
        _, (low, median, high) = spread.lines["speed"]
        self.assertTrue(np.all(low < median) and np.all(median < high))
        apogee = f"median apogee ({spread.apogee:.0f} m)"
        self.assertEqual(self.drawn(spread)[0], ["5th to 95th percentile", "median run",
                                                 "no scatter (nominal)", apogee])
        self.assertEqual(self.drawn(spread, "without_percentiles")[0],
                         ["median run", "no scatter (nominal)", apogee])
        self.assertEqual(self.drawn(spread, "median_only")[0], ["median run", apogee])
        self.assertGreater(spread.heights[-1], spread.apogee)

    def test_direction_carries_on_past_north(self):
        levels = (wx.Level(0, 3, 350), wx.Level(100, 3, 10))
        spread = self.flown(wx.Multilayer(levels, "agl"), runs=40, wind_dir_sigma=10.0)
        self.assertIn(100.0, spread.heights)  # the corner at the level
        nominal, (low, median, high) = spread.lines["direction"]
        for line in (nominal, low, median, high):
            self.assertLess(np.abs(np.diff(line)).max(), 5)  # no jump from 360 to 0
        self.assertAlmostEqual(nominal[0] % 360, 350.0)
        self.assertAlmostEqual(nominal[-1] % 360, 10.0)
        np.testing.assert_allclose(median, nominal, atol=8)
        self.assertTrue(np.all(low <= median) and np.all(median <= high))
        self.assertLess((high - low).max(), 60)

    def test_calm_air_has_no_direction(self):
        spread = self.flown(wx.Advanced((wx.standard_profile(),), "calm"), runs=2)
        self.assertEqual(self.drawn(spread)[1], ["calm: no direction"])


class Reports(unittest.TestCase):
    def run_cli(self, *arguments):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            cli.main(list(arguments))
        return output.getvalue()

    def test_multilayer_report(self):
        with tempfile.TemporaryDirectory() as folder:
            text = self.run_cli("--demo", "--runs", "4", "--no-breakdown", "--weather", "multilayer",
                                "--wind-levels", "0,3,270,0.3", "100,6,300,0.5", "--altitude-ref",
                                "agl", "-o", folder)
            report = files.parse_report(os.path.join(folder, "report.html"))
            self.assertTrue(os.path.isfile(os.path.join(folder, "weather.png")))
        self.assertEqual([c[2] for c in report.charts()][1], "weather")
        self.assertEqual(report.views("weather"), {"without_percentiles", "median_only"})
        self.assertIn("Weather: multilayer, 2 wind levels", text)
        self.assertIn("past the highest wind level", " ".join(report.warnings))
        settings = dict(report.table("Settings")[1])
        self.assertIn("multilayer", settings["weather"])
        self.assertIn("wind at 100 m AGL", settings)
        self.assertNotIn("turbulence", settings)

    def test_basic_report_has_no_weather_chart(self):
        with tempfile.TemporaryDirectory() as folder:
            self.run_cli("--demo", "--runs", "2", "--no-breakdown", "-o", folder)
            report = files.parse_report(os.path.join(folder, "report.html"))
        self.assertNotIn("weather", [c[2] for c in report.charts()])

    def test_saved_ensemble_report(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "weather.json")
            members = tuple(profile(speed) for speed in (2.0, 5.0, 9.0))
            wd.save(path, wx.Advanced(members, "a test ensemble"), wd.Request("ensemble"), 80.0)
            out = os.path.join(folder, "out")
            text = self.run_cli("--demo", "--runs", "6", "--no-breakdown", "--weather", "advanced",
                                "--weather-file", path, "-o", out)
            header, rows = files.read_runs(os.path.join(out, "runs.csv"))
            self.assertTrue(os.path.isfile(os.path.join(out, "weather.json")))
            report = files.parse_report(os.path.join(out, "report.html"))
        self.assertIn("a test ensemble, 3 members", text)
        self.assertIn("taken from the weather model's ground: 80 m", text)
        self.assertIn("weather_member", header)
        self.assertIn("a test ensemble", dict(report.table("Settings")[1])["weather"])


class Form(unittest.TestCase):
    def test_multilayer_form(self):
        form = jobs.default_form()
        form.update(weather="multilayer", wind="4", wind_sigma="1", wind_levels="0, 3, 270\n\n200 5 280 1",
                    launch_temp="8", weather_source="forecast", lat="1", lon="2")
        args = jobs.parse_options(jobs.run_arguments("d.ork", [], form, "out"))
        self.assertEqual((args.weather, args.wind, args.wind_sigma, args.launch_temp),
                         ("multilayer", None, 1.0, 8.0))
        self.assertEqual(wd.parse_levels(args.wind_levels)[1], (200.0, 5.0, 280.0, 1.0))
        self.assertIsNone(args.weather_source)  # not this model's
        self.assertEqual((args.lat, args.lon), (1.0, 2.0))  # the site is every model's

    def test_basic_weather_flies_at_the_chosen_site(self):
        form = jobs.default_form()
        form.update(weather="basic", wind="3", lat="55.726611", lon="-4.811583")
        arguments = jobs.run_arguments("d.ork", [], form, "out")
        self.assertIn("--lat=55.726611", arguments)
        args = jobs.parse_options(arguments)
        self.assertEqual((args.weather, args.lat, args.lon), ("basic", 55.726611, -4.811583))
        from types import SimpleNamespace

        rocket = SimpleNamespace(conditions={"latitude": 28.61, "longitude": -80.6}, recovery=())
        self.assertEqual(cli.make_settings(args, rocket).site, (55.726611, -4.811583))
        form.update(lat="", lon="")
        args = jobs.parse_options(jobs.run_arguments("d.ork", [], form, "out"))
        self.assertEqual(cli.make_settings(args, rocket).site, (28.61, -80.6))  # the design's
        form["lat"] = "55.7"
        with self.assertRaisesRegex(ValueError, "Latitude"):
            jobs.parse_options(jobs.run_arguments("d.ork", [], form, "out"))

    def test_site_line(self):
        ears = {"lat": "52.2534", "lon": "-0.0861"}
        self.assertEqual(jobs.site_summary(ears, {}), ("52.2534, -0.0861", False))
        florida = {"latitude": 28.61, "longitude": -80.6}
        words, warning = jobs.site_summary({"lat": "", "lon": ""}, florida)
        self.assertTrue(warning)
        self.assertIn("Florida. Pick a club field", words)
        self.assertEqual(jobs.site_summary({}, {"latitude": 55.5, "longitude": -5.0}),
                         ("the design's: 55.5000, -5.0000", False))
        self.assertFalse(jobs.site_summary({}, {}, loaded=False)[1])
        self.assertIn("together", jobs.site_summary({"lat": "52"}, {})[0])
        self.assertIn("not a number", jobs.site_summary({"lat": "north", "lon": "1"}, {})[0])
        self.assertTrue(jobs.needs_site({"weather": "advanced", "weather_source": "past"}))
        self.assertTrue(jobs.needs_site({"weather": "advanced", "weather_source": "sounding"}))
        self.assertFalse(jobs.needs_site({"weather": "advanced", "weather_source": "sounding",
                                          "station": "03354"}))
        self.assertFalse(jobs.needs_site({"weather": "basic"}))

    def test_advanced_form(self):
        form = jobs.default_form()
        form.update(weather="advanced", weather_source="ensemble", lat="52.9", lon="-1.2",
                    launch_date="2026-06-14 13:00", weather_refresh=True, turbulence="5")
        args = jobs.parse_options(jobs.run_arguments("d.ork", [], form, "out dir"))
        self.assertEqual((args.weather_source, args.lat, args.lon, args.turbulence),
                         ("ensemble", 52.9, -1.2, 5.0))
        self.assertTrue(args.weather_refresh)

    def test_mistakes_are_named_as_in_the_window(self):
        for changes, expected in ((dict(weather="advanced", lat="52.9"), "Latitude"),
                                  (dict(weather="advanced", launch_date="soon"), "Date and time"),
                                  (dict(weather="multilayer", wind_levels="0 3"), "Wind levels"),
                                  (dict(weather="multilayer", launch_temp="warm"),
                                   "Launch temperature")):
            form = jobs.default_form()
            form.update(changes)
            with self.assertRaisesRegex(ValueError, expected):
                jobs.parse_options(jobs.run_arguments("d.ork", [], form, "out"))

    def test_summary(self):
        form = jobs.default_form()
        design = {"wind_model": "multilevel", "wind_levels": ((0, 1, 0, 0), (9, 1, 0, 0)),
                  "latitude": 28.61, "longitude": -80.6}
        self.assertEqual(jobs.weather_summary(form, design), "auto: multilayer, the design's 2 wind levels")
        self.assertIn("auto: basic", jobs.weather_summary(form, {}))
        form["weather"] = "advanced"
        self.assertIn("needs a latitude", jobs.weather_summary(form, design))

    def test_only_the_settings_of_the_source_are_sent(self):
        form = jobs.default_form()
        form.update(weather="advanced", weather_source="custom", weather_file="w.csv",
                    launch_date="soon", lat="52", weather_model="ecmwf", station="03354")
        self.assertEqual(jobs.weather_arguments(form),
                         ["--weather-source=custom", "--weather-file=w.csv"])
        form.update(weather_source="sounding", weather_file="", launch_date="", lat="52", lon="-1",
                    station="")
        self.assertEqual(jobs.weather_arguments(form), ["--weather-source=sounding"])
        self.assertIn("--lon=-1", jobs.run_arguments("d.ork", [], form, "out"))  # the site's own
        form["station"] = "03354"
        self.assertEqual(jobs.weather_arguments(form),
                         ["--weather-source=sounding", "--station=03354"])

    def test_blank_source_is_worked_out_from_the_file(self):
        for file, source in (("", "forecast"), ("a/weather.json", "saved"), ("w.CSV", "custom"),
                             ("page.html", "sounding")):
            self.assertEqual(jobs.effective_source({"weather_file": file}), source)

    def test_level_rows(self):
        rows = jobs.split_levels("0 3 270; 100,5,280,1")
        self.assertEqual(rows, [["0", "3", "270", ""], ["100", "5", "280", "1"]])
        self.assertEqual(jobs.join_levels(rows + [[""] * 4]), "0,3,270\n100,5,280,1")
        gap = ["0", "", "270", "0.3"]  # the other cells must not move up into the gap
        self.assertEqual(jobs.split_levels(jobs.join_levels([gap])), [gap])
        self.assertIn("needs", jobs.level_row_problem(gap))
        self.assertIn("negative", jobs.level_row_problem(["0", "-1", "", ""]))
        self.assertIn("not a number", jobs.level_row_problem(["0", "1,5", "270", ""]))
        self.assertEqual(jobs.level_row_problem([""] * 4), "")

    def test_why_a_design_has_no_site(self):
        self.assertIn("holds no launch site", jobs.design_site({})[1])  # loaded, but bare
        self.assertIn("no design is loaded", jobs.design_site({}, False)[1])
        self.assertIn("Florida", jobs.design_site({"latitude": 28.61, "longitude": -80.6})[1])

    def test_box_checks(self):
        self.assertIn("together", jobs.field_problem("lon", {"lat": "52"}))
        self.assertIn("between", jobs.field_problem("lat", {"lat": "99"}))
        self.assertIn("date", jobs.field_problem("launch_date", {"launch_date": "soon"}))
        self.assertEqual(jobs.field_problem("launch_temp", {"launch_temp": "8"}), "")
        now = dt.datetime(2026, 6, 10, 12)
        for source, date, expected in (("forecast", "2026-06-01", "Past forecast"),
                                       ("forecast", "2026-06-12", ""), ("past", "", "needs a date"),
                                       ("past", "2021-03-22 23:00", "too far back"),
                                       ("past", "2021-03-23 00:00", ""),
                                       ("past", "2026-06-11", "still to come"),
                                       ("sounding", "2026-07-01", "only exist for the past")):
            warning = jobs.date_warning({"weather_source": source, "launch_date": date}, now)
            self.assertIn(expected, warning) if expected else self.assertEqual(warning, "")

    def test_past_forecast_model_notes_and_calendar_limits(self):
        old = {"weather_source": "past", "weather_model": "", "launch_date": "2023-06-10 12:00"}
        self.assertIn("NOAA GFS for this date", jobs.model_note(old)[0])
        hint, warning = jobs.model_note(dict(old, weather_model="ukmo"))
        self.assertEqual(hint, "")
        self.assertIn("before 12 Aug 2024 06:00 UTC", warning)
        self.assertIn("Met Office global model;", jobs.model_note(dict(old, launch_date="2025-01-01"))[0])
        self.assertEqual(jobs.model_note(dict(old, weather_model="ukmo", launch_date="2024-08-12 06:00")),
                         ("", ""))
        self.assertEqual(jobs.model_note(dict(old, weather_model="gfs")), ("", ""))
        self.assertEqual(jobs.model_note(dict(old, launch_date="2021-02-01")), ("", ""))
        self.assertEqual(jobs.model_note({"weather_source": "forecast"}), ("", ""))

        now = dt.datetime(2026, 6, 10, 12)
        self.assertEqual(jobs.date_limits({"weather_source": "past"}, now),
                         (dt.date(2021, 3, 23), dt.date(2026, 6, 10), "past forecasts"))
        self.assertEqual(jobs.date_limits({"weather_source": "past", "weather_model": "ukmo"}, now)[0],
                         dt.date(2024, 8, 12))
        self.assertEqual(jobs.date_limits({"weather_source": "forecast"}, now)[:2],
                         (dt.date(2026, 6, 8), None))
        self.assertEqual(jobs.date_limits({"weather_source": "sounding"}, now)[:2],
                         (None, dt.date(2026, 6, 10)))
        self.assertEqual(jobs.date_limits({"weather_source": "custom"}, now), (None, None, ""))

    def test_calendar_words_and_months(self):
        from clusterduck.gui import datepicker as dp

        today = dt.date(2026, 6, 10)
        past = (dt.date(2021, 3, 23), today, "past forecasts")
        self.assertEqual(dp.month_note(past, dt.date(2021, 2, 28), today),
                         ("Too far back: past forecasts start on 23 Mar 2021.", True))
        self.assertEqual(dp.month_note(past, dt.date(2021, 3, 1), today),
                         ("Past forecasts: 23 Mar 2021 to today.", False))
        self.assertEqual(dp.month_note(past, dt.date(2026, 7, 1), today),
                         ("Too far ahead: past forecasts end today.", True))
        self.assertEqual(dp.month_note((dt.date(2026, 6, 8), None, "live forecasts"), today, today),
                         ("Live forecasts: from 8 Jun 2026.", False))
        self.assertEqual(dp.month_note((None, None, ""), today, today), ("", False))
        self.assertEqual(dp.add_months(dt.date(2024, 3, 31), -1), dt.date(2024, 2, 29))
        self.assertEqual(dp.add_months(dt.date(2024, 1, 15), -12), dt.date(2023, 1, 15))
        self.assertEqual(dp.add_months(dt.date(2024, 12, 15), 1), dt.date(2025, 1, 15))
        self.assertEqual(dp.shown_text("2026-06-14"), "Sun 14 Jun 2026")
        self.assertEqual(dp.shown_text(" soon "), "soon")

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_calendar_picks_a_day_and_warns_when_too_far_back(self):
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            dialog = app.simulate.set_up_weather()
            dialog.vars["weather"].set("advanced")
            dialog.vars["weather_source"].set("past")
            dialog.date.set("2021-04-10")
            app.update()
            box = dialog.date_box
            self.assertEqual(box.get(), "Sat 10 Apr 2021")
            box.open()
            calendar = box.popup
            calendar.move_months(-1)  # March 2021: the days before the 23rd are struck through
            struck = [c.day.day for c in calendar.cells if c.day and calendar.out_of_reach(c.day)]
            self.assertEqual(struck, list(range(1, 23)))
            self.assertIn("23 Mar 2021", calendar.note.cget("text"))
            calendar.move_months(-1)  # February: nothing at all
            self.assertIn("Too far back", calendar.note.cget("text"))
            calendar.choose(dt.date(2021, 2, 14))
            self.assertIsNone(box.popup)
            self.assertFalse(calendar.winfo_exists())
            self.assertEqual(dialog.vars["launch_date"].get(), "2021-02-14")
            self.assertIn("too far back", dialog.notes["launch_date"].cget("text"))
            dialog.date.set("2023-06-10")
            dialog.vars["weather_model"].set("ukmo")
            self.assertIn("12 Aug 2024", dialog.notes["weather_model"].cget("text"))
            dialog.vars["weather_model"].set("")
            self.assertIn("NOAA GFS for this date", dialog.notes["weather_model"].cget("text"))
            box.open()
            box.popup.event_generate("<Escape>")
            self.assertIsNone(box.popup)
            self.assertEqual(dialog.date.get(), "2023-06-10")
        finally:
            app.destroy()

    def test_date_boxes_and_uk_time(self):
        self.assertEqual(jobs.split_date("2026-06-14 13:00"), ("2026-06-14", "13"))
        self.assertEqual(jobs.split_date("soon"), ("soon", ""))
        self.assertEqual(jobs.join_date("2026-06-14", "7"), "2026-06-14 07:00")
        self.assertEqual(jobs.join_date("", "7"), "")
        for utc, hour, zone in ((dt.datetime(2026, 3, 29, 0), 0, "GMT"),
                                (dt.datetime(2026, 3, 29, 1), 2, "BST"),
                                (dt.datetime(2026, 10, 25, 0), 1, "BST"),
                                (dt.datetime(2026, 10, 25, 1), 1, "GMT")):
            local, name = jobs.uk_time(utc)
            self.assertEqual((local.hour, name), (hour, zone))

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_window_shows_what_the_source_uses(self):
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            app.simulate.site.set(wd.SITES["ears"][0])
            app.simulate.pick_site()
            dialog = app.simulate.set_up_weather()
            dialog.vars["weather"].set("advanced")
            expected = {"forecast": {"date", "site", "model", "refresh"},
                        "sounding": {"date", "site", "station", "file", "refresh"},
                        "custom": {"file"}, "saved": {"file"}, "standard": set()}
            for source, rows in expected.items():
                dialog.vars["weather_source"].set(source)
                app.update()
                shown = {name for name, widgets in dialog.rows.items()
                         if widgets[0].winfo_manager()}
                self.assertEqual(shown, rows | {"source"}, source)
            dialog.vars["weather_source"].set("forecast")
            dialog.vars["weather_model"].set("ukv")
            dialog.vars["weather_source"].set("ensemble")  # which has no UKV
            self.assertEqual(dialog.vars["weather_model"].get(), "")
            self.assertEqual(dialog.model_box.get(), "Automatic: ECMWF")
            self.assertIn("EARS", dialog.summary.cget("text"))  # the Simulate tab's site
            self.assertEqual(dialog.site.cget("text"), wd.SITES["ears"][0])
            dialog.date.set("2026-06-14")
            dialog.hour.set("13")
            self.assertEqual(dialog.vars["launch_date"].get(), "2026-06-14 13:00")
            dialog.hour.set("")
            dialog.date.set("soon")
            dialog.accept()  # refused, with the mistake marked
            self.assertTrue(dialog.winfo_exists())
            self.assertIn("type the date", dialog.notes["launch_date"].cget("text"))
            dialog.use_now()
            dialog.accept()
            self.assertEqual(app.simulate.vars["weather_source"].get(), "ensemble")
            self.assertEqual(app.simulate.vars["launch_date"].get(), "")

            dialog = app.simulate.set_up_weather()
            box = dialog.rows["source"][1]
            box.set("My CSV file")  # picking from the list, as with the mouse
            box.event_generate("<<ComboboxSelected>>")
            self.assertEqual(dialog.vars["weather_source"].get(), "custom")
            dialog.vars["weather"].set("multilayer")
            dialog.set_levels("0,3,270")
            dialog.add_level()
            for cell, text in zip(dialog.level_cells[1], ("200", "5", "280")):
                cell.set(text)
            dialog.remove_level(0)
            self.assertEqual(dialog.level_text(), "200,5,280")
            dialog.remove_level(0)
            self.assertEqual((len(dialog.level_cells), dialog.level_text()), (1, ""))
        finally:
            app.destroy()

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_weather_window(self):
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            tab = app.simulate
            dialog = tab.set_up_weather()
            dialog.vars["weather"].set("multilayer")
            dialog.set_levels("0,3,270; 100,5,280")
            dialog.accept()
            self.assertEqual(tab.vars["wind_levels"].get(), "0,3,270\n100,5,280")
            self.assertEqual(tab.weather_note.cget("text"), "2 typed wind levels")
            self.assertTrue(tab.boxes["wind"].instate(["disabled"]))
            self.assertFalse(tab.boxes["wind_sigma"].instate(["disabled"]))
            tab.reset()
            self.assertEqual(app.form()["weather"], "auto")
            self.assertFalse(tab.boxes["wind"].instate(["disabled"]))
        finally:
            app.destroy()

    @unittest.skipUnless(HAVE_SCREEN, "needs a display")
    def test_launch_site_is_set_apart_from_the_weather(self):
        from clusterduck.gui import simulate_tab
        from clusterduck.gui.app import App

        app = App()
        app.withdraw()
        try:
            tab = app.simulate
            self.assertEqual(tab.site.get(), simulate_tab.DESIGN_SITE)
            tab.site.set(wd.SITES["mach"][0])
            tab.pick_site()
            self.assertEqual((tab.vars["lat"].get(), tab.vars["lon"].get()),
                             ("55.436028", "-5.690639"))
            self.assertEqual(tab.site_note.cget("text"), "55.436028, -5.690639")
            self.assertEqual(tab.sections["Launch"].badge, "2 changed")
            tab.vars["weather"].set("basic")
            self.assertIn("--lat=55.436028", jobs.run_arguments("d.ork", [], app.form(), "out"))
            tab.vars["lat"].set("55.5")  # no longer the club's point
            self.assertEqual(tab.site.get(), simulate_tab.TYPED_SITE)
            tab.vars["lon"].set("")
            self.assertIn("together", tab.site_note.cget("text"))
            self.assertEqual(str(tab.site_note.cget("style")), "Warning.TLabel")
            tab.site.set(simulate_tab.TYPED_SITE)
            tab.pick_site()
            self.assertTrue(tab.sections["Launch"].opened)
            tab.site.set(simulate_tab.DESIGN_SITE)
            tab.pick_site()
            self.assertEqual((tab.vars["lat"].get(), tab.vars["lon"].get()), ("", ""))
            app.design.import_design(jobs.EXAMPLE)  # which holds no launch site
            self.assertIn("holds no launch site", tab.site_note.cget("text"))
            self.assertEqual(str(tab.site_note.cget("style")), "Warning.TLabel")
            self.assertEqual(tab.hints["lat"].cget("text"), "blank: none")
        finally:
            app.destroy()


if __name__ == "__main__":
    unittest.main()
