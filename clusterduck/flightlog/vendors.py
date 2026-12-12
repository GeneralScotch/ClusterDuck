"""Readers for the flight computers whose files are laid out in ways of their own, each written
against real exports from the maker's software (the samples are kept in ClusterDev):

    PerfectFlite  the StratoLogger, SL100 and Pnut text files (a block of Key: value lines, then
                  'Data: (Time, Altitude, Velocity, Temperature (F), Voltage)'), whose altitude is
                  in feet above ground and whose header gives the apogee, the ground elevation
                  and when the drogue and the main were fired
    Featherweight the Blue Raven app's CSV (the low-rate flight log, and the high-rate one with
                  the gyros, accelerometers and the computer's own orientation), the Raven's
                  Flight Interface Program CSV (a time column in front of every channel), and
                  the GPS tracker's log (a GPS track and no barometer)
    Entacore      the AIM XTRA CSV, in which every group of columns has a time column of its own

A reader says what it knows: the units are the maker's, the computer's own events (liftoff,
apogee, a pyro channel firing) are kept as log.meta["computer_events"] for the event finder, and
where the file states a value that the data can be checked against (an apogee), that is done and
the log says how it came out.

Files that are not logs but look like them are refused with a message saying what they are (the
Blue Raven's flight summary).
"""

from __future__ import annotations

import datetime as dt
import re

import numpy as np

from .generic import Choice, Mapping
from .model import PYRO, FlightLog, LogError, NeedsMapping
from .table import Table
from .units import FOOT, G, key_of, to_si

CHECKED = 0.03      # the apogee in a file's header and the data's differ by less than this share


# --- telling what a file is -----------------------------------------------------------------

def sniff_lines(lines):
    """The kind of file whose lines these are, if it is one that is not a table at all."""
    first = lines[0].strip().lower() if lines else ""
    if first.startswith("rocket name,") and any(l.lower().startswith("firmware,")
                                                 for l in lines[:4]):
        return "blueraven_summary"
    if first.startswith("perfectflite alt15k"):
        return "alt15k"
    return None


def sniff_table(table):
    """The kind of vendor file the table is, or None."""
    names = [h.strip().lower() for h in table.header]
    if names and names[0].startswith("data: (time") and len(table.preamble) >= 2:
        return "perfectflite"
    if "flight_time_(s)" in names and "sync" in names:
        return "blueraven"
    if any(n.startswith("time@") for n in names):
        return "raven_fip"
    if names[:2] == ["utctime", "unixtime"]:
        return "featherweight_gps"
    if names.count("time") >= 4 and "gyro x" in names and "launch detect" in names:
        return "aim_xtra"
    return None


def read_lines(kind, lines, name):
    if kind == "blueraven_summary":
        raise LogError(f"{name} is the Blue Raven's flight summary (the peak values of the "
                       "flight), not its log. Open the log the app wrote with it: the file "
                       "that ends -LR or -HR.")
    if kind == "alt15k":
        return _alt15k(lines, name)
    raise LogError(f"{name} is not a flight log this program knows")


def read_table(kind, table, name):
    reader = {"perfectflite": _perfectflite, "blueraven": _blueraven, "raven_fip": _raven_fip,
              "featherweight_gps": _featherweight_gps, "aim_xtra": _aim_xtra}[kind]
    return reader(table, name)


# --- small helpers ------------------------------------------------------------------------

def _facts(preamble):
    """The Key: value lines at the top of a file, keys in lower case."""
    out = {}
    for line in preamble:
        key, sep, value = line.partition(":")
        if sep and key.strip() and len(key) < 40:
            out.setdefault(key.strip().lower(), value.strip())
    return out


def _number(text):
    found = re.search(r"[-+]?\d+(?:\.\d+)?", text or "")
    return float(found.group()) if found else None


def _first_time(t, flag):
    """When a 0/1 flag column first goes to 1, or None."""
    on = np.flatnonzero(np.nan_to_num(flag) > 0.5)
    return float(t[on[0]]) if on.size else None


