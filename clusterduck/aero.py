"""Aerodynamics that depend on Mach number through the transonic and supersonic range.

The methods follow OpenRocket's Barrowman calculator; the nose drag figures are the wind tunnel
measurements of NASA TR R-100 for a fineness ratio of 3, as OpenRocket tabulates them. Every
function takes arrays of Mach numbers.
"""

from __future__ import annotations

import math

import numpy as np

FIN_SUBSONIC_END = 0.9       # fin lift: Diederich's formula up to here,
FIN_SUPERSONIC_START = 1.5   # Busemann's theory from here, a polynomial between
CP_START, CP_END = 0.5, 2.0  # the fin centre of pressure moves aft from the quarter chord between these
STALL_ALPHA = math.radians(20)
PRESSURE_BLEND = (0.8, 1.0)  # noses, shoulders and boattails change from the subsonic estimate here


# --- fin normal force -----------------------------------------------------------

def _busemann(mach):
    """First, second and third order coefficients of supersonic thin airfoil theory."""
    m2 = np.clip(mach, FIN_SUPERSONIC_START, 5.0) ** 2
    b2 = m2 - 1
    k1 = 2 / np.sqrt(b2)
    k2 = (2.4 * m2**2 - 4 * b2) / (4 * b2**2)
    k3 = (2.4 * m2**4 - 10.88 * m2**3 + 24 * m2**2 + 8) / (6 * b2**3.5)
    return k1, k2, k3


def fin_lift_slope(mach, sin_alpha, span, area, cos_mid, ref_area):
    """Normal force slope of one fin referred to ref_area, before body interference.

    sin_alpha only matters above Mach 0.9, where the supersonic slope grows with it.
    """
    beta = np.sqrt(1 - np.minimum(mach, FIN_SUBSONIC_END) ** 2)
    slender = beta * span**2 / (area * cos_mid)
    out = 2 * math.pi * span**2 / ref_area / (1 + np.sqrt(1 + slender**2))
    fast = mach > FIN_SUBSONIC_END
    if not np.any(fast):
        return out
    alpha = np.minimum(np.arcsin(np.clip(np.abs(sin_alpha), 0, 1)), STALL_ALPHA)

    def supersonic(m):
        k1, k2, k3 = _busemann(m)
        return area / ref_area * (k1 + k2 * alpha + k3 * alpha**2)

    # Between the two: a quartic matching value and slope at both ends, with no curvature at the start.
    width = FIN_SUPERSONIC_START - FIN_SUBSONIC_END
    shape = span**2 / (area * cos_mid)
    root = math.sqrt(1 + (1 - FIN_SUBSONIC_END**2) * shape**2)
    low = 2 * math.pi * span**2 / ref_area / (1 + root)
    low_slope = low * FIN_SUBSONIC_END * shape**2 / (root * (1 + root))
    high = supersonic(FIN_SUPERSONIC_START)
    high_slope = -area / ref_area * 2 * FIN_SUPERSONIC_START / (FIN_SUPERSONIC_START**2 - 1) ** 1.5
    a1 = low_slope * width
    a4 = high_slope * width + 2 * a1 - 3 * (high - low)
    a3 = high - low - a1 - a4
    u = np.clip((mach - FIN_SUBSONIC_END) / width, 0, 1)
    between = low + u * (a1 + u * u * (a3 + u * a4))
    return np.where(fast, np.where(mach < FIN_SUPERSONIC_START, between, supersonic(mach)), out)


# --- fin centre of pressure -------------------------------------------------------

_BRIDGE = 0.84  # aspect ratio * beta below which the centre of pressure stays at the quarter chord


def _supersonic_cp(x):
    """Fin centre of pressure as a fraction of the mean chord, for x = aspect ratio * beta."""
    t = np.clip((x - _BRIDGE) / (1 - _BRIDGE), 0, 1)
    bridge = (0.25 * (2 * t**3 - 3 * t**2 + 1) + 0.33 * (3 * t**2 - 2 * t**3)
              + 0.34 * (1 - _BRIDGE) * (t**3 - t**2))
    return np.where(x >= 1, (x - 0.67) / np.maximum(2 * x - 1, 1), np.where(x <= _BRIDGE, 0.25, bridge))


