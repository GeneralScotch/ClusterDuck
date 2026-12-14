"""Random inputs, noisy thrust histories, batch execution and per-run metrics."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import numpy as np

from . import parallel
from .flight import BELOW_BURNOUT, NEVER, OWN_BURNOUT, PAD, Batch, ignition_plan
from .weather import correlated_noise, make_field, reference_wind

IGNITION_DISTRIBUTIONS = ("normal", "uniform", "exponential", "lognormal")
DELAY_DISTRIBUTIONS = ("normal", "uniform", "lognormal")


@dataclass
class Settings:
    runs: int = 300
    seed: int = 1
    # ignition
    ignition_sigma: float = 0.05  # s (standard deviation, window width or scale)
    ignition_dist: str = "normal"
    fail_prob: float = 0.0
    force_fail: tuple = ()  # motor numbers (1-based) that never light, run 0 excepted
    # air-starts and staging: motors that wait for an event (a lower stage burning out or firing
    # its charge) rather than the pad. None = as for the pad.
    airstart_sigma: float | None = None  # s, scatter of the delay from the event to ignition
    airstart_fail: float | None = None  # chance that such a motor does not light
    airstart_max_tilt: float = 0.0  # deg: such a motor is not lit if the rocket is tilted more; 0 = off
    separation_sigma: float = 0.0  # s, scatter of the delay from a stage's event to its separation
    # thrust
    impulse_sigma: float = 0.03
    burn_sigma: float = 0.03
    noise_sigma: float = 0.05
    noise_tau: float = 0.03  # s, correlation time of the thrust noise
    misalign_deg: float = 0.0
    # run-to-run uncertainty of the model itself, 1 standard deviation; 0 = none
    drag_sigma: float = 0.0  # share of the drag coefficient
    normal_sigma: float = 0.0  # share of the normal force, which steadies and turns the rocket
    mass_sigma: float = 0.0  # share of the mass without motors
    cg_sigma: float = 0.0  # m, of the CG without motors
    density_sigma: float = 0.0  # share of the air density
    rail_sigma: float = 0.0  # deg, of the rail angle
    chute_sigma: float = 0.0  # share of every parachute's and streamer's drag
    # environment and launch
    wind: float = 2.0
    wind_from: float = 270.0  # degrees clockwise from north
    wind_sigma: float = 0.0
    wind_dir_sigma: float = 0.0
    turbulence: float = 0.0  # gust standard deviation / mean wind
    weather: object = None  # weather.Multilayer or weather.Advanced; None = basic
    steady_weather: bool = False  # no gusts, and every run flies the first ensemble member
    altitude: float = 0.0
    site: tuple | None = None  # (latitude, longitude) of the pad, for the landing map
    ground: object = None  # terrain with height(east, north) to land on; None: flat at the pad
    rail_length: float = 1.0
    rail_travel: float | None = None  # guided distance; None = rail length less the lug position
    rail_angle: float = 0.0
    rail_azimuth: float = 0.0
    roll: float = 0.0
    # numerics and reporting
    dt_burn: float = 0.002
    dt_coast: float = 0.01
    record_dt: float = 0.01
    max_time: float = 120.0  # s, limit of a study that stops at apogee
    # recovery and descent
    descent: bool = False  # fly on past apogee, deploy the recovery devices and land
    keep_flying: bool = False  # fly on past a deployment under thrust, where OpenRocket stops
    descent_max_time: float = 1200.0  # s, limit of a study that lands (OpenRocket's default)
    dt_descent: float = 0.1  # s, longest step once every run is under a canopy
    track_dt: float = 0.5  # s, how often the whole flight is recorded
    delay_sigma: float = 0.0  # ejection delay scatter, s or % of the rated delay
    delay_units: str = "s"  # "s" or "pct"
    delay_dist: str = "normal"
    charge_fail: float = 0.0  # chance that a motor's ejection charge does not fire
    rail_into_wind: bool = False  # rail_azimuth was set from the wind at the pad
    base_drag_cut: bool = False  # less base drag while motors burn, which OpenRocket does not do
    airframe_drag: bool = False  # the airframe's drag under a canopy, which OpenRocket leaves out
    batch: int = 250
    aoa_limit: float = 10.0
    aoa_min_speed: float = 10.0

    @property
    def time_limit(self):
        return self.descent_max_time if self.descent else self.max_time


@dataclass
class Inputs:
    ignition: np.ndarray  # (runs, motors) s, NaN if the motor never lights
    lit: np.ndarray
    impulse_scale: np.ndarray
    burn_scale: np.ndarray
    misalign_y: np.ndarray  # radians
    misalign_z: np.ndarray
    wind_speed: np.ndarray
    wind_from: np.ndarray  # radians
    samples: int = 0  # length of the thrust time grid
    wind_shift: np.ndarray = None  # m/s added to every height of the run's weather
    wind_turn: np.ndarray = None  # radians the run's wind is turned by
    member: np.ndarray = None  # which ensemble member the run flies
    eject_delay: np.ndarray = None  # (runs, motors) s after burnout; NaN = no charge fires
    separation: np.ndarray = None  # (runs, stages) s a stage leaves the one above; NaN = never,
    # or when it is found in flight (apogee, altitude); stage 0 has none
    chained: np.ndarray = None  # (motors,) lit by an event of another stage, not by the pad
    pins: object = None  # flight.Pins: failures fixed run by run
    scatter: np.ndarray = None  # (runs, SCATTER columns) of the model's uncertainty
    start: object = None  # flight.Start: flights taken up part way


@dataclass
class ThrustTable:
    dt: float
    thrust: np.ndarray  # (samples, runs, motors)
    fraction: np.ndarray  # propellant remaining
    mdot: np.ndarray


def _jitter(dist, sigma, z, u):
    if dist == "uniform":
        return sigma * u
    if dist == "exponential":
        return -sigma * np.log1p(-u)
    if dist == "lognormal":
        return sigma * np.exp(0.8 * z)
    return sigma * z


def resolve_chain(vehicle, plan, ignition, lit, burn, eject_delay, jitter, survive, force=(),
                  spare=1):
    """Ignition and separation times of motors and stages that wait for events.

    ignition and lit hold the pad motors' values on entry; they are filled in for the others,
    stage by stage from the bottom of the rocket, each from the real burnout of the stage below
    in that run. A stage's burnout is when its last lit motor finishes and its ejection charge
    when its first charge fires. Returns the stage events: burnout, ejection charge and first
    ignition of each stage, in s with NaN where they never happen."""
    kind, delay = plan
    n, stages = ignition.shape[0], vehicle.n_stages
    burnout = np.full((n, stages), np.nan)
    ejection = np.full((n, stages), np.nan)
    first = np.full((n, stages), np.nan)
    stage = vehicle.motor_stage
    for s in range(stages - 1, -1, -1):
        mine = np.flatnonzero(stage == s)
        if not len(mine):
            continue
        end = np.where(lit[:, mine], ignition[:, mine] + vehicle.burn_time[mine] * burn[:, mine],
                       np.nan)
        pad_end = np.where(kind[mine] == PAD, end, np.nan)
        own = np.fmax.reduce(pad_end, axis=1)
        for j in mine:
            if kind[j] == PAD:
                continue
            if kind[j] == NEVER:
                trigger = np.full(n, np.nan)
            elif kind[j] == OWN_BURNOUT:
                trigger = own
            else:  # the first event of the stages that hang from this one
                below = [c for c in range(s + 1, stages) if vehicle.stage_parent[c] == s]
                events = burnout if kind[j] == BELOW_BURNOUT else ejection
                trigger = (np.fmin.reduce(events[:, below], axis=1) if below
                           else np.full(n, np.nan))
            ok = np.isfinite(trigger) & survive[:, j]
            if j + 1 in force:
                ok[spare:] = False  # run 0 is the nominal flight
            when = trigger + np.maximum(delay[j] + jitter[:, j], 0.0)
            lit[:, j] = ok
            ignition[:, j] = np.where(ok, when, np.nan)
        end = np.where(lit[:, mine], ignition[:, mine] + vehicle.burn_time[mine] * burn[:, mine],
                       np.nan)
        charge = end + eject_delay[:, mine]
        burnout[:, s] = np.fmax.reduce(end, axis=1)
        ejection[:, s] = np.fmin.reduce(charge, axis=1)
        first[:, s] = np.fmin.reduce(np.where(lit[:, mine], ignition[:, mine], np.nan), axis=1)
    return burnout, ejection, first


def separation_times(vehicle, events, extra):
    """When each stage leaves the stage above it, (runs, stages), from the events of the stages.
    extra is the scatter of the delay, s, of the same shape. NaN where it never happens or is
    only found in flight."""
    burnout, ejection, first = events
    out = np.full(burnout.shape, np.nan)
    for k in range(1, vehicle.n_stages):
        stage = vehicle.rocket.stages[k]
        base = {"launch": np.zeros(len(out)), "ignition": first[:, k], "burnout": burnout[:, k],
                "ejection": ejection[:, k],
                "upperignition": first[:, vehicle.stage_parent[k]]}.get(stage.separation)
        if base is not None:
            out[:, k] = base + np.maximum(stage.separation_delay + extra[:, k], 0.0)
    return out


def nominal_ignition(vehicle):
    """Scheduled ignition time of every motor and whether it is ever commanded."""
    plan = ignition_plan(vehicle)
    kind, delay = plan
    m = vehicle.n_motors
    ignition = np.where(kind == PAD, delay, np.nan)[None, :]
    lit = (kind == PAD)[None, :]
    resolve_chain(vehicle, plan, ignition, lit, np.ones((1, m)),
                  rated_ejection_delays(vehicle)[None, :], np.zeros((1, m)), np.ones((1, m), bool))
    return np.nan_to_num(ignition[0]), lit[0].copy()


MODEL_SIGMAS = ("drag_sigma", "normal_sigma", "mass_sigma", "cg_sigma", "density_sigma",
                "rail_sigma", "chute_sigma")  # the settings of the model's own uncertainty

# the columns of Inputs.scatter and what leaves a run unchanged
SCATTER = ("drag", "normal", "mass", "cg", "density", "rail", "chute")
NEUTRAL = np.array([1.0, 1.0, 1.0, 0.0, 1.0, 0.0, 1.0])


def draw_scatter(s, n):
    """The model's uncertainty, one row a run; run 0 has none. Its own random stream, so studies
    without it fly exactly as before."""
    out = np.tile(NEUTRAL, (n, 1))
    sigma = np.array([s.drag_sigma, s.normal_sigma, s.mass_sigma, s.cg_sigma, s.density_sigma,
                      math.radians(s.rail_sigma), s.chute_sigma])
    if not sigma.any():
        return out
    for run in range(1, n):
        out[run] += sigma * np.random.default_rng([s.seed, 8, run]).standard_normal(len(SCATTER))
    shares = [0, 1, 2, 4, 6]
    out[:, shares] = np.maximum(out[:, shares], 0.2)  # no run has a force or a mass near nothing
    return out


def draw_inputs(vehicle, s, no_charge=None, nominal_fails=False):
    """Random inputs for run 0 (the nominal baseline) plus s.runs Monte Carlo runs. no_charge,
    where given, marks as (runs, motors) the ejection charges that do not fire. With
    nominal_fails the motors of s.force_fail stay unlit in run 0 as well."""
    n, m = s.runs + 1, vehicle.n_motors
    plan = ignition_plan(vehicle)
    kind, delay = plan
    pad = kind == PAD
    commanded = kind != NEVER
    ignition = np.full((n, m), np.nan)
    lit = np.zeros((n, m), bool)
    impulse = np.ones((n, m))
    burn = np.ones((n, m))
    mis_y, mis_z = np.zeros((n, m)), np.zeros((n, m))
    wind = np.full(n, s.wind, dtype=float)
    wind_from = np.full(n, math.radians(s.wind_from))
    shift, turn = np.zeros(n), np.zeros(n)
    members = 1 if s.weather is None or s.steady_weather else s.weather.members
    member = np.arange(n) % members  # run 0 flies the first member, the control forecast
    ignition[0, pad] = delay[pad]
    lit[0] = pad
    # what the motors that wait for an event draw: the pad's own draws, scaled differently
    air_sigma = s.ignition_sigma if s.airstart_sigma is None else s.airstart_sigma
    air_fail = s.fail_prob if s.airstart_fail is None else s.airstart_fail
    air_jitter = np.zeros((n, m))
    survive = np.ones((n, m), bool)
    separation_jitter = np.zeros((n, vehicle.n_stages))
    for run in range(1, n):
        # One stream per run, so run k is the same whatever the number of runs or the sigmas.
        rng = np.random.default_rng([s.seed, 0, run])
        z_ign = rng.standard_normal(m)
        u_ign = rng.random(m)
        u_fail = rng.random(m)
        z_imp, z_burn, z_my, z_mz = (rng.standard_normal(m) for _ in range(4))
        z_wind, z_dir = rng.standard_normal(2)
        jitter = _jitter(s.ignition_dist, s.ignition_sigma, z_ign, u_ign)
        air_jitter[run] = _jitter(s.ignition_dist, air_sigma, z_ign, u_ign)
        survive[run] = u_fail >= air_fail
        lit[run] = pad & (u_fail >= s.fail_prob)
        for number in s.force_fail:
            lit[run, number - 1] = False
        times = delay + jitter
        if lit[run].any():
            # Time zero is the moment the first of the earliest scheduled motors lights.
            earliest = delay[lit[run]].min()
            first = lit[run] & np.isclose(delay, earliest)
            times = times - (times[first].min() - earliest)
        ignition[run] = np.where(pad, np.maximum(times, 0.0), np.nan)
        impulse[run] = np.clip(1 + s.impulse_sigma * z_imp, 0.5, 1.5)
        burn[run] = np.clip(1 + s.burn_sigma * z_burn, 0.5, 1.5)
        mis_y[run] = math.radians(s.misalign_deg) * z_my
        mis_z[run] = math.radians(s.misalign_deg) * z_mz
        wind[run] = max(s.wind + s.wind_sigma * z_wind, 0.0)
        wind_from[run] = math.radians(s.wind_from + s.wind_dir_sigma * z_dir)
        shift[run] = s.wind_sigma * z_wind
        turn[run] = math.radians(s.wind_dir_sigma * z_dir)
        if s.separation_sigma > 0:
            separation_jitter[run] = s.separation_sigma * np.random.default_rng(
                [s.seed, 7, run]).standard_normal(vehicle.n_stages)
    if nominal_fails:
        for number in s.force_fail:
            lit[0, number - 1] = False
    ignition = np.where(lit, ignition, np.nan)
    eject_delay = draw_ejection_delays(vehicle, s, n)
    if no_charge is not None:  # before the chain: nothing that waits for the charge happens
        eject_delay[no_charge] = np.nan
    events = resolve_chain(vehicle, plan, ignition, lit, burn, eject_delay, air_jitter,
                           survive & commanded, tuple(s.force_fail),
                           spare=0 if nominal_fails else 1)
    separation = separation_times(vehicle, events, separation_jitter)
    ends = np.where(lit, np.nan_to_num(ignition) + vehicle.burn_time * burn, 0.0)
    samples = int(math.ceil(ends.max() / s.dt_burn)) + 2
    inputs = Inputs(ignition, lit, impulse, burn, mis_y, mis_z, wind, wind_from, samples,
                    shift, turn, member, eject_delay, separation, kind != PAD,
                    scatter=draw_scatter(s, n))
    if s.weather is not None:  # report each run's wind just above the site
        inputs.wind_speed, inputs.wind_from = reference_wind(s, inputs)
    return inputs


def rated_ejection_delays(vehicle):
    """Each motor's rated ejection delay, NaN where it is plugged."""
    return np.array([np.nan if slot.ejection_delay is None else slot.ejection_delay
                     for slot in vehicle.rocket.slots], dtype=float)


