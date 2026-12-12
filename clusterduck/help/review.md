# Review a flight

The **Review** space compares what a flight computer recorded with what ClusterDuck simulated: the events of the flight along a timeline, the height, speed and acceleration drawn over the simulation's, a table of the differences, and a 3D replay with the simulated flight as a pale ghost beside the real one. It never changes your design: where it suggests a correction (a drag or impulse factor), it only says so.

## Opening a log

Press **Open flight log…**, or drag the file onto the space. A file ending in `.cdreview` is a saved review and opens as one (see *Saving a review*, below).

Use the export that each maker's own software offers for a flight (look for *Export*, *Save as CSV* or *Save as text*). These are read as that computer writes them, and have been checked against real files:

- **Altus Metrum** (TeleMetrum, TeleMega, EasyMega, EasyMini and the others): the CSV that AltosUI exports. It holds the computer's own flight states, pyro channels, and GPS and gyros where it has them. A file with several flights opens as a list.
- **Featherweight:** the **Blue Raven** app's CSV (the log ending *-LR*, and the high-rate one with gyros and accelerometers); the **Raven**'s Flight Interface Program CSV; and the **GPS tracker**'s CSV, which has a GPS height only. The Blue Raven's *summary* file is not a log and is refused.
- **PerfectFlite:** the text export of the **StratoLogger**, **SL100** and **Pnut** (`.pf2` or `.txt`, with its apogee, ground elevation and the times the drogue and main were fired in the header), and the plain table of time, height, temperature and voltage. The **Alt15K** (`.pfa` or `.csv`) does not say how often it recorded: you are asked, and 10 a second is offered.
- **Eggtimer Quantum:** the flight detail CSV, with the computer's own apogee, drogue and main.
- **Entacore:** the **AIM XTRA** CSV.
- **Altimeter Cloud:** the **Mercury** CSV.
- **Silicdyne Fluctus:** the black box file (`.fbb`) that Fluctus Control Center saves, with no export needed. Its launch, first burnout, apogee, pyro firings and touchdown are read as events. It records the touchdown about a second after the rocket has come to rest.

These are recognised too, but from the maker's manual or other programs: no real file has been checked, and the notes of the log say so. Check that the units and events look right.

- **Eggtimer** (the original) and **Eggtimer Proton:** the flight detail CSV, in feet.
- **Missile Works RRC3:** the mDACS export. It does not say whether it is in feet or metres, so that is worked out from the pressure.
- **Silicdyne Fluctus:** the CSV that Fluctus Control Center exports, with decimal points or commas. No real CSV export has been checked. Its events are read as from a black box file.

### If the computer is wrong or not found

ClusterDuck works out from the file which computer it is from, and **Read as**, beside the file's name, shows the answer. To change it, choose another computer there. A window then shows the columns and units as that computer writes them, for you to check, and can remember the answer for logs with the same headings.

When nothing fits, the same window opens by itself. Choose the **Flight computer** at the top (the likeliest are first) and its columns and units are filled in; change any that are wrong. **Other / not listed** goes by the headings alone, which works for most tables with a time column and a height, pressure or acceleration. **Jolly Logic** is in the list for its units only, as the layout of its export is not known.

A maker's own raw file (the Raven's `.FIPa`, Altus Metrum's `.eeprom` and `.telem`) cannot be read: the message says which export to use instead.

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

- **The OhDuck search:** the search set up in [Recover: OhDuck!](help:ohduck), with what you have marked on its timeline and what was seen. See *Comparing with the OhDuck search*, below.

