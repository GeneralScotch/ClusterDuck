"""Fly the stress-test rockets in OpenRocket and keep the results as baselines.

    python tests/stress/openrocket_baseline.py [name ...]

For every examples/stress/<name>.ork (made by make_rockets.py) this loads the design
into the installed OpenRocket 26.11, gives it one simulation with the launch
conditions below, flies it, and saves the design back with that simulation and its
flight data, so the file is one OpenRocket itself wrote. The results are appended to
examples/stress/openrocket_baseline.csv, one row per design.

Needs the JPype package and OpenRocket installed in C:\\Program Files\\OpenRocket.
Nothing is downloaded: OpenRocket's online motor-update check is skipped.
"""

import csv
import math
import os
import sys

import jpype
import jpype.imports

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FOLDER = os.path.join(ROOT, "examples", "stress")
BASELINE = os.path.join(FOLDER, "openrocket_baseline.csv")
OR_DIR = os.environ.get("OPENROCKET_DIR", r"C:\Program Files\OpenRocket")
OR_JAR = "OpenRocket-26.11.beta.01-windows-x64.jar"

# Midland Rocketry, Twycross (the "mrc" site in clusterduck/weatherdata.py)
SITE = {"latitude": 52.6639, "longitude": -1.5274, "altitude": 110.0}

# launch conditions: rail length m, mean wind m/s, turbulence fraction
CONDITIONS = {
    "default": (1.5, 3.0, 0.10),
    "seven_cluster": (3.0, 3.0, 0.10),
    "uneven_cluster": (3.0, 3.0, 0.10),
    "heavy_low_thrust": (3.0, 3.0, 0.10),
    "high_altitude": (6.0, 3.0, 0.10),
    "high_alt_supersonic": (6.0, 3.0, 0.10),
    "recovery_cluster": (3.0, 3.0, 0.10),
    "recovery_dual": (6.0, 3.0, 0.10),
}

# uk_multilayer: altitude above the site m, speed m/s, direction the wind blows from deg, sd m/s
WIND_LEVELS = [(0.0, 3.0, 240.0, 0.3), (300.0, 6.0, 255.0, 0.6),
               (1000.0, 10.0, 270.0, 1.0), (2500.0, 16.0, 285.0, 1.5)]

MEANINGFUL_SPEED = 50.0  # m/s: stability_min/max only count while the rocket is faster than this

FIELDS = ["design", "motors", "liftoff_mass_kg", "cg_m", "cp_m", "stability_liftoff_cal",
          "rail_exit_velocity_ms", "stability_rail_exit_cal", "stability_min_cal", "stability_max_cal",
          "max_velocity_ms", "max_mach", "max_acceleration_ms2", "apogee_m", "time_to_apogee_s",
          "flight_time_s", "optimum_delay_s", "deployment_velocity_ms", "ground_hit_velocity_ms",
          "landing_distance_m", "warnings"]


def start_openrocket():
    jpype.startJVM(os.path.join(OR_DIR, "jre", "bin", "server", "jvm.dll"), "-Djava.awt.headless=true",
                   classpath=[os.path.join(OR_DIR, "jar", OR_JAR)])
    from com.google.inject import Guice
    from info.openrocket.core.startup import Application
    from info.openrocket.core.plugin import PluginModule
    from info.openrocket.swing.startup import GuiModule

    gui = GuiModule()
    Application.setInjector(Guice.createInjector(gui, PluginModule()))
    for field in ("presetLoader", "motorLoader"):  # GuiModule.startLoader() also checks online for updates
        f = gui.getClass().getDeclaredField(field)
        f.setAccessible(True)
        loader = f.get(gui)
        loader.cancelStartupDelay()
        loader.startLoading()
        loader.blockUntilLoaded()


def configure(sim, name):
    from info.openrocket.core.models.wind import WindModelType

    rail, wind, turbulence = CONDITIONS.get(name, CONDITIONS["default"])
    o = sim.getOptions()
    o.setLaunchLatitude(SITE["latitude"])
    o.setLaunchLongitude(SITE["longitude"])
    o.setLaunchAltitude(SITE["altitude"])
    o.setLaunchRodLength(rail)
    o.setLaunchRodAngle(0.0)
    o.setLaunchRodDirection(math.radians(90.0))
    o.setLaunchIntoWind(False)
    o.setWindSpeedAverage(wind)
    o.setWindTurbulenceIntensity(turbulence)
    o.setWindDirection(math.radians(270.0))
    o.setMaxSimulationTime(2400.0)
    if name == "uk_multilayer":
        o.setWindModelType(WindModelType.MULTI_LEVEL)
        model = o.getMultiLevelWindModel()
        model.clearLevels()
        for altitude, speed, direction, sd in WIND_LEVELS:
            model.addWindLevel(altitude, speed, math.radians(direction), sd)


