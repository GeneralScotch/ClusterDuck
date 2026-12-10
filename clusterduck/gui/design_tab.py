"""The design part of the Set up space: import an OpenRocket design and check what was
read from it."""

from __future__ import annotations

import io
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .. import cli
from ..montecarlo import nominal_ignition
from ..motordb import import_database, openrocket_database
from ..ork import OrkError
from ..report import figure_layout, plt, recovery_rows, rocket_rows
from . import jobs, recent, theme
from .dropfiles import accept_drops, sort_dropped
from .finder import FinderDialog
from .header import LOW_MARGIN
from .widgets import CardRow, Checks, GroupedTable, ImageView, Table

FILE_DEFAULT = "File default"


def shown_name(path):
    """A design as the file box shows it: its name first, then the folder it is in."""
    return f"{os.path.basename(path)}   \u2014   {os.path.dirname(path)}"


CARDS = ("Mass at liftoff", "CG at liftoff", "CP", "Margin at liftoff", "Margin at burnout",
         "Motors")


class CurvesPage(ttk.Frame):
    """The page of thrust curve files beside the settings: most designs never need it."""

    def __init__(self, book):
        super().__init__(book, padding=8)
        self.book = book
        self.body = self

    def show(self, paths):
        """paths: the files and folders searched before OpenRocket's database, ClusterDuck's
        own motors folder first; only those the user added count on the page's tab."""
        added = len([p for p in paths if os.path.normcase(p) != os.path.normcase(jobs.MOTORS)])
        self.book.tab(self, text=f"Thrust curves ({added} added)" if added else "Thrust curves")
        count = len(paths)
        self.badge.configure(text=(f"Searched first: {count} of your own, then OpenRocket's "
                                   "database" if count else "OpenRocket's database"))

    def set_open(self, opened):
        if opened:
            self.book.select(self)


def describe_mount(rows):
    """What the motors of one mount share, for its heading row in the motors table."""
    def same(index):
        values = {row[index] for row in rows}
        return values.pop() if len(values) == 1 else ""

    numbers = f"{rows[0][0]}" if len(rows) == 1 else f"{rows[0][0]}\u2013{rows[-1][0]}"
    kinds = {row[1] for row in rows}
    motor = f"{len(rows)} \u00d7 {rows[0][1]}" if len(kinds) == 1 else f"{len(rows)} motors"
    return (numbers, motor, "", "", same(4), same(5), same(6), same(7))


