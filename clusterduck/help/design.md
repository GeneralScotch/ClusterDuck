# The Design tab

This is where you choose the rocket. ClusterDuck reads an OpenRocket `.ork` file and works out its mass, balance and stability, and which thrust curve each motor gets.

## Opening a design

- **Browse…** picks a `.ork` file. You can also drag a `.ork` file onto the window.
- **Find on this computer…** searches your folders for designs.
- **Open example…** opens a file picker in the `examples` folder, which holds ready-made designs: a single motor, clusters of four and seven, an air-start, a two-stage and a dual-deploy rocket, and `hydra`, a two-stage cluster with side boosters.
- *File*, then *Open recent* lists the designs you opened lately.
- **Reload** reads the file again after you change it in OpenRocket. ClusterDuck also notices a changed file when you come back to this tab or press *Run simulation*.

## Motor configuration

An OpenRocket design can hold several motor configurations. Choose the one to fly under *Motor configuration*, or tick *one motor in every mount* and name a motor (for example `C6`) to fill every mount with it.

## The cards

- **Mass** and **CG**: the rocket with motors, and the balance point measured from the nose. ClusterDuck works these out from the components unless the file holds an up-to-date OpenRocket simulation, or you give your own on the Simulate tab. **Compare them with OpenRocket before trusting a result.**
- **CP**: the centre of pressure, where the air forces act.
- **Static margin**: the distance from CG back to CP, in body diameters (calibres). A margin below 1 calibre is flagged. Many rocketeers aim for 1 to 2 or more at liftoff.

## Warnings

A note under the buttons lists anything odd found in the design: a motor guessed from its name, fins ClusterDuck treats with the classical method, a stage that cannot be flown, and so on. Read it before you run.

## Motors

The table shows each motor's position and which thrust curve it got. See [Thrust curves](help:curves). *All rocket data* shows everything read from the file.

## Thrust curve files

OpenRocket's own motors are built in, so you only need *Thrust curve files* for curves of your own. *Add folder…* and *Add files…* add `.eng` or `.rse` files (you can also drag them onto the window); *Remove* takes one away. *Update motors from OpenRocket* refreshes the built-in database after OpenRocket has downloaded newer motor data.

When the design is right, **Set up the simulation ›** takes you to the next tab.
