"""Altus Metrum computers (TeleMega, EasyMega, TeleMetrum, EasyMini, EasyTimer, TeleGPS): the
CSV that AltosUI's Export Data writes.

Checked against the exporter's own code (altoslib/AltosCSV.java, CSV format 6). The heading
starts with '#' and its columns come in groups, each there only when the computer has that
sensor:

    version,serial,flight[,call],time
    rssi,lqi                                    telemetry received over the radio
    state,state_name
    [acceleration][,pressure,altitude],height,speed[,temperature][,drogue_voltage,main_voltage]
    battery_voltage
    motor_pressure
    accel_x,accel_y,accel_z                     3-axis accelerometer
    gyro_roll,gyro_pitch,gyro_yaw,mag_x,mag_y,mag_z,tilt
    pyro,<one column for each pyro channel>
    connected,locked,nsat,latitude,longitude,altitude,year,month,day,hour,minute,second,
        pad_dist,pad_range,pad_az,pad_el,pdop,hdop,vdop
    sat01 ... sat32

'altitude' appears twice: barometric before 'height', GPS after 'longitude'. Values are metric:
m, m/s, m/s², Pa or hPa (see _pressure_unit), °C, V, degrees per second, gauss, degrees. Time is in s from when the
computer saw boost, so the pad comes before 0.
"""

from __future__ import annotations

import datetime as dt

import numpy as np

from .model import PYRO, FlightLog, LogError
from .units import to_si

KEY = "altos"
DEVICE = "Altus Metrum"
FIRST = ("version", "serial", "flight")
# column -> (channel, unit)
_SIMPLE = {
    "acceleration": ("accel", "m/s2"),
    "height": ("altitude", "m"),
    "speed": ("velocity", "m/s"),
    "temperature": ("temperature", "c"),
    "battery_voltage": ("battery", "v"),
    "accel_x": ("accel_x", "m/s2"),
    "accel_y": ("accel_y", "m/s2"),
    "accel_z": ("accel_z", "m/s2"),
    "gyro_roll": ("gyro_x", "deg/s"),
    "gyro_pitch": ("gyro_y", "deg/s"),
    "gyro_yaw": ("gyro_z", "deg/s"),
    "mag_x": ("mag_x", "gauss"),
    "mag_y": ("mag_y", "gauss"),
    "mag_z": ("mag_z", "gauss"),
    "tilt": ("tilt", "deg"),
    "nsat": ("gps_sats", None),
    "drogue_voltage": (PYRO + "drogue", "v"),
    "main_voltage": (PYRO + "main", "v"),
    "pyro": ("pyro_battery", "v"),
}
_GPS_END = ("connected", "locked", "nsat", "latitude", "longitude", "altitude", "year", "month",
            "day", "hour", "minute", "second", "pad_dist", "pad_range", "pad_az", "pad_el",
            "pdop", "hdop", "vdop")
_TEXT = ("call", "state_name")


def _names(table):
    return [h.strip().lower() for h in table.header]


def sniff(table):
    """How sure it is that the table is an AltosUI export, from 0 to 1."""
    names = _names(table)
    if tuple(names[:3]) == FIRST and "time" in names[:5]:
        return 1.0
    return 0.0


def _start_time(table, index, t, locked):
    """The UTC time at t = 0, from the first GPS fix, or None."""
    columns = [index.get(name) for name in ("year", "month", "day", "hour", "minute", "second")]
    if None in columns:
        return None
    values = [table.numbers(i) for i in columns]
    for k in np.flatnonzero(locked):
        year, month, day, hour, minute, second = (v[k] for v in values)
        if not all(np.isfinite([year, month, day, hour, minute, second])) or year < 1:
            continue
        try:
            stamp = dt.datetime(int(year) + (2000 if year < 100 else 0), int(month), int(day),
                                int(hour), int(minute), int(second), tzinfo=dt.timezone.utc)
        except ValueError:
            continue
        return (stamp - dt.timedelta(seconds=float(t[k]))).isoformat()
    return None


def _pressure_unit(values):
    """The exporter's code was read as giving hPa, but real exports (two EasyMinis and a
    TeleMetrum) hold Pa. The two cannot be confused: air is at most some 1100 hPa, and no log
    stays where it is under 2000 Pa, some 26 km up."""
    finite = values[np.isfinite(values)]
    return "pa" if finite.size and float(np.max(finite)) > 2000.0 else "hpa"


