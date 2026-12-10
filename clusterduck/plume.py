"""Flames and smoke worked out from the physics of a rocket's exhaust, for the High quality of the
3D view; scene.py draws the simpler ones of Low and Medium, and gl.py draws both.

The smoke is a stream of puffs laid along the way the nozzles went while they burned, closer
together the faster they went. Each puff carries the smoke made since the one before it: the
propellant burned (thrust over exhaust speed) times how much shade that propellant's smoke gives.
A puff leaves the nozzle with the jet, which slows as it mixes with the air: a turbulent round
jet, whose speed on its axis falls as one over the distance, pushes the less far the faster the
rocket flies through the air. Then the puff drifts with the run's wind at its height, rises a
little while it is warm and spreads by turbulent mixing, faster as it grows. How much light gets
through it is its shade over its area, so it thins as it spreads, and it is left out once it can
no longer be seen. Where the jet meets the ground it turns to spread across it. Old puffs that
overlap many others are drawn fewer and denser, which looks the same and is quicker.

A flame starts as wide as the nozzle. It widens where the air is thin, as the jet of a nozzle
made for the ground does higher up, and is longer there, since its length goes with the jet's
momentum over the air's density. It bends from the motor's axis towards the airflow past the
rocket, the sooner the stronger the airflow across the jet is against the jet itself. Its colour
and brightness follow the motor's thrust against its usual thrust, so it is dimmer and redder at
ignition and burnout, and it flickers as a turbulent flame does. It lights what is near it.

Colours and smoke by propellant are guessed from the motor's name. A motor whose ejection charge
fires a while after burnout leaves a thin trail of delay smoke until it does. All of this is for
show: the simulation knows nothing of exhaust.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np

from .weather import air_properties, standard


# --- the propellant --------------------------------------------------------

@dataclass(frozen=True)
class Propellant:
    name: str
    core: tuple       # (r, g, b) of the flame's hottest middle,
    outer: tuple      # of its edge,
    smoke: tuple      # and of the smoke
    smokiness: float  # m² of shade (the smoke's cross-section to light) for each kg burned
    exhaust: float    # m/s: thrust over the mass burned each second


COMPOSITE = Propellant("composite", (255, 240, 205), (255, 140, 45), (224, 224, 220), 800.0,
                       2000.0)
BLACK_POWDER = Propellant("black powder", (255, 222, 160), (255, 120, 30), (212, 210, 205),
                          2200.0, 800.0)
FAMILIES = {
    "white": Propellant("white", (255, 250, 238), (255, 192, 105), (238, 238, 235), 1500.0, 1900.0),
    "blue": Propellant("blue", (232, 228, 255), (150, 140, 255), (214, 214, 218), 300.0, 2050.0),
    "red": Propellant("red", (255, 214, 198), (250, 62, 45), (202, 198, 198), 700.0, 1950.0),
    "black": Propellant("black smoke", (255, 205, 140), (235, 100, 35), (60, 60, 64), 1800.0,
                        1750.0),
    "green": Propellant("green", (232, 255, 214), (100, 225, 85), (218, 222, 218), 700.0, 1950.0),
}
# the letters that name a propellant, after a motor's average thrust or after its dash
CODES = {"W": "white", "WT": "white", "WW": "white", "LW": "white",
         "T": "blue", "BT": "blue", "BS": "blue", "BB": "blue", "LB": "blue",
         "R": "red", "RL": "red", "RR": "red", "LR": "red",
         "J": "black", "FJ": "black", "BJ": "black", "SS": "black", "DM": "black",
         "G": "green", "GG": "green", "LG": "green"}
_DESIGNATION = re.compile(
    r"(\d*)(?:1/[248])?([A-O])(\d+(?:\.\d+)?)([A-Z]{0,3})(?:-([A-Z0-9]*))?$")


def propellant(name):
    """What a motor's name gives away about its propellant: a guess, COMPOSITE if it says nothing.
    Small motors with no propellant named, such as C6-5 or D12, are black powder: the small
    composite ones are named with theirs."""
    found = _DESIGNATION.search(str(name).upper().replace(" ", ""))
    if found is None:
        return COMPOSITE
    impulse, letter, _, code, after = found.groups()
    if code in CODES:
        return FAMILIES[CODES[code]]
    if after and len(after) > 1 and after in CODES:
        return FAMILIES[CODES[after]]
    if not code and not impulse and letter <= "F" and (after is None or after[:1].isdigit()):
        return BLACK_POWDER
    return COMPOSITE


# --- the physics -----------------------------------------------------------

P_SEA = 101325.0
EXIT_PRESSURE = 1.2 * P_SEA  # Pa: a hobby nozzle is made for the air near the ground
GAMMA = 1.2          # of the exhaust gas
NOZZLE = 0.7         # the nozzle's exit radius in motor radii, as scene.py draws it
FLAME = 0.066        # m of flame for each sqrt(N m³/kg) of thrust over the air's density
JET = 7.0            # a round jet's speed on its axis is JET * sqrt(thrust / density) / distance
JET_STOP = 2.5       # a rocket's jet pushes its smoke about JET_STOP K / v at v through the air
AHEAD = 0.5          # s over which how fast the nozzle leaves a puff behind is taken
ALONG_GROUND = 0.6   # how much of the way the jet would have gone below the ground it goes across,
WALL = 20.0          # m: less the further it has gone, slowed by the ground,
WALL_SPREAD = 0.06   # and how much thicker the layer along the ground gets for each metre
SPREAD = 0.11        # a jet widens this much for each metre it goes
DIFFUSION = 0.08     # m²/s of turbulent mixing in calm air,
GUSTINESS = 0.02     # and this much more for each m/s of wind
RICHARDSON = 20.0    # s: mixing quickens as a puff grows
RISE = 1.2           # m/s that warm smoke rises at first,
COOLING = 5.0        # s, and how soon it stops
LIFE = 90.0          # s: the longest a puff lasts
FAINT = 0.004        # shade through a trail below which it is left out
SEEN = 0.03          # the least opacity an old puff is drawn with: fewer, denser ones below it
MOST = 3500          # puffs drawn at most, as far as merging those older than YOUNG s allows
YOUNG = 1.5
DRAWN = 1.5          # the half width of a puff's picture in its radii
ON_GROUND = 1.35     # radii a puff's middle stays above the ground: its picture just touches it
PUFFS = 12000        # the most puffs laid while motors burn,
DELAY_PUFFS = 3000   # and of delay smoke
STEP = 0.01          # s: a puff at least this often while motors burn,
DELAY_STEP = 0.05    # and of delay smoke
CLOSEST = 0.03       # m: the closest puffs are laid
DELAY_RATE = 0.0025  # kg/s of delay grain a 38 mm motor burns,
DELAY_SMOKINESS = 2500.0  # how much shade it gives,
DELAY_SPEED = 300.0  # m/s its gas leaves at
DELAY_SMOKE = (206, 206, 204)
RINGS = 14           # along a flame,
AROUND = 12          # and round it
# a flame's layers, outside in: its length and widest part as parts of the flame's, its radius at
# the nozzle in exit radii, its opacity at the nozzle and how fast that falls along it
LAYERS = ((1.0, 1.0, 1.0, 0.22, 1.3), (0.72, 0.62, 0.95, 0.32, 1.0), (0.38, 0.36, 0.85, 0.5, 0.7))
GOLDEN = math.pi * (3 - math.sqrt(5))
EMPTY = (np.empty((0, 3)), np.empty(0), np.empty(0), np.empty((0, 3), np.uint8), np.empty(0),
         np.empty(0, int))


def _hash(i):
    """Steady random numbers from -1 to 1 for whole numbers."""
    return (np.sin(i * 12.9898 + 4.1414) * 43758.5453) % 1.0 * 2.0 - 1.0


def noise(x, seed=0.0):
    """Smooth noise from -1 to 1 along x: random heights at whole numbers, joined smoothly."""
    x = np.asarray(x, float) + 17.31 * seed
    whole = np.floor(x)
    part = x - whole
    part = part * part * (3 - 2 * part)
    return _hash(whole) * (1 - part) + _hash(whole + 1) * part


def turbulence(time, seed):
    """A flame's flicker at a moment: noise of three speeds, from -1 to 1, for each seed."""
    return (0.55 * noise(9.0 * time, seed) + 0.3 * noise(23.0 * time, seed + 5.0)
            + 0.15 * noise(57.0 * time, seed + 11.0))


