"""The flight computers whose logs are known: one list, for recognising a file and for choosing.

Each Computer says how to tell its file (score, 0 to 1), and how its columns are read. There are
two sorts:

    with a layout    the log is a plain table, and the layout says what each heading is and in
                     which unit (or, for a file with no headings, what each column is). fill()
                     turns that into a generic.Mapping, the same thing the person makes in the
                     column window, so that the window can show it and it can be corrected
    with a reader    the file is laid out in a way of its own (altos.py, vendors.py)

To add a computer whose log is a plain table, add an entry here: nothing else is needed.

recognise() gives the computer a file is from when one fits clearly better than the rest;
ranked() puts them in order for the list the person chooses from when it does not.

Where the layouts come from: the Eggtimer ones from the maker's manuals (Quantum 1.09G, Proton
2.01C and 'Using Excel to Graph Eggtimer Flight Data'), and the Quantum's also from two real
files; the Fluctus one from Silicdyne's manual (v1.7b, sections 1.4 and 1.5: what is recorded and
what the states mean) and, for the headings of the CSV, another program's reader of it
(github.com/nrdptel/fusionspace-eridanus), so it may need changing once a real file is seen; the
RRC3 one from the columns other programs read from mDACS exports.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import numpy as np

from . import altos, fluctus, generic, vendors
from .clean import pressure_height
from .events import MIN_LATER_BURN
from .generic import Choice, Mapping
from .model import LogError
from .units import FOOT, G, kind_of, split_heading

CLEAR = 0.8         # a score at least this says what the file is
AHEAD = 0.2         # and this much more than the next best one's
OTHER = "other"     # the choice for a computer that is not listed
OTHER_NAME = "Other / not listed"
NAMED = 0.5         # the score when the file only mentions the maker's name

_FEET = {"length": "ft", "speed": "ft/s"}
_IMPERIAL = {**_FEET, "accel": "g", "temperature": "f"}


@dataclass(frozen=True)
class Computer:
    key: str
    name: str
    words: tuple = ()               # words in the file's notes or headings that name the maker
    defaults: dict = field(default_factory=dict)   # units its software uses, by kind
    layout: dict = field(default_factory=dict)     # heading -> (channel or None, unit)
    score: object = None            # (table) -> 0 to 1
    units: object = None            # (table, mapping) -> None: settles units the file leaves open
    finish: object = None           # (log, table) -> None: the computer's own events and notes
    positions: tuple = ()           # (channel, unit) of each column, for a file with no headings
    rate: float | None = None       # samples a second to offer, when the file has no time
    checked: bool = False           # the layout was checked against a real file
    vendor: str = ""                # vendors.sniff_table's name for it, if it has a reader


def _names(table):
    return [generic._norm(split_heading(h)[0]) for h in table.header]


def _share(table, *wanted):
    """1 if the table has all the headings, else 0."""
    names = set(_names(table))
    return float(all(w in names for w in wanted))


def _first_numbers(table, index, count=400):
    values = []
    for row in table.rows[:count]:
        try:
            values.append(float(row[index].replace(",", ".") if table.decimal_comma
                                else row[index]))
        except (ValueError, IndexError):
            pass
    return np.array(values)


# --- Eggtimer --------------------------------------------------------------------------------

_EGG_COMMON = {"t": ("time", "s"), "alt": ("altitude", "ft"), "veloc": (None, None),
               "falt": (None, None), "fveloc": ("velocity", "ft/s")}
_QUANTUM = {**_EGG_COMMON, **{n: (None, None) for n in
                              ("lda", "lowv", "apogee", "n o", "drogue", "main")}}
_PROTON = {**_EGG_COMMON, "accel": ("accel", "g"), "accelfpss": (None, None),
           "velocacc": (None, None), "altacc": (None, None), "lda": (None, None),
           "maxv": (None, None), "maxa": (None, None), "apogee": (None, None),
           "n o": (None, None)}
_CLASSIC = {"t": ("time", "ms"), "alt": ("altitude", "ft"), "vraw": (None, None),
            "vfilt": ("velocity", "ft/s")}


def _quantum_score(table):
    return _share(table, "t", "alt", "veloc", "fveloc", "lda", "lowv", "n o")


def _proton_score(table):
    return _share(table, "t", "alt", "veloc", "accelfpss", "velocacc")


def _classic_score(table):
    return _share(table, "t", "alt", "vraw", "vfilt")


def _classic_units(table, mapping):
    """The manual says milliseconds; a file that counts in seconds is seen by its steps."""
    if "time" in mapping.columns:
        steps = np.diff(_first_numbers(table, mapping.columns["time"].column))
        steps = steps[steps > 0]
        if steps.size and float(np.median(steps)) < 2.0:
            mapping.columns["time"].unit = "s"


def _eggtimer_events(log, table):
    """An event's column is 0 but for the sample it happens at, where it holds the height."""
    events = []
    if "fveloc" in _names(table) and log.t.size and 0.0 <= log.t[0] < 0.5:
        # the Quantum and Proton manuals: T is from launch detect, set back to the last reading
        # on the pad, and the log starts there
        events.append(("liftoff", float(log.t[0]), "Liftoff (the Eggtimer's T = 0)"))
    for i, heading in enumerate(table.header):
        name = generic._norm(heading)
        charge = re.match(r"^(drogue|main|ch ?[1-6]\b.*)$", name)
        boost = re.match(r"^boost ?#? ?([1-6])$", name)
        if charge:
            kind, label = "charge", f"{heading.strip()} fires"
        elif name == "apogee":
            kind, label = "apogee", "Apogee"
        elif re.match(r"^bo ?#? ?[1-6]$", name):
            kind, label = "burnout", "Burnout"
        elif boost and int(boost.group(1)) > 1:
            kind, label = "ignition", f"Motor {boost.group(1)} lights"
        else:
            continue
        at = np.flatnonzero(np.nan_to_num(table.numbers(i)) != 0)
        if at.size and np.isfinite(log.t[at[0]]):
            events.append((kind, float(log.t[at[0]]), f"{label} (the Eggtimer's own)"))
    log.meta["computer_events"] = events
    log.notes["velocity"] = "the computer's own filtered estimate, from the barometer"


