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
        # a cell too narrow for its text shows the whole of it when the pointer rests on it
        from .tooltip import Tooltip
        self._tip, self._tip_cell = Tooltip(self.tree, ""), None
        self.tree.bind("<Motion>", self._hover, add="+")
        self.tree.bind("<Leave>", lambda e: setattr(self, "_tip_cell", None), add="+")
        if columns:
            self.set_columns(columns, widths)

    def _hover(self, event):
        row, column = self.tree.identify_row(event.y), self.tree.identify_column(event.x)
        if (row, column) == self._tip_cell:
            return
        self._tip_cell = (row, column)
        self._tip.hide()
        self._tip.text = ""
        if not row or not column.startswith("#"):
            return
        try:
            if column == "#0":  # the column of headings in a grouped table
                text, width = str(self.tree.item(row, "text")), self.tree.column("#0", "width")
            else:
                shown = self.tree["displaycolumns"][int(column[1:]) - 1]
                text = str(self.tree.item(row, "values")[int(shown[1:])])
                width = self.tree.column(shown, "width")
        except (ValueError, IndexError, tk.TclError):
            return
        if tkfont.nametofont("TkDefaultFont").measure(text) + px(self, 12) > width:
            self._tip.text = text
            self._tip._enter()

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
        return int(selection[0]) if selection and selection[0].isdigit() else None

    def select(self, index):
        if self.tree.exists(str(index)):
            self.tree.selection_set(str(index))
            self.tree.see(str(index))


class GroupedTable(Table):
    """A Table whose rows are gathered under a heading for each value of one column, such as the
    motors under the mount that holds them.  A heading opens to show its rows, and says what they
    share.  .rows keeps every row, as in Table."""

    def __init__(self, master, columns, widths, group, describe=None, height=6, horizontal=False,
                 open_up_to=8):
        self.group, self.describe, self.open_up_to = group, describe, open_up_to
        super().__init__(master, columns, widths, height=height, horizontal=horizontal)
        self.tree.configure(show="tree headings")

    def set_columns(self, columns, widths=None):
        super().set_columns(columns, widths)
        ids = [f"c{i}" for i in range(len(columns))]
        self.tree.configure(displaycolumns=[c for i, c in enumerate(ids) if i != self.group])
        self.tree.heading("#0", text=columns[self.group], anchor="w")
        self.tree.column("#0", width=px(self, widths[self.group] if widths else 160),
                         minwidth=px(self, 60), stretch=False)

    def _draw(self, order):
        self.tree.delete(*self.tree.get_children())
        groups = {}
        for i in order:
            groups.setdefault(self.rows[i][self.group], []).append(i)
        opened = len(self.rows) <= self.open_up_to
        for number, (name, members) in enumerate(groups.items()):
            values = self.describe([self.rows[i] for i in members]) if self.describe else ()
            parent = self.tree.insert("", "end", iid=f"g{number}", text=name, values=values,
                                      open=opened)
            for i in members:
                self.tree.insert(parent, "end", iid=str(i), values=self.rows[i])

    def fit(self, limit=460):
        """Widen each column to its longest entry, heading rows included."""
        body = tkfont.nametofont("TkDefaultFont")
        shown = [self.tree.item(i, "values") for i in self.tree.get_children()]
        for i, column in enumerate(self.tree["columns"]):
            texts = ([self.tree.heading(column, "text")]
                     + [r[i] for r in self.rows[:300] + shown if i < len(r)])
            width = max(body.measure(str(t)) for t in texts) + px(self, 20)
            self.tree.column(column, width=min(width, px(self, limit)))
        names = [self.tree.heading("#0", "text")] + [r[self.group] for r in self.rows[:300]]
        width = max(body.measure(str(t)) for t in names) + px(self, 40)  # and the opening arrow
        self.tree.column("#0", width=min(width, px(self, limit)))


