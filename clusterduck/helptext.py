"""The window's help: topic pages in clusterduck/help/*.md and a line of help for each setting.

No window code here, so the pages and links can be checked without a screen.

A page is a small subset of markdown: "# " "## " headings, "- " bullets, "1. " numbered items,
**bold**, *italic*, `code`, and links.  A link to another page is [text](help:topic) or
[text](help:topic#heading); anything else is a web address.  A page may hold the line
{{settings}}, which is replaced by a list of every setting, taken from SETTINGS.
"""

from __future__ import annotations

import os
import re

FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "help")

# (id, title) in the order the topic list shows them
TOPICS = (
    ("start", "Getting started"),
    ("design", "The Design tab"),
    ("simulate", "The Simulate tab"),
    ("weather", "Weather"),
    ("reports", "Reports and charts"),
    ("animation", "The View tab"),
    ("recovery", "Recovery and descent"),
    ("staging", "Staging and boosters"),
    ("curves", "Thrust curves"),
    ("files", "Saving and loading"),
    ("keys", "Keyboard shortcuts"),
    ("limits", "Limits and safety"),
    ("trouble", "Troubleshooting"),
    ("glossary", "Glossary"),
)
TITLES = dict(TOPICS)
TAB_TOPICS = {"design": "design", "simulate": "simulate", "reports": "reports",
              "animation": "animation"}

# One or two sentences for each setting: what it does and what the blank or usual value means.
# The Simulate and Weather windows show these as tooltips and the Simulate page lists them.
SETTINGS = {
    # Monte Carlo
    "runs": "How many flights to fly, each with its own random scatter. More runs smooth the "
            "charts and the worst case but take longer. 300 is the usual starting point.",
    "seed": "Starts the random numbers. The same seed, design and settings give the same "
            "results; a new seed draws a different set of flights.",
    "aoa_limit": "An angle of attack above this is counted as too high in the report. "
                 "Usual value 10 degrees.",
    "min_speed": "Angle of attack is not scored while the rocket is slower than this, since "
                 "it means little near the pad. Usual value 10 m/s.",
    "breakdown": "Also runs the study with only ignition scatter and with only thrust "
                 "noise, to show which of them matters more.",
    "sweep": "Repeats the study at several ignition scatters, to show how fast the results "
             "worsen as the motors light less together.",
    "sweep_levels": "The ignition scatters to try, in milliseconds, separated by spaces.",
    # Ignition
    "ignition_sigma": "How far apart in time the motors light, as a standard deviation in "
                      "milliseconds. 0 lights them together. Usual value 50.",
    "ignition_dist": "The shape of the ignition scatter: normal (bell curve), uniform "
                     "(equally likely anywhere in a range), exponential or lognormal "
                     "(a few very late motors).",
    "fail_prob": "The chance, as a percentage, that each motor does not light at all.",
    "airstart_sigma": "Scatter of the delay before a motor that waits for the stage below "
                      "lights. Blank means the same as the ignition scatter.",
    "airstart_fail": "The chance that a motor that waits for the stage below does not "
                     "light. Blank means the same as the chance a motor fails.",
    "airstart_max_tilt": "A motor that waits for the stage below is not lit if the rocket "
                         "is tilted more than this from vertical, as a flight computer "
                         "with a tilt lockout would. 0 means no limit.",
    "separation_sigma": "Scatter of the delay before a stage or booster set separates, "
                        "in milliseconds. 0 means none.",
    "fail_motor": "Ticked motors never light in any run: a what-if for one motor out. "
                  "Tick none for the normal study.",
    # Thrust curve
    "noise": "Random wobble added to each motor's thrust curve, as a percentage of its "
             "thrust. Usual value 5.",
    "noise_tau": "How quickly that wobble changes, in milliseconds. A longer time gives "
                 "slower swings. Usual value 30.",
    "impulse_sigma": "How much the total impulse differs from motor to motor, as a "
                     "percentage. Usual value 3.",
    "burn_sigma": "How much the burn time differs from motor to motor, as a percentage. "
                  "Usual value 3.",
    "misalign": "How far each motor's thrust may point away from the rocket's axis, as a "
                "standard deviation per axis in degrees. 0 means none.",
    # Rocket overrides
    "dry_mass": "Your measured mass without motors, in grams. Blank means the mass worked "
                "out from the design (or saved by OpenRocket).",
    "dry_cg": "Your measured balance point without motors, in millimetres from the nose "
              "tip. Blank means the one worked out from the design.",
    "cd": "A fixed drag coefficient instead of the one worked out at each speed. Leave "
          "blank unless you have a measured value.",
    "no_saved_calibration": "Ignore the mass and centre of gravity that OpenRocket saved "
                            "in the file and work them out from the components instead.",
    # Recovery
    "delay_sigma": "Scatter of the time from burnout to the ejection charge, in the units "
                   "chosen below. 0 means every charge fires on its rated delay.",
    "delay_units": "Whether the ejection delay scatter is in seconds (s) or a percentage "
                   "of each motor's rated delay (pct).",
    "delay_dist": "The shape of the ejection delay scatter: normal, uniform (within plus or "
                  "minus the scatter) or lognormal.",
    "charge_fail": "The chance, as a percentage, that a motor's ejection charge does not "
                   "fire.",
    "descent": "Fly each run on past apogee to the ground under the design's parachutes and "
               "streamers. Untick to stop every run at apogee, which is faster.",
    # Wind
    "weather": "How the wind and air are described. Auto follows the design. Set up… shows "
               "the choices and what the next run will fly.",
    "wind": "The average wind speed at every height, for the basic model. Blank means the "
            "design's, or 2 m/s.",
    "wind_from": "The compass direction the wind blows from (270 is a west wind).",
    "wind_sigma": "How much the wind speed differs from run to run, in m/s. With levels or a "
                  "forecast the whole profile is shifted. 0 means none.",
    "wind_dir_sigma": "How much the wind direction differs from run to run, in degrees. "
                      "0 means none.",
    "turbulence": "Gusts, as a percentage of the average wind (basic) or of the wind at "
                  "each height. 0 means a steady wind.",
    # Launch
    "rail_length": "The length of the launch rail, in metres. Blank means the design's, "
                   "or 1 m.",
    "rail_travel": "How far the rocket is held by the rail before it is free. Blank works "
                   "it out from the rail length and the position of the aft lug or button.",
    "rail_angle": "The tilt of the rail from vertical, in degrees. Blank means the "
                  "design's, or vertical.",
    "rail_azimuth": "The compass direction the rail leans towards, when it is tilted.",
    "roll": "How far the rocket is turned about its axis on the rail, in degrees. It "
            "matters when the motors or fins are not symmetric.",
    "altitude": "The height of the launch site above sea level, in metres. Blank means the "
                "design's, or the weather model's ground height.",
    # Weather window
    "wind_levels": "Wind at several heights. Each row is an altitude, a speed, the "
                   "direction the wind comes from and optional turbulence.",
    "altitude_ref": "Whether the level altitudes are above sea level or above the launch "
                    "site. Automatic follows the design.",
    "launch_temp": "The air temperature at the launch site, in degrees Celsius. Blank means "
                   "the standard atmosphere.",
    "launch_pressure": "The air pressure at the launch site, in hectopascals (millibars). "
                       "Blank means the standard atmosphere.",
    "weather_source": "Where the wind and air come from: a live forecast, an ensemble of "
                      "forecasts, a past forecast, a balloon sounding, your own CSV file, "
                      "weather from an earlier run, or the standard atmosphere.",
    "weather_file": "A CSV file, a saved weather.json or a sounding page (a file or web "
                    "address), depending on the source.",
    "weather_model": "Which forecast model to use. Automatic picks the best one for the "
                     "date and place.",
    "launch_date": "When the rocket will fly, in UTC: click the date to pick a day from the "
                   "calendar, then set the hour. Blank means now.",
    "lat": "The latitude of the launch site in degrees, north positive. Blank means the "
           "design's, but a design still at OpenRocket's default site in Florida is refused.",
    "lon": "The longitude of the launch site in degrees, east positive (west of Greenwich "
           "is negative).",
    "station": "The balloon sounding station. Blank means the nearest one.",
    "weather_refresh": "Download the weather again even if the results folder already has "
                       "the same request saved.",
    # Reports tab: the landing map
    "sigma": "Outline where each stage came down: the solid 1σ area holds about 39 % of its "
             "landings and the dashed 2σ area about 86 %. Each stage has its own colour.",
    "heatmap": "The stage the landing concentration chart shows: graded bands from light yellow "
               "where few runs came down to deep crimson where most did.",
    # View tab
    "animation_camera": "Where you watch from: close behind any stage, from beside the pad, or "
                        "back far enough to see the whole flight. Drag the picture to look round, "
                        "turn the wheel to move nearer or further, and double-click to reset.",
    "animation_speed": "How fast the flight plays: 1× is as it happens.",
    "animation_graphics": "How good the picture is, and which extras it shows. Low is lightest on "
                          "the computer. Switching something off hides only that thing.",
    "animation_again": "Fly the run again and download the map again, replacing this animation.",
}


