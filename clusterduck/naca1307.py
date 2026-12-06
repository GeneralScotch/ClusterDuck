"""Fin-body interference of NACA Report 1307 (Pitts, Nielsen and Kaattari, 1957).

The lift of a fin set mounted on a body is the isolated fin lift times K_W(B) + K_B(W):
K_W(B) is the lift on the fins in the presence of the body (eq. 14, slender body theory) and
K_B(W) the lift the fins carry over onto the body. K_B(W) and where it acts depend on speed:

* subsonic (Mach 0.9 and below): slender body theory for the size, and a point between the
  slender body and lifting line positions for where it acts (chart 16, Appendix D);
* supersonic (Mach 1.5 and above): for fins of high aspect ratio, linear theory integrated over
  the part of the body behind the fin that the fin's pressure field reaches, which is cut short
  by the end of the body (eqs. for the planar case with afterbody); for low aspect ratio fins,
  slender body theory with the position from chart 15;
* between, a straight-line blend of the factor and of its moment.

The planar (high aspect ratio) result is a body lift slope; it becomes K_B(W) when divided by
the fin's own lift slope at the Mach number flown. Between Mach 0.9 and 1.5 that means the
Mach 1.5 end is divided by the much larger transonic fin lift, so the carry-over dips there.

It follows the choices OpenRocket 26.11 makes in applying the report (which fins it is used
for, its chart readings, the blends), so the two programs agree: it was written from a
description of that method in equations, not by copying OpenRocket's code. It applies to
trapezoidal fins on a straight body tube at small angles of attack; vehicle.py blends to the
classical factor between 10 and 20 degrees.
"""

from __future__ import annotations

import math

import numpy as np

SUBSONIC_END, SUPERSONIC_START = 0.9, 1.5
LINEAR_ANGLE, STALL_ANGLE = math.radians(10), math.radians(20)
PLANAR_CRITERION, PLANAR_BLEND = 4.0, 0.25
MAX_RADIUS_RATIO = 0.6
MACH_GRID = np.round(np.arange(0.0, 6.0 + 1e-9, 0.01), 10)

_G_NODES, _G_WEIGHTS = np.polynomial.legendre.leggauss(16)

# --- chart readings -------------------------------------------------------------------------
# Families: leading edge sweep 0 (unswept leading edge), 1 (unswept mid chord), 2 (unswept
# trailing edge); taper ratio 0, 0.5, 1; radius ratio r/(r+s) at 0, 0.2, 0.4, 0.6.
_RADIUS_NODES = np.array([0.0, 0.2, 0.4, 0.6])

# Chart 16 (subsonic): fraction of the way from the slender body to the lifting line centre of
# pressure, against beta*A (scaled by the radius ratio factor below).
_C16_NODES = np.arange(17) * 0.5
_C16_SCALE = {
    (0, 0): (1.00, 1.05, 1.10, 1.15), (0, 1): (1.00, 1.02, 1.04, 1.06), (0, 2): (1, 1, 1, 1),
    (1, 0): (1.00, 1.15, 1.10, 1.05), (1, 1): (1.00, 1.08, 1.05, 1.02), (1, 2): (1, 1, 1, 1),
    (2, 0): (1.00, 1.75, 1.75, 1.75), (2, 1): (1.00, 1.12, 1.08, 1.05), (2, 2): (1, 1, 1, 1),
}
_FLAT = (0.45, 0.66, 0.79, 0.86, 0.91, 0.94, 0.97)
_C16 = {
    (0, 0): (0, .48, .68, .80, .88, .93, .96, .98),
    (0, 1): (0, .44, .67, .80, .88, .93, .96, .98),
    (0, 2): (0,) + _FLAT,
    (1, 0): (0, .35, .57, .71, .82, .90, .95, .99),
    (1, 1): (0, .34, .54, .70, .82, .90, .94, .97),
    (1, 2): (0,) + _FLAT,
    (2, 0): (0, .15, .29, .41, .53, .64, .73, .80, .86, .90, .94, .96, .98, .99),
    (2, 1): (0, .30, .50, .65, .76, .84, .90, .95),
    (2, 2): (0,) + _FLAT,
}
_C16 = {k: np.array(v + (1.0,) * (17 - len(v))) for k, v in _C16.items()}

