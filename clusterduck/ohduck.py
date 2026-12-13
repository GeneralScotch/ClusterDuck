"""OhDuck: the rocket's recovery has gone wrong, so where is it now?

A failure is described by marks on the flight's events (see timeline.py): what did not happen,
what happened at another time or height, what opened damaged, what is not known. This module
turns marks into what the flight engine fixes run by run (flight.Pins, and changes to the drawn
inputs), flies the runs a batch at a time keeping only a slim record of each, and lists the
failure cases a search pack covers.

It is a search aid. It says nothing about whether a failure will happen or whether a flight is
safe.
"""

from __future__ import annotations

import copy
import math
from dataclasses import asdict, dataclass, field, fields, replace

import numpy as np

from . import parallel
from .flight import (AS_DESIGNED, AT_APOGEE, AT_HEIGHT, AT_TIME, NEVER_OPENS, NO_SPLIT,
                     NOSE_FIRST, SPLIT_AT_APOGEE, SPLIT_AT_DEPLOY, SPLIT_AT_TIME, TUMBLING,
                     Pins, Start, ignition_plan)
from .montecarlo import (batch_of, draw_inputs, make_batch, rated_ejection_delays,
                         recovery_metrics)
from .weather import make_field

PLANNED, FAILED, MOVED, DAMAGED, UNKNOWN = "planned", "failed", "moved", "damaged", "unknown"

TIME_SPREAD = 2.0            # s: one standard deviation of a time remembered or read off a video
HEIGHT_SPREAD = (30.0, 0.2)  # m and share of the height, whichever is more, for a height
DRAG_SPREAD = 0.1            # of every canopy's drag
WIND_SPREAD = (1.0, 15.0)    # m/s and degrees round a single forecast or a wind typed in
ENSEMBLE_SPREAD = (0.5, 5.0)  # and round each member of an ensemble
DELAY_SPREAD = 1.0           # s, of the ejection delays where the study gives none
FIX_SPREAD = (10.0, 15.0)    # m across and up, of a GPS fix
APOGEE_FIX_SPEED = 10.0      # m/s the rocket is taken to be falling at, at a fix on the way down
# runs flown together: a batch costs nearly as much for a few runs as for hundreds, so a search
# takes bigger ones than a study (a few hundred MB at this size)
SEARCH_BATCH = 500
# how much detail a search has, from fast (level 1) to detailed: the runs flown as a share of the
# standard ones. More runs give smoother areas and more runs that match what was seen. There is no
# level below the standard: half the runs saves little, a batch costing about the same
DETAIL = (1.0, 2.0, 4.0, 8.0)
STANDARD_DETAIL = 1       # the level with the standard runs

# where a run's rocket is kept at set times, for matching what was seen
SAMPLE_TIMES = np.concatenate([np.arange(0, 60, 1.0), np.arange(60, 300, 3.0),
                               np.arange(300, 1201, 10.0)])
WIND_HEIGHTS = np.array([10, 50, 100, 200, 350, 500, 750, 1000, 1500, 2000, 3000, 4500], float)


@dataclass
class Mark:
    """What differed about one event."""
    state: str = FAILED
    time: float | None = None      # s after launch it happened at, for MOVED
    altitude: float | None = None  # or m above the pad
    at_apogee: bool = False        # or at apogee
    spread: float | None = None    # one standard deviation of time or altitude
    drag: float = 1.0              # share of its drag a device had once open
    takes: str = "either"          # a broken cord: the devices go with the "body", "nose" or "either"

    def to_dict(self):
        return {k: v for k, v in asdict(self).items() if v is not None}

    @classmethod
    def from_dict(cls, values):
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in values.items() if k in known})


@dataclass
class Case:
    """One way the recovery could go wrong."""
    key: str
    name: str
    marks: dict = field(default_factory=dict)  # event key -> Mark
    fall: str = "either"   # with nothing open: "nose" first, "tumble", or either
    covers: list = field(default_factory=list)  # other failures that come to the same thing


def detail_level(detail):
    """A level of detail (DETAIL) as one on offer: the standard one for None or nonsense."""
    try:
        return min(max(int(detail), 1), len(DETAIL))
    except (TypeError, ValueError):
        return STANDARD_DETAIL


def height_spread(altitude):
    return max(HEIGHT_SPREAD[0], HEIGHT_SPREAD[1] * altitude)


