"""The numbers behind the charts over time, saved beside a report so they can be redrawn."""

from __future__ import annotations

import warnings
import zipfile
from dataclasses import dataclass, fields, replace

import numpy as np

from .montecarlo import build_thrust_table

FILE = "chart_data.npz"
FORMAT = 2
LEVELS = tuple(range(0, 101, 5))  # the percentiles saved, so a band can be moved in 5 % steps
TRANSONIC_MACH = 0.8   # above this flight is transonic,
SUPERSONIC_MACH = 1.5  # and above this supersonic: from here the fin lift is no longer a blend
REGIMES = {"transonic": (TRANSONIC_MACH, SUPERSONIC_MACH), "supersonic": (SUPERSONIC_MACH, np.inf)}
FLAGS = tuple(f"{regime}_{kind}" for regime in REGIMES for kind in ("some", "half", "worst"))
BANDED = ("thrust", "cot_offset", "moment", "trim", "aoa", "tilt", "margin", "zeta", "rate",
          "speed", "altitude", "cp_x")  # drawn with bands over time
CENTRES = ("cot_y", "cot_z", "cg_y", "cg_z", "cg_x")  # only the median over the runs is drawn
TRACES = BANDED + CENTRES + ("moment_y", "moment_z")  # kept whole for the nominal and worst runs
PATHS = 250  # the most runs whose centre of thrust path is drawn


def percentiles(data, q, minimum):
    """Percentiles across runs at each time, blank where too few runs are still valid."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        out = np.nanpercentile(data, q, axis=0)
    out[:, np.isfinite(data).sum(axis=0) < minimum] = np.nan
    return out.astype(np.float32)


def worst_run(study):
    score = np.where(np.isfinite(study.metrics["max_aoa_boost"]), study.metrics["max_aoa_boost"], -1.0)
    if len(score) < 2:
        return 0
    return int(np.argmax(score[1:]) + 1)


def boost_window(study):
    end = np.percentile(study.info["burn_end"], 98) + 0.5
    return float(min(max(end, 1.0), study.times[-1]))


@dataclass
class Face:
    """The motor cluster seen from behind."""

    radius: float  # of the tail of the body, m
    diameter: float
    y: np.ndarray
    z: np.ndarray
    motor_radius: np.ndarray
    bodies: np.ndarray = None  # rows of y, z, radius of each booster or pod seen from behind

    @classmethod
    def of(cls, vehicle):
        beside = {}
        for seg in vehicle.rocket.segments:
            if seg.chain:
                beside[seg.chain] = (seg.y, seg.z, seg.aft_radius)
        return cls(float(vehicle.rocket.base_radius or vehicle.diameter / 2), float(vehicle.diameter),
                   np.asarray(vehicle.y, dtype=float), np.asarray(vehicle.z, dtype=float),
                   np.asarray(vehicle.motor_radius, dtype=float),
                   np.array(list(beside.values()), dtype=float).reshape(-1, 3))

    @property
    def n_motors(self):
        return len(self.y)


def landing_of(vehicle, study):
    """The landing map's numbers for a study that flew the descent, else None."""
    if not getattr(study.settings, "descent", False) or "land_east" not in study.info:
        return None
    stages = vehicle.rocket.stages
    return Landing.of(study, [s.label for s in stages[1:]]).named(stages[0].label)


