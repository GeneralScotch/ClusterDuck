"""Mass properties and aerodynamics of a rocket with its motors installed.

Normal forces follow Barrowman (slender body theory for nose and transitions,
Diederich's formula for fins) with an added body crossflow term that grows with
angle of attack. Drag is a component build-up and is only an estimate. The Mach
number dependence of the fins and of drag is in aero.py.
"""

from __future__ import annotations

import math

import numpy as np

from . import aero
from .rocket import combine

CROSSFLOW_K = 1.1  # Galejs body lift coefficient
FIN_NUMBER_FACTOR = {5: 0.948, 6: 0.913, 7: 0.854, 8: 0.810}
SIN_STALL = math.sin(math.radians(20))


def fin_stall(sin_alpha):
    """Fraction of the fin normal force slope left at this angle of attack (soft stall)."""
    return (1 + (np.abs(sin_alpha) / SIN_STALL) ** 4) ** -0.25


class _Fin:
    def __init__(self, fins, ref_area):
        n = max(fins.count, 1)
        self.count = n
        self.x_cp = fins.x_cp  # at low speed: a quarter of the way along the mean chord
        self.mac = fins.mac
        self.aspect = 2 * fins.span**2 / fins.area
        self.span = fins.span
        self.area = fins.area
        self.cos_mid = fins.cos_midchord
        self.ref_area = ref_area
        radius = fins.body_radius
        self.interference = 1 + radius / (fins.span + radius) if radius > 0 else 1.0
        if n >= 3:
            factor = FIN_NUMBER_FACTOR.get(n, 0.75 if n > 8 else 1.0)
            self.kyy = self.kzz = n / 2 * factor
            self.kyz = 0.0
        else:
            # A fin whose plane is at angle a only resists flow normal to that plane.
            angles = [fins.angle + 2 * math.pi * i / n for i in range(n)]
            self.kyy = sum(math.sin(a) ** 2 for a in angles)
            self.kzz = sum(math.cos(a) ** 2 for a in angles)
            self.kyz = -sum(math.sin(a) * math.cos(a) for a in angles)
        self.kavg = 0.5 * (self.kyy + self.kzz)
        self.roll_radius = radius + fins.y_mac
        self.cant = fins.cant

    def lift_slope(self, mach, sin_alpha=0.0):
        """Normal force slope of one fin, referred to the body area, with body interference."""
        return aero.fin_lift_slope(mach, sin_alpha, self.span, self.area, self.cos_mid,
                                   self.ref_area) * self.interference

    def centre(self, mach):
        """Station of the centre of pressure at each Mach number."""
        return self.x_cp + (aero.fin_cp_fraction(mach, self.aspect) - 0.25) * self.mac


