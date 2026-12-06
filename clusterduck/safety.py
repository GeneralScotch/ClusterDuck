"""The safety notice, shared by the README, the report, the command line and the window.

The window shows it once, the first time it is opened, and remembers the acknowledgement in a
small file in the user's settings folder. Raising VERSION shows it again after a change.
"""
import json
import os

TITLE = "Safety notice"
VERSION = 1

SHORT = ("ClusterDuck estimates and compares flights; it does not show that a rocket is safe "
         "to fly. You are responsible for every flight decision.")

POINTS = (
    "ClusterDuck estimates and compares flights. It cannot show that a rocket is safe to fly, "
    "and it is not a safety certification or a substitute for a range safety review or flight "
    "testing.",
    "Its results have been checked against OpenRocket, not against real flight data, and some "
    "known issues are still open (see docs/STRESS_TEST_FINDINGS.md in the ClusterDuck folder).",
    "You are responsible for every flight decision. Follow your national rules and safety codes "
    "(in the UK, the UKRA Safety Code and the CAA's rules; in the US, the NAR or Tripoli safety "
    "codes) and your range safety officer.",
    "ClusterDuck comes with no warranty, as set out in its MIT licence; its authors are not "
    "liable for any harm or damage from its use.",
)


def config_folder():
    """Where the window keeps its settings; CLUSTERDUCK_CONFIG_DIR overrides it (for tests)."""
    folder = os.environ.get("CLUSTERDUCK_CONFIG_DIR")
    if folder:
        return folder
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "ClusterDuck")


def _path():
    return os.path.join(config_folder(), "safety.json")


def acknowledged():
    """Whether the window's user has accepted this version of the notice."""
    try:
        with open(_path(), encoding="utf-8") as f:
            return int(json.load(f).get("version", 0)) >= VERSION
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def acknowledge():
    """Remember the acknowledgement. A folder that cannot be written only means asking again."""
    try:
        os.makedirs(config_folder(), exist_ok=True)
        with open(_path(), "w", encoding="utf-8") as f:
            json.dump({"version": VERSION}, f)
    except OSError:
        pass