def stage_label(vehicle, k):
    """A stage's name, told apart where several are named alike (the copies of a booster set)."""
    stages = vehicle.rocket.stages
    if not stages:
        return "Rocket"
    name = stages[k].name or f"Stage {k + 1}"
    same = [i for i, stage in enumerate(stages) if (stage.name or f"Stage {i + 1}") == name]
    return f"{name} {'ABCDEFGHIJ'[same.index(k) % 10]}" if len(same) > 1 else name


def body_names(vehicle):
    """The bodies a record follows: the rocket, each stage that can leave it, and the nose."""
    first = "Rocket" if vehicle.n_stages == 1 else stage_label(vehicle, 0)
    return (first, *(stage_label(vehicle, k) for k in range(1, vehicle.n_stages)), "Nose cone")


def search_settings(settings, runs, ground=None):
    """The settings of a search: the design's and the day's, with the failures a study would draw
    at random switched off, and the spreads a search cannot do without."""
    ensemble = settings.weather is not None and settings.weather.members > 1
    wind, turn = ENSEMBLE_SPREAD if ensemble else WIND_SPREAD
    delay, units = ((settings.delay_sigma, settings.delay_units) if settings.delay_sigma > 0
                    else (DELAY_SPREAD, "s"))
    return replace(settings, runs=runs, descent=True, ground=ground, keep_flying=True,
                   batch=min(max(settings.batch, runs + 1), SEARCH_BATCH),
                   fail_prob=0.0, force_fail=(), airstart_fail=0.0, charge_fail=0.0,
                   wind_sigma=max(settings.wind_sigma, wind),
                   wind_dir_sigma=max(settings.wind_dir_sigma, turn),
                   delay_sigma=delay, delay_units=units)


# --- marks to inputs ------------------------------------------------------------

_PER_RUN = ("ignition", "lit", "impulse_scale", "burn_scale", "misalign_y", "misalign_z",
            "wind_speed", "wind_from", "wind_shift", "wind_turn", "member", "eject_delay",
            "separation", "scatter")