@dataclass
class Landing:
    """Where the runs came down, for the landing map. Run 0 is the nominal run; positions are
    m east and north of the pad, NaN where that body never landed."""

    east: np.ndarray          # (runs,) the top stage, with whatever stayed on it
    north: np.ndarray
    kind: np.ndarray          # (runs,) a flight.LANDING code
    apogee_east: np.ndarray   # (runs,) NaN for runs whose apogee is not shown
    apogee_north: np.ndarray
    drop_east: np.ndarray     # (runs, stages - 1) each stage that separated
    drop_north: np.ndarray
    names: np.ndarray         # (stages,) str, the top stage first
    site: np.ndarray          # (latitude, longitude) of the pad, NaN when unknown

    @classmethod
    def of(cls, study, labels=()):
        """labels names the stages that separate, from the second; the top stage is named by
        top_label() only when there are others."""
        info = study.info
        n = len(info["landing"])
        drops = info["drop_land_east"].shape[1] if "drop_land_east" in info else 0
        tops = np.isin(info["status"], (1, 2))
        names = [""] + [labels[k] if k < len(labels) else f"stage {k + 2}" for k in range(drops)]
        site = getattr(study.settings, "site", None)
        site = (np.nan, np.nan) if site is None or None in site else site
        return cls(east=np.asarray(info["land_east"], float),
                   north=np.asarray(info["land_north"], float),
                   kind=np.asarray(info["landing"], int),
                   apogee_east=np.where(tops, info["end_east"], np.nan),
                   apogee_north=np.where(tops, info["end_north"], np.nan),
                   drop_east=np.asarray(info["drop_land_east"], float).reshape(n, drops)
                   if drops else np.zeros((n, 0)),
                   drop_north=np.asarray(info["drop_land_north"], float).reshape(n, drops)
                   if drops else np.zeros((n, 0)),
                   names=np.array(names, dtype=str), site=np.asarray(site, float))

    def named(self, top):
        """The same, with the top stage named (it is left unnamed on a single-stage rocket)."""
        names = np.array([top if len(self.names) > 1 else ""] + list(self.names[1:]), dtype=str)
        return replace(self, names=names)

    @property
    def site_tuple(self):
        return None if not np.isfinite(self.site).all() else tuple(float(v) for v in self.site)

    def stage(self, k):
        """(east, north) of stage k (0 the top) over the random runs, where it landed."""
        random = slice(1, None) if len(self.east) > 1 else slice(None)
        east, north = ((self.east, self.north) if k == 0 else
                       (self.drop_east[:, k - 1], self.drop_north[:, k - 1]))
        east, north = east[random], north[random]
        good = np.isfinite(east) & np.isfinite(north)
        return east[good], north[good]


