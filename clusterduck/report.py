"""Charts, HTML report and CSV output."""

from __future__ import annotations

import base64
import csv
import html
import io
import math
import os
import pickle
import re
import uuid
import warnings
from dataclasses import dataclass

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import Circle, Polygon
from matplotlib.ticker import FuncFormatter, MultipleLocator

from . import chartdata, community_sites, parallel, replay, safety, siteimage
from .chartdata import (REGIMES, SUPERSONIC_MACH, TRANSONIC_MACH, ChartData, Face, Landing,
                        worst_run)
from .files import VIEWS, Layers, apply_view
from .flight import LANDING, STATUS
from .montecarlo import correlation, nominal_ignition
from .weather import describe, model_name, run_profiles

BLUE, ORANGE, AQUA, YELLOW = "#257de0", "#f47230", "#00b894", "#f2a600"
CATEGORICAL = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK, MUTED, GRID, AXIS, CRITICAL = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#dc3c3d"
AMBER = "#f2a600"
SPEED_SHADES = {"transonic": AMBER, "supersonic": CRITICAL}  # background colours by speed

plt.rcParams.update({
    "figure.facecolor": "white", "axes.facecolor": "white", "savefig.facecolor": "white",
    "font.family": "sans-serif", "font.sans-serif": ["Segoe UI", "Helvetica", "Arial", "DejaVu Sans"],
    "font.size": 9.5, "text.color": INK, "axes.labelcolor": MUTED, "axes.edgecolor": AXIS,
    "xtick.color": MUTED, "ytick.color": MUTED, "axes.grid": True, "grid.color": GRID,
    "grid.linewidth": 0.8, "axes.spines.top": False, "axes.spines.right": False,
    "axes.titlesize": 10.5, "axes.titleweight": "semibold", "axes.titlelocation": "left",
    "legend.frameon": False,
})


def _fraction_percent(value, _):
    return f"{value * 100:.0f} %"


def _bearing(value, _):
    return f"{value % 360:.0f}"


def _rail_shade(ax, data, spread=True):
    """Grey background while the launch rail is holding the rocket's attitude."""
    exits = data.random_exits()
    exits = exits[np.isfinite(exits)]
    if not len(exits):
        return
    if not spread:
        ax.axvspan(0, np.median(exits), color=INK, alpha=0.11, lw=0,
                   label="held by the rail (median run)")
        return
    early, late = np.percentile(exits, [5, 95])
    ax.axvspan(0, early, color=INK, alpha=0.11, lw=0, label="held by the rail")
    ax.axvspan(early, max(late, early), color=INK, alpha=0.045, lw=0,
               label="runs leaving the rail (5th to 95th percentile)")


def _spans(times, flags):
    """(start, end) of each stretch of time where flags holds."""
    edges = np.flatnonzero(np.diff(np.concatenate([[0], flags.astype(np.int8), [0]])))
    return [(times[i], times[min(j, len(times) - 1)]) for i, j in zip(edges[::2], edges[1::2])]


def _speed_shade(ax, data, t_end, layers, worst_only=False):
    """Amber background where the rocket is transonic and red where it is supersonic."""
    sel = data.times <= t_end
    for regime, color in SPEED_SHADES.items():
        if not getattr(layers, regime):
            continue
        some, half, worst = (getattr(data, f"{regime}_{kind}") for kind in ("some", "half", "worst"))
        if worst_only:
            kinds = ((worst, 0.17, f"{regime} (this run)"),)
        else:
            kinds = ((half, 0.17, f"{regime} (half the runs or more)"),
                     (some & ~half, 0.08, f"{regime} (some runs)"))
        for flags, alpha, label in kinds:
            for number, (start, end) in enumerate(_spans(data.times[sel], flags[sel])):
                ax.axvspan(start, end, color=color, alpha=alpha, lw=0,
                           label=label if not number else "_nolegend_")


def _band(ax, data, key, t_end, layers):
    """The spread over the random runs and the median, nominal and worst runs, as the layers ask.

    Returns the upper edge of the spread, for panels whose axis it caps: the 95th percentile
    while the min to max band is shown (so that narrowing the other band does not zoom in),
    else the top of the percentile band, and nothing when there is no band.
    """
    if layers.rail:
        _rail_shade(ax, data, layers.rail_spread)
    _speed_shade(ax, data, t_end, layers)
    sel = data.times <= t_end
    t = data.times[sel]
    low, high = layers.band_low, 100 - layers.band_low
    if layers.min_max:
        ax.fill_between(t, data.band(key, 0)[sel], data.band(key, 100)[sel], color=BLUE,
                        alpha=0.10, lw=0, label="all runs (min to max)")
    if layers.band:
        ax.fill_between(t, data.band(key, low)[sel], data.band(key, high)[sel], color=BLUE,
                        alpha=0.28, lw=0, label=f"{low}th to {high}th percentile")
    if layers.median:
        ax.plot(t, data.band(key, 50)[sel], color=BLUE, lw=1.8, label="median run")
    if layers.nominal:
        ax.plot(t, data.nominal[key][sel], color=ORANGE, lw=1.6, label="no scatter (nominal)")
    if layers.worst:
        ax.plot(t, data.worst[key][sel], color=AQUA, lw=1.4,
                label=f"worst run (#{data.worst_number})")
    ax.set_xlim(0, t_end)
    if layers.min_max:
        return data.band(key, 95)[sel]
    return data.band(key, high)[sel] if layers.band else np.empty(0)


def _robust_top(ax, values, floor=None):
    values = np.asarray(values)[np.isfinite(values)]
    if len(values):
        top = float(values.max()) * 1.25
        if floor is not None:
            top = max(top, floor)
        if top > 0:
            ax.set_ylim(top=top)


def _legend_top(fig, ax, y=1.0):
    handles, labels = ax.get_legend_handles_labels()
    if not handles:
        return
    columns = min(len(labels), 5 if len(labels) > 8 else 4)
    fig.legend(handles, labels, loc="upper center", ncol=columns, bbox_to_anchor=(0.5, y))


# --- figures -----------------------------------------------------------------

def figure_layout(vehicle):
    rocket = vehicle.rocket
    summary = vehicle.static_summary()
    fig, (side, rear) = plt.subplots(1, 2, figsize=(12, 4.2), gridspec_kw={"width_ratios": [2.6, 1]})
    for seg in rocket.segments:
        x = seg.x + seg.xs
        side.fill_between(x, seg.y - seg.rs, seg.y + seg.rs, color="#eef1f5", lw=0)
        side.plot(x, seg.y + seg.rs, color=INK, lw=0.9)
        side.plot(x, seg.y - seg.rs, color=INK, lw=0.9)
        for end, k in ((seg.x, 0), (seg.x + seg.length, -1)):
            side.plot([end, end], [seg.y - seg.rs[k], seg.y + seg.rs[k]], color=MUTED, lw=0.6)
    for fins in rocket.fins:
        for sign in (1, -1):
            pts = np.column_stack([fins.x_root + fins.points[:, 0],
                                   fins.y + sign * (fins.body_radius + fins.points[:, 1])])
            side.add_patch(Polygon(pts, closed=True, facecolor="#d5dbe3", edgecolor=INK, lw=0.9))
    for i in range(vehicle.n_motors):
        x1 = vehicle.x_nozzle[i]
        x0 = x1 - vehicle.motor_length[i]
        y, r = vehicle.y[i], vehicle.motor_radius[i]
        side.add_patch(Polygon([(x0, y - r), (x1, y - r), (x1, y + r), (x0, y + r)], closed=True,
                               facecolor=CATEGORICAL[i % 8], alpha=0.35, edgecolor=CATEGORICAL[i % 8]))
    for label, value, color, marker in (("CG at liftoff", summary["liftoff"]["cg"], INK, "o"),
                                        ("CG at burnout", summary["burnout"]["cg"], MUTED, "s"),
                                        ("CP (low angle)", summary["liftoff"]["cp"], CRITICAL, "D")):
        side.plot([value], [0], marker=marker, ms=9, color=color, ls="none", label=label, zorder=5)
    side.set_aspect("equal", adjustable="datalim")
    side.set_xlabel("distance from nose tip (m)")
    side.set_title("Rocket as read from the design (side view)")
    side.legend(loc="upper left", ncol=3)

    _draw_motor_face(rear, Face.of(vehicle), label=True)
    rear.set_title("Motor cluster (rear view)")
    fig.tight_layout()
    return fig


def _draw_motor_face(ax, face, label=False):
    ax.add_patch(Circle((0, 0), face.radius * 1000, fill=False, color=INK, lw=1))
    reach = face.radius
    for y, z, radius in (face.bodies if face.bodies is not None else ()):  # boosters and pods
        ax.add_patch(Circle((y * 1000, z * 1000), radius * 1000, fill=False, color=INK, lw=1))
        reach = max(reach, math.hypot(y, z) + radius)
    for i in range(face.n_motors):
        pos = (face.y[i] * 1000, face.z[i] * 1000)
        ax.add_patch(Circle(pos, face.motor_radius[i] * 1000, fill=True, facecolor="#f4f5f7",
                            edgecolor=MUTED, lw=0.9, zorder=1))
        if label:
            ax.annotate(f"{i + 1}", pos, ha="center", va="center", fontsize=11, color=INK, zorder=3)
    limit = max(reach, face.diameter / 2) * 1000 * 1.08
    ax.set_xlim(-limit, limit)
    ax.set_ylim(-limit, limit)
    ax.set_aspect("equal")
    ax.set_xlabel("y (mm)")
    ax.set_ylabel("z (mm)")


def figure_thrust(data, layers=Layers()):
    t_end = data.boost_end
    motors = layers.single_runs  # one run's motors are not median data
    fig, axes = plt.subplots(1, 2 if motors else 1, figsize=(12, 4.0), squeeze=False)
    axes = axes[0]
    _band(axes[0], data, "thrust", t_end, layers)
    if axes[0].get_legend_handles_labels()[0]:
        axes[0].legend(fontsize=8)
    axes[0].set_title("Total cluster thrust")
    axes[0].set_ylabel("thrust (N)")

    if motors:
        t = np.arange(len(data.motor_thrust)) * data.motor_dt
        _speed_shade(axes[1], data, t_end, layers, worst_only=True)
        for j in range(data.face.n_motors):
            failed = "" if data.motor_lit[j] else " (did not light)"
            axes[1].plot(t, data.motor_thrust[:, j], color=CATEGORICAL[j % 8], lw=1.3,
                         label=f"motor {j + 1}{failed}")
        axes[1].set_xlim(0, t_end)
        axes[1].set_title(f"Individual motors, worst run (#{data.worst_number})")
        axes[1].set_ylabel("thrust (N)")
        axes[1].legend(ncol=2)
    for ax in axes:
        ax.set_xlabel("time since first ignition (s)")
    fig.tight_layout()
    return fig


