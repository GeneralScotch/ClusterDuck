"""A flight log against the search on screen in OhDuck. No GUI code here.

Three things can be had from a searchday.Search:

    flight_of_search()  the run that fits best what was marked and seen, as a review.SimFlight,
                        with the spread of the search's runs so that the log can be placed in it
    rank()              every ready-made failure, and what is marked, held against the log: which
                        of them would give what the log shows
    save_flight(), load_flight()   the flown comparison, to be carried in a saved review

The log is never given to the search: nothing here changes it. The readings taken from a log are
scored as OhDuck scores what a person saw (evidence.py), so the two agree on what counts as close.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, field, replace

import numpy as np

from . import animation, evidence, ohduck, review, searchpack
from .flightlog.eventset import sim_from_animation
from .replay import Replay
from .weather import describe as weather_line

ORIGIN = "search"
RANK_RUNS = 149      # runs of each failure flown to tell them apart, at the standard detail
CLOSE = 1 / 3        # a failure this likely against the best cannot be told from it
UNLIKELY = 1 / 30    # and one less likely than this is all but ruled out
FAR_OFF = 3.0        # standard deviations: further than this, a run does not give the reading
GPS_GAP = 15.0       # s: the last GPS fix must be this near the landing to say where it came down
MARKED = "marked"    # the key of what is marked, where it is none of the ready-made failures
TOKEN = "review"     # ties the saved files of a flown comparison together
FLIGHT, ANIMATION, DATA = "flight.json", "animation.npz", "replay.npz"
FILES = (FLIGHT, ANIMATION, DATA)


# --- the run that fits best ---------------------------------------------------------------------

def spread_of_search(record, weights=None):
    """What the runs of a search did, each counted by its weight, for placing a logged flight
    among them: as review.spread_of does for a report, with "weights" for every list. Run 0, the
    one with no scatter, and runs that did not fly are not counted."""
    weights = np.ones(record.runs) if weights is None else np.array(weights, float)
    weights[0] = 0.0
    apogee = np.asarray(record["apogee"], float)
    flew = np.isfinite(apogee) & (apogee > 1.0) & (weights > 0)
    land = np.asarray(record["land"], float)[:, 0]
    out, kept = {}, {}
    for key, values in (("apogee", apogee), ("landing_time", land[:, 2]),
                        ("landing_distance", np.hypot(land[:, 0], land[:, 1]))):
        ok = flew & np.isfinite(values)
        if ok.any():
            out[key], kept[key] = values[ok], weights[ok]
    out["weights"] = kept
    return out


def _told(search):
    """What the runs are weighed by, in words: the observations other than the GPS fix."""
    names = [evidence.NAMES[item["kind"]] for item in search.observations
             if item["kind"] in evidence.NAMES]
    return ", ".join(dict.fromkeys(name[0].lower() + name[1:] for name in names))


def flight_of_search(search, progress=None, replay_progress=None, say=None):
    """The run of the search that fits best, as a review.SimFlight. search is a snapshot that
    belongs to the caller: it is flown here if it has no runs yet. progress(done, total) is told
    how far that has got, replay_progress(part) how far the run being watched is. Raises
    ValueError or OSError."""
    say = say or (lambda text: None)
    if search.record is None or not search.segments:
        say("Flying what is marked")
        search.fly(progress)
    say("Flying the run that fits best")
    run = search.best_run()
    settings = search.run_inputs(run)[0]
    a = search.best_flight(replay_progress)
    fix = search.fix()
    spread = spread_of_search(search.record, search.weights)
    notes = [f"run {run} of {search.record.runs - 1}, the one that fits best",
             f"weather: {weather_line(search.settings)}"]
    warnings = []
    if fix is not None:
        spread.pop("apogee", None)
        warnings.append(f"The search is flown on from your last GPS fix, at {fix[3]:.0f} s: the "
                        "simulation has nothing before it, so the climb is not compared.")
    told = _told(search)
    if told or fix is not None:
        given = " and ".join(filter(None, (told, "your last GPS fix" if fix is not None else "")))
        warnings.append(f"The search already knows {given}. Where that came from the same flight "
                        "computer or tracker as this log, agreeing with it proves nothing.")
    flight = review._flight(f"{search.name}: {search.case().name}", ORIGIN, a, settings, spread,
                            notes, search.vehicle)
    flight.warnings = warnings + flight.warnings
    flight.source = search.source
    if fix is not None:
        flight.series.begins = float(flight.series.t[0])
    return flight


# --- what the log says --------------------------------------------------------------------------

# kind -> (label, unit, digits), in the order shown
READINGS = {"apogee": ("Apogee", "m", 0), "apogee_time": ("Time to apogee", "s", 1),
            "rate_early": ("Fall, upper half", "m/s", 1), "rate_late": ("Fall at landing", "m/s", 1),
            "landing_time": ("Landed at", "s", 0), "found": ("From the last fix", "m", 0)}


def readings_of_log(logged):
    """(readings, notes): what a log says that a run can be held against, as evidence.Observation,
    and why anything usual is missing. logged is review.series_of_log's."""
    out, notes = [], []
    top, at = review._apogee(logged)
    if not (np.isfinite(top) and top > 10.0):
        return out, ["The log has no height to speak of."]
    out.append(evidence.Observation("apogee", float(top)))
    events = logged.times("apogee")
    at = float(events[0]) if events else float(at)
    if at > 0:
        out.append(evidence.Observation("apogee_time", at))
    half = review._half_height_time(logged)
    if np.isfinite(half) and half - at > 1.0:
        height = float(np.interp(half, logged.t[np.isfinite(logged.altitude)],
                                 logged.altitude[np.isfinite(logged.altitude)]))
        out.append(evidence.Observation("rate_early", float((top - height) / (half - at))))
    else:
        notes.append("The log stops before the rocket is half way down.")
    landed = logged.times("landing")
    if not landed:
        notes.append("The log has no landing, so the time down and the last descent rate are not "
                     "used.")
        return out, notes
    land = float(landed[-1])
    rate = review._descent_rate(logged, land - 8.0, land - 1.5)
    if np.isfinite(rate):
        out.append(evidence.Observation("rate_late", float(rate)))
    out.append(evidence.Observation("landing_time", land))
    if logged.east is None:
        notes.append("The log has no GPS, so where it came down is not used.")
        return out, notes
    ok = np.flatnonzero(np.isfinite(logged.east) & np.isfinite(logged.north))
    if not ok.size or logged.t[ok[-1]] < land - GPS_GAP:
        notes.append("The log's GPS stops before the landing, so where it came down is not "
                     "used.")
        return out, notes
    near = ok[logged.t[ok] >= land - 2.0]
    near = near if near.size else ok[-1:]
    out.append(evidence.Observation("found", east=float(np.median(logged.east[near])),
                                    north=float(np.median(logged.north[near]))))
    return out, notes


