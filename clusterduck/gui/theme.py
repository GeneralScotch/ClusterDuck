"""The window's shared look: colours, spacing and named ttk styles, light and dark.

Light mode keeps the system's native theme and adds the styles named here.  Native themes cannot
be recoloured, so dark mode draws with Tk's "clam" theme in dark greys.  ttk widgets follow their
style; plain Tk widgets (text, lists, canvases, menus) are marked with paint() and recoloured
when the mode changes.
"""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

LIGHT = {
    "bg": "#f0f0f0", "surface": "#ffffff", "button": "#e8e8e8", "border": "#d4d4d4",
    "text": "#1f1f1f", "muted": "#6b6b6b", "accent": "#0b5cad", "accent_active": "#08498a",
    "accent_text": "#ffffff", "disabled": "#c4c4c4", "link": "#0b5cad", "error": "#b00020",
    "warning": "#7a5200", "warning_bg": "#fff6e0", "select": "#cde3f8", "select_text": "#1f1f1f",
}
DARK = {  # dark greys, not black
    "bg": "#2f3033", "surface": "#393a3e", "button": "#45474c", "border": "#55575d",
    "text": "#e6e6e6", "muted": "#aaadb4", "accent": "#3b78c4", "accent_active": "#4a8bdb",
    "accent_text": "#ffffff", "disabled": "#5c5e64", "link": "#86bdf7", "error": "#ff949c",
    "warning": "#f2cd7c", "warning_bg": "#4d432b", "select": "#40689a", "select_text": "#ffffff",
}

# spacing steps, in 96 dpi pixels
XS, S, M, L = 4, 8, 12, 18


def px(widget, value):
    """Scale a size in 96 dpi pixels to the screen's resolution."""
    return int(round(value * widget.winfo_fpixels("1i") / 96))


def is_dark(widget):
    return getattr(widget._root(), "dark_mode", False)


def color(widget, role):
    """The colour a role has in the widget's window just now."""
    return (DARK if is_dark(widget) else LIGHT)[role]


def paint(widget, **roles):
    """Colour a plain Tk widget by role, e.g. background="surface", and keep it up to date."""
    widget._paint = dict(getattr(widget, "_paint", {}), **roles)
    widget.configure(**{option: color(widget, role) for option, role in roles.items()})


def apply(root, dark=False):
    """Set up the styles of a window, or change it between light and dark."""
    style = ttk.Style(root)
    if not hasattr(root, "native_theme"):
        root.native_theme = style.theme_use()
        body = tkfont.nametofont("TkDefaultFont", root=root).actual()
        size = body["size"]

        def bold(extra):
            font = tkfont.Font(root=root, **body)
            font.configure(weight="bold", size=size + (extra if size >= 0 else -extra - 1))
            return font

        root.heading_font, root.title_font, root.value_font = bold(0), bold(2), bold(3)
    root.dark_mode = dark
    colors = DARK if dark else LIGHT
    style.theme_use("clam" if dark else root.native_theme)
    if dark:
        _dark_widgets(style, colors)
        _tick_boxes(root, style, colors)
    _named_styles(root, style, colors)
    _bordered_styles(root, style, colors)
    _options(root, colors)
    repaint(root)


