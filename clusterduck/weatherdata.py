"""Reading and downloading weather.

Wind levels for the multilayer model, and profiles for the advanced one: a CSV file, a
University of Wyoming balloon sounding, Open-Meteo forecasts, past forecasts and ensembles,
or the weather.json an earlier run saved. Only fetch() goes online, and only the sources in
ONLINE use it. A download sends the place and time asked for, nothing else.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import html
import http.client
import json
import math
import os
import re
import shutil
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, replace

import numpy as np

from . import safety
from .weather import G0, R_AIR, Advanced, Profile, standard, standard_profile

SOURCES = ("forecast", "ensemble", "past", "sounding", "custom", "saved", "standard")
ONLINE = ("forecast", "ensemble", "past", "sounding")
MODELS = ("auto", "ukv", "ukmo", "gfs", "ecmwf")
SAVED = "weather.json"
SAVED_FORMAT = 1

FORECAST_API = "https://api.open-meteo.com/v1/forecast"
ENSEMBLE_API = "https://ensemble-api.open-meteo.com/v1/ensemble"
PAST_API = "https://historical-forecast-api.open-meteo.com/v1/forecast"
SOUNDING_PAGE = "https://weather.uwyo.edu/wsgi/sounding"

# our name -> (the service's model id, how reports name it)
FORECASTS = {"ukv": ("ukmo_uk_deterministic_2km", "Met Office UKV 2 km"),
             "ukmo": ("ukmo_global_deterministic_10km", "Met Office global 10 km"),
             "gfs": ("gfs_global", "NOAA GFS")}
ENSEMBLES = {"ecmwf": ("ecmwf_ifs025_ensemble", "ECMWF ensemble"),
             "gfs": ("ncep_gefs05", "NOAA GFS ensemble")}
# The first hour each model's past forecasts hold weather over height, checked against the
# service in December 2026; from there to today there were no gaps at UK sites. The Met Office
# global model's archive goes back to March 2022, but before this it holds only ground values.
PAST_FROM = {"ukmo": dt.datetime(2024, 8, 12, 6), "gfs": dt.datetime(2021, 3, 23)}
PAST_START = min(PAST_FROM.values())  # the oldest past forecast there is
FORECAST_REACH = 16 * 24  # hours ahead the furthest-reaching forecast (GFS) covers

PRESSURE_LEVELS = (1000, 975, 950, 925, 900, 850, 800, 750, 700, 650, 600, 550, 500, 450, 400,
                   375, 350, 325, 300, 275, 250, 225, 200, 175, 150, 125, 100, 70, 50, 40, 30,
                   20, 10)  # hPa
ENSEMBLE_LEVELS = (1000, 925, 850, 700, 600, 500, 400, 300, 250, 200, 150, 100, 50)
UKV_HEIGHTS = (20, 30, 50, 75, 100, 150, 200, 250, 300, 400, 500, 600, 700, 800, 1000, 1250,
               1500, 1750, 2000, 2250, 2500, 2750, 3000, 3250, 3500, 3750, 4000, 4500, 5000,
               5500, 6000)  # m above sea level
SURFACE = ("temperature_2m", "surface_pressure", "wind_speed_10m", "wind_direction_10m")

# UK radiosonde stations: number -> (name, latitude, longitude)
STATIONS = {"03005": ("Lerwick", 60.14, -1.18), "03238": ("Albemarle", 55.02, -1.88),
            "03354": ("Watnall, Nottingham", 53.01, -1.25), "03808": ("Camborne", 50.22, -5.33),
            "03882": ("Herstmonceux", 50.89, 0.32), "03918": ("Castor Bay", 54.50, -6.34)}

OPENROCKET_DEFAULT_SITE = (28.61, -80.60)  # what a design holds when no site was ever set

# UK club launch sites: short name -> (name, latitude, longitude). Checked December 2026:
# ears, mrc and sara are the clubs' own map points for the field (sara's pin is on the moor at
# about 250 m, as the club states); mach is its pad, on the old Machrihanish airfield; the rest
# are a village or postcode near the field.
SITES = {"ears": ("EARS, Elsworth, Cambridgeshire", 52.2534, -0.0861),
         "mrc": ("Midland Rocketry, Twycross", 52.6639, -1.5274),
         "sara": ("SARA, Fairlie Moor, Ayrshire", 55.7269, -4.8107),
         "fog": ("Fins Over Gwent, Redwick", 51.5547, -2.8330),
         "bishopscourt": ("Ulster Rocketry, Bishopscourt", 54.304, -5.582),
         "gortin": ("Ulster Rocketry, Gortin", 54.718, -7.233),
         "nwr": ("North West Rocketry, Out Rawcliffe", 53.8711, -2.8768),
         "larf": ("LARF, Heckington, Lincolnshire", 52.98, -0.29),
         "mach": ("Machrihanish, Kintyre", 55.436028, -5.690639)}

# Exact launch pad positions, where known: short name -> (latitude, longitude). A pad listed
# here may have an aerial image in clusterduck/sites/ for the landing map.
# sara: 55°43'35.8"N 4°48'41.7"W and mach: 55°26'09.7"N 5°41'26.3"W, given by the user in
# December 2026.
PADS = {"sara": (55.726611, -4.811583), "mach": (55.436028, -5.690639)}


class WeatherError(ValueError):
    pass


# --- wind levels ------------------------------------------------------------

def parse_levels(items):
    """Multilayer wind levels as (altitude, speed, from, deviation) tuples.

    items is a list of texts, each holding one or more levels separated by ';' or new lines,
    or a single path to a CSV file. A level is 'altitude,speed,from[,deviation]' in m, m/s,
    compass degrees and m/s; spaces may stand for the commas.
    """
    if len(items) == 1 and os.path.isfile(items[0]):
        with open(items[0], encoding="utf-8-sig") as handle:
            lines = [line.strip() for line in handle]
        lines = [line for line in lines if line and not line.startswith("#")]
        if lines and not _is_number(re.split(r"[,;\s]+", lines[0])[0]):
            lines = lines[1:]  # column headings
        items = lines
    levels = []
    for text in re.split(r"[;\n]", "\n".join(items)):
        parts = [p for p in re.split(r"[,\s]+", text.strip()) if p]
        if not parts:
            continue
        if len(parts) not in (3, 4) or not all(_is_number(p) for p in parts):
            raise WeatherError(f"wind level '{text.strip()}' should be altitude, speed, "
                               "direction and, if wanted, turbulence")
        values = [float(p) for p in parts] + [0.0] * (4 - len(parts))
        if values[1] < 0 or values[3] < 0:
            raise WeatherError(f"wind level '{text.strip()}': speed and turbulence must not be "
                               "negative")
        levels.append(tuple(values))
    if not levels:
        raise WeatherError("no wind levels were given")
    return tuple(levels)


def _is_number(text):
    try:
        return math.isfinite(float(text))
    except ValueError:
        return False


# --- building profiles ------------------------------------------------------

def _wind(speed, source):
    """East and north velocity of air blowing from a compass bearing."""
    if speed is None or source is None:
        return None, None
    angle = math.radians(source)
    return -speed * math.sin(angle), -speed * math.cos(angle)


def assemble(points, label=""):
    """A Profile from points (altitude, temperature K, pressure Pa, east, north), any of the
    last four None where unknown. Temperature and wind are interpolated over the gaps; a
    missing pressure is the one below it less the weight of the air in between."""
    unique = {}
    for point in points:
        unique.setdefault(round(float(point[0]), 1), point)
    z = np.array(sorted(unique))
    rows = [unique[key] for key in z]
    columns = []
    for index, name in ((1, "temperature"), (3, "wind"), (4, "wind")):
        known = [(key, row[index]) for key, row in zip(z, rows) if row[index] is not None]
        if not known:
            raise WeatherError(f"the weather data holds no {name}")
        columns.append(np.interp(z, *zip(*known)))
    temperature, east, north = columns
    pressure = np.zeros_like(z)
    for i, row in enumerate(rows):
        if row[2] is not None:
            pressure[i] = row[2]
        elif i == 0:
            pressure[i] = float(standard(z[i])[1])
        else:
            mean = (temperature[i] + temperature[i - 1]) / 2
            pressure[i] = pressure[i - 1] * math.exp(-G0 * (z[i] - z[i - 1]) / (R_AIR * mean))
    return Profile(z, temperature, pressure, east, north, label)


# --- CSV profiles -----------------------------------------------------------

CSV_COLUMNS = ("altitude_m", "temperature_c", "pressure_hpa", "wind_speed_ms", "wind_from_deg")


def read_custom(path):
    """A profile from a CSV file with an altitude_m column (above sea level) and any of
    temperature_c, pressure_hpa, wind_speed_ms with wind_from_deg. Temperature and pressure
    not given are the standard atmosphere's; wind not given is calm."""
    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = [row for row in csv.reader(handle)
                if any(cell.strip() for cell in row) and not row[0].lstrip().startswith("#")]
    if len(rows) < 2:
        raise WeatherError(f"{path}: needs a line of column names and at least one line of values")
    names = [cell.strip().lower() for cell in rows[0]]
    unknown = [n for n in names if n not in CSV_COLUMNS]
    if unknown or "altitude_m" not in names:
        raise WeatherError(f"{path}: the columns are {', '.join(CSV_COLUMNS)}; altitude_m is "
                           f"required" + (f" and '{unknown[0]}' is not one of them" if unknown else ""))
    if ("wind_speed_ms" in names) != ("wind_from_deg" in names):
        raise WeatherError(f"{path}: wind_speed_ms and wind_from_deg go together")
    table = []
    for number, row in enumerate(rows[1:], start=2):
        values = {}
        for name, cell in zip(names, row):
            if cell.strip():
                if not _is_number(cell) or not math.isfinite(float(cell)):
                    raise WeatherError(f"{path}: line {number}: '{cell.strip()}' is not a number")
                values[name] = float(cell)
                if name == "wind_speed_ms" and values[name] < 0:
                    raise WeatherError(f"{path}: line {number}: a wind speed cannot be negative; "
                                       "wind_from_deg gives the direction")
        if "altitude_m" not in values:
            raise WeatherError(f"{path}: line {number} has no altitude")
        table.append(values)
    table.sort(key=lambda v: v["altitude_m"])
    z = np.array([v["altitude_m"] for v in table])
    if np.any(np.diff(z) <= 0):
        raise WeatherError(f"{path}: two lines give the same altitude")

    def column(values, fallback):
        known = [(h, v) for h, v in zip(z, values) if v is not None]
        return np.interp(z, *zip(*known)) if known else np.asarray(fallback, float)

    std_temp, std_pressure = standard(z)
    temperature = column([v["temperature_c"] + 273.15 if "temperature_c" in v else None
                          for v in table], std_temp)
    pressure = column([v["pressure_hpa"] * 100 if "pressure_hpa" in v else None for v in table],
                      std_pressure)
    winds = [_wind(v.get("wind_speed_ms"), v.get("wind_from_deg")) for v in table]
    calm = np.zeros_like(z)
    return Profile(z, temperature, pressure, column([w[0] for w in winds], calm),
                   column([w[1] for w in winds], calm), os.path.basename(path))


