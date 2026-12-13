"""What a study saves so that any one of its runs can be flown again, and the choice of the run
that stands for the whole study.

write_report puts replay.npz beside the report: the design file, the thrust curves as they were
matched to it, the settings with the weather that was flown, and a few numbers of every run.
The random inputs are not saved: they are drawn again from the seed, as the study drew them.
"""

from __future__ import annotations

import json
import os
import tempfile
import zipfile
from dataclasses import dataclass, fields

import numpy as np

from .montecarlo import Settings
from .motors import MotorCurve
from .ork import load_rocket
from .vehicle import Vehicle
from .weather import Advanced, Level, Multilayer, Profile

FILE = "replay.npz"
FORMAT = 1
MISSING = ("this report was made without the data to fly a run again: run the study again to "
           "animate it")
_PROFILE = ("altitude", "temperature", "pressure", "east", "north")
_CURVE = ("designation", "manufacturer", "diameter", "length", "prop_mass", "total_mass",
          "source", "generic", "digest", "database", "common_name", "certified_impulse")
# the least spread a quantity is taken to have, so that one without scatter does not decide
_FLOOR = {"apogee": 1.0, "time": 0.05, "east": 1.0, "north": 1.0}


@dataclass
class Source:
    """The design a study was loaded from, and how it was told to read it."""

    design: bytes                  # the .ork file as it was
    config: str = ""               # the motor configuration asked for; "" is the file's own
    motor: str = ""                # a motor asked for in every mount
    dry_mass: float | None = None  # kg, where given
    dry_cg: float | None = None    # m
    cd: float | None = None
    use_saved: bool = True         # the mass and CG of the saved OpenRocket simulation

    @classmethod
    def of(cls, args):
        """The source of a command line run."""
        with open(args.design, "rb") as handle:
            design = handle.read()
        return cls(design, args.config or "", args.motor or "",
                   None if args.dry_mass is None else args.dry_mass / 1000,
                   None if args.dry_cg is None else args.dry_cg / 1000,
                   args.cd, not args.no_saved_calibration)


def _number(value):
    """numpy numbers as Python ones, for JSON."""
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"cannot save {type(value).__name__}")


def _dump(value):
    return json.dumps(value, default=_number)


def _pack_weather(weather, arrays):
    if weather is None:
        return None
    if isinstance(weather, Multilayer):
        return {"model": "multilayer", "altitude_ref": weather.altitude_ref,
                "temperature": weather.temperature, "pressure": weather.pressure,
                "source": weather.source,
                "levels": [[level.altitude, level.speed, level.direction, level.deviation]
                           for level in weather.levels]}
    if isinstance(weather, Advanced):
        for i, profile in enumerate(weather.profiles):
            arrays.update({f"profile{i}.{name}": getattr(profile, name) for name in _PROFILE})
        return {"model": "advanced", "source": weather.source, "fetched": weather.fetched,
                "data_top": weather.data_top,
                "labels": [profile.label for profile in weather.profiles]}
    raise ValueError("this kind of weather cannot be saved")


def _unpack_weather(spec, stored):
    if spec is None:
        return None
    if spec["model"] == "multilayer":
        return Multilayer(tuple(Level(*row) for row in spec["levels"]), spec["altitude_ref"],
                          spec["temperature"], spec["pressure"], spec["source"])
    profiles = tuple(Profile(*(stored[f"profile{i}.{name}"] for name in _PROFILE), label=label)
                     for i, label in enumerate(spec["labels"]))
    return Advanced(profiles, spec["source"], spec["fetched"], spec["data_top"])


