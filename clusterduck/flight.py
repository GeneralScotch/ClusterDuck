"""Vectorised six-degree-of-freedom ascent simulation of one batch of Monte Carlo runs.

World axes: x east, y north, z up. Body axes: x towards the nose, y and z
transverse (the same y and z as the motor positions). Every motor is a separate
force applied at its own nozzle.
"""

from __future__ import annotations

import math

import numpy as np

from .vehicle import fin_stall

G0 = 9.80665

PAD, BELOW_EJECTION, BELOW_BURNOUT, OWN_BURNOUT, NEVER = range(5)
DYNAMIC_SEPARATION = ("altitudeascending", "apogee", "altitudedescending")


def ignition_plan(vehicle):
    """What each motor waits for: the pad, the first ejection charge of the stage below, that
    stage's burnout, the burnout of the motors lit on the pad in its own stage, or nothing.

    OpenRocket's "automatic" is the pad for a stage that stands on it (the lowest stage in line,
    and every booster) and the ejection charge of a stage that hangs from it for every other."""
    kind = np.zeros(vehicle.n_motors, int)
    delay = np.zeros(vehicle.n_motors)
    for i, slot in enumerate(vehicle.rocket.slots):
        below = not vehicle.stage_launch[slot.stage]
        event = slot.ignition_event
        if event == "never":
            kind[i] = NEVER
        elif event == "automatic" or event == "":
            kind[i] = BELOW_EJECTION if below else PAD
        elif event == "ejectioncharge":
            kind[i] = BELOW_EJECTION if below else OWN_BURNOUT
        elif event == "burnout":
            kind[i] = BELOW_BURNOUT if below else OWN_BURNOUT
        else:
            kind[i] = PAD
        delay[i] = slot.ignition_delay if kind[i] != NEVER else 0.0
    return kind, delay

STATUS = {0: "timed out", 1: "apogee", 2: "arced over under thrust",
          3: "hit the ground", 4: "never left the rail"}
# how a run that flies on past apogee ends
LANDING = {0: "timed out", 1: "landed under recovery", 2: "landed without recovery",
           3: "deployed under thrust", 4: "never left the rail"}
TRACK_KEYS = ("east", "north", "altitude", "speed", "vz")
THRUST_EPSILON = 1e-6  # N: OpenRocket stops a flight that deploys while a motor is producing thrust

RECORD_KEYS = ("east", "north", "altitude", "speed", "mach", "aoa", "tilt", "rate", "margin",
               "zeta", "trim", "thrust", "cot_y", "cot_z", "cot_offset", "moment",
               "moment_y", "moment_z", "cg_y", "cg_z", "cg_x", "cp_x")


