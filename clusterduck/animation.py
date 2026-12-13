"""Fly one run of a finished study again and keep what is needed to animate it.

The run is flown together with the rest of its batch, as the study flew it, so that the steps and
with them the flight come out the same. Batch.watch sees the state after every step; the frames
of the one run are kept from it, and its events are listed from what the simulation records.
animation.npz beside the report holds both.

World axes as in flight.py: x east, y north, z up, in m from the pad. The rocket is placed by
`origin`, the point on its axis at the tip of the nose, and `quat`, which turns body axes (x
towards the nose) into world axes: a part at station s from the nose and (y, z) off the axis is
at origin + R @ (-s, y, z). A stage that has left is placed by its centre of gravity
`drop_pos`, the direction `drop_axis` of its nose, and `drop_cg`, where that centre is in the
same stations. A body that is tumbling, under a canopy or on the ground has no attitude in the
simulation.
"""

from __future__ import annotations

import json
import math
import os
import zipfile
from dataclasses import asdict, dataclass, fields, replace

import numpy as np

from .flight import BELOW_EJECTION, NEVER, OWN_BURNOUT, PAD
from .flight import TUMBLING as BARE_TUMBLING  # the engine's way of falling, not a body's state
from .montecarlo import batch_of, draw_inputs, make_batch
from .replay import pick_run

FILE = "animation.npz"
FORMAT = 1
FRAME = 0.02  # s: frames this far apart while the steps are shorter, and one at every change
WAVE = 0.25  # s: motors lighting or burning out this close together make one event
# The wind of the run, which carries the smoke drawn in High quality: kept every WIND_STEP at these
# heights above the pad, from launch until WIND_AFTER after the last motor burns out.
WIND_STEP = 1.0  # s
WIND_AFTER = 120.0  # s
WIND_HEIGHTS = (0.0, 5.0, 10.0, 20.0, 35.0, 50.0, 75.0, 100.0, 150.0, 200.0, 300.0, 400.0,
                600.0, 800.0, 1000.0, 1500.0, 2000.0, 3000.0, 4000.0, 6000.0, 8000.0, 10000.0,
                15000.0, 20000.0, 30000.0, 50000.0)

# the state of a body in a frame
ABOARD = 0      # a stage that has not left yet
RAIL = 1        # held by the launch rail
FLYING = 2      # free flight, its attitude simulated
NOSE_FIRST = 3  # falling or coasting stably with its attitude not flown: along the airflow
TUMBLING = 4
CANOPY = 5      # under a parachute or streamer
LANDED = 6
ENDED = 7       # the simulation stopped with it on the rail or in the air


def _nose_along(quat, direction):
    """quat (w, x, y, z) turned the shortest way so that the nose points along direction."""
    length = np.linalg.norm(direction)
    if length < 1e-6:
        return quat
    w, x, y, z = quat
    nose = np.array([1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y)])
    toward = direction / length
    axis = np.cross(nose, toward)
    first = 1.0 + float(nose @ toward)
    if first < 1e-6:  # pointing the opposite way: any axis across the nose will do
        axis = np.cross(nose, (0.0, 0.0, 1.0) if abs(nose[2]) < 0.9 else (1.0, 0.0, 0.0))
        first = 0.0
    turn = np.r_[first, axis]
    turn /= np.linalg.norm(turn)
    return np.r_[turn[0] * quat[0] - turn[1:] @ quat[1:],
                 turn[0] * quat[1:] + quat[0] * turn[1:] + np.cross(turn[1:], quat[1:])]


nose_along = _nose_along  # for others: the nose turned the shortest way to point along a direction


