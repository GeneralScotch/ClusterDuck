"""Small reusable pieces of the window: a table, a picture viewer and a text box."""

from __future__ import annotations

import io
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from PIL import Image, ImageTk

MUTED = "#6b6b6b"
WARNING_BACKGROUND = "#fff6e0"


def px(widget, value):
    """Scale a size in 96 dpi pixels to the screen's resolution."""
    return int(round(value * widget.winfo_fpixels("1i") / 96))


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

    def __init__(self, master, height=3, background="white", monospace=False):
        super().__init__(master)
        self.text = tk.Text(self, height=height, wrap="word", relief="solid", borderwidth=1,
                            background=background, padx=6, pady=4,
                            font="TkFixedFont" if monospace else "TkDefaultFont")
        bar = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=bar.set, state="disabled")
        self.text.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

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
        self.canvas = tk.Canvas(self, background="white", highlightthickness=0, height=px(self, 120),
                                width=px(self, 200))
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
                                    fill=MUTED, font="TkDefaultFont", width=max(width - 40, 160))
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
