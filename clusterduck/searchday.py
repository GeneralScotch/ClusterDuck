"""A search on the day: the flight being searched for, what is marked on its timeline and what was
seen, and the maps that follow. The OhDuck tab is a view of a Search; nothing here draws on
screen.

Times someone types are on their own clock (a video, an altimeter log, a stopwatch started at some
other moment). Lining up one event, liftoff or apogee, moves them all onto the flight's clock.
Positions are metres east and north of the pad.
"""

from __future__ import annotations

import copy
import datetime
import json
import math
import os
import re
from dataclasses import dataclass, replace

import numpy as np

from . import (animation, basemap, cli, evidence, offlinepage, ohduck, parallel, searchmap,
               searchpack, timeline)
from .replay import Source

# runs flown for what is on screen: one batch of the engine, fewer for staged designs, which
# are slower; and the runs added when few match what was seen. Both at the standard detail
# (searchpack.DETAIL)
LIVE_RUNS = {1: 249, 2: 149}
EXTRA_RUNS = {1: 499, 2: 249}
PLANNED_RUNS = 99   # only for the timeline, so the same at every detail
GPS = "gps_fix"       # the one observation that moves the start of the flights
FAR = 50_000.0        # m: a position further than this from the pad is a typing slip
ALL_KINDS = (GPS, *evidence.KINDS)
NAMES = {GPS: "Last GPS fix", **evidence.NAMES}
BEARINGS = {"n": 0, "ne": 45, "e": 90, "se": 135, "s": 180, "sw": 225, "w": 270, "nw": 315,
            "north": 0, "north-east": 45, "east": 90, "south-east": 135, "south": 180,
            "south-west": 225, "west": 270, "north-west": 315}


def live_runs(stages, detail=None):
    """(runs flown for what is on screen, runs added when few match) at a level of detail."""
    return (searchpack.scaled(LIVE_RUNS.get(stages, 99), detail),
            searchpack.scaled(EXTRA_RUNS.get(stages, 199), detail))


def parse_position(text, site):
    """(east, north) of a position someone typed: a grid reference, latitude and longitude, or a
    distance and compass bearing from the pad such as "450 m 070" or "1.2 km NE". Raises
    ValueError if it is none of these."""
    text = text.strip()
    found = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(m|km)\b\s*(?:,|at|on|bearing)?\s*"
                         r"(\d{1,3}(?:\.\d+)?|[a-z-]+)\s*(?:deg|°)?", text, re.IGNORECASE)
    if found:
        distance = float(found[1]) * (1000 if found[2].lower() == "km" else 1)
        way = found[3].lower()
        if way in BEARINGS:
            bearing = BEARINGS[way]
        else:
            try:
                bearing = float(way)
            except ValueError:
                raise ValueError(f"'{found[3]}' is not a compass bearing") from None
        east = distance * math.sin(math.radians(bearing))
        north = distance * math.cos(math.radians(bearing))
    else:
        from . import gridref

        if not text:
            raise ValueError("give a grid reference, latitude and longitude, or a distance and "
                             "bearing from the pad such as 450 m 070")
        latitude, longitude = gridref.parse(text)
        if not site:
            raise ValueError("the launch site is not set, so only a distance and bearing from "
                             "the pad can be used, such as 450 m 070")
        east, north = (float(v) for v in searchmap.east_north(site, latitude, longitude))
    if math.hypot(east, north) > FAR:
        raise ValueError(f"that is {math.hypot(east, north) / 1000:.0f} km from the pad")
    return east, north


def position_text(site, east, north):
    """The shortest words that name a point: its grid reference, else latitude and longitude,
    else where it is from the pad."""
    words = offlinepage.position(site, east, north)
    return words["ref"] or words["latlon"] or words["away"]


