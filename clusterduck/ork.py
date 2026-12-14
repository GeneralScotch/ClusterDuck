"""Reader for OpenRocket (.ork) design files."""

from __future__ import annotations

import gzip
import io
import math
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass

import numpy as np

from .rocket import (DEFAULT_ROUGHNESS, DEPLOY_EVENTS, SEPARATION_EVENTS, BodySegment, FinSet,
                     LaunchLug, MassItem, MotorRef, MotorSlot, RailButton, RecoveryDevice, Rocket,
                     Stage, combine, make_profile)

BODY_TAGS = ("nosecone", "bodytube", "transition")
ASSEMBLY_TAGS = ("parallelstage", "podset")  # copies of bodies set round a body tube
FIN_TAGS = ("trapezoidfinset", "ellipticalfinset", "freeformfinset")
FIN_VOLUME_FACTOR = {"square": 1.0, "rounded": 0.99, "airfoil": 0.85}
# surface roughness in metres of each OpenRocket finish
FINISH_ROUGHNESS = {"rough": 500e-6, "roughunfinished": 250e-6, "unfinished": 150e-6,
                    "normal": DEFAULT_ROUGHNESS, "smooth": 20e-6, "optimum": 5e-6,
                    "polished": 2e-6, "finishpolished": 0.5e-6, "mirror": 0.0}


class OrkError(Exception):
    pass


