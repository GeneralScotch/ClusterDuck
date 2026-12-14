"""Turning what is on the form into a command line run. No GUI code here."""

from __future__ import annotations

import datetime as dt
import math
import os
import queue
import random
import re
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass

from .. import cli  # first: it explains a missing package
from .. import hardware, ohduck, ork, sites_store, weatherdata
from ..motordb import default_database
from ..motors import load_database
from ..ork import load_xml
from ..weather import MODELS as WEATHER_MODELS
from ..weatherdata import (OPENROCKET_DEFAULT_SITE, PAST_FROM, PAST_START, STATIONS,
                           parse_levels, parse_time, sounding_time, utc_now)

ROOT = cli.ROOT
RESULTS = os.path.join(ROOT, "results")
MOTORS = os.path.join(ROOT, "motors")
EXAMPLES = os.path.join(ROOT, "examples")
EXAMPLE = os.path.join(EXAMPLES, "demo_cluster.ork")


@dataclass(frozen=True)
class Field:
    group: str
    key: str                # command line option name, with underscores
    label: str
    kind: str = "number"    # "number", "whole" or "choice"


FIELDS = (
    Field("Monte Carlo", "runs", "Number of runs", "whole"),
    Field("Monte Carlo", "seed", "Random seed", "whole"),
    Field("Monte Carlo", "speed", "Speed", "choice"),
    Field("Monte Carlo", "aoa_limit", "Angle of attack limit (deg)"),
    Field("Monte Carlo", "min_speed", "Score angle above (m/s)"),
    Field("Monte Carlo", "max_ascent", "Longest ascent (s)"),
    Field("Ignition", "ignition_sigma", "Ignition scatter (ms)"),
    Field("Ignition", "ignition_dist", "Distribution", "choice"),
    Field("Ignition", "fail_prob", "Chance a motor fails (%)"),
    Field("Ignition", "airstart_sigma", "Air-start delay scatter (ms)"),
    Field("Ignition", "airstart_fail", "Chance an air-start fails (%)"),
    Field("Ignition", "airstart_max_tilt", "Air-start tilt limit (deg)"),
    Field("Ignition", "separation_sigma", "Separation delay scatter (ms)"),
    Field("Thrust curve", "noise", "Random noise (%)"),
    Field("Thrust curve", "noise_tau", "Noise time scale (ms)"),
    Field("Thrust curve", "impulse_sigma", "Total impulse scatter (%)"),
    Field("Thrust curve", "burn_sigma", "Burn time scatter (%)"),
    Field("Thrust curve", "misalign", "Thrust misalignment (deg)"),
    Field("Uncertainty", "drag_sigma", "Drag (%)"),
    Field("Uncertainty", "normal_sigma", "Normal force (%)"),
    Field("Uncertainty", "mass_sigma", "Mass without motors (%)"),
    Field("Uncertainty", "cg_sigma", "CG without motors (mm)"),
    Field("Uncertainty", "density_sigma", "Air density (%)"),
    Field("Uncertainty", "rail_sigma", "Rail angle (deg)"),
    Field("Uncertainty", "chute_sigma", "Parachute drag (%)"),
    Field("Rocket overrides", "dry_mass", "Mass without motors (g)"),
    Field("Rocket overrides", "dry_cg", "CG without motors (mm)"),
    Field("Rocket overrides", "cd", "Constant drag coefficient"),
    Field("Recovery", "delay_sigma", "Ejection delay scatter"),
    Field("Recovery", "delay_units", "Scatter in", "choice"),
    Field("Recovery", "delay_dist", "Distribution", "choice"),
    Field("Recovery", "charge_fail", "Chance a charge fails (%)"),
    Field("Wind", "weather", "Weather model", "choice"),
    Field("Wind", "wind", "Mean speed (m/s)"),
    Field("Wind", "wind_from", "Blowing from (deg)"),
    Field("Wind", "wind_sigma", "Speed scatter (m/s)"),
    Field("Wind", "wind_dir_sigma", "Direction scatter (deg)"),
    Field("Wind", "turbulence", "Gusts (% of mean)"),
    Field("Launch", "rail_length", "Rail length (m)"),
    Field("Launch", "rail_travel", "Guided travel (m)"),
    Field("Launch", "rail_angle", "Rail angle (deg)"),
    Field("Launch", "rail_azimuth", "Tilted towards (deg)"),
    Field("Launch", "roll", "Rocket roll on rail (deg)"),
    Field("Launch", "lat", "Latitude"),
    Field("Launch", "lon", "Longitude (east +)"),
    Field("Launch", "altitude", "Site altitude (m)"),
)
LABELS = {f.key: f.label for f in FIELDS}
OVERRIDES = ("dry_mass", "dry_cg", "cd")
DISTRIBUTIONS = cli.IGNITION_DISTRIBUTIONS
MACHINE = hardware.detect()  # the speeds on offer depend on the computer
CHOICES = {"ignition_dist": DISTRIBUTIONS, "weather": ("auto",) + WEATHER_MODELS,
           "speed": tuple(level.name for level in hardware.levels(MACHINE)),
           "delay_dist": cli.DELAY_DISTRIBUTIONS, "delay_units": ("s", "pct")}
