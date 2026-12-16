# Saving and loading

All of these are in the *File* menu.

- **Open design…** (Ctrl+O), **Find on this computer…**, **Open example** and **Open recent** open a rocket. See [Set up: the design](help:design).
- **Save simulation…** (Ctrl+S) keeps the settings (in the `simulations` folder by default) **together with a copy of the design and its own thrust curves**, in one file. **Load simulation…** (Ctrl+L) brings back the design and every setting, even on another computer or after the original `.ork` has changed.
- **Save settings…** and **Load settings…** keep only the settings of the run, from the *Settings* page in Set up. Loading settings leaves the design as it is.
- **Save review…** and **Open review…** keep a flight computer's log with your edits to its events and what it was compared with, in one `.cdreview` file (in the `reviews` folder by default): see [Review a flight](help:review).

A setting in a file that this version cannot use is skipped, and you are told which.

## Where results go

Each run is saved under the `results` folder inside ClusterDuck, in its own folder named after the design (or whatever you typed in *Save the report in*). A new run never replaces an old one without asking.

A report's folder also holds `replay.npz`, which is what the [3D view](help:view) needs to fly one run again, and once you have made an animation `animation.npz` and, with a launch site, the map in `terrain.npz`. The last two can be deleted to save room: the animation can be made again.

## What the window remembers

Dark mode, the animation's graphics choices, recent designs, your changes to the list of launch sites (`sites.txt`, plain text that can also be changed by hand), the last copy of the community list of sites and a note of the sites you have shared from here (`shared_sites.txt`) and whether you accepted the [safety notice](help:limits) are kept in a small folder of your own settings (`ClusterDuck` inside your Windows application data folder).
