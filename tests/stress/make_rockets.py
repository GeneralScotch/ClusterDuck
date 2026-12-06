"""Write the stress-test rockets of docs/STRESS_TEST_PLAN.md (section 1a) as OpenRocket XML.

    python tests/stress/make_rockets.py [name ...]

Each design goes to examples/stress/<name>.ork. These are first drafts only:
tests/stress/openrocket_baseline.py then loads every one into OpenRocket, adds a
simulation, flies it and saves it again, so the files that are kept are written
by OpenRocket itself.

Sizes are in metres and kilograms, angles in degrees.
"""

import math
import os
import sys
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "examples", "stress")

MATERIALS = {  # name: density, kg/m^3
    "Cardboard": 680.0, "Fiberglass": 1850.0, "G10": 1850.0, "Carbon fiber": 1780.0,
    "Plywood (birch)": 630.0, "Polystyrene": 1050.0, "Aluminum": 2700.0,
}

# (manufacturer, designation, diameter m, length m, type), from motors/openrocket_motors.db
MOTORS = {
    "G80T": ("AeroTech", "G80T", 0.029, 0.124, "single"),
    "H128W": ("AeroTech", "H128W", 0.029, 0.194, "reload"),
    "I435T": ("AeroTech", "I435T", 0.038, 0.298, "reload"),
    "I284W": ("AeroTech", "I284W", 0.038, 0.298, "reload"),
    "I600R": ("AeroTech", "I600R", 0.038, 0.34468, "reload"),
    "I1299N": ("AeroTech", "I1299N", 0.038, 0.249, "reload"),
    "J570W": ("AeroTech", "J570W", 0.038, 0.479, "reload"),
    "K2050ST": ("AeroTech", "K2050ST", 0.054, 0.383, "reload"),
    "K1100T": ("AeroTech", "K1100T", 0.054, 0.398, "reload"),
    "N2000W": ("AeroTech", "N2000W", 0.098, 1.046, "reload"),
    "O5500X-PS": ("AeroTech", "O5500X-PS", 0.098, 1.4990, "single"),
    "16803N1560": ("Cesaroni Technology", "16803N1560", 0.098, 1.239, "reload"),
}


# --- XML pieces ----------------------------------------------------------------

def material(name):
    return f'<material type="bulk" density="{MATERIALS[name]}">{name}</material>'


def motor_mount(motor, config, overhang=0.0, ignition="automatic", delay=0.0, charge=None):
    """charge: the motor's ejection delay in s, or "none" for a plugged motor; None leaves it out."""
    maker, name, diameter, length, kind = MOTORS[motor]
    charge_xml = "" if charge is None else f"<delay>{charge}</delay>"
    return f"""<motormount>
  <ignitionevent>{ignition}</ignitionevent>
  <ignitiondelay>{delay}</ignitiondelay>
  <overhang>{overhang}</overhang>
  <motor configid="{config}">
    <type>{kind}</type>
    <manufacturer>{maker}</manufacturer>
    <designation>{name}</designation>
    <diameter>{diameter}</diameter>
    <length>{length}</length>
    {charge_xml}
  </motor>
</motormount>"""


def nose(length, radius, shape="ogive", parameter=1.0, mat="Polystyrene", thickness=0.002):
    return f"""<nosecone>
  <name>Nose cone</name>
  {material(mat)}
  <finish>smooth</finish>
  <length>{length}</length>
  <thickness>{thickness}</thickness>
  <shape>{shape}</shape>
  <shapeparameter>{parameter}</shapeparameter>
  <aftradius>{radius}</aftradius>
  <aftshoulderradius>{radius - thickness - 0.0005}</aftshoulderradius>
  <aftshoulderlength>{2 * radius}</aftshoulderlength>
  <aftshoulderthickness>{thickness}</aftshoulderthickness>
  <aftshouldercapped>true</aftshouldercapped>
</nosecone>"""


