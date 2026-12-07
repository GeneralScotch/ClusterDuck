"""Pods and side boosters: reading the sets, how their copies are laid out and counted, what lights
and separates when, and the booster that leaves flying on its own.  Run with:
python -m unittest discover tests"""

import contextlib
import io
import os
import sys
import tempfile
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clusterduck import cli  # noqa: E402
from clusterduck.flight import BELOW_EJECTION, NEVER, PAD, ignition_plan  # noqa: E402
from clusterduck.montecarlo import Settings, nominal_ignition, run_study  # noqa: E402
from clusterduck.motors import load_library, resolve_motors  # noqa: E402
from clusterduck.ork import load_rocket  # noqa: E402
from clusterduck.report import write_report  # noqa: E402
from clusterduck.vehicle import FRONT_FACE_CD, Vehicle  # noqa: E402
from test_clusterduck import CURVE, QUIET  # noqa: E402
from test_staging import CONFIG, chute, mount  # noqa: E402

OFF = "11111111-2222-4333-8444-555555555555"  # a second motor configuration, without boosters


def body_tube(name, radius, length, extras=""):
    return f"""<bodytube>
        <name>{name}</name><finish>normal</finish>
        <material type="bulk" density="680.0">Cardboard</material>
        <length>{length}</length><thickness>0.001</thickness><radius>{radius}</radius>
        <subcomponents>{extras}</subcomponents>
      </bodytube>"""


def inner_mount(name, ignition, delay, ejection):
    return f"""<innertube>
        <name>{name}</name>
        <axialoffset method="bottom">0.0</axialoffset>
        <material type="bulk" density="680.0">Cardboard</material>
        <length>0.095</length><outerradius>0.0125</outerradius><thickness>0.0004</thickness>
        <radialposition>0.0</radialposition><radialdirection>0.0</radialdirection>
        {mount(ignition, delay, ejection)}
      </innertube>"""


def small_nose(radius):
    return f"""<nosecone>
        <name>Small nose</name><finish>normal</finish>
        <material type="bulk" density="1050.0">Polystyrene</material>
        <length>0.05</length><thickness>0.0016</thickness><shape>conical</shape>
        <aftradius>{radius}</aftradius>
      </nosecone>"""


def assembly(tag="parallelstage", count=2, radius="relative", distance=0.0, angle=0.0,
             separation="burnout", delay=0.0, ignition=("automatic", 0.0), motor=True,
             parts="boosters", extras=""):
    """A set of `count` boosters or pods, each a small body tube with a motor mount and a nose
    cone. Both kinds take the same fields; boosters add the separation settings."""
    leave = ""
    if tag == "parallelstage":
        leave = f"""<separationevent>{separation}</separationevent>
        <separationaltitude>200.0</separationaltitude>
        <separationdelay>{delay}</separationdelay>"""
    inside = inner_mount("Booster mount", *ignition, 4.0) if motor else ""
    return f"""<{tag}>
        <name>{parts.title()}</name>
        <instancecount>{count}</instancecount>
        <radiusoffset method="{radius}">{distance}</radiusoffset>
        <angleoffset method="relative">{angle}</angleoffset>
        <axialoffset method="bottom">0.0</axialoffset>
        {leave}
        <subcomponents>
          {small_nose(0.02)}
          {body_tube(parts.title() + " tube", 0.02, 0.25, inside + extras)}
        </subcomponents>
      </{tag}>"""