SWEEP_LEVELS = "0 10 25 50 100 200"

# the settings of the weather dialog, by the model that uses them
WEATHER_SETTINGS = {
    "multilayer": ("wind_levels", "altitude_ref", "launch_temp", "launch_pressure"),
    "advanced": ("weather_source", "weather_file", "weather_model", "launch_date", "station"),
}
WEATHER_KEYS = tuple(k for keys in WEATHER_SETTINGS.values() for k in keys)
WEATHER_NUMBERS = ("launch_temp", "launch_pressure")
# the launch site is a setting of its own (lat and lon, under Launch): every model flies at it
# the advanced weather sources, and the forecast models each can use ("" = automatic)
SOURCE_NAMES = {"forecast": "Live forecast", "ensemble": "Forecast ensemble",
                "past": "Past forecast", "sounding": "Balloon sounding", "custom": "My CSV file",
                "saved": "Weather from an earlier run", "standard": "Standard atmosphere"}
MODEL_NAMES = {
    "forecast": {"": "Automatic: the best for the date",
                 "ukv": "Met Office UKV 2 km (about 2 days ahead)",
                 "ukmo": "Met Office global 10 km (about 7 days)", "gfs": "NOAA GFS global"},
    "past": {"": "Automatic: Met Office or NOAA GFS", "ukmo": "Met Office global 10 km",
             "gfs": "NOAA GFS global"},
    "ensemble": {"": "Automatic: ECMWF", "ecmwf": "ECMWF ensemble (51 members)",
                 "gfs": "NOAA GFS ensemble (31 members)"},
}
# boxes on the form that a model takes no notice of
UNUSED = {"multilayer": ("wind", "wind_from", "turbulence"), "advanced": ("wind", "wind_from")}
LABELS.update(wind_levels="Wind levels", altitude_ref="Level altitudes",
              launch_temp="Launch temperature", launch_pressure="Launch pressure",
              weather_source="Source", weather_file="File or web address",
              weather_model="Forecast model", launch_date="Date and time",
              station="Sounding station", weather_refresh="Download again",
              base_drag_cut="Less base drag while motors burn",
              airframe_drag="Count the airframe's drag under a parachute")


def _flag(key):
    return "--" + key.replace("_", "-")


def default_form():
    """The form as the command line would fill it. Blank means 'let the program decide'."""
    args = cli.build_parser().parse_args([])

    def show(value):
        if value is None:
            return ""
        return f"{value:g}" if isinstance(value, float) else str(value)

    form = {f.key: show(getattr(args, f.key)) for f in FIELDS}
    form.update({key: show(getattr(args, key)) for key in WEATHER_KEYS})
    form["speed"] = hardware.resolve(hardware.DEFAULT, MACHINE).name
    form.update(config="", motor="", no_saved_calibration=False, breakdown=True, descent=True,
                sweep=False, sweep_levels=SWEEP_LEVELS, fail_motor=[], weather_refresh=False,
                search_pack=False, terrain=True, base_drag_cut=False,
                airframe_drag=False)
    return form


