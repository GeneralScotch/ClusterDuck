"""Monte Carlo simulation of a clustered-motor OpenRocket design, from the command line.

    python -m clusterduck                 (opens the window)
    python -m clusterduck --demo --open
    python -m clusterduck myrocket.ork --motors motors/ --runs 500 --ignition-sigma 80
    python -m clusterduck myrocket.ork --weather multilayer --wind-levels 0,3,270,0.3 500,7,290,0.8
    python -m clusterduck myrocket.ork --weather advanced --lat 52.9 --lon -1.2
    python -m clusterduck --animate results/myrocket
"""

from __future__ import annotations

import argparse
import math
import os
import pathlib
import re
import sys
import time
import webbrowser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # the ClusterDuck folder

try:
    import numpy as np
    import matplotlib  # noqa: F401
except ImportError as exc:
    sys.exit(f"Missing package: {exc.name}. Install the requirements with:\n"
             "    python -m pip install -r requirements.txt")

from .chartdata import TRANSONIC_MACH
from .montecarlo import (DELAY_DISTRIBUTIONS, IGNITION_DISTRIBUTIONS, PendingStudy, Settings,
                         nominal_ignition, rated_ejection_delays, start_breakdown, start_sweep)
from .motordb import import_database, openrocket_sources
from .motors import load_library, resolve_motors
from .ork import OrkError, load_rocket
from . import hardware, ohduck, parallel, safety, sites_store, terrain, weatherdata
from .replay import Source
from .report import headline, recovery_rows, rocket_rows, write_report
from .vehicle import Vehicle
from .weather import G0, MODELS as WEATHER_MODELS, Level, Multilayer, describe, pad_wind_from
from .weatherdata import (MODELS as FORECAST_MODELS, OPENROCKET_DEFAULT_SITE, SOURCES,
                          STATIONS, Request, WeatherError, nearest_station, obtain, parse_levels, parse_time,
                          sounding_time, utc_now)


def _and(items):
    """Words in a list, such as "2, 3 and 4"."""
    items = [str(item) for item in items]
    return " and ".join(filter(None, (", ".join(items[:-1]), items[-1])))


# How much motors, drag, mass, air and wind were found to differ from what was expected of them,
# one standard deviation, from published tests and fits (not from ClusterDuck's own comparisons
# with flights). The options' units: per cent, degrees and m/s.
MEASURED_SPREADS = {"impulse-sigma": 3.8, "burn-sigma": 9.2, "drag-sigma": 16.0, "mass-sigma": 1.0,
                    "density-sigma": 1.0, "rail-sigma": 1.0, "wind-sigma": 1.5}


