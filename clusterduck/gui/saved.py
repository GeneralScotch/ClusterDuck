"""Simulation settings and whole simulations saved to files. No GUI code here.

A settings file (.cdconfig) holds the Simulate tab only. A simulation file (.cdsim) is a zip
holding those settings, the motor choice on the Design tab, and copies of the design, its own
thrust curves and any weather file, so it can be opened again on another computer.
"""

from __future__ import annotations

import json
import os
import re
import zipfile
import zlib

from . import jobs

SETTINGS_EXT = ".cdconfig"
SIMULATION_EXT = ".cdsim"
FOLDER = os.path.join(jobs.ROOT, "simulations")
OPENED = os.path.join(FOLDER, "opened")   # where opened simulations are unpacked
VERSION = 1
CURVE_TYPES = (".eng", ".rse")
DESIGN_KEYS = ("config", "motor")         # owned by the Design tab
# kept in this computer's preferences, not in a file: the speed is about the computer, and the
# OhDuck tab's detail about how long its user will wait
MACHINE_KEYS = ("speed", "search_detail")
_INSIDE = "simulation.json"


def settings_of(form):
    """The parts of the form a settings file keeps: everything but the design's own choices and
    what is about the computer it is on (a file may be opened on another)."""
    return {key: value for key, value in form.items()
            if key not in DESIGN_KEYS and key not in MACHINE_KEYS}


def _document(kind, form, **extra):
    return {"clusterduck": kind, "version": VERSION, "settings": settings_of(form), **extra}


def write_settings(path, form):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(_document("settings", form), handle, indent=2)


def _check(document, kind, name):
    if not isinstance(document, dict) or document.get("clusterduck") not in ("settings",
                                                                            "simulation"):
        raise ValueError(f"{name} is not a ClusterDuck {kind} file")
    if not isinstance(document.get("version"), int) or document["version"] > VERSION:
        raise ValueError(f"{name} was saved by a newer ClusterDuck")
    if not isinstance(document.get("settings"), dict):
        raise ValueError(f"{name} holds no settings")
    return document


def read_settings(path):
    """The settings saved in a settings file, or in a simulation file (its design is ignored)."""
    name = os.path.basename(path)
    if zipfile.is_zipfile(path):
        return _read_inside(path)["settings"]
    try:
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
    except UnicodeDecodeError:
        raise ValueError(f"{name} is not a ClusterDuck settings file") from None
    except json.JSONDecodeError as exc:
        raise ValueError(f"{name} is damaged ({exc.msg}, line {exc.lineno})") from None
    return _check(document, "settings", name)["settings"]


def apply_settings(saved, defaults, motors):
    """The form to show for saved settings, and notes on anything that could not be used.

    Missing settings take their default, unknown ones are ignored, and motors forced to fail
    are kept only if the design has that many motors.
    """
    form, notes = dict(defaults), []
    for key, default in defaults.items():
        if key in DESIGN_KEYS or key in MACHINE_KEYS or key not in saved:
            continue
        value = saved[key]
        if key == "fail_motor":
            numbers = [n for n in value if isinstance(n, int) and not isinstance(n, bool)] \
                if isinstance(value, list) else []
            kept = [n for n in numbers if 1 <= n <= motors]
            if len(kept) < len(numbers):
                notes.append(f"Motors forced to fail ({', '.join(map(str, numbers))}) were not "
                             f"set: the design has {motors} motor{'s' * (motors != 1)}.")
            form[key] = kept
        elif isinstance(default, bool):
            if isinstance(value, bool):
                form[key] = value
            else:
                notes.append(f"{jobs.LABELS.get(key, key)}: '{value}' ignored.")
        elif not isinstance(value, (str, int, float)) or isinstance(value, bool):
            notes.append(f"{jobs.LABELS.get(key, key)}: '{value}' ignored.")
        elif key in jobs.CHOICES and str(value) not in jobs.CHOICES[key]:
            notes.append(f"{jobs.LABELS.get(key, key)}: '{value}' is not one of the choices; "
                         f"kept '{default}'.")
        else:
            form[key] = str(value)
    return form, notes


# --- whole simulations -----------------------------------------------------


def _curves(design, motor_paths):
    """The user's own thrust curve files the design is read with (not OpenRocket's database)."""
    found = []
    folder = os.path.dirname(os.path.abspath(design))
    found += [os.path.join(folder, n) for n in sorted(os.listdir(folder))
              if n.lower().endswith(CURVE_TYPES)]
    for path in motor_paths:
        if os.path.isdir(path):
            for where, _, names in os.walk(path):
                found += [os.path.join(where, n) for n in sorted(names)
                          if n.lower().endswith(CURVE_TYPES)]
        elif os.path.isfile(path) and path.lower().endswith(CURVE_TYPES):
            found.append(path)
    unique, seen = [], set()
    for path in found:
        real = os.path.normcase(os.path.realpath(path))
        if real not in seen:
            seen.add(real)
            unique.append(path)
    return unique