def _supersonic_cp_slope(x):
    if x >= 1:
        return 0.34 / (2 * x - 1) ** 2
    if x <= _BRIDGE:
        return 0.0
    t = (x - _BRIDGE) / (1 - _BRIDGE)
    return ((0.33 - 0.25) * (6 * t - 6 * t**2) + 0.34 * (1 - _BRIDGE) * (3 * t**2 - 2 * t)) / (1 - _BRIDGE)


def fin_cp_fraction(mach, aspect):
    """Where the fin lift acts, as a fraction of the mean aerodynamic chord aft of its leading edge.

    A quarter up to Mach 0.5, supersonic theory from Mach 2, and a smooth curve between.
    aspect is twice the span squared over the area of one fin.
    """
    mach = np.asarray(mach, dtype=float)
    if not np.any(mach > CP_START):
        return np.full(mach.shape, 0.25)
    at_end = aspect * math.sqrt(CP_END**2 - 1)
    rise = float(_supersonic_cp(at_end)) - 0.25
    t = np.clip((mach - CP_START) / (CP_END - CP_START), 0, 1)
    between = np.full(mach.shape, 0.25)
    if rise > 0:
        slope = at_end * _supersonic_cp_slope(at_end)  # per unit of t
        if slope / rise <= 5 / 3:
            between = 0.25 + t**2 * ((10 * rise - 6 * slope) + t * ((14 * slope - 20 * rise)
                      + t * ((15 * rise - 11 * slope) + t * (3 * slope - 4 * rise))))
        else:  # the quintic would overshoot: a curve that only rises
            between = 0.25 + rise * (t**3 * (10 / 3 - 10 / 3 * t + t**2)) ** (0.6 * slope / rise)
    beyond = _supersonic_cp(aspect * np.sqrt(np.maximum(mach, CP_END) ** 2 - 1))
    return np.where(mach <= CP_START, 0.25, np.where(mach < CP_END, between, beyond))


# --- drag ------------------------------------------------------------------------

def stagnation_cd(mach):
    """Pressure drag of a flat face meeting the flow, per unit area."""
    high = np.maximum(mach, 1.0)
    below = 0.85 * (1 + mach**2 / 4 + mach**4 / 40)
    above = 0.85 * (1.84 - 0.76 / high**2 + 0.166 / high**4 + 0.035 / high**6)
    return np.where(mach <= 1, below, above)


def base_cd(mach):
    """Drag of a blunt base, per unit area."""
    return np.where(mach <= 1, 0.12 + 0.13 * mach**2, 0.25 / np.maximum(mach, 1.0))


def rounded_edge_cd(mach):
    """Pressure drag of a rounded or airfoil leading edge, per unit frontal area."""
    below = (1 - np.minimum(mach, 0.9) ** 2) ** -0.417 - 1
    between = 1 - 1.785 * (mach - 0.9)
    high = np.maximum(mach, 1.0)
    above = 1.214 - 0.502 / high**2 + 0.1095 / high**4
    return np.where(mach < 0.9, below, np.where(mach < 1, between, above))


# OpenRocket's drag coefficient of a rail button against the Mach number of the air on it
_BUTTON_MACH = (0.0, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 1.0, 1.6, 2.0, 2.8, 100.0)
_BUTTON_CD = (1.2, 1.22, 1.25, 1.3, 1.4, 1.5, 1.6, 2.1, 1.5, 1.45, 1.33, 1.33)


def button_drag_area(button, mach, speed, rho, mu):
    """Drag area (CD times m^2) of a rail button, as OpenRocket computes it: it sits in the
    boundary layer, which is thicker the further back it is, and meets the slower air there."""
    x = max(button.x, 1e-3)
    reynolds = np.maximum(rho * speed * x / mu, 1.0)
    layer = 0.37 * x / reynolds**0.2
    height = button.height
    share = np.where(height > layer, 1 - 0.5 * layer / height, 0.5 * height / layer)
    face = (button.outer_diameter * height
            - (button.outer_diameter - button.inner_diameter) * button.inner_height)
    return np.interp(mach * share, _BUTTON_MACH, _BUTTON_CD) * share**2 * stagnation_cd(mach) * face


