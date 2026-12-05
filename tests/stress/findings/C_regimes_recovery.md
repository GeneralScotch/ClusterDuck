# Agent C: 3a flight regimes, J453x3 comparison, 4a recovery

Folder: this one. Per-rocket tables: tables/regime_tables.md, tables/recovery_tables.md. Plots: plots/.
Method: cdlib.py reads OR's saved flight from the .ork and flies CD's nominal run through the CLI setup (matches runs.csv row 0). attribution.py patches in memory only: (A) no base-drag cut under thrust, (B) (1+tau)^2 interference. OR's baseline landing_distance_m agrees with its saved lat/lon (recovery_dual's 12.8 m is real: weathercocks 1023 m upwind, drifts 1011 m back).

## Per-regime summary (CD vs OR, nominal)
| design | apogee | peak Mach | coasting Cd | CP (CD-OR) | apogee with OR base drag |
|---|---|---|---|---|---|
| single_motor M0.78 | +2.0 % | +1.2 % | -1 to -1.5 % | -0.42..-0.45 cal | +0.8 % |
| single_motor_transonic M1.09 | +2.7 % | +2.0 % | -1 to -4 % | -0.40..-0.43 | +1.1 % |
| single_motor_supersonic M1.53 | +2.4 % | +1.6 % | -1 to -4 % | -0.36..-0.44 | +1.2 % |
| transonic M1.29 | +4.0 % | +2.8 % | -2 to -6 % | -0.53..-0.69 | +2.2 % |
| supersonic M1.82 | +8.4 % | +2.1 % | -4 to -16 % | -0.58 subsonic, 0.0 at M1.5-1.7 | +7.3 % |
| high_altitude M2.17 | +23.6 % | +13.7 % | -1 to -3 % | -0.60..-0.77 | +3.0 % |
| high_alt_supersonic M3.52 | +12.1 % | +5.4 % | -0.5 to -3 % | -0.18..-0.25 sub, -0.40..-0.53 M1.6-3 | +3.4 % |
| J453x3 M1.15 | +2.5 % | +2.4 % | 0.1-0.2 % | -0.49..-0.59 | - |
Mass, CG, burn time agree exactly everywhere.

## Findings
- C1 wrong result: saved wind DIRECTION (and turbulence) ignored. J453x3 wind from east (winddirection 1.5708); make_settings uses --wind-from default 270. OR apogee 276 m E / lands 573 m W; CD apogee 217 m W / lands 657 m E, ~1.2 km apart. Report's OR table compares distance only (573 vs 657) so it looks like agreement. CLI help says launch conditions default "from the saved OpenRocket simulation"; README says wind from the west. `python -m clusterduck "C:/Users/jacke/Downloads/J453x3 compare.ork" -n 10 --no-breakdown -o j453_cli`. Evidence plots/recovery_J453x3_compare.png, drift.out.
- C2 wrong result: recovery_cluster with all charges failed settles in a false trim (tilt 89 deg, AoA 131.7 deg, margin 0) and glides at 12.2 m/s for 140 s, landing 1.56-1.72 km away, instead of ~ballistic (recovery_single correctly falls at 131 m/s vs OR 129). High-angle model uses |sin a| so flow from behind acts like from ahead. Study 3x slower (438 vs 131 s). `--charge-fail 100 -n 300 --no-breakdown`. Evidence plots/unrecovered_descent.png, unrecovered.out.
- C3 wrong result (moderate): coasting pressure drag too low on rockets with rail buttons (supersonic: OR 0.027 vs CD 0.005 at M0.4; 0.195 vs 0.109 at M1.6; total coasting Cd 5-16 % low). Friction and base match OR to 0.001. Rail buttons read only as rail guides (ork.py ~429). J453x3 (no buttons) matches 0.1 %. Not confirmed in OR source. Evidence drag_breakdown.out, attribution.out.
- C4 misleading: runs stopped for deploying under thrust are "timed out" in runs.csv and headline ("Failed flights 100 % ... timed out"), spurious "time limit before apogee" warning, "Apogee median 24 m" is the stop altitude. variants/deploy_under_thrust.ork; recovery_cluster --delay-sigma 20.
- C5 misleading: "Lowest static margin" headline taken at apogee (high_altitude nominal -0.98 cal at 16.7 m/s, ~30 Pa). With q > 1 kPa the minima are +1.04 and +1.70. Speed gate (10 m/s) ignores density.
- C6 wrong/misleading: fixed 120 s ascent limit (Settings.max_time, no CLI option); flights above ~40-50 km can't finish; altitude at the limit reported as "Apogee" (94 km, Mach 6.55). `high_alt_supersonic.ork --dry-mass 1000 --altitude 30000 -n 10 --no-breakdown`.
- C7 missing message: nothing specific past Mach 5 or above 84.85 km (density held, fin lift/drag frozen at M5); behaviour clean, no NaN. Light variant goes unstable at M4.9-5.1 (CP moves forward in the unvalidated range).
- C8 wrong (small): weather.standard() uses geometric not geopotential height; density 0.24 % low at 11 km, 0.5 % at 14 km; vs CD's own multilayer path pressure -2.1 % at 30 km, -17.9 % at 84 km. With the conversion matches OR to 0.02 %. <0.2 % of apogee for these rockets.
- C9 missing message: device that can never deploy gets no warning (main set above apogee: "Landed under recovery 100 %", only the table shows Main 0 %); plugged motor with ejection-only device warns at run time but not at load.
- C10 cosmetic: "nan" in headlines (Fastest deployment nan m/s, +nan to +nan) in C9 cases and --charge-fail 100.
- C11 cosmetic: fast-deployment warning counts run 0 ("1 of 301") while headline excludes it (0 %).
- C12 cosmetic: nominal run's apogee time depends on the batch (shared time step grows to 100 ms once all under canopy): 16.70 vs 16.64 s; altitude differs 0.01 m.
- C13 cosmetic: small kinks at M0.9 (drag +1.3e-4, slope 1.43 -> 0.47; OR same shape) and fin lift slope at M1.5 with 5 deg AoA. Nothing else jumps > 2e-6.