def figure_cot(data, layers=Layers()):
    worst = data.worst_number
    t_end = data.boost_end
    sel = data.times <= t_end
    fig = plt.figure(figsize=(12, 9.4))
    grid = fig.add_gridspec(3, 2, width_ratios=[1.25, 1], hspace=0.42, wspace=0.22, top=0.92)
    face = fig.add_subplot(grid[:, 0])
    _draw_motor_face(face, data.face)
    t = data.times[sel]
    exits = np.nan_to_num(data.exit_time, nan=np.inf)
    release = np.searchsorted(t, exits)  # first sample after leaving the rail
    paths = []
    if layers.single_runs:
        y, z, shown = data.path_y, data.path_z, release[data.path_runs]
        held = [np.column_stack([y[i, :k + 1], z[i, :k + 1]]) for i, k in enumerate(shown)]
        free = [np.column_stack([y[i, k:], z[i, k:]]) for i, k in enumerate(shown)]
        for lines, color in ((held, "#8a8a8a"), (free, BLUE)):
            face.add_collection(LineCollection(lines, colors=color, linewidths=0.7, alpha=0.22,
                                               zorder=2))
        face.plot([], [], color="#8a8a8a", lw=1.2, label="runs, held by the rail")
        face.plot([], [], color=BLUE, lw=1.2, label="runs, after release")
        cg_y, cg_z, whose = data.nominal["cg_y"][sel], data.nominal["cg_z"][sel], "nominal"
    else:
        leaving = np.searchsorted(t, np.median(exits[1:] if len(exits) > 1 else exits))
        if layers.median:
            paths.append((data.centres["cot_y"][sel], data.centres["cot_z"][sel], leaving,
                          BLUE, "median", 4))
        cg_y, cg_z, whose = data.centres["cg_y"][sel], data.centres["cg_z"][sel], "median"
    if layers.worst:
        paths.append((data.worst["cot_y"][sel], data.worst["cot_z"][sel], release[worst], AQUA,
                      f"worst run (#{worst})", 3))
    if layers.nominal:
        paths.append((data.nominal["cot_y"][sel], data.nominal["cot_z"][sel], release[0], ORANGE,
                      "nominal", 4))
    for path_y, path_z, k, color, label, z_order in paths:
        face.plot(path_y[:k + 1], path_z[:k + 1], color=color, lw=1.2, ls=":", zorder=z_order)
        face.plot(path_y[k:], path_z[k:], color=color, lw=1.5, zorder=z_order, label=label)
    face.plot(cg_y, cg_z, color=INK, marker="+", ms=12, mew=1.6, ls="none", zorder=5,
              label=f"CG, {whose}")
    face.set_title("Path of the centre of thrust (rear view)")
    face.legend(loc="upper center", bbox_to_anchor=(0.5, -0.09), ncol=2)

    panels = (("cot_offset", "Centre of thrust to CG, lateral distance", "mm"),
              ("moment", "Off-axis thrust moment about the CG", "N m"),
              ("trim", "Angle of attack that moment would trim to", "deg"))
    for row, (key, title, unit) in enumerate(panels):
        ax = fig.add_subplot(grid[row, 1])
        top = _band(ax, data, key, t_end, layers)
        ax.set_title(title)
        ax.set_ylabel(unit)
        ax.set_ylim(bottom=0)
        if key == "trim":
            _robust_top(ax, top, floor=data.aoa_limit)
            ax.set_xlabel("time since first ignition (s)")
        if row == 0:
            handles = ax.get_legend_handles_labels()
    if len(handles[0]) > 9:  # too tall to sit over the panels: use the room above the rear view
        fig.legend(*handles, loc="upper left", ncol=1, bbox_to_anchor=(0.1, 0.998), fontsize=8)
    elif handles[0]:
        fig.legend(*handles, loc="upper right", ncol=3, bbox_to_anchor=(0.94, 0.998), fontsize=8)
    return fig


def figure_snapshots(vehicle, study):
    burn = float(study.info["burn_end"][0])
    leave = float(np.nan_to_num(study.info["exit_time"][0], nan=0.25))
    times = [0.10, leave, leave + 0.15, 0.5 * burn, 0.97 * burn]
    times = sorted({round(min(max(v, 0.01), study.times[-1]), 2) for v in times})
    exits = np.nan_to_num(study.info["exit_time"][1:], nan=np.inf)
    fig, axes = plt.subplots(1, len(times), figsize=(2.6 * len(times), 3.3), squeeze=False)
    for ax, when in zip(axes[0], times):
        k = int(np.argmin(np.abs(study.times - when)))
        _draw_motor_face(ax, Face.of(vehicle))
        y, z = study.records["cot_y"][1:, k], study.records["cot_z"][1:, k]
        held = exits > study.times[k]
        ax.scatter(y[held], z[held], s=12, color="#8a8a8a", alpha=0.55, lw=0, zorder=2)
        ax.scatter(y[~held], z[~held], s=12, color=BLUE, alpha=0.45, lw=0, zorder=2)
        ax.scatter(study.records["cot_y"][0, k], study.records["cot_z"][0, k], s=45, color=ORANGE,
                   edgecolor="white", zorder=3)
        share = 100 * held.mean() if len(held) else 0
        ax.set_title(f"t = {study.times[k]:.2f} s  ({share:.0f} % on rail)", fontsize=9.5)
        if ax is not axes[0][0]:
            ax.set_ylabel("")
    fig.suptitle("Where the centre of thrust is at fixed instants "
                 "(grey: still held by the rail, blue: free, orange: nominal)",
                 x=0.01, ha="left", fontsize=10.5, fontweight="semibold")
    fig.tight_layout()
    return fig


def figure_flight(data, t_end, title, layers=Layers()):
    fig, axes = plt.subplots(4, 2, figsize=(12, 12.5), sharex=True)
    panels = (("aoa", "Angle of attack", "deg"), ("tilt", "Tilt of the rocket from vertical", "deg"),
              ("margin", "Static stability margin", "calibres"), ("zeta", "Pitch damping ratio", "-"),
              ("rate", "Pitch / yaw rate", "deg/s"), ("speed", "Airspeed", "m/s"),
              ("altitude", "Altitude", "m"), ("cp_x", "Centre of pressure from nose tip", "m"))
    for ax, (key, name, unit) in zip(axes.flat, panels):
        top = _band(ax, data, key, t_end, layers)
        ax.set_title(name)
        ax.set_ylabel(unit)
        # limit lines are only made invisible when switched off, so that the axes stay put
        if key == "aoa":
            ax.axhline(data.aoa_limit, color=CRITICAL, lw=1, ls="--", visible=layers.limits)
            ax.annotate(f"limit {data.aoa_limit:g} deg", (t_end, data.aoa_limit), ha="right",
                        va="bottom", color=CRITICAL, fontsize=8, visible=layers.limits)
            ax.set_ylim(bottom=0)
        if key == "margin":
            for level, text in ((1.0, "1 calibre"), (0.0, "neutral")):
                ax.axhline(level, color=CRITICAL, lw=1, ls="--" if level else "-",
                           visible=layers.limits)
                ax.annotate(text, (t_end, level), ha="right", va="bottom", color=CRITICAL,
                            fontsize=8, visible=layers.limits)
        if key == "zeta":
            _robust_top(ax, top)
            ax.set_ylim(bottom=0)
        if key == "cp_x":
            sel = data.times <= t_end
            if layers.single_runs:
                cg, whose = data.nominal["cg_x"][sel], "nominal"
            else:
                cg, whose = data.centres["cg_x"][sel], "median"
            ax.plot(data.times[sel], cg, color=INK, lw=1.2, ls=":")
            ax.annotate(f"dotted: CG ({whose})", (t_end, cg[np.isfinite(cg)][-1]),
                        xytext=(-2, -12), textcoords="offset points", ha="right",
                        color=MUTED, fontsize=8)
            ax.invert_yaxis()
    for ax in axes[-1]:
        ax.set_xlabel("time since first ignition (s)")
    three_rows = len(axes[0][0].get_legend_handles_labels()[1]) > 10  # of legend, above the panels
    fig.tight_layout(rect=(0, 0, 1, 0.925 if three_rows else 0.94))
    fig.suptitle(title, x=0.01, y=0.996, ha="left", fontsize=12, fontweight="semibold")
    _legend_top(fig, axes[0][0], y=0.98)
    return fig


def figure_distributions(study, view="all"):
    m = study.metrics
    items = (("max_aoa_boost", "Largest angle of attack during boost", "deg"),
             ("exit_speed", "Speed leaving the launch rail", "m/s"),
             ("min_margin", "Lowest static margin in flight", "calibres"),
             ("burnout_tilt", "Tilt from vertical at burnout", "deg"),
             ("apogee", "Apogee", "m"),
             ("drift", "Horizontal distance at apogee", "m"))
    fig, axes = plt.subplots(2, 3, figsize=(12, 6.4))
    for ax, (key, title, unit) in zip(axes.flat, items):
        values = m[key][1:]
        values = values[np.isfinite(values)]
        ax.set_title(title, fontsize=10)
        ax.set_xlabel(unit)
        ax.set_ylabel("runs")
        if not len(values):
            continue
        ax.hist(values, bins=30, color=BLUE, edgecolor="white", linewidth=0.8)
        if view == "median_only":
            ax.axvline(np.median(values), color=INK, lw=2, label="median")
        elif np.isfinite(m[key][0]):
            ax.axvline(m[key][0], color=ORANGE, lw=2, label="nominal")
        if view not in ("without_percentiles", "median_only"):
            low_is_bad = key in ("exit_speed", "min_margin", "apogee")
            q = 5 if low_is_bad else 95
            ax.axvline(np.percentile(values, q), color=INK, lw=1.2, ls="--",
                       label=f"{q}th percentile")
        if ax.get_legend_handles_labels()[0]:
            ax.legend(fontsize=8)
    fig.tight_layout()
    return fig


def figure_sensitivity(study):
    m = study.metrics
    mc = slice(1, None)
    inputs = (("ignition_spread", "ignition spread"), ("angular_impulse", "off-axis angular impulse"),
              ("release_cot_offset", "thrust offset at release"), ("failed_motors", "motors not lit"),
              ("impulse_imbalance", "impulse mismatch"), ("burn_imbalance", "burn-time mismatch"),
              ("wind_speed", "wind speed"))
    outputs = (("max_aoa_boost", "max AoA\n(boost)"), ("burnout_tilt", "tilt at\nburnout"),
               ("min_margin", "lowest\nmargin"), ("exit_speed", "rail exit\nspeed"),
               ("apogee", "apogee"), ("drift", "drift"))
    table = np.array([[correlation(m[i][mc], m[o][mc]) for o, _ in outputs] for i, _ in inputs])
    keep = np.isfinite(table).any(axis=1)
    table = table[keep]
    names = [label for (_, label), k in zip(inputs, keep) if k]

    fig = plt.figure(figsize=(12, 8.2))
    grid = fig.add_gridspec(2, 2, height_ratios=[1, 1.05], hspace=0.42, wspace=0.24)
    spread = m["ignition_spread"][mc] * 1000
    failed = m["failed_motors"][mc] > 0
    for col, (key, xdata, xlabel, ylabel, title) in enumerate((
            ("max_aoa_boost", spread, "time between first and last ignition (ms)", "deg",
             "Ignition spread vs largest angle of attack"),
            ("burnout_tilt", m["angular_impulse"][mc], "off-axis angular impulse after the rail (N m s)",
             "deg", "Off-axis twisting vs tilt at burnout"))):
        ax = fig.add_subplot(grid[0, col])
        y = m[key][mc]
        ax.scatter(xdata[~failed], y[~failed], s=16, color=BLUE, alpha=0.6, lw=0, label="all motors lit")
        if failed.any():
            ax.scatter(xdata[failed], y[failed], s=18, color=ORANGE, marker="^", alpha=0.75, lw=0,
                       label="a motor failed")
            ax.legend()
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.set_title(title)

    ax = fig.add_subplot(grid[1, :])
    ax.set_title("What drives what (rank correlation: -1 to +1)")
    ax.grid(False)
    if len(table):
        cmap = LinearSegmentedColormap.from_list("div", ["#257de0", "#efefef", "#ec4647"])
        ax.imshow(np.nan_to_num(table), cmap=cmap, vmin=-1, vmax=1, aspect="auto")
        for r in range(table.shape[0]):
            for c in range(table.shape[1]):
                value = table[r, c]
                ax.text(c, r, "-" if not np.isfinite(value) else f"{value:+.2f}", ha="center",
                        va="center", color=INK, fontsize=9)
        ax.set_xticks(range(len(outputs)), [label for _, label in outputs])
        ax.set_yticks(range(len(names)), names)
        for spine in ax.spines.values():
            spine.set_visible(False)
    return fig


def _device_label(vehicle, j):
    return vehicle.rocket.recovery[j].name


def _map_view(ax, east, north, floor=250.0):
    """Square limits around the points, at least floor m from the middle to an edge, so an
    aerial image shows the ground around a tight spread."""
    east, north = np.asarray(east, float), np.asarray(north, float)
    good = np.isfinite(east) & np.isfinite(north)
    east, north = np.append(east[good], 0.0), np.append(north[good], 0.0)
    mid = (east.min() + east.max()) / 2, (north.min() + north.max()) / 2
    half = max(floor, 0.55 * max(np.ptp(east), np.ptp(north)))
    ax.set_xlim(mid[0] - half, mid[0] + half)
    ax.set_ylim(mid[1] - half, mid[1] + half)


# share of landings inside the k-sigma ellipse of a two-dimensional normal spread: 1 - exp(-k^2 / 2)
SIGMA_SHARE = {k: 100 * (1 - math.exp(-k * k / 2)) for k in (1, 2)}
HEAT_BINS = 220  # cells across the wider side of a heatmap


def stage_colour(k):
    """The colour of stage k (0 the top) on the landing map."""
    return BLUE if k == 0 else CATEGORICAL[2 + (k - 1) % 5]