def build_parser():
    p = argparse.ArgumentParser(
        prog="python -m clusterduck",
        description="Monte Carlo study of an OpenRocket design: clustered and staged motors, "
                    "side boosters, ignition and thrust scatter, recovery and landing areas, "
                    "real weather (forecasts, past forecasts, ensembles, balloon soundings), "
                    "OhDuck recovery search maps and a 3D replay of a run. Units are given "
                    "after each option: MSEC milliseconds, M/S metres per second, DEG degrees, "
                    "PCT percent, M metres.")
    p.add_argument("design", nargs="?", help="OpenRocket .ork file")
    p.add_argument("--demo", action="store_true", help="run the bundled 3 x D12 example")
    p.add_argument("-m", "--motors", nargs="+", default=[], metavar="PATH",
                   help=".eng/.rse files or folders (default: the folder holding the design)")
    p.add_argument("--nearby-motors", action="store_true",
                   help="with --motors, also use the .eng/.rse files next to the design")
    p.add_argument("--no-motor-database", action="store_true",
                   help="use only your own thrust curve files, nothing from OpenRocket")
    p.add_argument("--update-motors", nargs="?", const="", metavar="MOTORS.DB",
                   help="copy OpenRocket's current motor database into ClusterDuck")
    p.add_argument("--config", help="motor configuration: number, name or id")
    p.add_argument("--motor", help="put this motor (e.g. C6) in every motor mount")
    p.add_argument("--info", action="store_true", help="only show what was read from the design")
    p.add_argument("-o", "--out", help="output folder (default: results/<design name>)")
    p.add_argument("--open", action="store_true", help="open the report in your browser")
    p.add_argument("--animate", metavar="REPORT",
                   help="make the animation data of a finished study (its folder or report.html): "
                        "the run nearest the median, flown again")

    g = p.add_argument_group("Monte Carlo")
    g.add_argument("-n", "--runs", type=int, metavar="N", default=300,
                   help="number of runs with scatter (default 300); run 0, the nominal flight without scatter, is flown as well")
    g.add_argument("--speed", choices=hardware.LEVELS, default=None,
                   help="how many of the computer's cores to use, worker processes that fly and "
                        "draw side by side: minimum (one), low, medium, high (all but one core; "
                        "the default) or maximum (every core). Where little memory is free, all "
                        "but maximum use fewer. The results are the same at every speed; "
                        "--speed-info says what each comes to here")
    g.add_argument("--speed-info", action="store_true",
                   help="say what was found about this computer and what each speed comes to, "
                        "then stop")
    g.add_argument("--workers", type=int, default=None, metavar="N",
                   help="an exact number of worker processes, instead of --speed; 1 uses one core")
    g.add_argument("--seed", type=int, metavar="N", default=1,
                   help="starting point of the random numbers: the same seed gives the same results (default 1)")
    g.add_argument("--ignition-sigma", type=float, default=50.0, metavar="MSEC",
                   help="ignition scatter in milliseconds (default 50)")
    g.add_argument("--ignition-dist", choices=IGNITION_DISTRIBUTIONS, default="normal",
                   help="shape of the ignition scatter (default normal)")
    g.add_argument("--fail-prob", type=float, default=0.0, metavar="PCT",
                   help="chance in percent that each motor fails to light")
    g.add_argument("--fail-motor", type=int, nargs="+", default=[], metavar="N",
                   help="motor number(s) that never light, to study a specific failure")
    g.add_argument("--airstart-sigma", type=float, metavar="MSEC",
                   help="a motor that waits for the stage below (an air-start) lights its ignition "
                        "delay after that stage's burnout or ejection charge; scatter of that "
                        "delay in milliseconds (default: as --ignition-sigma)")
    g.add_argument("--airstart-fail", type=float, metavar="PCT",
                   help="chance in percent that an air-started motor fails to light (default: "
                        "as --fail-prob)")
    g.add_argument("--airstart-max-tilt", type=float, default=0.0, metavar="DEG",
                   help="do not light an air-started motor if the rocket is tilted more than this "
                        "from vertical (default 0: no limit)")
    g.add_argument("--separation-sigma", type=float, default=0.0, metavar="MSEC",
                   help="scatter of the delay between the event that separates a stage and its "
                        "separation, in milliseconds")
    g.add_argument("--impulse-sigma", type=float, default=MEASURED_SPREADS["impulse-sigma"],
                   metavar="PCT",
                   help="scatter of each motor's total impulse, percent standard deviation "
                        "(default 3.8)")
    g.add_argument("--burn-sigma", type=float, default=MEASURED_SPREADS["burn-sigma"], metavar="PCT",
                   help="scatter of each motor's burn time, percent standard deviation "
                        "(default 9.2)")
    g.add_argument("--noise", type=float, default=5.0, metavar="PCT",
                   help="random noise on each thrust curve, percent standard deviation")
    g.add_argument("--noise-tau", type=float, default=30.0, metavar="MSEC",
                   help="how quickly the noise changes (correlation time)")
    g.add_argument("--misalign", type=float, default=0.0, metavar="DEG",
                   help="thrust misalignment, standard deviation per axis")
    for name, metavar, what in (
            ("drag-sigma", "PCT", "drag coefficient, per cent"),
            ("normal-sigma", "PCT", "normal force, which steadies and turns the rocket, per cent"),
            ("mass-sigma", "PCT", "mass without motors, per cent"),
            ("cg-sigma", "MM", "CG without motors, mm"),
            ("density-sigma", "PCT", "air density, per cent"),
            ("rail-sigma", "DEG", "rail angle, degrees"),
            ("chute-sigma", "PCT", "parachute and streamer drag, per cent")):
        value = MEASURED_SPREADS.get(name, 0.0)
        g.add_argument(f"--{name}", type=float, default=value, metavar=metavar,
                       help=f"run-to-run uncertainty of the {what} (default {value:g})")
    g.add_argument("--no-breakdown", action="store_true",
                   help="skip the one-source-at-a-time comparison")
    g.add_argument("--sweep", type=float, nargs="*", metavar="MSEC",
                   help="repeat at several ignition scatters (default 0 10 25 50 100 200)")

    g = p.add_argument_group("recovery (the parachutes and streamers saved in the design)")
    g.add_argument("--no-descent", action="store_true",
                   help="stop every run at apogee instead of flying the descent")
    g.add_argument("--delay-sigma", type=float, default=0.0, metavar="S_OR_PCT",
                   help="ejection delay scatter: seconds, or percent with --delay-units pct")
    g.add_argument("--delay-units", choices=("s", "pct"), default="s",
                   help="whether --delay-sigma is in seconds or percent of each rated delay")
    g.add_argument("--delay-dist", choices=DELAY_DISTRIBUTIONS, default="normal",
                   help="normal and lognormal: the scatter is the standard deviation; "
                        "uniform: anywhere within +/- the scatter")
    g.add_argument("--charge-fail", type=float, default=0.0, metavar="PCT",
                   help="chance in percent that a motor's ejection charge does not fire")

    g = p.add_argument_group("launch conditions (default: from the saved OpenRocket simulation)")
    g.add_argument("--wind", type=float, metavar="M/S", help="mean wind speed, m/s")
    g.add_argument("--wind-from", type=float, metavar="DEG",
                   help="compass degrees the wind blows from (default: the design's, or 270, west)")
    g.add_argument("--wind-sigma", type=float, metavar="M/S",
                   help="run-to-run wind speed scatter, m/s (default 1.5, or none with a forecast "
                        "ensemble, whose members already differ)")
    g.add_argument("--wind-dir-sigma", type=float, metavar="DEG", default=0.0, help="run-to-run direction scatter, deg")
    g.add_argument("--turbulence", type=float, metavar="PCT",
                   help="gusts as a percentage of mean wind (default: with basic weather the "
                        "design's, otherwise none)")
    g.add_argument("--rail-length", type=float, metavar="M", help="length of the launch rail or rod, m")
    g.add_argument("--rail-travel", type=float, metavar="M",
                   help="distance the rocket is held (default: rail length less the height "
                        "of the aft launch lug above the tail)")
    g.add_argument("--rail-angle", type=float, metavar="DEG", help="degrees from vertical")
    g.add_argument("--rail-azimuth", type=float, metavar="DEG",
                   help="compass direction of the tilt (default: the design's: into the wind if "
                        "it says so, else its launch rod direction, or 0, north)")
    g.add_argument("--roll", type=float, metavar="DEG", default=0.0, help="rotate the rocket on the rail, deg")
    g.add_argument("--altitude", type=float, metavar="M", help="launch site altitude, m")
    g.add_argument("--lat", type=float, metavar="DEG",
                   help="launch site latitude, with any weather model: it places the landing "
                        "map, the 3D ground and search maps, and advanced weather is fetched for "
                        "it (default: the design's)")
    g.add_argument("--lon", type=float, metavar="DEG", help="launch site longitude, east positive")
    g.add_argument("--no-terrain", action="store_true",
                   help="fly over flat ground at the pad's height instead of the real terrain "
                        "(by default, with a launch site, the heights of the land round it are "
                        "downloaded and the rocket lands on them)")
    sites = sites_store.sites()  # the club fields, and the sites kept in the window
    g.add_argument("--site", choices=[s.key for s in sites],
                   help="a UK club launch site, or one added in the window, instead of --lat and "
                        "--lon (" + ", ".join(f"{s.key} {s.name.split(',')[0]}" for s in sites)
                        .replace("%", "%%") + ")")

    g = p.add_argument_group("weather")
    g.add_argument("--weather", choices=("auto",) + WEATHER_MODELS, default="auto",
                   help="basic: one wind at every height. multilayer: OpenRocket's wind levels. "
                        "advanced: profiles from a forecast, sounding or file. auto (default): "
                        "multilayer if the design's saved simulation uses it, else basic. "
                        "--wind-sigma and --wind-dir-sigma scatter every model; --turbulence "
                        "adds gusts to basic and advanced")
    g.add_argument("--wind-levels", nargs="+", metavar="ALT,SPEED,FROM[,SD]",
                   help="multilayer: levels in m, m/s, compass degrees and turbulence m/s, "
                        "or one CSV file holding them (default: the design's)")
    g.add_argument("--altitude-ref", choices=("msl", "agl"),
                   help="multilayer: level altitudes above sea level (msl) or the site (agl)")
    g.add_argument("--launch-temp", type=float, metavar="C",
                   help="multilayer: temperature at the launch site")
    g.add_argument("--launch-pressure", type=float, metavar="HPA",
                   help="multilayer: pressure at the launch site")
    g.add_argument("--weather-source", choices=SOURCES,
                   help="advanced: where the profile comes from (default forecast, or "
                        "according to --weather-file)")
    g.add_argument("--weather-file", metavar="PATH",
                   help="advanced: a CSV profile, a saved sounding page or its web address, "
                        "or a weather.json from an earlier run")
    g.add_argument("--weather-model", choices=FORECAST_MODELS,
                   help="advanced: forecast model: ukv, ukmo or gfs; ensemble: ecmwf or gfs")
    g.add_argument("--launch-date", metavar="'YYYY-MM-DD HH:MM'", help="advanced: UTC")
    g.add_argument("--station", metavar="NUMBER",
                   help="advanced: sounding station (default: the nearest of "
                        + ", ".join(f"{n} {v[0].split(',')[0]}" for n, v in STATIONS.items()) + ")")
    g.add_argument("--weather-refresh", action="store_true",
                   help="download again even if this weather is already kept: a download is "
                        "kept in the output folder and in the settings folder, and a forecast "
                        "is flown from there however old it is")

    g = p.add_argument_group("OhDuck: where to look when recovery ducks up")
    g.add_argument("--search-pack", action="store_true",
                   help="before the launch: map where every part would come down for every way "
                        "the recovery could fail, as offline pages in <out>/search_pack (no study "
                        "is run unless --study-too is given)")
    g.add_argument("--study-too", action="store_true",
                   help="with --search-pack, run the study first as well")
    g.add_argument("--search", action="store_true",
                   help="map where to look after the failure described by --fail-device, "
                        "--fail-charge, --fail-separation, --fail-motor or --cord-broke, in "
                        "<out>/search (any of the first three or --cord-broke implies it)")
    g.add_argument("--fail-device", nargs="+", default=[], metavar="DEVICE[:WHEN]",
                   help="a parachute or streamer that did not open: its name or number. Add "
                        ":apogee, a time such as :12s or a height such as :300m if it opened "
                        "then instead, :drag=0.4 if it opened damaged, or :unknown")
    g.add_argument("--fail-charge", nargs="*", metavar="STAGE",
                   help="an ejection charge that did not fire (name the stage if more than one "
                        "has a charge)")
    g.add_argument("--fail-separation", nargs="+", default=[], metavar="STAGE",
                   help="a stage or booster set that did not separate: its name or number")
    g.add_argument("--cord-broke", nargs="?", const="", metavar="WHEN",
                   help="the shock cord broke: as the first parachute pulled on it, or at "
                        "apogee, or at a time such as 12s")
    g.add_argument("--search-detail", type=int, choices=range(1, len(ohduck.DETAIL) + 1),
                   metavar=f"1-{len(ohduck.DETAIL)}",
                   help=f"how many runs a search or search pack flies, from 1, fast, to "
                        f"{len(ohduck.DETAIL)}, detailed (default {ohduck.STANDARD_DETAIL}). "
                        "Level 1 flies 400 for each case of a pack (fewer for designs with "
                        f"several stages); {_and(range(2, len(ohduck.DETAIL) + 1))} fly "
                        f"{_and(f'{f:g}' for f in ohduck.DETAIL[1:])} times as many")
    g.add_argument("--search-runs", type=int, metavar="N",
                   help="an exact number of runs for each failure case of a search or search "
                        "pack, instead of --search-detail")

    g = p.add_argument_group("rocket overrides and criteria")
    g.add_argument("--dry-mass", type=float, metavar="G", help="mass without any motors, grams")
    g.add_argument("--dry-cg", type=float, metavar="MM", help="CG without motors, mm from nose tip")
    g.add_argument("--cd", type=float, metavar="CD", help="use a constant drag coefficient")
    g.add_argument("--base-drag-cut", action="store_true",
                   help="lower the base drag while motors burn, by the area of each burning "
                        "motor, as ClusterDuck did before; OpenRocket does not")
    g.add_argument("--airframe-drag", action="store_true",
                   help="under an open parachute or streamer, add the drag of the airframe hanging "
                        "below it, as if it tumbled; OpenRocket leaves it out")
    g.add_argument("--no-saved-calibration", action="store_true",
                   help="ignore mass/CG stored in the saved OpenRocket simulation")
    g.add_argument("--aoa-limit", type=float, default=10.0, metavar="DEG",
                   help="angle of attack in boost that counts a run as over the limit in the "
                        "results (default 10 deg)")
    g.add_argument("--min-speed", type=float, default=10.0, metavar="M/S",
                   help="airspeed below which angle of attack is not scored (default 10 m/s)")
    g.add_argument("--max-ascent", type=float, default=120.0, metavar="S",
                   help="longest ascent flown when a study stops at apogee (default 120 s)")
    return p


