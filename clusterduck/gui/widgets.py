"""Small reusable pieces of the window: tables, pictures, text, cards and folding sections."""

from __future__ import annotations

import io
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from PIL import Image, ImageTk

from . import theme
from .theme import px


def _sort_key(text):
    try:
        return 0, float(text.split()[0].lstrip("<").replace(",", "")), ""
    except (ValueError, IndexError):
        return 1, 0.0, text.lower()


class Table(ttk.Frame):
    """A list with column headings and scroll bars; rows keep their original index."""

    def __init__(self, master, columns=(), widths=None, height=6, sortable=False, horizontal=False):
        super().__init__(master)
        self.sortable, self.horizontal = sortable, horizontal
        self.rows, self._sorted = [], None
        self.tree = ttk.Treeview(self, show="headings", height=height, selectmode="browse")
        self.tree.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=bar.set)
        if horizontal:
            across = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
            across.grid(row=1, column=0, sticky="ew")
            self.tree.configure(xscrollcommand=across.set)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        if columns:
            self.set_columns(columns, widths)

    def set_columns(self, columns, widths=None):
        ids = [f"c{i}" for i in range(len(columns))]
        self.tree.delete(*self.tree.get_children())
        self.tree.configure(columns=ids, displaycolumns=ids)
        for i, (column, title) in enumerate(zip(ids, columns)):
            options = {"text": title, "anchor": "w"}
            if self.sortable:
                options["command"] = lambda index=i: self.sort(index)
            self.tree.heading(column, **options)
            width = px(self, widths[i] if widths else 110)
            stretch = not self.horizontal and i == len(ids) - 1
            self.tree.column(column, anchor="w", width=width, minwidth=px(self, 30), stretch=stretch)

    def fill(self, rows):
        self.rows = [tuple(str(cell) for cell in row) for row in rows]
        self._sorted = None
        self._draw(range(len(self.rows)))

    def fit(self, limit=460):
        """Widen each column to its longest entry (up to limit pixels)."""
        body = tkfont.nametofont("TkDefaultFont")
        for i, column in enumerate(self.tree["columns"]):
            texts = [self.tree.heading(column, "text")] + [r[i] for r in self.rows[:300] if i < len(r)]
            width = max(body.measure(str(t)) for t in texts) + px(self, 20)
            self.tree.column(column, width=min(width, px(self, limit)))

    def _draw(self, order):
        self.tree.delete(*self.tree.get_children())
        for i in order:
            self.tree.insert("", "end", iid=str(i), values=self.rows[i])

    def sort(self, column):
        descending = self._sorted == (column, False)
        order = sorted(range(len(self.rows)), reverse=descending,
                       key=lambda i: _sort_key(self.rows[i][column]))
        chosen = self.selected()
        self._sorted = (column, descending)
        self._draw(order)
        if chosen is not None:
            self.select(chosen)

    def selected(self):
        selection = self.tree.selection()
        return int(selection[0]) if selection else None

    def select(self, index):
        if self.tree.exists(str(index)):
            self.tree.selection_set(str(index))
            self.tree.see(str(index))


class Note(ttk.Frame):
    """Read-only wrapped text with a scroll bar."""

    def __init__(self, master, height=3, warning=False, monospace=False, auto_bar=False):
        super().__init__(master)
        self.text = tk.Text(self, height=height, wrap="word", relief="flat", borderwidth=0,
                            highlightthickness=1, padx=6, pady=4,
                            font="TkFixedFont" if monospace else "TkDefaultFont")
        theme.paint(self.text, highlightbackground="border", highlightcolor="border",
                    selectbackground="select", selectforeground="select_text")
        self.warn(warning)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.bar = bar
        self.text.configure(yscrollcommand=self._scrolled if auto_bar else bar.set,
                            state="disabled")
        self.text.grid(row=0, column=0, sticky="nsew")
        if not auto_bar:
            bar.grid(row=0, column=1, sticky="ns")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

    def _scrolled(self, first, last):
        """Show the scroll bar only when some of the text is out of sight."""
        self.bar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self.bar.grid_remove()
        else:
            self.bar.grid(row=0, column=1, sticky="ns")

    def warn(self, warning):
        """Colour the box as a warning, or as ordinary text."""
        theme.paint(self.text, background="warning_bg" if warning else "surface",
                    foreground="warning" if warning else "text")

    def set(self, content):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("end", content)
        self.text.configure(state="disabled")

    def add(self, line):
        self.text.configure(state="normal")
        self.text.insert("end", line + "\n")
        self.text.configure(state="disabled")
        self.text.see("end")

    def get(self):
        return self.text.get("1.0", "end-1c")


