"""Comparing a flight computer's log with a simulated flight. No GUI code here.

Both are turned into a Series: curves over the time since liftoff (height, vertical speed, the
acceleration along the rocket, Mach, and where it was over the ground), worked out the same way
for each so that a difference is the flights' and not the method's. compare() lines them up in a
table; estimate_corrections() says what the differences hint at.

The simulated flight is the nominal run (nothing scattered) of one of
    the design and settings of the Set up tab, or of a saved simulation (.cdsim): fly_options()
    a finished report: fly_report(), which also gives the spread of its Monte Carlo runs, so
    that the logged flight can be placed in it ("apogee at the 34th percentile")
and is kept as an animation.Animation, which the 3D replay of the Review tab draws.

Directions: height and vertical speed positive up; acceleration along the rocket positive towards
the nose, so +1 g sits on the pad; east and north in m from the pad.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field, replace

import numpy as np

from . import animation as animation_module
from . import cli, files, siteimage
from .flightlog.clean import speed_of_sound
from .flightlog.eventset import sim_from_animation
from .flightlog.events import KIND_NAMES, default_label
from .montecarlo import draw_inputs
from .replay import pick_run

G = 9.80665
STEP = 0.02                 # s: the grid curves are compared on
SMOOTH_SPEED = 0.1          # s: window the top speed is taken over
SMOOTH_ACCEL = 0.05         # s: and the peak acceleration
SMOOTH_HEIGHT = 0.2         # s: and the height at apogee
SMOOTH_DESCENT = 1.0        # s: the height is smoothed this much before its slope is taken
BELOW_REST = 0.3 * G        # m/s²: a pad reading this close to 0 is an accelerometer with
#                             gravity taken out
SOUND = 340.3               # m/s, at sea level in standard air
# kinds of event with a row of their own in the table, in the order they come in a flight
TIMED = ("burnout", "separation", "charge", "apogee", "deploy", "landing")


# --- curves -------------------------------------------------------------------------------

@dataclass
class Series:
    """A flight as curves over t, s after liftoff. Curves are NaN where they are not known."""

    name: str
    t: np.ndarray
    altitude: np.ndarray
    speed: np.ndarray                 # vertical, m/s
    accel: np.ndarray | None = None   # along the rocket, m/s², with gravity (+g on the pad)
    mach: np.ndarray | None = None
    east: np.ndarray | None = None
    north: np.ndarray | None = None
    marks: dict = field(default_factory=dict)   # kind of event -> times, s after liftoff
    notes: dict = field(default_factory=dict)   # curve -> how it was got, if not plainly
    saturated: bool = False           # the accelerometer reached the end of its range
    rail_length: float | None = None
    begins: float = 0.0               # s: a simulation flown on from a GPS fix starts here

    def times(self, kind):
        return sorted(self.marks.get(kind, []))

    def has(self, curve):
        values = getattr(self, curve)
        return values is not None and bool(np.isfinite(values).any())


def _grid(t, step=STEP, start=None, stop=None):
    return np.arange(t[0] if start is None else start, (t[-1] if stop is None else stop) + step / 2,
                     step)


def resample(t, values, grid):
    """values on grid, NaN outside the span where they are known."""
    keep = np.isfinite(values) & np.isfinite(t)
    if keep.sum() < 2:
        return np.full(grid.size, np.nan)
    out = np.interp(grid, t[keep], values[keep])
    out[(grid < t[keep][0]) | (grid > t[keep][-1])] = np.nan
    return out


def smooth(values, seconds, step=STEP):
    """A moving average over a time, NaN-free input."""
    n = max(1, int(round(seconds / step)))
    if n <= 1 or values.size < 2:
        return values
    padded = np.pad(values, (n // 2, n - 1 - n // 2), mode="edge")
    total = np.cumsum(np.insert(padded, 0, 0.0))
    return (total[n:] - total[:-n]) / n


def slope(t, altitude, seconds=SMOOTH_DESCENT):
    """d(altitude)/dt at the samples, from the height smoothed over some seconds."""
    keep = np.isfinite(altitude) & np.isfinite(t)
    out = np.full(t.size, np.nan)
    if keep.sum() < 4:
        return out
    grid = _grid(t[keep])
    height = smooth(np.interp(grid, t[keep], altitude[keep]), seconds)
    out[keep] = np.interp(t[keep], grid, np.gradient(height, STEP))
    return out


def _peak(t, values, window):
    """The most a curve reaches, taken over a short window so that a single sample is not it."""
    keep = np.isfinite(values) & np.isfinite(t)
    if keep.sum() < 2:
        return np.nan, np.nan
    grid = _grid(t[keep])
    sm = smooth(np.interp(grid, t[keep], values[keep]), window)
    i = int(np.argmax(sm))
    return float(sm[i]), float(grid[i])


def _bearing(east, north):
    return math.degrees(math.atan2(east, north)) % 360.0


# --- a log as a Series ----------------------------------------------------------------------

def series_of_log(log, events):
    """The log's curves against time since liftoff, as the EventSet has it set."""
    zero = events.zero()
    zero = 0.0 if zero is None else zero
    t = log.t - zero
    nan = np.full(t.size, np.nan)
    notes = {}
    altitude = log.data["altitude"].copy() if log.has("altitude") else nan.copy()
    if log.has("velocity"):
        speed = log.data["velocity"].copy()
        notes["speed"] = "the computer's own estimate"
    elif log.has("altitude"):
        speed = slope(t, altitude, 0.5)
        notes["speed"] = "the slope of the barometric height"
    else:
        speed = nan.copy()
    accel, saturated = None, False
    name = "accel" if log.has("accel") else "accel_x" if log.has("accel_x") else None
    if name:
        accel = log.data[name].copy()
        pad = accel[(t < 0) & np.isfinite(accel)]
        if pad.size >= 3 and abs(float(np.median(pad))) < BELOW_REST:
            accel = accel + G
            notes["accel"] = "the log has gravity taken out: put back"
        saturated = bool(log.flags.get(f"{name}_saturated", np.zeros(1, bool)).any())
        if saturated:
            notes["accel"] = "the sensor reached the end of its range, so peaks are higher"
    height = np.where(np.isfinite(altitude), altitude, 0.0)
    if log.has("temperature") and np.isfinite(log.data["temperature"]).any():
        warm = float(np.nanmedian(log.data["temperature"][t < 0])) if (t < 0).any() else np.nan
        sound = speed_of_sound(warm) if np.isfinite(warm) and -40 < warm < 50 else SOUND
        notes["mach"] = "from the vertical speed and the board's temperature"
    else:
        sound = SOUND
        notes["mach"] = "from the vertical speed in standard air"
    mach = np.abs(speed) / (sound * np.sqrt(np.clip(1 - 2.2558e-5 * height, 0.5, 1.0)))
    east = north = None
    if log.has("latitude") and log.has("longitude"):
        east, north = _ground_track(log, t)
    marks = {}
    for event in events.events():
        marks.setdefault(event.kind, []).append(events.since_launch(event))
    return Series("Flight log", t, altitude, speed, accel, mach, east, north, marks, notes,
                  saturated)


