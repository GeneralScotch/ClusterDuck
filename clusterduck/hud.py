"""The information bar along the bottom of the animation, laid out like a launch webcast: which
motors are burning, which way the body is pointing, a timeline of events with the clock, and speed
and altitude dials, with the ClusterDuck logo faded in the corner.

Drawn with Pillow as one picture, which gui/gl.py lays over the 3D view. Nothing here touches the
screen.
"""

from __future__ import annotations

import math
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFont

LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets",
                    "clusterduck-logo-256.png")
HEIGHT = 120        # of the bar, in pixels at 96 dots to the inch
FITS = 840          # a view narrower than this has the bar drawn smaller
LOGO_SIZE = 56
OPACITY = 0.65      # of the logo
SPREAD = 2.0        # s: events nearer than this on the timeline are about evenly spaced
REACH = 150.0       # s either side of now that the timeline reaches
MERGED = 0.3        # s: the same thing this soon again is not listed twice

WHITE = (255, 255, 255, 255)
SOFT = (205, 209, 216, 255)
DIM = (128, 134, 144, 255)
RED = (236, 86, 74, 255)
DISC = (10, 12, 16, 170)
RIM = (150, 156, 166, 110)

# what a kind of event is called on the timeline, and how much it matters when names crowd
_NAMES = {"burnout": ("BURNOUT", 3), "apogee": ("APOGEE", 0), "landing": ("LANDING", 1),
          "failed": ("NO IGNITION", 1), "held": ("HELD OFF", 1), "end": ("END", 1)}


def fit(width, dpi=1.0):
    """The size to draw the bar at in a view this wide, on a screen scaled by dpi."""
    return max(min(dpi, width / FITS), 0.3)


def short_name(event, meta):
    """(what the timeline calls an event, how much it matters), or None to leave it off."""
    kind = event["kind"]
    if kind == "ignition":
        return ("LIFTOFF", 0) if event["t"] < 0.5 else ("IGNITION", 2)
    if kind == "separation":
        booster = meta["stages"][event["stage"]]["booster"]
        return ("BOOSTER SEP" if booster else "STAGE SEP"), 0
    if kind == "deploy":
        device = meta["devices"][event["device"]]
        name = device["name"].lower()
        if device["kind"] == "streamer":
            return "STREAMER", 2
        return ("DROGUE" if "drogue" in name else "MAIN" if "main" in name else "CHUTE"), 2
    return _NAMES.get(kind)


def timeline(animation, body, left):
    """The events of one body's story, as (t, name, how much it matters). The story of a stage
    that has left begins with that of the rocket it was part of, up to the time it left."""
    found = []
    for event in animation.events:
        if body == 0:
            mine = event["body"] == 0 or event["kind"] == "separation"
        else:
            mine = event["body"] == body or (event["body"] == 0 and event["t"] <= left + 1e-9)
        named = short_name(event, animation.meta) if mine else None
        if named is None:
            continue
        if any(name == named[0] and event["t"] - t <= MERGED for t, name, _ in found):
            continue
        found.append((float(event["t"]), *named))
    return found


def fitted(words, font, room):
    """The line under the clock: the design, the body and what it is doing. A long design name is
    cut short first, then words are left off from the front."""
    def line(words):
        return "   ·   ".join(words).upper()

    text, name = line(words), words[0]
    while font.getlength(text) > room and len(name) > 8:
        name = name[:-1]
        text = line([name.rstrip(" -(:") + "…", *words[1:]])
    while font.getlength(text) > room and len(words) > 1:
        words = words[1:]
        text = line(words)
    return text


def depth(stages, stage):
    """How far down the stack a stage is: a side booster is as far down as what carries it."""
    level = 0
    while stages[stage]["parent"] is not None:
        level += not stages[stage]["booster"]
        stage = stages[stage]["parent"]
    return level