def draw_ejection_delays(vehicle, s, n):
    """(runs, motors) ejection delays: the rated ones scattered, NaN where no charge fires.
    Its own random stream, so studies without it fly exactly as before."""
    rated = rated_ejection_delays(vehicle)
    m = len(rated)
    out = np.tile(rated, (n, 1))
    has = np.isfinite(rated)
    nominal = np.where(has, rated, 0.0)
    scale = (s.delay_sigma / 100 * nominal if s.delay_units == "pct"
             else np.full(m, s.delay_sigma))
    for run in range(1, n):
        rng = np.random.default_rng([s.seed, 6, run])
        z, u, u_fail = rng.standard_normal(m), rng.random(m), rng.random(m)
        if s.delay_dist == "uniform":
            delay = nominal + scale * (2 * u - 1)
        elif s.delay_dist == "lognormal":
            # the median stays at the rated delay; the spread is about the scatter
            ratio = np.where(nominal > 0, scale / np.where(nominal > 0, nominal, 1.0), 0.0)
            delay = nominal * np.exp(ratio * z)
        else:
            delay = nominal + scale * z
        out[run] = np.where(has & (u_fail >= s.charge_fail), np.maximum(delay, 0.0), np.nan)
    return out


def build_thrust_table(vehicle, inputs, s, run_ids):
    dt, n = s.dt_burn, inputs.samples
    t = np.arange(n) * dt
    B, m = len(run_ids), vehicle.n_motors
    thrust = np.zeros((n, B, m))
    for b, run in enumerate(run_ids):
        for j, curve in enumerate(vehicle.curves):
            if inputs.lit[run, j]:
                tau = (t - inputs.ignition[run, j]) / inputs.burn_scale[run, j]
                scale = inputs.impulse_scale[run, j] / inputs.burn_scale[run, j]
                thrust[:, b, j] = np.interp(tau, curve.t, curve.f, left=0.0, right=0.0) * scale
    if s.noise_sigma > 0:
        white = np.stack([np.random.default_rng([s.seed, 1, int(run)]).standard_normal((n, m))
                          for run in run_ids], axis=1)
        noise = correlated_noise(white, dt, s.noise_tau)
        noise[:, np.asarray(run_ids) == 0, :] = 0.0
        thrust *= np.clip(1 + s.noise_sigma * noise, 0.0, None)
    used = np.zeros_like(thrust)
    used[1:] = np.cumsum(0.5 * (thrust[1:] + thrust[:-1]), axis=0) * dt
    total = np.where(used[-1] > 0, used[-1], 1.0)
    return ThrustTable(dt, thrust, 1 - used / total, vehicle.prop_mass * thrust / total)


