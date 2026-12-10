"""Full screen for pictures and maps.  Run with:  python -m unittest tests.test_fullscreen"""

import io
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
CONFIG = tempfile.TemporaryDirectory()
os.environ["CLUSTERDUCK_CONFIG_DIR"] = CONFIG.name

from PIL import Image  # noqa: E402

from clusterduck import helptext  # noqa: E402

try:
    import tkinter as tk

    tk.Tk().destroy()
    HAVE_SCREEN = True
except Exception:
    HAVE_SCREEN = False


def png():
    out = io.BytesIO()
    Image.new("RGB", (300, 200), "white").save(out, "PNG")
    return out.getvalue()


@unittest.skipUnless(HAVE_SCREEN, "needs a display")
class FullScreenTests(unittest.TestCase):
    def setUp(self):
        from clusterduck.gui import theme

        self.root = tk.Tk()
        theme.apply(self.root)

    def tearDown(self):
        self.root.destroy()

    def test_picture_opens_and_closes(self):
        from clusterduck.gui.widgets import ImageView

        view = ImageView(self.root, title="Chart")
        view.pack(fill="both", expand=True)
        view.show(png())
        from clusterduck.gui import fullscreen

        window = fullscreen.open_image(self.root, "Chart", view)
        self.root.update()
        self.assertTrue(window.winfo_exists())
        window.focus_force()
        self.root.update()
        window.event_generate("<Escape>")
        self.root.update()
        self.assertFalse(window.winfo_exists())

    def test_empty_picture_does_not_open(self):
        from clusterduck.gui import fullscreen
        from clusterduck.gui.widgets import ImageView

        view = ImageView(self.root, title="Chart")
        self.assertIsNone(fullscreen.open_image(self.root, "Chart", view))

    def test_map_follows_the_tab_and_lets_go(self):
        from clusterduck.gui import fullscreen
        from clusterduck.gui.mapview import MapView

        picked = []
        view = MapView(self.root, lambda *p: picked.append(p))
        view.pack(fill="both", expand=True)
        window = fullscreen.open_map(self.root, "Map", view)
        self.root.update()
        self.assertIsNotNone(view.mirror)
        view.show({}, message="hello")
        self.assertEqual(view.mirror.message, "hello")
        window.close()
        self.assertIsNone(view.mirror)

    def test_help_text_exists(self):
        for key in ("fullscreen_open", "fullscreen_close", "animation_full"):
            self.assertTrue(helptext.SETTINGS[key])


if __name__ == "__main__":
    unittest.main()