def core_text(sets, core_ignition=("automatic", 0.0), tail="", configs=None, after=""):
    """A core with a D12 and, hung on its tube, the given sets (strings from `assembly`); `after`
    is whatever follows the core in the design, such as a stage in line below it."""
    configs = configs or f'<motorconfiguration configid="{CONFIG}" default="true"><name>D12s</name></motorconfiguration>'
    return f"""<?xml version="1.0" encoding="utf-8"?>
<openrocket version="1.9" creator="ClusterDuck test">
  <rocket>
    <name>Boosted test</name>
    {configs}
    <referencetype>maximum</referencetype>
    <subcomponents>
      <stage>
        <name>Core</name>
        <subcomponents>
          <nosecone>
            <name>Nose cone</name><finish>normal</finish>
            <material type="bulk" density="1050.0">Polystyrene</material>
            <length>0.18</length><thickness>0.0016</thickness><shape>ogive</shape>
            <shapeparameter>1.0</shapeparameter><aftradius>0.033</aftradius>
          </nosecone>
          {body_tube("Core tube", 0.033, 0.5, chute("Core chute", 0.45, 0.05, "apogee")
                     + '''<trapezoidfinset>
                <name>Core fins</name><fincount>3</fincount>
                <axialoffset method="bottom">0.0</axialoffset>
                <material type="bulk" density="630.0">Plywood</material>
                <thickness>0.0025</thickness><crosssection>rounded</crosssection><cant>0.0</cant>
                <rootchord>0.08</rootchord><tipchord>0.04</tipchord>
                <sweeplength>0.04</sweeplength><height>0.06</height>
              </trapezoidfinset>'''
                     + inner_mount("Core mount", *core_ignition, 5.0) + sets)}
          {tail}
        </subcomponents>
      </stage>
      {after}
    </subcomponents>
  </rocket>
  <simulations/>
</openrocket>
"""


LOWER_STAGE = f"""<stage>
        <name>Lower</name>
        <separationevent>burnout</separationevent>
        <separationdelay>0.0</separationdelay>
        <subcomponents>{body_tube("Lower tube", 0.033, 0.3, inner_mount("Lower mount", "automatic", 0.0, 3.0))}
        </subcomponents>
      </stage>"""

BOOSTER_CHUTE = chute("Booster chute", 0.3, 0.03, "apogee")


_folder = tempfile.TemporaryDirectory()


def design(text):
    path = os.path.join(_folder.name, f"boost_{abs(hash(text))}.ork")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def load(sets, **options):
    return load_rocket(design(core_text(sets, **options)))


def vehicle_of(sets, **options):
    rocket = load(sets, **options)
    curves = resolve_motors(rocket.slots, load_library([CURVE], []), rocket.warnings)
    return Vehicle(rocket, curves)


def fly(vehicle, **extra):
    return run_study(vehicle, Settings(**{**QUIET, **extra}))


def tearDownModule():
    _folder.cleanup()


def boosted(**options):
    return vehicle_of(assembly(**options))


