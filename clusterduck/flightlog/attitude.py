"""The rocket's attitude through a flight from the gyros of a flight computer.

A log gives rates about the computer's own axes, and says nothing of how the board was mounted
or how the rocket stood. So the pieces are worked out, each from an assumption that is checked
against something else in the log where there is something to check against, and said in the
notes the 3D view shows:

  Which way is the nose?  The three-axis accelerometer's mean reading while the motors burn
      points along the nose, whatever way the board is mounted. (Or the person says which axis.)
  Where does it start?  Standing on the rail as the simulation has it (its tilt and compass
      direction), so the attitude is the simulation's at liftoff.
  Which way round is it?  A log has no roll origin, yet which way the nose leans for a rate
      about the board's y axis depends on how the rocket stood. That roll is searched for: the
      one that keeps the nose nearest the path of flight. If the rocket flew so straight that
      this is not told by the path, it is left as in the simulation.
  Gyro bias?  The reading at rest on the pad before liftoff.
  Which way round?  The sense of the gyros (a left-handed board turns the other way) is tried
      both ways: the one whose nose stays nearest the climb of the flight is kept, and if
      neither stays near it the gyros are not used. The accelerometer is taken to read a
      positive value towards the nose, as nearly all do. (If one does not, the nose it finds is
      the tail; the path cannot tell, and the nose drawn is as near the path either way, but
      the spin turns the wrong way: the axis can be given instead.)
  When is it not enough?  How the rocket leaned can only be told from its path if it leaned:
      a nearly straight flight cannot say which way round the gyros turn or how the rocket was
      rolled when it stood on the pad. Then the nose is left along the path, and only the spin
      about the nose, which depends on none of that, comes from the gyros.
  Drift?  Integrating gyros drifts, so while the rocket is climbing fast the nose is nudged
      towards its path of flight, slowly (a few seconds), which leaves the quick movements of the
      gyros alone.
  Does it agree?  If the log holds the computer's own tilt, the tilt of the result is compared
      with it.

Times are seconds after liftoff. Rates are rad/s about the sensor's axes.
"""

from __future__ import annotations

import math

import numpy as np

AXES = {"+x": (1.0, 0.0, 0.0), "-x": (-1.0, 0.0, 0.0), "+y": (0.0, 1.0, 0.0),
        "-y": (0.0, -1.0, 0.0), "+z": (0.0, 0.0, 1.0), "-z": (0.0, 0.0, -1.0)}
TAU = 10.0            # s: the nose is drawn to the path of flight over about this long
PULL_SPEED = 30.0     # m/s: and only when the rocket is climbing at least this fast
SCORE_SPEED = (30.0, 10.0)   # m/s: the speeds to check the nose against the path at, or lower
MAX_GAP = 0.5         # s: a gap in the samples this long is not integrated across
SHARP = 35.0          # deg: the nose stays this near the path, on average, or the gyros are not used
LEAN = 6.0            # deg: the path leans this much from the vertical, on average, or it cannot say
MARGIN = 2.0          # deg: and the best way round must beat each other one by this much
FASTEST = 33.0        # rad/s: gyros of this kind stop reading here (about 2000 deg/s)
ROLLS = np.radians(np.arange(0.0, 360.0, 10.0))     # the roll origins tried
SCORED = 1500         # samples: the most the fitting uses (more are averaged down to it)
TILT_LIMIT = 25.0     # deg: and this near the computer's own tilt


def _mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz, aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw)


def _nose(q):
    w, x, y, z = q
    return (1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y))


def _unit(v):
    v = np.asarray(v, float)
    length = float(np.linalg.norm(v))
    return v / length if length > 1e-12 else v


def axis_name(vector):
    """'+X' for a sensor axis the vector lies along, else its components."""
    vector = np.asarray(vector, float)
    i = int(np.argmax(np.abs(vector)))
    if abs(vector[i]) > 0.97:
        return ("+" if vector[i] > 0 else "-") + "XYZ"[i]
    return "({:.2f}, {:.2f}, {:.2f})".format(*vector)


def body_matrix(nose):
    """Rows: the rocket's axes (nose, then two across it) as the sensor's components, so that
    the rates about the rocket's axes are this @ the rates about the sensor's. The two across
    are any pair that make it right-handed: where roll starts is not in a log."""
    x = _unit(nose)
    other = np.eye(3)[int(np.argmin(np.abs(x)))]
    y = _unit(other - (other @ x) * x)
    return np.array([x, y, np.cross(x, y)])


