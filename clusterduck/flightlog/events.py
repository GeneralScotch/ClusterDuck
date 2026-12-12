"""Finding the events of a flight in a log: liftoff, motors lighting and burning out, ejection
charges and separations, apogee, parachutes opening, landing.

An event comes from the computer itself where it logs one (its flight states, a pyro channel
whose continuity is lost when it fires), and otherwise from the data:

    liftoff    the acceleration leaves its pad reading; or the height leaves the pad
    burnout    the end of each stretch of thrust (the acceleration falls back below the pad
               reading); or the peak of the vertical speed when the log has no acceleration
    ignition   each stretch of thrust after the first: a second stage or an air start
    apogee     the top of the barometric height
    deploy     the descent rate drops sharply (a parachute opening), snapped to the opening
               shock in the acceleration when there is one. A parachute that opens at apogee
               is not seen this way: the descent only speeds up to its terminal rate.
    landing    the height stops changing after the descent

Every event says how it was found and how sure that is, so that what is a guess can be
checked. detect() never raises on odd data: what it cannot find it leaves out, and says why in
its warnings.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .model import PYRO, FlightLog

G = 9.80665
KINDS = (("liftoff", "Liftoff"), ("rail", "Leaves the rail"), ("ignition", "Motor lights"),
         ("burnout", "Burnout"), ("separation", "Separation"),
         ("charge", "Ejection charge fires"), ("apogee", "Apogee"),
         ("deploy", "Parachute opens"), ("landing", "Landing"))
KIND_NAMES = dict(KINDS)

THRUST_ABOVE = 0.3 * G   # m/s²: this far above the pad reading is thrust
MIN_BURN = 0.1           # s: a stretch of thrust shorter than this is a shock, not a motor
MIN_LATER_BURN = 0.3     # s: after the first, a motor (a second stage, an air start) burns this long:
#                          an ejection charge's shock is not one
MERGE = 0.15             # s: stretches of thrust closer than this are one
MIN_CLIMB = 5.0          # m: less than this is not a flight
DROP = 0.5               # a descent rate that falls to this fraction of what it was was braked
NOISE = 7.0              # and by this many times how much the rate wanders over the descent
NOISE_NEAR = 2.0         # (this many where the computer says a charge fired about then)
MIN_RATE = 6.0           # m/s: braking is looked for above this descent rate
SHOCK = 3.0 * G          # m/s²: an opening shock this far from the pad reading
MAX_OPENINGS = 3         # a drogue, a main and one more: more than that is swinging, not a canopy
LATE_LANDED = 5.0       # s: a computer's landed state later than this is not the touchdown
HOLD = 2.0               # s: a drop in the descent rate has to last this long to be a parachute
REDUNDANT = 5.0          # s: charges fired this close together are one (an output is often
#                          repeated for redundancy): only the first counts
FIRED = 0.3              # a continuity voltage this fraction of its pad value is a fired channel


@dataclass
class LoggedEvent:
    key: str            # who it is: stays with the event when it is moved or its kind changed
    kind: str           # one of KINDS
    label: str
    time: float         # s, in the log's own time
    altitude: float = np.nan   # m above the pad
    number: int = 0     # the motor, charge or parachute, from 1
    body: int = 0       # the part it happens to: 0 the rocket, k the part that left at stage k
    source: str = "found"      # computer (the computer logged it), found (from the data), hand
    sure: float = 0.5   # 0 to 1: how sure it is of the event
    note: str = ""      # how it was found
    edited: bool = False       # moved or changed by hand

    def to_json(self):
        return {k: (None if isinstance(v, float) and not np.isfinite(v) else v)
                for k, v in self.__dict__.items()}

    @classmethod
    def from_json(cls, stored):
        values = dict(stored)
        for name in ("time", "altitude"):
            if values.get(name) is None:
                values[name] = np.nan
        return cls(**{k: v for k, v in values.items() if k in cls.__dataclass_fields__})


@dataclass
class Detection:
    events: list
    warnings: list = field(default_factory=list)


def default_label(kind, number=0):
    if kind == "ignition":
        return f"Motor {number} lights" if number > 1 else "Motor lights"
    if kind == "burnout":
        return f"Burnout {number}" if number > 1 else "Burnout"
    if kind == "charge":
        return f"Ejection charge {number} fires" if number > 1 else "Ejection charge fires"
    if kind == "deploy":
        return f"Parachute {number} opens" if number > 1 else "Parachute opens"
    if kind == "separation":
        return f"Separation {number}" if number > 1 else "Separation"
    return KIND_NAMES.get(kind, kind)


# --- signals ------------------------------------------------------------------------

def _smooth(values, n):
    """A moving average n samples wide, with the ends held."""
    if n <= 1 or values.size < 2:
        return values
    padded = np.pad(values, (n // 2, n - 1 - n // 2), mode="edge")
    total = np.cumsum(np.insert(padded, 0, 0.0))
    return (total[n:] - total[:-n]) / n


def _runs(mask):
    """(first, one past the last) of each stretch where mask holds."""
    edges = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    return list(zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)))


class _Signals:
    """The log's channels on one even time line, so that they can be compared."""

    def __init__(self, log):
        self.log = log
        rates = [log.rate(n) for n in ("altitude", "accel", "accel_x", "velocity")
                 if log.has(n)]
        fast = max(rates, default=20.0)
        self.dt = float(min(0.05, max(0.01, 1.0 / max(fast, 1.0))))
        span = log.t[-1] - log.t[0]
        self.dt = max(self.dt, span / 2_000_000)
        self.t = np.arange(log.t[0], log.t[-1] + self.dt / 2, self.dt)
        self._cache = {}

    def n(self, seconds):
        return max(1, int(round(seconds / self.dt)))

    def get(self, name):
        if name not in self._cache:
            if not self.log.has(name):
                self._cache[name] = None
            else:
                times, values = self.log.valid(name)
                self._cache[name] = np.interp(self.t, times, values)
        return self._cache[name]

    def altitude(self):
        return self.get("altitude")

    def accel(self):
        values = self.get("accel")
        return values if values is not None else self.get("accel_x")

    def at(self, time, values):
        return float(np.interp(time, self.t, values))

    def index(self, time):
        return int(np.clip(round((time - self.t[0]) / self.dt), 0, self.t.size - 1))


