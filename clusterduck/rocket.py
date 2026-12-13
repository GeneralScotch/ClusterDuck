"""Plain data model of a rocket: body segments, fins, masses and motor positions.

Axial stations are measured in metres aft of the nose tip. y and z are the
transverse offsets from the rocket centreline.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import numpy as np

DEFAULT_ROUGHNESS = 60e-6  # m, OpenRocket's "normal" finish (ordinary paint)


@dataclass
class MassItem:
    name: str
    mass: float
    x: float
    y: float = 0.0
    z: float = 0.0
    i_axial: float = 0.0  # moment of inertia about its own centre, roll axis
    i_trans: float = 0.0  # moment of inertia about its own centre, pitch/yaw axis
    stage: int = 0  # 0 is the top stage; a higher number is further down the stack


def combine(items, name="total"):
    """Merge mass items into a single equivalent item."""
    mass = sum(i.mass for i in items)
    if mass <= 0:
        return MassItem(name, 0.0, 0.0)
    x = sum(i.mass * i.x for i in items) / mass
    y = sum(i.mass * i.y for i in items) / mass
    z = sum(i.mass * i.z for i in items) / mass
    i_axial = sum(i.i_axial + i.mass * ((i.y - y) ** 2 + (i.z - z) ** 2) for i in items)
    i_trans = sum(
        i.i_trans + i.mass * ((i.x - x) ** 2 + 0.5 * ((i.y - y) ** 2 + (i.z - z) ** 2))
        for i in items
    )
    return MassItem(name, mass, x, y, z, i_axial, i_trans)


def _shape_function(shape, param, fineness):
    """Normalised profile: u in [0, 1] -> radius fraction in [0, 1]."""
    if shape == "conical":
        return lambda u: u
    if shape == "ellipsoid":
        return lambda u: np.sqrt(np.clip(1 - (1 - u) ** 2, 0, 1))
    if shape == "power":
        n = param if param > 0.01 else 0.01
        return lambda u: np.power(u, n)
    if shape == "parabolic":
        k = min(max(param, 0.0), 1.0)
        return lambda u: (2 * u - k * u * u) / (2 - k)
    if shape == "haack":
        c = max(param, 0.0)

        def haack(u):
            theta = np.arccos(np.clip(1 - 2 * u, -1, 1))
            inner = theta - np.sin(2 * theta) / 2 + c * np.sin(theta) ** 3
            return np.sqrt(np.clip(inner, 0, None) / math.pi)

        return haack
    # Ogive: blend between a cone (parameter 0) and a tangent ogive (parameter 1).
    length = max(fineness, 1.0)
    rho = (1 + length * length) / 2.0
    k = min(max(param, 0.0), 1.0)

    def ogive(u):
        tangent = np.sqrt(np.clip(rho * rho - (length * (1 - u)) ** 2, 0, None)) + 1 - rho
        return (1 - k) * u + k * np.clip(tangent, 0, 1)

    return ogive


def make_profile(shape, param, length, r_fore, r_aft, n=200):
    """Outer radius along a nose cone, body tube or transition."""
    xs = np.linspace(0.0, length, n + 1)
    delta = r_aft - r_fore
    if abs(delta) < 1e-9 or length <= 0:
        return xs, np.full_like(xs, r_aft)
    fn = _shape_function(shape, param, length / abs(delta))
    u = xs / length
    if delta > 0:
        rs = r_fore + delta * fn(u)
    else:
        rs = r_aft - delta * fn(1 - u)
    return xs, rs


@dataclass
class BodySegment:
    kind: str
    name: str
    x: float
    length: float
    xs: np.ndarray
    rs: np.ndarray
    thickness: float | None  # None means solid
    shape: str = "conical"  # of the profile, and its shape parameter
    param: float = 0.0
    roughness: float = DEFAULT_ROUGHNESS  # m, of the outside surface
    stage: int = 0
    chain: int = 0  # 0 is the body on the centreline; each copy of a booster or pod has its own
    y: float = 0.0  # where the axis of an off-centre body is, m
    z: float = 0.0

    @property
    def fore_radius(self):
        return float(self.rs[0])

    @property
    def aft_radius(self):
        return float(self.rs[-1])

    def _mid(self):
        dx = np.diff(self.xs)
        xm = 0.5 * (self.xs[1:] + self.xs[:-1])
        rm = 0.5 * (self.rs[1:] + self.rs[:-1])
        return dx, xm, rm

    @property
    def volume(self):
        dx, _, rm = self._mid()
        return float(np.sum(math.pi * rm * rm * dx))

    @property
    def planform_area(self):
        dx, _, rm = self._mid()
        return float(np.sum(2 * rm * dx))

    @property
    def planform_moment(self):
        """First moment of the side-view area about the nose tip."""
        dx, xm, rm = self._mid()
        return float(np.sum(2 * rm * dx * (self.x + xm)))

    @property
    def wetted_area(self):
        dx = np.diff(self.xs)
        dr = np.diff(self.rs)
        rm = 0.5 * (self.rs[1:] + self.rs[:-1])
        return float(np.sum(2 * math.pi * rm * np.hypot(dx, dr)))

    def radius_at(self, x_abs):
        return float(np.interp(x_abs - self.x, self.xs, self.rs))


@dataclass
class FinSet:
    name: str
    count: int
    angle: float  # radians, position of the first fin
    cant: float  # radians
    thickness: float
    cross_section: str
    x_root: float  # station of the root leading edge
    root_chord: float
    body_radius: float
    points: np.ndarray  # planform outline: (aft of root leading edge, outward from body)
    roughness: float = DEFAULT_ROUGHNESS  # m
    # trapezoidal fins only (None otherwise): tip chord and how far aft the tip leading edge is
    tip_chord: float | None = None
    sweep_length: float | None = None
    # the body segment the fins are attached to, for the fin-body interference
    parent: BodySegment | None = field(default=None, repr=False, compare=False)
    stage: int = 0
    y: float = 0.0  # where the axis of the body the fins are on is, for a booster or pod
    z: float = 0.0

    def __post_init__(self):
        pts = np.asarray(self.points, dtype=float)
        self.points = pts
        span = float(pts[:, 1].max())
        if span <= 0:
            raise ValueError(f"fin set '{self.name}' has no span")
        n = 400
        dy = span / n
        ys = (np.arange(n) + 0.5) * dy
        chord = np.zeros(n)
        lead = np.zeros(n)
        trail = np.zeros(n)
        mid = np.zeros(n)
        a = pts
        b = np.roll(pts, -1, axis=0)
        for k, y in enumerate(ys):
            cross = (a[:, 1] <= y) != (b[:, 1] <= y)
            if not cross.any():
                continue
            t = (y - a[cross, 1]) / (b[cross, 1] - a[cross, 1])
            hits = np.sort(a[cross, 0] + t * (b[cross, 0] - a[cross, 0]))
            hits = hits[: len(hits) // 2 * 2]
            if len(hits) == 0:
                continue
            widths = hits[1::2] - hits[0::2]
            chord[k] = widths.sum()
            lead[k] = hits[0]
            trail[k] = hits[-1]
            if chord[k] > 0:
                mid[k] = np.sum(widths * 0.5 * (hits[1::2] + hits[0::2])) / chord[k]
        area = float(chord.sum() * dy)
        if area <= 0:
            raise ValueError(f"fin set '{self.name}' has no area")
        self.span = span
        self.area = area
        self.mac = float(np.sum(chord**2) * dy / area)
        x_le_mac = float(np.sum(lead * chord) * dy / area)
        self.y_mac = float(np.sum(ys * chord) * dy / area)
        self.x_centroid = float(np.sum(mid * chord) * dy / area)
        self.x_cp = self.x_root + x_le_mac + 0.25 * self.mac
        used = chord > 0
        self.cos_midchord = _sweep_cosine(ys[used], 0.5 * (lead + trail)[used], chord[used])
        self.cos_leading = _sweep_cosine(ys[used], lead[used], chord[used])


def _sweep_cosine(y, x, weight):
    w = weight / weight.sum()
    y0 = np.sum(w * y)
    x0 = np.sum(w * x)
    var = np.sum(w * (y - y0) ** 2)
    if var <= 0:
        return 1.0
    slope = np.sum(w * (y - y0) * (x - x0)) / var
    return float(1.0 / math.sqrt(1.0 + slope * slope))


@dataclass
class MotorRef:
    designation: str
    manufacturer: str = ""
    diameter: float = 0.0
    length: float = 0.0
    digest: str = ""  # identifies the exact thrust curve OpenRocket used


@dataclass
class MotorSlot:
    mount_name: str
    y: float
    z: float
    x_nozzle: float  # station of the aft end of the motor, before its length is known
    mount_radius: float
    motor: MotorRef
    ignition_event: str
    ignition_delay: float
    ejection_delay: float | None = None  # s after burnout; None = plugged (no charge)
    stage: int = 0


# OpenRocket's deployment events that a one-body flight can fly
DEPLOY_EVENTS = ("ejection", "apogee", "altitude", "launch", "lowerstageseparation", "never")


@dataclass
class RailButton:
    """What a rail button's drag depends on, as OpenRocket has it. Metres."""
    x: float  # station of the button, from the nose tip
    height: float  # off the body
    outer_diameter: float
    inner_diameter: float
    inner_height: float  # of the waist, between the base and the flange
    stage: int = 0