def sigma_ellipse(east, north, k):
    """(centre, width, height, angle in degrees) of the k-sigma ellipse of the points, from
    their covariance; None with fewer than three points or no spread."""
    if len(east) < 3:
        return None
    cov = np.cov(np.vstack([east, north]))
    if not np.isfinite(cov).all():
        return None
    values, vectors = np.linalg.eigh(cov)
    values = np.clip(values, 0.0, None)
    if values[1] <= 1e-6:
        return None
    angle = math.degrees(math.atan2(vectors[1, 1], vectors[0, 1]))
    return ((float(np.mean(east)), float(np.mean(north))), 2 * k * math.sqrt(values[1]),
            2 * k * math.sqrt(values[0]), angle)


def _ellipse_reach(shape):
    """How far an ellipse reaches east and north of its centre."""
    _, width, height, angle = shape
    a, b, t = width / 2, height / 2, math.radians(angle)
    return math.hypot(a * math.cos(t), b * math.sin(t)), math.hypot(a * math.sin(t), b * math.cos(t))


def _ellipse_top(shape):
    """The northernmost point of an ellipse."""
    (x, y), width, height, angle = shape
    a, b, t = width / 2, height / 2, math.radians(angle)
    reach = _ellipse_reach(shape)[1]
    if reach == 0:
        return x, y
    return x + (a * a - b * b) * math.sin(t) * math.cos(t) / reach, y + reach


def landing_density(east, north, extent, bins=HEAT_BINS):
    """How densely the points lie on a grid over extent (west, east, south, north), scaled so
    the densest cell is 1: the points counted in cells, then blurred by a normal kernel as wide
    as Scott's rule gives along each axis. Rows run south to north. None with fewer than
    three points."""
    if len(east) < 3:
        return None
    west, eastmost, south, northmost = extent
    span = max(eastmost - west, northmost - south)
    nx = max(int(round(bins * (eastmost - west) / span)), 8)
    ny = max(int(round(bins * (northmost - south) / span)), 8)
    counts, _, _ = np.histogram2d(north, east, bins=(ny, nx),
                                  range=((south, northmost), (west, eastmost)))
    factor = len(east) ** (-1 / 6)  # Scott's rule in two dimensions
    for axis, (values, cells, size) in enumerate(((north, ny, northmost - south),
                                                  (east, nx, eastmost - west))):
        width = max(factor * float(np.std(values)), span / 120) * cells / size  # in cells
        half = int(min(math.ceil(3 * width), cells))
        kernel = np.exp(-0.5 * (np.arange(-half, half + 1) / width) ** 2)
        counts = np.apply_along_axis(np.convolve, axis, counts, kernel / kernel.sum(), "same")
    top = counts.max()
    return counts / top if top > 0 else None


# light where few runs land, through orange and red, to a deep crimson where most do: the colour
# itself says how concentrated the landings are, on a photograph as on a plain map
HEAT_COLOURS = LinearSegmentedColormap.from_list(
    "landing concentration", ["#fff4b8", "#fdd36a", "#f9a03f", "#f47230", "#dc3c3d", "#9e1f4f",
                              "#5c1050"])
HEAT_LEVELS = np.linspace(0.1, 1.0, 10)  # bands of a tenth of the densest spot each


def figure_landing_map(source, image=None, labels=(), sigma=True):
    """Where each run came down, with the apogee positions faint behind. Over a club pad's
    aerial image when the site has one (image: a siteimage.PadImage, or None to look it up).
    source is a chartdata.Landing, or a study, with labels naming the stages that separate
    from the second. sigma draws each stage's 1 and 2 sigma areas. Where the runs came down
    most often is a chart of its own: figure_landing_heatmap."""
    landing = source if isinstance(source, Landing) else Landing.of(source, labels)
    if image is None:
        image = siteimage.load(landing.site_tuple)
    fig, ax = plt.subplots(figsize=(6.4, 6.6))
    edge = dict(edgecolor="white", linewidths=0.4) if image else dict(lw=0)
    kind, east, north = landing.kind, landing.east, landing.north
    runs = np.arange(len(kind)) > 0
    tops = runs & np.isfinite(landing.apogee_east)
    ax.scatter(landing.apogee_east[tops], landing.apogee_north[tops], s=10,
               color="#e9e9e9" if image else AXIS, label="apogee positions", zorder=1,
               **(dict(edgecolor=INK, linewidths=0.3) if image else dict(lw=0)))
    top = f"{landing.names[0]} " if landing.names[0] else ""
    under = runs & (kind == 1)
    ax.scatter(east[under], north[under], s=18, color=BLUE, alpha=0.8 if image else 0.6,
               label=f"{top}landed under recovery", zorder=1, **edge)
    bare = runs & (kind == 2)
    if bare.any():
        ax.scatter(east[bare], north[bare], s=26, color=CRITICAL, marker="^", alpha=0.8,
                   label=f"{top}landed without recovery", zorder=1, **edge)
    dropped = []
    for k in range(landing.drop_east.shape[1]):
        d_east, d_north = landing.drop_east[runs, k], landing.drop_north[runs, k]
        ax.scatter(d_east, d_north, s=22, color=stage_colour(k + 1), marker="s", alpha=0.8,
                   label=f"{landing.names[k + 1]} that separated", zorder=1, **edge)
        dropped.append((d_east, d_north))
    if kind[0] in (1, 2):
        ax.scatter(east[0], north[0], s=80, color=ORANGE, edgecolor="white", label="nominal",
                   zorder=3)
    if image:
        ax.scatter(0, 0, s=110, marker="+", color="white", linewidths=4, zorder=3)
    ax.scatter(0, 0, s=90, marker="+", color=INK, linewidths=2, label="launch pad", zorder=3)

    shapes = _sigma_areas(ax, landing, image) if sigma else []
    reach_east = [c[0] + s * r[0] for (c, *_), r in
                  ((shape, _ellipse_reach(shape)) for shape, *_ in shapes) for s in (-1, 1)]
    reach_north = [c[1] + s * r[1] for (c, *_), r in
                   ((shape, _ellipse_reach(shape)) for shape, *_ in shapes) for s in (-1, 1)]
    shown_east = np.concatenate([east[runs & (kind != 0)], landing.apogee_east[tops],
                                 reach_east] + [d[0] for d in dropped])
    shown_north = np.concatenate([north[runs & (kind != 0)], landing.apogee_north[tops],
                                  reach_north] + [d[1] for d in dropped])
    ax.set_aspect("equal", adjustable="box" if image else "datalim")  # an image sets the limits
    ax.set_xlabel("east of pad (m)")
    ax.set_ylabel("north of pad (m)")
    ax.set_title(f"Landing positions at {image.name}" if image else "Landing positions")
    if image:
        _map_view(ax, shown_east, shown_north)
    handles, names = ax.get_legend_handles_labels()
    for _, level, k in sorted(shapes, key=lambda s: (s[2], s[1])):
        handles.append(_sigma_handle(stage_colour(k), level))
        name = landing.names[k]
        names.append(f"{name + ' ' if name else ''}{level}σ area "
                     f"(≈{SIGMA_SHARE[level]:.0f} % of landings)")
    if image:
        ax.imshow(image.pixels, extent=image.extent, origin="upper", zorder=0,
                  interpolation="antialiased")
        ax.grid(color="white", alpha=0.25)
        ax.set_axisbelow(False)
        for line in ax.get_xgridlines() + ax.get_ygridlines():
            line.set_zorder(0.5)
        ax.text(0.995, 0.005, image.credit, transform=ax.transAxes, ha="right", va="bottom",
                fontsize=6, color="white", alpha=0.9, zorder=4)
    ax.legend(handles, names, loc="upper center", bbox_to_anchor=(0.5, -0.11), ncol=2,
              fontsize=8)
    fig.tight_layout()
    return fig


def _sigma_handle(colour, level):
    from matplotlib.patches import Patch

    return Patch(facecolor=matplotlib.colors.to_rgba(colour, 0.25 if level == 1 else 0.12),
                 edgecolor=colour, linestyle="-" if level == 1 else "--", lw=1.2)


def _sigma_areas(ax, landing, image):
    """Every stage's 2 sigma area, then every stage's 1 sigma area, so that no smaller area is
    hidden under a larger one. Fills go under the points and outlines over them: solid for 1
    sigma, dashed for 2. A rocket with stages names each at the top of its 2 sigma area. Returns (shape, level, stage) of those drawn."""
    from matplotlib import patheffects
    from matplotlib.patches import Ellipse

    halo = [patheffects.withStroke(linewidth=2.5, foreground="white")]
    drawn = []
    for level in (2, 1):
        for k in range(len(landing.names)):
            shape = sigma_ellipse(*landing.stage(k), level)
            if shape is None:
                continue
            colour, (centre, width, height, angle) = stage_colour(k), shape
            fill = (0.12 if level == 2 else 0.25) * (0.75 if image else 1.0)
            ax.add_patch(Ellipse(centre, width, height, angle=angle, facecolor=colour,
                                 alpha=fill, lw=0, zorder=0.8 if level == 2 else 0.85))
            style = "--" if level == 2 else "-"
            if image:  # a white edge, dashed alike, keeps the outline clear over the photograph
                # dashes grow with the line's width, so the wider edge has shorter ones
                dashes = [d * 1.4 / 3.0 for d in plt.rcParams["lines.dashed_pattern"]]
                ax.add_patch(Ellipse(centre, width, height, angle=angle, fill=False,
                                     edgecolor="white", lw=3.0, alpha=0.8, zorder=2.4,
                                     linestyle=(0, dashes) if level == 2 else "-",
                                     capstyle="butt"))
            ax.add_patch(Ellipse(centre, width, height, angle=angle, fill=False,
                                 edgecolor=colour, lw=1.4, zorder=2.5, linestyle=style,
                                 capstyle="butt"))
            if level == 2 and landing.names[k]:  # one name for each stage, at its outer area
                x, y = _ellipse_top(shape)
                ax.text(x, y, str(landing.names[k]), color=colour, fontsize=8,
                        fontweight="semibold", ha="center", va="bottom", zorder=4,
                        clip_on=True, path_effects=halo)
            drawn.append((shape, level, k))
    return drawn


def figure_landing_heatmap(source, stage=0, image=None, labels=()):
    """How concentrated stage `stage`'s landings are (0 the top), on a chart of its own so no
    marker hides it: graded bands, each a tenth of the densest spot, coloured from light
    yellow where few runs came down to deep crimson where most did, with a scale beside it.
    Over the club pad's aerial image when the site has one, as figure_landing_map."""
    landing = source if isinstance(source, Landing) else Landing.of(source, labels)
    if image is None:
        image = siteimage.load(landing.site_tuple)
    stage = stage if 0 <= stage < len(landing.names) else 0
    name = str(landing.names[stage])
    fig, ax = plt.subplots(figsize=(6.4, 6.6))
    east, north = landing.stage(stage)
    if image:
        _map_view(ax, east, north)
        west, eastmost = ax.get_xlim()
        south, northmost = ax.get_ylim()
    else:  # a square around the landings and the pad, with a margin
        xs, ys = np.append(east, 0.0), np.append(north, 0.0)
        half = 0.62 * max(np.ptp(xs), np.ptp(ys), 80.0)
        mid = (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2
        west, eastmost, south, northmost = mid[0] - half, mid[0] + half, mid[1] - half, mid[1] + half
    density = landing_density(east, north, (west, eastmost, south, northmost))
    whose = f"{name} " if name else ""
    if density is None:
        ax.text(0.5, 0.5, f"{name or 'The rocket'} landed in too few runs for a heatmap",
                transform=ax.transAxes, ha="center", va="center", fontsize=9, color=MUTED,
                zorder=4, bbox=dict(facecolor="white", edgecolor="none", alpha=0.85))
    else:
        ny, nx = density.shape
        grid_east = west + (np.arange(nx) + 0.5) * (eastmost - west) / nx
        grid_north = south + (np.arange(ny) + 0.5) * (northmost - south) / ny
        bands = ax.contourf(grid_east, grid_north, density, levels=HEAT_LEVELS, cmap=HEAT_COLOURS,
                            vmin=HEAT_LEVELS[0], vmax=1.0, alpha=0.78 if image else 1.0,
                            zorder=1, extend="neither")
        ax.contour(grid_east, grid_north, density, levels=HEAT_LEVELS,
                   colors="white" if image else INK, linewidths=0.4,
                   alpha=0.6 if image else 0.25, zorder=1.1)
        scale = fig.colorbar(bands, ax=ax, fraction=0.046, pad=0.03,
                             ticks=HEAT_LEVELS, format=FuncFormatter(_fraction_percent))
        scale.set_label("landing concentration (share of the densest spot)")
        scale.outline.set_visible(False)
        scale.ax.tick_params(labelsize=8)
    nominal = ((landing.east[0], landing.north[0]) if stage == 0 and landing.kind[0] in (1, 2) else
               (landing.drop_east[0, stage - 1], landing.drop_north[0, stage - 1]) if stage > 0
               else (np.nan, np.nan))
    if np.isfinite(nominal).all():
        ax.scatter(*nominal, s=70, color=BLUE, edgecolor="white", linewidths=1.2,
                   label=f"{whose}nominal landing", zorder=3)
    if image:
        ax.scatter(0, 0, s=110, marker="+", color="white", linewidths=4, zorder=3)
    ax.scatter(0, 0, s=90, marker="+", color=INK, linewidths=2, label="launch pad", zorder=3)
    ax.set_xlim(west, eastmost)
    ax.set_ylim(south, northmost)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlabel("east of pad (m)")
    ax.set_ylabel("north of pad (m)")
    ax.set_title((f"{name} landing concentration" if name else "Landing concentration")
                 + (f" at {image.name}" if image else ""))
    if image:
        ax.imshow(image.pixels, extent=image.extent, origin="upper", zorder=0,
                  interpolation="antialiased")
        ax.set_xlim(west, eastmost)  # imshow would have widened them to the whole image
        ax.set_ylim(south, northmost)
        ax.grid(color="white", alpha=0.25)
        ax.text(0.995, 0.005, image.credit, transform=ax.transAxes, ha="right", va="bottom",
                fontsize=6, color="white", alpha=0.9, zorder=4)
    ax.set_axisbelow(True)  # the grid over the photograph but under the bands
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.11), ncol=2, fontsize=8)
    fig.tight_layout()
    return fig


