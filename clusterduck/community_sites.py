"""The community list of launch sites: a file on GitHub that anyone may read, kept in the
ClusterDuck-Sites repository.

This fetches it, keeps a copy in the settings folder so that it can be searched without a
connection, and copies sites from it into the user's own list. Everything in the file was typed
by somebody else, so every entry is checked much as a typed site is, and a bad one is passed
over. Sharing a site is sites_share.py. No window code here.
"""

from __future__ import annotations

import datetime
import hashlib
import http.client
import json
import math
import os
import re
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass, replace

from . import safety, siteimage, sites_store, terrain

REPOSITORY = "GeneralScotch/ClusterDuck-Sites"
INDEX_URL = f"https://raw.githubusercontent.com/{REPOSITORY}/main/index.json"
# the same file by way of another host, for when the first cannot be reached
MIRROR_URL = f"https://cdn.jsdelivr.net/gh/{REPOSITORY}@main/index.json"
AGENT = "ClusterDuck"
FORMAT = 1
MAX_BYTES = 5_000_000
MAX_SITES = 20_000
TIMEOUT = 30
FRESH = 24 * 3600       # seconds: the list is not fetched again sooner, unless asked for
CLUB_LIMIT, WEBSITE_LIMIT, PAD_LIMIT = 80, 200, 5


class NewerList(ValueError):
    """The list is in a form that this ClusterDuck does not know."""


@dataclass(frozen=True)
class Shared:
    """A site of the community list."""
    key: str
    name: str
    latitude: float
    longitude: float
    country: str
    version: int
    status: str = "active"
    note: str = ""
    pads: tuple = ()        # ((latitude, longitude), ...)
    club: str = ""
    website: str = ""
    ceiling_ft: int | None = None
    checked: str = ""
    submitted_by: str = ""

    @property
    def position(self):
        return self.latitude, self.longitude

    @property
    def closed(self):
        return self.status == "closed"


@dataclass
class Listing:
    """The list as last fetched."""
    sites: list
    skipped: int = 0                # entries that could not be used
    fetched: datetime.datetime | None = None     # UTC, None if there is no list at all
    problem: str = ""               # why the newest list could not be had, if it could not


# --- reading the list -------------------------------------------------------

def _line(value, limit):
    """A value as one printable line of no more than limit characters, or None."""
    if not isinstance(value, str) or len(value) > 4 * limit:
        return None
    value = "".join(c for c in value
                    if c in " \t\r\n" or not unicodedata.category(c).startswith("C"))
    value = " ".join(value.split())
    return value if len(value) <= limit else None