def _smoothstep(low, high, x):
    part = np.clip((x - low) / np.maximum(high - low, 1e-9), 0.0, 1.0)
    return part * part * (3 - 2 * part)


def _grid(rows, columns):
    index = np.arange(rows * columns).reshape(rows, columns)
    a, b = index[:-1, :-1].ravel(), index[:-1, 1:].ravel()
    c, d = index[1:, :-1].ravel(), index[1:, 1:].ravel()
    return np.stack([a, c, b, b, c, d], axis=1).reshape(-1, 3)


def _usual(thrust):
    """A motor's usual thrust: its average while it burns properly, N."""
    burning = thrust[thrust > 0.5]
    if not len(burning):
        return 1.0
    return max(float(burning[burning > 0.1 * burning.max()].mean()), 1.0)


def density_and_pressure(height):
    """The standard atmosphere's density (kg/m³) and pressure (Pa) at heights above sea level."""
    temp, pressure = standard(np.asarray(height, float))
    return air_properties(temp, pressure)[0], pressure


@dataclass
class Frame:
    """The flames and smoke of one moment."""

    flames: list   # (vertices (n, 3), colours (n, 4) uint8, triangles (m, 3)) in the world
    lights: list   # (point, (r, g, b) from 0 to 1, reach m)
    decals: list   # (point, radius m, (r, g, b, opacity) from 0 to 1): glow on the ground
    puffs: tuple   # (centres, sizes m, opacities, colours (n, 3) uint8, turns rad, pictures)


