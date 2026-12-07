"""Staging and air-starts: reading stages, what lights and separates when, and the stage that
leaves flying on its own.  Run with:  python -m unittest discover tests"""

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
from clusterduck.flight import (BELOW_BURNOUT, BELOW_EJECTION, G0, NEVER, OWN_BURNOUT, PAD,  # noqa: E402
                                ignition_plan)
from clusterduck.montecarlo import (Settings, draw_inputs, make_batch, nominal_ignition,  # noqa: E402
                                    run_study)
from clusterduck.motors import load_library, resolve_motors  # noqa: E402
from clusterduck.ork import load_rocket  # noqa: E402
from clusterduck.report import write_report  # noqa: E402
from clusterduck.vehicle import FRONT_FACE_CD, Vehicle  # noqa: E402
from clusterduck.weather import atmosphere  # noqa: E402
from test_clusterduck import CURVE, QUIET  # noqa: E402

CONFIG = "7c1d2f0a-3b4e-4c55-9a21-5d0e8f6b1a90"


def mount(event, delay, ejection):
    return f"""<motormount>
                  <ignitionevent>{event}</ignitionevent>
                  <ignitiondelay>{delay}</ignitiondelay>
                  <overhang>0.004</overhang>
                  <motor configid="{CONFIG}">
                    <type>single</type>
                    <manufacturer>Estes</manufacturer>
                    <designation>D12</designation>
                    <diameter>0.024</diameter>
                    <length>0.07</length>
                    <delay>{ejection}</delay>
                  </motor>
                </motormount>"""


def chute(name, diameter, depth, event):
    return f"""<parachute>
                <name>{name}</name>
                <axialoffset method="top">{depth}</axialoffset>
                <packedlength>0.07</packedlength>
                <packedradius>0.025</packedradius>
                <material type="surface" density="0.067">Ripstop nylon</material>
                <diameter>{diameter}</diameter>
                <linecount>6</linecount>
                <linelength>{diameter}</linelength>
                <linematerial type="line" density="0.0018">Elastic cord</linematerial>
                <deploymentconfiguration configid="{CONFIG}">
                  <deployevent>{event}</deployevent>
                  <deploydelay>0.0</deploydelay>
                </deploymentconfiguration>
              </parachute>"""


