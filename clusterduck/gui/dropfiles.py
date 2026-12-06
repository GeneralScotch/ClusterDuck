"""Files dragged from Explorer and dropped onto a widget.

Tk has no drag and drop of its own, so on Windows the widget's window is told to accept
dropped files (WM_DROPFILES) and its window procedure is wrapped to catch them.  Elsewhere
nothing happens and the buttons remain the way in.
"""

from __future__ import annotations

import sys

DESIGN_TYPES = (".ork",)
MOTOR_TYPES = (".eng", ".rse", ".db")


def sort_dropped(paths, is_folder):
    """Split dropped paths into designs, thrust curve files or folders, and anything else."""
    designs, motors, other = [], [], []
    for path in paths:
        if is_folder(path):
            motors.append(path)
        elif path.lower().endswith(DESIGN_TYPES):
            designs.append(path)
        elif path.lower().endswith(MOTOR_TYPES):
            motors.append(path)
        else:
            other.append(path)
    return designs, motors, other


def accept_drops(widget, callback):
    """Call callback(paths) when files are dropped onto widget.  False if not possible here."""
    if sys.platform != "win32":
        return False
    try:
        widget._file_drop = _WindowsDrop(widget, callback)
    except (AttributeError, OSError, ValueError):
        return False
    return True


class _WindowsDrop:
    WM_DROPFILES = 0x0233
    GWLP_WNDPROC = -4
    CHECK_MS = 150

    def __init__(self, widget, callback):
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32")
        lresult = ctypes.c_ssize_t
        self.prototype = ctypes.WINFUNCTYPE(lresult, wintypes.HWND, wintypes.UINT,
                                            wintypes.WPARAM, wintypes.LPARAM)
        set_procedure = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        set_procedure.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_void_p)
        set_procedure.restype = ctypes.c_void_p
        self.call_original = user32.CallWindowProcW
        self.call_original.argtypes = (ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                       wintypes.WPARAM, wintypes.LPARAM)
        self.call_original.restype = lresult
        self.query = shell32.DragQueryFileW
        self.query.argtypes = (ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)
        self.query.restype = wintypes.UINT
        self.finish = shell32.DragFinish
        self.finish.argtypes = (ctypes.c_void_p,)
        shell32.DragAcceptFiles.argtypes = (wintypes.HWND, wintypes.BOOL)

        self.widget, self.callback = widget, callback
        hwnd = widget.winfo_id()
        self.procedure = self.prototype(self._procedure)  # kept here so it is not collected
        self.original = set_procedure(hwnd, self.GWLP_WNDPROC,
                                      ctypes.cast(self.procedure, ctypes.c_void_p))
        if not self.original:
            raise OSError(ctypes.get_last_error(), "could not watch the window for dropped files")
        shell32.DragAcceptFiles(hwnd, True)
        self.waiting = []
        self._timer = None
        widget.bind("<Destroy>", self._stop, add="+")
        self._check()

    def _stop(self, event=None):
        if self._timer:
            self.widget.after_cancel(self._timer)
            self._timer = None

    def _check(self):
        self._timer = self.widget.after(self.CHECK_MS, self._check)  # first: an error can't stop it
        while self.waiting:
            self.callback(self.waiting.pop(0))

    def _procedure(self, hwnd, message, wparam, lparam):
        if message == self.WM_DROPFILES:
            paths = []
            try:
                for index in range(self.query(wparam, 0xFFFFFFFF, None, 0)):
                    size = self.query(wparam, index, None, 0) + 1
                    buffer = self.ctypes.create_unicode_buffer(size)
                    self.query(wparam, index, buffer, size)
                    paths.append(buffer.value)
            finally:
                self.finish(wparam)
            if paths:  # Tk cannot be called from in here: _check picks them up
                self.waiting.append(paths)
            return 0
        return self.call_original(self.original, hwnd, message, wparam, lparam)
