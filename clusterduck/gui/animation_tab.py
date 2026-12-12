"""The 3D view, a page of the report open in Results: a 3D replay of the run nearest the
median.  It is made only when asked for, and kept beside the report.  OhDuck can also show a run of
a recovery search here."""

from __future__ import annotations

import math
import os
import re
import time
import tkinter as tk
from types import SimpleNamespace
from tkinter import ttk

from .. import animation, helptext, hud, scene, terrain
from ..ork import OrkError
from . import gl, jobs, prefs, theme
from .theme import M, S, XS, px
from .tooltip import attach
from .widgets import Table

SPEEDS = ("0.1×", "0.25×", "0.5×", "1×", "2×", "5×", "10×", "50×")
QUALITY = (("low", "Low"), ("medium", "Medium"), ("high", "High"))
SWITCHES = (("imagery", "Satellite imagery"), ("hills", "Hills"), ("paths", "Flight path lines"),
            ("effects", "Flames and smoke"), ("labels", "Name labels"), ("haze", "Distance haze"),
            ("bar", "Information bar"), ("ghost", "Simulated flight (ghost)"),
            ("ghost_path", "Ghost's path line"))
MAP_SWITCHES = ("imagery", "hills")
GHOST_SWITCHES = ("ghost", "ghost_path")   # only a logged flight has a simulation beside it
RATES = {"low": 30, "medium": 60, "high": 60}  # pictures a second
_PROGRESS = re.compile(r"\s*Animating:\s*(\d+)\s*%")
# these use the space bar or the arrows themselves
_KEEP_KEYS = ("TButton", "TCombobox", "TCheckbutton", "TRadiobutton", "TMenubutton", "TEntry",
              "Entry", "Text")


def saved_graphics():
    """(the graphics choices, whether the quality was ever chosen)."""
    stored = prefs.load().get("graphics")
    stored = stored if isinstance(stored, dict) else {}
    out = {"quality": "high", **{key: True for key, _ in SWITCHES}}
    # a hand-edited or damaged file may hold anything: only what makes sense is taken
    chosen = isinstance(stored.get("quality"), str) and stored["quality"] in gl.SAMPLES
    if chosen:
        out["quality"] = stored["quality"]
    out.update({key: stored[key] for key, _ in SWITCHES if isinstance(stored.get(key), bool)})
    return out, chosen


class AnimationTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=px(app, S))
        self.app = app
        self.graphics, self._chosen = saved_graphics()
        self.job = None
        self._job_report = None
        self._said = []
        self.report = None    # the report whose animation is loaded
        self._stamp = None    # of the animation file loaded
        self.external = None  # (vehicle, title, the report open then) of a search's flight
        self.back_to = None   # where "Back" goes from such a flight, if not to the report
        self.scene = self.bar = self.land = None
        self.view = self.renderer = None
        self.full = None      # the full screen window while it is open, with .stage etc.
        self.camera = scene.View()
        self.cameras = []     # (name, mode, body or None to keep the one followed)
        self.time = 0.0
        self.playing = False
        self._last = 0.0
        self._tick_after = self._frame_after = self._poll_after = None
        self._marked = None
        self._badge = None
        self._from = (0, 0)
        self._said_about = ""
        self._build()
        self.bind("<Unmap>", lambda e: self.pause(), add="+")
        self.bind("<Destroy>", self._destroyed, add="+")
        self.refresh()

    # --- the widgets -------------------------------------------------------

    def _build(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        top = self.top = ttk.Frame(self)
        top.grid(row=0, column=0, sticky="ew", pady=(0, px(self, S)))
        top.columnconfigure(0, weight=1)
        self.title = ttk.Label(top, style="Title.TLabel")
        self.title.grid(row=0, column=0, sticky="w")
        self.subtitle = ttk.Label(top, style="Muted.TLabel")
        self.subtitle.grid(row=1, column=0, sticky="w")
        label = ttk.Label(top, text="Camera")
        label.grid(row=0, column=1, rowspan=2, padx=(px(self, M), px(self, XS)))
        self.camera_box = ttk.Combobox(top, state="readonly", width=26)
        self.camera_box.grid(row=0, column=2, rowspan=2)
        self.camera_box.bind("<<ComboboxSelected>>", self._camera_picked)
        attach(helptext.SETTINGS["animation_camera"], label, self.camera_box)

        menu = self.graphics_menu = tk.Menu(self, tearoff=False)
        self.quality = tk.StringVar(value=self.graphics["quality"])
        for key, name in QUALITY:
            menu.add_radiobutton(label=f"{name} quality", value=key, variable=self.quality,
                                 command=self._quality_picked)
        menu.add_separator()
        self.switches = {}
        for key, name in SWITCHES:
            self.switches[key] = tk.BooleanVar(value=self.graphics[key])
            menu.add_checkbutton(label=name, variable=self.switches[key],
                                 command=lambda key=key: self._switched(key))
        self.graphics_button = ttk.Menubutton(top, text="Graphics", menu=menu)
        self.graphics_button.grid(row=0, column=3, rowspan=2, padx=(px(self, M), 0))
        attach(helptext.SETTINGS["animation_graphics"], self.graphics_button)
        self.again = ttk.Button(top, text="Make again", command=self.create)
        self.again.grid(row=0, column=4, rowspan=2, padx=(px(self, S), 0))
        attach(helptext.SETTINGS["animation_again"], self.again)
        self.back = ttk.Button(top, text="Back to the report", command=self.leave_flight)
        self.back.grid(row=0, column=5, rowspan=2, padx=(px(self, S), 0))
        self.back.grid_remove()

        self.warning = ttk.Label(self, style="Warning.TLabel", padding=px(self, XS))
        self.warning.grid(row=1, column=0, sticky="ew", pady=(0, px(self, S)))

        self._build_message()
        self._build_viewer()

    def _build_message(self):
        """What the tab shows instead of the picture: why, and what can be done."""
        self.message = ttk.Frame(self)
        inner = ttk.Frame(self.message)
        inner.place(relx=0.5, rely=0.42, anchor="center")
        wide = px(self, 560)
        self.heading = ttk.Label(inner, style="Title.TLabel", justify="center", wraplength=wide)
        self.heading.grid(row=0, column=0)
        self.text = ttk.Label(inner, justify="center", wraplength=wide)
        self.text.grid(row=1, column=0, pady=px(self, M))
        self.progress = ttk.Progressbar(inner, length=px(self, 360), maximum=100)
        self.progress.grid(row=2, column=0)
        self.status = ttk.Label(inner, style="Muted.TLabel", justify="center", wraplength=wide)
        self.status.grid(row=3, column=0, pady=px(self, S))
        self.button = ttk.Button(inner, style="Accent.TButton")
        self.button.grid(row=4, column=0)

    def _build_viewer(self):
        self.viewer = ttk.Frame(self)
        self.viewer.columnconfigure(0, weight=1)
        self.viewer.rowconfigure(0, weight=1)
        self.stage = ttk.Frame(self.viewer)  # holds the drawing, whatever size it asks for
        self.stage.grid(row=0, column=0, sticky="nsew")
        self.stage.pack_propagate(False)
        self.events = Table(self.viewer, ("Time", "Event"), widths=(52, 240), height=10)
        self.events.grid(row=0, column=1, sticky="ns", padx=(px(self, S), 0))
        self.events.tree.bind("<<TreeviewSelect>>", self._event_picked)

        bar = ttk.Frame(self.viewer)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(px(self, S), 0))
        bar.columnconfigure(5, weight=1)
        self.restart_button = ttk.Button(bar, text="Restart", command=self.restart)
        self.back_button = ttk.Button(bar, text="◀ Event", command=lambda: self.step(-1))
        self.play_button = ttk.Button(bar, text="Play", style="Accent.TButton",
                                      command=self.toggle)
        self.next_button = ttk.Button(bar, text="Event ▶", command=lambda: self.step(1))
        for column, button in enumerate((self.restart_button, self.back_button,
                                         self.play_button, self.next_button)):
            button.grid(row=0, column=column, padx=(0, px(self, XS)))
        self.speed = ttk.Combobox(bar, state="readonly", values=SPEEDS, width=6)
        self.speed.set("1×")
        self.speed.grid(row=0, column=4, padx=(px(self, S), px(self, M)))
        self.speed.bind("<<ComboboxSelected>>", lambda e: self._to_picture())
        attach(helptext.SETTINGS["animation_speed"], self.speed)
        self.slider = ttk.Scale(bar, orient="horizontal", command=self._scrubbed)
        self.slider.grid(row=0, column=5, sticky="ew")
        self._sliding = False
        self.clock = ttk.Label(bar, width=17, anchor="e")
        self.clock.grid(row=0, column=6, padx=(px(self, S), 0))
        self.full_button = ttk.Button(bar, text="Full screen", command=self.go_full)
        self.full_button.grid(row=0, column=7, padx=(px(self, S), 0))
        attach(helptext.SETTINGS["animation_full"], self.full_button)
        # a logged flight: its numbers and those of the simulation beside it
        self.ghost_line = ttk.Label(self.viewer, style="Muted.TLabel", anchor="w")
        self.ghost_line.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(px(self, XS), 0))
        self.ghost_line.grid_remove()

    # --- what to show --------------------------------------------------------

    def _message(self, heading, text, button="", command=None, progress=False):
        self.viewer.grid_remove()
        self.warning.grid_remove()
        self.message.grid(row=2, column=0, sticky="nsew")
        self.heading.configure(text=heading)
        self.text.configure(text=text)
        if progress:
            self.progress.grid()
            self.status.grid()
        else:
            self.progress.stop()
            self.progress.grid_remove()
            self.status.grid_remove()
        if button:
            self.button.configure(text=button, command=command)
            self.button.grid()
        else:
            self.button.grid_remove()
        self._top(False)

    def _top(self, ready):
        """The controls above the picture work only when there is one."""
        if not ready:
            self.title.configure(text="3D view")
            self.subtitle.configure(text="")
        self.camera_box.configure(state="readonly" if ready else "disabled")
        self.graphics_button.state(["!disabled"] if ready else ["disabled"])
        self.again.state(["!disabled"] if ready and self.external is None else ["disabled"])
        if self.external is None:
            self.back.grid_remove()

    def _stamp_of(self, report):
        try:
            return os.path.getmtime(os.path.join(report.folder, animation.FILE))
        except OSError:
            return None

    def refresh(self):
        """Show what there is for the report open on the Reports tab."""
        if self.job is not None:
            return  # the progress page is up and looks after itself
        report = self.app.reports.report if self.app.reports else None
        if self.external is not None:
            if self.scene is not None and self._key(report) == self.external[2]:
                self._show_viewer()
                return
            self._unload()  # another report has been opened since
        if report is None:
            self._unload()
            self._message("No report open",
                          "The animation replays one flight of a finished study. Pick a report "
                          "in the list on the left.")
            return
        stamp = self._stamp_of(report)
        if (self.scene is not None and stamp == self._stamp and self.report is not None
                and (report.path, report.data_token) == (self.report.path,
                                                         self.report.data_token)):
            self._show_viewer()
            return
        self._unload()
        problem = ""
        if stamp is not None:
            self._message(report.design, "Loading the animation…")
            self.update_idletasks()
            try:
                self._load(report, stamp)
                return
            except (OrkError, ValueError, OSError) as exc:
                self._unload()
                if "another report" not in str(exc):  # not one left by an earlier run here
                    problem = f"The saved animation could not be used: {exc}.\n\n"
        try:
            site = report.replay().settings.site
        except (OSError, ValueError) as exc:
            self._message(report.design, f"{problem}{str(exc)[:1].upper()}{str(exc)[1:]}.")
            return
        ground = ("It also downloads a map of the ground round the launch site."
                  if terrain.real_site(site) else
                  terrain.no_map_reason(site))
        self._message(report.design,
                      f"{problem}An animation replays the run nearest the median apogee, time to "
                      f"apogee and landing point in 3D. {ground}",
                      "Create animation", self.create)

    # --- a flight from a recovery search ------------------------------------------

    @staticmethod
    def _key(report):
        return None if report is None else (report.path, report.data_token)

    def show_flight(self, flight, vehicle, land, title, ghost=None, back=None, said=None):
        """Show a flight that is not a report's: the run of a search that fits best, or a logged
        flight with the simulation beside it as a see-through ghost (back: what the button
        that leaves it does instead of going back to the report)."""
        if self.job is not None:
            self.cancel()
            self.job = None
        self._unload()
        low = self.graphics["quality"] == "low"
        made = scene.Scene(flight, vehicle, sides=12 if low else 24,
                           physics=self.graphics["quality"] == "high", ghost=ghost)
        self.scene, self.bar, self.land = made, hud.Bar(made), land
        self.external = (vehicle, title,
                         self._key(self.app.reports.report if self.app.reports else None))
        self.back_to = back
        self.time = made.playback.start
        self._fill(flight, said or
                   "OhDuck: the run of the search that best fits what was marked and seen.")
        self._show_viewer()
        if self._make_view():
            self._move(self.time)

    def leave_flight(self):
        back = self.back_to
        self._unload()
        self.refresh()
        if back is not None:
            back()

    # --- making one --------------------------------------------------------------

    def create(self):
        report = self.app.reports.report
        if self.job is not None or report is None:
            return
        self._unload()
        self._said = []
        self._job_report = report
        self._message(report.design, "Making the animation.", "Cancel", self.cancel,
                      progress=True)
        self.progress.configure(mode="determinate", value=0)
        self.status.configure(text="Reading the study")
        self.job = jobs.Job(["--animate", report.folder])
        self._poll()

    def cancel(self):
        if self.job is not None:
            self.job.cancel()

    def _poll(self):
        self._poll_after = None
        if self.job is None:
            return
        lines, code = self.job.poll()
        for line in lines:
            found = _PROGRESS.match(line)
            if found:
                self.progress.stop()
                self.progress.configure(mode="determinate", value=int(found.group(1)))
                self.status.configure(text="Flying the median run again")
                continue
            text = line.strip()
            if not text:
                continue
            self._said.append(text)
            if text.startswith("Map:"):
                if str(self.progress.cget("mode")) != "indeterminate":
                    self.progress.configure(mode="indeterminate")
                    self.progress.start(15)
                self.status.configure(text=text[4:].strip().capitalize())
            elif text.startswith("Run "):
                self.status.configure(text=text)
        if code is None:
            self._poll_after = self.after(100, self._poll)
            return
        job, self.job = self.job, None
        self.progress.stop()
        report = self._job_report
        if code and not job.cancelled:
            error = next((t for t in reversed(self._said) if t.startswith("Error:")),
                         self._said[-1] if self._said else f"it stopped with code {code}")
            self._message(report.design, f"The animation could not be made.\n\n{error}",
                          "Try again", self.create)
            return
        self.refresh()

    # --- loading -------------------------------------------------------------

    def _load(self, report, stamp):
        flight = report.animation()
        vehicle = report.replay().vehicle()
        low = self.graphics["quality"] == "low"
        made = scene.Scene(flight, vehicle, sides=12 if low else 24,
                           physics=self.graphics["quality"] == "high")
        land = None
        path = os.path.join(report.folder, terrain.FILE)
        if os.path.isfile(path):
            try:
                land = terrain.Terrain.load(path, report.data_token)
            except ValueError:
                land = None
        self.scene, self.bar, self.land = made, hud.Bar(made), land
        self.report, self._stamp = report, stamp
        self.time = made.playback.start
        self._fill(flight)
        self._show_viewer()
        if self._make_view():
            self._move(self.time)

    def _fill(self, flight, said=None):
        """The names, cameras and list of events of a new animation."""
        if said is None:
            run = flight.meta["run"]
            runs = flight.choice.get("runs")
            said = f"Run {run}" + (f" of {runs}" if runs else "")
            said += ": the one nearest the median apogee, time to apogee and landing point."
        if self.land is None and self.scene.ghost is None:
            said += ("  No map could be downloaded: Make again to retry."
                     if terrain.real_site(flight.meta["site"])
                     else "  " + terrain.no_map_reason(flight.meta["site"]))
        self._said_about = said
        playback = self.scene.playback
        if len(playback.bodies) == 1:
            cameras = [("Follow the rocket", "follow", 0)]
        else:
            cameras = [(f"Follow {playback.names[k]}", "follow", k) for k in playback.bodies]
        self.cameras = cameras + [("From the pad", "pad", None),
                                  ("Overview of the flight", "overview", None)]
        self.camera_box.configure(values=[name for name, _, _ in self.cameras])
        self.camera_box.current(0)
        self.camera = scene.View()
        self.events.fill((f"{event['t']:.1f} s", event["text"]) for event in flight.events)
        self.events.fit(limit=290)
        self._marked = None
        self.slider.configure(from_=playback.start, to=playback.end)
        for key in MAP_SWITCHES:
            name = dict(SWITCHES)[key]
            self.graphics_menu.entryconfigure(
                name, state="normal" if self.land is not None else "disabled")
        for key in GHOST_SWITCHES:
            self.graphics_menu.entryconfigure(
                dict(SWITCHES)[key], state="normal" if self.scene.ghost is not None
                else "disabled")

    def _show_viewer(self):
        self.message.grid_remove()
        self.viewer.grid(row=2, column=0, sticky="nsew")
        flight = self.scene.animation
        if self.external is not None:
            self.title.configure(text=self.external[1])
            self.back.configure(text="Back to Review" if self.back_to else "Back to the report")
            self.back.grid()
        else:
            self.title.configure(text=flight.meta["design"])
        if self.scene.ghost is not None:
            self.ghost_line.grid()
        else:
            self.ghost_line.grid_remove()
        self.subtitle.configure(text=self._said_about)
        if flight.warnings:
            self.warning.configure(text="\n".join(jobs.friendly(w) for w in flight.warnings))
            self.warning.grid()
        else:
            self.warning.grid_remove()
        self._top(True)
        self._request()

    def _unload(self):
        self.pause()
        if self.full is not None:  # the drawing is dropped just below
            window, self.full = self.full.window, None
            window.on_close = None
            window.close()
        self._drop_view()
        self.scene = self.bar = self.land = None
        self.report = self._stamp = self.external = self.back_to = None
        self.ghost_line.grid_remove()

    # --- the drawing surface ----------------------------------------------------

    def _surface(self):
        return self.full.stage if self.full is not None else self.stage

    def _make_view(self):
        """A new drawing surface, for a new animation or quality."""
        self._drop_view()
        try:
            view = gl.GLView(self._surface(), samples=gl.SAMPLES[self.graphics["quality"]])
            view.pack(fill="both", expand=True)
            self.update_idletasks()
            renderer = gl.Renderer(view, scale=px(self, 100) / 100)
        except gl.Unavailable as exc:
            self._unload()
            self._message("The 3D view cannot be shown here", f"{str(exc)[:1].upper()}"
                          f"{str(exc)[1:]}.")
            return False
        if not self._chosen and view.card == "GDI Generic" and self.graphics["quality"] != "low":
            # no graphics driver: the processor draws, so ask less of it
            self.graphics["quality"] = "low"
            self.quality.set("low")
            view.destroy()
            return self._make_view()
        self.view, self.renderer = view, renderer
        for sequence, action in (("<Configure>", lambda e: self._request()),
                                 ("<Expose>", lambda e: self._request()),
                                 ("<ButtonPress-1>", self._press), ("<B1-Motion>", self._drag),
                                 ("<Double-Button-1>", self.reset_view),
                                 ("<MouseWheel>", self._wheel),
                                 ("<Button-4>", self._wheel), ("<Button-5>", self._wheel)):
            view.bind(sequence, action, add="+")
        self._ground()
        self._request()
        return True

    def _drop_view(self):
        if self._frame_after is not None:
            self.after_cancel(self._frame_after)
            self._frame_after = None
        view, self.view, self.renderer = self.view, None, None
        if view is not None:
            view.destroy()

    def _ground(self):
        if self.renderer is None:
            return
        g = self.graphics
        layers = None
        if self.land is not None and (g["hills"] or g["imagery"]):
            layers = terrain.layers(self.land, g["quality"], g["hills"], g["imagery"])
        self.renderer.set_ground(layers, theme.is_dark(self))

    def theme_changed(self):
        self._ground()
        self._request()

    def _request(self):
        """Draw again soon: once, however much has changed."""
        if self._frame_after is None and self.renderer is not None:
            self._frame_after = self.after_idle(self.render)

    def render(self, swap=True):
        """Draw the moment now showing."""
        if self._frame_after is not None:
            self.after_cancel(self._frame_after)
            self._frame_after = None
        if self.renderer is None or not self.view.winfo_viewable():
            return
        width, height = self.view.winfo_width(), self.view.winfo_height()
        if width < 50 or height < 50:
            return
        g, view = self.graphics, self.camera
        ground = self.land.height if self.land is not None and g["hills"] else None
        camera = self.scene.camera(view, self.time, ground, ghost=g["ghost"])
        drawing = self.scene.draw(self.time, ground, trails=g["paths"], effects=g["effects"],
                                  labels=g["labels"], ghost=g["ghost"],
                                  ghost_trails=g["ghost_path"])
        size = hud.fit(width, px(self, 100) / 100)
        if g["bar"]:
            look = camera.target - camera.eye
            body = view.body if view.mode == "follow" else 0
            picture = self.bar.draw(width, size, self.time, body,
                                    math.degrees(math.atan2(look[0], look[1])))
            overlay = picture, 0, height - picture.height
        else:  # the logo stays in its corner
            if self._badge is None or self._badge[0] != size:
                self._badge = size, hud.logo(size)
            badge, margin = self._badge[1], int(12 * size)
            overlay = (None if badge is None else
                       (badge, width - badge.width - margin, height - badge.height - margin))
        shown = self.land is not None and (g["hills"] or g["imagery"])
        self.renderer.draw(camera, drawing, dark=theme.is_dark(self), haze=g["haze"],
                           credit=self.land.credit if shown else "", overlay=overlay, swap=swap)

    # --- playing -----------------------------------------------------------------

    def _set_play(self, text):
        self.play_button.configure(text=text)
        if self.full is not None:
            self.full.play.configure(text=text)

    # --- full screen -------------------------------------------------------------

    def go_full(self):
        """The replay on the whole screen, with a play bar of its own."""
        if self.scene is None or self.full is not None:
            return
        from .fullscreen import FullScreen

        window = FullScreen(self.winfo_toplevel(), self.title.cget("text"),
                            on_close=self._leave_full)
        full = self.full = SimpleNamespace(window=window)
        full.stage = ttk.Frame(window.body)
        full.stage.pack(fill="both", expand=True)
        full.stage.pack_propagate(False)
        bar = ttk.Frame(window.body)
        bar.pack(fill="x", pady=(px(self, S), 0))
        bar.columnconfigure(4, weight=1)
        buttons = (("Restart", self.restart), ("◀ Event", lambda: self.step(-1)),
                   ("Play", self.toggle), ("Event ▶", lambda: self.step(1)))
        for column, (text, command) in enumerate(buttons):
            button = ttk.Button(bar, text=text, command=command,
                                style="Accent.TButton" if text == "Play" else "TButton")
            button.grid(row=0, column=column, padx=(0, px(self, XS)))
            if text == "Play":
                full.play = button
        full.play.configure(text="Pause" if self.playing else "Play")
        full.slider = ttk.Scale(bar, orient="horizontal", command=self._scrubbed)
        playback = self.scene.playback
        full.slider.configure(from_=playback.start, to=playback.end)
        full.slider.grid(row=0, column=4, sticky="ew", padx=(px(self, S), 0))
        full.clock = ttk.Label(bar, width=17, anchor="e", text=self.clock.cget("text"))
        full.clock.grid(row=0, column=5, padx=(px(self, S), 0))
        speed = ttk.Combobox(bar, state="readonly", values=SPEEDS, width=6)
        speed.set(self.speed.get())
        speed.grid(row=0, column=6, padx=(px(self, S), 0))
        speed.bind("<<ComboboxSelected>>", lambda e: (self.speed.set(speed.get()),
                                                      window.focus_set()))
        attach(helptext.SETTINGS["animation_speed"], speed)
        window.bind("<space>", lambda e: self.space(e.widget))
        window.bind("<Left>", lambda e: self.arrow(-1, e.widget))
        window.bind("<Right>", lambda e: self.arrow(1, e.widget))
        window.update_idletasks()
        self._sliding = True
        full.slider.set(self.time)
        self._sliding = False
        if self._make_view():
            self.view.focus_set()

    def _leave_full(self):
        """The full screen window is closing: the drawing goes back to the tab."""
        if self.full is None:
            return
        self._drop_view()
        self.full = None
        if self.scene is not None:
            self._make_view()

    def toggle(self):
        if self.playing:
            self.pause()
        else:
            self.play()

    def play(self):
        if self.scene is None or self.playing:
            return
        if self.time >= self.scene.playback.end - 1e-6:
            self._move(self.scene.playback.start)
        self.playing = True
        self._set_play("Pause")
        self._last = time.perf_counter()
        self._tick()

    def pause(self):
        self.playing = False
        if self._tick_after is not None:
            self.after_cancel(self._tick_after)
            self._tick_after = None
        self._set_play("Play")

    def _tick(self):
        self._tick_after = None
        if not self.playing:
            return
        started = time.perf_counter()
        rate = float(self.speed.get().rstrip("×"))
        self._move(self.time + (started - self._last) * rate)
        self._last = started
        self.render()
        if self.time >= self.scene.playback.end:
            self.pause()
            return
        wait = 1000 / RATES[self.graphics["quality"]] - 1000 * (time.perf_counter() - started)
        self._tick_after = self.after(max(int(wait), 1), self._tick)

    def _move(self, to, mark=True):
        playback = self.scene.playback
        self.time = min(max(float(to), playback.start), playback.end)
        self._sliding = True
        self.slider.set(self.time)
        if self.full is not None:
            self.full.slider.set(self.time)
        self._sliding = False
        said = f"{self.time:.2f} / {playback.end:.0f} s"
        self.clock.configure(text=said)
        if self.full is not None:
            self.full.clock.configure(text=said)
        if mark:
            self._mark()
        self._readout()
        self._request()

    def _readout(self):
        """With a ghost: the flight and the simulation side by side, and how they differ."""
        if self.scene is None or self.scene.ghost is None:
            return
        log = self.scene.playback.telemetry(0, self.time)
        sim = self.scene.ghost.telemetry(0, min(self.time, self.scene.ghost.end))

        def mach(value):
            return "" if value is None else f"  Mach {value:.2f}"

        both = log["mach"] is not None and sim["mach"] is not None
        self.ghost_line.configure(text=(
            f"Flight log {log['altitude']:,.0f} m  {log['speed']:,.0f} m/s{mach(log['mach'])}"
            f"     Simulation {sim['altitude']:,.0f} m  {sim['speed']:,.0f} m/s{mach(sim['mach'])}"
            f"     Difference {log['altitude'] - sim['altitude']:+,.0f} m  "
            f"{log['speed'] - sim['speed']:+,.0f} m/s"
            + (f"  Mach {log['mach'] - sim['mach']:+.2f}" if both else "")))

    def _mark(self):
        """Pick out in the list the last thing to have happened."""
        events = self.scene.animation.events
        latest = None
        for index, event in enumerate(events):
            if event["t"] <= self.time + 1e-6:
                latest = index
        if latest == self._marked:
            return
        if (latest is not None and self._marked is not None
                and events[latest]["t"] == events[self._marked]["t"]):
            return  # keep the one clicked of several at the same moment
        self._marked = latest
        if latest is None:
            self.events.tree.selection_set(())
        else:
            self.events.select(latest)

    def _event_picked(self, event=None):
        index = self.events.selected()
        if self.scene is None or index is None or index == self._marked:
            return
        self._marked = index
        self._move(self.scene.animation.events[index]["t"], mark=False)

    def _scrubbed(self, value):
        if self.scene is not None and not self._sliding:
            self._move(float(value))

    def restart(self):
        if self.scene is not None:
            self._move(self.scene.playback.start)

    def step(self, by):
        """To the next event, or the one before."""
        if self.scene is None:
            return
        playback = self.scene.playback
        self._move(playback.next_event(self.time) if by > 0
                   else playback.previous_event(self.time))

    # --- the keys, the cameras and the graphics ------------------------------

    def space(self, widget):
        if self.scene is not None and _class_of(widget) not in _KEEP_KEYS:
            self.toggle()

    def arrow(self, by, widget):
        if self.scene is not None and _class_of(widget) not in _KEEP_KEYS + ("TScale",
                                                                             "Treeview"):
            self.step(by)

    def _camera_picked(self, event=None):
        name, mode, body = self.cameras[self.camera_box.current()]
        self.camera = scene.View(mode=mode, body=self.camera.body if body is None else body)
        self._to_picture()
        self._request()

    def _to_picture(self):
        """After picking from a list, give the keys back to the picture."""
        self.camera_box.selection_clear()
        self.speed.selection_clear()
        if self.view is not None:
            self.view.focus_set()

    def _press(self, event):
        self.view.focus_set()
        self._from = event.x, event.y

    def _drag(self, event):
        dx, dy = event.x - self._from[0], event.y - self._from[1]
        self._from = event.x, event.y
        self.camera.turn = (self.camera.turn + 0.4 * dx) % 360
        self.camera.tilt = min(max(self.camera.tilt + 0.3 * dy, -80.0), 80.0)
        self._request()

    def _wheel(self, event):
        closer = event.num == 4 or event.delta > 0
        self.camera.zoom = min(max(self.camera.zoom * (1 / 1.15 if closer else 1.15), 0.08), 30.0)
        self._request()

    def reset_view(self, event=None):
        self.camera.turn = self.camera.tilt = 0.0
        self.camera.zoom = 1.0
        self._request()

    def _quality_picked(self):
        quality = self.quality.get()
        if quality == self.graphics["quality"]:
            return
        self.graphics["quality"], self._chosen = quality, True
        self._save_graphics()
        if self.scene is not None:  # smoothing is fixed when a drawing surface is made
            vehicle = (self.external[0] if self.external is not None
                       else self.report.replay().vehicle())
            self.scene = scene.Scene(self.scene.animation, vehicle,
                                     sides=12 if quality == "low" else 24,
                                     physics=quality == "high",
                                     ghost=self.scene.ghost_animation)
            self.bar = hud.Bar(self.scene)
            self._make_view()

    def _switched(self, key):
        self.graphics[key] = self.switches[key].get()
        self._save_graphics()
        if key in MAP_SWITCHES:
            self._ground()
        self._request()

    def _save_graphics(self):
        stored = dict(self.graphics)
        if not self._chosen:
            del stored["quality"]
        prefs.save(graphics=stored)

    def _destroyed(self, event):
        if event.widget is self:
            for name in ("_tick_after", "_frame_after", "_poll_after"):
                if getattr(self, name) is not None:
                    try:
                        self.after_cancel(getattr(self, name))
                    except tk.TclError:
                        pass
                    setattr(self, name, None)
            self.cancel()


def _class_of(widget):
    try:
        return widget.winfo_class()
    except (AttributeError, tk.TclError):  # a list's own window is given as a name
        return "Entry"
