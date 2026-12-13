"""Mass properties and aerodynamics of a rocket with its motors installed.

Normal forces follow Barrowman (slender body theory for nose and transitions,
Diederich's formula for fins) with an added body crossflow term that grows with
angle of attack. Fin-body interference is NACA Report 1307's for trapezoidal fins on a
body tube (naca1307.py), the classical factor otherwise. Drag is a component build-up and
is only an estimate. The Mach
number dependence of the fins and of drag is in aero.py.
"""

from __future__ import annotations

import math

import numpy as np

from . import aero, naca1307
from .rocket import Stage, combine

CROSSFLOW_K = 1.1  # Galejs body lift coefficient
FIN_NUMBER_FACTOR = {5: 0.948, 6: 0.913, 7: 0.854, 8: 0.810}
# A stage that has separated tumbles: drag area from its fins and its body, in the manner of
# OpenRocket's tumble model (drag coefficients of a flat fin and of a tube, and how well n fins
# present themselves to the flow). An estimate: nothing here has been measured.
TUMBLE_CD_FIN, TUMBLE_CD_BODY = 1.42, 0.56
TUMBLE_FIN_EFFECT = {1: 0.5, 2: 1.41, 3: 1.81, 4: 1.73, 5: 1.9, 6: 1.85}
SIN_STALL = math.sin(math.radians(20))


def fin_stall(sin_alpha):
    """Fraction of the fin normal force slope left at this angle of attack (soft stall)."""
    return (1 + (np.abs(sin_alpha) / SIN_STALL) ** 4) ** -0.25


def _afterbody_end(fins, segments):
    """End of the straight body tube behind a fin set: its own tube and any flush tubes of the
    same radius after it. None when the fins are not on a body tube."""
    parent = fins.parent
    index = next((i for i, seg in enumerate(segments) if seg is parent), None)
    if index is None or parent.kind != "bodytube":
        return None
    radius = parent.aft_radius
    end = parent.x + parent.length
    for seg in segments[index + 1:]:
        if seg.chain != parent.chain:  # a booster or pod beside it is not behind it
            continue
        if (seg.kind != "bodytube" or abs(seg.x - end) > 1e-6
                or abs(seg.fore_radius - radius) > 1e-6 or abs(seg.aft_radius - radius) > 1e-6):
            break
        end = seg.x + seg.length
    return end


class _Fin:
    def __init__(self, fins, ref_area, segments=()):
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
        self.tau = radius / (fins.span + radius) if radius > 0 else 0.0
        self.interference = 1 + self.tau  # Barrowman's, for roll and above Mach 1.5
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
        self.x_root = fins.x_root
        # NACA 1307 interference for trapezoidal fins on a body tube, as OpenRocket 26.11 has it;
        # the classical factor above for other fins, and blended in past 10 deg angle of attack.
        self.naca = None
        if fins.tip_chord is not None and fins.parent is not None:
            end = _afterbody_end(fins, segments)
            geometry = (radius, fins.span, fins.root_chord, fins.tip_chord, fins.sweep_length,
                        None if end is None else end - fins.x_root, fins.area)
            if naca1307.Interference.applies(*geometry):
                self.naca = naca1307.Interference(*geometry)

    def _isolated(self, mach, sin_alpha):
        return aero.fin_lift_slope(mach, sin_alpha, self.span, self.area, self.cos_mid, self.ref_area)

    def classical(self, mach):
        """Body interference for fins NACA 1307 does not cover, and past 10 deg angle of attack,
        as OpenRocket has it: (1 + r/(r+s))^2 up to Mach 0.9, 1 + r/(r+s) from Mach 1.5 and
        straight between."""
        share = np.clip((1.5 - np.asarray(mach, dtype=float)) / 0.6, 0.0, 1.0)
        return (1 + self.tau) * (1 + self.tau * share)

    def _factor(self, mach, sin_alpha, isolated):
        """Body interference factor, and the NACA 1307 part of it (K_B(W), position, weight)."""
        if self.naca is None:
            return self.classical(mach), None
        k_body, x_body = self.naca.at(mach, isolated * self.ref_area / self.area)
        weight = naca1307.angle_weight(sin_alpha)
        classical = self.classical(mach)
        factor = classical + weight * (self.naca.k_wb + k_body - classical)
        return factor, (k_body, x_body, weight)

    def lift_slope(self, mach, sin_alpha=0.0):
        """Normal force slope of one fin, referred to the body area, with body interference."""
        isolated = self._isolated(mach, sin_alpha)
        return isolated * self._factor(mach, sin_alpha, isolated)[0]

    def lift_slopes(self, mach, sin_alpha=0.0):
        """Normal force slope as lift_slope, and the slope with the classical factor for roll."""
        isolated = self._isolated(mach, sin_alpha)
        return isolated * self._factor(mach, sin_alpha, isolated)[0], isolated * self.interference

    def centre(self, mach, sin_alpha=0.0):
        """Station of the centre of pressure at each Mach number, body carry-over included."""
        x_fin = self.x_cp + (aero.fin_cp_fraction(mach, self.aspect) - 0.25) * self.mac
        if self.naca is None:
            return x_fin
        factor, naca = self._factor(mach, sin_alpha, self._isolated(mach, sin_alpha))
        if naca is None:
            return x_fin
        k_body, x_body, weight = naca
        classical = self.classical(mach)
        moment = (classical * x_fin + weight * (self.naca.k_wb * x_fin
                  + k_body * (self.x_root + x_body) - classical * x_fin))
        return moment / factor


