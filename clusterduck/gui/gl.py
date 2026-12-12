"""Drawing the animation with the computer's graphics card, through OpenGL as Windows has had it
for years (version 1.1) and Python's own ctypes, so there is nothing to install.

GLView is a part of the window that OpenGL draws in; Renderer draws one frame in it from what
scene.py works out. Windows only: GLView raises Unavailable elsewhere.
"""

from __future__ import annotations

import ctypes
import math
import sys
import tkinter as tk

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .. import scene

SAMPLES = {"low": 0, "medium": 4, "high": 8}  # smoothing of edges, samples in each pixel
# the sky from overhead to the horizon, the ground and its grid, light and dark
COLOURS = {False: {"sky": (92, 138, 196), "horizon": (197, 214, 232), "ground": (112, 128, 92),
                   "grid": (146, 160, 124)},
           True: {"sky": (34, 40, 52), "horizon": (92, 100, 114), "ground": (66, 72, 64),
                  "grid": (100, 108, 96)}}

# OpenGL's own numbers
TRIANGLES, LINES, LINE_STRIP, QUADS = 0x0004, 0x0001, 0x0003, 0x0007
DEPTH_TEST, BLEND, LIGHTING, LIGHT0, NORMALIZE = 0x0B71, 0x0BE2, 0x0B50, 0x4000, 0x0BA1
LIGHT1 = 0x4001
COLOR_MATERIAL, FOG, TEXTURE_2D, LINE_SMOOTH = 0x0B57, 0x0B60, 0x0DE1, 0x0B20
OFFSET_FILL, MULTISAMPLE = 0x8037, 0x809D
PROJECTION, MODELVIEW = 0x1701, 0x1700
VERTEX_ARRAY, NORMAL_ARRAY, COLOR_ARRAY, COORD_ARRAY = 0x8074, 0x8075, 0x8076, 0x8078
FLOAT, UBYTE, UINT = 0x1406, 0x1401, 0x1405
RGB, RGBA = 0x1907, 0x1908
SRC_ALPHA, ONE_MINUS_SRC_ALPHA, ONE = 0x0302, 0x0303, 1
LESS, LEQUAL = 0x0201, 0x0203
_TYPES = {"i": ctypes.c_int, "u": ctypes.c_uint, "f": ctypes.c_float, "p": ctypes.c_void_p,
          "b": ctypes.c_ubyte}
_FUNCTIONS = {  # name: argument types
    "glViewport": "iiii", "glClearColor": "ffff", "glClear": "u", "glEnable": "u",
    "glDisable": "u", "glMatrixMode": "u", "glLoadMatrixf": "p", "glLoadIdentity": "",
    "glMultMatrixf": "p", "glPushMatrix": "", "glPopMatrix": "", "glDepthMask": "b",
    "glBlendFunc": "uu", "glLightfv": "uup", "glLightf": "uuf", "glLightModeli": "ui",
    "glLightModelfv": "up",
    "glColorMaterial": "uu", "glEnableClientState": "u", "glDisableClientState": "u",
    "glVertexPointer": "iuip", "glNormalPointer": "uip", "glColorPointer": "iuip",
    "glTexCoordPointer": "iuip", "glDrawElements": "uiup", "glDrawArrays": "uii",
    "glLineWidth": "f", "glColor4f": "ffff", "glBindTexture": "uu", "glGenTextures": "ip",
    "glTexImage2D": "uiiiiiuup", "glTexSubImage2D": "uiiiiiuup", "glDeleteTextures": "ip",
    "glTexParameteri": "uui", "glPixelStorei": "ui",
    "glFogi": "ui", "glFogf": "uf", "glFogfv": "up", "glReadPixels": "iiiiuup", "glFinish": "",
    "glHint": "uu",
    "glGetIntegerv": "up", "glPolygonOffset": "ff", "glColorMask": "bbbb", "glDepthFunc": "u"}


class Unavailable(RuntimeError):
    """This computer cannot draw the 3D view."""


class _Descriptor(ctypes.Structure):  # PIXELFORMATDESCRIPTOR
    _fields_ = ([("nSize", ctypes.c_ushort), ("nVersion", ctypes.c_ushort),
                 ("dwFlags", ctypes.c_uint32)]
                + [(name, ctypes.c_ubyte) for name in (
                    "iPixelType", "cColorBits", "r", "rs", "g", "gs", "b", "bs", "a", "as_",
                    "accum", "ar", "ag", "ab", "aa", "cDepthBits", "cStencilBits", "aux",
                    "layer", "reserved")]
                + [(name, ctypes.c_uint32) for name in ("layers", "visible", "damage")])


def _descriptor():
    # draw to a window, with OpenGL, in two buffers; 24 bit colour and depth
    return _Descriptor(nSize=ctypes.sizeof(_Descriptor), nVersion=1, dwFlags=0x25,
                       cColorBits=24, cDepthBits=24)