def topic_ids():
    return [topic for topic, _ in TOPICS]


def read(topic):
    """The text of a topic's page, or "" when there is none."""
    try:
        with open(os.path.join(FOLDER, topic + ".md"), encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""


def page(topic):
    """The topic's page, with {{settings}} filled in."""
    text = read(topic)
    if "{{settings}}" in text:
        text = text.replace("{{settings}}", settings_list())
    return text


def settings_list():
    """Every setting with its help, grouped as the Simulate tab groups them."""
    from .gui import jobs  # imported late: it pulls in the whole simulator

    groups = {}
    for entry in jobs.FIELDS:
        groups.setdefault(entry.group, []).append((entry.label, SETTINGS.get(entry.key, "")))
    extras = {"Monte Carlo": ("breakdown", "sweep", "sweep_levels"), "Ignition": ("fail_motor",),
              "Rocket overrides": ("no_saved_calibration",), "Recovery": ("descent",)}
    labels = {"breakdown": "Compare the sources of scatter", "sweep": "Sweep ignition scatter",
              "sweep_levels": "Sweep levels", "fail_motor": "Motors forced to fail",
              "no_saved_calibration": "Ignore mass and CG saved by OpenRocket",
              "descent": "Fly the descent"}
    for group, keys in extras.items():
        groups[group] += [(labels[key], SETTINGS[key]) for key in keys]
    lines = []
    for group, rows in groups.items():
        lines.append(f"### {group}")
        lines += [f"- **{label}.** {text}" for label, text in rows]
    return "\n".join(lines)


LINK = re.compile(r"\]\(help:([a-z]+)(?:#[^)]*)?\)")


def links(topic):
    """The pages a page links to."""
    return LINK.findall(read(topic))