# --- which failure fits -------------------------------------------------------------------------

@dataclass
class Rank:
    key: str
    name: str
    fit: float                 # how likely the log is under it, against the best (1)
    verdict: str
    values: dict = field(default_factory=dict)   # kind of reading -> what its runs usually give
    marked: bool = False       # it is what is marked in OhDuck


@dataclass
class Ranking:
    readings: list             # [{"kind", "value"}], what the log says
    rows: list                 # Rank, the best first
    summary: str
    notes: list = field(default_factory=list)

    def to_dict(self):
        return _plain(asdict(self))

    @classmethod
    def from_dict(cls, values):
        """Raises ValueError if it is not one."""
        try:
            rows = [Rank(str(r["key"]), str(r["name"]), float(r["fit"]), str(r["verdict"]),
                         {k: _number(v) for k, v in r["values"].items() if k in READINGS},
                         bool(r["marked"])) for r in values["rows"]]
            readings = [{"kind": str(r["kind"]), "value": _number(r["value"])}
                        for r in values["readings"] if r["kind"] in READINGS]
            return cls(readings, rows, str(values["summary"]), [str(n) for n in values["notes"]])
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("the failures ranked could not be read") from exc


def _number(value):
    return float("nan") if value is None else float(value)


def _plain(value):
    """For JSON: NaN as null."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return None if isinstance(value, float) and not math.isfinite(value) else value


def cases_to_rank(search):
    """(cases, key of the one marked): the ready-made failures, and what is marked in OhDuck if
    it is none of them."""
    cases = list(search.cases)
    preset = search.preset()
    if preset is not None:
        return cases, preset.key
    marked = search.case()
    cases.append(replace(marked, key=MARKED, name=f"As marked: {marked.name}"))
    return cases, MARKED


def _likelihood(record, readings):
    """The log of how likely a case's runs make the readings, taken together (to a constant)."""
    total = np.zeros(record.runs)
    for reading in readings:
        total += evidence.score(record, reading)
    total = total[1:]
    top = total.max()
    return float(top + np.log(np.mean(np.exp(total - top))))


def _typical(record, reading):
    """What a case's runs usually give for a reading; for the landing place, how far from the
    log's last fix they usually come down."""
    values = evidence.predicted(record, reading)[1:]
    if reading.kind == "found":
        values = np.hypot(values[:, 0] - reading.east, values[:, 1] - reading.north)
    values = values[np.isfinite(values)]
    return float(np.median(values)) if values.size else float("nan")


