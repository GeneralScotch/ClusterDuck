"""A date box that drops down a month calendar, the way a list box drops down its list.

The box shows the day held in a variable as 'YYYY-MM-DD' (or nothing). Clicking it, or pressing
Down, Space or Return on it, opens the calendar. Days the weather source has nothing for are
struck through, and the foot of the calendar warns when the month shown is out of reach.
"""

from __future__ import annotations

import calendar
import datetime as dt
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from . import theme
from .theme import px
from .tooltip import attach

WEEKDAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
MOVES = (("«", -12, "Back a year (Shift+Page Up)"), ("‹", -1, "Back a month (Page Up)"),
         ("›", 1, "On a month (Page Down)"), ("»", 12, "On a year (Shift+Page Down)"))


def parse_day(text):
    """The date in 'YYYY-MM-DD' text, or None."""
    try:
        return dt.datetime.strptime(text.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def day_words(day):
    return f"{day.day} {day:%b %Y}"


def shown_text(text):
    """What the box shows for the variable's text: the day in words, or the text itself."""
    day = parse_day(text)
    return f"{day:%a} {day_words(day)}" if day else text.strip()


def add_months(day, months):
    """The same day `months` later (or earlier), kept within the month it lands in."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return dt.date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def month_note(limits, month, today):
    """(text, warning) for the foot of the calendar showing the month that `month` is in.
    limits is (first, last, what): the days there is weather for, either None where open."""
    first, last, what = limits
    if not what:
        return "", False
    start = month.replace(day=1)
    end = month.replace(day=calendar.monthrange(month.year, month.month)[1])
    if first and end < first:
        return f"Too far back: {what} start on {day_words(first)}.", True
    if last and start > last:
        ending = "today" if last == today else f"on {day_words(last)}"
        return f"Too far ahead: {what} end {ending}.", True
    to = "today" if last == today else day_words(last) if last else ""
    span = (f"{day_words(first)} to {to}" if first and last else
            f"from {day_words(first)}" if first else f"up to {to}" if last else "")
    return (f"{what[0].upper()}{what[1:]}: {span}." if span else ""), False


class DateBox(ttk.Combobox):
    """A read-only box for a day, with a calendar to pick it from.

    variable holds 'YYYY-MM-DD' or ''. limits() gives (first, last, what) as month_note takes
    it; days outside first to last can still be picked, but are struck through.
    """

    def __init__(self, parent, variable, limits=None, width=15, today=None):
        self.shown = tk.StringVar(master=parent)
        super().__init__(parent, textvariable=self.shown, state="readonly", width=width,
                         values=())
        self.variable = variable
        self.limits = limits or (lambda: (None, None, ""))
        self.today = today or (lambda: dt.datetime.now(dt.timezone.utc).date())
        self.popup = None
        for sequence in ("<Button-1>", "<Down>", "<Alt-Down>", "<space>", "<Return>",
                         "<KP_Enter>"):
            self.bind(sequence, self.open)
        self.bind("<MouseWheel>", lambda e: "break")  # a list box would step through its list
        window = self.winfo_toplevel()
        for sequence in ("<Configure>", "<Unmap>"):  # the calendar does not follow its window
            window.bind(sequence, self._window_moved, add="+")
        variable.trace_add("write", lambda *a: self._show())
        self._show()

    def _show(self):
        self.shown.set(shown_text(self.variable.get()))

    def _window_moved(self, event):
        if self.popup is not None and str(event.widget) == str(self.winfo_toplevel()):
            self.popup.close()

    def open(self, event=None):
        if self.instate(["disabled"]):
            return "break"
        if self.popup is not None:
            self.popup.close()
        else:
            self.event_generate("<Leave>")  # puts away a tooltip
            self.popup = Calendar(self)
        return "break"

    def pick(self, day):
        self.variable.set(f"{day:%Y-%m-%d}")
        self.event_generate("<<DatePicked>>")


class Calendar(tk.Toplevel):
    """The month calendar under a DateBox."""

    def __init__(self, box):
        super().__init__(box)
        self.box = box
        self.withdraw()
        self.overrideredirect(True)
        self.today = box.today()
        self.limits = box.limits()
        self.chosen = parse_day(box.variable.get())
        self.cursor = self.chosen or self.today
        self.previous_grab = box.grab_current()

        theme.paint(self, background="border")
        inner = tk.Frame(self, borderwidth=0, padx=px(self, 6), pady=px(self, 6))
        theme.paint(inner, background="surface")
        inner.pack(padx=1, pady=1)
        plain = tkfont.nametofont("TkDefaultFont", root=self)
        self.fonts = {"plain": plain,
                      "struck": tkfont.Font(root=self, **dict(plain.actual(), overstrike=1)),
                      "heading": getattr(self._root(), "heading_font", plain)}

        top = tk.Frame(inner, borderwidth=0)
        theme.paint(top, background="surface")
        top.grid(row=0, column=0, columnspan=7, sticky="we", pady=(0, px(self, 4)))
        self.title_label = self._label(top, "", font=self.fonts["heading"], width=15)
        for column, (text, months, tip) in enumerate(MOVES):
            arrow = self._label(top, text, width=2, cursor="hand2", font=self.fonts["heading"])
            arrow.grid(row=0, column=column + (column > 1), padx=1)
            arrow.bind("<Button-1>", lambda e, m=months: self.move_months(m))
            self._hover(arrow)
            attach(tip, arrow)
        self.title_label.grid(row=0, column=2, sticky="we")
        top.columnconfigure(2, weight=1)

        for column, name in enumerate(WEEKDAYS):
            label = self._label(inner, name, width=3)
            theme.paint(label, foreground="muted")
            label.grid(row=1, column=column)
        self.cells = []
        for number in range(42):
            cell = self._label(inner, "", width=3, highlightthickness=1, cursor="hand2",
                               pady=px(self, 2))
            cell.grid(row=2 + number // 7, column=number % 7, padx=1, pady=1)
            cell.day = None
            cell.bind("<Enter>", lambda e, c=cell: self.point(c.day))
            cell.bind("<Button-1>", lambda e, c=cell: c.day and self.choose(c.day))
            self.cells.append(cell)

        self.note = tk.Label(inner, justify="left", anchor="w", wraplength=px(self, 230),
                             borderwidth=0, padx=px(self, 4), pady=px(self, 2))
        self.note.grid(row=8, column=0, columnspan=7, sticky="we", pady=(px(self, 4), 0))
        today = self._label(inner, "Today", cursor="hand2")
        theme.paint(today, foreground="link")
        today.grid(row=9, column=0, columnspan=7, sticky="w", pady=(px(self, 2), 0))
        today.bind("<Button-1>", lambda e: self.choose(self.today))

        for sequence, action in (("<Left>", lambda: self.step(-1)), ("<Right>", lambda: self.step(1)),
                                 ("<Up>", lambda: self.step(-7)), ("<Down>", lambda: self.step(7)),
                                 ("<Prior>", lambda: self.move_months(-1)),
                                 ("<Next>", lambda: self.move_months(1)),
                                 ("<Shift-Prior>", lambda: self.move_months(-12)),
                                 ("<Shift-Next>", lambda: self.move_months(12)),
                                 ("<Home>", lambda: self.point(self.today)),
                                 ("<Return>", lambda: self.choose(self.cursor)),
                                 ("<KP_Enter>", lambda: self.choose(self.cursor)),
                                 ("<space>", lambda: self.choose(self.cursor)),
                                 ("<Escape>", self.close)):
            self.bind(sequence, self._key(action))
        self.bind("<ButtonPress>", self._click_away, add="+")
        self.bind("<MouseWheel>", lambda e: self.move_months(-1 if e.delta > 0 else 1))

        self.draw()
        self._place()
        self.deiconify()
        self.lift()
        try:
            self.grab_set()
        except tk.TclError:
            pass  # another application holds the pointer: the calendar still works
        self.focus_force()

    # --- building blocks ---------------------------------------------------

    @staticmethod
    def _key(action):
        def run(event):
            action()
            return "break"
        return run

    def _label(self, parent, text, **options):
        label = tk.Label(parent, text=text, borderwidth=0, **options)
        theme.paint(label, background="surface", foreground="text")
        return label

    def _hover(self, label):
        label.bind("<Enter>", lambda e: label.configure(background=theme.color(self, "select")))
        label.bind("<Leave>", lambda e: label.configure(background=theme.color(self, "surface")))

    def _place(self):
        self.update_idletasks()
        width, height = self.winfo_reqwidth(), self.winfo_reqheight()
        x, y = self.box.winfo_rootx(), self.box.winfo_rooty() + self.box.winfo_height()
        if y + height > self.winfo_vrootheight() + self.winfo_vrooty():
            y = self.box.winfo_rooty() - height  # no room below: open upwards
        x = max(min(x, self.winfo_vrootwidth() + self.winfo_vrootx() - width), self.winfo_vrootx())
        self.geometry(f"+{x}+{y}")

    # --- what is shown -----------------------------------------------------

    def out_of_reach(self, day):
        first, last, _ = self.limits
        return bool(first and day < first or last and day > last)

    def draw(self):
        year, month = self.cursor.year, self.cursor.month
        self.title_label.configure(text=f"{calendar.month_name[month]} {year}")
        days = list(calendar.Calendar(firstweekday=0).itermonthdates(year, month))
        days += [None] * (42 - len(days))
        color = lambda role: theme.color(self, role)  # noqa: E731
        for cell, day in zip(self.cells, days):
            if day is None or day.month != month:
                cell.day = None
                cell.configure(text="", background=color("surface"),
                               highlightbackground=color("surface"), cursor="")
                continue
            cell.day = day
            back, fore = color("surface"), color("text")
            if self.out_of_reach(day):
                fore = color("muted")
            if day == self.cursor:
                back, fore = color("select"), color("select_text")
            if day == self.chosen:
                back = color("accent_active" if day == self.cursor else "accent")
                fore = color("accent_text")
            cell.configure(text=str(day.day), background=back, foreground=fore, cursor="hand2",
                           font=self.fonts["struck" if self.out_of_reach(day) else "plain"],
                           highlightbackground=color("accent" if day == self.today else "surface"))
        text, warning = month_note(self.limits, self.cursor, self.today)
        self.note.configure(text=text, background=color("warning_bg" if warning else "surface"),
                            foreground=color("warning" if warning else "muted"))
        if text:
            self.note.grid()
        else:
            self.note.grid_remove()

    # --- moving and choosing -----------------------------------------------

    def point(self, day):
        if day is not None and day != self.cursor:
            self.cursor = day
            self.draw()

    def step(self, days):
        self.point(self.cursor + dt.timedelta(days=days))

    def move_months(self, months):
        self.point(add_months(self.cursor, months))

    def choose(self, day):
        self.close()
        self.box.pick(day)

    def close(self):
        if not self.winfo_exists():
            return
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.box.popup = None
        self.destroy()
        previous = self.previous_grab
        try:
            if previous is not None and previous.winfo_exists():
                previous.grab_set()  # the window under the calendar is modal again
            self.box.focus_set()
        except tk.TclError:
            pass

    def _click_away(self, event):
        inside = (self.winfo_rootx() <= event.x_root < self.winfo_rootx() + self.winfo_width()
                  and self.winfo_rooty() <= event.y_root < self.winfo_rooty() + self.winfo_height())
        if not inside:
            self.close()
            return "break"