def _named_styles(root, style, c):
    line = tkfont.nametofont("TkDefaultFont", root=root).metrics("linespace")
    style.configure("Treeview", rowheight=line + px(root, 6))
    style.configure("TNotebook.Tab", padding=(px(root, S), px(root, 2)))
    style.configure("Heading.TLabel", font=root.heading_font)
    style.configure("Title.TLabel", font=root.title_font)
    style.configure("Muted.TLabel", foreground=c["muted"])
    style.configure("Link.TLabel", foreground=c["link"])
    style.configure("Error.TLabel", foreground=c["error"])
    style.configure("Warning.TLabel", foreground=c["warning"], background=c["warning_bg"])
    style.configure("Error.TEntry", foreground=c["error"])
    style.configure("Inline.TButton", padding=(px(root, XS), 0))
    style.configure("Section.TButton", font=root.heading_font, anchor="w",
                    padding=(px(root, S), px(root, XS)))

    # the strip across the top of the window
    style.configure("Strip.TFrame", background=c["surface"])
    style.configure("Strip.TLabel", background=c["surface"], foreground=c["text"])
    style.configure("Title.Strip.TLabel", font=root.title_font)
    style.configure("Muted.Strip.TLabel", foreground=c["muted"])
    style.configure("Warning.Strip.TLabel", background=c["warning_bg"], foreground=c["warning"],
                    font=root.heading_font, padding=(px(root, S), px(root, 2)))
    style.configure("Strip.TCheckbutton", background=c["surface"], foreground=c["text"])
    style.map("Strip.TCheckbutton", background=[("active", c["surface"])])
    # small labels on the strip that open the settings they name
    style.configure("Chip.Strip.TLabel", background=c["bg"], foreground=c["text"],
                    padding=(px(root, S), px(root, 2)))
    style.configure("Warn.Chip.Strip.TLabel", background=c["warning_bg"],
                    foreground=c["warning"])
    style.configure("Space.TNotebook.Tab", font=root.heading_font,
                    padding=(px(root, M), px(root, XS)))

    # cards of headline numbers
    for prefix, back, name, value in (("", c["surface"], c["muted"], c["text"]),
                                      ("Warn.", c["warning_bg"], c["warning"], c["warning"])):
        style.configure(f"{prefix}Card.TLabel", background=back, foreground=name)
        style.configure(f"{prefix}Value.Card.TLabel", background=back, foreground=value,
                        font=root.value_font)
    # text on a card that is read rather than glanced at
    style.configure("Body.Card.TLabel", background=c["surface"], foreground=c["text"])
    style.configure("Head.Card.TLabel", background=c["surface"], foreground=c["text"],
                    font=root.heading_font)


def _bordered_styles(root, style, c):
    """The main action and the menu bar's buttons.  Native buttons cannot be coloured, so their
    border is borrowed from clam."""
    if "Accent.border" not in style.element_names():
        style.element_create("Accent.border", "from", "clam", "Button.border")
    for name, part in (("Accent.TButton", "Button"), ("Bar.TMenubutton", "Menubutton")):
        style.layout(name, [("Accent.border", {"sticky": "nswe", "border": 1, "children": [
            (f"{part}.padding", {"sticky": "nswe", "children": [
                (f"{part}.label", {"sticky": "nswe"})]})]})])

    def border(name, back, active, disabled):
        for option in ("background", "lightcolor", "darkcolor"):
            style.map(name, **{option: [("disabled", disabled), ("pressed", active),
                                        ("active", active), ("focus", back)]})

    style.configure("Accent.TButton", background=c["accent"], foreground=c["accent_text"],
                    bordercolor=c["accent"], lightcolor=c["accent"], darkcolor=c["accent"],
                    relief="flat", anchor="center", font=root.heading_font,
                    padding=(px(root, M), px(root, XS)))
    border("Accent.TButton", c["accent"], c["accent_active"], c["disabled"])
    style.map("Accent.TButton",
              bordercolor=[("disabled", c["disabled"]), ("pressed", c["accent_active"]),
                           ("active", c["accent_active"]), ("focus", c["text"])],
              foreground=[("disabled", c["muted"] if is_dark(root) else c["surface"])])

    style.configure("Bar.TMenubutton", background=c["bg"], foreground=c["text"], relief="flat",
                    bordercolor=c["bg"], lightcolor=c["bg"], darkcolor=c["bg"],
                    padding=(px(root, S), px(root, 2)))
    style.configure("Bar.TMenubutton", width=0)
    border("Bar.TMenubutton", c["bg"], c["select"], c["bg"])
    style.map("Bar.TMenubutton", bordercolor=[("pressed", c["select"]), ("active", c["select"])],
              foreground=[("pressed", c["select_text"]), ("active", c["select_text"])])