# Chart 15 (supersonic, low aspect ratio): fraction of the way from the slender body to the
# planar centre of pressure, against beta / beta*.
_C15_X = np.array([0.0, 0.25, 0.5, 0.75, 1.0])
_C15_RECTANGLE = np.array([[0, 0.10, 0.70, 0.94, 1.0], [0, 0.359, 0.705, 0.872, 1.0],
                           [0, 0.336, 0.690, 0.858, 1.0], [0, 0.275, 0.550, 0.775, 1.0]])
_C15_CURVE_X = np.arange(9) * 0.125
_C15_CURVE = np.array([0, .23, .43, .61, .75, .86, .94, .985, 1.0])
_C15_SCALE = {
    (0, 0): (1.00, 0.98, 0.94, 0.90), (0, 1): (1.00, 0.97, 0.92, 0.87), (0, 2): (1.00, 0.97, 0.92, 0.87),
    (1, 0): (1.00, 0.98, 0.93, 0.88), (1, 1): (1.00, 0.98, 0.93, 0.88), (1, 2): (1.00, 0.97, 0.92, 0.87),
    (2, 0): (1.00, 1.00, 1.00, 1.00), (2, 1): (1.00, 0.98, 0.94, 0.90), (2, 2): (1.00, 0.97, 0.92, 0.87),
}


def _family_weights(fraction):
    """Weights of the families at 0, 0.5 and 1 for a value between 0 and 1."""
    f = min(max(fraction, 0.0), 1.0)
    return (1 - 2 * f, 2 * f, 0.0) if f <= 0.5 else (0.0, 2 - 2 * f, 2 * f - 1)


def wing_in_body(tau):
    """K_W(B), eq. 14: lift on the fins in the presence of the body, over the isolated fin lift."""
    if tau <= 1e-6:
        return 1.0
    if tau >= 1:
        return 2.0
    inv = 1 / tau
    theta = 0.5 * math.atan(0.5 * (inv - tau)) + math.pi / 4
    braces = (1 + tau**4) * theta - tau**2 * (inv - tau + 2 * math.atan(tau))
    return 2 / math.pi * braces / (1 - tau) ** 2


def body_from_wing_slender(tau):
    """K_B(W) of slender body theory: (1 + tau)^2 - K_W(B)."""
    return max(0.0, (1 + tau) ** 2 - wing_in_body(tau))