def towards(settings):
    """Which way a tilted rail leans, for the launch line."""
    return f" towards {settings.rail_azimuth:g} deg" if settings.rail_angle else ""


def weather_model(args, rocket):
    """The weather model a run flies; 'auto' follows the options and the design."""
    if args.weather != "auto":
        return args.weather
    saved = rocket.conditions.get("wind_model") == "multilevel"
    return "multilayer" if args.wind_levels or (saved and args.wind is None) else "basic"


def multilayer_weather(args, rocket):
    saved = rocket.conditions
    if args.wind_levels:
        levels, source = parse_levels(args.wind_levels), "given for this run"
        reference = args.altitude_ref or "msl"
    elif saved.get("wind_levels"):
        levels, source = saved["wind_levels"], "from the design"
        reference = args.altitude_ref or saved.get("altitude_ref", "msl")
    else:
        raise ValueError("multilayer weather needs wind levels: give --wind-levels, or set up a "
                         "multi-level wind in OpenRocket and save the design")
    temperature = saved.get("temperature") if args.launch_temp is None else args.launch_temp + 273.15
    pressure = saved.get("pressure") if args.launch_pressure is None else args.launch_pressure * 100
    return Multilayer(tuple(Level(*values) for values in levels), reference, temperature, pressure,
                      source)


def weather_request(args, rocket, now=None):
    """What advanced weather a run asks for, as a weatherdata.Request. Raises ValueError if it
    cannot be worked out (no launch site, say)."""
    saved = rocket.conditions
    source = args.weather_source
    if source is None:
        name = (args.weather_file or "").lower()
        source = ("forecast" if not name else "saved" if name.endswith(".json")
                  else "custom" if name.endswith(".csv") else "sounding")
    request = dict(source=source, model=args.weather_model or "auto")
    if source in ("custom", "saved", "sounding") and args.weather_file:
        request["file"] = args.weather_file
    needs_site = (source in ("forecast", "past", "ensemble")
                  or source == "sounding" and not args.weather_file and not args.station)
    if needs_site:
        latitude = saved.get("latitude") if args.lat is None else args.lat
        longitude = saved.get("longitude") if args.lon is None else args.lon
        if latitude is None or longitude is None:
            raise ValueError("this weather needs the launch site: give --lat and --lon")
        if args.lat is None and all(abs(a - b) < 0.01 for a, b in
                                    zip((latitude, longitude), OPENROCKET_DEFAULT_SITE)):
            raise ValueError("the design's launch site is OpenRocket's default, in Florida: "
                             "give --lat and --lon")
    if source == "sounding" and not args.weather_file:
        request["station"] = args.station or nearest_station(latitude, longitude)
    elif needs_site:
        request.update(latitude=latitude, longitude=longitude)
    if source in ("forecast", "ensemble", "past") or source == "sounding" and not args.weather_file:
        now = now or utc_now()
        if source == "past" and not args.launch_date:
            raise ValueError("past weather needs --launch-date")
        when = parse_time(args.launch_date or f"{now:%Y-%m-%d %H:%M}")
        if source == "sounding":
            when = sounding_time(when if args.launch_date else now, now)
        request["time"] = f"{when:%Y-%m-%d %H}:00"
    return Request(**request)


def advanced_weather(args, rocket, settings, folder, warnings, say=None):
    """Read or download the advanced weather into the settings."""
    saved = rocket.conditions
    request = weather_request(args, rocket)
    say = say or (lambda text: print(f"  {text}", flush=True))
    weather, elevation = obtain(request, folder, warnings, refresh=args.weather_refresh, say=say)
    settings.weather = weather
    if request.source == "saved" and settings.site is not None:
        away = saved_weather_distance(request.file, settings.site)
        if away is not None and away > 5:
            note = (f"the saved weather was downloaded for a place {away:,.0f} km from the "
                    "launch site, and is flown here as it is")
            print(f"  Note: {note}")
            warnings.append(note)
    if elevation is None:
        return
    if args.altitude is None and not saved.get("altitude"):
        settings.altitude = elevation
        print(f"  Launch site altitude taken from the weather model's ground: {elevation:.0f} m")
    elif abs(settings.altitude - elevation) > 100:
        warnings.append(f"the launch site altitude is {settings.altitude:g} m but the weather "
                        f"model's ground there is at {elevation:.0f} m")


def saved_weather_distance(path, site):
    """km between the place a saved weather.json was downloaded for and a site, or None if
    the file does not say."""
    try:
        kept = weatherdata.load(path)[2]
    except (ValueError, OSError):
        return None
    if kept.latitude is None or kept.longitude is None:
        return None
    a, b = (math.radians(v) for v in (kept.latitude, site[0]))
    dlon = math.radians(site[1] - kept.longitude)
    cos = math.sin(a) * math.sin(b) + math.cos(a) * math.cos(b) * math.cos(dlon)
    return 6371.0 * math.acos(max(-1.0, min(1.0, cos)))