def draw(vehicle, s, marks, fall="either", tag=0):
    """Inputs for the runs of a search (run 0 is the failure with no scatter): drawn as a study
    draws them, with what the marks say fixed. tag gives each case its own random stream."""
    n, m, stages = s.runs + 1, vehicle.n_motors, vehicle.n_stages
    devices = vehicle.rocket.recovery
    D = len(devices)
    rng = np.random.default_rng([s.seed, 11, tag])

    def happened(mark):
        """Which runs have the failure."""
        if mark.state == FAILED:
            return np.ones(n, bool)
        if mark.state == UNKNOWN:
            out = rng.random(n) < 0.5
            out[0] = False
            return out
        return np.zeros(n, bool)

    def around(value, spread, least=0.0):
        out = value + spread * rng.standard_normal(n)
        out[0] = value
        return np.maximum(out, least)

    unlit = np.zeros((n, m), bool)
    no_charge = np.zeros((n, m), bool)
    stuck = np.zeros((n, stages), bool)
    for key, mark in marks.items():
        kind, _, number = key.partition(":")
        if kind == "ignition":
            unlit[:, int(number) - 1] = happened(mark)
        elif kind == "charge":
            no_charge[:, vehicle.motor_stage == int(number)] = happened(mark)[:, None]
        elif kind == "separation":
            stuck[:, int(number)] = happened(mark)

    inputs = None  # drawn once for each set of motors that did not light
    for combo in np.unique(unlit, axis=0):
        force = tuple(int(j) + 1 for j in np.flatnonzero(combo))
        drawn = draw_inputs(vehicle, replace(s, force_fail=force), no_charge, nominal_fails=True)
        if inputs is None:
            inputs = drawn
            continue
        rows = (unlit == combo).all(axis=1)
        for name in _PER_RUN:
            getattr(inputs, name)[rows] = getattr(drawn, name)[rows]
        inputs.samples = max(inputs.samples, drawn.samples)

    burnout = np.where(inputs.lit, np.nan_to_num(inputs.ignition)
                       + vehicle.burn_time * inputs.burn_scale, np.nan)
    for key, mark in marks.items():
        kind, _, number = key.partition(":")
        if mark.state != MOVED or mark.time is None or kind not in ("charge", "separation"):
            continue
        k = int(number)
        when = around(mark.time, TIME_SPREAD if mark.spread is None else mark.spread)
        if kind == "separation":
            inputs.separation[:, k] = when
            continue
        mine = vehicle.motor_stage == k
        inputs.eject_delay[:, mine] = np.maximum(when[:, None] - burnout[:, mine], 0.0)
        if k > 0 and vehicle.rocket.stages[k].separation == "ejection":
            inputs.separation[:, k] = when + vehicle.rocket.stages[k].separation_delay

    pins = Pins.none(n, D, stages)
    pins.stuck = stuck
    scatter = np.clip(1 + DRAG_SPREAD * rng.standard_normal((n, D)), 0.85, 1.25)
    scatter[0] = 1.0
    pins.drag = scatter
    for j in range(D):
        mark = marks.get(f"deploy:{j}")
        if mark is None:
            continue
        if mark.state in (FAILED, UNKNOWN):
            pins.mode[happened(mark), j] = NEVER_OPENS
            continue
        pins.drag[:, j] *= mark.drag
        if mark.state != MOVED:
            continue
        if mark.at_apogee:
            pins.mode[:, j] = AT_APOGEE
        elif mark.altitude is not None:
            spread = height_spread(mark.altitude) if mark.spread is None else mark.spread
            pins.mode[:, j], pins.value[:, j] = AT_HEIGHT, around(mark.altitude, spread, 1.0)
        elif mark.time is not None:
            spread = TIME_SPREAD if mark.spread is None else mark.spread
            pins.mode[:, j], pins.value[:, j] = AT_TIME, around(mark.time, spread, 0.1)

    # which runs come down from apogee with nothing open because of what failed
    dead = dead_devices(vehicle, inputs, pins)
    main = [j for j, d in enumerate(devices) if d.stage == 0]
    early = [j for j in main if devices[j].deploy_event in ("ejection", "apogee")]
    lost = np.zeros(n, bool)
    if main:
        lost = dead[:, main].all(axis=1)
    if early:
        lost |= dead[:, early].all(axis=1)
    if fall == "either":
        shape = np.where(rng.random(n) < 0.5, NOSE_FIRST, TUMBLING)
        shape[0] = NOSE_FIRST
    else:
        shape = np.full(n, NOSE_FIRST if fall == "nose" else TUMBLING)
    pins.fall = np.where(lost, shape, pins.fall)

    mark = marks.get("cord")
    if mark is not None and mark.state != PLANNED:
        broke = np.ones(n, bool) if mark.state == MOVED else happened(mark)
        how = (SPLIT_AT_APOGEE if mark.at_apogee
               else SPLIT_AT_TIME if mark.time is not None else SPLIT_AT_DEPLOY)
        pins.split = np.where(broke, how, NO_SPLIT)
        if how == SPLIT_AT_DEPLOY and main:  # where nothing opens there is no jerk to wait for
            pins.split[broke & dead[:, main].all(axis=1)] = SPLIT_AT_APOGEE
        if how == SPLIT_AT_TIME:
            pins.split_time = around(mark.time, TIME_SPREAD if mark.spread is None else mark.spread)
        if mark.takes == "either":
            takes = rng.random(n) < 0.5
        else:
            takes = np.full(n, mark.takes == "nose")
        pins.nose_takes = takes[:, None] & np.array([d.stage == 0 for d in devices], bool)[None, :]

    inputs.pins = pins
    return inputs


def dead_devices(vehicle, inputs, pins):
    """(runs, devices): the devices that cannot open, whether fixed so or waiting for a charge
    that does not fire."""
    dead = pins.mode == NEVER_OPENS
    for j, device in enumerate(vehicle.rocket.recovery):
        free = pins.mode[:, j] == AS_DESIGNED
        if device.deploy_event == "never":
            dead[:, j] |= free
        elif device.deploy_event == "ejection":
            mine = vehicle.motor_stage == device.stage
            charged = (inputs.lit[:, mine] & np.isfinite(inputs.eject_delay[:, mine])).any(axis=1)
            dead[:, j] |= free & ~charged
    return dead


# --- flying and the slim record -----------------------------------------------------

