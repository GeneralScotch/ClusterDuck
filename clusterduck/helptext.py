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
    ("design", "Set up: the design"),
    ("simulate", "Set up: the settings"),
    ("weather", "Weather"),
    ("sharing", "Sharing launch sites"),
    ("reports", "Results and charts"),
    ("view", "The 3D view"),
    ("review", "Review a flight"),
    ("ohduck", "Recover: finding a lost rocket"),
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
              "view": "view", "ohduck": "ohduck", "review": "review"}

# One or two sentences for each setting: what it does and what the blank or usual value means.
# The Simulate and Weather windows show these as tooltips and the Simulate page lists them.
SETTINGS = {
    # Monte Carlo
    "runs": "How many flights to fly, each with its own random scatter. More runs smooth the "
            "charts and the worst case but take longer. 300 is the usual starting point.",
    "seed": "Starts the random numbers. The same seed, design and settings give the same "
            "results; a new seed draws a different set of flights.",
    "speed": "How much of this computer to use. Several worker processes fly and draw side by "
             "side: minimum uses one core and leaves the computer free, high all but one core "
             "(the usual choice), maximum every core. The results are exactly the same at every "
             "speed, only the time differs. A small study has only a few batches to fly, so it "
             "cannot use many cores; more runs can. If little memory is free just now, all but "
             "maximum use fewer workers and a note under the speed says so; maximum uses every "
             "core as asked, and warns that the computer may slow down. This is kept for this "
             "computer, not in saved settings.",
    "aoa_limit": "An angle of attack above this is counted as too high in the report. "
                 "Usual value 10 degrees.",
    "min_speed": "Angle of attack is not scored while the rocket is slower than this, since "
                 "it means little near the pad. Usual value 10 m/s.",
    "drag_sigma": "How unsure the drag estimate is: each run's drag is scaled by a random amount "
                  "of this size (1 standard deviation). 0 leaves it as estimated. It widens the "
                  "spread of heights and landings. Usual value 16.",
    "normal_sigma": "How unsure the force that steadies and turns the rocket is, as a share of it. "
                    "It widens the spread of tilt and of how far the rocket turns into the wind.",
    "mass_sigma": "How unsure the mass without motors is. Small if the rocket was weighed. Usual value 1.",
    "cg_sigma": "How unsure the balance point without motors is, in millimetres. It changes the "
                "static margin from run to run.",
    "density_sigma": "How unsure the air density on the day is: temperature and pressure. Usual value 1.",
    "rail_sigma": "How far the rail's angle may be from the one set, in degrees. Usual value 1.",
    "chute_sigma": "How unsure the parachutes' and streamers' drag is. It widens descent times "
                   "and where the rocket lands.",
    "max_ascent": "How long a climb is followed when the study stops at apogee. A flight still "
                  "climbing then is cut off, and the report says so. Usual value 120 s; raise it "
                  "for very high flights.",
    "breakdown": "Also runs the study with only ignition scatter and with only thrust "
                 "noise, to show which of them matters more.",
    "sweep": "Repeats the study at several ignition scatters, to show how fast the results "
             "worsen as the motors light less together.",
    "sweep_levels": "The ignition scatters to try, in milliseconds, separated by spaces.",
    "terrain": "With a launch site set, downloads the heights of the land within 6 km of the "
               "pad (Terrain Tiles; kept in the output folder, so a second run does not download "
               "again) and lands every run on it, so a hill or valley changes where and how soon "
               "the rocket comes down. Switched off, or with no site or no internet, the ground "
               "is flat at the pad's height. A launch altitude you have not set is taken from "
               "it, with basic weather.",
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
                     "percentage. Usual value 3.8, as repeat motor tests found.",
    "burn_sigma": "How much the burn time differs from motor to motor, as a percentage. "
                  "Usual value 9.2, as repeat motor tests found.",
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
    "base_drag_cut": "Takes the area of each burning motor off the drag at the rocket's "
                     "base, which gives higher apogees. Off, the base drags in full under "
                     "thrust, as in OpenRocket.",
    "airframe_drag": "Under an open parachute or streamer, adds the drag of the airframe hanging "
                     "below it, as if it tumbled. Descents are slower and drift longer. Off, only "
                     "the canopies drag, as in OpenRocket. Flights compared so far fit better with "
                     "it on some rockets and worse on others.",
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
    "wind_from": "The compass direction the wind blows from (270 is a west wind). Blank means "
                 "the design's, or 270.",
    "wind_sigma": "How much the wind speed differs from run to run, in m/s. With levels or a "
                  "forecast the whole profile is shifted. 0 means none. Blank means 1.5, or none with a "
                  "forecast ensemble, whose members already differ.",
    "wind_dir_sigma": "How much the wind direction differs from run to run, in degrees. "
                      "0 means none.",
    "turbulence": "Gusts, as a percentage of the average wind (basic) or of the wind at "
                  "each height. 0 means a steady wind. Blank means the design's for the basic "
                  "model, and none for a forecast.",
    # Launch
    "rail_length": "The length of the launch rail, in metres. Blank means the design's, "
                   "or 1 m.",
    "rail_travel": "How far the rocket is held by the rail before it is free. Blank works "
                   "it out from the rail length and the position of the aft lug or button.",
    "rail_angle": "The tilt of the rail from vertical, in degrees. Blank means the "
                  "design's, or vertical.",
    "rail_azimuth": "The compass direction the rail leans towards, when it is tilted. Blank "
                    "means the design's: into the wind if it is set to launch into wind, else "
                    "its rod direction.",
    "roll": "How far the rocket is turned about its axis on the rail, in degrees. It "
            "matters when the motors or fins are not symmetric.",
    "site": "Where the rocket is launched from: the design's own site, a latitude and longitude "
            "typed under Launch, or a site from the list, which Choose… opens to search, add to "
            "and change. It is separate from the weather model, "
            "so any model can be flown at any site. It places the landing map, the 3D view's "
            "ground and OhDuck's maps, and Advanced weather is fetched for it.",
    # Launch site window
    "site_search": "Shows the sites with every word typed here in their name, short name or note.",
    "site_add": "Add a site of your own. It is kept on this computer, for every design.",
    "site_edit": "Change the name, position or note of the selected site.",
    "site_delete": "Take the selected site off the list. Built-in ones can be restored.",
    "site_restore": "Bring back the built-in sites you deleted, and undo your changes to the "
                    "others. The sites you added stay.",
    "site_name": "What the site is called in the list, in reports and in search packs.",
    "site_where": "Where the rocket flies from, as latitude and longitude in degrees (north and "
                  "east positive) or an OS or Irish grid reference. A grid reference gives the "
                  "middle of its square, so use 8 figures or more to be within 10 m.",
    "site_note": "Anything worth remembering about the site. The search looks here too.",
    "site_view_mine": "Your own list of launch sites, kept on this computer.",
    "site_view_community": "Sites that other ClusterDuck users have shared, fetched from GitHub. "
                           "Nothing is sent when you search it.",
    "site_share": "Send the selected site to the community list. A site as it came with "
                  "ClusterDuck, or as you added it from the list, has nothing of yours to send.",
    "site_shared": "The sites uploaded from this computer, and whether they have been approved.",
    "site_update": "See what has changed in the community list for sites you added from it.",
    "community_search": "Shows the sites with every word typed here in their name, club, note "
                        "or country.",
    "community_country": "Show the sites of one country only, by its two-letter code.",
    "community_near": "A position, a grid reference or the name of one of your sites: the list "
                      "is then in order of distance from it.",
    "community_within": "With a place under Near, leave out the sites further off than this.",
    "community_add": "See everything the list says about the selected site, and add it to yours.",
    "community_refresh": "Fetch the newest list now. It is fetched by itself when it is a day old.",
    "community_pad": "Which position to fly from: the site's own point, or a launch pad listed "
                     "for it.",
    "share_site_key": "The short name of the listed site that this changes.",
    "share_action": "Change the details, or say that the site is no longer used.",
    "share_site_name": "What the site is called in the list. Up to 80 characters.",
    "share_latitude": "Decimal degrees, north positive.",
    "share_longitude": "Decimal degrees, east positive (west of Greenwich is negative).",
    "share_country": "The country's two-letter code, such as GB, IE or US.",
    "share_note": "Anything a visitor should know. Do not put phone numbers or gate codes in it.",
    "share_club": "The club that flies there, if one does.",
    "share_website": "The club's or site's public web page, starting https://.",
    "share_ceiling_ft": "The height, in feet, that flights may reach there, if it has a limit.",
    "share_pads": "Exact launch pad positions, one a line as latitude, longitude, within 5 km "
                  "of the site.",
    "share_reason": "Why it should change, for whoever approves it.",
    "share_upload": "Sign in to GitHub with a short code and send this from ClusterDuck.",
    "share_browser": "Open the same form on GitHub with these details filled in.",
    "share_copy": "Copy the text, to send another way if you have no GitHub account.",
    "share_sign_out": "Forget the GitHub sign-in now. It is forgotten anyway when ClusterDuck "
                      "closes.",
    "lat": "The latitude of the launch site in degrees, north positive. Picking a site under "
           "Essentials fills this in. Blank means the design's, but a design still at "
           "OpenRocket's default site in Florida has none.",
    "lon": "The longitude of the launch site in degrees, east positive (west of Greenwich "
           "is negative).",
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
    "station": "The balloon sounding station. Blank means the nearest one.",
    "weather_refresh": "Download the weather again even if the same request is already kept. "
                       "Without this, a stored forecast is flown only after a window tells "
                       "you how old it is and you choose to keep it.",
    # Reports tab: the landing map
    "sigma": "Outline where each stage came down: the solid 1σ area holds about 39 % of its "
             "landings and the dashed 2σ area about 86 %. Each stage has its own colour.",
    "heatmap": "The stage the landing concentration chart shows: graded bands from light yellow "
               "where few runs came down to deep crimson where most did.",
    # View tab
    "view_camera": "Where you watch from: close behind any stage, from beside the pad, or "
                        "back far enough to see the whole flight. Drag the picture to look round, "
                        "turn the wheel to move nearer or further, and double-click to reset.",
    "view_speed": "How fast the flight plays: 1× is as it happens.",
    "view_graphics": "How good the picture is, and which extras it shows (for a logged flight, the "
                          "simulated flight beside it and its path line). Low is lightest on "
                          "the computer. Switching something off hides only that thing.",
    "view_again": "Fly the run again and download the map again, replacing this animation.",
    # Full screen
    "fullscreen_open": "Show this on the whole screen. Esc or F11 brings you back.",
    "fullscreen_close": "Leave full screen and go back to the window (Esc or F11).",
    "view_full": "Show the replay on the whole screen, with its own play bar. Space plays "
                      "and pauses, the arrows step between events, and Esc leaves.",
    # OhDuck tab
    "search_pack": "After the study, also make a search pack: a map of where every part would "
                   "come down for every way the recovery could fail, to take to the field on a "
                   "phone. See OhDuck in the help.",
    "ohduck_design": "Search for the design open in Set up, with the weather and rail set "
                     "there and the site and time given here.",
    "ohduck_open": "Open a search pack made earlier (its pack.npz). Its cases open at once and "
                   "need no network.",
    "ohduck_site": "Where the rocket was launched: type a grid reference, or latitude and "
                   "longitude, or press Choose… for the list of sites. Or the one set in Set up.",
    "ohduck_time": "When it flew or will fly, in UTC, such as 2026-07-12 13:00. The weather of "
                   "that time is then used. Blank uses the weather set in Set up.",
    "ohduck_prepare": "Make a search pack before the launch: maps for every way the recovery "
                      "could fail, saved as a page that works on a phone with no network.",
    "ohduck_detail": "How many runs are flown. Towards Detailed, more runs give smoother areas "
                     "and more runs that match what was seen, but take longer. It applies to "
                     "what is flown from now on: a search pack keeps the runs it was made with.",
    "ohduck_view": "Play the run that best fits what is marked and seen, in the 3D view.",
    "ohduck_export": "Save what is on screen as a page for a phone with no network, and as KML "
                     "and GPX.",
    "ohduck_incident": "Save what was marked, what was seen, the maps and where parts were found "
                       "in a dated folder.",
    "ohduck_case": "Pick one of the ways the recovery can fail. Or mark each event on the "
                   "timeline yourself.",
    "ohduck_fall": "With nothing open, a rocket either falls nose first, fast, or tumbles, "
                   "slower. If nobody saw which, the maps hold both.",
    "ohduck_clock": "If your video or log counts from some other moment, say what it reads at "
                    "liftoff or at apogee, and give the other times on that clock.",
    "ohduck_bias": "Parts found here before show how the forecast wind was out. Tick to shift "
                   "this search's wind the same way.",
    "ohduck_squares": "Number the squares to search, the likeliest first.",
    "ohduck_dots": "Show where each run came down.",
    "ohduck_aerial": "Show the saved aerial photo of this club field under the areas.",
    "ohduck_drag": "The share of the canopy's usual drag that was left: 100 % is whole.",
    "ohduck_spread": "How far out the time or height may be. Blank allows 2 s for a time, and "
                     "for a height 30 m or a fifth of it, whichever is more.",
    "ohduck_takes": "Which half the parachutes stayed with when the cord broke.",
    "ohduck_observations": "Add something that was seen or measured. The runs that match it "
                           "count for more.",
    # Review
    "review_open": "Choose the log a flight computer recorded. A CSV exported by the computer's own "
                   "software is read; for most, the columns are recognised by their headings.",
    "review_computer": "The flight computer the log is read as. It is worked out from the file; "
                       "if it is wrong or could not be told, choose the right one and its "
                       "columns and units are filled in for you to check. 'Other / not listed' "
                       "goes by the headings alone.",
    "review_flights": "The file holds more than one flight (or the computer restarted): choose which to look "
                      "at.",
    "review_trace": "Click the height curve to pick a moment, then add an event there.",
    "review_add": "The kind of event to add, and the seconds after liftoff to put it at: click the height "
                  "curve or double-click the line of the log to fill the time in. 'Set kind' changes the "
                  "kind of the event picked.",
    "review_delete": "Delete the event picked (it can be brought back with Undo edits).",
    "review_undo": "Put the event picked back as it was found, or bring back one that was deleted.",
    "review_again": "Look at the log again. What you added, moved or deleted stays as it is.",
    "review_offset": "Times are measured from the liftoff found in the log. If that came a little early or "
                     "late, move it here: every time after liftoff moves with it.",
    "review_pair": "Say which simulated event the logged one picked is: click the simulated one on the "
                   "line below, then Pair.",
    "review_unpair": "Leave the logged event picked without a simulated partner.",
    "review_source": "What to compare the flight with: the design and settings in the Set up tab as they are "
                     "now, a simulation saved from it (.cdsim), a finished report, or the search set up in "
                     "Recover: OhDuck!. The first three fly the nominal run (nothing scattered); the "
                     "search flies its run that fits best what you marked and saw. A report or a search "
                     "also has the spread of its runs, to say how usual the flight was.",
    "review_replay": "Watch the flight in 3D with the simulated flight beside it as a pale ghost. The rocket "
                     "is placed from the log; the motors, parachutes and stages that have left follow the "
                     "simulation, timed by the events matched between the two.",
    "review_gyros": "For a log with gyros: how the rocket is turned in the 3D replay. 'Find the nose' takes "
                    "the axis that the motors push along (from the three-axis accelerometer); if the board "
                    "reads the other way round, or has no three-axis accelerometer, say which axis points "
                    "at the nose. Which way the rocket leaned is fitted to its path of flight, so a nearly "
                    "straight flight only gets its spin from the gyros. 'Don't use the gyros' draws the "
                    "nose along the path.",
    "review_weather": "'Of the launch day' uses the weather recorded for the day and place of the launch "
                      "(downloaded: a launch time such as 2026-07-12 13:00 is needed, and the place is taken "
                      "from the log's GPS if it has one). 'As set in Set up' uses the weather chosen in Set "
                      "up. Only the Set up tab and saved simulations use this.",
    "review_fly": "Fly the simulation again with these choices (or stop one that is flying).",
    "review_rank": "Fly every way of going wrong that the OhDuck search knows, and what you have marked "
                   "there, and list them by how well each gives what this log shows: apogee, how fast "
                   "it fell, when and where it landed.",
    "review_chart": "What to draw. Point at a chart to read off both flights at that moment. The ground "
                    "track needs a log with GPS.",
    "review_save_table": "Save the table as a CSV file, to open in a spreadsheet.",
    "review_save_charts": "Save every chart of the flight against the simulation as one picture (PNG).",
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
              "Rocket overrides": ("no_saved_calibration", "base_drag_cut", "airframe_drag"),
              "Recovery": ("descent", "search_pack", "terrain")}
    labels = {"breakdown": "Compare the sources of scatter", "sweep": "Sweep ignition scatter",
              "sweep_levels": "Sweep levels", "fail_motor": "Motors forced to fail",
              "no_saved_calibration": "Ignore mass and CG saved by OpenRocket",
              "base_drag_cut": jobs.LABELS["base_drag_cut"],
              "airframe_drag": jobs.LABELS["airframe_drag"],
              "descent": "Fly the descent", "search_pack": "Make a search pack too",
              "terrain": "Land on the real terrain"}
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