def make_settings(args, rocket):
    """The settings of a run. Advanced weather is added by advanced_weather()."""
    saved = rocket.conditions

    def pick(value, key, fallback):
        return value if value is not None else saved.get(key, fallback)

    # the design's gusts go with its own wind, so levels and forecasts do not take them on
    if args.turbulence is not None:
        turbulence = args.turbulence / 100
    else:
        turbulence = saved.get("turbulence", 0.0) if weather_model(args, rocket) == "basic" else 0.0
    settings = Settings(
        runs=args.runs, seed=args.seed,
        ignition_sigma=args.ignition_sigma / 1000, ignition_dist=args.ignition_dist,
        fail_prob=args.fail_prob / 100, force_fail=tuple(args.fail_motor),
        airstart_sigma=None if args.airstart_sigma is None else args.airstart_sigma / 1000,
        airstart_fail=None if args.airstart_fail is None else args.airstart_fail / 100,
        airstart_max_tilt=args.airstart_max_tilt, separation_sigma=args.separation_sigma / 1000,
        impulse_sigma=args.impulse_sigma / 100, burn_sigma=args.burn_sigma / 100,
        noise_sigma=args.noise / 100, noise_tau=args.noise_tau / 1000, misalign_deg=args.misalign,
        wind=pick(args.wind, "wind", 2.0), wind_from=pick(args.wind_from, "wind_from", 270.0),
        wind_sigma=MEASURED_SPREADS["wind-sigma"] if args.wind_sigma is None else args.wind_sigma,
        wind_dir_sigma=args.wind_dir_sigma, turbulence=turbulence,
        altitude=pick(args.altitude, "altitude", 0.0),
        rail_length=pick(args.rail_length, "rail_length", 1.0), rail_travel=args.rail_travel,
        rail_angle=pick(args.rail_angle, "rail_angle", 0.0),
        rail_azimuth=pick(args.rail_azimuth, "rail_azimuth", 0.0), roll=args.roll,
        aoa_limit=args.aoa_limit, aoa_min_speed=args.min_speed,
        descent=not args.no_descent and bool(rocket.recovery),
        delay_sigma=args.delay_sigma, delay_units=args.delay_units, delay_dist=args.delay_dist,
        charge_fail=args.charge_fail / 100, base_drag_cut=args.base_drag_cut, airframe_drag=args.airframe_drag,
        max_time=args.max_ascent,
        drag_sigma=args.drag_sigma / 100, normal_sigma=args.normal_sigma / 100,
        mass_sigma=args.mass_sigma / 100, cg_sigma=args.cg_sigma / 1000,
        density_sigma=args.density_sigma / 100, rail_sigma=args.rail_sigma,
        chute_sigma=args.chute_sigma / 100,
    )
    site = ((args.lat, args.lon) if args.lat is not None
            else (saved.get("latitude"), saved.get("longitude")))
    settings.site = None if None in site else site
    if weather_model(args, rocket) == "multilayer":
        settings.weather = multilayer_weather(args, rocket)
        settings.weather.air(settings.altitude)  # a site too high for it is refused now
    return settings


def flight_settings(args, rocket, vehicle, folder, say=None):
    """The settings of a run as it is flown: the rail's guided travel and any downloaded weather
    (saved into folder) worked in. Raises ValueError or OSError if it cannot be set up."""
    settings = make_settings(args, rocket)
    if settings.rail_travel is None:
        settings.rail_travel = vehicle.guided_travel(settings.rail_length)
        if settings.rail_travel <= 0:
            raise ValueError("the aft launch lug sits above the top of the rail; "
                             "check --rail-length or set --rail-travel")
    if weather_model(args, rocket) == "advanced":
        advanced_weather(args, rocket, settings, folder, vehicle.warnings, say)
    if args.wind_sigma is None and settings.weather is not None and settings.weather.members > 1:
        settings.wind_sigma = 0.0  # the members already differ: more would count it twice
    if args.rail_azimuth is None and rocket.conditions.get("into_wind"):
        bearing = pad_wind_from(settings)  # known only once the weather is
        if bearing is not None:
            settings.rail_azimuth, settings.rail_into_wind = bearing, True
    model = weather_model(args, rocket)
    unused = ignored_options(args, model)
    for warning in unusual_settings(settings) + ([unused] if unused else []):
        if warning not in vehicle.warnings:
            vehicle.warnings.append(warning)
            (say or (lambda text: print(f"  {text}", flush=True)))(f"Note: {warning}")
    return settings


def add_terrain(args, rocket, settings, folder, warnings, say=None, heights=None):
    """Fly over the real ground round the launch site: download (or read the kept) heights into
    settings.ground. Without a real launch site, with --no-terrain, or if the heights cannot be
    had, the ground stays flat at the pad's height, and why is added to warnings. A basic-weather
    launch whose altitude was never set takes the pad's height above sea level from the terrain.
    Returns a sentence saying what was done, or None."""
    say = say or (lambda text: print(f"  {text}", flush=True))
    if getattr(args, "no_terrain", False):
        return None
    site = terrain.real_site(settings.site)
    if site is None:
        return None
    try:
        land = terrain.cached_heights(site, terrain.LARGEST, folder, say=say, **(
            {} if heights is None else {"get": heights}))
    except (ValueError, OSError) as exc:
        warnings.append(f"flown over flat ground, because the terrain could not be had: {exc}")
        return None
    settings.ground = land
    text = (f"Terrain: flown over the real ground within {land.half / 1000:g} km of the pad "
            f"({land.heights.min():+.0f} to {land.heights.max():+.0f} m of the pad's height)")
    if (settings.weather is None and args.altitude is None
            and not rocket.conditions.get("altitude") and np.isfinite(land.pad_height)):
        settings.altitude = max(float(land.pad_height), 0.0)
        text += f"; launch site altitude taken from it: {settings.altitude:.0f} m"
    return text


def outside_terrain(study, margin=0.98):
    """How many runs ended beyond the reach of the terrain that was flown over."""
    land = study.settings.ground
    info = study.info
    if land is None or "land_east" not in info:
        return 0
    east, north = np.asarray(info["land_east"], float), np.asarray(info["land_north"], float)
    far = np.nanmax(np.abs(np.column_stack([east, north])), axis=1, initial=0.0)
    return int(np.count_nonzero(far > margin * land.half))


# the values each number can sensibly take; anything outside, or not a number at all, is refused
LIMITS = {
    "ignition_sigma": (0, 60000), "airstart_sigma": (0, 60000), "separation_sigma": (0, 60000),
    "impulse_sigma": (0, 100), "burn_sigma": (0, 100), "noise": (0, 100), "noise_tau": (0, 60000),
    "misalign": (0, 45), "delay_sigma": (0, 1000), "wind": (0, 150), "wind_from": (-360, 720),
    "wind_sigma": (0, 100), "wind_dir_sigma": (0, 360), "turbulence": (0, 500),
    "rail_length": (0, 100), "rail_travel": (0, 100), "rail_angle": (-89, 89),
    "rail_azimuth": (-360, 720), "roll": (-3600, 3600), "altitude": (-500, 10000),
    "cd": (0.001, 10), "dry_mass": (0, 1e7), "dry_cg": (0, 1e5), "aoa_limit": (0, 180),
    "min_speed": (0, 1000), "max_ascent": (1, 3600), "sweep": (0, 60000),
    "fail_prob": (0, 100), "charge_fail": (0, 100), "airstart_fail": (0, 100),
    "airstart_max_tilt": (0, 180), "drag_sigma": (0, 50), "normal_sigma": (0, 50),
    "mass_sigma": (0, 30), "cg_sigma": (0, 500), "density_sigma": (0, 20), "rail_sigma": (0, 20),
    "chute_sigma": (0, 50),
}


def check_limits(parser, args):
    for name, (low, high) in LIMITS.items():
        given = getattr(args, name)
        for value in given if isinstance(given, (list, tuple)) else [given]:
            if value is not None and not (math.isfinite(value) and low <= value <= high):
                parser.error(f"--{name.replace('_', '-')} must be a number from {low:g} to "
                             f"{high:g}, not {value:g}")


