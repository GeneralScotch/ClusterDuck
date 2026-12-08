"""What was seen, measured and found, and how well each run of a search matches it.

Every observation gives each run a score: how likely it would be if that run were what happened,
with the uncertainty of the reading and of the model (a Student t, so that one poor reading does
not rule everything else out). The scores multiply into the runs' weights, and the search maps
are drawn from the weighted runs. Where few runs carry the weight, more are flown with winds near
those of the runs that match, weighted for having been picked that way (importance sampling).

Times are seconds after liftoff, distances metres east and north of the pad.
"""

from __future__ import annotations

import datetime
import json
import math
import os
from dataclasses import asdict, dataclass, fields

import numpy as np

from . import ohduck, safety, searchmap
from .ohduck import SAMPLE_TIMES, WIND_HEIGHTS, Record

NU = 3.0          # the Student t's degrees of freedom: heavy tails
FEW = 50          # runs the weights must be worth before the maps are trusted
EXTRA = 600       # runs flown to add to them
OUT = -30.0       # the score of a run that cannot give the observation at all
KINDS = ("apogee", "apogee_time", "rate_early", "rate_late", "landing_time", "canopy_time",
         "lost_sight", "ground_wind", "found", "other_landing")
NAMES = {"apogee": "Apogee from the altimeter", "apogee_time": "Time to apogee",
         "rate_early": "Descent rate on the way down from apogee",
         "rate_late": "Descent rate near the ground", "landing_time": "When it landed",
         "canopy_time": "Time under canopy", "lost_sight": "Where it was last seen",
         "ground_wind": "Wind at the pad", "found": "A part already found",
         "other_landing": "Where another rocket came down"}


@dataclass
class Observation:
    kind: str
    value: float | None = None    # m, s or m/s: apogee, times, rates, wind speed
    spread: float | None = None   # one standard deviation of it, None for the usual
    time: float | None = None     # lost_sight: when
    bearing: float | None = None  # lost_sight: compass bearing from where you stood, deg
    elevation: float | None = None  # lost_sight: how far above the horizon, deg
    east: float | None = None     # lost_sight: where you stood; found and other_landing: where
    north: float | None = None
    direction: float | None = None  # ground_wind: where it blew from, compass deg
    body: int = 0                 # found: which body, as ohduck.body_names numbers them
    apogee: float | None = None   # other_landing: how high that rocket flew, m
    rate: float | None = None     # other_landing: how fast it came down, m/s
    main_at: float | None = None  # other_landing: the height a second rate begins, m
    main_rate: float | None = None

    def to_dict(self):
        return {k: v for k, v in asdict(self).items() if v is not None}

    @classmethod
    def from_dict(cls, values):
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in values.items() if k in known})

    def default_spread(self):
        value = self.value or 0.0
        return {"apogee": max(15.0, 0.03 * value), "apogee_time": 0.7,
                "rate_early": max(1.5, 0.15 * value), "rate_late": max(0.8, 0.15 * value),
                "landing_time": 4.0, "canopy_time": max(5.0, 0.1 * value),
                "lost_sight": 10.0, "ground_wind": max(1.0, 0.2 * value),
                "found": max(25.0, 0.05 * math.hypot(self.east or 0, self.north or 0)),
                "other_landing": max(60.0, 0.15 * math.hypot(self.east or 0, self.north or 0))
                }[self.kind]

    def check(self):
        """Raises ValueError if something the observation needs is missing."""
        needs = {"lost_sight": ("time", "bearing"), "ground_wind": ("value",),
                 "found": ("east", "north"), "other_landing": ("east", "north", "apogee", "rate")
                 }.get(self.kind, ("value",))
        if self.kind not in KINDS:
            raise ValueError(f"unknown observation '{self.kind}'")
        missing = [name for name in needs if getattr(self, name) is None]
        if missing:
            raise ValueError(f"{NAMES[self.kind].lower()}: give the {' and the '.join(missing)}")


def positions(record, time):
    """(runs, 3): where each run's rocket was at a time."""
    time = float(np.clip(time, SAMPLE_TIMES[0], SAMPLE_TIMES[-1]))
    i = int(np.clip(np.searchsorted(SAMPLE_TIMES, time, side="right") - 1, 0,
                    len(SAMPLE_TIMES) - 2))
    f = (time - SAMPLE_TIMES[i]) / (SAMPLE_TIMES[i + 1] - SAMPLE_TIMES[i])
    track = record["track"]
    return track[:, i] * (1 - f) + track[:, i + 1] * f


def _first_opening(record):
    opened = record["deploy_time"]
    if not opened.shape[1]:
        return np.full(record.runs, np.nan)
    filled = np.where(np.isfinite(opened), opened, np.inf).min(axis=1)
    return np.where(np.isfinite(filled), filled, np.nan)


