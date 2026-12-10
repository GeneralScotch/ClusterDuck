"""Double-click to open ClusterDuck (no console window).

A .ork file dropped onto this file is imported straight away.
"""

import os
import sys
import traceback


def _complain(text):
    import tkinter
    from tkinter import messagebox

    root = tkinter.Tk()
    root.withdraw()
    messagebox.showerror("ClusterDuck could not start", text)
    root.destroy()


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# The workers that fly and draw side by side start by running this file again, as a module that is
# not __main__: only the one the user opened shows the window.
if __name__ == "__main__":
    try:
        from clusterduck.gui import main

        main(sys.argv[1:])
    except SystemExit as stop:  # a missing package is reported this way
        if isinstance(stop.code, str):
            _complain(stop.code)
        raise
    except Exception:
        _complain(traceback.format_exc()[-1500:])
        raise