class Reading(unittest.TestCase):
    def test_a_booster_set_is_a_stage_beside_the_core(self):
        rocket = load(assembly())
        self.assertEqual(rocket.n_stages, 2)
        core, boosters = rocket.stages
        self.assertEqual((core.name, core.number, core.booster, core.parent), ("Core", 0, False, None))
        self.assertEqual((boosters.number, boosters.booster, boosters.parent, boosters.launch),
                         (1, True, 0, True))
        self.assertEqual((boosters.copies, boosters.label), (2, "Boosters (x2)"))
        self.assertEqual((boosters.separation, boosters.separation_delay), ("burnout", 0.0))
        self.assertEqual(rocket.warnings, [])

    def test_every_copy_is_a_body_of_its_own_set_round_the_core(self):
        rocket = load(assembly())
        off_axis = [s for s in rocket.segments if s.chain > 0]
        self.assertEqual(sorted({s.chain for s in off_axis}), [1, 2])
        self.assertEqual({s.stage for s in off_axis}, {1})
        self.assertEqual({s.stage for s in rocket.segments if s.chain == 0}, {0})
        arm = 0.033 + 0.02  # the core's tube and the radius of a booster
        by_chain = {s.chain: (s.y, s.z) for s in off_axis}
        self.assertAlmostEqual(by_chain[1][0], arm)
        self.assertAlmostEqual(by_chain[2][0], -arm)
        self.assertAlmostEqual(by_chain[1][1], 0.0)
        self.assertAlmostEqual(by_chain[2][1], 0.0, places=9)

    def test_the_angle_offset_turns_the_set(self):
        rocket = load(assembly(count=3, angle=90.0))
        arm = 0.053
        spots = sorted({(round(s.y, 4), round(s.z, 4)) for s in rocket.segments if s.chain > 0})
        expected = sorted({(round(arm * np.cos(np.radians(a)), 4), round(arm * np.sin(np.radians(a)), 4))
                           for a in (90.0, 210.0, 330.0)})
        self.assertEqual(spots, expected)

    def test_the_radius_methods(self):
        def arm(**options):
            rocket = load(assembly(count=1, **options))
            return max(abs(s.y) for s in rocket.segments if s.chain > 0)

        self.assertAlmostEqual(arm(radius="relative", distance=0.0), 0.053)
        self.assertAlmostEqual(arm(radius="relative", distance=0.01), 0.063)
        self.assertAlmostEqual(arm(radius="surface", distance=0.2), 0.053)
        self.assertAlmostEqual(arm(radius="free", distance=0.1), 0.1)
        self.assertAlmostEqual(arm(radius="coaxial", distance=0.1), 0.0, places=9)

    def test_the_motors_follow_their_bodies_and_come_after_the_core(self):
        rocket = load(assembly())
        self.assertEqual([s.stage for s in rocket.slots], [0, 1, 1])
        self.assertEqual([s.mount_name for s in rocket.slots],
                         ["Core mount", "Booster mount (1 of 2)", "Booster mount (2 of 2)"])
        self.assertAlmostEqual(rocket.slots[1].y, 0.053)
        self.assertAlmostEqual(rocket.slots[2].y, -0.053)

    def test_every_copy_is_counted_in_the_mass(self):
        def booster_mass(count):
            rocket = load(assembly(count=count, extras=BOOSTER_CHUTE))
            return sum(i.mass for i in rocket.mass_items if i.stage == 1)

        self.assertGreater(booster_mass(1), 0.02)
        self.assertAlmostEqual(booster_mass(2), 2 * booster_mass(1), delta=1e-9)
        self.assertAlmostEqual(booster_mass(3), 3 * booster_mass(1), delta=1e-9)

    def test_an_unbalanced_set_moves_the_centre_of_gravity_sideways(self):
        from clusterduck.rocket import combine
        pair = combine(load(assembly(count=2)).mass_items)
        one = combine(load(assembly(count=1)).mass_items)
        self.assertAlmostEqual(pair.y, 0.0, places=9)
        self.assertGreater(one.y, 0.003)

    def test_every_copy_has_its_own_parachute(self):
        rocket = load(assembly(count=2, extras=BOOSTER_CHUTE))
        names = [d.name for d in rocket.recovery]
        self.assertEqual(sorted(d.stage for d in rocket.recovery), [0, 1, 1])
        self.assertEqual(sorted(n for n in names if n.startswith("Booster")),
                         ["Booster chute (1 of 2)", "Booster chute (2 of 2)"])

    def test_a_pod_set_is_part_of_its_stage(self):
        rocket = load(assembly(tag="podset", parts="pods"))
        self.assertEqual(rocket.n_stages, 1)
        self.assertFalse(rocket.stages[0].booster)
        self.assertEqual(rocket.stages[0].copies, 1)
        self.assertEqual([s.stage for s in rocket.slots], [0, 0, 0])
        self.assertEqual(sorted({s.chain for s in rocket.segments}), [0, 1, 2])
        self.assertEqual({s.stage for s in rocket.segments}, {0})

    def test_the_boosters_are_left_out_when_the_configuration_switches_them_off(self):
        configs = (f'<motorconfiguration configid="{CONFIG}" default="true"><name>With</name>'
                   '</motorconfiguration>'
                   f'<motorconfiguration configid="{OFF}"><name>Without</name>'
                   '<stage number="1" active="false"/></motorconfiguration>')
        path = design(core_text(assembly(), configs=configs))
        rocket = load_rocket(path, config=OFF, fill_motor="D12")
        self.assertEqual(rocket.n_stages, 1)
        self.assertEqual([s.stage for s in rocket.slots], [0])
        self.assertFalse([s for s in rocket.segments if s.chain > 0])
        self.assertTrue([w for w in rocket.warnings if "switched off" in w and "Boosters" in w])
        with_boosters = load_rocket(path)
        self.assertEqual(with_boosters.n_stages, 2)
        self.assertGreater(sum(i.mass for i in with_boosters.mass_items),
                           sum(i.mass for i in rocket.mass_items))

    def test_a_booster_numbered_before_a_stage_in_line_warns(self):
        rocket = load(assembly(), after=LOWER_STAGE)
        self.assertEqual([(s.name, s.booster) for s in rocket.stages],
                         [("Core", False), ("Boosters", True), ("Lower", False)])
        self.assertEqual([s.launch for s in rocket.stages], [False, True, True])
        self.assertTrue([w for w in rocket.warnings if "numbered before" in w])
        clean = load(assembly())
        self.assertFalse([w for w in clean.warnings if "numbered before" in w])


