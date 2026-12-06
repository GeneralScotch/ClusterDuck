"""The designs opened lately, remembered in the user's settings folder."""

from __future__ import annotations

import json
import os

from .. import safety

LIMIT = 8


def _path():
    return os.path.join(safety.config_folder(), "recent.json")


def _read():
    try:
        with open(_path(), encoding="utf-8") as handle:
            paths = json.load(handle)
        return [p for p in paths if isinstance(p, str)]
    except (OSError, ValueError, TypeError):
        return []


def designs():
    """The remembered designs that still exist, newest first."""
    return [p for p in _read() if os.path.isfile(p)]


def add(path):
    """Put a design first. A folder that cannot be written only means it is not remembered."""
    path = os.path.abspath(path)
    same = os.path.normcase(path)
    paths = [path] + [p for p in _read() if os.path.normcase(p) != same]
    try:
        os.makedirs(safety.config_folder(), exist_ok=True)
        with open(_path(), "w", encoding="utf-8") as handle:
            json.dump(paths[:LIMIT], handle)
    except OSError:
        pass
