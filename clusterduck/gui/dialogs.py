"""What the windows that open over the main one share: where they go, holding the input while
they are up, and doing slow work without freezing them."""

from __future__ import annotations

import queue

from . import theme
from .tasks import Task


def place(window, parent):
    """Put a window over the one it belongs to."""
    window.update_idletasks()
    top = parent.winfo_toplevel()
    x = top.winfo_rootx() + (top.winfo_width() - window.winfo_reqwidth()) // 2
    y = top.winfo_rooty() + (top.winfo_height() - window.winfo_reqheight()) // 3
    window.geometry(f"+{max(x, 0)}+{max(y, 0)}")


def show(window):
    """Finish a new window: colour it and put it over its owner."""
    theme.repaint(window)
    theme.dress(window)
    place(window, window.master)


def modal(window):
    """Show a window and wait until it closes, then give the input back to the window it came
    from, if that one had it."""
    parent = window.master
    window.grab_set()
    window.wait_window()
    top = parent.winfo_toplevel()
    if parent.winfo_exists() and top.winfo_class() == "Toplevel":
        top.grab_set()


def run(widget, work, done):
    """Do work() in the background, then done(outcome, value) on the window's thread: ("done",
    what work returned) or ("error", what went wrong). Not at all if the widget has gone."""
    task = Task("", lambda progress, say: work())
    root = widget._root()

    def poll():
        try:
            outcome, value = task.result.get_nowait()
        except queue.Empty:
            root.after(80, poll)
            return
        if widget.winfo_exists():
            done(outcome, value)

    root.after(80, poll)
    return task