@dataclass
class Study:
    settings: Settings
    inputs: Inputs
    times: np.ndarray
    records: dict  # name -> (runs, times)
    info: dict  # name -> (runs,)
    metrics: dict = field(default_factory=dict)
    track_times: np.ndarray = None  # the whole flight, every track_dt, when it lands
    track: dict = None  # name -> (runs, track_times)


def batch_of(s, run):
    """The numbers of the runs a study flies together with run: its batch."""
    start = run // s.batch * s.batch
    return np.arange(start, min(start + s.batch, s.runs + 1))


def make_batch(vehicle, s, inputs, ids):
    """Those runs, ready to fly."""
    table = build_thrust_table(vehicle, inputs, s, ids)
    return Batch(vehicle, inputs, table, make_field(s, inputs, ids), s, ids)


def _fly_batch(vehicle, s, inputs, ids):
    """What a worker does: one batch, flown from start to finish."""
    return make_batch(vehicle, s, inputs, ids).run()


class PendingStudy:
    """A study whose batches have been started, in worker processes where there are any. The
    batches are the same whatever the number of workers, so the answer is too."""

    def __init__(self, vehicle, s, spread=True):
        """spread: whether the batches may go to workers; a lone batch that is waited for at
        once has nothing to run beside, so is better flown here."""
        self.s = s
        self.inputs = draw_inputs(vehicle, s)
        self.ids = [batch_of(s, start) for start in range(0, s.runs + 1, s.batch)]
        start = parallel.submit if spread else parallel.here
        self.parts = [start(_fly_batch, vehicle, s, self.inputs, ids) for ids in self.ids]

    def result(self, progress=None):
        """The study, once every batch is in; progress(done, total) counts the runs as the batches
        come in, in order."""
        total, parts = self.s.runs + 1, []
        try:
            for ids, part in zip(self.ids, self.parts):
                parts.append(part.result())
                if progress:
                    progress(int(ids[-1]) + 1, total)
        except BaseException:
            parallel.abandon(self.parts)
            raise

        def joined(index, data_index):
            longest = max(parts, key=lambda p: len(p[index]))[index]
            out = {}
            for key in parts[0][data_index]:
                out[key] = np.concatenate(
                    [np.pad(p[data_index][key], ((0, 0), (0, len(longest) - len(p[index]))),
                            constant_values=np.nan) for p in parts], axis=0)
            return longest, out

        s = self.s
        longest, records = joined(0, 1)
        info = {key: np.concatenate([p[2][key] for p in parts]) for key in parts[0][2]}
        study = Study(s, self.inputs, longest, records, info)
        if s.descent:
            study.track_times, study.track = joined(3, 4)
        study.metrics = compute_metrics(study)
        return study


