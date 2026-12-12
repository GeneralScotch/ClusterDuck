"""What every log goes through after it is read, whichever computer wrote it.

- samples with no time are dropped, and the rest put in time order, each time once
- a time counter that wrapped round is unwound; a computer that restarted, or a file holding
  more than one flight, becomes one log for each part
- gaps in the samples are listed
- an accelerometer held at the end of its range is flagged, as are barometric heights taken
  near or above Mach 1, where the pressure on the airframe is no longer the air's
- the height above the pad is worked out when the log has only pressure or altitude above sea
  level
"""

from __future__ import annotations

import numpy as np

from .model import FlightLog

RESTART = 1.0       # s: time going back further than this is a new start, not jitter
GAP = 5.0           # a gap is this many times the usual spacing, and at least
GAP_LEAST = 0.25    # s
SHORTEST = 1.0      # s: a part shorter than this is dropped (a reset on the pad)
WRAPS = (65.536, 4294967.296, 256.0, 65536.0)  # s: where common time counters roll over
SATURATED = 0.98    # a reading this close to the largest of a run of equal ones
RUN = 3             # samples in a row at the same extreme
TRANSONIC = 0.8     # Mach: barometric heights above this are flagged
PAD_TIME = 1.0      # s: the start of the log taken as sitting on the pad
CLIMBING = 5.0     # m: heights that move this much in the first moments are not a pad's
SEA_LEVEL = 101325.0


def speed_of_sound(temperature_c):
    return 20.0468 * np.sqrt(np.asarray(temperature_c, float) + 273.15)


def pressure_height(pressure):
    """Height in the standard atmosphere of a pressure in Pa, m above sea level."""
    return 44330.8 * (1.0 - (np.asarray(pressure, float) / SEA_LEVEL) ** 0.190263)


def _unwrap(t):
    """t with counter wrap-rounds undone, and where the remaining backward jumps are."""
    t = t.copy()
    steps = np.diff(t)
    forward = steps[steps > 0]
    spacing = float(np.median(forward)) if forward.size else 0.0
    starts = []
    for i in np.flatnonzero(steps < -RESTART):
        drop = t[i] - t[i + 1]
        wrap = next((w for w in WRAPS if abs(drop + spacing - w) < max(3 * spacing, 0.01)), None)
        if wrap is not None:
            t[i + 1:] += wrap
        else:
            starts.append(i + 1)
    return t, starts


def _order(log):
    """The log in time order with each time once."""
    order = np.argsort(log.t, kind="stable")
    log = log.subset(order)
    if log.t.size:
        keep = np.concatenate(([True], np.diff(log.t) > 0))
        if not keep.all():
            log.warnings.append(f"{int((~keep).sum())} samples with a time already logged "
                                "were left out")
            log = log.subset(keep)
    return log


def _gaps(log):
    steps = np.diff(log.t)
    if not steps.size:
        return []
    usual = float(np.median(steps))
    big = np.flatnonzero(steps > max(GAP * usual, GAP_LEAST))
    return [(float(log.t[i]), float(log.t[i + 1])) for i in big]


def _saturated(values):
    """Where a sensor sits at the end of its range: RUN or more equal readings in a row, at
    least SATURATED of the largest reading."""
    out = np.zeros(values.size, bool)
    finite = np.isfinite(values)
    if not finite.any():
        return out
    peak = float(np.nanmax(np.abs(values)))
    if peak <= 0:
        return out
    near = finite & (np.abs(values) >= SATURATED * peak)
    i = 0
    while i < values.size:
        if near[i]:
            j = i
            while j + 1 < values.size and near[j + 1] and values[j + 1] == values[i]:
                j += 1
            if j - i + 1 >= RUN:
                out[i:j + 1] = True
            i = j + 1
        else:
            i += 1
    return out