def _dark_widgets(style, c):
    style.configure(".", background=c["bg"], foreground=c["text"], fieldbackground=c["surface"],
                    bordercolor=c["border"], lightcolor=c["bg"], darkcolor=c["bg"],
                    troughcolor=c["surface"], selectbackground=c["select"],
                    selectforeground=c["select_text"], insertcolor=c["text"],
                    arrowcolor=c["text"], focuscolor=c["muted"])
    style.map(".", foreground=[("disabled", c["muted"])])
    for name in ("TButton", "Heading", "TScrollbar", "TScale", "TMenubutton"):
        style.configure(name, background=c["button"], lightcolor=c["button"],
                        darkcolor=c["button"], foreground=c["text"])
        style.map(name, background=[("disabled", c["bg"]), ("pressed", c["select"]),
                                    ("active", c["disabled"])])
    for name in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(name, fieldbackground=c["surface"], foreground=c["text"],
                        background=c["button"], lightcolor=c["surface"])
        style.map(name, fieldbackground=[("disabled", c["bg"]), ("readonly", c["surface"])],
                  foreground=[("disabled", c["muted"])],
                  selectbackground=[("readonly", c["surface"])],
                  selectforeground=[("readonly", c["text"])])
    for name in ("TCheckbutton", "TRadiobutton"):
        style.configure(name, indicatorbackground=c["surface"], indicatorforeground=c["text"])
        style.map(name, background=[("active", c["bg"])],
                  indicatorbackground=[("disabled", c["bg"]), ("selected", c["accent"]),
                                       ("pressed", c["button"])],
                  indicatorforeground=[("disabled", c["muted"]),
                                       ("selected", c["accent_text"])])
    style.configure("TButton", padding=(6, 2))  # as compact as the light buttons
    style.configure("TNotebook", background=c["bg"], bordercolor=c["border"])
    style.configure("TNotebook.Tab", background=c["button"], foreground=c["muted"],
                    lightcolor=c["button"])
    style.map("TNotebook.Tab", background=[("selected", c["bg"])],
              foreground=[("selected", c["text"])], lightcolor=[("selected", c["bg"])])
    style.configure("Treeview", background=c["surface"], fieldbackground=c["surface"],
                    foreground=c["text"])
    style.map("Treeview", background=[("selected", c["select"])],
              foreground=[("selected", c["select_text"])])
    style.configure("TLabelframe", bordercolor=c["border"], lightcolor=c["bg"],
                    darkcolor=c["bg"])
    style.configure("TProgressbar", background=c["accent"], lightcolor=c["accent"],
                    darkcolor=c["accent"], troughcolor=c["surface"])
    style.configure("TSeparator", background=c["border"])


def _tick_boxes(root, style, c):
    """clam marks a ticked box with a cross, which reads as "excluded": draw ticks instead."""
    if "Tick.indicator" not in style.element_names():
        size = px(root, 15)

        def box(fill, edge, tick=None):
            big = 64  # drawn large and shrunk, for smooth lines
            picture = Image.new("RGBA", (big + 20, big), (0, 0, 0, 0))  # with a gap after it
            draw = ImageDraw.Draw(picture)
            draw.rounded_rectangle((2, 2, big - 3, big - 3), radius=10, fill=fill, outline=edge,
                                   width=4)
            if tick:
                draw.line(((15, 33), (27, 46), (49, 19)), fill=tick, width=9, joint="curve")
            small = picture.resize((size * (big + 20) // big, size), Image.LANCZOS)
            return ImageTk.PhotoImage(small, master=root)

        root.tick_images = (box(c["surface"], c["muted"]),
                            box(c["accent"], c["accent"], c["accent_text"]),
                            box(c["bg"], c["disabled"]),
                            box(c["disabled"], c["disabled"], c["muted"]))
        off, on, off_greyed, on_greyed = root.tick_images
        style.element_create("Tick.indicator", "image", off, ("disabled", "selected", on_greyed),
                             ("disabled", off_greyed), ("selected", on), sticky="w")
    style.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
        ("Tick.indicator", {"side": "left", "sticky": ""}),
        ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
            ("Checkbutton.label", {"sticky": "nswe"})]})]})])


