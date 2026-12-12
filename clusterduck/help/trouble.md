# Troubleshooting

## The window will not open a design

The line under the cards in Set up says what was wrong. A file that is not a `.ork` design, or is damaged, cannot be read. Try opening it in OpenRocket and saving it again.

## A motor has a rough or guessed curve

The *Motors* page and the warnings in Set up say which curve each motor got. If nothing fits, add a `.eng` or `.rse` file for that motor: see [Thrust curves](help:curves).

## The static margin is flagged

A margin below 1 calibre means the rocket may be marginally stable. Compare the mass, CG and CP with OpenRocket. If the mass or CG are wrong, give your measured values under *Rocket overrides*.

## "The run failed"

*Show log*, under *This run* in Set up, shows what the run printed. The last line is shown in the error box. Common causes:

- A setting is not a number, or is outside its range. The box tells you which, and opens the folded group.
- The weather download failed. Check your internet connection, or choose another source.
- The design is at OpenRocket's default Florida site and an advanced weather source needs a real one.

## A flight log will not open

The message says why. Common causes:

- The file is a **summary** (such as the Blue Raven's) or a **raw binary** download: export the flight as CSV or text from the maker's own software. See [Review a flight](help:review).
- It is a table whose columns cannot be told apart: the window that opens shows a guess for you to correct.
- The log is too short (under a second) or holds no height or acceleration.

## The events of a log look wrong

Drag an event to where it happened, delete one that is not, or add one that was missed. If every time is a little early or late, change **Liftoff taken as**. Charges the computer fired together count once, and a parachute opening is believed only where the descent slowed far more than the barometer's own wander.

## The weather summary shows a warning

The Weather window shows mistakes in red as you leave each box, and *OK* will not close it until they are fixed.

## The results look odd

Try the nominal run (run 0 in `runs.csv`) against OpenRocket. A large difference points to the mass, CG, a motor curve or the weather. See [Limits and safety](help:limits).

## A run takes too long

Reduce *Number of runs*, untick *Compare the sources of scatter* and *Sweep ignition scatter*, or untick *Fly the descent*.

## A shortcut does nothing

Shortcuts wait while a dialog is open. Close it first.