def two_stage_text(ignition="burnout", ignition_delay=0.5, separation="upperignition",
                   separation_delay=0.0, override=""):
    """A sustainer on a booster, one D12 each. The booster lights on the pad; the sustainer waits
    for `ignition`. The booster leaves at `separation`, and both come down under a parachute that
    opens at their own apogee."""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<openrocket version="1.9" creator="ClusterDuck test">
  <rocket>
    <name>Two stage test</name>
    <motorconfiguration configid="{CONFIG}" default="true"><name>D12 and D12</name></motorconfiguration>
    <referencetype>maximum</referencetype>
    <subcomponents>
      <stage>
        <name>Sustainer</name>
        <subcomponents>
          <nosecone>
            <name>Nose cone</name><finish>normal</finish>
            <material type="bulk" density="1050.0">Polystyrene</material>
            <length>0.18</length><thickness>0.0016</thickness><shape>ogive</shape>
            <shapeparameter>1.0</shapeparameter><aftradius>0.033</aftradius>
          </nosecone>
          <bodytube>
            <name>Sustainer tube</name><finish>normal</finish>
            <material type="bulk" density="680.0">Cardboard</material>
            <length>0.35</length><thickness>0.001</thickness><radius>0.033</radius>
            <subcomponents>
              {chute("Sustainer chute", 0.45, 0.05, "apogee")}
              <trapezoidfinset>
                <name>Sustainer fins</name><fincount>3</fincount>
                <axialoffset method="bottom">0.0</axialoffset>
                <material type="bulk" density="630.0">Plywood</material>
                <thickness>0.0025</thickness><crosssection>rounded</crosssection><cant>0.0</cant>
                <rootchord>0.08</rootchord><tipchord>0.04</tipchord>
                <sweeplength>0.04</sweeplength><height>0.06</height>
              </trapezoidfinset>
              <innertube>
                <name>Sustainer mount</name>
                <axialoffset method="bottom">0.0</axialoffset>
                <material type="bulk" density="680.0">Cardboard</material>
                <length>0.095</length><outerradius>0.0125</outerradius><thickness>0.0004</thickness>
                <radialposition>0.0</radialposition><radialdirection>0.0</radialdirection>
                {mount(ignition, ignition_delay, 5.0)}
              </innertube>
            </subcomponents>
          </bodytube>
        </subcomponents>
      </stage>
      <stage>
        <name>Booster</name>
        <separationevent>{separation}</separationevent>
        <separationdelay>{separation_delay}</separationdelay>
        {override}
        <subcomponents>
          <bodytube>
            <name>Booster tube</name><finish>normal</finish>
            <material type="bulk" density="680.0">Cardboard</material>
            <length>0.3</length><thickness>0.001</thickness><radius>0.033</radius>
            <subcomponents>
              {chute("Booster chute", 0.4, 0.03, "apogee")}
              <trapezoidfinset>
                <name>Booster fins</name><fincount>3</fincount>
                <axialoffset method="bottom">0.0</axialoffset>
                <material type="bulk" density="630.0">Plywood</material>
                <thickness>0.0025</thickness><crosssection>rounded</crosssection><cant>0.0</cant>
                <rootchord>0.11</rootchord><tipchord>0.055</tipchord>
                <sweeplength>0.06</sweeplength><height>0.08</height>
              </trapezoidfinset>
              <innertube>
                <name>Booster mount</name>
                <axialoffset method="bottom">0.0</axialoffset>
                <material type="bulk" density="680.0">Cardboard</material>
                <length>0.095</length><outerradius>0.0125</outerradius><thickness>0.0004</thickness>
                <radialposition>0.0</radialposition><radialdirection>0.0</radialdirection>
                {mount("automatic", 0.0, 3.0)}
              </innertube>
            </subcomponents>
          </bodytube>
        </subcomponents>
      </stage>
    </subcomponents>
  </rocket>
  <simulations/>
