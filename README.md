# ClusterDuck

Monte Carlo simulation of a clustered-motor OpenRocket design: how scattered
ignition times and noisy thrust curves move the **centre of thrust**, and what
that does to **angle of attack**, **stability** and the flight.

> **Safety:** ClusterDuck estimates and compares flights; it does not show that a
> rocket is safe to fly. You are responsible for every flight decision. Read the
> [safety notice](#safety) before use.

## Setup

Needs Python 3.9 or newer, with Tk (included in the python.org installer).

```powershell
python -m pip install -r requirements.txt
```

## The window

Double-click **`ClusterDuck.pyw`** (or run `python -m clusterduck` with nothing
after it).

The strip at the top shows the loaded design, its motor count, its static margin
at liftoff (flagged below 1 calibre), the launch site (amber while it is still
OpenRocket's default in Florida) and the weather; click the site or the weather
to change it. Its *Run simulation* button runs from anywhere and turns into
*Cancel run* while a run goes on, with a bar under it showing how far it has got.
The *File* menu opens designs, including recent ones. *Dark mode* (the *View*
menu) switches to dark greys and is remembered; the rocket drawing follows it and
the charts stay on white. Shortcuts: Ctrl+O to open, Ctrl+R to run, Ctrl+S /
Ctrl+L to save / load a simulation, Ctrl+D for dark mode, Ctrl+1 to 3 for the
spaces, Ctrl+4 for the 3D view, Ctrl+5 for Review, F1 for help.

The *File* menu also saves your work, in the `simulations` folder by default:

- *Save settings…* / *Load settings…* keep only the settings of the run (a `.cdconfig`
  file), to reuse with any design. Loading leaves the design as it is.
- *Save simulation…* / *Load simulation…* keep the settings together with a copy
  of the design, its motor configuration, your own `.eng` / `.rse` thrust curves
  and any weather file (a `.cdsim` file). Loading unpacks the copies into
  `simulations/opened/` and opens the design from there, so a simulation file can
  be moved to another computer.

The window has three spaces:

- **Set up**: open a `.ork` file and check its mass, balance and motors at the
  top; below, the settings of the run, with pages for the motors, the rocket data
  and your own thrust curves, and beside them *This run*, which says what the run
  will do (runs and cores, the time it should take once the design has run on this
  computer, memory, weather, site and rail).
- **Results**: every report under `results`, grouped by design and with a box to
  find one, and for the report open its results, charts, 3D view, rocket, worst
  runs, every run and settings.
- **Recover**: OhDuck!, where to look for a lost rocket: see
  [OhDuck](#ohduck-finding-a-lost-rocket).
- **Review**: open the log a flight computer recorded and compare it with the
  simulation: see [Review](#review-comparing-a-flight-with-the-simulation).

**Help is built in.** Press **F1** for the page about the part of the window you are in, or open
the *Help* menu: getting started, every setting, the weather models, how to read the
charts, troubleshooting and a glossary. Hover over a setting for a line about it,
and use the **?** beside each group of settings or in the Weather window. This
README covers the setup, the command line and the method.

## Review: comparing a flight with the simulation

**Review** reads the log of a flight computer (press *Open flight log*, or drag the file
onto it), finds the events of the flight in it, and compares it with a simulated flight:
the design in Set up as it is, a saved simulation, a finished report (which also says
how usual the flight was among its Monte Carlo runs), or the search set up in
[OhDuck](#ohduck-finding-a-lost-rocket). F1 there has the full guide.

- **Computers.** Read as the maker's own software writes them, and checked against real
  files: Altus Metrum (AltosUI CSV), Featherweight (the Blue Raven app and Raven
  Interface Program CSVs, and the GPS tracker), PerfectFlite (the StratoLogger, SL100,
  Pnut and Alt15K text exports), Eggtimer (the Quantum), Entacore (AIM XTRA),
  the Altimeter Cloud Mercury and the Silicdyne Fluctus (black box `.fbb` files).
  Also recognised, but not yet checked against a real file: the original Eggtimer and
  the Proton, the Missile Works RRC3 and the Fluctus CSV export. The computer is worked
  out from the file; *Read as* shows it and changes it. When it cannot be told, choose
  it from a list, or say which column is which. Raw binary files cannot be read:
  export the flight as CSV.
- **Events.** Liftoff, burnout, ignition, ejection charge, apogee, parachute opening
  and landing, each saying whether the computer logged it or it was found from the
  data, and how sure that is. Drag, add, delete or pair any of them. Charges that fire
  within a few seconds of each other (an output repeated for redundancy) count once.
- **Compare.** Charts of height, speed, acceleration, Mach number, descent rate and
  the GPS ground track over the simulation's, a table of the differences, and
  suggestions (a drag and an impulse factor) that are only shown, never applied.
  The table saves as CSV and the charts as a picture.
- **3D replay.** The flight in the [3D view](#3d-view) with the simulation as a pale
  ghost beside it. The rocket's height and ground track are the log's; its nose follows
  the flight path, or the gyros where the log has them (the nose axis is found from the
  accelerometer, and how the rocket leaned is fitted to its path).
- **The OhDuck search.** The log beside the run of the search that fits best what you
  marked and saw, so a flight that went wrong can be compared too. **Which failure?**
  holds every failure the search knows against the log (apogee, descent rates, when and
  where it landed) and lists the best fits first, saying when the log cannot tell two
  apart. The log never changes the search.
- **Saving.** *File*, *Save review* keeps the log, your edits and the comparison in
  one `.cdreview` file, which opens on another computer.

A comparison does not show that a rocket is safe to fly.

## 3D view

The **3D view** page of a report in Results replays one of its flights in
3D: the run nearest the median apogee, time to apogee and landing point. It is made
only when you press *Create animation*, and shows every ignition, burnout,
separation and parachute, with a camera for each stage and booster, one beside the
pad and one over the whole flight, play and pause, speeds from 0.1x to 50x, and an
information bar with the motors, attitude, event timeline, speed and altitude.
The *Graphics* menu sets the quality and switches single things on and off.

With a launch site, the ground round it is drawn in 3D: heights from the
[Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) on Amazon's public
data and pictures from Esri World Imagery, downloaded when the animation is made.
Asking for them tells those services roughly where the site is. The ground is only
to look at in a study, which lands everything at the pad's height, but the animation
flies its run again down onto it, so the rocket lands on the real ground.

The 3D picture uses OpenGL as Windows provides it, so it needs Windows; nothing
extra is installed. The data can be made anywhere:

```powershell
python -m clusterduck --animate results/myrocket
```

## Command line

Run these from the ClusterDuck folder.

The bundled example (three D12-style motors in a ring):

```powershell
python -m clusterduck --demo --open
```

Your own design:

```powershell
python -m clusterduck myrocket.ork --runs 500 --open
```

Check what was read from the file, and which curves were chosen, before simulating:

```powershell
python -m clusterduck myrocket.ork --info
```

## Example designs

*Open example…* (in Set up or the *File* menu) opens a file picker in the
`examples` folder. It holds:

- `demo_cluster.ork` (3 x D12) and `mixed38_cluster.ork` (three different 38 mm motors).
- Six complete designs with recovery, each set up to show one feature:
  `starter_G80T` (single motor), `cluster_4xH128W`, `cluster_7xG80T`,
  `airstart_I284W_2xH128W` (outboard motors lit at the centre motor's burnout),
  `two_stage_I435T_I284W` and `dual_deploy_K1100T` (drogue at apogee, main at
  250 m).
- `hydra.ork`: a two-stage cluster with two side boosters (9 x I200W core,
  3 x I200W sustainer, 3 x H128W in each side booster), dual deploy on every
  part. It carries OpenRocket's saved flight to compare against.

## Thrust curves

`.ork` files do not contain thrust curves, so ClusterDuck carries a copy of
OpenRocket's motor database in `motors/openrocket_motors.db`. For each motor it
takes the first of:

1. a `.eng` or `.rse` file of your own with that name (given with `--motors`, or
   lying next to the design);
2. the exact curve the design was saved with, which OpenRocket identifies by a
   fingerprint stored in the `.ork` file;
3. the database curve with that name and manufacturer. Where a motor has several,
   certification data is preferred over manufacturer and user-contributed data,
   unless it disagrees with the motor's listed total impulse by more than 10 %.

Looser matches (same class and thrust, or another manufacturer) are reported as a
warning. If nothing fits, a rough curve is guessed from the motor name and the
report says so. Curve files you added inside OpenRocket are used as well.

After OpenRocket has downloaded newer motor data, refresh the copy with *Update
motors from OpenRocket* in the window, or:

```powershell
python -m clusterduck --update-motors
```

To use curve files from elsewhere, such as
[thrustcurve.org](https://www.thrustcurve.org) or your own test stand:

```powershell
python -m clusterduck myrocket.ork --motors mycurves
```

`--no-motor-database` ignores everything from OpenRocket.

## Weather

There are three weather models, chosen with `--weather` or *Weather model* in the
window:

| Model | Wind | Temperature and pressure |
|---|---|---|
| `basic` | one speed and direction at every height | standard atmosphere |
| `multilayer` | levels of speed, direction and turbulence, as OpenRocket's multi-level wind | standard atmosphere, or OpenRocket's extended version from the conditions at the launch site |
| `advanced` | forecast, measured or your own wind at many heights | from the same source |

`auto`, the default, flies `multilayer` if the design's saved simulation uses a
multi-level wind (or you give `--wind-levels`), and `basic` otherwise. With `basic`,
the wind's speed, direction and gusts are those saved in the design, unless you give
your own, and so is the way the rail leans: towards the wind if the design is set to
launch into it, else along its saved rod direction.
`--wind-sigma` and `--wind-dir-sigma` scatter the wind from run to run in every
model; with levels or a profile, the whole of it is shifted and turned.

Reports of `multilayer` and `advanced` runs have a **Weather** chart: wind speed,
wind direction and air temperature against height above the launch site, with the
nominal run, the median run, the 5th to 95th percentile and the median apogee. It
shows mean values, without gusts. Without wind scatter or an ensemble every run
flies the same mean weather, so there is no spread to draw.

### Multilayer

Levels come from the design, or from you as `altitude,speed,from[,turbulence]`
(m, m/s, the compass direction the wind blows from, m/s), typed or in a CSV file:

```powershell
python -m clusterduck myrocket.ork --weather multilayer --wind-levels 0,3,270,0.3 500,7,290,0.8
```

The wind is blended between levels and held beyond the lowest and highest. Each
level has its own gusts, made as OpenRocket makes them. Level altitudes are above
sea level (`--altitude-ref msl`) or above the launch site (`agl`).
`--launch-temp` and `--launch-pressure` set the conditions at the site. `--wind`
and `--turbulence` are not used.

### Advanced

| `--weather-source` | What it is | Needs |
|---|---|---|
| `forecast` (default) | [Open-Meteo](https://open-meteo.com): the Met Office UKV 2 km model up to 2 days ahead (its global model above 6 km), the Met Office global model up to 7 days, then NOAA GFS | site |
| `ensemble` | the ECMWF ensemble (51 members), or NOAA's (31) with `--weather-model gfs`; each run flies one member | site |
| `past` | what was forecast for a past time, back to 23 March 2021: the Met Office global model from 12 August 2024 (its archive has no weather over height before then), NOAA GFS for earlier dates or when the Met Office one is missing; `--weather-model` picks one | site and date |
| `sounding` | a [University of Wyoming](https://weather.uwyo.edu/upperair/sounding.html) balloon ascent at 00 or 12 UTC from Lerwick, Albemarle, Watnall, Camborne, Herstmonceux or Castor Bay (the nearest, or `--station`); or a web address or saved page given with `--weather-file` | site, station or file |
| `custom` | a CSV file with `altitude_m` (above sea level) and any of `temperature_c`, `pressure_hpa`, and `wind_speed_ms` with `wind_from_deg` | `--weather-file` |
| `saved` | the `weather.json` an earlier run left behind | `--weather-file` |
| `standard` | the standard atmosphere, calm | |

The forecast for a site now, and the spread an ensemble gives:

```powershell
python -m clusterduck myrocket.ork --weather advanced --lat 52.9 --lon -1.2
```

```powershell
python -m clusterduck myrocket.ork --weather advanced --weather-source ensemble --lat 52.9 --lon -1.2
```

* `--launch-date "YYYY-MM-DD HH:MM"` picks the launch time, in UTC; left out, it
  means now.
* The site is `--lat` and `--lon`, else the design's. `--site` picks a UK club
  field instead: `ears` (Elsworth), `mrc` (Twycross), `sara` (Fairlie Moor),
  `fog` (Redwick), `bishopscourt`, `gortin`, `nwr` (Out Rawcliffe), `larf`
  (Heckington) or `mach` (Machrihanish); *Choose…* beside *Launch site*
  in Set up opens the same list, to search, add to and change; `--site` takes
  your own sites too, by the short name `--help` gives. Your sites and changes
  to the list are kept in `sites.txt` in the settings folder
  (`%APPDATA%\ClusterDuck`, or `~/.config/ClusterDuck`), plain text that can be
  read and changed by hand as well.
* The same window has a **Community list** of sites that other users have shared
  ([ClusterDuck-Sites](https://github.com/GeneralScotch/ClusterDuck-Sites)):
  search it, add a site to your own list, or press **Share…** to send one of yours.
  Uploading signs you in to GitHub with a short code; the sign-in is not saved. Shared
  sites are approved by the maintainer but not measured, so check them yourself.
  Some of these points
  are a postcode or village, so near the field but not on it. The site is not
  part of the weather: it applies to every model, placing the landing map, the 3D
  ground and OhDuck's maps, so `--weather basic --site sara` flies a single wind at
  Fairlie Moor. A design still at
  OpenRocket's default site, in Florida, is refused until you give one. If
  neither you nor the design gives a launch altitude, the weather model's ground
  height is used.
* `--turbulence` adds gusts in proportion to the wind at each height. `--wind` is
  not used.
* Downloads happen when the run starts. The site and time (or the station) are
  sent to Open-Meteo or the University of Wyoming; nothing about the rocket is.
  What arrives is kept as `weather.json` in the results folder and in the `weather`
  folder of the settings folder (`%APPDATA%\ClusterDuck`, or `~/.config/ClusterDuck`),
  and used again for the same request, so a new results folder does not download it
  twice. A forecast is used however old it is: the run says how old, and
  `--weather-refresh` downloads a fresh one. The window asks before using an old
  forecast. A live forecast is deleted a week after its launch time; past forecasts and
  soundings are kept.

## Useful options

| Option | Meaning | Default |
|---|---|---|
| `--ignition-sigma MSEC` | ignition scatter | 50 ms |
| `--ignition-dist` | `normal`, `uniform`, `exponential`, `lognormal` | normal |
| `--noise PCT` / `--noise-tau MSEC` | random noise on each thrust curve | 5 % / 30 ms |
| `--impulse-sigma PCT`, `--burn-sigma PCT` | motor-to-motor total impulse and burn time | 3.8 %, 9.2 % |
| `--fail-prob PCT` | chance each motor does not light | 0 % |
| `--fail-motor N` | force motor N to fail (what-if) | |
| `--misalign DEG` | thrust misalignment | 0 |
| `--sweep 0 25 50 100` | repeat at several ignition scatters | off |
| `--no-descent` | stop every run at apogee instead of flying the descent | descent flown when the design has a parachute or streamer |
| `--delay-sigma` / `--delay-units` | ejection delay scatter, in `s` or `pct` of each motor's rated delay | 0, s |
| `--delay-dist` | `normal`, `uniform` (within +/- the scatter), `lognormal` | normal |
| `--charge-fail PCT` | chance each motor's ejection charge does not fire | 0 % |
| `--airstart-sigma MSEC` | scatter of the delay before a motor that waits for the stage below lights (see [Staging](#staging-and-air-starts)) | as `--ignition-sigma` |
| `--airstart-fail PCT` | chance such a motor does not light | as `--fail-prob` |
| `--airstart-max-tilt DEG` | such a motor is not lit if the rocket is tilted more than this from vertical | 0 (no limit) |
| `--separation-sigma MSEC` | scatter of the delay before a stage separates | 0 |
| `--weather` | weather model (see [Weather](#weather)) | auto |
| `--wind`, `--wind-from`, `--wind-sigma`, `--turbulence` | basic wind | from the .ork, else 2 m/s from the west with no gusts; speed scattered by 1.5 m/s (not with a forecast ensemble) |
| `--rail-length`, `--rail-angle`, `--rail-azimuth` | launch rail, and the way it leans | from the .ork, else 1 m vertical |
| `--base-drag-cut` | less base drag while motors burn (see [Limits](#limits)) | off |
| `--airframe-drag` | under a parachute, count the drag of the airframe hanging below it | off |
| `--drag-sigma`, `--normal-sigma`, `--mass-sigma`, `--density-sigma`, `--chute-sigma` (PCT), `--cg-sigma MM`, `--rail-sigma DEG` | run-to-run uncertainty of the model itself | drag 16, mass 1, density 1, rail 1; others 0 |
| `--max-ascent S` | longest ascent followed when the study stops at apogee | 120 s |
| `--lat`, `--lon` or `--site` | launch site, with any weather model | the .ork's site |
| `--rail-travel M` | distance the rocket is actually held | rail length less the height of the aft lug above the tail |
| `--dry-mass G`, `--dry-cg MM` | use measured mass and CG (without motors) | estimated |
| `--config`, `--motor C6` | pick a motor configuration, or fill every mount | file default |
| `--aoa-limit DEG` | angle of attack considered too high | 10 |
| `-n`, `--seed`, `-o` | number of runs, random seed, output folder | 300, 1, `results/<name>` |
| `--speed LEVEL` | how much of the computer to use: `minimum`, `low`, `medium`, `high` or `maximum` (see [Speed](#speed)) | high |

`python -m clusterduck --help` lists everything.

## Speed

A study is flown in batches of 250 runs, and the extra studies (the one-source-at-a-time
breakdown and the ignition sweep), the failure cases of an OhDuck search pack and the report's
chart pictures are all independent pieces of work. ClusterDuck hands them to **worker
processes** that run at the same time. The results are the same as with one process: every
number and every picture agrees byte for byte whatever the number of workers, because the work is
always cut into the same pieces.

Choose **Speed** under *Monte Carlo* in Set up, or `--speed` on the command line:

| Speed | Worker processes |
|---|---|
| `minimum` | one: everything in one process, the computer stays free for other things |
| `low` | a quarter of the physical cores |
| `medium` | half of them |
| `high` (the default) | all but one of them, so the window and the rest of the computer keep a core; at least two where the computer has four processors or more |
| `maximum` | every processor the program may use |

ClusterDuck finds out what the computer has, so the speeds on offer fit it, and the window says
what each comes to ("7 of 8 cores"). `python -m clusterduck --speed-info` prints what was found
and what every speed comes to. It looks at:

* **the processors the program may use**, which can be fewer than the computer has if it was
  started with a limited set, or in a container with a CPU limit (Linux);
* **physical cores**: two threads sharing one core (hyper-threading) count once for `low`,
  `medium` and `high`, because they gain little on this kind of work, and both for `maximum`;
* **free memory**, looked at when a run starts: each worker is allowed about 256 MB (a 1,500-run
  study with its charts peaked at about 120 MB a worker), and `minimum`, `low`, `medium` and
  `high` are held to the workers that fit in half of what is free, so a computer short of memory
  uses fewer, and the run log and a note under the Speed setting say so. The speeds on offer
  depend on the cores alone, so they do not change with what else is open. `maximum` is every
  processor as asked, with a warning if that is more than the free memory holds;
* **at most 61 workers**, the most Windows can wait on at once.

On a computer with few cores, several speeds come to the same number, and only one of them is
offered. The speed is kept for the computer in its preferences, not in saved
settings or simulation files, which may be opened on another one.

How much it gains depends on how many pieces of work there are. A study of 300 runs is two
batches and, with the breakdown, four pieces, so it gains less than one of 1,500 runs with seven
batches; the run says how many workers are busy. About 1,000 to 3,250 runs, depending on which
extra studies are on, keep sixteen workers busy. A single OhDuck search at the *Fast* end of its
slider is one batch and does not gain at all, while a more detailed one, or a search pack of many
failure cases, does: on an 8-core laptop 1,000 runs took about as long as 500. Cutting a batch into
smaller ones would use more cores but would change the results slightly (the runs of a batch
share their time steps), so it is not done.

`--workers N` (or the `CLUSTERDUCK_WORKERS` environment variable) sets an exact number of workers
instead, for scripts and tests; 1 means one process.

It has been run for real on one computer only (Windows, 8 cores); the other platforms' detection
is written from their documentation and checked with pretend machines, and if it finds nothing
it counts every processor as a core and does not limit by memory.

## Output

`results/<design>/` contains `report.html`, every chart as a PNG and `runs.csv`
(inputs and results of each run; run 0 is the nominal flight without scatter).
Advanced weather adds `weather.json`, and an ensemble a `weather_member` column.
Every column holds numbers, or is empty where a run has no value. For each motor,
`motorN_lit` is 1 if it lit and 0 if it failed; its ignition time is then empty.
`replay.npz` holds what is needed to fly a run again for the [animation](#3d-view),
which adds `animation.npz` and, with a launch site, `terrain.npz`.

A run counts as a failed flight when it does not reach a normal apogee, or tumbles
on the way up (past 60 degrees of angle of attack while faster than 20 m/s).
`runs.csv` marks those in its `tumbled` column.

* **Centre of thrust:** its path across the motor face, snapshots at fixed
  instants, its distance from the centre of gravity, the resulting moment and
  the angle of attack that moment would trim to.
* **Flight:** angle of attack, tilt, static margin, pitch damping ratio, pitch
  rate, airspeed, altitude and centre of pressure, as bands over all runs.
* **Spread and causes:** histograms, rank correlations, a comparison of ignition
  scatter alone against thrust noise alone, and an optional ignition sweep.
* **Staging:** for a multi-stage design or one with side boosters, when and where
  each stage or set of boosters separates, the tilt and speed when an air-started
  motor is due, how many runs it failed to light or was held off, and where each
  one that separated landed.

**Chart display.** Charts are saved in each form the menu offers:

* *Show all results.*
* *Hide 5th and 95th percentile:* the thrust, centre of thrust and flight charts
  keep only the median and nominal runs, so their axes close in on those: both
  shaded spreads and the worst run's line go, and the grey rail shading ends at
  the median run. Histograms and sources of scatter lose their percentile lines,
  the ignition sweep its 95th percentile curve, and the weather chart its shaded
  spread.
* *Hide worst case line:* removes only the worst run's line from the thrust,
  centre of thrust and flight charts.
* *Show median only:* those charts keep just the median over the random runs (the
  nominal run goes too, as does the panel of one run's motors beside total
  thrust). Histograms mark only the median, sources of scatter shows only median
  ticks, and the weather chart keeps the median run and median apogee. In the rear
  view of the motors it is the median centre of thrust.

The choice changes the charts only: the median is always taken over every run,
and headline figures and tables do not change. The layout, snapshots, worst run,
sensitivity and apogee charts are the same under every choice. Reports made
before a choice existed need to be run again to get it.

In the window, switches under the menu also turn the bands, each line and each
highlight on and off on the charts over time. Two of the highlights show speed:
amber while the rocket is transonic (Mach 0.8 to 1.5) and red while it is
supersonic (over Mach 1.5), darker where half the runs or more are.

## Recovery

When the design has parachutes or streamers, each run flies on past apogee and
lands. ClusterDuck reads from the `.ork` file each device's diameter (or strip
size), drag coefficient and deployment event (ejection charge, apogee, an
altitude on the way down, or launch), its delay, and any override for the chosen
motor configuration, plus each motor's ejection delay (`none` means plugged).

The descent copies OpenRocket's model, read from its source:

* A motor's charge fires its delay after that motor burns out. The first charge
  to fire deploys the devices set to the ejection charge. A motor that never lit,
  or whose charge fails, fires nothing.
* A device deploys at its event plus its delay (at least 1 ms). An altitude
  event is a downward crossing of that height above the pad.
* Once a device is out, the rocket is a point mass: drag is the sum of each
  deployed device's drag coefficient times its area, against the airspeed, and
  the attitude is no longer flown. Until then it flies six degrees of freedom.
* With nothing open (unlike OpenRocket), a rocket that cannot fly nose first
  tumbles down from apogee, or from burnout if it tumbled on the way up. Any
  other, with still nothing open 4 s after apogee, is taken to fall nose first
  with its own drag.
* An automatic drag coefficient is 0.8 for a parachute, and for a streamer
  OpenRocket's formula from its length and material.
* A deployment while any motor is still producing thrust stops the run, as it
  stops an OpenRocket simulation. Deployments faster than the design's warning
  speed (OpenRocket's default 20 m/s) are counted in the report.

The report adds a **Recovery** section: the devices, what each did over the
runs (when and how fast it opened, the descent rate under it), altitude and
descent rate from launch to landing, how the timing of the ejection charge sets
the speed at deployment, and the landing positions. When the design holds an
up-to-date OpenRocket simulation, its events and landing point are listed beside
the nominal run. Descent results are added to `runs.csv`.

On the J453 three-motor design (drogue at apogee, main at 250 m), the descent
rates match OpenRocket's saved flight to within 1 %: 21.5 against 21.4 m/s
from apogee to the main, 6.33 against 6.39 m/s under the main, and the main
opens at 20.8 m/s in both.

The extra studies (sources of scatter, ignition sweep) stop at apogee.
A stage that has separated is flown on its own under its own devices: see
[Staging and air-starts](#staging-and-air-starts).

## Staging and air-starts

ClusterDuck reads the stages of an `.ork` design, from the top (the sustainer is
stage 1), with each one's separation event and delay, and flies the separation.
Everything that follows is a copy of OpenRocket's meaning of the settings, read
from its source. Side boosters and pods are described under
[Pods and side boosters](#pods-and-side-boosters).

**What lights a motor.** A motor on the pad lights at its ignition delay, with the
ignition scatter. A motor in another stage waits for its event, and lights its
ignition delay after it:

* *Automatic:* for the stage that stands on the pad, the pad; for any other stage,
  the ejection charge of the stage below.
* *Burnout:* the burnout of the stage below. For a motor in the stage on the pad
  it is the burnout of that stage's pad motors.
* *Never:* the motor is not lit.

A stage's burnout is when its last lit motor finishes, and its ejection charge is
the first charge to fire, each in that run's own time: a longer burn below is a
later air-start. If the motors a stage waits for never light, or the charge never
fires, it does not light either, and nothing that waited for it does. The delay
before such a motor lights has its own scatter (`--airstart-sigma`) and chance of
failing (`--airstart-fail`); left out, they are the pad's, so a single-stage study
does not change. `--airstart-max-tilt` leaves a motor unlit if the rocket is tilted
more than that from vertical when it is due, as a flight computer with a tilt
lockout would. The report counts motors that did not light and motors that were held
off apart.

**Separation.** A stage leaves at one of OpenRocket's events (launch, its own or the
upper stage's ignition, burnout, ejection charge, apogee, or an altitude on the way
up or down) plus its delay, with its own scatter (`--separation-sigma`). The rocket
that is left flies on from its own centre of gravity, with the velocity that point
had, and with the mass, drag and stability of the stages that remain.

**The stage that leaves** is flown as a point mass, only when the descent is flown
(the design has a parachute or streamer), unless its parachute or streamer opens at
one of its own events. A stage that is stable alone flies nose first with the drag it
has on its own until its apogee, then tumbles. Its open front adds drag: the fore end
of its foremost part, such as the mouth of an interstage cone, and nothing behind a
nose cone. A stage that is unstable alone also starts nose first, from the attitude
and spin the rocket had as it left: its own normal force (with the body cross-flow
and fin stall) turns it and pushes on its path, until, as in OpenRocket 26.11, its
angle of attack smoothed over 0.05 s passes 60 degrees and it tumbles (column
`drop_tumble_time_N` of runs.csv). The drag while tumbling is an estimate. Its
landing is added to the landing map, and the descent rate of each device is that of
the body it is on.

Where OpenRocket leaves room, these are the choices made:

* A stage's burnout is its last lit motor, and its charge the earliest one.
* Settings that wait for "burnout" in the stage on the pad follow each run's
  actual burnout. Ignition scatter in the report counts pad motors only.
* A stage that is switched off in the chosen motor configuration is left out, with any
  stage hanging from it, and a warning says so.
* A separation event ClusterDuck does not fly is read as never separating, with a warning.
* A stage that separates before its motors burn out stops thrusting.

Against the flights saved in the two-stage and three-stage example designs that come
with OpenRocket, the sustainer's apogee is within 0.2 to 2.7 % of OpenRocket's, and the
two-stage booster's apogee, landing time and descent rate within about 2 %. The
three-stage boosters land within 3 to 10 % of OpenRocket's landing times. On the
smaller example designs without staging, ClusterDuck's apogee is within 2.5 % of
OpenRocket's. Staging has not been compared with real flights.

## Pods and side boosters

A set of side boosters (`parallelstage`) or pods (`podset`) in an `.ork` design is
read with its number of copies, how far out and at what angle each one sits
(OpenRocket's relative, surface, free and coaxial radius methods, and its angle
offset), and the motors, fins and parachutes on each. Every copy is a body of its
own, with its own nose, tubes, fins, motor and devices, so the mass, the thrust and
the drag count all of them, and each motor pushes where its booster is. A booster
that lights late, or not at all, gives off-axis thrust like any other cluster motor,
and `--ignition-sigma` and `--fail-prob` act on every motor separately.

* **Side boosters** are numbered as OpenRocket numbers stages: a set comes right after
  the stage it is on, before the next stage in line. They light on the pad ("automatic"
  is the pad for a booster) at their ignition event and delay, with the pad's scatter
  and chance of failing; a booster that waits for an event follows the air-start
  options above. A set leaves at its separation event plus delay (`--separation-sigma`
  scatters it), the rocket left behind flies on from its own centre of gravity, and
  the set lands on the landing map. Separating a stage lets go of it and every stage
  that hangs from it, but not a booster set beside it: two sets on one core each leave
  and land on their own. OpenRocket lets go of every stage numbered after it instead, so
  a booster set numbered before a stage in line below it brings a warning that the two
  programs will differ there. A core that waits for an ejection charge or burnout
  waits for the first of the stages that hang from it.
* **Pods** stay on their stage for the whole flight; their motors light on the pad or
  at their own event.
* The copies of a set leave and land as one body, each under its own parachute, so
  two boosters come down as fast as one.

The aerodynamics of the copies are OpenRocket's: each body's normal force is added
with the centre of pressure on the axis, and friction, pressure and base drag are
counted once per copy. There is no interference between bodies and no sideways
shift of the centre of pressure. A body that has no nose cone gets the drag of a
flat face.

Against OpenRocket 26.11's saved flights of its two examples, in the wind they save
(2 m/s from the east):

| | ClusterDuck | OpenRocket |
|---|---|---|
| Side boosters, apogee | 1119 m | 1118 m |
| Side boosters, landing time | 224 s | 224 s |
| Side boosters, apogee with `--base-drag-cut` | 1167 m | 1118 m |
| Powered pods, apogee | 88.6 m | 90.8 m |
| Powered pods, landing time | 10.3 s | 10.4 s |

The boosters separate at the same moment (2.44 s), the boosters' own apogee is 337.4
against 333.8 m, and the booster example's skin friction and base drag coefficients
agree with OpenRocket's to 0.1 %. The pods' normal force slope is 11 % below
OpenRocket's, for a reason not yet found. Neither example has been compared with a
real flight.

## OhDuck: finding a lost rocket

When recovery ducks up, **Recover** (OhDuck!) maps where each part most likely
is and which squares to search first. It helps you look for a rocket. It does
not predict failures or say whether a flight is safe. F1 there has the full
guide.

**Before the launch**, while you still have a network, make a search pack: pick
the site and launch time in Recover and press *Prepare for launch day*, tick
*Make a search pack too* in Set up, or run

```powershell
python -m clusterduck myrocket.ork --search-pack --site sara --launch-date "2026-12-09 13:00"
```

It flies the forecast ensemble for that time through every way the design's
recovery could fail (each charge, parachute and separation, a main opening at
apogee, a broken shock cord, nothing opening) and writes `search_pack/` in the
output folder:

| File | What it is |
| --- | --- |
| `search_map.html` | The maps, needing no network: copy it to a phone before you go |
| `search_areas.kml`, `search_points.gpx` | The same for a mapping app or GPS |
| `pack.npz` | What *Open search pack…* in Recover reads |

**On the day**, open the pack (or search for the loaded design), mark on the
event timeline what failed, and add what was seen: a last GPS fix, times and
rates from an altimeter, where it was lost from sight, the wind, a part already
found or another rocket's landing. Runs that match count for more. The maps show
the 50, 80 and 95 % areas, grid references (OS or Irish Grid) and the squares to
search first, and *Save incident record* keeps it all in a dated folder.

One failure can also be flown from the command line:

```powershell
python -m clusterduck myrocket.ork --search --fail-device main:apogee --site sara --weather advanced --launch-date "2026-12-09 13:00"
```

`--fail-charge`, `--fail-separation`, `--fail-motor` and `--cord-broke` describe
the others.

How many runs are flown is set by the *Fast* to *Detailed* slider in Recover, or
`--search-detail 1` to `4`: from 250 runs a search and 400 for each case of a
pack (fewer for staged designs) up to eight times as many, for smoother areas
and more runs that match what was seen. `--search-runs N` gives an exact number
for each case instead.

These flights come down onto the terrain, from the same public heights as the 3D
view, and the maps are drawn from them and OpenStreetMap. Nothing here has been
checked against a real recovery. The wind is one column of air over the whole
field, and trees, buildings and water are not modelled.

## How it works

* Rigid-body six degrees of freedom, RK4, 2 ms steps while motors burn.
* Every motor is its own force at its own nozzle. The centre of gravity moves,
  including sideways, as the motors use propellant unequally.
* The nose cone's and transitions' own normal force fades past 40 degrees of
  angle of attack and is gone from 90 degrees, where the flow reaches them from
  behind.
* Barrowman normal forces with body lift at high angle of attack, aerodynamic
  and jet damping, fin stall, component drag estimate, and the chosen weather's
  wind, temperature and pressure. Skin friction uses the surface finish of each
  part in the design.
* **Transonic and supersonic flight** follows OpenRocket's methods: above Mach
  0.9 the fin lift blends into Busemann's supersonic theory (from Mach 1.5), from
  Mach 0.5 to 2 the fin centre of pressure moves aft, and from Mach 0.8 drag
  gains the transonic rise, with nose shapes based on NASA TR R-100 measurements.
  Below Mach 0.5 results are the same as with subsonic methods.
* **Fin-body interference** follows NACA Report 1307, as OpenRocket 26.11 applies
  it, for trapezoidal fins on a straight body tube (unless the trailing edge
  sweeps back, or the taper is under 0.5 with the leading edge less than half
  swept): the lift the fins carry onto the body, and where it acts, depend on
  speed and on how much body lies behind the fins. Other fins, and all fins past
  10 to 20 degrees angle of attack, use OpenRocket's classical factor: (1 + r/(r+s))^2 up to Mach 0.9, falling to 1 + r/(r+s) at Mach 1.5.
  Roll forcing and damping keep the classical factor.
* **Launch rail:** until the aft-most launch lug or rail button clears the top,
  the rocket's attitude is locked to the rail. It cannot rotate or weathercock,
  so thrust and wind loads are carried by the rail. Angle of attack, margin,
  damping and all twisting metrics are scored only after release. The slight
  pivoting possible with two rail buttons once the front one has left is ignored.
* Thrust noise is first-order Gauss-Markov; propellant use follows each noisy curve.
* Ignition offsets are shifted so the first motor lights at time zero.

## Limits

The aerodynamics above Mach 0.8 have not been checked against flight or wind
tunnel data. Above Mach 1.5 the method gives fins about half the lift of
thin-fin theory, so stability may be understated. Body lift does not change with
speed, the atmosphere stops changing above 85 km, and heating and fin flutter
are not modelled. Subsonic drag leaves out boattails and shoulders.

Weather is a single column over the launch site: it does not change with distance
downrange or during the flight. Forecasts are model values, not measurements at
your field. Multilayer follows methods read from OpenRocket's source, but has not
yet been compared with an OpenRocket multi-level simulation. The ensembles are
ECMWF's and NOAA's because Open-Meteo gives no upper winds for the Met Office's.

Compared with OpenRocket 26.11 beta's saved flights of a three-motor design (to
Mach 1.15) and a single-motor dual-deploy design (to Mach 1.72), the normal force
agrees within 0.2 % and the centre of pressure within 0.01 calibres. Fins that
NACA 1307 does not cover use OpenRocket's classical factor, and rail buttons and
launch lugs drag as they do in OpenRocket. Fins in sets of one or two are averaged
over the directions of tilt, where OpenRocket reports one direction. A drag
coefficient set by hand, a nozzle exit diameter, a reference diameter other than
the widest body and the clipped outline of a curved transition are not used; the
report says so for a design that has them.

While motors burn, the base drags in full, as in OpenRocket. `--base-drag-cut`
(*Less base drag while motors burn* in the window) takes each burning motor's area
off it instead, which was the default before and raises apogees by a few per cent,
or by 20 % and more on long burns at high altitude. Flight data has yet to show
which is nearer.

A separated stage or set of boosters is a point mass, with an estimated drag when it
tumbles, and is flown only when the descent is. While an unstable one is followed
before it tumbles, its pitch has no damping and its drag along its axis stays the
nose-first drag. The copies in a set of boosters cannot part from one another or
come down differently. The air between pods and
boosters is not modelled: no interference, no extra drag from their wakes. Under a
canopy the rocket's own drag
and canopy opening time are left out, as in OpenRocket's landing model; unlike
OpenRocket, the Coriolis force is left out too. Mass and CG are estimated from the components unless the
file holds an up-to-date saved simulation or you give `--dry-mass`/`--dry-cg`.
Compare the printed mass, CG, CP and margin with OpenRocket before trusting the
results. See the [safety notice](#safety).

## Safety

* ClusterDuck estimates and compares flights. It cannot show that a rocket is
  safe to fly, and it is not a safety certification or a substitute for a range
  safety review or flight testing.
* Its results have been checked against OpenRocket, not against real flight
  data, and some known issues are still open: see
  [docs/STRESS_TEST_FINDINGS.md](docs/STRESS_TEST_FINDINGS.md).
* You are responsible for every flight decision. Follow your national rules and
  safety codes (in the UK, the UKRA Safety Code and the CAA's rules; in the US,
  the NAR or Tripoli safety codes) and your range safety officer.
* ClusterDuck comes with no warranty, as set out in its [MIT licence](LICENSE);
  its authors are not liable for any harm or damage from its use.

The same notice heads every report, is printed by every command-line run, and is
shown once when the window is first opened.

## Folders

| Folder | What is in it |
| --- | --- |
| `clusterduck/` | The program: simulation, report, command line, and the window in `gui/` |
| `clusterduck/help/` | The help pages shown with F1 |
| `examples/` | Example designs |
| `motors/` | OpenRocket's motor database |
| `assets/` | Logo and icon |
| `docs/` | Stress-test findings |

`results/` (reports), `simulations/` (saved settings) and `reviews/` (saved reviews) are
made as you use
ClusterDuck and are not kept in git.

## Licence

MIT; see [LICENSE](LICENSE). The aerial images in `clusterduck/sites/` are not
covered: they belong to their sources, credited in the JSON file beside each
image.