def _series(branch, kind):
    values = branch.get(kind)
    if values is None:
        raise RuntimeError(f"OpenRocket recorded no {kind}: did every motor load?")
    return [float(v) for v in values]


def _number(value):
    value = float(value)
    return "" if math.isnan(value) else value


def results(sim, name):
    from info.openrocket.core.simulation import FlightDataType, FlightEvent

    data = sim.getSimulatedData()
    branch = data.getBranch(0)
    t = _series(branch, FlightDataType.TYPE_TIME)
    stability = _series(branch, FlightDataType.TYPE_STABILITY)
    cg = _series(branch, FlightDataType.TYPE_CG_LOCATION)
    cp = _series(branch, FlightDataType.TYPE_CP_LOCATION)
    mass = _series(branch, FlightDataType.TYPE_MASS)
    speed = _series(branch, FlightDataType.TYPE_VELOCITY_TOTAL)
    east = _series(branch, FlightDataType.TYPE_POSITION_X)
    north = _series(branch, FlightDataType.TYPE_POSITION_Y)
    rail_time = next((float(e.getTime()) for e in branch.getEvents()
                      if e.getType() == FlightEvent.Type.LAUNCHROD), None)
    apogee_time = float(data.getTimeToApogee())

    def at(series, when):
        if when is None or not series:
            return ""
        i = min(range(len(t)), key=lambda k: abs(t[k] - when))
        return series[i]

    # near apogee the rocket is too slow for its stability margin to mean anything
    good = [s for s, v, time in zip(stability, speed, t)
            if not math.isnan(s) and v >= MEANINGFUL_SPEED and time <= apogee_time]
    first = next((s for s in stability if not math.isnan(s)), float("nan"))
    configuration = sim.getActiveConfiguration()
    motors = " + ".join(sorted(str(m.getMotor().getDesignation())
                               for m in configuration.getActiveMotors()))
    return {
        "design": name,
        "motors": motors,
        "liftoff_mass_kg": mass[0] if mass else "",
        "cg_m": cg[0] if cg else "",
        "cp_m": next((c for c in cp if not math.isnan(c)), ""),
        "stability_liftoff_cal": first,
        "rail_exit_velocity_ms": float(data.getLaunchRodVelocity()),
        "stability_rail_exit_cal": at(stability, rail_time),
        "stability_min_cal": min(good) if good else "",
        "stability_max_cal": max(good) if good else "",
        "max_velocity_ms": float(data.getMaxVelocity()),
        "max_mach": float(data.getMaxMachNumber()),
        "max_acceleration_ms2": float(data.getMaxAcceleration()),
        "apogee_m": float(data.getMaxAltitude()),
        "time_to_apogee_s": apogee_time,
        "flight_time_s": float(data.getFlightTime()),
        "optimum_delay_s": _number(data.getOptimumDelay()),
        "deployment_velocity_ms": _number(data.getDeploymentVelocity()),
        "ground_hit_velocity_ms": _number(data.getGroundHitVelocity()),
        "landing_distance_m": math.hypot(east[-1], north[-1]) if east and north else "",
        "warnings": "; ".join(str(w) for w in data.getWarningSet()),
    }


def fly(name):
    from java.io import File
    from info.openrocket.core.document import Simulation
    from info.openrocket.core.file import GeneralRocketLoader, GeneralRocketSaver

    path = os.path.join(FOLDER, name + ".ork")
    doc = GeneralRocketLoader(File(path)).load()
    while doc.getSimulationCount():
        doc.removeSimulation(0)
    sim = Simulation(doc, doc.getRocket())
    sim.setName("OpenRocket baseline")
    configure(sim, name)
    doc.addSimulation(sim)
    sim.simulate()
    row = results(sim, name)
    options = doc.getDefaultStorageOptions()
    options.setSaveSimulationData(True)
    GeneralRocketSaver().save(File(path), doc, options)
    return row


def _fmt(v):
    return f"{v:.4g}" if isinstance(v, float) else v


def main(names):
    names = names or sorted(n[:-4] for n in os.listdir(FOLDER) if n.endswith(".ork"))
    start_openrocket()
    rows = {}
    if os.path.exists(BASELINE):
        with open(BASELINE, newline="", encoding="utf-8") as f:
            rows = {r["design"]: r for r in csv.DictReader(f)}
    for name in names:
        row = fly(name)
        rows[name] = {k: _fmt(v) for k, v in row.items()}
        print(f"{name:22s} apogee {row['apogee_m']:9.0f} m   Mach {row['max_mach']:5.2f}   "
              f"stability {_fmt(row['stability_rail_exit_cal'])} cal at rail exit   "
              f"rail exit {row['rail_exit_velocity_ms']:.1f} m/s   {row['motors']}")
        if row["warnings"]:
            print("    warnings:", row["warnings"])
    with open(BASELINE, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        for name in sorted(rows):
            w.writerow(rows[name])


if __name__ == "__main__":
    main(sys.argv[1:])
