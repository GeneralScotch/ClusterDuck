# Results and charts

Every run saves a report in its own folder under `results`. **Results** lists every report found there, under the name of the design it is of, newest first. Type in **Find** to show only the reports whose name or design holds those letters. **Open file…** and **Add folder…** bring in reports kept elsewhere.

A report folder holds `report.html` (the same report for your web browser), every chart as a PNG, and `runs.csv` with the inputs and results of each run. Run 0 is the nominal flight, without any scatter.

## The pages of a report

- **Results:** a line saying how many things to check (click it for the list), the headline numbers as cards, and the other results below them.
- **Charts:** step through them with the arrows or the left and right arrow keys.
- **3D view:** a typical flight of the report replayed in 3D. See [The 3D view](help:animation).
- **Rocket:** the design, its mass, CG and CP, and the motors.
- The report's worst runs and per-run data, and a way to open the whole report in your browser.

## The charts

- **Centre of thrust:** where the combined thrust acts across the motor face, how far it is from the centre of gravity, and the sideways push that results.
- **Flight:** angle of attack, tilt, static margin, pitch damping, airspeed, altitude and centre of pressure, as bands over all runs. The dark line is the median, the shaded bands the middle 90 % of runs (5th to 95th percentile), and the thin line the nominal run.
- **Spread and causes:** histograms, which inputs matter most, and a comparison of ignition scatter alone against thrust noise alone.
- **Landing map:** where each run came down, when the design has a parachute, and where each separated stage or booster landed.
- **Staging:** when stages separate and air-started motors light. See [Staging and boosters](help:staging).

## Landing areas and heatmaps

On the landing map each stage has its own colour, the same as its landing points. Its **1σ area** (solid outline, stronger fill) holds about 39 % of its landings and its **2σ area** (dashed outline, lighter fill) about 86 %. On a map, 1σ and 2σ do not hold 68 % and 95 % as they do along a single line, because the landings spread in two directions at once. The areas are worked out from the spread of every random run that landed, as if it were a bell curve in both directions, so a lopsided spread or a few far-off landings stretch them. With more than one stage the 2σ areas are drawn first and the 1σ areas over them, and each stage is named at the top of its 2σ area.

The **1σ / 2σ areas** switch under the chart turns the areas on and off. Where the runs came down most often has a chart of its own, **Landing concentration**, so no landing marker hides it: graded bands, each a tenth of the densest spot, run from light yellow where few runs landed through orange and red to deep crimson where most did, with a scale beside the map. **Heatmap stage** under the chart picks which stage it shows. The report in your browser shows the map with the areas, then a concentration chart for each stage. Reports made before this version have no landing data to redraw from, so the switches are greyed out there.

## Chart display

The **Chart display** menu above a chart thins a chart out:

- *Show all results.*
- *Hide 5th and 95th percentile:* keeps the median and nominal runs, so the axes close in on them.
- *Hide worst case line:* removes only the worst run's line.
- *Show median only:* keeps just the median over the random runs.

It changes the charts only. The median is always taken over every run, and the headline figures and tables do not change. Switches under the menu also turn the bands, each line and each highlight on and off. Two highlights show speed: amber while the rocket is transonic (Mach 0.8 to 1.5) and red while it is supersonic.

## Reading the results

Press **Full screen** on a chart, or double-click it, to see the whole chart on the screen. **Esc** leaves.

**Failed flights** are runs that did not reach a normal apogee, or tumbled on the way up (past 60 degrees of angle of attack while still faster than 20 m/s).

Treat the worst run as the point of the study: a design is judged by its bad days, not its average one. A large angle of attack soon after the rocket leaves the rail, or a margin that drops below about 1 calibre, are the warning signs. Remember what [Limits and safety](help:limits) says: these are estimates.