def shown_motors(meta, members, burning):
    """The motors seen from behind: those of the lowest part of the stack that is burning, or of
    the lowest part still there."""
    stages = meta["stages"]
    there = {m: depth(stages, motor["stage"]) for m, motor in enumerate(meta["motors"])
             if motor["stage"] in members}
    if not there:
        return []
    lit = [level for m, level in there.items() if m in burning]
    lowest = max(lit) if lit else max(there.values())
    return [m for m, level in there.items() if level == lowest]


def _font(size, bold=False):
    for name in ("bahnschrift.ttf", "segoeuib.ttf" if bold else "segoeui.ttf", "arial.ttf",
                 "DejaVuSans.ttf"):
        try:
            font = ImageFont.truetype(name, max(int(round(size)), 6))
        except OSError:
            continue
        if name == "bahnschrift.ttf" and bold:
            try:
                font.set_variation_by_name("SemiBold")
            except (OSError, ValueError, AttributeError):
                pass  # this build of FreeType draws it at its normal weight
        return font
    return ImageFont.load_default()


def _smooth(width, height, paint, factor=3):
    """What paint draws, with smooth edges: drawn larger, then shrunk."""
    large = Image.new("RGBA", (width * factor, height * factor), (0, 0, 0, 0))
    paint(ImageDraw.Draw(large), factor)
    return large.resize((width, height), Image.Resampling.LANCZOS)


def _put(image, part, centre):
    """Lay a small picture on a larger one, about a point."""
    left = int(round(centre[0] - part.width / 2))
    top = int(round(centre[1] - part.height / 2))
    cut = (max(-left, 0), max(-top, 0), min(part.width, image.width - left),
           min(part.height, image.height - top))
    if cut[2] > cut[0] and cut[3] > cut[1]:
        image.alpha_composite(part.crop(cut), (left + cut[0], top + cut[1]))


def logo(scale=1.0, path=LOGO):
    """The ClusterDuck logo, see-through, or None if its file is missing."""
    try:
        picture = Image.open(path).convert("RGBA")
    except OSError:
        return None
    size = max(int(round(LOGO_SIZE * scale)), 8)
    picture = picture.resize((size, size), Image.Resampling.LANCZOS)
    picture.putalpha(picture.getchannel("A").point(lambda a: int(round(a * OPACITY))))
    return picture