@dataclass
class Replay:
    source: Source
    curves: list        # the MotorCurve of every motor slot
    settings: Settings
    runs: dict          # name -> array with a row for every run; run 0 is the nominal one

    @classmethod
    def from_study(cls, source, vehicle, study, failed):
        """failed marks the runs the report counts as failed."""
        info = study.info
        runs = {"failed": np.asarray(failed, bool), "lit": np.asarray(study.inputs.lit, bool)}
        for key in ("held", "status", "apogee", "end_time", "end_east", "end_north",
                    # only when the descent was flown, or the rocket has stages
                    "landing", "land_time", "land_east", "land_north", "deploy_time",
                    "sep_time", "drop_land_time", "drop_land_east", "drop_land_north"):
            if key in info:
                runs[key] = np.asarray(info[key])
        return cls(source, list(vehicle.curves), study.settings, runs)

    def save(self, path, token):
        """Write the data; token ties the file to the report written with it."""
        arrays = {f"run.{name}": value for name, value in self.runs.items()}
        curves = []
        for i, curve in enumerate(self.curves):
            curves.append({name: getattr(curve, name) for name in _CURVE})
            arrays[f"curve{i}.t"], arrays[f"curve{i}.f"] = curve.t, curve.f
        settings = {f.name: getattr(self.settings, f.name) for f in fields(Settings)
                    if f.name not in ("weather", "ground")}
        source = {f.name: getattr(self.source, f.name) for f in fields(Source)
                  if f.name != "design"}
        weather = _pack_weather(self.settings.weather, arrays)
        np.savez_compressed(path, format=FORMAT, token=token,
                            design=np.frombuffer(self.source.design, np.uint8),
                            source=_dump(source), settings=_dump(settings),
                            weather=_dump(weather), curves=_dump(curves), **arrays)

    @classmethod
    def load(cls, path, token):
        """Read what was saved with the report holding token. Raises ValueError if it cannot."""
        try:
            # no pickles: a report folder from somewhere else must not be able to run code
            with np.load(path, allow_pickle=False) as stored:
                if int(stored["format"]) != FORMAT:
                    raise ValueError("it was saved by another version of ClusterDuck")
                if str(stored["token"]) != token:
                    raise ValueError("it belongs to another report")
                values = json.loads(str(stored["settings"]))
                values.setdefault("base_drag_cut", True)  # saved when it was always cut
                known = {f.name for f in fields(Settings)}
                settings = Settings(**{k: v for k, v in values.items() if k in known})
                settings.force_fail = tuple(settings.force_fail)
                settings.site = None if settings.site is None else tuple(settings.site)
                settings.weather = _unpack_weather(json.loads(str(stored["weather"])), stored)
                curves = [MotorCurve(t=stored[f"curve{i}.t"], f=stored[f"curve{i}.f"], **entry)
                          for i, entry in enumerate(json.loads(str(stored["curves"])))]
                source = Source(stored["design"].tobytes(), **json.loads(str(stored["source"])))
                runs = {name[4:]: stored[name] for name in stored.files if name.startswith("run.")}
        except (OSError, ValueError, KeyError, TypeError, EOFError, zipfile.BadZipFile) as exc:
            raise ValueError(f"the data to fly a run again could not be read: {exc}") from exc
        return cls(source, curves, settings, runs)

    def vehicle(self):
        """The vehicle the study flew, read again from the saved design."""
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "design.ork")
            with open(path, "wb") as handle:
                handle.write(self.source.design)
            rocket = load_rocket(path, config=self.source.config or None,
                                 fill_motor=self.source.motor or None)
        if len(rocket.slots) != len(self.curves):
            raise ValueError("the saved design and thrust curves do not match")
        return Vehicle(rocket, self.curves, dry_mass=self.source.dry_mass,
                       dry_cg=self.source.dry_cg, cd=self.source.cd,
                       use_saved=self.source.use_saved)


@dataclass
class Choice:
    """The run picked to stand for a study, and how it compares."""

    run: int       # as numbered in runs.csv
    runs: int      # random runs in the study
    flew: int      # those that flew normally: the medians are theirs
    typical: int   # of those, with the most usual events: the run is one of them
    values: dict   # apogee (m), time to apogee (s), east and north (m) of the run
    medians: dict  # the same, medians


def _usual(runs, among):
    """Of these runs, those with the most common events: the same motors lit and held off, the
    same stages let go and recovery devices opened, and the same way of coming down."""
    columns = [runs["lit"][among], runs["held"][among][:, None]]
    columns += [np.isfinite(runs[name][among]) for name in ("sep_time", "deploy_time")
                if name in runs]
    if "landing" in runs:
        columns.append(runs["landing"][among][:, None])
    table = np.column_stack([np.asarray(column).astype(np.int64) for column in columns])
    _, which, counts = np.unique(table, axis=0, return_inverse=True, return_counts=True)
    return among[counts[which.ravel()] == counts.max()]


def pick_run(replay):
    """A real run to stand for the study: of the runs that flew normally with the usual events,
    the one nearest the median apogee, time to apogee and landing point (the point under apogee
    when the descent was not flown)."""
    runs = replay.runs
    count = len(runs["status"])
    random = np.arange(1, count) if count > 1 else np.arange(count)
    flew = random[~runs["failed"][random]]
    for fallback in (random[runs["status"][random] == 1], random[runs["status"][random] != 4],
                     random):
        if len(flew):
            break
        flew = fallback
    where = "land" if "land_east" in runs else "end"
    columns = {"apogee": (runs["apogee"], 1.0), "time": (runs["end_time"], 1.0),
               "east": (runs[f"{where}_east"], 0.5), "north": (runs[f"{where}_north"], 0.5)}
    typical = _usual(runs, flew)
    distance = np.zeros(len(typical))
    medians = {}
    for name, (values, weight) in columns.items():
        sample = values[flew][np.isfinite(values[flew])]
        medians[name] = float(np.median(sample)) if len(sample) else float("nan")
        if len(sample):
            spread = float(np.subtract(*np.percentile(sample, (75, 25)))) / 1.349
            off = (values[typical] - medians[name]) / max(spread, _FLOOR[name])
            distance += weight * np.where(np.isfinite(off), off**2, 9.0)
    run = int(typical[np.argmin(distance)])
    return Choice(run, len(random), len(flew), len(typical),
                  {name: float(values[run]) for name, (values, _) in columns.items()}, medians)