def unusual_settings(settings):
    """Warnings about values that can be flown but are far from any ordinary launch."""
    out = []
    if settings.rail_travel is not None and settings.rail_travel > settings.rail_length + 1e-9:
        out.append(f"guided travel of {settings.rail_travel:g} m is longer than the "
                   f"{settings.rail_length:g} m rail")
    if abs(settings.rail_angle) > 30:
        out.append(f"rail angle of {settings.rail_angle:g} deg is far more than usual")
    if settings.weather is None and settings.wind > 20:
        out.append(f"mean wind of {settings.wind:g} m/s is far stronger than a rocket is flown in")
    if settings.noise_sigma > 0.3:
        out.append(f"thrust noise of {100 * settings.noise_sigma:g} % is far more than motors show; "
                   "it raises the average impulse")
    if max(settings.impulse_sigma, settings.burn_sigma) > 0.2:
        out.append("total impulse or burn time scatter over 20 % is far more than motors show")
    if settings.delay_sigma > (100 if settings.delay_units == "pct" else 30):
        out.append(f"ejection delay scatter of {settings.delay_sigma:g} "
                   f"{'%' if settings.delay_units == 'pct' else 's'} is far more than motors show")
    if settings.weather is not None and settings.weather.members > settings.runs:
        out.append(f"only the first {settings.runs} of the {settings.weather.members} weather "
                   f"ensemble members are flown; use at least {settings.weather.members} runs")
    return out


def ignored_options(args, model):
    """Weather options given that the weather model being flown does not use."""
    used = {"advanced": ("weather_source", "weather_file", "weather_model", "launch_date",
                         "station", "weather_refresh"),
            "multilayer": ("wind_levels", "altitude_ref", "launch_temp", "launch_pressure"),
            "basic": ()}[model]
    every = ("weather_source", "weather_file", "weather_model", "launch_date", "station",
             "weather_refresh", "wind_levels", "altitude_ref", "launch_temp", "launch_pressure")
    given = ["--" + name.replace("_", "-") for name in every
             if name not in used and getattr(args, name) not in (None, False)]
    if not given:
        return None
    return (f"{', '.join(given)} {'is' if len(given) == 1 else 'are'} not used by {model} "
            "weather; see --weather")


# the range ClusterDuck is being validated over (docs/VALIDATION_PLAN.md of the developer files)
CHECKED_MACH, BASELINE_MACH, CHECKED_ALTITUDE = 1.5, 3.5, 14000.0
POLISHED = 2e-6  # m, the roughness of OpenRocket's "polished" finish
CLOSE_MARGIN = 1.5  # calibres: below this a CP 1 calibre further forward matters


def weakest_margin(vehicle):
    """The liftoff static margin in the direction of tilt where it is least, where fins come in
    sets of one or two and so act more one way than another; else None."""
    single = [f for f in vehicle.fins if f.count < 3]
    if not single:
        return None
    x_cg = vehicle.static_summary()["liftoff"]["cg"]
    kept = [f.kavg for f in vehicle.fins]
    margins = []
    try:
        for angle in np.linspace(0.0, np.pi, 37):
            c, s = math.cos(angle), math.sin(angle)
            for fin, k in zip(vehicle.fins, kept):
                fin.kavg = (fin.kyy * c * c + fin.kzz * s * s + 2 * fin.kyz * s * c) if fin.count < 3 else k
            x_cp = vehicle.stability_terms(0.1, 0.0, x_cg)[1]
            margins.append(float((x_cp[0] - x_cg) / vehicle.diameter))
    finally:
        for fin, k in zip(vehicle.fins, kept):
            fin.kavg = k
    return min(margins)


def domain_warnings(vehicle, study):
    """Where this flight leaves the range that is being checked, one line each."""
    out = []
    top_mach = float(np.nanmax(study.records["mach"]))
    if top_mach > BASELINE_MACH:
        out.append(f"speed reaches Mach {top_mach:.1f}: above Mach {BASELINE_MACH:g} there is nothing "
                   "to compare the aerodynamics with")
    elif top_mach > CHECKED_MACH:
        out.append(f"speed reaches Mach {top_mach:.1f}, outside the range being checked "
                   f"(up to Mach {CHECKED_MACH:g})")
    highest = float(np.nanmax(study.info["apogee"])) + study.settings.altitude
    if highest > CHECKED_ALTITUDE:
        out.append(f"flights reach {highest / 1000:.1f} km above sea level, outside the range being "
                   f"checked (below {CHECKED_ALTITUDE / 1000:g} km)")
    tumbled = int(np.sum(study.metrics["tumbled"][1:] > 0))
    if tumbled:
        out.append(f"{tumbled} of {len(study.metrics['tumbled']) - 1} runs tumbled: whether a rocket "
                   "tumbles is being checked, but where it goes afterwards is indicative only")
    if any(segment.chain for segment in vehicle.rocket.segments):
        out.append("side boosters and pods have not been checked against any flight")
    parts = [*vehicle.rocket.segments, *vehicle.rocket.fins]
    if any(part.roughness <= POLISHED for part in parts):
        out.append("the design's surface finish is polished or smoother, which painted rockets "
                   "seldom are; if this one is painted, set the real finish or the apogee may read high")
    margin = vehicle.static_summary()["liftoff"]["margin"]
    if margin < CLOSE_MARGIN:
        out.append(f"the static margin of {margin:.2f} calibres may be overstated: below Mach 0.8 "
                   "wind tunnel tests on two models put the CP up to about 1 calibre further "
                   "forward than ClusterDuck does")
    if not all(part in vehicle.mass_source for part in ("dry mass set by you", "dry CG set by you")):
        out.append("mass and CG are worked out from the design, not measured; weigh and balance "
                   "the rocket and give them (--dry-mass, --dry-cg)")
    weakest = weakest_margin(vehicle)
    if weakest is not None and weakest < vehicle.static_summary()["liftoff"]["margin"] - 0.1:
        out.append("fins in sets of one or two: the static margin shown is averaged over the "
                   f"directions of tilt; in the weakest direction it is {weakest:.2f} calibres")
    return out


def unflown(vehicle, study):
    """Why the rocket did not leave the rail, where it did not."""
    status = study.metrics["status"][1:]
    stayed = int(np.sum(status == 4))
    if not stayed:
        return None
    text = f"{stayed} of {len(status)} runs never left the rail"
    weight = G0 * vehicle.static_summary()["liftoff"]["mass"]
    thrust = sum(curve.peak_thrust for curve in vehicle.curves)
    if thrust < weight:
        return (f"{text}: the rocket weighs {weight:.0f} N and all the motors together peak at "
                f"{thrust:.0f} N")
    if np.all(study.metrics["failed_motors"][1:][status == 4] == vehicle.n_motors):
        return f"{text}: no motor lit in them"
    return f"{text}: too few motors lit, or too little thrust, to lift it"


def check_folder(folder):
    """Make the results folder and see that files can be written in it, before anything is flown.
    Raises OSError with the reason."""
    probe = os.path.join(folder, "probe_" + "x" * 60)
    try:
        os.makedirs(folder, exist_ok=True)
        with open(probe, "w", encoding="utf-8"):
            pass
        os.remove(probe)
    except OSError as exc:
        hint = " (its path is very long)" if len(os.path.abspath(folder)) > 150 else ""
        raise OSError(f"results cannot be written to '{folder}'{hint}: "
                      f"{exc.strerror or exc}") from None