@dataclass
class _Flame:
    """The flames of one body: one mesh, and for each motor's flame:"""

    vertices: np.ndarray
    colours: np.ndarray
    triangles: np.ndarray
    middle: np.ndarray  # (motors, 3) where its light comes from,
    length: np.ndarray  # how long it is, m,
    bright: np.ndarray  # how bright, about 1 at its usual thrust,
    colour: np.ndarray  # (motors, 3) and the colour of its light, 0..255


class Exhaust:
    """The flames and smoke of a saved flight, worked out once and then asked frame by frame."""

    def __init__(self, animation, playback):
        self.a, self.p = animation, playback
        self.motors = animation.meta["motors"]
        self.site = float(animation.meta.get("altitude", 0.0))
        thrust = np.asarray(animation.thrust, float).reshape(len(playback.t), -1)
        self.thrust = thrust
        self.usual = np.array([_usual(thrust[:, m]) for m in range(thrust.shape[1])])
        self.kinds = [propellant(m["name"]) for m in self.motors]
        self._winds(animation)
        self._lay()

    # --- the wind ------------------------------------------------------------

    def _winds(self, a):
        t = getattr(a, "wind_t", None)
        if t is None or not len(t):
            t, z, w = np.array([0.0, 1.0]), np.array([0.0, 1.0]), np.zeros((2, 2, 2))
        else:
            t, z = np.asarray(t, float), np.asarray(a.wind_z, float)
            w = np.asarray(a.wind, float).reshape(len(t), len(z), 2)
            if len(t) == 1:
                t, w = np.r_[t, t[0] + 1.0], np.concatenate([w, w])
            if len(z) == 1:
                z, w = np.r_[z, z[0] + 1.0], np.concatenate([w, w], axis=1)
        self.wind_t, self.wind_z, self.winds = t, z, w
        steps = 0.5 * (w[1:] + w[:-1]) * np.diff(t)[:, None, None]
        self.moved = np.concatenate([np.zeros((1,) + w.shape[1:]), np.cumsum(steps, axis=0)])
        self.calm = not np.any(w)
        self.has_wind = t is not None and getattr(a, "wind", None) is not None

    def _look(self, table, t, z):
        """A (times, heights, 2) table at times t and heights z, by straight lines between."""
        t, z = np.broadcast_arrays(np.asarray(t, float), np.asarray(z, float))
        times, heights = self.wind_t, self.wind_z
        i = np.clip(np.searchsorted(times, t, side="right") - 1, 0, len(times) - 2)
        f = np.clip((t - times[i]) / (times[i + 1] - times[i]), 0.0, 1.0)[..., None]
        j = np.clip(np.searchsorted(heights, z, side="right") - 1, 0, len(heights) - 2)
        g = np.clip((z - heights[j]) / (heights[j + 1] - heights[j]), 0.0, 1.0)[..., None]
        low = table[i, j] * (1 - g) + table[i, j + 1] * g
        high = table[i + 1, j] * (1 - g) + table[i + 1, j + 1] * g
        return low * (1 - f) + high * f

    def wind(self, t, z):
        """The wind, (east, north) m/s, at times t and heights z above the pad."""
        return self._look(self.winds, t, z)

    def drift(self, t, z):
        """How far the air at heights z has gone since launch by times t, (east, north) m."""
        t = np.asarray(t, float)
        held = np.clip(t, self.wind_t[0], self.wind_t[-1])
        return self._look(self.moved, held, z) + self.wind(held, z) * (t - held)[..., None]

    # --- laying the smoke ----------------------------------------------------

    def _exit(self, m):
        spec = self.motors[m]
        return np.array([-(spec["x_nozzle"] + 0.6 * spec["radius"]), spec["y"], spec["z"]])

    def _delay_rate(self, m):
        return DELAY_RATE * (self.motors[m]["radius"] / 0.019) ** 2

    def _windows(self):
        """(times, motors, delay smoke?) of each stretch that leaves smoke."""
        p, out = self.p, []
        burning = self.thrust.sum(axis=1) > 0.5
        edges = np.flatnonzero(np.diff(np.r_[0, burning.astype(int), 0]))
        everyone = list(range(len(self.motors)))
        for first, last in zip(edges[::2], edges[1::2]):
            out.append((p.t[first:min(last + 1, len(p.t))], everyone, False))
        for event in self.a.events:
            if event["kind"] != "charge" or event.get("stage") is None:
                continue
            mine = [m for m, spec in enumerate(self.motors) if spec["stage"] == event["stage"]]
            if not mine:
                continue
            lit = (self.thrust[:, mine].sum(axis=1) > 0.5) & (p.t < event["t"])
            if not lit.any():
                continue
            start = float(p.t[np.flatnonzero(lit)[-1]])
            times = [t for t in np.arange(start, event["t"], DELAY_STEP)
                     if event["stage"] in p.members(0, t)]
            if len(times) > 1:
                out.append((np.r_[times, min(event["t"], times[-1] + DELAY_STEP)], mine, True))
        return out

    def _sample(self, times, motors, delay):
        """Where the smoke comes from at these times and what it is like."""
        p, a = self.p, self.a
        rows = []
        for time in times:
            pose = p.pose(0, time)
            i, j, f = p._at(time)
            here = [m for m in motors if self.motors[m]["stage"] in pose.members] or motors
            exits = np.array([pose.origin + pose.attitude @ self._exit(m) for m in here])
            if delay:
                burned = np.array([self._delay_rate(m) for m in here])
                force, shade = burned * DELAY_SPEED, burned * DELAY_SMOKINESS
                colours = np.tile(DELAY_SMOKE, (len(here), 1))
            else:
                force = np.array([pose.thrust.get(m, 0.0) for m in here])
                burned = force / np.array([self.kinds[m].exhaust for m in here])
                shade = burned * np.array([self.kinds[m].smokiness for m in here])
                colours = np.array([self.kinds[m].smoke for m in here], float)
            share = force / force.sum() if force.sum() > 0 else np.full(len(here), 1 / len(here))
            middle = share @ exits
            spread = np.linalg.norm(exits - middle, axis=1) + NOZZLE * np.array(
                [self.motors[m]["radius"] for m in here])
            tinted = shade / shade.sum() if shade.sum() > 0 else share
            rows.append(np.r_[middle, pose.attitude[:, 0], p._value(a.vel, i, j, f),
                              force.sum(), shade.sum(), tinted @ colours, spread.max(),
                              force.sum() / max(burned.sum(), 1e-9) if not delay else DELAY_SPEED,
                              0.0 if delay else force.max()])
        return np.array(rows)

    def _lay(self):
        """Every puff of the flight and what stays the same for it."""
        found = []
        for times, motors, delay in self._windows():
            samples = self._sample(times, motors, delay)
            seg = np.linalg.norm(np.diff(samples[:, 0:3], axis=0), axis=1)
            found.append((np.asarray(times, float), samples, seg, delay))
        parts = []
        for delay, budget, step in ((False, PUFFS, STEP), (True, DELAY_PUFFS, DELAY_STEP)):
            mine = [item for item in found if item[3] == delay]
            natural = sum(np.maximum(seg / CLOSEST, np.diff(times) / step).sum()
                          for times, _, seg, _ in mine)
            scale = max(natural / budget, 1.0)
            for times, samples, seg, _ in mine:
                made = self._puffs_of(times, samples, seg, CLOSEST * scale, step * scale, delay)
                if made is not None:
                    parts.append(made)
        keys = ("t0", "start", "jet", "z0", "K", "x0", "reach", "v_axial", "mixing", "rise",
                "shade", "width", "smallest", "spacing", "flame", "colour", "along", "drift0",
                "turn", "turning", "end")
        if not parts:
            for key in keys:
                setattr(self, key, np.empty((0, 3) if key in ("start", "jet", "colour") else 0))
            self.along = self.drift0 = np.empty((0, 2))
            self.order = np.empty(0, int)
            return
        for key in keys:
            setattr(self, key, np.concatenate([part[key] for part in parts]))
        self.order = np.arange(len(self.t0))  # where each is along the stream
        self.picture = self.order % 4

    def _puffs_of(self, times, samples, seg, spacing, step, delay):
        """The puffs of one stretch."""
        if len(times) < 2:
            return None
        count = np.r_[0.0, np.cumsum(np.maximum(seg / spacing, np.diff(times) / step))]
        n = int(count[-1])
        if n < 1:
            return None
        edges = np.interp(np.linspace(0.0, count[-1], n + 1), count, times)
        t0 = 0.5 * (edges[1:] + edges[:-1])

        def at(when, columns):
            return np.column_stack([np.interp(when, times, samples[:, c]) for c in columns])

        start, axis, velocity = at(t0, (0, 1, 2)), at(t0, (3, 4, 5)), at(t0, (6, 7, 8))
        force, shade_rate = at(t0, (9,))[:, 0], at(t0, (10,))[:, 0]
        colour, width = at(t0, (11, 12, 13)), at(t0, (14,))[:, 0]
        speed, strongest = at(t0, (15,))[:, 0], at(t0, (16,))[:, 0]
        axis /= np.maximum(np.linalg.norm(axis, axis=1), 1e-9)[:, None]
        z0 = start[:, 2]
        rho = density_and_pressure(self.site + np.maximum(z0, -400.0))[0]
        k = JET * np.sqrt(np.maximum(force, 0.0) / rho)
        wind = self.wind(t0, z0)
        air = velocity - np.c_[wind, np.zeros(n)]
        v_axial = np.maximum(np.sum(air * axis, axis=1), 0.0)
        # the jet behind a puff keeps pushing it only until the nozzle has gone: how fast it goes
        # over the next moments, so that smoke laid as a rocket sits on the pad is pushed only
        # while it does
        later = np.minimum(t0 + AHEAD, times[-1])
        away = np.linalg.norm(at(later, (0, 1, 2)) - start, axis=1) / np.maximum(later - t0, 0.05)
        reach = JET_STOP * k / np.maximum(np.maximum(v_axial, away), 3.0) + 1e-6
        mixing = DIFFUSION + GUSTINESS * np.linalg.norm(wind, axis=1)
        rise = RISE * np.clip((np.maximum(force, 1e-6) / 300.0) ** 0.25, 0.3, 2.0)
        shade = shade_rate * np.diff(edges)
        ends = at(edges, (0, 1, 2))
        gaps = np.maximum(np.linalg.norm(np.diff(ends, axis=0), axis=1), 0.02)
        flame = FLAME * np.sqrt(np.maximum(strongest, 0.0) / rho)
        index = np.arange(n) + 1000 * len(times)
        aside = np.c_[np.cos(index * GOLDEN), np.sin(index * GOLDEN)]
        flat = -axis[:, :2]
        lean = np.linalg.norm(flat, axis=1)
        part = np.minimum(lean / 0.3, 1.0)[:, None]
        along = flat / np.maximum(lean, 1e-9)[:, None] * part + aside * (1 - part)
        along /= np.maximum(np.linalg.norm(along, axis=1), 1e-9)[:, None]
        # Gone when the shade through the trail, 2 shade / (pi r gap), is FAINT: found from the
        # mixing alone, which grows r slowest, so that it is never too early
        dead = 2 * shade / (np.pi * gaps * FAINT)
        growth = np.maximum(dead * dead - width * width, 0.0)
        quick = 2 * mixing / RICHARDSON
        lasts = (-2 * mixing + np.sqrt(4 * mixing * mixing + 4 * quick * growth)) / (2 * quick)
        brightness = 0.96 + 0.08 * (_hash(index) * 0.5 + 0.5)
        return {"t0": t0, "start": start, "jet": -axis, "z0": z0, "K": k,
                "x0": k / np.maximum(speed, 50.0), "reach": reach, "v_axial": v_axial,
                "mixing": mixing, "rise": rise, "shade": shade, "width": width,
                "smallest": 0.8 * gaps / DRAWN, "spacing": gaps,  # neighbours' pictures overlap
                "flame": np.zeros(n) if delay else flame,
                "colour": np.clip(colour * brightness[:, None], 0, 255), "along": along,
                "drift0": self.drift(t0, z0), "turn": (index * GOLDEN) % (2 * math.pi),
                "turning": _hash(index + 0.5) * 0.3, "end": t0 + np.clip(lasts, 0.5, LIFE)}

    # --- a moment --------------------------------------------------------------

    def frame(self, time, poses, ground=None):
        """The flames and smoke at a moment. poses: those of the bodies there are then."""
        flames = [self._flames(pose, time) for pose in poses if pose.thrust]
        lights, decals, glow = [], [], None
        if flames:
            middle = np.vstack([f.middle for f in flames])
            lengths = np.concatenate([f.length for f in flames])
            brights = np.concatenate([f.bright for f in flames])
            tones = np.vstack([f.colour for f in flames])
            share = brights * lengths / max(float(np.sum(brights * lengths)), 1e-9)
            middle, colour = share @ middle, share @ tones / 255.0
            longest, bright = float(lengths.max()), float(share @ brights)
            strength = float(np.clip(bright * (0.8 + 0.2 * math.sqrt(len(lengths))), 0.0, 1.5))
            lights.append((middle, tuple(colour * strength), 2.5 * longest + 1.0))
            floor = float(ground(middle[0], middle[1])) if ground else 0.0
            height = max(float(middle[2]) - floor, 0.0)
            if height < 8 * longest:
                lit = 0.3 * min(bright, 1.0) / (1 + (height / (1.5 * longest + 0.3)) ** 2)
                decals.append((np.array([middle[0], middle[1], floor + 0.05]),
                               0.8 * (height + longest) + 0.3, (*colour, lit)))
            glow = middle, colour * 255.0, 1.3 * longest + 1.0, min(bright, 1.0)
        return Frame([(f.vertices, f.colours, f.triangles) for f in flames], lights, decals,
                     self.smoke(time, glow))

    def _flames(self, pose, time, velocity=None):
        """The flames of a body's burning motors, worked out together. velocity: the body's over
        the ground, m/s, if not as flown."""
        motors = sorted(pose.thrust)
        count = len(motors)
        force = np.array([pose.thrust[m] for m in motors])
        radius = NOZZLE * np.array([self.motors[m]["radius"] for m in motors])
        turn = pose.attitude
        axis = turn[:, 0]
        nozzles = pose.origin + np.array([self._exit(m) for m in motors]) @ turn.T
        height = float(nozzles[:, 2].mean())
        rho, pressure = (float(v) for v in density_and_pressure(self.site + height))
        seed = 7.31 * np.array(motors, float) + 1.7
        flicker = [turbulence(time, seed + 3.3 * n) for n in range(3)]
        part = force / self.usual[motors]
        bright = np.clip(0.2 + 0.8 * part, 0.15, 1.2) * (1 + 0.08 * flicker[2])
        length = np.clip(FLAME * np.sqrt(force / rho), 0.08, 15.0) * (1 + 0.12 * flicker[0])
        expansion = float(np.clip((EXIT_PRESSURE / pressure) ** (1 / (2 * GAMMA)), 1.0, 3.0))
        widest = 2.4 * radius * expansion * (1 + 0.05 * flicker[1])
        # the airflow past the motors, and how soon it bends a jet: a jet across a stream bends
        # within a few nozzle widths times the ratio of its speed to the stream's
        if velocity is None:
            velocity = (self.p._value(self.a.vel, *self.p._at(time)) if pose.body == 0
                        else np.zeros(3))
        air = velocity - np.r_[self.wind(time, height), 0.0]
        speed = float(np.linalg.norm(air))
        flow = -air / speed if speed > 0.5 else -axis
        across = float(np.linalg.norm(air - (air @ axis) * axis))
        jet = np.sqrt(force / (rho * math.pi * radius * radius))
        bend = 3.0 * radius * jet / max(across, 1e-3)
        u = np.linspace(0.0, 1.0, RINGS)
        s = u[None, :] * length[:, None]
        weight = -np.expm1(-s / bend[:, None])[..., None]
        ways = (1 - weight) * -axis + weight * flow
        ways /= np.maximum(np.linalg.norm(ways, axis=2, keepdims=True), 1e-9)
        steps = np.diff(s, axis=1)[..., None] * 0.5 * (ways[:, 1:] + ways[:, :-1])
        line = nozzles[:, None, :] + np.concatenate([np.zeros((count, 1, 3)),
                                                     np.cumsum(steps, axis=1)], axis=1)
        sway = (length[:, None] * 0.035 * u ** 1.5)[..., None]
        wave = 9.0 * time - 2.5 * u
        line += sway * (noise(wave[None, :], seed[:, None] + 11)[..., None] * turn[:, 1]
                        + noise(wave[None, :], seed[:, None] + 23)[..., None] * turn[:, 2])
        heading = np.gradient(line, axis=1)
        heading /= np.maximum(np.linalg.norm(heading, axis=2, keepdims=True), 1e-9)
        first = turn[:, 1] - (heading @ turn[:, 1])[..., None] * heading
        first /= np.maximum(np.linalg.norm(first, axis=2, keepdims=True), 1e-9)
        frames = np.concatenate([line, first, np.cross(heading, first)], axis=2)
        cooled = np.clip(part, 0.0, 1.0)[:, None]
        shift = np.concatenate([np.ones_like(cooled), 0.5 + 0.5 * cooled, 0.3 + 0.7 * cooled], 1)
        outer = np.array([self.kinds[m].outer for m in motors], float)
        core = np.array([self.kinds[m].core for m in motors], float)
        around = np.linspace(0.0, 2 * math.pi, AROUND + 1)
        cos, sin = np.cos(around)[None, None, :, None], np.sin(around)[None, None, :, None]
        vertices, colours = [], []
        for (along, wide, nozzle_radius, opacity, fade), tone in zip(
                LAYERS, (outer, (outer + core) / 2, core)):
            where = u * along * (RINGS - 1)
            low = np.minimum(where.astype(int), RINGS - 2)
            gap = (where - low)[None, :, None]
            sampled = frames[:, low] * (1 - gap) + frames[:, low + 1] * gap
            narrow = nozzle_radius * radius[:, None]
            size = ((narrow + (np.maximum(wide * widest[:, None], narrow) - narrow)
                     * -np.expm1(-u / 0.07)) * (1 - u) ** 0.6)
            points = sampled[:, :, None, 0:3] + size[..., None, None] * (
                cos * sampled[:, :, None, 3:6] + sin * sampled[:, :, None, 6:9])
            rgba = np.empty((count, RINGS, AROUND + 1, 4))
            rgba[..., :3] = np.clip(tone * shift, 0, 255)[:, None, None, :]
            rgba[..., 3] = (255 * np.clip(opacity * bright[:, None] * (1 - u) ** fade, 0, 1)
                            )[..., None]
            vertices.append(points)
            colours.append(rgba)
        block = RINGS * (AROUND + 1)
        starts = np.arange(count * len(LAYERS)) * block
        triangles = (_grid(RINGS, AROUND + 1)[None] + starts[:, None, None]).reshape(-1, 3)
        return _Flame(np.stack(vertices, 1).reshape(-1, 3).astype(np.float32),
                      np.stack(colours, 1).reshape(-1, 4).astype(np.uint8),
                      triangles.astype(np.uint32), line[:, int(0.3 * (RINGS - 1))], length,
                      bright, 0.4 * core + 0.6 * outer)

    def smoke(self, time, glow=None):
        """The puffs to draw at a moment: (centres, sizes, opacities, colours, turns, pictures).
        glow: (point, (r, g, b) 0..255, reach, strength) of the flames, which light the smoke."""
        live = np.flatnonzero((self.t0 <= time) & (time < self.end))
        if not len(live):
            return EMPTY
        age = time - self.t0[live]
        reach = self.reach[live]
        x0 = self.x0[live]
        pushed = np.sqrt(x0 * x0 + 2 * self.K[live] * age) - x0
        s = reach * -np.expm1(-pushed / reach)
        centres = self.start[live] + self.jet[live] * s[:, None]
        if not self.calm:
            profile = self.drift(np.full(len(self.wind_z), time), self.wind_z)
            z0 = self.z0[live]
            centres[:, 0] += np.interp(z0, self.wind_z, profile[:, 0]) - self.drift0[live, 0]
            centres[:, 1] += np.interp(z0, self.wind_z, profile[:, 1]) - self.drift0[live, 1]
        centres[:, 2] += self.rise[live] * COOLING * -np.expm1(-age / COOLING)
        jet = self.width[live] + SPREAD * s  # the jet's own width where the puff has got to
        down = -self.jet[live, 2]
        to_ground = np.where(down > 0.05, self.z0[live] / np.maximum(down, 0.05), np.inf)
        hit = s > to_ground  # the pad is at 0
        if hit.any():  # where the jet met the ground it turned to spread along it, thinly
            beyond = s[hit] - to_ground[hit]
            across = beyond / (1 + beyond / WALL)
            centres[hit] -= self.jet[live][hit] * beyond[:, None]
            centres[hit, :2] += self.along[live][hit] * (ALONG_GROUND * across)[:, None]
            jet[hit] = self.width[live][hit] + SPREAD * to_ground[hit] + WALL_SPREAD * across
        radius = np.sqrt(jet * jet + 2 * self.mixing[live] * age * (1 + age / RICHARDSON))
        radius = np.maximum(radius, self.smallest[live])
        np.maximum(centres[:, 2], ON_GROUND * radius, out=centres[:, 2])  # resting on the ground
        opacity = -np.expm1(-self.shade[live] / (np.pi * radius * radius))
        flame = self.flame[live]
        hidden = flame > 0  # not seen inside the flame
        if hidden.any():
            behind = s + self.v_axial[live] * age
            opacity[hidden] *= _smoothstep(0.4 * flame[hidden], flame[hidden], behind[hidden])
        # fewer, denser puffs where many faint ones overlap: every k-th, k a power of two, no
        # further apart than their radius so that they still overlap
        together = np.maximum(radius / self.spacing[live], 1.0)
        wanted = SEEN / np.maximum(opacity, 1e-9)
        k = np.exp2(np.floor(np.log2(np.clip(np.minimum(wanted, together), 1.0, 4096.0))))
        k = k.astype(np.int64)
        order = self.order[live]
        keep = order % k == 0
        old = age > YOUNG
        for _ in range(4):
            extra = int(keep.sum()) - MOST
            if extra <= 0 or not old.any():
                break
            k[old] *= 2
            keep = order % k == 0
        opacity = -np.expm1(k * np.log1p(-np.minimum(opacity, 0.999)))
        keep &= opacity > FAINT / 4
        if not keep.any():
            return EMPTY
        chosen = live[keep]
        centres, radius, opacity = centres[keep], radius[keep], opacity[keep]
        colours = self.colour[chosen].copy()
        if glow is not None:
            point, tone, near, strength = glow
            lit = strength * np.exp(-np.sum((centres - point) ** 2, axis=1) / (2 * near * near))
            lit = 0.85 * np.minimum(lit, 1.0)[:, None]
            colours = colours * (1 - 0.5 * lit) + np.asarray(tone) * lit
        turns = self.turn[chosen] + self.turning[chosen] * 4.0 * -np.expm1(-age[keep] / 4.0)
        return (centres, 2 * DRAWN * radius, np.minimum(opacity, 0.96),
                np.clip(colours, 0, 255).astype(np.uint8), turns, self.picture[chosen])