# --- balloon soundings ------------------------------------------------------

def nearest_station(latitude, longitude):
    """The number of the UK sounding station closest to a place."""
    def distance(number):
        _, lat, lon = STATIONS[number]
        return math.hypot(lat - latitude, (lon - longitude) * math.cos(math.radians(latitude)))
    return min(STATIONS, key=distance)


def sounding_url(station, when):
    return (f"{SOUNDING_PAGE}?datetime={when:%Y-%m-%d}%20{when:%H}:00:00"
            f"&id={urllib.parse.quote(station)}&type=TEXT:LIST")


def parse_sounding(text):
    """(profile, heading) from a University of Wyoming "text: list" page or its saved text."""
    plain = html.unescape(re.sub(r"<[^<>]*>", "", text))
    lines = plain.splitlines()
    start = next((i for i, line in enumerate(lines) if line.split()[:2] == ["PRES", "HGHT"]), None)
    if start is None:
        raise WeatherError("no sounding table was found: the station may have no balloon for "
                           "that time")
    names = lines[start].split()
    units = lines[start + 1].split() if start + 1 < len(lines) else []
    speed_column = next((n for n in ("SPED", "SKNT") if n in names), None)
    if speed_column is None or "TEMP" not in names or "DRCT" not in names:
        raise WeatherError("the sounding table has no temperature or wind columns")
    knots = speed_column == "SKNT" or units[names.index(speed_column):][:1] == ["knot"]
    points = []
    for line in lines[start + 2:]:
        if not line.strip() or set(line.strip()) == {"-"}:
            if points:
                break
            continue
        cells = {name: line[7 * i:7 * i + 7].strip() for i, name in enumerate(names)}
        if not (_is_number(cells["PRES"]) and _is_number(cells["HGHT"])):
            if points:
                break
            continue
        value = {n: float(c) for n, c in cells.items() if _is_number(c)}
        speed = value.get(speed_column)
        if speed is not None and knots:
            speed *= 0.514444
        east, north = _wind(speed, value.get("DRCT"))
        temperature = value["TEMP"] + 273.15 if "TEMP" in value else None
        points.append((value["HGHT"], temperature, value["PRES"] * 100, east, north))
    if len(points) < 2:
        raise WeatherError("the sounding table holds no usable lines")
    found = re.search(r"(?:Observations for )?Station (\d+) at (\d+) UTC (\d+ \w+ \d{4})", plain)
    older = re.search(r"(\d{5})[^\n]*Observations at (\d+)Z (\d+ \w+ \d{4})", plain)
    match = found or older
    heading = "balloon sounding"
    if match:
        number, hour, day = match.groups()
        name = STATIONS.get(number, (number,))[0]
        heading = f"balloon sounding from {name} at {int(hour):02d} UTC {day}"
    return assemble(points, heading), heading