def lug_drag_area(lug, mach, speed, rho, mu):
    """Drag area of a launch lug, as OpenRocket computes it: friction of the air through the
    tube, and the thin ring of its two ends."""
    inside = 0.0
    bore = np.pi * lug.inner_radius**2
    if bore > 1e-8:
        diameter = 2 * lug.inner_radius
        reynolds = np.maximum(rho * speed * diameter / mu, 1000.0)
        factor = 0.25 / np.log10(lug.roughness / (3.7 * diameter) + 5.74 / reynolds**0.9) ** 2
        inside = factor * lug.length / diameter * bore
    ring = np.pi * lug.outer_radius**2 - bore
    return inside + 0.7 * (stagnation_cd(mach) + base_cd(mach)) * ring


def skin_friction(reynolds, roughness_limit, mach):
    """Friction coefficient of turbulent flow, or the surface roughness limit if that is higher."""
    turbulent = 1 / (1.5 * np.log(reynolds) - 5.6) ** 2
    below = 1 - 0.1 * mach**2
    above = (1 + 0.15 * mach**2) ** -0.58
    w = np.clip((mach - 0.9) / 0.2, 0, 1)
    smooth = np.where(mach < 0.9, below, np.where(mach < 1.1, above * w + below * (1 - w), above))
    start, end = 1 - 0.1 * 0.9**2, 1 / (1 + 0.18 * 1.1**2)
    rough = np.where(mach < 0.9, below,
                     np.where(mach > 1.1, 1 / (1 + 0.18 * mach**2), start + (end - start) * w))
    return np.maximum(turbulent * smooth, roughness_limit * rough)


# Pressure drag of nose shapes with a fineness ratio of 3: (Mach numbers, drag coefficients)
_ELLIPSOID = ((1.2, 1.25, 1.3, 1.4, 1.6, 2.0, 2.4),
              (0.110, 0.128, 0.140, 0.148, 0.152, 0.159, 0.162))
_POWER_25 = ((1.2, 1.3, 1.4, 1.6, 1.8, 2.2, 2.6, 3.0, 3.6),
             (0.140, 0.156, 0.169, 0.192, 0.206, 0.227, 0.241, 0.249, 0.252))
_POWER_50 = ((0.925, 0.95, 1.0, 1.05, 1.1, 1.2, 1.3, 1.7, 2.0),
             (0, 0.014, 0.050, 0.060, 0.059, 0.081, 0.084, 0.085, 0.078))
_POWER_75 = ((0.8, 0.9, 1.0, 1.06, 1.2, 1.4, 1.6, 2.0, 2.8, 3.4),
             (0, 0.015, 0.078, 0.121, 0.110, 0.098, 0.090, 0.084, 0.078, 0.074))
_VON_KARMAN = ((0.9, 0.95, 1.0, 1.05, 1.1, 1.2, 1.4, 1.6, 2.0, 3.0),
               (0, 0.010, 0.027, 0.055, 0.070, 0.081, 0.095, 0.097, 0.091, 0.083))
_LV_HAACK = ((0.9, 0.95, 1.0, 1.05, 1.1, 1.2, 1.4, 1.6, 2.0),
             (0, 0.010, 0.024, 0.066, 0.084, 0.100, 0.114, 0.117, 0.113))
_PARABOLIC_50 = ((0.8, 0.9, 0.95, 1.0, 1.05, 1.1, 1.3, 1.5, 1.8),
                 (0, 0.016, 0.042, 0.100, 0.126, 0.125, 0.100, 0.090, 0.088))
_PARABOLIC_75 = ((0.9, 0.95, 1.0, 1.05, 1.1, 1.2, 1.4, 1.7),
                 (0, 0.023, 0.073, 0.098, 0.107, 0.106, 0.089, 0.082))
_PARABOLIC_100 = ((0.95, 0.975, 1.0, 1.05, 1.1, 1.2, 1.4, 1.7),
                  (0, 0.016, 0.041, 0.092, 0.109, 0.119, 0.113, 0.108))


def _ogive_drag(param, sin_phi):
    """(Mach, drag) of conical and ogive noses from Mach 1 up; param 0 is a cone."""
    near = np.linspace(1.0, 1.3, 16)
    u = (near - 1.0) / 0.3
    start, end = sin_phi, 2.1 * sin_phi**2 + 0.5 * sin_phi / math.sqrt(1.3**2 - 1)
    start_slope, end_slope = 4 / 2.4 * (1 - 0.5 * sin_phi), -1.1341 * sin_phi
    curve = ((2 * u**3 - 3 * u**2 + 1) * start + (u**3 - 2 * u**2 + u) * 0.3 * start_slope
             + (3 * u**2 - 2 * u**3) * end + (u**3 - u**2) * 0.3 * end_slope)
    far = np.linspace(1.32, 5.0, 185)
    tail = 2.1 * sin_phi**2 + 0.5 * sin_phi / np.sqrt(far**2 - 1)
    factor = 0.72 * (param - 0.5) ** 2 + 0.82
    return np.concatenate([near, far]), factor * np.concatenate([curve, tail])