class _Recorder:
    """Keeps frames of one run of a batch as it flies (Batch.watch)."""

    def __init__(self, row, until=0.0, progress=None):
        self.row, self.until, self.progress = row, until, progress
        self.said = 0.0
        self.mask = None
        self.parts = {}  # separation k -> what left at it: members, cg, quat and when
        self.axes = {}   # separation k -> the last direction of that part's nose
        self.last = None
        self.frames = []
        self.wind_t, self.wind = [], []  # the wind at WIND_HEIGHTS, (east, north) m/s
        self.burning = 0.0               # s: the last moment a motor of the run burned

    def __call__(self, batch, t, y, on_rail, done, info):
        row = self.row
        self._wind(batch, t, y)
        self._separations(batch, t, y, info)
        state = self._rocket_state(batch, on_rail, done, info)
        stages = [self._part_state(batch, k) for k in range(1, batch.stages)]
        now = (state, int(batch.mask[row]), tuple(batch.deployed[row]), tuple(stages),
               tuple(tuple(drop.deployed[row]) for drop in batch.drops))
        finished = bool(done[row]) and not any(batch.drops[k - 1].active[row] for k in self.parts)
        if (now != self.last or finished or not self.frames
                or t - self.frames[-1]["t"] >= FRAME - 1e-9):
            self.frames.append(self._frame(batch, t, y, state, stages, info))
        self.last = now
        if self.progress and self.until > 0 and t / self.until >= self.said + 0.05:
            self.said = t / self.until
            self.progress(min(self.said, 0.99))
        return finished

    def _wind(self, batch, t, y):
        """Keep the wind of this run at every height, now and then, while smoke may be about."""
        if self.frames and np.any(np.asarray(self.frames[-1]["thrust"]) > 0):
            self.burning = t
        if self.wind_t and (t - self.wind_t[-1] < WIND_STEP - 1e-9
                            or t > self.burning + WIND_AFTER):
            return
        rows = len(y)
        self.wind_t.append(float(t))
        self.wind.append([batch.weather.wind(t, np.full(rows, height))[self.row, :2]
                          for height in WIND_HEIGHTS])

    def _separations(self, batch, t, y, info):
        """Note what has just left: which stages, and where its centre of gravity is."""
        row = self.row
        mask = int(batch.mask[row])
        if self.mask is None or mask == self.mask:
            self.mask = mask
            return
        fraction = batch.motors_at(t)[1][row]
        quat = y[row, 6:10].copy()
        left = self.mask
        for k in range(1, batch.stages):
            if k in self.parts or not np.isfinite(info["sep_time"][row, k - 1]):
                continue
            members = batch.v.leaving(k) & left
            cg = np.array(batch.v.part_properties(k, left, fraction)[1:], dtype=float)
            self.parts[k] = {"members": members, "cg": cg, "quat": quat,
                             "time": float(info["sep_time"][row, k - 1])}
            self.axes[k] = batch._rotation(quat[None])[0][:, 0]
            left &= ~members
        self.mask = mask

    def _rocket_state(self, batch, on_rail, done, info):
        row = self.row
        if done[row]:
            return LANDED if np.isfinite(info["land_time"][row]) else ENDED
        if on_rail[row]:
            return RAIL
        if not batch.falling[row]:
            return FLYING
        if batch.open_now[row]:
            return CANOPY
        return TUMBLING if batch.fall_mode[row] == BARE_TUMBLING else NOSE_FIRST

    def _part_state(self, batch, k):
        if k not in self.parts:
            return ABOARD
        drop, row = batch.drops[k - 1], self.row
        if not drop.active[row]:
            return LANDED
        if drop.deployed[row].any():
            return CANOPY
        if drop.tumbling[row] or drop.top[row]:
            return TUMBLING
        return FLYING if drop.flying[row] else NOSE_FIRST

    def _frame(self, batch, t, y, state, stages, info):
        row = self.row
        thrust, fraction, _ = batch.motors_at(t)
        stack = batch.v.stack(batch.mask[row])
        cg = np.array(stack.mass_properties(fraction[row, stack.motor_index])[1:4], dtype=float)
        quat = y[row, 6:10].copy()
        vel = y[row, 3:6].copy()
        air = vel - batch.weather.wind(t, y[:, 2])[row]
        if state == NOSE_FIRST:  # a falling rocket's attitude is not flown
            quat = _nose_along(quat, air)
        turn = batch._rotation(quat[None])[0]
        mach = np.linalg.norm(air) / batch.weather.atmosphere(y[:, 2])[1][row]
        pos = y[row, 0:3].copy()
        if state == LANDED:
            pos = np.array([info["land_east"][row], info["land_north"][row],
                            float(info["land_height"][row])])
        still = state in (LANDED, ENDED)
        frame = {"t": t, "pos": pos, "quat": quat, "cg": cg,
                 "origin": pos + turn @ (cg * (1.0, -1.0, -1.0)),
                 "vel": np.zeros(3) if still else vel, "mach": 0.0 if still else mach,
                 "state": state, "mask": int(batch.mask[row]),
                 "thrust": (np.zeros(thrust.shape[1]) if still
                            else thrust[row] * batch.attached()[row]),
                 "deployed": batch.deployed[row] & batch.has(batch.dev_stage)[row],
                 "parts": stages, "drop_pos": [], "drop_axis": [], "drop_deployed": []}
        for k, part in enumerate(stages, start=1):
            drop = batch.drops[k - 1]
            where, axis = np.full(3, np.nan), np.full(3, np.nan)
            opened = np.zeros(len(batch.devices), bool)
            if part != ABOARD:
                if part == LANDED:
                    east, north = (info["drop_land_east"][row, k - 1],
                                   info["drop_land_north"][row, k - 1])
                    where = np.array([east, north,
                                      float(batch.ground_height(np.array([east]),
                                                                np.array([north]))[0])])
                else:
                    where = drop.pos[row].copy()
                if part == NOSE_FIRST:
                    through = drop.vel[row] - batch.weather.wind(t, drop.pos[:, 2])[row]
                    speed = np.linalg.norm(through)
                    if speed > 1e-6:
                        self.axes[k] = through / speed
                elif part == FLYING:
                    self.axes[k] = drop.axis[row].copy()
                axis = self.axes[k]
                opened = drop.deployed[row].copy()
            frame["drop_pos"].append(where)
            frame["drop_axis"].append(axis)
            frame["drop_deployed"].append(opened)
        return frame


