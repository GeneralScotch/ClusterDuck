"""Reading the logs of flight computers.

load(path) returns the flights in a file as FlightLogs (one for each flight the file holds), all
in the same shape and in SI units; see model.py. A file written by a computer whose format is
known is read as that computer writes it (altos.py). Any other table of numbers is read by its
headings (generic.py); when that cannot settle which column is which, NeedsMapping is raised
with the best guess, for the column-mapping dialog to start from, and load() is called again
with the mapping the person chose.

The formats of Featherweight (the Blue Raven app and Raven FIP CSVs, the GPS tracker), PerfectFlite
(the StratoLogger, SL100 and Pnut text exports) and Entacore (the AIM XTRA) are read by readers of
their own (vendors.py), each written against real files. Eggtimer, Missile Works and Jolly Logic
are recognised by name and read as tables, with their usual units, and the log says it is "not yet
checked": no real file of theirs has been found to check a reader against.
"""

from __future__ import annotations

import os

from . import altos, clean, events, eventset, generic, vendors
from .model import CHANNELS, FlightLog, LogError, NeedsMapping, describe
from .table import parse_lines, read_text

__all__ = ["load", "events", "eventset", "FlightLog", "LogError", "NeedsMapping", "CHANNELS", "describe", "generic"]


def load(path, mapping=None, store=None):
    """The flights in the file at path, each a tidied FlightLog.

    mapping: the columns to use for a table; without it the remembered choice for logs with the
    same headings is tried (store), then what the headings say. Raises LogError if the file is
    not a flight log, and NeedsMapping if it is a table whose columns cannot be told apart."""
    name = os.path.basename(path)
    lines = read_text(path)
    if mapping is None:
        kind = vendors.sniff_lines(lines)
        if kind:
            return _tidied(vendors.read_lines(kind, lines, name), name)
    table = parse_lines(lines, name)
    if mapping is None and altos.sniff(table) >= 1.0:
        log, flights = altos.read(table, name)
        parts = clean.split_by(log, flights, "flight")
        out = [part for each in parts for part in clean.tidy(each)]
        if not out:
            raise LogError(f"{name} holds no flight")
        return out
    if mapping is None:
        kind = vendors.sniff_table(table)
        if kind:
            return _tidied(vendors.read_table(kind, table, name), name)
    store = store if store is not None else generic.Store()
    if mapping is None:
        mapping = store.get(table)
    if mapping is None:
        mapping = generic.guess(table)
        if not mapping.complete or mapping.unsure:
            raise NeedsMapping(_why(name, mapping, table), (table, mapping))
    log = generic.apply(table, mapping, name)
    out = clean.tidy(log)
    if not out:
        raise LogError(f"{name} holds no flight: it is shorter than a second")
    if not any(part.has("altitude") or part.has("accel") or part.has("accel_x")
               or part.has("velocity") for part in out):
        raise NeedsMapping(f"{name} has no altitude or acceleration to compare", (table, mapping))
    return out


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