@dataclass
class Record:
    """A few numbers of every run, run 0 first: enough to map the landings and to match what was
    seen, in a small fraction of the memory of a study."""
    bodies: tuple   # see body_names
    data: dict      # name -> array with a row for each run

    def __getitem__(self, name):
        return self.data[name]

    @property
    def runs(self):
        return len(self.data["apogee"])

    @classmethod
    def join(cls, parts):
        return cls(parts[0].bodies,
                   {key: np.concatenate([p.data[key] for p in parts]) for key in parts[0].data
                    if all(key in p.data for p in parts)})

    def landed(self, body):
        """Which runs put this body on the ground (run 0 left out), its east and north, m."""
        land = self.data["land"][:, body]
        ok = np.isfinite(land[:, 0]) & np.isfinite(land[:, 1])
        ok[0] = False
        return ok, land[:, 0], land[:, 1]


def _slim(vehicle, s, batch, out):
    _, _, info, track_times, track = out
    B, stages, D = batch.B, vehicle.n_stages, len(batch.devices)
    land = np.full((B, stages + 1, 5), np.nan, np.float32)  # east, north, time, rate, height

    def put(body, east, north, time, rate):
        land[:, body, 0], land[:, body, 1] = east, north
        land[:, body, 2], land[:, body, 3] = time, rate
        height = batch.ground_height(np.nan_to_num(east), np.nan_to_num(north))
        land[:, body, 4] = np.where(np.isfinite(east), height, np.nan)

    put(0, info["land_east"], info["land_north"], info["land_time"], info["land_rate"])
    if "drop_land_east" in info:
        for k in range(1, stages):
            put(k, *(info[f"drop_land_{name}"][:, k - 1]
                     for name in ("east", "north", "time", "rate")))
    if "nose_land_east" in info:
        put(stages, *(info[f"nose_land_{name}"] for name in ("east", "north", "time", "rate")))

    positions = np.full((B, len(SAMPLE_TIMES), 3), np.nan, np.float32)
    upper_rate = np.full(B, np.nan, np.float32)
    for i in range(B):
        ok = np.isfinite(track["east"][i])
        if not ok.any():
            continue
        t = track_times[ok]
        values = [track[name][i][ok] for name in ("east", "north", "altitude")]
        if np.isfinite(land[i, 0, 2]):  # where it lies, from the moment it is down
            before = t < land[i, 0, 2]
            t = np.append(t[before], land[i, 0, 2])
            values = [np.append(v[before], end) for v, end in
                      zip(values, (land[i, 0, 0], land[i, 0, 1], land[i, 0, 4]))]
        for axis, value in enumerate(values):
            positions[i, :, axis] = np.interp(SAMPLE_TIMES, t, value)
        positions[i, SAMPLE_TIMES < t[0], :] = np.nan
        top, apogee = info["apogee_time"][i], info["apogee"][i]
        if np.isfinite(top):
            below = np.flatnonzero((t > top) & (values[2] <= apogee / 2))
            if len(below):
                upper_rate[i] = (apogee - values[2][below[0]]) / (t[below[0]] - top)

    metrics = recovery_metrics(type("flown", (), {"info": info})) if D else {}
    rate_under = np.column_stack([metrics[f"descent_rate_{j + 1}"] for j in range(D)]) if D \
        else np.zeros((B, 0))
    ids = batch.ids
    inputs = batch.inputs
    lit = inputs.lit[ids]
    ignition = np.where(lit, inputs.ignition[ids], np.nan)
    gusts = make_field(s, inputs, ids, gusts=False)
    wind = np.stack([gusts.wind(0.0, np.full(B, height))[:, :2] for height in WIND_HEIGHTS], axis=1)
    speed = np.hypot(wind[:, 0, 0], wind[:, 0, 1])
    source = np.degrees(np.arctan2(-wind[:, 0, 0], -wind[:, 0, 1])) % 360
    charge = np.where(np.isfinite(batch.charge_stage), batch.charge_stage, np.nan)
    sep = info.get("sep_time", np.zeros((B, 0)))
    data = {
        "land": land,
        "track": positions,
        "apogee": info["apogee"],
        "apogee_time": info["apogee_time"],
        "exit_time": info["exit_time"],
        "upper_rate": upper_rate,
        "ignition": ignition,
        "burnout": ignition + vehicle.burn_time * inputs.burn_scale[ids],
        "charge": charge,
        "sep_time": sep,
        "deploy_time": info["deploy_time"],
        "deploy_altitude": info["deploy_altitude"],
        "rate_under": rate_under,
        "wind": np.asarray(wind, np.float32),
        "ground_wind": np.column_stack([speed, source]),
        "shift": np.nan_to_num(inputs.wind_shift[ids]) if inputs.wind_shift is not None else 0 * speed,
        "turn": np.nan_to_num(inputs.wind_turn[ids]) if inputs.wind_turn is not None else 0 * speed,
        "member": np.asarray(inputs.member[ids]),
        "split": batch.split_done.copy(),
        "nose_takes": batch.pins.nose_takes.any(axis=1),
        "fall": batch.fall_mode.copy(),
        "tumbled": batch.tumbled.copy(),
        "timed_out": info["landing"] == 0,  # still in the air at the time limit
    }
    data = {k: np.asarray(v, np.float32 if np.asarray(v).dtype == np.float64 else None)
            for k, v in data.items()}
    return Record(body_names(vehicle), data)