def _waves(motors, times):
    """The motors grouped by when their time comes."""
    groups = []
    for j in sorted(motors, key=lambda j: times[j]):
        if groups and times[j] - times[groups[-1][-1]] <= WAVE:
            groups[-1].append(j)
        else:
            groups.append([j])
    return groups


def _motors(group, verb):
    if len(group) == 1:
        return f"motor {group[0] + 1} {verb}s"
    return f"{len(group)} motors {verb}"


def _due(vehicle, batch, row, j):
    """About when a motor that did not light would have."""
    stage, kind = int(vehicle.motor_stage[j]), batch.kind[j]
    delay = vehicle.rocket.slots[j].ignition_delay
    if kind == PAD:
        return delay
    lit, ends = batch.lit[row], batch.ends[row]
    below = [c for c in range(stage + 1, vehicle.n_stages) if vehicle.stage_parent[c] == stage]
    if kind == OWN_BURNOUT:
        own = (vehicle.motor_stage == stage) & lit & (batch.kind == PAD)
        triggers = [ends[own].max()] if own.any() else []
    elif kind == BELOW_EJECTION:
        triggers = [batch.charge_stage[row, c] for c in below]
    else:
        triggers = [ends[(vehicle.motor_stage == c) & lit].max() for c in below
                    if ((vehicle.motor_stage == c) & lit).any()]
    trigger = min((t for t in triggers if np.isfinite(t)), default=None)
    if trigger is not None:
        return trigger + delay
    # what it waits for was held off or never lit, and so gave no signal: listed with that
    waited = [k for k in range(vehicle.n_motors) if int(vehicle.motor_stage[k]) in below]
    times = [batch.ignition[row, k] if lit[k] else _due(vehicle, batch, row, k) for k in waited]
    return max((float(t) for t in times if np.isfinite(t)), default=0.0)