def load_xml(path):
    """Return the XML root of a zipped, gzipped or plain .ork file."""
    with open(path, "rb") as handle:
        data = handle.read()
    try:
        if data[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = [n for n in archive.namelist() if n.lower().endswith((".ork", ".xml"))]
                if not names:
                    raise OrkError("the zip archive does not contain a rocket document")
                data = archive.read("rocket.ork" if "rocket.ork" in names else names[0])
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
    except (zipfile.BadZipFile, zlib.error, EOFError, gzip.BadGzipFile, NotImplementedError,
            RuntimeError) as exc:
        raise OrkError(f"the file is damaged and cannot be unpacked: {exc}") from None
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise OrkError(f"not a readable OpenRocket file: {exc}") from exc
    if root.tag != "openrocket":
        raise OrkError("not an OpenRocket design (missing <openrocket> root element)")
    return root


# --- small XML helpers -------------------------------------------------------

def _text(elem, tag, default=""):
    child = elem.find(tag) if elem is not None else None
    if child is None or child.text is None:
        return default
    return child.text.strip()


def _number(value):
    """Parse OpenRocket numbers, including 'auto' and 'auto 0.025'."""
    if value is None:
        return None
    value = value.strip()
    if value.startswith("auto"):
        value = value[4:].strip()
    try:
        result = float(value)
    except ValueError:
        return None
    return result if math.isfinite(result) else None


def _num(elem, tag, default=0.0):
    value = _number(_text(elem, tag, None))
    return default if value is None else value


def _optional(elem, tag):
    return _number(_text(elem, tag, None))


def _flag(elem, tag):
    return _text(elem, tag).lower() == "true"


def _density(elem, default, tag="material"):
    child = elem.find(tag)
    if child is None:
        return default
    value = _number(child.get("density"))
    return default if value is None else value


def _subcomponents(elem):
    sub = elem.find("subcomponents")
    return list(sub) if sub is not None else []


def _name(elem):
    return _text(elem, "name") or elem.tag


def _axial_station(elem, parent_x, parent_length, length, previous_end, default="top"):
    offset = elem.find("axialoffset")
    if offset is not None:
        method = offset.get("method", default)
        value = _number(offset.text) or 0.0
    else:
        position = elem.find("position")
        if position is not None:
            method = position.get("type", default)
            value = _number(position.text) or 0.0
        else:
            method, value = default, 0.0
    if method == "absolute":
        return value
    if method == "after":
        return previous_end + value
    if method == "middle":
        return parent_x + (parent_length - length) / 2 + value
    if method == "bottom":
        return parent_x + parent_length - length + value
    return parent_x + value


# --- cluster layouts ---------------------------------------------------------

def _cluster_template(name):
    """Unit-spacing motor positions for OpenRocket's cluster configurations."""
    s2, s3 = math.sqrt(2), math.sqrt(3)

    def ring(n, radius, start=0.0):
        return [(radius * math.sin(start + 2 * math.pi * i / n),
                 radius * math.cos(start + 2 * math.pi * i / n)) for i in range(n)]

    table = {
        "single": [(0.0, 0.0)],
        "double": [(-0.5, 0.0), (0.5, 0.0)],
        "3-row": [(-1.0, 0.0), (0.0, 0.0), (1.0, 0.0)],
        "4-row": [(-1.5, 0.0), (-0.5, 0.0), (0.5, 0.0), (1.5, 0.0)],
        "3-ring": [(-0.5, -1 / (2 * s3)), (0.5, -1 / (2 * s3)), (0.0, 1 / s3)],
        "4-ring": [(-0.5, 0.5), (0.5, 0.5), (0.5, -0.5), (-0.5, -0.5)],
        "5-ring": ring(5, 1 / (2 * math.sin(math.pi / 5))),
        "6-ring": ring(6, 1.0),
        "3-star": [(0.0, 0.0)] + ring(3, 1.0),
        "4-star": [(0.0, 0.0), (-1 / s2, 1 / s2), (1 / s2, 1 / s2),
                   (1 / s2, -1 / s2), (-1 / s2, -1 / s2)],
        "5-star": [(0.0, 0.0)] + ring(5, 1.0),
        "6-star": [(0.0, 0.0)] + ring(6, 1.0),
        "9-grid": [(x, y) for y in (1.4, 0.0, -1.4) for x in (-1.4, 0.0, 1.4)],
        "9-star": [(0.0, 0.0)] + ring(8, 1.4),
    }
    return table.get(name)


def _cluster_positions(elem, outer_radius, warnings):
    name = _text(elem, "clusterconfiguration", "single") or "single"
    template = _cluster_template(name)
    if template is None:
        warnings.append(f"unknown cluster layout '{name}' on '{_name(elem)}'; treated as a single tube")
        template = [(0.0, 0.0)]
    scale = _num(elem, "clusterscale", 1.0)
    direction = math.radians(_num(elem, "radialdirection", 0.0))
    rotation = math.radians(_num(elem, "clusterrotation", 0.0)) - direction
    radial = _num(elem, "radialposition", 0.0)
    separation = 2 * outer_radius * scale
    c, s = math.cos(rotation), math.sin(rotation)
    out = []
    for px, py in template:
        y = radial * math.cos(direction) + (px * c + py * s) * separation
        z = radial * math.sin(direction) + (-px * s + py * c) * separation
        out.append((y, z))
    return out


# --- mass helpers ------------------------------------------------------------

def _annulus_item(name, mass, x_front, length, r_outer, r_inner, y=0.0, z=0.0):
    r2 = r_outer**2 + r_inner**2
    return MassItem(name, mass, x_front + length / 2, y, z,
                    i_axial=mass * r2 / 2, i_trans=mass * (r2 / 4 + length**2 / 12))


def _tube(name, density, x_front, length, r_outer, thickness, y=0.0, z=0.0):
    r_inner = max(r_outer - thickness, 0.0)
    mass = density * math.pi * (r_outer**2 - r_inner**2) * length
    return _annulus_item(name, mass, x_front, length, r_outer, r_inner, y, z)


def _shell_item(name, segment, density):
    dx = np.diff(segment.xs)
    xm = segment.x + 0.5 * (segment.xs[1:] + segment.xs[:-1])
    ro = 0.5 * (segment.rs[1:] + segment.rs[:-1])
    if segment.thickness is None:
        ri = np.zeros_like(ro)
    else:
        slope = np.diff(segment.rs) / np.where(dx > 0, dx, 1.0)
        ri = np.clip(ro - segment.thickness * np.minimum(np.sqrt(1 + slope**2), 5.0), 0, None)
    dm = density * math.pi * (ro**2 - ri**2) * dx
    mass = float(dm.sum())
    if mass <= 0:
        return MassItem(name, 0.0, segment.x + segment.length / 2)
    xc = float(np.sum(dm * xm) / mass)
    r2 = ro**2 + ri**2
    return MassItem(name, mass, xc, i_axial=float(np.sum(dm * r2 / 2)),
                    i_trans=float(np.sum(dm * (r2 / 4 + (xm - xc) ** 2))))


def _apply_overrides(elem, own, children, x_front, length):
    """Honour OpenRocket's mass and centre-of-gravity overrides."""
    own = list(own)
    items = own + list(children)
    mass = _optional(elem, "overridemass")
    cg = _optional(elem, "overridecg")
    legacy = _flag(elem, "overridesubcomponents")
    if mass is not None:
        everything = legacy or _flag(elem, "overridesubcomponentsmass")
        target = items if everything else own
        total = sum(i.mass for i in target)
        if total > 0:
            factor = mass / total
            for item in target:
                item.mass *= factor
                item.i_axial *= factor
                item.i_trans *= factor
        else:
            added = MassItem(_name(elem), mass, x_front + length / 2)
            own.append(added)
            items.append(added)
    if cg is not None:
        everything = legacy or _flag(elem, "overridesubcomponentscg")
        target = items if everything else own
        total = sum(i.mass for i in target)
        if total > 0:
            shift = x_front + cg - sum(i.mass * i.x for i in target) / total
            for item in target:
                item.x += shift
    return items


# --- parser ------------------------------------------------------------------

@dataclass
class _Parent:
    x: float
    length: float
    outer_radius: float
    inner_radius: float
    offsets: list  # (y, z) of every instance of the parent
    segment: BodySegment | None = None


class _Parser:
    def __init__(self, rocket, fill_motor):
        self.rocket = rocket
        self.fill_motor = fill_motor
        self.mount_count = 0
        self.stage = 0  # the stage whose components are being read
        self.numbers = {}  # id of each stage element left in the design -> its number
        self.chains = 0  # bodies off the centreline made so far
        self.suffix = ""  # tells apart the copies of a booster or pod set in names
        self.extra_items = []  # mass of booster sets, which belong to their own stage
        self.empty_mounts = []  # names of motor mounts this configuration leaves empty

    def warn(self, message):
        if message not in self.rocket.warnings:
            self.rocket.warnings.append(message)

    def roughness(self, elem):
        finish = _text(elem, "finish").lower()
        if finish and finish not in FINISH_ROUGHNESS:
            self.warn(f"unknown surface finish '{finish}' on '{_name(elem)}'; assumed ordinary paint")
        return FINISH_ROUGHNESS.get(finish, DEFAULT_ROUGHNESS)

    # motor mounts
    def mount(self, elem, x_front, length, positions, radius):
        mount = elem.find("motormount")
        if mount is None:
            return
        self.mount_count += len(positions)
        config = self.rocket.config_id
        motor = next((m for m in mount.findall("motor") if m.get("configid") == config), None)
        if self.fill_motor:
            diameter = _num(motor, "diameter", 0.0) if motor is not None else 0.0
            length_m = _num(motor, "length", 0.0) if motor is not None else 0.0
            ref = MotorRef(self.fill_motor, "", diameter, length_m)
        elif motor is not None:
            ref = MotorRef(_text(motor, "designation"), _text(motor, "manufacturer"),
                           _num(motor, "diameter"), _num(motor, "length"), _text(motor, "digest"))
        else:
            if _name(elem) not in self.empty_mounts:
                self.empty_mounts.append(_name(elem))
            return
        overhang = _num(mount, "overhang")
        event = _text(mount, "ignitionevent", "automatic")
        delay = _num(mount, "ignitiondelay")
        for override in mount.findall("ignitionconfiguration"):
            if override.get("configid") == config:
                event = _text(override, "ignitionevent", event)
                delay = _num(override, "ignitiondelay", delay)
        # the ejection charge fires this long after burnout; 'none' is a plugged motor
        ejection = _optional(motor, "delay") if motor is not None else None
        for y, z in positions:
            self.rocket.slots.append(MotorSlot(_name(elem) + self.suffix, y, z,
                                               x_front + length + overhang,
                                               radius, ref, event.lower(), delay, ejection,
                                               self.stage))

    def protuberance(self, elem, parent, previous_end, count, spacing):
        """Note a rail button or launch lug for its drag."""
        if elem.tag == "launchlug":
            outer = _num(elem, "radius", _num(elem, "outerradius", 0.0025))
            inner = max(outer - _num(elem, "thickness", 0.0005), 0.0)
            for _ in range(count):
                self.rocket.lugs.append(LaunchLug(_num(elem, "length", 0.03), inner, outer,
                                                  self.roughness(elem), self.stage))
            return
        height = _num(elem, "height", 0.0097) + _num(elem, "screwheight", 0.0)
        waist = max(_num(elem, "height", 0.0097) - _num(elem, "baseheight", 0.002)
                    - _num(elem, "flangeheight", 0.002), 0.0)
        outer = _num(elem, "outerdiameter", 0.0097)
        inner = _num(elem, "innerdiameter", 0.008)
        # OpenRocket places a button as a point, with no length along the body
        x = _axial_station(elem, parent.x, parent.length, 0.0, previous_end)
        for i in range(count):
            self.rocket.buttons.append(RailButton(x + i * spacing, height, outer, inner, waist,
                                                  self.stage))

    def recovery_device(self, elem, density):
        """Drag and deployment of a parachute or streamer, as OpenRocket computes them."""
        name = _name(elem) + self.suffix
        if elem.tag == "parachute":
            diameter = _num(elem, "diameter", 0.3)
            area = math.pi * (diameter / 2) ** 2
            auto_cd = 0.8  # Parachute.DEFAULT_CD; OpenRocket does not compute parachute drag
        else:
            length = _num(elem, "striplength", 0.5)
            area = length * _num(elem, "stripwidth", 0.05)
            # Streamer.getComponentCD, which depends on the material's surface density
            auto_cd = min(0.034 * ((density + 0.025) / 0.105) * (length + 1) / max(length, 1e-9), 0.4)
        cd_text = _text(elem, "cd", "auto").lower()
        cd_auto = cd_text.startswith("auto")
        cd = _number(cd_text)
        if cd_auto and (elem.tag == "streamer" or cd is None):
            cd = auto_cd  # a streamer's automatic value is always recomputed
        event = _text(elem, "deployevent", "ejection").lower()
        altitude = _num(elem, "deployaltitude", 200.0)
        delay = _num(elem, "deploydelay", 0.0)
        for override in elem.findall("deploymentconfiguration"):
            if override.get("configid") == self.rocket.config_id:
                event = _text(override, "deployevent", event).lower()
                altitude = _num(override, "deployaltitude", altitude)
                delay = _num(override, "deploydelay", delay)
        event = event.replace("_", "")
        if event not in DEPLOY_EVENTS:
            self.warn(f"'{name}' deploys at {event}, which ClusterDuck does not fly; "
                      "it is never deployed")
            event = "never"
        if area <= 0 or cd <= 0:
            self.warn(f"'{name}' has no drag area; it is ignored in the descent")
            return
        self.rocket.recovery.append(RecoveryDevice(name, elem.tag, area, cd, cd_auto, event,
                                                   altitude, delay, _text(elem, "id"), self.stage))

    def children(self, elem, parent):
        items = []
        previous_end = parent.x
        siblings = _subcomponents(elem)
        for child in siblings:
            made, end = self.component(child, parent, previous_end, siblings)
            items.extend(made)
            previous_end = end
        return items

    def component(self, elem, parent, previous_end, siblings):
        tag = elem.tag
        name = _name(elem)
        if tag in FIN_TAGS:
            return self.fin_set(elem, parent, previous_end)
        if tag in ASSEMBLY_TAGS:
            return self.assembly(elem, parent, previous_end)

        if tag == "innertube":
            length = _num(elem, "length")
            radius = _num(elem, "outerradius", parent.inner_radius)
            thickness = _num(elem, "thickness", 0.0005)
            x = _axial_station(elem, parent.x, parent.length, length, previous_end, "bottom")
            local = _cluster_positions(elem, radius, self.rocket.warnings)
            positions = [(py + y, pz + z) for py, pz in parent.offsets for y, z in local]
            own = [_tube(name, _density(elem, 680.0), x, length, radius, thickness, y, z)
                   for y, z in positions]
            self.mount(elem, x, length, positions, radius)
            inner = _Parent(x, length, radius, max(radius - thickness, 0.0), positions)
            made = self.children(elem, inner)
            return _apply_overrides(elem, own, made, x, length), x + length

        count = max(int(_num(elem, "instancecount", 1)), 1)
        spacing = _num(elem, "instanceseparation", 0.0)
        radial = _num(elem, "radialposition", 0.0)
        direction = math.radians(_num(elem, "radialdirection", _num(elem, "angleoffset", 0.0)))
        dy, dz = radial * math.cos(direction), radial * math.sin(direction)

        if tag in ("tubecoupler", "engineblock", "centeringring", "bulkhead"):
            length = _num(elem, "length")
            outer = _num(elem, "outerradius", parent.inner_radius)
            density = _density(elem, 680.0)
            x = _axial_station(elem, parent.x, parent.length, length, previous_end)
            own = []
            for i in range(count):
                for py, pz in parent.offsets:
                    xi = x + i * spacing
                    if tag in ("tubecoupler", "engineblock"):
                        item = _tube(name, density, xi, length, outer,
                                     _num(elem, "thickness", 0.001), py + dy, pz + dz)
                    else:
                        inner = 0.0
                        holes = 0.0
                        if tag == "centeringring":
                            inner = _optional(elem, "innerradius")
                            if inner is None:
                                inner = max((_num(s, "outerradius") for s in siblings
                                             if s.tag == "innertube"), default=0.0)
                            for s in siblings:
                                if s.tag == "innertube":
                                    r = _num(s, "outerradius")
                                    n = len(_cluster_positions(s, r, self.rocket.warnings))
                                    holes += n * math.pi * r * r
                        hole_area = max(math.pi * inner**2, holes)
                        face = max(math.pi * outer**2 - hole_area, 0.0)
                        item = _annulus_item(name, density * face * length, xi, length, outer,
                                             inner, py + dy, pz + dz)
                    own.append(item)
            made = []
            if _subcomponents(elem):
                inner_radius = max(outer - _num(elem, "thickness", 0.001), 0.0)
                made = self.children(elem, _Parent(x, length, outer, inner_radius, parent.offsets))
            return _apply_overrides(elem, own, made, x, length), x + length

        if tag in ("masscomponent", "parachute", "streamer", "shockcord"):
            length = _num(elem, "packedlength", 0.025)
            radius = _num(elem, "packedradius", parent.inner_radius * 0.8)
            x = _axial_station(elem, parent.x, parent.length, length, previous_end)
            if tag == "masscomponent":
                mass = _num(elem, "mass")
            elif tag == "parachute":
                diameter = _num(elem, "diameter", 0.3)
                mass = math.pi * diameter**2 / 4 * _density(elem, 0.067)
                mass += (_num(elem, "linecount", 6) * _num(elem, "linelength", 0.3)
                         * _density(elem, 0.0018, "linematerial"))
            elif tag == "streamer":
                mass = (_num(elem, "striplength", 0.5) * _num(elem, "stripwidth", 0.05)
                        * _density(elem, 0.067))
            else:
                mass = _num(elem, "cordlength", 0.4) * _density(elem, 0.0018)
            if tag in ("parachute", "streamer"):
                self.recovery_device(elem, _density(elem, 0.067))
            own = [_annulus_item(name, mass / len(parent.offsets), x, length, radius, 0.0,
                                 py + dy, pz + dz) for py, pz in parent.offsets]
            return _apply_overrides(elem, own, [], x, length), x + length

        if tag in ("launchlug", "railbutton"):
            if tag == "launchlug":
                length = _num(elem, "length", 0.03)
                radius = _num(elem, "radius", _num(elem, "outerradius", 0.0025))
                thickness = _num(elem, "thickness", 0.0005)
                mass = _density(elem, 680.0) * math.pi * (radius**2 - max(radius - thickness, 0) ** 2) * length
            else:
                radius = _num(elem, "outerdiameter", 0.01) / 2
                length = 2 * radius
                mass = 0.6 * _density(elem, 1400.0) * math.pi * radius**2 * _num(elem, "height", 0.01)
            x = _axial_station(elem, parent.x, parent.length, length, previous_end)
            own = []
            for i in range(count):
                arm = parent.outer_radius + radius
                own.append(_annulus_item(name, mass, x + i * spacing, length, radius, 0.0,
                                         arm * math.cos(direction), arm * math.sin(direction)))
                self.rocket.guides.append(x + i * spacing + length)
            self.protuberance(elem, parent, previous_end, count, spacing)
            return _apply_overrides(elem, own, [], x, length), x + length

        self.warn(f"component '{name}' ({tag}) is not supported and was ignored, "
                  "including anything attached to it")
        return [], previous_end

    def body_chain(self, bodies, radii, x, chain, offsets):
        """Lay body components end to end from station x, on a body whose axis is at offsets[0].
        Returns their mass items and their segments."""
        rocket = self.rocket
        oy, oz = offsets[0]
        items, made_segments = [], []
        for elem, (fore, aft) in zip(bodies, radii):
            length = _num(elem, "length")
            name = _name(elem)
            shape = "conical" if elem.tag == "bodytube" else _text(elem, "shape", "conical").lower()
            if elem.tag == "nosecone" and chain == 0 and not any(s.chain == 0 for s in rocket.segments):
                rocket.nose_shape = shape
            default_param = {"ogive": 1.0, "power": 0.5, "parabolic": 1.0}.get(shape, 0.0)
            param = _num(elem, "shapeparameter", default_param)
            xs, rs = make_profile(shape, param, length, fore, aft)
            thickness_text = _text(elem, "thickness", "0.001")
            thickness = None if thickness_text == "filled" else _num(elem, "thickness", 0.001)
            segment = BodySegment(elem.tag, name, x, length, xs, rs, thickness, shape, param,
                                  self.roughness(elem), self.stage, chain, oy, oz)
            rocket.segments.append(segment)
            made_segments.append(segment)
            density = _density(elem, 680.0)
            own = [_shell_item(name, segment, density)]

            for end, prefix in (("fore", "foreshoulder"), ("aft", "aftshoulder")):
                shoulder = _num(elem, prefix + "length")
                sr = _num(elem, prefix + "radius")
                if shoulder > 0 and sr > 0:
                    st = _num(elem, prefix + "thickness", 0.001)
                    at = x - shoulder if end == "fore" else x + length
                    own.append(_tube(name + " shoulder", density, at, shoulder, sr, st))
                    if _flag(elem, prefix + "capped"):
                        cap = density * math.pi * sr**2 * st
                        own.append(_annulus_item(name + " shoulder cap", cap,
                                                 at if end == "fore" else at + shoulder - st,
                                                 st, sr, 0.0))
            for item in own:  # a booster or pod sits off the centreline
                item.y += oy
                item.z += oz

            outer = float(max(fore, aft))
            if elem.tag == "bodytube":
                inner = max(outer - (thickness if thickness is not None else outer), 0.0)
                self.mount(elem, x, length, offsets[:1], inner)
            else:
                inner = max((fore + aft) / 2 - (thickness or 0.0), 0.0)
            made = self.children(elem, _Parent(x, length, outer, inner, offsets[:1], segment))
            items.extend(_apply_overrides(elem, own, made, x, length))
            x += length
        return items, made_segments

    def assembly(self, elem, parent, previous_end):
        """A booster set (a stage beside the one it hangs from) or a pod set: copies of a few
        bodies set round a body tube, each with its own fins, motors and recovery devices. OpenRocket
        gives every copy the same ignition, separation and deployment settings."""
        name = _name(elem)
        booster = elem.tag == "parallelstage"
        if booster and id(elem) not in self.numbers:
            return [], previous_end  # switched off in this motor configuration
        bodies = [c for c in _subcomponents(elem) if c.tag in BODY_TAGS]
        for other in _subcomponents(elem):
            if other.tag not in BODY_TAGS:
                self.warn(f"'{_name(other)}' ({other.tag}) set directly in '{name}' was ignored")
        if not bodies:
            self.warn(f"'{name}' has no body tube or nose cone and was ignored")
            return [], previous_end
        count = max(int(_num(elem, "instancecount", 1)), 1)
        radii = _body_radii(bodies, self.rocket.warnings)
        total = sum(_num(b, "length") for b in bodies)
        x0 = _axial_station(elem, parent.x, parent.length, total, previous_end, "bottom")

        # how far the axis of each copy is from the parent's: OpenRocket's radius methods
        tubes = [max(pair) for b, pair in zip(bodies, radii) if b.tag != "nosecone"]
        bounding = max(tubes) if tubes else max(max(pair) for pair in radii)
        offset = elem.find("radiusoffset")
        method = (offset.get("method", "relative") if offset is not None else "relative").lower()
        value = (_number(offset.text) or 0.0) if offset is not None else _num(elem, "radialposition")
        on_tube = parent.segment is not None and parent.segment.kind == "bodytube"
        surface = parent.outer_radius if on_tube else 0.0
        if method == "coaxial":
            distance = 0.0
        elif method == "free":
            distance = value
        elif method == "surface":
            distance = surface + bounding
        else:
            distance = value + surface + bounding
        angle_method = (elem.find("angleoffset").get("method", "relative")
                        if elem.find("angleoffset") is not None else "relative").lower()
        start = 0.0 if angle_method == "fixed" else math.radians(_num(elem, "angleoffset"))
        step = 2 * math.pi / count

        copies = [(py + distance * math.cos(start + i * step), pz + distance * math.sin(start + i * step))
                  for py, pz in parent.offsets for i in range(count)]
        number = self.numbers.get(id(elem)) if booster else None
        if booster:
            self.rocket.stages[number].copies = len(copies)
        saved = self.stage, self.suffix
        if booster:
            self.stage = number
        items = []
        for k, (y, z) in enumerate(copies):
            self.suffix = f" ({k + 1} of {len(copies)})" if len(copies) > 1 else ""
            self.chains += 1
            made, _ = self.body_chain(bodies, radii, x0, self.chains, [(y, z)])
            items.extend(made)
        self.stage, self.suffix = saved
        items = _apply_overrides(elem, [], items, x0, total)
        if booster:
            for item in items:
                item.stage = number
            self.extra_items.extend(items)
            return [], previous_end
        return items, previous_end

    def fin_set(self, elem, parent, previous_end):
        name = _name(elem)
        count = int(_num(elem, "instancecount", _num(elem, "fincount", 3)))
        thickness = _num(elem, "thickness", 0.003)
        section = _text(elem, "crosssection", "square").lower()
        tip = sweep = None
        if elem.tag == "trapezoidfinset":
            root = _num(elem, "rootchord")
            tip = _num(elem, "tipchord")
            sweep = _num(elem, "sweeplength")
            height = _num(elem, "height")
            points = [(0, 0), (sweep, height), (sweep + tip, height), (root, 0)]
        elif elem.tag == "ellipticalfinset":
            root = _num(elem, "rootchord")
            height = _num(elem, "height")
            theta = np.linspace(0, math.pi, 91)
            points = list(zip(root / 2 * (1 - np.cos(theta)), height * np.sin(theta)))
        else:
            outline = elem.find("finpoints")
            points = [(float(p.get("x")), float(p.get("y")))
                      for p in (outline.findall("point") if outline is not None else [])]
            if len(points) < 3:
                self.warn(f"fin set '{name}' has no outline and was ignored")
                return [], previous_end
            root = points[-1][0] - points[0][0]
        x = _axial_station(elem, parent.x, parent.length, root, previous_end, "bottom")
        radius = parent.outer_radius
        if parent.segment is not None:
            radius = parent.segment.radius_at(x + root / 2)
        angle = math.radians(_num(elem, "angleoffset", _num(elem, "rotation", 0.0)))
        try:
            fins = FinSet(name, count, angle, math.radians(_num(elem, "cant", 0.0)), thickness,
                          section, x, root, radius, np.array(points, dtype=float),
                          self.roughness(elem), tip, sweep, parent.segment)
        except ValueError as exc:
            self.warn(str(exc))
            return [], previous_end
        fins.stage = self.stage
        if parent.segment is not None:
            fins.y, fins.z = parent.segment.y, parent.segment.z
            self.rocket.fins.append(fins)

        density = _density(elem, 630.0)
        volume = fins.area * thickness * FIN_VOLUME_FACTOR.get(section, 1.0)
        volume += _num(elem, "tablength") * _num(elem, "tabheight") * thickness
        fillet = _num(elem, "filletradius")
        glue = 2 * (1 - math.pi / 4) * fillet**2 * abs(root)
        mass = (density * volume + _density(elem, density, "filletmaterial") * glue) * count
        arm = radius + fins.y_mac
        y, z = fins.y, fins.z
        if count == 1:
            y, z = y + arm * math.cos(angle), z + arm * math.sin(angle)
        own = [MassItem(name, mass, x + fins.x_centroid, y, z,
                        i_axial=mass * (arm**2 + fins.span**2 / 12),
                        i_trans=mass * (arm**2 / 2 + root**2 / 12))]
        return _apply_overrides(elem, own, [], x, root), x + root


def _set_radius(elem, tag):
    """A radius the design gives, or None where it is automatic. A file keeps the value OpenRocket
    last worked out beside the word ("auto 0.025"), which is often out of date: OpenRocket ignores
    it and works the radius out again from the parts alongside, and so does ClusterDuck."""
    return None if _text(elem, tag).startswith("auto") else _optional(elem, tag)


def _body_radii(bodies, warnings):
    """Resolve fore/aft radius of every body component, including 'auto' values."""
    radii = []
    for elem in bodies:
        if elem.tag == "bodytube":
            r = _set_radius(elem, "radius")
            radii.append([r, r])
        elif elem.tag == "nosecone":
            pair = [0.0, _set_radius(elem, "aftradius")]
            if _flag(elem, "isflipped"):
                pair.reverse()
            radii.append(pair)
        else:
            radii.append([_set_radius(elem, "foreradius"), _set_radius(elem, "aftradius")])
    for _ in range(len(radii) + 1):
        for i, elem in enumerate(bodies):
            before = radii[i - 1][1] if i > 0 else None
            after = radii[i + 1][0] if i + 1 < len(radii) else None
            if elem.tag == "bodytube":
                if radii[i][0] is None:
                    value = before if before is not None else after
                    radii[i] = [value, value]
            else:
                if radii[i][0] is None:
                    radii[i][0] = before
                if radii[i][1] is None:
                    radii[i][1] = after
    for i, pair in enumerate(radii):
        for j in (0, 1):
            if pair[j] is None:  # nothing alongside to take it from: OpenRocket's 25 mm
                warning = f"could not resolve the radius of '{_name(bodies[i])}'; assumed 25 mm"
                if warning not in warnings:
                    warnings.append(warning)
                pair[j] = 0.025
    return radii


def config_title(rocket_element, config_id, name):
    """A motor configuration's name, or for one with no name the motors it puts in the mounts
    ("H128W, I284W"), as OpenRocket shows it, instead of its long id."""
    name = (name or "").strip()
    if name or not config_id:
        return name
    motors = []
    for motor in rocket_element.iter("motor"):
        designation = _text(motor, "designation")
        if motor.get("configid") == config_id and designation and designation not in motors:
            motors.append(designation)
    return ", ".join(motors) if motors else "no motors"


def _choose_config(configs, used_ids, wanted):
    if wanted:
        for index, (cid, name, _) in enumerate(configs, start=1):
            if wanted in (cid, name, str(index)):
                return cid, name
        listing = ", ".join(f"{i}: {c[1] or c[0]}" for i, c in enumerate(configs, start=1))
        raise OrkError(f"motor configuration '{wanted}' not found. Available: {listing or 'none'}")
    for cid, name, default in configs:
        if default and cid in used_ids:
            return cid, name
    for cid, name, _ in configs:
        if cid in used_ids:
            return cid, name
    if used_ids:
        return sorted(used_ids)[0], ""
    if configs:
        return configs[0][0], configs[0][1]
    return "", ""


def _stage_tree(rocket_element):
    """The stages of a design in OpenRocket's order, which is down the tree of components: a set of
    boosters on a stage comes right after the stage it is on, before the next stage in line.
    Returns [element, the stage it hangs from or None, is it a booster set] for each, the stages
    numbered by position."""
    found = []

    def walk(element, parent):
        previous = None  # the stage in line above, for stages that are children of the rocket
        for child in _subcomponents(element):
            if child.tag in ("stage", "parallelstage"):
                number = len(found)
                above = previous if (element is rocket_element and child.tag == "stage") else parent
                found.append([child, above, child.tag == "parallelstage"])
                if element is rocket_element and child.tag == "stage":
                    previous = number
                walk(child, number)
            else:
                walk(child, parent)

    walk(rocket_element, None)
    return found


def _switched_off(rocket_element, config_id):
    """Numbers of the stages this motor configuration leaves out."""
    off = set()
    for config in rocket_element.findall("motorconfiguration"):
        if config.get("configid") == config_id:
            for flag in config.findall("stage"):
                if flag.get("active") == "false" and (flag.get("number") or "").isdigit():
                    off.add(int(flag.get("number")))
    return off


def _read_stage(element, number, config_id, warnings):
    """A stage and, from the second on, when it separates from the stage above."""
    stage = Stage(_name(element), number)
    if number == 0:
        return stage
    event = _text(element, "separationevent", "ejection")
    altitude = _num(element, "separationaltitude", 200.0)
    delay = _num(element, "separationdelay", 0.0)
    for override in element.findall("separationconfiguration"):
        if override.get("configid") == config_id:
            event = _text(override, "separationevent", event)
            altitude = _num(override, "separationaltitude", altitude)
            delay = _num(override, "separationdelay", delay)
    event = event.lower().replace("_", "")
    if event not in SEPARATION_EVENTS:
        warnings.append(f"stage '{stage.name}' separates at '{event}', which ClusterDuck does "
                        "not fly: it is never separated")
        event = "never"
    stage.separation, stage.separation_altitude, stage.separation_delay = event, altitude, delay
    return stage


def _sound_gusts(rocket):
    """Keep the saved gust level only where it is a sensible share of the mean wind. For a calm
    wind that still varies OpenRocket writes a very large one, which would be flown as a gale if
    a wind speed were then typed."""
    gusts = rocket.conditions.get("turbulence")
    if gusts is None:
        return
    if abs(rocket.conditions.get("wind", 2.0)) < 0.1:
        del rocket.conditions["turbulence"]
    elif gusts > 1.0:
        rocket.conditions["turbulence"] = 1.0
        rocket.warnings.append("the design's wind gusts by more than its mean speed; the gusts "
                               "are flown at 100 % of it")


def _wind_from(rocket, direction):
    """Keep a saved wind direction: radians in the file, the compass bearing it comes from."""
    if direction is not None:
        rocket.conditions["wind_from"] = round(math.degrees(direction) % 360, 6) % 360


def _read_wind_levels(wind, rocket):
    """OpenRocket's multi-level wind: metres, m/s and radians; the direction is where the wind
    comes from."""
    levels = {}
    for level in wind.findall("windlevel"):
        values = [_number(level.get(name))
                  for name in ("altitude", "speed", "direction", "standarddeviation")]
        if any(v is None for v in values[:3]):
            rocket.warnings.append("a wind level saved in the design could not be read")
            continue
        altitude, speed, direction, deviation = values
        if speed < 0:  # OpenRocket reverses a negative speed
            speed, direction = -speed, direction + math.pi
        levels[altitude] = (altitude, speed, math.degrees(direction) % 360, abs(deviation or 0.0))
    if levels:
        rocket.conditions["wind_levels"] = tuple(levels[key] for key in sorted(levels))
        reference = (wind.get("altituderef") or "msl").strip().lower()
        rocket.conditions["altitude_ref"] = "agl" if reference == "agl" else "msl"


def _read_atmosphere(element, rocket):
    """The launch temperature (K) and pressure (Pa) of OpenRocket's "extended ISA"."""
    if element is None or (element.get("model") or "").lower() != "extendedisa":
        return
    for key, tag in (("temperature", "basetemperature"), ("pressure", "basepressure")):
        value = _optional(element, tag)
        if value is not None and value > 0:
            rocket.conditions[key] = value


def _read_saved_flight(simulations, rocket):
    """What OpenRocket's own simulation of this configuration flew: its summary, its events
    (deployments named after their devices) and where it landed."""
    names = {device.id: device.name for device in rocket.recovery if device.id}
    for simulation in simulations:
        if simulation.get("status", "").lower() in ("outdated", "notsimulated", "external"):
            continue
        data = simulation.find("flightdata")
        branch = data.find("databranch") if data is not None else None
        if branch is None:
            continue
        saved = {key: _number(data.get(key)) for key in
                 ("maxaltitude", "timetoapogee", "flighttime", "groundhitvelocity",
                  "deploymentvelocity")}
        events = []
        for event in branch.findall("event"):
            kind, time = event.get("type", ""), _number(event.get("time"))
            if time is None or kind in ("simwarn",):
                continue
            events.append((kind, time, names.get(event.get("source"), "")))
        saved["events"] = events
        types = [t.strip().lower().replace("_", " ") for t in branch.get("types", "").split(",")]
        columns = [(("position x", "position east of launch"), "east"),
                   (("position y", "position north of launch"), "north")]
        points = branch.findall("datapoint")
        if points:
            last = (points[-1].text or "").split(",")
            for aliases, key in columns:
                index = next((types.index(a) for a in aliases if a in types), None)
                if index is not None and index < len(last):
                    saved["landing_" + key] = _number(last[index])
        rocket.saved_flight = saved
        return


def _read_simulations(root, rocket):
    section = root.find("simulations")
    if section is None:
        return
    simulations = section.findall("simulation")
    matching = [s for s in simulations
                if _text(s.find("conditions"), "configid") == rocket.config_id]
    for simulation in (matching or simulations)[:1]:
        conditions = simulation.find("conditions")
        if conditions is None:
            continue
        for key, tag in (("rail_length", "launchrodlength"), ("rail_angle", "launchrodangle"),
                         ("rail_azimuth", "launchroddirection"), ("wind", "windaverage"),
                         ("turbulence", "windturbulence"), ("altitude", "launchaltitude"),
                         ("latitude", "launchlatitude"), ("longitude", "launchlongitude")):
            value = _optional(conditions, tag)
            if value is not None:
                rocket.conditions[key] = value
        _wind_from(rocket, _optional(conditions, "winddirection"))
        for wind in conditions.findall("wind"):
            speed = _optional(wind, "speed")
            if wind.get("model") == "average":
                if speed is not None:
                    rocket.conditions["wind"] = speed
                _wind_from(rocket, _optional(wind, "direction"))
                deviation = _optional(wind, "standarddeviation")
                if deviation is not None and speed:
                    rocket.conditions["turbulence"] = abs(deviation / speed)
            elif wind.get("model") == "multilevel":
                _read_wind_levels(wind, rocket)
        _sound_gusts(rocket)
        if (_text(conditions, "launchintowind") or "").strip().lower() == "true":
            rocket.conditions["into_wind"] = True  # the rail is aimed at the wind, whatever it is
        # which of the saved wind settings the simulation flies
        if (_text(conditions, "windmodeltype") or "").strip().lower() == "multilevel":
            rocket.conditions["wind_model"] = "multilevel"
        _read_atmosphere(conditions.find("atmosphere"), rocket)
        warning = _optional(conditions, "recoveryspeedwarning")
        if warning is not None and warning > 0:
            rocket.recovery_speed_warning = warning
    _read_saved_flight(matching, rocket)
    unrecognised = False
    for simulation in matching:
        if simulation.get("status", "").lower() in ("outdated", "notsimulated", "external"):
            continue
        branch = simulation.find("flightdata/databranch")
        if branch is None:
            continue
        # file format 1.11 names the columns 'cg_location', earlier formats 'CG location'
        types = [t.strip().lower().replace("_", " ") for t in branch.get("types", "").split(",")]
        if "mass" not in types or "cg location" not in types:
            unrecognised = True
            continue
        i_mass, i_cg = types.index("mass"), types.index("cg location")
        for point in branch.findall("datapoint"):
            values = (point.text or "").split(",")
            if len(values) <= max(i_mass, i_cg):
                continue
            mass, cg = _number(values[i_mass]), _number(values[i_cg])
            if mass is not None and cg is not None and mass > 0:
                rocket.saved_launch_mass, rocket.saved_launch_cg = mass, cg
                return
    if unrecognised:
        rocket.warnings.append("the saved simulation has flight data, but its mass and CG columns "
                               "were not recognised; they were not used")


def _not_used(element, parser):
    """Say which settings of the design that change how it flies are not used here."""
    everything = list(element.iter())
    named = lambda found: ", ".join(f"'{_name(e)}'" for e in found[:4]) \
        + (f" and {len(found) - 4} more" if len(found) > 4 else "")  # noqa: E731
    dragged = [e for e in everything if e.find("overridecd") is not None]
    if dragged:
        parser.warn(f"a drag coefficient set by hand in OpenRocket, on {named(dragged)}, is not "
                    "used: heights and speeds will differ. --cd sets one for the whole rocket")
    nozzles = [e for e in everything if _num(e, "nozzleexitdiameter") > 0]
    if nozzles:
        parser.warn(f"the nozzle exit diameter set on {named(nozzles)} is not used")
    reference = _text(element, "referencetype", "maximum").lower()
    if reference not in ("", "maximum"):
        parser.warn(f"the design measures its calibres from a {reference} reference diameter; "
                    "ClusterDuck uses the widest body, so static margins read differently")
    clipped = [e for e in element.iter("transition") if _flag(e, "shapeclipped")
               and _text(e, "shape", "conical").lower() != "conical"]
    if clipped:
        parser.warn(f"{named(clipped)}: the clipped outline of a curved transition is drawn "
                    "unclipped, so its mass and drag differ a little")


def _several_simulations(root, rocket):
    """Say which saved simulation's launch conditions are flown, where the design has several
    for the configuration and they differ."""
    section = root.find("simulations")
    if section is None:
        return
    keys = ("launchrodlength", "launchrodangle", "launchroddirection", "windaverage",
            "winddirection", "launchaltitude", "windmodeltype")
    matching = [s for s in section.findall("simulation")
                if _text(s.find("conditions"), "configid") == rocket.config_id]
    seen = {tuple(_text(s.find("conditions"), key) for key in keys) for s in matching}
    if len(seen) > 1:
        rocket.warnings.append(f"the design saves {len(matching)} simulations of this "
                               "configuration with different launch conditions; those of "
                               f"'{_text(matching[0], 'name') or 'the first'}' are used")


def load_rocket(path, config=None, fill_motor=None):
    """Parse an .ork file.

    config     -- motor configuration id, name or 1-based number (default: the file's default)
    fill_motor -- motor designation to place in every motor mount, replacing the file's motors
    """
    root = load_xml(path)
    element = root.find("rocket")
    if element is None:
        raise OrkError("the file has no <rocket> element")
    rocket = Rocket(name=_name(element))
    rocket.configs = [(c.get("configid"), config_title(element, c.get("configid"), _text(c, "name")),
                       c.get("default") == "true")
                      for c in element.findall("motorconfiguration")]
    used = {m.get("configid") for m in element.iter("motor") if m.get("configid")}
    rocket.config_id, rocket.config_name = _choose_config(rocket.configs, used, config)
    rocket.config_name = rocket.config_name or config_title(element, rocket.config_id, "")
    if fill_motor:
        rocket.config_name = f"{fill_motor} in every motor mount"

    parser = _Parser(rocket, fill_motor)
    for extra in _subcomponents(element):
        if extra.tag != "stage":
            parser.warn(f"'{_name(extra)}' ({extra.tag}) was ignored")
    # the stages, numbered as OpenRocket numbers them; those this configuration switches off
    # are left out, with the stages that hang from them
    tree = _stage_tree(element)
    off = _switched_off(element, rocket.config_id) - {0}
    for original, (stage_element, above, _) in enumerate(tree):
        if above in off:
            off.add(original)
    kept = [i for i in range(len(tree)) if i not in off]
    number_of = {original: number for number, original in enumerate(kept)}
    for original in sorted(off):
        if original < len(tree):
            parser.warn(f"stage {original} ('{_name(tree[original][0])}') is switched off in this "
                        "motor configuration and is left out")
    rocket.stages = []
    for original in kept:
        stage_element, above, booster = tree[original]
        stage = _read_stage(stage_element, number_of[original], rocket.config_id, rocket.warnings)
        stage.parent = number_of.get(above)
        stage.booster = booster
        rocket.stages.append(stage)
        parser.numbers[id(stage_element)] = stage.number
    in_line = [s.number for s in rocket.stages if not s.booster]
    for stage in rocket.stages:
        stage.launch = stage.booster or stage.number == in_line[-1]
        if stage.booster and stage.number < in_line[-1]:
            # OpenRocket separates a stage together with every stage numbered after it
            parser.warn(f"booster set '{stage.name}' is numbered before the stage '"
                        f"{rocket.stages[in_line[-1]].name}' in line below it; OpenRocket drops "
                        "that stage as well when the set separates, ClusterDuck does not")
    stages = [tree[original][0] for original in kept if not tree[original][2]]  # in line
    bodies = []
    for stage in stages:
        for elem in _subcomponents(stage):
            if elem.tag in BODY_TAGS:
                bodies.append((stage, elem))
            elif elem.tag not in ASSEMBLY_TAGS:
                parser.warn(f"'{_name(elem)}' ({elem.tag}) was ignored")
    if not bodies:
        raise OrkError("no nose cone or body tubes found")
    radii = _body_radii([b[1] for b in bodies], rocket.warnings)

    x = 0.0
    for stage in stages:
        mine = [(elem, pair) for (st, elem), pair in zip(bodies, radii) if st is stage]
        if not mine:
            continue
        parser.stage = parser.numbers[id(stage)]
        items, made_segments = parser.body_chain([e for e, _ in mine], [p for _, p in mine], x, 0,
                                                 [(0.0, 0.0)])
        x = made_segments[-1].x + made_segments[-1].length
        made = _apply_overrides(stage, [], items, min(s.x for s in made_segments), 0.0)
        for item in made:
            item.stage = parser.stage
        rocket.mass_items.extend(made)
    rocket.mass_items.extend(parser.extra_items)
    _not_used(element, parser)
    if parser.empty_mounts and rocket.slots:
        parser.warn("no motor in this configuration for the mount "
                    + ", ".join(f"'{name}'" for name in parser.empty_mounts)
                    + ": flown empty")
    rocket.slots.sort(key=lambda slot: slot.stage)  # the motors of the top stages come first

    if not rocket.slots:
        if parser.mount_count == 0:
            raise OrkError("the design has no motor mounts")
        raise OrkError("no motors are loaded in this configuration; choose another with --config "
                       "or fill every mount with --motor NAME")
    if combine(rocket.mass_items).mass <= 0:
        raise OrkError("the estimated structural mass is zero; check materials or use --dry-mass")
    _read_simulations(root, rocket)
    _several_simulations(root, rocket)
    return rocket