# --- Open-Meteo -------------------------------------------------------------

def open_meteo_url(api, model, latitude, longitude, when, variables, by_date=False):
    query = {"latitude": f"{latitude:.4f}", "longitude": f"{longitude:.4f}", "models": model,
             "hourly": ",".join(variables), "wind_speed_unit": "ms"}
    if by_date:
        query["start_date"] = query["end_date"] = f"{when:%Y-%m-%d}"
    else:
        query["start_hour"] = query["end_hour"] = f"{when:%Y-%m-%dT%H}:00"
    return api + "?" + urllib.parse.urlencode(query, safe=",:")


def level_variables(levels):
    return [f"{kind}_{level}hPa" for level in levels
            for kind in ("temperature", "wind_speed", "wind_direction", "geopotential_height")]


def height_variables(heights):
    return [f"{kind}_{height}m" for height in heights
            for kind in ("temperature", "wind_speed", "wind_direction")]


def parse_open_meteo(data, when, levels=(), heights=(), above_ground=()):
    """(profiles, ground elevation) for one hour of an Open-Meteo answer. The first profile is
    the forecast or an ensemble's control; ensemble members follow. heights are metres above
    sea level (the Met Office UKV), above_ground are metres above the ground."""
    try:
        hourly = data["hourly"]
        index = hourly["time"].index(f"{when:%Y-%m-%dT%H}:00")
        elevation = float(data.get("elevation") or 0.0)
    except (KeyError, TypeError, ValueError):
        raise WeatherError(f"the weather service sent nothing for {when:%Y-%m-%d %H}:00 UTC") from None
    members = sorted({m.group(1) for key in hourly
                      for m in [re.search(r"(_member\d+)$", key)] if m},
                     key=lambda s: int(s[7:]))
    profiles = []
    for suffix in [""] + members:
        def value(name):
            series = hourly.get(name + suffix)
            return None if series is None or index >= len(series) else series[index]

        def celsius(name):
            v = value(name)
            return None if v is None else v + 273.15

        def wind(level):
            return _wind(value(f"wind_speed_{level}"), value(f"wind_direction_{level}"))

        points, aloft = [], 0
        ground_temp, ground_pressure = celsius("temperature_2m"), value("surface_pressure")
        if ground_temp is not None and ground_pressure is not None:
            pressure = ground_pressure * 100 * math.exp(-G0 * 10 / (R_AIR * ground_temp))
            points.append((elevation + 10, ground_temp, pressure, *wind("10m")))
        for height in above_ground:
            if wind(f"{height}m")[0] is not None:
                points.append((elevation + height, None, None, *wind(f"{height}m")))
        for height in heights:
            if height > elevation + 15 and wind(f"{height}m")[0] is not None:
                points.append((height, celsius(f"temperature_{height}m"), None,
                               *wind(f"{height}m")))
                aloft += 1
        for level in levels:
            z = value(f"geopotential_height_{level}hPa")
            temperature = celsius(f"temperature_{level}hPa")
            if (z is not None and z > elevation + 15 and temperature is not None
                    and wind(f"{level}hPa")[0] is not None):
                points.append((z, temperature, level * 100.0, *wind(f"{level}hPa")))
                aloft += 1
        if aloft >= 3:
            label = f"member {int(suffix[7:])}" if suffix else ("control" if members else "forecast")
            profiles.append(assemble(points, label))
        elif not suffix:
            raise WeatherError("the model has no upper-air data for that place and time")
    return profiles, elevation