def _onto(grid, t, values):
    """values (at times t, with gaps) laid onto a time line, held NaN outside where they are."""
    keep = np.isfinite(t) & np.isfinite(values)
    if keep.sum() < 2:
        return np.full(grid.size, np.nan)
    order = np.argsort(t[keep])
    ts, vs = t[keep][order], values[keep][order]
    out = np.interp(grid, ts, vs)
    out[(grid < ts[0]) | (grid > ts[-1])] = np.nan
    return out


def _log(table, name, device, reader, t, data, meta=None, events=(), assumed=(), notes=None,
         extra=None, checked=True):
    meta = {"format": reader, **(meta or {})}
    meta["computer_events"] = [(k, float(w), label) for k, w, label in events if w is not None]
    return FlightLog(t=t, data=data, device=device, reader=reader, checked=checked, source=name,
                     meta=meta, assumed=list(assumed), notes=dict(notes or {}),
                     extra=dict(extra or {}))


# --- PerfectFlite ----------------------------------------------------------------------------

def _perfectflite(table, name):
    facts = _facts(table.preamble)
    t = table.numbers(0)
    altitude_ft = table.numbers(1)
    data = {"altitude": altitude_ft * FOOT}
    notes, assumed, warnings = {}, [], []
    ground = _number(facts.get("ground elevation"))
    if ground is not None:
        data["altitude_asl"] = (altitude_ft + ground) * FOOT
    if table.width > 2:
        data["velocity"] = table.numbers(2) * FOOT
        notes["velocity"] = "the computer's own estimate, in feet a second"
    if table.width > 3:
        data["temperature"] = to_si(table.numbers(3), "f")
    if table.width > 4:
        data["battery"] = table.numbers(4)
    events = []
    for key, label in (("drogue at", "Drogue charge fires"), ("main at", "Main charge fires")):
        when = _number(facts.get(key))
        if when is not None and when > 0:
            events.append(("charge", when, f"{label} (the computer's own record)"))
    top = facts.get("apogee")
    claimed = _number(top)
    peak = float(np.nanmax(altitude_ft))
    if claimed:
        if abs(peak - claimed) <= max(CHECKED * claimed, 15.0):
            notes["altitude"] = (f"feet above ground, checked: the data peak at {peak:.0f} ft "
                                 f"and the file says {claimed:.0f} ft")
        else:
            warnings.append(f"the file says the apogee was {claimed:.0f} ft but the data peak "
                            f"at {peak:.0f} ft: the units or the file may be wrong")
    device = (table.preamble[0].strip() if table.preamble else "PerfectFlite")
    meta = {k: facts[k] for k in ("serial number", "firmware", "flight number") if k in facts}
    log = _log(table, name, device, "PerfectFlite text export", t, data, meta, events,
               assumed, notes)
    log.warnings += warnings
    return log


def _alt15k(lines, name):
    """The Alt15K/WD: a few Key: value lines, then one altitude in feet a line. It does not say
    how often it sampled, so the person is asked. It offers 10: a real flight
    to 1319 ft peaks at its 107th sample, which is 10.7 s at 10 a second, about what coasting
    that high takes, and an impossible 5.4 s at 20."""
    facts = _facts(lines)
    start = next((i for i, line in enumerate(lines) if line.strip().startswith("**!!Data")), None)
    if start is None:
        raise LogError(f"{name} has no data")
    values = []
    for line in lines[start + 1:]:
        try:
            values.append(float(line.strip()))
        except ValueError:
            pass
    if len(values) < 20:
        raise LogError(f"{name} holds too few samples to be a flight")
    table = Table(header=["altitude (ft)"], rows=[[str(v)] for v in values],
                  preamble=lines[:start + 1], delimiter=",", has_header=True)
    mapping = Mapping(columns={"altitude": Choice(0, "ft", 1.0, "the Alt15K writes feet above "
                                                  "the ground")},
                      rate=10.0, device=lines[0].strip(), computer="alt15k")
    mapping.columns["altitude"].sure = 0.9
    raise NeedsMapping(f"{name} does not say how often the Alt15K sampled: please check the "
                       "samples a second", (table, mapping))


# --- Featherweight: Blue Raven -----------------------------------------------------------------

