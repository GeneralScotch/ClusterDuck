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
import os
import pathlib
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
from .montecarlo import (DELAY_DISTRIBUTIONS, IGNITION_DISTRIBUTIONS, Settings, breakdown,
                         nominal_ignition, run_study, sweep)
from .motordb import import_database, openrocket_sources
from .motors import load_library, resolve_motors
from .ork import OrkError, load_rocket
from . import safety
from .replay import Source
from .report import headline, recovery_rows, rocket_rows, write_report
from .vehicle import Vehicle
from .weather import MODELS as WEATHER_MODELS, Level, Multilayer, describe
from .weatherdata import (MODELS as FORECAST_MODELS, OPENROCKET_DEFAULT_SITE, SITES, SOURCES,
                          STATIONS, Request, WeatherError, nearest_station, obtain, parse_levels, parse_time,
                          sounding_time, utc_now)


def build_parser():
    p = argparse.ArgumentParser(
        prog="python -m clusterduck",
        description="Monte Carlo of ignition timing and thrust noise for clustered rocket motors.")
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
    g.add_argument("-n", "--runs", type=int, default=300)
    g.add_argument("--seed", type=int, default=1)
    g.add_argument("--ignition-sigma", type=float, default=50.0, metavar="MS",
                   help="ignition scatter in milliseconds (default 50)")
    g.add_argument("--ignition-dist", choices=IGNITION_DISTRIBUTIONS, default="normal")
    g.add_argument("--fail-prob", type=float, default=0.0, metavar="PCT",
                   help="chance in percent that each motor fails to light")
    g.add_argument("--fail-motor", type=int, nargs="+", default=[], metavar="N",
                   help="motor number(s) that never light, to study a specific failure")
    g.add_argument("--airstart-sigma", type=float, metavar="MS",
                   help="a motor that waits for the stage below (an air-start) lights its ignition "
                        "delay after that stage's burnout or ejection charge; scatter of that "
                        "delay in milliseconds (default: as --ignition-sigma)")
    g.add_argument("--airstart-fail", type=float, metavar="PCT",
                   help="chance in percent that an air-started motor fails to light (default: "
                        "as --fail-prob)")
    g.add_argument("--airstart-max-tilt", type=float, default=0.0, metavar="DEG",
                   help="do not light an air-started motor if the rocket is tilted more than this "
                        "from vertical (default 0: no limit)")
    g.add_argument("--separation-sigma", type=float, default=0.0, metavar="MS",
                   help="scatter of the delay between the event that separates a stage and its "
                        "separation, in milliseconds")
    g.add_argument("--impulse-sigma", type=float, default=3.0, metavar="PCT")
    g.add_argument("--burn-sigma", type=float, default=3.0, metavar="PCT")
    g.add_argument("--noise", type=float, default=5.0, metavar="PCT",
                   help="random noise on each thrust curve, percent standard deviation")
    g.add_argument("--noise-tau", type=float, default=30.0, metavar="MS",
                   help="how quickly the noise changes (correlation time)")
    g.add_argument("--misalign", type=float, default=0.0, metavar="DEG",
                   help="thrust misalignment, standard deviation per axis")
    g.add_argument("--no-breakdown", action="store_true",
                   help="skip the one-source-at-a-time comparison")
    g.add_argument("--sweep", type=float, nargs="*", metavar="MS",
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
    g.add_argument("--wind", type=float, help="mean wind speed, m/s")
    g.add_argument("--wind-from", type=float, default=270.0, help="compass degrees (default west)")
    g.add_argument("--wind-sigma", type=float, default=0.0, help="run-to-run wind speed scatter, m/s")
    g.add_argument("--wind-dir-sigma", type=float, default=0.0, help="run-to-run direction scatter, deg")
    g.add_argument("--turbulence", type=float, default=0.0, metavar="PCT",
                   help="gusts as a percentage of mean wind")
    g.add_argument("--rail-length", type=float, help="length of the launch rail or rod, m")
    g.add_argument("--rail-travel", type=float, metavar="M",
                   help="distance the rocket is held (default: rail length less the height "
                        "of the aft launch lug above the tail)")
    g.add_argument("--rail-angle", type=float, help="degrees from vertical")
    g.add_argument("--rail-azimuth", type=float, default=0.0, help="compass direction of the tilt")
    g.add_argument("--roll", type=float, default=0.0, help="rotate the rocket on the rail, deg")
    g.add_argument("--altitude", type=float, help="launch site altitude, m")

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
    g.add_argument("--lat", type=float, help="advanced: launch site latitude (default: the design's)")
    g.add_argument("--lon", type=float, help="advanced: launch site longitude, east positive")
    g.add_argument("--site", choices=SITES,
                   help="advanced: a UK club launch site instead of --lat and --lon ("
                        + ", ".join(f"{k} {v[0].split(',')[0]}" for k, v in SITES.items()) + ")")
    g.add_argument("--station", metavar="NUMBER",
                   help="advanced: sounding station (default: the nearest of "
                        + ", ".join(f"{n} {v[0].split(',')[0]}" for n, v in STATIONS.items()) + ")")
    g.add_argument("--weather-refresh", action="store_true",
                   help="download again even if the output folder already holds this weather")

    g = p.add_argument_group("rocket overrides and criteria")
    g.add_argument("--dry-mass", type=float, metavar="G", help="mass without any motors, grams")
    g.add_argument("--dry-cg", type=float, metavar="MM", help="CG without motors, mm from nose tip")
    g.add_argument("--cd", type=float, help="use a constant drag coefficient")
    g.add_argument("--no-saved-calibration", action="store_true",
                   help="ignore mass/CG stored in the saved OpenRocket simulation")
    g.add_argument("--aoa-limit", type=float, default=10.0, metavar="DEG")
    g.add_argument("--min-speed", type=float, default=10.0, metavar="MS",
                   help="airspeed below which angle of attack is not scored (default 10 m/s)")
    return p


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


def advanced_weather(args, rocket, settings, folder, warnings):
    """Read or download the advanced weather into the settings."""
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
        now = utc_now()
        if source == "past" and not args.launch_date:
            raise ValueError("past weather needs --launch-date")
        when = parse_time(args.launch_date or f"{now:%Y-%m-%d %H:%M}")
        if source == "sounding":
            when = sounding_time(when if args.launch_date else now, now)
        request["time"] = f"{when:%Y-%m-%d %H}:00"
    request = Request(**request)
    weather, elevation = obtain(request, folder, warnings, refresh=args.weather_refresh,
                                say=lambda text: print(f"  {text}", flush=True))
    settings.weather = weather
    if elevation is None:
        return
    if args.altitude is None and not saved.get("altitude"):
        settings.altitude = elevation
        print(f"  Launch site altitude taken from the weather model's ground: {elevation:.0f} m")
    elif abs(settings.altitude - elevation) > 100:
        warnings.append(f"the launch site altitude is {settings.altitude:g} m but the weather "
                        f"model's ground there is at {elevation:.0f} m")


def make_settings(args, rocket):
    """The settings of a run. Advanced weather is added by advanced_weather()."""
    saved = rocket.conditions

    def pick(value, key, fallback):
        return value if value is not None else saved.get(key, fallback)

    settings = Settings(
        runs=args.runs, seed=args.seed,
        ignition_sigma=args.ignition_sigma / 1000, ignition_dist=args.ignition_dist,
        fail_prob=args.fail_prob / 100, force_fail=tuple(args.fail_motor),
        airstart_sigma=None if args.airstart_sigma is None else args.airstart_sigma / 1000,
        airstart_fail=None if args.airstart_fail is None else args.airstart_fail / 100,
        airstart_max_tilt=args.airstart_max_tilt, separation_sigma=args.separation_sigma / 1000,
        impulse_sigma=args.impulse_sigma / 100, burn_sigma=args.burn_sigma / 100,
        noise_sigma=args.noise / 100, noise_tau=args.noise_tau / 1000, misalign_deg=args.misalign,
        wind=pick(args.wind, "wind", 2.0), wind_from=args.wind_from, wind_sigma=args.wind_sigma,
        wind_dir_sigma=args.wind_dir_sigma, turbulence=args.turbulence / 100,
        altitude=pick(args.altitude, "altitude", 0.0),
        rail_length=pick(args.rail_length, "rail_length", 1.0), rail_travel=args.rail_travel,
        rail_angle=pick(args.rail_angle, "rail_angle", 0.0),
        rail_azimuth=args.rail_azimuth, roll=args.roll,
        aoa_limit=args.aoa_limit, aoa_min_speed=args.min_speed,
        descent=not args.no_descent and bool(rocket.recovery),
        delay_sigma=args.delay_sigma, delay_units=args.delay_units, delay_dist=args.delay_dist,
        charge_fail=args.charge_fail / 100,
    )
    site = ((args.lat, args.lon) if args.lat is not None
            else (saved.get("latitude"), saved.get("longitude")))
    settings.site = None if None in site else site
    if weather_model(args, rocket) == "multilayer":
        settings.weather = multilayer_weather(args, rocket)
        settings.weather.air(settings.altitude)  # a site too high for it is refused now
    return settings


def validate(parser, args):
    if args.runs < 1:
        parser.error("--runs must be at least 1")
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
    if not 0 <= args.airstart_max_tilt < 180:
        parser.error("--airstart-max-tilt is an angle in degrees, 0 (no limit) to 180")
    for name in ("ignition_sigma", "impulse_sigma", "burn_sigma", "noise", "misalign",
                 "wind_sigma", "wind_dir_sigma", "turbulence", "delay_sigma", "separation_sigma"):
        if getattr(args, name) < 0:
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
        _, args.lat, args.lon = SITES[args.site]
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
    if args.station is not None and not args.station.isdigit():
        parser.error("--station is a number such as 03354")
    if args.launch_date:
        try:
            parse_time(args.launch_date)
        except WeatherError as exc:
            parser.error(f"--launch-date: {exc}")
    if args.wind_levels:
        try:
            parse_levels(args.wind_levels)
        except (WeatherError, OSError) as exc:
            parser.error(f"--wind-levels: {exc}")


def recovery_warnings(rocket, study):
    """What went wrong with the recovery in some runs."""
    if not study.settings.descent:
        return []
    m, out = study.metrics, []
    landing = m["landing"]
    for code, text in ((3, "deployed a recovery device while a motor was still burning; "
                           "OpenRocket stops such a flight, and so does ClusterDuck"),
                       (2, "came down without any recovery device deployed"),
                       (0, f"had not landed after {study.settings.time_limit:g} s")):
        count = int(np.sum(landing == code))
        if count:
            out.append(f"{count} of {len(landing)} runs {text}")
    fast = int(np.sum(np.nan_to_num(m["max_deploy_speed"]) > rocket.recovery_speed_warning))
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
    curves = resolve_motors(rocket.slots, library, rocket.warnings)
    vehicle = Vehicle(rocket, curves,
                      dry_mass=None if args.dry_mass is None else args.dry_mass / 1000,
                      dry_cg=None if args.dry_cg is None else args.dry_cg / 1000,
                      cd=args.cd, use_saved=not args.no_saved_calibration)
    if vehicle.n_motors < 2:
        vehicle.warnings.append("only one motor in this configuration: there is no cluster effect")
    return rocket, vehicle


def animate(target):
    """Fly the median run of a finished study again, for its animation."""
    from . import animation

    def progress(part):
        print(f"  Animating: {100 * part:.0f} %", flush=True)

    print(f"  {safety.TITLE}: {safety.SHORT}")
    try:
        path = animation.create(target, progress, say=lambda text: print(f"  {text}", flush=True))
    except (OrkError, ValueError, OSError) as exc:
        sys.exit(f"Error: {exc}")
    print(f"  Animation: {os.path.abspath(path)}")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        from .gui import main as open_window
        return open_window([])
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    validate(parser, args)
    if args.animate:
        return animate(args.animate)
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
    model = weather_model(args, rocket)
    try:
        settings = make_settings(args, rocket)
    except (ValueError, OSError) as exc:
        sys.exit(f"Error: {exc}")
    summary = vehicle.static_summary()["liftoff"]
    if summary["margin"] < 1:
        vehicle.warnings.append(f"static margin at liftoff is only {summary['margin']:.2f} calibres")
        print(f"  Note: {vehicle.warnings[-1]}")
    if settings.rail_travel is None:
        settings.rail_travel = vehicle.guided_travel(settings.rail_length)
        if settings.rail_travel <= 0:
            sys.exit("Error: the aft launch lug sits above the top of the rail; "
                     "check --rail-length or set --rail-travel")
    if model == "advanced":
        try:
            advanced_weather(args, rocket, settings, folder, vehicle.warnings)
        except (ValueError, OSError) as exc:
            sys.exit(f"Error: {exc}")
    if model != "basic":
        print(f"  Weather: {describe(settings)}")
        unused = [name for name, given in (("--wind", args.wind is not None),
                                           ("--turbulence", model == "multilayer" and args.turbulence))
                  if given]
        if unused:
            print(f"  Note: {' and '.join(unused)} not used by {model} weather")
        print(f"  Launch: rail {settings.rail_length:g} m at {settings.rail_angle:g} deg")
    else:
        if rocket.conditions.get("wind_model") == "multilevel":
            print("  Note: the design saves a multi-level wind; flying basic weather as asked")
        print(f"  Launch: rail {settings.rail_length:g} m at {settings.rail_angle:g} deg, "
              f"wind {settings.wind:g} m/s from {settings.wind_from:g} deg")
    print(f"  Attitude held for {settings.rail_travel:.3f} m of travel")

    started = time.time()

    terminal = sys.stdout.isatty()  # rewrite one line on screen; separate lines into a pipe

    def progress(done, total):
        print(f"{chr(13) if terminal else ''}  Simulating: {done}/{total} runs",
              end="" if terminal else "\n", flush=True)

    def stage(label):
        print(f"\n  Extra study: {label}", flush=True)

    study = run_study(vehicle, settings, progress)
    print()
    top_mach = float(np.nanmax(study.records["mach"]))
    if top_mach > TRANSONIC_MACH:
        vehicle.warnings.append(f"speed reaches Mach {top_mach:.2f}: above Mach {TRANSONIC_MACH:g} the "
                                "aerodynamics are transonic and supersonic estimates that have not been "
                                "checked against flight data")
    if (study.metrics["status"] == 0).any():
        vehicle.warnings.append("some runs reached the simulation time limit before apogee")
    vehicle.warnings.extend(recovery_warnings(rocket, study))
    if settings.weather is not None:
        highest, top = float(np.nanmax(study.info["apogee"])), settings.weather.top(settings.altitude)
        if highest > top:
            what = "highest wind level" if model == "multilayer" else "end of the weather data"
            vehicle.warnings.append(f"flights climb to {highest:.0f} m above the site, past the "
                                    f"{what} at {top:.0f} m; above it the wind is held constant")

    extra_runs = min(settings.runs, 150)
    variants = None if args.no_breakdown else breakdown(vehicle, settings, extra_runs, stage)
    sweep_results = None
    if args.sweep is not None:
        levels = args.sweep or [0, 10, 25, 50, 100, 200]
        sweep_results = sweep(vehicle, settings, sorted(max(v, 0) / 1000 for v in levels),
                              extra_runs, stage)

    print("\n  Drawing charts...", flush=True)
    report = write_report(folder, vehicle, study, variants, sweep_results, source=source)

    print("\n  Results")
    for key, value, note in headline(vehicle, study):
        print(f"   {key:<52} {value:>10}   {note}")
    print(f"\n  Finished in {time.time() - started:.1f} s")
    print(f"  Report: {os.path.abspath(report)}")
    print(f"  Per-run data: {os.path.abspath(os.path.join(folder, 'runs.csv'))}")
    if args.open:
        webbrowser.open(pathlib.Path(os.path.abspath(report)).as_uri())
    return 0
