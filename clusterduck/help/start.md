# Getting started

ClusterDuck flies your rocket design hundreds of times on the computer, each time with a little random scatter in how the motors light and burn, the wind and so on. The result is a report that shows how much a design's flight can vary, and how badly a cluster of motors can go wrong when they do not light together.

**Before you fly anything real, read** [Limits and safety](help:limits). ClusterDuck estimates and compares flights; it does not show that a rocket is safe.

## Your first run

1. In **Set up**, choose **Open example…**, then pick `starter_G80T` or `cluster_4xH128W`. Or press **Browse…** to open an OpenRocket `.ork` file of your own, or drag one onto the window.
2. Look at the cards: mass, centre of gravity (CG), centre of pressure (CP) and static margin. A margin below 1 calibre is flagged. See [Set up: the design](help:design).
3. Below the design, the *Settings* page holds the settings of the run. Those under *Essentials* are the ones most studies change. The defaults are sensible, so for a first try change nothing. *This run*, beside them, says what the run will do and, once a design has run, about how long it takes. See [Set up: the settings](help:simulate).
4. Press **Run simulation** at the top right. A few hundred runs take from seconds to a few minutes; a bar under the button shows how far it has got.
5. **Results** opens by itself on the finished report. See [Results and charts](help:reports).

## What to look at first

- **Headline results** at the top of a report: apogee, how far the flights spread, and the worst run.
- **Angle of attack** and **static margin** charts: a rocket that turns far from its path early in the flight is the main danger of a cluster.
- **Worst runs**: which flights did worst, and why.
- **Landing map**, when the design has a parachute: where the rocket comes down.

## Where things are

- The window has four spaces: **Set up** (the design and the settings of the run), **Results** (the reports, with their charts and the [3D view](help:animation)), **Recover** ([OhDuck!](help:ohduck), for a lost rocket) and **Review** ([comparing a flight computer's log with the simulation](help:review)). **Ctrl+1**, **Ctrl+2**, **Ctrl+3** and **Ctrl+5** switch between them.
- The strip at the top shows the design, its motors and static margin, the launch site and the weather. Click the site or the weather to change it.
- The menu bar: *File*, *View*, *Run* and *Help*.
- Press **F1** at any time for the help page about the part of the window you are in.
- Hover over a setting in Set up or in the Weather window for a line about it.
- Dark mode is under *View*, or press **Ctrl+D**.

## If something goes wrong

See [Troubleshooting](help:trouble). Words you do not know are in the [Glossary](help:glossary).