@dataclass
class LaunchLug:
    """A tube on the side of the body, with air flowing through it. Metres."""
    length: float
    inner_radius: float
    outer_radius: float
    roughness: float
    stage: int = 0


@dataclass
class RecoveryDevice:
    """A parachute or streamer, as OpenRocket's RecoveryDevice and DeploymentConfiguration."""
    name: str
    kind: str  # "parachute" or "streamer"
    area: float  # m^2
    cd: float
    cd_auto: bool
    deploy_event: str  # one of DEPLOY_EVENTS
    deploy_altitude: float = 200.0  # m above the launch site, crossed going down
    deploy_delay: float = 0.0  # s after the event
    id: str = ""
    stage: int = 0

    @property
    def cda(self):
        return self.cd * self.area


# OpenRocket's events that separate a stage from the one above it
SEPARATION_EVENTS = ("launch", "ignition", "burnout", "ejection", "upperignition",
                     "altitudeascending", "apogee", "altitudedescending", "never")


@dataclass
class Stage:
    """One stage, numbered as OpenRocket numbers them: down the tree of the design, so a set of
    boosters on a stage comes right after it. 0 is the sustainer. Its separation settings say
    when it leaves; stage 0 has none. Separating a stage lets go of it and every stage that
    hangs from it (the stages below it in line and the boosters on them), but not a booster
    set beside it on the same stage: each side booster leaves on its own."""
    name: str
    number: int
    separation: str = "never"  # one of SEPARATION_EVENTS
    separation_altitude: float = 200.0  # m above the launch site
    separation_delay: float = 0.0  # s after the event
    parent: int | None = None  # the stage it hangs from: the one above it, or the one it is on
    launch: bool = True  # lit from the pad: the lowest stage in line, and every booster
    copies: int = 1  # booster sets: how many are fitted, each its own set of parts
    booster: bool = False  # beside another stage rather than below it

    @property
    def label(self):
        return f"{self.name} (x{self.copies})" if self.copies > 1 else self.name