def _fetch_with_curl(url, host):
    """Fetch through the system's curl. On Windows it checks certificates the way a browser
    does, so it can reach servers that leave out part of their certificate chain (the
    University of Wyoming's does), which Python on its own refuses."""
    curl = shutil.which("curl")
    if curl is None:
        raise WeatherError(f"the certificate of {host} could not be checked; open the page in "
                           "your browser, save it, and give the file instead")
    try:
        done = subprocess.run([curl, "--silent", "--show-error", "--fail", "--location",
                               "--proto", "=http,https", "--max-time", "60", "--url", url],
                              capture_output=True, timeout=90,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WeatherError(f"could not reach {host}: {exc}") from None
    if done.returncode:
        reason = done.stderr.decode("utf-8", errors="replace").strip() or f"curl {done.returncode}"
        raise WeatherError(f"could not reach {host}: {reason}")
    return done.stdout.decode("utf-8", errors="replace")


def fetch(url):
    """The text at a web address. A download cut off part-way, as on a weak signal at a field,
    is tried again twice before giving up."""
    host = urllib.parse.urlsplit(url).netloc
    if not _is_web(url):
        raise WeatherError(f"'{url}' is not a web address")
    for attempt in (1, 2, 3):
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                return response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raise WeatherError(f"{host} refused the request: {refusal(exc)}") from None
        except (http.client.HTTPException, urllib.error.URLError, OSError, ValueError) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, ssl.SSLCertVerificationError):
                return _fetch_with_curl(url, host)
            if not isinstance(exc, http.client.IncompleteRead) and not isinstance(
                    reason, (ConnectionResetError, ConnectionAbortedError)):
                if isinstance(exc, http.client.HTTPException):
                    raise WeatherError(f"{host} sent a reply that could not be read: "
                                       f"{type(exc).__name__}") from None
                raise WeatherError(f"could not reach {host}: {reason}") from None
            if attempt == 3:
                raise WeatherError(f"the download from {host} was cut off part-way three times: "
                                   "the connection may be weak, so try again where the signal "
                                   "is better") from None
            time.sleep(2 * attempt)


