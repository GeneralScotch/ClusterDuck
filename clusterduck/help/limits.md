# Limits and safety

## Safety

- ClusterDuck estimates and compares flights. **It cannot show that a rocket is safe to fly**, and it is not a safety certification or a substitute for a range safety review or flight testing.
- Its results have been checked against OpenRocket, and its readers of flight computers' logs against real files, and its simulations have been compared with some public flight data but are **not validated** against real flights (see below). The [Review](help:review) space is how to compare them with flights of your own. Some known issues are still open (see `docs/STRESS_TEST_FINDINGS.md` in the ClusterDuck folder).
- You are responsible for every flight decision. Follow your national rules and safety codes (in the UK, the UKRA Safety Code and the CAA's rules; in the US, the NAR or Tripoli safety codes) and your range safety officer.
- ClusterDuck comes with no warranty, as set out in its MIT licence; its authors are not liable for any harm or damage from its use.

*Help* then *Safety notice* shows the full notice again.

## What is not modelled

- **Fast flight.** The aerodynamics above Mach 0.8 have not been checked against flight or wind tunnel data. Above Mach 1.5 the fins give about half the lift of thin-fin theory, so stability may be understated. Heating and fin flutter are not modelled.
- **Weather.** One column of air over the launch site: it does not change downrange or during the flight. Forecasts are model values, not measurements at your field.
- **Boosters and stages.** A separated stage or set of boosters is a point mass with an estimated drag when it tumbles. Air between pods and boosters is not modelled.
- **Parachutes.** The rocket's own drag and the canopy's opening time are left out under a canopy, as in OpenRocket's landing model. *Count the airframe's drag under a parachute*, under Rocket overrides, adds the airframe's drag to the rocket's own canopies (not to boosters or stages that come down apart).
- **Fins in sets of one or two** act more in one direction of tilt than another. The forces and the static margin are averaged over the directions, and a warning gives the margin in the weakest one.
- **Settings of a design that are not used:** a drag coefficient set by hand on a part, a nozzle exit diameter, a reference diameter other than the widest body, and the clipped outline of a curved transition. The report names them where a design has them.
- **Mass and CG** are estimated from the components unless the file holds an up-to-date OpenRocket simulation or you give your own. **Compare the printed mass, CG, CP and margin with OpenRocket before trusting a result.**
- **Base drag under thrust.** As OpenRocket does, ClusterDuck keeps the full base drag while motors burn. *Less base drag while motors burn*, under Rocket overrides, takes it off the motors' area instead, which gives apogees a few per cent higher (20 % and more on long burns at high altitude). Flight data has yet to show which is nearer.

## The range being checked

Up to Mach 1.5, below 14 km, single motors, clusters and dual deployment. A report says so when a flight goes outside it, when runs tumble, when the design has pods or boosters, and when the mass and CG are worked out rather than measured. Where a rocket goes after it tumbles is indicative only.

Each run scatters motor impulse (3.8 %) and burn time (9.2 %), drag (16 %), mass (1 %), air density (1 %), rail angle (1 degree) and wind speed (1.5 m/s, left out when a forecast ensemble is flown), each one standard deviation, as published tests and fits have found them to vary. Normal force, CG and parachute drag are not scattered unless set. Set any of them to 0 to leave it out.

## How well it agrees with OpenRocket

On the designs compared, apogee agrees within about 1 %, the centre of pressure within 0.01 calibres at small angles, and descent rates within about 1 to 2 %. This is agreement between two programs, not with real flights.

## How it compares with real flights

Public data on other people's flights was compared with an earlier version in December 2026. ClusterDuck did not meet its limits.

- **Apogee** read high on the best documented flights (24 flights of 5 rockets, median 13 %), but their surface finish was never recorded. With ordinary paint in place of the files' polished finish the median was 2 % low. Set the finish the rocket really has.
- **Descent rates** were often predicted too fast, so drift too short.
- **Stability margin** below Mach 0.8: two wind tunnel models put the CP up to about 1 calibre further forward than predicted.
- **Clusters** have hardly been tested: one cluster rocket with altitudes read 39 to 72 % high, and no flight with a failed motor was available.
