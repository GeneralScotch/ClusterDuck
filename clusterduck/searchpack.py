"""The search pack made before a launch, and the search for one failure: flying the cases,
mapping where they come down and writing what a searcher takes along.

A pack folder holds search_map.html (the offline page), search_areas.kml, search_points.gpx and
pack.npz: the design, the weather, the ground and a few numbers of every run, from which OhDuck
can re-weigh the runs on the day, with no network, as things are seen.
"""

from __future__ import annotations

import datetime
import io
import json
import math
import os
import zipfile
from collections import Counter
from dataclasses import asdict, dataclass, fields

import numpy as np

from . import basemap, offlinepage, ohduck, safety, searchmap, siteimage, terrain
from .montecarlo import Settings
from .motors import MotorCurve
from .replay import _CURVE, Replay, Source, _dump, _pack_weather, _unpack_weather
from .report import recovery_rows
from .weather import describe as weather_line
from .weatherdata import SITES

PAGE, KML, GPX, PACK = "search_map.html", "search_areas.kml", "search_points.gpx", "pack.npz"
FORMAT = 1
GROUND = 6000.0           # m each way of terrain the flights are flown down onto
DRIFT_SPEEDS = (2.0, 5.0, 8.0, 11.0)  # m/s at the ground, of the wind fallback
DRIFT_EACH = 24           # runs for each speed
FAST = 40.0               # m/s: faster than this, there will be no rocket lying on the grass
PACK_RUNS = {1: 400, 2: 300}  # runs for each case at the standard detail, by stages (or 200)


def scaled(runs, detail=None):
    """runs at a level of detail (runs counted without run 0, as everywhere)."""
    return int(round(runs * ohduck.DETAIL[ohduck.detail_level(detail) - 1]))


def runs_for(vehicle, asked=None, detail=None):
    """The runs flown for each case: fewer for the designs with many stages, which are slow. A
    number asked for is flown as it is, whatever the detail."""
    if asked:
        return int(asked)
    return scaled(PACK_RUNS.get(vehicle.n_stages, 200), detail)


def drift_each(detail=None):
    """The runs of the wind fallback for each speed."""
    return scaled(DRIFT_EACH, detail)


def site_of(settings):
    return terrain.real_site(settings.site)


def site_text(site):
    if not site:
        return "not set: positions are given from the pad"
    key = siteimage.pad_key(site)
    words = offlinepage.position(site, 0.0, 0.0)
    where = " ".join(filter(None, (words["ref"], f"({words['latlon']})")))
    return f"{SITES[key][0]}, pad at {where}" if key else where


def _motor_text(vehicle):
    counts = Counter(curve.designation for curve in vehicle.curves)
    return ", ".join(f"{n} x {name}" if n > 1 else name for name, n in counts.items())


def describe(name, vehicle, settings, site, runs, when=""):
    """What a set of maps is of: its title and the facts on the cover."""
    weather = settings.weather
    s = ohduck.search_settings(settings, runs)
    spreads = (f"wind {s.wind_sigma:g} m/s and {s.wind_dir_sigma:g} deg, ejection delays "
               f"{s.delay_sigma:g} {s.delay_units}, motor impulse {100 * s.impulse_sigma:g} %, "
               f"canopy drag {100 * ohduck.DRAG_SPREAD:g} % (one standard deviation)")
    design = (vehicle.rocket.name or "").strip() or name
    facts = [("Design", design if design == name else f"{design} (file {name})"),
             ("Motors", _motor_text(vehicle)),
             ("Launch site", site_text(site)), ("Launch time", when or "not set"),
             ("Weather", weather_line(settings))]
    if getattr(weather, "fetched", ""):
        facts.append(("Weather downloaded", weather.fetched))
    facts += [("Launch rail", f"{settings.rail_length:g} m, {settings.rail_angle:g} deg from "
                              f"vertical towards {settings.rail_azimuth:g} deg"),
              ("Recovery as designed",
               "; ".join(f"{row[0]}: {row[4]}" for row in recovery_rows(vehicle)) or "none"),
              ("Scatter between runs", spreads), ("Runs for each case", str(runs)),
              ("Made", datetime.datetime.now().strftime("%d %B %Y, %H:%M"))]
    subtitle = " - ".join(filter(None, (_motor_text(vehicle),
                                        SITES[siteimage.pad_key(site)][0].split(",")[0]
                                        if siteimage.pad_key(site) else "",
                                        f"launch {when}" if when else "")))
    notes = []
    if settings.weather is None:
        notes.append("The wind is one typed or saved value, not a forecast for the day.")
    return {"title": f"Search map: {design}", "subtitle": subtitle, "facts": facts,
            "site": None if not site else [float(site[0]), float(site[1])], "notes": notes}


