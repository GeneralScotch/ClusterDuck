"""Reading the logs of flight computers.

load(path) returns the flights in a file as FlightLogs (one for each flight the file holds), all
in the same shape and in SI units; see model.py. A file written by a computer whose format is
known is read as that computer writes it (altos.py). Any other table of numbers is read by its
headings (generic.py); when that cannot settle which column is which, NeedsMapping is raised
with the best guess, for the column-mapping dialog to start from, and load() is called again
with the mapping the person chose.

Which computer a file is from is worked out by computers.py, which lists the ones that are known.
Featherweight (the Blue Raven app and Raven FIP CSVs, the GPS tracker), PerfectFlite (the
StratoLogger, SL100 and Pnut text exports) and Entacore (the AIM XTRA) have readers of their own
(vendors.py); the others' logs are plain tables, whose layouts are in that list. When no computer
fits, the person can choose one, or say which column is which. A layout that no real file has been
found to check against is marked so, and the log says it is "not yet checked".
"""

from __future__ import annotations

import os

from . import altos, clean, computers, events, eventset, generic, vendors
from .model import CHANNELS, FlightLog, LogError, NeedsMapping, describe
from .table import parse_lines, read_text

__all__ = ["load", "table_of", "computers", "events", "eventset", "FlightLog", "LogError", "NeedsMapping",
           "CHANNELS", "describe", "generic"]


def load(path, mapping=None, store=None):
    """The flights in the file at path, each a tidied FlightLog. meta["computer"] is the key of the
    computer it was read as (computers.py), and meta["recognised"] whether the file itself said so.

    mapping: the columns to use for a table. Without it, a choice of computer remembered for logs
    with the same headings is used (store), then the computer the file is recognised as, then the
    remembered columns, and then what the headings say. Raises LogError if the file is not a
    flight log, and NeedsMapping if it is a table whose columns cannot be told apart."""
    name = os.path.basename(path)
    lines = read_text(path)
    store = store if store is not None else generic.Store()
    if mapping is None:
        kind = vendors.sniff_lines(lines)
        if kind:
            try:
                return _tidied(vendors.read_lines(kind, lines, name), name)
            except NeedsMapping as exc:        # it asks something the person may have answered
                mapping = store.get(exc.guess[0])
                if mapping is None:
                    raise
    table = parse_lines(lines, name)
    found = computers.recognise(table)
    if mapping is None:
        stored = store.get(table)
        if stored is not None and (stored.computer or found is None):
            mapping = stored
    if mapping is None and found is not None:
        if computers.get(found).vendor:
            return _marked(_read_own(found, table, name), found, True)
    if mapping is None:
        mapping = computers.fill(found, table) if found else generic.guess(table)
        if not mapping.complete or mapping.unsure:
            raise NeedsMapping(_why(name, mapping, table), (table, mapping))
    log = generic.apply(table, mapping, name)
    computers.finish(log, table, mapping.computer)
    out = _tidied(log, name)
    if not any(part.has("altitude") or part.has("accel") or part.has("accel_x")
               or part.has("velocity") for part in out):
        raise NeedsMapping(f"{name} has no altitude or acceleration to compare", (table, mapping))
    return _marked(out, mapping.computer or computers.OTHER, mapping.computer == found)


def _read_own(key, table, name):
    """The flights of a log whose computer has a reader of its own."""
    if key != "altos":
        return _tidied(computers.read(key, table, name), name)
    log, flights = altos.read(table, name)
    out = [part for each in clean.split_by(log, flights, "flight") for part in clean.tidy(each)]
    if not out:
        raise LogError(f"{name} holds no flight")
    return out


def _marked(logs, key, recognised):
    for log in logs:
        log.meta["computer"], log.meta["recognised"] = key, recognised
    return logs


def table_of(path):
    """The file as a table, for choosing which computer or columns it is to be read as."""
    return parse_lines(read_text(path), os.path.basename(path))


def _tidied(log, name):
    out = clean.tidy(log)
    if not out:
        raise LogError(f"{name} holds no flight: it is shorter than a second")
    return out


def _why(name, mapping, table):
    if not mapping.complete:
        return (f"which columns of {name} are the time and the altitude or acceleration could "
                "not be told from its headings")
    items = ", ".join(f"'{table.header[c.column]}'" for c in mapping.unsure.values())
    return f"the units of {items} in {name} are a guess: please check them"


def remember(table, mapping, store=None):
    """Keep a mapping the person has chosen for logs with these headings."""
    (store if store is not None else generic.Store()).put(table, mapping)


def forget(table, store=None):
    """Drop the choice remembered for logs with these headings."""
    (store if store is not None else generic.Store()).forget(table)
