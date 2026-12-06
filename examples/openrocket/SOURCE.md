# OpenRocket example designs

These designs come from the examples bundled with OpenRocket 26.11.beta.01
(`datafiles/examples/` in its jar). OpenRocket and its example files are
licensed under the GNU General Public License v3.0
(https://github.com/openrocket/openrocket), not under ClusterDuck's MIT licence.

Each file was loaded into OpenRocket 26.11.beta.01, every saved simulation was
flown again, and the file was saved by OpenRocket. Changes made on the way:

- **Parallel booster staging**: the default motor configuration had no motor in
  the side boosters (the I115W sustainer flew carrying empty boosters). That
  configuration and its simulation were removed; the remaining one, I115W with
  E12 boosters, is now the default.
- **Dual parachute deployment**: "Apex 12" Drouge Parachute" renamed to
  "Apex 12" Drogue Parachute".

Left out: *Pods--airframes and winglets*, *Pods--powered with recovery
deployment* (pods, and its pod lands at 18 m/s in OpenRocket), *Tube fin rocket*
(tube fins) and *Simulation extensions* / *Simulation scripting* (they rely on
OpenRocket plug-in code).

The "too short delay" simulations in some designs are OpenRocket's own
demonstrations of an ejection charge firing too early; they are not faults.