def case_dict(case, record, site, weights=None):
    """The maps of one case, as offlinepage takes them."""
    spots = searchmap.spots(record, site, weights)
    notes = [f"{s.name} arrives at about {s.rate:.0f} m/s: look for a hole or wreckage, not a "
             "rocket lying on the ground." for s in spots if s.rate > FAST]
    if "cord" in case.marks and case.marks["cord"].takes == "either":
        notes.append("Whether the parachutes stayed with the body or went with the nose is not "
                     "known: the maps hold both.")
    else:
        fall = record["fall"][1:] if weights is None else record["fall"][1:][weights[1:] > 0]
        if (fall == 1).any() and (fall == 2).any():
            notes.append("With nothing open it may fall nose first or tumble, which come down in "
                         "different places: the maps hold both.")
    note = " ".join(notes)
    return {"key": case.key, "name": case.name, "covers": list(case.covers), "note": note,
            "spots": spots}


def extent(cases):
    """How far from the pad the map must reach to take in the 95 % areas."""
    furthest = max((float(np.abs(line).max()) for case in cases for s in case["spots"]
                    for line in s.outlines[0.95]), default=500.0)
    return float(np.clip(math.ceil((1.15 * furthest + 250) / 250) * 250, 1000.0, GROUND))


def ground_for(site, say, heights=None):
    """The terrain the flights come down onto, or None (they then land at the pad's height)."""
    if not site:
        return None
    try:
        say("Downloading the terrain heights")
        return (heights or terrain.fetch_heights)(site, GROUND)
    except (ValueError, OSError) as exc:
        say(f"No terrain heights: {exc}")
        return None


def base_for(site, half, say, heights=None, post=None):
    """The base map round the pad, as far as it can be had."""
    relief = None
    if site:
        try:
            relief = (heights or terrain.fetch_heights)(site, half)
        except (ValueError, OSError) as exc:
            say(f"No hill shading: {exc}")
    cache = None if post else os.path.join(safety.config_folder(), "maps")
    return basemap.build(site, half, relief, post or basemap._post, say, cache)


class _Progress:
    """Adds up the runs of many studies into one count for the screen."""

    def __init__(self, total, tell):
        self.total, self.tell, self.done = total, tell, 0

    def part(self):
        before = self.done

        def progress(done, total):
            self.done = before + done
            if self.tell:
                self.tell(self.done, self.total)
        return progress


