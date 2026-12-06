"""Write the example rockets in examples/ that Open example offers.

    python tools/make_examples.py [name ...]

Built from the same pieces as the stress-test rockets (tests/stress/make_rockets.py),
but each one is a complete, flyable-looking design with recovery, meant to show off
one thing ClusterDuck does. Sizes are in metres and kilograms.
"""

import os
import sys
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests", "stress"))

from make_rockets import (body, document, fins, mass, motor_tube, nose, parachute,  # noqa: E402
                          rail_buttons, rings, simple)

OUT = os.path.join(ROOT, "examples")


def _config(name):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "clusterduck-example/" + name))


def starter_g():
    return simple("starter_g", "Example: 2 inch starter rocket (G80T)", "G80T", 0.0254, 0.60, 0.18,
                  (3, 0.09, 0.04, 0.05, 0.055, 0.003), 0.05,
                  recovery=[parachute("Parachute 0.6 m", 0.25, 0.6, "ejection")], charge=11.0)


def dual_deploy_k():
    return simple("dual_deploy_k", "Example: 4 inch dual deploy (K1100T)", "K1100T", 0.0508, 1.40,
                  0.42, (4, 0.20, 0.08, 0.12, 0.10, 0.004), 0.6, thickness=0.0016, mat="Fiberglass",
                  nose_mat="Fiberglass", fin_mat="G10",
                  recovery=[parachute("Drogue 0.6 m", 0.30, 0.6, "apogee", kg=0.08),
                            parachute("Main 1.8 m", 0.40, 1.8, "altitude", altitude=250.0, kg=0.30)],
                  charge="none")


def four_h_cluster():
    config, r = _config("four_h_cluster"), 0.0508
    parts = [fins(4, 0.22, 0.10, 0.12, 0.11, 0.004, "Plywood (birch)"),
             mass("Payload", 0.05, 0.4, 0.035, 0.15), mass("Recovery", 0.3, 0.25, 0.04, 0.15),
             motor_tube("Motor cluster (4-ring)", "H128W", config, cluster="4-ring", scale=1.05,
                        charge=13.0),
             *rings(1.1, 0.214), *rail_buttons(1.1, r),
             parachute("Parachute 1.5 m", 0.40, 1.5, "ejection")]
    stages = [("Sustainer", "\n".join([nose(0.40, r), body("Airframe 4 inch", 1.1, r, 0.0015,
                                                           "Cardboard", parts)]), "")]
    return document("Example: 4 x H128W cluster", "4 x H128W", config, stages)


def seven_g_cluster():
    config, r = _config("seven_g_cluster"), 0.0508
    parts = [fins(4, 0.20, 0.10, 0.10, 0.11, 0.003, "Plywood (birch)"),
             mass("Payload", 0.05, 0.5, 0.035, 0.15), mass("Recovery", 0.3, 0.3, 0.04, 0.15),
             motor_tube("Motor cluster (6-star)", "G80T", config, cluster="6-star", scale=1.04,
                        charge=14.0),
             *rings(1.0, 0.144), *rail_buttons(1.0, r),
             parachute("Parachute 1.5 m", 0.40, 1.5, "ejection")]
    stages = [("Sustainer", "\n".join([nose(0.40, r), body("Airframe 4 inch", 1.0, r, 0.0015,
                                                           "Cardboard", parts)]), "")]
    return document("Example: 7 x G80T cluster", "7 x G80T", config, stages)


def airstart_cluster():
    """A centre I motor lit on the pad, two outboard H motors lit when it burns out."""
    config, r = _config("airstart_cluster"), 0.0508
    parts = [fins(4, 0.22, 0.10, 0.12, 0.11, 0.004, "Plywood (birch)"),
             mass("Payload", 0.05, 0.4, 0.035, 0.15), mass("Recovery", 0.3, 0.25, 0.04, 0.15),
             motor_tube("Centre (I284W, on the pad)", "I284W", config, charge="none"),
             motor_tube("Outboard (H128W, air start)", "H128W", config, radial=0.032,
                        direction=90.0, ignition="burnout", charge=13.0),
             motor_tube("Outboard (H128W, air start)", "H128W", config, radial=0.032,
                        direction=270.0, ignition="burnout", charge=13.0),
             *rings(1.2, 0.318), *rail_buttons(1.2, r),
             parachute("Parachute 1.5 m", 0.40, 1.5, "ejection")]
    stages = [("Sustainer", "\n".join([nose(0.40, r), body("Airframe 4 inch", 1.2, r, 0.0015,
                                                           "Cardboard", parts)]), "")]
    return document("Example: air-start cluster (I284W, then 2 x H128W)", "I284W + 2 x H128W air start",
                    config, stages)


def two_stage():
    config, r = _config("two_stage"), 0.033
    sustainer = [fins(3, 0.12, 0.06, 0.06, 0.06, 0.003, "Plywood (birch)"),
                 mass("Payload", 0.02, 0.15, 0.02, 0.1), mass("Recovery", 0.15, 0.10, 0.02, 0.1),
                 motor_tube("Sustainer mount", "I284W", config, charge=14.5),
                 *rings(0.8, 0.318), *rail_buttons(0.8, r),
                 parachute("Parachute 0.9 m", 0.32, 0.9, "ejection")]
    booster = [fins(3, 0.15, 0.07, 0.07, 0.075, 0.003, "Plywood (birch)"),
               motor_tube("Booster mount", "I435T", config, charge=0.0), *rings(0.40, 0.318),
               parachute("Booster parachute 0.6 m", 0.05, 0.6, "apogee")]
    separation = "<separationevent>upperignition</separationevent><separationdelay>0.0</separationdelay>"
    stages = [("Sustainer", "\n".join([nose(0.28, r), body("Sustainer airframe", 0.8, r, 0.0013,
                                                           "Cardboard", sustainer)]), ""),
              ("Booster", body("Booster airframe", 0.40, r, 0.0013, "Cardboard", booster), separation)]
    return document("Example: two stage (I435T to I284W)", "I435T / I284W", config, stages)


DESIGNS = {
    "starter_G80T": starter_g,
    "dual_deploy_K1100T": dual_deploy_k,
    "cluster_4xH128W": four_h_cluster,
    "cluster_7xG80T": seven_g_cluster,
    "airstart_I284W_2xH128W": airstart_cluster,
    "two_stage_I435T_I284W": two_stage,
}


def main(names):
    for name in names or DESIGNS:
        path = os.path.join(OUT, name + ".ork")
        with open(path, "w", encoding="utf-8") as f:
            f.write(DESIGNS[name]())
        print("wrote", os.path.relpath(path, ROOT))


if __name__ == "__main__":
    main(sys.argv[1:])
