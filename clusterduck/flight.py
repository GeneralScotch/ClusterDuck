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

        self.lit = inputs.lit[self.ids]
        self.ignition = np.where(self.lit, inputs.ignition[self.ids], np.inf)
        ends = np.where(self.lit, inputs.ignition[self.ids]
                        + vehicle.burn_time * inputs.burn_scale[self.ids], 0.0)
        self.burn_end = ends.max(axis=1)
        self.last_ignition = np.where(self.lit, inputs.ignition[self.ids], 0.0).max(axis=1)

        # Recovery, following OpenRocket's event engine: a motor's ejection charge fires its
        # delay after that motor burns out; a device deploys max(1 ms, its delay) after its event.
        self.descent = bool(settings.descent)
        self.devices = list(vehicle.rocket.recovery) if self.descent else []
        D = len(self.devices)
        self.cda = np.array([d.cda for d in self.devices])
        self.deploy_delay = np.array([max(0.001, d.deploy_delay) for d in self.devices])
        self.falling = np.zeros(self.B, bool)  # under a canopy: flown as a point mass
        self.cda_now = np.zeros(self.B)
        self.deploy_due = np.full((self.B, D), np.inf)
        delays = (inputs.eject_delay[self.ids] if inputs.eject_delay is not None
                  else np.full((self.B, vehicle.n_motors), np.nan))
        charge = np.where(self.lit & np.isfinite(delays), ends + np.nan_to_num(delays), np.inf)
        self.eject_time = charge.min(axis=1)
        self.eject_motor = np.where(np.isfinite(self.eject_time), charge.argmin(axis=1) + 1, 0)
        for j, device in enumerate(self.devices):
            if device.deploy_event == "ejection":
                self.deploy_due[:, j] = self.eject_time + self.deploy_delay[j]
            elif device.deploy_event == "launch":
                self.deploy_due[:, j] = self.deploy_delay[j]

    def motors_at(self, t):
        table = self.table
        k = t / table.dt
        i = int(k)
        n = table.thrust.shape[0]
        if i >= n - 1:
            zero = np.zeros_like(table.thrust[0])
            return zero, table.fraction[-1], zero
        w = k - i
        return tuple(a[i] * (1 - w) + a[i + 1] * w
                     for a in (table.thrust, table.fraction, table.mdot))

    def evaluate(self, t, y, on_rail, diagnostics=False):
        v = self.v
        pos, vel = y[:, 0:3], y[:, 3:6]
        qw, qx, qy, qz = y[:, 6], y[:, 7], y[:, 8], y[:, 9]
        p, q, r = y[:, 10], y[:, 11], y[:, 12]
        thrust, fraction, mdot = self.motors_at(t)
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

        for fin in v.fins:
            arm = xcg - fin.centre(mach)
            ey, ez = vby + r * arm, vbz - q * arm
            ratio = np.sqrt(ey * ey + ez * ez) / safe_speed
            cna = fin.lift_slope(mach, ratio)
            c = k * cna * fin_stall(ratio)
            add(arm, -c * (fin.kyy * ey + fin.kyz * ez), -c * (fin.kyz * ey + fin.kzz * ez))
            roll_damping = np.minimum(k * cna * fin.count * fin.roll_radius**2,
                                      1.5 * i_axial / self.s.dt_coast)
            mx = mx - roll_damping * p + k * speed * cna * fin.count * fin.roll_radius * fin.cant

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

        tx, ty, tz = thrust * self.ux, thrust * self.uy, thrust * self.uz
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

    def descent_rates(self, t, y):
        """OpenRocket's landing model: a point mass with the drag of every deployed device,
        sum(Cd * area), along the airspeed, and gravity. Attitude is not flown."""
        pos, vel = y[:, 0:3], y[:, 3:6]
        _, fraction, _ = self.motors_at(t)
        mass = self.v.mass_properties(fraction)[0]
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
        if not rows.any():
            return None
        _, fraction, _ = self.motors_at(t)
        mass = self.v.mass_properties(fraction)[0]
        air = y[:, 3:6] - self.weather.wind(t, y[:, 2])
        rho = self.weather.atmosphere(y[:, 2])[0]
        rate = rho * self.cda_now * np.linalg.norm(air, axis=1) / mass
        fastest = float(rate[rows].max())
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
        on the ground."""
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
        status = np.zeros(B, int)
        apogee = np.zeros(B)
        max_speed = np.zeros(B)
        records = {key: [] for key in RECORD_KEYS}
        times = []
        if descent:
            for key in ("apogee_time", "land_time", "land_east", "land_north", "land_rate",
                        "eject_vz"):
                info[key] = np.full(B, np.nan)
            for key in ("deploy_time", "deploy_altitude", "deploy_speed", "rate_before"):
                info[key] = np.full((B, D), np.nan)
            landing = np.zeros(B, int)
            deployed = np.zeros((B, D), bool)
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
        t_ms = 0
        limit_ms = int(s.time_limit * 1000)
        while not done.all() and t_ms < limit_ms:
            step_ms = burn_ms if t_ms < coast_from else coast_ms
            if descent:
                active = ~done
                if not (active & ~self.falling).any():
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
            dt = step_ms / 1000
            t = t_ms / 1000
            new = self.rk4(t, dt, y, on_rail, dt)
            new[done] = y[done]
            slid_back = on_rail & (new[:, 0:3] @ self.rail < 0)
            new[slid_back, 0:6] = 0.0
            previous, y = y, new
            t_ms += step_ms
            t = t_ms / 1000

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

        unfinished = ~done
        info["end_time"][unfinished & np.isnan(info["end_time"])] = t_ms / 1000
        for key, column in (("end_east", 0), ("end_north", 1), ("end_altitude", 2)):
            blank = unfinished & np.isnan(info[key])
            info[key][blank] = y[blank, column]
        info.update(status=status, apogee=apogee, max_speed=max_speed, burn_end=self.burn_end)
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
            waiting = free & ~deployed[:, j] & ~np.isfinite(self.deploy_due[:, j])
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

        due = active[:, None] & ~deployed & (self.deploy_due <= t + 1e-9)
        aborted = np.zeros(self.B, bool)
        if due.any():
            opening = due.any(axis=1)
            thrust = self.motors_at(t)[0].sum(axis=1)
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
            self.cda_now = (deployed * self.cda).sum(axis=1) if len(self.devices) else self.cda_now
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
            landing[landed] = np.where(deployed[landed].any(axis=1), 1, 2)
        landing[stuck] = 4
        return landed | aborted | stuck, previous_over
