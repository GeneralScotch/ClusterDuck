# Thrust curves

OpenRocket `.ork` files do not contain thrust curves, so ClusterDuck carries a copy of OpenRocket's motor database. For each motor it takes the first of:

1. A `.eng` or `.rse` file of your own with that motor's name, added on the *Thrust curves* page in Set up or lying next to the design.
2. The exact curve the design was saved with, which OpenRocket identifies by a fingerprint stored in the file.
3. The database curve with that name and manufacturer. Where a motor has several, certification data is preferred over manufacturer and user-contributed data, unless it disagrees with the listed total impulse by more than 10 %.

Looser matches (same class and thrust, or another manufacturer) are reported as a warning under the cards in Set up. If nothing fits, a rough curve is guessed from the motor name and the report says so. **Check this table before you trust a result.**

## Using your own curves

Download `.eng` or `.rse` files from [thrustcurve.org](https://www.thrustcurve.org) or make them from a test stand, then use *Add files…* or *Add folder…* on the *Thrust curves* page in Set up, or drag them onto the window.

## Newer motors

After OpenRocket has downloaded newer motor data, press *Update motors from OpenRocket* on the *Thrust curves* page to refresh ClusterDuck's copy.

## Scatter on the curve

The *Thrust curve* settings in Set up make each run's motors a little different: random noise, total impulse and burn time scatter, and thrust misalignment. See [Set up: the settings](help:simulate).