# --- the pieces of a flight ---------------------------------------------------------

def _apogee(sig, warnings):
    """(time, height) of the top of the flight, or None."""
    alt = sig.altitude()
    if alt is None:
        speed = sig.get("velocity")
        if speed is None:
            warnings.append("the log has no altitude or speed, so apogee cannot be found")
            return None
        speed = _smooth(speed, sig.n(0.5))
        up = np.flatnonzero(speed > MIN_RATE)
        if not up.size:
            return None
        after = np.flatnonzero(speed[up[0]:] <= 0)
        return None if not after.size else (float(sig.t[up[0] + after[0]]), np.nan)
    smooth = _smooth(alt, sig.n(0.5))
    pad = float(np.median(smooth[sig.t <= sig.t[0] + 1.0]))
    peak_at = int(np.argmax(smooth))
    peak = float(smooth[peak_at])
    if peak - pad < MIN_CLIMB:
        warnings.append(f"the height never rises more than {MIN_CLIMB:g} m above the pad: this "
                        "does not look like a flight")
        return None
    still_up = smooth[-1] > peak - max(3.0, 0.02 * (peak - pad))
    if peak_at >= smooth.size - sig.n(1.0) or still_up:
        warnings.append("the log ends before the descent, so apogee is not in it")
        return None
    return float(sig.t[peak_at]), peak


def _rest_reading(sig, apogee):
    """(the acceleration the log reads at rest, whether it was seen on the pad). A log that
    starts under thrust has no pad to read: whether it counts 1 g (the force the sensor feels)
    or 0 (gravity taken out) shows in the steady descent under a parachute."""
    a = _smooth(sig.accel(), sig.n(0.04))
    first = float(np.median(a[sig.t <= sig.t[0] + 1.0]))
    if abs(first - G) < 0.3 * G or abs(first) < 0.3 * G:
        return first, True
    if "accel_rest" in sig.log.meta:    # a reader that knows how its computer reports it
        return float(sig.log.meta["accel_rest"]), False
    late = a[sig.t >= (apogee if apogee is not None else sig.t[0]) + 0.6 * (sig.t[-1] - (
        apogee if apogee is not None else sig.t[0]))]
    if late.size >= sig.n(5.0):
        for reading in (G, 0.0):
            if abs(float(np.median(late)) - reading) < 0.4 * G:
                return reading, False
    return first, True


