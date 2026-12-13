"""Motor thrust curves: RASP .eng and RockSim .rse files, OpenRocket's motor database,
and a generic fallback."""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace

import numpy as np

from . import motordb

G0 = 9.80665

# Manufacturers are written many ways: "Cesaroni Technology Inc.", "CTI", "AT-RMS"...
FILLER_WORDS = {"technology", "inc", "incorporated", "rocketry", "rocket", "rockets", "motor",
                "motors", "works", "research", "industries", "aerospace", "components",
                "systems", "llc", "ltd", "co", "company", "by", "the"}
MAKER_ALIASES = {
    "aerotech": ("at", "atrms", "aerotechrms"), "cesaroni": ("cti", "ct"), "animal": ("amw",),
    "hypertek": ("ht",), "loki": ("lr",), "contrail": ("cr",), "gorilla": ("gm", "gr"),
    "skyripper": ("skyr",), "kosdonaerotech": ("kba",), "ellismountain": ("ellis",),
    "estes": ("e",), "quest": ("q",), "apogee": ("a",), "ratt": (),
    "raketenmodellbauklima": ("klima", "kl"), "roadrunner": ("rr",),
    "westcoasthybrids": ("wch",), "rocketvisionflightstar": ("rv",), "piotrtendera": ("tsp",),
    "propulsionpolymers": ("pp",), "southerncross": ("scr",), "publicmissiles": ("pml",),
    "alphahybrids": ("alpha",), "historical": ("hist",), "amwprox": (), "kosdontrm": ("kosdon",),
    "deapex": ("derekdevilledeapex",), "zeveta": ("zevetabojkoviceas",),
}
_MAKER_LOOKUP = {alias: key for key, aliases in MAKER_ALIASES.items() for alias in (key, *aliases)}
# asked for no particular maker, these are tried first
COMMON_MAKERS = ("estes", "aerotech", "cesaroni", "quest", "apogee")

# Upper limit of total impulse (N s) for each motor class.
CLASS_LIMIT = {"1/8a": 0.3125, "1/4a": 0.625, "1/2a": 1.25}
CLASS_LIMIT.update({letter: 2.5 * 2**i for i, letter in enumerate("abcdefghijklmno")})


@dataclass
class MotorCurve:
    designation: str
    manufacturer: str
    diameter: float  # m
    length: float  # m
    prop_mass: float  # kg
    total_mass: float  # kg
    t: np.ndarray
    f: np.ndarray
    source: str
    generic: bool = False
    digest: str = ""  # OpenRocket's identifier of this exact curve
    database: bool = False  # from OpenRocket's motor database, not from a file of the user's
    common_name: str = ""
    certified_impulse: float = 0.0  # N s, from the database's record of the motor

    @property
    def total_impulse(self):
        return float(np.sum(0.5 * (self.f[1:] + self.f[:-1]) * np.diff(self.t)))

    @property
    def burn_time(self):
        return float(self.t[-1])

    @property
    def average_thrust(self):
        return self.total_impulse / self.burn_time if self.burn_time > 0 else 0.0

    @property
    def peak_thrust(self):
        return float(self.f.max())


def _clean_curve(points):
    points = sorted(points)
    t = np.array([p[0] for p in points], dtype=float)
    f = np.clip(np.array([p[1] for p in points], dtype=float), 0, None)
    if t[0] > 0:
        t = np.concatenate(([0.0], t))
        f = np.concatenate(([0.0], f))
    keep = np.concatenate(([True], np.diff(t) > 0))
    return t[keep], f[keep]


def load_eng(path):
    motors = []
    header, points = None, []

    def finish():
        if header and len(points) >= 2:
            t, f = _clean_curve(points)
            motor = MotorCurve(header[0], " ".join(header[6:]), float(header[1]) / 1000,
                               float(header[2]) / 1000, float(header[4]), float(header[5]),
                               t, f, os.path.basename(path))
            if motor.total_impulse > 0:
                motors.append(_identify(motor))

    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.split(";")[0].strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) == 2 and header:
                try:
                    points.append((float(parts[0]), float(parts[1])))
                    continue
                except ValueError:
                    pass
            if len(parts) >= 6:
                finish()
                points = []
                try:
                    float(parts[1]), float(parts[2]), float(parts[4]), float(parts[5])
                    header = parts
                except ValueError:
                    header = None
    finish()
    return motors