def _safe(name, fallback="file"):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .") or fallback


def write_simulation(path, form, design, motor_paths):
    """Save the settings, the design and the files it needs in one zip file."""
    design_name = _safe(os.path.basename(design), "design.ork")
    names = {design_name.lower()}
    curves = []
    for curve in _curves(design, motor_paths):
        name, number = _safe(os.path.basename(curve)), 1
        stem, ext = os.path.splitext(name)
        while name.lower() in names:  # two folders may hold files of the same name
            number += 1
            name = f"{stem}_{number}{ext}"
        names.add(name.lower())
        curves.append((curve, name))
    settings = settings_of(form)
    weather = None
    file = str(form.get("weather_file", "")).strip()
    if file and os.path.isfile(file):
        weather = _safe(os.path.basename(file), "weather")
        settings["weather_file"] = ""  # set again to the unpacked copy when opened
    document = _document("simulation", form, design=design_name, curves=[n for _, n in curves],
                         weather_file=weather,
                         choices={key: form.get(key, "") for key in DESIGN_KEYS})
    document["settings"] = settings
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(_INSIDE, json.dumps(document, indent=2))
        bundle.write(design, design_name)
        for curve, name in curves:
            bundle.write(curve, name)
        if weather:
            bundle.write(file, f"weather/{weather}")


def _read_inside(path):
    name = os.path.basename(path)
    try:
        with zipfile.ZipFile(path) as bundle:
            document = json.loads(bundle.read(_INSIDE).decode("utf-8"))
    except KeyError:
        raise ValueError(f"{name} is not a ClusterDuck simulation file") from None
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, UnicodeDecodeError,
            json.JSONDecodeError):
        raise ValueError(f"{name} is damaged") from None
    return _check(document, "simulation", name)


def _plain(name):
    """A file name to unpack only if it cannot point outside the folder."""
    return isinstance(name, str) and name and name == _safe(name) and name not in (".", "..")


def open_simulation(path, parent=None):
    """Unpack a simulation file. Returns (design path, settings, design choices, folder)."""
    parent = parent or OPENED
    document = _read_inside(path)
    name = os.path.basename(path)
    design = document.get("design")
    curves = document.get("curves") or []
    weather = document.get("weather_file")
    if not _plain(design) or not design.lower().endswith(".ork"):
        raise ValueError(f"{name} holds no design")
    if not isinstance(curves, list) or not all(_plain(c) and c.lower().endswith(CURVE_TYPES)
                                               for c in curves):
        raise ValueError(f"{name} lists thrust curve files that cannot be used")
    if weather is not None and not _plain(weather):
        raise ValueError(f"{name} lists a weather file that cannot be used")
    wanted = [design, *curves] + ([f"weather/{weather}"] if weather else [])
    contents = {}
    try:
        with zipfile.ZipFile(path) as bundle:
            for member in wanted:
                contents[member] = bundle.read(member)
    except KeyError:
        raise ValueError(f"{name} is incomplete: the file {member} is not in it") from None
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError):
        raise ValueError(f"{name} is damaged and cannot be opened") from None
    folder = _folder_for(parent, os.path.splitext(name)[0], contents)
    for member, data in contents.items():
        target = os.path.join(folder, *member.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as handle:
            handle.write(data)
    settings = dict(document["settings"])
    if weather:
        settings["weather_file"] = os.path.join(folder, "weather", weather)
    choices = document.get("choices") if isinstance(document.get("choices"), dict) else {}
    choices = {key: str(choices.get(key, "") or "") for key in DESIGN_KEYS}
    return os.path.join(folder, design), settings, choices, folder


def _folder_for(parent, stem, contents):
    """parent/stem, reused if it holds exactly these files, else a new parent/stem_N."""
    stem, number = _safe(stem, "simulation"), 1
    while True:
        folder = os.path.join(parent, stem if number == 1 else f"{stem}_{number}")
        if not os.path.exists(folder) or _holds(folder, contents):
            return folder
        number += 1


def _holds(folder, contents):
    present = sorted(os.path.relpath(os.path.join(w, n), folder).replace(os.sep, "/")
                     for w, _, names in os.walk(folder) for n in names)
    if present != sorted(contents):
        return False
    for member, data in contents.items():
        with open(os.path.join(folder, *member.split("/")), "rb") as handle:
            if handle.read() != data:
                return False
    return True
