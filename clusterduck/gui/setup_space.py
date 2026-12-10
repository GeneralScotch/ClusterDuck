"""Space 1, Set up: the design above, and below it the settings of the run beside what the run
will do.  The two are on one screen because a study goes back and forth between them."""

from __future__ import annotations

from tkinter import ttk

from . import prefs
from .design_tab import DesignTab
from .simulate_tab import SimulateTab
from .theme import S, px
from .widgets import ScrollFrame

SPLIT = 0.47  # of the height, above the line between the design and the settings, at first


def saved_split():
    """Where the user last left the line between the design and the settings, as a share of the
    height; a damaged or hand-edited value is ignored."""
    value = prefs.load().get("setup_split")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0.2 <= value <= 0.8:
        return float(value)
    return SPLIT


class SetupSpace(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.topic = "design"  # the help page F1 opens: the part last turned to
        self._placed = False
        panes = self.panes = ttk.PanedWindow(self, orient="vertical")
        panes.pack(fill="both", expand=True)
        top = ttk.Frame(panes)
        bottom = ttk.Frame(panes, padding=(px(self, 10), px(self, S), px(self, 10), px(self, 10)))
        panes.add(top, weight=1)
        panes.add(bottom, weight=1)
        across = self.across = ttk.PanedWindow(bottom, orient="horizontal")
        across.pack(fill="both", expand=True)
        self._panel_moved = False
        self.book = ttk.Notebook(across)
        beside = ScrollFrame(across)  # scrolls only in a short window
        beside.canvas.configure(width=px(self, 330))
        across.add(self.book, weight=1)
        across.add(beside, weight=0)

        self.design = app.design = DesignTab(top, app, self.book)
        self.design.pack(fill="both", expand=True)
        self.simulate = app.simulate = SimulateTab(self.book, app, beside.body)
        self.book.insert(0, self.simulate, text="Settings")
        self.book.select(self.simulate)
        self._page = self.book.select()
        self.book.bind("<<NotebookTabChanged>>", self._page_changed)
        panes.bind("<Configure>", self._place_line, add="+")
        panes.bind("<ButtonRelease-1>", self._line_moved, add="+")
        across.bind("<Configure>", self._size_panel, add="+")
        across.bind("<ButtonRelease-1>", lambda e: setattr(self, "_panel_moved", True), add="+")

    def _size_panel(self, event):
        """Keep "This run" to about a quarter of the width, so that the settings have room in
        a small window, until the user drags the line beside it."""
        if self._panel_moved or event.width < 200:
            return
        panel = min(max(int(event.width * 0.24), px(self, 240)), px(self, 360))
        self.across.sashpos(0, event.width - panel)

    def _place_line(self, event):
        """Put the line between the design and the settings where it was left, once the space
        has its size."""
        if self._placed or event.height < 200:
            return
        self._placed = True
        self.panes.sashpos(0, int(event.height * saved_split()))

    def _line_moved(self, event=None):
        height = self.panes.winfo_height()
        if height > 200:
            prefs.save(setup_split=round(self.panes.sashpos(0) / height, 3))

    def _page_changed(self, event=None):
        """A page was turned to (the notebook also says so when it first shows, which is not)."""
        on = self.book.select()
        if on == self._page:
            return
        self._page = on
        self.topic = "simulate" if on in (str(self.simulate), str(self.simulate.log)) else "design"

    def show_design(self):
        self.topic = "design"

    def show_settings(self):
        self.book.select(self.simulate)
        self.topic = "simulate"