class Vehicle:
    def __init__(self, rocket, curves, dry_mass=None, dry_cg=None, cd=None, use_saved=True,
                 stacks=True):
        self.rocket = rocket
        self.curves = curves
        self.warnings = list(rocket.warnings)
        slots = rocket.slots
        self.n_motors = len(slots)
        self.motor_index = np.arange(self.n_motors)  # where its motors are in the whole rocket's
        self.n_stages = rocket.n_stages
        self.full_mask = (1 << self.n_stages) - 1  # every stage attached, one bit per stage
        self.motor_stage = np.array([s.stage for s in slots], dtype=int)
        stages = rocket.stages or [Stage("rocket", 0)]
        # the stage each hangs from (the one above it, or the one a booster is on), and whether
        # it stands on the pad: a stage waits for the events of the stages that hang from it
        self.stage_parent = np.array([-1 if s.parent is None else s.parent for s in stages], dtype=int)
        self.stage_launch = np.array([s.launch for s in stages], dtype=bool)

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
        self.length = rocket.length  # the station of the tail, from the nose tip
        # how long the bodies themselves are, which the drag goes by: less than that only for
        # something that has left a rocket and does not reach the nose tip
        self.body_length = rocket.length - min((s.x for s in rocket.segments), default=0.0)
        self.diameter = 2 * rocket.radius
        self.area = math.pi * rocket.radius**2

        # launch guide: the rocket stands with its lowest point at the bottom of the rail and
        # cannot rotate until the aft-most lug or rail button has passed the top.
        tail = max([rocket.length, float(self.x_nozzle.max(initial=0.0))]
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
        self.fins = [_Fin(f, self.area, rocket.segments) for f in rocket.fins]
        if not self.fins:
            self.warnings.append("the design has no fins on the body; expect it to be unstable")
        if any(f.count < 3 for f in rocket.fins):
            self.warnings.append("a fin set has fewer than three fins: pitch and yaw stability differ")
        self.crossflow_k = CROSSFLOW_K
        self.planform_area = sum(s.planform_area for s in rocket.segments)
        self.planform_x = sum(s.planform_moment for s in rocket.segments) / self.planform_area
        self.cd_override = cd
        self._own_tumble = None
        self._unstable = None
        self._drag_setup()
        self.stacks = [self]
        self._curves = curves
        self._by_mask = {self.full_mask: self}
        if stacks and self.n_stages > 1:
            self._build_stacks(curves, cd)

    def _build_stacks(self, curves, cd):
        """A vehicle for each way the top of the rocket can fly on after the lower stages leave:
        stacks[n - 1] is the top n stages. Other sets of stages (one side booster gone, the
        other still on) are built by stack() when a flight first needs them."""
        self.stacks = []
        for count in range(1, self.n_stages):
            part = self.stack((1 << count) - 1)
            if not part.fins:
                self.warnings.append(
                    f"after separation the top {count} stage{'s' if count > 1 else ''} "
                    "have no fins of their own: expect them to be unstable")
            self.stacks.append(part)
        self.stacks.append(self)

    def stack(self, mask):
        """The vehicle made of the stages whose bits are set in mask (bit s for stage s). Each
        has the full stack's calibration of structure mass and CG, so that the stages are
        consistent with each other."""
        mask = int(mask)
        if mask in self._by_mask:
            return self._by_mask[mask]
        numbers = [s for s in range(self.n_stages) if mask >> s & 1]
        part_rocket = self.rocket.only(numbers)
        index = np.array([i for i, slot in enumerate(self.rocket.slots) if slot.stage in numbers],
                         dtype=int)
        part = Vehicle(part_rocket, [self._curves[i] for i in index], cd=self.cd_override,
                       use_saved=False, stacks=False)
        part.motor_index = index
        estimated_mass, estimated_x = self.estimated_struct
        scale = self.struct_mass / estimated_mass
        part.struct_mass *= scale
        part.struct_i_axial *= scale
        part.struct_i_trans *= scale
        part.struct_x += self.struct_x - estimated_x
        self._by_mask[mask] = part
        return part

    def leaving(self, stage):
        """Bit mask of what lets go when stage separates: it and every stage that hangs from
        it, in line below it or as boosters on it. A booster set beside it stays on."""
        mask = 1 << stage
        for s in range(stage + 1, self.n_stages):
            if mask >> int(self.stage_parent[s]) & 1:
                mask |= 1 << s
        return mask

    def _parts(self, stage, before):
        """The stacks before and after stage leaves a rocket made of the stages in the bit mask
        before, and the numbers of the stages that leave."""
        before = int(before)
        gone = self.leaving(stage) & before
        return (self.stack(before), self.stack(before & ~gone),
                [s for s in range(self.n_stages) if gone >> s & 1])

    def part_properties(self, stage, before, fraction):
        """Mass and CG (x, y, z) of what leaves when stage separates from the stages in the
        bit mask before, on its own, as the difference of two stacks, for propellant fractions
        of shape (..., n_motors) of the whole rocket."""
        outer, inner, _ = self._parts(stage, before)
        fraction = np.asarray(fraction)
        m1, x1, y1, z1 = outer.mass_properties(fraction[..., outer.motor_index])[:4]
        m0, x0, y0, z0 = inner.mass_properties(fraction[..., inner.motor_index])[:4]
        mass = np.maximum(m1 - m0, 1e-9)
        return (mass, (m1 * x1 - m0 * x0) / mass, (m1 * y1 - m0 * y0) / mass,
                (m1 * z1 - m0 * z0) / mass)

    def stream_cda(self, stage, before, speed=50.0):
        """Drag coefficient times area of what leaves at stage's separation (from the stages in
        the bit mask before) flying nose first on its own, as OpenRocket takes it: a body of its
        own length, with its own friction and base, and the open front it is left with.
        Taken at one speed in sea level air; it hardly changes below Mach 0.5."""
        gone = self._parts(stage, before)[2]
        alone = self.stack(sum(1 << k for k in gone))
        mach = np.array([speed / 340.3])
        drag = float(alone.drag_coefficient(mach, np.array([speed]), np.array([1.2]), 1.8e-5,
                                            0.0)[0] * alone.area)
        # The mouth of an interstage cone or a whole open tube: the fore end of the first body on
        # the centreline. Off it, drag_coefficient already counts a flat front.
        first = min((seg for seg in self.rocket.segments if seg.chain == 0 and seg.stage in gone),
                    key=lambda seg: seg.x, default=None)
        if first is not None:
            drag += float(aero.stagnation_cd(mach)[0]) * math.pi * first.fore_radius**2
        return drag

    def stage_margin(self, stage, before, x_cg):
        """Static margin, in calibres, of what leaves at stage's separation (from the stages in
        the bit mask before) flying alone with its CG at
        x_cg (an array): their normal force and centre of pressure are what they add to the
        stack above them. Negative when they cannot fly nose first and will tumble."""
        mach = np.array([0.1])
        force, moment = 0.0, 0.0
        outer, inner, gone = self._parts(stage, before)
        for part, sign in ((outer, 1.0), (inner, -1.0)):
            cna, x_cp, _ = part.stability_terms(mach, 0.0, 0.0)
            force += sign * float(cna[0]) * part.area
            moment += sign * float(cna[0]) * part.area * float(x_cp[0])
        radius = max(float(s.rs.max()) for s in self.rocket.segments if s.stage in gone)
        if force <= 1e-9:
            return np.full(np.shape(x_cg), -1.0)
        return (moment / force - np.asarray(x_cg)) / (2 * radius)

    PITCH_SINES = np.linspace(0.0, 1.0, 21)

    def part_pitch(self, stage, before, x_cg, fraction):
        """What turns and pushes what leaves at stage's separation (from the stages in the bit
        mask before) flying alone, at low Mach as in stage_margin,
        tabled over the sine of the angle of attack (PITCH_SINES): the normal force coefficient
        per unit sine times reference area (m^2; with the body cross-flow and fin stall, so the
        normal force is q * this * sin(alpha)) and its centre of pressure (m from the nose); and
        their transverse inertia about their own CG at x_cg (kg m^2), for propellant fractions of
        shape (..., n_motors) of the whole rocket."""
        mach = np.array([0.1])
        sines = self.PITCH_SINES
        force, moment = np.zeros(len(sines)), np.zeros(len(sines))
        outer, inner, _ = self._parts(stage, before)
        for part, sign in ((outer, 1.0), (inner, -1.0)):
            for i, s in enumerate(sines):
                cna, x_cp, _ = part.stability_terms(mach, float(s), 0.0)
                force[i] += sign * float(cna[0]) * part.area
                moment[i] += sign * float(cna[0]) * part.area * float(x_cp[0])
        middle = float(np.mean(np.atleast_1d(x_cg)))
        x_cp = np.where(force > 1e-9, moment / np.where(force > 1e-9, force, 1.0), middle)
        force = np.maximum(force, 0.0)
        inertia = 0.0
        fraction = np.asarray(fraction)
        for stack, sign in ((outer, 1.0), (inner, -1.0)):
            m, x, _, _, _, i_trans = stack.mass_properties(fraction[..., stack.motor_index])
            inertia = inertia + sign * (i_trans + m * (x - np.asarray(x_cg)) ** 2)
        return force, x_cp, np.maximum(inertia, 1e-6)

    def tumble_cda(self, stage, before):
        """Drag coefficient times area of what leaves at stage's separation (from the stages in
        the bit mask before) tumbling after it separates."""
        rocket = self.rocket
        gone = self._parts(stage, before)[2]
        body = sum(s.planform_area for s in rocket.segments if s.stage in gone)
        fins = sum(f.area * TUMBLE_FIN_EFFECT[min(max(f.count, 1), 6)]
                   for f in rocket.fins if f.stage in gone)
        return TUMBLE_CD_FIN * fins + TUMBLE_CD_BODY * body

    def own_tumble_cda(self):
        """tumble_cda of the whole of this vehicle, for a rocket that falls with nothing open."""
        if self._own_tumble is None:
            body = sum(s.planform_area for s in self.rocket.segments)
            fins = sum(f.area * TUMBLE_FIN_EFFECT[min(max(f.count, 1), 6)] for f in self.rocket.fins)
            self._own_tumble = TUMBLE_CD_FIN * fins + TUMBLE_CD_BODY * body
        return self._own_tumble

    def unstable_burnt_out(self):
        """Whether this vehicle, its propellant gone, cannot fly nose first."""
        if self._unstable is None:
            self._unstable = self.static_summary()["burnout"]["margin"] < 0
        return self._unstable

    def nose_part(self):
        """Mass and tumbling drag area of the nose cone and what is inside it, for a rocket whose
        shock cord breaks and lets the nose go."""
        nose = next((s for s in self.rocket.segments if s.chain == 0), None)
        if nose is None:
            return 0.05, 0.01
        end = nose.x + nose.length + 1e-6
        inside = sum(i.mass for i in self.rocket.mass_items if i.stage == nose.stage and i.x <= end)
        estimated = self.estimated_struct[0]
        mass = inside * (self.struct_mass / estimated if estimated > 0 else 1.0)
        mass = min(max(mass, 0.05), 0.5 * self.struct_mass)
        return float(mass), float(TUMBLE_CD_BODY * nose.planform_area)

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

    def fin_x_cp(self, mach, sin_alpha=0.0):
        """Station of each fin set's centre of pressure, shape (len(mach), n_fin_sets)."""
        mach = np.atleast_1d(mach)
        out = np.zeros((len(mach), len(self.fins)))
        for j, fin in enumerate(self.fins):
            out[:, j] = fin.centre(mach, sin_alpha)
        return out

    def stability_terms(self, mach, sin_alpha, x_cg):
        """Total CNa, centre of pressure and sum of CNa*(x - x_cg)^2 (for damping)."""
        mach = np.atleast_1d(mach)
        total = np.zeros_like(mach)
        moment = np.zeros_like(mach)
        damping = np.zeros_like(mach)
        stall = fin_stall(sin_alpha)
        fin_cna = self.fin_cna(mach, sin_alpha)
        fin_x = self.fin_x_cp(mach, sin_alpha)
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
        fineness = self.body_length / self.diameter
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
        self.base_area = rocket.base_area  # each body's base, behind its own wake
        # a conical nose has pressure drag below Mach 0.8; so does the flat front of a booster
        # or pod that has no nose cone (the one on the centreline is taken to be open behind it)
        self.nose_cd = 0.0
        first = {}
        for seg in rocket.segments:
            first.setdefault(seg.chain, seg)
        self.front_faces = 0.0
        for chain, nose in first.items():
            share = (max(nose.fore_radius, nose.aft_radius) / rocket.radius) ** 2
            if chain == 0:
                if rocket.nose_shape == "conical" and nose.length > 0:
                    half_angle = math.atan(abs(nose.aft_radius - nose.fore_radius) / nose.length)
                    self.nose_cd += 0.8 * math.sin(half_angle) ** 2
            elif nose.kind == "nosecone":
                if nose.shape == "conical" and nose.length > 0:
                    half_angle = math.atan(abs(nose.aft_radius - nose.fore_radius) / nose.length)
                    self.nose_cd += 0.8 * math.sin(half_angle) ** 2 * share
            elif nose.fore_radius > 0:
                self.front_faces += math.pi * nose.fore_radius**2 / self.area
        # pressure drag of noses, shoulders and boattails through the transonic and supersonic range
        self.pressure_mach = np.linspace(0.0, 5.0, 1001)
        self.pressure_cd = aero.body_pressure_drag(rocket.segments, self.area, self.pressure_mach)

    def drag_coefficient(self, mach, speed, rho, mu, burning_area):
        if self.cd_override is not None:
            return np.full_like(np.asarray(mach, dtype=float), self.cd_override)
        m = np.asarray(mach, dtype=float)
        reynolds = np.maximum(rho * speed * self.body_length / mu, 1e4)
        base = aero.base_cd(m)
        cd = sum(aero.skin_friction(reynolds, 0.032 * (roughness / self.body_length) ** 0.2, m)
                 * wetted for roughness, wetted in self.friction_areas) / self.area
        cd = cd + base * np.maximum(self.base_area - burning_area, 0) / self.area
        cd = cd + aero.stagnation_cd(m) * self.front_faces
        cd = cd + aero.rounded_edge_cd(m) * self.fin_le_round
        cd = cd + aero.stagnation_cd(m) * self.fin_le_square
        # below Mach 0.8 only a conical nose has pressure drag; above Mach 1 every change of radius
        fast = np.interp(m, self.pressure_mach, self.pressure_cd)
        pressure = self.nose_cd + aero.pressure_weight(m) * (fast - self.nose_cd)
        for button in self.rocket.buttons:
            cd = cd + aero.button_drag_area(button, m, speed, rho, mu) / self.area
        for lug in self.rocket.lugs:
            cd = cd + aero.lug_drag_area(lug, m, speed, rho, mu) / self.area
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
