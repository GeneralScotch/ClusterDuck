"""The flames and smoke of High quality, worked out from the exhaust's physics (plume.py), and the
wind an animation keeps for them. No window is opened.  Run with:  python -m unittest discover
tests"""

import math
import os
import sys
import tempfile
import time
import unittest
from dataclasses import replace

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clusterduck import animation, plume, scene  # noqa: E402
from test_animation import flown, studied  # noqa: E402
from test_staging import two_stage_text  # noqa: E402

_folder = tempfile.TemporaryDirectory()
_made = None


def tearDownModule():
    _folder.cleanup()


def two_stages():
    """A two stage flight in a 3 m/s wind, its vehicle, and the scene of each kind, made once."""
    global _made
    if _made is None:
        path = os.path.join(_folder.name, "plume.ork")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(two_stage_text())
        _, saved = studied(path, runs=3, seed=5, wind=3.0)
        flight = flown(saved)
        vehicle = saved.vehicle()
        _made = (flight, vehicle, scene.Scene(flight, vehicle),
                 scene.Scene(flight, vehicle, physics=True))
    return _made


def when(flight, kind, stage=None):
    return [e["t"] for e in flight.events
            if e["kind"] == kind and (stage is None or e.get("stage") == stage)]


def puffs_at(exhaust, playback, time):
    poses = [playback.pose(k, time) for k in playback.bodies if playback.exists(k, time)]
    return exhaust.frame(time, poses).puffs


class Propellants(unittest.TestCase):
    def test_the_name_gives_the_propellant_away(self):
        for name, family in (("I200W", "white"), ("H128W-M", "white"), ("K365-WW", "white"),
                             ("K1100T", "blue"), ("HP-I500T", "blue"), ("G80T-7", "blue"),
                             ("J350J-14A", "black smoke"), ("L1000SS", "black smoke"),
                             ("C6-5", "black powder"), ("1/2A6-2", "black powder"),
                             ("A10-3T", "black powder"), ("D12", "black powder"),
                             ("784J425-16A", "composite"), ("Mystery", "composite")):
            self.assertEqual(plume.propellant(name).name, family, name)


class Wind(unittest.TestCase):
    def setUp(self):
        self.flight = two_stages()[0]

    def test_a_new_animation_keeps_the_wind_of_its_run(self):
        f = self.flight
        self.assertEqual(f.wind.shape, (len(f.wind_t), len(animation.WIND_HEIGHTS), 2))
        self.assertAlmostEqual(float(f.wind_t[0]), float(f.t[0]), delta=0.05)
        self.assertTrue(np.all(np.diff(f.wind_t) >= animation.WIND_STEP - 1e-6))
        speed = np.hypot(f.wind[..., 0], f.wind[..., 1])
        self.assertAlmostEqual(float(speed.mean()), 3.0, delta=1.0)

    def test_it_is_read_back_and_older_animations_still_load(self):
        path = os.path.join(_folder.name, animation.FILE)
        self.flight.save(path, "token")
        again = animation.Animation.load(path, "token")
        np.testing.assert_allclose(again.wind, self.flight.wind)
        older = replace(self.flight, wind_t=None, wind_z=None, wind=None)
        older.save(path, "token")
        with np.load(path) as stored:
            self.assertNotIn("wind", stored.files)
        again = animation.Animation.load(path, "token")
        self.assertIsNone(again.wind)
        exhaust = plume.Exhaust(again, two_stages()[2].playback)  # no wind: no drift
        self.assertTrue(exhaust.calm)


class Smoke(unittest.TestCase):
    def setUp(self):
        self.flight, _, _, self.rich = two_stages()
        self.exhaust, self.playback = self.rich.exhaust, self.rich.playback
        self.out = max(when(self.flight, "burnout"))

    def test_it_drifts_downwind(self):
        calm = plume.Exhaust(replace(self.flight, wind=self.flight.wind * 0), self.playback)
        moment = self.out + 10.0
        windy = puffs_at(self.exhaust, self.playback, moment)[0]
        still = puffs_at(calm, self.playback, moment)[0]
        # the wind blows towards the east at 3 m/s; the puffs are some seconds old
        shift = windy[:, 0].mean() - still[:, 0].mean()
        self.assertGreater(shift, 3.0 * 8.0)
        self.assertLess(shift, 3.0 * (moment + 2.0))
        self.assertLess(abs(windy[:, 1].mean() - still[:, 1].mean()), 0.2 * shift)

    def test_it_never_goes_into_the_ground(self):
        for moment in np.linspace(self.playback.start, self.out + 30.0, 40):
            centres, sizes = puffs_at(self.exhaust, self.playback, moment)[:2]
            radius = sizes / (2 * plume.DRAWN)
            self.assertTrue(np.all(centres[:, 2] >= plume.ON_GROUND * radius - 1e-6), moment)

    def test_the_jet_spreads_it_across_the_ground_at_lift_off(self):
        leaves = when(self.flight, "rail")[0]
        centres, sizes = puffs_at(self.exhaust, self.playback, leaves)[:2]
        low = centres[centres[:, 2] < 2.0]
        self.assertGreater(len(low), 5)
        across = np.hypot(low[:, 0], low[:, 1]).max()
        self.assertGreater(across, 0.5)
        self.assertLess(across, 15.0)  # pushed only while the rocket is there to push it

    def test_it_thins_as_it_spreads_and_keeps_its_smoke_till_then(self):
        def shade(moment):
            """The smoke drawn, as the shade it gives, and as much as was laid by then."""
            centres, sizes, opacities = puffs_at(self.exhaust, self.playback, moment)[:3]
            radius = sizes / (2 * plume.DRAWN)
            drawn = -np.log1p(-opacities) * np.pi * radius ** 2
            laid = self.exhaust.shade[(self.exhaust.t0 <= moment)
                                      & (self.exhaust.end > moment)].sum()
            return drawn.sum(), laid, opacities

        early, early_laid, early_opacity = shade(self.out + 3.0)
        late, late_laid, late_opacity = shade(self.out + 25.0)
        self.assertAlmostEqual(early / early_laid, 1.0, delta=0.15)
        self.assertGreater(late / late_laid, 0.6)
        self.assertLess(np.median(late_opacity), np.median(early_opacity))

    def test_delay_smoke_trails_from_burnout_until_the_ejection_charge(self):
        laid = self.exhaust.t0[self.exhaust.flame == 0]
        # the sustainer's, from its burnout until its charge fires
        charge = when(self.flight, "charge", stage=0)[0]
        burnout = when(self.flight, "burnout", stage=0)[0]
        own = (laid >= burnout - 0.1) & (laid <= charge + 1e-6)
        self.assertGreater(own.sum(), 10)
        # the booster's, from its burnout only until it separates: its charge fires after that
        booster_out = when(self.flight, "burnout", stage=1)[0]
        gone = when(self.flight, "separation")[0]
        self.assertGreater(when(self.flight, "charge", stage=1)[0], gone)
        booster = (laid >= booster_out - 0.1) & (laid <= gone + 0.1)
        self.assertTrue(np.all(own | booster))