def pad_position(log, zero_time):
    """(latitude, longitude) of the pad: the fixes before liftoff, else the first one."""
    lat, lon = log.data["latitude"], log.data["longitude"]
    ok = np.isfinite(lat) & np.isfinite(lon)
    before = ok & (log.t < zero_time)
    use = before if before.sum() >= 1 else ok
    if not use.any():
        return None
    if before.sum() >= 1:
        return float(np.median(lat[before])), float(np.median(lon[before]))
    first = np.flatnonzero(ok)[:5]
    return float(np.median(lat[first])), float(np.median(lon[first]))


def _ground_track(log, t):
    zero_time = float(log.t[0] - t[0]) if t.size else 0.0
    pad = pad_position(log, zero_time)
    if pad is None:
        return None, None
    scale = siteimage.EARTH_RADIUS
    lat, lon = log.data["latitude"], log.data["longitude"]
    north = np.radians(lat - pad[0]) * scale
    east = np.radians(lon - pad[1]) * math.cos(math.radians(pad[0])) * scale
    return east, north


# --- a simulated flight as a Series ---------------------------------------------------------

def series_of_animation(a, name="Simulation", rail_length=None):
    """The curves of an animation.Animation's rocket, against time since liftoff."""
    t = np.asarray(a.t, float)
    keep = np.concatenate(([True], np.diff(t) > 1e-9))
    t = t[keep]
    pos, vel = np.asarray(a.pos, float)[keep], np.asarray(a.vel, float)[keep]
    quat, state = np.asarray(a.quat, float)[keep], np.asarray(a.state)[keep]
    mach = np.asarray(a.mach, float)[keep]
    w, x, y, z = (quat[:, i] / np.linalg.norm(quat, axis=1) for i in range(4))
    axis = np.column_stack([1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y)])
    proper = np.gradient(vel, t, axis=0) + np.array([0.0, 0.0, G])
    accel = (proper * axis).sum(axis=1)
    apogee = float(t[int(np.argmax(pos[:, 2]))])
    ok = np.isin(state, (animation_module.RAIL, animation_module.FLYING,
                         animation_module.NOSE_FIRST)) & (t <= apogee)
    accel = np.where(ok, accel, np.nan)
    marks = {}
    for event in sim_from_animation(a.events):
        marks.setdefault(event.kind, []).append(event.time)
    notes = {"accel": "worked out from the simulated speed, along the rocket"}
    return Series(name, t, pos[:, 2], vel[:, 2], accel, mach, pos[:, 0], pos[:, 1], marks, notes,
                  False, rail_length)