def run_study(vehicle, s, progress=None):
    return PendingStudy(vehicle, s, spread=s.runs + 1 > s.batch).result(progress)


def _max(data, mask):
    return np.fmax.reduce(np.where(mask, data, np.nan), axis=1)


def _min(data, mask):
    return np.fmin.reduce(np.where(mask, data, np.nan), axis=1)


def compute_metrics(study):
    s, t, rec, info, inp = study.settings, study.times, study.records, study.info, study.inputs
    n = len(info["status"])
    exit_time = np.nan_to_num(info["exit_time"], nan=np.inf)
    free = t[None, :] >= exit_time[:, None]
    boost = free & (t[None, :] <= info["burn_end"][:, None] + 0.5)

    burnout_tilt = np.full(n, np.nan)
    for i in range(n):
        valid = np.flatnonzero(np.isfinite(rec["tilt"][i]))
        if len(valid) and np.isfinite(info["exit_time"][i]):
            k = min(np.searchsorted(t, info["burn_end"][i]), valid[-1])
            burnout_tilt[i] = rec["tilt"][i, k]

    moment_y = np.where(free, np.nan_to_num(rec["moment_y"]), 0.0)
    moment_z = np.where(free, np.nan_to_num(rec["moment_z"]), 0.0)
    # the spread of ignition is the pad's; motors that wait for an event are timed from it
    pad = ~inp.chained if inp.chained is not None else np.ones(inp.lit.shape[1], bool)
    ignition = np.where(inp.lit & pad, inp.ignition, np.nan)
    spread = np.fmax.reduce(ignition, axis=1) - np.fmin.reduce(ignition, axis=1)
    impulse = np.where(inp.lit, inp.impulse_scale * 1.0, np.nan)
    flew = np.isfinite(info["exit_time"])

    # While the rail holds the rocket, thrust moments cannot turn it, so everything about
    # twisting is measured from the moment of release. Moments carried by the rail are kept
    # separately.
    releasing = (free & (t[None, :] <= exit_time[:, None] + 0.5)
                 & np.isfinite(rec["cot_offset"]))
    weight = np.where(releasing, rec["thrust"], 0.0)
    total = weight.sum(axis=1)
    release_offset = np.where(total > 0, (weight * np.nan_to_num(rec["cot_offset"])).sum(axis=1)
                              / np.where(total > 0, total, 1.0), np.nan)

    ensemble = {}
    if s.weather is not None and s.weather.members > 1:
        ensemble["weather_member"] = inp.member.astype(float)

    return {
        **ensemble,
        "ignition_spread": spread,
        "failed_motors": (~inp.lit).sum(axis=1),
        "impulse_imbalance": np.nan_to_num(np.fmax.reduce(impulse, axis=1) - np.fmin.reduce(impulse, axis=1)),
        "burn_imbalance": np.ptp(inp.burn_scale, axis=1),
        "wind_speed": inp.wind_speed,
        "angular_impulse": np.hypot(moment_y.sum(axis=1), moment_z.sum(axis=1)) * s.record_dt,
        "release_cot_offset": release_offset,
        "peak_cot_offset": _max(rec["cot_offset"], free),
        "peak_moment": _max(rec["moment"], free),
        "rail_moment": _max(rec["moment"], ~free),
        "exit_time": info["exit_time"],
        "exit_speed": info["exit_speed"],
        "exit_aoa": info["exit_aoa"],
        "exit_lit": info["exit_lit"],
        "max_aoa_boost": _max(rec["aoa"], boost),
        "max_aoa_ascent": _max(rec["aoa"], free),
        "min_margin": _min(rec["margin"], free),
        "min_zeta": _min(rec["zeta"], free),
        "max_tilt": np.where(flew, _max(rec["tilt"], free), np.nan),
        "burnout_tilt": burnout_tilt,
        "max_rate": _max(rec["rate"], free),
        "apogee": info["apogee"],
        "apogee_time": info.get("apogee_time", info["end_time"]),
        "drift": np.hypot(info["end_east"], info["end_north"]),
        "max_speed": info["max_speed"],
        "tumbled": info["tumbled"],
        "status": info["status"],
        **(recovery_metrics(study) if s.descent else {}),
        **staging_metrics(study),
    }