def body(name, length, radius, thickness, mat, children=(), mount=""):
    inner = "\n".join(children)
    return f"""<bodytube>
  <name>{name}</name>
  {material(mat)}
  <finish>smooth</finish>
  <length>{length}</length>
  <thickness>{thickness}</thickness>
  <radius>{radius}</radius>
  {mount}
  <subcomponents>
{inner}
  </subcomponents>
</bodytube>"""


def fins(count, root, tip, sweep, height, thickness, mat="G10", offset=0.0):
    return f"""<trapezoidfinset>
  <name>Fins</name>
  <fincount>{count}</fincount>
  <axialoffset method="bottom">{offset}</axialoffset>
  {material(mat)}
  <finish>smooth</finish>
  <thickness>{thickness}</thickness>
  <crosssection>airfoil</crosssection>
  <rootchord>{root}</rootchord>
  <tipchord>{tip}</tipchord>
  <sweeplength>{sweep}</sweeplength>
  <height>{height}</height>
</trapezoidfinset>"""


def motor_tube(name, motor, config, radial=0.0, direction=0.0, length=None, cluster=None,
               scale=1.0, thickness=0.0008, overhang=0.005, ignition="automatic", charge=None):
    diameter, motor_length = MOTORS[motor][2], MOTORS[motor][3]
    outer = diameter / 2 + 0.0005 + thickness
    layout = ""
    if cluster:
        layout = (f"<clusterconfiguration>{cluster}</clusterconfiguration>"
                  f"<clusterscale>{scale}</clusterscale><clusterrotation>0.0</clusterrotation>")
    return f"""<innertube>
  <name>{name}</name>
  <axialoffset method="bottom">0.0</axialoffset>
  {material("Cardboard")}
  <length>{length or motor_length + 0.02}</length>
  <outerradius>{outer}</outerradius>
  <thickness>{thickness}</thickness>
  <radialposition>{radial}</radialposition>
  <radialdirection>{direction}</radialdirection>
  {layout}
  {motor_mount(motor, config, overhang, ignition, charge=charge)}
</innertube>"""


def mass(name, offset, kg, radius=0.02, length=0.1):
    return f"""<masscomponent>
  <name>{name}</name>
  <axialoffset method="top">{offset}</axialoffset>
  <packedlength>{length}</packedlength>
  <packedradius>{radius}</packedradius>
  <mass>{kg}</mass>
</masscomponent>"""


def parachute(name, offset, diameter, event, altitude=200.0, delay=0.0, kg=None):
    """event: ejection, apogee, altitude or launch, as OpenRocket writes it."""
    mass_xml = (f"<overridemass>{kg}</overridemass><overridesubcomponentsmass>false</overridesubcomponentsmass>"
                if kg else "")
    return f"""<parachute>
  <name>{name}</name>
  <axialoffset method="top">{offset}</axialoffset>
  {mass_xml}
  <packedlength>0.08</packedlength>
  <packedradius>0.02</packedradius>
  <cd>auto</cd>
  <material type="surface" density="0.067">Ripstop nylon</material>
  <deployevent>{event}</deployevent>
  <deployaltitude>{altitude}</deployaltitude>
  <deploydelay>{delay}</deploydelay>
  <diameter>{diameter}</diameter>
  <linecount>8</linecount>
  <linelength>{diameter}</linelength>
  <linematerial type="line" density="0.0018">Nylon cord</linematerial>
</parachute>"""


def streamer(name, offset, length, width, event, altitude=200.0, delay=0.0):
    return f"""<streamer>
  <name>{name}</name>
  <axialoffset method="top">{offset}</axialoffset>
  <packedlength>0.06</packedlength>
  <packedradius>0.02</packedradius>
  <cd>auto</cd>
  <material type="surface" density="0.067">Ripstop nylon</material>
  <deployevent>{event}</deployevent>
  <deployaltitude>{altitude}</deployaltitude>
  <deploydelay>{delay}</deploydelay>
  <striplength>{length}</striplength>
  <stripwidth>{width}</stripwidth>
</streamer>"""