# --- the simulated flight ---------------------------------------------------------------------

@dataclass
class SimFlight:
    title: str
    origin: str                  # setup, simulation or report
    animation: object            # animation.Animation
    series: Series
    events: list                 # SimEvents, s after liftoff
    settings: object
    spread: dict | None = None   # the runs of a report or search: apogee, landing_time,
    #                              landing_distance, and a search's "weights" for each
    notes: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    vehicle: object = None       # what the 3D view draws the rocket from
    source: object = None        # replay.Source of a search's design, for saving a review


def _flight(title, origin, a, settings, spread=None, notes=None, vehicle=None):
    return SimFlight(title, origin, a,
                     series_of_animation(a, "Simulation", getattr(settings, "rail_length", None)),
                     sim_from_animation(a.events), settings, spread, list(notes or []),
                     list(a.warnings), vehicle)


def fly_options(args, folder, title="", origin="setup", say=None, progress=None):
    """Fly the nominal run of the design and settings that args describe (cli.build_parser's
    options; folder keeps any weather downloaded). The way down is flown too. Raises ValueError
    or OSError if it cannot be set up."""
    say = say or (lambda text: None)
    say("Reading the design")
    rocket, vehicle = cli.load_vehicle(args)
    settings = cli.flight_settings(args, rocket, vehicle, folder, say)
    settings = replace(settings, runs=1, descent=True, ground=None)
    say("Flying the nominal run")
    inputs = draw_inputs(vehicle, settings)
    a = animation_module.of_run(vehicle, settings, inputs, 0, progress=progress)
    notes = [f"weather: {cli.weather_model(args, rocket)}"]
    return _flight(title or "the simulation", origin, a, settings, None, notes, vehicle)


def fly_report(path, say=None, progress=None):
    """Fly the nominal run of a finished report again, and keep the spread of its runs."""
    say = say or (lambda text: None)
    report = files.parse_report(path)
    saved = report.replay()
    choice = replace(pick_run(saved), run=0)
    say("Flying the report's nominal run")
    a = animation_module.record(saved, choice, progress)
    return _flight(report.folder.rstrip("\\/").replace("\\", "/").split("/")[-1], "report", a,
                   saved.settings, spread_of(saved), ["the report's nominal run, nothing "
                                                       "scattered"], saved.vehicle())


def spread_of(saved):
    """What the random runs of a study did, for placing a logged flight among them: apogee, the
    time of landing and how far from the pad it was. Runs that did not leave the pad are not
    counted; a run the report calls a failure (it landed hard, say) is: it flew."""
    runs = saved.runs
    apogee = np.asarray(runs["apogee"], float)
    flew = np.arange(apogee.size) >= 1                      # run 0 is the nominal one
    flew &= np.isfinite(apogee) & (apogee > 1.0)
    out = {"apogee": apogee[flew]}
    if "land_time" in runs:
        out["landing_time"] = np.asarray(runs["land_time"], float)[flew]
        out["landing_distance"] = np.hypot(np.asarray(runs["land_east"], float)[flew],
                                           np.asarray(runs["land_north"], float)[flew])
    return {k: v[np.isfinite(v)] for k, v in out.items() if np.isfinite(v).any()}


