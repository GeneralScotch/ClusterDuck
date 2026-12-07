# ClusterDuck stress test plan

Run this once the current updates are finished and committed.

## 0. Before starting

- Wait until the current updates are finished and committed, so there is a clean
  starting point to compare against.
- Run `python -m unittest discover tests` and `python -m clusterduck --demo`, and record the
  pass count and run times.
- Send every stress-test output to a scratch folder, not `results/`, so real
  reports stay untouched.
- Log problems as they turn up, without fixing them during the run. Fixing comes
  afterwards, in order of severity.

## 1. Reading designs and finding motors

- Run `--info` on every `.ork` file: the examples, `J453x3 Max Apogee`, and
  anything *Find on this computer* turns up.
- Feed it broken designs: a truncated or non-zip `.ork`, no motor mounts, one
  motor, a 7+ motor cluster, an empty motor configuration, mixed motor diameters.
- Try each way a thrust curve can be found:
  - your own `.eng` or `.rse` file
  - the curve the design was saved with
  - a database match
  - a loose match (should give a warning)
  - a guessed curve
- Also try a corrupt `.eng` file, `--no-motor-database`, and `--motor` with a
  name that doesn't exist.

## 1a. Test rockets

The existing examples (3×D12, mixed 38 mm cluster, J453x3) are all fairly
similar ring clusters. The test rockets are in `examples/stress/` (built
2026-12-05):

- `tests/stress/make_rockets.py` writes a first draft of each design.
- `tests/stress/openrocket_baseline.py` loads each draft into OpenRocket 26.11
  (headless, through JPype, without its online motor check), adds one
  simulation, flies it, and saves the file again. Every kept `.ork` is
  therefore written by OpenRocket itself and carries its flight data.
- The OpenRocket results are the baselines ClusterDuck is compared against, in
  `examples/stress/openrocket_baseline.csv`.

Launch conditions for every design: the Midland Rocketry site at Twycross
(52.6639, -1.5274, 110 m), vertical rail, wind 3 m/s from the west with 10 %
turbulence. Rails are 1.5 m for the small rockets, 3 m for the 4-inch ones and
6 m for the two high-altitude ones. `uk_multilayer` has four wind levels instead
(3 m/s at the ground up to 16 m/s at 2,500 m). No design has a recovery device,
so OpenRocket flies each one ballistically to the ground.