def random_seed(previous=""):
    """A new random seed, as text for the form; never the one already there."""
    while True:
        text = str(random.SystemRandom().randrange(1, 1_000_000))
        if text != previous.strip():
            return text


def motor_note():
    """What is available besides the user's own thrust curve files."""
    path = default_database()
    if path is None:
        return "No OpenRocket motor database yet: press Update from OpenRocket."
    try:
        curves = load_database(path)
    except (ValueError, OSError):
        return "The motor database cannot be read: press Update from OpenRocket."
    motors = len({(c.manufacturer, c.designation, c.diameter) for c in curves})
    return (f"Your .eng / .rse files come first. Everything else: OpenRocket database, "
            f"{motors} motors, {len(curves)} curves.")


def _check_number(text, label, whole=False):
    try:
        value = int(text) if whole else float(text)
    except ValueError:
        kind = "a whole number" if whole else "a number"
        raise ValueError(f"{label}: '{text}' is not {kind}") from None
    if not math.isfinite(value):
        raise ValueError(f"{label}: '{text}' is not a usable number")
    return value


def design_arguments(design, motor_paths, form):
    """The arguments that decide how the rocket is read."""
    arguments = [design]
    if motor_paths:
        arguments += ["--motors", *motor_paths, "--nearby-motors"]
    for key in ("config", "motor"):
        text = form.get(key, "").strip()
        if text:
            arguments.append(f"{_flag(key)}={text}")
    for key in OVERRIDES:
        text = form.get(key, "").strip()
        if text:
            _check_number(text, LABELS[key])
            arguments.append(f"{_flag(key)}={text}")
    if form.get("no_saved_calibration"):
        arguments.append("--no-saved-calibration")
    return arguments


def run_arguments(design, motor_paths, form, out):
    """The complete command line arguments for a simulation."""
    arguments = design_arguments(design, motor_paths, form)
    unused = UNUSED.get(form.get("weather", ""), ())
    for entry in FIELDS:
        text = form.get(entry.key, "").strip()
        if entry.key in OVERRIDES or entry.key in unused or not text:
            continue
        if entry.key == "speed" and (hardware.resolve(text, MACHINE)
                                     == hardware.resolve(hardware.DEFAULT, MACHINE)):
            continue  # the program's own choice, which is the same on this computer
        if entry.kind != "choice":
            _check_number(text, entry.label, entry.kind == "whole")
        arguments.append(f"{_flag(entry.key)}={text}")
    arguments += weather_arguments(form)
    if form.get("fail_motor"):
        arguments += ["--fail-motor", *[str(n) for n in form["fail_motor"]]]
    if not form.get("breakdown", True):
        arguments.append("--no-breakdown")
    if not form.get("descent", True):
        arguments.append("--no-descent")
    if not form.get("terrain", True):
        arguments.append("--no-terrain")
    if form.get("base_drag_cut"):
        arguments.append("--base-drag-cut")
    if form.get("airframe_drag"):
        arguments.append("--airframe-drag")
    if form.get("sweep"):
        levels = form.get("sweep_levels", "").replace(",", " ").split()
        for level in levels:
            if _check_number(level, "Sweep levels") < 0:
                raise ValueError("Sweep levels must not be negative")
        arguments += ["--sweep", *levels]
    if form.get("search_pack"):
        arguments += ["--search-pack", "--study-too"]
    detail = ohduck.detail_level(form.get("search_detail"))  # the OhDuck tab's
    if detail != ohduck.STANDARD_DETAIL:
        arguments.append(f"--search-detail={detail}")
    arguments.append(f"--out={out}")
    return arguments


def level_lines(text):
    """The typed wind levels, one per line or separated by ';', without empty ones."""
    return [part.strip() for part in text.replace(";", "\n").splitlines() if part.strip()]


