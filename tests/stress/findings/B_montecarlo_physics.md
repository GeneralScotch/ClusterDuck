# B: Monte Carlo limits and physics edge cases

Output folder: this folder. Each case NAME has NAME.txt (console log, last line `exit=N`), NAME/ (report, charts, runs.csv), NAME.sum (checker line).
Helpers: run.sh (runner), check.py (NaN/inf/impossible-value scan), jobs1-7.txt (every command, format `name design args`).
Common flags added by the runner: `-n N --no-breakdown --seed 1` (N=150 for section 2, 40 for physics, 60 for recovery) unless stated. Full command = `python -m clusterduck examples/stress/<design> <args> -o <folder>/<name>`.

## 1. Findings

### B1 - misleading output: study where every motor fails prints nan and "0 m" apogee
- Severity: misleading or missing message (and cosmetic nan)
- Commands: `... seven_cluster.ork -n 150 --no-breakdown --seed 1 --fail-prob 100` (fp100); same with `--fail-motor 1 2 3 4 5 6 7` (fm_all); `single_motor.ork --fail-motor 1` (fm_single)
- Expected: a clear statement such as "no motor lit in any run" and no nan.
- Observed: console and report show `Time held by the rail, median nan s`, `Largest angle of attack ... nan deg`, `Lowest static margin ... nan cal`, `Apogee, median 0 m   5th-95th 0-0 m`, `Failed flights 100.0 % 150 stayed on rail`. No warning. `Runs over 10 deg 0 %`. runs.csv has blank cells (fine) but the report text is nan.
- Evidence: fp100.txt, fm_all.txt, fm_single.txt (+ their report.html). Also bd_fp100.txt (default breakdown mode, same).

### B2 - misleading: rocket too heavy to lift off gives nan everywhere, no thrust-to-weight message
- Severity: misleading or missing message
- Commands: `single_motor.ork --dry-mass 50000` (dm50000), `--dry-mass 1e9` (dm1e9)
- Expected: "thrust is less than weight, rocket cannot leave the pad" (the report prints a "Thrust-to-weight" line for other cases, e.g. fp100).
- Observed: "40 stayed on rail", all metrics `nan s / nan cal / nan m/s`, nominal also nan, no T/W line, no explanation. The report.html contains the same "nan s/deg/mm".
- Evidence: dm50000.txt, dm1e9.txt, dm50000/report.html

### B3 - CRASH: `--ignition-sigma inf`
- Severity: crash (unvalidated input; the negative value is rejected cleanly, inf is not)
- Command: `python -m clusterduck examples/stress/single_motor.ork -n 20 --ignition-sigma inf --no-breakdown --seed 1 -o bad_inf`
- Observed: RuntimeWarning "invalid value encountered in subtract" at montecarlo.py:150, then crash in write_report -> section("Thrust") -> matplotlib. Last lines:
  `File ".../matplotlib/axes/_base.py", line 3913, in _validate_converted_limits`
  `ValueError: Axis limits cannot be NaN or Inf`   (exit=1)
- Expected: "--ignition-sigma must be a finite number".
- Evidence: bad_inf.txt. Related: `--noise nan` (bad_nan) is accepted silently and runs (no message, nan treated as no/other scatter) - see B9.

### B4 - wrong result / missing validation: negative or absurd drag and CG overrides
- Severity: wrong result
- Commands: `single_motor.ork --cd -1` (cdneg); `--dry-cg 99999` (drycg_huge)
- Observed (cdneg): accepted without message; nominal apogee 2.08e16 m, one run 3.2e22 m, max speed far over Mach 10, "Failed flights 2.5 %". (`--cd 0` gives a plausible drag-free 4.5 km.) drycg_huge: CG at 73,683 mm on a 1.13 m rocket, margin -1103 cal, flies normally to 1887 m with "Failed flights 0.0 %" and only a "Note: static margin ... only -1103.07 calibres".
- Expected: "--cd must be positive" (like --dry-mass and --rail-length already do); a CG outside the rocket should be rejected or warned.
- Evidence: cdneg.txt, cdneg/runs.csv, drycg_huge.txt

### B5 - misleading: `--rail-travel` longer than the rail is accepted silently
- Severity: misleading or missing message
- Command: `single_motor.ork --rail-length 1.0 --rail-travel 3.0` (travel_long)
- Observed: header prints `Launch: rail 1 m` and `Attitude held for 3.000 m of travel`; rocket is guided 3 m on a 1 m rail, speed off rail 34.8 m/s (vs 25 m/s for default), apogee 1793 m. No warning.
- Expected: warning or error (travel cannot exceed the rail; the code already errors when the lug sits above the top of the rail, so a check exists for the other direction).
- Evidence: travel_long.txt. (travel 0/negative gives a clean error "--rail-travel must be positive".)