| Design | Tests | Motors | Liftoff kg | OR apogee m | OR peak Mach | Stability at rail exit, cal | Rail exit m/s |
|---|---|---|---|---|---|---|---|
| `single_motor` | Simple subsonic starting point with no cluster: with all scatter at zero, results should come out close to OpenRocket's | I284W | 2.09 | 1,756 | 0.78 | 4.5 | 26.2 |
| `single_motor_transonic` | The same airframe and payload as `single_motor`, only the motor changed: a transonic benchmark | J570W | 2.43 | 2,494 | 1.09 | 4.31 | 38.0 |
| `single_motor_supersonic` | The same airframe and payload again, on the biggest motor its mount takes: a supersonic benchmark, just past the Mach 1.5 change of fin-lift method | K2050ST (54 mm mount) | 2.83 | 2,968 | 1.53 | 3.42 | 45.4 |
| `seven_cluster` | OpenRocket's `6-star` layout (7 motors in one tube entry); heaviest load on the thrust table and centre-of-thrust charts | 7 × G80T | 2.33 | 1,528 | 0.98 | 2.0 | 43.8 |
| `uneven_cluster` | Centre of thrust off the centreline even when everything lights on time; motors of different lengths | I435T + H128W + G80T | 2.42 | 1,481 | 0.95 | 2.14 | 49.1 |
| `marginal_stability` | Barely stable: high angle-of-attack flights | I435T | 1.09 | 1,760 | 1.34 | 0.71 | 44.4 |
| `unstable` | Unstable: should get a clear message, not a crash | I435T | 1.08 | 54 | 0.63 | -1.97 | 44.8 |
| `heavy_low_thrust` | Slow rail exit; rail-exit and wind-sensitivity results | H128W | 3.30 | 114 | 0.14 | 4.68 | 16.7 |
| `two_stage` | The "stages are flown as one body" warning; a sustainer lit at booster burnout | I435T booster, I284W sustainer | 1.80 | 1,617 | 0.89 | 2.32 | 34.9 |
| `uk_multilayer` | `auto` picks multilayer from the design's saved multi-level wind and UK site, without `--site` | I284W | 2.09 | 1,746 | 0.78 | 4.31 | 26.2 |
| `transonic` | Section 3a | I600R | 1.41 | 2,359 | 1.29 | 1.97 | 42.7 |
| `supersonic` | Section 3a (minimum diameter, motor mounted in the body tube) | I1299N | 0.75 | 2,525 | 1.82 | 0.90 | 76.2 |
| `high_altitude` | Section 3a (minimum diameter, long 10.8 s burn) | Cesaroni 16803N1560 | 19.78 | 13,410 | 2.17 | 2.07 | 41.8 |
| `high_alt_supersonic` | Section 3a (minimum diameter, carbon) | O5500X-PS | 19.11 | 14,230 | 3.52 | 4.16 | 64.7 |
| `recovery_single` | Section 4a: one parachute on the motor's ejection charge (14 s delay; OpenRocket's optimum is 15.4 s) | I284W | 2.15 | 1,731 | 0.76 | 4.42 | 25.7 |
| `recovery_dual` | Section 4a: plugged motor, drogue at apogee, main at 300 m; main opens at 27 m/s | Cesaroni 16803N1560 | 20.21 | 13,250 | 2.13 | 2.16 | 40.9 |
| `recovery_cluster` | Section 4a: seven ejection charges, a 3 m streamer on the first to fire; deploys early at 30 m/s and lands at 42 m/s | 7 × G80T | 2.37 | 1,526 | 0.97 | 2.04 | 43.4 |

Notes from building them:

- `high_alt_supersonic` falls well short of the 30–80 km first planned. With
  the motors in the database, a single-stage rocket tops out at about 14 km
  (the O5500X-PS and the longer-burning Cesaroni O3400 both reach about
  14.2–14.4 km). Its first version, with smaller fins, tumbled at Mach 3.8
  while the motor was still burning, because fin lift falls off at high Mach.
  The flights above 30 km, above 84.9 km and beyond Mach 5 in section 3a need a
  custom motor or ClusterDuck's `--dry-mass` override, and so have no
  OpenRocket baseline.
- `high_altitude` can't be subsonic: reaching 12 km or more takes about 500 m/s
  at burnout. It peaks at Mach 2.17 and passes the 11 km tropopause, but not 20 km.
- OpenRocket reports the `seven_cluster` motors as one entry, because the
  cluster is one tube in the design.
- The `.ork` reader appears to have no handling for pods or outboard boosters.
  No pod design has been built yet; build one in OpenRocket and record what
  ClusterDuck does with it.

To rebuild or re-fly them:

```powershell
python tests/stress/make_rockets.py
```

```powershell
python tests/stress/openrocket_baseline.py
```

## 2. Monte Carlo settings at their limits

- **Number of runs:** 1, 2, 300, 5,000 and 20,000, recording time and peak memory.
- **Ignition scatter:** 0 and 2,000 ms, with each of the four ignition
  distributions.
- **Motor failures:** failure chance of 0, 50 and 100 %; forcing each motor to
  fail in turn; forcing all of them to fail.
- **Other scatter:** noise, impulse and burn-time scatter at 0 and at extreme
  values; misalignment of 0, 5 and 30°; a `--sweep` with 10 or more values.
- **Seeds:** the same seed must give an identical `runs.csv`, and a different
  seed must give a different one.
- **Every run:** no NaN or infinite values in `runs.csv`; run 0 must equal the
  nominal flight; apogee, angle of attack and stability must stay within
  physical bounds.