class Interference:
    """NACA 1307 interference of one trapezoidal fin set on a straight body tube.

    Lengths are in metres; axial distances are measured aft from the fin root leading edge.
    """

    def __init__(self, radius, span, root, tip, sweep, afterbody, area):
        self.r, self.s, self.cr, self.ct, self.sweep = radius, span, root, tip, sweep
        self.x_end = afterbody  # end of the straight body behind the fins, from the root LE
        self.area = area  # one fin
        self.tau = radius / (radius + span)
        self.taper = tip / root
        self.aspect = 2 * span**2 / area
        self.joined = span * (root + tip)  # two panels joined at the root
        self.k_wb = wing_in_body(self.tau)
        self.k_slender = body_from_wing_slender(self.tau)
        self.lead_fraction = (min(max(sweep / (root - tip), 0.0), 1.0) if root - tip > 1e-12 else 0.0)
        self.x_slender = sweep / 2
        self.x_lifting_line = self._lifting_line()
        self.tables = self._tables()

    @staticmethod
    def applies(radius, span, root, tip, sweep, afterbody, area):
        if min(radius, span, root) <= 1e-6 or not 0 <= tip <= root or area <= 0:
            return False
        if afterbody is None or afterbody < root - 1e-6:
            return False
        if radius / (radius + span) > MAX_RADIUS_RATIO + 1e-6:
            return False
        if sweep < -1e-6 or sweep + tip - root > 1e-6:  # swept forward, or the trailing edge swept back
            return False
        taper = tip / root
        lead = min(max(sweep / (root - tip), 0.0), 1.0) if root - tip > 1e-12 else 0.0
        return not (taper < 0.5 and lead < 0.5)

    # --- charts ----------------------------------------------------------------------------

    def _blend(self, value):
        sweep_w, taper_w = _family_weights(self.lead_fraction), _family_weights(self.taper)
        total = 0.0
        for i, ws in enumerate(sweep_w):
            for j, wt in enumerate(taper_w):
                if ws * wt > 0:
                    total += ws * wt * value(i, j)
        return total

    def _chart16(self, beta_aspect):
        rho = min(self.tau, MAX_RADIUS_RATIO)

        def value(i, j):
            scale = np.interp(rho, _RADIUS_NODES, _C16_SCALE[i, j])
            return float(np.interp(beta_aspect * scale, _C16_NODES, _C16[i, j]))
        return self._blend(value)

    def _chart15(self, x):
        rho = min(self.tau, MAX_RADIUS_RATIO)
        x = min(max(x, 0.0), 1.0)

        def value(i, j):
            if (i, j) == (0, 2):
                rows = [np.interp(x, _C15_X, row) for row in _C15_RECTANGLE]
                return float(np.interp(rho, _RADIUS_NODES, rows))
            scale = np.interp(rho, _RADIUS_NODES, _C15_SCALE[i, j])
            return float(np.interp(min(max(x * scale, 0.0), 1.0), _C15_CURVE_X, _C15_CURVE))
        return self._blend(value)

    # --- subsonic --------------------------------------------------------------------------

    def _lifting_line(self):
        """Appendix D: where the carried-over lift acts by lifting line theory."""
        y = 0.5 * self.s * (_G_NODES + 1)
        w = _G_WEIGHTS * np.sqrt(np.maximum(0.0, 1 - (y / self.s) ** 2)) / (self.r + y) ** 2
        y_bar = float(np.sum(w * y) / np.sum(w)) if np.sum(w) > 1e-30 else 0.0
        quarter = self.cr / 4
        return quarter + y_bar * (self.sweep + self.ct / 4 - quarter) / self.s

    def _subsonic(self, mach):
        beta = math.sqrt(max(1 - mach**2, 0.0))
        weight = self._chart16(beta * self.aspect)
        x = self.x_slender + weight * (self.x_lifting_line - self.x_slender)
        return np.array([self.k_slender, self.k_slender * x, 0.0, 0.0])

    # --- supersonic ------------------------------------------------------------------------

    def _planar_integrals(self, beta):
        """Integrals of the carried-over load over the body behind the fin, and their moment."""
        m = self.s / self.sweep if self.sweep > 1e-6 else math.inf
        beta_m = beta * m
        if math.isfinite(beta_m) and abs(beta_m - 1) < 1e-10:
            beta_m, m = 1.0, 1 / beta
        eta_end = min(2 * self.r, self.x_end / beta)
        if eta_end <= 0:
            return 0.0, 0.0, beta_m
        etas = 0.5 * eta_end * (_G_NODES + 1)
        lift = moment = 0.0
        for eta, w_eta in zip(etas, 0.5 * eta_end * _G_WEIGHTS):
            low, high = beta * eta, min(self.cr + beta * eta, self.x_end)
            if high <= low:
                continue
            xi = low + 0.5 * (high - low) * (_G_NODES + 1)
            w = 0.5 * (high - low) * _G_WEIGHTS
            if not math.isfinite(beta_m):
                kernel = np.arccos(np.clip(beta * eta / xi, -1, 1))
            elif beta_m > 1:
                kernel = np.arccos(np.clip((xi / beta + beta_m * eta) / (eta + m * xi), -1, 1))
            else:
                kernel = np.sqrt(np.maximum(0.0, (xi / beta - eta) / (eta + m * xi)))
            lift += w_eta * float(np.sum(w * kernel))
            moment += w_eta * float(np.sum(w * xi * kernel))
        return lift, moment, beta_m

    def _planar_centre(self, beta):
        lift, moment, _ = self._planar_integrals(beta)
        return moment / lift if lift > 1e-12 else self.x_slender

    def _planar(self, beta):
        """Linear theory with the afterbody. K_B(W) is the returned slope divided by the fin's
        own lift slope per unit fin area, which is supplied when the fins fly."""
        lift, moment, beta_m = self._planar_integrals(beta)
        if lift <= 1e-12:
            return np.zeros(4)
        if beta_m > 1:
            e = 1.0 if not math.isfinite(beta_m) else beta_m / math.sqrt(beta_m**2 - 1)
            slope = 8 * e * lift / (math.pi * beta * self.joined)
        else:
            slope = 16 * beta_m**1.5 * lift / (math.pi * beta * (beta_m + 1) * self.joined)
        return np.array([0.0, 0.0, slope, slope * moment / lift])

    def _low_aspect(self, beta):
        star = (4 / (1 + self.taper) - self.aspect * self.sweep / self.s) / self.aspect
        planar = self._planar_centre(star if star > 1e-6 else beta)
        weight = self._chart15(beta / star if star > 1e-6 else 1.0)
        x = self.x_slender + weight * (planar - self.x_slender)
        return np.array([self.k_slender, self.k_slender * x, 0.0, 0.0])

    def _supersonic(self, mach):
        beta = math.sqrt(mach**2 - 1)
        criterion = (1 + self.taper) * self.aspect * (beta + self.sweep / self.s)
        if criterion <= PLANAR_CRITERION:
            return self._low_aspect(beta)
        planar = self._planar(beta)
        if not (np.all(np.isfinite(planar)) and planar[2] >= 0):
            return self._low_aspect(beta)
        if criterion >= PLANAR_CRITERION + PLANAR_BLEND:
            return planar
        f = (criterion - PLANAR_CRITERION) / PLANAR_BLEND
        w = f * f * (3 - 2 * f)
        return (1 - w) * self._low_aspect(beta) + w * planar

    def body_lift(self, mach):
        """K_B(W) in two parts, at one Mach number: a plain factor and its moment about the
        root leading edge, and a slope that is divided by the fin's own lift slope, and its
        moment. Between Mach 0.9 and 1.5 both ends are blended in a straight line."""
        if mach <= SUBSONIC_END:
            return self._subsonic(mach)
        if mach >= SUPERSONIC_START:
            return self._supersonic(mach)
        f = (mach - SUBSONIC_END) / (SUPERSONIC_START - SUBSONIC_END)
        return (1 - f) * self._subsonic(SUBSONIC_END) + f * self._supersonic(SUPERSONIC_START)

    def _tables(self):
        return np.array([self.body_lift(float(m)) for m in MACH_GRID]).T

    def at(self, mach, fin_slope):
        """K_B(W) and where it acts, from the root leading edge.

        fin_slope -- the isolated lift slope of one fin per unit of its own area, at this Mach
                     number and angle of attack (OpenRocket's wing lift curve slope)
        """
        mach = np.asarray(mach, dtype=float)
        k, k_x, p, p_x = (np.interp(mach, MACH_GRID, t) for t in self.tables)
        slope = np.maximum(np.asarray(fin_slope, dtype=float), 1e-12)
        factor = k + p / slope
        safe = np.where(factor > 1e-12, factor, 1.0)
        return factor, np.where(factor > 1e-12, (k_x + p_x / slope) / safe, self.x_slender)


def angle_weight(sin_alpha):
    """How much of the NACA 1307 result is used: all of it up to 10 degrees, none past 20."""
    alpha = np.arcsin(np.clip(np.abs(np.asarray(sin_alpha, dtype=float)), 0, 1))
    f = np.clip((alpha - LINEAR_ANGLE) / (STALL_ANGLE - LINEAR_ANGLE), 0, 1)
    return 1 - f * f * (3 - 2 * f)