def effective_source(form):
    """The advanced weather source a run uses; a blank one is worked out from the file."""
    source = form.get("weather_source", "").strip()
    if source:
        return source
    file = form.get("weather_file", "").strip().lower()
    return ("forecast" if not file else "saved" if file.endswith(".json")
            else "custom" if file.endswith(".csv") else "sounding")


def source_settings(form):
    """The advanced settings that the chosen source takes notice of."""
    source = effective_source(form)
    if source in ("forecast", "ensemble", "past"):
        return ("weather_source", "weather_model", "launch_date")
    if source in ("custom", "saved") or source == "sounding" and form.get("weather_file", "").strip():
        return ("weather_source", "weather_file")
    if source == "sounding":
        return ("weather_source", "launch_date", "station")
    return ("weather_source",)


def needs_site(form):
    """Whether the advanced weather of the form is fetched for the launch site: a forecast, or
    a balloon from the station nearest to it."""
    if form.get("weather") != "advanced":
        return False
    source = effective_source(form)
    return source in ("forecast", "ensemble", "past") or (
        source == "sounding" and not form.get("weather_file", "").strip()
        and not form.get("station", "").strip())


def weather_arguments(form):
    """The arguments of the weather dialog that the chosen model and source use."""
    model = form.get("weather", "")
    arguments = []
    keys = WEATHER_SETTINGS.get(model, ())
    if model == "advanced":
        keys = tuple(k for k in keys if k in source_settings(form))
    for key in keys:
        text = str(form.get(key, "")).strip()
        if not text:
            continue
        if key == "wind_levels":
            text = ";".join(level_lines(text))
            try:  # typed levels only: a file name here would be a mistake
                parse_levels(text.split(";"))
            except ValueError as exc:
                raise ValueError(f"Wind levels: {exc}") from None
        elif key in WEATHER_NUMBERS:
            _check_number(text, LABELS[key])
        arguments.append(f"{_flag(key)}={text}")
    if model == "advanced" and form.get("weather_refresh"):
        arguments.append("--weather-refresh")
    return arguments


# --- checking what is typed in the weather window ----------------------------

def split_levels(text):
    """Typed wind levels as rows of four cells: altitude, speed, from, turbulence."""
    rows = []
    for line in level_lines(text):
        parts = [p for p in re.split(r"[,\s]+", line) if p]
        if len(parts) > 4:  # kept together, so that the mistake shows
            parts[3:] = [" ".join(parts[3:])]
        cells = ["" if p == "-" else p for p in parts]
        rows.append(cells + [""] * (4 - len(cells)))
    return rows


def join_levels(rows):
    """Rows of cells as the text of the wind levels, one level a line; blank rows are left out.
    A cell missing from the middle of a row is written '-', so the others keep their places."""
    lines = []
    for row in rows:
        cells = [cell.strip() for cell in row]
        if not any(cells):
            continue
        while not cells[-1]:
            cells.pop()
        cells += [""] * (3 - len(cells))
        lines.append(",".join(cell or "-" for cell in cells))
    return "\n".join(lines)


def level_row_problem(row):
    """What is wrong with one row of wind level cells, or ""."""
    cells = [cell.strip() for cell in row]
    if not any(cells):
        return ""
    for index, name in enumerate(("altitude", "speed", "direction", "turbulence")):
        if not cells[index]:
            continue
        try:
            value = _check_number(cells[index], name)
        except ValueError as exc:
            return str(exc)
        if value < 0 and name in ("speed", "turbulence"):
            return f"{name} must not be negative"
    if not all(cells[:3]):
        return "needs an altitude, a speed and a direction"
    return ""


_RANGES = {"lat": (-90, 90), "lon": (-180, 180), "launch_temp": (-90, 60),
           "launch_pressure": (200, 1100)}