_BLUE_RAVEN = {
    "temperature_(f)": ("temperature", "f"),
    "baro_press_(atm)": ("pressure", "atm"),
    "baro_altitude_asl_(feet)": ("altitude_asl", "ft"),
    "baro_altitude_agl_(feet)": ("altitude", "ft"),
    "batt_volts": ("battery", "v"),
    "velocity_up": ("velocity", "ft/s"),
    "tilt_angle_(deg)": ("tilt", "deg"),
    "gyro_x": ("gyro_x", "deg/s"), "gyro_y": ("gyro_y", "deg/s"), "gyro_z": ("gyro_z", "deg/s"),
    "accel_x": ("accel_x", "g"), "accel_y": ("accel_y", "g"), "accel_z": ("accel_z", "g"),
    "apo_volts": (PYRO + "apogee", "v"), "main_volts": (PYRO + "main", "v"),
    "3rd_volts": (PYRO + "3rd", "v"), "4th_volts": (PYRO + "4th", "v"),
}
# Its 'fired' flags lag the firing by a second or two (the summary file says 17.8 s for a channel
# whose flag rises at 19.3), so when a channel fires is read from its voltage instead.
_BLUE_FLAGS = (("liftoff", "liftoff", "Liftoff (the Blue Raven's own)"),
               ("apogee", "apogee", "Apogee (the Blue Raven's own)"),
               ("burnout_coast", "burnout", "Burnout (the Blue Raven's own)"))


def _blueraven(table, name):
    names = [h.strip().lower() for h in table.header]
    index = {}
    for i, n in enumerate(names):
        index.setdefault(n, i)          # the first of a heading that repeats
    t = table.numbers(index["flight_time_(s)"])
    data, extra, notes = {}, {}, {}
    for heading, (channel, unit) in _BLUE_RAVEN.items():
        if heading in index:
            data[channel] = to_si(table.numbers(index[heading]), unit)
    # a channel with nothing fitted reads near 0 volts at rest (its continuity voltage is about
    # 4 V otherwise), and then a landing's jolt can look like a firing
    for channel in [c for c in data if c.startswith(PYRO)]:
        pad = data[channel][(t < 0) & np.isfinite(data[channel])]
        if pad.size and float(np.median(pad)) < 0.5:
            del data[channel]
    for heading in ("roll_angle_(deg)", "quat_1", "quat_2", "quat_3", "quat_4",
                    "inertial_altitude", "velocity_dr", "velocity_cr"):
        if heading in index:
            extra[heading] = table.numbers(index[heading])
    if "velocity" in data:
        notes["velocity"] = "the computer's own estimate, in feet a second"
    events = []
    for heading, kind, label in _BLUE_FLAGS:
        if heading in index:
            when = _first_time(t, table.numbers(index[heading]))
            if when is not None and (heading != "liftoff" or when > t[0] + 0.01):
                events.append((kind, when, label))
    meta = {}
    if {"year", "month", "day", "time"} <= set(index):
        try:
            y, m, d = (int(table.numbers(index[k])[0]) for k in ("year", "month", "day"))
            stamp = dt.datetime(y, m, d) + dt.timedelta(
                seconds=float(table.numbers(index["time"], clock=True)[0]) - float(t[0]))
            meta["clock_at_zero"] = stamp.isoformat()     # the Blue Raven's own clock: no zone
        except (ValueError, TypeError, OverflowError):
            pass
    rate = "high-rate" if "gyro_x" in data else "low-rate"
    log = _log(table, name, "Featherweight Blue Raven", f"Blue Raven app CSV ({rate})", t, data,
               meta, events, notes=notes, extra=extra)
    if "accel_z" in data:
        log.assumed.append("the Blue Raven's accelerometer reads negative along the direction "
                           "of flight (about -1 g at rest, large and negative under thrust): the "
                           "nose is found from the acceleration, so this does not matter for "
                           "the 3D replay")
    return log


# --- Featherweight: Raven FIP -------------------------------------------------------------------