## 3. Physics edge cases

- **Launch rail:** angles of 0, 45 and 85°, and a rail-travel distance longer
  than the rail itself.
- **Wind:** 0, 15 and 30 m/s.
- **Launch altitude:** a site at 2,000 m.
- **Mass:** dry mass set tiny and huge.
- **Unstable design:** centre of gravity behind the centre of pressure (it should
  report clearly, not crash).
- **Supersonic J453x3:** record the supersonic results only. Fin lift there is
  still OpenRocket's lower value and hasn't been checked, so it doesn't count as
  a failure.
- **OpenRocket comparison:** re-run the J453x3 check against OpenRocket 26.11.
  The only differences should be the known ones (centre of pressure and base
  drag).

## 3a. Flight regimes

Fly each of the four regime rockets from section 1a with the nominal flight and
a 1,000-run study, then compare the nominal flight with OpenRocket's own run
(apogee, peak Mach, maximum velocity, time to apogee, stability margin over
time). Every run must end without NaN values, without a stall in the
integrator, and with a sensible apogee.

### Single-motor speed series (`single_motor`, `_transonic`, `_supersonic`)

- The same airframe and payload on three motors, peaking at Mach 0.78, 1.09
  and 1.53. With all scatter set to zero, compare each nominal flight with
  OpenRocket. Because only the speed changes, any difference that grows from
  one to the next comes from the Mach-dependent aerodynamics, not the geometry.
- Expect the known differences from OpenRocket (centre of pressure, base drag
  while the motor burns) in all three. A new difference that appears only in
  the transonic or supersonic flight is a finding.
- The supersonic flight only just passes Mach 1.5, so it also tests the join
  between the blended fin-lift curve and the supersonic theory.

### High altitude (`high_altitude`: 13.4 km, Mach 2.17)

- Passes the tropopause (11 km) and the start of the warming layer (20 km).
  Temperature, density and speed of sound should be smooth across both.
- Advanced weather: check what is used above the top of the forecast or
  sounding data. The profile should be held or blended to the standard
  atmosphere, without a jump in wind or temperature.
- The Weather chart's height axis should reach the median apogee.
- Drift under strong upper winds (jet stream in winter forecasts) gives
  sensible landing spread.

### Transonic (`transonic`: Mach 1.29)

- This is where the program's models change over: fin lift moves from
  Diederich's formula to the blended curve at Mach 0.9, and the fin centre of
  pressure moves aft between Mach 0.5 and 2.0.
- Plot drag coefficient, fin lift slope, centre of pressure and stability
  against Mach for the nominal flight. They should be continuous, with no step
  or spike near Mach 0.9 or 1.0.
- Make sure the time step doesn't make angle of attack or stability
  oscillate as the rocket passes Mach 1, both on the way up and when slowing
  down through it.

### Supersonic (`supersonic`: Mach 1.82, 2.5 km)

- The Busemann fin-lift theory takes over at Mach 1.5. Check that it joins the
  blended curve smoothly.
- Fin lift above Mach 1.5 is still OpenRocket's lower value and hasn't been
  validated. Record the difference from OpenRocket, but don't count it as a
  failure.
- Stability margin grows as the centre of pressure moves aft. Check the report
  shows that rather than flagging it as an error.

### High-altitude supersonic (`high_alt_supersonic`: Mach 3.52, 14.2 km; above that with --dry-mass or a custom motor)

- The standard atmosphere ends at about 84.9 km. Push one run above it (a
  strong motor on a light rocket) and check the program holds the top values
  and doesn't fail.
- Fin lift theory is clipped at Mach 5. Push one run past Mach 5 and check it
  is reported, not silently wrong.
- Near-vacuum flight: with density close to zero, angle of attack, stability
  and dynamic pressure must not divide by zero or go wild. Coasting should be
  close to a ballistic arc.
- Weather data stops far below apogee here, so check how the profile is
  extended above it, as for the high-altitude test.