def load_rse(path):
    motors = []
    for engine in ET.parse(path).getroot().iter("engine"):
        points = [(float(p.get("t")), float(p.get("f"))) for p in engine.iter("eng-data")]
        if len(points) < 2:
            continue
        t, f = _clean_curve(points)
        motor = MotorCurve(engine.get("code", ""), engine.get("mfg", ""),
                           float(engine.get("dia", 0)) / 1000, float(engine.get("len", 0)) / 1000,
                           float(engine.get("propWt", 0)) / 1000,
                           float(engine.get("initWt", 0)) / 1000, t, f, os.path.basename(path))
        if motor.total_impulse > 0:
            motors.append(_identify(motor))
    return motors


def _identify(motor):
    motor.digest = motordb.digest(motor.t, motor.f, motor.total_mass, motor.prop_mass,
                                  motor.length)
    return motor


_databases = {}  # (path, modified, size) -> curves, so the window does not reread them


def load_database(path):
    """Every thrust curve in an OpenRocket motor database."""
    status = os.stat(path)
    key = (os.path.normcase(os.path.realpath(path)), status.st_mtime_ns, status.st_size)
    if key not in _databases:
        _databases[key] = [
            MotorCurve(c["designation"], c["manufacturer"], c["diameter"], c["length"],
                       c["prop_mass"], c["total_mass"], *_clean_curve(zip(c["t"], c["f"])),
                       f"OpenRocket: {c['source']}", digest=c["digest"], database=True,
                       common_name=c["common_name"], certified_impulse=c["certified_impulse"])
            for c in motordb.read_curves(path)]
    return list(_databases[key])


def load_library(paths, warnings, databases=True):
    """Load every motor in the given files or folders: .eng, .rse and motor databases (.db).

    databases -- whether to pick up databases found inside the folders
    """
    files = []  # (path, named explicitly)
    for path in paths:
        if os.path.isdir(path):
            kinds = (".eng", ".rse", ".db") if databases else (".eng", ".rse")
            for folder, _, names in os.walk(path):
                files.extend((os.path.join(folder, n), False) for n in sorted(names)
                             if n.lower().endswith(kinds))
        elif os.path.isfile(path):
            files.append((path, True))
        else:
            warnings.append(f"motor path not found: {path}")
    library, seen = [], set()
    for name, explicit in files:
        real = os.path.normcase(os.path.realpath(name))
        if real in seen:
            continue
        seen.add(real)
        kind = os.path.splitext(name)[1].lower()
        try:
            if kind == ".db":
                library.extend(load_database(name))
            else:
                found = (load_rse if kind == ".rse" else load_eng)(name)
                if not found:
                    warnings.append(f"could not read motor file {os.path.basename(name)}: "
                                    "there is no thrust curve in it")
                library.extend(found)
        except (OSError, ValueError, TypeError, ET.ParseError) as exc:
            if kind == ".db" and not explicit:
                continue  # some other program's file, such as Windows' Thumbs.db
            warnings.append(f"could not read motor file {os.path.basename(name)}: {exc}")
    return library


def maker_key(name):
    """One spelling for each manufacturer, e.g. 'CTI' and 'Cesaroni Technology Inc.'."""
    words = re.findall(r"[a-z0-9]+", name.lower().replace(".", ""))
    key = "".join([w for w in words if w not in FILLER_WORDS] or words)
    return _MAKER_LOOKUP.get(key, key)


def _normalise(designation):
    text = designation.lower().replace(" ", "")
    return re.sub(r"-(\d+|p|none)[a-z]?$", "", text)


def _impulse(value):
    return f"{value:.0f} N s" if value >= 100 else f"{value:.1f} N s"