def refusal(exc):
    """In plain words, why a service refused a request: its own explanation where it sent one."""
    if exc.code == 429:
        return "too many requests; wait a few minutes and try again"
    try:
        body = exc.read().decode("utf-8", errors="replace")
    except (OSError, ValueError, AttributeError):
        body = ""
    try:
        reason = str(json.loads(body)["reason"])
    except (ValueError, KeyError, TypeError):
        # a page of text or HTML: its first line that says something
        lines = [line.strip() for line in html.unescape(re.sub(r"<[^<>]*>", "\n", body)).splitlines()]
        said = [line for line in lines if len(line) > 3 and line != exc.reason
                and not line.lower().startswith(("<!doctype", "html", "error", str(exc.code)))]
        reason = said[0][:160] if said else ""
    if "out of allowed range" in reason:
        return "that time is beyond what the service offers (forecasts reach about 16 days ahead)"
    if not reason or reason == exc.reason:
        reason = f"{exc.reason or 'error'} (code {exc.code})"
        if exc.code >= 500:
            reason += "; the service may be busy, so try again later"
    elif exc.reason and exc.reason not in reason:
        reason = f"{reason} ({exc.reason})"
    return reason


def _answer(url, get):
    try:
        return json.loads(get(url))
    except json.JSONDecodeError:
        raise WeatherError("the weather service did not send readable data") from None


# --- requests ---------------------------------------------------------------

@dataclass(frozen=True)
class Request:
    """What weather is wanted. Two equal requests may share one download."""

    source: str
    model: str = "auto"
    time: str = ""                 # "YYYY-MM-DD HH:00", UTC
    latitude: float | None = None
    longitude: float | None = None
    station: str = ""
    file: str = ""                 # a path or, for a sounding, a web address


def utc_now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def parse_time(text):
    """A UTC time, rounded to the hour, from 'YYYY-MM-DD HH:MM', 'YYYY-MM-DD HH' or a date
    alone (noon)."""
    cleaned = text.strip().upper().rstrip("Z").replace("T", " ").strip()
    for pattern in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H", "%Y-%m-%d"):
        try:
            when = dt.datetime.strptime(cleaned, pattern)
        except ValueError:
            continue
        if pattern == "%Y-%m-%d":
            when = when.replace(hour=12)
        return (when + dt.timedelta(minutes=30)).replace(minute=0)
    raise WeatherError(f"'{text}' is not a date and time like 2026-06-14 13:00")


def sounding_time(when, now):
    """The 00 or 12 UTC balloon closest to `when` that can have been published by `now`."""
    base = when.replace(hour=0, minute=0, second=0, microsecond=0)
    choices = [base + dt.timedelta(hours=h) for h in (-12, 0, 12, 24)]
    published = [c for c in choices if c <= now - dt.timedelta(hours=2)]
    if not published or when > now + dt.timedelta(hours=12):
        raise WeatherError("balloon soundings only exist for the past: use a forecast for "
                           "a launch still to come")
    return min(published, key=lambda c: (abs(c - when), c > when))


def forecast_choices(model, when, now):
    """The forecast models to try for a time, best first."""
    if model == "ecmwf":
        raise WeatherError("ECMWF is offered as an ensemble; choose ukv, ukmo or gfs")
    lead = (when - now).total_seconds() / 3600
    if lead < -48:
        raise WeatherError("that time has passed: use the 'past' weather source")
    if lead > FORECAST_REACH:
        raise WeatherError(f"forecasts reach about {FORECAST_REACH // 24} days ahead; "
                           f"{when:%Y-%m-%d} is {lead / 24:.0f} days away")
    if model != "auto":
        return (model,)
    if lead <= 48:
        return ("ukv", "ukmo")
    if lead <= 7 * 24:
        return ("ukmo", "gfs")
    return ("gfs",)