def figure_descent(vehicle, study):
    """Altitude and descent rate over the whole flight: median, 5th-95th percentile band and
    the nominal run, with the nominal run's deployments marked."""
    t, track = study.track_times, study.track
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.6))
    for ax, key, sign, title, unit in ((axes[0], "altitude", 1, "Altitude above the pad", "m"),
                                       (axes[1], "vz", -1, "Descent rate", "m/s, downwards")):
        values = sign * track[key][1:]
        flying = np.isfinite(values).sum(axis=0) >= max(3, values.shape[0] // 20)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            low, mid, high = np.nanpercentile(np.where(flying, values, np.nan), (5, 50, 95), axis=0)
        ax.fill_between(t, low, high, where=flying, color=BLUE, alpha=0.18, lw=0,
                        label="5th-95th percentile")
        ax.plot(t, np.where(flying, mid, np.nan), color=BLUE, lw=1.6, label="median")
        ax.plot(t, sign * track[key][0], color=ORANGE, lw=1.2, label="nominal")
        if key == "vz":  # the climb is left off: only the way down
            shown = np.where(flying, high, np.nan)
            top = np.nanmax(shown) if np.isfinite(shown).any() else np.nan  # nanmax of nothing warns
            ax.set_ylim(0, max(float(top), 1.0) * 1.1 if np.isfinite(top) else 10.0)
        ax.set_title(title)
        ax.set_ylabel(unit)
        ax.set_xlabel("time since first ignition (s)")
    for j, when in enumerate(study.info["deploy_time"][0]):
        if np.isfinite(when):
            for ax in axes:
                ax.axvline(when, color=MUTED, lw=0.8, ls=":")
            axes[0].annotate(_device_label(vehicle, j), (when, axes[0].get_ylim()[1]),
                             xytext=(3, -12 - 11 * j), textcoords="offset points", fontsize=8,
                             color=MUTED)
    axes[0].legend(loc="upper right")
    fig.tight_layout()
    return fig


def figure_ejection(vehicle, study):
    """How the moment the ejection charge fires sets the speed at deployment."""
    m, info = study.metrics, study.info
    ejection = [j for j, d in enumerate(vehicle.rocket.recovery) if d.deploy_event == "ejection"]
    speed = np.fmax.reduce(info["deploy_speed"][:, ejection], axis=1)
    early = m["eject_vz"]
    fig, ax = plt.subplots(figsize=(7.2, 4.8))
    runs = np.arange(len(speed)) > 0
    ax.scatter(early[runs], speed[runs], s=16, color=BLUE, alpha=0.6, lw=0, label="runs")
    if np.isfinite(speed[0]):
        ax.scatter(early[0], speed[0], s=70, color=ORANGE, edgecolor="white", label="nominal",
                   zorder=3)
    limit = vehicle.rocket.recovery_speed_warning
    ax.axhline(limit, color=CRITICAL, lw=1, ls="--", label=f"OpenRocket's warning, {limit:g} m/s")
    ax.axvline(0, color=AXIS, lw=1)
    ax.set_xlabel("vertical speed when the ejection charge fires (m/s; positive: still climbing)")
    ax.set_ylabel("speed at deployment (m/s)")
    ax.set_title("Ejection timing vs deployment speed")
    ax.invert_xaxis()  # early charges on the left, late ones on the right
    ax.legend()
    fig.tight_layout()
    return fig


def recovery_rows(vehicle):
    """Each recovery device: name, kind, area, drag coefficient, when it deploys."""
    rows = []
    for device in vehicle.rocket.recovery:
        when = {"ejection": "at the ejection charge", "apogee": "at apogee",
                "altitude": f"descending through {device.deploy_altitude:g} m",
                "launch": "at launch", "lowerstageseparation": "when the stage below separates",
                "never": "never"}[device.deploy_event]
        if device.deploy_delay > 0 and device.deploy_event != "never":
            when += f", then {device.deploy_delay:g} s"
        rows.append((device.name, device.kind, f"{device.area:.3f} m2",
                     f"{device.cd:.2f}" + (" (auto)" if device.cd_auto else ""), when))
    return rows


def _ejection_rows(vehicle):
    """The rated ejection delay of each motor."""
    return [(str(i + 1), curve.designation,
             "plugged" if slot.ejection_delay is None else f"{slot.ejection_delay:g} s")
            for i, (slot, curve) in enumerate(zip(vehicle.rocket.slots, vehicle.curves))]


def deployment_rows(vehicle, study):
    """What each device did over the runs."""
    m = study.metrics
    rows = []

    def pct(key, q):
        v = m[key][1:]
        v = v[np.isfinite(v)]
        return float(np.percentile(v, q)) if len(v) else math.nan

    for j, device in enumerate(vehicle.rocket.recovery):
        k = j + 1
        opened = np.isfinite(m[f"deploy_time_{k}"][1:])
        rows.append((device.name, f"{100 * opened.mean():.0f} %",
                     f"{pct(f'deploy_time_{k}', 50):.1f}", f"{pct(f'deploy_altitude_{k}', 50):.0f}",
                     f"{pct(f'deploy_speed_{k}', 50):.1f} / {pct(f'deploy_speed_{k}', 95):.1f}",
                     f"{pct(f'descent_rate_{k}', 50):.1f}", f"{m[f'descent_rate_{k}'][0]:.1f}"))
    return rows


def openrocket_rows(vehicle, study):
    """OpenRocket's saved simulation beside ClusterDuck's nominal run."""
    saved, m, info = vehicle.rocket.saved_flight, study.metrics, study.info
    if not saved:
        return []
    rows = []

    def add(label, theirs, ours, unit, digits):
        if theirs is None or ours is None or not np.isfinite(ours):
            return
        rows.append((label, f"{theirs:.{digits}f} {unit}", f"{ours:.{digits}f} {unit}",
                     f"{ours - theirs:+.{digits}f} {unit}"))

    add("Apogee", saved.get("maxaltitude"), m["apogee"][0], "m", 0)
    add("Time to apogee", saved.get("timetoapogee"), info["apogee_time"][0], "s", 1)
    charges = [time for kind, time, _ in saved["events"] if kind == "ejectioncharge"]
    if charges:
        add("Ejection charge", charges[0], m["eject_time"][0], "s", 1)
    names = [d.name for d in vehicle.rocket.recovery]
    for kind, time, source in saved["events"]:
        if kind == "recoverydevicedeployment" and source in names:
            j = names.index(source)
            add(f"{source} opens", time, info["deploy_time"][0, j], "s", 1)
    add("Ground hit", saved.get("flighttime"), m["landing_time"][0], "s", 1)
    if saved.get("landing_east") is not None and saved.get("landing_north") is not None:
        add("Landing distance from pad", math.hypot(saved["landing_east"], saved["landing_north"]),
            m["landing_distance"][0], "m", 0)
    return rows


def figure_apogee_map(study):
    fig, ax = plt.subplots(figsize=(6.4, 5.6))
    east, north = study.info["end_east"], study.info["end_north"]
    good = np.isin(study.info["status"], (1, 2))
    mc = good.copy()
    mc[0] = False
    ax.scatter(east[mc], north[mc], s=18, color=BLUE, alpha=0.55, lw=0, label="Monte Carlo runs")
    if good[0]:
        ax.scatter(east[0], north[0], s=80, color=ORANGE, edgecolor="white", label="nominal", zorder=3)
    ax.scatter(0, 0, s=90, marker="+", color=INK, linewidths=2, label="launch pad")
    ax.set_aspect("equal", adjustable="datalim")
    ax.set_xlabel("east of pad (m)")
    ax.set_ylabel("north of pad (m)")
    ax.set_title("Position under apogee")
    ax.legend()
    fig.tight_layout()
    return fig


def _spread_rows(ax, labels, series, unit, title, view="all"):
    for row, values in enumerate(series):
        values = values[np.isfinite(values)]
        if not len(values):
            continue
        p5, p25, p50, p75, p95 = np.percentile(values, [5, 25, 50, 75, 95])
        if view != "median_only":
            ax.barh(row, p75 - p25, left=p25, height=0.44, color=BLUE, alpha=0.35)
        ax.plot([p50, p50], [row - 0.22, row + 0.22], color=BLUE, lw=2.5)
        if view not in ("without_percentiles", "median_only"):
            ax.plot([p5, p95], [row, row], color=BLUE, lw=1.5)
            label = f"p95 {p95:.0f}" if abs(p95) >= 1000 else f"p95 {p95:.3g}"  # not 1.66e+03
            ax.annotate(label, (p95, row), xytext=(4, 6), textcoords="offset points",
                        fontsize=8, color=MUTED)
    ax.set_yticks(range(len(labels)), labels)
    ax.set_ylim(len(labels) - 0.5, -0.5)
    ax.set_title(title, fontsize=10)
    ax.set_xlabel(unit)
    ax.use_sticky_edges = False  # else the lowest bar is drawn flush against the edge
    ax.margins(x=0.14)


def figure_breakdown(study, variants, view="all"):
    cases = [(label, other) for label, other in variants] + [("Everything together", study)]
    labels = [c[0] for c in cases]
    items = (("max_aoa_boost", "Largest angle of attack in boost", "deg"),
             ("release_cot_offset", "Thrust offset from CG, first 0.5 s off the rail", "mm"),
             ("peak_moment", "Largest off-axis thrust moment after release", "N m"),
             ("exit_speed", "Speed leaving the rail", "m/s"),
             ("burnout_tilt", "Tilt at burnout", "deg"), ("apogee", "Apogee", "m"))
    fig, axes = plt.subplots(3, 2, figsize=(12, 2.4 + 1.8 * len(cases)), sharey=True)
    for ax, (key, title, unit) in zip(axes.flat, items):
        _spread_rows(ax, labels, [c[1].metrics[key][1:] for c in cases], unit, title, view)
    what = {"without_percentiles": "bar: middle half, tick: median", "median_only": "tick: median"}
    fig.suptitle("Which source of scatter matters "
                 f"({what.get(view, 'bar: middle half, line: 5th to 95th percentile')})",
                 x=0.01, ha="left", fontsize=10.5, fontweight="semibold")
    fig.tight_layout()
    return fig


def figure_sweep(study, results, view="all"):
    sigma = np.array([r[0] for r in results]) * 1000
    curves = [(50, BLUE, "median")]
    if view not in ("without_percentiles", "median_only"):
        curves.append((95, ORANGE, "95th percentile"))
    items = (("max_aoa_boost", "Largest angle of attack in boost", "deg"),
             ("burnout_tilt", "Tilt at burnout", "deg"),
             ("peak_moment", "Largest thrust moment off the rail", "N m"))
    fig, axes = plt.subplots(1, 4, figsize=(13, 3.7))
    for ax, (key, title, unit) in zip(axes, items):
        for q, color, label in curves:
            values = []
            for _, run in results:
                v = run.metrics[key][1:]
                v = v[np.isfinite(v)]
                values.append(np.percentile(v, q) if len(v) else np.nan)
            ax.plot(sigma, values, color=color, lw=2, marker="o", ms=6, label=label)
        ax.set_title(title, fontsize=10)
        ax.set_ylabel(unit)
        ax.set_ylim(bottom=0)
    share = [100 * unacceptable(run)[1:].mean() for _, run in results]
    axes[3].plot(sigma, share, color=BLUE, lw=2, marker="o", ms=6)
    axes[3].set_title("Runs over the limit or failed", fontsize=10)
    axes[3].set_ylabel("%")
    axes[3].set_ylim(bottom=0)
    for ax in axes:
        ax.set_xlabel("ignition scatter (ms)")
    axes[0].legend()
    fig.tight_layout()
    return fig


def figure_worst(data, layers=Layers()):
    worst = data.worst_number
    t_end = data.boost_end
    sel = data.times <= t_end
    t = data.times[sel]
    run = {key: values[sel] for key, values in data.worst.items()}
    fig, axes = plt.subplots(2, 2, figsize=(12, 6.6), sharex=True)
    for key, color, label in (("cot_y", BLUE, "centre of thrust y"), ("cot_z", ORANGE, "centre of thrust z")):
        axes[0][0].plot(t, run[key], color=color, lw=1.4, label=label)
    axes[0][0].set_title("Centre of thrust")
    axes[0][0].set_ylabel("mm")
    axes[0][1].plot(t, run["moment_y"], color=BLUE, lw=1.4, label="about body y")
    axes[0][1].plot(t, run["moment_z"], color=ORANGE, lw=1.4, label="about body z")
    axes[0][1].set_title("Thrust moment about the CG")
    axes[0][1].set_ylabel("N m")
    axes[1][0].plot(t, run["aoa"], color=BLUE, lw=1.6, label="angle of attack")
    axes[1][0].plot(t, run["trim"], color=ORANGE, lw=1.2, label="thrust-driven trim angle")
    _robust_top(axes[1][0], run["aoa"], floor=data.aoa_limit)
    axes[1][0].set_ylim(bottom=0)
    axes[1][0].set_title("Angle of attack")
    axes[1][0].set_ylabel("deg")
    axes[1][1].plot(t, run["margin"], color=BLUE, lw=1.6, label="this run")
    axes[1][1].plot(t, data.nominal["margin"][sel], color=ORANGE, lw=1.2, label="nominal")
    axes[1][1].set_title("Static margin")
    axes[1][1].set_ylabel("calibres")
    leave = data.exit_time[worst]
    for ax in axes.flat:
        if layers.rail and np.isfinite(leave):
            ax.axvspan(0, leave, color=INK, alpha=0.11, lw=0, label="held by the rail")
        _speed_shade(ax, data, t_end, layers, worst_only=True)
        ax.legend(fontsize=8)
        ax.set_xlim(0, t_end)
    for ax in axes[1]:
        ax.set_xlabel("time since first ignition (s)")
    fig.tight_layout()
    return fig


# --- the weather flown --------------------------------------------------------

def _unwrapped(degrees):
    """A line of compass bearings without jumps at north; gaps (calm air) stay gaps."""
    out = np.array(degrees, float)
    known = np.isfinite(out)
    out[known] = np.unwrap(out[known], period=360)
    return out


def _bearing_lines(nominal, runs):
    """The nominal run's bearing and the 5th, 50th and 95th percentile over runs (heights, runs),
    in degrees that carry on past north instead of jumping."""
    angle = np.radians(runs)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # a height that is calm in every run
        centre = np.degrees(np.arctan2(np.nanmean(np.sin(angle), axis=1),
                                       np.nanmean(np.cos(angle), axis=1)))
        away = (runs - centre[:, None] + 180) % 360 - 180
        low, middle, high = np.nanpercentile(away, [5, 50, 95], axis=1)
    median = _unwrapped(centre + middle)
    known = median[np.isfinite(median)]
    if known.size:  # start between 0 and 360
        median -= 360 * np.floor(known[0] / 360)
    nominal = _unwrapped(nominal)
    gap = nominal - median
    if np.isfinite(gap).any():  # draw both on the same turn of the compass
        nominal -= 360 * np.round(np.nanmedian(gap) / 360)
    return nominal, np.stack([median + low - middle, median, median + high - middle])


@dataclass
class WeatherSpread:
    """What the weather chart is drawn from."""

    heights: np.ndarray  # m above the site
    lines: dict          # "speed", "direction", "temperature" -> (nominal, (p5, median, p95))
    apogee: float | None  # median over the random runs, m

    @classmethod
    def of(cls, study):
        s = study.settings
        apogee = study.metrics["apogee"]
        reached = apogee[np.isfinite(apogee)]
        top = max(1.1 * float(reached.max()), 50.0) if reached.size else 50.0
        heights = np.linspace(0.0, top, 241)
        if s.weather.name == "multilayer":  # keep the corners at the levels sharp
            ground = s.altitude if s.weather.altitude_ref == "msl" else 0.0
            corners = np.array([level.altitude - ground for level in s.weather.levels])
            heights = np.union1d(heights, corners[(corners > 0) & (corners < top)])
        speed, bearing, temperature = run_profiles(s, study.inputs, heights)
        random = slice(1, None) if speed.shape[1] > 1 else slice(None)

        def spread(values):
            return values[:, 0], np.percentile(values[:, random], [5, 50, 95], axis=1)

        flights = apogee[random][np.isfinite(apogee[random])]
        return cls(heights, {"speed": spread(speed),
                             "direction": _bearing_lines(bearing[:, 0], bearing[:, random]),
                             "temperature": spread(temperature - 273.15)},
                   float(np.median(flights)) if flights.size else None)

    @property
    def varies(self):
        """Whether the random runs differ in their mean weather at all."""
        return any(np.nanmax(np.abs(np.nan_to_num(band[2] - band[0]))) > 1e-6
                   for _, band in self.lines.values())

    def explanation(self):
        text = ("The wind and air temperature over height above the launch site: the nominal run, "
                "the median over the random runs and their 5th to 95th percentile. These are the "
                "mean values; gusts are left out. Direction is where the wind blows from. The "
                "horizontal dashed line is the median apogee.")
        if not self.varies:
            text += (" Every random run flies the same mean weather here, so there is no spread; "
                     "wind speed or direction scatter, or an ensemble, gives one.")
        return text


def figure_weather(spread, view="all"):
    fig, axes = plt.subplots(1, 3, figsize=(12, 4.8), sharey=True)
    panels = (("speed", "Wind speed", "m/s"),
              ("direction", "Wind direction (blowing from)", "deg (0 N, 90 E, 180 S, 270 W)"),
              ("temperature", "Air temperature", "deg C"))
    for ax, (key, title, unit) in zip(axes, panels):
        nominal, (low, median, high) = spread.lines[key]
        drawn = [median]
        if view == "all" and spread.varies:
            ax.fill_betweenx(spread.heights, low, high, color=BLUE, alpha=0.28, lw=0,
                             label="5th to 95th percentile")
            drawn += [low, high]
        ax.plot(median, spread.heights, color=BLUE, lw=2.6, label="median run")
        if view != "median_only":  # dashed, so that the median shows where the two coincide
            ax.plot(nominal, spread.heights, color=ORANGE, lw=1.6, ls=(0, (5, 3)),
                    label="no scatter (nominal)")
            drawn.append(nominal)
        if spread.apogee is not None:
            ax.axhline(spread.apogee, color=INK, lw=1, ls="--",
                       label=f"median apogee ({spread.apogee:.0f} m)")
        ax.set_title(title)
        ax.set_xlabel(unit)
        values = np.concatenate(drawn)
        values = values[np.isfinite(values)]
        if not values.size:
            ax.text(0.5, 0.5, "calm: no direction", transform=ax.transAxes, ha="center",
                    color=MUTED)
            ax.set_xticks([])
            continue
        if key == "speed":  # a calm line is kept clear of the axis it would hide behind
            ax.set_xlim(0 if values.max() > 0 else -0.05, max(1.1 * values.max(), 1.0))
        else:  # never zoom in so far that a steady value looks like a swing
            middle = (values.min() + values.max()) / 2
            half = max(0.56 * (values.max() - values.min()), 20.0 if key == "direction" else 2.0)
            ax.set_xlim(middle - half, middle + half)
        if key == "direction":
            step = next((s for s in (10, 15, 30, 45, 90) if 2 * half / s <= 6), 180)
            ax.xaxis.set_major_locator(MultipleLocator(step))
            ax.xaxis.set_major_formatter(FuncFormatter(_bearing))
    axes[0].set_ylim(0, spread.heights[-1])
    axes[0].set_ylabel("height above the launch site (m)")
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    _legend_top(fig, axes[0])
    return fig


def draw_time_chart(name, data, layers=Layers()):
    """One of the charts over time (a key of files.CONTROLS), showing what the layers ask for."""
    if name == "thrust":
        return figure_thrust(data, layers)
    if name == "centre_of_thrust":
        return figure_cot(data, layers)
    if name == "flight_boost":
        return figure_flight(data, data.boost_end, "Boost phase", layers)
    if name == "flight_ascent":
        return figure_flight(data, float(data.times[-1]), "Ascent to apogee", layers)
    if name == "worst_run":
        return figure_worst(data, layers)
    raise ValueError(f"'{name}' is not a chart over time")


# --- headline numbers --------------------------------------------------------

def unacceptable(study):
    """Runs that exceed the angle-of-attack limit or do not reach a normal apogee."""
    aoa = np.nan_to_num(study.metrics["max_aoa_boost"], nan=0.0)
    return (aoa > study.settings.aoa_limit) | failed_flights(study.metrics)


def failed_flights(metrics):
    """Runs that did not reach a normal apogee, or tumbled on the way up."""
    return (metrics["status"] != 1) | (metrics["tumbled"] > 0)


def single_motor_check(vehicle):
    """Thrust-to-weight if only one motor lights, over the first 0.5 s of its burn."""
    mass = vehicle.static_summary()["liftoff"]["mass"]
    worst = None
    for curve in vehicle.curves:
        t = np.linspace(0, min(0.5, curve.burn_time), 200)
        ratio = float(np.interp(t, curve.t, curve.f).mean()) / (mass * 9.80665)
        worst = ratio if worst is None else min(worst, ratio)
    return worst


def headline(vehicle, study):
    s, m = study.settings, study.metrics
    mc = slice(1, None)

    def pct(key, q):
        v = m[key][mc]
        v = v[np.isfinite(v)]
        return float(np.percentile(v, q)) if len(v) else math.nan

    status = m["status"][mc]
    exit_lit = m["exit_lit"][mc]
    commanded = int(nominal_ignition(vehicle)[1].sum())
    travel = s.rail_travel if s.rail_travel is not None else vehicle.guided_travel(s.rail_length)
    over = 100 * np.mean(np.nan_to_num(m["max_aoa_boost"][mc]) > s.aoa_limit)
    rows = [
        ("Time held by the rail, median", f"{pct('exit_time', 50):.2f} s",
         f"{travel:.2f} m of travel, nominal {m['exit_time'][0]:.2f} s"),
        ("Largest angle of attack in boost, 95th percentile",
         f"{pct('max_aoa_boost', 95):.1f} deg", f"after release, nominal {m['max_aoa_boost'][0]:.1f} deg"),
        (f"Runs over {s.aoa_limit:g} deg angle of attack",
         "<1 %" if 0 < over < 1 else f"{over:.0f} %", "during boost"),
        ("Thrust offset from CG, first 0.5 s free, 95th pct",
         f"{pct('release_cot_offset', 95):.1f} mm", f"nominal {m['release_cot_offset'][0]:.1f} mm"),
        ("Largest off-axis thrust moment after release, p95",
         f"{pct('peak_moment', 95):.2f} N m",
         f"on the rail {pct('rail_moment', 95):.2f} N m, which the rail absorbs"),
        ("Lowest static margin, 5th percentile", f"{pct('min_margin', 5):.2f} cal",
         f"nominal {m['min_margin'][0]:.2f} cal"),
        ("Speed off the rail, 5th percentile", f"{pct('exit_speed', 5):.1f} m/s",
         f"nominal {m['exit_speed'][0]:.1f} m/s"),
        ("All motors burning at rail exit",
         f"{100 * np.mean(exit_lit == commanded):.0f} %", f"of runs ({commanded} motor{'' if commanded == 1 else 's'})"),
        ("Tilt at burnout, 95th percentile", f"{pct('burnout_tilt', 95):.1f} deg",
         f"nominal {m['burnout_tilt'][0]:.1f} deg"),
        ("Apogee, median", f"{pct('apogee', 50):.0f} m",
         f"5th-95th {pct('apogee', 5):.0f}-{pct('apogee', 95):.0f} m, nominal {m['apogee'][0]:.0f} m"),
        ("Failed flights", f"{100 * np.mean(failed_flights(m)[mc]):.1f} %",
         f"{np.sum(status == 4)} stayed on rail, {np.sum(status == 2)} arced over under thrust, "
         f"{np.sum(status == 3)} hit ground, {np.sum(status == 0)} timed out, "
         f"{np.sum(m['tumbled'][mc] > 0)} tumbled"),
    ]
    if s.descent:
        rows += recovery_headline(vehicle, study, pct)
    rows += staging_headline(vehicle, study, pct)
    if vehicle.n_motors > 1:
        ratio = single_motor_check(vehicle)
        rows.append(("Thrust-to-weight on a single motor", f"{ratio:.1f}",
                     "can leave the pad alone" if ratio > 1 else "cannot lift off alone"))
    return [_tidy(*row) for row in rows]


def _tidy(label, value, detail):
    """A headline row with no 'nan' in it: a figure that no run gave becomes a dash."""
    if re.match(r"[-+]?nan\b", value):
        value = "-"
    detail = re.sub(r"[-+]?\bnan\b(?: (?:N m|m/s|deg|cal|mm|s|m)\b)?", "-", detail)
    return label, value, detail


def stage_names(rocket):
    """Each stage's name, with its number added where two stages share a name."""
    labels = [stage.label for stage in rocket.stages]
    return [f"{label} (stage {i + 1})" if labels.count(label) > 1 else label
            for i, label in enumerate(labels)]


def recovery_headline(vehicle, study, pct):
    m = study.metrics
    landing = m["landing"][1:]
    rows = [("Landing distance from the pad, median", f"{pct('landing_distance', 50):.0f} m",
             f"95th percentile {pct('landing_distance', 95):.0f} m, "
             f"nominal {m['landing_distance'][0]:.0f} m"),
            ("Landed under recovery", f"{100 * np.mean(landing == 1):.1f} %",
             f"{np.sum(landing == 2)} without, {np.sum(landing == 3)} deployed under thrust, "
             f"{np.sum(landing == 0)} timed out"
             + (f", {np.sum(landing == 4)} never left the rail" if np.any(landing == 4) else ""))]
    limit = vehicle.rocket.recovery_speed_warning
    fast = 100 * np.mean(np.nan_to_num(m["max_deploy_speed"][1:]) > limit)
    if np.isfinite(m["max_deploy_speed"]).any():
        rows.append(("Fastest deployment, 95th percentile",
                     f"{pct('max_deploy_speed', 95):.1f} m/s",
                     f"{fast:.0f} % of runs over {limit:g} m/s, "
                     f"nominal {_number(m['max_deploy_speed'][0], '.1f')} m/s"))
    else:
        rows.append(("Fastest deployment", "none", "no recovery device opened in any run"))
    if any(d.deploy_event == "ejection" for d in vehicle.rocket.recovery):
        vz = m["eject_vz"][1:]
        fired = np.isfinite(vz)
        climbing = 100 * np.mean(vz[fired] > 0) if fired.any() else math.nan
        if not fired.any():
            rows.append(("Ejection charge fires while still climbing", "none fired",
                         f"no charge fired in any of the {len(vz)} runs"))
        else:
            rows.append(("Ejection charge fires while still climbing", f"{climbing:.0f} %",
                         f"of the {np.sum(fired)} runs where one fired; vertical speed then "
                         f"{pct('eject_vz', 5):+.1f} to {pct('eject_vz', 95):+.1f} m/s (5th-95th), "
                         f"nominal {m['eject_vz'][0]:+.1f} m/s; none fired in {np.sum(~fired)} runs"))
    for j, device in enumerate(vehicle.rocket.recovery):
        key = f"descent_rate_{j + 1}"
        if np.isfinite(m[key][1:]).any():
            rows.append((f"Descent rate under {device.name}, median", f"{pct(key, 50):.1f} m/s",
                         f"nominal {m[key][0]:.1f} m/s"))
    return rows


# --- files -------------------------------------------------------------------

def write_csv(path, vehicle, study):
    m, inp = study.metrics, study.inputs
    metric_names = [k for k in m if k != "status"]
    header = ["run", "status"] + metric_names
    for j in range(vehicle.n_motors):
        header += [f"motor{j + 1}_lit", f"motor{j + 1}_ignition_s", f"motor{j + 1}_impulse_scale",
                   f"motor{j + 1}_burn_scale", f"motor{j + 1}_misalign_y_deg",
                   f"motor{j + 1}_misalign_z_deg"]
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for i in range(len(m["status"])):
            row = [i, STATUS[int(m["status"][i])]]
            row += [LANDING[int(m[k][i])] if k == "landing"
                    else f"{m[k][i]:.6g}" if np.isfinite(m[k][i]) else "" for k in metric_names]
            for j in range(vehicle.n_motors):
                # numbers only, so that a spreadsheet reads the column as numbers
                row += [int(bool(inp.lit[i, j])),
                        f"{inp.ignition[i, j]:.4f}" if inp.lit[i, j] else "",
                        f"{inp.impulse_scale[i, j]:.4f}", f"{inp.burn_scale[i, j]:.4f}",
                        f"{math.degrees(inp.misalign_y[i, j]):.4f}",
                        f"{math.degrees(inp.misalign_z[i, j]):.4f}"]
            writer.writerow(row)


def rocket_rows(vehicle):
    summary = vehicle.static_summary()
    delay, commanded = nominal_ignition(vehicle)
    info = [("Design", vehicle.rocket.name),
            ("Motor configuration", vehicle.rocket.config_name or vehicle.rocket.config_id or "-"),
            ("Length / diameter", f"{vehicle.length:.3f} m / {vehicle.diameter * 1000:.1f} mm"),
            ("Mass source", vehicle.mass_source),
            ("Launch guide", f"aft lug / rail button sits {vehicle.guide_setback * 1000:.0f} mm above "
             "the tail, which shortens the guided travel by that much"
             if vehicle.rocket.guides else "none in the design")]
    for label in ("liftoff", "burnout"):
        s = summary[label]
        info.append((f"At {label}", f"mass {s['mass'] * 1000:.0f} g, CG {s['cg'] * 1000:.0f} mm, "
                     f"CP {s['cp'] * 1000:.0f} mm, margin {s['margin']:.2f} cal"))
    stages = vehicle.rocket.stages
    for count in range(1, vehicle.n_stages):
        s = vehicle.stacks[count - 1].static_summary()["burnout"]
        names = " + ".join(stage_names(vehicle.rocket)[:count])
        info.append((f"{names} alone, motors burnt out",
                     f"mass {s['mass'] * 1000:.0f} g, CG {s['cg'] * 1000:.0f} mm, "
                     f"CP {s['cp'] * 1000:.0f} mm, margin {s['margin']:.2f} cal"))
    motors = []
    for i, (slot, curve) in enumerate(zip(vehicle.rocket.slots, vehicle.curves)):
        when = f"{delay[i]:.2f} s" if commanded[i] else "never"
        stage = stage_names(vehicle.rocket)[slot.stage]
        mount = (slot.mount_name if vehicle.n_stages == 1
                 or stages[slot.stage].label.lower() in slot.mount_name.lower()
                 else f"{slot.mount_name} ({stage})")
        motors.append((str(i + 1), curve.designation, mount,
                       f"{slot.y * 1000:+.1f}, {slot.z * 1000:+.1f}",
                       f"{curve.total_impulse:.1f} N s", f"{curve.burn_time:.2f} s", when, curve.source))
    return info, motors


PLACE = "{{picture}}"  # where a picture goes in the page until it has been made


def png_bytes(fig):
    """The figure as the picture a report holds; the figure is closed."""
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=125, bbox_inches="tight")
    plt.close(fig)
    return buffer.getvalue()