def integrate(t, rates, start, climb=None, tau=TAU):
    """Quaternions (body to world) at the times t from the rates about the rocket's own axes,
    starting at start (w, x, y, z). climb: (unit direction of the path, whether to pull the nose
    to it) at each time, or None."""
    n = len(t)
    out = np.empty((n, 4))
    q = tuple(_unit(start))
    out[0] = q
    times = t.tolist()
    omega = rates.tolist()
    if climb is not None:
        way, pull = climb[0].tolist(), climb[1].tolist()
    for i in range(1, n):
        dt = times[i] - times[i - 1]
        if 0 < dt <= MAX_GAP:
            wx = 0.5 * (omega[i][0] + omega[i - 1][0])
            wy = 0.5 * (omega[i][1] + omega[i - 1][1])
            wz = 0.5 * (omega[i][2] + omega[i - 1][2])
            rate = math.sqrt(wx * wx + wy * wy + wz * wz)
            if rate > 1e-12:
                half = 0.5 * rate * dt
                s = math.sin(half) / rate
                q = _mul(q, (math.cos(half), wx * s, wy * s, wz * s))
            if climb is not None and pull[i]:
                nx, ny, nz = _nose(q)
                tx, ty, tz = way[i]
                cx, cy, cz = ny * tz - nz * ty, nz * tx - nx * tz, nx * ty - ny * tx
                sine = math.sqrt(cx * cx + cy * cy + cz * cz)
                if sine > 1e-9:
                    turn = min(dt / tau, 1.0) * math.atan2(sine, nx * tx + ny * ty + nz * tz)
                    s = math.sin(turn / 2) / sine
                    q = _mul((math.cos(turn / 2), cx * s, cy * s, cz * s), q)
            norm = math.sqrt(q[0] ** 2 + q[1] ** 2 + q[2] ** 2 + q[3] ** 2)
            q = tuple(c / norm for c in q)
        out[i] = q
    return out


def _rolled(q, angle):
    """q turned about its own nose by angle (q times a turn about x)."""
    c, s = math.cos(angle / 2), math.sin(angle / 2)
    w, x, y, z = q
    return (w * c - x * s, w * s + x * c, y * c + z * s, z * c - y * s)


def _fit(t, rates, start, way, picked):
    """(how far the nose strays from the path, deg, the roll origin, rad) for these rates:
    the roll origin is searched for."""
    scores = np.array([_off_path(integrate(t, rates, _rolled(start, -roll)), way, picked)
                       for roll in ROLLS])
    best = int(np.argmin(scores))
    roll, score = float(ROLLS[best]), float(scores[best])
    for finer in roll + np.radians(np.arange(-8.0, 9.0, 2.0)):      # a finer look about it
        more = _off_path(integrate(t, rates, _rolled(start, -finer)), way, picked)
        if more < score:
            roll, score = float(finer), more
    return score, roll


def _off_path(quats, way, picked):
    """The mean angle, deg, between the nose and the path of flight over the chosen samples."""
    nose = np.array([_nose(q) for q in quats[picked]])
    cosine = np.clip((nose * way[picked]).sum(axis=1), -1.0, 1.0)
    return float(np.degrees(np.arccos(cosine)).mean())


def _nose_axis(log, tl, burn, choice):
    """(the nose as the sensor's components or None, how it was found)."""
    if choice in AXES:
        return np.array(AXES[choice]), f"given as {choice.upper()}"
    if not all(log.has(name) for name in ("accel_x", "accel_y", "accel_z")):
        return None, "the log has no three-axis accelerometer to find it from"
    if burn and burn[1] - burn[0] > 0.3:
        window = (tl >= burn[0] + 0.05) & (tl <= burn[1] - 0.05)
    else:                          # no burn known: the first second is thrust, for any motor
        window = (tl >= 0.05) & (tl <= 1.0)
    reading = np.array([np.nanmean(log.data[name][window]) if window.any() else np.nan
                        for name in ("accel_x", "accel_y", "accel_z")])
    if not np.isfinite(reading).all() or np.linalg.norm(reading) < 1.0:
        return None, "the accelerometer shows no thrust to find the nose from"
    return _unit(reading), "found from the acceleration while the motors burn"


