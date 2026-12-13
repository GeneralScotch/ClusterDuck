# ClusterDuck stress test: findings, 2026-12-09

Run on 2026-12-09 against the stress-test plan, before the next update. The first run's page is [STRESS_TEST_FINDINGS.md](STRESS_TEST_FINDINGS.md) (2026-12-05);
numbers #1–#16 and IDs such as B9 or D7 below are that page's.

**Code under test:** commit `32f7c25` on `main` (clean, the same as `origin/main`). Other work was
going on in the project folder at the time, so the commit was exported to a separate folder and
that copy was tested.

**Evidence:** a local folder outside the repository (logs, comparisons, pictures, the "before"
record). Every case below that has an ID in `code` can be run again with
`python tests/stress/run_stress.py --only ID`.

| Area | Plan sections |
|---|---|
| R | 0 Re-check of the 2026-12-05 findings |
| V | 3, 3a OpenRocket comparison and physics |
| M | 1 Designs and motors, 2 Monte Carlo limits, staging and pods |
| W | 4 Weather |
| O | 4b OhDuck! (search) |
| Z | 4c View tab |
| F | 5 Reports and files |
| P | 6 Window |
| X | 6a Bug hunt (fuzzing, extreme values) |
| T | 7 Performance |
| Q | 8 Quality of life |

Nothing was fixed during the test.

## Section 0: starting point

- 378 unit tests pass (`python -m unittest discover tests`, 34 min). One warning:
  `report.py:748 RuntimeWarning: All-NaN slice encountered` (the 2026-12-05 run had it at line 494).
- The GUI tests print 55 Tcl errors (`invalid command name "...show_safety"` and `"..._render"`):
  timers still scheduled when a test window is closed. They don't fail any test.
- About 460 command-line cases were run (the cases now in `tests/stress/stress_cases.py`), plus
  checks by script; about 10 used real downloads.

## Summary

ClusterDuck is in better shape than on 5 December:

