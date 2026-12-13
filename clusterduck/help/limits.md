# Limits and safety

## Safety

- ClusterDuck estimates and compares flights. **It cannot show that a rocket is safe to fly**, and it is not a safety certification or a substitute for a range safety review or flight testing.
- Its results have been checked against OpenRocket, and its readers of flight computers' logs against real files, but its simulations have not been compared with real flights of rockets of your own. The [Review](help:review) space is how to do that for yours. Some known issues are still open (see `docs/STRESS_TEST_FINDINGS.md` in the ClusterDuck folder).
- You are responsible for every flight decision. Follow your national rules and safety codes (in the UK, the UKRA Safety Code and the CAA's rules; in the US, the NAR or Tripoli safety codes) and your range safety officer.
- ClusterDuck comes with no warranty, as set out in its MIT licence; its authors are not liable for any harm or damage from its use.

*Help* then *Safety notice* shows the full notice again.

## What is not modelled

- **Fast flight.** The aerodynamics above Mach 0.8 have not been checked against flight or wind tunnel data. Above Mach 1.5 the fins give about half the lift of thin-fin theory, so stability may be understated. Heating and fin flutter are not modelled.
- **Weather.** One column of air over the launch site: it does not change downrange or during the flight. Forecasts are model values, not measurements at your field.
- **Boosters and stages.** A separated stage or set of boosters is a point mass with an estimated drag when it tumbles. Air between pods and boosters is not modelled.
- **Parachutes.** The rocket's own drag and the canopy's opening time are left out under a canopy, as in OpenRocket's landing model.
- **Mass and CG** are estimated from the components unless the file holds an up-to-date OpenRocket simulation or you give your own. **Compare the printed mass, CG, CP and margin with OpenRocket before trusting a result.**
- **Base drag under thrust.** As OpenRocket does, ClusterDuck keeps the full base drag while motors burn. *Less base drag while motors burn*, under Rocket overrides, takes it off the motors' area instead, which gives apogees a few per cent higher (20 % and more on long burns at high altitude). Flight data has yet to show which is nearer.

## How well it agrees with OpenRocket

On the designs compared, normal force agrees within 0.2 % and the centre of pressure within 0.01 calibres, and descent rates within about 1 to 2 %. None of this has been compared with real flights.