class Vehicle:
    def __init__(self, rocket, curves, dry_mass=None, dry_cg=None, cd=None, use_saved=True):
        self.rocket = rocket
        self.curves = curves
        self.warnings = list(rocket.warnings)
        slots = rocket.slots
        self.n_motors = len(slots)

        # motors
        self.y = np.array([s.y for s in slots])
        self.z = np.array([s.z for s in slots])
        self.x_nozzle = np.array([s.x_nozzle for s in slots])
        self.motor_length = np.array([c.length or s.motor.length or 0.07 for s, c in zip(slots, curves)])
        self.motor_radius = np.array([(c.diameter or s.motor.diameter or 2 * s.mount_radius) / 2
                                      for s, c in zip(slots, curves)])
        self.motor_area = math.pi * self.motor_radius**2
        self.prop_mass = np.array([c.prop_mass for c in curves])
        self.casing_mass = np.array([max(c.total_mass - c.prop_mass, 0.0) for c in curves])
        self.x_motor = self.x_nozzle - self.motor_length / 2
        self.total_impulse = np.array([c.total_impulse for c in curves])
        self.burn_time = np.array([c.burn_time for c in curves])
        peaks = np.array([c.peak_thrust for c in curves])
        self.burn_threshold = 0.02 * peaks
        self.cot_threshold = 0.03 * peaks.sum()

        # geometry
        self.length = rocket.length
        self.diameter = 2 * rocket.radius
        self.area = math.pi * rocket.radius**2

        # launch guide: the rocket stands with its lowest point at the bottom of the rail and
        # cannot rotate until the aft-most lug or rail button has passed the top.
        tail = max([rocket.length, float(self.x_nozzle.max())]
                   + [f.x_root + float(f.points[:, 0].max()) for f in rocket.fins])
        self.guide_setback = max(tail - max(rocket.guides), 0.0) if rocket.guides else 0.0
        if not rocket.guides:
            self.warnings.append("no launch lug or rail button in the design: the rocket is held "
                                 "for the full rail length (use --rail-travel to shorten it)")

        # structure (everything except the motors)
        structure = combine(rocket.mass_items, "structure")
        self.struct_mass = structure.mass
        self.struct_x, self.struct_y, self.struct_z = structure.x, structure.y, structure.z
        self.struct_i_axial, self.struct_i_trans = structure.i_axial, structure.i_trans
        self.estimated_struct = (structure.mass, structure.x)
        self.mass_source = "estimated from component geometry and materials"
        if use_saved and rocket.saved_launch_mass:
            self._calibrate(rocket.saved_launch_mass, rocket.saved_launch_cg)
        if dry_mass is not None:
            self._rescale(dry_mass)
            self.mass_source = "dry mass set by you"
        if dry_cg is not None:
            self.struct_x = dry_cg
            self.mass_source += ", dry CG set by you"

        # aerodynamics
        self.body_cna, self.body_x = [], []
        for seg in rocket.segments:
            a_fore = math.pi * seg.fore_radius**2
            a_aft = math.pi * seg.aft_radius**2
            if abs(a_aft - a_fore) < 1e-9:
                continue
            self.body_cna.append(2 * (a_aft - a_fore) / self.area)
            self.body_x.append(seg.x + (seg.length * a_aft - seg.volume) / (a_aft - a_fore))
        self.fins = [_Fin(f, self.area) for f in rocket.fins]
        if not self.fins:
            self.warnings.append("the design has no fins on the body; expect it to be unstable")
        if any(f.count < 3 for f in rocket.fins):
            self.warnings.append("a fin set has fewer than three fins: pitch and yaw stability differ")
        self.crossflow_k = CROSSFLOW_K
        self.planform_area = sum(s.planform_area for s in rocket.segments)
        self.planform_x = sum(s.planform_moment for s in rocket.segments) / self.planform_area
        self.cd_override = cd
        self._drag_setup()

    def guided_travel(self, rail_length):
        """Distance the rocket moves while the rail still holds its attitude."""
        return max(rail_length - self.guide_setback, 0.0)

    # --- mass --------------------------------------------------------------

    def _rescale(self, mass):
        factor = mass / self.struct_mass
        self.struct_mass = mass
        self.struct_i_axial *= factor
        self.struct_i_trans *= factor

    def _calibrate(self, launch_mass, launch_cg):
        motors = self.casing_mass + self.prop_mass
        dry = launch_mass - motors.sum()
        if dry > 0:
            cg = (launch_mass * launch_cg - np.sum(motors * self.x_motor)) / dry
            ratio = dry / self.struct_mass
            if 0 < cg < self.length and 0.6 < ratio < 1.6:
                self._rescale(dry)
                self.struct_x = cg
                self.mass_source = "matched to the launch mass and CG of the saved OpenRocket simulation"
                return
        self.warnings.append("the saved simulation's mass or CG disagrees badly with this design "
                             "and motor data; using the component estimate instead")

    def mass_properties(self, fraction):
        """Mass, CG and inertia for propellant fractions of shape (..., n_motors)."""
        fraction = np.asarray(fraction)
        mm = self.casing_mass + self.prop_mass * fraction
        ms = self.struct_mass
        mass = ms + mm.sum(axis=-1)
        x = (ms * self.struct_x + (mm * self.x_motor).sum(axis=-1)) / mass
        y = (ms * self.struct_y + (mm * self.y).sum(axis=-1)) / mass
        z = (ms * self.struct_z + (mm * self.z).sum(axis=-1)) / mass
        offset2 = (mm * (self.y**2 + self.z**2)).sum(axis=-1) + ms * (self.struct_y**2 + self.struct_z**2)
        own_axial = (mm * self.motor_radius**2 / 2).sum(axis=-1)
        i_axial = self.struct_i_axial + own_axial + offset2 - mass * (y**2 + z**2)
        own_trans = (mm * (self.motor_length**2 / 12 + self.motor_radius**2 / 4
                           + (self.x_motor - np.asarray(x)[..., None]) ** 2)).sum(axis=-1)
        i_trans = (self.struct_i_trans + ms * (self.struct_x - x) ** 2 + own_trans
                   + 0.5 * (offset2 - mass * (y**2 + z**2)))
        return mass, x, y, z, i_axial, i_trans

    # --- normal force ------------------------------------------------------

    def fin_cna(self, mach, sin_alpha=0.0):
        """Per-fin normal force slope (referenced to body area), shape (len(mach), n_fin_sets)."""
        mach = np.atleast_1d(mach)
        out = np.zeros((len(mach), len(self.fins)))
        for j, fin in enumerate(self.fins):
            out[:, j] = fin.lift_slope(mach, sin_alpha)
        return out

    def fin_x_cp(self, mach):
        """Station of each fin set's centre of pressure, shape (len(mach), n_fin_sets)."""
        mach = np.atleast_1d(mach)
        out = np.zeros((len(mach), len(self.fins)))
        for j, fin in enumerate(self.fins):
            out[:, j] = fin.centre(mach)
        return out

    def stability_terms(self, mach, sin_alpha, x_cg):
        """Total CNa, centre of pressure and sum of CNa*(x - x_cg)^2 (for damping)."""
        mach = np.atleast_1d(mach)
        total = np.zeros_like(mach)
        moment = np.zeros_like(mach)
        damping = np.zeros_like(mach)
        stall = fin_stall(sin_alpha)
        fin_cna = self.fin_cna(mach, sin_alpha)
        fin_x = self.fin_x_cp(mach)
        terms = [(c, x) for c, x in zip(self.body_cna, self.body_x)]
        terms += [(fin_cna[:, j] * f.kavg * stall, fin_x[:, j]) for j, f in enumerate(self.fins)]
        terms.append((self.crossflow_k * self.planform_area / self.area * np.abs(sin_alpha),
                      self.planform_x))
        for cna, x in terms:
            total = total + cna
            moment = moment + cna * x
            damping = damping + cna * (x - x_cg) ** 2
        safe = np.where(np.abs(total) > 1e-9, total, 1e-9)
        return total, moment / safe, damping

    # --- drag --------------------------------------------------------------

    def _drag_setup(self):
        rocket = self.rocket
        fineness = self.length / self.diameter
        wetted = {}  # roughness -> wetted area with that finish, corrected for thickness
        for s in rocket.segments:
            wetted[s.roughness] = wetted.get(s.roughness, 0.0) + s.wetted_area
        for roughness in wetted:
            wetted[roughness] *= 1 + 1 / (2 * fineness)
        le_round = le_square = trailing = 0.0
        for f in rocket.fins:
            sides = 2 * f.count * f.area * (1 + 2 * f.thickness / (f.area / f.span))
            wetted[f.roughness] = wetted.get(f.roughness, 0.0) + sides
            frontal = f.count * f.span * f.thickness / self.area
            if f.cross_section == "square":
                le_square += frontal * f.cos_leading**2
                trailing += frontal
            else:
                le_round += frontal * f.cos_leading**2
                if f.cross_section == "rounded":
                    trailing += 0.5 * frontal
        self.friction_areas = list(wetted.items())
        self.fin_le_round, self.fin_le_square, self.fin_te = le_round, le_square, trailing
        self.base_area = math.pi * rocket.base_radius**2
        self.nose_cd = 0.0
        nose = rocket.segments[0]
        if rocket.nose_shape == "conical" and nose.length > 0:
            half_angle = math.atan(abs(nose.aft_radius - nose.fore_radius) / nose.length)
            self.nose_cd = 0.8 * math.sin(half_angle) ** 2
        # pressure drag of noses, shoulders and boattails through the transonic and supersonic range
        self.pressure_mach = np.linspace(0.0, 5.0, 1001)
        self.pressure_cd = aero.body_pressure_drag(rocket.segments, self.area, self.pressure_mach)

    def drag_coefficient(self, mach, speed, rho, mu, burning_area):
        if self.cd_override is not None:
            return np.full_like(np.asarray(mach, dtype=float), self.cd_override)
        m = np.asarray(mach, dtype=float)
        reynolds = np.maximum(rho * speed * self.length / mu, 1e4)
        base = aero.base_cd(m)
        cd = sum(aero.skin_friction(reynolds, 0.032 * (roughness / self.length) ** 0.2, m)
                 * wetted for roughness, wetted in self.friction_areas) / self.area
        cd = cd + base * np.maximum(self.base_area - burning_area, 0) / self.area
        cd = cd + aero.rounded_edge_cd(m) * self.fin_le_round
        cd = cd + aero.stagnation_cd(m) * self.fin_le_square
        # below Mach 0.8 only a conical nose has pressure drag; above Mach 1 every change of radius
        fast = np.interp(m, self.pressure_mach, self.pressure_cd)
        pressure = self.nose_cd + aero.pressure_weight(m) * (fast - self.nose_cd)
        return cd + base * self.fin_te + pressure

    # --- summary -----------------------------------------------------------

    def static_summary(self, mach=0.1):
        full = np.ones(self.n_motors)
        out = {}
        for label, fraction in (("liftoff", full), ("burnout", full * 0)):
            mass, x, y, z, i_axial, i_trans = self.mass_properties(fraction)
            cna, x_cp, _ = self.stability_terms(mach, 0.0, x)
            out[label] = {
                "mass": float(mass), "cg": float(x), "cg_y": float(y), "cg_z": float(z),
                "cp": float(x_cp[0]), "cna": float(cna[0]),
                "margin": float((x_cp[0] - x) / self.diameter),
                "i_axial": float(i_axial), "i_trans": float(i_trans),
            }
        return out