# --- Missile Works RRC3 ------------------------------------------------------------------------

_RRC3 = {"time": ("time", "s"), "altitude": ("altitude", "ft"), "pressure": ("pressure", "hpa"),
         "velocity": ("velocity", "ft/s"), "temperature": ("temperature", "f"),
         "events": (None, None), "voltages": ("battery", "v")}


def _rrc3_score(table):
    return _share(table, "time", "altitude", "pressure", "velocity", "events", "voltages")


def _rrc3_units(table, mapping):
    """mDACS writes feet or metres, as it is set, and does not say which: the pressure, which is
    in hPa either way, tells them apart."""
    if not {"altitude", "pressure"} <= set(mapping.columns):
        return
    pressure = table.numbers(mapping.columns["pressure"].column)
    height = table.numbers(mapping.columns["altitude"].column)
    good = np.isfinite(pressure) & (pressure > 1) & np.isfinite(height)
    if not good.any():
        return
    levels = pressure_height(pressure[good] * 100.0)
    climbed, logged = float(np.ptp(levels)), float(np.ptp(height[good]))
    if climbed < 10.0:
        return
    if abs(logged - climbed) < abs(logged * FOOT - climbed):
        for channel, unit in (("altitude", "m"), ("velocity", "m/s"), ("temperature", "c")):
            if channel in mapping.columns:
                mapping.columns[channel].unit = unit


def _rrc3_events(log, table):
    names = _names(table)
    if "events" not in names:
        return
    events, seen = [], set()
    for k, text in enumerate(table.text(names.index("events"))):
        for word in ("drogue", "main", "aux"):
            if word in text.lower() and word not in seen and np.isfinite(log.t[k]):
                seen.add(word)
                events.append(("charge", float(log.t[k]),
                               f"{word.capitalize()} fires (the RRC3's own)"))
    log.meta["computer_events"] = events


# --- Silicdyne Fluctus ---------------------------------------------------------------------------

_FLUCTUS = {
    "time": ("time", "ms"), "deltatime": (None, None), "status": (None, None),
    "baro altitude": ("altitude", "m"), "dedrck v speed": ("velocity", "m/s"),
    "angle": ("tilt", "deg"), "roll rate": ("gyro_x", "deg/s"), "vert accel": ("accel", "m/s2"),
    "accel": (None, None), "dedrck alti": (None, None), "baro speed": (None, None),
    "amb temp": ("temperature", "c"), "batt voltage": ("battery", "mv"),
    "p1 state": (None, None), "p2 state": (None, None), "p3 state": (None, None),
    "analog1": (None, None), "analog2": (None, None), "infreefall": (None, None),
    "gpslat": ("latitude", None), "gpslng": ("longitude", None), "gpsalt": ("gps_altitude", "m"),
    "gpsaltmsl": ("gps_altitude", "m"),        # the export's heading; the manual says gpsAlt
    "gpsstate": (None, None), "gpssats": ("gps_sats", None),
}
# the flight sequencer's states that are events, and a pyro output's state when it fires
_FLUCTUS_STATUS = ((4, "liftoff", "Liftoff"), (5, "apogee", "Apogee"), (6, "landing", "Landing"))
_FLUCTUS_FIRED = 10
_FLUCTUS_OWN = ("baro altitude", "dedrck v speed", "dedrck alti", "vert accel", "batt voltage",
                "infreefall", "p1 state")