def _events(vehicle, batch, row, info, parts, frames):
    """What happens in the flight, in order: dicts of t (s), kind, text and body, the part it
    happens to (0 the rocket, k the part that left at separation k)."""
    many = vehicle.n_stages > 1
    names = [stage.label for stage in vehicle.rocket.stages] if many else ["Rocket"]
    events = []

    def add(t, kind, text, body=0, **more):
        events.append({"t": float(t), "kind": kind, "text": text, "body": int(body), **more})

    def of(stage, text):
        """text about something of a stage, naming it when there is more than one."""
        return f"{names[stage]}: {text}" if many else text[0].upper() + text[1:]

    def body_of(stage, t):
        for k, part in parts.items():
            if part["members"] >> stage & 1 and part["time"] <= t + 1e-9:
                return k
        return 0

    def end(body):
        """When a body stops moving."""
        if body:
            landed = info["drop_land_time"][row, body - 1]
        else:
            landed = info["land_time"][row]
        if np.isfinite(landed):
            return landed
        stopped = [f["t"] for f in frames if body == 0 and f["state"] == ENDED]
        return stopped[0] if stopped else frames[-1]["t"]

    live = batch.lit[row] & ~batch.inhibited[row]
    ignition, ends = batch.ignition[row], batch.ends[row]
    for stage in range(vehicle.n_stages):
        mine = [j for j in range(vehicle.n_motors) if vehicle.motor_stage[j] == stage and live[j]]
        lighting = [j for j in mine
                    if ignition[j] <= end(0) and body_of(stage, ignition[j]) == 0]
        for group in _waves(lighting, ignition):
            add(ignition[group[0]], "ignition", of(stage, _motors(group, "ignite")),
                stage=stage, motors=[j + 1 for j in group])
        burning = [j for j in mine
                   if ends[j] <= end(0) + 1e-9 and body_of(stage, ends[j] - 0.001) == 0]
        for group in _waves(burning, ends):
            text = "burnout" if len(group) == len(mine) else _motors(group, "burn") + " out"
            add(ends[group[-1]], "burnout", of(stage, text), stage=stage,
                motors=[j + 1 for j in group])
    for j in np.flatnonzero((batch.kind != NEVER) & ~batch.lit[row]):
        stage = int(vehicle.motor_stage[j])
        add(_due(vehicle, batch, row, j), "failed", of(stage, f"motor {j + 1} does not light"),
            stage=stage, motors=[int(j) + 1])
    for j in np.flatnonzero(batch.inhibited[row] & batch.lit[row]):
        stage = int(vehicle.motor_stage[j])
        tilt = info["ignite_tilt"][row, j] if "ignite_tilt" in info else np.nan
        why = (f"the rocket is tilted {tilt:.0f} deg" if np.isfinite(tilt)
               else "the motors it waits for were held off")
        add(ignition[j], "held", of(stage, f"motor {j + 1} is not lit: {why}"), stage=stage,
            motors=[int(j) + 1])

    if np.isfinite(info["exit_time"][row]):
        add(info["exit_time"][row], "rail",
            f"Leaves the rail at {info['exit_speed'][row]:.1f} m/s")
    for k, part in parts.items():
        add(part["time"], "separation", f"{names[k]} separates", k, stage=k)
    for stage in range(vehicle.n_stages):
        fires = batch.charge_stage[row, stage]
        if np.isfinite(fires) and fires <= end(body_of(stage, fires)):
            add(fires, "charge", of(stage, "ejection charge fires"), body_of(stage, fires),
                stage=stage)
    if np.isfinite(info["apogee_time"][row]):
        over = ", arced over under thrust" if info["status"][row] == 2 else ""
        add(info["apogee_time"][row], "apogee", f"Apogee, {info['apogee'][row]:.0f} m{over}")
    ending = int(info["landing"][row])
    for j, device in enumerate(batch.devices):
        opens = info["deploy_time"][row, j]
        if not np.isfinite(opens):
            continue
        body = body_of(device.stage, opens)
        if ending == 3 and body == 0 and opens >= end(0) - 1e-9:
            continue  # the flight stops here instead
        text = f"{device.name} opens at {info['deploy_altitude'][row, j]:.0f} m"
        if not (many and names[device.stage].lower() in device.name.lower()):
            text = of(device.stage, text)  # a name such as "Core drogue" says whose it is
        add(opens, "deploy", text, body, stage=device.stage, device=j)
    for k in parts:
        starts = info["drop_tumble_time"][row, k - 1]
        if not np.isfinite(starts):  # a stable stage tumbles once past its apogee
            starts = next((f["t"] for f in frames if f["parts"][k - 1] == TUMBLING), np.nan)
            if any(f["parts"][k - 1] == CANOPY and starts <= f["t"] <= starts + WAVE
                   for f in frames):
                starts = np.nan  # a parachute opens there instead
        if np.isfinite(starts) and starts <= end(k):
            add(starts, "tumble", f"{names[k]} starts to tumble", k, stage=k)

    if "split_time" in info and np.isfinite(info["split_time"][row]):
        add(info["split_time"][row], "split", "The shock cord breaks: the nose cone comes away")
    tumbles = info["tumble_time"][row]
    if not np.isfinite(tumbles):  # or it starts when the fall with nothing open does
        tumbles = next((f["t"] for f in frames if f["state"] == TUMBLING), np.nan)
    if np.isfinite(tumbles) and tumbles <= end(0):
        add(tumbles, "tumble", f"{names[0]} starts to tumble", stage=0)

    def landing(t, name, rate, east, north, body):
        add(t, "landing", f"{name} at {rate:.1f} m/s, {math.hypot(east, north):.0f} m from the pad",
            body)

    if np.isfinite(info["land_time"][row]):
        landing(info["land_time"][row], f"{names[0]} lands" if many else "Lands",
                info["land_rate"][row], info["land_east"][row], info["land_north"][row], 0)
    for k in parts:
        if np.isfinite(info["drop_land_time"][row, k - 1]):
            landing(info["drop_land_time"][row, k - 1], f"{names[k]} lands",
                    info["drop_land_rate"][row, k - 1], info["drop_land_east"][row, k - 1],
                    info["drop_land_north"][row, k - 1], k)
    stops = {0: "The simulation reaches its time limit",
             3: "A recovery device deploys under thrust: the simulation stops here",
             4: "The rocket never leaves the rail"}
    if ending in stops:
        add(end(0), "end", stops[ending])
    events.sort(key=lambda event: event["t"])
    return events


