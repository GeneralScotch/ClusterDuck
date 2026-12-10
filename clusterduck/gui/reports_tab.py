"""Space 2, Results: browse finished reports and look at their results, charts, 3D view and
data."""

from __future__ import annotations

import os
import pathlib
import time
import tkinter as tk
import webbrowser
from dataclasses import replace
from tkinter import filedialog, messagebox, ttk

from .. import files, helptext
from ..chartdata import REGIMES, SUPERSONIC_MACH, TRANSONIC_MACH
from ..report import draw_time_chart, figure_landing_heatmap, figure_landing_map, png_bytes
from . import jobs
from .tooltip import attach
from .theme import S, XS
from .widgets import CardRow, Checks, ImageView, ResultList, Table, px

# (card title, how the headline row it shows begins)
HEADLINES = (("Apogee, median", "Apogee, median"),
             ("Angle of attack, p95", "Largest angle of attack in boost"),
             ("Lowest static margin, p5", "Lowest static margin"),
             ("Speed off the rail, p5", "Speed off the rail"),
             ("Failed flights", "Failed flights"))
# widgets that use the arrow keys themselves
ARROW_USERS = ("TEntry", "TCombobox", "TSpinbox", "TScale", "Treeview", "Text", "TNotebook")
# (row of the switches under the display menu, [(field of files.Layers, what its box says)])
SWITCHES = (("Band", (("band", "Band"), ("min_max", "Min to max"))),
            ("Lines", (("median", "Median"), ("nominal", "Nominal"), ("worst", "Worst run"))),
            ("Highlights", (("rail", "On the rail"), ("limits", "Limit lines"))),
            ("", (("transonic", f"Transonic (Mach {TRANSONIC_MACH:g} to {SUPERSONIC_MACH:g})"),
                  ("supersonic", f"Supersonic (over Mach {SUPERSONIC_MACH:g})"))),
            ("Landing", (("sigma", "1σ / 2σ areas"),)))



class ReportList(ttk.Frame):
    """The reports found, under the name of the design each is of, newest first."""

    def __init__(self, master):
        super().__init__(master)
        self.rows = []
        self.tree = ttk.Treeview(self, columns=("written",), show="tree headings",
                                 selectmode="browse", height=10)
        self.tree.heading("#0", text="Report", anchor="w")
        self.tree.heading("written", text="Written", anchor="w")
        self.tree.column("#0", width=px(self, 120), minwidth=px(self, 80), stretch=True)
        self.tree.column("written", width=px(self, 104), minwidth=px(self, 60), stretch=False)
        self.tree.tag_configure("design", font=getattr(self.winfo_toplevel(), "heading_font",
                                                       "TkDefaultFont"))
        bar = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

    def fill(self, rows):
        """rows: (design, report, written), newest first."""
        self.rows = [tuple(row) for row in rows]
        self.tree.delete(*self.tree.get_children())
        designs = {}
        for i, (design, name, written) in enumerate(self.rows):
            if design not in designs:
                designs[design] = self.tree.insert("", "end", iid=f"d{len(designs)}",
                                                   text=design or "(no name)", open=True,
                                                   tags=("design",))
            self.tree.insert(designs[design], "end", iid=str(i), text=name, values=(written,))

    def selected(self):
        selection = self.tree.selection()
        return int(selection[0]) if selection and selection[0].isdigit() else None

    def select(self, index):
        if self.tree.exists(str(index)):
            self.tree.selection_set(str(index))
            self.tree.see(str(index))


class ReportsTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=10)
        self.app = app
        self.extra = []      # folders and files added by the user
        self.entries = []
        self.report = None
        self.charts = []
        self._runs_for = None
        self.layers = files.Layers()  # what the charts over time show; kept from chart to chart
        self.view = "all"             # the last choice made in the display menu
        self._data = None             # the saved numbers of the report shown, once needed
        self._no_data = ""            # or why it has none
        self._pending = None          # a redraw waiting for the band slider to come to rest

        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True)

        # the list of reports, under their designs, with a box to find one
        left = ttk.Frame(panes, padding=(0, 0, 8, 0))
        find = ttk.Frame(left)
        find.pack(fill="x", pady=(0, px(self, XS)))
        ttk.Label(find, text="Find").pack(side="left", padx=(0, px(self, XS)))
        self.query = tk.StringVar()
        query_box = ttk.Entry(find, textvariable=self.query, width=8)
        query_box.pack(side="left", fill="x", expand=True)
        attach("Show only the reports whose name or design holds these letters.", query_box)
        self.query.trace_add("write", lambda *a: self.refresh(rescan=False))
        self.list = ReportList(left)
        self.list.pack(fill="both", expand=True)
        self.list.tree.bind("<<TreeviewSelect>>", self._picked)
        buttons = ttk.Frame(left)
        buttons.pack(fill="x", pady=(8, 0))
        for i, (text, command, tip) in enumerate((
                ("Open file…", self.open_file, "Open a report saved anywhere, by its file."),
                ("Add folder…", self.add_folder, "List the reports in another folder too."),
                ("Refresh", self.refresh, "Look for new reports again."))):
            button = ttk.Button(buttons, text=text, command=command, width=0)
            button.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 4, 0))
            attach(tip, button)
            buttons.columnconfigure(i, weight=1)

        # the chosen report
        right = ttk.Frame(panes, padding=(8, 0, 0, 0))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(2, weight=1)
        panes.add(left, weight=0)
        panes.add(right, weight=1)

        head = ttk.Frame(right)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        self.title = ttk.Label(head, text="No report selected", style="Title.TLabel")
        self.title.grid(row=0, column=0, sticky="w")
        self.actions = []
        for i, (text, command) in enumerate((("Open in browser", self.in_browser),
                                             ("Open folder", self.open_folder),
                                             ("Open runs.csv", self.open_csv)), start=1):
            button = ttk.Button(head, text=text, command=command, state="disabled")
            button.grid(row=0, column=i, padx=(6, 0))
            self.actions.append(button)
        self.subtitle = ttk.Label(right, style="Muted.TLabel", justify="left")
        self.subtitle.grid(row=1, column=0, sticky="ew", pady=(2, 6))
        self.subtitle.bind("<Configure>", self._wrap)

        self.pages = ttk.Notebook(right)
        self.pages.grid(row=2, column=0, sticky="nsew")
        self._build_summary()
        self._build_charts()
        self._build_rocket()
        self.worst = Table(self.pages, height=12, sortable=True, horizontal=True)
        self.runs = Table(self.pages, height=12, sortable=True, horizontal=True)
        self.settings = Table(self.pages, ("Setting", "Value"), (220, 320), height=12)
        for page, text in ((self.worst, "Worst runs"), (self.runs, "All runs"),
                           (self.settings, "Settings")):
            self.pages.add(page, text=text)
        self.pages.bind("<<NotebookTabChanged>>", lambda e: self._load_runs())
        self.refresh()

    def _build_summary(self):
        page = ttk.Frame(self.pages, padding=6)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)
        self.warnings = Checks(page, lines=6)
        self.warnings.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.warnings.grid_remove()
        self.cards = CardRow(page)
        self.cards.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        self.cards.grid_remove()
        self.headline = ResultList(page, ("Result", "Value", "Detail"))
        self.headline.grid(row=2, column=0, sticky="nsew")
        self.pages.add(page, text="Results")

    def _show_cards(self, rows):
        """The few results looked at first, large. Returns the rows they show, which the list
        below them leaves out."""
        found = [(title, row) for title, start in HEADLINES
                 for row in [next((r for r in rows if r[0].startswith(start)), None)] if row]
        self.cards.set_titles([title for title, _ in found])
        for title, row in found:
            self.cards.cards[title].show(row[1], row[2])
        if found:
            self.cards.grid()
        else:
            self.cards.grid_remove()
        return [row for _, row in found]

    def add_view(self, view):
        """The 3D view of a run of the report, as the page after the charts."""
        self.view_page = view
        self.pages.insert(2, view, text="3D view")
        self.pages.bind("<<NotebookTabChanged>>", lambda e: self._view_shown(), add="+")

    def _view_shown(self):
        """The report's page changed: the 3D view catches up when shown and stops when left."""
        if self.pages.select() == str(self.view_page):
            self.view_page.refresh()
        else:
            self.view_page.pause()

    def arrow(self, by, widget):
        """Left and right step through the charts, unless the widget in use wants the keys."""
        if self.pages.select() != str(self.charts_page):
            return
        if isinstance(widget, tk.Misc) and widget.winfo_class() in ARROW_USERS:
            return
        self.step_chart(by)

    def _build_charts(self):
        page = ttk.Frame(self.pages, padding=6)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(4, weight=1)
        bar = ttk.Frame(page)
        bar.grid(row=0, column=0, sticky="ew")
        ttk.Button(bar, text="‹", width=3, command=lambda: self.step_chart(-1)).pack(side="left")
        self.chart_name = tk.StringVar()
        self.chart_box = ttk.Combobox(bar, textvariable=self.chart_name, state="readonly", width=36)
        self.chart_box.pack(side="left", padx=4)
        self.chart_box.bind("<<ComboboxSelected>>",
                            lambda e: self.show_chart(self.chart_box.current()))
        ttk.Button(bar, text="›", width=3, command=lambda: self.step_chart(1)).pack(side="left")
        options = ttk.Frame(page)
        options.grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Label(options, text="Chart display").pack(side="left")
        self.view_box = ttk.Combobox(options, values=[said for _, said in files.VIEWS],
                                     state="disabled", width=32)
        self.view_box.current(0)
        self.view_box.pack(side="left", padx=(8, 0))
        self.view_box.bind("<<ComboboxSelected>>", self._picked_view)
        self.zoom = tk.StringVar(value="width")
        for text, mode in (("Actual size", "full"), ("Whole chart", "fit"), ("Fit width", "width")):
            ttk.Radiobutton(bar, text=text, value=mode, variable=self.zoom,
                            command=lambda: self.picture.set_mode(self.zoom.get())).pack(
                                side="right", padx=(8, 0))
        self._build_switches(page).grid(row=2, column=0, sticky="ew", pady=(6, 0))
        self.explanation = ttk.Label(page, justify="left", style="Muted.TLabel")
        self.explanation.grid(row=3, column=0, sticky="ew", pady=6)
        self.explanation.bind("<Configure>", self._wrap)
        self.picture = ImageView(page, mode="width", title="Chart")
        self.picture.grid(row=4, column=0, sticky="nsew")
        self.pages.add(page, text="Charts")
        self.charts_page = page
        self._set_switches(None, None)

    def _build_switches(self, page):
        """The band slider and the boxes for the parts of the charts over time."""
        frame = ttk.Frame(page)
        frame.columnconfigure(1, weight=1)
        self.switches = {}  # field of files.Layers -> (variable, box)
        for row, (title, boxes) in enumerate(SWITCHES):
            ttk.Label(frame, text=title).grid(row=row, column=0, sticky="w", padx=(0, 8))
            line = ttk.Frame(frame)
            line.grid(row=row, column=1, sticky="w", pady=1)
            if title == "Band":
                # stop n of 1..9 is the middle n * 10 % of the runs
                self.slider = ttk.Scale(line, from_=1, to=9, length=px(self, 170))
                self.slider.pack(side="left")
                self.band_text = ttk.Label(line, width=27)
                self.band_text.pack(side="left", padx=(8, 8))
                self.slider.set(9)
                self.slider.configure(command=self._slid)
            for key, said in boxes:
                variable = tk.BooleanVar(value=getattr(self.layers, key))
                box = ttk.Checkbutton(line, text=said, variable=variable,
                                      command=lambda key=key: self._switched(key))
                box.pack(side="left", padx=(0, 12))
                self.switches[key] = variable, box
                if key in helptext.SETTINGS:
                    attach(helptext.SETTINGS[key], box)
            if title == "":
                self.speed_note = ttk.Label(line, style="Muted.TLabel")  # after the last highlight
                self.speed_note.pack(side="left")
            elif title == "Landing":
                heat_label = ttk.Label(line, text="Heatmap stage")
                heat_label.pack(side="left")
                self.heatmap_box = ttk.Combobox(line, values=["Rocket"], state="disabled",
                                                width=24)
                self.heatmap_box.current(0)
                self.heatmap_box.pack(side="left", padx=(8, 0))
                self.heatmap_box.bind("<<ComboboxSelected>>", self._picked_heatmap)
                attach(helptext.SETTINGS["heatmap"], heat_label, self.heatmap_box)
        self.switch_note = ttk.Label(frame, style="Muted.TLabel", justify="left")
        self.switch_note.grid(row=len(SWITCHES), column=0, columnspan=2, sticky="ew")
        self.switch_note.bind("<Configure>", self._wrap)
        return frame

    def _build_rocket(self):
        page = ttk.Frame(self.pages, padding=6)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        self.rocket_info = Table(page, ("Item", "Value"), (160, 620), height=7)
        self.rocket_info.grid(row=0, column=0, sticky="ew")
        self.rocket_motors = Table(page, ("Motors",), height=5, horizontal=True)
        self.rocket_motors.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        self.pages.add(page, text="Rocket")

    def _wrap(self, event):
        event.widget.configure(wraplength=max(event.width - px(self, 8), 200))

    # --- the list ----------------------------------------------------------

    def refresh(self, rescan=True):
        """Look for reports again (or only filter those found, while the Find box is typed in)."""
        if rescan or not hasattr(self, "found"):
            self.found = files.find_reports([jobs.RESULTS, *self.extra])
        wanted = self.query.get().strip().lower()
        self.entries = [e for e in self.found
                        if not wanted or wanted in e.name.lower() or wanted in e.design.lower()]
        self.list.fill((e.design, e.name,
                        time.strftime("%Y-%m-%d %H:%M", time.localtime(e.modified)))
                       for e in self.entries)
        self._mark()

    def _index(self, path):
        wanted = os.path.normcase(os.path.abspath(path))
        for i, entry in enumerate(self.entries):
            if os.path.normcase(entry.path) == wanted:
                return i
        return None

    def _mark(self):
        index = self._index(self.report.path) if self.report else None
        if index is not None:
            self.list.select(index)

    def _picked(self, event):
        index = self.list.selected()
        if index is None:  # a design's heading: open its newest report
            chosen = self.list.tree.selection()
            reports = self.list.tree.get_children(chosen[0]) if chosen else ()
            if reports:
                self.list.tree.selection_set(reports[0])
            return
        path = self.entries[index].path
        if self.report is None or os.path.normcase(path) != os.path.normcase(self.report.path):
            self.open_report(path)

    def open_file(self):
        start = self.report.folder if self.report else jobs.RESULTS
        path = filedialog.askopenfilename(
            parent=self, title="Open a report",
            initialdir=start if os.path.isdir(start) else jobs.ROOT,
            filetypes=[("Report", "*.html"), ("All files", "*.*")])
        if path:
            self.open_report(path)

    def add_folder(self):
        chosen = filedialog.askdirectory(parent=self, title="Folder holding reports",
                                         initialdir=jobs.ROOT)
        if not chosen:
            return
        found = files.find_reports([chosen])
        if not found:
            messagebox.showinfo("No reports", f"No reports were found in\n{chosen}", parent=self)
            return
        self.extra.append(os.path.normpath(chosen))
        self.refresh()
        self.open_report(found[0].path)

    # --- one report --------------------------------------------------------

    def open_report(self, path):
        try:
            report = files.parse_report(path)
        except (OSError, ValueError) as exc:
            if messagebox.askyesno("Cannot show this file here",
                                   f"{exc}\n\nOpen it in your web browser instead?", parent=self):
                webbrowser.open(pathlib.Path(os.path.abspath(path)).as_uri())
            return False
        self.report = report
        self._runs_for = None
        self._data, self._no_data = None, ""
        if self._index(report.path) is None:
            self.extra.append(report.path)
            self.refresh()
        self._mark()
        self._show()
        return True

    def _show(self):
        report = self.report
        self.title.configure(text=report.design)
        self.subtitle.configure(text=f"{report.path}\n{report.subtitle}")
        for button in self.actions:
            button.configure(state="normal")
        if not os.path.isfile(os.path.join(report.folder, "runs.csv")):
            self.actions[2].configure(state="disabled")

        if report.warnings:
            count = len(report.warnings)
            self.warnings.show(f"{count} thing{'' if count == 1 else 's'} to check before "
                               "trusting the numbers",
                               "\n".join(f"•  {jobs.friendly(w)}" for w in report.warnings),
                               warning=True)
            self.warnings.grid()
        else:
            self.warnings.grid_remove()
        in_cards = self._show_cards(report.headline)
        self.headline.fill([row for row in report.headline if row not in in_cards])

        self.charts = report.charts()
        self.chart_box.configure(values=[c[0] for c in self.charts])
        if self.charts:
            self.show_chart(0)
        else:
            self._cancel_redraw()
            self.chart_name.set("")
            self.view_box.configure(state="disabled")
            self._set_switches(None, None)
            self.picture.clear("This report has no charts")

        info = report.table("The rocket", 0)
        self.rocket_info.fill(info[1] if info else [])
        for table, found in ((self.rocket_motors, report.table("The rocket", 1)),
                             (self.worst, report.table("Ten worst runs"))):
            header, rows = found if found else (None, [])
            table.set_columns(header or ["(none)"])
            table.fill(rows)
            table.fit()
        settings = report.table("Settings")
        self.settings.fill(settings[1] if settings else [])
        self.runs.set_columns(["(open this page to load)"])
        self.runs.fill([])
        self._load_runs()

    def step_chart(self, by):
        if self.charts:
            self.show_chart((max(self.chart_box.current(), 0) + by) % len(self.charts))

    def show_chart(self, index, keep_position=False):
        self._cancel_redraw()
        label, text, name, source = self.charts[index]
        self.chart_box.current(index)
        data = self._chart_data() if name in files.SWITCHABLE else None
        why = None
        if name in files.MAP_CONTROLS and data is not None and data.landing is None:
            data, why = None, "this report was made without the landing positions"
        self._set_switches(name, data, why)
        redrawable = data is not None and "band" in files.SWITCHABLE[name]
        # on a chart that can be redrawn the menu says what the boxes amount to
        view = files.menu_view(self.layers) if redrawable else self.view
        self.view_box.set(dict(files.VIEWS).get(view, "Custom"))
        self.view_box.configure(
            state="readonly" if redrawable or self.report.views(name) else "disabled")

        offered = self.report.views()
        missing = [f"“{said}”" for view, said in files.VIEWS[1:] if view not in offered]
        if missing and len(self.charts) > 1:
            text = (f"{text}\nTo use {' or '.join(missing)}, run this study again: this report "
                    "was made without it.")
        self.explanation.configure(text=text.strip())

        wanted = self.view if data is None else files.stored_view(name, self.layers)
        try:
            if wanted is None:  # no picture in the report shows this combination
                picture = self._draw(name, data)
            else:  # the choice stays while paging through charts
                picture = self.report.chart_bytes(*(self.report.variant(name, wanted)
                                                    or (name, source)))
            self.picture.show(picture, keep_position)
        except (OSError, ValueError) as exc:
            self.picture.clear(str(exc))

    # --- what the charts show ----------------------------------------------

    def _chart_data(self):
        """The numbers behind the charts of the report shown, or None."""
        if self._data is None and not self._no_data:
            try:
                self._data = self.report.chart_data()
            except ValueError as exc:
                self._no_data = str(exc)
        return self._data

    def _set_switches(self, name, data, why=None):
        """Tick the boxes to match, and grey out those that do nothing for this chart. why says
        why there is no data when the report has chart data but not for this chart."""
        usable = files.SWITCHABLE.get(name, ()) if data is not None else ()
        speed_note = note = ""
        if "transonic" in usable:
            end = float(data.times[-1]) if name == "flight_ascent" else data.boost_end
            alone = name == "worst_run"
            absent = [r for r in REGIMES if not data.reaches(r, end, worst_only=alone)]
            usable = tuple(key for key in usable if key not in absent)
            if len(absent) == len(REGIMES):
                speed_note = "this run never gets that fast" if alone else "no run gets that fast"
            elif "supersonic" in absent:
                speed_note = "this run never goes supersonic" if alone else "no run goes supersonic"
        for key, (variable, box) in self.switches.items():
            variable.set(getattr(self.layers, key))
            box.configure(state="normal" if key in usable else "disabled")
        self._set_heatmap(data if "heatmap" in usable else None)
        low = self.layers.band_low
        self.slider.state(["!disabled"])  # a disabled slider cannot be moved even from here
        self.slider.set((100 - 2 * low) // 10)
        if "band" not in usable or not self.layers.band:
            self.slider.state(["disabled"])
        self._say_band()
        if name is not None and data is None:
            if name not in files.SWITCHABLE:
                note = "These switches are for the charts over time and the landing map."
            else:
                note = (f"Switches unavailable: {why or self._no_data}. Run the study again to "
                        "use them.")
        elif name == "worst_run":
            note = "Only the highlights can be switched on this chart."
        elif name == "landing_map":
            note = "Only the 1σ / 2σ switch changes this chart."
        elif name == "landing_heatmap":
            note = "Pick the stage to show with Heatmap stage."
        self.speed_note.configure(text=speed_note)
        self.switch_note.configure(text=note)
        if note:
            self.switch_note.grid()
        else:
            self.switch_note.grid_remove()

    def _set_heatmap(self, data):
        """Offer each stage of the report shown for the heatmap chart; greyed out elsewhere."""
        names = [str(n) or "Rocket" for n in data.landing.names] if data is not None else []
        if data is not None and not 0 <= self.layers.heatmap < len(names):
            self.layers = replace(self.layers, heatmap=0)  # a stage this rocket does not have
        self.heatmap_box.configure(values=names or ["Rocket"],
                                   state="readonly" if names else "disabled")
        self.heatmap_box.current(self.layers.heatmap if names else 0)

    def _picked_heatmap(self, event=None):
        self.layers = replace(self.layers, heatmap=max(self.heatmap_box.current(), 0))
        self._redraw()

    def _say_band(self):
        low = self.layers.band_low
        self.band_text.configure(text=f"{low}th to {100 - low}th (middle {100 - 2 * low} %)")

    def _slid(self, value):
        stop = min(max(int(round(float(value))), 1), 9)
        if abs(float(value) - stop) > 1e-6:
            self.slider.set(stop)  # move in whole steps of 5 percentiles at each edge
        low = 50 - 5 * stop
        if low != self.layers.band_low:
            self.layers = replace(self.layers, band_low=low)
            self._say_band()
            self._cancel_redraw()
            self._pending = self.after(200, self._redraw)  # not at every step of a drag

    def _switched(self, key):
        self.layers = replace(self.layers, **{key: self.switches[key][0].get()})
        self._redraw()

    def _picked_view(self, event=None):
        self.view = files.VIEWS[self.view_box.current()][0]
        self.layers = files.apply_view(self.layers, self.view)
        self._redraw()

    def _cancel_redraw(self):
        if self._pending:
            self.after_cancel(self._pending)
            self._pending = None

    def _redraw(self):
        self._pending = None
        if self.charts:
            self.show_chart(max(self.chart_box.current(), 0), keep_position=True)

    def _draw(self, name, data):
        window = self.winfo_toplevel()
        window.configure(cursor="watch")
        self.update_idletasks()  # show the ticked box before the second or so of drawing
        try:
            if name == "landing_map":
                return png_bytes(figure_landing_map(data.landing, sigma=self.layers.sigma))
            if name == "landing_heatmap":
                return png_bytes(figure_landing_heatmap(data.landing, self.layers.heatmap))
            return png_bytes(draw_time_chart(name, data, self.layers))
        finally:
            window.configure(cursor="")

    def _load_runs(self):
        """runs.csv can be long, so it is read only when its page is opened."""
        if (self.report is None or self.pages.select() != str(self.runs)
                or self._runs_for == self.report.path):
            return
        self._runs_for = self.report.path
        try:
            header, rows = files.read_runs(os.path.join(self.report.folder, "runs.csv"))
        except (OSError, ValueError) as exc:
            header, rows = ["Problem"], [[f"runs.csv could not be read: {exc}"]]
        self.runs.set_columns(header or ["(empty)"])
        self.runs.fill(rows)
        self.runs.fit()

    # --- opening elsewhere -------------------------------------------------

    def in_browser(self):
        if self.report:
            webbrowser.open(pathlib.Path(self.report.path).as_uri())

    def open_folder(self):
        if self.report:
            self._open(self.report.folder)

    def open_csv(self):
        if self.report:
            self._open(os.path.join(self.report.folder, "runs.csv"))

    def _open(self, path):
        try:
            if hasattr(os, "startfile"):
                os.startfile(path)
            else:
                webbrowser.open(pathlib.Path(path).as_uri())
        except OSError as exc:
            messagebox.showerror("Could not open", str(exc), parent=self)
