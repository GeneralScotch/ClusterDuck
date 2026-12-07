"""Finding designs on disk and reading finished reports. No GUI code here."""

from __future__ import annotations

import base64
import csv
import html
import os
import re
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser

SKIP_FOLDERS = {"appdata", "node_modules", "__pycache__", "$recycle.bin", "windows",
                "program files", "program files (x86)", "programdata",
                "system volume information"}
TITLE_END = " - cluster Monte Carlo"
HEADING_START = "Cluster ignition Monte Carlo: "
# the ways a report's charts can be shown: (key, what the drop-down menu says)
VIEWS = (("all", "Show all results"),
         ("without_percentiles", "Hide 5th and 95th percentile"),
         ("without_worst", "Hide worst case line"),
         ("median_only", "Show median only"))


# --- what the charts over time show -------------------------------------------

@dataclass(frozen=True)
class Layers:
    """The parts of the charts over time that can be switched. The default shows everything."""

    band_low: int = 5       # lower edge of the percentile band; the upper one is 100 - this
    band: bool = True       # the percentile band
    min_max: bool = True    # the band from the lowest to the highest run
    median: bool = True     # the three lines
    nominal: bool = True
    worst: bool = True
    rail: bool = True       # the highlights: held by the rail,
    limits: bool = True     # limit lines,
    transonic: bool = True  # transonic flight
    supersonic: bool = True  # and supersonic flight
    sigma: bool = True      # the landing map's 1 and 2 sigma areas
    heatmap: int = 0        # the stage the landing heatmap shows (0 the top)
    # set only by the display menu, so that each of its choices keeps its own look
    rail_spread: bool = True   # rail shading shows the spread of exit times, not the median run's
    single_runs: bool = True   # run paths, the nominal run's CG and the panel of single motors


def _menu(band, nominal, worst, single_runs):
    return {"band": band, "min_max": band, "median": True, "nominal": nominal, "worst": worst,
            "rail_spread": band, "single_runs": single_runs}


# what each choice in VIEWS sets; the band's range and the highlights are left as they are
_MENU = {"all": _menu(True, True, True, True),
         "without_percentiles": _menu(False, True, False, True),
         "without_worst": _menu(True, True, False, True),
         "median_only": _menu(False, False, False, False)}

_SPEEDS = ("transonic", "supersonic")
_SPREAD_CHART = ("band", "min_max", "median", "nominal", "worst", "rail") + _SPEEDS
# the switches that apply to each chart that can be redrawn
CONTROLS = {"thrust": _SPREAD_CHART, "centre_of_thrust": _SPREAD_CHART,
            "flight_boost": _SPREAD_CHART + ("limits",),
            "flight_ascent": _SPREAD_CHART + ("limits",),
            "worst_run": ("rail",) + _SPEEDS}
# the switches of the other charts that can be redrawn, and of every such chart
MAP_CONTROLS = {"landing_map": ("sigma",), "landing_heatmap": ("heatmap",)}
SWITCHABLE = {**CONTROLS, **MAP_CONTROLS}


def apply_view(layers, view):
    """The layers after picking a choice of the display menu."""
    return replace(layers, **_MENU[view])


def menu_view(layers):
    """The choice of the display menu that matches the layers, or None if none does."""
    for view, settings in _MENU.items():
        if all(getattr(layers, key) == value for key, value in settings.items()):
            return view
    return None


def stored_view(name, layers):
    """The menu choice whose picture in the report already shows chart `name` with these
    layers, or None if the chart has to be redrawn."""
    if name == "landing_map":  # the report holds it with the areas
        return "all" if layers.sigma else None
    if name == "landing_heatmap":  # the report lists the top stage's; the GUI draws the others
        return "all" if layers.heatmap == 0 else None
    used = CONTROLS[name]
    if not all(getattr(layers, key) for key in ("rail", "limits") + _SPEEDS if key in used):
        return None
    if "band" not in used:
        return "all"
    if layers.band and layers.band_low != 5:
        return None
    return menu_view(layers)


# --- designs -----------------------------------------------------------------

@dataclass
class Design:
    path: str
    size: int
    modified: float


def default_search_folders(project):
    """The places offered by the design finder; only those that exist."""
    home = os.path.expanduser("~")
    candidates = [home]
    for base in (home, os.path.join(home, "OneDrive")):
        candidates += [os.path.join(base, n) for n in ("Desktop", "Documents", "Downloads")]
    candidates += [os.path.join(home, "OneDrive"), project]
    seen, out = set(), []
    for path in candidates:
        key = os.path.normcase(os.path.abspath(path))
        if key not in seen and os.path.isdir(path):
            seen.add(key)
            out.append(path)
    return out