def _meta(s, vehicle, run):
    """The facts about the rocket and the launch the animation needs; s is the settings."""
    rocket = vehicle.rocket
    stages = [{"name": st.label, "parent": st.parent, "booster": st.booster, "copies": st.copies}
              for st in rocket.stages]
    return {
        "design": rocket.name, "run": run, "descent_added": not s.descent,
        "stages": stages or [{"name": "Rocket", "parent": None, "booster": False, "copies": 1}],
        "motors": [{"stage": int(vehicle.motor_stage[j]), "name": curve.designation,
                    "y": float(vehicle.y[j]), "z": float(vehicle.z[j]),
                    "x_nozzle": float(vehicle.x_nozzle[j]),
                    "radius": float(vehicle.motor_radius[j]),
                    "length": float(vehicle.motor_length[j])}
                   for j, curve in enumerate(vehicle.curves)],
        "devices": [{"name": d.name, "kind": d.kind, "area": float(d.area), "cd": float(d.cd),
                     "stage": int(d.stage)} for d in rocket.recovery],
        "rail": {"length": float(s.rail_length), "angle": float(s.rail_angle),
                 "azimuth": float(s.rail_azimuth), "roll": float(s.roll),
                 "travel": float(s.rail_travel if s.rail_travel is not None
                                 else vehicle.guided_travel(s.rail_length))},
        "site": None if s.site is None else [float(v) for v in s.site],
        "altitude": float(s.altitude),
        "length": float(vehicle.length), "diameter": float(vehicle.diameter),
    }


def _differences(saved, run, row, info):
    """How this flight differs from the one the study flew, if it does."""
    out = []

    def check(what, now, then, within, unit):
        now, then = float(now), float(then)
        if np.isfinite(now) != np.isfinite(then) or abs(now - then) > within:
            said = [f"{v:.2f} {unit}" if np.isfinite(v) else "none" for v in (now, then)]
            out.append(f"{what}: {said[0]} here, {said[1]} in the report")

    check("apogee", info["apogee"][row], saved["apogee"][run],
          max(0.5, 0.001 * saved["apogee"][run]), "m")
    check("time to apogee", info["end_time"][row], saved["end_time"][run], 0.05, "s")
    if "land_east" in saved:
        check("landing point east", info["land_east"][row], saved["land_east"][run], 1.0, "m")
        check("landing point north", info["land_north"][row], saved["land_north"][run], 1.0, "m")
        check("landing time", info["land_time"][row], saved["land_time"][run], 0.5, "s")
    else:
        check("apogee east of the pad", info["end_east"][row], saved["end_east"][run], 1.0, "m")
        check("apogee north of the pad", info["end_north"][row], saved["end_north"][run], 1.0, "m")
    if "sep_time" in saved:
        for k in range(saved["sep_time"].shape[1]):
            check(f"separation {k + 1}", info["sep_time"][row, k], saved["sep_time"][run, k],
                  0.05, "s")
    return out


_TEXT = ("meta", "choice", "events", "warnings")  # saved as JSON
_OPTIONAL = ("wind_t", "wind_z", "wind")  # missing from older files


