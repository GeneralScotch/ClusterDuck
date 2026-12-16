# Set up: the settings

The lower part of **Set up** is where you set up the study and run it. The *Settings* page holds the settings: those most studies change are under **Essentials**. The rest fold away under **More settings**, in groups. Each group's heading says how many of its settings you have changed from the usual values, so a folded group cannot hide a change.

**A blank box means the value shown beside it** (usually the design's own value, or an estimate).

## This run

Beside the settings, *This run* says what the next run will do: how many runs on how many of the computer's cores, about how long it will take (known once a design has run on this computer), the memory it needs against what is free, the weather, the launch site and the rail. A line that needs a look is marked in amber.

## Running

- **Save in** (under *This run*) is the folder for this run. A new run gets its own folder under `results`; replacing an existing report asks first.
- **Run simulation**, at the top right of the window, starts the study from wherever you are. While it runs it reads **Cancel run**, and a bar under it shows how far the run has got. When it finishes, **Results** opens on the new report.
- **Show log** shows what the run prints on a *Log* page beside the settings, and opens by itself if a run fails.
- If the study may need more memory than the computer has free (about 0.4 MB a run, 0.8 MB with the descent), you are asked before it starts.
- When a run or a search pack finishes while the window is behind others, it rings and flashes in the taskbar.
- **Reset settings** puts every box back to the usual value.
- **Randomise** (next to *Random seed*) picks a new seed, so the next study draws a different set of flights. The report records the seed used.
- *Save simulation…* and *Save settings…* in the *File* menu keep a study for later: see [Saving and loading](help:files).

## Weather

*Weather model* picks how the wind and air are described, and **Set up…** opens the Weather window. A line under it says what the next run will fly. Boxes the chosen model ignores are greyed out. See [Weather](help:weather).

## Launch site

*Launch site* picks where the rocket flies from: press **Choose…** for the design's own site, a site from the list, or *Typed under Launch* for your own *Latitude* and *Longitude* (in the Launch group). It is separate from the weather model, so Basic and Multilayer weather can be flown at a real site too. Picking a site fills in the two boxes; a line under it says which position the next run uses. The list comes with UK club fields, and some of their points are a postcode or village near the field rather than on it: the note beside each says so.

In the launch site window:

- **Search** shows the sites with every word you type in their name, short name or note. Enter uses the selected one.
- **Add…** and **Edit…** take a name, a position (latitude and longitude, or an OS or Irish grid reference) and a note.
- **Delete** takes a site off the list. **Restore built-in sites** brings back the ones that came with ClusterDuck, as they were; sites you added stay.

Changes are kept as you make them, on this computer, for every design. If you change the site in use, the next run uses the changed one.

**Community list** at the top of the window searches the sites other ClusterDuck users have shared, and **Share…** sends one of yours: see [Sharing launch sites](help:sharing).

The site places the landing map (over the pad's aerial picture where there is one), the ground in the [3D view](help:view) and the maps of [OhDuck](help:ohduck), and Advanced weather is fetched for it. A design still at OpenRocket's default site in Florida counts as having no site until you pick one. *Site altitude* stays a box of its own.

## What the settings do

Hover over a setting for the same text.

{{settings}}
