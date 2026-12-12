"""Work done in a background thread, whose progress and result the window reads from its own
thread."""

from __future__ import annotations

import queue
import threading
import time
import traceback

from ..ork import OrkError
from . import jobs


class Cancelled(Exception):
    pass


class Task:
    """Work in the background. Its progress and result are read from the window's thread."""

    def __init__(self, label, work, done=None):
        self.label, self.done = label, done
        self.said, self.progress = label, None
        self.cancelled = False
        self.started = time.monotonic()
        self.result = queue.Queue()
        threading.Thread(target=self._run, args=(work,), daemon=True).start()

    def _check(self):
        if self.cancelled:
            raise Cancelled

    def _progress(self, done, total):
        self._check()
        self.progress = (done, total)

    def _say(self, text):
        self._check()
        self.said, self.progress = text, None

    def _run(self, work):
        try:
            self.result.put(("done", work(self._progress, self._say)))
        except Cancelled:
            self.result.put(("cancelled", None))
        except (OrkError, ValueError, OSError) as exc:
            self.result.put(("error", jobs.friendly(str(exc))))
        except Exception:  # shown rather than lost with the thread
            self.result.put(("error", traceback.format_exc()[-1500:]))
