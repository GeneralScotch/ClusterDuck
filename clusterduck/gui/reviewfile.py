"""A review saved as one file. No GUI code here.

A review file (.cdreview) is a zip, as a simulation file (.cdsim) is. It holds

    review.json     which flight of the log, the column choices the log was read with, the events
                    as the person edited them, and the choices made on the Compare page
    log/<name>      the flight computer's own file, untouched: it is read again as it was, by the
                    same reader, so that nothing is lost by saving
    simulation.cdsim  what the log was compared with, when that was the Set up tab or a saved
                    simulation, so that the review opens on another computer; a report is too
                    big to carry, so only where it was is kept
    search/         the comparison with an OhDuck search as it was flown (reviewsearch.py), since
                    the search itself is not kept

Opening one unpacks the log (and the simulation) into a folder of its own and says where.
"""

from __future__ import annotations

import json
import os
import zipfile
import zlib
from dataclasses import dataclass, field

from .. import reviewsearch
from . import jobs, saved

EXT = ".cdreview"
FOLDER = os.path.join(jobs.ROOT, "reviews")
OPENED = os.path.join(FOLDER, "opened")       # where opened reviews are unpacked
VERSION = 1
LARGEST = 600 * 1024 * 1024                   # bytes: a log bigger than this is not a log
_INSIDE = "review.json"
_SIMULATION = "simulation.cdsim"
SOURCES = 5                                   # compare.source: as review_tab.SOURCES


@dataclass
class Review:
    log: str                       # the unpacked log
    flight: int = 0                # which of the flights in the file
    mapping: dict | None = None    # the column choices (generic.Mapping.to_json), if it had them
    events: dict | None = None     # eventset.EventSet.to_json
    compare: dict = field(default_factory=dict)
    simulation: str | None = None  # the unpacked simulation it was compared with
    report: str | None = None      # where the report it was compared with was
    search: str | None = None      # the folder of the unpacked comparison with a search
    ranking: dict | None = None    # the failures ranked against the log (Ranking.to_dict)
    notes: list = field(default_factory=list)


def write(path, log_path, flight=0, mapping=None, events=None, compare=None, simulation=None,
          report=None, search=None, ranking=None):
    """Save a review. log_path is the log's file, simulation the .cdsim to carry with it, search
    the folder reviewsearch.save_flight() wrote."""
    name = saved._safe(os.path.basename(log_path), "log")
    document = {"clusterduck": "review", "version": VERSION, "log": name, "flight": int(flight),
                "mapping": mapping, "events": events, "compare": dict(compare or {}),
                "simulation": bool(simulation), "report": report,
                "search": bool(search), "ranking": ranking}
    part = path + ".part"       # so that a failure leaves no half-written review
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr(_INSIDE, json.dumps(document, indent=2))
            bundle.write(log_path, f"log/{name}")
            if simulation:
                bundle.write(simulation, _SIMULATION)
            if search:
                for member in reviewsearch.FILES:
                    bundle.write(os.path.join(search, member), f"search/{member}")
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)


def _document(path):
    name = os.path.basename(path)
    try:
        with zipfile.ZipFile(path) as bundle:
            document = json.loads(bundle.read(_INSIDE).decode("utf-8"))
    except KeyError:
        raise ValueError(f"{name} is not a ClusterDuck review file") from None
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, UnicodeDecodeError,
            json.JSONDecodeError):
        raise ValueError(f"{name} is damaged") from None
    if not isinstance(document, dict) or document.get("clusterduck") != "review":
        raise ValueError(f"{name} is not a ClusterDuck review file")
    if not isinstance(document.get("version"), int) or document["version"] > VERSION:
        raise ValueError(f"{name} was saved by a newer ClusterDuck")
    return document


def read(path, parent=None):
    """Unpack a review file. Raises ValueError, saying why, if it cannot be used."""
    parent = parent or OPENED
    name = os.path.basename(path)
    document = _document(path)
    log = document.get("log")
    if not saved._plain(log):
        raise ValueError(f"{name} holds no log")
    contents = {}
    try:
        with zipfile.ZipFile(path) as bundle:
            members = {info.filename: info for info in bundle.infolist()}
            wanted = [f"log/{log}"] + ([_SIMULATION] if document.get("simulation") else [])
            if document.get("search"):
                wanted += [f"search/{member}" for member in reviewsearch.FILES]
            for member in wanted:
                if member not in members:
                    raise ValueError(f"{name} is incomplete: the file {member} is not in it")
                if members[member].file_size > LARGEST:
                    raise ValueError(f"{name} holds a file too big to be a flight log")
                contents[member] = bundle.read(member)
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError):
        raise ValueError(f"{name} is damaged and cannot be opened") from None
    folder = saved._folder_for(parent, os.path.splitext(name)[0], contents)
    for member, data in contents.items():
        target = os.path.join(folder, *member.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as handle:
            handle.write(data)
    compare = document.get("compare") if isinstance(document.get("compare"), dict) else {}
    cleaned = {}
    for key in ("weather", "launch", "gyros", "chart"):
        if isinstance(compare.get(key), str):
            cleaned[key] = compare[key]
    source = compare.get("source")
    cleaned["source"] = source if isinstance(source, int) and 0 <= source < SOURCES else 0
    flight = document.get("flight")
    review = Review(
        log=os.path.join(folder, "log", log),
        flight=flight if isinstance(flight, int) and flight >= 0 else 0,
        mapping=document["mapping"] if isinstance(document.get("mapping"), dict) else None,
        events=document["events"] if isinstance(document.get("events"), dict) else None,
        compare=cleaned,
        simulation=(os.path.join(folder, _SIMULATION) if document.get("simulation") else None),
        report=document["report"] if isinstance(document.get("report"), str) else None,
        search=os.path.join(folder, "search") if document.get("search") else None,
        ranking=document["ranking"] if isinstance(document.get("ranking"), dict) else None)
    return review