def percentile_of(value, samples, weights=None):
    """Where a value falls among samples, 0 to 100: the share of them below it, by weight where
    the samples are not all as likely."""
    if samples is None or not len(samples) or not np.isfinite(value):
        return np.nan
    below = np.asarray(samples) < value
    if weights is None:
        return 100.0 * float(np.mean(below))
    weights = np.asarray(weights, float)
    total = float(weights.sum())
    return 100.0 * float(weights[below].sum()) / total if total > 0 else np.nan


# --- the comparison -------------------------------------------------------------------------------

@dataclass
class Row:
    key: str
    label: str
    unit: str
    digits: int
    logged: float = np.nan
    simulated: float = np.nan
    note: str = ""
    percentile: float = np.nan
    angle: bool = False

    @property
    def diff(self):
        if not (np.isfinite(self.logged) and np.isfinite(self.simulated)):
            return np.nan
        d = self.logged - self.simulated
        return (d + 180.0) % 360.0 - 180.0 if self.angle else d

    @property
    def percent(self):
        if not np.isfinite(self.diff) or self.angle or abs(self.simulated) < 1e-9:
            return np.nan
        return 100.0 * self.diff / abs(self.simulated)

    def text(self, value):
        return "—" if not np.isfinite(value) else f"{value:.{self.digits}f}"


def _descent_rate(series, t0, t1):
    """The median rate of fall between two times, m/s (positive down)."""
    if not (np.isfinite(t0) and np.isfinite(t1)) or t1 - t0 < 1.0:
        return np.nan
    grid = np.arange(t0, t1, STEP)
    down = -slope(series.t, series.altitude)
    values = resample(series.t, down, grid)
    return float(np.nanmedian(values)) if np.isfinite(values).sum() > 20 else np.nan


def _apogee(series):
    return _peak(series.t, series.altitude, SMOOTH_HEIGHT)


def _half_height_time(series):
    """When the descent passes half the apogee height."""
    top, at = _apogee(series)
    if not np.isfinite(top):
        return np.nan
    grid = np.arange(at, series.t[-1], STEP)
    values = resample(series.t, series.altitude, grid)
    below = np.flatnonzero(np.isfinite(values) & (values <= top / 2))
    return float(grid[below[0]]) if below.size else np.nan


def _landing(series):
    """(distance, direction) of the last known position from the pad, or NaN."""
    if series.east is None or series.north is None:
        return np.nan, np.nan
    ok = np.isfinite(series.east) & np.isfinite(series.north)
    if not ok.any():
        return np.nan, np.nan
    east, north = float(series.east[ok][-1]), float(series.north[ok][-1])
    return math.hypot(east, north), _bearing(east, north)


def _rail_speed(series):
    """The speed as the rocket leaves the rail: the simulation's own at its rail event; from a
    log, the acceleration put in twice until it has gone the length of the rail."""
    rail = series.times("rail")
    if series.accel is None or series.rail_length is None:
        return np.nan
    if rail and series.name != "Flight log":
        return float(np.interp(rail[0], series.t, np.abs(series.speed)))
    ok = (series.t >= 0) & np.isfinite(series.accel)
    if ok.sum() < 5:
        return np.nan
    t, a = series.t[ok], series.accel[ok] - G
    grid = np.arange(0.0, min(t[-1], 2.0), 0.002)
    net = np.interp(grid, t, a)
    v = np.cumsum(np.maximum(net, 0.0)) * 0.002
    h = np.cumsum(v) * 0.002
    reached = np.flatnonzero(h >= series.rail_length)
    return float(v[reached[0]]) if reached.size else np.nan


def _thrust_ends(series):
    """When the acceleration falls to what drag alone gives, after its peak: the burnout as an
    accelerometer sees it. The motor's thrust tails off below the drag, so this is earlier than
    the burnout of the motor itself. Found the same way for the log and the simulation."""
    if series.accel is None:
        return np.nan
    top = _apogee(series)[1]
    keep = (series.t >= 0) & (series.t <= (top if np.isfinite(top) else series.t[-1]))
    if keep.sum() < 10:
        return np.nan
    grid = _grid(series.t[keep])
    a = smooth(np.nan_to_num(resample(series.t[keep], series.accel[keep], grid), nan=G), 0.06)
    peak = int(np.argmax(a))
    after = np.flatnonzero(a[peak:] < 1.3 * G)
    if not after.size or a[peak] < 1.6 * G:
        return np.nan
    return float(grid[peak + after[0]])