class _Api:
    """The functions used, from opengl32, gdi32 and user32."""

    def __init__(self):
        void, unsigned, integer = ctypes.c_void_p, ctypes.c_uint, ctypes.c_int
        gl = ctypes.WinDLL("opengl32")
        gdi = ctypes.WinDLL("gdi32")
        user = ctypes.WinDLL("user32")

        def take(library, name, result, *arguments):
            function = getattr(library, name)
            function.restype, function.argtypes = result, arguments
            setattr(self, name, function)

        for name, codes in _FUNCTIONS.items():
            take(gl, name, None, *(_TYPES[c] for c in codes))
        take(gl, "glGetString", ctypes.c_char_p, unsigned)
        take(gl, "wglCreateContext", void, void)
        take(gl, "wglMakeCurrent", integer, void, void)
        take(gl, "wglDeleteContext", integer, void)
        take(gl, "wglGetProcAddress", void, ctypes.c_char_p)
        take(gdi, "ChoosePixelFormat", integer, void, void)
        take(gdi, "SetPixelFormat", integer, void, integer, void)
        take(gdi, "SwapBuffers", integer, void)
        take(user, "GetDC", void, void)
        take(user, "ReleaseDC", integer, void, void)
        take(user, "CreateWindowExW", void, unsigned, ctypes.c_wchar_p, ctypes.c_wchar_p,
             unsigned, integer, integer, integer, integer, void, void, void, void)
        take(user, "DestroyWindow", integer, void)


_api_found = None
_smooth_formats = {}


def _api():
    global _api_found
    if _api_found is None:
        _api_found = _Api()
    return _api_found


def _smooth_format(api, samples):
    """The pixel format with this many samples in each pixel, or 0 if the card has none. Asking
    needs OpenGL running already, so a window that is never shown is made for it."""
    if samples <= 0:
        return 0
    if samples in _smooth_formats:
        return _smooth_formats[samples]
    found = 0
    window = api.CreateWindowExW(0, "STATIC", None, 0x80000000, 0, 0, 8, 8, None, None, None, None)
    hdc = api.GetDC(window)
    descriptor = _descriptor()
    api.SetPixelFormat(hdc, api.ChoosePixelFormat(hdc, ctypes.byref(descriptor)),
                       ctypes.byref(descriptor))
    context = api.wglCreateContext(hdc)
    if context and api.wglMakeCurrent(hdc, context):
        address = api.wglGetProcAddress(b"wglChoosePixelFormatARB")
        if address:
            choose = ctypes.WINFUNCTYPE(
                ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                ctypes.c_void_p, ctypes.c_void_p)(address)
            for count in (samples, 4, 2):
                wanted = (ctypes.c_int * 17)(0x2001, 1, 0x2010, 1, 0x2011, 1, 0x2014, 24,
                                             0x2022, 24, 0x2041, 1, 0x2042, count, 0x2013, 0x202B,
                                             0)
                format_, number = ctypes.c_int(), ctypes.c_uint()
                if choose(hdc, wanted, None, 1, ctypes.byref(format_),
                          ctypes.byref(number)) and number.value:
                    found = format_.value
                    break
        api.wglMakeCurrent(None, None)
    if context:
        api.wglDeleteContext(context)
    api.ReleaseDC(window, hdc)
    api.DestroyWindow(window)
    _smooth_formats[samples] = found
    return found


class GLView(tk.Frame):
    """A part of the window that OpenGL draws in."""

    def __init__(self, master, samples=8, **options):
        if sys.platform != "win32":
            raise Unavailable("the 3D view needs Windows")
        super().__init__(master, background="", **options)  # Tk must not paint over it
        self.samples = samples
        self.api = self.hdc = self.context = None
        self.card = ""
        self.bind("<Destroy>", self._release, add="+")

    def start(self):
        """Start OpenGL in this window, once. Raises Unavailable if it cannot."""
        if self.context:
            return
        try:
            api = _api()
            self.update_idletasks()
            window = self.winfo_id()
            found = _smooth_format(api, self.samples)
            hdc = api.GetDC(window)
            descriptor = _descriptor()
            found = found or api.ChoosePixelFormat(hdc, ctypes.byref(descriptor))
            if not found or not api.SetPixelFormat(hdc, found, ctypes.byref(descriptor)):
                raise Unavailable("the graphics driver offers no suitable picture format")
            context = api.wglCreateContext(hdc)
            if not context or not api.wglMakeCurrent(hdc, context):
                raise Unavailable("the graphics driver could not start OpenGL")
        except (OSError, AttributeError) as exc:
            raise Unavailable(f"OpenGL could not start: {exc}") from exc
        self.api, self.window, self.hdc, self.context = api, window, hdc, context
        self.card = (api.glGetString(0x1F01) or b"").decode(errors="replace")

    def current(self):
        self.api.wglMakeCurrent(self.hdc, self.context)

    def swap(self):
        self.api.SwapBuffers(self.hdc)

    def read(self):
        """The picture just drawn, before it is swapped to the screen."""
        width, height = self.winfo_width(), self.winfo_height()
        pixels = ctypes.create_string_buffer(width * height * 3)
        self.api.glPixelStorei(0x0D05, 1)
        self.api.glReadPixels(0, 0, width, height, RGB, UBYTE, pixels)
        return Image.frombuffer("RGB", (width, height), pixels.raw, "raw", "RGB", 0, -1)

    def _release(self, event=None):
        if event is not None and event.widget is not self:
            return
        if self.context:
            self.api.wglMakeCurrent(None, None)
            self.api.wglDeleteContext(self.context)
            self.api.ReleaseDC(self.window, self.hdc)
            self.context = None