def _position(latitude, longitude):
    """(latitude, longitude) if the two can be a launch site, else None."""
    if isinstance(latitude, bool) or isinstance(longitude, bool) \
            or not isinstance(latitude, (int, float)) or not isinstance(longitude, (int, float)):
        return None
    try:
        latitude, longitude = float(latitude), float(longitude)
    except OverflowError:
        return None
    if not (math.isfinite(latitude) and math.isfinite(longitude)
            and -90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    if terrain.real_site((latitude, longitude)) is None:
        return None
    return round(latitude, 6), round(longitude, 6)


def parse_entry(values):
    """The Shared site of one entry of the list, or None if it cannot be used. A detail that
    can be done without is left out if it is wrong."""
    if not isinstance(values, dict):
        return None
    key, country = values.get("key"), values.get("country")
    name = _line(values.get("name"), sites_store.NAME_LIMIT)
    position = _position(values.get("lat"), values.get("lon"))
    version, status = values.get("version"), values.get("status")
    if not (isinstance(key, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", key)
            and name and position
            and isinstance(country, str) and re.fullmatch(r"[A-Z]{2}", country)
            and type(version) is int and 1 <= version < 10**6
            and status in ("active", "closed")
            and name.casefold() not in (t.casefold() for t in sites_store.RESERVED)):
        return None
    pads = []
    if isinstance(values.get("pads"), list):
        for pad in values["pads"][:PAD_LIMIT]:
            if isinstance(pad, list) and len(pad) == 2:
                point = _position(*pad)
                if point:
                    pads.append(point)
    website = _line(values.get("website"), WEBSITE_LIMIT) or ""
    if not re.fullmatch(r"https?://\S+", website):
        website = ""
    ceiling = values.get("ceiling_ft")
    if not (type(ceiling) is int and 0 < ceiling <= 200_000):
        ceiling = None
    checked = _line(values.get("checked"), 10) or ""
    return Shared(key=key, name=name, latitude=position[0], longitude=position[1],
                  country=country, version=version, status=status,
                  note=_line(values.get("note"), sites_store.NOTE_LIMIT) or "",
                  pads=tuple(pads), club=_line(values.get("club"), CLUB_LIMIT) or "",
                  website=website, ceiling_ft=ceiling,
                  checked=checked if re.fullmatch(r"\d{4}-\d{2}-\d{2}", checked) else "",
                  submitted_by=_line(values.get("submitted_by"), 45) or "")


def parse_index(values):
    """(sites, entries passed over) of the list file's contents. Raises NewerList, or ValueError
    if it is not a list of sites at all."""
    if not isinstance(values, dict) or type(values.get("format")) is not int:
        raise ValueError("it is not a list of launch sites")
    if values["format"] != FORMAT:
        raise NewerList("Update ClusterDuck to read the newest site list.")
    entries = values.get("sites")
    if not isinstance(entries, list):
        raise ValueError("it is not a list of launch sites")
    sites, seen = [], set()
    for entry in entries[:MAX_SITES]:
        site = parse_entry(entry)
        if site and site.key not in seen:
            seen.add(site.key)
            sites.append(site)
    return sites, len(entries) - len(sites)


def _loads(data):
    try:
        return json.loads(data.decode("utf-8-sig"))
    except RecursionError:
        raise ValueError("it is nested too deeply") from None


# --- fetching and keeping ---------------------------------------------------

def kept_path():
    return os.path.join(safety.config_folder(), "community_sites.json")


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _kept():
    """(Listing, ETag, the list's own contents) from the kept copy, or None."""
    try:
        with open(kept_path(), "rb") as handle:
            data = handle.read(2 * MAX_BYTES + 1)
        if len(data) > 2 * MAX_BYTES:
            return None
        values = _loads(data)
        fetched = datetime.datetime.strptime(values["fetched"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=datetime.timezone.utc)
        sites, skipped = parse_index(values["index"])
        etag = values.get("etag")
        return (Listing(sites, skipped, fetched), etag if isinstance(etag, str) else "",
                values["index"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def kept():
    """The list as kept from last time, or None."""
    found = _kept()
    return found[0] if found else None


def _keep(index, etag, fetched):
    path = kept_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".new", "w", encoding="utf-8") as handle:
            json.dump({"fetched": fetched.strftime("%Y-%m-%dT%H:%M:%SZ"), "etag": etag,
                       "index": index}, handle, ensure_ascii=False)
        os.replace(path + ".new", path)
    except (OSError, ValueError):   # it is only fetched again next time
        pass


def _download(url, etag=""):
    """(contents, ETag) of a file, or (None, ETag) if it has not changed since that ETag."""
    headers = {"User-Agent": AGENT}
    if etag:
        headers["If-None-Match"] = etag
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers),
                                    timeout=TIMEOUT) as response:
            data = response.read(MAX_BYTES + 1)
            new = response.headers.get("ETag") or ""
    except urllib.error.HTTPError as exc:
        if exc.code == 304 and etag:
            return None, etag
        raise
    if len(data) > MAX_BYTES:
        raise ValueError("it is far larger than a list of sites should be")
    return data, new


def _why(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return f"the server answered {exc.code}"
    return str(getattr(exc, "reason", exc)) or exc.__class__.__name__


def fetch(refresh=False, now=None):
    """The community list, fetched if the kept copy is a day old or a fresh one is asked for. A
    list that cannot be had leaves the kept copy, and says why."""
    now = now or _now()
    found = _kept()
    old, etag, index = found if found else (Listing([]), "", None)
    if found and not refresh and 0 <= (now - old.fetched).total_seconds() < FRESH:
        return old
    failures = []
    for url, known in ((INDEX_URL, etag), (MIRROR_URL, "")):
        try:
            data, new = _download(url, known)
            if data is None:                    # not changed
                _keep(index, new, now)
                return replace(old, fetched=now)
            values = _loads(data)
            sites, skipped = parse_index(values)
        except NewerList as exc:
            old.problem = str(exc)
            return old
        except (OSError, ValueError, http.client.HTTPException) as exc:
            failures.append(_why(exc))
            continue
        # the mirror's ETag is its own, and would mean nothing to the first host
        _keep(values, new if url == INDEX_URL else "", now)
        return Listing(sites, skipped, now)
    old.problem = f"The community list could not be fetched ({failures[0]})."
    return old


# --- searching --------------------------------------------------------------

def distance_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 \
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0088 * math.asin(min(1.0, math.sqrt(h)))


def countries(sites):
    return sorted({s.country for s in sites if not s.closed})


def search(sites, text="", near=None, within_km=None, country=None):
    """[(site, km from near or None)] of the open sites with every word of text in their name,
    club, note or country: nearest first if near is given, else by name."""
    words = sites_store._plain(text).split()
    out = []
    for site in sites:
        if site.closed or (country and site.country != country):
            continue
        plain = sites_store._plain(f"{site.name} {site.key} {site.club} {site.note} "
                                   f"{site.country}")
        if not all(word in plain for word in words):
            continue
        km = distance_km(near, site.position) if near else None
        if km is not None and within_km is not None and km > within_km:
            continue
        out.append((site, km))
    out.sort(key=lambda item: (item[1] if near else 0, item[0].name.casefold(), item[0].key))
    return out


def report_line(position):
    """What a report says of a launch site got from the community list, or "" if the one at
    this position was not got from it."""
    if position is None or None in position:
        return ""
    site = sites_store.at(*position)
    where = site and provenance(site)
    if not where:
        return ""
    listing = kept()
    entry = next((e for e in listing.sites if e.key == where[0]), None) if listing else None
    checked = f", checked {entry.checked}" if entry and entry.checked else ""
    return f"{site.name} (community list{checked})"


# --- in the user's own list -------------------------------------------------

def fingerprint(name, position, note):
    """A short mark of what a site held, to tell whether it has been changed since."""
    text = f"{name}\n{position[0]:.6f}\n{position[1]:.6f}\n{note}"
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:10]


def provenance(site):
    """(key in the community list, version, fingerprint, pad number or 0) of a site got from
    it, or None."""
    match = re.fullmatch(r"([a-z0-9][a-z0-9-]*) (\d{1,6}) ([0-9a-f]{10})(?: pad([1-9]))?",
                         site.community)
    return (match[1], int(match[2]), match[3], int(match[4] or 0)) if match else None


def edited(site):
    """Whether a site from the list has been changed by the user since."""
    where = provenance(site)
    return bool(where) and fingerprint(site.name, site.position, site.note) != where[2]


def _mark(site, entry, pad):
    text = f"{entry.key} {entry.version} {fingerprint(site.name, site.position, site.note)}"
    return replace(site, community=text + (f" pad{pad}" if pad else ""))


def position_of(entry, pad=0):
    """The entry's own point, or its pad of that number."""
    return entry.pads[pad - 1] if 0 < pad <= len(entry.pads) else entry.position


def mine(entry, sites=None):
    """The user's site that is this entry, or None: one got from it, or one at the same place."""
    sites = sites_store.sites() if sites is None else sites
    for site in sites:
        where = provenance(site)
        if where and where[0] == entry.key:
            return site
    points = [entry.position, *entry.pads]
    at = next((s for s in sites if any(sites_store._same(s.position, p) for p in points)), None)
    if at:
        return at
    fields = {siteimage.pad_key(p) for p in points}     # a club field by its launch pad
    return next((s for s in sites if s.key in fields and not s.changed), None)


def clashes(entry, pad=0, sites=None):
    """(the user's site with the entry's name, the one at its position), either being None."""
    sites = sites_store.sites() if sites is None else sites
    name = entry.name.casefold()
    position = position_of(entry, pad)
    return (next((s for s in sites if s.name.casefold() == name), None),
            next((s for s in sites if sites_store._same(s.position, position)), None))


def add(entry, name=None, pad=0, in_place_of=None):
    """Copy a site of the list into the user's own, at its point or its pad of that number. name
    is another name to give it; in_place_of the short name of one of the user's sites that it
    takes over. Raises ValueError saying what is in the way, or OSError."""
    position = position_of(entry, pad)
    site = sites_store.check(name or entry.name, f"{position[0]:.6f}, {position[1]:.6f}",
                             entry.note, in_place_of)
    site = _mark(site, entry, pad)
    sites_store.save(site)
    return site


def free_name(entry, sites=None):
    """The entry's name, or that with a number, so that no site of the user's has it."""
    sites = sites_store.sites() if sites is None else sites
    taken = {s.name.casefold() for s in sites}
    taken.update(text.casefold() for text in sites_store.RESERVED)
    name, n = entry.name, 2
    while name.casefold() in taken:
        tail = f" ({n})"
        name, n = entry.name[:sites_store.NAME_LIMIT - len(tail)] + tail, n + 1
    return name


def updates(listing, sites=None):
    """[(the user's site, the entry)] for the sites got from the list whose entry is newer."""
    sites = sites_store.sites() if sites is None else sites
    entries = {entry.key: entry for entry in listing.sites}
    out = []
    for site in sites:
        where = provenance(site)
        if where and where[0] in entries and entries[where[0]].version > where[1]:
            out.append((site, entries[where[0]]))
    return out


def take_update(site, entry):
    """Make the user's site what the entry now says, keeping its short name, and its own name if
    the new one is another site's. Raises ValueError or OSError."""
    pad = provenance(site)[3]
    pad = pad if pad <= len(entry.pads) else 0
    position = position_of(entry, pad)
    others = [s for s in sites_store.sites() if s.key != site.key]
    name = entry.name
    if any(s.name.casefold() == name.casefold() for s in others):
        name = site.name
    new = sites_store.check(name, f"{position[0]:.6f}, {position[1]:.6f}", entry.note, site.key)
    sites_store.save(_mark(new, entry, pad))


def keep_mine(site, entry):
    """Leave the user's site as it is, and say no more about this version of the entry."""
    where = provenance(site)
    text = f"{entry.key} {entry.version} {where[2]}" + (f" pad{where[3]}" if where[3] else "")
    sites_store.save(replace(site, community=text))