def write_outputs(folder, info, base, cases, names, fallback=()):
    """The page, the KML and the GPX into a folder. Returns the page's path."""
    os.makedirs(folder, exist_ok=True)
    texts = {PAGE: offlinepage.page(info, base, cases, names, fallback),
             KML: offlinepage.kml(info, cases, names), GPX: offlinepage.gpx(info, cases)}
    for name, text in texts.items():
        path = os.path.join(folder, name)
        if text is None:  # no site: nothing a GPS could use, and no stale file left either
            if os.path.exists(path):
                os.remove(path)
            continue
        with open(path + ".part", "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(path + ".part", path)
    return os.path.join(folder, PAGE)


@dataclass
class Pack:
    """A search pack, as built or as read back."""

    name: str
    info: dict
    runs: int
    cases: list          # ohduck.Case
    records: list        # ohduck.Record, one for each case
    base: basemap.BaseMap
    ground: terrain.Terrain | None
    settings: Settings
    curves: list
    source: Source | None
    fallback: list       # [{"name", "bodies": {name: [(speed, median, p10, p90)]}}]
    when: str = ""

    @property
    def site(self):
        return site_of(self.settings)

    def vehicle(self):
        """The vehicle the pack was made for, read again from the saved design."""
        if self.source is None:
            raise ValueError("this pack was saved without its design: new runs cannot be flown")
        return Replay(self.source, self.curves, self.settings, {}).vehicle()

    def save(self, path):
        """Everything in one file of arrays and text: no pickles, so that a pack from someone
        else cannot run code."""
        arrays = {}
        curves = []
        for i, curve in enumerate(self.curves):
            curves.append({name: getattr(curve, name) for name in _CURVE})
            arrays[f"curve{i}.t"], arrays[f"curve{i}.f"] = curve.t, curve.f
        for i, record in enumerate(self.records):
            arrays.update({f"case{i}.{key}": value for key, value in record.data.items()})
        meta = {
            "format": FORMAT, "name": self.name, "info": self.info, "runs": self.runs,
            "when": self.when, "fallback": self.fallback, "curves": curves,
            "bodies": list(self.records[0].bodies),
            "cases": [{"key": c.key, "name": c.name, "fall": c.fall, "covers": c.covers,
                       "marks": {k: m.to_dict() for k, m in c.marks.items()}}
                      for c in self.cases],
            "settings": {f.name: getattr(self.settings, f.name) for f in fields(Settings)
                         if f.name not in ("weather", "ground")},
            "weather": _pack_weather(self.settings.weather, arrays),
            "source": None if self.source is None else
            {f.name: getattr(self.source, f.name) for f in fields(Source) if f.name != "design"},
            "ground": None if self.ground is None else
            {"half": self.ground.half, "pad_height": self.ground.pad_height},
        }
        if self.source is not None:
            arrays["design"] = np.frombuffer(self.source.design, np.uint8)
        if self.ground is not None:
            arrays["ground"] = self.ground.heights
        arrays["base"] = np.frombuffer(self.base.to_json().encode("utf-8"), np.uint8)
        arrays["meta"] = np.frombuffer(_dump(meta).encode("utf-8"), np.uint8)
        with open(path + ".part", "wb") as handle:
            np.savez_compressed(handle, **arrays)
        os.replace(path + ".part", path)

    @classmethod
    def load(cls, path):
        """Read a pack back. Raises ValueError if it cannot."""
        if os.path.isdir(path):
            path = os.path.join(path, PACK)
        try:
            with np.load(path, allow_pickle=False) as stored:
                meta = json.loads(stored["meta"].tobytes().decode("utf-8"))
                if meta["format"] != FORMAT:
                    raise ValueError("it was saved by another version of ClusterDuck")
                known = {f.name for f in fields(Settings)}
                settings = Settings(**{k: v for k, v in meta["settings"].items() if k in known})
                settings.force_fail = tuple(settings.force_fail)
                settings.site = None if settings.site is None else tuple(settings.site)
                settings.weather = _unpack_weather(meta["weather"], stored)
                curves = [MotorCurve(t=stored[f"curve{i}.t"], f=stored[f"curve{i}.f"], **entry)
                          for i, entry in enumerate(meta["curves"])]
                source = None if meta["source"] is None else \
                    Source(stored["design"].tobytes(), **meta["source"])
                cases = [ohduck.Case(c["key"], c["name"],
                                     {k: ohduck.Mark.from_dict(m) for k, m in c["marks"].items()},
                                     c["fall"], list(c["covers"])) for c in meta["cases"]]
                records = []
                for i in range(len(cases)):
                    prefix = f"case{i}."
                    records.append(ohduck.Record(tuple(meta["bodies"]), {
                        name[len(prefix):]: stored[name] for name in stored.files
                        if name.startswith(prefix)}))
                ground = None
                if meta["ground"] is not None:
                    ground = terrain.Terrain(meta["ground"]["half"], stored["ground"], None,
                                             credit=terrain.ELEVATION_CREDIT,
                                             pad_height=meta["ground"]["pad_height"])
                base = basemap.BaseMap.from_json(stored["base"].tobytes().decode("utf-8"))
        except (OSError, ValueError, KeyError, TypeError, EOFError, zipfile.BadZipFile) as exc:
            raise ValueError(f"the search pack could not be read: {exc}") from exc
        return cls(meta["name"], meta["info"], meta["runs"], cases, records, base, ground,
                   settings, curves, source, meta["fallback"], meta["when"])


def build(vehicle, settings, folder, name, runs=None, when="", source=None, say=None,
          progress=None, heights=None, post=None, detail=None):
    """Make the search pack of a design for the weather in the settings: every way its recovery
    could fail. progress(done, total) counts the runs; heights and post fetch the terrain and
    OpenStreetMap (given by the tests); detail is the level of detail (ohduck.DETAIL). Returns
    the page's path."""
    say = say or (lambda text: None)
    site = site_of(settings)
    runs = runs_for(vehicle, runs, detail)
    each = drift_each(detail)
    cases = ohduck.cases(vehicle)
    drifting = [v for case in cases for v in ohduck.variants(vehicle, settings, case)]
    ground = ground_for(site, say, heights)
    count = _Progress(len(cases) * (runs + 1)
                      + len(drifting) * ohduck.drift_runs(DRIFT_SPEEDS, each), progress)

    # every case is started at once; the cases do not depend on one another
    work = [ohduck.prepare(vehicle, settings, case, runs, ground, tag=i)
            for i, case in enumerate(cases)]
    records = ohduck.fly_all(vehicle, work, count.part(), lambda i: say(
        f"Case {i + 1} of {len(cases)}: {cases[i].name}"))
    apogee = float(np.nanmedian(records[0]["apogee"][1:]))
    say("The wind fallback: how far each case drifts for a wind measured at the ground")
    drifts = ohduck.drift_fallback(vehicle, settings, drifting, apogee, DRIFT_SPEEDS, each,
                                   progress=count.part())
    fallback = [{"name": case.name, "bodies": drift} for case, drift in zip(drifting, drifts)]

    maps = [case_dict(case, record, site) for case, record in zip(cases, records)]
    base = base_for(site, extent(maps), say, heights, post)
    info = describe(name, vehicle, settings, site, runs, when)
    if site and ground is None:
        info["notes"].append("The terrain could not be had: every part is taken to land at the "
                             "height of the pad.")
    for missing in base.missing:
        info["notes"].append(f"The base map is without {missing}, which could not be had.")
    factor = ohduck.aloft_factor(apogee)
    info["fallback_note"] = (
        "Use this if the wind on the day is not what was forecast. Measure the wind at the "
        f"ground, and look that far downwind of the pad. It takes the wind aloft to be {factor:.2f} "
        "times the wind at the ground (the usual growth with height) and from the same "
        "direction at every height, which it often is not.")

    say("Writing the maps")
    page = write_outputs(folder, info, base, maps, records[0].bodies, fallback)
    Pack(name, info, runs, cases, records, base, ground, settings, list(vehicle.curves), source,
         fallback, when).save(os.path.join(folder, PACK))
    return page


def search(vehicle, settings, case, folder, name, runs=None, when="", fix=None, say=None,
           progress=None, heights=None, post=None, detail=None):
    """Map where to look after one failure. fix is (east, north, height, time) of the last
    known position, if there is one. Returns the page's path and the case's maps."""
    say = say or (lambda text: None)
    site = site_of(settings)
    runs = runs_for(vehicle, runs, detail)
    ground = ground_for(site, say, heights)
    say(f"Flying: {case.name}")
    record = ohduck.study(vehicle, settings, case, runs, ground, fix, tag=1, progress=progress)
    maps = [case_dict(case, record, site)]
    if not maps[0]["spots"]:
        raise ValueError("no run came down: check the design and the failure described")
    base = base_for(site, extent(maps), say, heights, post)
    info = describe(name, vehicle, settings, site, runs, when)
    info["facts"].insert(1, ("What went wrong", case.name))
    for missing in base.missing:
        info["notes"].append(f"The base map is without {missing}, which could not be had.")
    say("Writing the map")
    return write_outputs(folder, info, base, maps, record.bodies), maps[0]