_RAVEN = {
    "axial accel (gs)": ("accel", "g"), "lateral accel (gs)": ("accel_lateral", "g"),
    "baro (atm)": ("pressure", "atm"), "temperature (f)": ("temperature", "f"),
    "[altitude (baro-ft-agl)]": ("altitude", "ft"),
    "[altitude (baro-ft-asl)]": ("altitude_asl", "ft"),
    "[velocity (accel-ft/sec)]": ("velocity", "ft/s"),
    "velocity (accel-ft/sec)": ("velocity", "ft/s"),
    "volts battery (v)": ("battery", "v"),
    "volts pyro apogee (v)": (PYRO + "apogee", "v"), "volts pyro main (v)": (PYRO + "main", "v"),
    "volts pyro 3rd (v)": (PYRO + "3rd", "v"), "volts pyro 4th (v)": (PYRO + "4th", "v"),
}


def _raven_fip(table, name):
    """Each channel is its own (time, value, flags) three columns, sampled at its own times:
    they are laid onto the time line of the fastest of the acceleration and height."""
    names = [h.strip() for h in table.header]
    channels = {}      # channel -> (times, values, unit, how many samples)
    for i, heading in enumerate(names):
        if not heading.lower().startswith("time@") or i + 1 >= len(names):
            continue
        key = names[i + 1].lower()
        if key not in _RAVEN or _RAVEN[key][0] in channels:
            continue
        channel, unit = _RAVEN[key]
        t, v = table.numbers(i), table.numbers(i + 1)
        keep = np.isfinite(t) & np.isfinite(v)
        if keep.sum() >= 2:
            channels[channel] = (t, v, unit, int(keep.sum()))
    if not channels:
        raise LogError(f"{name} has none of the Raven's channels")
    lead = max((c for c in ("accel", "altitude") if c in channels),
               key=lambda c: channels[c][3], default=None)
    if lead is None:
        raise LogError(f"{name} has neither acceleration nor height")
    t, v, _, _ = channels[lead]
    keep = np.isfinite(t) & np.isfinite(v)
    grid = np.unique(t[keep])
    data = {c: to_si(_onto(grid, ts, vs), unit) for c, (ts, vs, unit, _) in channels.items()}
    notes = {"velocity": "the Raven's own, from the accelerometer"} if "velocity" in data else {}
    warnings = []
    # a channel with nothing fitted reads about 0 volts at rest, and a jolt can look like a firing
    for channel in [c for c in data if c.startswith(PYRO)]:
        pad = data[channel][np.isfinite(data[channel])][:20]
        if not pad.size or float(np.median(pad)) < 0.5 or float(np.max(pad)) > 50:
            del data[channel]
    # the file's own heights can stop long before its pressure does: then the pressure, which
    # goes on, gives the height of the whole flight
    for height in ("altitude", "altitude_asl"):
        if height in data and "pressure" in data:
            seen = np.flatnonzero(np.isfinite(data[height]))
            last_p = np.flatnonzero(np.isfinite(data["pressure"]))
            if seen.size and last_p.size and grid[seen[-1]] < 0.6 * grid[last_p[-1]]:
                warnings.append(f"The Raven's own height stops at {grid[seen[-1]]:.0f} s but its "
                                "pressure goes on: the height comes from the pressure.")
                del data[height]
    log = _log(table, name, "Featherweight Raven", "Raven FIP CSV", grid, data,
               {"accel_rest": G}, (), notes=notes)           # the Raven reads +1 g at rest
    log.warnings += list(dict.fromkeys(warnings))
    return log


# --- Featherweight GPS tracker ----------------------------------------------------------------------

