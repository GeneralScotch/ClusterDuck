"""The Silicdyne Fluctus' black box file (.fbb): what Fluctus Control Center saves straight from
the computer, before any export.

It is text, in seven parts separated by '|': the firmware version, a number, the date and time of
the flight, the name of each value (the headings the CSV export has), the configuration, the flight
rules, and the frames, fifty a second. The frames end with '!' and their values with ':'. A '#...#'
in a frame is a marker the computer wrote at that moment, such as '#Launch#' or '#Burnout#'.

lines() turns it into the lines of a table, the markers in a last column, so that it is read as the
CSV is (computers.py). Worked out from a file of firmware 1.8.
"""

from __future__ import annotations

import re

NOTE = "Silicdyne Fluctus black box file"      # the table's first note: what it was read from
MARKS = "flags"                               # the heading of the markers' column
BETWEEN = " + "                               # between two markers of one frame
_START = re.compile(rb"(?:\xef\xbb\xbf)?\d+\.\d+\w*\|\d+\|[^|\r\n]*\|time \(ms\):")
_MARK = re.compile(r"#([^#]*)#")


def lines(raw):
    """The table in the bytes of a black box file, as lines of text, or None for other files."""
    if not _START.match(raw):
        return None
    parts = raw.decode("utf-8-sig", errors="replace").split("|", 6)
    if len(parts) < 7:
        return None
    version, names, frames = parts[0], parts[3].split(":"), parts[6]
    rows = []
    for frame in frames.split("!"):
        marks = _MARK.findall(frame)
        values = _MARK.sub("", frame).strip().split(":")
        # each value has its ':', so a whole frame splits into one more than there are names:
        # anything else is the end of the file, or a frame that was cut short
        if len(values) == len(names) + 1:
            marks = BETWEEN.join(mark.replace(";", ",") for mark in marks)
            rows.append(values[:-1] + [marks])
    # the recorder writes round and round: the first frame can be what is left of an older one,
    # with the start of its time gone
    if len(rows) > 1 and not _follows(rows[0][0], rows[1][0]):
        del rows[0]
    return (["sep=;", f"{NOTE}, firmware {version}", ";".join(names + [MARKS])]
            + [";".join(row) for row in rows])


def _follows(first, second):
    """Whether the time of the second frame (ms) comes within a second after the first's."""
    try:
        return 0 <= int(second) - int(first) <= 1000
    except ValueError:
        return False