class ResultList(ttk.Frame):
    """Rows of results whose last column wraps rather than being cut off, under a line of
    headings.  The text can be selected and copied.  .rows holds the rows shown."""

    def __init__(self, master, headings, height=6):
        super().__init__(master)
        self.headings, self.rows = tuple(headings), []
        self.text = tk.Text(self, wrap="word", relief="flat", borderwidth=0, highlightthickness=1,
                            padx=px(self, 6), pady=px(self, 4), height=height, cursor="arrow",
                            font="TkDefaultFont", spacing1=px(self, 3), spacing3=px(self, 3))
        theme.paint(self.text, background="surface", foreground="text",
                    highlightbackground="border", highlightcolor="border",
                    selectbackground="select", selectforeground="select_text")
        bar = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=bar.set, state="disabled")
        self.text.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        root = self.winfo_toplevel()
        self.text.tag_configure("head", font=getattr(root, "heading_font", "TkDefaultFont"))

    def fill(self, rows):
        self.rows = [tuple(str(cell) for cell in row) for row in rows]
        body = tkfont.nametofont("TkDefaultFont")
        every = [self.headings] + self.rows
        stops, edge = [], 0
        for i in range(len(self.headings) - 1):  # the last column starts where the others end
            widest = max(body.measure(row[i]) for row in every if i < len(row))
            edge += min(widest, px(self, 420)) + px(self, 18)
            stops.append(edge)
        self.text.configure(tabs=stops or ())
        self.text.tag_configure("row", lmargin2=stops[-1] if stops else 0)
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("end", "\t".join(self.headings) + "\n", ("head", "row"))
        for row in self.rows:
            self.text.insert("end", "\t".join(row) + "\n", ("row",))
        self.text.configure(state="disabled")

    def get(self):
        return self.text.get("1.0", "end-1c")


class Checks(ttk.Frame):
    """Things to check, folded to one line that opens to show them all.  With nothing to check
    it is a quiet line of its own."""

    def __init__(self, master, lines=4):
        super().__init__(master)
        self.lines, self.opened, self.warning = lines, False, False
        self.columnconfigure(0, weight=1)
        self.head = ttk.Label(self, cursor="hand2")
        self.head.grid(row=0, column=0, sticky="ew")
        self.head.bind("<Button-1>", lambda e: self.set_open(not self.opened))
        self.note = Note(self, height=1, warning=True, auto_bar=True)
        self.text = self.note.text
        self._heading = ""
        self.show("", "")

    def show(self, heading, text, warning=False, opened=False):
        """heading is the folded line; text what opens under it (nothing to open if empty)."""
        self._heading, self.warning = heading, warning
        self.note.warn(warning)
        self.note.set(text)
        self.note.text.configure(height=min(text.count("\n") + 1, self.lines))
        self.set_open(opened and bool(text))

    def set_open(self, opened):
        self.opened = opened and bool(self.note.get())
        if self.opened:
            self.note.grid(row=1, column=0, sticky="ew")
        else:
            self.note.grid_remove()
        arrow = "" if not self.note.get() else "▾  " if self.opened else "▸  "
        self.head.configure(text=f"{arrow}{self._heading}",
                            style="Warning.TLabel" if self.warning else "Muted.TLabel",
                            cursor="hand2" if self.note.get() else "")

    def get(self):
        return f"{self._heading}\n{self.note.get()}".strip()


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

    def __init__(self, master, mode="width", scrollbars=True, follow_theme=False, title=None):
        super().__init__(master)
        self.mode = mode
        self.title = title  # given: the picture can be opened full screen under this name
        self.follow_theme = follow_theme  # a light drawing is redrawn dark in dark mode
        self.original = self._photo = self._pending = self._dark = None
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
        if title:
            from .fullscreen import expand_button

            expand_button(self.canvas, self.expand)
            self.canvas.bind("<Double-Button-1>", lambda e: self.expand())

    def expand(self):
        from .fullscreen import open_image

        open_image(self.winfo_toplevel(), self.title, self)

    def show_picture(self, picture):
        """Show a picture already open (a PIL image)."""
        self.original, self._dark = picture, None
        self._render()

    def show(self, data, keep_position=False):
        """Show a picture from its top, or stay scrolled where the last one was."""
        top = self.canvas.canvasy(0) if keep_position and self.original is not None else 0
        picture = Image.open(io.BytesIO(data))
        self.original = picture.convert("RGB")
        self._dark = None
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
        picture = self.original
        if self.follow_theme and theme.is_dark(self):
            if self._dark is None:
                self._dark = theme.darken(self.original)
            picture = self._dark
        image_width, image_height = picture.size
        largest = self.winfo_fpixels("1i") / 96
        if self.mode == "full":
            factor = 1.0
        elif self.mode == "fit":
            factor = min(width / image_width, height / image_height, largest)
        else:
            factor = min(width / image_width, largest)
        size = (max(1, int(image_width * factor)), max(1, int(image_height * factor)))
        self._photo = ImageTk.PhotoImage(picture.resize(size, Image.LANCZOS), master=self.canvas)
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
        extra = f"   \u25cf {self.badge}" if self.badge else ""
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