def read(table, source=""):
    """The log in an AltosUI CSV export (one per flight number in it)."""
    names = _names(table)
    if sniff(table) < 1.0:
        raise LogError("this is not an AltosUI export")
    index = {}
    for i, name in enumerate(names):
        index.setdefault(name, i)   # the first of a repeated name: barometric altitude
    gps = index.get("latitude")
    t = table.numbers(index["time"])
    data, extra, notes = {}, {}, {}
    used = {index["time"]}
    for name, (channel, unit) in _SIMPLE.items():
        if name in index:
            values = table.numbers(index[name])
            data[channel] = to_si(values, unit) if unit else values
            used.add(index[name])
    if "pyro_battery" in data:
        extra["pyro_battery"] = data.pop("pyro_battery")
    if "pressure" in index:
        values = table.numbers(index["pressure"])
        data["pressure"] = to_si(values, _pressure_unit(values))
        used.add(index["pressure"])
    # the barometric altitude is the 'altitude' before 'height'; the GPS one follows 'longitude'
    for i, name in enumerate(names):
        if name != "altitude":
            continue
        if gps is not None and i > gps:
            data["gps_altitude"] = table.numbers(i)
        else:
            data["altitude_asl"] = table.numbers(i)
        used.add(i)
    # the pyro channels: the columns after 'pyro' up to the GPS group or the end
    if "pyro" in index:
        end = index.get("connected", len(names))
        for i in range(index["pyro"] + 1, end):
            data[PYRO + names[i]] = table.numbers(i)
            used.add(i)
    if "state" in index:
        data["state"] = table.numbers(index["state"])
        used.add(index["state"])
    states = {}
    if "state" in index and "state_name" in index:
        for number, label in zip(data["state"], table.text(index["state_name"])):
            if np.isfinite(number) and label.strip():
                states.setdefault(int(number), label.strip())
    locked = np.ones(t.size, bool)
    if gps is not None:
        lat, lon = table.numbers(gps), table.numbers(index["longitude"])
        if "locked" in index:
            locked = table.numbers(index["locked"]) == 1
        locked &= np.isfinite(lat) & ~((lat == 0) & (lon == 0))
        data["latitude"] = np.where(locked, lat, np.nan)
        data["longitude"] = np.where(locked, lon, np.nan)
        if "gps_altitude" in data:
            data["gps_altitude"] = np.where(locked, data["gps_altitude"], np.nan)
        used.update(index[name] for name in ("latitude", "longitude") if name in index)
    if "accel" in data:
        if "accel_x" in data:
            notes["accel"] = "the computer's main accelerometer"
        else:
            notes["accel"] = ("as AltosUI exports it: from an accelerometer if the computer has "
                              "one, otherwise worked out from the barometer")
    notes["velocity"] = "the computer's own estimate"
    for i, name in enumerate(names):
        if i in used or name in _TEXT or name in FIRST:
            continue
        values = table.numbers(i)
        if np.isfinite(values).any():
            extra[name] = values
    # AltosUI's 'acceleration' has gravity taken out: 0 at rest, -g falling
    meta = {"time_zero": "boost, as the computer saw it", "format": "AltosUI CSV",
            "accel_rest": 0.0,
            "csv_version": _first(table.numbers(index["version"]))}
    serial = _first(table.numbers(index["serial"]))
    if serial is not None:
        meta["serial"] = int(serial)
    if "call" in index:
        calls = [c.strip() for c in table.text(index["call"]) if c.strip()]
        if calls:
            meta["callsign"] = calls[0]
    if gps is not None:
        start = _start_time(table, index, t, locked)
        if start:
            meta["utc_at_zero"] = start
    log = FlightLog(t=t, data=data, device=DEVICE, reader="Altus Metrum (AltosUI CSV)",
                    checked=True, source=source, meta=meta, states=states, notes=notes,
                    extra=extra)
    flights = table.numbers(index["flight"])
    return log, flights


def _first(values):
    finite = values[np.isfinite(values)]
    return float(finite[0]) if finite.size else None
