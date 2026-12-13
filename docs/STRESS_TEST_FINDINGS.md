# ClusterDuck stress test: findings

Run on 2026-12-05 against the stress-test plan.

**Code under test:** commit `0e5c5b6` plus the uncommitted recovery update (14 files, +815/−64 lines;
`git diff HEAD` sha1 `9268e3fe…`, saved as `code_under_test.patch` in the evidence folder).

**Evidence:** a temporary local folder, not included in the repository. The detailed per-area
write-ups (commands and evidence paths) are not included either; this page summarises them.

| Area | Plan sections |
|---|---|
| A | 1 Designs and motors, 5 Reports and files |
| B | 2 Monte Carlo limits, 3 Physics edge cases |
| C | 3a Flight regimes, J453x3 vs OpenRocket, 4a Recovery |
| D | 4 Weather |
| E | 6 Window |
| G | 7 Performance |

Nothing was fixed during the test. IDs (A1, C2, …) refer to the areas above.

## Section 0: starting point

- 146 unit tests pass (`python -m unittest discover tests`, 3 min 42 s).
- The demo runs in 24 s, including the descent.
- One warning appeared during the tests: `report.py:494 RuntimeWarning: All-NaN slice encountered`.

## Summary

The program held up well. There were:

- no NaN or infinite values in any normal study;
- byte-identical results for the same seed;
- run 0 always matching the printed nominal flight;
- clean messages for most bad inputs.

The window works under every stress case tried.

Against OpenRocket 26.11, ClusterDuck is within 2–3 % on apogee below Mach 1.5, and within 0.3 % on
descent rates under every recovery device.

The problems found fall into four groups:

1. **Three modelling defects that change results:**
   - the saved wind direction is ignored;
   - rockets that tumble settle into a false "glide";
   - rail-button drag appears to be missing.
2. **One known modelling choice that has grown large:** cutting base drag while the motor burns.
   It now gives +24 % apogee on long-burn high-altitude rockets.
3. **Seven crashes, all from damaged or extreme input.** None occurs in normal use.
4. **Many accepted-without-comment inputs and misleading report lines.**

## 1. Wrong results in normal use (fix first)