def _plain(designation):
    return designation.lower().replace(" ", "")


def _core(designation):
    match = re.search(r"(1/8a|1/4a|1/2a|(?<![a-z])[a-o])(\d+(?:\.\d+)?)", _normalise(designation))
    return (match.group(1), float(match.group(2))) if match else None


def match_motor(ref, library):
    """(curve, remark) for a motor reference from the .ork file; (None, "") if nothing fits.

    In order of preference: your own file with that name; the very curve the design was
    saved with, found in the database by its digest; the database's curve of that name
    and maker; then looser matches, which come with a remark.
    """
    wanted, core = _normalise(ref.designation), _core(ref.designation)
    maker = maker_key(ref.manufacturer)

    def fits(motor):
        return ref.diameter <= 0 or motor.diameter <= 0 or abs(motor.diameter - ref.diameter) < 0.0025

    def named(motor):
        return _normalise(motor.designation) == wanted

    def also_known(motor):
        return bool(motor.common_name) and _normalise(motor.common_name) == wanted

    def similar(motor):
        return core is not None and _core(motor.designation) == core

    def same_maker(motor):
        return not maker or maker_key(motor.manufacturer) == maker

    def not_another_maker(motor):
        other = maker_key(motor.manufacturer)
        return not maker or other == maker or other not in MAKER_ALIASES

    def anyone(motor):
        return True

    def saved(motor):
        return bool(ref.digest) and motor.digest == ref.digest

    def order(motor):
        other = maker_key(motor.manufacturer)
        if maker:
            preference = int(other != maker)
        else:
            preference = (COMMON_MAKERS.index(other) if other in COMMON_MAKERS
                          else len(COMMON_MAKERS))
        # 'M685W' and 'M685W-PS' read alike once a delay is stripped: the full name decides
        spelled = int(_plain(motor.designation) != _plain(ref.designation))
        known = ref.length > 0 and motor.length > 0
        return preference, spelled, round(abs(motor.length - ref.length) / 0.01) if known else 0

    own = [m for m in library if not m.database and fits(m)]
    stock = [m for m in library if m.database and fits(m)]
    tiers = (
        (own, saved, anyone, "saved"),
        (own, named, not_another_maker, ""),
        (stock, saved, anyone, "saved"),
        (stock, named, same_maker, ""),
        (stock, also_known, same_maker, ""),
        (own, similar, not_another_maker, "similar"),
        (stock, similar, same_maker, "similar"),
        (own, named, anyone, "maker"),
        (own, similar, anyone, "maker"),
        (stock, named, anyone, "maker"),
        (stock, similar, anyone, "maker"),
    )
    for pool, matches, allowed, kind in tiers:
        found = [m for m in pool if matches(m) and allowed(m)]
        if not found:
            continue
        curve = min(found, key=order)  # ties keep library order: the best curve comes first
        remarks = []
        other = f"'{curve.designation}' by {curve.manufacturer or 'an unnamed maker'}"
        if kind == "similar":
            remarks.append(f"no curve is named '{ref.designation}': used {other}, "
                           "of the same class, thrust and diameter")
        elif kind == "maker":
            remarks.append(f"no {ref.manufacturer} curve for '{ref.designation}': used {other}")
        if curve.database:
            if kind == "saved":
                curve = replace(curve, source="OpenRocket: curve saved in design")
            elif ref.digest:
                remarks.append(f"the exact curve '{ref.designation}' was saved with in "
                               "OpenRocket is not in the database: matched by name")
            if not maker and len({maker_key(m.manufacturer) for m in found}) > 1:
                remarks.append(f"'{ref.designation}' is made by several manufacturers: used {other}")
            certified = curve.certified_impulse
            if certified > 0 and abs(curve.total_impulse - certified) > 0.10 * certified:
                remarks.append(f"the database curve for '{curve.designation}' gives "
                               f"{_impulse(curve.total_impulse)} but the motor is listed at "
                               f"{_impulse(certified)}")
        return curve, "; ".join(remarks)
    return None, ""


