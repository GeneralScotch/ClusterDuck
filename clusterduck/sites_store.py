"""The launch sites to choose from: the UK club fields that come with ClusterDuck, and the ones
the user has added, changed or deleted.

weatherdata.SITES stays as it is. What the user does to the list is kept in sites.json in their
settings folder: their own sites, their versions of built-in ones, and which built-in ones they
have deleted. The window, the command line and the search pack all read the list from here.
Launch pad positions and aerial pictures (siteimage.py) go with the built-in positions only.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import unicodedata
from dataclasses import dataclass

from . import gridref, safety, siteimage, terrain
from .siteimage import MATCH
from .weatherdata import SITES

NAME_LIMIT = 80
NOTE_LIMIT = 300
NEAR = "Village or postcode near the field."
NOTES = {"ears": "The club's own map point for the field.",
         "mrc": "The club's own map point for the field.",
         "sara": "The club's own map point, on the moor.",
         "mach": "The pad, on the old airfield."}
# what the lists say in place of a site, so no site may be called it
RESERVED = ("The design's site", "Typed under Launch", "As in Set up")


@dataclass(frozen=True)
class Site:
    key: str      # the short name, as --site takes it
    name: str
    latitude: float
    longitude: float
    note: str = ""

    @property
    def position(self):
        return self.latitude, self.longitude

    @property
    def built_in(self):
        return self.key in SITES

    @property
    def changed(self):
        """Whether this is the user's version of a built-in site."""
        return self.built_in and self != _built_in(self.key)


def _built_in(key):
    name, latitude, longitude = SITES[key]
    return Site(key, name, latitude, longitude, NOTES.get(key, NEAR))


def _path():
    return os.path.join(safety.config_folder(), "sites.json")