def drift(record, apogee, rate, main_at=None, main_rate=None):
    """(runs, 2): how far each run's winds would carry something that came down from a height
    at the given rate (with a slower second rate below main_at)."""
    heights = np.linspace(0.0, apogee, 120)
    middle = (heights[:-1] + heights[1:]) / 2
    rates = np.full(len(middle), float(rate))
    if main_at is not None and main_rate:
        rates[middle < main_at] = float(main_rate)
    wind = record["wind"]
    out = np.zeros((record.runs, 2))
    for axis in range(2):
        at = np.stack([np.interp(middle, WIND_HEIGHTS, wind[i, :, axis])
                       for i in range(record.runs)])
        out[:, axis] = (at * (np.diff(heights) / rates)).sum(axis=1)
    return out


def predicted(record, observation):
    """What each run would have given for an observation: a number for each run, or for two
    quantities (runs, 2)."""
    kind, body = observation.kind, observation.body
    if kind == "apogee":
        return record["apogee"].astype(float)
    if kind == "apogee_time":
        return record["apogee_time"].astype(float)
    if kind == "rate_early":
        return record["upper_rate"].astype(float)
    if kind == "rate_late":
        return record["land"][:, 0, 3].astype(float)
    if kind == "landing_time":
        return record["land"][:, body, 2].astype(float)
    if kind == "canopy_time":
        return record["land"][:, 0, 2].astype(float) - _first_opening(record)
    if kind == "lost_sight":
        at = positions(record, observation.time).astype(float)
        east, north = at[:, 0] - (observation.east or 0), at[:, 1] - (observation.north or 0)
        azimuth = np.degrees(np.arctan2(east, north)) % 360
        height = np.degrees(np.arctan2(at[:, 2], np.hypot(east, north)))
        return np.column_stack([azimuth, height])
    if kind == "ground_wind":
        return record["ground_wind"].astype(float)
    if kind == "found":
        return record["land"][:, body, :2].astype(float)
    return drift(record, observation.apogee, observation.rate, observation.main_at,
                 observation.main_rate)


def _turn(a, b):
    """The angle from b to a, between -180 and 180 degrees."""
    return (a - b + 180.0) % 360.0 - 180.0


def misses(record, observation):
    """(runs,): how far each run is from the observation, in standard deviations (for two
    quantities, the root of the sum of their squares), and how many quantities there are."""
    observation.check()
    spread = observation.spread or observation.default_spread()
    value = predicted(record, observation)
    kind = observation.kind
    if kind == "lost_sight":
        parts = [_turn(value[:, 0], observation.bearing) / spread]
        if observation.elevation is not None:
            parts.append((value[:, 1] - observation.elevation) / max(spread * 0.8, 1.0))
    elif kind == "ground_wind":
        parts = [(value[:, 0] - observation.value) / spread]
        if observation.direction is not None and observation.value > 0.5:
            parts.append(_turn(value[:, 1], observation.direction) / 20.0)
    elif kind in ("found", "other_landing"):
        parts = [(value[:, 0] - observation.east) / spread,
                 (value[:, 1] - observation.north) / spread]
    else:
        parts = [(value - observation.value) / spread]
    squared = np.sum(np.square(parts), axis=0)
    return np.sqrt(squared), len(parts)


def score(record, observation):
    """The log of how likely each run makes an observation (to a constant)."""
    away, count = misses(record, observation)
    out = -(NU + count) / 2 * np.log1p(away**2 / NU)
    return np.where(np.isfinite(out), out, OUT)


def weigh(record, observations, prior=None):
    """The weight of every run (run 0 none), adding up to 1. prior holds the weight each run had
    from how it was picked."""
    total = np.zeros(record.runs)
    for observation in observations:
        total += score(record, observation)
    total[0] = -np.inf
    out = np.exp(total - total.max())
    if prior is not None:
        out = out * prior
        out[0] = 0.0
    return out / out.sum()


def worth(weights):
    """The number of equally weighted runs the weights are worth."""
    return float(np.sum(weights) ** 2 / np.sum(np.square(weights)))


def doubts(record, observations):
    """What does not add up: observations no run comes near."""
    out = []
    for observation in observations:
        away = misses(record, observation)[0][1:]
        away = away[np.isfinite(away)]
        if not len(away):
            out.append(f"{NAMES[observation.kind]}: no run of this case could give it. Check the "
                       "part and what is marked on the timeline.")
        elif away.min() > 3.0:
            out.append(f"{NAMES[observation.kind]}: no run comes within three times its "
                       "uncertainty. Check the reading, or what is marked on the timeline.")
    return out


# --- flying more runs near the ones that match -------------------------------------