### B6 - misleading: rail angle >= 90 or negative accepted without message
- Severity: misleading or missing message
- Commands: `--rail-angle 90` (rail90), `--rail-angle 120` (rail120), `--rail-angle -10` (railneg)
- Observed: rail90/120: runs fly "Failed flights 100 % ... 40 hit ground", nominal margin printed as `nan cal`; no statement that the rail points at or below horizontal. railneg: header says "rail 1.5 m at -10 deg" and flies normally (apogee 1774 m) with no message.
- Expected: a validation message (0 to < 90 degrees) or at least a warning.
- Evidence: rail90.txt, rail120.txt, railneg.txt. Note: 85 deg also gives 100 % "arced over under thrust" with apogee 3-6 m (rail85.txt, wind30_rail85.txt); plausible physically, no message that the launch is hopelessly unsafe.

### B7 - misleading: unstable design flies as "0.0 % failed flights"
- Severity: misleading or missing message
- Command: `python -m clusterduck examples/stress/unstable.ork -n 40 --no-breakdown --seed 1 -o unstable`
- Observed: no crash. Console has only `Note: static margin at liftoff is only -3.68 calibres` (the word "only" for a negative margin is odd). Results show angle of attack 179.9 deg, 100 % over 10 deg, tilt 159.7 deg, but `Failed flights 0.0 %`, apogee 135 m (all runs status "apogee"). OpenRocket baseline apogee for this design is 53.8 m (tumbling model differs; max AoA 179 in both).
- Expected: an explicit "UNSTABLE: CP ahead of CG, the rocket will tumble" warning in the Warnings block and counted as failure/instability. dm1 (`--dry-mass 1`, margin -1.59) is flagged as 100 % "arced over", so the classification is inconsistent between the two.
- Evidence: unstable.txt, dm1.txt, examples/stress/openrocket_baseline.csv

### B8 - wrong result: thrust noise biases total impulse upward (clipping at zero), no warning at extreme values
- Severity: wrong result (extreme inputs) / misleading
- Commands: `seven_cluster.ork --noise 80` (noise80), `--noise 1000` (noise1000), compared with `--noise 0` (noise0), all `-n 150 --seed 1`
- Observed: mean apogee: noise0 1603 m, noise80 1619 m (+1 %), noise1000 3808 m (+137 %), max 4328 m, max speed 1430 m/s (Mach 4) for a 7 x G80 cluster whose nominal apogee is 1602 m. Zero-mean noise should not raise the mean impulse; negative thrust is evidently clipped, so the clipped noise adds impulse. Nothing in the console says the noise level is implausible or that impulse is no longer conserved.
- Expected: noise normalised so impulse is preserved, or a warning for large --noise.
- Evidence: noise0/noise80/noise1000 folders and .txt

### B9 - misleading/cosmetic: input validation gaps (all accepted silently)
- Severity: misleading or missing message (minor)
- `--sweep 0 -10`: -10 is silently turned into 0, producing two identical "Extra study: ignition scatter 0 ms" studies (sweep_neg.txt). Negative sigma elsewhere is rejected cleanly.
- `--noise nan` accepted and runs (bad_nan.txt), `--seed 99999999999999999999` accepted (bad_seedbig.txt), `--aoa-limit -5` prints "Runs over -5 deg angle of attack 100 %" (bad_aoa.txt), `--wind -5` accepted (windneg: header "wind -5 m/s from 270 deg"), `--altitude -500` and `--altitude 100000` (above the 84.9 km atmosphere top) accepted with no message (altneg, alt100k), `--misalign 90` and `--noise-tau 1000000` accepted (mis90, noisetau1e6).

### B10 - cosmetic: nan in recovery lines when every charge fails
- Severity: cosmetic
- Command: `recovery_single.ork -n 60 --no-breakdown --seed 1 --charge-fail 100` (rec_cf100)
- Observed: `Fastest deployment, 95th percentile nan m/s`, `Ejection charge fires while still climbing nan %   vertical speed then +nan to +nan m/s ... no charge fired in 60 runs`. The "no charge fired" part is right but the nan fields should be replaced with text. Same lines in rec_cf100_fp and rec_wind30 (charge-fail 100).
- Also runs.csv run 0 (nominal) still fires its charge (landing "landed under recovery", 1 of 61) - consistent with how --fail-prob 100 keeps run 0 nominal, but could surprise.

### B11 - cosmetic: odd values in runs.csv
- Severity: cosmetic
- `--delay-sigma 1000000` (rec_sig1e6): eject_time up to 2,143,130 s (24 days) in runs.csv for runs whose charge "fires" long after landing, counted as "landed under recovery" in 38 runs while the console says 23 "without" (consistent only if late firing is treated as no deployment; worth a look).
- Text ("failed", "landed under recovery", etc.) is mixed into otherwise numeric columns (`motorN_ignition_s` = `failed`); blank cells for runs that never left the rail. Any naive numeric parse of runs.csv hits these. Not a bug in itself.