@dataclass
class Animation:
    """One flight in frames, with its events. Arrays over the frames; see the module docstring."""

    meta: dict
    choice: dict             # replay.Choice: which run this is and how it compares
    events: list
    warnings: list
    t: np.ndarray            # (frames,) s
    pos: np.ndarray          # (frames, 3) the rocket's centre of gravity
    origin: np.ndarray       # (frames, 3) the tip of its nose, on the axis
    quat: np.ndarray         # (frames, 4) body to world
    cg: np.ndarray           # (frames, 3) the centre of gravity: station, y, z
    vel: np.ndarray          # (frames, 3) m/s over the ground
    mach: np.ndarray
    state: np.ndarray        # (frames,) ABOARD ... ENDED
    mask: np.ndarray         # (frames,) bit s set while stage s is on the rocket
    thrust: np.ndarray       # (frames, motors) N
    deployed: np.ndarray     # (frames, devices) open on the rocket
    drop_pos: np.ndarray     # (stages - 1, frames, 3), NaN until it leaves
    drop_axis: np.ndarray    # (stages - 1, frames, 3)
    drop_state: np.ndarray   # (stages - 1, frames)
    drop_deployed: np.ndarray  # (stages - 1, frames, devices)
    drop_members: np.ndarray  # (stages - 1,) the stages that left together, as bits; 0 if none
    drop_cg: np.ndarray      # (stages - 1, 3) its centre of gravity in the stations
    drop_quat: np.ndarray    # (stages - 1, 4) the attitude it left with
    # The wind of the run, for the smoke; animations made before it was kept have none.
    wind_t: np.ndarray | None = None  # (times,) s
    wind_z: np.ndarray | None = None  # (heights,) m above the pad
    wind: np.ndarray | None = None    # (times, heights, 2) m/s east and north

    def save(self, path, token):
        """Write the file; token ties it to the report it belongs to."""
        stored = {"format": FORMAT, "token": token}
        for entry in fields(self):
            value = getattr(self, entry.name)
            if value is None and entry.name in _OPTIONAL:
                continue
            stored[entry.name] = (json.dumps(value) if entry.name in _TEXT else value)
        part = path + ".part"  # so that a cancelled run leaves no half-written animation
        with open(part, "wb") as handle:
            np.savez_compressed(handle, **stored)
        os.replace(part, path)

    @classmethod
    def load(cls, path, token):
        """Read an animation of the report holding token. Raises ValueError if it cannot."""
        try:
            with np.load(path, allow_pickle=False) as stored:
                if int(stored["format"]) != FORMAT:
                    raise ValueError("it was saved by another version of ClusterDuck")
                if str(stored["token"]) != token:
                    raise ValueError("it belongs to another report")
                return cls(**{f.name: json.loads(str(stored[f.name])) if f.name in _TEXT
                              else stored[f.name] for f in fields(cls)
                              if f.name in stored.files or f.name not in _OPTIONAL})
        except (OSError, ValueError, KeyError, TypeError, EOFError, zipfile.BadZipFile) as exc:
            raise ValueError(f"the animation could not be read: {exc}") from exc


def _assemble(recorder, stages, devices):
    """The frames as arrays over time."""
    frames = recorder.frames
    count, others = len(frames), stages - 1

    def over_time(key, dtype):
        return np.array([frame[key] for frame in frames], dtype=dtype)

    arrays = {key: over_time(key, np.float32)
              for key in ("pos", "origin", "quat", "cg", "vel", "mach", "thrust")}
    arrays.update(t=over_time("t", float), state=over_time("state", np.int8),
                  mask=over_time("mask", np.int64), deployed=over_time("deployed", bool))
    for key, name, shape, dtype in (("drop_pos", "drop_pos", (3,), np.float32),
                                    ("drop_axis", "drop_axis", (3,), np.float32),
                                    ("parts", "drop_state", (), np.int8),
                                    ("drop_deployed", "drop_deployed", (devices,), bool)):
        values = np.array([frame[key] for frame in frames], dtype=dtype)
        values = values.reshape((count, others) + shape)
        arrays[name] = np.moveaxis(values, 0, 1)
    members = np.zeros(others, np.int64)
    cg = np.full((others, 3), np.nan, np.float32)
    quat = np.full((others, 4), np.nan, np.float32)
    for k, part in recorder.parts.items():
        members[k - 1], cg[k - 1], quat[k - 1] = part["members"], part["cg"], part["quat"]
    arrays.update(drop_members=members, drop_cg=cg, drop_quat=quat)
    if recorder.wind_t:
        arrays.update(wind_t=np.array(recorder.wind_t, float),
                      wind_z=np.array(WIND_HEIGHTS, np.float32),
                      wind=np.array(recorder.wind, np.float32))
    return arrays