def _thrust(sig, limit, rest=None):
    """(the pad's acceleration reading, the stretches of thrust as (start, end) times)."""
    values = sig.accel()
    if values is None:
        return None
    a = _smooth(values, sig.n(0.04))
    if rest is None:
        rest = float(np.median(a[sig.t <= sig.t[0] + 1.0]))
    runs = [(i, j) for i, j in _runs(a > rest + THRUST_ABOVE) if (j - i) * sig.dt >= MIN_BURN]
    merged = []
    for i, j in runs:
        if limit is not None and sig.t[i] >= limit:
            break
        if merged and (i - merged[-1][1]) * sig.dt < MERGE:
            merged[-1] = (merged[-1][0], j)
        else:
            merged.append((i, j))
    merged = [m for k, m in enumerate(merged)
              if k == 0 or (m[1] - m[0]) * sig.dt >= MIN_LATER_BURN]
    out = []
    for i, j in merged:
        origin = i
        while i > 0 and a[i - 1] > rest + 0.1 * G and (origin - i) * sig.dt < 0.5:
            i -= 1
        out.append((float(sig.t[i]), float(sig.t[min(j, sig.t.size - 1)]), i == 0))
    return rest, out


def _liftoff_from_height(sig):
    alt = sig.altitude()
    if alt is None:
        return None
    s = _smooth(alt, sig.n(0.2))
    pad = s[sig.t <= sig.t[0] + 1.0]
    base = float(np.median(pad))
    sigma = float(1.4826 * np.median(np.abs(pad - base))) if pad.size else 0.0
    above = np.flatnonzero(s > base + max(3 * sigma, 2.0))
    if not above.size:
        return None
    i = above[0]
    while i > 0 and s[i - 1] > base + max(sigma, 0.3):
        i -= 1
    return float(sig.t[i])


def _landing(sig, apogee, warnings):
    """When the height stops changing after the descent, or None."""
    alt = sig.altitude()
    if alt is None:
        return None
    s = _smooth(alt, sig.n(0.5))
    i0 = sig.index(apogee)
    tail = s[-max(1, sig.n(min(5.0, 0.2 * (sig.t[-1] - apogee)))):]
    final = float(np.median(tail))
    sigma = float(1.4826 * np.median(np.abs(tail - final)))
    n2 = sig.n(2.0)
    if s.size - i0 < 2 * n2 or abs(s[-1] - s[-1 - n2]) / 2.0 > 0.7:
        warnings.append("the log ends before the rocket has landed")
        return None
    bound = final + max(1.0, 4 * sigma)
    bad = np.flatnonzero(s[i0:] > bound)
    if not bad.size:
        return float(sig.t[i0])
    last = i0 + int(bad[-1]) + 1
    if last >= s.size - n2:
        warnings.append("the log ends before the rocket has landed")
        return None
    return float(sig.t[last])