def _is_junction(path):
    check = getattr(os.path, "isjunction", None)  # Python 3.12+
    return bool(check and check(path))


def find_designs(root, stop=lambda: False, max_depth=12):
    """Yield every .ork file under root, skipping hidden and system folders."""
    pending = [(root, 0)]
    while pending and not stop():
        folder, depth = pending.pop(0)  # nearest folders first
        try:
            with os.scandir(folder) as listing:
                entries = list(listing)
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    name = entry.name.lower()
                    if (depth < max_depth and not name.startswith(".")
                            and name not in SKIP_FOLDERS and not _is_junction(entry.path)):
                        pending.append((entry.path, depth + 1))
                elif entry.name.lower().endswith(".ork"):
                    status = entry.stat()
                    yield Design(entry.path, status.st_size, status.st_mtime)
            except OSError:
                continue


# --- reports -----------------------------------------------------------------

@dataclass
class ReportEntry:
    path: str       # the report.html (or other report file)
    name: str       # folder it sits in
    design: str
    modified: float


@dataclass
class Section:
    title: str
    text: str = ""
    images: list = field(default_factory=list)   # (name, source)
    tables: list = field(default_factory=list)   # (header, rows)
    variants: dict = field(default_factory=dict)  # (name, view) -> (name, source) shown that way


@dataclass
class Report:
    path: str
    design: str = ""
    subtitle: str = ""
    warnings: list = field(default_factory=list)
    safety: list = field(default_factory=list)  # the safety notice's points
    headline: list = field(default_factory=list)  # (result, value, detail)
    sections: list = field(default_factory=list)
    data_token: str = ""  # names the chart data written with the report; older reports have none

    @property
    def folder(self):
        return os.path.dirname(self.path)

    def chart_data(self):
        """The saved numbers behind the charts over time. Raises ValueError if there are none."""
        if not self.data_token:
            raise ValueError("this report was made without chart data")
        from .chartdata import FILE, ChartData  # numpy is only needed for this

        path = os.path.join(self.folder, FILE)
        if not os.path.isfile(path):
            raise ValueError(f"{FILE} is missing from the report's folder")
        return ChartData.load(path, self.data_token)

    def replay(self):
        """What was saved to fly the study's runs again. Raises ValueError if there is none."""
        from .replay import FILE, MISSING, Replay

        path = os.path.join(self.folder, FILE)
        if not self.data_token or not os.path.isfile(path):
            raise ValueError(MISSING)
        return Replay.load(path, self.data_token)

    def animation(self):
        """The animation made of this study. Raises ValueError if there is none."""
        from .animation import FILE, Animation

        path = os.path.join(self.folder, FILE)
        if not os.path.isfile(path):
            raise ValueError("no animation has been made of this report yet")
        return Animation.load(path, self.data_token)

    def table(self, title, index=0):
        """(header, rows) of a table in the named section, or None."""
        for section in self.sections:
            if section.title == title and index < len(section.tables):
                return section.tables[index]
        return None

    def charts(self):
        """(label, explanation, name, source) for every chart in reading order."""
        out = []
        for section in self.sections:
            for name, source in section.images:
                label = section.title
                if len(section.images) > 1:
                    label += f": {name.replace('_', ' ')}"
                out.append((label, section.text, name, source))
        return out

    def variant(self, name, view):
        """(name, source) of a chart as drawn for another choice in VIEWS, or None."""
        for section in self.sections:
            if (name, view) in section.variants:
                return section.variants[name, view]
        return None

    def views(self, name=None):
        """The choices besides showing everything that one chart, or any chart, was drawn for."""
        return {view for section in self.sections for chart, view in section.variants
                if name is None or chart == name}

    def chart_bytes(self, name, source):
        """The picture embedded in the report, or the file next to it."""
        if source.startswith("data:") and "," in source:
            return base64.b64decode(source.split(",", 1)[1])
        for candidate in (source, name + ".png"):
            path = os.path.join(self.folder, os.path.basename(candidate))
            if os.path.isfile(path):
                with open(path, "rb") as handle:
                    return handle.read()
        raise OSError(f"the picture for '{name}' is missing")