## Known differences, measured
- K1 base-drag cut under thrust: Cd 0.05-0.24 lower while burning. Apogee vs OR as is -> with OR base drag: high_altitude +23.6 -> +3.0 %; high_alt_supersonic +12.1 -> +3.4 %; transonic +4.0 -> +2.2 %; single-motor series +2.0..2.7 -> +0.8..1.2 %; recovery_dual +22.7 %. About 3 km on long-burn min-diameter rockets; README wording understates it.
- K2 CP interference: 0.18-0.74 cal (more than ~0.5 on small fins, tau 0.34-0.36). (1+tau)^2 brings every design within 0.00-0.10 cal below M0.9. supersonic: CD liftoff margin 0.49 vs OR 0.90 (CD warns). high_altitude min margin above 1 kPa 1.04 vs OR 2.07.
- K3 above M1.5 (recorded only): CP diff supersonic +0.01 at M1.6; high_altitude -0.69/-0.77 at M1.6/2.0; high_alt_supersonic -0.40/-0.50/-0.53 at M1.6/2/3. With (1+tau)^2 high_altitude closes but supersonic opens to +0.65.
- K4 OR artefacts: OR speed of sound linear formula 0.67 % high at 216.65 K (CD correct); rail-exit speed CD 1.3-6 % lower because OR reports end of step after a 1.5 m rod, CD uses 1.465 m; OR trajectory interpolated there matches CD within 0.02 m/s.

## Recovery vs OR
Descent rates within 0.3 % (single 7.633/7.637; dual drogue 26.94/26.98, main 7.617/7.622; cluster streamer 42.35/42.47; J453x3 drogue 20.21/20.21, main 6.214/6.206, opens 20.81/20.79 m/s). Charge and ejection-deployment times within 1 ms. Deployment speed +6.5 % single, +9 % cluster (from apogee difference). Landing vertical speed within 0.1 % (OR ground-hit is total speed). Flight time +1.7 / +3.6 / +12 % (dual, K1). Landing distance single 530 vs 502 m, cluster 26 vs 13 m; dual not meaningful.
Scatter options all behave (delay-sigma s and pct, uniform within bounds, lognormal; charge-fail 0/50/100 -> 0/147/300 of 300 without recovery, run 0 always deploys; --no-descent stops at apogee with a note).
Edge cases: all exit 0. ejection_timing.png still drawn for plugged-motor variant. Variant .ork files are edits, so their OR tables compare against the unedited flight (test artefact).

## Checked and fine
7 x 1000-run studies exit 0, no NaN/inf: single_motor 45 s/425 MB; transonic variant 52 s/467 MB; supersonic variant 49 s/491 MB; transonic 47 s/448 MB; supersonic 47 s/447 MB; high_altitude 173 s/1210 MB; high_alt_supersonic 124 s/1070 MB. Memory ~1.2 MB per run for a 52 s flight: a 20,000-run high_altitude study would need ~24 GB.
Continuity on a 1e-4 Mach grid M0.05-6: no jumps at 0.5, 0.8, 0.9, 1.0, 1.1, 1.5, 2.0, 5 except C13. No oscillation through Mach 1 either way. Atmosphere continuous at all layers to 84.852 km; temperature within 0.06 % of OR. Mass/CG/burn/thrust match OR. high_alt_supersonic stable to M3.71. Extreme pushes: no crash, no NaN.

## Not done
Advanced-weather parts of 3a (no network); OR comparison above M3.52 / 14.2 km (no baseline); custom motor (would need a project file; used --dry-mass/--altitude/--cd, couldn't pass M4.9 with --dry-mass alone); C3 cause in OR source; GUI.