def _deploys(sig, apogee, landing, fired=()):
    """Times where the descent rate drops sharply and stays down (a parachute opening): the
    mean rate in the seconds after is well under the fastest it had just been going, and by more
    than the rate wanders about its mean there (a barometer's rate swings widely from sample to
    sample, and a canopy that swings or meets a gust is not another parachute). The sharpest
    drops are kept, a few seconds apart and no more than MAX_OPENINGS of them."""
    alt = sig.altitude()
    if alt is None:
        return []
    rate = -np.gradient(_smooth(alt, sig.n(0.5)), sig.dt)
    one = _smooth(rate, sig.n(1.0))
    total = np.concatenate(([0.0], np.cumsum(rate)))
    # how much the rate wanders about its own trend through the descent: a barometer's does
    # by several metres a second, and a drop has to stand out from that
    low, high = sig.index(apogee) + sig.n(5.0), (sig.index(landing) if landing is not None
                                                 else sig.t.size - 1)
    wander = 0.0
    if high - low > sig.n(20.0):
        trend = _smooth(one, sig.n(8.0))
        wander = float(1.4826 * np.median(np.abs((one - trend)[low:high])))

    def mean(a, b):
        return (total[b] - total[a]) / (b - a)

    first = sig.index(apogee)
    # the seconds after an opening are looked at too, so they must end before the ground
    last = sig.index(landing) - sig.n(0.5) if landing is not None else sig.t.size - 1
    width, gap = sig.n(HOLD + 0.5), sig.n(1.0)   # the rate settles for a second after opening
    quick = _smooth(rate, sig.n(0.5))
    candidates = []
    for i in range(max(first, width), min(last, sig.t.size - 1) - width - gap):
        before = float(one[i - width:i + 1].max())
        after = mean(i + gap, i + gap + width)
        near = any(abs(sig.t[i] - f) < 4.0 for f in fired)
        if (before > MIN_RATE and after < DROP * before and alt[i] > 3.0
                and before - after > max(3.0, (NOISE_NEAR if near else NOISE) * wander)):
            candidates.append((before - after, i, before, after))
    out = []
    for drop, i, before, after in sorted(candidates, reverse=True):
        if len(out) < MAX_OPENINGS and all(abs(i - j) > sig.n(2 * HOLD) for j, _ in out):
            # when it began: the rate first below half way between the two levels, from where
            # it stood highest
            j = i - width + int(np.argmax(one[i - width:i + 1]))
            while j < i + gap + width and quick[j] > 0.5 * (before + after):
                j += 1
            out.append((i, j))
    out = sorted(j for _, j in out)
    times = []
    accel = sig.accel()
    still = (float(np.median(accel[max(0, first - sig.n(0.5)):first + sig.n(0.5) + 1]))
             if accel is not None else 0.0)
    for i in out:
        at = float(sig.t[i])
        if accel is not None:
            lo, hi = sig.index(at - 1.0), sig.index(at + 1.5)
            window = np.abs(accel[lo:hi + 1] - still)
            if window.size and window.max() > SHOCK:
                at = float(sig.t[lo + int(np.argmax(window))])
                times.append((at, 0.75, "the descent slows, with an opening shock"))
                continue
        times.append((at, 0.5, "the descent rate drops sharply"))
    return times


