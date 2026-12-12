"""One shape for a flight computer's log, whichever computer wrote it.

Every reader turns its file into a FlightLog: one time line, and on it the channels the log
has, all in SI units. A channel is NaN where the log has no sample at that time (computers log
their sensors at different rates). Directions: altitude and vertical speed positive up;
acceleration along the rocket positive towards the nose, so about +1 g sits on the pad.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

# name: (what it is, SI unit). A pyro channel's voltage is "pyro:<its name>".
CHANNELS = {
    "altitude": ("height above the pad, from the barometer", "m"),
    "altitude_asl": ("barometric altitude above sea level", "m"),
    "pressure": ("air pressure", "Pa"),
    "temperature": ("air or board temperature", "°C"),
    "velocity": ("vertical speed as the computer worked it out", "m/s"),
    "accel": ("acceleration along the rocket's axis, towards the nose", "m/s²"),
    "accel_lateral": ("acceleration across the rocket", "m/s²"),
    "accel_x": ("acceleration along the rocket (3-axis sensor)", "m/s²"),
    "accel_y": ("acceleration across the rocket (3-axis sensor)", "m/s²"),
    "accel_z": ("acceleration across the rocket, third axis (3-axis sensor)", "m/s²"),
    "gyro_x": ("roll rate", "rad/s"),
    "gyro_y": ("pitch rate", "rad/s"),
    "gyro_z": ("yaw rate", "rad/s"),
    "mag_x": ("magnetic field along the rocket", "G"),
    "mag_y": ("magnetic field across the rocket", "G"),
    "mag_z": ("magnetic field across the rocket, third axis", "G"),
    "tilt": ("angle of the rocket from vertical", "rad"),
    "latitude": ("GPS latitude", "°"),
    "longitude": ("GPS longitude", "°"),
    "gps_altitude": ("GPS altitude above sea level", "m"),
    "gps_sats": ("satellites in the GPS fix", ""),
    "battery": ("battery voltage", "V"),
    "state": ("the computer's own flight state", ""),
}
PYRO = "pyro:"


def known(name):
    return name in CHANNELS or name.startswith(PYRO)


def describe(name):
    """(what it is, unit) of a channel."""
    if name.startswith(PYRO):
        return f"voltage on pyro channel {name[len(PYRO):]}", "V"
    return CHANNELS[name]


@dataclass
class FlightLog:
    t: np.ndarray                    # (samples,) s, in the log's own time
    data: dict                       # channel name -> (samples,) array in SI units
    device: str = ""                 # the maker and model, as far as the file says
    reader: str = ""                 # the reader that read it
    checked: bool = False            # the reader was checked against the maker's own format
    source: str = ""                 # the file
    meta: dict = field(default_factory=dict)    # serial, flight number, start time and so on
    states: dict = field(default_factory=dict)  # the computer's flight state number -> name
    notes: dict = field(default_factory=dict)   # channel -> how it was got, if not plainly
    flags: dict = field(default_factory=dict)   # name -> (samples,) bool, e.g. sensor saturated
    gaps: list = field(default_factory=list)    # (from, to) s where the log has no samples
    assumed: list = field(default_factory=list)  # units that were guessed, not read
    warnings: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)   # the file's other numeric columns, untouched

    def has(self, name):
        values = self.data.get(name)
        return values is not None and bool(np.isfinite(values).any())

    def channels(self):
        return [name for name in self.data if self.has(name)]

    def valid(self, name):
        """(times, values) where the channel has samples."""
        values = self.data[name]
        keep = np.isfinite(values)
        return self.t[keep], values[keep]

    def rate(self, name):
        """Samples a second of a channel, from the middle spacing of its samples."""
        times, _ = self.valid(name)
        steps = np.diff(times)
        steps = steps[steps > 0]
        return float(1.0 / np.median(steps)) if steps.size else 0.0

    @property
    def duration(self):
        return float(self.t[-1] - self.t[0]) if self.t.size else 0.0

    def subset(self, keep):
        """The same log with only the samples where keep (a mask or indices) holds."""
        cut = {key: values[keep] for key, values in self.data.items()}
        return replace(self, t=self.t[keep], data=cut,
                       flags={key: values[keep] for key, values in self.flags.items()},
                       extra={key: values[keep] for key, values in self.extra.items()},
                       meta=dict(self.meta), notes=dict(self.notes), gaps=list(self.gaps),
                       assumed=list(self.assumed), warnings=list(self.warnings))

    def summary(self):
        """A few lines saying what the log holds."""
        made = self.device or "an unknown flight computer"
        lines = [f"{made}, read as {self.reader}"
                 + ("" if self.checked else " (format not yet checked against a real file)"),
                 f"{self.t.size} samples over {self.duration:.1f} s"]
        for name in self.channels():
            what, unit = describe(name)
            note = f" ({self.notes[name]})" if name in self.notes else ""
            lines.append(f"  {name}: {what}, {unit or '-'}, {self.rate(name):.0f}/s{note}")
        lines += [f"  assumed: {text}" for text in self.assumed]
        lines += [f"  warning: {text}" for text in self.warnings]
        return "\n".join(lines)


class LogError(ValueError):
    """The file could not be read as a flight log."""


class NeedsMapping(LogError):
    """The file is a table, but which column is which could not be worked out: guess holds what
    could be, for the column-mapping dialog to start from."""

    def __init__(self, message, guess):
        super().__init__(message)
        self.guess = guess