def _names(rows):
    names = [f"“{row.name}”" for row in rows]
    if len(names) > 4:
        names = names[:3] + [f"{len(names) - 3} others"]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def rank(search, logged, progress=None, say=None):
    """Every ready-made failure, and what is marked, held against a log: a Ranking. search is a
    snapshot that belongs to the caller. A failure with two quite different outcomes, such as
    falling nose first or tumbling, is held as two. All are flown together from the pad, with the
    search's weather; the GPS fix and what was seen are left out, so the log alone decides.
    Raises ValueError."""
    say = say or (lambda text: None)
    readings, notes = readings_of_log(logged)
    if not readings:
        raise ValueError("the log has nothing to hold a failure against: it needs a height "
                         "of at least 10 m")
    cases, marked = cases_to_rank(search)
    cases = [shape for case in cases
             for shape in ohduck.variants(search.vehicle, search.settings, case)]
    say(f"Flying {len(cases)} ways it could have gone")
    records = ohduck.fly_cases(search.vehicle, search.settings, cases,
                               searchpack.scaled(RANK_RUNS, search.detail), search.ground,
                               search.bias(), progress)
    likely = np.array([_likelihood(record, readings) for record in records])
    fit = np.exp(likely - likely.max())
    rows = []
    for i in np.argsort(-fit, kind="stable"):
        case, record = cases[i], records[i]
        verdict = ("fits best" if not rows else "fits as well" if fit[i] >= CLOSE
                   else "less likely" if fit[i] >= UNLIKELY else "unlikely")
        rows.append(Rank(case.key, case.name, float(fit[i]), verdict,
                         {r.kind: _typical(record, r) for r in readings}, case.key == marked))
    close = [row for row in rows if row.fit >= CLOSE]
    if len(close) == 1:
        summary = f"{_names(close)} fits the log best."
    else:
        summary = (f"{_names(close)} fit the log about equally well: the log cannot tell them "
                   "apart.")
    best = records[int(np.argmax(fit))]
    off = [READINGS[r.kind][0].lower() for r in readings
           if not np.nanmin(evidence.misses(best, r)[0][1:], initial=np.inf) <= FAR_OFF]
    if off:
        summary += (f" But none of its runs comes near the log for: {', '.join(off)}. Something "
                    "differs that no case covers, such as the motor, the drag, the wind or "
                    "another failure.")
    covered = [name for case in cases for name in case.covers]
    if covered:
        notes.append("Flown as “nothing opened”, which they come to: " + "; ".join(
            dict.fromkeys(covered)) + ".")
    notes.append(f"The log is taken to be from the {records[0].bodies[0].lower()}. Each case "
                 "was flown from the pad in the search's weather; your GPS fix and what you saw "
                 "are not used here.")
    return Ranking([{"kind": r.kind, "value": r.value if r.kind != "found" else 0.0}
                    for r in readings], rows, summary, notes)


# --- carrying a flown comparison in a saved review ------------------------------------------------

def save_flight(folder, flight):
    """Write a comparison with a search into a folder (FILES). Raises ValueError or OSError."""
    if flight.source is None or flight.vehicle is None:
        raise ValueError("this search has no design to save the comparison with")
    flight.animation.save(os.path.join(folder, ANIMATION), TOKEN)
    Replay(flight.source, list(flight.vehicle.curves), flight.settings,
           {}).save(os.path.join(folder, DATA), TOKEN)
    spread = dict(flight.spread or {})
    weights = spread.pop("weights", {})
    with open(os.path.join(folder, FLIGHT), "w", encoding="utf-8") as handle:
        json.dump({"title": flight.title, "notes": flight.notes, "warnings": flight.warnings,
                   "begins": flight.series.begins,
                   "spread": {k: np.asarray(v).tolist() for k, v in spread.items()},
                   "weights": {k: np.asarray(v).tolist() for k, v in weights.items()}}, handle)


def load_flight(folder):
    """The comparison save_flight() kept, as a review.SimFlight. Raises ValueError or OSError."""
    try:
        with open(os.path.join(folder, FLIGHT), encoding="utf-8") as handle:
            values = json.load(handle)
        spread = {k: np.asarray(v, float) for k, v in values["spread"].items()}
        spread["weights"] = {k: np.asarray(v, float) for k, v in values["weights"].items()}
        title, begins = str(values["title"]), float(values["begins"])
        notes = [str(n) for n in values["notes"]]
        warnings = [str(n) for n in values["warnings"]]
    except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"the comparison saved with the review could not be read: {exc}") from exc
    a = animation.Animation.load(os.path.join(folder, ANIMATION), TOKEN)
    replay = Replay.load(os.path.join(folder, DATA), TOKEN)
    series = review.series_of_animation(a, "Simulation",
                                        getattr(replay.settings, "rail_length", None))
    series.begins = begins
    flight = review.SimFlight(title, ORIGIN, a, series, sim_from_animation(a.events),
                              replay.settings, spread, notes, warnings, replay.vehicle())
    flight.source = replay.source
    return flight
