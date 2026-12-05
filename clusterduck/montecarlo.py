"""Random inputs, noisy thrust histories, batch execution and per-run metrics."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import numpy as np

from .flight import Batch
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
    # thrust
    impulse_sigma: float = 0.03
    burn_sigma: float = 0.03
    noise_sigma: float = 0.05
    noise_tau: float = 0.03  # s, correlation time of the thrust noise
    misalign_deg: float = 0.0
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
    descent_max_time: float = 1200.0  # s, limit of a study that lands (OpenRocket's default)
    dt_descent: float = 0.1  # s, longest step once every run is under a canopy
    track_dt: float = 0.5  # s, how often the whole flight is recorded
    delay_sigma: float = 0.0  # ejection delay scatter, s or % of the rated delay
    delay_units: str = "s"  # "s" or "pct"
    delay_dist: str = "normal"
    charge_fail: float = 0.0  # chance that a motor's ejection charge does not fire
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


@dataclass
class ThrustTable:
    dt: float
    thrust: np.ndarray  # (samples, runs, motors)
    fraction: np.ndarray  # propellant remaining
    mdot: np.ndarray


def nominal_ignition(vehicle):
    """Scheduled ignition time of every motor and whether it is ever commanded."""
    slots = vehicle.rocket.slots
    delay = np.zeros(len(slots))
    commanded = np.ones(len(slots), bool)
    at_launch = [i for i, s in enumerate(slots) if s.ignition_event in ("automatic", "launch", "")]
    first_burnout = max((vehicle.burn_time[i] for i in at_launch), default=0.0)
    for i, slot in enumerate(slots):
        if slot.ignition_event == "never":
            commanded[i] = False
        elif slot.ignition_event in ("burnout", "ejectioncharge"):
            delay[i] = first_burnout + slot.ignition_delay
        else:
            delay[i] = slot.ignition_delay
    return delay, commanded


def draw_inputs(vehicle, s):
    """Random inputs for run 0 (the nominal baseline) plus s.runs Monte Carlo runs."""
    n, m = s.runs + 1, vehicle.n_motors
    delay, commanded = nominal_ignition(vehicle)
    ignition = np.zeros((n, m))
    lit = np.zeros((n, m), bool)
    impulse = np.ones((n, m))
    burn = np.ones((n, m))
    mis_y, mis_z = np.zeros((n, m)), np.zeros((n, m))
    wind = np.full(n, s.wind, dtype=float)
    wind_from = np.full(n, math.radians(s.wind_from))
    shift, turn = np.zeros(n), np.zeros(n)
    members = 1 if s.weather is None or s.steady_weather else s.weather.members
    member = np.arange(n) % members  # run 0 flies the first member, the control forecast
    ignition[0], lit[0] = delay, commanded
    for run in range(1, n):
        # One stream per run, so run k is the same whatever the number of runs or the sigmas.
        rng = np.random.default_rng([s.seed, 0, run])
        z_ign = rng.standard_normal(m)
        u_ign = rng.random(m)
        u_fail = rng.random(m)
        z_imp, z_burn, z_my, z_mz = (rng.standard_normal(m) for _ in range(4))
        z_wind, z_dir = rng.standard_normal(2)
        if s.ignition_dist == "uniform":
            jitter = s.ignition_sigma * u_ign
        elif s.ignition_dist == "exponential":
            jitter = -s.ignition_sigma * np.log1p(-u_ign)
        elif s.ignition_dist == "lognormal":
            jitter = s.ignition_sigma * np.exp(0.8 * z_ign)
        else:
            jitter = s.ignition_sigma * z_ign
        lit[run] = commanded & (u_fail >= s.fail_prob)
        for number in s.force_fail:
            lit[run, number - 1] = False
        times = delay + jitter
        if lit[run].any():
            # Time zero is the moment the first of the earliest scheduled motors lights.
            earliest = delay[lit[run]].min()
            first = lit[run] & np.isclose(delay, earliest)
            times = times - (times[first].min() - earliest)
        ignition[run] = np.maximum(times, 0.0)
        impulse[run] = np.clip(1 + s.impulse_sigma * z_imp, 0.5, 1.5)
        burn[run] = np.clip(1 + s.burn_sigma * z_burn, 0.5, 1.5)
        mis_y[run] = math.radians(s.misalign_deg) * z_my
        mis_z[run] = math.radians(s.misalign_deg) * z_mz
        wind[run] = max(s.wind + s.wind_sigma * z_wind, 0.0)
        wind_from[run] = math.radians(s.wind_from + s.wind_dir_sigma * z_dir)
        shift[run] = s.wind_sigma * z_wind
        turn[run] = math.radians(s.wind_dir_sigma * z_dir)
    ignition = np.where(lit, ignition, np.nan)
    eject_delay = draw_ejection_delays(vehicle, s, n)
    ends = np.where(lit, np.nan_to_num(ignition) + vehicle.burn_time * burn, 0.0)
    samples = int(math.ceil(ends.max() / s.dt_burn)) + 2
    inputs = Inputs(ignition, lit, impulse, burn, mis_y, mis_z, wind, wind_from, samples,
                    shift, turn, member, eject_delay)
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


def run_study(vehicle, s, progress=None):
    inputs = draw_inputs(vehicle, s)
    total = s.runs + 1
    parts = []
    for start in range(0, total, s.batch):
        ids = np.arange(start, min(start + s.batch, total))
        table = build_thrust_table(vehicle, inputs, s, ids)
        batch = Batch(vehicle, inputs, table, make_field(s, inputs, ids), s, ids)
        parts.append(batch.run())
        if progress:
            progress(int(ids[-1]) + 1, total)

    def joined(index, data_index):
        longest = max(parts, key=lambda p: len(p[index]))[index]
        out = {}
        for key in parts[0][data_index]:
            out[key] = np.concatenate(
                [np.pad(p[data_index][key], ((0, 0), (0, len(longest) - len(p[index]))),
                        constant_values=np.nan) for p in parts], axis=0)
        return longest, out

    longest, records = joined(0, 1)
    info = {key: np.concatenate([p[2][key] for p in parts]) for key in parts[0][2]}
    study = Study(s, inputs, longest, records, info)
    if s.descent:
        study.track_times, study.track = joined(3, 4)
    study.metrics = compute_metrics(study)
    return study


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
    ignition = np.where(inp.lit, inp.ignition, np.nan)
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
        "status": info["status"],
        **(recovery_metrics(study) if s.descent else {}),
    }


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
    rate_under = np.full((n, D), np.nan)
    for i in range(n):
        opened = [j for j in np.argsort(deploy_time[i]) if np.isfinite(deploy_time[i, j])]
        for k, j in enumerate(opened):
            later = [o for o in opened[k + 1:] if deploy_time[i, o] > deploy_time[i, j]]
            rate_under[i, j] = rate_before[i, later[0]] if later else info["land_rate"][i]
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


def breakdown(vehicle, s, runs, progress=None):
    """Repeat the study with only one source of randomness at a time."""
    quiet = dict(runs=runs, impulse_sigma=0.0, burn_sigma=0.0, noise_sigma=0.0,
                 misalign_deg=0.0, fail_prob=0.0, force_fail=(), wind_sigma=0.0,
                 wind_dir_sigma=0.0, turbulence=0.0, ignition_sigma=0.0, steady_weather=True,
                 descent=False)
    variants = [
        ("Ignition timing only", dict(ignition_sigma=s.ignition_sigma)),
        ("Thrust noise only", dict(impulse_sigma=s.impulse_sigma, burn_sigma=s.burn_sigma,
                                   noise_sigma=s.noise_sigma)),
    ]
    if s.fail_prob > 0 or s.force_fail:
        variants.append(("Motor failures only", dict(fail_prob=s.fail_prob, force_fail=s.force_fail)))
    if s.misalign_deg > 0:
        variants.append(("Misalignment only", dict(misalign_deg=s.misalign_deg)))
    out = []
    for label, extra in variants:
        if progress:
            progress(label)
        out.append((label, run_study(vehicle, replace(s, **{**quiet, **extra}))))
    return out


def sweep(vehicle, s, sigmas, runs, progress=None):
    """Repeat the full study at several ignition scatter levels."""
    out = []
    for sigma in sigmas:
        if progress:
            progress(f"ignition scatter {sigma * 1000:.0f} ms")
        out.append((sigma, run_study(vehicle, replace(s, ignition_sigma=sigma, runs=runs, descent=False))))
    return out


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
