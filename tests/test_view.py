"""What the animation shows: the playback of a saved flight, the cameras, the information bar and
the map.  No window is opened and nothing is downloaded.  Run with:  python -m unittest discover
tests"""

import io
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from clusterduck import animation, hud, scene, siteimage, terrain  # noqa: E402
from clusterduck.weatherdata import OPENROCKET_DEFAULT_SITE, PADS, SITES  # noqa: E402
from test_animation import flown, studied  # noqa: E402
from test_staging import two_stage_text  # noqa: E402

_folder = tempfile.TemporaryDirectory()
_made = None


def tearDownModule():
    _folder.cleanup()


def two_stages():
    """A two stage flight and what is needed to draw it, worked out once."""
    global _made
    if _made is None:
        path = os.path.join(_folder.name, "view.ork")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(two_stage_text())
        _, saved = studied(path, runs=3, seed=5, wind=3.0)
        flight = flown(saved)
        _made = flight, scene.Scene(flight, saved.vehicle())
    return _made


def left(flight):
    """When the booster leaves."""
    return next(e["t"] for e in flight.events if e["kind"] == "separation")


class Playing(unittest.TestCase):
    def setUp(self):
        self.flight, self.scene = two_stages()
        self.playback = self.scene.playback

    def test_the_rocket_stands_on_the_pad(self):
        pose = self.playback.pose(0, self.playback.start)
        lowest = min((pose.origin + self.scene.meshes[s].vertices @ pose.attitude.T)[:, 2].min()
                     for s in pose.members)
        self.assertAlmostEqual(float(lowest), 0.0, delta=0.05)

    def test_a_stage_has_a_camera_of_its_own_once_it_leaves(self):
        gone = left(self.flight)
        self.assertEqual(self.playback.bodies, [0, 1])
        self.assertFalse(self.playback.exists(1, gone - 0.1))
        self.assertTrue(self.playback.exists(1, gone + 0.1))
        self.assertEqual(self.playback.pose(0, gone - 0.1).members, [0, 1])
        self.assertEqual(self.playback.pose(0, gone + 0.1).members, [0])
        for time, body in ((gone - 0.1, 0), (gone + 3.0, 1)):
            camera = self.scene.camera(scene.View(body=1), time)
            np.testing.assert_allclose(camera.target[:2], self.playback.pose(body, time).centre[:2],
                                       atol=2.0)

    def test_every_moment_can_be_drawn_from_every_camera(self):
        for time in np.linspace(self.playback.start, self.playback.end, 25):
            for mode in ("follow", "pad", "overview"):
                camera = self.scene.camera(scene.View(mode=mode), time)
                self.assertTrue(np.isfinite(camera.eye).all() and np.isfinite(camera.target).all())
                self.assertGreater(camera.eye[2], 0.0)
                self.assertLess(camera.near, camera.far)
            drawing = self.scene.draw(time)
            for _, matrix in drawing.solids + drawing.glows:
                self.assertTrue(np.isfinite(matrix).all())
        self.assertIn("Rocket", [name for _, name, _ in self.scene.draw(0.2).labels])

    def test_each_switch_leaves_out_only_its_own(self):
        time = 0.5  # climbing, with the booster burning
        full = self.scene.draw(time)
        self.assertTrue(full.glows and len(full.puffs[0]) and full.lines and full.labels)
        without = self.scene.draw(time, trails=False)
        self.assertLess(len(without.lines), len(full.lines))
        self.assertEqual((len(without.glows), len(without.labels)),
                         (len(full.glows), len(full.labels)))
        without = self.scene.draw(time, effects=False)
        self.assertEqual((without.glows, len(without.puffs[0])), ([], 0))
        self.assertEqual((len(without.lines), len(without.labels)),
                         (len(full.lines), len(full.labels)))
        without = self.scene.draw(time, labels=False)
        self.assertEqual(without.labels, [])
        self.assertEqual((len(without.glows), len(without.lines)),
                         (len(full.glows), len(full.lines)))

    def test_events_can_be_stepped_through_both_ways(self):
        times = [e["t"] for e in self.flight.events if e["t"] > self.playback.start]
        at, seen = self.playback.start, []
        while at < self.playback.end:
            at = self.playback.next_event(at)
            seen.append(at)
        self.assertLessEqual(set(seen) - {self.playback.end}, set(times))
        self.assertEqual(seen, sorted(seen))
        self.assertLess(self.playback.previous_event(self.playback.end), self.playback.end)
        self.assertEqual(self.playback.previous_event(self.playback.start), self.playback.start)


