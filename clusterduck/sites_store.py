"""The launch sites to choose from: the UK club fields that come with ClusterDuck, and the ones
the user has added, changed or deleted.

weatherdata.SITES stays as it is. What the user does to the list is kept in sites.txt in their
settings folder: their own sites, their versions of built-in ones, and which built-in ones they
have deleted. It is plain text, to be read and changed by hand as well as by the window. The
window, the command line and the search pack all read the list from here. Launch pad positions
and aerial pictures (siteimage.py) go with the built-in positions only.

Until 15 December 2026 the list was kept in sites.json. Such a file is copied into sites.txt the
first time the list is read, and kept as sites.json.old.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import unicodedata
from dataclasses import dataclass, replace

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

# sites.txt: a [short name] line starts each site, then "field = value" lines. The deleted
# built-in sites are listed under DELETED, which cannot be a short name as it has spaces.
DELETED = "deleted club fields"
FIELDS = ("name", "latitude", "longitude", "note", "community")
# "key version mark [padN]": the community list's entry a site was got from (community_sites.py)
PROVENANCE = re.compile(r"[a-z0-9][a-z0-9-]* \d{1,6} [0-9a-f]{10}( pad[1-9])?")
HEADER = (
    "# ClusterDuck's launch sites: the ones you have added, your changes to the club fields that",
    "# come with ClusterDuck, and the club fields you have deleted. The Launch site window keeps",
    "# this file up to date, and it can be changed by hand too.",
    "#",
    "# Each site starts with its short name in square brackets, the name --site takes: lower case",
    "# letters, digits and hyphens. Below it go its name, its latitude and longitude in decimal",
    "# degrees (north and east are positive), and a note, which may be left empty. The short names",
    f"# of club fields taken off the list go under [{DELETED}], one a line. Lines that start",
    "# with # are passed over.",
    "#",
    "# A site got from the community list has a \"community\" line too, which ClusterDuck uses to say",
    "# when the list's copy changes. Delete that line to make the site wholly your own.")


@dataclass(frozen=True)
class Site:
    key: str      # the short name, as --site takes it
    name: str
    latitude: float
    longitude: float
    note: str = ""
    community: str = ""     # where it came from, if from the community list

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
    return os.path.join(safety.config_folder(), "sites.txt")


def _site(key, values):
    """A site from the file, or None if it is not one."""
    try:
        name, note = values["name"], values.get("note", "")
        community = values.get("community", "")
        latitude, longitude = float(values["latitude"]), float(values["longitude"])
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None
    if not (isinstance(name, str) and name.strip() and isinstance(note, str)
            and isinstance(key, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", key)
            and -90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    if not (isinstance(community, str) and PROVENANCE.fullmatch(community)):
        community = ""
    return Site(key, " ".join(name.split()), latitude, longitude, " ".join(note.split()),
                community)


def _parse(text):
    """(the user's sites by short name, deleted built-in short names, whether every line made
    sense) from the text of sites.txt."""
    sound, sections, deleted = True, [], []
    fields = None  # the site being read, deleted under its heading, None before any heading
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            heading = " ".join(line[1:-1].split()).lower()
            if heading == DELETED:
                fields = deleted
            else:
                fields = {}
                sections.append((heading, fields))
        elif fields is deleted:
            deleted.extend(line.replace(",", " ").lower().split())
        elif fields is None:
            sound = False
        else:
            field, equals, value = line.partition("=")
            field = field.strip().lower()
            if not equals or field not in FIELDS or field in fields:
                sound = False
            else:
                fields[field] = value.strip()
    mine = {}
    for key, values in sections:
        site = _site(key, values)
        if site is None or key in mine or values.get("community", "") != site.community:
            sound = False
        if site:
            mine[key] = site
    return mine, {key for key in deleted if key in SITES}, sound


def _text(mine, hidden):
    """sites.txt for these: the changed club fields in their order, then the user's by name."""
    order = [key for key in SITES if key in mine]
    order += sorted((key for key in mine if key not in SITES),
                    key=lambda key: (mine[key].name.casefold(), key))
    lines = list(HEADER)
    for key in order:
        s = mine[key]
        lines += ["", f"[{key}]", f"name = {s.name}", f"latitude = {s.latitude!r}",
                  f"longitude = {s.longitude!r}", f"note = {s.note}".rstrip()]
        if s.community:
            lines.append(f"community = {s.community}")
    if hidden:
        lines += ["", f"[{DELETED}]", *sorted(hidden)]
    return "\n".join(lines) + "\n"


_kept = None  # (path, time changed, size) and what was read then: the list is asked for often


def _read():
    """(the user's sites by short name, deleted built-in short names, whether the file is sound)"""
    global _kept
    path = _path()
    try:
        stat = os.stat(path)
    except OSError:
        return _from_json()
    stamp = (path, stat.st_mtime_ns, stat.st_size)
    if _kept is None or _kept[0] != stamp:
        try:
            with open(path, "rb") as handle:
                data = handle.read()
            try:
                mine, hidden, sound = _parse(data.decode("utf-8-sig"))
            except UnicodeDecodeError:  # saved in the old Windows code page by an editor
                mine, hidden, _ = _parse(data.decode("cp1252", errors="replace"))
                sound = False  # so the file as it was is kept aside when the list is next saved
        except OSError:
            mine, hidden, sound = {}, set(), False
        _kept = stamp, (mine, hidden, sound)
    mine, hidden, sound = _kept[1]
    return dict(mine), set(hidden), sound


def _from_json():
    """The list as kept before sites.txt, from sites.json, which is then copied into sites.txt
    and kept as sites.json.old. Nothing if there is no sites.json."""
    old = os.path.join(safety.config_folder(), "sites.json")
    if not os.path.isfile(old):
        return {}, set(), True
    mine, hidden, sound = {}, set(), True
    try:
        with open(old, encoding="utf-8-sig") as handle:
            values = json.load(handle)
        for key, item in values["sites"].items():
            try:
                item = {"name": item["name"], "latitude": item["lat"], "longitude": item["lon"],
                        "note": item.get("note", "")}
            except (KeyError, TypeError, AttributeError):
                item = {}
            site = _site(key, item)
            if site:
                mine[key] = site
            else:
                sound = False
        hidden = {key for key in values.get("hidden", []) if key in SITES}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        sound = False
    try:
        _write(mine, hidden)
        os.replace(old, old + ".old")
    except OSError:  # the folder cannot be written: read the old file again next time
        return mine, hidden, sound
    return _read()


def _write(mine, hidden):
    """Raises OSError if the folder cannot be written."""
    global _kept
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.lexists(path) and not _read()[2]:  # keep what could not be read, in case it was
        shutil.copyfile(path, path + ".unreadable")  # edited by hand
    with open(path + ".new", "w", encoding="utf-8") as handle:
        handle.write(_text(mine, hidden))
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
            out[i] = replace(site, name=name)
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
    old = next((s for s in sites() if key and s.key == key), None)
    return Site(key or _new_key(name), name, latitude, longitude, note,
                old.community if old else "")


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
