"""What the Review tab flies to compare a log with: the options for each kind of simulation.

The Set up tab's settings and a saved simulation's are turned into the command line options a
run is made from, with the weather of the launch day if that is wanted: a launch time and,
unless the Set up tab's site is wanted, the place the log's GPS puts the pad.
"""

from __future__ import annotations

import datetime as dt
import os

from .. import review
from . import jobs, saved
from .ohduck_tab import search_arguments, with_site

AS_SET_UP = "As set in Set up"
LAUNCH_DAY = "Of the launch day"
WEATHER = (AS_SET_UP, LAUNCH_DAY)


def launch_time(log, zero=None):
    """'2026-07-12 13:00' for the moment of liftoff if the log says (from a GPS time), else ''.
    zero: when liftoff was in the log's own time, for a log whose GPS time is that of its
    first sample rather than of liftoff."""
    if log is None:
        return ""
    stamp = log.meta.get("utc_at_zero")
    if stamp is None and zero is not None and log.t.size:
        try:
            first = dt.datetime.fromisoformat(log.meta.get("utc_at_t0"))
            stamp = (first + dt.timedelta(seconds=float(zero - log.t[0]))).isoformat()
        except (TypeError, ValueError):
            stamp = None
    try:
        return dt.datetime.fromisoformat(stamp).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return ""


def pad_site(log, zero=0.0):
    """'latitude, longitude' of the pad from the log's GPS, or ''."""
    if log is None or not (log.has("latitude") and log.has("longitude")):
        return ""
    found = review.pad_position(log, zero)
    return "" if found is None else f"{found[0]:.6f}, {found[1]:.6f}"


def options(design_path, motor_paths, form, scratch, weather=AS_SET_UP, when="", site=""):
    """The parsed options for the nominal run of a design and form (terrain is left out: it
    is a download, and the nominal run is compared in the air)."""
    form = {**form, "terrain": False}
    arguments = jobs.run_arguments(design_path, motor_paths, form, scratch)
    if weather == LAUNCH_DAY and when.strip():
        arguments = with_site(arguments, site)
        arguments = search_arguments(arguments, form, when.strip(), False)
    return jobs.parse_options(arguments)


def from_simulation(path, scratch, weather=AS_SET_UP, when="", site=""):
    """(options, notes) for a saved simulation (.cdsim): its design, thrust curves and settings."""
    design, settings, choices, folder = saved.open_simulation(path)
    form, notes = saved.apply_settings(settings, jobs.default_form(), 99)
    form.update(choices)
    motors = [folder] + ([jobs.MOTORS] if os.path.isdir(jobs.MOTORS) else [])
    return options(design, motors, form, scratch, weather, when, site), notes