def _fluctus_score(table):
    names = set(_names(table))
    return sum(n in names for n in _FLUCTUS_OWN) / len(_FLUCTUS_OWN)


def _fluctus_events(log, table):
    """The 'status' and 'P1-state' to 'P3-state' columns (manual v1.7b, section 1.4): an event is
    the first row that reads its code, if the log was not already there when it began."""
    names, events = _names(table), []

    def first(name, code):
        if name not in names:
            return None
        at = np.flatnonzero((table.numbers(names.index(name)) == code) & np.isfinite(log.t))
        return float(log.t[at[0]]) if at.size and at[0] > 0 else None

    for code, kind, label in _FLUCTUS_STATUS:
        when = first("status", code)
        if when is not None:
            events.append((kind, when, f"{label} (the Fluctus' own)"))
    for n in (1, 2, 3):
        when = first(f"p{n} state", _FLUCTUS_FIRED)
        if when is not None:
            events.append(("charge", when, f"Pyro {n} fires (the Fluctus' own)"))
    if fluctus.MARKS in names:                             # only a black box file has these
        events += _fluctus_burns(log, table.text(names.index(fluctus.MARKS)))
    log.meta["computer_events"] = events


def _fluctus_burns(log, marks):
    """Burnouts and air starts from the black box's markers. Vibration and shocks set both off over
    and over, so after the first burnout only a burn long enough to be a motor's is believed."""
    def times(word):
        return [float(log.t[k]) for k, text in enumerate(marks)
                if word in text.split(fluctus.BETWEEN) and np.isfinite(log.t[k])]

    starts, ends = times("Airstart"), times("Burnout")
    events = [("burnout", ends[0], "Burnout (the Fluctus' own)")] if ends else []
    for start in starts:
        end = next((t for t in ends if t > start), None)
        if end is not None and end - start >= MIN_LATER_BURN:
            events += [("ignition", start, "Motor lights (the Fluctus' own)"),
                       ("burnout", end, "Burnout (the Fluctus' own)")]
    return events


def _fluctus_finish(log, table):
    _fluctus_events(log, table)
    if table.preamble and any(line.startswith(fluctus.NOTE) for line in table.preamble):
        log.checked = True          # the black box layout was worked out from a real file
    log.notes["velocity"] = "the computer's own estimate, from the accelerometer"
    log.notes["tilt"] = "the computer's own"
    if log.has("accel"):
        log.notes["accel"] = "the computer's vertical acceleration, not that along the rocket"
        first = log.data["accel"][np.isfinite(log.data["accel"])][:20]
        # the manual does not say whether gravity is left in: what it reads at first does
        rest = abs(float(np.median(first)))
        if rest < 3.0 or abs(rest - G) < 3.0:
            log.meta["accel_rest"] = 0.0 if rest < 3.0 else G
    if "latitude" in log.data and "longitude" in log.data:      # 0, 0 until it has a fix
        none = (log.data["latitude"] == 0) & (log.data["longitude"] == 0)
        for channel in ("latitude", "longitude", "gps_altitude"):
            if channel in log.data:
                log.data[channel] = np.where(none, np.nan, log.data[channel])


# --- the StratoLogger's table without its header ---------------------------------------------------

_STRATO = {"time": ("time", "s"), "altitude": ("altitude", "ft"),
           "temperature": ("temperature", "f"), "voltage": ("battery", "v")}
_STRATO_POSITIONS = (("time", "s"), ("altitude", "ft"), ("temperature", "f"), ("battery", "v"))


