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

1. **Design:** *Browse…* to a `.ork` file, or *Find on this computer…* to search
   your folders for designs. Check the mass, CG, CP, motor positions and drawing,
   and which thrust curve each motor got. OpenRocket's motors are built in; add a
   folder only for curves of your own.
2. **Simulate:** change any setting (a blank box means the value shown beside it)
   and press *Run simulation*. *Weather model* picks how the wind and air are
   described, and *Set up…* beside it opens the Weather window, which shows only
   the settings the chosen model and source use and says what the next run will
   fly (see [Weather](#weather)). *Randomise* picks a new random seed, so the next study
   draws a different set of flights; the report records the seed used. Each run is
   saved in its own folder under `results`; replacing an existing report asks
   first.
3. **Reports:** every report under `results` is listed. Look at the headline
   results, charts, rocket data, worst runs and per-run data, or open it in your
   browser. The *Chart display* menu above a chart (and at the top of the report
   in your browser) can thin a chart out, down to the median alone. *Open report
   file…* and *Add folder…* reach reports kept elsewhere.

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
multi-level wind (or you give `--wind-levels`), and `basic` otherwise.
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
| `past` | what was forecast for a past time, from March 2022 | site and date |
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
  `fog` (Redwick), `bishopscourt`, `gortin`, `nwr` (Out Rawcliffe) or `larf`
  (Heckington); the Weather window lists the same sites. Some of these points
  are a postcode or village, so near the field but not on it. A design still at
  OpenRocket's default site, in Florida, is refused until you give one. If
  neither you nor the design gives a launch altitude, the weather model's ground
  height is used.
* `--turbulence` adds gusts in proportion to the wind at each height. `--wind` is
  not used.
* Downloads happen when the run starts. The site and time (or the station) are
  sent to Open-Meteo or the University of Wyoming; nothing about the rocket is.
  What arrives is kept as `weather.json` in the results folder and used again for
  the same request, unless you give `--weather-refresh`.

## Useful options

| Option | Meaning | Default |
|---|---|---|
| `--ignition-sigma MS` | ignition scatter | 50 ms |
| `--ignition-dist` | `normal`, `uniform`, `exponential`, `lognormal` | normal |
| `--noise PCT` / `--noise-tau MS` | random noise on each thrust curve | 5 % / 30 ms |
| `--impulse-sigma PCT`, `--burn-sigma PCT` | motor-to-motor total impulse and burn time | 3 %, 3 % |
| `--fail-prob PCT` | chance each motor does not light | 0 % |
| `--fail-motor N` | force motor N to fail (what-if) | |
| `--misalign DEG` | thrust misalignment | 0 |
| `--sweep 0 25 50 100` | repeat at several ignition scatters | off |
| `--no-descent` | stop every run at apogee instead of flying the descent | descent flown when the design has a parachute or streamer |
| `--delay-sigma` / `--delay-units` | ejection delay scatter, in `s` or `pct` of each motor's rated delay | 0, s |
| `--delay-dist` | `normal`, `uniform` (within +/- the scatter), `lognormal` | normal |
| `--charge-fail PCT` | chance each motor's ejection charge does not fire | 0 % |
| `--weather` | weather model (see [Weather](#weather)) | auto |
| `--wind`, `--wind-from`, `--wind-sigma`, `--turbulence` | basic wind | speed from the .ork, else 2 m/s; from the west |
| `--rail-length`, `--rail-angle` | launch rail | from the .ork, else 1 m vertical |
| `--rail-travel M` | distance the rocket is actually held | rail length less the height of the aft lug above the tail |
| `--dry-mass G`, `--dry-cg MM` | use measured mass and CG (without motors) | estimated |
| `--config`, `--motor C6` | pick a motor configuration, or fill every mount | file default |
| `--aoa-limit DEG` | angle of attack considered too high | 10 |
| `-n`, `--seed`, `-o` | number of runs, random seed, output folder | 300, 1, `results/<name>` |

`python -m clusterduck --help` lists everything.

## Output

`results/<design>/` contains `report.html`, every chart as a PNG and `runs.csv`
(inputs and results of each run; run 0 is the nominal flight without scatter).
Advanced weather adds `weather.json`, and an ensemble a `weather_member` column.

* **Centre of thrust:** its path across the motor face, snapshots at fixed
  instants, its distance from the centre of gravity, the resulting moment and
  the angle of attack that moment would trim to.
* **Flight:** angle of attack, tilt, static margin, pitch damping ratio, pitch
  rate, airspeed, altitude and centre of pressure, as bands over all runs.
* **Spread and causes:** histograms, rank correlations, a comparison of ignition
  scatter alone against thrust noise alone, and an optional ignition sweep.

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
  the attitude is no longer flown. Until then it flies six degrees of freedom,
  coasting nose-over after apogee if nothing has deployed.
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

## How it works

* Rigid-body six degrees of freedom, RK4, 2 ms steps while motors burn.
* Every motor is its own force at its own nozzle. The centre of gravity moves,
  including sideways, as the motors use propellant unequally.
* Barrowman normal forces with body lift at high angle of attack, aerodynamic
  and jet damping, fin stall, component drag estimate, and the chosen weather's
  wind, temperature and pressure. Skin friction uses the surface finish of each
  part in the design.
* **Transonic and supersonic flight** follows OpenRocket's methods: above Mach
  0.9 the fin lift blends into Busemann's supersonic theory (from Mach 1.5), from
  Mach 0.5 to 2 the fin centre of pressure moves aft, and from Mach 0.8 drag
  gains the transonic rise, with nose shapes based on NASA TR R-100 measurements.
  Below Mach 0.5 results are the same as with subsonic methods.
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

Two differences from OpenRocket 26.11 beta are deliberate, found by comparing
one three-motor design up to Mach 1.15. It gives the fins more lift from their
interaction with the body, so its centre of pressure lies further aft (by 0.4 to
0.6 calibres on that design); ClusterDuck keeps the classical Barrowman factor,
which shows less stability. ClusterDuck also lowers base drag while motors burn,
so its drag under thrust is lower.

No staging (multi-stage designs fly as one body, and every recovery device acts
on that one body), pods or side boosters. Under a canopy the rocket's own drag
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
  [STRESS_TEST_FINDINGS.md](STRESS_TEST_FINDINGS.md).
* You are responsible for every flight decision. Follow your national rules and
  safety codes (in the UK, the UKRA Safety Code and the CAA's rules; in the US,
  the NAR or Tripoli safety codes) and your range safety officer.
* ClusterDuck comes with no warranty, as set out in its [MIT licence](LICENSE);
  its authors are not liable for any harm or damage from its use.

The same notice heads every report, is printed by every command-line run, and is
shown once when the window is first opened.

## Tests

```powershell
python -m unittest discover tests
```

## Licence

MIT; see [LICENSE](LICENSE). The aerial images in `clusterduck/sites/` are not
covered: they belong to their sources, credited in the JSON file beside each
image.