def staging_metrics(study):
    """Stage separations, the state of the rocket when motors that wait for an event are due
    to light, and where the stages that left came down. Separations and stages are numbered from
    1: separation k is stage k (counting from the top, which is stage 0) leaving the one above."""
    info, inp = study.info, study.inputs
    out = {}
    for k in range(info["sep_time"].shape[1] if "sep_time" in info else 0):
        for name in ("time", "altitude", "speed", "tilt"):
            out[f"sep_{name}_{k + 1}"] = info[f"sep_{name}"][:, k]
    if "ignite_tilt" in info:
        out["airstart_tilt"] = np.fmax.reduce(info["ignite_tilt"], axis=1)
        out["airstart_speed"] = np.fmin.reduce(info["ignite_speed"], axis=1)
        out["airstart_altitude"] = np.fmin.reduce(info["ignite_altitude"], axis=1)
        out["airstart_not_lit"] = (~inp.lit & inp.chained).sum(axis=1).astype(float)
        out["airstart_held"] = info["held"]
    if "drop_land_time" in info:
        for k in range(info["drop_land_time"].shape[1]):
            east, north = info["drop_land_east"][:, k], info["drop_land_north"][:, k]
            out[f"drop_distance_{k + 1}"] = np.hypot(east, north)
            out[f"drop_rate_{k + 1}"] = info["drop_land_rate"][:, k]
            out[f"drop_apogee_{k + 1}"] = info["drop_apogee"][:, k]
            if "drop_tumble_time" in info:  # an unstable stage, when it began to tumble
                out[f"drop_tumble_time_{k + 1}"] = info["drop_tumble_time"][:, k]
    return out