def field_problem(key, form):
    """What is wrong with the way one weather box is filled in, or ""."""
    text = str(form.get(key, "")).strip()
    if key in ("lat", "lon") and not text:
        other = "lon" if key == "lat" else "lat"
        if str(form.get(other, "")).strip():
            return "latitude and longitude go together"
    if not text:
        return ""
    if key == "launch_date":
        try:
            parse_time(text)
        except ValueError:
            return "type the date as 2026-06-14 and the hour as 0 to 23"
    elif key in _RANGES:
        low, high = _RANGES[key]
        try:
            value = _check_number(text, LABELS[key])
        except ValueError:
            return f"'{text}' is not a number"
        if not low <= value <= high:
            return f"must be between {low} and {high}"
    return ""


def date_warning(form, now=None):
    """Why the chosen source cannot give weather for the chosen time, or ""."""
    source, text = effective_source(form), form.get("launch_date", "").strip()
    if not text:
        return "a past forecast needs a date" if source == "past" else ""
    try:
        when = parse_time(text)
    except ValueError:
        return ""  # field_problem reports this
    now = now or utc_now()
    if source == "forecast" and when < now - dt.timedelta(hours=48):
        return "that time has passed: choose the source 'Past forecast'"
    if source == "ensemble" and when < now - dt.timedelta(hours=48):
        return "ensembles are only offered for launches still to come"
    if source == "past" and when < PAST_START:
        return (f"too far back: past forecasts start on {day_text(PAST_START)}; for older "
                "launches use a balloon sounding")
    if source == "past" and when > now:
        return "that time is still to come: choose the source 'Live forecast'"
    if source == "sounding":
        try:
            sounding_time(when, now)
        except ValueError:
            return "balloons only exist for the past: use a forecast for a launch still to come"
    return ""


def day_text(when):
    """A day as '12 Aug 2024'."""
    return f"{when.day} {when:%b %Y}"


def _past_model(form):
    model = form.get("weather_model", "").strip()
    return "" if model == "auto" else model


def model_note(form):
    """(hint, warning) under the forecast model box: which model a past forecast flies."""
    if effective_source(form) != "past":
        return "", ""
    text = form.get("launch_date", "").strip()
    try:
        when = parse_time(text) if text else None
    except ValueError:
        when = None
    if when is not None and when < PAST_START:
        return "", ""  # nothing will do: the date says so
    cut = PAST_FROM["ukmo"]
    since = f"{day_text(cut)} {cut:%H}:00 UTC"
    early = when is not None and PAST_START <= when < cut
    model = _past_model(form)
    if model == "ukmo" and early:
        return "", (f"the Met Office archive has no weather over height before {since}: choose "
                    "NOAA GFS or Automatic")
    if model == "" and early:
        return (f"NOAA GFS for this date: the Met Office archive has no weather over height "
                f"before {since}"), ""
    if model == "":
        return "the Met Office global model; NOAA GFS if it has nothing for that hour", ""
    return "", ""


def date_limits(form, now=None):
    """(first, last, what): the days the chosen source has weather for, as dates (None where
    open), and what the calendar calls that weather."""
    source = effective_source(form)
    now = now or utc_now()
    if source == "past":
        model = _past_model(form)
        what = "Met Office past forecasts" if model == "ukmo" else "past forecasts"
        return PAST_FROM.get(model, PAST_START).date(), now.date(), what
    if source in ("forecast", "ensemble"):
        what = "live forecasts" if source == "forecast" else "ensembles"
        return (now - dt.timedelta(hours=48)).date(), None, what
    if source == "sounding":
        return None, now.date(), "balloon soundings"
    return None, None, ""


def split_date(text):
    """The date box and the hour box for a launch time; text that is not one stays whole."""
    if not text.strip():
        return "", ""
    try:
        when = parse_time(text)
    except ValueError:
        return text.strip(), ""
    return f"{when:%Y-%m-%d}", f"{when:%H}"


def join_date(date, hour):
    date, hour = date.strip(), hour.strip()
    if not date or not hour:
        return date
    return f"{date} {hour.zfill(2)}:00"


def uk_time(when):
    """(UK clock time, "GMT" or "BST") for a UTC time."""
    def last_sunday(month):  # the clocks change at 01:00 UTC; both months have 31 days
        end = dt.datetime(when.year, month, 31, 1)
        return end - dt.timedelta(days=(end.weekday() + 1) % 7)

    if last_sunday(3) <= when < last_sunday(10):
        return when + dt.timedelta(hours=1), "BST"
    return when, "GMT"


