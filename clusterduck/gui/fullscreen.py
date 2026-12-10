"""Full screen: one window that fills the screen, for a chart, a map or the 3D replay.

FullScreen is the window: a thin strip with a title and a Close button over a body the caller
fills. Esc, F11 or Close shuts it. open_image and open_map fill it with a second view of what a
tab already shows, so the tab itself is not changed; the 3D replay builds its own body (see
AnimationTab.go_full)."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .. import helptext
from . import theme
from .theme import S, px
from .tooltip import attach

CLOSE_KEYS = ("<Escape>", "<F11>")


class FullScreen(tk.Toplevel):
    def __init__(self, owner, title, on_close=None):
        super().__init__(owner)
        self.on_close = on_close
        self.title(f"ClusterDuck - {title}")
        theme.dress(self)
        self.configure(background=theme.color(self, "bg"))
        strip = ttk.Frame(self, padding=(px(self, S), px(self, 4)))
        strip.pack(fill="x")
        ttk.Label(strip, text=title, style="Title.TLabel").pack(side="left")
        self.close_button = ttk.Button(strip, text="Close (Esc)", command=self.close)
        self.close_button.pack(side="right")
        attach(helptext.SETTINGS["fullscreen_close"], self.close_button)
        self.tools = ttk.Frame(strip)  # the caller's own buttons, beside Close
        self.tools.pack(side="right", padx=(0, px(self, S)))
        self.body = ttk.Frame(self, padding=(px(self, S), 0, px(self, S), px(self, S)))
        self.body.pack(fill="both", expand=True)
        for sequence in CLOSE_KEYS:
            self.bind(sequence, lambda e: self.close())
        self.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.attributes("-fullscreen", True)
        except tk.TclError:  # a platform without it: fill the screen by hand
            self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")
        self.focus_set()

    def close(self):
        if self.on_close is not None:
            callback, self.on_close = self.on_close, None
            callback()
        try:
            self.destroy()
        except tk.TclError:
            pass


def expand_button(widget, command, tip=None):
    """A small Full screen button in the top right corner of a widget (a canvas)."""
    button = ttk.Button(widget, text="Full screen", style="Inline.TButton", command=command)
    button.place(relx=1.0, x=-px(widget, 6), y=px(widget, 6), anchor="ne")
    attach(tip or helptext.SETTINGS["fullscreen_open"], button)
    return button


def open_image(owner, title, source):
    """The picture of an ImageView, fitted to the whole screen."""
    from .widgets import ImageView

    if source.original is None:
        return None
    window = FullScreen(owner, title)
    view = ImageView(window.body, mode="fit", scrollbars=False, follow_theme=source.follow_theme)
    view.pack(fill="both", expand=True)
    view.show_picture(source.original)
    return window


def open_map(owner, title, source):
    """A MapView's map on the whole screen. It follows the one in the tab while open: the same
    scene, and a point picked here is picked there."""
    from .mapview import MapView

    window = FullScreen(owner, title)
    big = MapView(window.body, source.on_pick)
    big.pack(fill="both", expand=True)
    big.show(source.scene, source.base, source.aerial, refit=True, message=source.message)
    ttk.Button(window.tools, text="Fit", command=big.fit).pack(side="left")
    source.mirror = big

    def release():
        if source.mirror is big:
            source.mirror = None

    window.on_close = release
    big.bind("<Destroy>", lambda e: release() if e.widget is big else None, add="+")
    return window