class ImageView(ttk.Frame):
    """A picture that fits the window, fits its width, or is shown at full size."""

    def __init__(self, master, mode="width", scrollbars=True):
        super().__init__(master)
        self.mode = mode
        self.original = self._photo = self._pending = None
        self._message = ""
        self.canvas = tk.Canvas(self, highlightthickness=0, height=px(self, 120),
                                width=px(self, 200))
        theme.paint(self.canvas, background="surface")
        down = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        across = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=down.set, xscrollcommand=across.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        if scrollbars:
            down.grid(row=0, column=1, sticky="ns")
            across.grid(row=1, column=0, sticky="ew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas.bind("<Configure>", lambda event: self._later())
        self.canvas.bind("<Destroy>", lambda event: self._pending and self.after_cancel(self._pending))
        self.canvas.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(-e.delta // 40, "units"))
        self.canvas.bind("<Shift-MouseWheel>",
                         lambda e: self.canvas.xview_scroll(-e.delta // 40, "units"))
        self.canvas.configure(yscrollincrement=px(self, 12), xscrollincrement=px(self, 12))

    def show(self, data, keep_position=False):
        """Show a picture from its top, or stay scrolled where the last one was."""
        top = self.canvas.canvasy(0) if keep_position and self.original is not None else 0
        picture = Image.open(io.BytesIO(data))
        self.original = picture.convert("RGB")
        self._render()
        self.canvas.xview_moveto(0)
        region = str(self.canvas.cget("scrollregion")).split()
        height = float(region[3]) if len(region) == 4 else 0.0
        self.canvas.yview_moveto(top / height if height > 0 else 0)

    def theme_changed(self):
        self._render()

    def clear(self, message=""):
        self.original, self._message = None, message
        self._render()

    def set_mode(self, mode):
        self.mode = mode
        self._render()
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)

    def _later(self):
        if self._pending:
            self.after_cancel(self._pending)
        self._pending = self.after(80, self._render)

    def _render(self):
        self._pending = None
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        self.canvas.delete("all")
        if self.original is None:
            self.canvas.create_text(max(width // 2, 100), max(height // 2, 30), text=self._message,
                                    fill=theme.color(self, "muted"), font="TkDefaultFont", width=max(width - 40, 160))
            self.canvas.configure(scrollregion=(0, 0, width, height))
            return
        if width < 20 or height < 20:
            return  # not laid out yet; a Configure event follows
        image_width, image_height = self.original.size
        largest = self.winfo_fpixels("1i") / 96
        if self.mode == "full":
            factor = 1.0
        elif self.mode == "fit":
            factor = min(width / image_width, height / image_height, largest)
        else:
            factor = min(width / image_width, largest)
        size = (max(1, int(image_width * factor)), max(1, int(image_height * factor)))
        self._photo = ImageTk.PhotoImage(self.original.resize(size, Image.LANCZOS),
                                         master=self.canvas)
        left = max((width - size[0]) // 2, 0)
        self.canvas.create_image(left, 0, anchor="nw", image=self._photo)
        self.canvas.configure(scrollregion=(0, 0, max(size[0], width), max(size[1], height)))


class Card(tk.Frame):
    """One headline number with its name above and a line of detail below."""

    def __init__(self, master, title):
        super().__init__(master, highlightthickness=1, borderwidth=0)
        theme.paint(self, background="surface", highlightbackground="border",
                    highlightcolor="border")
        self.title = ttk.Label(self, text=title)
        self.value = ttk.Label(self)
        self.detail = ttk.Label(self)
        for label, pady in ((self.title, (3, 0)), (self.value, (0, 0)), (self.detail, (0, 3))):
            label.pack(anchor="w", fill="x", padx=px(self, 10),
                       pady=tuple(px(self, v) for v in pady))
        self.show("-")

    def wrap(self, width):
        """Wrap long titles and details at this width. CardRow sets it from its own width:
        a label that set it from its own size would resize, re-wrap and never settle."""
        for label in (self.title, self.detail):
            label.configure(wraplength=width)

    def show(self, value, detail="", warning=False):
        self.warning = warning
        prefix = "Warn." if warning else ""
        theme.paint(self, background="warning_bg" if warning else "surface")
        self.title.configure(style=f"{prefix}Card.TLabel")
        self.value.configure(text=value, style=f"{prefix}Value.Card.TLabel")
        self.detail.configure(text=detail, style=f"{prefix}Card.TLabel")


class CardRow(ttk.Frame):
    """Cards side by side, sharing the width."""

    def __init__(self, master):
        super().__init__(master)
        self.cards = {}
        self._wrap = None
        self.bind("<Configure>", lambda e: self._rewrap(e.width))

    def _rewrap(self, width):
        if not self.cards:
            return
        gaps = px(self, 8) * (len(self.cards) - 1)
        wrap = max((width - gaps) // len(self.cards) - 2 * px(self, 10) - 2, px(self, 60))
        if wrap != self._wrap:
            self._wrap = wrap
            for card in self.cards.values():
                card.wrap(wrap)

    def set_titles(self, titles):
        for card in self.cards.values():
            card.destroy()
        for column in range(self.grid_size()[0]):
            self.columnconfigure(column, weight=0, uniform="")
        self.cards = {}
        for column, title in enumerate(titles):
            self.columnconfigure(column, weight=1, uniform="cards")
            card = self.cards[title] = Card(self, title)
            card.grid(row=0, column=column, sticky="nsew",
                      padx=(0 if column == 0 else px(self, 8), 0))
        self._wrap = None
        self._rewrap(self.winfo_width())


class Section(ttk.Frame):
    """A heading that folds its contents away.  Put them in .body."""

    def __init__(self, master, title, opened=False, on_help=None):
        super().__init__(master)
        self.title, self.badge, self.opened = title, "", opened
        self.columnconfigure(0, weight=1)
        self.button = ttk.Button(self, style="Section.TButton", command=self.toggle)
        self.button.grid(row=0, column=0, sticky="ew")
        if on_help:  # a "?" that opens the help for this group
            ttk.Button(self, text="?", width=2, style="Inline.TButton", command=on_help).grid(
                row=0, column=1, padx=(4, 0))
        self.body = ttk.Frame(self, padding=(px(self, 8), px(self, 4), 0, px(self, 4)))
        self.set_open(opened)

    def toggle(self):
        self.set_open(not self.opened)

    def set_open(self, opened):
        self.opened = opened
        if opened:
            self.body.grid(row=1, column=0, sticky="ew")
        else:
            self.body.grid_remove()
        self._label()

    def set_badge(self, text):
        """A few words on the heading, so a folded section does not hide changes."""
        self.badge = text
        self._label()

    def _label(self):
        arrow = "\u25be" if self.opened else "\u25b8"
        extra = f"   ({self.badge})" if self.badge else ""
        self.button.configure(text=f"{arrow}  {self.title}{extra}")


class ScrollFrame(ttk.Frame):
    """A frame that scrolls up and down when its contents are taller than it.  Fill .body."""

    def __init__(self, master):
        super().__init__(master)
        self.canvas = tk.Canvas(self, highlightthickness=0, height=px(self, 200),
                                width=px(self, 200))
        theme.paint(self.canvas, background="bg")
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set, yscrollincrement=px(self, 12))
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.body = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window(0, 0, anchor="nw", window=self.body)
        self.canvas.bind("<Configure>", self._resized)
        self.body.bind("<Configure>", lambda e: self._fit())
        self.bind_all("<MouseWheel>", self._wheel, add="+")

    @property
    def scrollable(self):
        return self.body.winfo_reqheight() > self.canvas.winfo_height() > 1

    def _resized(self, event):
        self.canvas.itemconfigure(self._window, width=event.width)
        self._fit()

    def _fit(self):
        height = self.body.winfo_reqheight()
        self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(),
                                            max(height, self.canvas.winfo_height())))
        if self.scrollable:
            self.bar.grid(row=0, column=1, sticky="ns")
        else:
            self.bar.grid_remove()
            self.canvas.yview_moveto(0)

    def see(self, widget):
        """Scroll so that a widget in the body is in view."""
        self.update_idletasks()
        if not self.scrollable:
            return
        top = widget.winfo_rooty() - self.body.winfo_rooty()
        bottom = top + widget.winfo_height()
        shown, total = self.canvas.winfo_height(), self.body.winfo_reqheight()
        first = self.canvas.canvasy(0)
        if top < first:
            self.canvas.yview_moveto(top / total)
        elif bottom > first + shown:
            self.canvas.yview_moveto(min(bottom + px(self, 12) - shown, total - shown) / total)

    def _wheel(self, event):
        if str(event.widget).startswith(str(self.canvas)) and self.scrollable:
            self.canvas.yview_scroll(-event.delta // 40, "units")