def validate(parser, args):
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if args.workers is not None and args.workers < 0:
        parser.error("--workers must not be negative (0 chooses for you)")
    if args.search_runs is not None and args.search_runs < 20:
        parser.error("--search-runs must be at least 20")
    if args.search_pack and wants_search(args):
        parser.error("--search-pack covers every failure; give it or a failure, not both")
    if args.study_too and not args.search_pack:
        parser.error("--study-too goes with --search-pack")
    if args.seed < 0:
        parser.error("--seed must not be negative")
    if not 0 <= args.fail_prob <= 100:
        parser.error("--fail-prob is a percentage between 0 and 100")
    if not 0 <= args.charge_fail <= 100:
        parser.error("--charge-fail is a percentage between 0 and 100")
    if args.airstart_fail is not None and not 0 <= args.airstart_fail <= 100:
        parser.error("--airstart-fail is a percentage between 0 and 100")
    if args.airstart_sigma is not None and args.airstart_sigma < 0:
        parser.error("--airstart-sigma must not be negative")
    if not 0 <= args.airstart_max_tilt <= 180:
        parser.error("--airstart-max-tilt is an angle in degrees, 0 (no limit) to 180")
    for name in ("ignition_sigma", "impulse_sigma", "burn_sigma", "noise", "misalign",
                 "wind_sigma", "wind_dir_sigma", "turbulence", "delay_sigma", "separation_sigma"):
        if getattr(args, name) is not None and getattr(args, name) < 0:
            parser.error(f"--{name.replace('_', '-')} must not be negative")
    if args.noise_tau <= 0:
        parser.error("--noise-tau must be positive")
    for name in ("dry_mass", "rail_length", "rail_travel"):
        value = getattr(args, name)
        if value is not None and value <= 0:
            parser.error(f"--{name.replace('_', '-')} must be positive")
    if args.site:
        if args.lat is not None or args.lon is not None:
            parser.error("give --site or --lat and --lon, not both")
        args.lat, args.lon = sites_store.get(args.site).position
    if (args.lat is None) != (args.lon is None):
        parser.error("--lat and --lon go together")
    if args.lat is not None and not -90 <= args.lat <= 90:
        parser.error("--lat is a latitude between -90 and 90")
    if args.lon is not None and not -180 <= args.lon <= 180:
        parser.error("--lon is a longitude between -180 and 180")
    if args.launch_temp is not None and not -90 <= args.launch_temp <= 60:
        parser.error("--launch-temp is in degrees C, between -90 and 60")
    if args.launch_pressure is not None and not 200 <= args.launch_pressure <= 1100:
        parser.error("--launch-pressure is in hPa, between 200 and 1100")
    if args.station is not None and not (args.station.isdigit() and 4 <= len(args.station) <= 5):
        parser.error("--station is a number such as 03354")
    if args.launch_date:
        try:
            parse_time(args.launch_date)
        except WeatherError as exc:
            parser.error(f"--launch-date: {exc}")
    if args.wind_levels:
        lone = args.wind_levels[0]
        if len(args.wind_levels) == 1 and "," not in lone and lone.lower().endswith((".csv", ".txt")) \
                and not os.path.isfile(lone):
            parser.error(f"--wind-levels: file not found: {lone}")
        try:
            parse_levels(args.wind_levels)
        except (WeatherError, OSError) as exc:
            parser.error(f"--wind-levels: {exc}")
    check_limits(parser, args)


def wants_search(args):
    """Whether the options describe one failure to be searched for."""
    return bool(args.search or args.fail_device or args.fail_separation
                or args.fail_charge is not None or args.cord_broke is not None)


def _named(what, text, names):
    """The number, from 0, of the one meant by text: its number from 1, or its name or a part
    of it that only it has."""
    text = text.strip()
    if text.isdigit() and 1 <= int(text) <= len(names):
        return int(text) - 1
    for test in (lambda name: name.lower() == text.lower(),
                 lambda name: text.lower() in name.lower()):
        found = [i for i, name in enumerate(names) if test(name)]
        if text and len(found) == 1:
            return found[0]
    listed = ", ".join(f"{i + 1} '{name}'" for i, name in enumerate(names)) or "none"
    raise ValueError(f"there is no one {what} '{text}'; there {'are' if len(names) > 1 else 'is'} "
                     f"{listed}")


def _mark(text):
    """The mark for what follows the colon of --fail-device or comes after --cord-broke."""
    text = text.strip().lower()
    if text in ("", "never"):
        return ohduck.Mark(ohduck.FAILED)
    if text == "unknown":
        return ohduck.Mark(ohduck.UNKNOWN)
    if text == "apogee":
        return ohduck.Mark(ohduck.MOVED, at_apogee=True)
    found = re.fullmatch(r"(drag=)?([0-9]*\.?[0-9]+)\s*(s|m|%)?", text)
    if found:
        value, unit = float(found[2]), found[3]
        if found[1] or unit == "%":
            share = value / 100 if unit == "%" else value
            if 0 < share <= 1 and unit in (None, "%"):
                return ohduck.Mark(ohduck.DAMAGED, drag=share)
        elif unit == "s":
            return ohduck.Mark(ohduck.MOVED, time=value)
        elif unit == "m":
            return ohduck.Mark(ohduck.MOVED, altitude=value)
    raise ValueError(f"'{text}' is not apogee, a time such as 12s, a height such as 300m, "
                     "drag=0.4 or unknown")


def failure_case(vehicle, args):
    """The failure the options describe, as an OhDuck case."""
    marks, said = {}, []
    devices = [d.name for d in vehicle.rocket.recovery]
    stages = [ohduck.stage_label(vehicle, k) for k in range(vehicle.n_stages)]
    for text in args.fail_device:
        name, _, when = text.partition(":")
        j = _named("recovery device", name, devices)
        mark = marks[f"deploy:{j}"] = _mark(when)
        said.append(f"{devices[j]} " + {
            ohduck.FAILED: "did not open", ohduck.UNKNOWN: "may not have opened",
            ohduck.DAMAGED: f"opened with {100 * mark.drag:.0f} % of its drag",
        }.get(mark.state, f"opened at {'apogee' if mark.at_apogee else when}"))
    if args.fail_charge is not None:
        charged = [s for s in range(vehicle.n_stages)
                   if np.isfinite(rated_ejection_delays(vehicle)[vehicle.motor_stage == s]).any()]
        if not charged:
            raise ValueError("no motor of this configuration has an ejection charge")
        if not args.fail_charge and len(charged) > 1:
            raise ValueError("say whose charge with --fail-charge: "
                             + ", ".join(f"{s + 1} '{stages[s]}'" for s in charged))
        for k in ([_named("stage", t, stages) for t in args.fail_charge] or charged):
            marks[f"charge:{k}"] = ohduck.Mark(ohduck.FAILED)
            said.append(f"{stages[k]}: ejection charge did not fire" if len(stages) > 1
                        else "ejection charge did not fire")
    for text in args.fail_separation:
        k = _named("stage", text, stages)
        if k == 0:
            raise ValueError("the top stage does not separate from anything")
        marks[f"separation:{k}"] = ohduck.Mark(ohduck.FAILED)
        said.append(f"{stages[k]} did not separate")
    for number in args.fail_motor:
        marks[f"ignition:{number}"] = ohduck.Mark(ohduck.FAILED)
        said.append(f"motor {number} did not light")
    if args.cord_broke is not None:
        mark = _mark(args.cord_broke)
        if mark.state not in (ohduck.FAILED, ohduck.MOVED) or mark.altitude is not None:
            raise ValueError("--cord-broke takes apogee or a time such as 12s")
        marks["cord"] = mark
        said.append("the shock cord broke")
    name = "; ".join(said) or "as planned"
    return ohduck.Case("search", name[0].upper() + name[1:], marks)