def _site(key, values):
    """A site from the file, or None if it is not one."""
    try:
        name, note = values["name"], values.get("note", "")
        latitude, longitude = float(values["lat"]), float(values["lon"])
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None
    if not (isinstance(name, str) and name.strip() and isinstance(note, str)
            and re.fullmatch(r"[a-z0-9][a-z0-9-]*", key)
            and -90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    return Site(key, " ".join(name.split()), latitude, longitude, note)


_kept = None  # (path, time changed, size) and what was read then: the list is asked for often


def _read():
    """(the user's sites by short name, deleted built-in short names, whether the file is sound)"""
    global _kept
    path = _path()
    try:
        stat = os.stat(path)
    except OSError:
        return {}, set(), True
    stamp = (path, stat.st_mtime_ns, stat.st_size)
    if _kept is None or _kept[0] != stamp:
        mine, hidden, sound = {}, set(), True
        try:
            with open(path, encoding="utf-8-sig") as handle:
                values = json.load(handle)
            for key, item in values["sites"].items():
                site = _site(key, item)
                if site:
                    mine[key] = site
                else:
                    sound = False
            hidden = {key for key in values.get("hidden", []) if key in SITES}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            sound = False
        _kept = stamp, (mine, hidden, sound)
    mine, hidden, sound = _kept[1]
    return dict(mine), set(hidden), sound


def _write(mine, hidden):
    """Raises OSError if the folder cannot be written."""
    global _kept
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not _read()[2]:  # keep what could not be read, in case it was edited by hand
        shutil.copyfile(path, path + ".unreadable")
    values = {"sites": {key: {"name": s.name, "lat": s.latitude, "lon": s.longitude,
                              "note": s.note} for key, s in mine.items()},
              "hidden": sorted(hidden)}
    with open(path + ".new", "w", encoding="utf-8") as handle:
        json.dump(values, handle, indent=1, ensure_ascii=False)
    os.replace(path + ".new", path)
    _kept = None


def sites():
    """Every site to choose from: the built-in ones in their order, then the user's by name. No
    two have the same name, as the lists and Recover's box go by it."""
    mine, hidden, _ = _read()
    out = [mine.get(key) or _built_in(key) for key in SITES if key not in hidden]
    out += sorted((s for key, s in mine.items() if key not in SITES),
                  key=lambda s: s.name.casefold())
    taken = {text.casefold() for text in RESERVED}
    for i, site in enumerate(out):
        name, n = site.name, 2
        while name.casefold() in taken:
            name, n = f"{site.name} ({n})", n + 1
        taken.add(name.casefold())
        if name != site.name:
            out[i] = Site(site.key, name, *site.position, site.note)
    return out


def get(key):
    return next((s for s in sites() if s.key == key), None)


def named(name):
    """The site with a name, or None."""
    wanted = " ".join(name.split()).casefold()
    return next((s for s in sites() if s.name.casefold() == wanted), None)


def _same(a, b):
    return abs(a[0] - b[0]) < MATCH and abs(a[1] - b[1]) < MATCH


def at(latitude, longitude):
    """The listed site at a position, or None."""
    return next((s for s in sites() if _same(s.position, (latitude, longitude))), None)


def name_at(position):
    """What to call the site at a position, or "". A flight from a club field is flown from its
    pad, a little way from the listed point, so the pads go by their club's name too."""
    if position is None or None in position:
        return ""
    site = at(*position)
    if site:
        return site.name
    key = siteimage.pad_key(position)
    if key is None:
        return ""
    site = get(key)  # the user's name for it, unless they have moved it elsewhere
    return site.name if site and _same(site.position, SITES[key][1:]) else SITES[key][0]


def search(text, among=None):
    """The sites with every word of text in their name, short name or note."""
    words = _plain(text).split()
    return [s for s in (sites() if among is None else among)
            if all(word in _plain(f"{s.name} {s.key} {s.note}") for word in words)]


def _plain(text):
    """Lower case without accents, to compare by."""
    return "".join(c for c in unicodedata.normalize("NFKD", text)
                   if not unicodedata.combining(c)).casefold()


def check(name, where, note="", key=None):
    """The Site that a typed name, position and note make. key is the site being edited, or None
    for a new one. Raises ValueError saying what is wrong."""
    name, note = " ".join(name.split()), " ".join(note.split())
    if not name:
        raise ValueError("Give the site a name.")
    if len(name) > NAME_LIMIT:
        raise ValueError(f"The name is too long: keep it to {NAME_LIMIT} characters.")
    if len(note) > NOTE_LIMIT:
        raise ValueError(f"The note is too long: keep it to {NOTE_LIMIT} characters.")
    others = [s for s in sites() if s.key != key]
    if (name.casefold() in (text.casefold() for text in RESERVED)
            or any(s.name.casefold() == name.casefold() for s in others)):
        raise ValueError(f"There is already a '{name}' in the list: choose another name.")
    if not where.strip():
        raise ValueError("Say where it is: latitude and longitude, or a grid reference.")
    try:
        latitude, longitude = gridref.parse(where)
    except ValueError as exc:
        text = str(exc)
        raise ValueError(f"{text[0].upper()}{text[1:]}.") from None
    latitude, longitude = round(latitude, 6), round(longitude, 6)
    if not (math.isfinite(latitude) and math.isfinite(longitude)) \
            or terrain.real_site((latitude, longitude)) is None:
        raise ValueError("That position cannot be a launch site: it is too near a pole, or is the "
                         "one a design holds when no site was set.")
    same = next((s for s in others if _same(s.position, (latitude, longitude))), None)
    if same:
        raise ValueError(f"'{same.name}' is already at that position.")
    return Site(key or _new_key(name), name, latitude, longitude, note)


def _new_key(name):
    """A short name for --site that nothing has, deleted built-in sites included."""
    stem = re.sub(r"[^a-z0-9]+", "-", _plain(name.split(",")[0])).strip("-")[:30].strip("-")
    stem = stem or "site"
    taken, key, n = set(SITES) | set(_read()[0]), stem, 2
    while key in taken:
        key, n = f"{stem}-{n}", n + 1
    return key


def save(site):
    """Add a site, or keep a changed one in place of the one with its short name."""
    mine, hidden, _ = _read()
    if site.built_in and not site.changed:
        mine.pop(site.key, None)
    else:
        mine[site.key] = site
    hidden.discard(site.key)
    _write(mine, hidden)


def delete(key):
    """Take a site off the list. A built-in one can be brought back by restore()."""
    mine, hidden, _ = _read()
    mine.pop(key, None)
    if key in SITES:
        hidden.add(key)
    _write(mine, hidden)


def altered():
    """How many built-in sites the user has changed or deleted."""
    mine, hidden, _ = _read()
    return len(hidden | (set(mine) & set(SITES)))


def restore():
    """Put the built-in sites back as they came. The user's own sites stay."""
    mine, _, _ = _read()
    _write({key: site for key, site in mine.items() if key not in SITES}, set())