@dataclass
class Rocket:
    name: str
    segments: list = field(default_factory=list)
    fins: list = field(default_factory=list)
    mass_items: list = field(default_factory=list)
    slots: list = field(default_factory=list)
    guides: list = field(default_factory=list)  # station of the aft end of each lug / rail button
    buttons: list = field(default_factory=list)  # RailButton, for their drag
    lugs: list = field(default_factory=list)  # LaunchLug, for their drag
    configs: list = field(default_factory=list)  # (config id, name, is default)
    config_id: str = ""
    config_name: str = ""
    conditions: dict = field(default_factory=dict)  # launch conditions from a saved simulation
    saved_launch_mass: float | None = None
    saved_launch_cg: float | None = None
    nose_shape: str = "ogive"
    recovery: list = field(default_factory=list)  # RecoveryDevice
    recovery_speed_warning: float = 20.0  # m/s, OpenRocket's high-speed deployment warning
    saved_flight: dict = field(default_factory=dict)  # events and landing of the saved simulation
    warnings: list = field(default_factory=list)
    stages: list = field(default_factory=list)  # Stage, top first; empty means one stage

    @property
    def n_stages(self):
        return max(len(self.stages), 1)

    def upper(self, count):
        """The rocket that is left when only the top `count` stages are still attached."""
        return self.only(range(count))

    def only(self, numbers):
        """The rocket made of just these stages (any of them, such as the sustainer, the core
        and one of two side boosters after the other has left)."""
        numbers = set(numbers)
        keep = lambda items: [i for i in items if i.stage in numbers]  # noqa: E731
        return replace(self, segments=keep(self.segments), fins=keep(self.fins),
                       mass_items=keep(self.mass_items), slots=keep(self.slots),
                       recovery=keep(self.recovery), buttons=keep(self.buttons),
                       lugs=keep(self.lugs),
                       stages=[s for i, s in enumerate(self.stages) if i in numbers],
                       warnings=list(self.warnings))

    @property
    def length(self):
        return max((s.x + s.length for s in self.segments), default=0.0)

    @property
    def radius(self):
        """Largest radius of the body on the centreline, which the coefficients refer to."""
        axial = [float(s.rs.max()) for s in self.segments if s.chain == 0]
        return max(axial, default=max((float(s.rs.max()) for s in self.segments), default=0.0))

    @property
    def base_radius(self):
        """Radius of the tail of the body on the centreline."""
        axial = [s for s in self.segments if s.chain == 0]
        return axial[-1].aft_radius if axial else (self.segments[-1].aft_radius if self.segments else 0.0)

    @property
    def base_area(self):
        """Area of every body's base, each behind its own wake: the body on the centreline and
        each booster or pod."""
        last = {}
        for seg in self.segments:
            last[seg.chain] = seg
        return sum(math.pi * seg.aft_radius**2 for seg in last.values())
