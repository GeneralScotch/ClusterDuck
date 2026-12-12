"""Any flight log that is a table of numbers: which column is which, and in what units.

Most computers' own software exports a CSV whose headings say what each column is, often with
its unit: "Time (s)", "Altitude_ft", "Accel[G]". guess() reads the headings, and the numbers
where a heading gives no unit, and says how sure it is of each choice. What it cannot settle
is for the person to choose in the column-mapping dialog; a Mapping says what was chosen, and
is remembered for logs with the same headings (Store), so the next one maps itself.

The makers named in MAKERS are recognised by name and read here, with the units the maker
uses when a heading does not say. Those with real files to check against have readers of their
own (vendors.py); for the rest the log says it is "not yet checked".
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field

import numpy as np

from .model import PYRO, FlightLog, LogError
from .units import G, key_of, kind_of, split_heading, to_si

KEY = "table"
# channel -> the kind of unit it is measured in
KINDS = {
    "time": "time", "altitude": "length", "altitude_asl": "length", "pressure": "pressure",
    "temperature": "temperature", "velocity": "speed", "accel": "accel",
    "accel_lateral": "accel", "accel_x": "accel", "accel_y": "accel", "accel_z": "accel",
    "gyro_x": "rate", "gyro_y": "rate", "gyro_z": "rate", "tilt": "angle",
    "latitude": None, "longitude": None, "gps_altitude": "length", "gps_sats": None,
    "battery": "voltage", "state": None,
}
# the makers recognised by name in a log's notes or headings: (name, words that mark it, units
# their software writes when a heading gives none)
_IMPERIAL = {"length": "ft", "speed": "ft/s", "accel": "g", "temperature": "f"}
MAKERS = (
    ("PerfectFlite (Horizon export)", ("falt", "fveloc"),
     {"length": "ft", "speed": "ft/s", "certain": ("length", "speed")}),
    ("Altimeter Cloud Mercury", ("air_brake_percent", "apogee_prediction"),
     {"rate": "deg/s", "angle": "deg", "certain": ("rate", "angle")}),
    ("Featherweight Blue Raven", ("blue raven",), _IMPERIAL),
    ("Featherweight Raven", ("raven", "featherweight"), _IMPERIAL),
    ("Eggtimer", ("eggtimer", "quantum", "proton", "quasar"), {"length": "ft", "speed": "ft/s"}),
    ("PerfectFlite", ("perfectflite", "stratologger", "pnut", "firefly"), {"length": "ft",
                                                                         "speed": "ft/s"}),
    ("Missile Works RRC3", ("rrc3", "missile works", "missileworks", "mdacs"),
     {"length": "ft", "speed": "ft/s"}),
    ("Entacore AIM", ("entacore", "aim usb", "aim xtra", "aim 3"), {"length": "m",
                                                                     "speed": "m/s"}),
    ("Jolly Logic", ("jolly logic", "altimeterthree", "altimeter three", "altimetertwo",
                     "altimeter two"), {"length": "ft", "speed": "ft/s"}),
)

# heading words -> channel, tried in order; the first that matches wins
_RULES = (
    ("time", r"^(t|time|times|timestamp|elapsed|elapsed time|flight time|seconds|secs?|ms|"
             r"millis|clock|tick|time since launch|time since power on)$|^time\b"),
    ("gps_altitude", r"gps.*alt|alt.*gps"),
    ("latitude", r"^(gps )?(lat|latitude)$"),
    ("longitude", r"^(gps )?(lon|long|lng|longitude)$"),
    ("gps_sats", r"sat"),
    ("accel_lateral", r"(acc|accel|acceleration).*(lat|lateral|side)"),
    ("accel_x", r"^(acc|accel|acceleration)[ _]?x$|^ax$"),
    ("accel_y", r"^(acc|accel|acceleration)[ _]?y$|^ay$"),
    ("accel_z", r"^(acc|accel|acceleration)[ _]?z$|^az$"),
    ("accel", r"acc|accel|acceleration|axial"),
    ("gyro_x", r"(gyro|rate|omega)[ _]?(x|roll)$|^roll[ _]?rate$|^gx$"),
    ("gyro_y", r"(gyro|rate|omega)[ _]?(y|pitch)$|^pitch[ _]?rate$|^gy$"),
    ("gyro_z", r"(gyro|rate|omega)[ _]?(z|yaw)$|^yaw[ _]?rate$|^gz$"),
    ("tilt", r"tilt|inclination|angle from vertical"),
    ("altitude_asl", r"(alt|altitude|height).*(asl|msl|sea level)|^baro(metric)? alt"),
    ("altitude", r"alt|altitude|height|agl"),
    ("pressure", r"press|pressure|baro"),
    ("temperature", r"temp|temperature"),
    ("velocity", r"vel|velocity|speed|v\b"),
    ("battery", r"batt|battery|vbat|supply"),
    ("state", r"^(state|flight state|phase|mode)$"),
)


SURE = 0.9      # a unit guessed with at least this confidence is taken without asking
MINOR = ("temperature", "battery", "mag_x", "mag_y", "mag_z", "gps_sats", "state")


@dataclass
class Choice:
    column: int
    unit: str | None = None     # unit key, as units.UNITS has them; None when it has none
    sure: float = 1.0           # 1 read from the heading; less when guessed
    why: str = ""


@dataclass
class Mapping:
    """Which column is which channel. rate: samples a second when the log has no time column."""

    columns: dict = field(default_factory=dict)  # channel -> Choice
    rate: float | None = None
    device: str = ""
    pyros: dict = field(default_factory=dict)    # pyro channel name -> column

    def to_json(self):
        return {"columns": {k: asdict(v) for k, v in self.columns.items()}, "rate": self.rate,
                "device": self.device, "pyros": self.pyros}

    @classmethod
    def from_json(cls, stored):
        return cls(columns={k: Choice(**v) for k, v in stored.get("columns", {}).items()},
                   rate=stored.get("rate"), device=stored.get("device", ""),
                   pyros={k: int(v) for k, v in stored.get("pyros", {}).items()})

    @property
    def complete(self):
        """It has a time line and something that shows the flight."""
        timed = "time" in self.columns or bool(self.rate)
        return timed and any(k in self.columns for k in ("altitude", "altitude_asl", "pressure",
                                                         "accel", "accel_x", "velocity"))

    @property
    def unsure(self):
        """The columns whose unit is too much of a guess to go on without asking: not those
        that only describe the board (a temperature or a voltage), which are listed as assumed."""
        return {k: c for k, c in self.columns.items() if c.sure < SURE and k not in MINOR}


def maker(table):
    """(name, default units) of the maker the log names, or ('', {})."""
    text = " ".join(table.preamble + table.header).lower()
    for name, words, defaults in MAKERS:
        if any(word in text for word in words):
            return name, defaults
    return "", {}


def _norm(name):
    return re.sub(r"\s+", " ", re.sub(r"[_\-.]+", " ", name.lower())).strip()


def _start(values, part=0.03):
    finite = values[np.isfinite(values)]
    return finite[:max(3, int(part * finite.size))] if finite.size else finite


def _guess_unit(channel, values, defaults):
    """(unit, how sure, why) for a column whose heading gives no unit."""
    kind = KINDS.get(channel)
    if kind is None:
        return None, 1.0, ""
    finite = values[np.isfinite(values)]
    if not finite.size:
        return defaults.get(kind), 0.3, "no values to judge by"
    if kind == "time":
        steps = np.diff(finite)
        step = float(np.median(steps[steps > 0])) if (steps > 0).any() else 1.0
        if step >= 1.0 and float(finite.max()) > 1000:
            return "ms", 0.8, f"steps of {step:g} between samples look like milliseconds"
        if step >= 500:
            return "us", 0.6, "very large steps between samples"
        if 0.004 <= step < 1.0:
            return "s", SURE, f"steps of {step:g} between samples are fractions of a second"
        return "s", 0.8, "steps between samples look like seconds"
    if kind == "accel":
        rest = float(np.median(np.abs(_start(finite))))
        if 0.5 < rest < 2.0:
            return "g", 0.9, f"about {rest:.1f} at the start, so 1 g on the pad"
        if 6 < rest < 14:
            return "m/s2", 0.9, f"about {rest:.1f} at the start, so 9.8 m/s² on the pad"
        if 25 < rest < 40:
            return "ft/s2", 0.9, f"about {rest:.0f} at the start, so 32 ft/s² on the pad"
        return defaults.get(kind, "g"), 0.4, "the reading on the pad is not 1 g in any unit"
    if kind == "pressure":
        level = float(np.median(_start(finite)))
        for unit, low, high in (("pa", 2e4, 1.1e5), ("hpa", 200, 1100), ("kpa", 20, 110),
                                ("inhg", 6, 33), ("psi", 3, 16)):
            if low <= level <= high:
                return unit, 0.9, f"{level:g} at the start is ground pressure in {unit}"
        return "pa", 0.3, "the starting pressure fits no unit"
    if kind == "temperature":
        level = float(np.median(_start(finite)))
        if level > 200:
            return "k", 0.8, "above 200, so kelvin"
        if defaults.get(kind) == "f" or level > 45:
            return "f", 0.6, "this maker's software writes °F"
        return "c", 0.6, "taken as °C"
    if kind in defaults.get("certain", ()):
        return defaults[kind], 1.0, "the unit this maker's software uses"
    if kind in defaults:
        return defaults[kind], 0.6, "the unit this maker's software uses"
    unit = {"length": "m", "speed": "m/s", "rate": "deg/s", "angle": "deg",
            "voltage": "v"}.get(kind)
    return unit, 0.5, f"no unit in the heading: taken as {unit}"


def _carried_unit(table, column):
    """The unit a column's values carry, such as the F of 76.7F, or None."""
    found = {re.sub(r"^[-+]?[\d.]+(?:[eE][-+]?\d+)?\s*", "", v.strip())
             for v in table.text(column)[:60] if v.strip()}
    found.discard("")
    return key_of(next(iter(found))) if len(found) == 1 else None