### B12 - observation: default study with the one-source breakdown is slow at tiny run counts
- Severity: cosmetic / performance note
- `single_motor.ork -n 1` (default, breakdown on): 126 s (bd_n1, with another agent also running); `-n 1 --no-breakdown`: 14 s. The breakdown extra studies evidently do not scale with -n. Same: bd_fp100 143 s, bd_ig2000 173 s for -n 30.

## 2. Checked and fine
- Runs 1, 2, 300, 3000 (single_motor, seed 1): all exit 0; 3000 runs took 92 s; no NaN/inf; apogee 1617-1970 m. `-n 1` gives 2 rows (run 0 + 1 run) and a report; the 5th-95th apogee band collapses to one value without error.
- All 150-run studies scanned (check.py): no NaN/inf numeric values, no negative apogee, no Mach > 10 (except B4 negative Cd), no angle of attack above 180 deg. Run 0 apogee equals the printed "nominal" apogee in every study that has one (automatic cross-check over all folders, no mismatches).
- Ignition scatter 0 ms and 2000 ms with all four distributions (also 0 ms exponential/lognormal): ok, identical results at 0 ms across distributions (1578-1627 m), plausible failures at 2000 ms (arced over / hit ground 8-64 %), failed-flight percentage on console matches runs.csv status counts.
- --fail-prob 0 / 50 / 100; --fail-motor each of 1-7 individually, all 7, and on the single-motor rocket: ok (apart from B1). --fail-motor 8 and 0: clean error "there is no motor 8 (1 to 7)".
- Impulse and burn sigma 0 / 50 / 300, noise 0 / 80 / 1000, noise-tau 1e6, misalign 0 / 5 / 30 / 90, combined extreme (noise 80, impulse 50, burn 50, misalign 30, ignition 2000, fail 50): all finish, no crash. `--noise-tau 0`: clean error.
- --sweep: 13-value sweep (sweep12, 108 s), default sweep, ignition_sweep.png written; non-numeric value gives a clean argparse error.
- Bad values with clean messages: `-n 0`, `-n -5`, `-n 2.5`, `-n abc`, `-n 1e9`, negative ignition/noise/impulse/burn/misalign sigma, fail-prob 150 and -5, charge-fail 150, negative seed, seed 1.5, rail-length 0/negative/0.01 (lug-above-rail message), rail-travel 0/negative, dry-mass 0/negative, delay-sigma negative.
- Seeds: same seed twice byte-identical runs.csv for single_motor (seedA/seedB md5 5c3bb2aa...) and seven_cluster (seedD/seedE md5 88392765...); seed 8 differs (seedC 4b8121da...).
- Rail angle 0 / 45 / 85 (apogee 1691-1911 / 864-997 / 3-6 m with 100 % arc-over at 85, plausible); rail length 100 m; wind 0 / 15 / 30 / 100 m/s (apogee falls smoothly 1697-1917 / 1566-1790 / 1311-1533 / 292-438); altitude 2000 m (apogee rises 1840-2091), 9000 m; dry mass 1 g and 10 g (flagged unstable, no crash), 50 kg (B2); marginal_stability.ork and heavy_low_thrust.ork run cleanly.
- Recovery on recovery_single.ork: --no-descent (ignores delay and charge options, no descent columns), --delay-sigma 100 / 1e6, --delay-units pct 0 / 50 / 500, each --delay-dist (normal, uniform, lognormal; also lognormal sigma 100 and uniform 150 %), --charge-fail 0 / 50 / 100, with --fail-prob 50 and --wind 30: all exit 0, no crash; pct 0 and sigma-less results match the baseline apogee/landing.
- Default (breakdown on) study with -n 1, --fail-prob 100, all scatter zero, and ignition 2000 ms exponential: all complete (zero-scatter case gives identical 1602 m everywhere, no divide-by-zero).

## 3. Not done
- 5,000 and 20,000-run cases and peak memory (assigned to the performance section; 3,000 cap respected). Timing recorded only incidentally.
- Section 3 "Supersonic J453x3" and the OpenRocket 26.11 comparison (other agent).
- --weather advanced and any network option (no network).
- Most physics runs used 40-60 runs (not 300+) for time; the breakdown studies were only run in a few cases (bd_*).
- Did not compare unstable/marginal designs' time histories with OpenRocket beyond the baseline CSV line; ClusterDuck vs OpenRocket numbers for the stress rockets are not part of this section.
- Did not inspect the PNG charts visually (only console, runs.csv and report text were scanned).