class Flames(unittest.TestCase):
    def setUp(self):
        self.flight, _, self.plain, self.rich = two_stages()
        self.exhaust = self.rich.exhaust
        self.pose = self.rich.playback.pose(0, 0.2)

    def flame(self, force, velocity, pose=None):
        """The flame of motor 1 at this thrust, flying at this velocity."""
        return self.exhaust._flames(replace(pose or self.pose, thrust={0: force}), 0.2,
                                    np.asarray(velocity, float))

    @staticmethod
    def tip(flame):
        return flame.vertices[(plume.RINGS - 1) * (plume.AROUND + 1)]

    def test_it_bends_with_the_air_flowing_across_it(self):
        up = np.array([0.0, 0.0, 30.0])
        straight = self.flame(20.0, up)
        across = self.flame(20.0, up + (-40.0, 0.0, 0.0))
        nozzle = straight.vertices[0:plume.AROUND].mean(axis=0)
        self.assertLess(abs(self.tip(straight)[0] - nozzle[0]), 0.2 * straight.length[0])
        # flying west, so the air goes past towards the east and takes the flame with it
        self.assertGreater(self.tip(across)[0] - nozzle[0], 0.2 * across.length[0])

    def test_it_is_longer_and_wider_where_the_air_is_thin(self):
        low = self.flame(20.0, np.zeros(3))
        high = self.flame(20.0, np.zeros(3),
                          replace(self.pose, origin=self.pose.origin + (0, 0, 9000.0)))
        self.assertGreater(high.length[0], 1.3 * low.length[0])
        width = [np.ptp(f.vertices[:, :2], axis=0).max() for f in (low, high)]
        self.assertGreater(width[1], 1.3 * width[0])

    def test_it_is_dimmer_and_redder_as_the_motor_burns_out(self):
        usual = self.exhaust.usual[0]
        full, dying = self.flame(usual, np.zeros(3)), self.flame(0.1 * usual, np.zeros(3))
        self.assertLess(dying.bright[0], 0.6 * full.bright[0])
        self.assertLess(dying.length[0], full.length[0])
        ratio = [f.colours[:, 1].astype(float).sum() / f.colours[:, 0].astype(float).sum()
                 for f in (full, dying)]
        self.assertLess(ratio[1], ratio[0])

    def test_a_cluster_has_a_flame_for_each_burning_motor(self):
        made = self.exhaust._flames(replace(self.pose, thrust={0: 10.0, 1: 12.0}), 0.2)
        self.assertEqual(len(made.length), 2)
        self.assertEqual(len(made.vertices), 2 * len(plume.LAYERS) * plume.RINGS
                         * (plume.AROUND + 1))
        self.assertLess(int(made.triangles.max()), len(made.vertices))

    def test_high_quality_draws_glowing_flames_that_light_their_surroundings(self):
        burning = 0.5 * (when(self.flight, "rail")[0] + when(self.flight, "burnout")[0])
        rich, plain = self.rich.draw(burning), self.plain.draw(burning)
        self.assertTrue(rich.additive and rich.lights and rich.glows)
        self.assertEqual(len(rich.puffs), 6)
        self.assertFalse(plain.additive or plain.lights or plain.decals)
        self.assertEqual(len(plain.puffs), 3)
        point, colour, reach = rich.lights[0]
        self.assertTrue(np.all(np.asarray(colour) >= 0) and reach > 0)

    def test_the_switch_leaves_out_flames_smoke_and_their_light(self):
        burning = 0.5 * (when(self.flight, "rail")[0] + when(self.flight, "burnout")[0])
        off = self.rich.draw(burning, effects=False)
        self.assertFalse(off.glows or off.lights or off.decals or len(off.puffs[0]))
        on = self.rich.draw(burning)
        self.assertEqual(len(off.solids), len(on.solids))
        self.assertEqual(len(off.lines), len(on.lines))

    def test_a_frame_is_quick(self):
        times = np.linspace(self.rich.playback.start, self.rich.playback.end, 60)
        started = time.perf_counter()
        for moment in times:
            self.rich.draw(moment)
        each = (time.perf_counter() - started) / len(times)
        self.assertLess(each, 0.05)


if __name__ == "__main__":
    unittest.main()
