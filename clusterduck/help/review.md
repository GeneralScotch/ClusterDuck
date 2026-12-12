# Review a flight

The **Review** space compares what a flight computer recorded with what ClusterDuck simulated: the events of the flight along a timeline, the height, speed and acceleration drawn over the simulation's, a table of the differences, and a 3D replay with the simulated flight as a pale ghost beside the real one. It never changes your design: where it suggests a correction (a drag or impulse factor), it only says so.

## Opening a log

Press **Open flight log…**, or drag the file onto the space. A file ending in `.cdreview` is a saved review and opens as one (see *Saving a review*, below).

Use the export that each maker's own software offers for a flight (look for *Export*, *Save as CSV* or *Save as text*). These are read as that computer writes them, and have been checked against real files:

- **Altus Metrum** (TeleMetrum, TeleMega, EasyMega, EasyMini and the others): the CSV that AltosUI exports. It holds the computer's own flight states, pyro channels, and GPS and gyros where it has them. A file with several flights opens as a list.
- **Featherweight:** the **Blue Raven** app's CSV (the log ending *-LR*, and the high-rate one with gyros and accelerometers); the **Raven**'s Flight Interface Program CSV; and the **GPS tracker**'s CSV, which has a GPS height only. The Blue Raven's *summary* file is not a log and is refused.
- **PerfectFlite:** the text export of the **StratoLogger**, **SL100** and **Pnut** (`.pf2` or `.txt`, with its apogee, ground elevation and the times the drogue and main were fired in the header). The **Alt15K** (`.pfa` or `.csv`) does not say how often it recorded: you are asked, and 20 a second is offered.
- **Entacore:** the **AIM XTRA** CSV.
- **Altimeter Cloud:** the **Mercury** CSV.

Any other table of numbers with a time column and a height, pressure or acceleration is read from its headings. When the columns or their units cannot be told apart, a window shows the best guess for you to correct, and remembers your answer for logs with the same headings. The **Eggtimer**, **Missile Works** and **Jolly Logic** are recognised by name only: no real file of theirs has been checked, so check the units. Raw binary files (such as the Raven's own `.FIPa`) cannot be read: export the flight as CSV from the maker's software.

## The Events page

The line along the top shows the events of the log; under it, in a second row, the events of the simulation, joined to the ones they match. The curve below is the logged height.

- Each event says **how it was found**: *the computer* (it logged the event itself: a flight state, a pyro channel losing continuity, a flag or a time in the file's header), *the data* (found from the height and acceleration, with how sure that is), or *you*.
- **Several outputs that fire the same charge count once.** Computers often repeat an output for redundancy, so charges that fire within 5 s of each other are one charge, and only the first counts. The event says how many repeats it folded in.
- A parachute opening is found from the descent slowing sharply, and counts only if the slowing is far bigger than the descent rate's own wander. A barometer's rate is noisy, so where the computer logged when a charge fired, only an opening that follows it is believed. A parachute that opens at apogee shows only as the charge.
- **Drag** an event to when it really happened. **Double-click the line** of the log, or click the height curve and press **Add event**, to add one that was missed; choose its kind first. **Delete** removes one, and **Undo edits** brings it back. **Find events again** looks at the log again and keeps what you changed.
- **Liftoff taken as** moves the zero of every time: if the liftoff found is a little early or late, correct it here.
- **Pair** joins the logged event picked to the simulated one you click; **Unpair** leaves it alone. Events are matched in order by kind and time, and a pair you make wins.

## The Compare page

Choose what to compare with in **Compare with**:

- **The design in Set up:** the design and settings as they are now. Only the nominal run is flown (nothing scattered), in the background, with the weather chosen below.
- **A saved simulation (.cdsim)** or **a finished report:** a report also gives the spread of its Monte Carlo runs, and a **Pctl** column then says where the flight fell among them ("apogee at the 34th percentile").

**Weather** is *As set in Set up*, or *Of the launch day*: the weather recorded for the day and place of the launch, downloaded. It needs a launch time (taken from the log's GPS when it has one) and takes the place from the log's GPS, else from Set up. If it cannot be downloaded, Set up's weather is used and a note says so. **Fly again** flies the simulation again with the choices as they are.

The **Chart** box picks height, vertical speed, acceleration, Mach number, descent rate or the GPS ground track. The logged flight is the solid line and the simulation the dashed one; point at the chart to read off both. The table gives the apogee, the time of each event, top speed and Mach number, peak acceleration, the speed leaving the rail, descent rates and the landing, with the difference and the percentage. Click a row for a note about it.

Two things the table cannot see:

- A log sees burnout only where the thrust stops outweighing drag, which is earlier than the motor's own end. The table has both, and a row **Thrust drops below drag** that is found the same way for the log and the simulation.
- Speeds the computer measured (rather than the flight's own) are its estimate, and the log's Mach number is worked out from its vertical speed.

**What the differences suggest** shows an impulse factor and a drag factor that would make the simulation match. They are estimates from a simple model, shown only: nothing is applied to your design. **Save table…** writes the comparison as a CSV file and **Save charts…** all of the charts as one picture.

## The 3D replay

**3D replay** opens the [3D view](help:animation) with the flight log and, as a pale see-through ghost, the simulation, both from liftoff. **Back to Review** returns. Under *Graphics* are switches for the ghost and its path line, and a line under the picture gives the log, the simulation and the difference in height, speed and Mach number.

What is the log's and what is borrowed:

- The rocket's height is the log's; its ground track is the GPS's where it has fixes, and the simulation's where not.
- The motors, parachutes and stages that have left follow the simulation, timed by the events matched between the two flights (the simulation's time is stretched or squeezed between them).
- The ground is flat: there is no map.

**Gyros.** For a log with gyros the **Gyros** box says how the rocket is turned. The nose is the axis the motors push along, found from the three-axis accelerometer while they burn; if that is not possible, or the board reads the other way round, pick which of its axes points at the nose, or *Don't use the gyros* to draw the nose along the path of flight. The gyros' zero is read on the pad. How the rocket was rolled on the pad, and whether the board is right- or left-handed, are fitted so that the nose stays near the path of flight. If the flight leaned very little (under 6° on average) the path cannot say, and then the nose stays on the path and only the spin comes from the gyros. A computer's own tilt, if it logs one, is used as a check, and gyros that disagree with the path or the tilt are not used. Not decided by any log: whether the accelerometer reads positive towards the nose (taken as yes), so on a board that does not, the spin turns the wrong way. The notes say what was used.

## Saving a review

**File ▸ Save review…** keeps the log, your edits to the events, the liftoff correction, the column choices the log was read with and the choices on the Compare page in one `.cdreview` file (in the `reviews` folder by default). If the log was compared with the Set up tab or a saved simulation, that simulation is carried inside, so the review opens on another computer. A report is too big to carry: only where it was is kept. **File ▸ Open review…**, or dragging the file onto the space, brings it all back and flies the simulation again.

## What this cannot do

- A log and a simulation of the same rocket still differ by the weather, the motor's real impulse and the rocket's real drag. The table shows how, and the estimates are guesses at why.
- It is only as good as the log: a saturated accelerometer reads low at its peaks (it says so), and a barometer's height is not the air's near Mach 1.
- Comparing with a log does not show that a rocket is safe. See [Limits and safety](help:limits).