def _boost_peak(series):
    """The most the acceleration reaches between liftoff and apogee (the opening of a parachute
    after that is a shock of its own)."""
    if series.accel is None:
        return np.nan
    top = _apogee(series)[1]
    keep = (series.t <= (top if np.isfinite(top) else series.t[-1])) & (series.t >= -0.5)
    return _peak(series.t[keep], series.accel[keep], SMOOTH_ACCEL)[0]


def _top_speed(series):
    return _peak(series.t, series.speed, SMOOTH_SPEED)[0]


def _time_rows(logged, sim, pairing):
    """One row for the time of each event, from how the events were paired."""
    rows, counts = [], {}
    paired = {p.sim.key: p for p in pairing.matched} if pairing is not None else {}
    sims = ([] if pairing is None else [p.sim for p in pairing.pairs if p.sim is not None])
    for event in sorted(sims, key=lambda e: e.time):
        if event.kind not in TIMED:
            continue
        counts[event.kind] = counts.get(event.kind, 0) + 1
        pair = paired.get(event.key)
        got = np.nan if pair is None else pair.since
        note = ("the simulation's is the motor's own; a log shows where thrust stops "
                "outweighing drag, which is earlier" if event.kind == "burnout" else "")
        rows.append(Row(f"event:{event.kind}:{counts[event.kind]}",
                        default_label(event.kind, counts[event.kind]) + ", time", "s", 2,
                        got, event.time, note))
    for pair in ([] if pairing is None else pairing.loose_logged):
        if pair.logged.kind in TIMED:
            rows.append(Row(f"event:{pair.logged.kind}:log", pair.logged.label + ", time", "s", 2,
                            pair.since, np.nan, "not in the simulation"))
    return rows


def compare(logged, sim, pairing, spread=None):
    """The table of the two flights: a list of Rows. pairing says which events are which."""
    top_l, top_s = _apogee(logged), _apogee(sim)
    rows = [Row("apogee", "Height at apogee", "m", 0, top_l[0], top_s[0])]
    rows += _time_rows(logged, sim, pairing)
    speed = Row("top_speed", "Top speed (vertical)", "m/s", 0, _top_speed(logged), _top_speed(sim),
                logged.notes.get("speed", ""))
    mach = Row("top_mach", "Top Mach number", "", 2, _peak(logged.t, logged.mach, SMOOTH_SPEED)[0]
               if logged.mach is not None else np.nan,
               _peak(sim.t, sim.mach, SMOOTH_SPEED)[0] if sim.mach is not None else np.nan,
               "log: " + logged.notes.get("mach", ""))
    peak = Row("peak_accel", "Peak acceleration (to apogee)", "g", 1,
               _boost_peak(logged) / G, _boost_peak(sim) / G,
               logged.notes.get("accel", "") if logged.saturated else "")
    rail = Row("rail_speed", "Speed leaving the rail", "m/s", 1,
               _rail_speed(replace(logged, rail_length=sim.rail_length)), _rail_speed(sim),
               "log: worked out from the acceleration")
    half = Row("descent_half", "Descent rate half way down", "m/s", 1,
               _descent_rate(logged, *_around(_half_height_time(logged))),
               _descent_rate(sim, *_around(_half_height_time(sim))))
    land_l, land_s = logged.times("landing"), sim.times("landing")
    last = Row("descent_last", "Descent rate before landing", "m/s", 1,
               _descent_rate(logged, land_l[-1] - 8.0, land_l[-1] - 1.5) if land_l else np.nan,
               _descent_rate(sim, land_s[-1] - 8.0, land_s[-1] - 1.5) if land_s else np.nan)
    d_l, d_s = _landing(logged), _landing(sim)
    far = Row("landing_distance", "Landing: distance from the pad", "m", 0, d_l[0], d_s[0],
              "" if logged.east is not None else "the log has no GPS")
    way = Row("landing_direction", "Landing: direction from the pad", "°", 0, d_l[1], d_s[1],
              angle=True)
    ends = Row("thrust_ends", "Thrust drops below drag", "s", 2, _thrust_ends(logged),
               _thrust_ends(sim), "the burnout as the accelerometer sees it, found the same way "
                                  "for both")
    rows += [ends, speed, mach, peak, rail, half, last, far, way]
    if sim.begins > 0:          # flown on from a GPS fix: it has no climb to hold against
        for row in (rows[0], speed, mach, peak, rail, half, ends):
            row.simulated = np.nan
            row.note = f"the simulation starts from the GPS fix, {sim.begins:.0f} s after liftoff"
    if spread:
        weights = spread.get("weights", {})
        for row, key, value in ((rows[0], "apogee", rows[0].logged),
                                (far, "landing_distance", far.logged)):
            row.percentile = percentile_of(value, spread.get(key), weights.get(key))
        for row in rows:
            if row.key == "event:landing:1":
                row.percentile = percentile_of(row.logged, spread.get("landing_time"),
                                               weights.get("landing_time"))
    return [row for row in rows if np.isfinite(row.logged) or np.isfinite(row.simulated)]


