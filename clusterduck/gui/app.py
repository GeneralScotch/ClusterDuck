"""The main window, in three spaces: Set up (the design and the run's settings), Results (the
reports, with the 3D view of a run among their pages) and Recover (OhDuck!)."""

from __future__ import annotations

import os
import pathlib
import sys
import tkinter as tk
import traceback
import webbrowser
from tkinter import filedialog, messagebox, ttk

from .. import helptext, safety
from . import jobs, prefs, recent, saved, theme
from .header import Header
from .help_window import HelpWindow
from .ohduck_tab import OhDuckTab
from .reports_tab import ReportsTab
from .review_tab import ReviewTab
from .safety_dialog import SafetyDialog
from .setup_space import SetupSpace
from .theme import px
from .tooltip import attach
from .view_tab import ViewTab
from .community_view import DetailsDialog, UpdatesDialog
from .share_dialog import SentDialog, ShareDialog, SignInDialog
from .site_dialog import SiteDialog, SiteEditor
from .weather_dialog import WeatherDialog

ASSETS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "assets"))


SHARING_WINDOWS = (DetailsDialog, UpdatesDialog, ShareDialog, SignInDialog, SentDialog)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("ClusterDuck")
        self._set_icon()
        screen_width, screen_height = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(px(self, 1200), int(screen_width * 0.97))
        height = min(px(self, 780), int(screen_height * 0.90))
        self.geometry(f"{width}x{height}+{(screen_width - width) // 2}"
                      f"+{max((screen_height - height) // 2 - px(self, 24), 0)}")
        self.minsize(min(px(self, 1100), width), min(px(self, 640), height))
        self.dark = tk.BooleanVar(value=prefs.load().get("dark") is True)  # not "no", say
        theme.apply(self, self.dark.get())

        footer = ttk.Frame(self, padding=(8, 0, 8, 4))
        footer.pack(side="bottom", fill="x")
        ttk.Label(footer, text=safety.SHORT, style="Muted.TLabel").pack(side="left")
        link = ttk.Label(footer, text="Safety notice", style="Link.TLabel", cursor="hand2")
        link.pack(side="left", padx=(8, 0))
        link.bind("<Button-1>", lambda e: self.show_safety())
        self.help_window = None
        help_link = ttk.Label(footer, text="Help (F1)", style="Link.TLabel", cursor="hand2")
        help_link.pack(side="left", padx=(8, 0))
        help_link.bind("<Button-1>", lambda e: self.show_help())
        self.new_link = None
        if not prefs.load().get("help_seen"):
            self.new_link = ttk.Label(footer, text="New here? Getting started",
                                      style="Link.TLabel", cursor="hand2")
            self.new_link.pack(side="left", padx=(8, 0))
            self.new_link.bind("<Button-1>", lambda e: self.show_help("start"))

        self.design = self.simulate = self.reports = self.view_tab = self.header = None
        self.ohduck = self.review = None
        # the strip first: the run's progress bar in it is the Settings page's
        self.header = Header(self)
        self.header.pack(side="top", fill="x")
        ttk.Separator(self).pack(side="top", fill="x")
        self.spaces = self.tabs = ttk.Notebook(self, padding=4, style="Space.TNotebook")
        self.spaces.pack(fill="both", expand=True)
        self.setup = SetupSpace(self.spaces, self)  # makes .design and .simulate
        self.reports = ReportsTab(self.spaces, self)
        self.view_tab = ViewTab(self.reports.pages, self)
        self.reports.add_view(self.view_tab)
        self.ohduck = OhDuckTab(self.spaces, self)
        self.review = ReviewTab(self.spaces, self)
        self.spaces.add(self.setup, text="  1  Set up  ")
        self.spaces.add(self.reports, text="  2  Results  ")
        self.spaces.add(self.ohduck, text="  3  Recover: OhDuck!  ")
        self.spaces.add(self.review, text="  4  Review  ")
        self.spaces.bind("<<NotebookTabChanged>>", self._tab_changed)
        self.header.refresh()
        self._build_menu(before=self.header)
        self._bind_shortcuts()
        # the wheel scrolls the settings; it must not change a list passed over on the way
        self.unbind_class("TCombobox", "<MouseWheel>")
        theme.repaint(self)
        self.protocol("WM_DELETE_WINDOW", self.close)
        if not safety.acknowledged():
            self.after(200, self.show_safety, True)

    # --- links between the tabs --------------------------------------------

    def form(self):
        """Every setting, from whichever tab holds it."""
        form = self.simulate.values() if self.simulate else jobs.default_form()
        form.update(self.design.choices())
        form["search_detail"] = (self.ohduck.detail if self.ohduck is not None
                                 else prefs.load().get("search_detail"))
        return form

    def design_changed(self):
        if self.simulate:
            self.simulate.design_changed()
        self.state_changed()

    def state_changed(self):
        """The design, a setting that affects it, or the running job changed."""
        if self.header:
            self.header.refresh()

    def show_setup(self):
        self.spaces.select(self.setup)

    def show_design(self):
        self.spaces.select(self.setup)
        self.setup.show_design()

    def show_simulation(self):
        self.spaces.select(self.setup)
        self.setup.show_settings()

    def show_site(self):
        """The launch site setting, from the chip on the strip."""
        self.show_simulation()
        self.simulate.page.see(self.simulate.site)
        self.simulate.site.focus_set()

    def alert_done(self):
        """A long job has finished: if the window is not in front, ring and flash it in the
        taskbar so that someone working elsewhere notices."""
        try:
            if self.focus_displayed() is not None:
                return
            self.bell()
            if sys.platform == "win32":
                import ctypes
                from ctypes import wintypes

                class Flash(ctypes.Structure):
                    _fields_ = [("size", wintypes.UINT), ("window", wintypes.HWND),
                                ("flags", wintypes.DWORD), ("count", wintypes.UINT),
                                ("timeout", wintypes.DWORD)]

                user32 = ctypes.windll.user32
                window = user32.GetParent(self.winfo_id()) or self.winfo_id()
                # FLASHW_ALL | FLASHW_TIMERNOFG: flash until the window is brought to the front
                info = Flash(ctypes.sizeof(Flash), window, 0x3 | 0xC, 0, 0)
                user32.FlashWindowEx(ctypes.byref(info))
        except (tk.TclError, OSError, AttributeError):
            pass  # no alert is better than a failed job

    def show_reports(self):
        self.spaces.select(self.reports)

    def show_view(self):
        """The 3D view: a page of the report open in Results."""
        self.spaces.select(self.reports)
        self.reports.pages.select(self.view_tab)

    def show_ohduck(self):
        self.spaces.select(self.ohduck)

    def show_review(self):
        self.spaces.select(self.review)

    def open_review(self):
        self.show_review()
        self.review.open_review_dialog()

    def save_review(self):
        self.show_review()
        self.review.save_review()

    def on_view(self):
        """Whether the 3D view is what is showing."""
        return (self.spaces.select() == str(self.reports)
                and self.reports.pages.select() == str(self.view_tab))

    def show_report(self, path):
        self.reports.refresh()
        if self.reports.open_report(path):
            self.reports.pages.select(0)
            self.spaces.select(self.reports)

    def _tab_changed(self, event):
        space = self.spaces.select()
        if not self.on_view():
            # hiding a space does not tell the pages inside it, so the replay is stopped here
            self.view_tab.pause()
        if space == str(self.setup):
            self.design.reload_if_changed()  # rocket overrides may have been edited
        elif space == str(self.reports):
            self.reports.refresh()
            if self.on_view():
                self.view_tab.refresh()
        elif space == str(self.ohduck):
            self.ohduck.refresh()
        elif space == str(self.review):
            self.review.shown()

    def help_topic(self):
        """The help page for what the user is looking at: the open window, else the part of the
        space in front."""
        grab = self.grab_current()
        if isinstance(grab, WeatherDialog):
            return "weather"
        if isinstance(grab, SHARING_WINDOWS) or (isinstance(grab, SiteDialog)
                                                 and grab.view.get() == "community"):
            return "sharing"
        if isinstance(grab, (SiteDialog, SiteEditor)):
            return "simulate"
        space = self.spaces.select()
        if space == str(self.setup):
            return helptext.TAB_TOPICS[self.setup.topic]
        if space == str(self.reports):
            return helptext.TAB_TOPICS["view" if self.on_view() else "reports"]
        if space == str(self.ohduck):
            return helptext.TAB_TOPICS["ohduck"]
        if space == str(self.review):
            return helptext.TAB_TOPICS["review"]
        return "start"

    def show_help(self, topic=None, anchor=""):
        """Open the Help window (or bring it forward) at a topic; none means this tab's."""
        if topic is None:
            topic = self.help_topic()
        if self.new_link is not None:
            self.new_link.destroy()
            self.new_link = None
        prefs.save(help_seen=True)
        window = self.help_window
        if window is not None and window.winfo_exists():
            window.show(topic, anchor)
        else:
            window = self.help_window = HelpWindow(self, topic)
            if anchor:
                window.show(topic, anchor, remember=False)
        window.deiconify()
        window.lift()
        window.focus_set()
        return window

    def show_about(self):
        from .. import __version__
        messagebox.showinfo(
            "About ClusterDuck",
            f"ClusterDuck {__version__}\nMonte Carlo analysis of clustered rocket motors from "
            f"OpenRocket designs.\n\nMIT licence, with no warranty. {safety.SHORT}", parent=self)

    def show_safety(self, first=False):
        """The safety notice; the first time, the window cannot be used until it is accepted."""
        return SafetyDialog(self, first=first)

    # --- menu and shortcuts ------------------------------------------------

    def _build_menu(self, before):
        """A menu bar of our own: the system's cannot be made dark."""
        bar = ttk.Frame(self)
        bar.pack(side="top", fill="x", before=before)
        self.menus = {}

        def add(label, menu):
            button = ttk.Menubutton(bar, text=label, menu=menu, style="Bar.TMenubutton",
                                    underline=0)
            button.pack(side="left")
            self.menus[label] = menu

            def post():
                menu.tk_popup(button.winfo_rootx(),
                              button.winfo_rooty() + button.winfo_height())

            post = self._when_free(post)
            self.bind_all(f"<Alt-{label[0].lower()}>", lambda e: post())

        self.file_menu = files = tk.Menu(self, tearoff=False, postcommand=self._set_file_menu)
        files.add_command(label="Open design…", accelerator="Ctrl+O",
                          command=self._when_free(self.open_design))
        files.add_command(label="Find on this computer…",
                          command=self._when_free(self.find_design))
        files.add_command(label="Open example…", command=self._when_free(self.design.open_example))
        self.recent_menu = tk.Menu(files, tearoff=False, postcommand=self.fill_recent)
        files.add_cascade(label="Open recent", menu=self.recent_menu)
        files.add_separator()
        files.add_command(label="Load simulation…", accelerator="Ctrl+L",
                          command=self._when_free(self.load_simulation))
        files.add_command(label="Save simulation…", accelerator="Ctrl+S",
                          command=self._when_free(self.save_simulation))
        files.add_separator()
        files.add_command(label="Open review…", command=self._when_free(self.open_review))
        files.add_command(label="Save review…", command=self._when_free(self.save_review))
        files.add_separator()
        files.add_command(label="Load settings…", command=self._when_free(self.load_settings))
        files.add_command(label="Save settings…", command=self._when_free(self.save_settings))
        files.add_separator()
        files.add_command(label="Quit", command=self.close)
        add("File", files)

        view = tk.Menu(self, tearoff=False)
        pages = (("Set up", self.show_setup), ("Results", self.show_reports),
                 ("Recover: OhDuck!", self.show_ohduck), ("3D view", self.show_view),
                 ("Review", self.show_review))
        for number, (label, action) in enumerate(pages, start=1):
            view.add_command(label=label, accelerator=f"Ctrl+{number}",
                             command=self._when_free(action))
        view.add_separator()
        view.add_checkbutton(label="Dark mode", accelerator="Ctrl+D", variable=self.dark,
                             command=self.dark_changed)
        add("View", view)

        self.run_menu = run = tk.Menu(self, tearoff=False, postcommand=self._set_run_menu)
        run.add_command(label="Run simulation", accelerator="Ctrl+R",
                        command=self._when_free(self.run_simulation))
        run.add_command(label="Cancel run", command=self._when_free(self.simulate.cancel))
        run.add_separator()
        run.add_command(label="Reset settings", command=self._when_free(self.simulate.reset))
        add("Run", run)

        helps = tk.Menu(self, tearoff=False)
        helps.add_command(label="Help contents", accelerator="F1", command=self.show_help)
        helps.add_command(label="Getting started", command=lambda: self.show_help("start"))
        helps.add_command(label="Keyboard shortcuts", command=lambda: self.show_help("keys"))
        helps.add_separator()
        helps.add_command(label="Read me", command=self.open_readme)
        helps.add_command(label="Safety notice", command=self._when_free(self.show_safety))
        helps.add_command(label="About ClusterDuck", command=self._when_free(self.show_about))
        add("Help", helps)

    def _bind_shortcuts(self):
        keys = {"<Control-o>": self.open_design, "<Control-r>": self.run_simulation,
                "<Control-s>": self.save_simulation, "<Control-l>": self.load_simulation,
                "<Control-Key-1>": self.show_setup, "<Control-Key-2>": self.show_reports,
                "<Control-Key-3>": self.show_ohduck, "<Control-Key-4>": self.show_view,
                "<Control-Key-5>": self.show_review,
                "<Control-d>": self.toggle_dark}
        self.bind_all("<F1>", lambda e: self.show_help())
        for key, action in keys.items():
            action = self._when_free(action)
            self.bind_all(key, lambda e, action=action: action())
        for key, by in (("<Left>", -1), ("<Right>", 1)):
            self.bind_all(key, lambda e, by=by: self._arrow(by, e.widget))
        self.bind_all("<space>", lambda e: self._space(e.widget))

    def _arrow(self, by, widget):
        if self.grab_current() is None and self.spaces.select() == str(self.reports):
            self.reports.arrow(by, widget)
        elif self._view_has_keys(widget):
            self.view_tab.arrow(by, widget)

    def _space(self, widget):
        """Play or pause the animation."""
        if self._view_has_keys(widget):
            self.view_tab.space(widget)

    def _view_has_keys(self, widget):
        """Whether a key was pressed in this window with the 3D view showing."""
        top = getattr(widget, "winfo_toplevel", None)
        return self.grab_current() is None and self.on_view() and (top is None or top() is self)

    def toggle_dark(self):
        self.dark.set(not self.dark.get())
        self.dark_changed()

    def dark_changed(self):
        """Redraw in the mode now ticked, and remember it."""
        theme.apply(self, self.dark.get())
        prefs.save(dark=self.dark.get())

    def _when_free(self, action):
        """Do nothing while a window that must be answered first is open."""
        def run():
            if self.grab_current() is None:
                action()
        return run

    def fill_recent(self):
        self.recent_menu.delete(0, "end")
        paths = recent.designs()
        for path in paths:
            self.recent_menu.add_command(
                label=f"{os.path.basename(path)}    {os.path.dirname(path)}",
                command=self._when_free(lambda path=path: self.design.import_design(path)))
        if not paths:
            self.recent_menu.add_command(label="(none yet)", state="disabled")

    def _set_run_menu(self):
        running = self.simulate.job is not None
        ready = self.design.vehicle is not None and not running
        self.run_menu.entryconfigure("Run simulation", state="normal" if ready else "disabled")
        self.run_menu.entryconfigure("Cancel run", state="normal" if running else "disabled")

    def _set_file_menu(self):
        state = "normal" if self.design.path else "disabled"
        self.file_menu.entryconfigure("Save simulation…", state=state)
        self.file_menu.entryconfigure(
            "Save review…", state="normal" if self.review.can_save_review() else "disabled")

    # --- saved settings and simulations ------------------------------------

    def _ask_path(self, save, kind, extension):
        os.makedirs(saved.FOLDER, exist_ok=True)
        types = [(f"ClusterDuck {kind}", f"*{extension}"), ("All files", "*.*")]
        if save:
            stem = os.path.splitext(os.path.basename(self.design.path or ""))[0]
            return filedialog.asksaveasfilename(
                parent=self, title=f"Save {kind}", initialdir=saved.FOLDER, filetypes=types,
                defaultextension=extension, initialfile=stem + extension if stem else "")
        return filedialog.askopenfilename(parent=self, title=f"Load {kind}",
                                          initialdir=saved.FOLDER, filetypes=types)

    def save_settings(self):
        path = self._ask_path(True, "settings", saved.SETTINGS_EXT)
        if path:
            try:
                saved.write_settings(path, self.simulate.values())
            except OSError as exc:
                messagebox.showerror("Could not save the settings", str(exc), parent=self)

    def load_settings(self):
        """Settings only: the design stays as it is."""
        path = self._ask_path(False, "settings", saved.SETTINGS_EXT)
        if not path:
            return
        try:
            settings = saved.read_settings(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not load the settings", str(exc), parent=self)
            return
        self._loaded(self.simulate.apply(settings), os.path.basename(path))
        self.design.reload_if_changed()  # rocket overrides may differ

    def save_simulation(self):
        """The settings with a copy of the design and its own thrust curves."""
        if not self.design.path:
            messagebox.showinfo("No design", "Import a design first.", parent=self)
            return
        path = self._ask_path(True, "simulation", saved.SIMULATION_EXT)
        if path:
            try:
                saved.write_simulation(path, self.form(), self.design.path,
                                       self.design.motor_paths)
            except OSError as exc:
                messagebox.showerror("Could not save the simulation", str(exc), parent=self)

    def load_simulation(self):
        path = self._ask_path(False, "simulation", saved.SIMULATION_EXT)
        if path:
            self.open_simulation(path)

    def open_simulation(self, path):
        try:
            design, settings, choices, _ = saved.open_simulation(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not load the simulation", str(exc), parent=self)
            return
        self.simulate.apply(settings)  # overrides first, so the design is read with them
        self.design.import_design(design)
        notes = [self.design.set_choices(choices)]
        self.design.reload_if_changed()
        notes += self.simulate.apply(settings)  # again: motors forced to fail need the design
        self._loaded([n for n in notes if n], os.path.basename(path))

    def _loaded(self, notes, name):
        if notes:
            messagebox.showwarning("Some settings were not used",
                                   f"{name}\n\n" + "\n".join(f"•  {n}" for n in notes),
                                   parent=self)

    def open_design(self):
        self.show_design()
        self.design.browse()

    def find_design(self):
        self.show_design()
        self.design.find()

    def run_simulation(self):
        """Run from anywhere: the strip at the top shows how it is going, whatever is in front."""
        if self.simulate.job is None:
            self.simulate.run()

    def run_or_cancel(self):
        """The strip's one button: Run, or Cancel while a run goes on."""
        if self.simulate.job is not None:
            self.simulate.cancel()
        else:
            self.run_simulation()

    def open_readme(self):
        path = os.path.join(jobs.ROOT, "README.md")
        try:
            if sys.platform == "win32":
                os.startfile(path)
            else:
                webbrowser.open(pathlib.Path(path).as_uri())
        except OSError as exc:
            messagebox.showerror("Could not open the read me", f"{path}\n{exc}", parent=self)

    # --- housekeeping ------------------------------------------------------

    def _set_icon(self):
        """The duck in the title bar and taskbar; windows opened later get it too."""
        try:
            if sys.platform == "win32":
                self.iconbitmap(default=os.path.join(ASSETS, "clusterduck.ico"))
            else:
                self._icon = tk.PhotoImage(file=os.path.join(ASSETS, "clusterduck-logo-256.png"))
                self.iconphoto(True, self._icon)
        except tk.TclError:
            pass  # icon file missing or unreadable: keep the default one

    def close(self):
        if self.simulate.job is not None:
            if not messagebox.askyesno("Simulation running",
                                       "Stop the running simulation and close?", parent=self):
                return
            self.simulate.cancel()
        if self.ohduck.job is not None and not messagebox.askyesno(
                "Search pack being made", "Stop making the search pack and close?", parent=self):
            return
        self.ohduck.close()
        self.view_tab.cancel()
        self.destroy()

    def destroy(self):
        # timers still waiting would otherwise run against widgets that are gone
        try:
            for pending in self.tk.splitlist(self.tk.call("after", "info")):
                self.tk.call("after", "cancel", pending)  # widgets delete their own callbacks
        except tk.TclError:
            pass
        super().destroy()

    def report_callback_exception(self, kind, value, trace):
        """Without a console, an unexpected error has to be shown in a box."""
        text = "".join(traceback.format_exception(kind, value, trace))
        if sys.stderr:
            sys.stderr.write(text)
        messagebox.showerror("Unexpected error", text[-1500:], parent=self)


def _sharp_text():
    """Tell Windows not to stretch (blur) the window on scaled displays."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass


def _own_taskbar_button():
    """Give the window its own taskbar button, showing the duck rather than Python's icon."""
    if sys.platform == "win32":
        try:
            import ctypes

            # its own button, apart from the usual ClusterDuck's when both are open
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ClusterDuck.NewLayout")
        except (AttributeError, OSError):
            pass


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    _sharp_text()
    _own_taskbar_button()
    app = App()
    if argv and os.path.isfile(argv[0]):  # a design or simulation dropped onto the launcher
        if argv[0].lower().endswith(saved.SIMULATION_EXT):
            app.after(100, app.open_simulation, argv[0])
        else:
            app.after(100, app.design.import_design, argv[0])
    app.mainloop()
    return 0
