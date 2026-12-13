"""The air and wind a flight goes through.

Three weather models:

* basic: the standard atmosphere and one wind speed and direction at every height. This is
  what a Settings object without a `weather` flies.
* multilayer: OpenRocket's multi-level wind. Wind levels with their own pink-noise turbulence,
  and the standard atmosphere or OpenRocket's "extended ISA" through a launch temperature and
  pressure.
* advanced: profiles of temperature, pressure and wind over altitude, as RocketPy uses them,
  from a file, a balloon sounding or a forecast (weatherdata.py reads those). Several profiles
  make an ensemble.

Wind directions are the compass bearing the wind blows *from*, as OpenRocket and weather
reports give them. World axes as in flight.py: x east, y north, z up. Heights passed to a field
are above the launch site; profiles and extended ISA work in metres above sea level.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cached_property
from types import SimpleNamespace

import numpy as np

MODELS = ("basic", "multilayer", "advanced")

G0 = 9.80665
R_AIR = 287.053
EARTH_RADIUS = 6356766.0  # m, turns height into the standard atmosphere's geopotential height
TOP = 84852.0  # m, where the standard atmosphere's table ends (about 86 km)

# the standard atmosphere from the tropopause up: base height and temperature of each layer
_HEIGHTS = (11000.0, 20000.0, 32000.0, 47000.0, 51000.0, 71000.0, TOP)
_TEMPERATURES = (216.65, 216.65, 228.65, 270.65, 270.65, 214.65, 186.946)

GUST_STEP, GUST_TAU = 0.05, 1.0  # s: time step and correlation time of basic and advanced gusts
PINK_ALPHA, PINK_POLES = 5.0 / 3.0, 2  # OpenRocket's pink noise
PINK_STD = 2.252  # the standard deviation of that filter's output
PINK_STEP = 0.05  # s

REFERENCE_HEIGHT = 10.0  # m above the site: where "the wind" of a run is quoted
CALM = 0.05  # m/s, below this a wind has no direction worth drawing


# --- the atmosphere ---------------------------------------------------------

class _Layers:
    """Temperature and pressure of an atmosphere made of layers with straight temperature lines."""

    def __init__(self, heights, temperatures, pressure, at=0):
        """pressure is the pressure at heights[at]; the other boundaries follow from it."""
        self.h = np.asarray(heights, float)
        self.t = np.asarray(temperatures, float)
        self.lapse = np.diff(self.t) / np.diff(self.h)
        self.p = np.zeros_like(self.h)
        self.p[at] = pressure
        for i in range(at, len(self.h) - 1):
            self.p[i + 1] = self.p[i] * self._ratio(i, self.h[i + 1] - self.h[i])
        for i in range(at - 1, -1, -1):
            self.p[i] = self.p[i + 1] / self._ratio(i, self.h[i + 1] - self.h[i])

    def _ratio(self, i, rise):
        """Pressure `rise` metres above the base of layer i, as a fraction of the base pressure."""
        flat = np.abs(self.lapse[i]) < 1e-9
        lapse = np.where(flat, 1.0, self.lapse[i])
        return np.where(flat, np.exp(-G0 * rise / (R_AIR * self.t[i])),
                        ((self.t[i] + lapse * rise) / self.t[i]) ** (-G0 / (R_AIR * lapse)))

    def __call__(self, height):
        i = np.clip(np.searchsorted(self.h, height, side="right") - 1, 0, len(self.h) - 2)
        rise = height - self.h[i]
        return self.t[i] + self.lapse[i] * rise, self.p[i] * self._ratio(i, rise)


_UPPER = _Layers(_HEIGHTS[1:], _TEMPERATURES[1:], 22632.1 * math.exp(-9000 / 6341.62))


def standard(height):
    """Temperature (K) and pressure (Pa) of the standard atmosphere, height above sea level."""
    h = np.clip(height, -500.0, TOP)
    temp = np.where(h < 11000, 288.15 - 0.0065 * h, 216.65)
    pressure = np.where(h < 11000, 101325 * (temp / 288.15) ** 5.25588,
                        22632.1 * np.exp(-(h - 11000) / 6341.62))
    high = h > 20000
    if np.any(high):  # above the isothermal layer the air warms, then cools again
        upper_temp, upper_pressure = _UPPER(h)
        temp = np.where(high, upper_temp, temp)
        pressure = np.where(high, upper_pressure, pressure)
    return temp, pressure


def air_properties(temp, pressure):
    """Density, speed of sound and viscosity of air."""
    rho = pressure / (R_AIR * temp)
    sound = np.sqrt(1.4 * R_AIR * temp)
    mu = 1.458e-6 * temp**1.5 / (temp + 110.4)
    return rho, sound, mu


def atmosphere(height):
    """Standard atmosphere density, speed of sound and viscosity."""
    return air_properties(*standard(height))


def extended_standard(site_altitude, temperature, pressure):
    """OpenRocket's "extended ISA": the standard atmosphere bent to pass through the temperature
    (K) and pressure (Pa) given at the launch site. Returns a function of height above sea level
    giving temperature and pressure."""
    def geopotential(h):
        return EARTH_RADIUS * h / (EARTH_RADIUS + h)

    site = geopotential(site_altitude)
    if site >= 11000:
        raise ValueError("a launch temperature or pressure needs a site below 11 km")
    if temperature <= 0 or pressure <= 0:
        raise ValueError("the launch temperature and pressure must be above absolute zero")
    heights, temps, at = list(_HEIGHTS), list(_TEMPERATURES), 0
    if abs(site_altitude) < 1e-9:
        heights, temps = [0.0] + heights, [temperature] + temps
    elif site > 0:
        sea = temperature - (_TEMPERATURES[0] - temperature) / (11000 - site) * site
        heights, temps, at = [0.0, site] + heights, [sea, temperature] + temps, 1
    else:
        heights, temps = [site] + heights, [temperature] + temps
    layers = _Layers(heights, temps, pressure, at)

    def at_height(h):
        return layers(np.minimum(geopotential(np.maximum(h, -500.0)), TOP))

    return at_height


# --- gusts ------------------------------------------------------------------

def correlated_noise(white, dt, tau):
    """First-order Gauss-Markov noise with unit standard deviation along axis 0."""
    a = math.exp(-dt / max(tau, 1e-6))
    b = math.sqrt(1 - a * a)
    out = np.empty_like(white)
    out[0] = white[0]
    for k in range(1, len(white)):
        out[k] = a * out[k - 1] + b * white[k]
    return out


def pink_noise(white):
    """OpenRocket's pink noise (a Kasdin filter) made from white noise along axis 0, scaled to
    unit standard deviation. The first 5 * poles samples only fill the filter's history, so the
    result is that much shorter."""
    multipliers, a = [], 1.0
    for i in range(PINK_POLES):
        a = (i - PINK_ALPHA / 2) * a / (i + 1)
        multipliers.append(a)
    out = np.empty_like(white)
    history = [np.zeros_like(white[0]) for _ in multipliers]  # newest first
    for k in range(len(white)):
        value = white[k]
        for m, past in zip(multipliers, history):
            value = value - m * past
        history = [value] + history[:-1]
        out[k] = value
    return out[5 * PINK_POLES:] / PINK_STD


def _gauss_markov(settings, run_ids):
    """East and north gusts of unit standard deviation, (times, runs, 2); run 0 has none."""
    n = int(settings.time_limit / GUST_STEP) + 2
    white = np.stack([np.random.default_rng([settings.seed, 2, int(run)]).standard_normal((n, 2))
                      for run in run_ids], axis=1)
    return correlated_noise(white, GUST_STEP, GUST_TAU)


def _at_time(table, t, step):
    """A table sampled every `step` seconds, interpolated to time t."""
    k = min(t / step, len(table) - 1.001)
    i = int(k)
    w = k - i
    return table[i] * (1 - w) + table[i + 1] * w


# --- basic ------------------------------------------------------------------

class _BasicField:
    """One wind at every height, standard atmosphere."""

    def __init__(self, s, inputs, run_ids, gusts=True):
        ids = np.asarray(run_ids)
        speed = inputs.wind_speed[ids]
        source = inputs.wind_from[ids]
        self.steady = np.column_stack([-speed * np.sin(source), -speed * np.cos(source),
                                       np.zeros(len(ids))])
        self.altitude = s.altitude
        self.gust = None
        if gusts and s.turbulence > 0 and s.wind > 0:
            noise = _gauss_markov(s, ids) * s.turbulence * s.wind
            noise[:, ids == 0, :] = 0.0
            self.gust = noise

    def atmosphere(self, height):
        return atmosphere(height + self.altitude)

    def wind(self, t, height):
        if self.gust is None:
            return self.steady
        out = self.steady.copy()
        out[:, :2] += _at_time(self.gust, t, GUST_STEP)
        return out


# --- multilayer -------------------------------------------------------------

@dataclass(frozen=True)
class Level:
    altitude: float          # m, above sea level or above the site
    speed: float             # m/s, mean
    direction: float         # compass degrees the wind blows from
    deviation: float = 0.0   # m/s, standard deviation of the turbulence


@dataclass(frozen=True)
class Multilayer:
    levels: tuple
    altitude_ref: str = "msl"         # "msl" or "agl"
    temperature: float | None = None  # K at the launch site; None = standard atmosphere
    pressure: float | None = None     # Pa at the launch site
    source: str = ""                  # where the levels came from

    name = "multilayer"
    members = 1

    def __post_init__(self):
        levels = tuple(sorted(self.levels, key=lambda level: level.altitude))
        if not levels:
            raise ValueError("multilayer weather needs at least one wind level")
        for level in levels:
            values = (level.altitude, level.speed, level.direction, level.deviation)
            if not all(math.isfinite(v) for v in values):
                raise ValueError("every wind level needs usable numbers")
            if level.speed < 0 or level.deviation < 0:
                raise ValueError("wind speeds and their deviations must not be negative")
        for low, high in zip(levels, levels[1:]):
            if high.altitude <= low.altitude:
                raise ValueError(f"two wind levels are at {low.altitude:g} m")
        if self.altitude_ref not in ("msl", "agl"):
            raise ValueError("wind level altitudes are 'msl' or 'agl'")
        object.__setattr__(self, "levels", levels)

    def air(self, site_altitude):
        """Temperature and pressure over height above sea level."""
        if self.temperature is None and self.pressure is None:
            return standard
        temp, pressure = standard(site_altitude)
        return extended_standard(site_altitude,
                                 float(temp) if self.temperature is None else self.temperature,
                                 float(pressure) if self.pressure is None else self.pressure)

    def field(self, s, inputs, run_ids, gusts=True):
        return _MultilayerField(self, s, inputs, run_ids, gusts)

    def top(self, site_altitude):
        """Height above the site of the highest level."""
        return self.levels[-1].altitude - (site_altitude if self.altitude_ref == "msl" else 0.0)

    def summary(self):
        count = len(self.levels)
        where = "above sea level" if self.altitude_ref == "msl" else "above the ground"
        origin = f" ({self.source})" if self.source else ""
        return f"multilayer, {count} wind level{'' if count == 1 else 's'} {where}{origin}"

    def rows(self):
        rows = [("weather", self.summary())]
        for level in self.levels:
            rows.append((f"wind at {level.altitude:g} m {self.altitude_ref.upper()}",
                         f"{level.speed:g} m/s from {level.direction:g} deg, "
                         f"turbulence {level.deviation:g} m/s"))
        if self.temperature is None and self.pressure is None:
            rows.append(("atmosphere", "standard"))
        else:
            parts = []
            if self.temperature is not None:
                parts.append(f"{self.temperature - 273.15:.1f} C")
            if self.pressure is not None:
                parts.append(f"{self.pressure / 100:.1f} hPa")
            rows.append(("atmosphere", f"extended standard, {', '.join(parts)} at the launch site"))
        return rows


class _MultilayerField:
    def __init__(self, weather, s, inputs, run_ids, gusts):
        ids = np.asarray(run_ids)
        runs, count = len(ids), len(weather.levels)
        self.rows = np.arange(runs)
        self.heights = np.array([level.altitude for level in weather.levels])
        self.offset = s.altitude if weather.altitude_ref == "msl" else 0.0
        self.altitude = s.altitude
        self.air = weather.air(s.altitude)
        shift = inputs.wind_shift[ids][:, None]
        turn = inputs.wind_turn[ids][:, None]
        # (runs, levels): scatter moves every level of a run by the same speed and angle
        self.speed = np.maximum(np.array([level.speed for level in weather.levels]) + shift, 0.0)
        source = np.radians([level.direction for level in weather.levels]) + turn
        self.east, self.north = -np.sin(source), -np.cos(source)
        deviation = np.array([level.deviation for level in weather.levels])
        self.gust = None
        if gusts and deviation.any():
            samples = int(s.time_limit / PINK_STEP) + 2
            noise = np.zeros((samples, runs, count), np.float32)
            for j in np.flatnonzero(deviation):  # every level has its own stream, as in OpenRocket
                white = np.stack([np.random.default_rng([s.seed, 3, int(run), int(j)])
                                  .standard_normal(samples + 5 * PINK_POLES) for run in ids], axis=1)
                noise[:, :, j] = pink_noise(white) * deviation[j]
            noise[:, ids == 0, :] = 0.0
            self.gust = noise

    def atmosphere(self, height):
        return air_properties(*self.air(height + self.altitude))

    def wind(self, t, height):
        h = height + self.offset
        last = len(self.heights) - 1
        if last:
            low = np.clip(np.searchsorted(self.heights, h, side="right") - 1, 0, last - 1)
            high = low + 1
            part = np.clip((h - self.heights[low]) / (self.heights[high] - self.heights[low]), 0, 1)
        else:
            low = high = np.zeros(len(self.rows), int)
            part = np.zeros(len(self.rows))
        gust = None if self.gust is None else _at_time(self.gust, t, PINK_STEP)
        out = np.zeros((len(self.rows), 3))
        for level, weight in ((low, 1 - part), (high, part)):
            speed = self.speed[self.rows, level]
            if gust is not None:  # along the mean wind, and free to reverse it, as in OpenRocket
                speed = speed + gust[self.rows, level]
            out[:, 0] += weight * speed * self.east[self.rows, level]
            out[:, 1] += weight * speed * self.north[self.rows, level]
        return out


# --- advanced ---------------------------------------------------------------

GRID_STEP = 10.0     # m
GRID_BOTTOM = -500.0
BLEND = 3000.0       # m above the data over which the air returns to the standard atmosphere


@dataclass(frozen=True, eq=False)
class Profile:
    """Temperature, pressure and wind over height above sea level. east and north are the
    velocity of the air, so a wind from the west has a positive east."""

    altitude: np.ndarray     # m, increasing
    temperature: np.ndarray  # K
    pressure: np.ndarray     # Pa
    east: np.ndarray         # m/s
    north: np.ndarray
    label: str = ""

    def __post_init__(self):
        for name in ("altitude", "temperature", "pressure", "east", "north"):
            object.__setattr__(self, name, np.asarray(getattr(self, name), float))
        n = len(self.altitude)
        if n < 1 or any(len(getattr(self, name)) != n
                        for name in ("temperature", "pressure", "east", "north")):
            raise ValueError("a weather profile needs the same number of values in every column")
        if not all(np.isfinite(getattr(self, name)).all()
                   for name in ("altitude", "temperature", "pressure", "east", "north")):
            raise ValueError("a weather profile holds a value that is not a number")
        if np.any(np.diff(self.altitude) <= 0):
            raise ValueError("the altitudes of a weather profile must rise")
        if np.any(self.temperature <= 0) or np.any(self.pressure <= 0):
            raise ValueError("a weather profile holds an impossible temperature or pressure")

    def fault(self):
        """Why these values cannot be real weather, or None."""
        if self.temperature.min() < 150 or self.temperature.max() > 345:
            return "a temperature outside -123 to 72 degrees C"
        if self.pressure.max() > 115000:
            return "a pressure above 1150 hPa"
        if np.hypot(self.east, self.north).max() > 150:
            return "a wind of more than 150 m/s"
        return None

    def on_grid(self, z):
        """Temperature, pressure, east and north at the heights z above sea level."""
        bottom, top = self.altitude[0], self.altitude[-1]
        temp = np.interp(z, self.altitude, self.temperature)
        pressure = np.exp(np.interp(z, self.altitude, np.log(self.pressure)))
        std_temp, std_pressure = standard(z)
        # above the data: fade back to the standard atmosphere
        above = z > top
        fade = np.clip(1 - (z - top) / BLEND, 0, 1)
        top_temp, top_pressure = standard(top)
        temp = np.where(above, std_temp + (self.temperature[-1] - top_temp) * fade, temp)
        pressure = np.where(above, std_pressure * (self.pressure[-1] / top_pressure) ** fade,
                            pressure)
        # below it: the usual lapse rate, and the weight of the air in between
        below = z < bottom
        low_temp = self.temperature[0] + 0.0065 * (bottom - z)
        temp = np.where(below, low_temp, temp)
        pressure = np.where(below, self.pressure[0] * np.exp(
            G0 * (bottom - z) / (R_AIR * (low_temp + self.temperature[0]) / 2)), pressure)
        # the wind holds its end values beyond the data
        return temp, pressure, np.interp(z, self.altitude, self.east), np.interp(
            z, self.altitude, self.north)


def standard_profile():
    """Calm standard atmosphere as a profile."""
    z = np.arange(GRID_BOTTOM, TOP, 100.0)
    temp, pressure = standard(z)
    return Profile(z, temp, pressure, np.zeros_like(z), np.zeros_like(z), "standard atmosphere")


@dataclass(frozen=True, eq=False)
class Advanced:
    profiles: tuple      # the nominal or control profile first; more make an ensemble
    source: str = ""
    fetched: str = ""    # when the data was downloaded, if it was
    data_top: float | None = None  # m above sea level; None = the lowest profile top

    name = "advanced"

    def __post_init__(self):
        if not self.profiles:
            raise ValueError("advanced weather needs a profile")
        object.__setattr__(self, "profiles", tuple(self.profiles))
        for profile in self.profiles:
            fault = profile.fault()
            if fault:
                raise ValueError(f"the weather data ({profile.label or self.source or 'as given'}) "
                                 f"look wrong: {fault}")
        if self.data_top is None:
            object.__setattr__(self, "data_top",
                               float(min(p.altitude[-1] for p in self.profiles)))

    @property
    def members(self):
        return len(self.profiles)

    @cached_property
    def tables(self):
        """(4, members, heights): temperature, pressure, east and north on an even grid."""
        z = np.arange(GRID_BOTTOM, TOP + GRID_STEP, GRID_STEP)
        return np.stack([np.stack(p.on_grid(z)) for p in self.profiles], axis=1)

    def field(self, s, inputs, run_ids, gusts=True):
        return _AdvancedField(self, s, inputs, run_ids, gusts)

    def top(self, site_altitude):
        return self.data_top - site_altitude

    def summary(self):
        members = f", {self.members} members" if self.members > 1 else ""
        return f"advanced, {self.source}{members}"

    def rows(self):
        rows = [("weather", self.summary())]
        if self.fetched:
            rows.append(("weather downloaded", self.fetched))
        rows.append(("weather data reaches", f"{self.data_top:.0f} m above sea level; above that "
                                             "the wind is held and the air returns to standard"))
        return rows


class _AdvancedField:
    def __init__(self, weather, s, inputs, run_ids, gusts):
        ids = np.asarray(run_ids)
        self.tables = weather.tables
        self.altitude = s.altitude
        self.member = inputs.member[ids]
        self.shift = inputs.wind_shift[ids]
        turn = inputs.wind_turn[ids]
        self.cos, self.sin = np.cos(turn), np.sin(turn)
        self.scattered = bool(np.any(self.shift) or np.any(turn))
        calm = math.radians(s.wind_from)  # where a calm profile gets scattered wind from
        self.calm = (-math.sin(calm), -math.cos(calm))
        self.turbulence = s.turbulence
        self.gust = None
        if gusts and s.turbulence > 0:
            noise = _gauss_markov(s, ids)
            noise[:, ids == 0, :] = 0.0
            self.gust = noise

    def _look(self, height, which):
        k = (np.asarray(height) + self.altitude - GRID_BOTTOM) / GRID_STEP
        i = np.clip(k.astype(int), 0, self.tables.shape[2] - 2)
        w = np.clip(k - i, 0, 1)
        return [self.tables[q, self.member, i] * (1 - w) + self.tables[q, self.member, i + 1] * w
                for q in which]

    def atmosphere(self, height):
        return air_properties(*self._look(height, (0, 1)))

    def wind(self, t, height):
        east, north = self._look(height, (2, 3))
        if self.scattered:
            speed = np.hypot(east, north)
            windy = speed > 1e-6
            safe = np.where(windy, speed, 1.0)
            new = np.maximum(speed + self.shift, 0.0)
            east = new * np.where(windy, east / safe, self.calm[0])
            north = new * np.where(windy, north / safe, self.calm[1])
            east, north = (east * self.cos + north * self.sin,
                           north * self.cos - east * self.sin)
        out = np.zeros((len(self.member), 3))
        out[:, 0], out[:, 1] = east, north
        if self.gust is not None:
            out[:, :2] += (_at_time(self.gust, t, GUST_STEP)
                           * (self.turbulence * np.hypot(east, north))[:, None])
        return out


# --- common -----------------------------------------------------------------

def model_name(settings):
    return "basic" if settings.weather is None else settings.weather.name


def make_field(settings, inputs, run_ids, gusts=True):
    """What the runs named fly through: .atmosphere(height) and .wind(time, height)."""
    gusts = gusts and not settings.steady_weather
    if settings.weather is None:
        return _BasicField(settings, inputs, run_ids, gusts)
    return settings.weather.field(settings, inputs, run_ids, gusts)


def reference_wind(settings, inputs):
    """Speed and direction (radians, from) of every run's mean wind just above the site."""
    runs = np.arange(len(inputs.wind_speed))
    wind = make_field(settings, inputs, runs, gusts=False).wind(
        0.0, np.full(len(runs), REFERENCE_HEIGHT))
    speed = np.hypot(wind[:, 0], wind[:, 1])
    return speed, np.mod(np.arctan2(-wind[:, 0], -wind[:, 1]), 2 * math.pi)