def recovery_metrics(study):
    """Ejection, deployment and landing of each run. Devices are numbered as in
    vehicle.rocket.recovery, from 1."""
    info = study.info
    out = {
        "eject_time": info["eject_time"],
        "eject_motor": info["eject_motor"],
        "eject_from_apogee": info["eject_time"] - info["apogee_time"],  # the apogee flown
        "eject_vz": info["eject_vz"],
    }
    deploy_time, rate_before = info["deploy_time"], info["rate_before"]
    n, D = deploy_time.shape
    body = info["device_body"]  # a stage that has separated falls on its own, under its own devices
    rate_under = np.full((n, D), np.nan)
    for i in range(n):
        opened = [j for j in np.argsort(deploy_time[i]) if np.isfinite(deploy_time[i, j])]
        for k, j in enumerate(opened):
            later = [o for o in opened[k + 1:]
                     if deploy_time[i, o] > deploy_time[i, j] and body[i, o] == body[i, j]]
            rate_under[i, j] = rate_before[i, later[0]] if later else info["device_rate"][i, j]
    for j in range(D):
        out[f"deploy_time_{j + 1}"] = deploy_time[:, j]
        out[f"deploy_altitude_{j + 1}"] = info["deploy_altitude"][:, j]
        out[f"deploy_speed_{j + 1}"] = info["deploy_speed"][:, j]
        out[f"descent_rate_{j + 1}"] = rate_under[:, j]
    speeds = info["deploy_speed"]
    out["max_deploy_speed"] = (np.fmax.reduce(speeds, axis=1) if D else np.full(n, np.nan))
    out["landing_time"] = info["land_time"]
    out["landing_distance"] = np.hypot(info["land_east"], info["land_north"])
    out["landing_rate"] = info["land_rate"]
    out["landing"] = info["landing"].astype(float)
    return out


