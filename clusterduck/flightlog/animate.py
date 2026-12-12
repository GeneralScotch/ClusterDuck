"""A logged flight as an animation.Animation, so that the 3D view draws it as it draws a
simulated one.

A log knows where the rocket was (height from the barometer, and the ground track if there is
GPS) but not what the rest of it was doing. Everything else is taken from the simulated flight it
is being compared with, which is the template: the motors that burn, the stages that separate,
the parachutes that open and the stages that have left follow the simulation, timed by the events
that were matched between the two flights (liftoff, burnout, apogee, parachutes, landing: the
simulation's time is stretched or squeezed between them to fit the log's). The rocket's own
position comes from the log, and its nose points along its path of flight, as a rocket coasting or
falling stably does; the gyros of a computer that has them are not used.

Times are seconds after liftoff, as in the simulation, so the two flights can be drawn together.
"""

from __future__ import annotations

import copy
from dataclasses import replace

import numpy as np

from ..animation import ENDED, FLYING, LANDED, NOSE_FIRST, nose_along
from . import attitude

STEP = 0.04            # s between frames
ANCHORS = ("burnout", "separation", "apogee", "deploy", "landing")
SMOOTH = 0.15          # s: the height is averaged over this much
SMOOTH_PATH = 0.3      # s: and the velocity worked out from the path over this
POINTING = 3.0         # m/s: slower than this, the nose is left as the simulation had it
AFTER_LANDING = 3.0    # s
SOUND = 340.3          # m/s at sea level in standard air


class Warp:
    """How a time in the log maps to the time in the simulation, through events matched in both."""

    def __init__(self, pairs):
        log, sim = [0.0], [0.0]
        for logged, simulated in sorted(pairs):
            if logged > log[-1] + 1e-6 and simulated > sim[-1] + 1e-6:
                log.append(float(logged))
                sim.append(float(simulated))
        self.log, self.sim = np.array(log), np.array(sim)

    @staticmethod
    def _map(x, source, target):
        x = np.asarray(x, float)
        out = np.interp(x, source, target)
        out = np.where(x > source[-1], target[-1] + (x - source[-1]), out)
        return np.where(x < source[0], target[0] + (x - source[0]), out)

    def to_sim(self, t):
        return self._map(t, self.log, self.sim)

    def to_log(self, t):
        return self._map(t, self.sim, self.log)


def anchors(pairing):
    """(logged time, simulated time) of the matched events worth stretching time by."""
    if pairing is None:
        return []
    return [(p.since, p.sim.time) for p in pairing.matched
            if p.sim.kind in ANCHORS and np.isfinite(p.since) and p.since > 0]


def _average(values, seconds):
    n = max(int(round(seconds / STEP)) | 1, 1)
    if n <= 1:
        return values
    kernel = np.ones(n) / n
    padded = np.pad(values, ((n // 2, n // 2),) + ((0, 0),) * (values.ndim - 1), mode="edge")
    if values.ndim == 1:
        return np.convolve(padded, kernel, mode="valid")
    return np.column_stack([np.convolve(padded[:, i], kernel, mode="valid")
                            for i in range(values.shape[1])])


def _rotations(quat):
    """The body to world matrices of quaternions (w, x, y, z), as scene.rotation has them."""
    w, x, y, z = (quat / np.linalg.norm(quat, axis=1, keepdims=True)).T
    return np.stack([
        np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)], axis=1),
        np.stack([2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)], axis=1),
        np.stack([2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)], axis=1)],
        axis=1)


def _end(series, template, warp):
    landed = series.times("landing")
    last = float(series.t[np.isfinite(series.altitude)][-1]) if series.has("altitude") else 0.0
    end = min(last, landed[-1] + AFTER_LANDING) if landed else last
    return max(end, 1.0)