def find_motor(ref, library):
    """Best matching curve for a motor reference from the .ork file, or None."""
    return match_motor(ref, library)[0]


def generic_motor(ref):
    """Approximate a motor from its name alone, e.g. D12 -> about 17 N s at 12 N average."""
    core = _core(ref.designation)
    if core is None or core[1] <= 0:
        raise ValueError(f"cannot guess a thrust curve for motor '{ref.designation}'; "
                         "supply a .eng or .rse file with --motors")
    letter, average = core
    limit = CLASS_LIMIT[letter]
    impulse = 0.85 * limit
    burn = impulse / average
    shape_t = np.array([0.0, 0.04, 0.12, 0.20, 0.28, 0.60, 0.92, 1.0])
    shape_f = np.array([0.0, 1.00, 1.90, 1.15, 0.95, 0.92, 0.88, 0.0])
    area = np.sum(0.5 * (shape_f[1:] + shape_f[:-1]) * np.diff(shape_t))
    t = shape_t * burn
    f = shape_f * impulse / (area * burn)
    black_powder = limit <= 20
    prop = impulse / (G0 * (80.0 if black_powder else 190.0))
    total = prop * (2.0 if black_powder else 1.9)
    diameter = ref.diameter if ref.diameter > 0 else 0.024
    length = ref.length if ref.length > 0 else diameter * 3.0
    return MotorCurve(ref.designation, ref.manufacturer, diameter, length, prop, total, t, f,
                      "generic estimate from the motor name", generic=True)


def _any_size(ref, library):
    """match_motor for a motor of that name whatever its size."""
    return match_motor(replace(ref, diameter=0.0, length=0.0), library)


def _typed_motor(slot, library):
    """A motor typed for every mount (--motor) that is not the size of the one the design had
    there: flown as it is if the mount can hold it, refused if it cannot."""
    curve, remark = _any_size(slot.motor, library)
    if curve is None:
        return None, ""
    room = max(slot.motor.diameter, 2 * slot.mount_radius)  # the tube can be wider than its motor
    mount = slot.motor.diameter or room
    if curve.diameter > room + 0.0025:
        raise ValueError(f"'{slot.motor.designation}' is a {1000 * curve.diameter:.0f} mm motor "
                         f"and the mount takes {1000 * mount:.0f} mm")
    if curve.diameter < mount:
        note = (f"'{slot.motor.designation}' is a {1000 * curve.diameter:.0f} mm motor, smaller "
                f"than the {1000 * mount:.0f} mm mount: flown as if in an adapter, whose mass is "
                "not counted (see --dry-mass)")
    else:
        note = (f"'{slot.motor.designation}' is a {1000 * curve.diameter:.0f} mm motor where the "
                f"design flies a {1000 * mount:.0f} mm one; the mount tube is wide enough for it")
    return curve, "; ".join(filter(None, (note, remark)))


def resolve_motors(slots, library, warnings, filled=False):
    """One curve per motor slot, in slot order. filled: the motor was typed for every mount."""
    curves = []
    for slot in slots:
        curve, message = match_motor(slot.motor, library)
        if curve is None and filled:
            curve, message = _typed_motor(slot, library)
        if curve is None:
            curve = generic_motor(slot.motor)
            other = _any_size(slot.motor, library)[0]
            why = (f"the only curve for '{slot.motor.designation}' is for a "
                   f"{1000 * other.diameter:.0f} mm motor, not the design's "
                   f"{1000 * slot.motor.diameter:.0f} mm" if other is not None
                   else f"no thrust curve for '{slot.motor.designation}'")
            message = (f"{why}: using a GENERIC "
                       f"estimate ({curve.total_impulse:.1f} N s, {curve.burn_time:.2f} s). "
                       "Update the motor database, or download the real curve from "
                       "thrustcurve.org and pass it with --motors.")
        if message and message not in warnings:
            warnings.append(message)
        curves.append(curve)
    return curves