def design_site(conditions, loaded=True):
    """((latitude, longitude), "") of the site a design holds, or (None, why there is none)."""
    site = (conditions.get("latitude"), conditions.get("longitude"))
    if not loaded:
        return None, "no design is loaded"
    if None in site:
        return None, "the design holds no launch site"
    if all(abs(a - b) < 0.01 for a, b in zip(site, OPENROCKET_DEFAULT_SITE)):
        return None, "the design's launch site is OpenRocket's default, in Florida"
    return site, ""


def club_site(latitude, longitude):
    """The name of the listed site at a typed latitude and longitude, or ""."""
    try:
        site = float(latitude), float(longitude)
    except ValueError:
        return ""
    listed = sites_store.at(*site)
    return listed.name if listed else ""


def site_summary(form, conditions, loaded=True):
    """(words, warning): what the line under the launch site says. warning is True when the
    run would have no site, or the boxes are filled in wrongly."""
    latitude, longitude = form.get("lat", "").strip(), form.get("lon", "").strip()
    if latitude or longitude:
        problem = field_problem("lat", form) or field_problem("lon", form)
        if problem:
            return f"Latitude and longitude under Launch: {problem}", True
        return f"{latitude}, {longitude}", False
    if not loaded:
        return "the design's site, once a design is loaded", False
    site, why = design_site(conditions)
    if site is None:
        return (f"{why[0].upper()}{why[1:]}. Choose a site, or type a latitude and longitude "
                "under Launch."), True
    return f"the design's: {site[0]:.4f}, {site[1]:.4f}", False


def weather_summary(form, conditions, in_window=False):
    """A line saying what the next run will fly. in_window: shown in the weather window."""
    model = form.get("weather", "auto")
    saved = len(conditions.get("wind_levels", ()))
    if model == "auto":
        if conditions.get("wind_model") != "multilevel":
            return "auto: basic, one wind at every height"
        if form.get("wind", "").strip():
            return "auto: basic, because a mean speed is typed"
        return f"auto: multilayer, the design's {saved} wind levels"
    if model == "basic":
        return "one wind at every height"
    if model == "multilayer":
        typed = len(level_lines(form.get("wind_levels", "")))
        if typed:
            return f"{typed} typed wind level{'' if typed == 1 else 's'}"
        if saved:
            return f"the design's {saved} wind level{'' if saved == 1 else 's'}"
        return "no wind levels yet: " + ("add a row" if in_window else "press Set up…")
    file = form.get("weather_file", "").strip()
    source = effective_source(form)
    if source == "standard":
        return "standard atmosphere, calm"
    name = SOURCE_NAMES.get(source, source)
    if source in ("custom", "saved") or source == "sounding" and file:
        missing = "choose a file" + ("" if in_window else " in Set up…")
        shown = file if file.lower().startswith(("http://", "https://")) else os.path.basename(file)
        return f"{name}: {shown or missing}"
    date = form.get("launch_date", "").strip()
    if date and not field_problem("launch_date", form):
        date += " UTC"
    words = [name, date or {"past": "needs a date", "sounding": "latest balloon"}.get(source, "now")]
    station = form.get("station", "").strip()
    latitude, longitude = form.get("lat", "").strip(), form.get("lon", "").strip()
    if source == "sounding" and station:
        words.append(f"from {STATIONS[station][0]}" if station in STATIONS else f"station {station}")
    elif latitude and longitude:
        club = club_site(latitude, longitude)
        words.append(f"at {club}" if club else f"at {latitude}, {longitude}")
    else:
        site = design_site(conditions)[0]
        words.append("needs a latitude and longitude" if site is None
                     else f"at {site[0]:.2f}, {site[1]:.2f} (design)")
    return ", ".join(words)


