# ClusterDuck update: recovery, landing map and stress test (December 2026)

Changes since the initial commit (`0e5c5b6`).

## New: recovery and descent

Runs now fly past apogee to landing when the design has parachutes or streamers.

- **Read from the `.ork`:** each device's size, drag coefficient, deployment event
  (ejection charge, apogee, altitude, launch), delay and per-configuration overrides, plus each
  motor's ejection delay (`none` = plugged).
- **Descent model follows OpenRocket's:** a charge fires its delay after burnout; the first charge
  deploys the ejection devices; once a device is out the rocket becomes a point mass under the
  sum of the devices' Cd·A. Automatic Cd is 0.8 for parachutes and OpenRocket's formula for
  streamers. Deploying under thrust stops the run, as in OpenRocket.
- **Matches OpenRocket:** on the J453x3 design, descent rates agree within 1 % (21.5 vs 21.4 m/s
  to the main, 6.33 vs 6.39 m/s under the main).
- **New Monte Carlo options:** `--no-descent`, `--delay-sigma`, `--delay-units s|pct`,
  `--delay-dist normal|uniform|lognormal`, `--charge-fail PCT`.
- **Warnings:** runs that deployed under thrust, landed with nothing deployed, never landed, or
  deployed faster than the design's warning speed (default 20 m/s).

## New: report

- A **Recovery** section: device table, what each device did over the runs, descent and
  ejection-timing charts, and OpenRocket's saved events and landing point beside the nominal run.
- A **landing map** of every run's landing point, drawn over an aerial image of the pad where one
  is available.
- Descent results added to `runs.csv`; five new headline rows.

## New: launch pad images

- `clusterduck/siteimage.py` places the landing map on a stored aerial image of a club pad.
  Nothing is downloaded when a report is made.
- `tools/fetch_site_image.py` fetches and stitches Esri World Imagery tiles once per pad.
- SARA (Fairlie Moor) has an image and an exact pad position; its club point was corrected.

## Window

- The Design tab lists recovery devices and each motor's ejection delay.
- The Simulate tab has a **Recovery** group: delay scatter, units, distribution, charge-failure
  chance, and a "Fly the descent" checkbox.

## Stress test

- `STRESS_TEST_PLAN.md` and `STRESS_TEST_FINDINGS.md`, with per-area write-ups in
  `tests/stress/findings/`, the generated test rockets in `examples/stress/`, and an OpenRocket
  baseline. Nothing found in it is fixed in this update. The main open items:
  1. the saved wind direction is ignored (always `--wind-from`, default west);
  2. tumbling rockets settle into a false glide;
  3. rail buttons add no drag;
  4. cutting base drag under thrust now gives up to +24 % apogee on long-burn rockets;
  5. seven crashes on damaged or extreme input.

## Tests

- New `tests/test_recovery.py` and `tests/test_siteimage.py`; GUI and report tests updated for
  the new headline rows and charts.

## Safety notice and licence

- MIT licence added (`LICENSE`); the aerial images are not covered by it.
- One safety notice (`clusterduck/safety.py`) now appears under the README's title and in a
  new Safety section, in a highlighted box at the top of every report, on every command-line
  run, and in the window: once on first opening (accept or quit) and as a footer link after.