def _options(root, c):
    """Defaults for Tk widgets made later: dialogs and the lists under comboboxes."""
    for pattern, role in (("*Toplevel.background", "bg"),
                          ("*TCombobox*Listbox.background", "surface"),
                          ("*TCombobox*Listbox.foreground", "text"),
                          ("*TCombobox*Listbox.selectBackground", "select"),
                          ("*TCombobox*Listbox.selectForeground", "select_text")):
        root.option_add(pattern, c[role])


def _rgb(hex_color):
    return tuple(int(hex_color[i:i + 2], 16) for i in (1, 3, 5))


def darken(picture):
    """A drawing made for white paper, redrawn for dark mode: light parts turn dark and dark parts
    light, while colours keep their hue.  White becomes the dark surface colour exactly and black
    the dark text colour, so the drawing sits on the window without a box round it."""
    import numpy as np

    rgb = np.asarray(picture.convert("RGB"), dtype=np.float32)
    to_yiq = np.array([[0.299, 0.587, 0.114], [0.596, -0.274, -0.322], [0.211, -0.523, 0.312]],
                      dtype=np.float32)
    yiq = rgb @ to_yiq.T
    back, front = (np.array(_rgb(DARK[role]), dtype=np.float32) for role in ("surface", "text"))
    back_y, front_y = float(back @ to_yiq[0]), float(front @ to_yiq[0])
    share = 1.0 - yiq[..., 0] / 255.0  # 0 on white paper, 1 on black ink
    yiq[..., 0] = back_y + share * (front_y - back_y)
    out = yiq @ np.linalg.inv(to_yiq).T
    # the greys keep the slight tint of the surface they turn into, fading towards the text's
    out += (1.0 - share)[..., None] * (back - back_y) + share[..., None] * (front - front_y)
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")


def _walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from _walk(child)


def repaint(root):
    """Recolour everything ttk styles do not reach."""
    c = DARK if is_dark(root) else LIGHT
    for widget in list(_walk(root)):
        if isinstance(widget, (tk.Tk, tk.Toplevel)):
            widget.configure(background=c["bg"])
            dress(widget)
        elif isinstance(widget, tk.Menu):
            widget.configure(background=c["surface"], foreground=c["text"],
                             activebackground=c["select"], activeforeground=c["select_text"],
                             disabledforeground=c["muted"], selectcolor=c["text"])
        elif isinstance(widget, ttk.Combobox):
            popdown = widget.tk.call("ttk::combobox::PopdownWindow", widget)
            widget.tk.call(f"{popdown}.f.l", "configure", "-background", c["surface"],
                           "-foreground", c["text"], "-selectbackground", c["select"],
                           "-selectforeground", c["select_text"])
        if hasattr(widget, "_paint"):
            paint(widget, **widget._paint)
        if hasattr(widget, "theme_changed"):
            widget.theme_changed()


def dress(window):
    """Give a window the title bar that goes with the mode (Windows only)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        window.update_idletasks()
        user32 = ctypes.WinDLL("user32")
        user32.GetParent.argtypes = (wintypes.HWND,)
        user32.GetParent.restype = wintypes.HWND
        value = ctypes.c_int(1 if is_dark(window) else 0)
        ctypes.WinDLL("dwmapi").DwmSetWindowAttribute(
            wintypes.HWND(user32.GetParent(window.winfo_id())), 20, ctypes.byref(value),
            ctypes.sizeof(value))
    except (AttributeError, OSError, tk.TclError):
        pass  # an older Windows keeps the light title bar
