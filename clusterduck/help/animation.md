# The View tab

A 3D replay of one flight from the report open on the Reports tab: the run nearest the median apogee, time to apogee and landing point. It is made only when you press **Create animation**, and is kept in the report's folder, so it opens at once next time.

## Making one

1. Open a report on the [Reports tab](help:reports).
2. Come to this tab and press **Create animation**. It takes a few seconds, and longer when it has a map to download.

**Make again** flies the run and downloads the map afresh. A report made by an older version of ClusterDuck does not hold what is needed: run the study again.

## Watching

- **Play** and **Pause**, or the space bar. **Restart** goes back to liftoff.
- **◀ Event** and **Event ▶**, or the left and right arrow keys, step from one event to the next. Click an event in the list to go straight to it.
- The speed box slows the flight to a tenth or runs it up to 50 times faster, and the slider goes to any moment.

## Cameras

The **Camera** box follows any stage or booster (until it separates, the camera follows the whole rocket), watches from beside the pad, or stands back to show the whole flight. Drag the picture to look round, turn the mouse wheel to move nearer or further, and double-click to reset.

## The information bar

From left to right along the bottom of the picture:

- **Motors,** seen from behind: filled while burning, outlined when not, and crossed in red when one failed to light or was held off.
- **Attitude:** which way the body points. N is north, as the camera sees it.
- **Timeline** of the events round this moment, the clock, and what the body is doing.
- **Speed** and **altitude** of the body followed.

## Graphics

The **Graphics** menu picks **Low**, **Medium** or **High** quality: higher has smoother edges, a sharper map and, above Low, twice the frames each second. Under it are switches for the satellite imagery, hills, flight path lines, flames and smoke, name labels, distance haze and information bar. Each switch hides only that one thing. The choices are remembered.

## The map

When the study has a launch site (the design's, or the one picked as *Launch site* on the [Simulate tab](help:simulate)), the ground round it is downloaded as the animation is made: heights from the Terrain Tiles on Amazon's public data and pictures from Esri World Imagery. Asking for them tells those services roughly where the site is. A club pad with a saved picture uses that picture. Where that picture comes from an older, cloud-free Esri release (as at Machrihanish), the ground around it is taken from the same release. Without a site, or with a design still at OpenRocket's default site in Florida, the ground is flat with a grid of 100 m squares.

## What is real

- The flight is that run of the study flown again: where everything is, how fast, when the motors light and burn out, when stages separate and when parachutes open.
- The simulation lands everything at the height of the pad: it knows nothing of the hills. Where something has landed and the map's ground is 3 m or more higher or lower, a yellow line and a note say so.
- A stage that is tumbling, under a parachute or on the ground has no attitude in the simulation, so the way it is drawn then is only for show, as are the flames and smoke.
- The 3D picture needs Windows and a graphics driver with OpenGL.