def _png_of(blob):
    """What a worker does with a figure that was sent to it: its picture."""
    return png_bytes(pickle.loads(blob))


class _Done:
    def __init__(self, value):
        self.value = value

    def result(self):
        return self.value


class _Picture:
    """A figure's picture that a worker is making. If the worker cannot, it is made here."""

    def __init__(self, blob):
        self.blob, self.job = blob, parallel.submit(_png_of, blob)

    def result(self):
        try:
            return self.job.result()
        except Exception:
            return _png_of(self.blob)


def _picture(fig):
    """The figure's PNG, with result() giving the bytes; the figure is closed. The drawing of a
    picture takes longer than the building of a figure, so with workers it is done by one while
    the next figures are built; a figure that cannot be sent to one is drawn here."""
    if parallel.workers() > 1:
        try:
            blob = pickle.dumps(fig, pickle.HIGHEST_PROTOCOL)
        except Exception:
            blob = None
        if blob is not None:
            plt.close(fig)
            return _Picture(blob)
    return _Done(png_bytes(fig))


def _table(rows, header=None):
    out = ["<table>"]
    if header:
        out.append("<tr>" + "".join(f"<th>{html.escape(str(c))}</th>" for c in header) + "</tr>")
    for row in rows:
        out.append("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in row) + "</tr>")
    out.append("</table>")
    return "".join(out)


STYLE = """
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:#191919;background:#f9f9f9;margin:0}
main{max-width:1180px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:24px;margin:0 0 4px} h2{font-size:18px;margin:36px 0 6px}
p{color:#555;line-height:1.5;max-width:820px;margin:6px 0 12px}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px;margin-top:18px}
.tile{background:#fff;border:1px solid rgba(11,11,11,.1);border-radius:8px;padding:12px 14px}
.tile .k{font-size:12px;color:#666}.tile .v{font-size:25px;margin:4px 0}.tile .n{font-size:12px;color:#666}
img{width:100%;background:#fff;border:1px solid rgba(11,11,11,.1);border-radius:8px;margin:6px 0 14px}
img.small{max-width:640px;display:block}
.scroll{overflow-x:auto}
table{border-collapse:collapse;background:#fff;font-size:13px;font-variant-numeric:tabular-nums}
td,th{border:1px solid #e7e7e7;padding:5px 10px;text-align:left}th{color:#666;font-weight:600}
.safety{background:#fdecec;border:1px solid #d33;border-radius:8px;padding:10px 16px;margin-top:16px}
.warn{background:#fff6e0;border:1px solid #fbb315;border-radius:8px;padding:10px 16px;margin-top:16px}
.menu{position:sticky;top:0;z-index:2;background:#fff;border-bottom:1px solid #ddd;padding:8px 20px;
font-size:14px}
.menu select{font:inherit;margin:0 12px 0 8px;padding:2px 6px}
.menu span{color:#666;font-size:13px}
img.other{display:none}
body:has(#view option[value=without_percentiles]:checked) img.has-without_percentiles,
body:has(#view option[value=without_worst]:checked) img.has-without_worst,
body:has(#view option[value=median_only]:checked) img.has-median_only{display:none}
body:has(#view option[value=without_percentiles]:checked) img.without_percentiles,
body:has(#view option[value=without_worst]:checked) img.without_worst,
body:has(#view option[value=median_only]:checked) img.median_only{display:block}
"""

# which choices of the display menu make a difference to a chart
BANDS = ("without_percentiles", "without_worst", "median_only")  # spread over time, worst run
PERCENTILES = ("without_percentiles", "median_only")             # percentiles, but no worst run


WEATHER_LIMITS = {
    "basic": "The wind is the same at every height and the air is the standard atmosphere.",
    "multilayer": "The wind follows the levels given and is held beyond the lowest and highest, "
                  "with turbulence as OpenRocket generates it.",
    "advanced": "The wind and air follow one profile over height for the whole flight (one of "
                "the members, for an ensemble); it does not change with time or distance "
                "downrange, and a forecast can be wrong.",
}


def _setting_rows(s):
    """The settings table: the weather in words, without the settings it does not use."""
    skip = {"weather", "steady_weather"}
    if s.descent:
        skip.add("max_time")
    else:
        skip |= {"descent_max_time", "dt_descent", "track_dt", "delay_sigma", "delay_units",
                 "delay_dist", "charge_fail"}
    if s.weather is not None:
        skip |= {"wind", "wind_from"}
        if s.weather.name == "multilayer":
            skip.add("turbulence")
    for key in ("airstart_sigma", "airstart_fail", "airstart_max_tilt", "separation_sigma",
                "drag_sigma", "normal_sigma", "mass_sigma", "cg_sigma", "density_sigma",
                "rail_sigma", "chute_sigma"):
        if getattr(s, key) in (None, 0.0):  # not used, or as for the pad
            skip.add(key)
    rows = [(k.replace("_", " "), getattr(s, k)) for k in s.__dataclass_fields__ if k not in skip]
    listed = community_sites.report_line(s.site)
    if listed:
        rows.append(("launch site", listed))
    return rows + ([("weather", "basic")] if s.weather is None else s.weather.rows())


RECOVERY_LIMITS = ("Recovery follows OpenRocket's landing model: once a device deploys, the "
                   "rocket is a point mass slowed by the sum of each deployed device's drag "
                   "coefficient times its area, canopies open instantly, and the body's own drag "
                   "is ignored. ")
STAGING_LIMITS = ("A stage separates cleanly at the moment its event fires, with nothing to push "
                  "it away or to make it collide with what it leaves, and it is flown as a point "
                  "mass; its tumbling drag is an estimate and nothing about staging has been "
                  "checked against flight data. ")


def _number(value, spec):
    return format(value, spec) if np.isfinite(value) else "-"


def _quantiles(m, key, spec):
    """The median and 5th-95th percentile of a metric over the random runs, and its nominal."""
    values = m[key][1:]
    values = values[np.isfinite(values)]
    if not len(values):
        return "-", "-", _number(m[key][0], spec)
    low, mid, high = np.percentile(values, (5, 50, 95))
    return (format(mid, spec), f"{format(low, spec)} to {format(high, spec)}",
            _number(m[key][0], spec))


def staging_headline(vehicle, study, pct):
    """Tiles for the separations, the air-start and where what separated came down."""
    m = study.metrics
    rows = []
    names = stage_names(vehicle.rocket)
    for k in range(1, vehicle.n_stages):
        name = names[k]
        never = int(np.sum(~np.isfinite(m[f"sep_time_{k}"][1:])))
        if never == len(m[f"sep_time_{k}"]) - 1:
            rows.append((f"Separation of {name}", "never", "in any run"))
            continue
        rows.append((f"Separation of {name}, median", f"{pct(f'sep_time_{k}', 50):.2f} s",
                     f"at {pct(f'sep_altitude_{k}', 50):.0f} m and {pct(f'sep_speed_{k}', 50):.0f} m/s; "
                     f"never in {never} runs"))
    if "airstart_tilt" in m:
        not_lit = 100 * np.mean(m["airstart_not_lit"][1:] > 0)
        held = 100 * np.mean(m["airstart_held"][1:] > 0)
        limit = study.settings.airstart_max_tilt
        rows.append(("Tilt when the air-start is due, 95th percentile",
                     f"{pct('airstart_tilt', 95):.1f} deg",
                     f"nominal {_number(m['airstart_tilt'][0], '.1f')} deg; a motor failed to light in "
                     f"{not_lit:.0f} % of runs"
                     + (f"; held off by the {limit:g} deg limit in {held:.0f} %" if limit > 0 else "")))
    for k in range(1, vehicle.n_stages):
        key = f"drop_distance_{k}"
        if key in m and np.isfinite(m[key][1:]).any():
            name = names[k]
            rows.append((f"{name} landing distance, 95th percentile", f"{pct(key, 95):.0f} m",
                         f"farthest {np.nanmax(m[key][1:]):.0f} m, nominal "
                         f"{_number(m[key][0], '.0f')} m; hits the ground at "
                         f"{pct(f'drop_rate_{k}', 50):.1f} m/s, median"))
    return rows


def staging_rows(vehicle, study):
    """What happened at each separation and at the air-start: median, 5th-95th, nominal."""
    m = study.metrics
    rows = []
    names = stage_names(vehicle.rocket)
    for k in range(1, vehicle.n_stages):
        name = names[k]
        for key, label, spec in ((f"sep_time_{k}", "time since first ignition (s)", ".2f"),
                                 (f"sep_altitude_{k}", "altitude (m)", ".0f"),
                                 (f"sep_speed_{k}", "speed (m/s)", ".1f"),
                                 (f"sep_tilt_{k}", "tilt from vertical (deg)", ".1f")):
            rows.append((f"{name} separates: {label}", *_quantiles(m, key, spec)))
    if "airstart_tilt" in m:
        for key, label, spec in (("airstart_tilt", "tilt from vertical (deg)", ".1f"),
                                 ("airstart_speed", "speed (m/s)", ".1f"),
                                 ("airstart_altitude", "altitude (m)", ".0f")):
            rows.append((f"Air-start motor due to light: {label}", *_quantiles(m, key, spec)))
    return rows


def staging_outcome_rows(vehicle, study):
    """How often the air-start went wrong, and what it cost in apogee."""
    m = study.metrics
    runs = slice(1, None)
    rows = []
    if "airstart_tilt" in m:
        failed = m["airstart_not_lit"][runs] > 0
        held = m["airstart_held"][runs] > 0
        good = ~failed & ~held
        rows.append(("Air-started motors that all lit", f"{100 * good.mean():.0f} %", ""))
        rows.append(("A motor did not light, or never got the signal", f"{100 * failed.mean():.0f} %",
                     "chance of failing, and a failed or held motor stops what waits for it"))
        rows.append(("A motor was held off by the tilt limit", f"{100 * held.mean():.0f} %",
                     "no limit set" if study.settings.airstart_max_tilt <= 0
                     else f"limit {study.settings.airstart_max_tilt:g} deg"))
        apogee = m["apogee"][runs]
        for label, mask in (("all lit", good), ("not all lit or held", ~good)):
            if mask.any():
                rows.append((f"Apogee, median, air-start {label}", f"{np.median(apogee[mask]):.0f} m",
                             f"{int(mask.sum())} runs"))
    for k in range(1, vehicle.n_stages):
        never = int(np.sum(~np.isfinite(m[f"sep_time_{k}"][runs])))
        rows.append((f"{stage_names(vehicle.rocket)[k]} never separated", f"{never} runs",
                     f"{vehicle.rocket.stages[k].separation}"))
    return rows


def dropped_rows(vehicle, study):
    """Where each stage that left came down."""
    m = study.metrics
    rows = []
    for k in range(1, vehicle.n_stages):
        key = f"drop_distance_{k}"
        if key not in m:
            continue
        values = m[key][1:]
        landed = np.isfinite(values)
        if not landed.any():
            rows.append((stage_names(vehicle.rocket)[k], "never landed", "", "", "", ""))
            continue
        rates = m[f"drop_rate_{k}"][1:]
        opened = np.zeros(len(values), bool)
        for j, device in enumerate(vehicle.rocket.recovery):
            if device.stage >= k:
                opened |= np.isfinite(m[f"deploy_time_{j + 1}"][1:])
        rows.append((stage_names(vehicle.rocket)[k],
                     f"{100 * landed.mean():.0f} %",
                     f"{np.median(values[landed]):.0f} / {np.percentile(values[landed], 95):.0f} / "
                     f"{values[landed].max():.0f}",
                     f"{np.nanmedian(m[f'drop_apogee_{k}'][1:]):.0f}",
                     f"{np.median(rates[landed]):.1f}",
                     f"{100 * opened[landed].mean():.0f} %"))
    return rows


def staging_section(parts, section, vehicle, study):
    """Separations, air-starts and the stages that were dropped."""
    s = study.settings
    air_sigma = s.ignition_sigma if s.airstart_sigma is None else s.airstart_sigma
    air_fail = s.fail_prob if s.airstart_fail is None else s.airstart_fail
    parts.append(
        "<h2>Staging and air-starts</h2><p>A motor that waits for another stage lights its "
        "ignition delay after that stage's burnout or ejection charge, in each run's own time, "
        "so a longer burn there is a later light here. A stage's burnout is when its last motor "
        "finishes and its ejection charge is the first to fire. If the motors it waits for never "
        "burn out (they failed, or were held off), it does not light and the stage below does "
        f"not separate on ignition. Air-start delay scatter: {air_sigma * 1000:g} ms "
        f"({s.ignition_dist}); chance it fails to light: {100 * air_fail:g} %; separation delay "
        f"scatter: {s.separation_sigma * 1000:g} ms.</p><div class=scroll>"
        + _table(staging_rows(vehicle, study), ["", "median", "5th to 95th percentile", "nominal"])
        + "</div><br><div class=scroll>"
        + _table(staging_outcome_rows(vehicle, study), ["", "", ""]) + "</div>")
    rows = dropped_rows(vehicle, study)
    if rows:
        parts.append("<p>A stage that separates is flown as a point mass: nose first with the "
                     "drag it has on its own until it reaches its apogee (at once, tumbling, if it "
                     "is not stable alone), and tumbling after that unless a parachute or streamer "
                     "opens. Its drag when tumbling is an estimate.</p><div class=scroll>"
                     + _table(rows, ["stage", "landed in the study", "landing distance from the "
                                     "pad, median / p95 / max (m)", "highest point, median (m)",
                                     "speed at landing, median (m/s)", "under a parachute or "
                                     "streamer"]) + "</div>")
    else:
        parts.append("<p>The descent was not flown, so the stages that separated are not "
                     "followed to the ground.</p>")


def recovery_section(parts, section, vehicle, study):
    """The recovery devices, what they did, and OpenRocket's own flight beside the nominal run."""
    s = study.settings
    parts.append("<h2>Recovery</h2><p>The parachutes and streamers saved in the design. "
                 "Drag coefficients marked auto are OpenRocket's: 0.8 for a parachute, and a "
                 "streamer's from its length and material.</p><div class=scroll>"
                 + _table(recovery_rows(vehicle), ["device", "kind", "area", "Cd", "deploys"])
                 + "</div><br><div class=scroll>"
                 + _table(_ejection_rows(vehicle), ["#", "motor", "ejection delay"]) + "</div>")
    if not s.descent:
        parts.append("<p>This study stopped every run at apogee, so the descent was not flown.</p>")
        return
    scatter = ("none" if s.delay_sigma <= 0 else
               f"{s.delay_sigma:g} {'%' if s.delay_units == 'pct' else 's'} ({s.delay_dist})")
    parts.append("<p>Each motor's charge fires its delay after that motor burns out; the first "
                 "charge to fire deploys the devices set to the ejection charge. Ejection delay "
                 f"scatter: {html.escape(scatter)}; chance a charge fails: "
                 f"{100 * s.charge_fail:g} %. Speeds at deployment are speeds over the ground."
                 "</p><div class=scroll>" + _table(deployment_rows(vehicle, study), [
                     "device", "opened in", "opens at, median (s)", "altitude, median (m)",
                     "speed, median / p95 (m/s)", "descent rate under it, median (m/s)",
                     "nominal descent rate (m/s)"]) + "</div>")
    figures = [("descent", figure_descent(vehicle, study))]
    if any(d.deploy_event == "ejection" for d in vehicle.rocket.recovery):
        figures.append(("ejection_timing", figure_ejection(vehicle, study)))
    section("Descent", "Altitude and descent rate from launch to landing. Dotted lines mark "
            "when the nominal run's devices open.", *figures)
    landing = chartdata.landing_of(vehicle, study)
    stages = len(landing.names)
    whose = "each stage's" if stages > 1 else "the"
    section("Landing positions",
            f"The solid outline holds about {SIGMA_SHARE[1]:.0f} % of {whose} landings (1σ) "
            f"and the dashed one about {SIGMA_SHARE[2]:.0f} % (2σ). They come from the spread "
            "of every random run that landed, as if it were a bell curve in both directions, "
            "so a lopsided spread or a few far-off landings stretch them.",
            ("landing_map", figure_landing_map(landing)), small=True)
    # the GUI lists the top stage's heatmap and redraws it for the others, so those are hidden there
    heatmaps = [("landing_heatmap", figure_landing_heatmap(landing, 0))]
    heatmaps += [(f"landing_heatmap_{k}", figure_landing_heatmap(landing, k),
                  " data-heatmap='landing_heatmap'") for k in range(1, stages)]
    section("Landing concentration",
            "How densely the runs came down" + (", one chart for each stage" if stages > 1 else "")
            + ". Each band is a tenth of the densest spot: light yellow where few runs landed, "
            "through orange and red, to deep crimson where most did.", *heatmaps, small=True)
    compared = openrocket_rows(vehicle, study)
    if compared:
        parts.append("<h2>OpenRocket's saved simulation</h2><p>The flight OpenRocket saved in the "
                     "design beside ClusterDuck's nominal run. The launch conditions may differ: "
                     "check the wind and launch site in the settings.</p><div class=scroll>"
                     + _table(compared, ["", "OpenRocket", "ClusterDuck nominal", "difference"])
                     + "</div>")


def write_report(folder, vehicle, study, variants=None, sweep_results=None, source=None):
    """Write figures, runs.csv and report.html into folder; return the report path.

    With source (a replay.Source), also save what is needed to fly a run again, which the
    animation needs."""
    os.makedirs(folder, exist_ok=True)
    s = study.settings
    data = ChartData.from_study(vehicle, study)
    token = uuid.uuid4().hex
    data.save(os.path.join(folder, chartdata.FILE), token)
    if source is not None:
        try:
            replay.Replay.from_study(source, vehicle, study, unacceptable(study)).save(
                os.path.join(folder, replay.FILE), token)
        except (OSError, ValueError, TypeError) as exc:  # the report matters more
            vehicle.warnings.append(f"this report cannot be animated: {exc}")
    parts = [f"<h1>Cluster ignition Monte Carlo: {html.escape(vehicle.rocket.name)}</h1>",
             f"<p>{s.runs} random runs (seed {s.seed}) compared with a nominal run without scatter. "
             f"Time zero is the first motor to light. Weather: {html.escape(describe(s))}."
             + (f" Ground: the real terrain within {s.ground.half / 1000:g} km of the pad, "
                "so rockets land at the height of the ground they reach "
                f"(heights: Terrain Tiles).</p>" if getattr(s, "ground", None) is not None
                else " Ground: flat, at the pad's height.</p>")]
    parts.append(f"<div class=safety><b>{safety.TITLE}</b><ul>"
                 + "".join(f"<li>{html.escape(point)}</li>" for point in safety.POINTS) + "</ul></div>")
    if vehicle.warnings:
        parts.append("<div class=warn><b>Check these before trusting the numbers</b><ul>"
                     + "".join(f"<li>{html.escape(w)}</li>" for w in vehicle.warnings) + "</ul></div>")
    parts.append("<div class=tiles>" + "".join(
        f"<div class=tile><div class=k>{html.escape(k)}</div><div class=v>{html.escape(v)}</div>"
        f"<div class=n>{html.escape(n)}</div></div>" for k, v, n in headline(vehicle, study)) + "</div>")

    pictures = []  # (index in parts, name, picture): the pictures are put in when they are made

    def image(name, fig, classes, extra=""):
        cls = f" class='{' '.join(classes)}'" if classes else ""
        pictures.append((len(parts), name, _picture(fig)))
        parts.append(f"<img{cls} alt='{name}'{extra} src='{PLACE}'>")

    def section(title, text, *figures, small=False):
        """figures: (name, figure), (name, figure, attributes) with extra attributes for the
        img, or (name, draw, views) for a chart the display menu changes: draw(view) makes the
        figure, and views are the choices that make a difference to it."""
        parts.append(f"<h2>{title}</h2><p>{text}</p>")
        base = ["small"] if small else []
        for name, chart, *views in figures:
            if not views or isinstance(views[0], str):
                image(name, chart, base, *views)
                continue
            image(name, chart("all"), base + [f"has-{view}" for view in views[0]])
            for view in views[0]:
                image(f"{name}_{view}", chart(view), base + ["other", view],
                      f" data-{view.replace('_', '-')}='{name}'")

    def over_time(name, views=BANDS):
        """A chart over time, as a figure entry of section()."""
        def draw(view):
            return draw_time_chart(name, data, apply_view(Layers(), view))
        return (name, draw, views) if views else (name, draw("all"))

    def speed_note(t_end, worst_only=False):
        who = "this run is" if worst_only else "runs are"
        notes = ""
        if data.reaches("transonic", t_end, worst_only):
            notes += (f" Amber marks where {who} transonic (Mach {TRANSONIC_MACH:g} to "
                      f"{SUPERSONIC_MACH:g}), where lift and drag are blended between subsonic and "
                      "supersonic methods.")
        if data.reaches("supersonic", t_end, worst_only):
            notes += (f" Red marks where {who} supersonic (over Mach {SUPERSONIC_MACH:g}). The fin "
                      "lift used there is less than thin-fin theory gives, so stability may be "
                      "understated.")
        if notes:
            notes += " Neither speed range has been checked against flight data." \
                if all(data.reaches(r, t_end, worst_only) for r in REGIMES) \
                else " This speed range has not been checked against flight data."
        return notes

    boost, ascent = data.boost_end, float(data.times[-1])
    m_ = study.metrics
    info, motors = rocket_rows(vehicle)
    section("The rocket", "Check that the geometry, mass, centre of gravity and motor positions "
            "match your design.", ("layout", figure_layout(vehicle)))
    parts.append("<div class=scroll>" + _table(info) + "</div><br><div class=scroll>" + _table(
        motors, ["#", "motor", "mount", "y, z (mm)", "impulse", "burn", "scheduled ignition",
                 "thrust data"]) + "</div>")
    if s.weather is not None:  # basic weather is one number, said in the settings
        flown = WeatherSpread.of(study)
        section("Weather", flown.explanation(),
                ("weather", lambda view: figure_weather(flown, view), PERCENTILES))
    section("Thrust","Each motor gets its own ignition delay, impulse and burn-time scaling and "
            "correlated noise on its thrust curve." + speed_note(boost), over_time("thrust"))
    section("Centre of thrust", "The centre of thrust is the thrust-weighted position of the burning "
            "motors. Its distance from the (also moving) centre of gravity, times total thrust, "
            "twists the rocket. While the rail holds the rocket (grey) that twist is taken by the "
            "rail and cannot change the angle of attack; it only acts once the rocket is released. "
            "The trim angle is where aerodynamic restoring moment would balance the twist; it is "
            "large when the rocket is slow." + speed_note(boost),
            over_time("centre_of_thrust"),
            ("centre_of_thrust_snapshots", figure_snapshots(vehicle, study)))
    section("Flight behaviour during boost", "On the rail (grey) the rocket's attitude is fixed "
            "to the rail, so it cannot rotate or weathercock. Angle of attack, margin and damping "
            f"are therefore shown only after release and above {s.aoa_min_speed:g} m/s airspeed. "
            "Near the release time the bands include only the runs that have already left. Margin "
            "falls as angle of attack rises because body lift moves the centre of pressure forward."
            + speed_note(boost), over_time("flight_boost"))
    section("Full ascent", "The same quantities up to apogee." + speed_note(ascent),
            over_time("flight_ascent"))
    section("Worst run", "The run with the largest angle of attack during boost."
            + speed_note(boost, worst_only=True), over_time("worst_run", views=None))
    section("Spread of outcomes", "Histograms over the random runs.",
            ("distributions", lambda view: figure_distributions(study, view), PERCENTILES))
    section("Sensitivity", "Rank correlation shows which random input moves which result.",
            ("sensitivity", figure_sensitivity(study)))
    section("Apogee positions", "", ("apogee_map", figure_apogee_map(study)), small=True)
    if "sep_time_1" in m_ or "airstart_tilt" in m_:
        staging_section(parts, section, vehicle, study)
    if vehicle.rocket.recovery:
        recovery_section(parts, section, vehicle, study)
    if variants:
        section("Sources of scatter", "The study repeated with one kind of randomness at a time.",
                ("breakdown", lambda view: figure_breakdown(study, variants, view), PERCENTILES))
    if sweep_results:
        section("Ignition scatter sweep", "The full study repeated at several ignition scatter levels.",
                ("ignition_sweep", lambda view: figure_sweep(study, sweep_results, view),
                 PERCENTILES))

    m = study.metrics
    order = np.argsort(-np.nan_to_num(m["max_aoa_boost"][1:], nan=-1.0))[:10] + 1
    rows = []
    for i in order:
        failed = [str(j + 1) for j in range(vehicle.n_motors) if not study.inputs.lit[i, j]]
        row = [i, f"{np.nan_to_num(m['ignition_spread'][i]) * 1000:.0f}", ", ".join(failed) or "-",
               f"{m['max_aoa_boost'][i]:.1f}", f"{m['exit_speed'][i]:.1f}",
               f"{m['min_margin'][i]:.2f}", f"{m['burnout_tilt'][i]:.1f}",
               f"{m['apogee'][i]:.0f}",
               STATUS[int(m["status"][i])] + (", tumbled" if m["tumbled"][i] > 0 else "")]
        if s.descent:
            row[-1:-1] = [_number(m["eject_vz"][i], "+.1f"),
                          _number(m["max_deploy_speed"][i], ".1f"),
                          _number(m["landing_distance"][i], ".0f")]
            row.append(LANDING[int(m["landing"][i])])
        rows.append(row)
    header = ["run", "ignition spread (ms)", "motors failed", "max AoA (deg)", "rail exit (m/s)",
              "lowest margin (cal)", "burnout tilt (deg)", "apogee (m)", "outcome"]
    if s.descent:
        header[-1:-1] = ["vertical speed at ejection (m/s)", "fastest deployment (m/s)",
                         "landed from pad (m)"]
        header.append("landing")
    parts.append("<h2>Ten worst runs</h2><div class=scroll>" + _table(rows, header) + "</div>")
    setting_rows = _setting_rows(s)
    parts.append("<h2>Settings</h2><div class=scroll>" + _table(setting_rows) + "</div>")
    parts.append("<h2>Limits of this model</h2><p>Barrowman aerodynamics with an estimated drag "
                 f"coefficient. Above Mach {TRANSONIC_MACH:g} the fin lift, fin centre of pressure "
                 "and drag follow OpenRocket's transonic and supersonic methods, which have not been "
                 f"checked here against flight data; above Mach {SUPERSONIC_MACH:g} the fins are given "
                 "about half the lift of thin-fin theory, so stability may be understated. Body lift "
                 "does not change with speed, the atmosphere stops changing above 85 km, and heating "
                 f"and fin flutter are not modelled. {WEATHER_LIMITS[model_name(s)]} "
                 + (RECOVERY_LIMITS if s.descent else "")
                 + ("Rigid rocket; " + (STAGING_LIMITS if vehicle.n_stages > 1 else "")
                    + "no " + ("" if s.descent else "recovery, ") + "pods or side boosters; the ")
                 + "launch rail is perfectly stiff and frictionless and holds the rocket completely "
                 "until the aft-most lug or button leaves it (the small pivoting possible with two "
                 "rail buttons after the front one leaves is ignored). Use the results to compare "
                 "scenarios and spot risk; see the safety notice at the top of this report.</p>")

    menu = ("<div class=menu><label for=view>Chart display</label><select id=view autocomplete=off>"
            + "".join(f"<option value={key}>{label}</option>" for key, label in VIEWS)
            + "</select><span>Changes the charts only. Headline figures and tables always include "
            "every run.</span></div>")

    for index, name, picture in pictures:
        data = picture.result()
        with open(os.path.join(folder, name + ".png"), "wb") as handle:
            handle.write(data)
        parts[index] = parts[index].replace(
            PLACE, "data:image/png;base64," + base64.b64encode(data).decode("ascii"))

    write_csv(os.path.join(folder, "runs.csv"), vehicle, study)
    path = os.path.join(folder, "report.html")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("<!DOCTYPE html><html lang=en><head><meta charset=utf-8>"
                     "<meta name=viewport content='width=device-width,initial-scale=1'>"
                     f"<meta name=chart-data content={token}>"
                     f"<title>{html.escape(vehicle.rocket.name)} - cluster Monte Carlo</title>"
                     f"<style>{STYLE}</style></head><body>{menu}<main>" + "".join(parts)
                     + "</main></body></html>")
    return path
