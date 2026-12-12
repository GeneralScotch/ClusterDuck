"""What the animation draws, worked out from a saved animation: the rocket built from its design,
where every part of it is at any moment, the cameras, and the things to draw in a frame.

Nothing here touches the screen: gui/gl.py draws what this makes.  World axes are the
simulation's: x east, y north, z up, in m from the pad.  Rocket meshes are in body axes, as
animation.py has them: a part at station s aft of the nose and (y, z) off the axis is at
(-s, y, z), so x points forward.

A stage that is tumbling, under a canopy or on the ground has no attitude in the simulation: the
attitude drawn for it is only for show.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import plume
from .animation import ABOARD, CANOPY, ENDED, FLYING, LANDED, NOSE_FIRST, RAIL, TUMBLING

STAGE_COLOURS = ((212, 63, 53), (47, 111, 196), (237, 142, 32), (64, 153, 82), (140, 86, 182),
                 (24, 150, 160), (190, 160, 30), (120, 124, 134))
CANOPY_COLOURS = ((232, 96, 28), (205, 40, 52), (40, 108, 190), (232, 176, 24))
WHITE = (233, 233, 229)
GHOST_REACH = 10.0    # body lengths: a camera frames the ghost too while it is this near
GHOST = (125, 175, 255, 105)   # the simulated flight beside a logged one: pale blue, see-through
GREY = (188, 190, 194)
DARK = (74, 76, 82)
SOOT = (32, 32, 34)
TUMBLE_RATE = 4.0   # rad/s, for show
SWING = {CANOPY: 1.2, LANDED: 0.6, NOSE_FIRST: 0.3}  # s to swing into a new attitude
OPENING = 0.7       # s for a canopy to fill
SMOKE_LIFE = 7.0    # s a puff of smoke lasts
SMOKE_STEP = 0.04   # s between puffs
FOV = 40.0          # deg, up and down
SUN = tuple(np.array([0.35, -0.5, 0.8]) / np.linalg.norm([0.35, -0.5, 0.8]))  # towards the sun


# --- turning and projecting ------------------------------------------------

def rotation(q):
    """Body to world matrix of a quaternion (w, x, y, z), as flight.py has it."""
    w, x, y, z = np.asarray(q, float) / np.linalg.norm(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                     [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                     [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


def axis_angle(axis, angle):
    """The turn through angle (rad) about axis."""
    x, y, z = np.asarray(axis, float) / np.linalg.norm(axis)
    k = np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    return np.eye(3) + math.sin(angle) * k + (1 - math.cos(angle)) * (k @ k)


def align(attitude, direction):
    """attitude turned the shortest way until its x axis points along direction."""
    b = np.asarray(direction, float)
    length = np.linalg.norm(b)
    if not length > 1e-9:  # also when there is no direction
        return attitude
    a, b = attitude[:, 0], b / length
    axis = np.cross(a, b)
    sine, cosine = np.linalg.norm(axis), float(a @ b)
    if sine < 1e-9:
        return attitude if cosine > 0 else axis_angle(attitude[:, 1], math.pi) @ attitude
    return axis_angle(axis, math.atan2(sine, cosine)) @ attitude


def between(first, second, part):
    """The attitude that part of the way from first to second."""
    turn = second @ first.T
    angle = math.acos(float(np.clip((np.trace(turn) - 1) / 2, -1, 1)))
    if angle < 1e-6:
        return second
    axis = np.array([turn[2, 1] - turn[1, 2], turn[0, 2] - turn[2, 0], turn[1, 0] - turn[0, 1]])
    if np.linalg.norm(axis) < 1e-6:  # half a turn: the axis is what it leaves unmoved
        values, vectors = np.linalg.eig(turn)
        axis = np.real(vectors[:, np.argmin(np.abs(values - 1))])
    return axis_angle(axis, angle * part) @ first


def placed(attitude, origin, scale=(1.0, 1.0, 1.0)):
    """The 4 x 4 matrix that stretches, turns and then moves a mesh."""
    matrix = np.eye(4)
    matrix[:3, :3] = attitude * np.asarray(scale, float)
    matrix[:3, 3] = origin
    return matrix


def perspective(fov, aspect, near, far):
    f = 1 / math.tan(math.radians(fov) / 2)
    return np.array([[f / aspect, 0, 0, 0], [0, f, 0, 0],
                     [0, 0, (far + near) / (near - far), 2 * far * near / (near - far)],
                     [0, 0, -1, 0]], float)


def look_at(eye, target):
    """The view matrix of a camera at eye looking at target, with z up."""
    forward = np.asarray(target, float) - eye
    forward /= np.linalg.norm(forward) or 1.0
    right = np.cross(forward, (0.0, 0.0, 1.0))
    if np.linalg.norm(right) < 1e-6:  # straight up or down: north is then up the screen
        right = np.array([1.0, 0.0, 0.0])
    right /= np.linalg.norm(right)
    matrix = np.eye(4)
    matrix[0, :3], matrix[1, :3], matrix[2, :3] = right, np.cross(right, forward), -forward
    matrix[:3, 3] = -matrix[:3, :3] @ np.asarray(eye, float)
    return matrix


def project(points, matrix, width, height):
    """Pixels (x right, y down) of world points; NaN for those behind the camera."""
    points = np.asarray(points, float).reshape(-1, 3)
    clip = np.c_[points, np.ones(len(points))] @ matrix.T
    with np.errstate(invalid="ignore", divide="ignore"):
        flat = clip[:, :2] / clip[:, 3:4]
    flat[clip[:, 3] <= 0] = np.nan
    return np.c_[(flat[:, 0] + 1) / 2 * width, (1 - flat[:, 1]) / 2 * height]


# --- meshes ----------------------------------------------------------------

@dataclass
class Mesh:
    vertices: np.ndarray   # (n, 3) float32
    normals: np.ndarray    # (n, 3) float32
    colours: np.ndarray    # (n, 4) uint8
    triangles: np.ndarray  # (m, 3) uint32

    def bounds(self):
        """Lowest and highest corner, or None if there is nothing."""
        if not len(self.vertices):
            return None
        return self.vertices.min(axis=0), self.vertices.max(axis=0)


def mesh(vertices, normals, triangles, colour):
    """A mesh of one colour, (r, g, b) or (r, g, b, opacity)."""
    vertices = np.array(vertices, np.float32).reshape(-1, 3)
    colours = np.empty((len(vertices), 4), np.uint8)
    colours[:] = colour if len(colour) == 4 else (*colour, 255)
    return Mesh(vertices, np.array(normals, np.float32).reshape(-1, 3), colours,
                np.array(triangles, np.uint32).reshape(-1, 3))


def recoloured(part, colour):
    """A mesh with the same shape in one colour, (r, g, b, opacity)."""
    colours = np.empty((len(part.vertices), 4), np.uint8)
    colours[:] = colour
    return Mesh(part.vertices, part.normals, colours, part.triangles)


def join(meshes):
    meshes = [m for m in meshes if len(m.vertices)]
    if not meshes:
        return mesh([], [], [], (0, 0, 0))
    starts = np.cumsum([0] + [len(m.vertices) for m in meshes[:-1]])
    return Mesh(np.concatenate([m.vertices for m in meshes]),
                np.concatenate([m.normals for m in meshes]),
                np.concatenate([m.colours for m in meshes]),
                np.concatenate([m.triangles + np.uint32(s) for m, s in zip(meshes, starts)]))


def _grid(rows, columns):
    """The triangles of a sheet of rows x columns vertices."""
    index = np.arange(rows * columns).reshape(rows, columns)
    a, b = index[:-1, :-1].ravel(), index[:-1, 1:].ravel()
    c, d = index[1:, :-1].ravel(), index[1:, 1:].ravel()
    return np.stack([a, c, b, b, c, d], axis=1).reshape(-1, 3)


def revolve(stations, radii, y, z, sides, colour):
    """A surface of revolution about the line through (y, z) along the body."""
    s, r = np.asarray(stations, float), np.asarray(radii, float)
    around = np.linspace(0.0, 2 * math.pi, sides + 1)
    cos, sin = np.cos(around), np.sin(around)
    slope = np.gradient(r, s) if np.ptp(s) > 0 else np.zeros_like(r)
    points = np.empty((len(s), sides + 1, 3))
    points[..., 0] = -s[:, None]
    points[..., 1] = y + r[:, None] * cos
    points[..., 2] = z + r[:, None] * sin
    normals = np.empty_like(points)
    normals[..., 0], normals[..., 1], normals[..., 2] = slope[:, None], cos, sin
    normals /= np.linalg.norm(normals, axis=-1, keepdims=True)
    return mesh(points, normals, _grid(len(s), sides + 1), colour)


def disc(station, radius, y, z, sides, forward, colour):
    """A flat end, facing the nose if forward."""
    around = np.linspace(0.0, 2 * math.pi, sides + 1)
    points = np.empty((sides + 2, 3))
    points[0] = -station, y, z
    points[1:] = np.c_[np.full(sides + 1, -station), y + radius * np.cos(around),
                       z + radius * np.sin(around)]
    triangles = [(0, i, i + 1) for i in range(1, sides + 1)]
    return mesh(points, np.tile((1.0 if forward else -1.0, 0, 0), (len(points), 1)), triangles,
                colour)


def box(start, end, half, colour):
    """A square bar from start to end, 2 * half across."""
    start, end = np.asarray(start, float), np.asarray(end, float)
    along = end - start
    along /= np.linalg.norm(along) or 1.0
    u = np.cross(along, (1.0, 0.0, 0.0) if abs(along[0]) < 0.9 else (0.0, 1.0, 0.0))
    u /= np.linalg.norm(u)
    v = np.cross(along, u)
    corners = [u + v, v - u, -u - v, u - v]
    low = [start + half * c for c in corners]
    high = [end + half * c for c in corners]
    faces = [(low[i], low[(i + 1) % 4], high[(i + 1) % 4], high[i]) for i in range(4)]
    faces += [(low[0], low[1], low[2], low[3]), (high[0], high[1], high[2], high[3])]
    points, normals, triangles = [], [], []
    for face in faces:
        normal = np.cross(face[1] - face[0], face[2] - face[0])
        normal /= np.linalg.norm(normal) or 1.0
        n = len(points)
        points += face
        normals += [normal] * 4
        triangles += [(n, n + 1, n + 2), (n, n + 2, n + 3)]
    return mesh(points, normals, triangles, colour)


def triangulate(points):
    """Index triples covering a simple polygon given as (n, 2) corners, by clipping ears."""
    p = np.asarray(points, float)
    left = list(range(len(p)))
    if np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]) < 0:
        left.reverse()

    def cross(a, b, c):
        return ((p[b, 0] - p[a, 0]) * (p[c, 1] - p[a, 1])
                - (p[b, 1] - p[a, 1]) * (p[c, 0] - p[a, 0]))

    found = []
    while len(left) > 2:
        for i, b in enumerate(left):
            a, c = left[i - 1], left[(i + 1) % len(left)]
            turn = cross(a, b, c)
            if abs(turn) < 1e-12:  # three in a line, or the same corner twice
                del left[i]
                break
            if turn > 0 and not any(
                    cross(a, b, q) > 0 and cross(b, c, q) > 0 and cross(c, a, q) > 0
                    for q in left if q not in (a, b, c)):
                found.append((a, b, c))
                del left[i]
                break
        else:
            break  # the outline crosses itself: draw what there is
    return found


def _fins(fins, colour):
    outline = np.asarray(fins.points, float)
    if len(outline) > 1 and np.allclose(outline[0], outline[-1]):
        outline = outline[:-1]
    triangles = triangulate(outline)
    half = max(fins.thickness, 0.001) / 2
    parts = []
    for i in range(fins.count):
        angle = fins.angle + 2 * math.pi * i / fins.count
        out = np.array([0.0, math.cos(angle), math.sin(angle)])
        side = np.array([0.0, -math.sin(angle), math.cos(angle)])
        flat = (np.array([-fins.x_root, fins.y, fins.z]) + np.outer(-outline[:, 0], (1, 0, 0))
                + np.outer(fins.body_radius + outline[:, 1], out))
        for sign in (1, -1):
            parts.append(mesh(flat + sign * half * side, np.tile(sign * side, (len(flat), 1)),
                              triangles, colour))
        points, normals, edges = [], [], []
        for a, b in zip(flat, np.roll(flat, -1, axis=0)):
            normal = np.cross(b - a, side)
            normal /= np.linalg.norm(normal) or 1.0
            n = len(points)
            points += [a + half * side, b + half * side, b - half * side, a - half * side]
            normals += [normal] * 4
            edges += [(n, n + 1, n + 2), (n, n + 2, n + 3)]
        parts.append(mesh(points, normals, edges, colour))
    return parts


def _segment(segment, sides, accent):
    """A nose cone, body tube or transition with its ends closed, which show once it is on
    its own."""
    colour = {"nosecone": accent, "bodytube": WHITE}.get(segment.kind, GREY)
    if np.ptp(segment.rs) < 1e-9:
        pick = [0, len(segment.xs) - 1]
    else:  # finer towards the fore end, where a nose cone curves most
        pick = np.unique(np.round((len(segment.xs) - 1) * np.linspace(0, 1, 28) ** 1.5)
                         .astype(int))
    stations, radii = segment.x + segment.xs[pick], segment.rs[pick]
    parts = [revolve(stations, radii, segment.y, segment.z, sides, colour)]
    for station, radius, forward in ((stations[0], radii[0], True),
                                     (stations[-1], radii[-1], False)):
        if radius > 1e-4:
            parts.append(disc(station, radius, segment.y, segment.z, sides, forward, DARK))
    radius = float(radii[-1])
    if segment.kind == "bodytube" and segment.length > 4 * radius > 0:  # a band in its colour
        start = segment.x + 0.7 * segment.length
        parts.append(revolve([start, start + min(0.08 * segment.length, 2 * radius)],
                             [1.008 * radius] * 2, segment.y, segment.z, sides, accent))
    return parts


def stage_meshes(vehicle, sides=24):
    """One mesh for each stage: its bodies, fins and motor nozzles."""
    rocket = vehicle.rocket
    meshes = []
    for stage in range(vehicle.n_stages):
        accent = STAGE_COLOURS[stage % len(STAGE_COLOURS)]
        parts = []
        for segment in rocket.segments:
            if segment.stage == stage:
                parts += _segment(segment, sides, accent)
        for fins in rocket.fins:
            if fins.stage == stage:
                parts += _fins(fins, tuple(int(0.75 * c) for c in accent))
        for j in np.flatnonzero(vehicle.motor_stage == stage):
            radius, station = float(vehicle.motor_radius[j]), float(vehicle.x_nozzle[j])
            y, z = float(vehicle.y[j]), float(vehicle.z[j])
            parts.append(revolve([station - 0.3 * radius, station + 0.6 * radius],
                                 [0.5 * radius, 0.85 * radius], y, z, max(sides // 2, 8), DARK))
            parts.append(disc(station + 0.6 * radius, 0.7 * radius, y, z, max(sides // 2, 8),
                              False, SOOT))
        meshes.append(join(parts))
    return meshes


def canopy_mesh(area, colour, gores=12, rings=6):
    """A parachute of this area as a dome with its rim on z = 0, in gores of two colours."""
    radius = math.sqrt(max(area, 1e-4) / math.pi)
    height, edge = 0.55 * radius, math.radians(75)
    down = np.linspace(0.0, edge, rings)
    reach = radius * np.sin(down) / math.sin(edge)
    lift = height * (np.cos(down) - math.cos(edge)) / (1 - math.cos(edge))
    parts = []
    for gore in range(gores):
        around = np.linspace(gore, gore + 1, 4) * 2 * math.pi / gores
        cos, sin = np.cos(around), np.sin(around)
        points = np.stack([np.outer(reach, cos), np.outer(reach, sin),
                           np.repeat(lift[:, None], len(around), axis=1)], axis=-1)
        normals = np.stack([np.outer(np.sin(down), cos), np.outer(np.sin(down), sin),
                            np.repeat(np.cos(down)[:, None], len(around), axis=1)], axis=-1)
        parts.append(mesh(points, normals, _grid(rings, len(around)),
                          colour if gore % 2 == 0 else WHITE))
    return join(parts)


def flame_mesh(sides=12):
    """An exhaust flame one long and one wide in radius, pointing aft from the origin."""
    around = np.linspace(0.0, 2 * math.pi, sides + 1)
    parts = []
    for scale, length, near, far in ((1.0, 1.0, (255, 150, 40, 190), (255, 70, 20, 0)),
                                     (0.55, 0.6, (255, 245, 190, 235), (255, 200, 60, 0))):
        ring = np.c_[np.zeros(sides + 1), scale * np.cos(around), scale * np.sin(around)]
        tip = np.tile((-length, 0.0, 0.0), (sides + 1, 1))
        cone = mesh(np.concatenate([ring, tip]), np.tile((0.0, 0.0, 1.0), (2 * sides + 2, 1)),
                    _grid(2, sides + 1), near)
        cone.colours[sides + 1:] = far
        parts.append(cone)
    return join(parts)


# --- the flight at any moment ----------------------------------------------

@dataclass
class Pose:
    body: int             # 0 the rocket, k what left at separation k
    state: int            # as in animation.py
    origin: np.ndarray    # where the body's (0, 0, 0), the tip of the nose, is drawn
    attitude: np.ndarray  # body to world
    position: np.ndarray  # its centre of gravity, as simulated
    centre: np.ndarray    # the middle of its parts as drawn
    size: float           # their longest side, m
    width: float          # half their width, m
    members: list         # stage numbers
    opened: list          # (device number, seconds since it opened)
    thrust: dict          # motor number -> N


class Playback:
    """The saved flight at any moment."""

    def __init__(self, animation, boxes):
        """boxes: the (lowest, highest) corner of each stage's mesh, or None."""
        a = self.a = animation
        self.boxes = boxes
        self.t = np.asarray(a.t, float)
        self.start, self.end = float(self.t[0]), float(self.t[-1])
        stages = a.meta["stages"]
        self.motor_stage = [m["stage"] for m in a.meta["motors"]]
        self.device_stage = [d["stage"] for d in a.meta["devices"]]
        self.bodies = [0] + [k for k in range(1, len(stages)) if a.drop_members[k - 1]]
        self.names = {k: stages[k]["name"] for k in self.bodies}
        if len(stages) == 1:
            self.names[0] = "Rocket"
        # The simulation starts with the centre of gravity at the pad's height, which would bury
        # the tail: the rocket is drawn raised by that much while it is near the pad.
        low = self.box(self.members(0, self.start))[0][0]
        tail = float(a.origin[0][2]) + rotation(a.quat[0])[2, 0] * low
        self.raised = max(-tail, 0.0)
        self.left, self.spans, self.opened, self.entry = {}, {}, {}, {}
        for k in self.bodies:
            states = a.state if k == 0 else a.drop_state[k - 1]
            there = np.flatnonzero(states != ABOARD)
            first = int(there[0]) if len(there) else 0
            changes = np.r_[first, first + 1 + np.flatnonzero(np.diff(states[first:]))]
            self.left[k] = float(self.t[first])
            self.spans[k] = self.t[changes], states[changes]
            flags = a.deployed if k == 0 else a.drop_deployed[k - 1]
            self.opened[k] = {d: float(self.t[np.argmax(flags[:, d])])
                              for d in range(flags.shape[1]) if flags[:, d].any()}
            self.entry[k] = [rotation(a.quat[first]) if k == 0 else
                             align(rotation(a.drop_quat[k - 1]), a.drop_axis[k - 1][first])]
            for since in self.spans[k][0][1:]:  # the attitude it had just before each change
                self.entry[k].append(self.attitude(k, since - 1e-6))

    def _at(self, time):
        """The frames either side of time, and how far from the first to the second it is."""
        i = int(np.clip(np.searchsorted(self.t, time, side="right") - 1, 0, len(self.t) - 1))
        j = min(i + 1, len(self.t) - 1)
        span = self.t[j] - self.t[i]
        return i, j, 0.0 if span <= 0 else float(np.clip((time - self.t[i]) / span, 0.0, 1.0))

    @staticmethod
    def _value(array, i, j, f):
        first, second = np.asarray(array[i], float), np.asarray(array[j], float)
        if not np.isfinite(second).all():
            return first
        return first + (second - first) * f if np.isfinite(first).all() else second

    def exists(self, body, time):
        """Whether a body is on its own by then (the rocket always is)."""
        return body in self.left and time >= self.left[body] - 1e-9

    def span(self, body, time):
        """Which stretch of one state it is in, that state, and when it began."""
        starts, states = self.spans[body]
        n = max(int(np.searchsorted(starts, time, side="right")) - 1, 0)
        return n, int(states[n]), float(starts[n])

    def members(self, body, time):
        """The stages a body is made of."""
        bits = int(self.a.mask[self._at(time)[0]] if body == 0
                   else self.a.drop_members[body - 1])
        return [s for s in range(len(self.boxes)) if bits >> s & 1]

    def box(self, members):
        found = [self.boxes[s] for s in members if self.boxes[s] is not None]
        if not found:
            return np.zeros(3), np.zeros(3)
        return (np.min([low for low, _ in found], axis=0).astype(float),
                np.max([high for _, high in found], axis=0).astype(float))

    def attitude(self, body, time):
        n, state, since = self.span(body, time)
        entry = self.entry[body][n]
        i, j, f = self._at(time)
        if body == 0 and state in (RAIL, FLYING, NOSE_FIRST, ENDED):
            first, second = np.asarray(self.a.quat[i], float), np.asarray(self.a.quat[j], float)
            if first @ second < 0:
                second = -second
            if (self.a.state[i] == NOSE_FIRST) != (self.a.state[j] == NOSE_FIRST):
                second = first  # not half way between the attitude flown and the one assumed
            target = rotation(first + (second - first) * f)
        elif state in (FLYING, NOSE_FIRST):  # a stage that has left, pointing along its axis
            axis = self._value(self.a.drop_axis[body - 1], i, j, f)
            target = align(rotation(self.a.drop_quat[body - 1]), axis)
        elif state == TUMBLING:
            side = np.cross(entry[:, 0], (0.0, 0.0, 1.0))
            if np.linalg.norm(side) < 1e-3:
                side = np.array([1.0, 0.0, 0.0])
            target = axis_angle(side, TUMBLE_RATE * (time - since)) @ entry
        elif state == CANOPY:  # hanging nose up, swinging a little
            swing = (axis_angle((1, 0, 0), 0.12 * math.sin(1.7 * time + body))
                     @ axis_angle((0, 1, 0), 0.09 * math.sin(1.2 * time + 2 * body)))
            target = swing @ align(entry, (0.0, 0.0, 1.0))
        elif state == LANDED:  # lying down, the way it was facing
            flat = entry[:, 0] * (1.0, 1.0, 0.0)
            target = align(entry, flat if np.linalg.norm(flat) > 1e-3 else (1.0, 0.0, 0.0))
        else:
            return entry
        swing = SWING.get(state, 0.0)
        if n and time - since < swing:
            part = max(time - since, 0.0) / swing
            return between(entry, target, part * part * (3 - 2 * part))
        return target

    def pose(self, body, time):
        """Where a body is and what it is doing. It must exist by then."""
        a = self.a
        i, j, f = self._at(time)
        state = self.span(body, time)[1]
        turn = self.attitude(body, time)
        members = self.members(body, time)
        low, high = self.box(members)
        if body == 0:
            position = self._value(a.pos, i, j, f)
            cg = self._value(a.cg, i, j, f)
            flags, thrust = a.deployed[i], self._value(a.thrust, i, j, f)
        else:
            position = self._value(a.drop_pos[body - 1], i, j, f)
            cg = np.asarray(a.drop_cg[body - 1], float)
            flags, thrust = a.drop_deployed[body - 1][i], ()
        width = max(float(np.abs(np.r_[low[1:] - cg[1:], high[1:] - cg[1:]]).max()), 0.01)
        if body == 0 and state in (RAIL, FLYING, ENDED):
            origin = self._value(a.origin, i, j, f)
            origin[2] += self.raised * max(0.0, 1.0 - position[2] / 30.0)
        else:  # about its centre of gravity; on the ground it lies on the surface
            held = position + (0.0, 0.0, width if state == LANDED else 0.0)
            origin = held - turn @ (cg * (-1.0, 1.0, 1.0))
        return Pose(
            body, state, origin, turn, position, origin + turn @ ((low + high) / 2),
            float((high - low).max()), width, members,
            [(d, time - since) for d, since in sorted(self.opened[body].items())
             if flags[d] and self.device_stage[d] in members],
            {m: float(n) for m, n in enumerate(thrust)
             if n > 0.5 and self.motor_stage[m] in members})

    def telemetry(self, body, time):
        """The numbers shown for a body; before it leaves, those of the rocket it is part of."""
        if not self.exists(body, time):
            body = 0
        a = self.a
        i, j, f = self._at(time)
        pose = self.pose(body, time)
        if body == 0:
            velocity = self._value(a.vel, i, j, f)
            mach = float(self._value(a.mach, i, j, f))
        else:
            before, after = max(time - 0.1, self.left[body]), min(time + 0.1, self.end)
            first, second = (self._value(a.drop_pos[body - 1], *self._at(t))
                             for t in (before, after))
            velocity = (second - first) / max(after - before, 1e-6)
            mach = None
        if pose.state == LANDED:
            velocity, mach = np.zeros(3), None
        if pose.state == RAIL:
            phase = "On the rail"
        elif pose.state == FLYING or (pose.state == NOSE_FIRST and body == 0):
            phase = ("Powered flight" if pose.thrust else
                     "Coasting" if velocity[2] >= 0 else "Falling")
        elif pose.state == CANOPY:
            kinds = {a.meta["devices"][d]["kind"] for d, _ in pose.opened}
            phase = "Under streamer" if kinds == {"streamer"} else "Under parachute"
        else:
            phase = {NOSE_FIRST: "Coasting", TUMBLING: "Tumbling", LANDED: "Landed",
                     ENDED: "The simulation stops"}.get(pose.state, "")
        return {"name": self.names[body], "time": time, "altitude": float(pose.position[2]),
                "speed": float(np.linalg.norm(velocity)), "mach": mach, "phase": phase}

    def path(self, body, time, limit=1500):
        """Where its centre of gravity has been up to time, as (n, 3)."""
        if not self.exists(body, time):
            return np.empty((0, 3))
        array = self.a.pos if body == 0 else self.a.drop_pos[body - 1]
        first = int(np.searchsorted(self.t, self.left[body] - 1e-9))
        i, j, f = self._at(time)
        step = max((i + 1 - first) // limit, 1)
        points = np.vstack([array[first:i + 1:step], self._value(array, i, j, f)])
        return points[np.isfinite(points).all(axis=1)]

    def next_event(self, time):
        return min((e["t"] for e in self.a.events if time + 1e-3 < e["t"] <= self.end),
                   default=self.end)

    def previous_event(self, time):
        """The event before this one; a little slack, so that it can be stepped back from."""
        return max((e["t"] for e in self.a.events if e["t"] < time - 0.25), default=self.start)


# --- the cameras -----------------------------------------------------------

@dataclass
class View:
    mode: str = "follow"  # "follow" a body, watch it from the "pad", or the "overview"
    body: int = 0
    turn: float = 0.0     # deg round from where the camera starts
    tilt: float = 0.0     # deg up from where it starts
    zoom: float = 1.0     # above 1 is further away


@dataclass
class Camera:
    eye: np.ndarray
    target: np.ndarray
    fov: float
    near: float
    far: float


@dataclass
class Drawing:
    """The moving things of one frame."""

    solids: list   # (Mesh, 4 x 4 matrix), lit
    glows: list    # (Mesh, 4 x 4 matrix), see-through and bright
    lines: list    # (points (n, 3), (r, g, b, opacity), width, True for separate pairs)
    puffs: tuple   # (centres (n, 3), sizes (n,) m, opacities (n,) 0..1), and in High quality
    #                (colours (n, 3) uint8, turns (n,) rad, pictures (n,) 0..3) as well
    labels: list   # (point, text, (r, g, b))
    lights: list = field(default_factory=list)  # (point, (r, g, b) 0..1, reach m) of flames
    decals: list = field(default_factory=list)  # (point, radius m, (r, g, b, opacity) 0..1)
    additive: bool = False  # the glows give light: added to what is behind them
    ghosts: list = field(default_factory=list)  # (Mesh, 4 x 4 matrix), see-through and lit


class Scene:
    """Everything needed to draw an animation: made once, then asked frame by frame. physics:
    flames and smoke worked out from the exhaust's physics (plume.py), as High quality has them."""

    def __init__(self, animation, vehicle, sides=24, physics=False, ghost=None):
        """ghost: another animation of the same vehicle, drawn see-through beside this one."""
        self.animation = animation
        meta = animation.meta
        self.meshes = stage_meshes(vehicle, sides)
        self.playback = Playback(animation, [m.bounds() for m in self.meshes])
        self.ghost_animation = ghost
        self.ghost = self.ghost_meshes = None
        if ghost is not None:
            self.ghost = Playback(ghost, [m.bounds() for m in self.meshes])
            self.ghost_meshes = [recoloured(m, GHOST) for m in self.meshes]
        self.motors = meta["motors"]
        self.devices = meta["devices"]
        self.canopies = [None if d["kind"] == "streamer" else
                         canopy_mesh(d["area"], CANOPY_COLOURS[n % len(CANOPY_COLOURS)])
                         for n, d in enumerate(self.devices)]
        self.flame = flame_mesh()
        self.pad = self._pad(vehicle)
        self.length, self.diameter = float(vehicle.length), float(vehicle.diameter)
        self.exhaust = plume.Exhaust(animation, self.playback) if physics else None
        self.smoke = None if physics else self._smoke()
        points = np.vstack([np.zeros(3)] + [self.playback.path(k, self.playback.end)
                                            for k in self.playback.bodies]
                           + ([self.ghost.path(0, self.ghost.end)] if self.ghost else []))
        self.low, self.high = points.min(axis=0), points.max(axis=0)
        # the cameras start side on to the way the rocket drifts
        last = self.playback.path(0, self.playback.end)[-1]
        drift = math.degrees(math.atan2(last[0], last[1])) if math.hypot(*last[:2]) > 5 else 45.0
        self.side = drift + 90.0

    def _pad(self, vehicle):
        """The pad and the launch rail, alongside the rocket as it first stands."""
        a = self.animation
        first = self.playback.pose(0, self.playback.start)
        turn, along = first.attitude, first.attitude[:, 0]
        tail = first.origin + along * self.playback.box(first.members)[0][0]
        half = max(0.01, 0.07 * vehicle.diameter)
        start = tail + turn[:, 2] * (vehicle.diameter / 2 + half)
        rail = box(start - 0.05 * along, start + a.meta["rail"]["length"] * along, half, GREY)
        wide = max(0.3, 2.5 * vehicle.diameter)
        return join([rail, box((0.0, 0.0, -0.03), (0.0, 0.0, 0.0), wide, DARK)])

    def _smoke(self):
        """Where exhaust was left: times and points while anything on the rocket burns."""
        p = self.playback
        burning = np.asarray(self.animation.thrust).sum(axis=1) > 0.5
        times = np.arange(p.start, p.end, SMOKE_STEP)
        times = times[burning[np.clip(np.searchsorted(p.t, times, side="right") - 1, 0,
                                      len(p.t) - 1)]]
        points = []
        for time in times:
            pose = p.pose(0, time)
            points.append(pose.origin + pose.attitude @ (p.box(pose.members)[0][0], 0.0, 0.0))
        return times, np.array(points).reshape(-1, 3)

    def _chutes(self, pose):
        """Each open canopy or streamer of a body: (device, where, stretch, tied at)."""
        out, across = [], 0.0
        tied = pose.centre + (0.0, 0.0, pose.size / 2)
        order = sorted(pose.opened, key=lambda item: -self.devices[item[0]]["area"])
        for place, (device, age) in enumerate(order):
            radius = math.sqrt(max(self.devices[device]["area"], 1e-4) / math.pi)
            filled = min(0.15 + 0.85 * age / OPENING, 1.0)
            if pose.state == LANDED:  # fallen flat beside it
                where = np.array([pose.position[0] + (place + 1) * (1.2 * radius + pose.width),
                                  pose.position[1], 0.03])
                out.append((device, where, (1.0, 1.0, 0.08), tied))
                continue
            across += 1.6 * radius if place else 0.0
            height = (2.2 * radius + 0.3) * (0.4 + 0.6 * filled)
            out.append((device, tied + (across, 0.0, height), (filled,) * 3, tied))
        return out

    def camera(self, view, time, ground=None, ghost=True):
        """Where to look from. ground(east, north) is the height of the ground there. ghost:
        whether the ghost is drawn, so that a camera following the rocket keeps it in view."""
        p = self.playback
        floor = ground or (lambda east, north: 0.0)
        pose = p.pose(view.body if p.exists(view.body, time) else 0, time)
        target, size = pose.centre.copy(), max(pose.size, 0.3)
        if ghost and self.ghost is not None and view.mode != "overview" and view.body == 0:
            other = self.ghost.pose(0, time)           # between the two while they are near
            gap = float(np.linalg.norm(other.centre - target))
            if gap < GHOST_REACH * max(pose.size, other.size):
                target = (target + other.centre) / 2
                size = max(size, gap + 0.5 * (pose.size + other.size))
        if pose.state != LANDED:
            reach = max((where[2] - tied[2] + 0.5 * math.sqrt(self.devices[d]["area"])
                         for d, where, _, tied in self._chutes(pose)), default=0.0)
            if reach:  # keep the canopy in the picture
                target[2] += 0.45 * reach
                size = max(size, 1.2 * reach)
        if view.mode == "overview":
            target = (self.low + self.high) / 2
            reach = max(float(np.linalg.norm(self.high - self.low)) / 2, 40.0)
            distance = 1.18 * reach / math.sin(math.radians(FOV / 2)) * view.zoom
            eye = self._orbit(target, distance, self.side + view.turn, 11.0 + view.tilt)
            fov = FOV
        elif view.mode == "pad":
            away = max(20.0, 12.0 * self.length)
            eye = self._orbit(np.zeros(3), away, self.side + view.turn, 0.0)
            eye[2] = floor(eye[0], eye[1]) + max(1.7 + view.tilt / 3, 0.5)
            distance = float(np.linalg.norm(target - eye))
            fov = math.degrees(2 * math.atan(1.6 * size / max(distance, 1e-3)))
            fov = float(np.clip(fov * view.zoom, 0.5, 70.0))
        else:
            distance = max(2.4 * size, 1.2) * view.zoom
            eye = self._orbit(target, distance, self.side + view.turn, 8.0 + view.tilt)
            fov = FOV
        if view.mode != "pad":
            eye[2] = max(eye[2], floor(eye[0], eye[1]) + max(0.02 * distance, 0.3))
        near = float(np.clip(0.01 * distance, 0.05, 50.0))
        return Camera(eye, target, fov, near, max(80000.0, 30 * distance))

    @staticmethod
    def _orbit(target, distance, bearing, elevation):
        bearing = math.radians(bearing)
        elevation = math.radians(float(np.clip(elevation, -80.0, 88.0)))
        return target + distance * np.array([math.cos(elevation) * math.sin(bearing),
                                             math.cos(elevation) * math.cos(bearing),
                                             math.sin(elevation)])

    def draw(self, time, ground=None, trails=True, effects=True, labels=True, ghost=True,
             ghost_trails=True):
        """The things to draw at a moment; the switches each leave out only their own."""
        p = self.playback
        solids, glows, lines, names = [(self.pad, np.eye(4))], [], [], []
        rich = effects and self.exhaust is not None
        poses = []
        for k in p.bodies:
            if not p.exists(k, time):
                continue
            pose = p.pose(k, time)
            poses.append(pose)
            colour = STAGE_COLOURS[k % len(STAGE_COLOURS)]
            model = placed(pose.attitude, pose.origin)
            solids += [(self.meshes[s], model) for s in pose.members]
            if effects and not rich:
                glows += [self._flame(pose, motor, newtons, time)
                          for motor, newtons in pose.thrust.items()]
            for device, where, stretch, tied in self._chutes(pose):
                if self.canopies[device] is None:
                    solids.append((self._streamer(device, tied, stretch[0], time,
                                                  where if pose.state == LANDED else None),
                                   np.eye(4)))
                    continue
                solids.append((self.canopies[device], placed(np.eye(3), where, stretch)))
                if pose.state != LANDED:
                    radius = math.sqrt(self.devices[device]["area"] / math.pi) * stretch[0]
                    around = np.arange(8) * math.pi / 4
                    rim = where + np.c_[radius * np.cos(around), radius * np.sin(around),
                                        np.zeros(8)]
                    pairs = np.stack([rim, np.tile(tied, (8, 1))], axis=1).reshape(-1, 3)
                    lines.append((pairs, (225, 225, 225, 200), 1.0, True))
            if trails:
                path = p.path(k, time)
                if len(path) > 1:
                    lines.append((path, (*colour, 220), 2.0, False))
            if labels:
                said = "Rocket" if len(pose.members) > 1 and k == 0 else p.names[k]
                names.append((pose.centre + (0.0, 0.0, 0.6 * pose.size), said, colour))
        ghosts = []
        if self.ghost is not None and (ghost or ghost_trails):
            ghosts = self._ghosts(time, lines, ghost, ghost_trails)
        if not rich:
            return Drawing(solids, glows, lines, self._puffs(time) if effects else _NONE, names,
                           ghosts=ghosts)
        made = self.exhaust.frame(time, poses, ground)
        for vertices, colours, triangles in made.flames:
            glows.append((Mesh(vertices, np.zeros_like(vertices), colours, triangles), np.eye(4)))
        return Drawing(solids, glows, lines, made.puffs, names, made.lights, made.decals, True,
                       ghosts)

    def _ghosts(self, time, lines, bodies=True, trails=True):
        """The ghost's bodies as see-through solids (returned) and its paths (added to lines)."""
        g, solids = self.ghost, []
        for k in g.bodies:
            if not g.exists(k, time):
                continue
            if bodies:
                pose = g.pose(k, time)
                model = placed(pose.attitude, pose.origin)
                solids += [(self.ghost_meshes[s], model) for s in pose.members]
            path = g.path(k, time) if trails else ()
            if len(path) > 1:
                lines.append((path, (*GHOST[:3], 210), 2.0, False))
        return solids

    def _flame(self, pose, motor, newtons, time):
        spec = self.motors[motor]
        flicker = 1 + 0.2 * math.sin(91 * time + 7.3 * motor) * math.cos(53 * time + 3.1 * motor)
        length = float(np.clip(0.06 * math.sqrt(newtons), 0.15, 6.0)) * flicker
        radius = 1.15 * spec["radius"] * (0.9 + 0.1 * flicker)
        nozzle = (-(spec["x_nozzle"] + 0.6 * spec["radius"]), spec["y"], spec["z"])
        local = placed(np.eye(3), nozzle, (length, radius, radius))
        return self.flame, placed(pose.attitude, pose.origin) @ local

    def _streamer(self, device, tied, filled, time, flat=None):
        """A ribbon waving above what it slows, or lying on the ground."""
        width = math.sqrt(max(self.devices[device]["area"], 1e-4) / 10)
        along = np.linspace(0.0, 10 * width * filled, 24)
        wave = 0.8 * width * np.sin(along / width - 14 * time) * along / max(along[-1], 1e-6)
        if flat is None:
            middle = tied + np.c_[wave, np.zeros(len(along)), along]
        else:
            middle = flat + np.c_[along, wave, np.zeros(len(along))]
        points = np.stack([middle - (0.0, width / 2, 0.0), middle + (0.0, width / 2, 0.0)], axis=1)
        return mesh(points, np.tile((1.0, 0.0, 0.0), (2 * len(along), 1)),
                    _grid(len(along), 2), CANOPY_COLOURS[device % len(CANOPY_COLOURS)])

    def _puffs(self, time):
        times, points = self.smoke
        live = (times <= time) & (times > time - SMOKE_LIFE)
        age = time - times[live]
        centres = points[live] + np.outer(age, (0.0, 0.0, 0.25))
        sizes = max(self.diameter, 0.05) * (1.0 + 3.0 * age)
        return centres, np.minimum(sizes, 6.0), 0.4 * (1 - age / SMOKE_LIFE) ** 2


_NONE = (np.empty((0, 3)), np.empty(0), np.empty(0))