def _around(time, half=1.5):
    return (time - half, time + half) if np.isfinite(time) else (np.nan, np.nan)


# --- what the differences hint at -------------------------------------------------------------------

@dataclass
class Estimate:
    kind: str            # impulse, drag
    text: str
    factor: float = np.nan


def _burn_integral(series, until):
    """The area under the acceleration (less nothing: the pad reads +g) from liftoff to a time."""
    if series.accel is None or not np.isfinite(until) or until <= 0:
        return np.nan
    grid = np.arange(0.0, until, STEP)
    a = resample(series.t, series.accel, grid)
    return float(np.nansum(a) * STEP) if np.isfinite(a).sum() > 3 else np.nan


def _coast_k(speed, rise):
    """The drag per unit mass, 1/m, that lets a rocket at this speed coast up this far:
    rise = ln(1 + k v²/g) / 2k. NaN if no drag can: the rocket would have to rise further."""
    reach = speed * speed / (2 * G)
    if not (speed > 5 and 0 < rise < reach * 0.9999):
        return np.nan
    low, high = 1e-9, 1.0
    for _ in range(80):
        mid = 0.5 * (low + high)
        coast = math.log1p(mid * speed * speed / G) / (2 * mid)
        low, high = (mid, high) if coast > rise else (low, mid)
    return 0.5 * (low + high)


def _state_at(series, t):
    """(time, height, vertical speed) at a time, or None."""
    mask = np.isfinite(series.altitude) & np.isfinite(series.t)
    ok = np.isfinite(series.speed) & np.isfinite(series.t)
    if mask.sum() < 3 or not ok.any() or not np.isfinite(t):
        return None
    return (t, float(np.interp(t, series.t[mask], series.altitude[mask])),
            float(np.interp(t, series.t[ok], series.speed[ok])))


def _coast_starts(logged, sim):
    """The state of each flight where the coast is taken to begin, found the same way for both:
    where thrust drops below drag if both flights show it, else the first burnout of each."""
    ends = (_thrust_ends(logged), _thrust_ends(sim))
    if all(np.isfinite(ends)):
        return _state_at(logged, ends[0]), _state_at(sim, ends[1]), True
    first = [(s.times("burnout") or [np.nan])[0] for s in (logged, sim)]
    return _state_at(logged, first[0]), _state_at(sim, first[1]), False


