"""How the window was left, remembered in the user's settings folder."""

from __future__ import annotations

import json
import os

from .. import safety


def _path():
    return os.path.join(safety.config_folder(), "window.json")


def load():
    try:
        with open(_path(), encoding="utf-8") as handle:
            values = json.load(handle)
        return values if isinstance(values, dict) else {}
    except (OSError, ValueError):
        return {}


def save(**values):
    """A folder that cannot be written only means the choice is not remembered."""
    try:
        os.makedirs(safety.config_folder(), exist_ok=True)
        merged = dict(load(), **values)
        with open(_path(), "w", encoding="utf-8") as handle:
            json.dump(merged, handle)
    except OSError:
        pass