def guess(table):
    """A Mapping worked out from the table's headings and numbers."""
    device, defaults = maker(table)
    mapping = Mapping(device=device)
    taken = set()
    for i, heading in enumerate(table.header):
        name, unit = split_heading(heading)
        text = _norm(name)
        if not table.has_header or not text or re.search(r"\bx\s*\d+\b", heading.lower()):
            continue      # no heading, or a scaled count such as bmp_temp(x100)
        if unit is None:
            unit = _carried_unit(table, i)
        if re.search(r"pyro|channel|ch\d|drogue|main|apogee|e-?match|igniter", text) and \
                re.search(r"volt|v\b|cont|fire", _norm(heading)):
            mapping.pyros[text] = i
            continue
        for channel, pattern in _RULES:
            if channel in taken or not re.search(pattern, text):
                continue
            if unit is not None and KINDS.get(channel) and kind_of(unit) != KINDS[channel]:
                continue   # "Speed (ft)"? a unit of another kind: not this channel
            values = table.numbers(i, clock=channel == "time")
            if not np.isfinite(values).any():
                break
            if unit is not None:
                choice = Choice(i, unit, 1.0, f"the heading says {unit}")
            else:
                found, sure, why = _guess_unit(channel, values, defaults)
                choice = Choice(i, found, sure, why)
            mapping.columns[channel] = choice
            taken.add(channel)
            break
    if "time" not in mapping.columns and not table.has_header:
        # no headings: a first column that only goes up is taken as the time
        values = table.numbers(0, clock=True)
        steps = np.diff(values[np.isfinite(values)])
        if steps.size and (steps > 0).mean() > 0.95:
            unit, sure, why = _guess_unit("time", values, defaults)
            mapping.columns["time"] = Choice(0, unit, min(sure, 0.5), "the first column rises "
                                             "steadily; " + why)
    return mapping


