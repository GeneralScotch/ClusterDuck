"""The events of a logged flight as the person has left them, and which simulated event each
matches.

EventSet holds what detection found and what has been done to it by hand: events moved, given
another kind, deleted or added, a time offset for the whole flight, and pairs chosen by hand.
Detecting again keeps all of that: edits are filed under the key of the event they were made to.

Times in an EventSet are the log's own. since_launch() turns one into seconds after liftoff,
which is how the simulation's events are timed, and pairing() matches the two lines.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from .events import KIND_NAMES, LoggedEvent, default_label, detect

# the furthest apart, s after launch, a logged and a simulated event of a kind are still taken
# to be the same event
LIMITS = {"liftoff": 2.0, "rail": 2.0, "ignition": 6.0, "burnout": 4.0, "separation": 8.0,
          "charge": 15.0, "apogee": 15.0, "deploy": 60.0, "landing": 120.0}
SIM_KINDS = tuple(LIMITS)


@dataclass
class SimEvent:
    """An event of the simulated flight, in s after launch."""

    key: str
    kind: str
    label: str
    time: float
    altitude: float = np.nan
    number: int = 0
    body: int = 0


def sim_from_timeline(timeline):
    """The events of a timeline.Timeline (the nominal run's times)."""
    out = []
    for event in timeline.events:
        if event.kind in SIM_KINDS and np.isfinite(event.time):
            out.append(SimEvent(event.key, event.kind, event.label, float(event.time),
                                float(event.altitude), event.number + 1, event.lane))
    return out


def sim_from_animation(events):
    """The events of an animation.Animation.events (a list of dicts)."""
    out = [SimEvent("liftoff", "liftoff", "Liftoff", 0.0)]
    counts = {}
    for event in events:
        kind = event["kind"]
        if kind not in SIM_KINDS or kind == "liftoff":
            continue
        counts[kind] = counts.get(kind, 0) + 1
        out.append(SimEvent(f"{kind}:{counts[kind]}", kind, event["text"], float(event["t"]),
                            number=counts[kind], body=int(event.get("body", 0))))
    return out


@dataclass
class Pair:
    logged: LoggedEvent | None
    sim: SimEvent | None
    since: float = np.nan       # the logged event, s after launch
    manual: bool = False

    @property
    def dt(self):
        """Logged less simulated, s: positive when the flight was later than simulated."""
        if self.logged is None or self.sim is None:
            return np.nan
        return self.since - self.sim.time


def _align(a, b, skip):
    """Index pairs (i, j) that best match two lists of times, in order; some may go unmatched.
    A match costs the difference in time and an unmatched event costs skip, so two events
    further apart than twice skip are left unmatched."""
    n, m = len(a), len(b)
    cost = np.zeros((n + 1, m + 1))
    cost[:, 0] = np.arange(n + 1) * skip
    cost[0, :] = np.arange(m + 1) * skip
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost[i, j] = min(cost[i - 1, j] + skip, cost[i, j - 1] + skip,
                             cost[i - 1, j - 1] + abs(a[i - 1] - b[j - 1]))
    out, i, j = [], n, m
    while i > 0 and j > 0:
        if np.isclose(cost[i, j], cost[i - 1, j - 1] + abs(a[i - 1] - b[j - 1])) and \
                abs(a[i - 1] - b[j - 1]) < 2 * skip:
            out.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif np.isclose(cost[i, j], cost[i - 1, j] + skip):
            i -= 1
        else:
            j -= 1
    return out[::-1]


@dataclass
class Pairing:
    pairs: list          # Pair: matched, then the unmatched of each line
    loose_logged: list   # Pair with no sim
    loose_sim: list      # Pair with no logged

    @property
    def matched(self):
        return [p for p in self.pairs if p.logged is not None and p.sim is not None]

    def of_logged(self, key):
        return next((p for p in self.pairs if p.logged is not None and p.logged.key == key), None)

    def of_sim(self, key):
        return next((p for p in self.pairs if p.sim is not None and p.sim.key == key), None)


class EventSet:
    """What detect() found in a log, and the person's changes to it."""

    def __init__(self, log, found=None, warnings=None):
        self.log = log
        if found is None:
            detection = detect(log)
            found, warnings = detection.events, detection.warnings
        self.found = list(found)
        self.warnings = list(warnings or [])
        self.edits = {}       # key -> {"time", "kind", "label", "deleted"}
        self.hand = []        # events added by hand
        self.offset = 0.0     # s added to the time of liftoff, for a late or early one
        self.manual = {}      # logged key -> simulated key, or "" for none

    # --- the events as they stand ------------------------------------------------------

    def events(self):
        """Every event, edits applied, deleted ones left out, in time order."""
        out = []
        for event in self.found:
            edit = self.edits.get(event.key)
            if edit is None:
                out.append(event)
            elif not edit.get("deleted"):
                changed = replace(event, edited=True)
                if "time" in edit:
                    changed.time = edit["time"]
                    changed.altitude = self._height(edit["time"])
                if "kind" in edit:
                    changed.kind = edit["kind"]
                    changed.label = default_label(edit["kind"], event.number)
                if "label" in edit:
                    changed.label = edit["label"]
                out.append(changed)
        out += self.hand
        return sorted(out, key=lambda e: e.time)

    def deleted(self):
        """The found events that have been deleted, so that they can be brought back."""
        return [e for e in self.found if self.edits.get(e.key, {}).get("deleted")]

    def get(self, key):
        return next((e for e in self.events() if e.key == key), None)

    def _height(self, time):
        if not self.log.has("altitude"):
            return np.nan
        times, values = self.log.valid("altitude")
        return float(np.interp(time, times, values))

    # --- time zero ----------------------------------------------------------------------

    def zero(self):
        """The log's time of liftoff, with the offset, or None if there is no liftoff."""
        lifts = [e.time for e in self.events() if e.kind == "liftoff"]
        return None if not lifts else lifts[0] + self.offset

    def since_launch(self, event):
        """s after liftoff of an event or a time; the log's own time if there is no liftoff."""
        time = event.time if hasattr(event, "time") else float(event)
        zero = self.zero()
        return time - (zero if zero is not None else 0.0)

    # --- editing ------------------------------------------------------------------------

    def _check(self, kind):
        if kind not in KIND_NAMES:
            raise ValueError(f"'{kind}' is not a kind of event")

    def add(self, kind, time, label=None, number=0, body=0):
        """A new event by hand at a time in the log's own time; its key."""
        self._check(kind)
        used = {int(e.key.split(":")[1]) for e in self.hand if e.key.startswith("hand:")}
        key = f"hand:{max(used, default=0) + 1}"
        self.hand.append(LoggedEvent(key, kind, label or default_label(kind, number),
                                     float(time), self._height(time), number, body, "hand",
                                     1.0, "added by hand", True))
        return key

    def _hand(self, key):
        return next((e for e in self.hand if e.key == key), None)

    def move(self, key, time):
        hand = self._hand(key)
        if hand is not None:
            hand.time, hand.altitude = float(time), self._height(time)
        elif any(e.key == key for e in self.found):
            self.edits.setdefault(key, {})["time"] = float(time)
        else:
            raise KeyError(key)

    def retype(self, key, kind):
        self._check(kind)
        hand = self._hand(key)
        if hand is not None:
            hand.kind, hand.label = kind, default_label(kind, hand.number)
        elif any(e.key == key for e in self.found):
            edit = self.edits.setdefault(key, {})
            edit["kind"] = kind
            edit.pop("label", None)
        else:
            raise KeyError(key)

    def rename(self, key, label):
        hand = self._hand(key)
        if hand is not None:
            hand.label = label
        elif any(e.key == key for e in self.found):
            self.edits.setdefault(key, {})["label"] = label
        else:
            raise KeyError(key)

    def delete(self, key):
        if self._hand(key) is not None:
            self.hand = [e for e in self.hand if e.key != key]
        elif any(e.key == key for e in self.found):
            self.edits.setdefault(key, {})["deleted"] = True
        else:
            raise KeyError(key)
        self.manual.pop(key, None)

    def restore(self, key):
        """Undo every edit to a found event."""
        self.edits.pop(key, None)

    def redetect(self):
        """Look again at the log: what was found is replaced, what was done by hand stays."""
        detection = detect(self.log)
        self.found, self.warnings = detection.events, detection.warnings
        keys = {e.key for e in self.found}
        for key in [k for k in self.edits if k not in keys]:
            del self.edits[key]

    # --- matching with the simulation ---------------------------------------------------

    def pair_with(self, logged_key, sim_key):
        """Match a logged event with a simulated one by hand; sim_key None leaves it unmatched."""
        self.manual[logged_key] = sim_key or ""

    def unpair(self, logged_key):
        self.manual.pop(logged_key, None)

    def pairing(self, sim_events):
        """Which logged event goes with which simulated one: by kind, in order, the pairs that
        are not too far apart in time; pairs chosen by hand override that."""
        logged = self.events()
        since = {e.key: self.since_launch(e) for e in logged}
        sims = {s.key: s for s in sim_events}
        chosen = {}
        for key, sim_key in self.manual.items():
            if key in since:
                chosen[key] = sim_key if sim_key in sims else ""
        taken = {v for v in chosen.values() if v}
        pairs = []
        for kind in KIND_NAMES:
            mine = [e for e in logged if e.kind == kind and e.key not in chosen]
            theirs = [s for s in sim_events if s.kind == kind and s.key not in taken]
            skip = LIMITS.get(kind, 15.0) / 2.0
            for i, j in _align([since[e.key] for e in mine], [s.time for s in theirs], skip):
                pairs.append(Pair(mine[i], theirs[j], since[mine[i].key]))
                taken.add(theirs[j].key)
        for key, sim_key in chosen.items():
            event = next(e for e in logged if e.key == key)
            if sim_key:
                pairs.append(Pair(event, sims[sim_key], since[key], manual=True))
        matched_logged = {p.logged.key for p in pairs}
        matched_sim = {p.sim.key for p in pairs}
        loose_logged = [Pair(e, None, since[e.key]) for e in logged
                        if e.key not in matched_logged]
        loose_sim = [Pair(None, s) for s in sim_events if s.key not in matched_sim]
        pairs.sort(key=lambda p: p.sim.time)
        return Pairing(pairs + loose_logged + loose_sim, loose_logged, loose_sim)

    # --- saving -------------------------------------------------------------------------

    def to_json(self):
        return {"found": [e.to_json() for e in self.found], "warnings": self.warnings,
                "edits": self.edits, "hand": [e.to_json() for e in self.hand],
                "offset": self.offset, "manual": self.manual}

    @classmethod
    def from_json(cls, log, stored):
        made = cls(log, found=[LoggedEvent.from_json(e) for e in stored.get("found", [])],
                   warnings=stored.get("warnings", []))
        made.edits = {k: dict(v) for k, v in stored.get("edits", {}).items()}
        made.hand = [LoggedEvent.from_json(e) for e in stored.get("hand", [])]
        made.offset = float(stored.get("offset", 0.0))
        made.manual = dict(stored.get("manual", {}))
        return made