class InformationBar(unittest.TestCase):
    def setUp(self):
        self.flight, self.scene = two_stages()
        self.bar = hud.Bar(self.scene)

    def test_each_body_has_its_own_story_on_the_timeline(self):
        rocket = [name for _, name, _ in hud.timeline(self.flight, 0, 0.0)]
        for name in ("LIFTOFF", "STAGE SEP", "APOGEE", "LANDING"):
            self.assertIn(name, rocket)
        booster = [name for _, name, _ in hud.timeline(self.flight, 1, left(self.flight))]
        self.assertIn("LIFTOFF", booster)
        self.assertIn("LANDING", booster)
        self.assertNotIn("APOGEE", booster)  # the rocket's, after the booster left

    def test_the_motors_shown_are_those_at_the_bottom_or_burning_above(self):
        meta = self.flight.meta
        booster = [m for m, motor in enumerate(meta["motors"]) if motor["stage"] == 1]
        sustainer = [m for m, motor in enumerate(meta["motors"]) if motor["stage"] == 0]
        self.assertEqual(hud.shown_motors(meta, [0, 1], set()), booster)
        self.assertEqual(hud.shown_motors(meta, [0, 1], set(sustainer)), sustainer)
        self.assertEqual(hud.shown_motors(meta, [0], set()), sustainer)

    def test_a_side_booster_is_level_with_what_carries_it(self):
        stages = [{"parent": None, "booster": False}, {"parent": 0, "booster": False},
                  {"parent": 1, "booster": True}]
        self.assertEqual([hud.depth(stages, s) for s in range(3)], [0, 1, 1])

    def test_it_is_a_picture_the_width_of_the_view(self):
        for width in (1200, 900, 420):
            size = hud.fit(width)
            picture = self.bar.draw(width, size, 1.0, 0, 45.0)
            self.assertEqual((picture.mode, picture.size),
                             ("RGBA", (width, int(round(hud.HEIGHT * size)))))
        self.assertEqual(hud.fit(1200), 1.0)
        self.assertLess(hud.fit(420), 0.6)
        self.assertEqual(hud.fit(2400, 1.5), 1.5)  # a screen scaled to 150 %
        # a booster that has not left yet shows the rocket it is part of
        before = self.bar.draw(900, 1.0, 0.5, 1, 0.0)
        self.assertEqual(before.tobytes(), self.bar.draw(900, 1.0, 0.5, 0, 0.0).tobytes())

    def test_a_long_design_name_is_cut_before_the_rest(self):
        font = hud._font(12)
        words = ["A design with a very long name indeed", "Sustainer", "Coasting"]
        room = font.getlength("A DESIGN WI…   ·   SUSTAINER   ·   COASTING")
        said = hud.fitted(words, font, room)
        self.assertIn("…", said)
        self.assertTrue(said.endswith("SUSTAINER   ·   COASTING"), said)
        self.assertLessEqual(font.getlength(said), room)
        self.assertEqual(hud.fitted(words, font, 10), "COASTING")

    def test_the_logo_is_see_through(self):
        logo = hud.logo()
        alpha = np.asarray(logo)[..., 3]
        self.assertTrue(0 < alpha.max() < 255)
        self.assertEqual(logo.size, (hud.LOGO_SIZE, hud.LOGO_SIZE))


def tiles(url):
    """Made-up map tiles: hills that rise and fall, and a picture of one green."""
    parts = url.split("/")
    if "terrarium" in url:
        x, y = int(parts[-2]), int(parts[-1].split(".")[0])
        across = x * 256 + np.arange(256)
        down = y * 256 + np.arange(256)
        metres = 300 + 100 * np.sin(across[None, :] / 97) + 50 * np.cos(down[:, None] / 131)
        value = np.round((metres + 32768) * 256).astype(np.int64)
        image = Image.fromarray(np.stack([value >> 16, value >> 8 & 255, value & 255],
                                         -1).astype(np.uint8))
    else:
        image = Image.new("RGB", (256, 256), (90, 110, 70))
    packed = io.BytesIO()
    image.save(packed, "PNG")
    return packed.getvalue()


