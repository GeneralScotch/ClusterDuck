# Recovery and descent

When the design has parachutes or streamers and **Fly the descent** is ticked, every run flies on past apogee and lands. Without a parachute or streamer the runs stop at apogee.

## What is read from the design

For each device: its size (diameter, or strip length and width), its drag coefficient, when it deploys (the ejection charge, apogee, an altitude on the way down, or launch), and its delay. Each motor's ejection delay is read too; *none* means the motor is plugged.

## How the descent is flown

- A motor's charge fires its delay after that motor burns out. The first charge to fire deploys the devices set to the ejection charge. A motor that never lit, or whose charge fails, fires nothing.
- A device deploys at its event plus its delay.
- Once a device is out, the rocket is treated as a point mass hanging from it. Until then it flies in six degrees of freedom.
- With nothing open, a rocket that cannot fly nose first tumbles down from apogee, or from burnout if it tumbled on the way up. Any other, with still nothing open 4 s after apogee, is taken to fall nose first with its own drag.
- A deployment while any motor is still firing stops the run, as it does in OpenRocket. Deployments faster than 20 m/s are counted in the report.

## Scatter you can add

In Set up's settings, under *Recovery*: *Ejection delay scatter* (in seconds or as a percentage of each motor's delay), its distribution, and *Chance a charge fails*. They show how sensitive the landing is to a late or missed charge.

## In the report

A **Recovery** section lists the devices, when and how fast each opened, the descent rate under it, altitude and descent rate from launch to landing, and the landing positions. When the design holds an up-to-date OpenRocket simulation, its events and landing point are listed beside the nominal run.

To find where to look when the recovery fails, see [OhDuck](help:ohduck).

The extra studies (sources of scatter, ignition sweep) stop at apogee. A stage that has separated is flown on its own: see [Staging and boosters](help:staging).