class Plan(unittest.TestCase):
    def test_boosters_light_on_the_pad_like_the_core(self):
        kind, delay = ignition_plan(boosted())
        self.assertEqual(kind.tolist(), [PAD, PAD, PAD])
        self.assertEqual(delay.tolist(), [0.0, 0.0, 0.0])

    def test_a_launch_event_with_a_delay_lights_them_later(self):
        vehicle = boosted(ignition=("launch", 0.7))
        kind, delay = ignition_plan(vehicle)
        self.assertEqual(kind.tolist(), [PAD, PAD, PAD])
        self.assertEqual(delay.tolist(), [0.0, 0.7, 0.7])

    def test_a_booster_that_is_never_commanded_does_not_light(self):
        kind, _ = ignition_plan(boosted(ignition=("never", 0.0)))
        self.assertEqual(kind.tolist(), [PAD, NEVER, NEVER])

    def test_a_stage_with_others_hanging_from_it_waits_for_the_first_of_them(self):
        # the boosters and the stage in line below both hang from the core, which is lit when the
        # first of their ejection charges fires, as in OpenRocket
        vehicle = vehicle_of(assembly(), after=LOWER_STAGE)
        kind, _ = ignition_plan(vehicle)
        self.assertEqual(kind.tolist(), [BELOW_EJECTION, PAD, PAD, PAD])
        ignition, lit = nominal_ignition(vehicle)
        self.assertTrue(lit.all())
        self.assertAlmostEqual(float(ignition[0]), float(vehicle.burn_time[1]) + 3.0, delta=0.02)

    def test_the_boosters_are_a_stack_with_the_core(self):
        vehicle = boosted()
        self.assertEqual(vehicle.stage_parent[1], 0)
        self.assertTrue(vehicle.stage_launch[1])
        self.assertEqual(len(vehicle.stacks), 2)