| # | Finding | IDs | Effect |
|---|---|---|---|
| 1 | **The saved wind direction is ignored.** `make_settings` (cli.py:248) always uses `--wind-from` (default 270°, from the west). The saved turbulence and rail direction are ignored too; only wind speed, rail length, rail angle and altitude come from the design. | C1 (checked in the code) | J453x3's saved wind is from the east, so ClusterDuck lands it about 1.2 km from OpenRocket's landing point, on the other side of the pad. The report's OpenRocket table compares distances only (573 m vs 657 m), so this looks like agreement. `--help` says launch conditions default to the saved simulation. |
| 2 | **Tumbling rockets settle into a false trim.** The high-angle model uses \|sin α\|, so flow from behind acts like flow from ahead. | C2, B7 | `recovery_cluster` with every charge failed "glides" at 12 m/s for 140 s and lands 1.6 km away, instead of falling ballistically at about 130 m/s as OpenRocket and `recovery_single` do. The study takes 3× longer. `unstable.ork` tumbles at 179° angle of attack yet reports "Failed flights 0.0 %", with apogee 135 m against OpenRocket's 54 m. |
| 3 | **Rail buttons appear to add no drag.** They are read only as rail guides (ork.py:429). | C3 (code checked; OpenRocket's own formula not yet checked) | Coasting drag is 1–16 % low on the stress rockets, all of which have two buttons. Apogee is +7 % on the 38 mm supersonic rocket even after the base-drag difference is taken out. J453x3 has no buttons and matches OpenRocket's drag within 0.1 %. |

## 2. Known modelling choices that have grown (decide again)

These were kept on purpose. The stress rockets show how large they get.

| # | Choice | Size now | IDs |
|---|---|---|---|
| 4 | **Base drag cut while the motor burns.** OpenRocket 26.11 doesn't cut it. | Apogee vs OpenRocket, with the cut and then without it:<br>• `high_altitude`: +23.6 % → +3.0 % (about 3 km)<br>• `recovery_dual`: +22.7 %<br>• `high_alt_supersonic`: +12.1 % → +3.4 %<br>• `transonic`: +4.0 % → +2.2 %<br>• single-motor series: +2.0–2.7 % → +0.8–1.2 %<br>The README's wording understates it. | K1 |
| 5 | **Classical (1+τ) fin-body interference.** OpenRocket 26.11 uses (1+τ)² below Mach 0.9. | CP is 0.18–0.74 cal further forward; small fins exceed the expected 0.5 cal. On `supersonic`, ClusterDuck's liftoff margin is 0.49 cal against OpenRocket's 0.90, and it warns. With (1+τ)², every design comes within 0.10 cal below Mach 0.9. Above Mach 1.5 the difference varies between designs (unvalidated range; recorded only). | K2, K3 |

## 3. Crashes (tracebacks)

| # | Trigger | IDs |
|---|---|---|
| 6 | **Damaged `.ork` file.** A truncated zip, damaged zip data, or a truncated or bad gzip gives `BadZipFile`, `zlib.error` or `EOFError`. Only `ET.ParseError` is turned into a message (ork.py, `load_xml`). | A1, A2 (checked in the code) |
| 7 | **Output folder path of about 215 characters or more.** It crashes when writing the report, after the whole study has run, and leaves a half-written folder (report.py:1031 and 1153). | A3 |
| 8 | **Truncated HTTP answer, or a bad status line, during a weather download.** `fetch()` doesn't catch `http.client.HTTPException`. | D1 |
| 9 | **Saved `weather.json` with a text `elevation` or `data_top`.** Gives a `TypeError`. | D2 |
| 10 | **`--ignition-sigma inf`.** Matplotlib "Axis limits cannot be NaN or Inf". | B3 |

## 4. Wrong results from unchecked or extreme input

| # | Finding | IDs |
|---|---|---|
| 11 | `--cd -1` is accepted, giving apogees of 10¹⁶ m. `--dry-cg 99999` (CG 73 m behind a 1 m rocket) is accepted with only a note. | B4 |
| 12 | A custom weather CSV with a negative `wind_speed_ms` silently reverses the wind. Multilayer refuses the same value. | D3 |
| 13 | The ascent limit is a fixed 120 s with no option to change it. Flights above about 40 km can never finish, and the height at the cut-off is reported as "Apogee". | C6 |
| 14 | The standard atmosphere uses geometric height instead of geopotential height. Density is 0.5 % low at 14 km and pressure 18 % low at 84 km, compared with ClusterDuck's own multilayer path. Effect under 0.2 % of apogee for these rockets. | C8 |
| 15 | Thrust noise is clipped at zero thrust, which adds impulse at extreme noise levels: +1 % apogee at 80 % noise, +137 % at 1000 %. The default 5 % is unaffected (checked in the code). | B8 |
| 16 | An ensemble with fewer runs than members flies only the first n+1 members, while the report says "51 members". With more runs than members, members get uneven weights. | D5 |

## 5. Misleading or missing messages

- **All motors fail, or the rocket is too heavy to lift off:** the report shows `nan s` and `nan deg`, and apogee 0 m. There is no "no motor lit" or thrust-to-weight message. (B1, B2)
- **Runs stopped for deploying under thrust are reported as "timed out".** A wrong time-limit warning appears, and "Apogee 24 m" is really the stop altitude. (C4)
- **"Lowest static margin" headline is taken at apogee,** where the air is too thin for it to matter (high_altitude shows −0.98 cal). The speed gate ignores air density. (C5)
- **A recovery device that can never deploy gets no warning.** A main set above apogee gives "Landed under recovery 100 %", and only the table shows it never opened. A plugged motor with only an ejection device warns only after the run. (C9)
- **Nothing specific is reported past Mach 5 or above 84.85 km,** where fin lift and drag are frozen and air density is held. (C7)
- **Motor files and mounts dropped silently:**
  - a corrupt or empty `.eng` given with `--motors` is skipped, and the run blames the motor database (A4);
  - a wrong-diameter motor file or `--motor` choice is dropped without saying so (A5);
  - a mount with no motor in the chosen configuration is left out silently (A6).
- **Accepted without a message:**
  - `--rail-travel` longer than the rail (B5);
  - a rail angle of 90° or more, or negative (B6);
  - negative `--sweep` values, `--noise nan`, negative wind, `--altitude` −500 m or 100 km, `--aoa-limit -5` (B9).
- **Weather options ignored without `--weather advanced`:** `--weather-source`, `--site` and `--weather-file` are ignored silently, and `--wind-levels` is ignored with `advanced`. (D4)
- **Weather file messages:**
  - a missing `--wind-levels` file is reported as a malformed typed level (D6);
  - damaged saved-weather files show raw Python text such as `'members'` (D7);
  - any digits are accepted as `--station` (D8).
- **No progress message for up to 120 s while a weather download hangs.** (D11)

## 6. Cosmetic

- **"nan" in recovery headlines** when no charge fires. (C10, B10)
- **The fast-deployment warning counts run 0, but the headline doesn't.** (C11)
- **Run 0's apogee time shifts by about 60 ms** with the other runs, because of the shared time step during descent. (C12)
- **Small kinks:**
  - at Mach 0.9 in drag (OpenRocket has the same shape);
  - at Mach 1.5 in the fin lift slope at an angle of attack.
  (C13)
- **Configuration names:**
  - configurations are listed by their long ID codes only (A7);
  - blank `--config` and `--motor` are ignored, as is a non-numeric diameter in a design (A8).
- **The "Report:" path prints as `?`** for accented or CJK folders when output is redirected. (A9)
- **A negative first wind-level altitude can't be typed.** (D9)
- **Custom CSV leniency:** ragged rows and repeated columns are accepted, and a semicolon-separated file gives an obscure message. (D10)
- **Florida-site wording:** the refusal doesn't mention `--site`, and `demo_cluster.ork` has no site at all. (D12)
- **`runs.csv` mixes text into numeric columns,** and an absurd delay scatter gives eject times of 24 days. (B11)
- **The breakdown extra studies don't scale with `-n`:** `-n 1` takes 126 s with them and 14 s without. (B12)
- **`report.py:494` All-NaN warning** during the unit tests (section 0).

## 7. Performance

All 10 studies finished, with the default extra studies included. Script: `perf.py` in the
evidence folder; results are in `G_performance/performance.txt`.

**Memory and disk are reliable** (identical when a study was repeated):

| Study | Runs | Peak memory | Disk |
|---|---|---|---|
| single_motor | 300 | 229 MB | 8.8 MB |
| single_motor | 1,000 | 425 MB | 9.0 MB |
| single_motor | 5,000 | 1,795 MB | 9.9 MB |
| single_motor | 20,000 | 5,590 MB | 13.3 MB |
| seven_cluster | 300 | 221 MB | 11.2 MB |
| seven_cluster | 5,000 | 1,530 MB | 13.7 MB |
| recovery_dual (7-minute flight with descent) | 100 | 299 MB | 12.9 MB |
| recovery_dual | 300 | 486 MB | 13.0 MB |
| high_alt_supersonic | 300 | 424 MB | 11.6 MB |
| high_alt_supersonic | 3,000 | 3,032 MB | 12.4 MB |

- **Memory grows in proportion to runs × flight length.** It is about 0.28 MB per run for a
  17-second ascent and about 1 MB per run for a 70-second one.
- **High-altitude studies can run out of memory.** A 20,000-run `high_altitude` or
  `high_alt_supersonic` study would need roughly 20–24 GB, more than this 16 GB machine. Nothing
  warns before it runs out. Worth a check on the number of runs × expected flight time, or chunking
  the batch.
- **Disk use stays at 9–14 MB per report**, whatever the number of runs.

**Time is not reliable on this machine today.**

| Study | Runs | Time |
|---|---|---|
| single_motor | 300 | 28 s |
| single_motor | 1,000 | 42 s |
| single_motor | 5,000 | 292 s, then 1,026 s |
| single_motor | 20,000 | 998 s |
| seven_cluster | 300 | 31 s |
| seven_cluster | 5,000 | 123 s |
| recovery_dual | 100 | 63 s |
| recovery_dual | 300 | 93 s |
| high_alt_supersonic | 300 | 60 s |
| high_alt_supersonic | 3,000 | 205 s |

- **The same 5,000-run study took 292 s, then 1,026 s.** During the second run no Python process
  of the test was running, yet the processor was 64 % busy and only 3.5 GB of memory was free.
- **About 25 s of each study is fixed overhead** for the extra studies and charts.
- **Up to 1,000 runs, time grows slowly.** A 300-run study takes about 30 s, the same as the last
  commit. The new recovery code didn't slow it down.
- **Larger studies appear to slow down per run** (20–60 ms per run), but the noise is too large to
  be sure. Repeat sizes of 5,000 and 20,000 on an idle machine before drawing conclusions.

## 8. Tilt from vertical (added after the main run)

Nominal flights were compared with OpenRocket's saved `orientation_theta` (measured from the
horizon, so tilt = 90° − θ). For J453x3, ClusterDuck was given the saved east wind with
`--wind-from 90`, to keep finding #1 out of the comparison. Scripts and output are in
`F_tilt/` in the evidence folder.

