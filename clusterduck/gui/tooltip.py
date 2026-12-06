"""A line of help that appears when the pointer rests on a widget."""

from __future__ import annotations

import tkinter as tk

from . import theme
from .theme import px

DELAY = 600  # ms the pointer must rest before the tip appears


class Tooltip:
    def __init__(self, widget, text):
        self.widget, self.text = widget, text
        self.tip = None
        self._after = None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")
        widget.bind("<Destroy>", self.hide, add="+")

    def _enter(self, event=None):
        self.hide()
        self._after = self.widget.after(DELAY, self.show)

    def show(self):
        self._after = None
        if self.tip is not None or not self.text:
            return
        try:
            x = self.widget.winfo_pointerx() + px(self.widget, 12)
            y = self.widget.winfo_pointery() + px(self.widget, 18)
            tip = self.tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{x}+{y}")
            theme.paint(tip, background="border")
            label = tk.Label(tip, text=self.text, justify="left", wraplength=px(self.widget, 340),
                             padx=px(self.widget, 8), pady=px(self.widget, 5), borderwidth=0)
            theme.paint(label, background="surface", foreground="text")
            label.pack(padx=1, pady=1)
        except tk.TclError:
            self.tip = None

    def hide(self, event=None):
        if self._after is not None:
            try:
                self.widget.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        if self.tip is not None:
            try:
                self.tip.destroy()
            except tk.TclError:
                pass
            self.tip = None


def attach(text, *widgets):
    """Give each widget the same tip.  Returns the tips, so a caller can keep them."""
    return [Tooltip(widget, text) for widget in widgets if widget is not None]