def _fly_batch(vehicle, s, inputs, ids):
    """What a worker does: one batch flown, and slimmed down to what is kept of it."""
    batch = make_batch(vehicle, s, inputs, ids)
    batch.inputs = inputs
    return _slim(vehicle, s, batch, batch.run())


LONG_DESCENT = 4800.0  # s, how long a search follows a slow descent


def fly_all(vehicle, work, progress=None, before=None):
    """The records of several sets of runs, [(settings, inputs), ...], flown together: every batch
    of every set is started at once, in worker processes where there are any, and the records
    are the same whatever the number of workers. progress(done, total) counts all the runs;
    before(i) is called as the records of set i come to be waited for."""
    groups = [[batch_of(s, first) for first in range(0, s.runs + 1, s.batch)] for s, _ in work]
    start = parallel.submit if sum(len(g) for g in groups) > 1 else parallel.here
    pending = [[start(_fly_batch, vehicle, s, inputs, ids) for ids in group]
               for (s, inputs), group in zip(work, groups)]
    total, done, out = sum(s.runs + 1 for s, _ in work), 0, []
    try:
        for i, (group, parts) in enumerate(zip(groups, pending)):
            if before:
                before(i)
            slim = []
            for ids, part in zip(group, parts):
                slim.append(part.result())
                done += len(ids)
                if progress:
                    progress(done, total)
            out.append(Record.join(slim))
    except BaseException:
        for parts in pending:
            parallel.abandon(parts)
        raise
    # a main that opened at apogee on a high flight can take longer to come down than a study
    # allows; a search has to know where it lands, so such a set is flown again, for longer
    for i, (s, inputs) in enumerate(work):
        if s.descent_max_time < LONG_DESCENT and out[i].data["timed_out"].any():
            out[i] = fly_all(vehicle, [(replace(s, descent_max_time=LONG_DESCENT), inputs)])[0]
    return out


def fly(vehicle, s, inputs, progress=None):
    """Fly the runs a batch at a time and keep the slim record of them."""
    return fly_all(vehicle, [(s, inputs)], progress)[0]


def apply_bias(inputs, bias):
    """Add a correction to every run's wind: (m/s, degrees), as learned from past finds."""
    shift, turn = float(bias[0]), math.radians(float(bias[1]))
    inputs.wind_shift = inputs.wind_shift + shift
    inputs.wind_turn = inputs.wind_turn + turn
    inputs.wind_speed = np.maximum(inputs.wind_speed + shift, 0.0)
    inputs.wind_from = inputs.wind_from + turn


def study(vehicle, settings, case, runs, ground=None, fix=None, tag=0, progress=None, bias=None):
    """The record of one failure case. fix is (east, north, height, time) of the last known
    position, where there is one: the flights are then taken up from there. bias corrects the
    wind (see apply_bias)."""
    s, inputs = prepare(vehicle, settings, case, runs, ground, fix, tag, bias)
    return fly(vehicle, s, inputs, progress)


def prepare(vehicle, settings, case, runs, ground=None, fix=None, tag=0, bias=None):
    """The settings and inputs study() flies, for flying any one of its runs again."""
    s = search_settings(settings, runs, ground)
    inputs = draw(vehicle, s, case.marks, case.fall, tag)
    if bias:
        apply_bias(inputs, bias)
    if fix is not None:
        inputs.start = start_from_fix(s, inputs, *fix)
    return s, inputs