**Tilt at burnout** (the report's headline tilt figure):

| Design | OpenRocket | ClusterDuck |
|---|---|---|
| single_motor | 4.29° | 3.93° |
| single_motor_transonic | 2.99° | 2.72° |
| single_motor_supersonic | 1.84° | 1.81° |
| transonic | 2.11° | 1.98° |
| supersonic | 1.02° | 1.28° |
| seven_cluster | 3.09° | 2.82° |
| uneven_cluster | 2.82° | 2.85° |
| marginal_stability | 1.82° | 1.04° |
| heavy_low_thrust | 8.22° | 9.93° |
| high_altitude | 3.46° | 2.79° |
| high_alt_supersonic | 1.87° | 1.89° |
| J453x3 | 4.67° | 3.81° |

Most designs agree within 0.4°. `marginal_stability`, `heavy_low_thrust` and J453x3 differ by
0.8–1.7°.

**Tilt on the way up** (at 25 %, 50 %, 75 % and 90 % of apogee height):

- **Within about 1° up to 90 % of apogee height** for every design except `marginal_stability`,
  which tilts about half as much as in OpenRocket.
- **ClusterDuck is consistently a little more upright.** The gap opens near apogee, where the
  rocket is slow and small differences turn it a long way. Tilt at apogee is 5–19° less (for
  example, high_altitude 52.6° vs 71.8°).

**The cause is the fin-body interference choice (item 5), not drag.**

- With (1+τ)², every design comes within about 0.3° up to 90 % of apogee height, and within 0.4–4°
  at apogee. The exceptions are `seven_cluster`, at 51° vs 62°, and `heavy_low_thrust`, at 70° vs 81°.
- The base-drag cut (item 4) makes no difference to tilt.
- ClusterDuck's lower normal force means weaker weathercocking into the wind.

**During the boost** (launch to burnout; `F_tilt/tilt_boost.out`):

Tilt during the boost is 1–5° in these flights, all on a vertical rail in 3 m/s wind. ClusterDuck
is usually 0.3–1.4° lower.

| Design | Largest difference from OpenRocket during the boost | With (1+τ)² |
|---|---|---|
| single_motor | 1.1° | 0.6° |
| single_motor_transonic | 0.8° | 0.3° |
| single_motor_supersonic | 0.5° | 0.2° |
| transonic | 0.8° | 0.4° |
| supersonic | 0.7° | 0.5° |
| seven_cluster | 1.0° | 0.5° |
| uneven_cluster | 0.8° | 1.0° |
| marginal_stability | 1.9° | 0.5° |
| heavy_low_thrust | 3.5° | 2.5° |
| high_altitude | 1.4° | 0.5° |
| high_alt_supersonic | 0.5° | 0.3° |
| J453x3 | 2.2° | 0.8° |

- **The largest gaps are just after the rail.** J453x3 is at 4.6° against 6.0° a quarter of the way
  through the burn.
- **`heavy_low_thrust` is the worst case.** It leaves the rail at 16.7 m/s and swings: OpenRocket
  goes 10.7° → 5.4° → 8.2°, ClusterDuck 7.5° → 8.1° → 9.9°. The low rail-exit speed makes the swing
  sensitive to timing and damping.
**Tilt from off-centre thrust: checked by hand** (`F_tilt/thrust_check.py`, `thrust_check.out`)

OpenRocket can't fail or delay one motor of a cluster, so it can't serve as the reference here. A
separate flight simulation was written from scratch instead:

- it flies in the plane of the offset motor, which is valid on a vertical rail with no wind;
- it has its own thrust, propellant use, centre of thrust, thrust moment, rail, jet damping,
  aerodynamic damping and integration;
- it borrows only the rocket's normal-force slopes, drag coefficient, atmosphere and mass properties
  from ClusterDuck. The mass properties were first checked against OpenRocket's saved flight:

| At | Mass, CG | Pitch inertia, ClusterDuck vs OpenRocket |
|---|---|---|
| seven_cluster, liftoff | exact | 0.370 vs 0.381 kg m² (−3 %) |
| seven_cluster, burnout | exact | 0.282 vs 0.294 kg m² (−4 %) |
| J453x3, liftoff | exact | 1.325 vs 1.318 kg m² (+0.5 %) |
| J453x3, burnout | exact | 1.033 vs 1.026 kg m² (+0.7 %) |

The ClusterDuck runs were deterministic: run 1, no wind, no scatter of any kind.

| Case | Thrust off the CG, by hand vs ClusterDuck | Turning moment | Tilt, check vs ClusterDuck |
|---|---|---|---|
| seven_cluster, outer motor failed | 5.60 vs 5.60 mm at 0.2 s, 6.17 vs 6.17 mm at 1 s | 3.46 vs 3.46 N m | 4.44° vs 4.45° at 0.5 s; 6.18° vs 6.19° at burnout |
| seven_cluster, nothing failed | 0.11 vs 0.11 mm | 0.078 vs 0.078 N m | 0.11° vs 0.11° |
| J453x3, motor 1 failed | 12.87 vs 12.87 mm | 15.08 vs 15.10 N m | 33.06° vs 33.10° at 0.5 s, then it tumbles; turn rate 1,178.5 vs 1,178.6 °/s at 2 s |
| J453x3, motor 3 lit 0.3 s late | 12.87 vs 12.87 mm before it lights | 15.08 vs 15.10 N m | 19.32° vs 19.36° at 0.5 s; 13.29° vs 13.32° at burnout |
| J453x3, motor 3 lit 0.1 s late | 0.45 vs 0.45 mm at 0.2 s | 0.815 vs 0.816 N m | 1.26° vs 1.26° at 0.5 s; 0.76° vs 0.76° at burnout |

- **ClusterDuck's handling of off-centre thrust is correct.** The two simulations agree within 0.1°
  through the boost in every case, and turn rates agree within 0.2 °/s. The one difference is
  seven_cluster after burnout (6.27° against 6.19°, 0.5 s later): the check flies in one plane,
  ClusterDuck in three dimensions.
- **The rocket's slight lean is real, not an error.** With nothing failed, seven_cluster still tilts
  0.11°. Its CG sits 0.11 mm off the axis, most likely because of the rail buttons, so
  even thrust from all seven motors is 0.11 mm off the CG. The check reproduces it. OpenRocket ignores off-axis mass.
- **Fin-body interference again matters most** (item 5). With (1+τ)², tilt from a failed or late
  motor is about 20 % lower: seven_cluster 5.0° against 6.2° at burnout, J453x3 with a 0.3 s late
  motor 10.1° against 13.3°.
- **Not covered by this check:** how the rocket behaves once it is tumbling or at high angles of
  attack. Both simulations use ClusterDuck's normal-force slopes, so they agree there by
  construction. The J453x3 motor-out case leaves the boost tumbling, and there is no reference for
  what happens after that (see finding #2).

**Also:**

- **The nominal run has no gusts.** It gives the same tilt with `--turbulence 0` and `--turbulence 10`.
- **Tilt direction is wrong whenever the saved wind isn't from the west** (finding #1). The size of
  the tilt is right once the wind is given by hand.
- **The tilt scatter from cluster ignition can now be trusted run by run.** Each run's response to
  late or failed motors is checked by hand (above). What remains unchecked is the input: how much
  real igniters scatter, which the user sets with `--ignition-sigma`.
- **Tumbling rockets settle into a false trim** (finding #2).

## Checked and fine

**Designs and motors:**
- 29 designs read cleanly (examples, stress rockets, 10 from Downloads).
- Every thrust-curve route works, with warnings where expected.
- Bad `--config` values list what is available.

**Reports:**
- 262 reports open in the window, and 134 parse.
- Every chart display view works.
- `runs.csv` columns always match the settings.
- Folders with spaces, accents or CJK characters work.

**Monte Carlo:**
- Byte-identical results for the same seed.
- Run 0 always equals the printed nominal flight.
- Every distribution and failure mode runs at its limits.
- Sweeps work.
- Most invalid values give clear errors.

**Physics against OpenRocket:**
- Mass, CG, burn time and thrust curves match exactly.
- The atmosphere is continuous to 84.85 km, and temperature is within 0.06 %.
- No oscillation through Mach 1.
- No jumps in the aerodynamics on a 1e-4 Mach grid from Mach 0.05 to 6, apart from item C13.
- `high_alt_supersonic` is stable to Mach 3.71.
- J453x3 is unchanged at +2.5 % apogee.

**Recovery:**
- Descent rates within 0.3 % of OpenRocket for every device.
- Ejection times within 1 ms.
- Every scatter option behaves as documented.

**Weather:**
- Every model and source works.
- All 8 sites and 6 stations work.
- The forecast model switches UKV → Met Office global → GFS at 1, 3 and 10 days.
- The Florida and pre-2022 refusals work.
- The cache and `--weather-refresh` work.
- Every network failure gives a clean error, apart from #8.
- Weather above the top of the data is held or blended without a jump, and the report warns.

**Window:**
- Cancel, a second run while one is going, the replace prompt, and closing during a run all work.
- No memory growth over repeated runs.
- The minimum size holds.
- Finding designs across OneDrive is fast and stops on request.

## Not covered

- **OpenRocket comparison above Mach 3.52 or 14.2 km:** no baseline exists. No commercial single-stage motor gets there.
- **A real "nonexistent station" answer from Wyoming:** it answered "Too Busy".
- **`--update-motors`:** it changes the project's motor database.
- **Corrupt `.rse` files, and read-only output folders.**
- **Window checks by eye:** layout was checked for errors only, not visually.
- **Pod or outboard-booster designs:** not built. ClusterDuck appears not to read them.

## Status of every finding on 12 December 2026

Baseline: commit `ea006ad`, flown with the cases of 9 December (411 cases; 42 ended in a
traceback). Numbers above 16 are from
[the 9 December page](STRESS_TEST_FINDINGS_2026-12-09.md). "After Update 1" is the change that
follows this baseline.

| # | Finding | At `ea006ad` | After Update 1 | After Update 2 |
|---|---|---|---|---|
| 1 | Saved wind direction, gusts and rail direction ignored | open | fixed: the design's are flown unless typed over | |
| 2 | Tumbling rockets settle into a false trim | fixed (9 December) | | |
| 3 | Rail buttons add no drag | open | open | fixed: buttons and lugs drag as in OpenRocket |
| 4 | Base drag cut while motors burn | a choice | the cut is off unless asked for (`--base-drag-cut`) | a choice |
| 5 | Classical fin-body interference | fixed where NACA 1307 applies | | fixed for the other fins too |
| 6 | Damaged `.ork` gives a traceback | open (truncated or damaged zip and gzip) | open | fixed |
| 7 | Very long output path: traceback | open | open | fixed: refused before anything is flown |
| 8 | Cut-off weather download crashes | fixed: tried three times, then a clear message | | |
| 9 | Saved weather with a text height: traceback | fixed | | |
| 10 | `--ignition-sigma inf` or `nan`: traceback | open | open | fixed |
| 11 | `--cd -1` and `--dry-cg 99999` accepted | open: `--cd -1` now ends in a traceback; the CG is accepted | open | fixed |
| 12 | Negative wind in a custom CSV accepted | open | open | fixed |
| 13 | 120 s ascent limit: a flight still climbing is reported as its apogee | open | open | fixed: the report says so; `--max-ascent` sets the limit |
| 14 | Geometric height in the standard atmosphere | fixed | | |
| 15 | Large thrust noise raises apogee | open | open | fixed: refused above 100 %, warned above 30 % |
| 16 | Ensemble with fewer runs than members flies only the first, unsaid | open | open | fixed: warned |
| 17 | OhDuck can't map a descent over 1,200 s | open | open (the case that showed it now lands in time, as its apogee is lower) | fixed: a search follows a descent up to 4,800 s |
| 18 | Fins with a swept-back trailing edge skip NACA 1307 | open | open | fixed |
| 19 | A `--motor` of another diameter gets a made-up curve | open: it warns, but blames a missing curve | open | fixed: refused if it cannot fit |
| 20 | `window.json` with an odd graphics quality stops the window | fixed | | |
| 21 | `.cdsim` with a damaged design: traceback | fixed | | |
| 22 | NaN, infinity or huge values: traceback | open (34 cases) | open | fixed: refused |
| 23 | NaN and infinity accepted without a word | open | open | fixed: refused |
| 24 | Absurd values from a weather service flown unchecked | open: every run arcs over, with nothing said about the weather | open | fixed: refused |
| 25 | A damaged kept map download: traceback | fixed | | |
| 26 | A `sites.json` nested thousands of brackets deep stops every command with a traceback (new, unlikely) | open | open | fixed |
| 27 | A `sites.json` saved with a byte-order mark (as some editors do) is ignored: your own sites vanish from the list with nothing said (new) | open | open | fixed |

**A fault in the stress runner, found and fixed on 12 December.** Every case shared one settings
folder, so once one case had downloaded a forecast, later cases for the same site and time flew
the kept copy. The cases that make the weather service fail therefore tested nothing. Each case
now has its own settings folder, and those cases were flown again.

**Added cases** (55, speed levels and the launch-site list, on `ea006ad`): every study flown at
different speed levels and worker counts wrote byte-identical `runs.csv` files. Two ended in a
traceback: finding 26, and finding 6 again (a damaged design with several workers).

**Stress cases on Update 1:** 472 cases, no new traceback (44 on both, all listed above). Five
search cases overran their time limit while the laptop was in and out of standby; flown again, each
took 45 to 90 s, as before.

**Unit tests:** 762 pass on `ea006ad`; 776 on Update 1. Both counts include some tests for the
Review space that are not yet committed.

**Against OpenRocket, before and after Update 1** (29 flights with a saved OpenRocket result, no
scatter):

| | `ea006ad` | Update 1 |
|---|---|---|
| Apogee within 3 % | 15 | 25 |
| Median apogee gap | 2.7 % | 1.2 % |
| Long burn to 13 km (`high_altitude`) | +23.5 % | +2.9 % |
| Landing bearing within 20° (14 flights that land 10 m or more out) | 4 | 13 |

Still outside 3 % on apogee: the unstable rocket (tumbling is modelled differently); `supersonic`,
+7.3 % (findings 3 and 18); `high_alt_supersonic`, +3.3 % at Mach 3.5; and OpenRocket's two-stage
example, +6.6 %, only because ClusterDuck takes the pad's real height, 1,194 m, from the terrain
where the file says 0 (on flat ground at 0 m it agrees within 0.2 %). The one landing bearing
apart is `recovery_dual`, where a long climb and a long descent nearly cancel and leave under
about 100 m.

## Update 2 (13 December 2026)

Rail button and lug drag, OpenRocket's classical fin factor, input and file checks, clearer
messages, warnings for flights outside the checked range and the model-uncertainty settings.

**Stress cases:** 504 cases. One traceback (finding 26, also on Update 1), since fixed. Two J453x3
cases did not run: the design file was not where the runner looked. 228 cases were refused with a
message; most are the NaN, infinite and huge values that are now refused on purpose.

**Unit tests:** 819 run; four failed, all fixed (one was a parachute set to open at a height
opening up to 5 m low, an older fault).

**Against OpenRocket** (the same 29 flights, no scatter):

| | Update 1 | Update 2 |
|---|---|---|
| Apogee within 3 % | 25 | 26 |
| Median apogee gap | 1.2 % | 0.3 % |
| Median top-speed gap | 0.5 % | 0.1 % |
| Median landing-distance gap (15 flights) | 12.5 % | 9.5 % |

Every stress rocket but the unstable one is within 1 % on apogee, and the centre of pressure has a
median gap of 0.00 calibres on every design with an OpenRocket flight.

Two figures that looked wrong were looked into afterwards, and neither is a fault in the flight:

- **Burnout tilt on OpenRocket's air-start example** (8.0 degrees against 4.7). The comparison tool
  set OpenRocket's first burnout against ClusterDuck's last. At the same moments the two agree: 4.6
  against 4.4 degrees at the first burnout, 8.0 against 8.5 at the last.
- **`recovery_dual`'s landing** (117 m against 13 m). Both come down by the same 1,012 m from apogee.
  The difference is in the climb, and OpenRocket's saved flight is one draw of its gusts: with other
  draws it lands 0 to 192 m out. With no gusts the two climbs lean into the wind within 5 %.

**Dropped stages** (found by the same comparison, fixed): a stage or booster that has left is now
given the drag of a body of its own length with an open front, as OpenRocket has it. The core of
`hydra` is within 3 % (was 5 % low), its side boosters within 1 % (were 12 % low) and the lower stage
of `two_stage` exact (was 5 % high).