- the false "glide" of tumbling rockets (#2) is fixed;
- the centre-of-pressure gap with OpenRocket (#5) is fixed wherever the new NACA 1307 fin-body
  interference applies: within 0.01 calibre at every Mach number on every such fin set;
- the same seed still gives byte-identical results, and run 0 is always the printed nominal flight;
- all 47 real reports in `results/` open, with every chart and view; memory stays flat;
- OhDuck's KML, GPX and offline page are valid, escape odd names, and make no outside requests;
- 48 random option mixes and every bad search option end in a clear message.

The problems, ranked:

1. **Four things that give wrong or missing results in normal use:**
   - the design's saved wind direction is still ignored (#1), which now also puts OhDuck's search
     maps and the 3D view on the wrong side of the pad;
   - OhDuck can't map a main that opened at apogee on a high flight (#17), the commonest
     dual-deploy failure, and blames the design;
   - fins with the trailing edge swept back, and elliptical fins, still use the old interference
     (#18): 5 of the 8 OpenRocket examples compared, with the CP up to 0.9 calibre too far forward;
   - a `--motor` of a different diameter from the mount gets a made-up curve (#19).
2. **Crashes:** the five from 5 December are still there (#6–#10), with four new ones (#20–#22,
   #25). Only #8 can happen in normal use: a weather download cut off on a weak signal at a field.
   The rest need a damaged file (a map download left half-written is the likeliest, #25), a
   hand-edited settings file (#20) or extreme input: 17 option/value pairs of NaN, infinity or
   10¹² end in a traceback (#22).
3. **Unchecked input:** apart from the percentages, no number on the command line is checked
   for being finite. All of #11–#16 are still open.
4. **Messages:** most of 5 December's misleading lines are still there, and a few new ones.

Of the 2026-12-05 findings: 2 fixed, 1 improved, 1 partly fixed, 1 changed (now #19), 1 not
reproduced, 9 not re-checked and 31 still open, plus the base-drag choice, unchanged. The table at
the end lists each.

## 1. Wrong results in normal use (fix first)

| # | Finding | IDs | Effect | Reproduce |
|---|---|---|---|---|
| 1 | **The saved wind direction is still ignored** (open since 2026-12-05). `ork._read_simulations` reads the wind speed but not the direction; every run flies `--wind-from`, default 270°. | R, V | Houdini (saved wind from 90°) and J453x3 land at bearing 90° where OpenRocket lands them at 270°, the same distance out on the other side of the pad; Hydra and all 8 OpenRocket examples compared the same. With `--wind-from 90` they agree. It now also misplaces the OhDuck search maps, the 3D view, and the Simulate tab's "Blowing from" default (270°, not the design's). | `f01_wind_dir_houdini`, `f01_wind_dir_j453` (need `--orfiles`); `compare_openrocket.py` landing bearing |
| 17 | **OhDuck can't map a descent longer than 1,200 s.** The search flies with the 1,200 s descent limit; if no run lands in time it stops with "no run came down: check the design and the failure described". | O | `recovery_dual` (15.5 km apogee), drogue failed and main open at apogee: every descent takes longer than 1,200 s, so there is no search map. With the limit raised to 4,000 s the same search works (rocket 2.5 km east). Main-at-apogee is the classic dual-deploy failure, so this hits high flights exactly when a search is wanted, and the message sends the user to a design that is fine. | `s_drogue_main_apogee` |
| 18 | **Fins with the trailing edge swept back use the old (1+τ) interference.** `naca1307.Interference.applies` turns away fins where sweep + tip chord > root chord, i.e. ordinary parallelogram and clipped-delta fins; OpenRocket 26.11 doesn't. Elliptical and free-form fins aren't covered either. | V | CP further forward than OpenRocket below Mach 0.9: `Airstart timing` −0.90 cal, `supersonic` −0.59 (CNa −19 %), `A simple model rocket` −0.44, `Pods` −0.09; `Clustered motors` (elliptical fins) −0.49. Every fin set that does use NACA 1307 matches within 0.01 cal. The error is on the cautious side for stability, but it changes weathercocking, so landing spread, and gives a false "marginal" warning on `supersonic`. | `compare_openrocket.py` after `nominal` with `--orex` (see `aero.txt`) |
| 19 | **A `--motor` of another diameter gets a generic estimate** (was A5, now worse). A real database motor whose diameter differs from the mount isn't looked up; a generic curve is made instead, and the message says "no thrust curve … Update the motor database". | M | `single_motor` (38 mm) with `--motor K2050ST` (54 mm): 2,176 N s over 1.06 s instead of the real 1,394 N s over 0.77 s (+56 % impulse). A smaller motor in an adapter (`single_motor_supersonic` with `--motor I284W`): 544 N s instead of 591. The same motors in a matching mount are found. | `m06_wrong_diameter_motor` |
| 3 | **Rail buttons add no drag** (open since 2026-12-05). They are read only as rail guides (`ork.py:441`). | R | Part of the +8.4 % apogee on `supersonic`. | (code) |

## 2. Known modelling choices (decide again)

| # | Choice | Now | IDs |
|---|---|---|---|
| 4 | **Base drag cut while the motor burns.** OpenRocket 26.11 doesn't cut it. | Unchanged. Apogee vs OpenRocket: long-burn high-altitude +22.6 to +23.5 %; single-motor series +2.0 / +2.7 / +2.4 %; clusters +3 to +5 %; Hydra +2.7 %, Houdini +2.3 %, J453x3 +2.4 %; OpenRocket's examples −0.6 to +5.7 %. | V |
| 5 | **Fin-body interference.** | Fixed by NACA 1307 where it applies (#18 covers the rest). | V |
| – | **Supersonic fin lift is OpenRocket's lower value, not validated.** | CP and CNa within 0.01 cal of OpenRocket above Mach 1.5 on every design that reaches it (up to Mach 3.5). Still unvalidated against anything but OpenRocket. | V |

## 3. Crashes (tracebacks)

Most likely in real use first.

| # | Trigger | IDs | Reproduce |
|---|---|---|---|
| 8 | **A weather download cut off part-way** (open, now seen end to end): `http.client.IncompleteRead` ends the run with a traceback. Plausible on a weak mobile signal at a field. | R, W | `fail_incomplete` |
| 25 | **A damaged map download kept in the settings folder** (`maps/osm_*.json.gz`): a truncated file gives `EOFError`, a damaged one `zlib.error`, after every flight of a search has been flown. A kept file under 30 days old is read before any download, so the search crashes at that site, online too, until the file is deleted. It can be left truncated if the window is closed or the disk fills while it is written. | O | a truncated `osm_52.66390_-1.52740_6000.json.gz` in an empty settings folder, then `s_runs_20` |
| 20 | **A `window.json` whose `graphics.quality` isn't text** (a list or an object) stops the window opening at all: `TypeError: unhashable type` in `animation_tab.saved_graphics`, raised from `App.__init__`. Started from `ClusterDuck.pyw`, the user sees nothing. Only a hand-edited or damaged file does this; every other damaged settings file tried is ignored correctly. | P | `{"graphics": {"quality": []}}` in `window.json` |
| 7 | **Output path of about 250 characters** (open): `FileNotFoundError` writing a picture, after the whole study has run. | R | `f07_long_path` |
| 6 | **Damaged `.ork`** (open): truncated zip and damaged zip data (`BadZipFile`), truncated gzip (`EOFError`), bad gzip (`zlib.error`). A non-zip or empty file gets a clean message. | R | `f06_*` |
| 9 | **Saved `weather.json` with a text `elevation` or `data_top`** (open): `TypeError`. | R | `f09_weather_text_elev`, `f09_weather_text_top` |
| 21 | **A `.cdsim` whose design member is damaged** (index fine): `zlib.error` from `open_simulation`; only `KeyError` is caught on the second read. | F | (script in the evidence) |
| 22 | **NaN, infinity or 10¹² in 17 option/value pairs** (two of them are #10): `--aoa-limit inf`; `--burn-sigma nan`; `--cd 1e12`; `--dry-cg nan`, `inf`, `1e12`; `--dry-mass nan`, `inf`; `--ignition-sigma nan`, `inf`; `--impulse-sigma nan`; `--noise-tau nan`; `--noise inf`; `--rail-angle inf`; `--rail-azimuth inf`; `--roll inf`; `--turbulence 1e12`. Errors include "Axis limits cannot be NaN or Inf", "cannot convert float NaN to integer", "index -1 is out of bounds", "Too many bins", "math domain error". | X | `extremes` group, e.g. `dry-cg_nan` |
| 10 | **`--ignition-sigma inf`** (open; now an `OverflowError` in `montecarlo`); `--ignition-sigma nan` runs for 50 s, then a Matplotlib traceback. | R | `f10_ignition_inf`, `f10_ignition_nan` |

## 4. Wrong results from unchecked or extreme input

| # | Finding | IDs | Reproduce |
|---|---|---|---|
| 23 | **NaN and infinity are accepted without a word by most numeric options.** `--wind`, `--wind-from`, `--rail-angle`, `--rail-azimuth`, `--roll`, `--cd` or `--altitude` of `nan`: every run "never left the rail" and the headline reads "Apogee, median nan m". `--rail-length` or `--rail-travel` of `nan`/`inf`: "never left the rail", yet run 0 reaches 337 m. `--misalign`, `--wind-dir-sigma` or `--wind-sigma` of `nan`: "nan m". `--altitude=-1e9` flies; `--aoa-limit nan` gives "Runs over nan deg angle of attack". 10¹² for `--dry-mass`, `--noise`, `--misalign` or `--rail-angle` gives 0–28 m with no message. Only the percentage options refuse all three values. | X | `extremes` group (87 cases) |
| 24 | **Absurd values from a weather service are flown without a check.** Winds a thousand times too strong: every run "arced over", no warning that the weather looks wrong. | W | `fail_hugeval` |
| 11 | `--cd -1` accepted (apogee 10¹⁵ m); `--dry-cg 99999` accepted with only a note (open). | R | `f11_cd_negative`, `f11_dry_cg_far` |
| 12 | A custom CSV with a negative `wind_speed_ms` silently reverses the wind (open). | R | `f12_csv_negative_wind` |
| 13 | **The 120 s ascent limit** (open): `high_alt_supersonic` with `--dry-mass 2000 --cd 0.05` is still climbing at 120 s; `apogee_time` is exactly 120 and the headline "Apogee, median 99,300 m" is only the height when time ran out. | R | `to_space` |
| 14 | Standard atmosphere uses geometric, not geopotential, height (open): density −0.5 % at 14 km, −18 % at 84 km. | R | (code) |
| 15 | Thrust noise clipped at zero thrust (open): +3 % apogee at 80 % noise, +191 % at 1,000 %. Default 5 % unaffected. | R | `f15_noise_*` |
| 16 | An ensemble with fewer runs than members flies only the first members (open, `montecarlo.py:214`). | R | `ens_ecmwf_51_n10` |

## 5. Misleading or missing messages

New:

- **Saved weather from another place is flown without a note.** `--weather-source saved` with
  Hydra's `weather.json` (SARA, Fairlie Moor) flies it at the design's site (Twycross), 400 km
  away. Only the height difference is warned, and only in the report. (W1, `saved_hydra_file`)
- **The 3D view blames another version for its own replay.** A tumbling flight re-flown for the
  animation differs a little from the study's run (apogee 144.3 vs 146.8 m) because the replay
  flies with the descent on, and the note says the report "was probably made by another version
  of ClusterDuck". (Z1, `anim_unstable`)
- **Real University of Wyoming soundings failed all day,** first with 400 ("Unable to retrieve
  the data …"), then 503, then "Too Busy". Probably the service; but ClusterDuck shows only
  "refused the request: Bad Request", hiding the service's own explanation, and doesn't suggest
  another station or time. (W6, `real_sounding`)
- `--weather-source past` with a future date suggests "use a balloon sounding"; it should suggest a
  forecast. (W4, `past_future`)
- A forecast 17 days ahead gives the service's raw text ("Parameter 'start_hour' is out of allowed
  range …") instead of "forecasts reach about 15 days". (W5, `fc_17day`)
- `--site` with basic weather moves the site but keeps the design's launch altitude without a
  note. (W2, `basic_site`)
- A search pack for a design with no site writes no KML or GPX, and only the page says why ("Launch
  site not set"). (O, `sp_no_site`)
- Designs with the Florida default site make no map in the 3D view, with no "No map" note. (Z)
- `--separation-sigma 5000` on Hydra: the side boosters "never" separate in 8 of 20 runs (the core
  drops first and takes them along). Physically right; worth a line in the headline. (M)
- Recovery: "Ejection charge fires while still climbing 100 %" alongside "no charge fired in 19
  runs" (`--ignition-sigma 3000` on `recovery_cluster`). (M)

Still open from 2026-12-05:

- **A main set above apogee never opens, with no warning** (C9). `recovery_dual` made heavy
  enough to peak at 160–208 m, below its main's 300 m: the drogue lands it at 54–58 m/s in every run
  and the headline counts it "Landed under recovery". The same happens to a dual-deploy rocket on a
  smaller motor. (`m04_main_above_apogee_heavy`)
- **All motors failed, or too heavy to lift** (B1, B2): `nan s`, `nan deg`, `nan cal` headlines;
  all-motors-failed still prints "Thrust-to-weight on a single motor 4.5, can leave the pad alone".
  (`m01_all_motors_fail`, `m01_too_heavy`)
- "Lowest static margin" taken at apogee (C5): `high_altitude` shows −0.31 cal. (`m03_min_margin_headline`)
- A corrupt or empty `.eng` with `--motors` is skipped and the run blames the motor database, even
  with `--no-motor-database` (A4). (`m06_corrupt_eng`, `m06_empty_eng`)
- Accepted without a message (B5, B6, B9): `--rail-travel 10` on a 1.5 m rail; rail angle 95° (every
  run hits the ground) or −10°; negative `--sweep`; `--noise nan`; `--wind -3`; `--altitude -500` or
  100 km; `--aoa-limit -5`. (`m07_*`)
- Weather options ignored without a word (D4): `--weather-source` and `--weather-file` with basic
  weather, `--wind-levels` with advanced. (`m08_*`)
- A missing `--wind-levels` file is reported as a malformed level (D6); a damaged saved-weather file
  gives "could not be read as saved weather: 'members'" (D7); any digits are taken as a sounding
  station and sent to the service (D8). (`m09_missing_levels_file`, `m10_*`)

## 6. Cosmetic

- **"nan" in headlines** (C10, open): "Fastest deployment nan m/s" when no charge fires or every
  air-start fails; `two_stage`: "Tilt when the air-start is due … nan deg". (`c10_no_charge_fires`)
- 400 kg rocket: "Landed under recovery 0.0 % – 0 without, 0 deployed under thrust, 0 timed out":
  the parts don't add up to the runs (all stayed on the rail).
- Configurations listed by ID only, e.g. "Motor configuration 0cdb888d-…" (A7, open); blank
  `--config` and `--motor` ignored (A8, open).
- Custom CSV: ragged rows still accepted; the semicolon file now gets a readable message (D10,
  partly fixed).
- Florida wording (D12, open): "give --lat and --lon" doesn't mention `--site`.
- `runs.csv` has "failed" in numeric ignition columns; `--delay-sigma 1e6` gives eject times of 12
  days (B11, open).
- `--airstart-max-tilt 180` is refused while the message says "0 (no limit) to 180" (`cli.py:354`).
- Both separations of OpenRocket's three-stage example print as "Separation of Booster stage"
  (the example names two stages alike); the stage number would tell them apart.
- `window.json` with `"dark": "no"` turns dark mode on.
- Two contradicting apogee sightings in OhDuck are both flagged with identical text, not saying
  which is which.
- A `.cdsim` with a missing member: "missing.cdsim is missing There is no item named 'other.ork' in
  the archive" (raw `KeyError` text).
- `report.py:748` All-NaN warning printed in 24 of 39 nominal runs (the descent chart); it shows
  in the window's log.
- The breakdown studies at `-n 1`: 47 s with them, about 15 s without (B12, improved from 126 s vs 14 s).

## 7. Performance

Each job ran twice, one at a time, with the network blocked, on this laptop (8 cores, 16 GB). The first of each pair is usually slower (a cold start); the second is the figure to use.
The other session's work picked up again during the last jobs, so the 1,000-run pair disagrees.
These are the times before the parallel-workers update now being built.

| Job | Runs | Time, 1st / 2nd | Peak memory | Disk | 5 Dec |
|---|---|---|---|---|---|
| `single_motor`, no breakdown | 300 | 43 / 23 s | 195 MB | 8.9 MB | 28 s, 229 MB |
| `single_motor`, with breakdown | 300 | 44 / 34 s | 243 MB | 9.5 MB | |
| `single_motor` | 1,000 | 50 / 84 s | 447 MB | 9.1 MB | 42 s, 425 MB |
| `single_motor` | 5,000 | 198 / 169 s | 1,883 MB | 10.1 MB | 292 then 1,026 s, 1,795 MB |
| `seven_cluster` | 300 | 23 / 23 s | 194 MB | 11.4 MB | 31 s, 221 MB |
| Hydra (staged, boosters, descent) | 100 | 38 / 39 s | 320 MB | 13.3 MB | |
| `recovery_dual` with descent | 300 | 117 / 90 s | 448 MB | 13.4 MB | 93 s, 486 MB |
| Demo (`--demo`) | 300 | 32 / 26 s | 191 MB | 10.7 MB | 24 s |
| Search pack, `recovery_single` (offline) | default | 276 / 231 s | 319 MB | 3.7 MB | |
| Search map, `recovery_dual` main failed | default | 88 / 86 s | 497–592 MB | 0.1 MB | |
| `--info` on Hydra | – | 5 / 5 s | 81 MB | – | |

- **Nothing has got slower or bigger** since 5 December; 300-run studies are a little faster.
- **The breakdown studies add about 11 s** to a 300-run study (B12).
- **Memory is still about 0.36 MB per run** for a 17-second flight, so a 20,000-run study needs about
  7 GB. That size wasn't run: only 3.7 GB was free with the usual programs open, and nothing in
  ClusterDuck warns before memory runs out (as on 5 December).
- **A search pack is the slowest common job:** 4 minutes for a single-stage rocket; Hydra's (744
  runs over its failure cases) took 28 minutes while other cases ran beside it.
- **Disk use stays at 9–14 MB a report**, whatever the number of runs; a search pack is 3.7 MB
  offline and 4.3 MB with real maps.

## 8. Quality of life

**Before-and-after record** (in the evidence folder, for comparison after the next update):
`--help`; the 73 command-line defaults; the window's defaults; fixed-seed `runs.csv` for
`single_motor`, Hydra and `recovery_dual` with their commands; the text results of all 39 nominal
cases; saved-file fixtures; SHA-256 sums of all of it; pictures of the five tabs in light and dark
mode at 1400 × 900 with Hydra loaded.

**Rough edges**, most often met first:

- **Help text:** the description "Monte Carlo of ignition timing and thrust noise for clustered
  rocket motors" is out of date (nothing about staging, recovery, weather, search or the 3D view).
  `MS` means milliseconds for `--ignition-sigma` but metres per second for `--min-speed`; several
  options show bare names without units (`WIND`, `WIND_FROM`, `RAIL_LENGTH`, `RAIL_ANGLE`, `ROLL`,
  `ALTITUDE`); `--aoa-limit` has no help line.
- **The window speaks command-line:** report warnings say "use --rail-travel to shorten it" while
  the Design tab calls it "Guided travel (m)"; the same for other warnings that name options.
- **Cut off or raw:** the Design tab's Motors card shows a raw configuration id
  ("feecd374-0102-…") when the configuration has no name; the Motors table's Mount column is cut off
  ("Sustainer motor tubes (3) (Sustaine"); long details in the Reports tab's results table are cut
  at 1400 px.
- **Names:** the search page's title uses the file name, not the design's name; stage names repeat
  in headlines.
- **Spreadsheets:** "failed" inside numeric columns of `runs.csv`.
- **Service errors** quoted raw (W5, W6).
- **Library warnings** in the log (`report.py:748`).

## Status of the 2026-12-05 findings

| 5 Dec | Now |
|---|---|
| #1 wind direction | Open, and reaches further (#1) |
| #2 tumbling false trim | **Fixed:** `recovery_cluster` with every charge failed falls at about 100 m/s; `unstable` reports 100 % failed, all tumbled |
| #3 rail-button drag | Open |
| #4 base drag | Unchanged (a choice) |
| #5 interference | **Fixed** where NACA 1307 applies; see #18 |
| #6–#16 | Open (#8 and #13 confirmed end to end; #10 now an `OverflowError`) |
| B1, B2, C5, C9, A4, B5, B6, B9, D4, D6, D7, D8 | Open |
| A5 wrong-diameter motor | Changed, now #19 |
| C4 deployment under thrust called "timed out" | Not reproduced in this form |
| C10, A7, A8, D12, B11 | Open |
| D10 custom CSV | Semicolon message fixed; ragged rows open |
| B12 breakdown at `-n 1` | Improved |
| C7, C11, C12, C13, A6, A9, D9, D11, section 8 (tilt) | Not re-checked |

## Checked and fine

**Against OpenRocket 26.11** (the stress rockets, 8 of OpenRocket's own examples, Houdini, Hydra and
J453x3: every design with a saved OpenRocket flight):
- CP and CNa within 0.01 cal along the whole ascent on every fin set NACA 1307 covers, Mach 0.1 to 3.5.
  The one exception is by design: near apogee, past 10° angle of attack, the blend back to the
  classical factor moves the CP up to 0.4 cal (`high_altitude`, Mach 0.07), where the air pushes too
  little to matter.
- Apogee within −0.6 to +5.7 % of OpenRocket on every design but the long-burn high-altitude ones
  (#4) and `supersonic` (+8.4 %: #18 and #3).
- Descent rates equal to the hand formula (7.63 and 7.62 m/s), and to OpenRocket's ground-hit speed
  once the wind is added; landing distances close (Houdini 126 vs 124 m, Hydra 164 vs 179 m).
- Rail exit speed 1–4 % under OpenRocket; tilt at burnout within about 1° on single-body designs.

**Monte Carlo:** byte-identical results for the same seed (single motor with turbulence, Hydra with
staging and descent, `recovery_dual` with delay scatter); run 0 always the printed nominal; no NaN or
infinity in 102 `runs.csv` files from normal input; every distribution, failure mode and air-start
option runs at its limits.

**Staging and pods:** OpenRocket's booster and pod examples, edited copies with 4 and 8 boosters,
stages that never separate or separate at launch, missing booster or sustainer motor: all fly or
are refused with a clear message.

**Weather:** model switching by lead time (UKV to 48 h, Met Office global, then GFS); past forecasts
switch from GFS to Met Office global on 2024-08-12 06 UTC, and 2021-03-22 is refused; ensembles have
51 (ECMWF) and 31 (GFS) members; real forecasts, past forecasts and an ensemble downloaded fine;
Florida falls back to Met Office global; offline, HTTP 500, 429, not-JSON and missing upper air all
give clear messages naming both models tried; the cache and `--weather-refresh` work.

**OhDuck:** 55 cases, no tracebacks; every KML and GPX parses with every coordinate in range; the
offline page makes no outside requests and works at phone size; names with `&`, `<`, quotes, accents
and `</script>` are escaped in the report, the page, KML and GPX; `--search-runs` below 20 is
refused; unknown devices and stages list the right ones; grid references match the Ordnance Survey
worked example to 0.3 mm; the observation window refuses non-finite and out-of-range numbers.

**View tab:** animations of every kind of report, offline (flat ground, "No map" note) and with real
terrain (25 s, 3.7 MB); a missing folder, a report without replay data and a damaged `replay.npz`
give messages.

**Reports and files:** all 47 reports in `results/` open in the Reports tab with every chart in all
four views, maps, heatmaps, `runs.csv` and replay data; `.cdsim` round trip keeps settings and
design bytes identical; damaged, newer-version and path-escaping `.cdsim` files are refused; designs
in a folder named "Dossier é ü 试验" and output to a OneDrive folder with spaces and an accent work.

**Window:** Cancel stops a run in 0.06 s without a half-written folder; closing asks first, then stops
the simulation, the search pack and the View tab's job; memory flat over 141 report openings
(311–340 MB); damaged settings files are ignored, except #20.

**Bug hunt:** 48 seeded random option mixes, no tracebacks.

## Not covered

- C7, C11–C13, A6, A9, D9 and D11, and the tilt checks of 5 December, weren't re-checked. (A9 can't
  be seen with the runner, which sets `PYTHONIOENCODING`.)
- A real sounding (the University of Wyoming was unavailable all day, #W6) and a real answer for a
  station that doesn't exist.
- `--update-motors` (it changes the motor database), corrupt `.rse` files, read-only output folders.
- The window was checked by pictures and with the window hidden; the smallest and largest sizes, the
  Weather window's fields, *Find on this computer* and 20 simulations in a row weren't redone.
- OpenRocket comparison above Mach 3.52 or 14.2 km (no baseline).
- The datum shift for grid references wasn't checked against an authoritative ETRS89 pair.
