# Reports and charts

Every run saves a report in its own folder under `results`. The **Reports** tab lists every report found there. **Open report file…** and **Add folder…** bring in reports kept elsewhere.

A report folder holds `report.html` (the same report for your web browser), every chart as a PNG, and `runs.csv` with the inputs and results of each run. Run 0 is the nominal flight, without any scatter.

## The tab

- **Results:** the headline numbers and tables.
- **Charts:** step through them with the arrows or the left and right arrow keys.
- **Rocket:** the design, its mass, CG and CP, and the motors.
- The report's worst runs and per-run data, and a way to open the whole report in your browser.

## The charts

- **Centre of thrust:** where the combined thrust acts across the motor face, how far it is from the centre of gravity, and the sideways push that results.
- **Flight:** angle of attack, tilt, static margin, pitch damping, airspeed, altitude and centre of pressure, as bands over all runs. The dark line is the median, the shaded bands the middle 90 % of runs (5th to 95th percentile), and the thin line the nominal run.
- **Spread and causes:** histograms, which inputs matter most, and a comparison of ignition scatter alone against thrust noise alone.
- **Landing map:** where each run came down, when the design has a parachute, and where each separated stage or booster landed.
- **Staging:** when stages separate and air-started motors light. See [Staging and boosters](help:staging).

## Chart display

The **Chart display** menu above a chart thins a chart out:

- *Show all results.*
- *Hide 5th and 95th percentile:* keeps the median and nominal runs, so the axes close in on them.
- *Hide worst case line:* removes only the worst run's line.
- *Show median only:* keeps just the median over the random runs.

It changes the charts only. The median is always taken over every run, and the headline figures and tables do not change. Switches under the menu also turn the bands, each line and each highlight on and off. Two highlights show speed: amber while the rocket is transonic (Mach 0.8 to 1.5) and red while it is supersonic.

## Reading the results

Treat the worst run as the point of the study: a design is judged by its bad days, not its average one. A large angle of attack soon after the rocket leaves the rail, or a margin that drops below about 1 calibre, are the warning signs. Remember what [Limits and safety](help:limits) says: these are estimates.