class Flying(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vehicle = boosted(extras=BOOSTER_CHUTE)
        cls.core_alone = vehicle_of("")

    def metrics(self, vehicle=None, **extra):
        return fly(vehicle or self.vehicle, **{"runs": 1, **extra}).metrics

    def test_boosters_add_height_and_leave_when_they_burn_out(self):
        m = self.metrics()
        alone = float(self.metrics(self.core_alone)["apogee"][0])
        self.assertGreater(float(m["apogee"][0]), 1.4 * alone)
        burn = float(self.vehicle.burn_time[1])
        self.assertAlmostEqual(float(m["sep_time_1"][0]), burn, delta=0.03)
        self.assertGreater(float(m["sep_altitude_1"][0]), 20.0)
        self.assertEqual(float(m["failed_motors"][0]), 0.0)

    def test_the_separation_delay_and_its_scatter(self):
        vehicle = boosted(delay=0.4, extras=BOOSTER_CHUTE)
        burn = float(vehicle.burn_time[1])
        m = self.metrics(vehicle, runs=60, separation_sigma=0.1, seed=3)
        sep = m["sep_time_1"]
        self.assertAlmostEqual(float(sep[0]), burn + 0.4, delta=0.03)
        self.assertTrue(0.05 < np.std(sep[1:]) < 0.15, np.std(sep[1:]))

    def test_the_boosters_come_down_on_their_own(self):
        m = self.metrics(descent=True, wind=4.0)
        self.assertGreater(float(m["drop_apogee_1"][0]), float(m["sep_altitude_1"][0]))
        self.assertGreater(float(m["drop_distance_1"][0]), 5.0)
        self.assertTrue(np.isfinite(m["landing_distance"]).all())  # and so does the core
        self.assertGreater(float(m["drop_rate_1"][0]), 1.0)

    def test_two_booster_sets_on_one_core_leave_and_land_on_their_own(self):
        # one booster each side: whichever leaves first must not take the other with it
        sets = (assembly(count=1, parts="booster a", extras=BOOSTER_CHUTE)
                + assembly(count=1, angle=180.0, parts="booster b", extras=BOOSTER_CHUTE))
        vehicle = vehicle_of(sets)
        self.assertEqual(vehicle.leaving(1), 0b010)
        self.assertEqual(vehicle.leaving(2), 0b100)
        m = self.metrics(vehicle, runs=30, seed=4, separation_sigma=0.05, descent=True,
                         wind=4.0)
        for k in (1, 2):
            self.assertTrue(np.isfinite(m[f"sep_time_{k}"]).all(), k)
            self.assertTrue(np.isfinite(m[f"drop_distance_{k}"]).all(), k)
        self.assertAlmostEqual(float(m["drop_distance_1"][0]), float(m["drop_distance_2"][0]),
                               delta=0.02 * float(m["drop_distance_1"][0]))
        self.assertAlmostEqual(float(np.median(m["drop_distance_1"])),
                               float(np.median(m["drop_distance_2"])),
                               delta=0.05 * float(np.median(m["drop_distance_1"])))

    def test_a_booster_with_a_nose_cone_has_no_flat_front(self):
        flat = FRONT_FACE_CD * np.pi * 0.02**2 * 2  # what a flat front on both copies would add
        self.assertLess(self.vehicle.stream_cda(1, 0b11), flat)

    def test_an_unstable_booster_flies_nose_first_until_it_tips_past_60_degrees(self):
        # the finless boosters are unstable alone: OpenRocket 26.11 flies them on until their
        # smoothed angle of attack passes 60 degrees, a fraction of a second, then they tumble
        self.assertLess(float(self.vehicle.stage_margin(1, 0b11, np.array([0.6]))[0]), 0.0)
        m = self.metrics(descent=True, wind=4.0)
        sep, tumble = float(m["sep_time_1"][0]), float(m["drop_tumble_time_1"][0])
        self.assertGreater(tumble, sep + 0.02)
        self.assertLess(tumble, sep + 1.0)

    def test_the_stage_turns_as_its_normal_force_says(self):
        full = np.ones((1, self.vehicle.n_motors))
        _, x_cg, _, _ = self.vehicle.part_properties(1, 0b11, full)
        force, x_cp, inertia = self.vehicle.part_pitch(1, 0b11, x_cg, full)
        self.assertEqual(len(force), len(Vehicle.PITCH_SINES))
        self.assertGreater(force[0], 0.0)
        self.assertGreater(force[-1], force[0])  # the body cross-flow adds at large angles
        self.assertLess(float(x_cp[0]), float(x_cg[0]))  # ahead of the CG: unstable
        self.assertGreater(float(inertia[0]), 0.0)

    def test_copies_come_down_as_fast_whatever_their_number(self):
        pair = float(self.metrics(descent=True)["drop_rate_1"][0])
        triple = float(self.metrics(boosted(count=3, extras=BOOSTER_CHUTE), descent=True)["drop_rate_1"][0])
        self.assertTrue(np.isfinite(pair) and np.isfinite(triple))
        self.assertAlmostEqual(pair, triple, delta=0.03 * pair)  # each has a parachute of its own

    def test_a_design_with_no_boosters_flies_as_one_stage(self):
        m = self.metrics(self.core_alone, descent=True)
        self.assertFalse([k for k in m if k.startswith(("sep_", "drop_", "airstart_"))])

    def test_a_booster_that_does_not_light_throws_the_rocket_off_axis(self):
        study = fly(self.vehicle, runs=60, fail_prob=0.4, seed=11)
        lit, m = study.inputs.lit[1:], study.metrics
        core, one, two = lit[:, 0], lit[:, 1], lit[:, 2]
        lopsided = core & (one ^ two)
        balanced = core & one & two
        self.assertTrue(lopsided.any() and balanced.any())
        tilt = m["max_tilt"][1:]
        self.assertTrue((tilt[balanced] < 1.0).all(), tilt[balanced])
        self.assertTrue((tilt[lopsided] > 10.0).all(), tilt[lopsided])
        apogee = m["apogee"][1:]
        self.assertGreater(apogee[balanced].min(), 3 * apogee[lopsided].max())

    def test_each_booster_has_its_own_ignition_scatter(self):
        steady = self.metrics(runs=20, seed=2)
        self.assertEqual(float(np.max(steady["max_tilt"])), 0.0)
        scattered = self.metrics(runs=20, seed=2, ignition_sigma=0.05)
        self.assertGreater(float(np.max(scattered["max_tilt"])), 0.5)
        self.assertGreater(float(np.max(scattered["ignition_spread"])), 0.02)

    def test_boosters_lit_after_the_core_stretch_the_ignition(self):
        m = self.metrics(boosted(ignition=("launch", 0.5), extras=BOOSTER_CHUTE))
        self.assertAlmostEqual(float(m["ignition_spread"][0]), 0.5, delta=0.02)

    def test_pods_stay_on_the_rocket_and_add_thrust(self):
        pods = vehicle_of(assembly(tag="podset", parts="pods"))
        m = self.metrics(pods, descent=True)
        alone = float(self.metrics(self.core_alone)["apogee"][0])
        self.assertGreater(float(m["apogee"][0]), 1.4 * alone)
        self.assertFalse([k for k in m if k.startswith(("sep_", "drop_"))])
        self.assertEqual(float(m["landing"][0]), 1.0)  # under the core's parachute

    def test_an_unlit_pod_motor_is_a_cluster_failure(self):
        pods = vehicle_of(assembly(tag="podset", parts="pods"))
        study = fly(pods, runs=40, fail_prob=0.4, seed=5)
        lit, m = study.inputs.lit[1:], study.metrics
        lopsided = lit[:, 0] & (lit[:, 1] ^ lit[:, 2])
        self.assertTrue(lopsided.any())
        self.assertTrue((m["max_tilt"][1:][lopsided] > 10.0).all())


class Reporting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vehicle = boosted(extras=BOOSTER_CHUTE)
        cls.study = fly(cls.vehicle, runs=6, seed=7, descent=True, wind=3.0, fail_prob=0.2,
                        separation_sigma=0.05)

    def test_the_report_shows_the_sets_and_where_the_boosters_land(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write_report(folder, self.vehicle, self.study)
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn("Staging", text)
            self.assertIn("Boosters (x2)", text)
            with open(os.path.join(folder, "runs.csv"), encoding="utf-8") as handle:
                header = handle.readline()
            for column in ("sep_time_1", "drop_distance_1", "failed_motors"):
                self.assertIn(column, header)

    def test_the_layout_and_the_rear_view_draw_the_off_axis_bodies(self):
        from clusterduck.chartdata import Face
        face = Face.of(self.vehicle)
        self.assertIsNotNone(face.bodies)
        self.assertEqual(len(face.bodies), 2)
        self.assertEqual(sorted(round(float(row[0]), 3) for row in face.bodies), [-0.053, 0.053])


class OnTheCommandLine(unittest.TestCase):
    def test_the_sets_are_listed_with_the_rocket(self):
        parser = cli.build_parser()
        args = parser.parse_args([design(core_text(assembly()))])
        cli.validate(parser, args)
        _, vehicle = cli.load_vehicle(args)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.show_rocket(vehicle)
        text = out.getvalue()
        self.assertIn("Stages", text)
        self.assertIn("Boosters (x2)  separates at burnout", text)


if __name__ == "__main__":
    unittest.main()