def _matrix(values):
    """A numpy matrix the way OpenGL reads it, column after column."""
    return np.ascontiguousarray(np.asarray(values, np.float32).T)


def _font(size):
    for name in ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _some(puffs, chosen):
    """The puffs chosen, as a puffs tuple."""
    return tuple(part[chosen] for part in puffs)


def _next_power(value):
    return 1 << max(int(math.ceil(math.log2(max(value, 1)))), 0)


class Renderer:
    """Draws frames in a GLView. Textures and the ground live as long as the view does."""

    def __init__(self, view, scale=1.0):
        view.start()
        self.view, self.gl = view, view.api
        self.scale = scale  # screen dots for each 96 dpi pixel, for lines and writing
        self.textures = {}  # key -> (name, used width, used height as parts of the texture)
        self.ground = []    # (vertices, coordinates or None, colours, triangles, texture key)
        self.ground_lines = []
        self.font = _font(max(int(round(13 * scale)), 8))
        self.small = _font(max(int(round(9.5 * scale)), 8))
        self.overlay = None  # (texture name, its size) for the picture laid over the view
        self.laid = None     # the picture it holds
        view.current()
        largest = ctypes.c_int()
        self.gl.glGetIntegerv(0x0D33, ctypes.byref(largest))
        self.largest = largest.value or 1024

    # --- textures ------------------------------------------------------------

    def texture(self, key, image, mipmaps=True):
        """Upload an RGB or RGBA image under a name, once."""
        if key in self.textures:
            return
        gl = self.gl
        name = ctypes.c_uint()
        gl.glGenTextures(1, ctypes.byref(name))
        gl.glBindTexture(TEXTURE_2D, name.value)
        gl.glPixelStorei(0x0CF5, 1)
        kind = RGBA if image.mode == "RGBA" else RGB
        used = 1.0, 1.0
        if mipmaps:  # pictures of the ground: stretched to a power of two
            size = tuple(min(_next_power(v), self.largest) for v in image.size)
            if size != image.size:
                image = image.resize(size, Image.Resampling.BILINEAR)
        else:        # writing: set in the corner of a larger blank
            size = tuple(_next_power(v) for v in image.size)
            used = image.width / size[0], image.height / size[1]
            blank = Image.new(image.mode, size)
            blank.paste(image, (0, 0))
            image = blank
        level = 0
        while True:
            gl.glTexImage2D(TEXTURE_2D, level, kind, image.width, image.height, 0, kind, UBYTE,
                            image.tobytes())
            if not mipmaps or image.size == (1, 1):
                break
            image = image.resize((max(image.width // 2, 1), max(image.height // 2, 1)),
                                 Image.Resampling.BOX)
            level += 1
        gl.glTexParameteri(TEXTURE_2D, 0x2801, 0x2703 if mipmaps else 0x2601)  # smaller
        gl.glTexParameteri(TEXTURE_2D, 0x2800, 0x2601)                          # larger
        gl.glTexParameteri(TEXTURE_2D, 0x2802, 0x812F)                          # no repeating
        gl.glTexParameteri(TEXTURE_2D, 0x2803, 0x812F)
        self.textures[key] = name.value, used[0], used[1]

    def _writing(self, text, colour, font=None):
        """A texture of a name (with its stage's colour) or of the credit (without)."""
        key = ("text", text, colour)
        if key not in self.textures:
            font = font or self.font
            pad, bar = int(4 * self.scale), int(4 * self.scale)
            box = ImageDraw.Draw(Image.new("L", (1, 1))).multiline_textbbox((0, 0), text, font=font)
            image = Image.new("RGBA", (int(box[2]) + 2 * pad + bar, int(box[3]) + 2 * pad),
                              (22, 24, 28, 170 if colour else 105))
            pen = ImageDraw.Draw(image)
            if colour:
                pen.rectangle((0, 0, bar - 1, image.height), fill=(*colour, 255))
            pen.text((bar + pad, pad), text, font=font, fill=(255, 255, 255, 255))
            self.texture(key, image, mipmaps=False)
            self.textures[key] += (image.width, image.height)
        return self.textures[key]

    def _wrapped(self, text, room):
        """text in the small writing, broken into lines that fit in room."""
        lines = [""]
        for word in text.split():
            longer = f"{lines[-1]} {word}".strip()
            if lines[-1] and self.small.getlength(longer) > room - 12 * self.scale:
                lines.append(word)
            else:
                lines[-1] = longer
        return "\n".join(lines)

    def _laid(self, image):
        """Upload the picture laid over the view, which may change at every frame."""
        gl = self.gl
        size = _next_power(image.width), _next_power(image.height)
        if self.overlay is None or self.overlay[1] != size:
            if self.overlay is not None:
                old = ctypes.c_uint(self.overlay[0])
                gl.glDeleteTextures(1, ctypes.byref(old))
            name = ctypes.c_uint()
            gl.glGenTextures(1, ctypes.byref(name))
            gl.glBindTexture(TEXTURE_2D, name.value)
            gl.glTexImage2D(TEXTURE_2D, 0, RGBA, size[0], size[1], 0, RGBA, UBYTE, None)
            for setting, value in ((0x2801, 0x2600), (0x2800, 0x2600), (0x2802, 0x812F),
                                   (0x2803, 0x812F)):  # dot for dot, no repeating
                gl.glTexParameteri(TEXTURE_2D, setting, value)
            self.overlay, self.laid = (name.value, size), None
        if image is not self.laid:
            gl.glBindTexture(TEXTURE_2D, self.overlay[0])
            gl.glPixelStorei(0x0CF5, 1)
            gl.glTexSubImage2D(TEXTURE_2D, 0, 0, 0, image.width, image.height, RGBA, UBYTE,
                               image.tobytes())
            self.laid = image
        return (self.overlay[0], image.width / size[0], image.height / size[1], image.width,
                image.height)

    # --- the ground ----------------------------------------------------------

    def set_ground(self, layers, dark):
        """layers: (vertices, coordinates, colours, triangles, key, picture) of a landscape, as
        terrain.layers makes them; none gives flat ground with a grid."""
        self.view.current()
        colour = COLOURS[bool(dark)]
        self.ground, self.ground_lines = [], []
        if layers:
            for vertices, coordinates, colours, triangles, key, picture in layers:
                if picture is not None:
                    self.texture(key, picture)
                self.ground.append((vertices, coordinates if picture is not None else None,
                                    colours, triangles, key))
        low = min((float(v[:, 2].min()) for v, *_ in self.ground), default=0.0)
        # flat ground out to the horizon, under any landscape so that it hides its edges
        level = low - 2.0 if layers else -0.06
        # in many pieces, small near the pad: the haze is worked out at their corners
        out = np.array([60, 200, 500, 1000, 2000, 4000, 8000, 16000, 32000, 60000], np.float32)
        ticks = np.r_[-out[::-1], 0.0, out]
        east, north = np.meshgrid(ticks, ticks)
        corners = np.stack([east, north, np.full_like(east, level)], -1).reshape(-1, 3)
        plain = np.empty((len(corners), 4), np.uint8)
        plain[:] = (*colour["ground"], 255)
        sheet = scene._grid(len(ticks), len(ticks)).astype(np.uint32)
        self.ground.insert(0, (corners.astype(np.float32), None, plain, sheet, None))
        if not layers:  # a grid to judge distance by: 100 m squares, 10 m ones by the pad
            for step, reach, opacity in ((100.0, 3000.0, 255), (10.0, 100.0, 150)):
                ticks = np.arange(-reach, reach + step / 2, step)
                cuts = np.linspace(-reach, reach, int(max(2 * reach / 250.0, 1)) + 1)
                lengths = np.stack([cuts[:-1], cuts[1:]], 1)  # each line in short pieces
                across = np.repeat(ticks, len(lengths))
                along = np.tile(lengths, (len(ticks), 1))
                points = np.concatenate(
                    [np.stack([across, along[:, 0], across, along[:, 1]], 1),
                     np.stack([along[:, 0], across, along[:, 1], across], 1)]).reshape(-1, 2)
                points = np.c_[points, np.full(len(points), -0.04)].astype(np.float32)
                self.ground_lines.append((points, (*colour["grid"], opacity)))

    # --- a frame ---------------------------------------------------------------

    def draw(self, camera, drawing, dark=False, haze=True, credit="", overlay=None,
             swap=True):
        """One frame; returns the 4 x 4 matrix from the world to the screen's cube. overlay is
        (an RGBA picture, left, top) to lay over the view."""
        view, gl = self.view, self.gl
        view.current()
        width, height = max(view.winfo_width(), 1), max(view.winfo_height(), 1)
        colour = COLOURS[bool(dark)]
        projection = scene.perspective(camera.fov, width / height, camera.near, camera.far)
        world = scene.look_at(camera.eye, camera.target)
        gl.glViewport(0, 0, width, height)
        gl.glEnable(MULTISAMPLE)
        gl.glDepthMask(1)
        gl.glClearColor(*(c / 255 for c in colour["horizon"]), 1.0)
        gl.glClear(0x4100)
        gl.glEnableClientState(VERTEX_ARRAY)
        self._sky(camera, colour)

        gl.glMatrixMode(PROJECTION)
        gl.glLoadMatrixf(_matrix(projection).ctypes.data)
        gl.glMatrixMode(MODELVIEW)
        gl.glLoadMatrixf(_matrix(world).ctypes.data)
        gl.glEnable(DEPTH_TEST)
        distance = float(np.linalg.norm(camera.eye - camera.target))
        if haze:
            gl.glEnable(FOG)
            gl.glFogi(0x0B65, 0x2601)  # in proportion to distance
            gl.glHint(0x0C54, 0x1102)  # worked out at each pixel where the card can
            gl.glFogf(0x0B63, max(1.5 * distance, 1200.0))
            gl.glFogf(0x0B64, max(8.0 * distance, 14000.0))
            tint = np.array([*(c / 255 for c in colour["horizon"]), 1.0], np.float32)
            gl.glFogfv(0x0B66, tint.ctypes.data)
        else:
            gl.glDisable(FOG)
        self._ground()
        self._solids(drawing.solids, drawing.lights)
        self._lines(drawing.lines)
        if drawing.additive:  # smoke behind the flames, the flames' light, then smoke in front
            far = self._behind(drawing.puffs, drawing.lights, world)
            self._puffs(_some(drawing.puffs, far), world)
            self._decals(drawing.decals)
            self._glows(drawing.glows, additive=True)
            self._puffs(_some(drawing.puffs, ~far), world)
        else:
            self._glows(drawing.glows)
            self._puffs(drawing.puffs, world)
        self._ghosts(drawing.ghosts)
        gl.glDisable(FOG)
        matrix = projection @ world
        self._labels(drawing.labels, matrix, width, height, credit, overlay)
        gl.glDisableClientState(VERTEX_ARRAY)
        gl.glFinish()
        if swap:
            view.swap()
        return matrix

    def _flat(self):
        """Draw straight onto the screen, x and y from -1 to 1."""
        gl = self.gl
        gl.glMatrixMode(PROJECTION)
        gl.glLoadIdentity()
        gl.glMatrixMode(MODELVIEW)
        gl.glLoadIdentity()
        gl.glDisable(DEPTH_TEST)
        gl.glDisable(LIGHTING)

    def _sky(self, camera, colour):
        gl = self.gl
        self._flat()
        gl.glDisable(FOG)
        gl.glDisable(TEXTURE_2D)
        gl.glDisable(BLEND)
        look = camera.target - camera.eye
        pitch = math.atan2(look[2], math.hypot(look[0], look[1]))
        horizon = math.tan(-pitch) / math.tan(math.radians(camera.fov) / 2)
        top = max(horizon + 1.4, 1.0)
        points = np.array([(-1, horizon), (1, horizon), (1, top), (-1, top)], np.float32)
        colours = np.array([(*colour["horizon"], 255)] * 2 + [(*colour["sky"], 255)] * 2, np.uint8)
        gl.glEnableClientState(COLOR_ARRAY)
        gl.glVertexPointer(2, FLOAT, 0, points.ctypes.data)
        gl.glColorPointer(4, UBYTE, 0, colours.ctypes.data)
        gl.glDrawArrays(QUADS, 0, 4)
        gl.glDisableClientState(COLOR_ARRAY)

    def _ground(self):
        gl = self.gl
        gl.glDisable(LIGHTING)
        gl.glDisable(BLEND)
        gl.glEnable(OFFSET_FILL)  # lines on the ground show above it
        gl.glPolygonOffset(1.0, 2.0)
        gl.glEnableClientState(COLOR_ARRAY)
        for vertices, coordinates, colours, triangles, key in self.ground:
            if coordinates is not None:
                gl.glEnable(TEXTURE_2D)
                gl.glBindTexture(TEXTURE_2D, self.textures[key][0])
                gl.glEnableClientState(COORD_ARRAY)
                gl.glTexCoordPointer(2, FLOAT, 0, coordinates.ctypes.data)
            gl.glVertexPointer(3, FLOAT, 0, vertices.ctypes.data)
            gl.glColorPointer(4, UBYTE, 0, colours.ctypes.data)
            gl.glDrawElements(TRIANGLES, triangles.size, UINT, triangles.ctypes.data)
            if coordinates is not None:
                gl.glDisableClientState(COORD_ARRAY)
                gl.glDisable(TEXTURE_2D)
        gl.glDisableClientState(COLOR_ARRAY)
        gl.glDisable(OFFSET_FILL)
        for points, rgba in self.ground_lines:
            self._line(points, rgba, 1.0, True)

    def _solids(self, solids, lights=()):
        gl = self.gl
        light = np.array([*scene.SUN, 0.0], np.float32)   # towards the sun
        ambient = np.array([0.5, 0.5, 0.52, 1.0], np.float32)
        sun = np.array([0.65, 0.63, 0.6, 1.0], np.float32)
        gl.glEnable(LIGHTING)
        gl.glEnable(LIGHT0)
        gl.glLightfv(LIGHT0, 0x1203, light.ctypes.data)
        gl.glLightfv(LIGHT0, 0x1201, sun.ctypes.data)
        gl.glLightModelfv(0x0B53, ambient.ctypes.data)
        gl.glLightModeli(0x0B52, 1)  # light both faces
        gl.glEnable(COLOR_MATERIAL)
        gl.glColorMaterial(0x0408, 0x1602)
        gl.glEnable(NORMALIZE)
        self._flame_light(lights)
        gl.glEnableClientState(COLOR_ARRAY)
        gl.glEnableClientState(NORMAL_ARRAY)
        for part, placing in solids:
            if not part.triangles.size:
                continue
            gl.glPushMatrix()
            gl.glMultMatrixf(_matrix(placing).ctypes.data)
            gl.glVertexPointer(3, FLOAT, 0, part.vertices.ctypes.data)
            gl.glNormalPointer(FLOAT, 0, part.normals.ctypes.data)
            gl.glColorPointer(4, UBYTE, 0, part.colours.ctypes.data)
            gl.glDrawElements(TRIANGLES, part.triangles.size, UINT, part.triangles.ctypes.data)
            gl.glPopMatrix()
        gl.glDisableClientState(NORMAL_ARRAY)
        gl.glDisableClientState(COLOR_ARRAY)
        gl.glDisable(LIGHT1)
        gl.glDisable(LIGHTING)

    def _ghosts(self, solids):
        """Bodies drawn see-through, each pixel once: first only their depth is written, then
        their colour where that is the nearest, so that their insides do not show through."""
        if not solids:
            return
        gl = self.gl
        gl.glColorMask(0, 0, 0, 0)
        self._solids(solids)
        gl.glColorMask(1, 1, 1, 1)
        gl.glDepthFunc(LEQUAL)
        gl.glEnable(BLEND)
        gl.glBlendFunc(SRC_ALPHA, ONE_MINUS_SRC_ALPHA)
        gl.glDepthMask(0)
        self._solids(solids)
        gl.glDepthMask(1)
        gl.glDepthFunc(LESS)

    def _flame_light(self, lights):
        """The flames light what is near them, fading as one over the distance squared past
        their reach. Given in the world, as the view is set when this is called."""
        gl = self.gl
        if not lights:
            gl.glDisable(LIGHT1)
            return
        point, colour, reach = lights[0]
        gl.glEnable(LIGHT1)
        for setting, values in ((0x1203, (*point, 1.0)), (0x1201, (*colour, 1.0)),
                                (0x1200, (0.0, 0.0, 0.0, 1.0)), (0x1202, (0.0, 0.0, 0.0, 1.0))):
            gl.glLightfv(LIGHT1, setting, np.array(values, np.float32).ctypes.data)
        gl.glLightf(LIGHT1, 0x1207, 1.0)                      # steady,
        gl.glLightf(LIGHT1, 0x1208, 0.0)                      # in proportion,
        gl.glLightf(LIGHT1, 0x1209, 1.0 / max(reach, 0.1) ** 2)  # and squared

    def _line(self, points, rgba, width, pairs):
        gl = self.gl
        points = np.ascontiguousarray(points, np.float32)
        gl.glEnable(BLEND)
        gl.glBlendFunc(SRC_ALPHA, ONE_MINUS_SRC_ALPHA)
        gl.glEnable(LINE_SMOOTH)
        gl.glLineWidth(max(width * self.scale, 1.0))
        gl.glColor4f(*(c / 255 for c in rgba))
        gl.glVertexPointer(3, FLOAT, 0, points.ctypes.data)
        gl.glDrawArrays(LINES if pairs else LINE_STRIP, 0, len(points))

    def _lines(self, lines):
        for points, rgba, width, pairs in lines:
            self._line(points, rgba, width, pairs)

    def _glows(self, glows, additive=False):
        gl = self.gl
        gl.glEnable(BLEND)
        gl.glBlendFunc(SRC_ALPHA, ONE if additive else ONE_MINUS_SRC_ALPHA)
        gl.glDepthMask(0)
        gl.glEnableClientState(COLOR_ARRAY)
        for part, placing in glows:
            gl.glPushMatrix()
            gl.glMultMatrixf(_matrix(placing).ctypes.data)
            gl.glVertexPointer(3, FLOAT, 0, part.vertices.ctypes.data)
            gl.glColorPointer(4, UBYTE, 0, part.colours.ctypes.data)
            gl.glDrawElements(TRIANGLES, part.triangles.size, UINT, part.triangles.ctypes.data)
            gl.glPopMatrix()
        gl.glDisableClientState(COLOR_ARRAY)
        gl.glDepthMask(1)
        gl.glBlendFunc(SRC_ALPHA, ONE_MINUS_SRC_ALPHA)

    def _soft_texture(self):
        """A round blob, see-through towards its edge."""
        if "puff" not in self.textures:
            across = np.linspace(-1, 1, 64)
            falloff = np.clip(1 - across[None, :] ** 2 - across[:, None] ** 2, 0, 1)
            image = np.full((64, 64, 4), 255, np.uint8)
            image[..., 3] = (255 * falloff).astype(np.uint8)
            self.texture("puff", Image.fromarray(image, "RGBA"), mipmaps=False)
        return self.textures["puff"][0]

    def _decals(self, decals):
        """Glow on the ground below flames, added to what is there."""
        if not decals:
            return
        gl = self.gl
        name = self._soft_texture()
        gl.glEnable(BLEND)
        gl.glBlendFunc(SRC_ALPHA, ONE)
        gl.glDepthMask(0)
        gl.glEnable(TEXTURE_2D)
        gl.glBindTexture(TEXTURE_2D, name)
        gl.glEnableClientState(COORD_ARRAY)
        coordinates = np.array([(0, 0), (1, 0), (1, 1), (0, 1)], np.float32)
        for point, radius, (red, green, blue, opacity) in decals:
            corners = np.asarray(point, np.float32) + np.array(
                [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], np.float32) * radius
            corners = np.ascontiguousarray(corners, np.float32)
            gl.glColor4f(red, green, blue, opacity)
            gl.glVertexPointer(3, FLOAT, 0, corners.ctypes.data)
            gl.glTexCoordPointer(2, FLOAT, 0, coordinates.ctypes.data)
            gl.glDrawArrays(QUADS, 0, 4)
        gl.glDisableClientState(COORD_ARRAY)
        gl.glDisable(TEXTURE_2D)
        gl.glBlendFunc(SRC_ALPHA, ONE_MINUS_SRC_ALPHA)
        gl.glDepthMask(1)

    @staticmethod
    def _behind(puffs, lights, world):
        """Which puffs are further from the camera than the flames."""
        centres = puffs[0]
        if not lights or not len(centres):
            return np.ones(len(centres), bool)
        return centres @ world[2, :3] < np.asarray(lights[0][0]) @ world[2, :3]

    def _puffs(self, puffs, world):
        centres, sizes, opacities = puffs[:3]
        if not len(centres):
            return
        gl = self.gl
        right, up, back = world[0, :3], world[1, :3], world[2, :3]
        order = np.argsort(centres @ back)  # the furthest first
        centres, half = centres[order], (sizes[order] / 2)[:, None]
        square = np.array([(0, 0), (1, 0), (1, 1), (0, 1)], np.float32)
        if len(puffs) > 3:  # High quality: turned, textured, coloured and lit by the sun
            colours, turns, pictures = (part[order] for part in puffs[3:])
            cos, sin = np.cos(turns)[:, None], np.sin(turns)[:, None]
            across, upward = cos * right + sin * up, cos * up - sin * right
            ways = np.stack([-across - upward, across - upward, across + upward,
                             -across + upward], 1)
            # each corner as if on a ball facing the camera, lit by the sun from its side: its
            # way out, 0.53 (+-across +-upward) + 0.66 back, is one long, so the light on it is
            sun = np.asarray(scene.SUN)
            towards = float(back @ sun)
            side, high = (cos * (right @ sun) + sin * (up @ sun),
                          cos * (up @ sun) - sin * (right @ sun))
            sunny = np.clip(0.53 * np.hstack([-side - high, side - high, side + high,
                                              -side + high]) + 0.66 * towards, 0.0, 1.0)
            thin = 1 - np.clip(opacities[order], 0, 1)[:, None]
            # it is lit by the sky as well, and thin smoke between the camera and the sun glows
            # with the light it scatters forward
            glare = 0.3 * thin * max(-towards, 0.0) ** 2
            light = 0.72 + 0.4 * sunny + glare
            shade = np.clip(colours[:, None, :] * light[..., None], 0, 255)
            colours = np.empty((len(centres), 4, 4), np.uint8)
            colours[..., :3] = shade
            colours[..., 3] = (255 * np.clip(opacities[order], 0, 1))[:, None]
            colours = colours.reshape(-1, 4)
            corners = (centres[:, None, :] + half[:, :, None] * ways).reshape(-1, 3)
            cells = np.c_[pictures % 2, pictures // 2].astype(np.float32) * 0.5
            coordinates = (cells[:, None, :] + 0.5 * square[None, :, :]).reshape(-1, 2)
            texture = self._smoke_texture()
        else:
            corners = np.stack([centres + half * (-right - up), centres + half * (right - up),
                                centres + half * (right + up), centres + half * (-right + up)],
                               1).reshape(-1, 3)
            coordinates = np.tile(square, (len(centres), 1))
            colours = np.full((len(corners), 4), 215, np.uint8)
            colours[:, 3] = np.repeat((255 * np.clip(opacities[order], 0, 1)).astype(np.uint8),
                                      4)
            texture = self._soft_texture()
        corners = np.ascontiguousarray(corners, np.float32)
        coordinates = np.ascontiguousarray(coordinates, np.float32)
        colours = np.ascontiguousarray(colours, np.uint8)
        gl.glEnable(BLEND)
        gl.glBlendFunc(SRC_ALPHA, ONE_MINUS_SRC_ALPHA)
        gl.glDepthMask(0)
        gl.glEnable(TEXTURE_2D)
        gl.glBindTexture(TEXTURE_2D, texture)
        gl.glEnableClientState(COLOR_ARRAY)
        gl.glEnableClientState(COORD_ARRAY)
        gl.glVertexPointer(3, FLOAT, 0, corners.ctypes.data)
        gl.glColorPointer(4, UBYTE, 0, colours.ctypes.data)
        gl.glTexCoordPointer(2, FLOAT, 0, coordinates.ctypes.data)
        gl.glDrawArrays(QUADS, 0, len(corners))
        gl.glDisableClientState(COORD_ARRAY)
        gl.glDisableClientState(COLOR_ARRAY)
        gl.glDisable(TEXTURE_2D)
        gl.glDepthMask(1)

    def _smoke_texture(self):
        """Four billowing puffs side by side, two by two: soft, uneven blobs of smoke."""
        if "smoke" not in self.textures:
            size, random = 64, np.random.default_rng(7)
            across = (np.arange(size) + 0.5) / size * 2 - 1
            falloff = np.clip(1 - across[None, :] ** 2 - across[:, None] ** 2, 0, 1) ** 2
            image = np.zeros((2 * size, 2 * size, 4), np.uint8)
            for cell in range(4):
                lumps = np.zeros((size, size))
                for count, weight in ((4, 0.5), (8, 0.3), (16, 0.2)):
                    grid = Image.fromarray(random.random((count + 1, count + 1)).astype(np.float32),
                                           "F")
                    lumps += weight * np.asarray(grid.resize((size, size),
                                                             Image.Resampling.BICUBIC))
                lumps = np.clip(lumps, 0, 1)
                row, column = divmod(cell, 2)
                part = image[row * size:(row + 1) * size, column * size:(column + 1) * size]
                part[..., :3] = (255 * (0.84 + 0.16 * lumps))[..., None].astype(np.uint8)
                part[..., 3] = (255 * np.clip(falloff * (0.35 + 0.9 * lumps), 0, 1)).astype(
                    np.uint8)
            self.texture("smoke", Image.fromarray(image, "RGBA"))
        return self.textures["smoke"][0]

    def _labels(self, labels, matrix, width, height, credit, overlay):
        """Everything drawn flat on top: the picture laid over the view, the credit for the
        map, and the names over the parts, which keep clear of the other two and each other."""
        gl = self.gl
        placed = []
        if overlay is not None:
            image, left, top = overlay
            placed.append((self._laid(image), (left, top)))
        if credit:
            writing = self._writing(self._wrapped(credit, width), None, self.small)
            placed.append((writing, (width - writing[3] - 4, 4)))
        if labels:
            screen = scene.project(np.array([point for point, _, _ in labels]), matrix,
                                   width, height)
            for (x, y), (_, text, colour) in zip(screen, labels):
                if np.isfinite(x) and -50 < x < width + 50 and 0 < y < height + 50:
                    writing = self._writing(text, colour)
                    left, top = x - writing[3] / 2, y - writing[4]
                    for _ in range(8):  # step out of the way of what is there already
                        for other, (ox, oy) in placed:
                            if (left < ox + other[3] and ox < left + writing[3]
                                    and top < oy + other[4] and oy < top + writing[4]):
                                top = (oy + other[4] + 2 if oy < height / 4
                                       else oy - writing[4] - 2)
                                break
                        else:
                            break
                    placed.append((writing, (left, top)))
        if not placed:
            return
        self._flat()
        gl.glEnable(BLEND)
        gl.glBlendFunc(SRC_ALPHA, ONE_MINUS_SRC_ALPHA)
        gl.glEnable(TEXTURE_2D)
        gl.glEnableClientState(COORD_ARRAY)
        for (name, s, t, wide, high), (left, top) in placed:
            left, top = round(left), round(top)
            x0, x1 = 2 * left / width - 1, 2 * (left + wide) / width - 1
            y0, y1 = 1 - 2 * top / height, 1 - 2 * (top + high) / height
            corners = np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], np.float32)
            coordinates = np.array([(0, 0), (s, 0), (s, t), (0, t)], np.float32)
            gl.glBindTexture(TEXTURE_2D, name)
            gl.glColor4f(1.0, 1.0, 1.0, 1.0)
            gl.glVertexPointer(2, FLOAT, 0, corners.ctypes.data)
            gl.glTexCoordPointer(2, FLOAT, 0, coordinates.ctypes.data)
            gl.glDrawArrays(QUADS, 0, 4)
        gl.glDisableClientState(COORD_ARRAY)
        gl.glDisable(TEXTURE_2D)