def start_from_fix(s, inputs, east, north, height, time):
    """Flights taken up from where the rocket was last known to be: it moves with the wind there,
    and comes down (the point it is flown as soon finds its own falling speed)."""
    n = s.runs + 1
    rng = np.random.default_rng([s.seed, 12])
    noise = rng.standard_normal((n, 3))
    noise[0] = 0.0
    pos = np.array([east, north, height]) + noise * (FIX_SPREAD[0], FIX_SPREAD[0], FIX_SPREAD[1])
    if s.ground is not None:
        pos[:, 2] = np.maximum(pos[:, 2], np.asarray(s.ground.height(pos[:, 0], pos[:, 1])) + 1.0)
    else:
        pos[:, 2] = np.maximum(pos[:, 2], 1.0)
    wind = make_field(s, inputs, np.arange(n), gusts=False).wind(time, pos[:, 2])
    vel = wind.copy()
    vel[:, 2] = -APOGEE_FIX_SPEED
    return Start(float(time), pos, vel)


# --- the cases a design can have --------------------------------------------------------

def _waits_for_charge(vehicle, stage):
    """What waits for a stage's ejection charge: devices, its separation, motors above it."""
    devices = [j for j, d in enumerate(vehicle.rocket.recovery)
               if d.stage == stage and d.deploy_event == "ejection"]
    separates = stage > 0 and vehicle.rocket.stages[stage].separation == "ejection"
    kind = ignition_plan(vehicle)[0]
    lights = stage > 0 and any(kind[j] == 1 and vehicle.motor_stage[j] == vehicle.stage_parent[stage]
                               for j in range(vehicle.n_motors))
    return devices, separates, lights


def cases(vehicle):
    """Every way the design's recovery could fail, from the links between its events."""
    devices = vehicle.rocket.recovery
    many = vehicle.n_stages > 1
    rated = rated_ejection_delays(vehicle)
    found = []
    everything = {f"deploy:{j}": Mark(FAILED) for j in range(len(devices))}
    ballistic = [Case("ballistic-nose", "Nothing opened: falls nose first", dict(everything), "nose"),
                 Case("ballistic-tumble", "Nothing opened: tumbles", dict(everything), "tumble")]
    covered = []  # failures that leave nothing to open: the ballistic fall under other names

    def add(case, kills):
        if devices and len(kills) == len(devices):
            covered.append(case.name)
        else:
            found.append(case)

    for s in range(vehicle.n_stages):
        waiting, separates, lights = _waits_for_charge(vehicle, s)
        if not np.isfinite(rated[vehicle.motor_stage == s]).any():
            continue
        if waiting or separates or lights:
            name = f"{stage_label(vehicle, s)}: ejection charge" if many else "Ejection charge"
            add(Case(f"charge-{s}", f"{name} did not fire", {f"charge:{s}": Mark(FAILED)}),
                waiting if not (separates or lights) else [])
    for j, device in enumerate(devices):
        if device.deploy_event == "never":
            continue
        add(Case(f"device-{j}", f"{device.name} did not open", {f"deploy:{j}": Mark(FAILED)}), [j])
    for j, device in enumerate(devices):
        if device.deploy_event == "altitude":
            found.append(Case(f"early-{j}", f"{device.name} opened at apogee",
                              {f"deploy:{j}": Mark(MOVED, at_apogee=True)}))
    for k in range(1, vehicle.n_stages):
        if vehicle.rocket.stages[k].separation != "never":
            found.append(Case(f"stage-{k}", f"{stage_label(vehicle, k)} did not separate",
                              {f"separation:{k}": Mark(FAILED)}))
    if devices:
        found.append(Case("cord", "Shock cord broke", {"cord": Mark(FAILED)}))
        for case in ballistic:
            case.covers = list(covered)
    return [Case("planned", "As planned")] + found + (ballistic if devices else [])


# --- the wind fallback --------------------------------------------------------------------

def fly_cases(vehicle, settings, cases, each, ground=None, bias=None, progress=None):
    """A record for each case, of its run with no scatter and then each random ones, all flown
    together so that they cost little more than the largest. The cases share their random draws,
    so that they differ by what failed and not by luck."""
    s = search_settings(settings, each, ground)
    parts = [draw(vehicle, s, case.marks, case.fall, 1) for case in cases]
    if bias:
        for inputs in parts:
            apply_bias(inputs, bias)
    inputs = _join(parts)
    record = fly(vehicle, replace(s, runs=len(inputs.lit) - 1, batch=SEARCH_BATCH), inputs,
                 progress)
    block = each + 1
    return [Record(record.bodies, {k: v[i * block:(i + 1) * block] for k, v in record.data.items()})
            for i in range(len(cases))]