def _wind_density(s, record, centres, chances, widths):
    """The density the winds of a record's runs have under the prior and under a draw near the
    centres."""
    shift = record["shift"].astype(float)
    turn = record["turn"].astype(float)
    member = record["member"].astype(int)
    members = 1 if s.weather is None else s.weather.members
    sigma = (s.wind_sigma, math.radians(s.wind_dir_sigma))

    def normal(x, width):
        return np.exp(-0.5 * (x / width) ** 2) / (width * math.sqrt(2 * math.pi))

    prior = normal(shift, sigma[0]) * normal(turn, sigma[1]) / members
    near = np.zeros(record.runs)
    for (a, b, m), chance in zip(centres, chances):
        which = 0.9 * (member == m) + 0.1 / members
        near += chance * normal(shift - a, widths[0]) * normal(turn - b, widths[1]) * which
    return prior, near


def more(vehicle, settings, case, record, observations, ground=None, fix=None, bias=None,
         runs=EXTRA, tag=1, progress=None, keep=None):
    """Add runs flown with winds near those of the runs that match, and weigh them all together.
    Returns (record, weights). keep, a list, is given (settings, inputs) of the runs added."""
    weights = weigh(record, observations)
    s = ohduck.search_settings(settings, runs, ground)
    rng = np.random.default_rng([s.seed, 13, tag])
    marks = (np.arange(60) + rng.random(60)) / 60  # pick 60 centres by weight
    picked = np.minimum(np.searchsorted(np.cumsum(weights), marks), record.runs - 1)
    added, turned = (0.0, 0.0) if not bias else (bias[0], math.radians(bias[1]))
    centres = [(float(record["shift"][i]) - added, float(record["turn"][i]) - turned,
                int(record["member"][i])) for i in picked]
    chances = np.full(len(centres), 1.0 / len(centres))
    widths = (0.5 * s.wind_sigma, 0.5 * math.radians(s.wind_dir_sigma))
    inputs = ohduck.draw(vehicle, s, case.marks, case.fall, tag + 50)
    members = 1 if s.weather is None else s.weather.members
    choice = rng.integers(0, len(centres), s.runs + 1)
    for run in range(1, s.runs + 1):
        a, b, m = centres[choice[run]]
        inputs.wind_shift[run] = a + widths[0] * rng.standard_normal()
        inputs.wind_turn[run] = b + widths[1] * rng.standard_normal()
        inputs.member[run] = m if rng.random() < 0.9 else rng.integers(0, members)
    if s.weather is None:
        inputs.wind_speed = np.maximum(s.wind + inputs.wind_shift, 0.0)
        inputs.wind_from = math.radians(s.wind_from) + inputs.wind_turn
    if bias:
        ohduck.apply_bias(inputs, bias)
    if fix is not None:
        inputs.start = ohduck.start_from_fix(s, inputs, *fix)
    extra = ohduck.fly(vehicle, s, inputs, progress)
    if keep is not None:
        keep.append((s, inputs))
    combined = Record.join([record, extra])
    drawn = Record(combined.bodies, dict(combined.data))  # the winds as drawn, without the bias
    drawn.data["shift"] = combined["shift"].astype(float) - added
    drawn.data["turn"] = combined["turn"].astype(float) - turned
    prior, near = _wind_density(s, drawn, centres, chances, widths)
    share = (record.runs - 1) / (record.runs - 1 + runs)
    picked_by = share * prior + (1 - share) * near
    base = np.where(picked_by > 0, prior / np.maximum(picked_by, 1e-300), 0.0)
    base[record.runs] = 0.0  # the extra study's own run 0
    return combined, weigh(combined, observations, base)


# --- which observation would help most ------------------------------------------------

def _area(record, weights, found=()):
    """The 80 % area still to be searched, m²: of the rocket and every other body not found,
    from weighted runs."""
    total = 0.0
    for body in range(len(record.bodies)):
        if body in found:
            continue
        ok, east, north = record.landed(body)
        use = ok & (weights > 0)
        if use.sum() < 3 or weights[use].sum() < 0.05:
            continue
        spread = searchmap.density(east[use].astype(float), north[use].astype(float),
                                   weights[use])
        total += float(np.count_nonzero(spread.z >= spread.levels((0.8,))[0]) * spread.cell**2)
    return total