def ohduck_maps(args, vehicle, settings, folder, name, source, case, progress):
    """The search pack, or with a case the search for that one failure."""
    from . import offlinepage, searchpack

    def say(text):
        print(f"\n  {text}", flush=True)

    when = f"{args.launch_date} UTC" if args.launch_date else ""
    if settings is not None and settings.site is None:
        say("No launch site is set, so no KML or GPX files and no street map are made; "
            "give --site, or --lat and --lon")
    try:
        if case is None:
            out = os.path.join(folder, "search_pack")
            page = searchpack.build(vehicle, settings, out, name, args.search_runs, when, source,
                                    say, progress, detail=args.search_detail)
            print(f"\n  Search pack: {os.path.abspath(page)}")
        else:
            out = os.path.join(folder, "search")
            page, found = searchpack.search(vehicle, settings, case, out, name, args.search_runs,
                                            when, say=say, progress=progress,
                                            detail=args.search_detail)
            print(f"\n  {case.name}")
            for spot in found["spots"]:
                words = offlinepage.position(searchpack.site_of(settings), *spot.mode)
                where = "  ".join(filter(None, (words["ref"], words["latlon"])))
                print(f"   {spot.name}: most likely {words['away']}  {where}")
                if spot.squares:
                    print("     search first: "
                          + ", ".join(q.reference for q in spot.squares[:5]))
            if found["note"]:
                print(f"   {found['note']}")
            print(f"\n  Search map: {os.path.abspath(page)}")
    except (ValueError, OSError) as exc:
        sys.exit(f"Error: {exc}")
    if args.open:
        webbrowser.open(pathlib.Path(os.path.abspath(page)).as_uri())
    return 0


def recovery_warnings(rocket, study):
    """What went wrong with the recovery in some runs."""
    if not study.settings.descent:
        return []
    m, out = study.metrics, []
    landing = m["landing"][1:]
    for code, text in ((3, "deployed a recovery device while a motor was still burning; "
                           "OpenRocket stops such a flight, and so does ClusterDuck"),
                       (2, "came down without any recovery device deployed"),
                       (0, f"had not landed after {study.settings.time_limit:g} s")):
        count = int(np.sum(landing == code))
        if count:
            out.append(f"{count} of {len(landing)} runs {text}")
    flew = m["status"] != 4
    for j, device in enumerate(rocket.recovery):
        opened = m.get(f"deploy_time_{j + 1}")
        if opened is None or device.deploy_event == "never" or not flew.any() \
                or np.isfinite(opened).any():
            continue
        why = ""
        if device.deploy_event == "altitude":
            highest = float(np.nanmax(study.info["apogee"]))
            if device.deploy_altitude > highest:
                why = (f": it is set to open at {device.deploy_altitude:g} m, above the highest "
                       f"apogee of {highest:.0f} m")
        out.append(f"'{device.name}' never opened in any run{why}")
    if not study.settings.airframe_drag \
            and any(first is not main and first.stage == main.stage and main.deploy_event == "altitude"
           and first.deploy_event not in ("altitude", "never")
           for main in rocket.recovery for first in rocket.recovery):
        out.append("descent under a drogue may be predicted too fast, so drift too short: the drag "
                   "of the airframe itself is left out unless you ask for it (--airframe-drag), and "
                   "some rockets were seen to fall much slower than predicted")
    fast = int(np.sum(np.nan_to_num(m["max_deploy_speed"][1:]) > rocket.recovery_speed_warning))
    if fast:
        out.append(f"{fast} of {len(landing)} runs deployed a recovery device faster than "
                   f"{rocket.recovery_speed_warning:g} m/s (OpenRocket's warning speed)")
    return out


def show_rocket(vehicle):
    info, motors = rocket_rows(vehicle)
    print()
    for key, value in info:
        print(f"  {key:<20} {value}")
    print("\n  Motors (y, z in mm from the centreline):")
    for number, name, mount, position, impulse, burn, when, source in motors:
        print(f"   {number:>2}  {name:<10} at {position:<14} {impulse:>10}  {burn:>7}  "
              f"ignite {when:<7} [{source}]  in '{mount}'")
    if vehicle.n_stages > 1:
        print("\n  Stages (separation, from the top; the first stage has none):")
        for stage in vehicle.rocket.stages:
            event = "" if stage.number == 0 else (
                f"  separates at {stage.separation}"
                + (f" + {stage.separation_delay:g} s" if stage.separation_delay else ""))
            print(f"   {stage.number + 1:>2}  {stage.label}{event}")
    if vehicle.rocket.recovery:
        print("\n  Recovery:")
        for name, kind, area, cd, when in recovery_rows(vehicle):
            print(f"   {name:<34} {kind:<9} {area:>9}  Cd {cd:<12} {when}")
    if vehicle.warnings:
        print("\n  Warnings:")
        for warning in vehicle.warnings:
            print(f"   - {warning}")
    print()


def load_vehicle(args):
    """Read the design and its thrust curves the way the options ask."""
    rocket = load_rocket(args.design, config=args.config, fill_motor=args.motor)
    paths = list(args.motors)
    if not paths or args.nearby_motors:
        folder = os.path.dirname(os.path.abspath(args.design))
        paths += [os.path.join(folder, n) for n in sorted(os.listdir(folder))
                  if n.lower().endswith((".eng", ".rse"))]
    databases = not args.no_motor_database
    if databases:
        paths += openrocket_sources()  # after your own files, which come first
    library = load_library(paths, rocket.warnings, databases)
    curves = resolve_motors(rocket.slots, library, rocket.warnings, filled=bool(args.motor))
    if args.dry_cg is not None and args.dry_cg / 1000 > rocket.length:
        raise ValueError(f"--dry-cg is {args.dry_cg:g} mm from the nose tip, but the rocket is "
                         f"only {1000 * rocket.length:.0f} mm long")
    vehicle = Vehicle(rocket, curves,
                      dry_mass=None if args.dry_mass is None else args.dry_mass / 1000,
                      dry_cg=None if args.dry_cg is None else args.dry_cg / 1000,
                      cd=args.cd, use_saved=not args.no_saved_calibration)
    if vehicle.n_motors < 2:
        vehicle.warnings.append("only one motor in this configuration: there is no cluster effect")
    return rocket, vehicle


def make_view(target):
    """Fly the median run of a finished study again, for its animation."""
    from . import viewdata

    def progress(part):
        print(f"  Animating: {100 * part:.0f} %", flush=True)

    print(f"  {safety.TITLE}: {safety.SHORT}")
    try:
        path = viewdata.create(target, progress, say=lambda text: print(f"  {text}", flush=True))
    except (OrkError, ValueError, OSError) as exc:
        sys.exit(f"Error: {exc}")
    print(f"  Animation: {os.path.abspath(path)}")
    return 0


def say_workers(*started):
    """Say how many worker processes the run will keep busy, if there are any."""
    pieces = sum(len(item.parts if hasattr(item, "parts") else
                     [p for _, _, pending in item.items for p in pending.parts])
                 for item in started if item is not None)
    allowed = parallel.workers()
    if allowed > 1 and pieces > 1:
        busy = min(allowed, pieces)
        why = "" if busy == allowed else f"; this run has {pieces} batches to fly at once"
        print(f"  Speed {parallel.speed()}: {busy} worker processes fly at once "
              f"(up to {allowed} are allowed{why})", flush=True)
        if parallel.memory_note():
            print(f"  {parallel.memory_note()}", flush=True)


def main(argv=None):
    try:
        return _main(argv)
    finally:
        parallel.shutdown()  # work not yet started is dropped, so a failure does not wait for it