def estimate_corrections(logged, sim):
    """What the differences hint at. Estimates only: they are never applied to the design."""
    out = []
    a, b, like = _coast_starts(logged, sim)
    if a is None or b is None:
        return out
    where = "where thrust drops below drag" if like else "at burnout"
    # impulse: the area under the acceleration up to the end of the burn
    ratio, how = np.nan, ""
    if not logged.saturated:
        ratio = _burn_integral(logged, a[0]) / _burn_integral(sim, b[0])
        how = f"the area under the acceleration up to {where}"
    if not np.isfinite(ratio):
        gain_l, gain_s = a[2] + G * a[0], b[2] + G * b[0]
        ratio = gain_l / gain_s if gain_s > 0 and np.isfinite(gain_l) else np.nan
        how = f"the speed {where}, with gravity's share put back"
    if np.isfinite(ratio) and 0.3 < ratio < 3:
        more = (ratio - 1) * 100
        words = ("about the same" if abs(more) < 3 else
                 f"about {abs(more):.0f}% {'more' if more > 0 else 'less'}")
        out.append(Estimate("impulse", f"The motor gave {words} impulse than simulated, from "
                                       f"{how}.", ratio))
    # drag: the coast from there to apogee
    top_l, top_s = _apogee(logged), _apogee(sim)
    k_l, k_s = (_coast_k(state[2], top[0] - state[1]) for state, top in ((a, top_l), (b, top_s)))
    if np.isfinite(k_l) and np.isfinite(k_s) and k_s > 0:
        factor = k_l / k_s
        words = ("about the same as" if abs(factor - 1) < 0.05 else
                 f"about {abs(factor - 1) * 100:.0f}% {'more' if factor > 1 else 'less'} than")
        out.append(Estimate("drag", f"Drag in the coast looks {words} simulated (a drag factor of "
                                    f"{factor:.2f}), from how far it rose after {where} at the "
                                    "speed it had. This ignores how drag changes with Mach "
                                    "number and with the air's density.", factor))
    return out


# --- saving the table -------------------------------------------------------------------------------------

def write_csv(path, rows, logged_name="Flight log", simulated_name="Simulation",
              runs_of="report"):
    """The comparison as a CSV file."""
    with open(path, "w", newline="", encoding="utf-8") as handle:
        out = csv.writer(handle)
        out.writerow(["Measure", "Unit", logged_name, simulated_name, "Difference", "Difference %",
                      f"Percentile of the {runs_of}'s runs", "Note"])
        for row in rows:
            out.writerow([row.label, row.unit, row.text(row.logged), row.text(row.simulated),
                          row.text(row.diff) if not np.isnan(row.diff) else "",
                          "" if np.isnan(row.percent) else f"{row.percent:.1f}",
                          "" if np.isnan(row.percentile) else f"{row.percentile:.0f}", row.note])


CHARTS = (("altitude", "Height above the pad (m)", 1.0), ("speed", "Vertical speed (m/s)", 1.0),
          ("accel", "Acceleration along the rocket (g)", 1 / G), ("mach", "Mach number", 1.0))


def save_charts(path, logged, sim=None, title=""):
    """The charts of the flight (and of the simulation, if there is one) as a PNG picture."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=(11, 9), dpi=110)
    FigureCanvasAgg(figure)
    axes = figure.subplots(3, 2).ravel()
    for axis, (name, label, scale) in zip(axes, CHARTS):
        for series, colour, style in ((logged, "#0b5cad", "-"), (sim, "#777777", "--")):
            if series is None or not series.has(name):
                continue
            axis.plot(series.t, getattr(series, name) * scale, style, color=colour, linewidth=1.3,
                      label=series.name)
        axis.set_ylabel(label)
        axis.set_xlabel("seconds after liftoff")
        axis.grid(alpha=0.3)
    axis = axes[4]
    for series, colour, style in ((logged, "#0b5cad", "-"), (sim, "#777777", "--")):
        if series is None:
            continue
        top = _apogee(series)[1]
        after = series.t >= top if np.isfinite(top) else np.zeros(series.t.size, bool)
        axis.plot(series.t[after], -slope(series.t, series.altitude)[after], style, color=colour,
                  linewidth=1.3)
    axis.set_ylabel("Descent rate (m/s)")
    axis.set_xlabel("seconds after liftoff")
    axis.grid(alpha=0.3)
    axis = axes[5]
    for series, colour, style in ((logged, "#0b5cad", "-"), (sim, "#777777", "--")):
        if series is not None and series.east is not None and series.has("east"):
            axis.plot(series.east, series.north, style, color=colour, linewidth=1.3)
    axis.plot([0], [0], "k^")
    axis.set_aspect("equal", adjustable="datalim")
    axis.set_xlabel("east of the pad (m)")
    axis.set_ylabel("north of the pad (m)")
    axis.grid(alpha=0.3)
    axes[0].legend(loc="best")
    if title:
        figure.suptitle(title)
    figure.tight_layout()
    figure.savefig(path)


__all__ = ["Series", "SimFlight", "Row", "Estimate", "series_of_log", "series_of_animation",
           "fly_options", "fly_report", "spread_of", "percentile_of", "compare",
           "estimate_corrections", "write_csv", "save_charts", "KIND_NAMES"]