class DesignTab(ttk.Frame):
    """The top of the Set up space: the design file, the rocket as read, its key numbers and the
    things to check.  The motors, the rocket's data and the thrust curve files are pages of the
    notebook beside the settings (book)."""

    def __init__(self, master, app, book):
        super().__init__(master, padding=(10, 10, 10, 4))
        self.app = app
        self.path = None
        self.vehicle = None
        self.motor_paths = [jobs.MOTORS] if os.path.isdir(jobs.MOTORS) else []
        self.configurations = []
        self._loaded_with = None
        self._recent = []
        self.columnconfigure(1, weight=1)
        self.rowconfigure(2, weight=1)  # the drawing takes whatever height is spare

        # the design file, with the ones opened lately to pick from
        ttk.Label(self, text="OpenRocket design").grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.file_box = ttk.Combobox(self, state="readonly", postcommand=self._fill_recent)
        self.file_box.grid(row=0, column=1, sticky="ew")
        self.file_box.set("Browse, Find on this computer or Open example, or pick a recent design")
        self.file_box.bind("<<ComboboxSelected>>", self._recent_picked)
        buttons = ttk.Frame(self)
        buttons.grid(row=0, column=2, sticky="w", padx=(8, 0))
        ttk.Button(buttons, text="Browse…", command=self.browse).pack(side="left")
        ttk.Button(buttons, text="Find on this computer…", command=self.find).pack(side="left",
                                                                                  padx=6)
        ttk.Button(buttons, text="Open example…", command=self.open_example).pack(side="left")

        # motor choice
        ttk.Label(self, text="Motor configuration").grid(row=1, column=0, sticky="w", pady=(6, 0),
                                                         padx=(0, 10))
        choice = ttk.Frame(self)
        choice.grid(row=1, column=1, columnspan=2, sticky="ew", pady=(6, 0))
        self.configuration = tk.StringVar(value=FILE_DEFAULT)
        self.configuration_box = ttk.Combobox(choice, textvariable=self.configuration, width=34,
                                              values=[FILE_DEFAULT], state="readonly")
        self.configuration_box.pack(side="left")
        self.configuration_box.bind("<<ComboboxSelected>>", lambda e: self.load())
        ttk.Label(choice, text="or one motor in every mount").pack(side="left", padx=(14, 6))
        self.fill_motor = tk.StringVar()
        entry = ttk.Entry(choice, textvariable=self.fill_motor, width=10)
        entry.pack(side="left")
        entry.bind("<Return>", lambda e: self.load())
        ttk.Button(choice, text="Reload", command=self.load).pack(side="left", padx=(8, 0))

        # what was read: the drawing, the key numbers and the things to check
        self.drawing = ImageView(self, mode="fit", scrollbars=False, follow_theme=True,
                                 title="Rocket drawing")
        self.drawing.canvas.configure(height=theme.px(self, 90))
        self.drawing.grid(row=2, column=0, columnspan=3, sticky="nsew", pady=(8, 0))
        self.cards = CardRow(self)
        self.cards.set_titles(CARDS)
        self.cards.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        self.notes = Checks(self)
        self.notes.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(6, 0))

        # the details, as pages beside the settings
        self.motors = GroupedTable(book, ("#", "Motor", "Mount", "y, z (mm)", "Impulse", "Burn",
                                          "Ignition", "Thrust data"),
                                   (50, 100, 230, 110, 90, 70, 75, 260), group=2,
                                   describe=describe_mount, height=6, horizontal=True)
        self.info = Table(book, ("Item", "Value"), (180, 700), height=6)
        book.add(self.motors, text="Motors")
        book.add(self.info, text="Rocket data")

        # thrust curves: most designs never need them
        self.curves = CurvesPage(book)
        book.add(self.curves, text="Thrust curves")
        box = self.curves.body
        box.columnconfigure(0, weight=1)
        box.rowconfigure(1, weight=1)
        self.curves.badge = ttk.Label(box, style="Muted.TLabel")
        self.curves.badge.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))
        self.motor_list = tk.Listbox(box, height=2, activestyle="none", relief="flat",
                                     borderwidth=0, highlightthickness=1, font="TkDefaultFont")
        theme.paint(self.motor_list, background="surface", foreground="text",
                    highlightbackground="border", selectbackground="select",
                    selectforeground="select_text")
        self.motor_list.grid(row=1, column=0, sticky="nsew")
        bar = ttk.Scrollbar(box, orient="vertical", command=self.motor_list.yview)
        bar.grid(row=1, column=1, sticky="ns")
        self.motor_list.configure(yscrollcommand=bar.set)
        self.motor_note = ttk.Label(box, style="Muted.TLabel", text=jobs.motor_note())
        self.motor_note.grid(row=2, column=0, columnspan=3, sticky="w")
        side = ttk.Frame(box)
        side.grid(row=1, column=2, sticky="nw", padx=(8, 0))
        ttk.Button(side, text="Add folder…", command=self.add_motor_folder).grid(row=0, column=0,
                                                                                sticky="ew")
        ttk.Button(side, text="Add files…", command=self.add_motor_files).grid(row=1, column=0,
                                                                              sticky="ew", pady=4)
        ttk.Button(side, text="Remove", command=self.remove_motor_path).grid(row=2, column=0,
                                                                            sticky="ew")
        ttk.Button(side, text="Update motors from OpenRocket", command=self.update_motors).grid(
            row=3, column=0, sticky="ew", pady=(4, 0))

        self._show_motor_paths()
        if accept_drops(self.drawing.canvas, self.drop):
            self.drawing.clear("Import a design with Browse, Find on this computer or Open example,"
                               " or drag an .ork file here.\n\nThrust curve files (.eng, .rse) and"
                               " folders of them can be dropped here too.")
        else:
            self.drawing.clear("Import a design with Browse, Find on this computer or Open example.")

    def _fill_recent(self):
        self._recent = recent.designs()
        self.file_box.configure(values=[shown_name(path) for path in self._recent]
                                or ["(no designs opened yet)"])

    def _recent_picked(self, event=None):
        index = self.file_box.current()
        if 0 <= index < len(self._recent) and self._recent[index] != self.path:
            self.import_design(self._recent[index])
        elif self.path:
            self.file_box.set(shown_name(self.path))
        else:
            self.file_box.set("")

    # --- choosing files ----------------------------------------------------

    def browse(self):
        start = os.path.dirname(self.path) if self.path else jobs.ROOT
        path = filedialog.askopenfilename(
            parent=self, title="Import an OpenRocket design", initialdir=start,
            filetypes=[("OpenRocket design", "*.ork"), ("All files", "*.*")])
        if path:
            self.import_design(path)

    def find(self):
        FinderDialog(self, self.import_design)

    def open_example(self):
        """Let the user pick one of the bundled designs rather than loading one for them."""
        path = filedialog.askopenfilename(
            parent=self, title="Open an example design", initialdir=jobs.EXAMPLES,
            filetypes=[("OpenRocket design", "*.ork"), ("All files", "*.*")])
        if path:
            self.import_design(path)

    def import_design(self, path):
        self.path = os.path.abspath(path)
        self.file_box.set(shown_name(self.path))
        self.configurations = jobs.list_configurations(self.path)
        self.configuration_box.configure(
            values=[FILE_DEFAULT] + [f"{number}: {name}" for number, name in self.configurations])
        self.configuration.set(FILE_DEFAULT)
        self.fill_motor.set("")
        self.app.show_design()
        self.load()

    def drop(self, paths):
        """Files dragged onto the drawing: a design is imported, thrust curves are added."""
        designs, motors, other = sort_dropped(paths, os.path.isdir)
        problems = []
        if other:
            problems.append("Not used (only .ork designs, .eng / .rse / .db thrust curves and "
                            "folders can be dropped):\n" + "\n".join(
                                f"•  {os.path.basename(p) or p}" for p in other))
        if len(designs) > 1:
            problems.append(f"Several designs were dropped; imported "
                            f"{os.path.basename(designs[0])} only.")
        if motors:
            self._add_motor_paths(motors, load=not designs)
        if designs:
            self.import_design(designs[0])
        if problems:
            messagebox.showwarning("Dropped files", "\n\n".join(problems), parent=self)

    def add_motor_folder(self):
        chosen = filedialog.askdirectory(parent=self, title="Folder with .eng / .rse files",
                                         initialdir=jobs.ROOT)
        if chosen:
            self._add_motor_paths([chosen])

    def add_motor_files(self):
        chosen = filedialog.askopenfilenames(
            parent=self, title="Thrust curve files", initialdir=jobs.ROOT,
            filetypes=[("Thrust curves", "*.eng *.rse *.db"), ("All files", "*.*")])
        if chosen:
            self._add_motor_paths(chosen)

    def update_motors(self):
        """Take a fresh copy of OpenRocket's motor database."""
        source = openrocket_database()
        if not os.path.isfile(source):
            source = filedialog.askopenfilename(
                parent=self, title="Where is OpenRocket's motors.db?",
                filetypes=[("Motor database", "*.db"), ("All files", "*.*")])
            if not source:
                return
        self.winfo_toplevel().configure(cursor="watch")
        self.update_idletasks()
        try:
            motors, curves = import_database(source)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Motors not updated", str(exc), parent=self)
            return
        finally:
            self.winfo_toplevel().configure(cursor="")
        self.motor_note.configure(text=jobs.motor_note())
        self.load()
        messagebox.showinfo("Motors updated",
                            f"Copied {motors} motors with {curves} thrust curves from OpenRocket.",
                            parent=self)

    def _add_motor_paths(self, paths, load=True):
        for path in paths:
            path = os.path.abspath(path)
            if path not in self.motor_paths:
                self.motor_paths.append(path)
        self._show_motor_paths()
        self.curves.set_open(True)  # show what was just added
        if load:
            self.load()

    def remove_motor_path(self):
        selection = self.motor_list.curselection()
        if selection:
            del self.motor_paths[selection[0]]
            self._show_motor_paths()
            self.load()

    def _show_motor_paths(self):
        self.motor_list.delete(0, "end")
        for path in self.motor_paths:
            self.motor_list.insert("end", path)
        self.curves.show(self.motor_paths)

    # --- reading the design ------------------------------------------------

    def choices(self):
        """The form entries owned by this tab."""
        picked = self.configuration.get()
        return {"config": "" if picked == FILE_DEFAULT else picked.split(":", 1)[0],
                "motor": self.fill_motor.get().strip()}

    def set_choices(self, choices):
        """Pick a saved motor configuration and fill motor. Returns a note if one is gone."""
        number = choices.get("config", "")
        picked = [f"{n}: {name}" for n, name in self.configurations if str(n) == number]
        self.configuration.set(picked[0] if picked else FILE_DEFAULT)
        self.fill_motor.set(choices.get("motor", ""))
        if number and not picked:
            return f"Motor configuration {number} is not in the design; used the file's default."
        return None

    def signature(self):
        """Everything that changes how the rocket is read."""
        form = self.app.form()
        keys = ("config", "motor", "no_saved_calibration", *jobs.OVERRIDES)
        return (self.path, tuple(self.motor_paths), *(form.get(k) for k in keys))

    def out_of_date(self):
        """Whether a setting changed since the design was read."""
        return bool(self.path) and self.signature() != self._loaded_with

    def reload_if_changed(self):
        if self.out_of_date():
            self.load()

    def load(self):
        if not self.path:
            return
        self._loaded_with = self.signature()
        self.winfo_toplevel().configure(cursor="watch")
        self.update_idletasks()
        try:
            args = jobs.parse_options(
                jobs.design_arguments(self.path, self.motor_paths, self.app.form()))
            _, vehicle = cli.load_vehicle(args)
            self._show(vehicle)
        except (OrkError, ValueError, OSError) as exc:
            self._failed(jobs.friendly(str(exc)))
        except Exception as exc:  # an unusual file must not leave a half-filled window
            self._failed(f"Unexpected problem reading the design ({type(exc).__name__}: {exc})")
        finally:
            self.winfo_toplevel().configure(cursor="")
        self.app.design_changed()

    def _show(self, vehicle):
        info, motors = rocket_rows(vehicle)
        for name, kind, area, cd, when in recovery_rows(vehicle):
            info.append((f"Recovery: {name}", f"{kind}, {area}, Cd {cd}, deploys {when}"))
        if vehicle.rocket.recovery:
            delays = ["plugged" if slot.ejection_delay is None else f"{slot.ejection_delay:g} s"
                      for slot in vehicle.rocket.slots]
            info.append(("Ejection delays", ", ".join(f"motor {i + 1}: {d}"
                                                      for i, d in enumerate(delays))))
        warnings = list(vehicle.warnings)
        margin = vehicle.static_summary()["liftoff"]["margin"]
        if margin < 1:
            warnings.append(f"static margin at liftoff is only {margin:.2f} calibres")
        if not nominal_ignition(vehicle)[1].any():
            raise ValueError("every motor in this configuration is set to never ignite")
        figure = figure_layout(vehicle)
        buffer = io.BytesIO()
        figure.savefig(buffer, format="png", dpi=125, bbox_inches="tight")
        plt.close(figure)

        self.vehicle = vehicle
        # mass, CG and CP first, so they stay in view when the window is short
        info.sort(key=lambda row: 0 if row[0] == "Design" else 1 if row[0].startswith("At ") else 2)
        self.info.fill(info)
        self.motors.fill(motors)
        self.motors.fit()
        self._show_cards(vehicle)
        if warnings:
            count = len(warnings)
            self.notes.show(f"{count} thing{'' if count == 1 else 's'} to check before trusting "
                            "the numbers",
                            "\n".join(f"•  {jobs.friendly(w)}" for w in warnings), warning=True)
        else:
            self.notes.show("No warnings. Still compare mass, CG and CP with OpenRocket.", "")
        self.drawing.show(buffer.getvalue())
        recent.add(self.path)

    def _show_cards(self, vehicle):
        summary = vehicle.static_summary()
        start, end = summary["liftoff"], summary["burnout"]
        cards = self.cards.cards
        cards["Mass at liftoff"].show(f"{start['mass'] * 1000:.0f} g",
                                      f"{end['mass'] * 1000:.0f} g at burnout")
        cards["CG at liftoff"].show(f"{start['cg'] * 1000:.0f} mm",
                                    f"{end['cg'] * 1000:.0f} mm at burnout")
        cards["CP"].show(f"{start['cp'] * 1000:.0f} mm", "from the nose tip")
        for title, found in (("Margin at liftoff", start), ("Margin at burnout", end)):
            low = found["margin"] < LOW_MARGIN
            cards[title].show(f"{found['margin']:.2f} cal",
                              f"below {LOW_MARGIN:g} calibre" if low else "static, low angle",
                              warning=low)
        cards["Motors"].show(str(vehicle.n_motors),
                             vehicle.rocket.config_name or "Unnamed configuration")

    def _failed(self, message):
        self.vehicle = None
        self.info.fill([])
        self.motors.fill([])
        self.cards.set_titles(CARDS)
        self.notes.show("The design could not be loaded", message, warning=True, opened=True)
        if "Thrust curve files" in message:
            self.curves.set_open(True)
        self.drawing.clear("Nothing to draw")