def apply(table, mapping, source=""):
    """The log the mapping makes of the table. Raises LogError if it has no time line."""
    if "time" in mapping.columns:
        choice = mapping.columns["time"]
        t = table.numbers(choice.column, clock=True)
        t = to_si(t, choice.unit or "s")
    elif mapping.rate:
        t = np.arange(len(table.rows)) / float(mapping.rate)
    else:
        raise LogError("the log needs a time column, or the rate it was logged at")
    data, notes, assumed = {}, {}, []
    for channel, choice in mapping.columns.items():
        if channel == "time" or choice.column >= table.width:
            continue
        values = table.numbers(choice.column)
        data[channel] = to_si(values, choice.unit) if choice.unit else values
        if choice.sure < 1.0:
            heading = table.header[choice.column]
            assumed.append(f"'{heading}' is {channel} in {choice.unit or 'its own units'}"
                           + (f" ({choice.why})" if choice.why else ""))
    for name, column in mapping.pyros.items():
        if column < table.width:
            data[PYRO + name] = table.numbers(column)
    if "time" in mapping.columns and mapping.columns["time"].sure < 1.0:
        choice = mapping.columns["time"]
        assumed.insert(0, f"'{table.header[choice.column]}' is the time in {choice.unit}"
                       + (f" ({choice.why})" if choice.why else ""))
    if "accel" in data:
        _orient(data, notes)
    if "velocity" in data:
        notes["velocity"] = "the computer's own estimate"
    used = {c.column for c in mapping.columns.values()} | set(mapping.pyros.values())
    extra = {}
    for i, heading in enumerate(table.header):
        if i not in used:
            values = table.numbers(i)
            if np.isfinite(values).any():
                extra[heading or f"col{i + 1}"] = values
    device = mapping.device or "an unknown flight computer"
    return FlightLog(t=t, data=data, device=mapping.device, reader=f"table ({device})",
                     checked=False, source=source, notes=notes, assumed=assumed, extra=extra,
                     meta={"format": "table", "mapping": signature(table),
                           "mapping_json": mapping.to_json()})