class _Reader(HTMLParser):
    """Reads back the report.html that report.write_report writes."""

    def __init__(self, report):
        super().__init__(convert_charrefs=True)
        self.report = report
        self.text = None
        self.divs = []
        self.tile = None
        self.rows = self.row = self.header = None

    def _section(self):
        return self.report.sections[-1] if self.report.sections else None

    def _take(self):
        text, self.text = "".join(self.text or []).strip(), None
        return text

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "meta" and attributes.get("name") == "chart-data":
            self.report.data_token = attributes.get("content") or ""
        if tag in ("h1", "h2", "p", "li", "th", "td"):
            self.text = []
        elif tag == "div":
            kind = attributes.get("class") or ""
            self.divs.append(kind)
            if kind == "tile":
                self.tile = {}
            elif kind in ("k", "v", "n"):
                self.text = []
        elif tag == "img" and self._section() is not None:
            name, source = attributes.get("alt") or "chart", attributes.get("src") or ""
            for view, _ in VIEWS[1:]:
                of = attributes.get("data-" + view.replace("_", "-"))
                if of:  # another way of showing a chart that is listed already
                    self._section().variants[of, view] = (name, source)
                    break
            else:
                # data-replaces: an older kind that also dropped runs; data-heatmap: a
                # heatmap of another stage, which the Reports tab draws itself
                if "data-replaces" not in attributes and "data-heatmap" not in attributes:
                    self._section().images.append((name, source))
        elif tag == "table":
            self.rows, self.header = [], None
        elif tag == "tr":
            self.row, self.row_is_header = [], False

    def handle_data(self, data):
        if self.text is not None:
            self.text.append(data)

    def handle_endtag(self, tag):
        report, section = self.report, self._section()
        if tag == "h1":
            heading = self._take()
            if heading.startswith(HEADING_START):
                report.design = heading[len(HEADING_START):]
        elif tag == "h2":
            report.sections.append(Section(self._take()))
        elif tag == "p" and self.text is not None:
            text = self._take()
            if section is None:
                report.subtitle = report.subtitle or text
            else:
                section.text = section.text or text
        elif tag == "li" and "warn" in self.divs:
            report.warnings.append(self._take())
        elif tag == "li" and "safety" in self.divs:
            report.safety.append(self._take())
        elif tag in ("th", "td") and self.row is not None:
            self.row.append(self._take())
            self.row_is_header = tag == "th"
        elif tag == "tr" and self.rows is not None:
            if self.row_is_header:
                self.header = self.row
            else:
                self.rows.append(self.row)
            self.row = None
        elif tag == "table" and self.rows is not None:
            if section is not None:
                section.tables.append((self.header, self.rows))
            self.rows = None
        elif tag == "div" and self.divs:
            kind = self.divs.pop()
            if kind in ("k", "v", "n") and self.tile is not None:
                self.tile[kind] = self._take()
            elif kind == "tile" and self.tile is not None:
                report.headline.append(tuple(self.tile.get(k, "") for k in "kvn"))
                self.tile = None


def parse_report(path):
    """Read a report written by this program. Raises ValueError for anything else."""
    path = os.path.abspath(path)
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    report = Report(path)
    reader = _Reader(report)
    reader.feed(text)
    reader.close()
    if not report.design or not report.headline:
        raise ValueError(f"{os.path.basename(path)} is not a ClusterDuck report")
    return report


def report_entry(path):
    """List entry for a report file, or None if it is not one of ours."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            start = handle.read(4096)
        modified = os.path.getmtime(path)
    except OSError:
        return None
    match = re.search(r"<title>(.*?)</title>", start, re.S)
    if not match or not match.group(1).endswith(TITLE_END):
        return None
    path = os.path.abspath(path)
    return ReportEntry(path, os.path.basename(os.path.dirname(path)),
                       html.unescape(match.group(1)[:-len(TITLE_END)]), modified)


def find_reports(places, max_depth=3):
    """Reports in or below the given folders (or given as files), newest first."""
    found = {}

    def add(path):
        entry = report_entry(path)
        if entry:
            found[os.path.normcase(entry.path)] = entry

    for place in places:
        if os.path.isfile(place):
            add(place)
            continue
        base = os.path.abspath(place)
        for folder, folders, names in os.walk(base):
            depth = 0 if folder == base else os.path.relpath(folder, base).count(os.sep) + 1
            folders[:] = [] if depth >= max_depth else [
                n for n in folders if not n.startswith(".") and n.lower() not in SKIP_FOLDERS]
            for name in names:
                if name.lower().endswith(".html"):
                    add(os.path.join(folder, name))
    return sorted(found.values(), key=lambda e: e.modified, reverse=True)


def read_runs(path, limit=5000):
    """Header and rows of a runs.csv; at most `limit` rows."""
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader, [])
        rows = []
        for row in reader:
            if len(rows) >= limit:
                break
            rows.append(row)
    return header, rows


def free_folder(parent, stem):
    """parent/stem, or parent/stem_2, _3 ... so that no existing report is overwritten."""
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", stem).strip(" .") or "report"
    candidate, number = os.path.join(parent, stem), 1
    while os.path.exists(os.path.join(candidate, "report.html")):
        number += 1
        candidate = os.path.join(parent, f"{stem}_{number}")
    return candidate