</openrocket>
"""


_folder = tempfile.TemporaryDirectory()


def design(**options):
    """Path of a two-stage design written for these options."""
    path = os.path.join(_folder.name, f"two_{abs(hash(repr(sorted(options.items()))))}.ork")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(two_stage_text(**options))
    return path


def two_stage(**options):
    rocket = load_rocket(design(**options))
    curves = resolve_motors(rocket.slots, load_library([CURVE], []), rocket.warnings)
    return Vehicle(rocket, curves)


def fly(vehicle, **extra):
    return run_study(vehicle, Settings(**{**QUIET, **extra}))


APOGEE, EJECTION = "<deployevent>apogee</deployevent>", "<deployevent>ejection</deployevent>"


def built(name, text):
    """The vehicle of a design given as text."""
    path = os.path.join(_folder.name, name + ".ork")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    rocket = load_rocket(path)
    return Vehicle(rocket, resolve_motors(rocket.slots, load_library([CURVE], []), rocket.warnings))


def three_stage_text():
    """two_stage_text with a stage between, which lights 0.5 s after the booster burns out; the
    sustainer waits for its ejection charge."""
    text = two_stage_text(ignition="automatic", separation="burnout")
    start = text.rindex("<stage>")
    end = text.index("</stage>", start) + len("</stage>")
    middle = text[start:end].replace("Booster", "Middle").replace(
        mount("automatic", 0.0, 3.0), mount("burnout", 0.5, 3.0))
    return text[:start] + middle + "\n      " + text[start:]


def with_second_motor(text, first, *second):
    """text with another motor, mount(*second), beside the one whose motor mount is `first`."""
    tube_end = first + "\n              </innertube>"
    assert tube_end in text
    return text.replace(tube_end, tube_end + f"""
              <innertube>
                <name>Second mount</name>
                <axialoffset method="bottom">0.0</axialoffset>
                <material type="bulk" density="680.0">Cardboard</material>
                <length>0.095</length><outerradius>0.0125</outerradius><thickness>0.0004</thickness>
                <radialposition>0.0</radialposition><radialdirection>0.0</radialdirection>
                {mount(*second)}
              </innertube>""")


def tearDownModule():
    _folder.cleanup()


class Reading(unittest.TestCase):
    def test_stages_are_numbered_from_the_top(self):
        rocket = load_rocket(design())
        self.assertEqual(rocket.n_stages, 2)
        self.assertEqual([(s.name, s.number) for s in rocket.stages], [("Sustainer", 0), ("Booster", 1)])
        self.assertEqual(rocket.stages[0].separation, "never")  # nothing above it to leave
        self.assertEqual((rocket.stages[1].separation, rocket.stages[1].separation_delay),
                         ("upperignition", 0.0))
        self.assertEqual([slot.stage for slot in rocket.slots], [0, 1])
        self.assertEqual([device.stage for device in rocket.recovery], [0, 1])
        self.assertEqual({segment.stage for segment in rocket.segments}, {0, 1})
        self.assertEqual(rocket.warnings, [])

    def test_a_single_stage_design_has_one_stage_and_no_separation(self):
        rocket = load_rocket(os.path.join(ROOT, "examples", "demo_cluster.ork"))
        self.assertEqual(rocket.n_stages, 1)
        self.assertEqual({slot.stage for slot in rocket.slots}, {0})

    def test_separation_for_one_motor_configuration_overrides_the_stage(self):
        override = (f'<separationconfiguration configid="{CONFIG}"><separationevent>burnout'
                    "</separationevent><separationdelay>0.25</separationdelay>"
                    "</separationconfiguration>")
        stage = load_rocket(design(override=override)).stages[1]
        self.assertEqual((stage.separation, stage.separation_delay), ("burnout", 0.25))
        other = override.replace(CONFIG, "someone-else")
        self.assertEqual(load_rocket(design(override=other)).stages[1].separation, "upperignition")

    def test_events_with_underscores_are_read(self):
        stage = load_rocket(design(separation="UPPER_IGNITION")).stages[1]
        self.assertEqual(stage.separation, "upperignition")

    def test_a_separation_it_cannot_fly_is_never_made(self):
        rocket = load_rocket(design(separation="teleport"))
        self.assertEqual(rocket.stages[1].separation, "never")
        self.assertTrue(any("teleport" in w for w in rocket.warnings))

    def test_upper_keeps_only_the_stages_above(self):
        rocket = load_rocket(design())
        top = rocket.upper(1)
        self.assertEqual((top.n_stages, len(top.slots), len(top.recovery)), (1, 1, 1))
        self.assertTrue(all(s.stage == 0 for s in top.segments + top.fins + top.mass_items))
        self.assertLess(top.length, rocket.length)
        self.assertEqual(rocket.upper(2).length, rocket.length)
        self.assertEqual(rocket.n_stages, 2)  # the whole rocket is left as it was


class Plan(unittest.TestCase):
    def kinds(self, **options):
        kind, delay = ignition_plan(two_stage(**options))
        return kind.tolist(), delay.tolist()

    def test_what_each_motor_waits_for(self):
        self.assertEqual(self.kinds(), ([BELOW_BURNOUT, PAD], [0.5, 0.0]))
        self.assertEqual(self.kinds(ignition="automatic", ignition_delay=0.0),
                         ([BELOW_EJECTION, PAD], [0.0, 0.0]))
        self.assertEqual(self.kinds(ignition="ejectioncharge", ignition_delay=1.0),
                         ([BELOW_EJECTION, PAD], [1.0, 0.0]))
        self.assertEqual(self.kinds(ignition="never")[0], [NEVER, PAD])

    def test_the_stage_on_the_pad_can_wait_for_its_own_burnout(self):
        # only the launch stage's motors are lit by "burnout" of the same stage's pad motors
        from clusterduck.flight import ignition_plan as plan
        vehicle = two_stage()
        vehicle.rocket.slots[1].ignition_event = "burnout"
        vehicle.rocket.slots[1].ignition_delay = 0.2
        kind, delay = plan(vehicle)
        self.assertEqual((kind[1], delay[1]), (OWN_BURNOUT, 0.2))

    def test_the_sustainer_lights_after_the_booster_burns_out(self):
        vehicle = two_stage()
        ignition, lit = nominal_ignition(vehicle)
        self.assertTrue(lit.all())
        self.assertEqual(ignition[1], 0.0)
        self.assertAlmostEqual(ignition[0], vehicle.burn_time[1] + 0.5, places=9)

    def test_after_the_ejection_charge_it_waits_for_the_delay_of_the_motor(self):
        vehicle = two_stage(ignition="automatic", ignition_delay=0.0)
        ignition, _ = nominal_ignition(vehicle)
        self.assertAlmostEqual(ignition[0], vehicle.burn_time[1] + 3.0, places=9)

    def test_a_motor_that_is_never_commanded_does_not_light(self):
        _, lit = nominal_ignition(two_stage(ignition="never"))
        self.assertEqual(lit.tolist(), [False, True])

    def separation(self, **options):
        vehicle = two_stage(**options)
        inputs = draw_inputs(vehicle, Settings(**{**QUIET, "runs": 1}))
        return inputs.separation[0, 1], vehicle

    def test_when_a_stage_leaves(self):
        when, vehicle = self.separation(separation="burnout", separation_delay=0.3)
        burn = vehicle.burn_time[1]
        self.assertAlmostEqual(when, burn + 0.3, places=9)
        self.assertAlmostEqual(self.separation(separation="ejection")[0], burn + 3.0, places=9)
        self.assertAlmostEqual(self.separation(separation="ignition")[0], 0.0, places=9)
        self.assertAlmostEqual(self.separation(separation="upperignition")[0], burn + 0.5, places=9)
        self.assertTrue(np.isnan(self.separation(separation="never")[0]))
        self.assertTrue(np.isnan(self.separation(separation="apogee")[0]))  # found in flight

    def test_the_first_stage_has_no_separation(self):
        vehicle = two_stage()
        inputs = draw_inputs(vehicle, Settings(**{**QUIET, "runs": 3}))
        self.assertTrue(np.isnan(inputs.separation[:, 0]).all())


class Mass(unittest.TestCase):
    def test_a_stack_is_its_top_stages_and_the_rest(self):
        vehicle = two_stage()
        full = np.ones((1, 2))  # all the propellant still in
        top = vehicle.stacks[0].mass_properties(full[:, :1])
        whole = vehicle.stacks[1].mass_properties(full)
        mass, x, _, _ = vehicle.part_properties(1, 0b11, full)
        self.assertGreater(float(mass[0]), 0.05)
        self.assertAlmostEqual(float(top[0][0] + mass[0]), float(whole[0][0]), places=9)
        self.assertAlmostEqual(float((top[0][0] * top[1][0] + mass[0] * x[0]) / whole[0][0]),
                               float(whole[1][0]), places=9)

    def test_burning_the_propellant_lightens_the_stage_that_leaves(self):
        vehicle = two_stage()
        full = float(vehicle.part_properties(1, 0b11, np.ones((1, 2)))[0][0])
        empty = float(vehicle.part_properties(1, 0b11, np.zeros((1, 2)))[0][0])
        self.assertLess(empty, full)

    def test_a_single_stage_vehicle_is_its_own_stack(self):
        from test_clusterduck import demo_vehicle
        vehicle = demo_vehicle()
        self.assertEqual(vehicle.n_stages, 1)
        self.assertIs(vehicle.stacks[0], vehicle)

    def test_the_stage_that_leaves_has_a_drag_area_of_its_own(self):
        vehicle = two_stage()
        self.assertGreater(vehicle.stream_cda(1, 0b11), 0.0)
        self.assertGreater(vehicle.tumble_cda(1, 0b11), vehicle.stream_cda(1, 0b11))

    def test_the_open_front_is_the_mouth_of_an_interstage_cone(self):
        # an interstage cone narrowing to 20 mm leaves a smaller flat front than the open
        # 33 mm tube: the drag of the front is taken at the fore end of the foremost segment
        cone = """<transition>
            <name>Interstage</name><finish>normal</finish>
            <material type="bulk" density="1050.0">Polystyrene</material>
            <length>0.04</length><thickness>0.0016</thickness><shape>conical</shape>
            <foreradius>0.02</foreradius><aftradius>0.033</aftradius>
          </transition>
          <bodytube>
            <name>Booster tube</name>"""
        text = two_stage_text().replace("<bodytube>\n            <name>Booster tube</name>", cone, 1)
        self.assertIn("Interstage", text)
        path = os.path.join(_folder.name, "two_cone.ork")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        rocket = load_rocket(path)
        coned = Vehicle(rocket, resolve_motors(rocket.slots, load_library([CURVE], []),
                                               rocket.warnings))
        open_tube = two_stage()
        shrink = FRONT_FACE_CD * np.pi * (0.033**2 - 0.02**2)
        self.assertLess(coned.stream_cda(1, 0b11), open_tube.stream_cda(1, 0b11) - 0.5 * shrink)


class Flying(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vehicle = two_stage()
        cls.burn = cls.vehicle.burn_time[1]

    def metrics(self, vehicle=None, **extra):
        return fly(vehicle or self.vehicle, **{"runs": 1, **extra}).metrics

    def test_it_separates_when_the_sustainer_lights(self):
        m = self.metrics()
        self.assertAlmostEqual(float(m["sep_time_1"][0]), self.burn + 0.5, delta=0.02)
        self.assertAlmostEqual(float(m["airstart_altitude"][0]), float(m["sep_altitude_1"][0]), delta=0.5)
        self.assertEqual(float(m["airstart_not_lit"][0]), 0.0)
        self.assertEqual(float(m["airstart_held"][0]), 0.0)

    def test_a_lit_sustainer_flies_far_higher_than_a_dark_one(self):
        lit = float(self.metrics()["apogee"][0])
        dark = float(self.metrics(two_stage(ignition="never"))["apogee"][0])
        self.assertGreater(lit, 2 * dark)

    def test_automatic_waits_for_the_ejection_charge_below(self):
        m = self.metrics(two_stage(ignition="automatic", ignition_delay=0.0))
        self.assertAlmostEqual(float(m["sep_time_1"][0]), self.burn + 3.0, delta=0.02)

    def test_separation_after_burnout_and_its_delay(self):
        m = self.metrics(two_stage(separation="burnout", separation_delay=0.3))
        self.assertAlmostEqual(float(m["sep_time_1"][0]), self.burn + 0.3, delta=0.02)

    def test_air_start_scatter_moves_only_the_sustainer(self):
        m = self.metrics(runs=60, airstart_sigma=0.2, seed=2)
        sep = m["sep_time_1"]
        self.assertAlmostEqual(float(sep[0]), self.burn + 0.5, delta=0.02)  # the nominal run
        self.assertTrue(0.12 < np.std(sep[1:]) < 0.3, np.std(sep[1:]))
        self.assertAlmostEqual(float(np.mean(sep[1:])), self.burn + 0.5, delta=0.1)

    def test_the_pad_scatter_is_the_default_for_an_air_start(self):
        same = self.metrics(runs=40, ignition_sigma=0.1, seed=5)
        again = self.metrics(runs=40, ignition_sigma=0.1, airstart_sigma=0.1, seed=5)
        np.testing.assert_allclose(same["sep_time_1"], again["sep_time_1"])
        less = self.metrics(runs=40, ignition_sigma=0.1, airstart_sigma=0.0, seed=5)
        self.assertLess(np.std(less["sep_time_1"][1:]), np.std(same["sep_time_1"][1:]))

    def test_separation_delay_scatter(self):
        vehicle = two_stage(separation="burnout", separation_delay=0.3)
        m = self.metrics(vehicle, runs=60, separation_sigma=0.1, seed=3)
        sep = m["sep_time_1"]
        self.assertAlmostEqual(float(sep[0]), self.burn + 0.3, delta=0.02)
        self.assertTrue(0.05 < np.std(sep[1:]) < 0.15, np.std(sep[1:]))

    def test_an_air_start_that_fails_leaves_the_stages_together(self):
        m = self.metrics(runs=3, airstart_fail=1.0)
        self.assertEqual(m["airstart_not_lit"].tolist(), [0.0, 1.0, 1.0, 1.0])  # run 0 is nominal
        self.assertTrue(np.isfinite(m["sep_time_1"][0]))
        self.assertTrue(np.isnan(m["sep_time_1"][1:]).all())  # nothing to separate for
        dark = float(self.metrics(two_stage(ignition="never"))["apogee"][0])
        np.testing.assert_allclose(m["apogee"][1:], dark, atol=0.5)
        self.assertGreater(m["apogee"][0], 2 * dark)

    def test_the_pad_chance_of_failing_is_not_the_air_start_chance(self):
        m = self.metrics(runs=20, fail_prob=0.0, airstart_fail=0.5, seed=4)
        failed = m["airstart_not_lit"]
        self.assertTrue(0 < failed.sum() < 20)
        self.assertTrue(np.all(m["apogee"][failed == 0] > 2 * m["apogee"][failed == 1].max()))

    def test_a_tilted_rocket_is_not_lit(self):
        held = self.metrics(runs=2, rail_angle=10.0, airstart_max_tilt=1.0)
        free = self.metrics(runs=2, rail_angle=10.0, airstart_max_tilt=45.0)
        self.assertEqual(held["airstart_held"].tolist(), [1.0] * 3)  # and the nominal run
        self.assertTrue(np.isnan(held["sep_time_1"]).all())
        self.assertTrue((held["airstart_tilt"] > 1.0).all())
        self.assertEqual(free["airstart_held"].tolist(), [0.0] * 3)
        self.assertTrue(np.isfinite(free["sep_time_1"]).all())
        self.assertGreater(free["apogee"][0], 2 * held["apogee"][0])

    def test_no_limit_means_no_lockout(self):
        m = self.metrics(runs=2, rail_angle=10.0, airstart_max_tilt=0.0)
        self.assertEqual(m["airstart_held"].tolist(), [0.0] * 3)

    def test_the_booster_comes_down_on_its_own(self):
        m = self.metrics(runs=2, descent=True, wind=4.0)
        self.assertTrue(np.isfinite(m["drop_distance_1"]).all())
        self.assertGreater(m["drop_distance_1"][0], 10.0)  # blown across the ground
        self.assertGreater(float(m["drop_apogee_1"][0]), float(m["sep_altitude_1"][0]))
        self.assertTrue(np.isfinite(m["landing_distance"]).all())  # and so does the sustainer

    def test_the_booster_lands_at_the_speed_its_parachute_allows(self):
        m = self.metrics(descent=True)
        mass = float(self.vehicle.part_properties(1, 0b11, np.zeros((1, 2)))[0][0])
        density = float(atmosphere(np.array([0.0]))[0][0])
        cda = 0.8 * np.pi * 0.2**2
        expected = np.sqrt(2 * mass * G0 / (density * cda))
        self.assertAlmostEqual(float(m["drop_rate_1"][0]), expected, delta=0.06 * expected)

    def test_each_body_is_timed_under_its_own_parachute(self):
        m = self.metrics(descent=True)
        booster, sustainer = float(m["descent_rate_2"][0]), float(m["descent_rate_1"][0])
        self.assertAlmostEqual(booster, float(m["drop_rate_1"][0]), delta=0.2)
        self.assertAlmostEqual(sustainer, float(m["landing_rate"][0]), delta=0.2)
        self.assertGreater(abs(booster - sustainer), 0.0)
        # not the speed the other body was falling at when its own parachute opened
        self.assertGreater(booster, 1.0)

    def test_a_stage_that_leaves_is_flown_only_when_the_descent_is(self):
        m = self.metrics(descent=False)
        self.assertNotIn("drop_distance_1", m)
        self.assertTrue(np.isfinite(m["sep_time_1"]).all())

    def test_nothing_changes_when_a_design_has_one_stage(self):
        from test_clusterduck import demo_vehicle
        m = fly(demo_vehicle(), runs=2).metrics
        self.assertFalse([k for k in m if k.startswith(("sep_", "drop_", "airstart_"))])


class HeldCharges(unittest.TestCase):
    """A motor the tilt limit holds off never lights, so its ejection charge never fires."""

    def flown(self, vehicle, **extra):
        """The nominal run and one more, tilted so that an air-start is held off."""
        s = Settings(**{**QUIET, "runs": 1, "rail_angle": 12.0, "airstart_max_tilt": 5.0,
                        "descent": True, **extra})
        batch = make_batch(vehicle, s, draw_inputs(vehicle, s), np.arange(2))
        return batch, batch.run()[2]

    def test_a_held_motor_fires_no_ejection_charge(self):
        # the sustainer's parachute waits for its motor's charge; the booster stays on, and its
        # own parachute opens at apogee as before
        batch, info = self.flown(built("held", two_stage_text().replace(APOGEE, EJECTION, 1)))
        self.assertEqual(info["held"].tolist(), [1.0, 1.0])
        self.assertTrue(np.isinf(batch.charge_stage[:, 0]).all())
        self.assertTrue(np.isinf(batch.deploy_due[:, 0]).all())
        self.assertTrue(np.isnan(info["eject_time"]).all())
        self.assertEqual(info["eject_motor"].tolist(), [0.0, 0.0])
        self.assertTrue(np.isnan(info["eject_vz"]).all())
        self.assertTrue(np.isnan(info["deploy_time"][:, 0]).all())
        self.assertTrue(np.isfinite(info["deploy_time"][:, 1]).all())
        # once the booster has left, the sustainer has nothing to come down under
        vehicle = built("held_apart",
                        two_stage_text(separation="burnout").replace(APOGEE, EJECTION))
        _, info = self.flown(vehicle)
        self.assertEqual(info["landing"].tolist(), [2, 2])  # landed without recovery
        # the booster's motor did light: its charge fires as before, 3 s after burnout
        np.testing.assert_allclose(info["deploy_time"][:, 1], vehicle.burn_time[1] + 3.001,
                                   atol=0.002)

    def test_a_motor_that_waits_for_a_held_one_fires_none_either(self):
        batch, info = self.flown(built("held_chain", three_stage_text().replace(APOGEE, EJECTION)))
        self.assertEqual(info["held"].tolist(), [2.0, 2.0])
        self.assertTrue(np.isinf(batch.charge_stage[:, :2]).all())
        self.assertTrue(np.isinf(batch.deploy_due[:, :2]).all())
        self.assertTrue(np.isnan(info["eject_time"]).all())
        self.assertTrue(np.isnan(info["deploy_time"][:, :2]).all())
        self.assertTrue(np.isfinite(info["deploy_time"][:, 2]).all())  # the booster's

    def test_the_other_motors_of_the_stage_still_fire_theirs(self):
        # a second sustainer motor, due 1.5 s later and with a 1 s delay, would fire first
        vehicle = built("held_one", with_second_motor(
            two_stage_text(separation="burnout").replace(APOGEE, EJECTION, 1),
            mount("burnout", 0.5, 5.0), "burnout", 2.0, 1.0))
        _, free = self.flown(vehicle, airstart_max_tilt=0.0)
        between = float(free["ignite_tilt"][0, :2].mean())  # holds only the later one
        batch, info = self.flown(vehicle, airstart_max_tilt=between)
        self.assertEqual(info["held"].tolist(), [1.0, 1.0])
        np.testing.assert_allclose(info["eject_time"], batch.ends[:, 0] + 5.0)
        self.assertEqual(info["eject_motor"].tolist(), [1.0, 1.0])
        np.testing.assert_allclose(info["deploy_time"][:, 0], info["eject_time"] + 0.001,
                                   atol=0.0011)

    def test_a_stage_that_has_left_opens_nothing_for_a_motor_held_later(self):
        # the booster's first motor is plugged; its second is due after the booster has left
        plugged = mount("automatic", 0.0, "none")
        text = two_stage_text(separation="ignition", separation_delay=2.0)
        text = text.replace(APOGEE, EJECTION).replace(mount("automatic", 0.0, 3.0), plugged)
        vehicle = built("held_left", with_second_motor(text, plugged, "burnout", 2.0, 1.0))
        _, free = self.flown(vehicle, airstart_max_tilt=0.0)
        self.assertTrue(np.isfinite(free["deploy_time"][:, 1]).all())
        batch, info = self.flown(vehicle)
        self.assertTrue((info["sep_time"][:, 0] < batch.ignition[:, 2]).all())
        self.assertTrue(np.isnan(info["deploy_time"][:, 1]).all())


class Reporting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vehicle = two_stage()
        cls.study = fly(cls.vehicle, runs=8, seed=6, descent=True, wind=3.0, airstart_fail=0.3,
                        separation_sigma=0.05)

    def test_the_report_has_a_staging_section_and_the_booster_on_the_landing_map(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write_report(folder, self.vehicle, self.study)
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn("Staging and air-starts", text)
            self.assertIn("Booster separates", text)
            self.assertIn("Air-started motors that all lit", text)
            self.assertIn("separation delay scatter", text)
            self.assertIn("Booster Chute".replace("Chute", "chute"), text)
            with open(os.path.join(folder, "runs.csv"), encoding="utf-8") as handle:
                header = handle.readline()
            for column in ("sep_time_1", "airstart_tilt", "drop_distance_1", "descent_rate_2"):
                self.assertIn(column, header)

    def test_a_single_stage_report_has_no_staging_section(self):
        from test_clusterduck import demo_vehicle
        vehicle = demo_vehicle()
        study = fly(vehicle, runs=4)
        with tempfile.TemporaryDirectory() as folder:
            with open(write_report(folder, vehicle, study), encoding="utf-8") as handle:
                self.assertNotIn("Staging and air-starts", handle.read())


class OnTheCommandLine(unittest.TestCase):
    def parse(self, *options):
        parser = cli.build_parser()
        args = parser.parse_args([design(), *options])
        cli.validate(parser, args)
        return args

    def test_the_options_become_settings(self):
        args = self.parse("--airstart-sigma", "100", "--airstart-fail", "10",
                          "--airstart-max-tilt", "25", "--separation-sigma", "30")
        rocket, _ = cli.load_vehicle(args)
        s = cli.make_settings(args, rocket)
        self.assertAlmostEqual(s.airstart_sigma, 0.1)
        self.assertAlmostEqual(s.airstart_fail, 0.1)
        self.assertEqual(s.airstart_max_tilt, 25.0)
        self.assertAlmostEqual(s.separation_sigma, 0.03)

    def test_left_out_they_follow_the_pad(self):
        args = self.parse()
        rocket, _ = cli.load_vehicle(args)
        s = cli.make_settings(args, rocket)
        self.assertIsNone(s.airstart_sigma)
        self.assertIsNone(s.airstart_fail)
        self.assertEqual((s.airstart_max_tilt, s.separation_sigma), (0.0, 0.0))

    def test_values_that_make_no_sense_are_refused(self):
        for options in (("--airstart-fail", "150"), ("--airstart-fail", "-1"),
                        ("--airstart-sigma", "-5"), ("--airstart-max-tilt", "200"),
                        ("--separation-sigma", "-1")):
            with self.subTest(options=options), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    self.parse(*options)

    def test_the_stages_are_listed_with_the_rocket(self):
        args = self.parse()
        _, vehicle = cli.load_vehicle(args)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.show_rocket(vehicle)
        text = out.getvalue()
        self.assertIn("Stages", text)
        self.assertIn("Booster  separates at upperignition", text)


if __name__ == "__main__":
    unittest.main()