def _strato_score(table):
    """Time, whole feet, a temperature with its F stuck on and volts, twenty times a second."""
    if table.width != 4 or len(table.rows) < 20:
        return 0.0
    if table.has_header and _names(table) != ["time", "altitude", "temperature", "voltage"]:
        return 0.0
    head = [row for row in table.rows[:60] if len(row) == 4]
    stuck = [bool(re.match(r"^-?\d+(\.\d+)?F$", row[2].strip())) for row in head]
    steps = np.diff(_first_numbers(table, 0, 60))
    if not stuck or not all(stuck) or not steps.size:
        return 0.0
    return 1.0 if abs(float(np.median(steps)) - 0.05) < 0.002 else NAMED


# --- the rest ---------------------------------------------------------------------------------------

def _mercury_score(table):
    names = " ".join(table.header).lower()
    return float("air_brake_percent" in names and "apogee_prediction" in names)


def _alt15k_score(table):
    return float(bool(table.preamble) and "alt15k" in table.preamble[0].lower())


def _own_reader(kind):
    return lambda table: float(vendors.sniff_table(table) == kind)


COMPUTERS = (
    Computer("altos", "Altus Metrum", ("altus metrum", "altosui", "telemetrum", "telemega",
                                       "easymini", "easymega"),
             {"length": "m", "speed": "m/s", "accel": "m/s2", "temperature": "c"},
             score=altos.sniff, checked=True, vendor="altos"),
    Computer("blueraven", "Featherweight Blue Raven", ("blue raven",), _IMPERIAL,
             score=_own_reader("blueraven"), checked=True, vendor="blueraven"),
    Computer("raven_fip", "Featherweight Raven", ("raven", "featherweight"), _IMPERIAL,
             score=_own_reader("raven_fip"), checked=True, vendor="raven_fip"),
    Computer("featherweight_gps", "Featherweight GPS tracker", (), _IMPERIAL,
             score=_own_reader("featherweight_gps"), checked=True, vendor="featherweight_gps"),
    Computer("eggtimer_quantum", "Eggtimer Quantum", ("quantum",), _FEET, _QUANTUM,
             _quantum_score, finish=_eggtimer_events, checked=True),
    Computer("eggtimer_proton", "Eggtimer Proton", ("proton", "quasar"), {**_FEET, "accel": "g"},
             _PROTON, _proton_score, finish=_eggtimer_events),
    Computer("eggtimer_classic", "Eggtimer", ("eggtimer",), _FEET, _CLASSIC, _classic_score,
             _classic_units, finish=_eggtimer_events),
    Computer("perfectflite", "PerfectFlite StratoLogger, SL100 or Pnut",
             ("perfectflite", "stratologger", "pnut", "firefly"), {**_FEET, "temperature": "f"},
             score=_own_reader("perfectflite"), checked=True, vendor="perfectflite"),
    Computer("perfectflite_table", "PerfectFlite data table (no header)", (),
             {**_FEET, "temperature": "f"}, _STRATO, _strato_score, positions=_STRATO_POSITIONS,
             checked=True),
    Computer("alt15k", "PerfectFlite Alt15K", ("alt15k",), _FEET, score=_alt15k_score,
             positions=(("altitude", "ft"),), rate=10.0, checked=True),
    Computer("rrc3", "Missile Works RRC3", ("rrc3", "missile works", "missileworks", "mdacs"),
             _FEET, _RRC3, _rrc3_score, _rrc3_units, _rrc3_events),
    Computer("aim_xtra", "Entacore AIM", ("entacore", "aim usb", "aim xtra", "aim 3"),
             {"length": "m", "speed": "m/s"}, score=_own_reader("aim_xtra"), checked=True,
             vendor="aim_xtra"),
    Computer("mercury", "Altimeter Cloud Mercury", ("air_brake_percent", "apogee_prediction"),
             {"rate": "deg/s", "angle": "deg", "certain": ("rate", "angle")},
             score=_mercury_score, checked=True),
    Computer("fluctus", "Silicdyne Fluctus", ("fluctus", "silicdyne"),
             {"length": "m", "speed": "m/s", "accel": "m/s2", "temperature": "c",
              "voltage": "mv"}, _FLUCTUS, _fluctus_score, finish=_fluctus_finish),
    Computer("jolly_logic", "Jolly Logic", ("jolly logic", "altimeterthree", "altimeter three",
                                            "altimetertwo", "altimeter two"), _FEET),
)
_BY_KEY = {c.key: c for c in COMPUTERS}