def rings(body_length, mount_length, mat="Plywood (birch)"):
    out = []
    for i, at in enumerate((-0.005, -mount_length / 2, -(mount_length - 0.01))):
        out.append(f"""<centeringring>
  <name>Centering ring {i + 1}</name>
  <axialoffset method="bottom">{at}</axialoffset>
  {material(mat)}
  <length>0.005</length>
</centeringring>""")
    return out


def rail_buttons(body_length, radius):
    size = 0.010 if radius < 0.04 else 0.016
    out = []
    for name, method, at in (("Forward rail button", "top", body_length * 0.35),
                             ("Aft rail button", "bottom", -0.03)):
        out.append(f"""<railbutton>
  <name>{name}</name>
  <axialoffset method="{method}">{at}</axialoffset>
  <radialdirection>45.0</radialdirection>
  <outerdiameter>{size}</outerdiameter>
  <height>{size * 0.75}</height>
</railbutton>""")
    return out


def document(title, config_name, config, stages):
    stage_xml = "\n".join(f"""<stage>
  <name>{name}</name>
  {extra}
  <subcomponents>
{parts}
  </subcomponents>
</stage>""" for name, parts, extra in stages)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<openrocket version="1.9" creator="ClusterDuck stress test generator">
  <rocket>
    <name>{title}</name>
    <motorconfiguration configid="{config}" default="true">
      <name>{config_name}</name>
    </motorconfiguration>
    <referencetype>maximum</referencetype>
    <subcomponents>
{stage_xml}
    </subcomponents>
  </rocket>
  <simulations/>
