# Staging and boosters

ClusterDuck reads the stages of a design from the top (the sustainer is stage 1), with each one's separation event and delay, and flies the separation. Side boosters and pods are read too.

## What lights a motor

A motor on the pad lights at its ignition delay, with the ignition scatter. A motor in another stage waits for its event and lights its ignition delay after it:

- **Automatic:** the pad for the stage on the pad; for any other stage, the ejection charge of the stage below.
- **Burnout:** the burnout of the stage below.
- **Never:** the motor is not lit.

If the motors a stage waits for never light, it does not light either, and nothing that waits for it does.

## Air-start settings

In Set up's settings, under *Ignition*:

- *Air-start delay scatter* and *Chance an air-start fails.* Blank means the same as the pad's, so a single-stage study does not change.
- *Air-start tilt limit.* A motor is not lit if the rocket is tilted more than this from vertical when it is due, like a flight computer with a tilt lockout. The report counts motors that **did not light** and motors that were **held off** separately.
- *Separation delay scatter.*

## Separation

A stage leaves at its event plus its delay. The rocket left behind flies on from its own centre of gravity with the mass, drag and stability of what remains. The stage that leaves is flown as a point mass, only when the descent is flown, unless its own parachute opens. A stage that is stable alone flies nose first until its own apogee, then tumbles; the open front it was joined by, such as the mouth of an interstage cone, adds drag. A stage that is unstable alone starts nose first too, turned by its own normal force, and tumbles once its angle of attack, smoothed over 0.05 s, passes 60 degrees, as OpenRocket 26.11 does. Its landing is added to the landing map.

## Side boosters and pods

Every copy in a set is a body of its own, so the mass, thrust and drag count all of them, and each motor pushes where its booster is. A late or missing booster motor gives off-axis thrust like any other cluster motor. Pods stay on their stage for the whole flight. The copies of a set separate and land as one body.

Not modelled: air flowing between bodies, and the copies of a set parting from one another. See [Limits and safety](help:limits).