def _between(knots, curves, param):
    """The curve for a shape parameter lying between two measured shapes."""
    i = int(np.clip(np.searchsorted(knots, param, side="right") - 1, 0, len(knots) - 2))
    w = min(max((param - knots[i]) / (knots[i + 1] - knots[i]), 0.0), 1.0)
    (x0, y0), (x1, y1) = curves[i], curves[i + 1]
    x = np.union1d(x0, x1)
    return x, (1 - w) * np.interp(x, x0, y0) + w * np.interp(x, x1, y1)


def nose_pressure_drag(shape, param, fineness, sin_joint):
    """(Mach, drag) points of a nose cone or shoulder, referred to its own frontal area.

    fineness is length over the change of diameter; sin_joint the sine of the surface angle at
    the aft end.
    """
    sin_cone = 1 / math.sqrt(1 + 4 * fineness**2)  # a cone of the same length and diameters
    if shape == "conical":
        x, y = _ogive_drag(0.0, sin_joint)
    elif shape in ("ellipsoid", "power", "parabolic", "haack"):
        if shape == "ellipsoid":
            x, y = (np.array(v, dtype=float) for v in _ELLIPSOID)
        elif shape == "power":
            m = np.arange(60) * 0.05
            curves = ((m, stagnation_cd(m)), _POWER_25, _POWER_50, _POWER_75, _ogive_drag(0.0, sin_cone))
            x, y = _between((0.0, 0.25, 0.5, 0.75, 1.0), curves, param)
        elif shape == "parabolic":
            curves = (_ogive_drag(0.0, sin_cone), _PARABOLIC_50, _PARABOLIC_75, _PARABOLIC_100)
            x, y = _between((0.0, 0.5, 0.75, 1.0), curves, param)
        else:
            x, y = _between((0.0, 1 / 3), (_VON_KARMAN, _LV_HAACK), param)
        face = stagnation_cd(x)  # carry the fineness 3 measurements over to this fineness
        y = face * (y / face) ** (math.log(fineness + 1) / math.log(4))
    else:
        x, y = _ogive_drag(param, sin_cone)

    first, value = x[0], y[0]
    if first > 0 and value >= 0.001:  # carry the curve down to Mach 0
        still = 0.8 * sin_joint**2
        slope = (np.interp(first + 0.01, x, y) - value) / 0.01
        if still < value - 0.01 and slope > 0.01:
            power = first * slope / (value - still)
            m = np.arange(0, first - 1e-9, 0.05)
            x = np.concatenate([m, x])
            y = np.concatenate([still + (value - still) * (m / first) ** power, y])
    return x, y


def body_pressure_drag(segments, ref_area, mach):
    """Pressure drag coefficient of every change of body radius, at the Mach numbers given."""
    total = np.zeros_like(mach)
    for seg in segments:
        fore, aft = seg.fore_radius, seg.aft_radius
        if abs(aft - fore) < 1e-9:
            continue
        area = math.pi * abs(aft**2 - fore**2) / ref_area
        if seg.length < 0.001:  # a flat step
            cd = stagnation_cd(mach) if aft > fore else base_cd(mach)
        elif aft < fore:  # boattail: the shorter it is, the more of a base it acts as
            fineness = seg.length / (2 * (fore - aft))
            cd = base_cd(mach) * min(max((3 - fineness) / 2, 0.0), 1.0)
        else:
            rise = aft - seg.radius_at(seg.x + 0.99 * seg.length)
            tangent = seg.shape == "ogive" and seg.param == 1.0
            sin_joint = 0.0 if tangent else rise / math.hypot(rise, 0.01 * seg.length)
            cd = np.interp(mach, *nose_pressure_drag(seg.shape, seg.param,
                                                     seg.length / (2 * (aft - fore)), sin_joint))
        total = total + area * cd
    return total


def pressure_weight(mach):
    """0 below the blend range of body pressure drag, 1 above it, smooth between."""
    low, high = PRESSURE_BLEND
    t = np.clip((mach - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)