def _averaged(t, rates, heading, picked, limit=SCORED):
    """The samples up to the last one checked against the path, averaged into at most limit
    blocks (rates are averaged so that the turn through each block is kept)."""
    end = int(np.flatnonzero(picked).max()) + 1
    t, rates, heading, picked = t[:end], rates[:end], heading[:end], picked[:end]
    if end <= limit:
        return t, rates, heading, picked
    edges = np.linspace(0, end, limit + 1).astype(int)
    starts, sizes = edges[:-1], np.diff(edges)
    mean = lambda values: np.add.reduceat(values, starts) / sizes.reshape((-1,) + (1,) * (values.ndim - 1))  # noqa: E731
    return mean(t), mean(rates), heading[starts + sizes // 2], picked[starts + sizes // 2]


def from_gyros(log, zero, grid, vel, start, burn=None, nose="auto", base=None):
    """(quaternions over grid or None, notes).

    log: the FlightLog; zero: when liftoff was in its time; grid: seconds after liftoff to give
    the attitude at; vel: the velocity over the ground at those times (n, 3); start: the
    simulation's attitude at liftoff; burn: (ignition, burnout) seconds after liftoff if known;
    nose: 'auto', or '+x' ... '-z' for the sensor axis that points at the nose; base: the
    attitude over grid with the nose along the path, which the spin is added to when the way
    the rocket leaned cannot be told from its path."""
    if not all(log.has(name) for name in ("gyro_x", "gyro_y", "gyro_z")):
        return None, []
    notes = []
    tl = log.t - zero
    rates = np.column_stack([np.nan_to_num(log.data[n], nan=0.0)
                             for n in ("gyro_x", "gyro_y", "gyro_z")])
    rest = (tl < -0.2) & np.isfinite(log.data["gyro_x"])
    if rest.sum() >= 20:
        rates = rates - np.median(rates[rest], axis=0)
    else:
        notes.append("There is no rest before liftoff to take the gyros' zero from.")
    axis, how = _nose_axis(log, tl, burn, nose)
    if axis is None:
        return None, [f"The gyros cannot be used: {how}. Say which of the computer's axes "
                      "points at the nose."]
    keep = tl >= 0
    if keep.sum() < 10:
        return None, []
    t, rates = tl[keep], rates[keep]
    way = np.column_stack([np.interp(t, grid, vel[:, i]) for i in range(3)])
    speed = np.linalg.norm(way, axis=1)
    heading = way / np.maximum(speed, 1e-9)[:, None]
    climbing = way[:, 2] > 0
    start = tuple(_unit(start))
    picked = None
    for floor in SCORE_SPEED:
        picked = climbing & (speed > floor) & (t > 0.3)
        if picked.sum() >= 10:
            break
        picked = None
    leaning = float(np.degrees(np.arccos(np.clip(heading[:, 2], -1, 1)))[picked].mean()) \
        if picked is not None else 0.0
    found = []                                  # (how far off, sense, roll origin)
    if picked is not None:
        window = _averaged(t, rates, heading, picked)
        body = body_matrix(axis)
        for sense in (1.0, -1.0):
            score, roll = _fit(window[0], sense * window[1] @ body.T, start, window[2],
                               window[3])
            found.append((score, sense, roll))
        found.sort()
    certain = (picked is not None and leaning >= LEAN
               and (len(found) < 2 or found[1][0] - found[0][0] >= MARGIN))
    if picked is not None and leaning >= LEAN and found[0][0] > SHARP:
        return None, notes + [f"The gyros were not used: whichever way round they are taken, "
                              f"the nose is on average {found[0][0]:.0f}° from the path of "
                              "flight."]
    if not certain:                              # the spin alone, about the nose along the path
        if base is None:
            return None, notes
        spin = np.concatenate(([0.0], np.cumsum(0.5 * (rates[1:] + rates[:-1]) @ axis
                                                * np.diff(t))))
        angle = np.interp(grid, t, spin, left=0.0)
        c, s = np.cos(angle / 2), np.sin(angle / 2)
        w, x, y, z = (np.asarray(base, float)).T
        turned = np.column_stack([w * c - x * s, w * s + x * c, y * c + z * s, z * c - y * s])
        why = ("the flight was too straight for its path to say which way the rocket leaned"
               if leaning < LEAN else "its path did not say which way round the gyros turn")
        notes.insert(0, f"The spin comes from the gyros (the computer's {axis_name(axis)} axis, "
                        f"{how}); {why}, so the nose is drawn along the path of flight and the "
                        "spin is taken to be right-handed.")
        if np.abs(rates).max() > FASTEST:
            notes.append("The gyros reached their limit: the spin may be faster than shown.")
        return turned / np.linalg.norm(turned, axis=1, keepdims=True), notes
    score, sense, roll = found[0]
    quats = integrate(t, sense * rates @ body.T, _rolled(start, -roll),
                      (heading, climbing & (speed > PULL_SPEED)))
    c, s = math.cos(roll / 2), math.sin(roll / 2)       # the drawn rocket is turned back to the
    quats = np.column_stack([quats[:, 0] * c - quats[:, 1] * s,   # roll it began with
                             quats[:, 0] * s + quats[:, 1] * c,
                             quats[:, 2] * c + quats[:, 3] * s,
                             quats[:, 3] * c - quats[:, 2] * s])
    tilt = log.data.get("tilt") if log.has("tilt") else None
    if tilt is not None:
        ours = np.degrees(np.arccos(np.clip([_nose(q)[2] for q in quats], -1, 1)))
        theirs = np.degrees(np.interp(t, tl[np.isfinite(tilt)], tilt[np.isfinite(tilt)]))
        checked = (t > 0.5) & (speed > 5.0) & climbing
        if checked.sum() >= 10:
            rms = float(np.sqrt(np.mean((ours[checked] - theirs[checked]) ** 2)))
            if rms > TILT_LIMIT:
                return None, notes + [f"The gyros were not used: their tilt differs from the "
                                      f"computer's own by {rms:.0f}° (RMS)."]
            notes.append(f"The tilt agrees with the computer's own to {rms:.0f}° (RMS).")
    notes.insert(0, f"Attitude from the gyros: the nose is the computer's {axis_name(axis)} "
                    f"axis ({how})"
                    + ("; its gyros turn the other way round than usual." if sense < 0 else "."))
    notes.append(f"The way the rocket leaned was fitted to its path (roll origin "
                 f"{math.degrees(roll):.0f}° from the simulation's).")
    full = np.empty((len(grid), 4))
    for column in range(4):
        full[:, column] = np.interp(grid, t, quats[:, column], left=quats[0, column])
    return full / np.linalg.norm(full, axis=1, keepdims=True), notes