def _main(argv):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        from .gui import main as open_window
        return open_window([])
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    validate(parser, args)
    parallel.set_speed(args.speed)
    parallel.set_workers(args.workers)
    if args.speed_info:
        print(hardware.describe(hardware.detect()))
        print()
        print(f"  In use now: speed {parallel.speed()}, {parallel.workers()} "
              f"worker process{'es' * (parallel.workers() != 1)}")
        if parallel.memory_note():
            print(f"  {parallel.memory_note()}")
        return 0
    if args.animate:
        return make_view(args.animate)
    if args.demo:
        args.design = args.design or os.path.join(ROOT, "examples", "demo_cluster.ork")
    if args.update_motors is not None:
        try:
            motors, curves = import_database(args.update_motors or None)
        except (ValueError, OSError) as exc:
            sys.exit(f"Error: {exc}")
        print(f"  Motor database updated: {motors} motors, {curves} thrust curves")
        if not args.design:
            return 0
    if not args.design:
        parser.error("give a .ork file, or use --demo")
    if not os.path.isfile(args.design):
        parser.error(f"file not found: {args.design}")

    print(f"  {safety.TITLE}: {safety.SHORT}")
    print("  See the Safety section of README.md.")
    try:
        rocket, vehicle = load_vehicle(args)
        source = Source.of(args)
    except (OrkError, ValueError, OSError) as exc:
        sys.exit(f"Error: {exc}")

    bad = [n for n in args.fail_motor if not 1 <= n <= vehicle.n_motors]
    if bad:
        parser.error(f"--fail-motor: there is no motor {bad[0]} (1 to {vehicle.n_motors})")
    if not nominal_ignition(vehicle)[1].any():
        sys.exit("Error: every motor in this configuration is set to never ignite")

    show_rocket(vehicle)
    if args.info:
        return 0

    stem = pathlib.Path(args.design).stem
    folder = args.out or os.path.join("results", stem)
    try:
        check_folder(folder)
    except OSError as exc:
        sys.exit(f"Error: {exc}")
    case = None
    if wants_search(args):
        try:
            case = failure_case(vehicle, args)
        except ValueError as exc:
            parser.error(str(exc))
    if args.search_pack and args.weather == "auto" and args.launch_date:
        # a pack for a set time takes the forecast ensemble for it, unless told otherwise
        args.weather, args.weather_source = "advanced", args.weather_source or "ensemble"
    model = weather_model(args, rocket)
    summary = vehicle.static_summary()["liftoff"]
    if summary["margin"] < 1:
        vehicle.warnings.append(f"static margin at liftoff is only {summary['margin']:.2f} calibres")
        print(f"  Note: {vehicle.warnings[-1]}")
    try:
        settings = flight_settings(args, rocket, vehicle, folder)
    except (ValueError, OSError) as exc:
        sys.exit(f"Error: {exc}")
    terrain_note = None
    if case is None and not (args.search_pack and not args.study_too):  # the search makes its own
        terrain_note = add_terrain(args, rocket, settings, folder, vehicle.warnings)
        if terrain_note:
            print(f"  {terrain_note}")
        elif vehicle.warnings and vehicle.warnings[-1].startswith("flown over flat ground"):
            print(f"  Note: {vehicle.warnings[-1]}")
    if model != "basic":
        print(f"  Weather: {describe(settings)}")
        unused = [name for name, given in (("--wind", args.wind is not None),
                                           ("--turbulence", model == "multilayer" and args.turbulence))
                  if given]
        if unused:
            print(f"  Note: {' and '.join(unused)} not used by {model} weather")
        print(f"  Launch: rail {settings.rail_length:g} m at {settings.rail_angle:g} deg{towards(settings)}")
    else:
        if rocket.conditions.get("wind_model") == "multilevel":
            print("  Note: the design saves a multi-level wind; flying basic weather as asked")
        print(f"  Launch: rail {settings.rail_length:g} m at {settings.rail_angle:g} deg"
              f"{towards(settings)}, wind {settings.wind:g} m/s from {settings.wind_from:g} deg"
              + (f", gusts {100 * settings.turbulence:.3g} %" if settings.turbulence else ""))
        if args.lat is not None and args.altitude is None and "altitude taken" not in (terrain_note or ""):
            print(f"  Note: the launch site moved but its altitude is still the design's, "
                  f"{settings.altitude:g} m; give --altitude for the new site")
    print(f"  Attitude held for {settings.rail_travel:.3f} m of travel")

    if case is None and not (args.search_pack and not args.study_too):
        heavy = hardware.memory_warning(settings.runs, settings.descent, hardware.detect())
        if heavy:
            print(f"  Warning: {heavy}")

    started = time.time()

    terminal = sys.stdout.isatty()  # rewrite one line on screen; separate lines into a pipe

    def progress(done, total):
        print(f"{chr(13) if terminal else ''}  Simulating: {done}/{total} runs",
              end="" if terminal else "\n", flush=True)

    if case is not None or (args.search_pack and not args.study_too):
        return ohduck_maps(args, vehicle, settings, folder, stem, source, case, progress)

    def stage(label):
        print(f"\n  Extra study: {label}", flush=True)

    # Everything that can be flown is started now, the main study first: with several workers
    # the extra studies are flown while the main one is, and with one they wait their turn.
    extra_runs = min(settings.runs, 150)
    alone = args.no_breakdown and args.sweep is None and settings.runs + 1 <= settings.batch
    main_study = PendingStudy(vehicle, settings, spread=not alone)  # one batch: nothing beside it
    breakdown_study = None if args.no_breakdown else start_breakdown(vehicle, settings, extra_runs)
    sweep_study = None
    if args.sweep is not None:
        levels = args.sweep or [0, 10, 25, 50, 100, 200]
        sweep_study = start_sweep(vehicle, settings, sorted(max(v, 0) / 1000 for v in levels),
                                  extra_runs)
    say_workers(main_study, breakdown_study, sweep_study)
    study = main_study.result(progress)
    print()
    before = len(vehicle.warnings)  # those found in flight are printed after the results
    top_mach = float(np.nanmax(study.records["mach"]))
    if top_mach > TRANSONIC_MACH:
        vehicle.warnings.append(f"speed reaches Mach {top_mach:.2f}: above Mach {TRANSONIC_MACH:g} the "
                                "aerodynamics are transonic and supersonic estimates that have not been "
                                "checked against flight data")
    vehicle.warnings.extend(domain_warnings(vehicle, study))
    status = study.metrics["status"][1:]
    if (status == 0).any() and not study.settings.descent:
        vehicle.warnings.append(
            f"{int(np.sum(status == 0))} of {len(status)} runs were still climbing after "
            f"{study.settings.max_time:g} s, so their apogee is only the height when time ran out; "
            "raise --max-ascent")
    stuck = unflown(vehicle, study)
    if stuck:
        vehicle.warnings.append(stuck)
    vehicle.warnings.extend(recovery_warnings(rocket, study))
    beyond = outside_terrain(study)
    if beyond:
        vehicle.warnings.append(f"{beyond} of the runs ended within 2 % of the edge of the terrain "
                                f"({settings.ground.half / 1000:g} km from the pad) or beyond it: "
                                "there the ground is taken to be as high as the edge")
    if settings.weather is not None:
        highest, top = float(np.nanmax(study.info["apogee"])), settings.weather.top(settings.altitude)
        if highest > top:
            what = "highest wind level" if model == "multilayer" else "end of the weather data"
            vehicle.warnings.append(f"flights climb to {highest:.0f} m above the site, past the "
                                    f"{what} at {top:.0f} m; above it the wind is held constant")

    variants = None if breakdown_study is None else breakdown_study.result(stage)
    sweep_results = None if sweep_study is None else sweep_study.result(stage)

    print("\n  Drawing charts...", flush=True)
    report = write_report(folder, vehicle, study, variants, sweep_results, source=source)

    print("\n  Results")
    for key, value, note in headline(vehicle, study):
        print(f"   {key:<52} {value:>10}   {note}")
    for warning in vehicle.warnings[before:]:
        print(f"  Note: {warning}")
    print(f"\n  Finished in {time.time() - started:.1f} s")
    print(f"  Report: {os.path.abspath(report)}")
    print(f"  Per-run data: {os.path.abspath(os.path.join(folder, 'runs.csv'))}")
    if args.open:
        webbrowser.open(pathlib.Path(os.path.abspath(report)).as_uri())
    if args.search_pack:
        return ohduck_maps(args, vehicle, settings, folder, stem, source, None, progress)
    return 0