def _example(record, kind, run, rng, found_body):
    """The observation of a kind that a run would have given, with its uncertainty added."""
    out = Observation(kind, body=found_body if kind == "found" else 0)
    if kind == "lost_sight":
        landing = float(record["land"][run, 0, 2])
        out.time = round(min(float(record["apogee_time"][run]) + 20.0, 0.8 * landing), 0)
        out.east = out.north = 0.0
        seen = predicted(record, out)[run]
        out.bearing, out.elevation = seen[0] + rng.normal(0, 10), seen[1] + rng.normal(0, 8)
        return out
    if kind == "found":
        out.east, out.north = (float(v) for v in record["land"][run, found_body, :2])
        if not np.isfinite(out.east):
            return None
        spread = out.default_spread()
        out.east += rng.normal(0, spread)
        out.north += rng.normal(0, spread)
        return out
    value = predicted(record, out)[run]
    if kind == "ground_wind":
        out.value, out.direction = float(value[0]), float(value[1])
        out.value = max(out.value + rng.normal(0, out.default_spread()), 0.0)
        out.direction = (out.direction + rng.normal(0, 20)) % 360
        return out
    if not np.isfinite(value):
        return None
    out.value = float(value)
    out.value += rng.normal(0, out.default_spread())
    return out


def suggest(record, observations, weights, truths=10, seed=3):
    """The observations not yet made, ranked by how much each would shrink the 80 % areas still
    to be searched, on average over what it might say: finding a part counts only for what it
    tells about the others. Returns (kind, body, expected share of the area left)."""
    given = {(o.kind, o.body if o.kind == "found" else 0) for o in observations}
    found = {o.body for o in observations if o.kind == "found"}
    if _area(record, weights, found) <= 0:
        return []
    rng = np.random.default_rng(seed)
    marks = (np.arange(truths) + 0.5) / truths
    runs = np.minimum(np.searchsorted(np.cumsum(weights), marks), record.runs - 1)
    candidates = [(kind, 0) for kind in ("apogee", "apogee_time", "rate_early", "rate_late",
                                         "landing_time", "lost_sight", "ground_wind")]
    ok = [record.landed(b)[0] for b in range(len(record.bodies))]
    separate = [b for b in range(len(record.bodies)) if (ok[b] & (weights > 0)).sum() > 5]
    if len(separate) > 1:
        candidates += [("found", b) for b in separate[1:]]
    out = []
    for kind, body in candidates:
        if (kind, body) in given:
            continue
        done = found | {body} if kind == "found" else found
        now = _area(record, weights, done)
        if now <= 0:
            continue
        left = []
        for run in runs:
            example = _example(record, kind, int(run), rng, body)
            if example is None:
                continue
            reweighed = weights * np.exp(score(record, example))
            reweighed[0] = 0.0
            if reweighed.sum() <= 0:
                continue
            left.append(_area(record, reweighed / reweighed.sum(), done) / now)
        if left:
            out.append((kind, body, float(np.mean(left))))
    return sorted(out, key=lambda item: item[2])


def best_run(record, weights, spot=None):
    """The run that best matches: the heaviest, and of those as heavy, the one whose rocket came
    down nearest the most likely place."""
    heavy = np.flatnonzero(weights >= weights.max() * 0.9)
    if spot is not None and len(heavy) > 1:
        at = record["land"][heavy, spot.body, :2]
        away = np.hypot(at[:, 0] - spot.mode[0], at[:, 1] - spot.mode[1])
        if np.isfinite(away).any():
            return int(heavy[np.nanargmin(away)])
    return int(heavy[np.argmax(weights[heavy])])


# --- the winds the finds point to -------------------------------------------------------

def wind_learned(record, observations, weights):
    """The correction to the wind that what was found points to, as (m/s, degrees), or None
    where nothing found or seen to land speaks of the wind."""
    if not any(o.kind in ("found", "other_landing") for o in observations):
        return None
    return (float(np.sum(weights * record["shift"])),
            float(np.degrees(np.sum(weights * record["turn"]))))


def _bias_path():
    return os.path.join(safety.config_folder(), "wind_bias.json")


def _bias_key(site):
    return f"{site[0]:.3f},{site[1]:.3f}"


def _read_bias():
    try:
        with open(_bias_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def remember_bias(site, correction, source, when=None):
    """Keep a find's wind correction for a site. source names what it came from; a later one
    of the same source replaces it."""
    if not site or correction is None:
        return
    data = _read_bias()
    entries = [e for e in data.get(_bias_key(site), []) if e.get("source") != source]
    entries.append({"source": source, "shift": round(correction[0], 2),
                    "turn": round(correction[1], 1),
                    "when": when or datetime.date.today().isoformat()})
    data[_bias_key(site)] = entries[-20:]
    try:
        os.makedirs(os.path.dirname(_bias_path()), exist_ok=True)
        with open(_bias_path(), "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=1)
    except OSError:
        pass


def learned_bias(site):
    """(m/s, degrees, number of finds) that past finds at a site point to, or None. The mean,
    held back towards none while there are few."""
    if not site:
        return None
    entries = _read_bias().get(_bias_key(site), [])
    if not entries:
        return None
    count = len(entries)
    hold = count / (count + 2.0)
    return (hold * float(np.mean([e["shift"] for e in entries])),
            hold * float(np.mean([e["turn"] for e in entries])), count)