def pad_wind_from(settings):
    """The compass bearing (deg) the nominal wind just above the pad blows from, or None where
    it is calm. Basic weather has the one direction, whatever its speed."""
    if settings.weather is None:
        return settings.wind_from % 360
    nominal = SimpleNamespace(wind_shift=np.zeros(1), wind_turn=np.zeros(1),
                              member=np.zeros(1, int))
    wind = make_field(settings, nominal, np.arange(1), gusts=False).wind(
        0.0, np.array([REFERENCE_HEIGHT]))
    east, north = float(wind[0, 0]), float(wind[0, 1])
    if math.hypot(east, north) <= CALM:
        return None
    return round(math.degrees(math.atan2(-east, -north)) % 360, 1) % 360


def run_profiles(settings, inputs, heights):
    """Every run's mean wind and air temperature at heights above the site, without gusts:
    speed (m/s), the compass bearing it blows from (deg, NaN where calm) and temperature (K),
    each (heights, runs)."""
    runs = len(inputs.wind_speed)
    field = make_field(settings, inputs, np.arange(runs), gusts=False)
    east, north, sound = (np.empty((len(heights), runs)) for _ in range(3))
    for k, height in enumerate(heights):
        level = np.full(runs, height, float)
        wind = field.wind(0.0, level)
        east[k], north[k] = wind[:, 0], wind[:, 1]
        sound[k] = field.atmosphere(level)[1]  # the speed of sound gives the temperature back
    speed = np.hypot(east, north)
    source = np.where(speed > CALM, np.degrees(np.arctan2(-east, -north)) % 360, np.nan)
    return speed, source, sound**2 / (1.4 * R_AIR)


def describe(settings):
    """One line saying what weather a study flies."""
    if settings.weather is None:
        return (f"basic, standard atmosphere, wind {settings.wind:g} m/s from "
                f"{settings.wind_from:g} deg at every height")
    return settings.weather.summary()