def describe_marks(vehicle, marks):
    """What a set of marks says happened, in words."""
    devices = [d.name for d in vehicle.rocket.recovery]
    many = vehicle.n_stages > 1

    def stage(k):
        return ohduck.stage_label(vehicle, k)

    def when(mark):
        if mark.at_apogee:
            return "at apogee"
        if mark.altitude is not None:
            return f"at {mark.altitude:.0f} m"
        return f"at {mark.time:.1f} s" if mark.time is not None else "at another moment"

    order = ("ignition", "separation", "charge", "deploy", "cord")
    said = []
    for key in sorted(marks, key=lambda k: (order.index(k.partition(":")[0]), k)):
        mark = marks[key]
        kind, _, number = key.partition(":")
        if mark.state == ohduck.PLANNED:
            continue
        if kind == "ignition":
            what, did, may = f"motor {number}", "did not light", "may not have lit"
        elif kind == "charge":
            who = f"{stage(int(number))}: " if many else ""
            what, did, may = f"{who}ejection charge", "did not fire", "may not have fired"
        elif kind == "separation":
            what, did, may = stage(int(number)), "did not separate", "may not have separated"
        elif kind == "deploy":
            what, did, may = devices[int(number)], "did not open", "may not have opened"
        else:
            what, did, may = "shock cord", "broke", "may have broken"
        if mark.state == ohduck.FAILED:
            said.append(f"{what} {did}")
        elif mark.state == ohduck.UNKNOWN:
            said.append(f"{what} {may}")
        elif mark.state == ohduck.DAMAGED:
            said.append(f"{what} opened with {100 * mark.drag:.0f} % of its drag")
        else:
            done = {"charge": "fired", "separation": "separated", "deploy": "opened",
                    "cord": "broke"}[kind]
            torn = f", damaged ({100 * mark.drag:.0f} % drag)" if mark.drag < 1 else ""
            said.append(f"{what} {done} {when(mark)}{torn}")
    text = "; ".join(said) or "as planned"
    return text[0].upper() + text[1:]


def _same_marks(a, b):
    def plain(marks):
        return {key: mark.to_dict() for key, mark in marks.items()
                if mark.state != ohduck.PLANNED}
    return plain(a) == plain(b)


@dataclass
class Segment:
    """Which inputs a stretch of a record's runs were flown with, for flying one again."""
    first: int     # the first run of the record it covers
    count: int
    offset: int    # that run's number in the inputs
    make: object   # () -> (settings, inputs)