class Bar:
    """The bar for one animation: made once, then asked for a picture frame by frame."""

    def __init__(self, scene):
        self.playback = scene.playback
        animation = self.animation = scene.animation
        self.meta = animation.meta
        speeds = np.linalg.norm(np.nan_to_num(np.asarray(animation.vel, float)), axis=1)
        self.fastest = max(float(speeds.max(initial=0.0)), 1.0)
        self.highest = max(float(np.nan_to_num(animation.pos[:, 2]).max(initial=0.0)), 1.0)
        self.stories = {k: timeline(animation, k, self.playback.left[k])
                        for k in self.playback.bodies}
        self.dead = {}  # motor -> when it was found not to light
        for event in animation.events:
            if event["kind"] in ("failed", "held"):
                for number in event["motors"]:
                    self.dead.setdefault(number - 1, float(event["t"]))
        self._made = {}  # (width, scale) -> the parts that do not change

    # --- what does not change --------------------------------------------------

    def _layout(self, width, scale):
        key = (width, round(scale, 3))
        if key in self._made:
            return self._made[key]
        s = scale
        high = int(round(HEIGHT * s))
        shade = np.zeros((high, width, 4), np.uint8)
        shade[..., :3] = (6, 8, 12)
        shade[..., 3] = (np.linspace(0.0, 1.0, high) ** 0.85 * 215).astype(np.uint8)[:, None]
        base = Image.fromarray(shade, "RGBA")
        middle = 68 * s
        dials = {"motors": (52 * s, middle), "attitude": (148 * s, middle),
                 "speed": (width - 220 * s, middle), "altitude": (width - 124 * s, middle)}
        radius = 42 * s
        across = int(2 * radius) + 4

        def disc(pen, f):
            box = (2 * f, 2 * f, (across - 2) * f, (across - 2) * f)
            pen.ellipse(box, fill=DISC, outline=RIM, width=max(int(round(1.2 * s * f)), 1))

        back = _smooth(across, across, disc)
        for centre in dials.values():
            _put(base, back, centre)
        pen = ImageDraw.Draw(base)
        small, tiny = _font(10.5 * s), _font(9.5 * s)
        for dial, title in (("speed", "SPEED"), ("altitude", "ALTITUDE")):
            x, y = dials[dial]
            pen.text((x, y - 20 * s), title, font=small, fill=SOFT, anchor="mm")
        badge = logo(s)
        if badge is not None:
            _put(base, badge, (width - 40 * s, high - 40 * s))
        # the timeline sits in the middle of the view, or of what the dials leave
        left, right = 204 * s, width - 278 * s
        centre = width / 2
        if min(centre - left, right - centre) < 130 * s:
            centre = (left + right) / 2
        half = max(min(centre - left, right - centre), 20 * s)
        ring = int(round(11 * s)) | 1

        def dot(passed):
            def paint(pen, f):
                edge = max(int(round(1.5 * s * f)), 1)
                box = (f // 2, f // 2, ring * f - f // 2, ring * f - f // 2)
                pen.ellipse(box, fill=(18, 20, 26, 255), outline=WHITE if passed else DIM,
                            width=edge)
                if passed:
                    inner = ring * f * 0.33
                    pen.ellipse((inner, inner, ring * f - inner, ring * f - inner), fill=WHITE)
            return _smooth(ring, ring, paint)

        letter = int(round(13 * s)) | 1

        def north(pen, f):
            pen.ellipse((0, 0, letter * f - 1, letter * f - 1), fill=(10, 12, 16, 240),
                        outline=DIM, width=max(int(round(s * f)), 1))
            pen.text((letter * f / 2, letter * f / 2), "N", font=_font(9.5 * s * f, True),
                     fill=WHITE, anchor="mm")

        made = {"north": _smooth(letter, letter, north), "base": base, "dials": dials, "radius": radius, "centre": centre, "half": half,
                "line": 36 * s, "dots": (dot(False), dot(True)),
                "fonts": {"tiny": tiny, "small": small, "name": _font(12 * s),
                          "event": _font(11 * s, True), "value": _font(23 * s, True),
                          "plus": _font(21 * s, True), "clock": _font(34 * s, True)}}
        if len(self._made) > 8:  # a window being resized: keep only the latest few
            self._made.clear()
        self._made[key] = made
        return made

    # --- a picture ---------------------------------------------------------------

    def draw(self, width, scale, time, body, heading):
        """The bar for a moment, following a body, seen by a camera facing heading degrees
        clockwise from north. An RGBA picture, width wide."""
        playback = self.playback
        if not playback.exists(body, time):
            body = 0
        parts = self._layout(width, scale)
        image = parts["base"].copy()
        pen = ImageDraw.Draw(image)
        pose = playback.pose(body, time)
        values = playback.telemetry(body, time)
        self._motors(image, parts, scale, time, pose)
        self._attitude(image, parts, scale, pose, heading)
        self._gauge(image, pen, parts, scale, "speed", values["speed"] / self.fastest,
                    f"{values['speed']:.0f}", "M/S")
        height = max(values["altitude"], 0.0)
        far = height >= 10000
        self._gauge(image, pen, parts, scale, "altitude", height / self.highest,
                    f"{height / 1000:.1f}" if far else f"{height:.0f}", "KM" if far else "M")
        self._timeline(image, pen, parts, scale, time, body)
        name = values["name"]
        if body == 0 and len(pose.members) > 1:
            name = "Rocket"
        said = [self.meta["design"], name, values["phase"]]
        if values["mach"] is not None and values["mach"] >= 0.05:
            said.append(f"Mach {values['mach']:.2f}")
        self._clock(pen, parts, scale, time, [word for word in said if word])
        return image

    def _motors(self, image, parts, s, time, pose):
        burning = set(pose.thrust)
        shown = shown_motors(self.meta, pose.members, burning)
        if not shown:
            return
        motors = self.meta["motors"]
        radius = parts["radius"]
        across = int(2 * radius) + 4
        # about the body's own axis: a side booster's is not the rocket's
        axis_y, axis_z = self.animation.drop_cg[pose.body - 1][1:] if pose.body else (0.0, 0.0)
        place = {m: (motors[m]["y"] - float(axis_y), motors[m]["z"] - float(axis_z))
                 for m in shown}
        reach = max(math.hypot(*place[m]) + motors[m]["radius"] for m in shown)
        each = (radius - 8 * s) / max(reach, 1e-6)  # pixels for each metre

        def paint(pen, f):
            middle = across * f / 2
            for m in shown:
                size = float(np.clip(motors[m]["radius"] * each * 0.9, 2.2 * s, 15 * s)) * f
                x = middle - place[m][0] * each * f  # seen from behind
                y = middle - place[m][1] * each * f
                box = (x - size, y - size, x + size, y + size)
                edge = max(int(round(1.3 * s * f)), 1)
                if m in burning:
                    pen.ellipse(box, fill=WHITE)
                elif m in self.dead and time >= self.dead[m]:
                    pen.ellipse(box, outline=RED, width=edge)
                    cross = size * 0.55
                    for turn in (1, -1):
                        pen.line((x - cross, y - turn * cross, x + cross, y + turn * cross),
                                 fill=RED, width=edge)
                else:
                    pen.ellipse(box, outline=DIM, width=edge)

        _put(image, _smooth(across, across, paint), parts["dials"]["motors"])

    def _attitude(self, image, parts, s, pose, heading):
        """The body's axis over a ring of ground, seen from where the camera looks."""
        bearing = math.radians(heading)
        forward = np.array([math.sin(bearing), math.cos(bearing), 0.0])
        right = np.array([math.cos(bearing), -math.sin(bearing), 0.0])
        lift = math.radians(22.0)  # how far from above the ring is seen
        up = np.array([0.0, 0.0, math.cos(lift)]) + math.sin(lift) * forward

        def seen(direction):
            return float(direction @ right), -float(direction @ up)

        radius = parts["radius"]
        across = int(2 * radius) + 4
        ring = radius * 0.78
        axis = pose.attitude[:, 0]
        x, y = seen(axis)
        length = 1.45 * radius * max(math.hypot(x, y), 0.28)
        angle = math.atan2(y, x) if math.hypot(x, y) > 1e-6 else -math.pi / 2
        along = np.array([math.cos(angle), math.sin(angle)])
        side = np.array([-along[1], along[0]])
        wide = 2.6 * s
        outline = [(0.5, 0.0), (0.3, 1.0), (-0.34, 1.0), (-0.5, 2.6), (-0.46, 0.6),
                   (-0.46, -0.6), (-0.5, -2.6), (-0.34, -1.0), (0.3, -1.0)]

        def paint(pen, f):
            middle = np.array([across * f / 2, across * f / 2])
            flat = ring * math.sin(lift)
            pen.ellipse((middle[0] - ring * f, middle[1] - flat * f, middle[0] + ring * f,
                         middle[1] + flat * f), outline=DIM, width=max(int(round(s * f)), 1))
            pen.polygon([tuple(middle + f * (along * a * length + side * b * wide))
                         for a, b in outline], fill=WHITE)

        _put(image, _smooth(across, across, paint), parts["dials"]["attitude"])
        nx, ny = seen(np.array([0.0, 1.0, 0.0]))
        cx, cy = parts["dials"]["attitude"]
        _put(image, parts["north"], (cx + nx * ring, cy + ny * ring))

    def _gauge(self, image, pen, parts, s, dial, share, value, unit):
        radius = parts["radius"]
        across = int(2 * radius) + 4
        share = float(np.clip(share, 0.0, 1.0))

        def paint(pen, f):
            inset = 4 * s * f
            box = (inset, inset, across * f - inset, across * f - inset)
            thick = max(int(round(3.4 * s * f)), 1)
            pen.arc(box, 135, 45, fill=(150, 156, 166, 90), width=thick)
            if share > 0.003:
                pen.arc(box, 135, 135 + 270 * share, fill=WHITE, width=thick)

        centre = parts["dials"][dial]
        _put(image, _smooth(across, across, paint), centre)
        fonts = parts["fonts"]
        pen.text((centre[0], centre[1] + 1 * s), value, font=fonts["value"], fill=WHITE,
                 anchor="mm")
        pen.text((centre[0], centre[1] + 22 * s), unit, font=fonts["tiny"], fill=SOFT,
                 anchor="mm")

    def _timeline(self, image, pen, parts, s, time, body):
        centre, half, line = parts["centre"], parts["half"], parts["line"]
        left, width = int(round(centre - half)), int(round(2 * half))
        if width < 2:
            return
        thick = max(int(round(1.5 * s)), 1)
        across = np.arange(width) + left
        fade = np.clip((half - np.abs(across - centre)) / (0.3 * half), 0.0, 1.0)
        strip = np.full((thick, width, 4), 255, np.uint8)
        strip[..., 3] = (fade * np.where(across <= centre, 235, 105)).astype(np.uint8)[None, :]
        _put(image, Image.fromarray(strip, "RGBA"), (left + width / 2, line))

        scale = half / math.asinh(REACH / SPREAD)
        story = [(centre + scale * math.asinh((t - time) / SPREAD), t, name, matters)
                 for t, name, matters in self.stories[body]]
        story = [entry for entry in story if abs(entry[0] - centre) <= half - 6 * s]
        marked = []  # dots that would sit on one another are drawn once
        for x, t, _, _ in sorted(story, key=lambda e: (e[3], e[1])):
            if all(abs(x - other) > 7 * s for other in marked):
                marked.append(x)
                _put(image, parts["dots"][t <= time + 1e-6], (x, line))
        pen.line((centre, line - 8 * s, centre, line + 8 * s), fill=WHITE, width=thick)
        font = parts["fonts"]["event"]
        taken = {-1: [], 1: []}  # above and below the line
        for x, t, name, matters in sorted(story, key=lambda e: (e[3], abs(e[1] - time))):
            wide = font.getlength(name)
            span = (x - wide / 2 - 4 * s, x + wide / 2 + 4 * s)
            for side in (-1, 1):
                if all(span[1] <= a or span[0] >= b for a, b in taken[side]):
                    taken[side].append(span)
                    pen.text((x, line + side * 15 * s), name, font=font,
                             fill=WHITE if t <= time + 1e-6 else DIM, anchor="mm")
                    break

    def _clock(self, pen, parts, s, time, said):
        fonts, centre = parts["fonts"], parts["centre"]
        whole = int(max(time, 0.0) + 1e-6)
        clock = f"{whole // 3600:02d}:{whole // 60 % 60:02d}:{whole % 60:02d}"
        font = fonts["clock"]
        # every figure takes the same room, so that the clock does not shuffle as it counts
        digit = max(font.getlength(c) for c in "0123456789")
        widths = [digit if c.isdigit() else font.getlength(c) for c in clock]
        plus = fonts["plus"].getlength("T+")
        x = centre - (plus + 8 * s + sum(widths)) / 2
        base = 91 * s
        pen.text((x, base), "T+", font=fonts["plus"], fill=SOFT, anchor="ls")
        x += plus + 8 * s
        for character, room in zip(clock, widths):
            pen.text((x + room / 2, base), character, font=font, fill=WHITE, anchor="ms")
            x += room
        font = fonts["name"]
        pen.text((centre, 108 * s), fitted(said, font, 2 * parts["half"] + 24 * s), font=font,
                 fill=SOFT, anchor="mm")