def _orient(data, notes):
    """Acceleration positive towards the nose: a log reading -1 g on the pad is turned round."""
    values = data["accel"]
    rest = _start(values)
    if rest.size and float(np.median(rest)) < -0.5 * G:
        data["accel"] = -values
        notes["accel"] = "the log's sign turned round, so that it reads +1 g on the pad"


def signature(table):
    """What identifies logs laid out alike: their headings, in order."""
    text = "|".join(_norm(h) for h in table.header) + f"#{table.width}"
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


class Store:
    """Column choices remembered by the headings they were made for."""

    def __init__(self, path=None):
        if path is None:
            from ..safety import config_folder
            path = os.path.join(config_folder(), "flightlog_columns.json")
        self.path = path

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as handle:
                stored = json.load(handle)
            return stored if isinstance(stored, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self, table):
        stored = self._load().get(signature(table))
        if not isinstance(stored, dict):
            return None
        try:
            mapping = Mapping.from_json(stored)
        except (TypeError, ValueError, AttributeError):
            return None
        if any(c.column >= table.width or (c.unit is not None and key_of(c.unit) is None)
               for c in mapping.columns.values()):
            return None
        for choice in mapping.columns.values():
            choice.sure = 1.0   # chosen by the person
        return mapping

    def put(self, table, mapping):
        """Remember the mapping; a folder that cannot be written only means it is not."""
        stored = self._load()
        stored[signature(table)] = mapping.to_json()
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as handle:
                json.dump(stored, handle, indent=1)
        except OSError:
            pass