def _matrix_to_quat(m):
    trace = m[0, 0] + m[1, 1] + m[2, 2]
    if trace > 0:
        s = math.sqrt(trace + 1) * 2
        q = [s / 4, (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s]
    else:
        i = int(np.argmax(np.diag(m)))
        j, k = (i + 1) % 3, (i + 2) % 3
        s = math.sqrt(max(1 + m[i, i] - m[j, j] - m[k, k], 1e-12)) * 2
        q = [0.0, 0.0, 0.0, 0.0]
        q[0] = (m[k, j] - m[j, k]) / s
        q[1 + i] = s / 4
        q[1 + j] = (m[j, i] + m[i, j]) / s
        q[1 + k] = (m[k, i] + m[i, k]) / s
    q = np.array(q)
    return q / np.linalg.norm(q)


def launch_attitude(rail_angle, rail_azimuth, roll):
    """Rail direction and initial quaternion. Angles in degrees, azimuth clockwise from north."""
    theta, azimuth, roll = (math.radians(v) for v in (rail_angle, rail_azimuth, roll))
    direction = np.array([math.sin(theta) * math.sin(azimuth),
                          math.sin(theta) * math.cos(azimuth), math.cos(theta)])
    up = np.array([0.0, 0.0, 1.0])
    ey, ez = np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
    axis = np.cross(up, direction)
    norm = np.linalg.norm(axis)
    if norm > 1e-12:
        axis /= norm

        def rotate(v):
            return (v * math.cos(theta) + np.cross(axis, v) * math.sin(theta)
                    + axis * np.dot(axis, v) * (1 - math.cos(theta)))

        ey, ez = rotate(ey), rotate(ez)
    ey, ez = (ey * math.cos(roll) + ez * math.sin(roll),
              -ey * math.sin(roll) + ez * math.cos(roll))
    return direction, _matrix_to_quat(np.column_stack([direction, ey, ez]))


class Batch:
    def __init__(self, vehicle, inputs, table, weather, settings, run_ids):
        self.v, self.s, self.table, self.weather = vehicle, settings, table, weather
        self.ids = np.asarray(run_ids)
        self.B = len(self.ids)

        uy = np.tan(inputs.misalign_y[self.ids])
        uz = np.tan(inputs.misalign_z[self.ids])
        norm = np.sqrt(1 + uy**2 + uz**2)
        self.ux, self.uy, self.uz = 1 / norm, uy / norm, uz / norm

        self.rail, self.q0 = launch_attitude(settings.rail_angle, settings.rail_azimuth, settings.roll)
        self.travel = (settings.rail_travel if settings.rail_travel is not None
                       else vehicle.guided_travel(settings.rail_length))

        # Staging: `mask` has bit s set while stage s is still on the rocket a run flies.
        self.stages = vehicle.n_stages
        self.mask = np.full(self.B, vehicle.full_mask, dtype=np.int64)
        self.chained = (np.asarray(inputs.chained) if inputs.chained is not None
                        else np.zeros(vehicle.n_motors, bool))
        self.checked = np.zeros((self.B, vehicle.n_motors), bool)
        self.inhibited = np.zeros((self.B, vehicle.n_motors), bool)
        self.kind = ignition_plan(vehicle)[0]
        self.sep_due = np.full((self.B, self.stages), np.inf)
        if inputs.separation is not None:
            self.sep_due = np.where(np.isfinite(inputs.separation[self.ids]),
                                    inputs.separation[self.ids], np.inf)
        self.sep_event = [None] + [st.separation for st in vehicle.rocket.stages[1:]]
        self.sep_delay = [0.0] + [st.separation_delay for st in vehicle.rocket.stages[1:]]
        self.sep_height = [0.0] + [st.separation_altitude for st in vehicle.rocket.stages[1:]]
        self.sep_done = np.zeros((self.B, self.stages), bool)

        self.lit = inputs.lit[self.ids]
        self.ignition = np.where(self.lit, inputs.ignition[self.ids], np.inf)
        ends = np.where(self.lit, inputs.ignition[self.ids]
                        + vehicle.burn_time * inputs.burn_scale[self.ids], 0.0)
        self.ends = ends
        self.ign_times = np.where(self.lit, inputs.ignition[self.ids], 0.0)
        self.burn_end = ends.max(axis=1)
        self.last_ignition = self.ign_times.max(axis=1)

        # Recovery, following OpenRocket's event engine: a motor's ejection charge fires its
        # delay after that motor burns out; a device deploys max(1 ms, its delay) after its event.
        self.descent = bool(settings.descent)
        self.devices = list(vehicle.rocket.recovery) if self.descent else []
        D = len(self.devices)
        self.dev_stage = np.array([d.stage for d in self.devices], dtype=int)
        self.cda = np.array([d.cda for d in self.devices])
        self.deploy_delay = np.array([max(0.001, d.deploy_delay) for d in self.devices])
        self.falling = np.zeros(self.B, bool)  # under a canopy: flown as a point mass
        self.cda_now = np.zeros(self.B)
        self.deploy_due = np.full((self.B, D), np.inf)
        for j, device in enumerate(self.devices):
            if device.deploy_event == "launch":
                self.deploy_due[:, j] = self.deploy_delay[j]
        self.drops = ([_Drop(self, k) for k in range(1, self.stages)]
                      if self.descent and self.stages > 1 else [])
        self.eject_delay = (inputs.eject_delay[self.ids] if inputs.eject_delay is not None
                            else np.full((self.B, vehicle.n_motors), np.nan))
        self._charges()
        self.watch = None  # to follow a run as it is flown, see run()

    def _charges(self):
        """When the ejection charges fire, each its delay after its motor burns out, and so when
        the devices that wait for one are due. A motor that failed to light, or is held off,
        fires none."""
        fires = self.lit & ~self.inhibited & np.isfinite(self.eject_delay)
        charge = np.where(fires, self.ends + np.nan_to_num(self.eject_delay), np.inf)
        # a charge fires a stage's devices; the report is about the top stage's
        self.charge_stage = np.full((self.B, self.stages), np.inf)
        for s in range(self.stages):
            mine = self.v.motor_stage == s
            if mine.any():
                self.charge_stage[:, s] = charge[:, mine].min(axis=1)
        top = np.flatnonzero(self.v.motor_stage == 0)
        if len(top):
            self.eject_time = charge[:, top].min(axis=1)
            self.eject_motor = np.where(np.isfinite(self.eject_time),
                                        top[charge[:, top].argmin(axis=1)] + 1, 0)
        else:
            self.eject_time = np.full(self.B, np.inf)
            self.eject_motor = np.zeros(self.B, int)
        for j, device in enumerate(self.devices):
            if device.deploy_event == "ejection":
                due = self.charge_stage[:, self.dev_stage[j]] + self.deploy_delay[j]
                self.deploy_due[:, j] = due
                for drop in self.drops:  # a stage that has left keeps its own times
                    drop.due[:, j] = np.where(drop.mine[:, j], due, drop.due[:, j])

    def motors_at(self, t):
        table = self.table
        k = t / table.dt
        i = int(k)
        n = table.thrust.shape[0]
        if i >= n - 1:
            zero = np.zeros_like(table.thrust[0])
            thrust, fraction, mdot = zero, table.fraction[-1], zero
        else:
            w = k - i
            thrust, fraction, mdot = (a[i] * (1 - w) + a[i + 1] * w
                                      for a in (table.thrust, table.fraction, table.mdot))
        if self.inhibited.any():  # a motor that was held off keeps its propellant
            off = self.inhibited
            thrust, mdot = np.where(off, 0.0, thrust), np.where(off, 0.0, mdot)
            fraction = np.where(off, 1.0, fraction)
        return thrust, fraction, mdot

    def has(self, stages):
        """Whether each run still has the given stage (or stages, shape (runs, n) out)."""
        stages = np.asarray(stages)
        if stages.ndim == 0:
            return (self.mask >> int(stages)) & 1 == 1
        return (self.mask[:, None] >> stages[None, :]) & 1 == 1

    def attached(self):
        """Which motors are still on the rocket each run flies, shape (runs, motors)."""
        return self.has(self.v.motor_stage)

    def mass_now(self, fraction):
        """Mass of the rocket each run is flying."""
        if self.stages == 1:
            return self.v.mass_properties(fraction)[0]
        mass = np.zeros(self.B)
        for mask in np.unique(self.mask):
            part = self.v.stack(mask)
            rows = self.mask == mask
            mass[rows] = part.mass_properties(fraction[:, part.motor_index])[0][rows]
        return mass

    def evaluate(self, t, y, on_rail, diagnostics=False):
        """Forces on each run, with the aerodynamics and mass of the stages it still has."""
        masks = np.unique(self.mask)
        result = self._evaluate(self.v.stack(masks[0]), t, y, on_rail, diagnostics)
        for mask in masks[1:]:
            part = self._evaluate(self.v.stack(mask), t, y, on_rail, diagnostics)
            rows = self.mask == mask
            if diagnostics:
                result[0][rows] = part[0][rows]
                for key in result[1]:
                    result[1][key] = np.where(rows, part[1][key], result[1][key])
            else:
                result[rows] = part[rows]
        return result

    def _evaluate(self, v, t, y, on_rail, diagnostics=False):
        n = v.motor_index  # where a stack's motors are among the rocket's
        pos, vel = y[:, 0:3], y[:, 3:6]
        qw, qx, qy, qz = y[:, 6], y[:, 7], y[:, 8], y[:, 9]
        p, q, r = y[:, 10], y[:, 11], y[:, 12]
        thrust, fraction, mdot = (a[:, n] for a in self.motors_at(t))
        mass, xcg, ycg, zcg, i_axial, i_trans = v.mass_properties(fraction)

        r00 = 1 - 2 * (qy * qy + qz * qz)
        r01 = 2 * (qx * qy - qw * qz)
        r02 = 2 * (qx * qz + qw * qy)
        r10 = 2 * (qx * qy + qw * qz)
        r11 = 1 - 2 * (qx * qx + qz * qz)
        r12 = 2 * (qy * qz - qw * qx)
        r20 = 2 * (qx * qz - qw * qy)
        r21 = 2 * (qy * qz + qw * qx)
        r22 = 1 - 2 * (qx * qx + qy * qy)

        air = vel - self.weather.wind(t, pos[:, 2])
        vbx = r00 * air[:, 0] + r10 * air[:, 1] + r20 * air[:, 2]
        vby = r01 * air[:, 0] + r11 * air[:, 1] + r21 * air[:, 2]
        vbz = r02 * air[:, 0] + r12 * air[:, 1] + r22 * air[:, 2]
        speed = np.sqrt(vbx * vbx + vby * vby + vbz * vbz)
        safe_speed = np.maximum(speed, 1e-3)
        rho, sound, mu = self.weather.atmosphere(pos[:, 2])
        mach = speed / sound
        k = 0.5 * rho * speed * v.area

        fy = np.zeros(self.B)
        fz = np.zeros(self.B)
        mx = np.zeros(self.B)
        my = np.zeros(self.B)
        mz = np.zeros(self.B)

        def add(arm, gy, gz):
            nonlocal fy, fz, my, mz
            fy = fy + gy
            fz = fz + gz
            my = my - arm * gz
            mz = mz + arm * gy

        # Each surface sees the local airflow, which includes rotation: this is aerodynamic damping.
        for cna, x in zip(v.body_cna, v.body_x):
            arm = xcg - x
            add(arm, -k * cna * (vby + r * arm), -k * cna * (vbz - q * arm))

        incidence = np.sqrt(vby * vby + vbz * vbz) / safe_speed  # at the CG, for the interference
        for fin in v.fins:
            arm = xcg - fin.centre(mach, incidence)
            ey, ez = vby + r * arm, vbz - q * arm
            ratio = np.sqrt(ey * ey + ez * ez) / safe_speed
            cna, cna_roll = fin.lift_slopes(mach, ratio)
            c = k * cna * fin_stall(ratio)
            add(arm, -c * (fin.kyy * ey + fin.kyz * ez), -c * (fin.kyz * ey + fin.kzz * ez))
            roll_damping = np.minimum(k * cna_roll * fin.count * fin.roll_radius**2,
                                      1.5 * i_axial / self.s.dt_coast)
            mx = (mx - roll_damping * p
                  + k * speed * cna_roll * fin.count * fin.roll_radius * fin.cant)

        arm = xcg - v.planform_x
        ey, ez = vby + r * arm, vbz - q * arm
        c = 0.5 * rho * v.crossflow_k * v.planform_area * np.sqrt(ey * ey + ez * ez)
        add(arm, -c * ey, -c * ez)

        mx = mx - ycg * fz + zcg * fy  # the CG moves off the axis as motors burn unevenly
        burning = ((thrust > v.burn_threshold) * v.motor_area).sum(axis=1)
        cd = v.drag_coefficient(mach, speed, rho, mu, burning)
        drag = 0.5 * rho * vbx * np.abs(vbx) * v.area * cd
        my = my + drag * zcg
        mz = mz - drag * ycg

        tx, ty, tz = thrust * self.ux[:, n], thrust * self.uy[:, n], thrust * self.uz[:, n]
        rx = xcg[:, None] - v.x_nozzle
        ry = v.y - ycg[:, None]
        rz = v.z - zcg[:, None]
        tmx = (ry * tz - rz * ty).sum(axis=1)
        tmy = (rz * tx - rx * tz).sum(axis=1)
        tmz = (rx * ty - ry * tx).sum(axis=1)
        jet = np.maximum((mdot * (rx**2 - (xcg[:, None] - v.x_motor) ** 2)).sum(axis=1), 0)

        fx = tx.sum(axis=1) - drag
        fby = fy + ty.sum(axis=1)
        fbz = fz + tz.sum(axis=1)
        ax = (r00 * fx + r01 * fby + r02 * fbz) / mass
        ay = (r10 * fx + r11 * fby + r12 * fbz) / mass
        az = (r20 * fx + r21 * fby + r22 * fbz) / mass - G0

        dp = (mx + tmx) / i_axial
        dq = (my + tmy - jet * q - (i_axial - i_trans) * r * p) / i_trans
        dr = (mz + tmz - jet * r - (i_trans - i_axial) * p * q) / i_trans

        dy = np.empty_like(y)
        dy[:, 6] = 0.5 * (-qx * p - qy * q - qz * r)
        dy[:, 7] = 0.5 * (qw * p + qy * r - qz * q)
        dy[:, 8] = 0.5 * (qw * q + qz * p - qx * r)
        dy[:, 9] = 0.5 * (qw * r + qx * q - qy * p)
        dy[:, 10], dy[:, 11], dy[:, 12] = dp, dq, dr

        if on_rail.any():
            d = self.rail
            along = ax * d[0] + ay * d[1] + az * d[2]
            held = (pos @ d <= 1e-6) & (vel @ d <= 1e-9) & (along < 0)
            along = np.where(held, 0.0, along)
            ax = np.where(on_rail, along * d[0], ax)
            ay = np.where(on_rail, along * d[1], ay)
            az = np.where(on_rail, along * d[2], az)
            dy[on_rail, 6:13] = 0.0

        dy[:, 0:3] = vel
        dy[:, 3], dy[:, 4], dy[:, 5] = ax, ay, az
        if not diagnostics:
            return dy

        sin_alpha = np.sqrt(vby * vby + vbz * vbz) / safe_speed
        cna, x_cp, damping = v.stability_terms(mach, sin_alpha, xcg)
        restoring = 0.5 * rho * speed**2 * v.area * cna * (x_cp - xcg)
        damper = 0.5 * rho * speed * v.area * damping + jet
        stable = restoring > 1e-9
        zeta = np.where(stable, damper / (2 * np.sqrt(np.where(stable, restoring, 1.0) * i_trans)), np.nan)
        moment = np.hypot(tmy, tmz)
        trim = np.where(stable, np.minimum(np.degrees(moment / np.where(stable, restoring, 1.0)), 90.0), np.nan)
        flying = ~on_rail & (speed >= self.s.aoa_min_speed)

        total = thrust.sum(axis=1)
        has = total > v.cot_threshold
        denom = np.where(has, total, 1.0)
        cot_y = np.where(has, (thrust * v.y).sum(axis=1) / denom, np.nan)
        cot_z = np.where(has, (thrust * v.z).sum(axis=1) / denom, np.nan)

        diag = {
            "east": pos[:, 0], "north": pos[:, 1], "altitude": pos[:, 2],
            "speed": speed, "mach": mach,
            "aoa": np.where(flying, np.degrees(np.arctan2(sin_alpha * safe_speed, vbx)), np.nan),
            "tilt": np.degrees(np.arccos(np.clip(r20, -1, 1))),
            "rate": np.degrees(np.hypot(q, r)),
            "margin": np.where(flying, (x_cp - xcg) / v.diameter, np.nan),
            "zeta": np.where(flying, zeta, np.nan),
            "trim": np.where(flying, trim, np.nan),
            "thrust": total,
            "cot_y": cot_y * 1000, "cot_z": cot_z * 1000,
            "cot_offset": np.hypot(cot_y - ycg, cot_z - zcg) * 1000,
            "moment": moment, "moment_y": tmy, "moment_z": tmz,
            "cg_y": ycg * 1000, "cg_z": zcg * 1000, "cg_x": xcg, "cp_x": np.where(flying, x_cp, np.nan),
        }
        return dy, diag

    # --- staging -----------------------------------------------------------

    @staticmethod
    def _rotation(q):
        """Body to world rotation matrices of quaternions (w, x, y, z), shape (n, 3, 3)."""
        qw, qx, qy, qz = q.T
        r = np.empty((len(qw), 3, 3))
        r[:, 0, 0] = 1 - 2 * (qy * qy + qz * qz)
        r[:, 0, 1] = 2 * (qx * qy - qw * qz)
        r[:, 0, 2] = 2 * (qx * qz + qw * qy)
        r[:, 1, 0] = 2 * (qx * qy + qw * qz)
        r[:, 1, 1] = 1 - 2 * (qx * qx + qz * qz)
        r[:, 1, 2] = 2 * (qy * qz - qw * qx)
        r[:, 2, 0] = 2 * (qx * qz - qw * qy)
        r[:, 2, 1] = 2 * (qy * qz + qw * qx)
        r[:, 2, 2] = 1 - 2 * (qx * qx + qy * qy)
        return r

    def _drops_busy(self):
        busy = np.zeros(self.B, bool)
        for drop in self.drops:
            busy |= drop.active
        return busy

    def _drops_tumbling(self):
        return any((drop.active & ~drop.deployed.any(axis=1)).any() for drop in self.drops)

    def _next_event_ms(self, t_ms, active):
        """The next whole millisecond at which a motor is to be checked, a stage separates or a
        dropped stage opens a parachute, so that the steps land on them."""
        soon = []
        if self.chained.any():
            waiting = (self.chained[None, :] & ~self.checked & ~self.inhibited
                       & np.isfinite(self.ignition) & active[:, None])
            if waiting.any():
                soon.append(self.ignition[waiting])
        for k in range(1, self.stages):
            rows = active & self.has(k) & np.isfinite(self.sep_due[:, k])
            if rows.any():
                soon.append(self.sep_due[rows, k])
        for drop in self.drops:
            waiting = drop.active[:, None] & ~drop.deployed & np.isfinite(drop.due)
            if waiting.any():
                soon.append(drop.due[waiting])
        if not soon:
            return None
        times = np.concatenate(soon)
        times = times[times * 1000 > t_ms + 1e-6]
        if not len(times):
            return None
        return int(math.ceil(round(times.min() * 1000, 6))) - t_ms

    def _hold(self, mask):
        """Hold these motors off (the rocket was tilted too far to light them), and with them
        everything that waits for them: the motors of the stage above, the separations that
        follow their burnout, ejection charge or ignition, and their own ejection charges."""
        self.inhibited |= mask
        stage = self.v.motor_stage
        waiting = (self.kind == BELOW_EJECTION) | (self.kind == BELOW_BURNOUT)

        parent = self.v.stage_parent

        def alive(s):
            mine = stage == s
            return (self.lit[:, mine] & ~self.inhibited[:, mine]).any(axis=1)

        for s in range(self.stages - 1, -1, -1):
            if not (stage == s).any():
                continue
            below = [c for c in range(s + 1, self.stages) if parent[c] == s and (stage == c).any()]
            if below:  # a motor that waits is lit by the first of the stages that hang from it
                none_left = np.logical_and.reduce([~alive(c) for c in below])
                for j in np.flatnonzero((stage == s) & waiting):
                    self.inhibited[:, j] |= none_left & self.lit[:, j]
            if s > 0 and self.sep_event[s] in ("ignition", "burnout", "ejection"):
                self.sep_due[~alive(s), s] = np.inf
        for s in range(1, self.stages):
            if self.sep_event[s] == "upperignition" and (stage == parent[s]).any():
                self.sep_due[~alive(parent[s]), s] = np.inf
        live = self.lit & ~self.inhibited
        self.burn_end = np.where(live, self.ends, 0.0).max(axis=1)
        self.last_ignition = np.where(live, self.ign_times, 0.0).max(axis=1)
        self._charges()

    def _staging(self, t, dt, y, previous, active, on_rail, top, info):
        """Motors that wait for an event are checked as they are due to light, and stages
        leave when their time comes. Changes y (the CG moves) where a stage separates."""
        r20 = 2 * (y[:, 7] * y[:, 9] - y[:, 6] * y[:, 8])
        tilt = np.degrees(np.arccos(np.clip(r20, -1, 1)))
        if self.chained.any():
            due = (self.chained[None, :] & ~self.checked & ~self.inhibited
                   & (self.ignition <= t + 1e-9) & active[:, None])
            if due.any():
                self.checked |= due
                speed = np.linalg.norm(y[:, 3:6], axis=1)
                for key, value in (("ignite_tilt", tilt), ("ignite_speed", speed),
                                   ("ignite_altitude", y[:, 2])):
                    info[key][due] = np.broadcast_to(value[:, None], due.shape)[due]
                limit = self.s.airstart_max_tilt
                if limit > 0 and (due & (tilt > limit)[:, None]).any():
                    self._hold(due & (tilt > limit)[:, None])
        for k in range(1, self.stages):
            event = self.sep_event[k]
            if event == "apogee":
                rows = (active & top & ~on_rail & self.has(k)
                        & ~np.isfinite(self.sep_due[:, k]))
                self.sep_due[rows, k] = t + self.sep_delay[k]
            elif event in ("altitudeascending", "altitudedescending"):
                height = self.sep_height[k]
                z0, z1 = previous[:, 2], y[:, 2]
                if event == "altitudeascending":
                    crossed = (z0 < height) & (z1 >= height)
                    left = (z1 - height) / np.maximum(z1 - z0, 1e-12)
                else:
                    crossed = (z0 >= height) & (z1 <= height)
                    left = (height - z1) / np.maximum(z0 - z1, 1e-12)
                rows = (active & ~on_rail & self.has(k) & crossed
                        & ~np.isfinite(self.sep_due[:, k]))
                self.sep_due[rows, k] = (t - dt * left + self.sep_delay[k])[rows]
        for k in range(1, self.stages):
            rows = active & ~on_rail & self.has(k) & (self.sep_due[:, k] <= t + 1e-9)
            if rows.any():
                self._separate(k, rows, t, y, tilt, info)

    def _separate(self, k, rows, t, y, tilt, info):
        """Stage k and every stage that hangs from it leave the rows' rockets (a booster set
        beside it stays on). What is left flies on from its own CG, with the velocity the
        rotation gives that point; what left is flown as a point mass."""
        fraction = self.motors_at(t)[1]
        gone = self.v.leaving(k)
        for old in np.unique(self.mask[rows]):
            old = int(old)
            sel = rows & (self.mask == old)
            before, after = self.v.stack(old), self.v.stack(old & ~gone)
            f = fraction[sel]
            m0, x0, y0, z0 = before.mass_properties(f[:, before.motor_index])[:4]
            m1, x1, y1, z1 = after.mass_properties(f[:, after.motor_index])[:4]
            mb, xb, yb, zb = self.v.part_properties(k, old, f)
            r = self._rotation(y[sel, 6:10])
            spin = np.einsum("nij,nj->ni", r, y[sel, 10:13])
            up = np.einsum("nij,nj->ni", r, np.column_stack([x0 - x1, y1 - y0, z1 - z0]))
            away = np.einsum("nij,nj->ni", r, np.column_stack([x0 - xb, yb - y0, zb - z0]))
            pos, vel = y[sel, 0:3].copy(), y[sel, 3:6].copy()
            info["sep_time"][sel, k - 1] = t
            info["sep_altitude"][sel, k - 1] = pos[:, 2]
            info["sep_speed"][sel, k - 1] = np.linalg.norm(vel, axis=1)
            info["sep_tilt"][sel, k - 1] = tilt[sel]
            y[sel, 0:3] = pos + up
            y[sel, 3:6] = vel + np.cross(spin, up)
            if self.drops:
                self.drops[k - 1].start(self, sel, t, pos + away, vel + np.cross(spin, away),
                                        mb, old, xb, axis=r[:, :, 0], spin=spin, fraction=f)
                carried = np.flatnonzero((old & gone) >> self.dev_stage & 1 == 1)
                if len(carried):  # which body each device rides on, for its descent rate
                    info["device_body"][np.ix_(np.flatnonzero(sel), carried)] = k
            self.mask[sel] = old & ~gone
        for j, device in enumerate(self.devices):
            if device.deploy_event == "lowerstageseparation" and device.stage == self.v.stage_parent[k]:
                due = rows & ~np.isfinite(self.deploy_due[:, j])
                self.deploy_due[due, j] = t + self.deploy_delay[j]
        if self.devices:
            on_board = self.has(self.dev_stage)
            self.cda_now = np.where(rows, ((self.deployed & on_board) * self.cda).sum(axis=1),
                                    self.cda_now)

    def _step_drops(self, t0, dt, info):
        """Fly the stages that have left through the step from t0 to t0 + dt."""
        for drop in self.drops:
            if drop.active.any():
                drop.step(self, t0, dt, info)

    def descent_rates(self, t, y):
        """OpenRocket's landing model: a point mass with the drag of every deployed device,
        sum(Cd * area), along the airspeed, and gravity. Attitude is not flown."""
        pos, vel = y[:, 0:3], y[:, 3:6]
        _, fraction, _ = self.motors_at(t)
        mass = self.mass_now(fraction)
        air = vel - self.weather.wind(t, pos[:, 2])
        rho = self.weather.atmosphere(pos[:, 2])[0]
        k = 0.5 * rho * self.cda_now * np.linalg.norm(air, axis=1) / mass
        dy = np.zeros_like(y)
        dy[:, 0:3] = vel
        dy[:, 3:6] = -k[:, None] * air
        dy[:, 5] -= G0
        return dy

    def derivative(self, t, y, on_rail):
        if not self.falling.any():
            return self.evaluate(t, y, on_rail)
        dy = np.zeros_like(y) if self.falling.all() else self.evaluate(t, y, on_rail)
        dy[self.falling] = self.descent_rates(t, y)[self.falling]
        return dy

    def stiff_step_ms(self, t, y, active):
        """The longest step that keeps a freshly opened canopy's drag stable: one over
        d(drag acceleration)/d(speed), in whole milliseconds."""
        rows = active & self.falling
        fastest = 0.0
        if rows.any():
            _, fraction, _ = self.motors_at(t)
            mass = self.mass_now(fraction)
            air = y[:, 3:6] - self.weather.wind(t, y[:, 2])
            rho = self.weather.atmosphere(y[:, 2])[0]
            rate = rho * self.cda_now * np.linalg.norm(air, axis=1) / mass
            fastest = float(rate[rows].max())
        for drop in self.drops:
            if drop.active.any():
                air = drop.vel - self.weather.wind(t, drop.pos[:, 2])
                rho = self.weather.atmosphere(drop.pos[:, 2])[0]
                rate = rho * drop.cda_now * np.linalg.norm(air, axis=1) / drop.mass
                fastest = max(fastest, float(rate[drop.active].max()))
        return max(1, int(1000 / fastest)) if fastest > 0 else None

    def rk4(self, t, dt, y, on_rail, h):
        """One Runge-Kutta step. Forces are sampled across t..t+dt; h is each run's step length."""
        k1 = self.derivative(t, y, on_rail)
        k2 = self.derivative(t + dt / 2, y + h / 2 * k1, on_rail)
        k3 = self.derivative(t + dt / 2, y + h / 2 * k2, on_rail)
        k4 = self.derivative(t + dt, y + h * k3, on_rail)
        new = y + h / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        new[:, 6:10] /= np.linalg.norm(new[:, 6:10], axis=1)[:, None]
        return new

    def run(self):
        """Integrate until every run in the batch has finished: at apogee, or with descent on,
        on the ground.

        watch, when set, is called at the start and after every step, as
        watch(batch, t, y, on_rail, done, info); it must change nothing, and ends the flight
        by returning True."""
        s = self.s
        B, D = self.B, len(self.devices)
        descent = self.descent
        burn_ms = int(round(s.dt_burn * 1000))
        coast_ms = int(round(s.dt_coast * 1000))
        record_ms = int(round(s.record_dt * 1000))
        descent_ms = int(round(s.dt_descent * 1000))
        track_ms = int(round(s.track_dt * 1000))
        if min(burn_ms, coast_ms, record_ms) < 1 or descent and min(descent_ms, track_ms) < 1:
            raise ValueError("time steps must be at least 1 ms")  # the clock counts whole milliseconds
        table_end = (self.table.thrust.shape[0] - 1) * self.table.dt
        coast_from = int(math.ceil(table_end * 1000 / record_ms)) * record_ms

        y = np.zeros((B, 13))
        y[:, 6:10] = self.q0
        on_rail = np.ones(B, bool)
        done = np.zeros(B, bool)
        info = {key: np.full(B, np.nan) for key in
                ("exit_time", "exit_speed", "exit_aoa", "exit_lit", "exit_thrust",
                 "end_time", "end_east", "end_north", "end_altitude")}
        for key in ("sep_time", "sep_altitude", "sep_speed", "sep_tilt"):
            if self.stages > 1:
                info[key] = np.full((B, self.stages - 1), np.nan)
        if self.chained.any():
            for key in ("ignite_tilt", "ignite_speed", "ignite_altitude"):
                info[key] = np.full((B, self.v.n_motors), np.nan)
        if self.drops:
            for key in ("drop_land_time", "drop_land_east", "drop_land_north", "drop_land_rate"):
                info[key] = np.full((B, self.stages - 1), np.nan)
        status = np.zeros(B, int)
        apogee = np.zeros(B)
        max_speed = np.zeros(B)
        records = {key: [] for key in RECORD_KEYS}
        times = []
        if descent:
            for key in ("apogee_time", "land_time", "land_east", "land_north", "land_rate",
                        "eject_vz"):
                info[key] = np.full(B, np.nan)
            for key in ("deploy_time", "deploy_altitude", "deploy_speed", "rate_before",
                        "device_rate"):  # device_rate: how fast its body landed
                info[key] = np.full((B, D), np.nan)
            info["device_body"] = np.zeros((B, D), int)  # 0 rides on the main body, k on drop k
            landing = np.zeros(B, int)
            deployed = np.zeros((B, D), bool)
            self.deployed = deployed
            past_top = np.zeros(B, bool)
            track = {key: [] for key in TRACK_KEYS}
            track_times = []
        ascent_over = done  # runs whose ascent records have ended

        def record(t, finished_earlier):
            _, diag = self.evaluate(t, y, on_rail, diagnostics=True)
            for key in RECORD_KEYS:
                records[key].append(np.where(finished_earlier, np.nan, diag[key]).astype(np.float32))
            times.append(t)

        def record_track(t, finished_earlier):
            values = {"east": y[:, 0], "north": y[:, 1], "altitude": np.maximum(y[:, 2], 0.0),
                      "speed": np.linalg.norm(y[:, 3:6], axis=1), "vz": y[:, 5]}
            for key in TRACK_KEYS:
                track[key].append(np.where(finished_earlier, np.nan, values[key]).astype(np.float32))
            track_times.append(t)

        record(0.0, done)
        if descent:
            record_track(0.0, done)
        if self.watch:
            self.watch(self, 0.0, y, on_rail, done, info)
        t_ms = 0
        limit_ms = int(s.time_limit * 1000)
        while not (done & ~self._drops_busy()).all() and t_ms < limit_ms:
            step_ms = burn_ms if t_ms < coast_from else coast_ms
            if descent:
                active = ~done
                if not (active & ~self.falling).any() and not self._drops_tumbling():
                    step_ms = descent_ms  # every run is under a canopy
                stiff = self.stiff_step_ms(t_ms / 1000, y, active)
                if stiff is not None:
                    step_ms = min(step_ms, stiff)
                pending = self.deploy_due[active][~deployed[active]]
                pending = pending[np.isfinite(pending)]
                if len(pending):  # land on the next deployment
                    due_ms = int(math.ceil(round(pending.min() * 1000, 6)))
                    if due_ms > t_ms:
                        step_ms = min(step_ms, due_ms - t_ms)
                if not ascent_over.all():
                    step_ms = min(step_ms, record_ms - t_ms % record_ms)
                step_ms = min(step_ms, track_ms - t_ms % track_ms)
            soon = self._next_event_ms(t_ms, ~done)
            if soon is not None:
                step_ms = min(step_ms, soon)  # land on the next ignition, separation or opening
                if not ascent_over.all():  # and get back onto the grid the records are made on
                    step_ms = min(step_ms, record_ms - t_ms % record_ms)
            dt = step_ms / 1000
            t = t_ms / 1000
            new = self.rk4(t, dt, y, on_rail, dt)
            new[done] = y[done]
            slid_back = on_rail & (new[:, 0:3] @ self.rail < 0)
            new[slid_back, 0:6] = 0.0
            previous, y = y, new
            t_ms += step_ms
            t = t_ms / 1000
            self._step_drops(t - dt, dt, info)

            leaving = on_rail & ~done & (y[:, 0:3] @ self.rail >= self.travel)
            if leaving.any():
                # The release falls inside this step: find when, then fly the rest of the step free.
                before = previous[:, 0:3] @ self.rail
                gained = np.maximum(y[:, 0:3] @ self.rail - before, 1e-12)
                part = np.clip((self.travel - before) / gained, 0.0, 1.0)
                at_exit = previous + part[:, None] * (y - previous)
                on_rail = on_rail & ~leaving
                exit_time = t - (1 - part) * dt
                rest = self.rk4(t - dt, dt, at_exit, on_rail, ((1 - part) * dt)[:, None])
                y[leaving] = rest[leaving]
                _, diag = self.evaluate(t, y, on_rail, diagnostics=True)
                air = at_exit[:, 3:6] - self.weather.wind(t, at_exit[:, 2])
                airspeed = np.linalg.norm(air, axis=1)
                cos_a = (air @ self.rail) / np.maximum(airspeed, 1e-6)
                info["exit_time"][leaving] = exit_time[leaving]
                info["exit_speed"][leaving] = np.linalg.norm(at_exit[leaving, 3:6], axis=1)
                info["exit_aoa"][leaving] = np.degrees(np.arccos(np.clip(cos_a[leaving], -1, 1)))
                info["exit_lit"][leaving] = (self.ignition[leaving] <= exit_time[leaving, None]).sum(axis=1)
                info["exit_thrust"][leaving] = diag["thrust"][leaving]

            active = ~done
            apogee = np.where(active, np.maximum(apogee, y[:, 2]), apogee)
            max_speed = np.where(active, np.maximum(max_speed, np.linalg.norm(y[:, 3:6], axis=1)),
                                 max_speed)
            rising = active & ~past_top if descent else active
            top = rising & ~on_rail & (y[:, 5] <= 0) & (t >= self.last_ignition) & (y[:, 2] > 0)
            ground = active & ~on_rail & ~top & (y[:, 2] < 0)
            stuck = active & on_rail & (t > self.burn_end + 0.1)
            status[top] = np.where(t < self.burn_end[top] - 0.1, 2, 1)
            status[ground & rising] = 3
            status[stuck] = 4
            ascent_end = top | (ground & rising) | stuck
            info["end_time"][ascent_end] = t
            info["end_east"][ascent_end] = y[ascent_end, 0]
            info["end_north"][ascent_end] = y[ascent_end, 1]
            info["end_altitude"][ascent_end] = y[ascent_end, 2]
            self._staging(t, dt, y, previous, active, on_rail, top, info)
            if descent:
                ended, previous_over = self._descent_events(
                    t, dt, y, previous, active, on_rail, top, ground, stuck, info, landing,
                    deployed, past_top)
                ascent_over = done | past_top | self.falling
                if not previous_over.all() and t_ms % record_ms == 0:
                    record(t, previous_over)
                if t_ms % track_ms == 0:
                    record_track(t, done)
            else:
                ended = ascent_end
                if t_ms % record_ms == 0:
                    record(t, done)
            done = done | ended
            if self.watch and self.watch(self, t, y, on_rail, done, info):
                break

        unfinished = ~done
        info["end_time"][unfinished & np.isnan(info["end_time"])] = t_ms / 1000
        for key, column in (("end_east", 0), ("end_north", 1), ("end_altitude", 2)):
            blank = unfinished & np.isnan(info[key])
            info[key][blank] = y[blank, column]
        info.update(status=status, apogee=apogee, max_speed=max_speed, burn_end=self.burn_end,
                    held=self.inhibited.sum(axis=1).astype(float))
        if self.drops:
            info["drop_apogee"] = np.stack([drop.peak for drop in self.drops], axis=1)
            info["drop_tumble_time"] = np.stack([drop.tumble_time for drop in self.drops], axis=1)
        stacked = {key: np.stack(records[key], axis=1) for key in RECORD_KEYS}
        if not descent:
            return np.array(times), stacked, info
        if t_ms % track_ms:
            record_track(t_ms / 1000, done)
        landing[unfinished & (status != 4)] = 0
        info.update(landing=landing, eject_time=np.where(np.isfinite(self.eject_time),
                                                         self.eject_time, np.nan),
                    eject_motor=self.eject_motor.astype(float))
        tracked = {key: np.stack(track[key], axis=1) for key in TRACK_KEYS}
        return np.array(times), stacked, info, np.array(track_times), tracked

    def _descent_events(self, t, dt, y, previous, active, on_rail, top, ground, stuck, info,
                        landing, deployed, past_top):
        """Apogee, deployments and landing of one step. Returns the runs that ended and the
        runs whose ascent records had already ended before this step."""
        previous_over = ~active | past_top | self.falling
        info["apogee_time"][top] = t
        firing = active & np.isnan(info["eject_vz"]) & (self.eject_time <= t)
        if firing.any():  # vertical speed when the first charge fires; positive: still climbing
            part = np.clip((self.eject_time - (t - dt)) / dt, 0.0, 1.0)
            vz = previous[:, 5] + part * (y[:, 5] - previous[:, 5])
            info["eject_vz"][firing] = vz[firing]
        past_top |= top
        free = active & ~on_rail
        for j, device in enumerate(self.devices):
            waiting = (free & ~deployed[:, j] & ~np.isfinite(self.deploy_due[:, j])
                       & self.has(self.dev_stage[j]))
            if device.deploy_event == "apogee":
                self.deploy_due[waiting & top, j] = t + self.deploy_delay[j]
            elif device.deploy_event == "altitude":
                # a downward crossing of the altitude, as OpenRocket's ALTITUDE event
                height = device.deploy_altitude
                crossed = waiting & (previous[:, 2] >= height) & (y[:, 2] <= height)
                if crossed.any():
                    fall = np.maximum(previous[:, 2] - y[:, 2], 1e-12)
                    at = t - dt * (height - y[:, 2]) / fall
                    self.deploy_due[crossed, j] = at[crossed] + self.deploy_delay[j]

        on_board = self.has(self.dev_stage)  # not left behind with a stage
        due = active[:, None] & ~deployed & on_board & (self.deploy_due <= t + 1e-9)
        aborted = np.zeros(self.B, bool)
        if due.any():
            opening = due.any(axis=1)
            thrust = (self.motors_at(t)[0] * self.attached()).sum(axis=1)
            aborted = opening & (thrust > THRUST_EPSILON)
            speed = np.linalg.norm(y[:, 3:6], axis=1)
            for j in range(len(self.devices)):
                rows = due[:, j]
                info["deploy_time"][rows, j] = t
                info["deploy_altitude"][rows, j] = y[rows, 2]
                info["deploy_speed"][rows, j] = speed[rows]
                info["rate_before"][rows, j] = -y[rows, 5]
            deployed |= due & ~aborted[:, None]
            opened = opening & ~aborted & ~self.falling
            y[opened, 10:13] = 0.0  # the attitude is no longer flown
            self.falling |= opening & ~aborted
            self.cda_now = (((deployed & on_board) * self.cda).sum(axis=1)
                            if len(self.devices) else self.cda_now)
            landing[aborted] = 3

        landed = ground & ~aborted
        if landed.any():
            # where the step crossed the ground
            fall = np.maximum(previous[:, 2] - y[:, 2], 1e-12)
            part = np.clip(previous[:, 2] / fall, 0.0, 1.0)
            at = previous + part[:, None] * (y - previous)
            info["land_time"][landed] = t - (1 - part[landed]) * dt
            info["land_east"][landed] = at[landed, 0]
            info["land_north"][landed] = at[landed, 1]
            info["land_rate"][landed] = -at[landed, 5]
            carried = landed[:, None] & deployed & on_board
            info["device_rate"][carried] = np.broadcast_to((-at[:, 5])[:, None], carried.shape)[carried]
            landing[landed] = np.where(deployed[landed].any(axis=1), 1, 2)
        landing[stuck] = 4
        return landed | aborted | stuck, previous_over


TUMBLE_AOA = math.pi / 3  # rad: the smoothed angle of attack past which a stage tumbles
TUMBLE_FILTER_TIME = 0.05  # s: smoothing of that angle for a body with no natural frequency
TUMBLE_MIN_PRESSURE = 1.0  # Pa: below this dynamic pressure the angle is not followed
PITCH_STEP = 0.002  # s: longest step while the attitude of a dropped stage is followed
SEED_AOA = 1e-4  # rad: least angle of attack a dropped stage starts with


class _Drop:
    """The stage that leaves at one separation (and any that hang from it), one per run, flown as a point
    mass: tumbling until one of its parachutes or streamers opens, as OpenRocket does it.

    A stage that is unstable alone first flies nose first while its attitude is followed (its
    axis and pitch rate, turned by its own normal force; no damping, no lift on its path), as
    OpenRocket flies a stage that has left. Like OpenRocket 26.11 it starts to tumble when its
    angle of attack, smoothed with a 0.05 s time constant, passes 60 degrees. A stable stage
    flies nose first until its apogee and tumbles after it."""

    def __init__(self, batch, stage):
        B, D = batch.B, len(batch.devices)
        self.stage = stage
        self.active = np.zeros(B, bool)
        self.pos, self.vel = np.zeros((B, 3)), np.zeros((B, 3))
        self.mass = np.ones(B)
        self.cda_now = np.zeros(B)
        self.tumble = np.zeros(B)
        self.stream = np.zeros(B)
        self.peak = np.full(B, np.nan)
        self.top = np.zeros(B, bool)
        self.tumbling = np.zeros(B, bool)  # past the tumble condition: flies with tumble_cda
        self.flying = np.zeros(B, bool)  # unstable, attitude followed until it tumbles
        self.axis = np.zeros((B, 3))  # world direction of its nose
        self.omega = np.zeros((B, 3))  # world angular velocity, rad/s
        self.filtered = np.zeros(B)  # smoothed angle of attack, rad
        self.pitch_force = np.zeros((B, 1))  # per row, Vehicle.part_pitch's normal force table
        self.pitch_x = np.zeros((B, 1))  # and its centre of pressure table, m from the nose
        self.x_cg = np.zeros(B)  # m from the nose
        self.inertia = np.ones(B)  # transverse, kg m^2
        self.tumble_time = np.full(B, np.nan)
        self.deployed = np.zeros((B, D), bool)
        self.due = np.full((B, D), np.inf)
        self.mine = np.zeros((B, D), bool)

    def start(self, batch, rows, t, pos, vel, mass, high, x_cg, axis=None, spin=None,
              fraction=None):
        """Set the rows going from the state of the stage as it leaves; high is the bit mask of
        the stages the rocket had, so that what left is Vehicle.leaving(stage) of it. axis and spin
        are the world direction of the nose and the angular velocity as it leaves."""
        self.active[rows] = True
        self.pos[rows], self.vel[rows], self.mass[rows] = pos, vel, mass
        self.tumble[rows] = batch.v.tumble_cda(self.stage, high)
        self.stream[rows] = batch.v.stream_cda(self.stage, high)
        unstable = np.broadcast_to(batch.v.stage_margin(self.stage, high, x_cg) < 0, (len(pos),))
        if axis is None:  # no attitude given: an unstable stage tumbles at once
            self.tumbling[rows] = unstable
            self.flying[rows] = False
        else:
            self._start_pitch(batch, rows, t, pos, vel, high, x_cg, axis, spin, fraction, unstable)
        self.peak[rows] = pos[:, 2]
        self.top[rows] = vel[:, 2] <= 0
        mine = (batch.v.leaving(self.stage) & int(high)) >> batch.dev_stage & 1 == 1
        self.mine[rows] = mine
        self.deployed[rows] = batch.deployed[rows] & mine
        for j in np.flatnonzero(mine):
            due = batch.deploy_due[rows, j]
            self.due[rows, j] = np.where(self.deployed[rows, j] | ~np.isfinite(due), np.inf,
                                         np.maximum(due, t + 0.001))
        self.cda_now[rows] = self._cda(batch)[rows]

    def _start_pitch(self, batch, rows, t, pos, vel, high, x_cg, axis, spin, fraction, unstable):
        """Follow the attitude of the rows that are unstable alone, from the attitude and spin
        the whole rocket had as they left."""
        idx = np.flatnonzero(rows)
        self.tumbling[idx] = False
        self.flying[idx] = unstable
        self.tumble_time[idx] = np.nan
        if not unstable.any():
            return
        force, x_cp, inertia = batch.v.part_pitch(self.stage, high, x_cg, fraction)
        if self.pitch_force.shape[1] != len(force):
            self.pitch_force = np.zeros((len(self.active), len(force)))
            self.pitch_x = np.zeros((len(self.active), len(force)))
        self.pitch_force[idx], self.pitch_x[idx] = force, x_cp
        self.x_cg[idx] = x_cg
        self.inertia[idx] = inertia
        a = axis / np.maximum(np.linalg.norm(axis, axis=1), 1e-12)[:, None]
        air = vel - batch.weather.wind(t, self.pos[:, 2])[idx]  # the wind is per run of the batch
        u = air / np.maximum(np.linalg.norm(air, axis=1), 1e-9)[:, None]
        # a stage that leaves exactly along its path would never turn: start it a little off
        small = np.linalg.norm(np.cross(a, u), axis=1) < SEED_AOA
        if small.any():
            ref = np.where((np.abs(u[:, 0]) < 0.9)[:, None], [[1.0, 0.0, 0.0]], [[0.0, 1.0, 0.0]])
            side = np.cross(u, ref)
            side /= np.linalg.norm(side, axis=1)[:, None]
            seeded = math.cos(SEED_AOA) * u + math.sin(SEED_AOA) * side
            a = np.where(small[:, None] & (np.sum(a * u, axis=1) > 0)[:, None], seeded, a)
        w = spin - np.sum(spin * a, axis=1)[:, None] * a  # the roll about its own axis is left out
        self.axis[idx], self.omega[idx] = a, w
        self.filtered[idx] = np.arccos(np.clip(np.sum(a * u, axis=1), -1.0, 1.0))

    def _pitch_rates(self, batch, t, pos, vel, axis, omega):
        """For the rows followed nose first: the acceleration the normal force gives the path,
        the turn rate of the axis and the angular acceleration. The normal force is
        q * C(sin alpha) * sin(alpha) at the centre of pressure x(sin alpha), with C and x
        from Vehicle.part_pitch; it lies across the axis, against the cross-flow."""
        fly = (self.active & self.flying)[:, None]
        air = vel - batch.weather.wind(t, pos[:, 2])
        speed = np.linalg.norm(air, axis=1)
        u = air / np.maximum(speed, 1e-9)[:, None]
        rho = batch.weather.atmosphere(pos[:, 2])[0]
        q = 0.5 * rho * speed**2
        cross = u - np.sum(u * axis, axis=1)[:, None] * axis  # length sin(alpha)
        sine = np.clip(np.linalg.norm(cross, axis=1), 0.0, 1.0)
        n = self.pitch_force.shape[1]
        where = sine * (n - 1)
        i0 = np.minimum(where.astype(int), max(n - 2, 0))
        f = (where - i0) if n > 1 else np.zeros_like(where)
        rows = np.arange(len(sine))
        i1 = np.minimum(i0 + 1, n - 1)
        coef = self.pitch_force[rows, i0] * (1 - f) + self.pitch_force[rows, i1] * f
        x_cp = self.pitch_x[rows, i0] * (1 - f) + self.pitch_x[rows, i1] * f
        push = -(q * coef / self.mass)[:, None] * cross
        torque = (q * coef * (x_cp - self.x_cg))[:, None] * np.cross(axis, u)
        return (np.where(fly, push, 0.0), np.where(fly, np.cross(omega, axis), 0.0),
                np.where(fly, torque / self.inertia[:, None], 0.0))

    def _rk4(self, batch, t0, dt):
        """One RK4 step of position and velocity, and of the attitude of the rows followed."""
        rows = self.active[:, None]
        p0, v0, a0, w0 = self.pos, self.vel, self.axis, self.omega

        def rates(t, p, v, a, w):
            push, turn, spin = self._pitch_rates(batch, t, p, v, a, w)
            return v, self._rates(batch, t, p, v) + push, turn, spin

        k1 = rates(t0, p0, v0, a0, w0)
        s2 = [x + dt / 2 * k for x, k in zip((p0, v0, a0, w0), k1)]
        k2 = rates(t0 + dt / 2, *s2)
        s3 = [x + dt / 2 * k for x, k in zip((p0, v0, a0, w0), k2)]
        k3 = rates(t0 + dt / 2, *s3)
        s4 = [x + dt * k for x, k in zip((p0, v0, a0, w0), k3)]
        k4 = rates(t0 + dt, *s4)
        new = [x + dt / 6 * (c1 + 2 * c2 + 2 * c3 + c4)
               for x, c1, c2, c3, c4 in zip((p0, v0, a0, w0), k1, k2, k3, k4)]
        self.pos, self.vel = np.where(rows, new[0], p0), np.where(rows, new[1], v0)
        fly = (self.active & self.flying)[:, None]
        if fly.any():
            a = new[2] / np.maximum(np.linalg.norm(new[2], axis=1), 1e-12)[:, None]
            w = new[3] - np.sum(new[3] * a, axis=1)[:, None] * a
            self.axis, self.omega = np.where(fly, a, a0), np.where(fly, w, w0)

    def _follow(self, batch, t, dt):
        """OpenRocket 26.11's tumble test: smooth the angle of attack and tumble past 60
        degrees; not while the dynamic pressure is under 1 Pa, and not once a device is out."""
        out = self.deployed.any(axis=1)
        self.flying &= ~(self.active & out)
        rows = self.active & self.flying
        if not rows.any():
            return
        air = self.vel - batch.weather.wind(t, self.pos[:, 2])
        speed = np.linalg.norm(air, axis=1)
        u = air / np.maximum(speed, 1e-9)[:, None]
        q = 0.5 * batch.weather.atmosphere(self.pos[:, 2])[0] * speed**2
        alpha = np.arccos(np.clip(np.sum(self.axis * u, axis=1), -1.0, 1.0))
        gain = 1.0 - math.exp(-dt / TUMBLE_FILTER_TIME)
        follow = rows & (q >= TUMBLE_MIN_PRESSURE)
        self.filtered = np.where(follow, self.filtered + gain * (alpha - self.filtered),
                                 self.filtered)
        now = rows & (self.filtered > TUMBLE_AOA)
        if now.any():
            self.tumbling |= now
            self.flying &= ~now
            self.tumble_time[now] = t
            self.cda_now = np.where(self.active, self._cda(batch), self.cda_now)

    def _cda(self, batch):
        """Drag area: the parachutes that have opened, else the stage flying nose first until
        its apogee and tumbling after it."""
        opened = (self.deployed * batch.cda).sum(axis=1)
        return np.where(self.deployed.any(axis=1), opened,
                        np.where(self.top | self.tumbling, self.tumble, self.stream))

    def _rates(self, batch, t, pos, vel):
        air = vel - batch.weather.wind(t, pos[:, 2])
        rho = batch.weather.atmosphere(pos[:, 2])[0]
        k = 0.5 * rho * self.cda_now * np.linalg.norm(air, axis=1) / self.mass
        acceleration = -k[:, None] * air
        acceleration[:, 2] -= G0
        return acceleration

    def step(self, batch, t0, dt, info):
        t = t0 + dt
        p0, v0 = self.pos.copy(), self.vel.copy()
        before_z = p0[:, 2].copy()
        # while an attitude is followed, short enough steps for a fast-turning unstable stage
        parts = (max(1, int(math.ceil(dt / PITCH_STEP - 1e-9)))
                 if (self.active & self.flying).any() else 1)
        h = dt / parts
        for i in range(parts):
            self._rk4(batch, t0 + i * h, h)
            self._follow(batch, t0 + (i + 1) * h, h)
        self.peak = np.where(self.active, np.fmax(self.peak, self.pos[:, 2]), self.peak)
        k = self.stage - 1

        # events of the devices it carries
        falling = self.active & ~self.top & (self.vel[:, 2] <= 0)
        self.top |= falling
        for j, device in enumerate(batch.devices):
            waiting = self.active & self.mine[:, j] & ~self.deployed[:, j] & ~np.isfinite(self.due[:, j])
            if device.deploy_event == "apogee":
                self.due[waiting & falling, j] = t + batch.deploy_delay[j]
            elif device.deploy_event == "altitude":
                height = device.deploy_altitude
                crossed = waiting & (before_z >= height) & (self.pos[:, 2] <= height)
                if crossed.any():
                    fall = np.maximum(before_z - self.pos[:, 2], 1e-12)
                    at = t - dt * (height - self.pos[:, 2]) / fall
                    self.due[crossed, j] = at[crossed] + batch.deploy_delay[j]
        fire = self.active[:, None] & ~self.deployed & (self.due <= t + 1e-9)
        if fire.any():
            speed = np.linalg.norm(self.vel, axis=1)
            for j in np.flatnonzero(fire.any(axis=0)):
                first = fire[:, j] & np.isnan(info["deploy_time"][:, j])  # not opened before
                info["deploy_time"][first, j] = t
                info["deploy_altitude"][first, j] = self.pos[first, 2]
                info["deploy_speed"][first, j] = speed[first]
                info["rate_before"][first, j] = -self.vel[first, 2]
            self.deployed |= fire
        self.cda_now = np.where(self.active, self._cda(batch), self.cda_now)

        # landing
        ground = self.active & (self.pos[:, 2] < 0)
        if ground.any():
            fall = np.maximum(before_z - self.pos[:, 2], 1e-12)
            part = np.clip(before_z / fall, 0.0, 1.0)
            at = p0 + part[:, None] * (self.pos - p0)
            info["drop_land_time"][ground, k] = (t - (1 - part) * dt)[ground]
            info["drop_land_east"][ground, k] = at[ground, 0]
            info["drop_land_north"][ground, k] = at[ground, 1]
            rate = -(v0[:, 2] + part * (self.vel[:, 2] - v0[:, 2]))
            info["drop_land_rate"][ground, k] = rate[ground]
            carried = ground[:, None] & self.deployed & self.mine
            info["device_rate"][carried] = np.broadcast_to(rate[:, None], carried.shape)[carried]
            self.active &= ~ground