def record(replay, choice, progress=None, ground=None):
    """Fly the chosen run again; its frames and events. progress(part) is told how far it is.
    ground is a terrain with height(east, north) to come down on, or None for flat ground at the
    pad's height (the study's own)."""
    vehicle = replay.vehicle()
    # the way down is what the animation is for, so it is flown even if the study stopped at apogee
    settings = replace(replay.settings, descent=True, ground=ground)
    inputs = draw_inputs(vehicle, settings)
    saved = replay.runs
    until = np.hstack([saved[key][choice.run] for key in
                       ("end_time", "land_time", "drop_land_time") if key in saved])
    info, row, made = _fly(vehicle, settings, inputs, choice.run,
                           float(np.max(until[np.isfinite(until)], initial=0.0)), progress)
    warnings = [] if ground is not None else _differences(saved, choice.run, row, info)
    if warnings:
        tumbled = "tumbled" in saved and bool(np.atleast_1d(saved["tumbled"])[choice.run])
        why = ("a tumbling flight does not replay exactly" if tumbled
               else "the report was probably made by another version of ClusterDuck: run the "
                    "study again")
        warnings.insert(0, f"this flight differs from run {choice.run} of the report; {why}")
    return Animation(_meta(replay.settings, vehicle, choice.run), asdict(choice), events=made[0],
                     warnings=warnings, **made[1])


def of_run(vehicle, settings, inputs, run, until=0.0, progress=None):
    """One run of a set of inputs, flown with its batch, as an animation: for a run of a recovery
    search, which has no report. until is about when it ends, s, to measure progress by."""
    _, _, made = _fly(vehicle, settings, inputs, run, until, progress)
    return Animation(_meta(settings, vehicle, run), {"run": int(run)}, events=made[0],
                     warnings=[], **made[1])


def _fly(vehicle, settings, inputs, run, until, progress):
    """Fly a run with its batch, watching it: (info, its row, (events, the frames as arrays))."""
    ids = batch_of(settings, run)
    batch = make_batch(vehicle, settings, inputs, ids)
    row = int(run - ids[0])
    recorder = _Recorder(row, until, progress)
    batch.watch = recorder
    info = batch.run()[2]
    events = _events(vehicle, batch, row, info, recorder.parts, recorder.frames)
    return info, row, (events, _assemble(recorder, vehicle.n_stages, len(batch.devices)))


def create(target, progress=None, say=None):
    """Make animation.npz for a finished study, and terrain.npz with the map of its launch site.
    target is its report.html, or the folder holding it. Returns the animation's path. Raises
    ValueError if the study cannot be animated."""
    from . import files

    path = os.path.join(target, "report.html") if os.path.isdir(target) else target
    if not os.path.isfile(path):
        raise ValueError(f"there is no report at {target}")
    report = files.parse_report(path)
    replay = report.replay()
    choice = pick_run(replay)
    if say:
        say(f"Run {choice.run} of {choice.runs} is nearest the median apogee, time to apogee and "
            "landing point")
    animation = record(replay, choice, progress)
    if say:
        for warning in animation.warnings:
            say(f"Note: {warning}")
    land = _map(report, animation, say)
    if land is not None:  # fly it again down onto the real ground, which may not be the pad's height
        if say:
            say("Flying it again down onto the ground of the map")
        again = record(replay, choice, progress, ground=land)
        again.warnings = animation.warnings
        animation = again
    out = os.path.join(report.folder, FILE)
    animation.save(out, report.data_token)
    return out


def _map(report, flight, say):
    """Fetch the landscape round the launch site, if there is one, and keep it beside the report.
    Without it the animation has flat ground. Returns it, or None."""
    from . import terrain

    site = terrain.real_site(flight.meta["site"])
    if site is None:
        return None
    try:
        land = terrain.fetch(site, terrain.needed_half(flight), say=say)
        land.save(os.path.join(report.folder, terrain.FILE), report.data_token)
        return land
    except (ValueError, OSError) as exc:
        if say:
            say(f"No map: {exc}")
        return None