class Studies:
    """Several studies started together: (key, label, settings) for each. result() gives
    [(key, study)], calling progress(label) as it comes to wait for each."""

    def __init__(self, vehicle, plan):
        self.items = [(key, label, PendingStudy(vehicle, settings)) for key, label, settings in plan]

    def result(self, progress=None):
        out = []
        try:
            for key, label, pending in self.items:
                if progress:
                    progress(label)
                out.append((key, pending.result()))
        except BaseException:
            for _, _, pending in self.items:
                parallel.abandon(pending.parts)
            raise
        return out


def start_breakdown(vehicle, s, runs):
    """Start the study repeated with only one source of randomness at a time."""
    model = {name: getattr(s, name) for name in MODEL_SIGMAS}
    quiet = dict(runs=runs, **dict.fromkeys(MODEL_SIGMAS, 0.0),
                 impulse_sigma=0.0, burn_sigma=0.0, noise_sigma=0.0,
                 misalign_deg=0.0, fail_prob=0.0, force_fail=(), wind_sigma=0.0,
                 wind_dir_sigma=0.0, turbulence=0.0, ignition_sigma=0.0, steady_weather=True,
                 descent=False, airstart_sigma=None, airstart_fail=None, separation_sigma=0.0)
    variants = [
        ("Ignition timing only", dict(ignition_sigma=s.ignition_sigma,
                                      airstart_sigma=s.airstart_sigma)),
        ("Thrust noise only", dict(impulse_sigma=s.impulse_sigma, burn_sigma=s.burn_sigma,
                                   noise_sigma=s.noise_sigma)),
    ]
    if s.fail_prob > 0 or s.force_fail or (s.airstart_fail or 0) > 0:
        variants.append(("Motor failures only", dict(fail_prob=s.fail_prob, force_fail=s.force_fail,
                                                     airstart_fail=s.airstart_fail)))
    if s.misalign_deg > 0:
        variants.append(("Misalignment only", dict(misalign_deg=s.misalign_deg)))
    if s.separation_sigma > 0:
        variants.append(("Separation timing only", dict(separation_sigma=s.separation_sigma)))
    if any(model.values()):
        variants.append(("Model uncertainty only", model))
    return Studies(vehicle, [(label, label, replace(s, **{**quiet, **extra}))
                             for label, extra in variants])


