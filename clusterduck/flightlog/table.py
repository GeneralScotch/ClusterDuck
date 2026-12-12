"""Reading a flight log's text file as a table: lines before the heading, the heading, rows.

Logs come with commas, semicolons, tabs or spaces between values, with or without a heading,
with notes from the computer before it, and sometimes with commas for decimal points.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import numpy as np

from .model import LogError
from .units import clock_seconds

LARGEST = 512 * 1024 * 1024  # bytes: bigger than any flight computer's log
_SAMPLE = 200                # lines looked at to work out the layout
_NUMBER = re.compile(r"^[\s]*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?[\s]*$")
# a number with its unit stuck on, as some logs write a temperature: 76.7F, 3.9V
_WITH_UNIT = re.compile(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*[A-Za-z°%]{1,4}\s*$")


@dataclass
class Table:
    header: list                # column headings; col1, col2... if the file has none
    rows: list                  # lists of the values as text
    preamble: list = field(default_factory=list)  # lines before the heading
    delimiter: str = ","
    decimal_comma: bool = False
    has_header: bool = True

    @property
    def width(self):
        return len(self.header)

    def text(self, index):
        return [row[index] if index < len(row) else "" for row in self.rows]

    def numbers(self, index, clock=False):
        """Column index as floats; NaN where a value is missing or not a number. clock: times of
        day (12:04:31.25) are read as seconds too."""
        out = np.full(len(self.rows), np.nan)
        comma = self.decimal_comma
        for i, row in enumerate(self.rows):
            if index >= len(row):
                continue
            value = row[index].strip()
            if comma:
                value = value.replace(",", ".")
            try:
                out[i] = float(value)
            except ValueError:
                if clock and ":" in value:
                    out[i] = clock_seconds(value)
                else:
                    stuck = _WITH_UNIT.match(value)
                    if stuck:
                        out[i] = float(stuck.group(1))
        return out


def _decode(raw):
    for encoding in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else (
            "utf-8-sig",):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    return raw.decode("cp1252", errors="replace")


def _split(line, delimiter):
    if delimiter == " ":
        return line.split()
    return [part.strip().strip('"') for part in line.split(delimiter)]


def _is_number(text, decimal_comma=False):
    text = text.strip().strip('"')
    if decimal_comma:
        text = text.replace(",", ".")
    return bool(_NUMBER.match(text)) or bool(re.match(r"^\s*\d+:\d+(:\d+)?(\.\d*)?\s*$", text))


def _numeric_line(parts, decimal_comma=False):
    filled = [p for p in parts if p.strip()]
    if len(filled) < 1:
        return False
    numbers = sum(_is_number(p, decimal_comma) for p in filled)
    return numbers >= max(1, 0.6 * len(filled))


def _layout(lines):
    """(delimiter, decimal comma) that splits the data lines into the steadiest number of
    values; of two that do it as steadily, the one that makes more of the values numbers (in a
    table with many whole numbers, decimal commas show in no other way). A first line such as
    'sep=;', which some software writes for spreadsheets, settles the delimiter."""
    said = re.match(r"\s*sep=([,;\t|])\s*$", lines[0]) if lines else None
    best, best_score = (",", False), (-1.0, 0)
    singles = sum(_is_number(line) for line in lines)
    for delimiter in (said.group(1),) if said else (",", ";", "\t", " "):
        for comma in ((False, True) if delimiter != "," else (False,)):
            split = [_split(line, delimiter) for line in lines]
            counts = [len(parts) for parts in split if _numeric_line(parts, comma)]
            if not counts:
                continue
            common = max(set(counts), key=counts.count)
            if common < 2:
                continue
            steady = counts.count(common) * (1.0 + 0.01 * common)
            if steady < best_score[0]:
                continue
            score = (steady, sum(_is_number(v, comma) for parts in split for v in parts))
            if score > best_score:
                best, best_score = (delimiter, comma), score
    if best_score[0] < 0 and singles >= 10:  # one value to a line: a log of just the height
        return ",", False
    return best


def read_text(path):
    """The (non-empty) lines of a flight log's text file. Raises LogError if it is not text."""
    try:
        size = os.path.getsize(path)
        if size > LARGEST:
            raise LogError(f"{os.path.basename(path)} is {size // 2**20} MB: too big to be a "
                           "flight log")
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise LogError(f"{os.path.basename(path)} could not be opened: {exc}") from exc
    from . import computers, fluctus      # computers builds on this module
    black_box = fluctus.lines(raw)        # a maker's own file that is read as it is
    if black_box is not None:
        return black_box
    advice = computers.raw_file(path)
    if advice:
        raise LogError(advice)
    if b"\x00" in raw[:4096] and raw[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        raise LogError(f"{os.path.basename(path)} is not a text file. Export the flight as CSV "
                       "from the flight computer's own software and open that.")
    return _lines_of(raw, path)


def read_table(path):
    """The table in a flight log's text file. Raises LogError if it holds none."""
    return parse_lines(read_text(path), os.path.basename(path))


def _lines_of(raw, path):
    """The text lines of the file's bytes: whatever ends them (some old software writes a bare
    carriage return), and none that are empty."""
    text = _decode(raw).replace("\r\n", "\n").replace("\r", "\n")
    lines = [line for line in text.split("\n") if line.strip()]
    if not lines:
        raise LogError(f"{os.path.basename(path)} is empty")
    return lines


def parse_lines(lines, name="the file"):
    delimiter, comma = _layout(lines[:_SAMPLE * 5])
    split = [_split(line, delimiter) for line in lines]
    # the data starts at the first of three number lines in a row
    numeric, start = [], None
    for i, parts in enumerate(split):
        numeric.append(_numeric_line(parts, comma))
        if i >= 2 and numeric[i - 2] and numeric[i - 1] and numeric[i]:
            start = i - 2
            break
    if start is None:
        raise LogError(f"no table of numbers was found in {name}")
    # after that, a line is a row when its first value is a number: quick on a long log (unless
    # the log's own first column is text, such as a date: then it is the whole line that counts)
    lead = all(_is_number(split[i][0], comma) for i in range(start, start + 3) if split[i])
    for parts in split[len(numeric):]:
        first = parts[0] if parts else ""
        numeric.append(bool(first.strip()) and (_is_number(first, comma) or not lead)
                       and _numeric_line(parts[:8], comma))
    counts = [len(split[i]) for i in range(start, min(len(split), start + _SAMPLE))
              if numeric[i]]
    width = max(set(counts), key=counts.count)
    heading = start - 1 if start > 0 and not numeric[start - 1] else None
    if heading is not None:
        header = [h.strip().lstrip("#").strip() for h in split[heading]]
        header += [f"col{i + 1}" for i in range(len(header), width)]
        preamble = lines[:heading]
    else:
        header = [f"col{i + 1}" for i in range(width)]
        preamble = lines[:start]
    rows = [parts for parts, is_number in zip(split[start:], numeric[start:]) if is_number]
    return Table(header=header, rows=rows, preamble=preamble, delimiter=delimiter,
                 decimal_comma=comma, has_header=heading is not None)