- Long flights (several minutes): measure run time and memory per flight.
  A 1,000-run study should still finish in reasonable time.

## 4. Weather

Most likely to break, given the recent edits.

- **Every model with every source:** basic, multilayer, and advanced with each
  source (forecast, ensemble, past, sounding, custom, saved, standard).
- **UK coverage:**
  - all 8 `--site` club fields
  - all 6 sounding stations, plus a station that doesn't exist
  - forecasts 1, 3 and 10 days ahead, which should switch from UKV to the
    global model to GFS
- **Site and date checks:** the Florida default site is refused, `past`
  dates before 23 March 2021 are refused, and `past` dates before 12 August
  2024 fly NOAA GFS (or are refused with `--weather-model ukmo`).
- **Ensembles:** fewer runs than members, and more runs than members.
- **Broken files:** a custom CSV with missing columns, unsorted or negative
  altitudes, or NaN values; a corrupt or empty `weather.json`.
- **No network:** with the connection down there should be a clear error, not a
  hang.
- **Cache:** the saved weather is reused, and `--weather-refresh` downloads it
  again.
- **Downloads:** limit real downloads to about 10 calls. The rest of the matrix
  goes through the fake downloader that `download(..., get=)` already accepts,
  so Open-Meteo and the University of Wyoming aren't flooded.

## 4a. Recovery

Added after the recovery update of 2026-12-05 (descent flown to landing).

- **Against OpenRocket:** for `recovery_single`, `recovery_dual` and
  `recovery_cluster`, compare the nominal run with OpenRocket's saved flight:
  deployment time and speed, descent rate under each device, landing speed,
  flight time and landing distance. (Check OpenRocket's landing distance in the
  baseline before relying on it; it looks too short for `recovery_dual`.)
- **Scatter options:** `--delay-sigma` in `s` and `pct`, each `--delay-dist`,
  `--charge-fail` at 0, 50 and 100 %, and `--no-descent`.
- **Edge cases:** deployment while a motor still burns (stops the run); every
  charge failing (lands without recovery); a plugged motor with an ejection
  event and nothing else; an altitude event higher than apogee; the `unstable`
  and `heavy_low_thrust` designs (no recovery devices) still stop cleanly.
- **Report:** the Recovery section and `descent.png`, `ejection_timing.png` and
  `landing_map.png` appear only when the design has a device, and the counts of
  fast deployments match `runs.csv`.

## 5. Reports and files

- Every report in `results/` must open in the Reports tab.
- Every *Chart display* view must work, down to the median alone.
- Replacing an existing report must still ask first.
- Output folders under OneDrive should work, including names with spaces,
  accented characters or a very long path.
- `runs.csv` columns must match the settings (for example `weather_member`
  appears only for an ensemble).

## 6. Window (GUI)

- Launch `ClusterDuck.pyw` and go through all three tabs with each example
  design.
- Stress the running jobs:
  - cancel part-way through
  - start a second run while one is going
  - close the window during a run
  - do 20 runs in a row while watching memory for leaks
- The Weather window must show only the fields for each model and source
  combination, and its summary of the next run must be correct.
- Run *Find on this computer* over the whole of OneDrive, checking that it
  doesn't loop on links and that stopping it works.
- Resize to the smallest and largest windows.
- Add automated checks to `tests/test_gui.py`; do the rest by hand.

## 7. Performance

- Measure time and memory for 300, 1,000, 5,000 and 20,000 runs. They should
  grow about in proportion to the number of runs.
- Record the disk space each report uses.
- Report generation shouldn't take noticeably more time than the simulation
  itself.

## What counts as passing

- No crashes or tracebacks; every bad input gets a clear message.
- No NaN or infinite values; the same seed always gives the same results.
- No changes to existing reports.
- The full test suite still passes.

## Deliverables

- A runner script in `tests/stress/`.
- A findings log listing each problem with its severity and the command that
  reproduces it.

Estimated effort: about half a day to set up and a few hours to run, most of
that in the 20,000-run and GUI steps.