def friendly(message):
    """Replace command line option names in a message with the names on the form."""
    swaps = {"choose another with --config or fill every mount with --motor NAME":
             "choose another motor configuration, or type a motor under 'one motor in every mount'",
             "supply a .eng or .rse file with --motors":
             "add a .eng or .rse file under 'Thrust curve files'",
             "pass it with --motors": "add it under 'Thrust curve files'"}
    swaps.update({_flag(key): f"'{label}'" for key, label in LABELS.items()})
    for old in sorted(swaps, key=len, reverse=True):  # '--wind-from' before '--wind'
        message = message.replace(old, swaps[old])
    return message


def parse_options(arguments):
    """Check arguments with the command line's own rules; raises ValueError instead of exiting."""
    parser = cli.build_parser()

    def fail(message):
        raise ValueError(friendly(message))

    parser.error = fail
    args = parser.parse_args(arguments)
    cli.validate(parser, args)
    return args


def stored_forecast(args, rocket, now=None):
    """(request, weather, age) if the run described by args flies a live forecast or ensemble
    that an earlier download kept, and it was not asked to download again; else None. The
    window asks what to do about it before the run starts."""
    if args.weather_refresh or cli.weather_model(args, rocket) != "advanced":
        return None
    try:
        request = cli.weather_request(args, rocket, now)
    except ValueError:
        return None  # the run says what is wrong
    kept = weatherdata.stored_forecast(request, now=now)
    return None if kept is None else (request, *kept)


def list_configurations(path):
    """(number, name) of every motor configuration in a design; empty if unreadable."""
    try:
        rocket = load_xml(path).find("rocket")
        entries = rocket.findall("motorconfiguration")
    except Exception:  # the proper error is reported when the design is loaded
        return []
    return [(str(i), ork.config_title(rocket, c.get("configid"), c.findtext("name") or "")
             or c.get("configid") or "") for i, c in enumerate(entries, start=1)]


def python_executable():
    """python.exe even when the window itself was started with pythonw.exe."""
    path = sys.executable
    if os.path.basename(path).lower() == "pythonw.exe":
        console = os.path.join(os.path.dirname(path), "python.exe")
        if os.path.exists(console):
            return console
    return path


def run_progress(line):
    """(done, total) from a line saying how far the main runs are, else None."""
    found = re.match(r"\s*Simulating:\s*(\d+)/(\d+)", line)
    if not found:
        return None
    done, total = int(found.group(1)), int(found.group(2))
    return (done, total) if 0 <= done <= total and total > 0 else None


def time_left(done, total, elapsed):
    """Roughly how long the main runs still need; empty when it cannot be told."""
    if not 0 < done < total or elapsed <= 0:
        return ""
    seconds = elapsed * (total - done) / done
    if seconds < 90:
        return f"about {max(seconds, 1):.0f} s of runs left"
    return f"about {seconds / 60:.0f} min of runs left"


def _end(process):
    """Stop a run and the worker processes it has started."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=15)
        else:
            os.killpg(process.pid, signal.SIGTERM)
    except (OSError, subprocess.SubprocessError):
        pass
    if process.poll() is None:
        process.terminate()


class Job:
    """One simulation run in its own process, so the window stays responsive."""

    def __init__(self, arguments):
        self.report = None
        self.cancelled = False
        self._lines = queue.Queue()
        self.process = subprocess.Popen(
            [python_executable(), "-u", "-m", "clusterduck", *arguments], cwd=ROOT,
            env=dict(os.environ, PYTHONIOENCODING="utf-8"), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
            errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=os.name != "nt")  # a group of its own, with its workers
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self):
        with self.process.stdout as stream:
            for line in stream:
                self._lines.put(line.rstrip("\n"))

    def poll(self):
        """New output lines, and the exit code once the run is over (else None)."""
        code = self.process.poll()
        finished = code is not None and not self._reader.is_alive()
        lines = []
        while not self._lines.empty():
            lines.append(self._lines.get())
        for line in lines:
            if line.strip().startswith("Report:"):
                self.report = line.split("Report:", 1)[1].strip()
        return lines, code if finished else None

    def cancel(self):
        self.cancelled = True
        if self.process.poll() is None:
            _end(self.process)
