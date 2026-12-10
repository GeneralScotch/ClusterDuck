# Set up: the design

The top of **Set up** is where you choose the rocket. ClusterDuck reads an OpenRocket `.ork` file and works out its mass, balance and stability, and which thrust curve each motor gets. The settings of the run are below it: see [Set up: the settings](help:simulate). Drag the line between the two to give either more room; it stays where you leave it.

## Opening a design

- **Browse…** picks a `.ork` file. You can also drag a `.ork` file onto the window.
- The box with the design's name lists the designs you opened lately: pick one to open it again.
- **Find on this computer…** searches your folders for designs.
- **Open example…** opens a file picker in the `examples` folder, which holds ready-made designs: a single motor, clusters of four and seven, an air-start, a two-stage and a dual-deploy rocket, and `hydra`, a two-stage cluster with side boosters.
- *File*, then *Open recent* lists the designs you opened lately.
- **Reload** reads the file again after you change it in OpenRocket. ClusterDuck also notices a changed file when you come back to Set up or press *Run simulation*.

## Motor configuration

An OpenRocket design can hold several motor configurations. Choose the one to fly under *Motor configuration*, or type a motor (for example `C6`) under *one motor in every mount* to fill every mount with it.

## The picture and the cards

The picture shows the rocket as read from the file, from the side and from behind. In dark mode it is drawn in dark grey to match.

- **Mass** and **CG**: the rocket with motors, and the balance point measured from the nose. ClusterDuck works these out from the components unless the file holds an up-to-date OpenRocket simulation, or you give your own in the settings below. **Compare them with OpenRocket before trusting a result.**
- **CP**: the centre of pressure, where the air forces act.
- **Static margin**: the distance from CG back to CP, in body diameters (calibres). A margin below 1 calibre is flagged. Many rocketeers aim for 1 to 2 or more at liftoff.
- **Motors**: how many, and the name of the motor configuration (*Unnamed configuration* when it has none).

## Warnings

The line under the cards says how many things there are to check, or that there are none. Click it to open the list of anything odd found in the design: a motor guessed from its name, fins ClusterDuck treats with the classical method, a stage that cannot be flown, and so on. Read it before you run.

## Motors

The *Motors* page beside the settings lists the motors under each mount, with each one's position and which thrust curve it got. With more than eight motors, each mount starts folded to one line saying what it holds: click its arrow to open it. See [Thrust curves](help:curves). The *Rocket data* page shows everything read from the file.

## Thrust curve files

OpenRocket's own motors are built in, so you only need the *Thrust curves* page for curves of your own. Its name says how many you have added. *Add folder…* and *Add files…* add `.eng` or `.rse` files (you can also drag them onto the window); *Remove* takes one away. *Update motors from OpenRocket* refreshes the built-in database after OpenRocket has downloaded newer motor data.