class Maps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.land = terrain.fetch((52.0, -1.0), 1500.0, get=tiles)

    def test_a_site_that_was_never_set_has_no_map(self):
        for site in (None, (None, None), list(OPENROCKET_DEFAULT_SITE), (0.0, 0.0), (89.0, 3.0)):
            self.assertIsNone(terrain.real_site(site), site)
        self.assertEqual(terrain.real_site([52.0, -1.0]), (52.0, -1.0))
        self.assertEqual(terrain.real_site(SITES["sara"][1:]), PADS["sara"])

    def test_a_club_picture_from_the_wayback_archive_sets_the_imagery_around_it(self):
        release, credit = siteimage.wayback(PADS["mach"])  # today's has cloud over the field
        self.assertIn("Wayback", credit)
        self.assertIsNone(siteimage.wayback(PADS["sara"]))  # today's imagery
        self.assertIsNone(siteimage.wayback((52.0, -1.0)))  # no club
        # mach reaching past its club picture, so every picture is downloaded; sara within it
        for site, half, archived in ((PADS["mach"], 3000.0, True), (PADS["sara"], 1500.0, False)):
            asked = []
            land = terrain.fetch(site, half, get=lambda url: asked.append(url) or tiles(url))
            pictures = [url for url in asked if "terrarium" not in url]
            self.assertTrue(pictures)
            self.assertEqual(all(f"/tile/{release}/" in url for url in pictures), archived, site)
            self.assertEqual(credit in land.credit, archived, site)

    def test_the_square_takes_in_the_flight(self):
        flight = SimpleNamespace(pos=np.array([[0.0, 0.0, 0.0], [2000.0, -100.0, 900.0]]),
                                 drop_pos=np.full((1, 2, 3), np.nan))
        self.assertGreaterEqual(terrain.needed_half(flight), 2000.0)
        flight.pos = flight.pos * 0.0
        self.assertEqual(terrain.needed_half(flight), terrain.SMALLEST)
        flight.pos = flight.pos + 1e5
        self.assertEqual(terrain.needed_half(flight), terrain.LARGEST)

    def test_it_is_fetched_saved_and_read_back(self):
        land = self.land
        self.assertEqual(land.heights.shape, (terrain.CELLS + 1,) * 2)
        self.assertEqual(land.wide.shape, (terrain.WIDE_CELLS + 1,) * 2)
        self.assertAlmostEqual(float(land.height(0.0, 0.0)), 0.0, places=3)  # above the pad
        self.assertGreater(np.ptp(land.heights), 10.0)
        for pixels in (land.picture, land.near, land.wide_picture):
            self.assertEqual(pixels.shape[2], 3)
        self.assertIn("Esri", land.credit)
        self.assertIn("Terrain Tiles", land.credit)
        path = os.path.join(_folder.name, terrain.FILE)
        land.save(path, "abc")
        again = terrain.Terrain.load(path, "abc")
        np.testing.assert_allclose(again.heights, land.heights)
        np.testing.assert_allclose(again.wide, land.wide)
        self.assertEqual((again.half, again.wide_half, again.credit),
                         (land.half, land.wide_half, land.credit))
        self.assertEqual(again.near.shape, land.near.shape)
        with self.assertRaises(ValueError):
            terrain.Terrain.load(path, "of another report")

    def test_beyond_the_square_the_country_around_gives_the_height(self):
        far = self.land.half * 2
        cells = terrain.WIDE_CELLS
        column = int(round((far + self.land.wide_half) / (2 * self.land.wide_half) * cells))
        east = -self.land.wide_half + 2 * self.land.wide_half * column / cells
        self.assertAlmostEqual(float(self.land.height(east, 0.0)),
                               float(self.land.wide[cells // 2, column]), places=2)

    def test_the_sheets_of_the_map_meet(self):
        sheets = terrain.layers(self.land, "high")
        self.assertEqual([sheet[4][0] for sheet in sheets], ["wide", "map", "near"])
        outer, inner = sheets[0][0], sheets[1][0]
        edge = inner[np.isclose(np.abs(inner[:, 0]), self.land.half)
                     | np.isclose(np.abs(inner[:, 1]), self.land.half)]
        # where a corner of the square's edge is a corner of the coarse sheet, the heights agree
        for x, y, z in edge:
            same = np.isclose(outer[:, 0], x, atol=0.01) & np.isclose(outer[:, 1], y, atol=0.01)
            if same.any():
                self.assertAlmostEqual(float(outer[same][0, 2]), float(z), places=2)
        flat = terrain.layers(self.land, "high", hills=False)
        self.assertTrue(all(np.all(sheet[0][:, 2] == 0) for sheet in flat))
        bare = terrain.layers(self.land, "high", picture=False)
        self.assertEqual([sheet[5] for sheet in bare], [None, None])
        low = terrain.layers(self.land, "low")
        self.assertEqual([sheet[4][0] for sheet in low], ["wide", "map"])
        self.assertLess(len(low[1][0]), len(inner))
        self.assertLessEqual(low[1][5].width, 1024)

    def test_a_map_that_cannot_be_had_leaves_the_ground_flat(self):
        flight = SimpleNamespace(meta={"site": [52.0, -1.0]}, pos=np.zeros((2, 3)),
                                 drop_pos=np.zeros((0, 2, 3)))
        report = SimpleNamespace(folder=os.path.join(_folder.name, "none"), data_token="abc")
        os.makedirs(report.folder, exist_ok=True)
        said = []
        with mock.patch.object(terrain, "fetch", side_effect=ValueError("no connection")):
            animation._map(report, flight, said.append)
        self.assertEqual(said, ["No map: no connection"])
        self.assertEqual(os.listdir(report.folder), [])
        with mock.patch.object(terrain, "fetch") as asked:  # no site: nothing is asked for
            flight.meta["site"] = None
            animation._map(report, flight, said.append)
        asked.assert_not_called()


if __name__ == "__main__":
    unittest.main()