**Weather** is *As set in Set up*, or *Of the launch day*: the weather recorded for the day and place of the launch, downloaded. It needs a launch time (taken from the log's GPS when it has one) and takes the place from the log's GPS, else from Set up. If it cannot be downloaded, Set up's weather is used and a note says so. **Fly again** flies the simulation again with the choices as they are.

The **Chart** box picks height, vertical speed, acceleration, Mach number, descent rate or the GPS ground track. The logged flight is the solid line and the simulation the dashed one; point at the chart to read off both. The table gives the apogee, the time of each event, top speed and Mach number, peak acceleration, the speed leaving the rail, descent rates and the landing, with the difference and the percentage. Click a row for a note about it.

Two things the table cannot see:

- A log sees burnout only where the thrust stops outweighing drag, which is earlier than the motor's own end. The table has both, and a row **Thrust drops below drag** that is found the same way for the log and the simulation.
- Speeds the computer measured (rather than the flight's own) are its estimate, and the log's Mach number is worked out from its vertical speed.

**What the differences suggest** shows an impulse factor and a drag factor that would make the simulation match. They are estimates from a simple model, shown only: nothing is applied to your design. **Save table…** writes the comparison as a CSV file and **Save charts…** all of the charts as one picture.

## Comparing with the OhDuck search

Set up a search in Recover: OhDuck! (your design, or a search pack), then choose **The OhDuck search** in **Compare with**. ClusterDuck flies the run of the search that fits best what you have marked and seen, the same one OhDuck shows in 3D, so a log can be laid beside a flight that went wrong. The charts, the table, the timeline and the 3D ghost work as they do for any simulation. The weather and launch time are the search's own.

- The **Pctl** column says where the log fell among the search's runs, counting each by how well it matches what was seen.
- **If the search knows something the log's computer told you** (an apogee from the altimeter, a last GPS fix), agreeing with it proves nothing. The notes say what the search knows.
- With a **last GPS fix**, the search flies on from there, so the simulation has no climb: the rows about the climb are left blank.
- If you change the search, Review says so. Press **Fly again** to bring the comparison up to date: it does not refly by itself.

## Which failure?

The **Which failure?** page holds every way of going wrong that the search knows, and what you have marked if it is none of them, against the log. Press **Which failure fits?**. Each case is flown from the pad with the search's weather, and listed with the best first, beside what your log shows:

- apogee and the time to it,
- how fast it fell in the upper half of the descent and at landing,
- when it landed, and how far it came down from the log's last GPS fix.

A case with two quite different outcomes, such as falling nose first or tumbling, or a broken cord taking the parachutes one way or the other, is two rows. **Fit** compares the cases with one another: *fits best*, *fits as well* (the log cannot tell it from the best), *less likely* or *unlikely*. It is not the chance that a failure happened. If even the best case does not come near a reading, the line under the table says so: something differs that no case covers, such as the motor, the drag, the wind or another failure.

The GPS fix and what you saw are not used here, so that the log alone decides, and the log never changes the search. A log that stops early has less to go on, and the notes say what was missing. The log is taken to be from the main body of the rocket. A failure on a part the log was not on, such as a side booster's parachute, leaves no trace in it, so it fits as well as the flight as planned. A saved review keeps the ranking and the flown comparison.

## The 3D replay

**3D replay** opens the [3D view](help:animation) with the flight log and, as a pale see-through ghost, the simulation, both from liftoff. **Back to Review** returns. Under *Graphics* are switches for the ghost and its path line, and a line under the picture gives the log, the simulation and the difference in height, speed and Mach number.

What is the log's and what is borrowed:

- The rocket's height is the log's; its ground track is the GPS's where it has fixes, and the simulation's where not.
- The motors, parachutes and stages that have left follow the simulation, timed by the events matched between the two flights (the simulation's time is stretched or squeezed between them).
- The ground is flat: there is no map.

**Gyros.** For a log with gyros the **Gyros** box says how the rocket is turned. The nose is the axis the motors push along, found from the three-axis accelerometer while they burn; if that is not possible, or the board reads the other way round, pick which of its axes points at the nose, or *Don't use the gyros* to draw the nose along the path of flight. The gyros' zero is read on the pad. How the rocket was rolled on the pad, and whether the board is right- or left-handed, are fitted so that the nose stays near the path of flight. If the flight leaned very little (under 6° on average) the path cannot say, and then the nose stays on the path and only the spin comes from the gyros. A computer's own tilt, if it logs one, is used as a check, and gyros that disagree with the path or the tilt are not used. Not decided by any log: whether the accelerometer reads positive towards the nose (taken as yes), so on a board that does not, the spin turns the wrong way. The notes say what was used.

## Saving a review

**File ▸ Save review…** keeps the log, your edits to the events, the liftoff correction, the column choices the log was read with and the choices on the Compare page in one `.cdreview` file (in the `reviews` folder by default). If the log was compared with the Set up tab or a saved simulation, that simulation is carried inside, so the review opens on another computer. A report is too big to carry: only where it was is kept. A comparison with the OhDuck search is kept as it was flown, with the ranking of the failures, so it opens without the search. **File ▸ Open review…**, or dragging the file onto the space, brings it all back; the Set up tab's, a saved simulation's and a report's flights are flown again.

## What this cannot do

- A log and a simulation of the same rocket still differ by the weather, the motor's real impulse and the rocket's real drag. The table shows how, and the estimates are guesses at why.
- It is only as good as the log: a saturated accelerometer reads low at its peaks (it says so), and a barometer's height is not the air's near Mach 1.
- Comparing with a log does not show that a rocket is safe. See [Limits and safety](help:limits).
