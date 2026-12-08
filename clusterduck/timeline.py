"""The planned flight as a line of events, and what waits for what.

OhDuck describes a failure by marking events on this line (ohduck.Mark): one that did not happen,
one that happened at another time or height, a device that opened damaged, or one that is not
known. The flight engine works out what follows from a mark; status() says the same here, so the
line can grey out what can no longer happen. Event keys are the ones the marks are filed under.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .flight import BELOW_BURNOUT, BELOW_EJECTION, NEVER, OWN_BURNOUT, PAD, ignition_plan
from .montecarlo import rated_ejection_delays
from .ohduck import (DAMAGED, FAILED, MOVED, PLANNED, SAMPLE_TIMES, UNKNOWN, body_names,
                     stage_label)

# the statuses that follow from what an event waits for
DEAD = "dead"    # cannot happen: everything it waits for failed
MAYBE = "maybe"  # may not happen: it waits for something not known


@dataclass
class Event:
    key: str
    kind: str   # liftoff, rail, ignition, burnout, separation, charge, apogee, deploy, cord, landing
    label: str
    lane: int   # the body it happens to, as ohduck.body_names numbers them
    time: float = np.nan      # s after launch, in the flight with nothing scattered
    low: float = np.nan       # 10th and 90th percentiles of the runs
    high: float = np.nan
    altitude: float = np.nan  # m above the pad
    alt_low: float = np.nan
    alt_high: float = np.nan
    needs: tuple = ()         # it cannot happen when none of these can
    states: tuple = ()        # what it can be marked as, besides as planned
    number: int = -1          # the motor, stage or device, from 0


@dataclass
class Timeline:
    events: list
    lanes: list          # (body number, name), the rocket first and the nose last
    times: np.ndarray    # the planned flight's track: s after launch
    heights: np.ndarray  # and m above the pad
    apogee: float
    apogee_time: float

    def __post_init__(self):
        self._by_key = {event.key: event for event in self.events}

    def __getitem__(self, key):
        return self._by_key[key]

    def __contains__(self, key):
        return key in self._by_key

    @property
    def end(self):
        """When the last body of the planned flight is down, s."""
        times = [e.high if np.isfinite(e.high) else e.time for e in self.events]
        return max((t for t in times if np.isfinite(t)), default=1.0)

    def height_at(self, time):
        """How high the planned flight is at a time, m."""
        return float(np.interp(time, self.times, self.heights))

    def time_down_to(self, height):
        """When the planned flight comes down through a height, s (apogee if it never got there)."""
        after = self.times >= self.apogee_time
        times, heights = self.times[after], self.heights[after]
        below = np.flatnonzero(heights <= height)
        if not len(times) or height >= self.apogee:
            return self.apogee_time
        if not len(below):
            return float(times[-1])
        i = int(below[0])
        if i == 0:
            return float(times[0])
        part = (heights[i - 1] - height) / max(heights[i - 1] - heights[i], 1e-9)
        return float(times[i - 1] + part * (times[i] - times[i - 1]))

    def status(self, marks):
        """For each event: planned, failed, moved, damaged, unknown, or from what it waits for,
        dead or maybe. A moved mark says it happened, whatever it was waiting for."""
        out = {}
        for _ in range(len(self.events) + 1):
            changed = False
            for event in self.events:
                mark = marks.get(event.key)
                state = PLANNED if mark is None else mark.state
                waited = [out.get(key, PLANNED) for key in event.needs if key in self._by_key]
                if state not in (FAILED, MOVED) and waited:
                    if all(w in (FAILED, DEAD) for w in waited):
                        state = DEAD
                    elif state == PLANNED and all(w in (FAILED, DEAD, UNKNOWN, MAYBE)
                                                  for w in waited):
                        state = MAYBE
                if out.get(event.key) != state:
                    out[event.key], changed = state, True
            if not changed:
                break
        return out


def _spread(values):
    """(the unscattered run's value, 10th and 90th percentiles of the others)."""
    nominal = float(values[0])
    rest = values[1:][np.isfinite(values[1:])]
    if not len(rest):
        return nominal, nominal, nominal
    low, middle, high = np.percentile(rest, [10, 50, 90])
    return (nominal if np.isfinite(nominal) else float(middle)), float(low), float(high)


def _heights(record, times):
    """How high each run was at its own time for an event."""
    out = np.full(len(times), np.nan)
    track = record["track"][:, :, 2]
    for i in np.flatnonzero(np.isfinite(times)):
        ok = np.isfinite(track[i])
        if ok.any():
            out[i] = np.interp(times[i], SAMPLE_TIMES[ok], track[i][ok])
    return out


def build(vehicle, record):
    """The line of events of the flight as planned: record is that case's (ohduck.study)."""
    rocket, stages = vehicle.rocket, vehicle.n_stages
    kind = ignition_plan(vehicle)[0]
    rated = rated_ejection_delays(vehicle)
    names = body_names(vehicle)
    sep = record["sep_time"]
    many = stages > 1

    def left(stage, time):
        """The body that carries a stage at a time: what left with it, or the rocket."""
        gone = [(float(sep[0, k - 1]), k) for k in range(1, stages)
                if vehicle.leaving(k) >> stage & 1 and sep[0, k - 1] <= time + 1e-6]
        return min(gone)[1] if gone else 0

    def of(stage, text):
        return f"{stage_label(vehicle, stage)}: {text}" if many else text[0].upper() + text[1:]

    events = []

    def add(key, what, label, stage=0, times=None, altitudes=None, lane=None, **more):
        event = Event(key, what, label, 0, **more)
        if times is not None:
            event.time, event.low, event.high = _spread(np.asarray(times, float))
            if altitudes is None:
                altitudes = _heights(record, np.asarray(times, float))
            event.altitude, event.alt_low, event.alt_high = _spread(np.asarray(altitudes, float))
        event.lane = left(stage, event.time) if lane is None else lane
        events.append(event)

    zero = np.zeros(record.runs)
    live = [j for j in range(vehicle.n_motors) if kind[j] != NEVER]
    pad = tuple(f"ignition:{j + 1}" for j in live if kind[j] == PAD)
    add("liftoff", "liftoff", "Liftoff", times=zero, altitudes=zero, lane=0)
    add("rail", "rail", "Leaves the rail", times=record["exit_time"], lane=0, needs=pad)

    ignition, burnout, charge = record["ignition"], record["burnout"], record["charge"]
    children = [[c for c in range(1, stages) if vehicle.stage_parent[c] == s] for s in range(stages)]
    for j in live:
        stage = int(vehicle.motor_stage[j])
        if kind[j] == OWN_BURNOUT:
            needs = tuple(f"burnout:{i + 1}" for i in live
                          if kind[i] == PAD and vehicle.motor_stage[i] == stage)
        elif kind[j] == BELOW_EJECTION:
            needs = tuple(f"charge:{c}" for c in children[stage])
        elif kind[j] == BELOW_BURNOUT:
            needs = tuple(f"burnout:{i + 1}" for i in live
                          if int(vehicle.motor_stage[i]) in children[stage])
        else:
            needs = ()
        name = vehicle.curves[j].designation
        label = of(stage, f"motor {j + 1} ({name}) lights" if vehicle.n_motors > 1
                   else f"{name} lights")
        add(f"ignition:{j + 1}", "ignition", label, stage, ignition[:, j], needs=needs,
            states=(FAILED, UNKNOWN), number=j)
        add(f"burnout:{j + 1}", "burnout",
            of(stage, f"motor {j + 1} burns out" if vehicle.n_motors > 1 else "burnout"), stage,
            burnout[:, j], needs=(f"ignition:{j + 1}",), number=j)

    for s in range(stages):
        mine = [j for j in live if vehicle.motor_stage[j] == s and np.isfinite(rated[j])]
        if mine:
            add(f"charge:{s}", "charge", of(s, "ejection charge fires"), s, charge[:, s],
                needs=tuple(f"ignition:{j + 1}" for j in mine), states=(FAILED, MOVED, UNKNOWN),
                number=s)

    for k in range(1, stages):
        event = rocket.stages[k].separation
        if event == "never":
            continue
        own = [j for j in live if vehicle.motor_stage[j] == k]
        if event == "ignition":
            needs = tuple(f"ignition:{j + 1}" for j in own)
        elif event == "burnout":
            needs = tuple(f"burnout:{j + 1}" for j in own)
        elif event == "ejection":
            needs = (f"charge:{k}",)
        elif event == "upperignition":
            needs = tuple(f"ignition:{j + 1}" for j in live
                          if vehicle.motor_stage[j] == vehicle.stage_parent[k])
        else:
            needs = ()
        add(f"separation:{k}", "separation", f"{stage_label(vehicle, k)} separates", k,
            sep[:, k - 1], lane=k, needs=needs, states=(FAILED, MOVED, UNKNOWN), number=k)

    add("apogee", "apogee", "Apogee", times=record["apogee_time"], altitudes=record["apogee"],
        lane=0)

    opened, heights = record["deploy_time"], record["deploy_altitude"]
    main_opens = []
    for d, device in enumerate(rocket.recovery):
        if device.deploy_event == "never":
            continue
        if device.deploy_event == "ejection":
            needs = (f"charge:{device.stage}",)
        elif device.deploy_event == "lowerstageseparation":
            needs = tuple(f"separation:{c}" for c in children[device.stage])
        else:
            needs = ()
        add(f"deploy:{d}", "deploy", f"{device.name} opens", device.stage, opened[:, d],
            heights[:, d], needs=needs, states=(FAILED, MOVED, DAMAGED, UNKNOWN), number=d)
        if device.stage == 0 and np.isfinite(opened[0, d]):
            main_opens.append(float(opened[0, d]))

    if rocket.recovery:  # the cord is at risk when the first device pulls on it
        top = float(record["apogee_time"][0])
        time = min(main_opens, default=top)
        events.append(Event("cord", "cord", "Shock cord", 0, time, time, time,
                            states=(FAILED, MOVED, UNKNOWN)))

    land = record["land"]
    add("landing", "landing", f"{names[0]} lands", times=land[:, 0, 2], altitudes=land[:, 0, 4],
        lane=0)
    for k in range(1, stages):
        if np.isfinite(land[0, k, 2]):
            add(f"landing:{k}", "landing", f"{names[k]} lands", k, land[:, k, 2],
                land[:, k, 4], lane=k, needs=(f"separation:{k}",), number=k)
    if rocket.recovery and np.isfinite(land[:, stages, 2]).any():  # the cord let the nose go
        add(f"landing:{stages}", "landing", f"{names[stages]} lands", times=land[:, stages, 2],
            altitudes=land[:, stages, 4], lane=stages, number=stages)

    track = record["track"][0, :, 2]
    ok = np.isfinite(track)
    times, up = SAMPLE_TIMES[ok].astype(float), track[ok].astype(float)
    apogee, top = float(record["apogee"][0]), float(record["apogee_time"][0])
    if np.isfinite(top):  # the track is kept at whole seconds: put the very top in
        at = int(np.searchsorted(times, top))
        times, up = np.insert(times, at, top), np.insert(up, at, apogee)
    lanes = [(0, names[0])]
    lanes += [(k, names[k]) for k in range(1, stages) if rocket.stages[k].separation != "never"]
    if rocket.recovery:
        lanes.append((stages, names[stages]))
    return Timeline(events, lanes, times, up, apogee, top)