# files that are not text (or not a table), by how their names end: whose, and what to open instead
_RAW = {
    ".fipa": ("a Featherweight Raven's own file", "Export the flight as CSV from the "
              "Featherweight Interface Program (FIP)"),
    ".fbb": ("a Silicdyne Fluctus black box file of a layout not known here (one that is, is read "
             "as it is)", "Open it in the BlackBox Viewer of Fluctus Control Center, export it as "
             ".csv"),
    ".eeprom": ("an Altus Metrum computer's raw memory", "Use Export Data in AltosUI to write it "
                "as CSV"),
    ".telem": ("an Altus Metrum telemetry recording", "Use Export Data in AltosUI to write it "
               "as CSV"),
}


def raw_file(path):
    """What to say about a maker's own raw file that cannot be read, or None for other files."""
    found = _RAW.get(os.path.splitext(path)[1].lower())
    if found is None:
        return None
    what, how = found
    return (f"{os.path.basename(path)} is {what}, which cannot be read here (it is not a text "
            f"file laid out as a table). {how}, and open that.")


def get(key):
    """The Computer of a key, or None."""
    return _BY_KEY.get(key)


def name_of(key):
    return _BY_KEY[key].name if key in _BY_KEY else OTHER_NAME


def named(table):
    """The computer whose maker the file's notes or headings name, or None."""
    text = " ".join(table.preamble + table.header).lower()
    # the most exact name wins: 'alt15k' over 'perfectflite', 'blue raven' over 'raven'
    found = [(len(w), c) for c in COMPUTERS for w in c.words if w in text]
    return max(found, key=lambda f: f[0])[1] if found else None


def scores(table):
    """{key: how well the file fits the computer, 0 to 1}."""
    mention = named(table)
    out = {}
    for computer in COMPUTERS:
        fits = float(computer.score(table)) if computer.score else 0.0
        out[computer.key] = max(fits, NAMED if computer is mention else 0.0)
    return out


def ranked(table):
    """The keys of all the computers, the likeliest first, else in the order they are listed."""
    found = scores(table)
    return sorted(found, key=lambda key: -found[key])


def recognise(table):
    """The key of the computer the file is clearly from, or None."""
    found = scores(table)
    first, second = sorted(found, key=lambda key: -found[key])[:2]
    if found[first] >= CLEAR and found[first] - found[second] >= AHEAD:
        return first
    return None


def fill(key, table):
    """The Mapping for the table if it is that computer's: its layout where the headings are
    the layout's, and the usual guess, with the computer's units, for the rest."""
    computer = get(key)
    if computer is None:
        return generic.guess(table, ("", {}))
    mapping = generic.guess(table, (computer.name, computer.defaults))
    mapping.computer = key
    known = {}         # column -> (channel or None, unit)
    if computer.layout and table.has_header:
        for i, name in enumerate(_names(table)):
            if name in computer.layout:
                known.setdefault(i, computer.layout[name])
    if not known and table.width == len(computer.positions):
        known = dict(enumerate(computer.positions))
    supplied = {channel for channel, _ in known.values() if channel}
    mapping.columns = {channel: choice for channel, choice in mapping.columns.items()
                       if choice.column not in known and channel not in supplied}
    mapping.pyros = {name: i for name, i in mapping.pyros.items() if i not in known}
    for i, (channel, unit) in known.items():
        if channel is None or channel in mapping.columns:
            continue
        said = split_heading(table.header[i])[1] if table.has_header else None
        if said is not None and kind_of(said) == generic.KINDS.get(channel):
            mapping.columns[channel] = Choice(i, said, 1.0, "the heading says so")
        else:
            mapping.columns[channel] = Choice(i, unit, 1.0, f"as the {computer.name} writes it")
    if "time" not in mapping.columns:
        mapping.rate = computer.rate
    if computer.units:
        computer.units(table, mapping)
        for i, name in enumerate(_names(table)):       # what a heading says stays
            said = split_heading(table.header[i])[1]
            for channel, choice in mapping.columns.items():
                if choice.column == i and said is not None and \
                        kind_of(said) == generic.KINDS.get(channel):
                    choice.unit = said
    return mapping


def read(key, table, name):
    """The log of a computer that has a reader of its own."""
    if key == "altos":
        raise LogError("an AltosUI export is read by altos.read")     # it can hold many flights
    return vendors.read_table(get(key).vendor, table, name)


def finish(log, table, key):
    """Adds what only this computer's own columns say to a log read with its mapping."""
    computer = get(key)
    if computer is None:
        return
    log.device = log.device or computer.name
    fits = recognise(table) == key
    log.checked = computer.checked and fits
    log.reader = f"{computer.name} table"
    if computer.finish:
        computer.finish(log, table)