def _featherweight_gps(table, name):
    names = [h.strip().lower() for h in table.header]
    index = {n: i for i, n in enumerate(names)}
    # the tracker's rows arrive in the order they were received, not the order they were made
    order = np.argsort(table.numbers(index["unixtime"]), kind="stable")
    table = Table(header=table.header, rows=[table.rows[i] for i in order],
                  preamble=table.preamble, delimiter=table.delimiter,
                  decimal_comma=table.decimal_comma, has_header=table.has_header)
    unix = table.numbers(index["unixtime"])
    t = unix - float(np.nanmin(unix))
    altitude_ft = table.numbers(index["alt"])
    data = {"gps_altitude": altitude_ft * FOOT}
    fix = table.numbers(index["fix"]) if "fix" in index else np.full(t.size, 3.0)
    good = np.nan_to_num(fix) >= 2
    for channel, key in (("latitude", "lat"), ("longitude", "lon")):
        if key in index:
            data[channel] = np.where(good, table.numbers(index[key]), np.nan)
    sats = next((i for n, i in index.items() if n.endswith("sats")), None)
    if sats is not None:
        data["gps_sats"] = table.numbers(sats)
    if "batt" in index:
        data["battery"] = table.numbers(index["batt"])
    # the GPS height above where it stood: the lowest of the first seconds
    start = data["gps_altitude"][(t < 30) & good]
    ground = float(np.nanmedian(start)) if start.size else float(np.nanmin(data["gps_altitude"]))
    data["altitude"] = data["gps_altitude"] - ground
    notes = {"altitude": "the GPS height above where the tracker stood: it is not a barometer's, "
                         "and a GPS height is updated only about once a second"}
    meta = {"utc_at_t0": dt.datetime.fromtimestamp(float(np.nanmin(unix)),
                                                    dt.timezone.utc).isoformat()}
    log = _log(table, name, "Featherweight GPS tracker", "Featherweight GPS CSV", t, data, meta,
               notes=notes)
    log.warnings.append("This is a GPS tracker's log: the height is from GPS, not a barometer, "
                        "and it has no acceleration, so burnout and the parachutes are not seen.")
    return log


# --- Entacore AIM XTRA ----------------------------------------------------------------------------

_AIM = {
    "gyro x": ("gyro_x", "deg/s"), "gyro y": ("gyro_y", "deg/s"), "gyro z": ("gyro_z", "deg/s"),
    "pressure": ("pressure", "pa"), "pressure msl": ("altitude_asl", "m"),
    "pressure agl": ("altitude", "m"), "acceleration": ("accel_x", "g"),
    "lat. x accel.": ("accel_y", "g"), "lat. y accel.": ("accel_z", "g"),
    "comp. bat. voltage": ("battery", "v"),
}
_AIM_FLAGS = (("launch detect", "liftoff", "Liftoff (the AIM's own)"),
              ("apogee detect", "apogee", "Apogee (the AIM's own)"),
              ("a on.", "charge", "Channel A fires (the AIM's own)"),
              ("b on", "charge", "Channel B fires (the AIM's own)"),
              ("c on", "charge", "Channel C fires (the AIM's own)"),
              ("d on", "charge", "Channel D fires (the AIM's own)"))


def _aim_xtra(table, name):
    """Every group of columns has a 'time' column in front of it: each is read with its own."""
    names = [h.strip().lower() for h in table.header]
    owner, current = {}, None
    for i, n in enumerate(names):
        if n == "time":
            current = i
        elif current is not None:
            owner[i] = current
    series = {}
    for i, n in enumerate(names):
        if i in owner:
            series[n] = (table.numbers(owner[i]), table.numbers(i))
    lead = max(("acceleration", "gyro x", "pressure agl"),
               key=lambda n: int(np.isfinite(series[n][1]).sum()) if n in series else -1)
    if lead not in series:
        raise LogError(f"{name} has none of the AIM's channels")
    grid = np.unique(series[lead][0][np.isfinite(series[lead][0])])
    data = {}
    for key, (channel, unit) in _AIM.items():
        if key in series:
            data[channel] = to_si(_onto(grid, *series[key]), unit)
    if "accel_x" in data:
        data["accel"] = data["accel_x"].copy()      # along the rocket, +1 g at rest
    events = []
    for key, kind, label in _AIM_FLAGS:
        if key in series:
            when = _first_time(*series[key])
            if when is not None:
                events.append((kind, when, label))
    notes = {"accel": "along the rocket", "accel_y": "across the rocket (its lateral X)",
             "accel_z": "across the rocket (its lateral Y)"}
    assumed = ["the AIM's gyros are in degrees a second and share the axes of its "
               "accelerometers (the file does not say)"]
    return _log(table, name, "Entacore AIM XTRA", "AIM XTRA CSV", grid, data,
                {"accel_rest": G}, events, assumed, notes)