def animation_of_log(series, template, pairing=None, log=None, nose="auto"):
    """(the animation of the logged flight, notes on what in it is not from the log).

    series: the log's review.Series (time since liftoff, height, east, north); template: the
    animation.Animation of the simulated flight; pairing: which logged events are which of the
    simulation's. log: the FlightLog, whose gyros turn the rocket if it has them (attitude.py);
    nose: which of its axes points at the nose ('auto', '+x' ... '-z'), or 'ignore' to leave the
    gyros alone. Raises ValueError if the log has no height."""
    if not series.has("altitude"):
        raise ValueError("the log has no height to draw the flight from")
    notes = []
    warp = Warp(anchors(pairing))
    end = _end(series, template, warp)
    grid = np.unique(np.r_[np.arange(0.0, end, STEP), end])
    tw = warp.to_sim(grid)
    tt = np.asarray(template.t, float)
    idx = np.clip(np.searchsorted(tt, tw, side="right") - 1, 0, tt.size - 1)

    def lerp(array):
        array = np.asarray(array, float)
        return np.column_stack([np.interp(tw, tt, array[:, i]) for i in range(array.shape[1])])

    state = np.asarray(template.state)[idx]
    cg = lerp(template.cg)

    # where the rocket was: height from the log, and the ground track from its GPS if it has one
    ok = np.isfinite(series.altitude) & np.isfinite(series.t)
    height = np.interp(grid, series.t[ok], series.altitude[ok])
    ground = float(np.asarray(template.pos, float)[0, 2])       # the centre of gravity at rest
    up = _average(np.maximum(height, -0.5), SMOOTH) + ground
    flat = lerp(np.asarray(template.pos, float)[:, :2])
    horizontal = flat
    if series.east is not None and series.north is not None:
        fix = np.isfinite(series.east) & np.isfinite(series.north) & np.isfinite(series.t)
        if fix.sum() >= 2:
            when, track = series.t[fix], np.column_stack([series.east[fix], series.north[fix]])
            horizontal = np.column_stack([np.interp(grid, when, track[:, i]) for i in (0, 1)])
            for outside, edge in ((grid < when[0], 0), (grid > when[-1], -1)):
                if outside.any():   # beyond the first or last fix, the simulation's drift
                    here = np.array([np.interp(when[edge], grid, flat[:, i]) for i in (0, 1)])
                    horizontal[outside] = track[edge] + (flat[outside] - here)
            if (when[0] > 1.0) or (when[-1] < end - 1.0):
                notes.append("Where the GPS had no fix, the track follows the simulation's.")
        else:
            notes.append("The log has too few GPS fixes: the ground track is the simulation's.")
    else:
        notes.append("The log has no GPS: the ground track is the simulation's.")
    still = np.isin(state, (LANDED, ENDED))
    up[still] = np.asarray(template.pos, float)[idx][still, 2]
    pos = np.column_stack([horizontal, up])
    vel = np.column_stack([np.gradient(_average(pos[:, i], SMOOTH_PATH), grid) for i in range(3)])
    vel[still] = 0.0
    air = SOUND * np.sqrt(np.clip(1 - 2.2558e-5 * np.maximum(up - ground, 0.0), 0.5, 1.0))
    mach = np.where(still, 0.0, np.linalg.norm(vel, axis=1) / air)

    # the nose points along the path, once it is moving fast enough to say
    quat = np.asarray(template.quat, float)[idx].copy()
    speed = np.linalg.norm(vel, axis=1)
    for i in np.flatnonzero(np.isin(state, (FLYING, NOSE_FIRST)) & (speed > POINTING)):
        quat[i] = nose_along(quat[i], vel[i])
    gyros = False
    if log is not None and nose != "ignore":
        burnout = series.times("burnout")
        got, more = attitude.from_gyros(
            log, float(log.t[0] - series.t[0]), grid, vel, np.asarray(template.quat, float)[idx[0]],
            (0.0, burnout[0]) if burnout else None, nose, base=quat)
        notes += more
        if got is not None:
            use = np.isin(state, (FLYING, NOSE_FIRST))
            quat[use] = got[use]
            gyros = True
    origin = pos + np.einsum("nij,nj->ni", _rotations(quat), cg * (1.0, -1.0, -1.0))

    events = []
    for event in template.events:
        moved = float(warp.to_log(event["t"]))
        if -1e-6 <= moved <= end + AFTER_LANDING:
            events.append({**event, "t": round(moved, 4)})
    events.sort(key=lambda e: e["t"])
    if not gyros:
        notes.append("The nose is drawn along the path of flight (no gyros were used).")
    notes.append("Motors, parachutes and stages that have left follow the simulation, timed by "
                 "the events matched between the flights.")
    drop = lambda array: np.asarray(array)[:, idx]          # noqa: E731
    made = replace(
        template, meta=copy.deepcopy(template.meta), choice=dict(template.choice),
        events=events, warnings=[], t=grid, pos=pos, origin=origin, quat=quat, cg=cg, vel=vel,
        mach=mach, state=state, mask=np.asarray(template.mask)[idx],
        thrust=lerp(np.asarray(template.thrust).reshape(tt.size, -1)),
        deployed=np.asarray(template.deployed)[idx], drop_pos=drop(template.drop_pos),
        drop_axis=drop(template.drop_axis), drop_state=drop(template.drop_state),
        drop_deployed=drop(template.drop_deployed), wind_t=None, wind_z=None, wind=None)
    return made, notes
