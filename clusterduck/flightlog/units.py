"""Units as flight logs write them, and turning them into SI."""

from __future__ import annotations

import re

import numpy as np

G = 9.80665  # m/s² in one g
FOOT = 0.3048

# unit key: (kind, factor to SI, offset added after the factor)
UNITS = {
    "s": ("time", 1.0, 0.0), "ms": ("time", 1e-3, 0.0), "us": ("time", 1e-6, 0.0),
    "min": ("time", 60.0, 0.0),
    "m": ("length", 1.0, 0.0), "ft": ("length", FOOT, 0.0), "km": ("length", 1e3, 0.0),
    "m/s": ("speed", 1.0, 0.0), "ft/s": ("speed", FOOT, 0.0), "km/h": ("speed", 1 / 3.6, 0.0),
    "mph": ("speed", 0.44704, 0.0), "kn": ("speed", 1852 / 3600, 0.0),
    "m/s2": ("accel", 1.0, 0.0), "g": ("accel", G, 0.0), "ft/s2": ("accel", FOOT, 0.0),
    "mg": ("accel", G / 1000, 0.0),
    "pa": ("pressure", 1.0, 0.0), "hpa": ("pressure", 100.0, 0.0),
    "mbar": ("pressure", 100.0, 0.0), "kpa": ("pressure", 1e3, 0.0),
    "inhg": ("pressure", 3386.389, 0.0), "psi": ("pressure", 6894.757, 0.0),
    "atm": ("pressure", 101325.0, 0.0),
    "c": ("temperature", 1.0, 0.0), "f": ("temperature", 5 / 9, -32 * 5 / 9),
    "k": ("temperature", 1.0, -273.15),
    "deg": ("angle", np.pi / 180, 0.0), "rad": ("angle", 1.0, 0.0),
    "deg/s": ("rate", np.pi / 180, 0.0), "rad/s": ("rate", 1.0, 0.0),
    "v": ("voltage", 1.0, 0.0), "mv": ("voltage", 1e-3, 0.0),
    "gauss": ("field", 1.0, 0.0), "ut": ("field", 0.01, 0.0),
}
# the SI unit of each kind
SI = {"time": "s", "length": "m", "speed": "m/s", "accel": "m/s2", "pressure": "pa",
      "temperature": "c", "angle": "rad", "rate": "rad/s", "voltage": "v", "field": "gauss"}

# what logs write -> unit key
_ALIASES = {
    "sec": "s", "secs": "s", "second": "s", "seconds": "s", "msec": "ms", "millis": "ms",
    "milliseconds": "ms", "µs": "us", "usec": "us", "minutes": "min",
    "meter": "m", "meters": "m", "metre": "m", "metres": "m", "feet": "ft", "foot": "ft",
    "mps": "m/s", "m/sec": "m/s", "fps": "ft/s", "ft/sec": "ft/s", "kph": "km/h",
    "kt": "kn", "knots": "kn",
    "m/s^2": "m/s2", "m/s²": "m/s2", "m/sec2": "m/s2", "m/sec^2": "m/s2", "mss": "m/s2",
    "gs": "g", "gee": "g", "ft/s^2": "ft/s2", "ft/s²": "ft/s2", "ft/sec2": "ft/s2",
    "ft/sec^2": "ft/s2",
    "pascal": "pa", "pascals": "pa", "mb": "mbar", "millibar": "mbar", "hectopascal": "hpa",
    "in hg": "inhg", "inches hg": "inhg", "\"hg": "inhg",
    "°c": "c", "degc": "c", "deg c": "c", "celsius": "c", "°f": "f", "degf": "f",
    "deg f": "f", "fahrenheit": "f", "kelvin": "k",
    "°": "deg", "degree": "deg", "degrees": "deg", "radian": "rad", "radians": "rad",
    "dps": "deg/s", "°/s": "deg/s", "deg/sec": "deg/s", "d/s": "deg/s", "rad/sec": "rad/s",
    "rps": "rad/s",
    "volt": "v", "volts": "v", "millivolt": "mv", "millivolts": "mv",
    "g_field": "gauss", "µt": "ut", "microtesla": "ut",
}


def key_of(text):
    """The unit key text names, or None."""
    if text is None:
        return None
    text = text.strip().lower()
    text = _ALIASES.get(text, text)
    return text if text in UNITS else None


def kind_of(unit):
    return UNITS[unit][0] if unit in UNITS else None


def to_si(values, unit):
    """values (an array) in unit, in the SI unit of its kind."""
    _, factor, offset = UNITS[unit]
    return np.asarray(values, float) * factor + offset


# a unit written after a name: "Altitude (ft)", "Accel[G]", "alt_ft", "Time ms"
_BRACKETED = re.compile(r"[\(\[\{]\s*([^\)\]\}]*?)\s*[\)\]\}]")
_TRAILING = re.compile(r"[\s_\-/]+([a-zA-Z°µ\"/^0-9²]+)$")


def split_heading(heading):
    """(name, unit key or None) of a column heading."""
    text = heading.strip().strip("#").strip()
    found = _BRACKETED.search(text)
    if found:
        name = (text[:found.start()] + text[found.end():]).strip()
        return name, key_of(found.group(1))
    tail = _TRAILING.search(text)
    if tail and key_of(tail.group(1)) and tail.start() > 0:
        return text[:tail.start()].strip(), key_of(tail.group(1))
    return text, None


_CLOCK = re.compile(r"^\s*(?:(\d+):)?(\d+):(\d+(?:\.\d*)?)\s*$")


def clock_seconds(text):
    """Seconds in a time of day such as 12:04:31.250, or NaN."""
    found = _CLOCK.match(text)
    if not found:
        return np.nan
    hours, minutes, seconds = found.groups()
    return (int(hours or 0) * 60 + int(minutes)) * 60 + float(seconds)