def _fired(t, v, lift, end):
    """When a pyro channel's voltage says it fired, or None."""
    if t.size < 3:
        return None
    pad = v[t < lift] if np.isfinite(lift) else v[:max(3, t.size // 5)]
    base = float(np.median(pad if pad.size else v[:3]))
    first = t >= (lift - 0.2 if np.isfinite(lift) else t[0])
    if base > 0.5:                      # continuity: the voltage is lost when it fires
        low = (v < FIRED * base) & first
        rise = False
    elif float(np.nanmax(v)) > 0.5:     # a channel that is high only when it fires
        low = (v > 0.5) & first
        rise = True
    else:
        return None
    for i, j in _runs(low):
        if j >= t.size or (t[j - 1] - t[i]) >= 0.3 or j - i >= 3:
            return float(t[i]), rise
    return None


def _states(log):
    """(kind, time, name, False) of what the computer's flight states say, first of each."""
    if not log.has("state") or not log.states:
        return []
    times, values = log.valid("state")
    seen, out = set(), []
    last = None
    for t, v in zip(times, values):
        if v == last:
            continue
        last = v
        name = log.states.get(int(v), "").lower()
        for word, kind in (("boost", "liftoff"), ("fast", "burnout"), ("coast", "burnout"),
                           ("drogue", "apogee"), ("main", "charge"), ("landed", "landing")):
            if word in name and kind not in seen:
                seen.add(kind)
                out.append((kind, float(t), name, False))
                break
    return out


def _own_events(log):
    """(kind, time, label, True) of what a reader found the computer itself recorded in a file
    that is not one of its flight states: a header saying when it fired, a flag that went up."""
    return [(kind, float(when), label, True)
            for kind, when, label in log.meta.get("computer_events", ())]


def _pyro_events(log, lift, t_top, add):
    """Add the events the computer's pyro channels say: a charge fires. Returns the times."""
    fired = []
    for name in log.data:
        if name.startswith(PYRO) and log.has(name):
            times, values = log.valid(name)
            found = _fired(times, values, lift, times[-1])
            if found:
                fired.append((found[0], name[len(PYRO):], found[1]))
    for n, (when, name, rise) in enumerate(sorted(fired), 1):
        before = t_top is not None and when < t_top - 1.0
        kind = "separation" if before else "charge"
        how = ("the channel's output goes high" if rise else
               "the channel's continuity is lost, as it is when it fires")
        add(f"{kind}:{n}", kind, when, 0.7, how, number=n,
            label=f"Pyro '{name}' fires" + (" (before apogee: taken as a separation)"
                                            if before else ""), source="computer")
    return [f[0] for f in fired]


# --- all together -------------------------------------------------------------------

def detect(log):
    """The events found in a log: a Detection of LoggedEvents in time order, and warnings."""
    warnings = []
    if log.t.size < 10:
        return Detection([], ["the log has too few samples to find events in"])
    sig = _Signals(log)
    events = []

    def add(key, kind, time, sure, note, label=None, number=0, source="found", body=0):
        alt = sig.altitude()
        height = sig.at(time, alt) if alt is not None else np.nan
        events.append(LoggedEvent(key, kind, label or default_label(kind, number), float(time),
                                  height, number, body, source, sure, note))

    top = _apogee(sig, warnings)
    t_top = top[0] if top else None
    rest, on_pad = (None, True)
    if sig.accel() is not None:
        rest, on_pad = _rest_reading(sig, t_top)
    thrust = _thrust(sig, t_top, rest)
    states = _states(log) + _own_events(log)
    from_computer = {kind for kind, _, _, _ in states}

    # liftoff
    lift = np.nan
    if thrust and thrust[1]:
        rest, runs = thrust
        lift = runs[0][0]
        start_in = runs[0][2]
        note = "the acceleration leaves its pad reading"
        sure = 0.9
        if start_in:
            note, sure = "the log starts with the rocket already under thrust", 0.3
            warnings.append("the log starts after liftoff: its first samples are under thrust")
        if on_pad and abs(rest - G) > 0.3 * G and abs(rest) > 0.3 * G:
            warnings.append(f"the acceleration on the pad reads {rest / G:.2f} g, which is "
                            "neither 1 g nor 0: its units or axis may be wrong")
    else:
        height = _liftoff_from_height(sig)
        if height is not None:
            lift, note, sure = height, "the height leaves the pad (no acceleration to time it)", 0.5
    if "liftoff" in from_computer:
        when, own = next((t, n) for k, t, _, n in states if k == "liftoff")
        if own and np.isfinite(lift) and when - lift > 0.3 and sure >= 0.9:   # from acceleration
            # the computer's flag is its detection of the launch, which comes after the launch
            add("liftoff", "liftoff", lift, sure, note + f"; the computer's own launch flag "
                f"came {when - lift:.1f} s later")
        else:
            extra = (f"; the data say {lift:.2f} s" if np.isfinite(lift) and abs(lift - when) > 0.3
                     else "")
            add("liftoff", "liftoff", when, 1.0, ("the computer's own record" if own else
                                                  "the computer's own boost state") + extra,
                source="computer")
            lift = when
    elif np.isfinite(lift):
        add("liftoff", "liftoff", lift, sure, note)
    else:
        warnings.append("no liftoff was found: times are the log's own")

    # motors
    if thrust:
        _, runs = thrust
        for n, (start, end, at_start) in enumerate(runs, 1):
            if n > 1:
                add(f"ignition:{n}", "ignition", start, 0.8,
                    "thrust again after a coast", number=n)
            add(f"burnout:{n}", "burnout", end, 0.85,
                "the acceleration falls back below the pad reading", number=n)
    elif sig.get("velocity") is not None and top:
        speed = _smooth(sig.get("velocity"), sig.n(0.5))
        lo, hi = sig.index(lift) if np.isfinite(lift) else 0, sig.index(top[0])
        if hi > lo:
            add("burnout:1", "burnout", sig.t[lo + int(np.argmax(speed[lo:hi]))], 0.4,
                "the peak of the vertical speed: no acceleration was logged", number=1)
    ended = 0
    for kind, when, name, own in states:
        said = "the computer's own record" if own else f"the computer entered its '{name}' state"
        if kind == "burnout":
            ended += 1
            add(f"burnout:{ended}c", "burnout", when, 0.7, said, number=ended, source="computer")
        elif kind == "ignition" and own:
            if not any(e.kind == "ignition" and abs(e.time - when) < 1.5 for e in events):
                add(f"ignition:own{round(when * 100)}", "ignition", when, 0.7, said, label=name,
                    source="computer")
        elif kind == "apogee" and top is None:
            add("apogee", "apogee", when, 0.6, "the computer entered its drogue state (it "
                "detects apogee a little after it happens)" if not own else said,
                source="computer")
        elif kind == "charge" and own:
            add(f"charge:own{round(when * 100)}", "charge", when, 0.7, said, label=name,
                source="computer")
        elif kind == "charge":
            add("charge:main", "charge", when, 0.6, said,
                label="Main parachute charge fires (computer state)", source="computer")

    # the top, the parachutes and the ground
    if top:
        add("apogee", "apogee", top[0], 0.95, "the top of the barometric height")
    down = _landing(sig, t_top, warnings) if top else None
    when = next((t for k, t, _, _ in states if k == "landing"), None)
    # a computer calls it landed once it has been still for a while: the height says when it was
    late = 0.0 if when is None or down is None else when - down
    if "landing" in from_computer and late <= LATE_LANDED:
        add("landing", "landing", when, 0.7, "the computer's own landed state", source="computer")
    elif down is not None:
        add("landing", "landing", down, 0.8, "the height stops changing after the descent"
            + (f"; the computer's own landed state came {late:.0f} s later"
               if late > LATE_LANDED else ""))
    fires = _pyro_events(log, lift, t_top, add)
    if top:
        # where the computer says when its charges fired, only an opening that follows one is
        # believed: a barometer's descent rate alone is noisy
        fire_times = [e.time for e in events if e.kind == "charge" and e.source == "computer"]
        opens = _deploys(sig, t_top, down, fire_times)
        if fire_times:
            opens = [o for o in opens if any(f - 3.0 <= o[0] <= f + 4.0 for f in fire_times)]
        for n, (when, sure, note) in enumerate(opens, 1):
            label = ("Parachute opens" if len(opens) == 1
                     else ("Drogue opens" if n == 1 else "Main opens" if n == 2 else None))
            add(f"deploy:{n}", "deploy", when, sure, note, label=label, number=n)

    events = _first_charges(_single(events))
    events.sort(key=lambda event: event.time)
    return Detection(events, warnings)


def _first_charges(events):
    """Of the ejection or parachute charges the computer says fired, a run of them close together
    is one charge fired through several outputs for redundancy (a second output on the same
    charge, a backup a moment later): only the first counts, and it says how many there were."""
    fires = sorted((e for e in events if e.kind == "charge" and e.source == "computer"),
                   key=lambda e: e.time)
    drop, group = set(), []
    for event in fires + [None]:
        if group and (event is None or event.time - group[-1].time > REDUNDANT):
            if len(group) > 1:
                first, rest = group[0], group[1:]
                first.note += (f"; {len(rest)} more output{'s' * (len(rest) > 1)} fired within "
                               f"{rest[-1].time - first.time:.1f} s (redundant: not counted)")
                drop.update(id(e) for e in rest)
            group = []
        if event is not None:
            group.append(event)
    return [e for e in events if id(e) not in drop]


def _single(events):
    """Where the computer and the data both gave an event that can happen once, the
    computer's stands and says what the data said."""
    out = []
    for event in events:
        twin = next((e for e in out if e.kind == event.kind and e.kind in
                     ("liftoff", "landing", "apogee", "burnout")
                     and abs(e.time - event.time) < (3.0 if event.kind == "burnout" else 1.5)
                     and e.key.split(":")[0] == event.key.split(":")[0]
                     and (e.source != event.source)), None)
        if twin is None:
            out.append(event)
        else:
            keep, other = (twin, event) if twin.source == "computer" else (event, twin)
            if abs(keep.time - other.time) > 0.3:
                keep.note += f"; the data say {other.time:.2f} s"
            out[out.index(twin)] = keep
    return out
