"""OpenRocket's motor database (SQLite): reading it and copying it into ClusterDuck."""

from __future__ import annotations

import hashlib
import math
import os
import pathlib
import shutil
import sqlite3
import struct
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUNDLED = os.path.join(ROOT, "motors", "openrocket_motors.db")  # ClusterDuck's own copy

SOURCE_RANK = {"cert": 0, "mfr": 1}
SOURCE_NAMES = {"cert": "certification data", "mfr": "manufacturer data",
                "user": "user-contributed data"}


def openrocket_folder():
    """Where OpenRocket keeps its settings and motor files."""
    if sys.platform == "win32":
        return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "OpenRocket")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/OpenRocket")
    return os.path.expanduser("~/.openrocket")


def openrocket_database():
    return os.path.join(openrocket_folder(), "libraries", "motors", "motors.db")


def default_database():
    """ClusterDuck's copy if there is one, else OpenRocket's own file, else None."""
    for path in (BUNDLED, openrocket_database()):
        if os.path.isfile(path):
            return path
    return None


def openrocket_sources():
    """What ClusterDuck takes from OpenRocket: motor files you added there, then the database."""
    found = []
    folder = os.path.join(openrocket_folder(), "ThrustCurves")
    if os.path.isdir(folder):
        found.append(folder)
    database = default_database()
    if database:
        found.append(database)
    return found


def digest(time, thrust, total_mass, prop_mass, length):
    """The identifier OpenRocket stores with each motor in a .ork file.

    An MD5 over time (ms), motor mass at each point (0.1 g), CG position (mm) and
    thrust (mN). Masses in kg, length in m.
    """
    time, thrust = np.asarray(time, float), np.asarray(thrust, float)
    impulse = np.concatenate(([0.0], np.cumsum(0.5 * (thrust[1:] + thrust[:-1]) * np.diff(time))))
    if impulse[-1] <= 0:
        return ""
    mass = total_mass - prop_mass * impulse / impulse[-1]
    blocks = ((0, time * 1000), (2, mass * 10000),
              (4, np.full(len(time), length / 2 * 1000)), (5, thrust * 1000))
    md5 = hashlib.md5()
    for kind, values in blocks:
        whole = np.floor(np.nextafter(values, np.inf) + 0.5).astype(np.int64)
        md5.update(struct.pack(f">ii{len(whole)}i", kind, len(whole), *whole.tolist()))
    return md5.hexdigest()


def read_curves(path):
    """Every thrust curve in a motor database, best curve of each motor first.

    The database is opened read-only. Returns a list of dictionaries in SI units.
    """
    uri = pathlib.Path(path).resolve().as_uri() + "?mode=ro"
    connection = None
    try:
        connection = sqlite3.connect(uri, uri=True)
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """select c.id curve, c.source, m.id motor, m.designation, m.common_name,
                      m.diameter, m.length, m.propellant_weight prop, m.total_weight total,
                      m.total_impulse impulse, m.max_thrust peak, m.burn_time burn,
                      f.name maker, f.abbrev
               from thrust_curves c join motors m on m.id = c.motor_id
                    join manufacturers f on f.id = m.manufacturer_id""").fetchall()
        points = {}
        for curve, t, f in connection.execute(
                "select curve_id, time_seconds, force_newtons from thrust_data "
                "order by curve_id, time_seconds, id"):
            points.setdefault(curve, []).append((t, f))
    except sqlite3.Error as exc:
        raise ValueError(f"not a readable OpenRocket motor database ({exc})") from None
    finally:
        if connection is not None:
            connection.close()

    curves = []
    for row in rows:
        data = points.get(row["curve"], [])
        if len(data) < 2 or not (row["total"] or 0) > 0 or not (row["prop"] or 0) > 0:
            continue
        t, f = np.array(data, dtype=float).T
        total, prop = row["total"] / 1000, row["prop"] / 1000
        length = (row["length"] or 0) / 1000
        impulse = float(np.sum(0.5 * (f[1:] + f[:-1]) * np.diff(t)))
        if impulse <= 0:
            continue
        curves.append({
            "motor": row["motor"], "designation": row["designation"],
            "common_name": row["common_name"] or "",
            "manufacturer": row["abbrev"] or row["maker"], "maker_name": row["maker"],
            "diameter": (row["diameter"] or 0) / 1000, "length": length,
            "prop_mass": prop, "total_mass": total, "t": t, "f": f,
            "source": SOURCE_NAMES.get(row["source"], "unlabelled data"),
            "digest": digest(t, f, total, prop, length),
            "certified_impulse": row["impulse"] or 0.0,
            "rank": _rank(row, t, f, impulse),
        })
    curves.sort(key=lambda c: (c["maker_name"], c["designation"], c["motor"], c["rank"]))
    return curves


def _rank(row, t, f, impulse):
    """Order the curves of one motor: smaller is better.

    A curve that disagrees with the motor's certified total impulse by more than
    10 % goes last. Otherwise certification data comes before manufacturer data and
    that before the rest; ties go to the curve closest to the certified figures.
    """
    def error(value, certified):
        return abs(value - certified) / certified if certified and certified > 0 else 0.0

    off = error(impulse, row["impulse"])
    closeness = off + 0.5 * error(float(f.max()), row["peak"]) + 0.5 * error(float(t[-1]), row["burn"])
    if math.isnan(closeness):
        closeness = 1.0
    return (off > 0.10, SOURCE_RANK.get(row["source"], 2), round(closeness, 6), row["curve"])


def count(path):
    """(motors, curves) that ClusterDuck can use from a database."""
    curves = read_curves(path)
    return len({c["motor"] for c in curves}), len(curves)


def import_database(source=None, destination=BUNDLED):
    """Copy OpenRocket's motor database into ClusterDuck. Returns (motors, curves).

    The copy is checked before it replaces the previous one; the source is only read.
    """
    source = source or openrocket_database()
    if not os.path.isfile(source):
        raise ValueError(f"OpenRocket's motor database was not found at {source}. "
                         "Start OpenRocket once so it creates it, or give the path of motors.db.")
    if os.path.exists(destination) and os.path.samefile(source, destination):
        return count(destination)
    os.makedirs(os.path.dirname(os.path.abspath(destination)), exist_ok=True)
    partial = destination + ".part"
    try:
        shutil.copyfile(source, partial)
        found = count(partial)
        if not found[1]:
            raise ValueError(f"no usable thrust curves in {source}")
        os.replace(partial, destination)
    finally:
        if os.path.exists(partial):
            os.remove(partial)
    return found