def aloft_factor(apogee):
    """How much stronger than at 10 m the wind is on average up to apogee, with the usual growth
    of wind with height (the one-seventh power law, up to 500 m)."""
    heights = np.linspace(10.0, max(apogee, 20.0), 200)
    return float(np.mean((np.minimum(heights, 500.0) / 10.0) ** (1 / 7)))


def variants(vehicle, settings, case):
    """A case that holds two quite different outcomes, as the two cases it holds: falling nose
    first or tumbling, and the devices going with the body or the nose when the cord breaks."""
    cord = case.marks.get("cord")
    if cord is not None and cord.takes == "either" and vehicle.rocket.recovery:
        return [replace(case, name=f"{case.name}, parachutes {words}",
                        marks={**case.marks, "cord": replace(cord, takes=takes)})
                for takes, words in (("body", "stay with the body"), ("nose", "go with the nose"))]
    if case.fall == "either":
        fall = draw(vehicle, search_settings(settings, 20), case.marks, case.fall).pins.fall
        if fall.any():
            return [replace(case, name=f"{case.name}, {words}", fall=shape) for shape, words
                    in (("nose", "falling nose first"), ("tumble", "tumbling"))]
    return [case]


def drift_runs(speeds, each):
    """The runs drift_fallback flies for one case."""
    return len(speeds) * (each + 1)


def _rows(inputs, rows):
    """The inputs of the runs picked, in the order picked (a run may be picked again)."""
    out = copy.copy(inputs)
    for name in _PER_RUN:
        setattr(out, name, getattr(inputs, name)[rows])
    out.pins = inputs.pins.rows(rows)
    return out


def _join(parts):
    """The inputs of several cases as one, to be flown together, run after run."""
    out = copy.copy(parts[0])
    for name in _PER_RUN:
        setattr(out, name, np.concatenate([getattr(p, name) for p in parts]))
    out.pins = Pins(*(np.concatenate([getattr(p.pins, f.name) for p in parts])
                      for f in fields(Pins)))
    out.samples = max(p.samples for p in parts)
    return out


def drift_fallback(vehicle, settings, cases, apogee, speeds=(2.0, 5.0, 8.0, 11.0), each=24,
                   progress=None):
    """For a wind measured at the ground: how far downwind each body of each case comes down.
    Flown with one wind at every height, the ground wind scaled up by aloft_factor, so it needs
    no forecast, and with the same random draws at every speed, so that the speeds can be told
    apart. All of it is flown together. Returns for each case
    {body: [(speed, median, 10th, 90th), ...]}, distances in m."""
    factor = aloft_factor(apogee)
    s = search_settings(replace(settings, weather=None, turbulence=0.0, wind=5.0), each, None)
    # no thrust noise either: it is drawn by a run's number, so would differ from speed to speed
    s = replace(s, wind_sigma=0.0, wind_dir_sigma=0.0, noise_sigma=0.0)
    if s.rail_into_wind:  # a rail set to launch into wind leans into this one, from the west
        s = replace(s, rail_azimuth=270.0)
    block = each + 1  # for one speed of one case: its first run has no scatter and is not counted
    parts = []
    for i, case in enumerate(cases):
        inputs = _rows(draw(vehicle, s, case.marks, case.fall, 100 + i),
                       np.tile(np.arange(block), len(speeds)))
        inputs.wind_speed = np.repeat(np.asarray(speeds, float) * factor, block)
        inputs.wind_from = np.full(len(speeds) * block, math.radians(270.0))  # downwind is east
        parts.append(inputs)
    inputs = _join(parts)
    record = fly(vehicle, replace(s, runs=len(inputs.lit) - 1, batch=SEARCH_BATCH), inputs,
                 progress)
    out = []
    for i in range(len(cases)):
        drift = {}
        for k, speed in enumerate(speeds):
            first = (i * len(speeds) + k) * block + 1
            for body, name in enumerate(record.bodies):
                east, north = record["land"][first:first + each, body, :2].T.astype(float)
                ok = np.isfinite(east) & np.isfinite(north)
                if not ok.any():
                    continue
                far = np.hypot(east[ok], north[ok]) * np.sign(east[ok] + 1e-9)
                drift.setdefault(name, []).append(
                    (float(speed), float(np.median(far)), float(np.percentile(far, 10)),
                     float(np.percentile(far, 90))))
        out.append(drift)
    return out