class Search:
    def __init__(self, name, vehicle, settings, ground=None, base=None, source=None, when="",
                 cases=None, records=None, planned=None, pack_runs=0, folder="", pack=False,
                 detail=None):
        self.name, self.vehicle, self.settings = name, vehicle, settings
        self.ground, self.base, self.source, self.when = ground, base, source, when
        self.site = searchpack.site_of(settings)
        self.cases = cases if cases is not None else ohduck.cases(vehicle)
        self.pack = pack              # opened from a search pack
        self.records = records or {}  # runs already flown, by case key
        self.pack_runs = pack_runs    # and how many each had
        self.folder = folder          # the pack folder, or where results go
        self.planned = planned
        self.timeline = None if planned is None else timeline.build(vehicle, planned)
        self.set_detail(detail)
        self.marks = {}               # event key -> ohduck.Mark, times on the user's clock
        self.fall = "either"
        self.observations = []        # dicts, times on the user's clock
        self.anchor = None            # ("liftoff" or "apogee", its time on the user's clock)
        self.use_bias = False
        self.record = self.weights = None
        self.spots = []
        self.segments = []
        self._base_record = None
        self._base_segments = []
        self.extended = False         # extra runs have been flown for what was seen

    # --- making one -----------------------------------------------------------

    def set_detail(self, detail):
        """How many runs are flown from now on (ohduck.DETAIL). The runs a search pack holds stay
        as they were made."""
        self.detail = ohduck.detail_level(detail)
        self.runs, self.extra_runs = live_runs(self.vehicle.n_stages, self.detail)

    @classmethod
    def from_pack(cls, path, detail=None):
        """Open a search pack (its folder or pack.npz). Raises ValueError if it cannot be read."""
        pack = searchpack.Pack.load(path)
        vehicle = pack.vehicle()
        records = {case.key: record for case, record in zip(pack.cases, pack.records)}
        folder = path if os.path.isdir(path) else os.path.dirname(os.path.abspath(path))
        out = cls(pack.name, vehicle, pack.settings, pack.ground, pack.base, pack.source,
                  pack.when, pack.cases, records, records.get("planned", pack.records[0]),
                  pack.runs, folder, pack=True, detail=detail)
        out.fly()
        return out

    @classmethod
    def from_design(cls, args, folder, name, when="", say=None, progress=None, heights=None):
        """A search for a design flown with the options args (cli.build_parser), downloading the
        weather and terrain it needs, and flying the planned flight. Raises ValueError or OSError
        if it cannot be set up."""
        say = say or (lambda text: None)
        if getattr(args, "speed", None):
            parallel.set_speed(args.speed)
        parallel.set_workers(getattr(args, "workers", None))
        say("Reading the design")
        rocket, vehicle = cli.load_vehicle(args)
        source = Source.of(args)
        settings = cli.flight_settings(args, rocket, vehicle, folder, say)
        ground = searchpack.ground_for(searchpack.site_of(settings), say, heights)
        out = cls(name, vehicle, settings, ground, None, source, when, folder=folder,
                  detail=getattr(args, "search_detail", None))
        say("Flying the flight as planned")
        out.planned = ohduck.study(vehicle, settings, out.cases[0], PLANNED_RUNS, ground,
                                   progress=progress)
        out.records, out.pack_runs = {out.cases[0].key: out.planned}, PLANNED_RUNS
        out.timeline = timeline.build(vehicle, out.planned)
        return out

    # --- working in the background --------------------------------------------

    def snapshot(self):
        """A copy to fly or save in the background while this one goes on being changed."""
        out = copy.copy(self)
        out.vehicle = copy.deepcopy(self.vehicle)
        out.marks = dict(self.marks)
        out.observations = [dict(item) for item in self.observations]
        out.spots, out.segments = list(self.spots), list(self.segments)
        return out

    def flight_key(self):
        """What decides which flights are needed (the rest only weighs them)."""
        marks = {k: m.to_dict() for k, m in self.flight_marks().items()
                 if m.state != ohduck.PLANNED}
        return json.dumps([marks, self.fall, self.fix(), self.bias(), self.runs], sort_keys=True)

    def seen_key(self):
        """Everything that decides the weights."""
        return json.dumps([self.flight_key(), self.observations, self.anchor], sort_keys=True)

    def take(self, other):
        """Adopt the runs a snapshot flew, and weigh them by what has been seen since."""
        self._base_record, self._base_segments = other._base_record, other._base_segments
        self.base = other.base
        self.reweigh()

    def take_more(self, other):
        """Adopt the extra runs a snapshot flew."""
        self.record, self.weights = other.record, other.weights
        self.segments, self.spots, self.extended = other.segments, other.spots, True

    # --- what is marked and seen -------------------------------------------------

    @property
    def offset(self):
        """What the user's clock reads at liftoff, s."""
        if self.anchor is None:
            return 0.0
        kind, value = self.anchor
        return value - (self.timeline.apogee_time if kind == "apogee" else 0.0)

    def flight_marks(self):
        out = {}
        for key, mark in self.marks.items():
            if mark.time is not None:
                mark = replace(mark, time=max(mark.time - self.offset, 0.0))
            out[key] = mark
        return out

    def fix(self):
        """(east, north, height, time) of the last GPS fix, or None."""
        for item in self.observations:
            if item["kind"] == GPS:
                return (item["east"], item["north"], item["height"],
                        max(item["time"] - self.offset, 0.0))
        return None

    def evidence_list(self):
        """The observations that weigh the runs, on the flight's clock."""
        out = []
        for item in self.observations:
            if item["kind"] == GPS:
                continue
            seen = evidence.Observation.from_dict(item)
            if seen.kind == "landing_time" and seen.value is not None:
                seen.value -= self.offset
            if seen.kind == "lost_sight" and seen.time is not None:
                seen.time -= self.offset
            out.append(seen)
        return out

    def learned(self):
        """(m/s, degrees, finds) that past finds at this site point to, or None."""
        return evidence.learned_bias(self.site)

    def bias(self):
        learned = self.learned() if self.use_bias else None
        return None if learned is None else learned[:2]

    def preset(self):
        """The ready-made case that is exactly what is marked, or None."""
        marks = self.flight_marks()
        for case in self.cases:
            if _same_marks(case.marks, marks) and case.fall == self.fall:
                return case
        return None

    def case(self):
        """What is marked, as the case to fly."""
        preset = self.preset()
        if preset is not None:
            return preset
        name = describe_marks(self.vehicle, self.marks)
        if self.fall != "either":
            name += ", falling nose first" if self.fall == "nose" else ", tumbling"
        return ohduck.Case("search", name, self.flight_marks(), self.fall)

    def set_case(self, case):
        """Mark what a ready-made case says."""
        self.marks = {key: replace(mark, time=None if mark.time is None
                                   else mark.time + self.offset)
                      for key, mark in case.marks.items()}
        self.fall = case.fall

    # --- flying and weighing -------------------------------------------------------

    def _pack_segment(self, case, record, skip=0):
        tag = [c.key for c in self.cases].index(case.key)

        def make(case=case, tag=tag):
            return ohduck.prepare(self.vehicle, self.settings, case, self.pack_runs, self.ground,
                                  tag=tag)

        return make, record.runs - skip

    def pack_record(self):
        """(record, segments) where the search pack holds exactly what is marked, else None."""
        if not self.records or self.fix() is not None or self.bias() is not None:
            return None
        marks = self.flight_marks()
        alike = [c for c in self.cases if c.key in self.records and _same_marks(c.marks, marks)]
        exact = [c for c in alike if c.fall == self.fall]
        if exact:
            record = self.records[exact[0].key]
            make, count = self._pack_segment(exact[0], record)
            return record, [Segment(0, count, 0, make)]
        by_fall = {c.fall: c for c in alike}
        if self.fall == "either" and "nose" in by_fall and "tumble" in by_fall:
            first = self.records[by_fall["nose"].key]
            second = self.records[by_fall["tumble"].key]
            rest = ohduck.Record(second.bodies, {k: v[1:] for k, v in second.data.items()})
            make_a, count_a = self._pack_segment(by_fall["nose"], first)
            make_b, count_b = self._pack_segment(by_fall["tumble"], second, skip=1)
            return (ohduck.Record.join([first, rest]),
                    [Segment(0, count_a, 0, make_a), Segment(count_a, count_b, 1, make_b)])
        return None

    def fly(self, progress=None):
        """Get the runs of what is marked: the pack's where it holds just that, else flown now."""
        found = self.pack_record()
        if found:
            record, segments = found
        else:
            s, inputs = ohduck.prepare(self.vehicle, self.settings, self.case(), self.runs,
                                       self.ground, self.fix(), tag=1, bias=self.bias())
            record = ohduck.fly(self.vehicle, s, inputs, progress)
            segments = [Segment(0, record.runs, 0, lambda: (s, inputs))]
        self._base_record, self._base_segments = record, segments
        self.reweigh()

    def reweigh(self):
        """Weigh the runs by what has been seen: instant, with no flying."""
        if self._base_record is None:
            return
        self.record, self.segments = self._base_record, list(self._base_segments)
        self.extended = False
        seen = self.evidence_list()
        self.weights = evidence.weigh(self.record, seen) if seen else None
        self._map()

    def _map(self):
        self.spots = searchmap.spots(self.record, self.site, self.weights)

    def worth(self):
        """The number of runs that carry the weight of what was seen, or None with nothing seen."""
        return None if self.weights is None else evidence.worth(self.weights)

    def needs_more(self):
        return (self.weights is not None and not self.extended
                and self.worth() < evidence.FEW)

    def fly_more(self, progress=None):
        """Add runs with winds near those of the runs that match what was seen."""
        keep = []
        record, weights = evidence.more(self.vehicle, self.settings, self.case(),
                                        self._base_record, self.evidence_list(), self.ground,
                                        self.fix(), self.bias(), runs=self.extra_runs,
                                        progress=progress, keep=keep)
        s, inputs = keep[0]
        self.record, self.weights = record, weights
        first = self._base_record.runs
        self.segments = list(self._base_segments) + [
            Segment(first, record.runs - first, 0, lambda: (s, inputs))]
        self.extended = True
        self._map()

    def _even(self):
        if self.weights is not None:
            return self.weights
        out = np.ones(self.record.runs)
        out[0] = 0.0
        return out / out.sum()

    def suggestions(self, least=0.9):
        """What else would narrow it down most: (kind, body, share of the area left)."""
        ranked = evidence.suggest(self.record, self.evidence_list(), self._even())
        return [item for item in ranked if item[2] < least]

    def doubts(self):
        out = evidence.doubts(self.record, self.evidence_list())
        worth = self.worth()
        if worth is not None and worth < evidence.FEW:
            out.append(f"Only about {max(worth, 1):.0f} runs match all that was seen, so the "
                       "areas are rough. A reading may be wrong, or something else may have "
                       "failed.")
        return out

    def case_note(self):
        return searchpack.case_dict(self.case(), self.record, self.site, self.weights)["note"]

    # --- words -------------------------------------------------------------------

    def observation_text(self, item):
        """(what, its value) for the list of observations."""
        kind = item["kind"]
        name = NAMES[kind]
        value, spread = item.get("value"), item.get("spread")
        plus = "" if spread is None else f" ± {spread:g}"
        where = (None if item.get("east") is None
                 else position_text(self.site, item["east"], item["north"]))
        if kind == GPS:
            text = f"{where}, {item['height']:.0f} m up at {item['time']:g} s"
        elif kind == "apogee":
            text = f"{value:g} m{plus}"
        elif kind in ("apogee_time", "landing_time", "canopy_time"):
            text = f"{value:g} s{plus}"
        elif kind in ("rate_early", "rate_late"):
            text = f"{value:g} m/s{plus}"
        elif kind == "ground_wind":
            from_ = item.get("direction")
            text = f"{value:g} m/s{plus}" + ("" if from_ is None else f" from {from_:03.0f}°")
        elif kind == "lost_sight":
            up = item.get("elevation")
            text = (f"bearing {item['bearing']:03.0f}°" + ("" if up is None else f", {up:g}° up")
                    + f" at {item['time']:g} s" + (f" from {where}" if where and
                                                  math.hypot(item["east"], item["north"]) > 5
                                                  else ""))
        elif kind == "found":
            bodies = self.planned.bodies
            body = item.get("body", 0)
            name = f"Found: {bodies[body] if body < len(bodies) else 'a part'}"
            text = f"{where}{'' if spread is None else f' ± {spread:g} m'}"
        else:
            text = f"{where}, flew {item['apogee']:g} m, down at {item['rate']:g} m/s"
        return name, text

    # --- taking it away -------------------------------------------------------------

    def info(self):
        """The cover of the maps of this search."""
        runs = self.record.runs - 1
        info = searchpack.describe(self.name, self.vehicle, self.settings, self.site, runs,
                                   self.when)
        seen = [": ".join(self.observation_text(item)) for item in self.observations]
        info["facts"][1:1] = [("What went wrong", self.case().name),
                              ("What was seen", "; ".join(seen) or "nothing yet")]
        if self.base is None:
            info["notes"].append("There is no base map.")
        else:
            for missing in self.base.missing:
                info["notes"].append(f"The base map is without {missing}, which could not be "
                                     "had.")
        return info

    def ensure_base(self, say=None):
        """The base map reaching as far as the areas now do, built (and downloaded) if need be."""
        if not self.spots or (self.base is not None and self.pack):
            return  # a pack's own map came with it: there may be no network to make another
        reach = searchpack.extent([{"spots": self.spots}])
        if self.base is None or reach > self.base.half + 1:
            self.base = searchpack.base_for(self.site, max(reach, 2000.0),
                                            say or (lambda text: None))

    def export(self, folder, say=None):
        """The offline page, KML and GPX of what is on screen into a folder; returns the page."""
        if not self.spots:
            raise ValueError("no run came down: check what is marked")
        self.ensure_base(say)
        base = self.base or basemap.BaseMap(searchpack.extent([{"spots": self.spots}]),
                                            missing=["a base map"])
        case = searchpack.case_dict(self.case(), self.record, self.site, self.weights)
        return searchpack.write_outputs(folder, self.info(), base, [case], self.record.bodies)

    def incident(self):
        """Everything about this search, for the record."""
        def point(east, north):
            words = offlinepage.position(self.site, east, north)
            return {"grid": words["ref"], "latlon": words["latlon"], "from_pad": words["away"],
                    "east": round(float(east), 1), "north": round(float(north), 1)}

        bodies = self.planned.bodies
        results = [{"part": spot.name, "most_likely": point(*spot.mode),
                    "area_80_m2": round(spot.areas[0.8]), "down_after_s": round(spot.time, 1),
                    "search_first": [q.reference for q in spot.squares[:5]]}
                   for spot in self.spots]
        found = [{"part": bodies[item.get("body", 0)], **point(item["east"], item["north"])}
                 for item in self.observations if item["kind"] == "found"]
        learned = None
        if self.weights is not None:
            learned = evidence.wind_learned(self.record, self.evidence_list(), self.weights)
        return {
            "design": self.name, "saved": datetime.datetime.now().isoformat(timespec="minutes"),
            "launch_time": self.when, "site": None if not self.site else
            [round(float(v), 6) for v in self.site],
            "what_went_wrong": self.case().name,
            "marks": {key: mark.to_dict() for key, mark in self.marks.items()},
            "fall": self.fall,
            "clock": None if self.anchor is None else {self.anchor[0]: self.anchor[1]},
            "observations": self.observations, "results": results, "found": found,
            "wind_correction": None if learned is None else
            {"speed_m_s": round(learned[0], 2), "direction_deg": round(learned[1], 1)},
        }

    def save_incident(self, root, say=None):
        """Save the maps and incident.json into a new folder under root. A find's wind correction
        is remembered for this site. Returns the folder."""
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
        folder = os.path.join(root, f"incident_{stamp}")
        number = 2
        while os.path.exists(folder):
            folder = os.path.join(root, f"incident_{stamp}_{number}")
            number += 1
        self.export(folder, say)
        record = self.incident()
        with open(os.path.join(folder, "incident.json"), "w", encoding="utf-8") as handle:
            json.dump(record, handle, indent=1)
        correction = record["wind_correction"]
        if correction and record["found"]:
            # kept under the design and the day, so that saving this flight again replaces it
            evidence.remember_bias(self.site, (correction["speed_m_s"],
                                               correction["direction_deg"]),
                                   f"{self.name} {self.when or stamp[:10]}")
        return folder

    # --- replaying a run ----------------------------------------------------------------

    def best_run(self):
        spot = next((s for s in self.spots if s.body == 0), self.spots[0] if self.spots else None)
        return evidence.best_run(self.record, self._even(), spot)

    def run_inputs(self, run):
        """(settings, inputs, the run's number in them) that run of the record was flown with."""
        for segment in self.segments:
            if segment.first <= run < segment.first + segment.count:
                s, inputs = segment.make()
                return s, inputs, segment.offset + run - segment.first
        raise ValueError(f"there is no run {run}")

    def best_flight(self, progress=None):
        """The run that best matches, flown again for the 3D view."""
        run = self.best_run()
        s, inputs, number = self.run_inputs(run)
        times = self.record["land"][run, :, 2]
        until = float(np.nanmax(times)) if np.isfinite(times).any() else 0.0
        return animation.of_run(self.vehicle, s, inputs, number, until, progress)