def past_choices(model, when, now):
    """The models to try for a past forecast, best first: the Met Office global model where
    its archive has weather over height, NOAA GFS before that or if it has nothing."""
    if model not in ("auto", "ukmo", "gfs"):
        raise WeatherError("past weather comes from the ukmo or gfs model")
    if when > now:
        raise WeatherError("that time is still to come: use a forecast")
    if when < PAST_START:
        raise WeatherError(f"past forecasts run from {PAST_START:%Y-%m-%d} to today; for "
                           "older launches use a balloon sounding")
    if model == "auto":
        return tuple(m for m in ("ukmo", "gfs") if when >= PAST_FROM[m])
    if when < PAST_FROM[model]:
        raise WeatherError(f"{FORECASTS[model][1]} past forecasts hold weather over height only "
                           f"from {PAST_FROM[model]:%Y-%m-%d %H}:00 UTC; choose gfs, or leave the "
                           "model automatic, for earlier launches")
    return (model,)


def _is_web(address):
    return address.lower().startswith(("http://", "https://"))


def downloads(request):
    """Whether answering a request means going online."""
    if request.source == "sounding":
        return not request.file or _is_web(request.file)
    return request.source in ONLINE


def _site(request):
    if request.latitude is None or request.longitude is None:
        raise WeatherError("this weather needs the latitude and longitude of the launch site")
    return request.latitude, request.longitude


def _when(request):
    return parse_time(request.time)


def _forecast(model, latitude, longitude, when, get, warnings):
    """One deterministic forecast: (profile, elevation, name)."""
    ident, name = FORECASTS[model]
    if model == "ukv":
        url = open_meteo_url(FORECAST_API, ident, latitude, longitude, when,
                             list(SURFACE) + height_variables(UKV_HEIGHTS))
        profiles, elevation = parse_open_meteo(_answer(url, get), when, heights=UKV_HEIGHTS)
        profile = profiles[0]
        try:  # the UKV heights stop at 6 km: the Met Office global model continues upwards
            above = _forecast("ukmo", latitude, longitude, when, get, warnings)[0]
        except WeatherError as exc:
            warnings.append(f"no weather above {profile.altitude[-1]:.0f} m: {exc}")
        else:
            higher = above.altitude > profile.altitude[-1] + 100
            if higher.any():
                profile = Profile(*(np.concatenate([getattr(profile, n), getattr(above, n)[higher]])
                                    for n in ("altitude", "temperature", "pressure", "east",
                                              "north")), profile.label)
                name += " (global model above 6 km)"
        return profile, elevation, name
    url = open_meteo_url(FORECAST_API, ident, latitude, longitude, when,
                         list(SURFACE) + level_variables(PRESSURE_LEVELS))
    profiles, elevation = parse_open_meteo(_answer(url, get), when, levels=PRESSURE_LEVELS)
    return profiles[0], elevation, name


