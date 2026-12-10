# Recover: finding a lost rocket

**Recover** is OhDuck!'s space. When recovery ducks up, OhDuck! maps where each part most likely is and which squares to search first. It helps you look for a rocket. It does not predict failures or say whether a flight is safe: see [Limits and safety](help:limits).

## Before the launch: a search pack

Make one while you still have a network.

1. Open the design in [Set up](help:design) and set the wind and rail in its [settings](help:simulate) as for a study.
2. In **Recover** pick the **Site**, and type the **Launch (UTC)** time, such as `2026-07-12 13:00`.
3. Press **Prepare for launch day** on the *Before launch* card. It takes a few minutes, longer for staged designs.

With a launch time set and *Weather model* on Auto, the pack flies the forecast ensemble for that time. It covers every way the design's recovery could fail: each charge, parachute and separation failing, a main opening at apogee, a broken shock cord, and nothing opening at all. It also has a **wind fallback**, which is how far each case drifts for a wind measured at the ground, for a day that is not as forecast.

The pack is saved in the `search_pack` folder inside the design's results folder:

- `search_map.html`: **copy it to your phone before you go.** It needs no network. Pick what went wrong, zoom the map, tap it for a grid reference and follow the search order.
- `search_areas.kml` and `search_points.gpx`: the same areas and places for a mapping app or a GPS.
- `pack.npz`: what **Open search pack…** reads, so every case opens at once and can be taken further.

Try it on your phone with the network off before the day. Some file viewers (the iPhone Files app is one) do not run the moving map: they show the same maps as pictures, which can be searched from just as well.

*Make a search pack too* in Set up's settings makes one after a study, and `--search-pack` does on the command line.

## Fast or detailed

The *Fast* to *Detailed* slider, beside the launch time, sets how many runs are flown, for a search on the day and for a search pack made from now on:

| Stop | Runs a search | Runs for each case of a pack |
| --- | --- | --- |
| **Fast** | 250 | 400 |
| 2 | 500 | 800 |
| 3 | 1,000 | 1,600 |
| **Detailed** | 2,000 | 3,200 |

Designs with several stages fly fewer, as the line under the slider shows. More runs give smoother areas, and more runs that match what was seen, so the areas can be trusted further when only a few runs match. They take longer, and the pack file is bigger. Fewer than the Fast stop would save little time.

Moving it flies what is on screen again. A search pack keeps the runs it was made with: anything flown on top of it, such as a failure the pack does not hold or a GPS fix, uses the slider. The choice is remembered on this computer. On the command line it is `--search-detail 1` to `4`, or `--search-runs` for an exact number.

## On the day

1. Press **Search for this design**, or **Open search pack…** for one made earlier.
2. Say what happened: pick a case in **What happened**, or click events on the timeline.
3. Add anything that was seen.
4. Search the squares at the top of the list first.

## The timeline

Each row is a body: the rocket, and each stage or booster once it leaves. Events are where the planned flight puts them, the grey bars show how much they vary, and heights are written under the times. Click an event and say what it did:

- **As planned.**
- **Did not happen**: a motor, charge, separation or parachute. It is crossed in red.
- **Happened at another moment**: drag it along its row, or type a time, or for a parachute a height. *Give or take* says how sure you are.
- **Opened damaged**, with the share of its drag that was left.
- **Not known**: the runs hold it both ways.

What waits for a failed event cannot happen either, and is greyed. **With nothing open it** says whether the rocket fell nose first or tumbled, if you saw which. **My clock reads** lines your times up with the flight: if your video puts apogee at 41 s, type 41, pick *apogee* and press **Set**.

## What was seen

Press **Add…** for each thing, with a give or take where you can. The runs that match count for more.

- **Last GPS fix**: where it was, its height and the time. The flights are taken up from there, so it is worth more than anything else.
- **From an altimeter, tracker or video**: apogee, time to apogee, descent rate, the time it landed or the time under a canopy.
- **Where you lost sight of it**: the time, the compass bearing and angle above the horizon, and where you stood.
- **Wind at the ground.**
- **A part found**: the others are likelier where the same winds would put them.
- **Another rocket's landing**: one flown just before or after yours shows what the wind did.

When only a few runs match, more are flown near those that do. A note warns when what was seen cannot be matched, which usually means a reading is wrong or something else failed. **What would narrow it down most** ranks what you have not yet given.

## The map

Each part has its colour. The thick outline holds half the runs, the next 80 % and the dashed one 95 %. The ring with a cross is the most likely spot, and the numbered squares are where to look first. Turn the wheel to zoom, drag to move, double-click to fit it all, and click for the position of a point. A position can be typed as a grid reference, as latitude and longitude, or from the pad, such as `450 m 070`.

## Taking it away

- **Export maps…** writes the offline page, KML and GPX of what is on screen.
- **Save incident record** keeps them, with what you marked and saw, in a dated folder in the design's results folder. When you find a part, add it and save again: the wind your find points to is then remembered for this site, and a box above the timeline can apply it to later searches. It is off unless you tick it.
- **Best flight in 3D** plays the run that fits best in the [3D view](help:animation).

## What it leaves out

- The wind is one column of air, the same everywhere across the field.
- Trees, buildings and water are not modelled: a part may be hanging in a tree.
- The rocket's own drag under a canopy is ignored, and a canopy is taken to open at once.
- Nothing flown here has been checked against a real recovery. Treat the areas as where to start, not as a promise.

## What is sent over the internet

The weather service is sent the site and time. The services for ground heights and OpenStreetMap are asked for the ground round the site, which tells them roughly where it is. Nothing about the rocket or you is sent.