@dataclass
class ChartData:
    """Everything the charts over time are drawn from. Run 0 is the nominal run."""

    times: np.ndarray        # (times,) s
    bands: dict              # quantity -> (len(LEVELS), times), over the random runs
    centres: dict            # quantity -> (times,), median over the random runs
    nominal: dict            # quantity -> (times,)
    worst: dict              # quantity -> (times,)
    worst_number: int
    exit_time: np.ndarray    # (runs,) when each leaves the rail, NaN if it never does
    boost_end: float         # where the boost charts stop, s
    transonic_some: np.ndarray   # (times,) at least one run is transonic
    transonic_half: np.ndarray   # (times,) half or more of the random runs still flying are
    transonic_worst: np.ndarray  # (times,) the worst run is
    supersonic_some: np.ndarray  # and the same for supersonic flight
    supersonic_half: np.ndarray
    supersonic_worst: np.ndarray
    path_runs: np.ndarray    # the runs whose centre of thrust path is drawn
    path_y: np.ndarray       # (path runs, boost times) mm
    path_z: np.ndarray
    motor_thrust: np.ndarray  # (samples, motors) of the worst run, N
    motor_dt: float
    motor_lit: np.ndarray    # (motors,) in the worst run
    aoa_limit: float
    face: Face
    landing: Landing = None  # None when the descent was not flown, or for older reports

    @classmethod
    def from_study(cls, vehicle, study):
        rec, t = study.records, study.times
        n = len(study.info["status"])
        random = slice(1, None) if n > 1 else slice(None)
        count = max(n - 1, 1)
        enough = min(count, max(3, count // 10))  # for a percentile to mean something
        bands = {key: percentiles(rec[key][random], LEVELS, enough) for key in BANDED}
        centres = {key: percentiles(rec[key][random], [50], enough)[0] for key in CENTRES}
        worst = worst_run(study)

        mach = np.nan_to_num(rec["mach"])
        flying = np.isfinite(rec["mach"][random]).sum(axis=0)
        flags = {}
        for regime, (low, high) in REGIMES.items():
            inside = (mach > low) & (mach <= high)
            count = inside[random].sum(axis=0)
            flags[f"{regime}_some"] = inside.any(axis=0)
            flags[f"{regime}_half"] = (count > 0) & (2 * count >= flying)
            flags[f"{regime}_worst"] = inside[worst].copy()

        end = boost_window(study)
        shown = np.linspace(1, n - 1, min(n - 1, PATHS)).astype(int) if n > 1 else np.array([0])
        boost = t <= end
        table = build_thrust_table(vehicle, study.inputs, study.settings, np.array([worst]))
        return cls(times=np.asarray(t, dtype=float), bands=bands, centres=centres,
                   nominal={key: np.array(rec[key][0], dtype=np.float32) for key in TRACES},
                   worst={key: np.array(rec[key][worst], dtype=np.float32) for key in TRACES},
                   worst_number=worst,
                   exit_time=np.asarray(study.info["exit_time"], dtype=float), boost_end=end,
                   **flags, path_runs=shown,
                   path_y=np.array(rec["cot_y"][shown][:, boost], dtype=np.float32),
                   path_z=np.array(rec["cot_z"][shown][:, boost], dtype=np.float32),
                   motor_thrust=np.array(table.thrust[:, 0, :]), motor_dt=float(table.dt),
                   motor_lit=np.array(study.inputs.lit[worst], dtype=bool),
                   aoa_limit=float(study.settings.aoa_limit), face=Face.of(vehicle),
                   landing=landing_of(vehicle, study))

    def band(self, key, level):
        """The percentile `level` (a multiple of 5) of a quantity at each time."""
        return self.bands[key][LEVELS.index(level)]

    def random_exits(self):
        return self.exit_time[1:] if len(self.exit_time) > 1 else self.exit_time

    def reaches(self, regime, t_end, worst_only=False):
        """Whether any run, or the worst one, is in a speed regime (a key of REGIMES) up to t_end."""
        flags = getattr(self, f"{regime}_{'worst' if worst_only else 'some'}")
        return bool(flags[self.times <= t_end].any())

    # --- the file -----------------------------------------------------------

    def save(self, path, token):
        """Write the data; token ties the file to the report written with it."""
        stored = {"format": FORMAT, "token": token}
        for entry in fields(self):
            value = getattr(self, entry.name)
            if isinstance(value, dict):
                stored.update({f"{entry.name}.{key}": array for key, array in value.items()})
            elif isinstance(value, Face):
                stored.update({f"face.{f.name}": getattr(value, f.name) for f in fields(Face)})
            elif isinstance(value, Landing):
                stored.update({f"landing.{f.name}": getattr(value, f.name)
                               for f in fields(Landing)})
            elif value is None:
                continue
            else:
                stored[entry.name] = value
        np.savez_compressed(path, **stored)

    @classmethod
    def load(cls, path, token):
        """Read data saved with the report holding token. Raises ValueError if it cannot."""
        try:
            # no pickles: a report folder from somewhere else must not be able to run code
            with np.load(path, allow_pickle=False) as stored:
                saved = int(stored["format"])
                if str(stored["token"]) != token:
                    raise ValueError("it belongs to another report")
                if saved not in (1, FORMAT):
                    raise ValueError("it was saved by another version of ClusterDuck")
                values = {}
                if saved == 1:  # one set of flags for everything over Mach 0.8
                    if stored["fast_some"].any():
                        raise ValueError("it does not tell transonic from supersonic flight")
                    values = {name: np.zeros_like(stored["fast_some"]) for name in FLAGS}
                for entry in fields(cls):
                    name = entry.name
                    if name in values:
                        continue
                    if name in ("bands", "centres", "nominal", "worst"):
                        keys = {"bands": BANDED, "centres": CENTRES}.get(name, TRACES)
                        values[name] = {key: stored[f"{name}.{key}"] for key in keys}
                    elif name == "face":
                        face = {f.name: stored[f"face.{f.name}"] for f in fields(Face)
                                if f"face.{f.name}" in stored}  # older reports have no bodies
                        face.update({k: float(face[k]) for k in ("radius", "diameter")})
                        values[name] = Face(**face)
                    elif name == "landing":  # older reports, and studies without the descent
                        if "landing.east" in stored:
                            values[name] = Landing(**{f.name: stored[f"landing.{f.name}"]
                                                      for f in fields(Landing)})
                    elif name in ("worst_number",):
                        values[name] = int(stored[name])
                    elif name in ("boost_end", "motor_dt", "aoa_limit"):
                        values[name] = float(stored[name])
                    else:
                        values[name] = stored[name]
        except (OSError, ValueError, KeyError, TypeError, EOFError, zipfile.BadZipFile) as exc:
            raise ValueError(f"the chart data could not be read: {exc}") from exc
        return cls(**values)