def breakdown(vehicle, s, runs, progress=None):
    """Repeat the study with only one source of randomness at a time."""
    return start_breakdown(vehicle, s, runs).result(progress)


def start_sweep(vehicle, s, sigmas, runs):
    """Start the full study repeated at several ignition scatter levels."""
    return Studies(vehicle, [(sigma, f"ignition scatter {sigma * 1000:.0f} ms",
                              replace(s, ignition_sigma=sigma, runs=runs, descent=False))
                             for sigma in sigmas])


def sweep(vehicle, s, sigmas, runs, progress=None):
    """Repeat the full study at several ignition scatter levels."""
    return start_sweep(vehicle, s, sigmas, runs).result(progress)


def correlation(x, y):
    """Spearman rank correlation, ignoring NaNs; NaN if either side is constant."""
    good = np.isfinite(x) & np.isfinite(y)
    if good.sum() < 5:
        return np.nan

    def ranks(v):
        _, inverse, counts = np.unique(v, return_inverse=True, return_counts=True)
        end = np.cumsum(counts)
        return (end - (counts - 1) / 2)[inverse]

    a, b = np.asarray(x, float)[good], np.asarray(y, float)[good]
    if np.ptp(a) < 1e-12 or np.ptp(b) < 1e-9:
        return np.nan
    return float(np.corrcoef(ranks(a), ranks(b))[0, 1])