def _pad_level(log, values):
    """What the log reads on the pad: the middle of its first moments, if it sat still then; a
    log that begins as the rocket is already climbing has only its very first reading."""
    ok = np.isfinite(values)
    if not ok.any():
        return np.nan
    first = log.t[ok][0]
    early = ok & (log.t <= first + PAD_TIME)
    if float(np.ptp(values[early])) > CLIMBING:
        return float(values[ok][0])
    return float(np.median(values[early]))


def _heights(log):
    """Height above the pad from what the log has, when it has no such channel."""
    if log.has("altitude"):
        start = _pad_level(log, log.data["altitude"])
        # a later part of a restarted log may start in the air: its height is left alone
        if abs(start) > 20.0 and not log.has("altitude_asl") and log.meta.get("part", 1) == 1:
            log.data["altitude_asl"] = log.data["altitude"]
            log.data["altitude"] = log.data["altitude"] - start
            log.notes["altitude"] = "the log's altitude less its first reading, the pad's"
            log.warnings.append(f"the altitude starts at {start:.0f} m, so it was taken as "
                                "above sea level and the pad's height taken off")
        return
    if log.has("altitude_asl"):
        log.data["altitude"] = log.data["altitude_asl"] - _pad_level(log, log.data["altitude_asl"])
        log.notes["altitude"] = "altitude above sea level less the pad's"
    elif log.has("pressure"):
        height = pressure_height(log.data["pressure"])
        log.data["altitude"] = height - _pad_level(log, height)
        log.notes["altitude"] = "worked out from the pressure, in the standard atmosphere"


def _flag(log):
    for name in ("accel", "accel_x", "accel_y", "accel_z", "accel_lateral"):
        if log.has(name):
            flagged = _saturated(log.data[name])
            if flagged.any():
                log.flags[f"{name}_saturated"] = flagged
                peak = float(np.nanmax(np.abs(log.data[name][flagged]))) / 9.80665
                log.warnings.append(f"{name} sat at the end of its range ({peak:.0f} g) for "
                                    f"{int(flagged.sum())} samples: the true value was higher")
    if log.has("altitude") and log.has("velocity"):
        sound = (speed_of_sound(log.data["temperature"]) if log.has("temperature")
                 else np.full(log.t.size, 340.3))
        sound = np.where(np.isfinite(sound), sound, 340.3)
        fast = np.abs(log.data["velocity"]) >= TRANSONIC * sound
        if fast.any():
            log.flags["altitude_transonic"] = fast
            log.warnings.append("barometric heights near or above Mach 1 are flagged: the "
                                "pressure there is not the air's")


def tidy(log):
    """The parts of a freshly read log, each in order, flagged and with height above the pad."""
    keep = np.isfinite(log.t)
    if not keep.all():
        log = log.subset(keep)
    if log.t.size == 0:
        return []
    t, starts = _unwrap(log.t)
    if not np.array_equal(t, log.t):
        log.warnings.append("the time counter rolled over and was unwound")
        log.t = t
    bounds = [0] + starts + [log.t.size]
    parts = []
    for a, b in zip(bounds[:-1], bounds[1:]):
        part = _order(log.subset(slice(a, b)))
        if part.duration < SHORTEST:
            continue
        if len(bounds) > 2:
            part.meta["part"] = len(parts) + 1
            part.warnings.append("the log's time starts again in the file (a restart, or "
                                 "another flight): this is one part of it")
        part.gaps = _gaps(part)
        _heights(part)
        _flag(part)
        parts.append(part)
    return parts


def split_by(log, values, label):
    """One log for each value of a column, such as the flight number."""
    found = [v for v in np.unique(values[np.isfinite(values)])]
    if len(found) < 2:
        return [log]
    out = []
    for value in found:
        part = log.subset(values == value)
        part.meta[label] = int(value) if float(value).is_integer() else float(value)
        out.append(part)
    return out


__all__ = ["tidy", "split_by", "pressure_height", "speed_of_sound", "FlightLog"]