</openrocket>
"""


# --- the designs -----------------------------------------------------------------

def _config(name):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "clusterduck-stress/" + name))


def simple(name, title, motor, radius, body_length, nose_length, fin, payload,
           thickness=0.0013, mat="Cardboard", mount_radius=None, min_diameter=False,
           nose_shape="ogive", nose_parameter=1.0, fin_mat="Plywood (birch)", nose_mat="Polystyrene",
           recovery=(), charge=None):
    """A single-motor 3- or 4-fin rocket: the template most designs start from."""
    config = _config(name)
    count, root, tip, sweep, height, fin_t = fin
    parts = [fins(count, root, tip, sweep, height, fin_t, fin_mat),
             mass("Payload", 0.02, payload, radius * 0.7, 0.12),
             mass("Recovery", 0.18, round(0.05 + 0.04 * radius / 0.03, 3), radius * 0.7, 0.12)]
    parts += rail_buttons(body_length, radius)
    parts += list(recovery)
    if min_diameter:
        mount = motor_mount(motor, config, overhang=0.005, charge=charge)
    else:
        mount = ""
        tube_length = MOTORS[motor][3] + 0.02
        parts.append(motor_tube("Motor mount", motor, config, charge=charge))
        parts += rings(body_length, tube_length)
    stages = [("Sustainer", "\n".join([nose(nose_length, radius, nose_shape, nose_parameter, nose_mat),
                                       body("Airframe", body_length, radius, thickness, mat, parts, mount)]), "")]
    return document(title, motor, config, stages)


def seven_cluster(name="seven_cluster", recovery=(), charge=None):
    config, r = _config(name), 0.0508
    parts = [fins(4, 0.20, 0.10, 0.10, 0.11, 0.003, "Plywood (birch)"),
             mass("Payload", 0.05, 0.5, 0.035, 0.15), mass("Recovery", 0.3, 0.3, 0.04, 0.15),
             motor_tube("Motor cluster (6-star)", "G80T", config, cluster="6-star", scale=1.04, charge=charge),
             *rings(1.0, 0.144), *rail_buttons(1.0, r), *recovery]
    stages = [("Sustainer", "\n".join([nose(0.40, r), body("Airframe 4 inch", 1.0, r, 0.0015, "Cardboard", parts)]), "")]
    title = "Stress: 7 x G80T (6-star cluster)" + (", streamer on the ejection charges" if recovery else "")
    return document(title, "7 x G80T", config, stages)


def uneven_cluster():
    config, r = _config("uneven_cluster"), 0.0508
    parts = [fins(4, 0.20, 0.10, 0.10, 0.11, 0.003, "Plywood (birch)"),
             mass("Payload", 0.05, 0.5, 0.035, 0.15), mass("Recovery", 0.3, 0.3, 0.04, 0.15),
             motor_tube("Centre (I435T)", "I435T", config),
             motor_tube("Outboard (H128W)", "H128W", config, radial=0.036, direction=90.0),
             motor_tube("Outboard (G80T)", "G80T", config, radial=0.036, direction=210.0),
             *rings(1.0, 0.318), *rail_buttons(1.0, r)]
    stages = [("Sustainer", "\n".join([nose(0.40, r), body("Airframe 4 inch", 1.0, r, 0.0015, "Cardboard", parts)]), "")]
    return document("Stress: uneven cluster (I435T + H128W + G80T)", "I435T + H128W + G80T", config, stages)


def heavy_low_thrust():
    config, r = _config("heavy_low_thrust"), 0.0508
    parts = [fins(4, 0.22, 0.10, 0.12, 0.11, 0.003, "Plywood (birch)"),
             mass("Ballast payload", 0.05, 2.0, 0.04, 0.15), mass("Recovery", 0.3, 0.3, 0.04, 0.15),
             motor_tube("Motor mount", "H128W", config), *rings(1.1, 0.214), *rail_buttons(1.1, r)]
    stages = [("Sustainer", "\n".join([nose(0.40, r), body("Airframe 4 inch", 1.1, r, 0.0015, "Cardboard", parts)]), "")]
    return document("Stress: heavy, low thrust (H128W)", "H128W", config, stages)


def two_stage():
    config, r = _config("two_stage"), 0.033
    sustainer = [fins(3, 0.12, 0.06, 0.06, 0.06, 0.003, "Plywood (birch)"),
                 mass("Payload", 0.02, 0.15, 0.02, 0.1), mass("Recovery", 0.15, 0.10, 0.02, 0.1),
                 motor_tube("Sustainer mount", "I284W", config), *rings(0.8, 0.318), *rail_buttons(0.8, r)]
    booster = [fins(3, 0.15, 0.07, 0.07, 0.075, 0.003, "Plywood (birch)"),
               motor_tube("Booster mount", "I435T", config), *rings(0.40, 0.318)]
    separation = "<separationevent>upperignition</separationevent><separationdelay>0.0</separationdelay>"
    stages = [("Sustainer", "\n".join([nose(0.28, r), body("Sustainer airframe", 0.8, r, 0.0013, "Cardboard", sustainer)]), ""),
              ("Booster", body("Booster airframe", 0.40, r, 0.0013, "Cardboard", booster), separation)]
    return document("Stress: two stage (I435T to I284W)", "I435T / I284W", config, stages)


# fin tuple: count, root, tip, sweep, height, thickness
DESIGNS = {
    "single_motor": lambda: simple("single_motor", "Stress: single motor (I284W)", "I284W", 0.033, 0.85, 0.28,
                                   (3, 0.14, 0.07, 0.07, 0.075, 0.003), 1.1),
    "single_motor_transonic": lambda: simple("single_motor_transonic", "Stress: single motor, transonic (J570W)",
                                             "J570W", 0.033, 0.85, 0.28, (3, 0.14, 0.07, 0.07, 0.075, 0.003), 1.1),
    "single_motor_supersonic": lambda: simple("single_motor_supersonic", "Stress: single motor, supersonic (K2050ST)",
                                              "K2050ST", 0.033, 0.85, 0.28, (3, 0.14, 0.07, 0.07, 0.075, 0.003), 1.1),
    "seven_cluster": seven_cluster,
    "uneven_cluster": uneven_cluster,
    "marginal_stability": lambda: simple("marginal_stability", "Stress: barely stable (I435T)", "I435T", 0.033,
                                         0.85, 0.28, (3, 0.10, 0.05, 0.05, 0.048, 0.003), 0.15),
    "unstable": lambda: simple("unstable", "Stress: unstable (I435T)", "I435T", 0.033, 0.85, 0.28,
                               (3, 0.06, 0.03, 0.03, 0.025, 0.003), 0.15),
    "heavy_low_thrust": heavy_low_thrust,
    "two_stage": two_stage,
    "uk_multilayer": lambda: simple("uk_multilayer", "Stress: multi-level wind at Twycross (I284W)", "I284W",
                                    0.033, 0.85, 0.28, (3, 0.14, 0.07, 0.07, 0.075, 0.003), 1.1),
    "transonic": lambda: simple("transonic", "Stress: transonic (I600R)", "I600R", 0.0272, 0.70, 0.22,
                                (3, 0.10, 0.04, 0.06, 0.05, 0.0024), 0.30, thickness=0.0012,
                                mat="Fiberglass", fin_mat="G10"),
    "supersonic": lambda: simple("supersonic", "Stress: supersonic, minimum diameter (I1299N)", "I1299N", 0.0205,
                                 0.45, 0.22, (3, 0.09, 0.035, 0.06, 0.04, 0.0024), 0.06, thickness=0.0011,
                                 mat="Fiberglass", min_diameter=True, nose_shape="haack", nose_parameter=0.0,
                                 fin_mat="G10"),
    "high_altitude": lambda: simple("high_altitude", "Stress: high altitude (N1560)", "16803N1560", 0.0515, 1.65, 0.50,
                                    (4, 0.22, 0.08, 0.14, 0.09, 0.004), 1.0, thickness=0.002, mat="Fiberglass",
                                    min_diameter=True,
                                    nose_shape="haack", nose_parameter=0.0, fin_mat="G10", nose_mat="Fiberglass"),
    "high_alt_supersonic": lambda: simple("high_alt_supersonic", "Stress: high-altitude supersonic (O5500X-PS)",
                                          "O5500X-PS", 0.0505, 1.70, 0.55, (4, 0.30, 0.10, 0.20, 0.14, 0.005), 0.5,
                                          thickness=0.0015, mat="Carbon fiber", min_diameter=True,
                                          nose_shape="haack", nose_parameter=0.0, fin_mat="Carbon fiber",
                                          nose_mat="Fiberglass"),
    # recovery: the descent ClusterDuck flies since its recovery update of 2026-12-05
    "recovery_single": lambda: simple("recovery_single", "Stress: recovery, parachute on the ejection charge (I284W)",
                                      "I284W", 0.033, 0.85, 0.28, (3, 0.14, 0.07, 0.07, 0.075, 0.003), 1.1,
                                      recovery=[parachute("Parachute 0.9 m", 0.32, 0.9, "ejection")],
                                      charge=CHARGE["recovery_single"]),
    "recovery_dual": lambda: simple("recovery_dual", "Stress: recovery, drogue at apogee and main at 300 m (N1560)",
                                    "16803N1560", 0.0515, 1.65, 0.50, (4, 0.22, 0.08, 0.14, 0.09, 0.004), 1.0,
                                    thickness=0.002, mat="Fiberglass", min_diameter=True, nose_shape="haack",
                                    nose_parameter=0.0, fin_mat="G10", nose_mat="Fiberglass",
                                    recovery=[parachute("Drogue 0.6 m", 0.30, 0.6, "apogee", kg=0.08),
                                              parachute("Main 2.0 m", 0.40, 2.0, "altitude", altitude=300.0,
                                                        kg=0.35)],
                                    charge="none"),
    "recovery_cluster": lambda: seven_cluster("recovery_cluster",
                                              [streamer("Streamer 3 m", 0.40, 3.0, 0.15, "ejection")],
                                              charge=CHARGE["recovery_cluster"]),
}

# motor ejection delays, s, set near OpenRocket's optimum for each design
CHARGE = {"recovery_single": 14.0, "recovery_cluster": 10.0}


def main(names):
    os.makedirs(OUT, exist_ok=True)
    for name in names or DESIGNS:
        path = os.path.join(OUT, name + ".ork")
        with open(path, "w", encoding="utf-8") as f:
            f.write(DESIGNS[name]())
        print("wrote", os.path.relpath(path, ROOT))


if __name__ == "__main__":
    main(sys.argv[1:])