def download(request, warnings, get=fetch, now=None):
    """(weather, ground elevation or None) for a request. get(url) returns a page's text."""
    now = now or utc_now()
    source = request.source
    if source == "standard":
        return Advanced((standard_profile(),), "standard atmosphere, calm"), None
    if source == "custom":
        if not request.file:
            raise WeatherError("custom weather needs a CSV file")
        profile = read_custom(request.file)
        return Advanced((profile,), f"profile from {os.path.basename(request.file)}"), None
    stamp = f"{now:%Y-%m-%d %H:%M} UTC"
    if source == "sounding":
        if not downloads(request):
            with open(request.file, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        elif request.file:
            text = get(request.file)
        else:
            station = request.station or nearest_station(*_site(request))
            try:
                text = get(sounding_url(station, _when(request)))
            except WeatherError as exc:
                raise WeatherError(f"{exc}. Try another station, the other balloon time (00 or "
                                   "12 UTC), or a past forecast instead") from None
        profile, heading = parse_sounding(text)
        return Advanced((profile,), heading, stamp if downloads(request) else ""), None

    latitude, longitude = _site(request)
    when = _when(request)
    place = f"{latitude:.2f}, {longitude:.2f}"
    if source == "forecast":
        problems = []
        for model in forecast_choices(request.model, when, now):
            try:
                profile, elevation, name = _forecast(model, latitude, longitude, when, get, warnings)
            except WeatherError as exc:
                problems.append(f"{FORECASTS[model][1]}: {exc}")
                continue
            warnings.extend(f"not used: {p}" for p in problems)
            described = f"{name} forecast for {when:%Y-%m-%d %H}:00 UTC at {place}"
            return Advanced((profile,), described, stamp), elevation
        raise WeatherError("no forecast could be had. " + "; ".join(problems))
    if source == "past":
        problems = []
        for model in past_choices(request.model, when, now):
            ident, name = FORECASTS[model]
            url = open_meteo_url(PAST_API, ident, latitude, longitude, when,
                                 list(SURFACE) + level_variables(PRESSURE_LEVELS), by_date=True)
            try:
                profiles, elevation = parse_open_meteo(_answer(url, get), when,
                                                       levels=PRESSURE_LEVELS)
            except WeatherError as exc:
                problems.append(f"{name}: {exc}")
                continue
            warnings.extend(f"not used: {p}" for p in problems)
            described = f"{name} past forecast for {when:%Y-%m-%d %H}:00 UTC at {place}"
            return Advanced((profiles[0],), described, stamp), elevation
        raise WeatherError("no past forecast could be had. " + "; ".join(problems))
    if source == "ensemble":
        model = "ecmwf" if request.model == "auto" else request.model
        if model not in ENSEMBLES:
            raise WeatherError("ensembles come from the ecmwf or gfs model")
        if when < now - dt.timedelta(hours=48):
            raise WeatherError("ensembles are only offered for launches still to come")
        ident, name = ENSEMBLES[model]
        variables = (list(SURFACE) + ["wind_speed_100m", "wind_direction_100m"]
                     + level_variables(ENSEMBLE_LEVELS))
        url = open_meteo_url(ENSEMBLE_API, ident, latitude, longitude, when, variables)
        profiles, elevation = parse_open_meteo(_answer(url, get), when, levels=ENSEMBLE_LEVELS,
                                               above_ground=(100,))
        if len(profiles) < 2:
            raise WeatherError("the ensemble sent no members for that place and time")
        described = f"{name} for {when:%Y-%m-%d %H}:00 UTC at {place}"
        return Advanced(tuple(profiles), described, stamp), elevation
    raise WeatherError(f"unknown weather source '{source}'")


# --- saved weather ----------------------------------------------------------

def save(path, weather, request, elevation):
    """Write weather.json, whole or not at all: a window closed half way leaves the old file."""
    members = [{"label": p.label,
                **{n: [round(float(v), 4) for v in getattr(p, n)]
                   for n in ("altitude", "temperature", "pressure", "east", "north")}}
               for p in weather.profiles]
    data = {"clusterduck_weather": SAVED_FORMAT, "source": weather.source,
            "fetched": weather.fetched, "data_top": weather.data_top, "elevation": elevation,
            "request": asdict(request), "members": members}
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    partial = f"{path}.{os.getpid()}.part"
    try:
        with open(partial, "w", encoding="utf-8") as handle:
            json.dump(data, handle, separators=(",", ":"))
        os.replace(partial, path)
    finally:
        if os.path.exists(partial):
            os.remove(partial)


def load(path):
    """(weather, ground elevation or None, request) from a saved weather.json."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        if data["clusterduck_weather"] != SAVED_FORMAT:
            raise ValueError("it was saved by another version of ClusterDuck")
        profiles = tuple(Profile(m["altitude"], m["temperature"], m["pressure"], m["east"],
                                 m["north"], m.get("label", "")) for m in data["members"])
        for key in ("elevation", "data_top"):
            value = data.get(key)
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                      or not math.isfinite(value)):
                raise ValueError(f"its {key} is not a number")
        weather = Advanced(profiles, data["source"], data.get("fetched", ""), data.get("data_top"))
        return weather, data.get("elevation"), Request(**data["request"])
    except KeyError as exc:
        raise WeatherError(f"{path} is damaged or is not ClusterDuck saved weather: it has no "
                           f"'{exc.args[0]}'") from None
    except json.JSONDecodeError:
        raise WeatherError(f"{path} is damaged or is not ClusterDuck saved weather") from None
    except (OSError, ValueError, TypeError) as exc:
        raise WeatherError(f"{path} could not be read as saved weather: {exc}") from None


# --- the weather store ------------------------------------------------------
#
# Every download is also kept in the settings folder, one file for each request, so a run in a
# new results folder flies the weather already downloaded instead of downloading it again. A
# past forecast or a balloon sounding never changes, so a kept one is used without asking. A
# live forecast does change, so the window tells the user how old the kept one is and asks.

LIVE = ("forecast", "ensemble")      # the sources that go out of date
KEEP_LIVE = dt.timedelta(days=7)     # a live forecast is deleted this long after its launch time


def store_folder():
    return os.path.join(safety.config_folder(), "weather")


def _normal(request):
    """The request as the store compares it: the site to about 10 m."""
    if request.latitude is None or request.longitude is None:
        return request
    return replace(request, latitude=round(request.latitude, 4),
                   longitude=round(request.longitude, 4))


def _store_name(request):
    """sounding_2026121200_<digest>.json: the hour is in the name so old files can be found."""
    text = json.dumps(asdict(_normal(request)), sort_keys=True)
    digest = hashlib.sha256(f"{SAVED_FORMAT} {text}".encode()).hexdigest()[:16]
    return f"{request.source}_{re.sub(r'[^0-9]', '', request.time)[:10]}_{digest}.json"


def parse_fetched(text):
    """When a download was made, from its 'YYYY-MM-DD HH:MM UTC' stamp, or None."""
    try:
        return dt.datetime.strptime(text.strip().removesuffix(" UTC"), "%Y-%m-%d %H:%M")
    except (AttributeError, ValueError):
        return None


def age_text(age):
    """A time span as 'under a minute', '12 minutes', '5 h 12 min' or '2 days 3 h'."""
    minutes = max(0, int(age.total_seconds() // 60))
    if minutes < 1:
        return "under a minute"
    if minutes < 60:
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {minutes} min"
    days, hours = divmod(hours, 24)
    return f"{days} days {hours} h"


def _stored(request, store=None):
    """(weather, elevation) kept in the store for a request, or None. A file that cannot be read
    counts as none: it is written over by the next download."""
    path = os.path.join(store or store_folder(), _store_name(request))
    if not os.path.isfile(path):
        return None
    try:
        weather, elevation, kept = load(path)
    except WeatherError:
        return None
    return (weather, elevation) if _normal(kept) == _normal(request) else None


def stored_forecast(request, store=None, now=None):
    """(weather, age) of the live forecast or ensemble kept for a request, or None. Only these
    are asked about: the others do not go out of date."""
    if request.source not in LIVE:
        return None
    found = _stored(request, store)
    when = parse_fetched(found[0].fetched) if found else None
    if when is None:
        return None
    return found[0], max(dt.timedelta(0), (now or utc_now()) - when)


def keep(request, weather, elevation, store=None, now=None):
    """Put a download in the store and clear out the old. A store that cannot be written to is
    no reason to fail a run."""
    folder = store or store_folder()
    try:
        save(os.path.join(folder, _store_name(request)), weather, request, elevation)
        tidy(folder, now)
    except OSError:
        pass


def tidy(folder, now=None):
    """Delete live forecasts whose launch time passed a week ago, and the leftovers of a write
    that was cut short. Past forecasts and soundings are kept."""
    now = now or utc_now()
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        try:
            if name.endswith(".part"):
                if time.time() - os.path.getmtime(path) > 3600:
                    os.remove(path)
                continue
            source, _, rest = name.partition("_")
            if source in LIVE and name.endswith(".json"):
                launch = dt.datetime.strptime(rest.partition("_")[0], "%Y%m%d%H")
                if launch < now - KEEP_LIVE:
                    os.remove(path)
        except (OSError, ValueError):
            continue


def _reuse(request, path, store):
    """The newer of the weather kept for a request in the results folder and in the store:
    (weather, elevation, where) with where 'folder' or 'store', or None."""
    found = []
    if os.path.isfile(path):
        try:
            weather, elevation, earlier = load(path)
        except WeatherError:
            pass
        else:
            if _normal(earlier) == _normal(request):
                found.append((weather, elevation, "folder"))
    kept = _stored(request, store)
    if kept:
        found.append((*kept, "store"))
    # the folder comes first, so that the same download kept in both is read from there
    return max(found, key=lambda f: parse_fetched(f[0].fetched) or dt.datetime.min,
               default=None)


def obtain(request, folder, warnings, refresh=False, say=print, get=fetch, now=None, store=None):
    """The weather a run flies, kept in folder/weather.json and in the store.

    A download already kept for the same request, in the folder or in the store (the newer of
    the two), is used again unless refresh. Returns (weather, ground elevation or None).
    """
    path = os.path.join(folder, SAVED)
    if request.source == "saved":
        if not request.file:
            raise WeatherError("saved weather needs the weather.json to read")
        weather, elevation, request = load(request.file)
        save(path, weather, request, elevation)
        return weather, elevation
    reused = None
    if downloads(request):
        if not refresh:
            reused = _reuse(request, path, store)
        if reused is None:
            say("Downloading weather...")
    if reused is None:
        weather, elevation = download(request, warnings, get, now)
        if downloads(request):
            keep(request, weather, elevation, store, now)
        save(path, weather, request, elevation)
        return weather, elevation
    weather, elevation, where = reused
    when = parse_fetched(weather.fetched)
    ago = f", {age_text((now or utc_now()) - when)} ago" if when else ""
    hint = "; --weather-refresh downloads a fresh forecast" if request.source in LIVE else ""
    say(f"Using the weather already saved in {path} (downloaded {weather.fetched}{ago}{hint})"
        if where == "folder" else
        f"Using the weather kept from an earlier run (downloaded {weather.fetched}{ago}{hint})")
    if where == "store":
        save(path, weather, request, elevation)
    elif _stored(request, store) is None:
        keep(request, weather, elevation, store, now)  # an older results folder feeds the store
    return weather, elevation
