"""Independent pieces of work, flown or drawn in several worker processes at once.

Python runs one thread of its own code at a time, and the flights are many small numpy steps, so
threads would gain nothing. Worker processes do. The work is always cut into the same pieces
whatever the number of workers, and each piece is a pure function of what it is given, so the
answer is the same with one worker as with many.

submit(function, *arguments) returns something with a result() method. With one worker, or when
the arguments cannot be sent to another process, nothing starts until result() is asked for and
the function then runs in this process, exactly as it did before workers were added; so code that
submits its work and then collects it in order behaves as the serial code did.
"""

from __future__ import annotations

import atexit
import multiprocessing
import os
import pickle
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

from . import hardware

ENVIRONMENT = "CLUSTERDUCK_WORKERS"  # an exact number, over the speed level

_lock = threading.Lock()
_pool = None
_size = 0           # workers the pool has
_made_for = None    # what the pool was made for, see _setting
_requested = None   # what set_workers was given; None = the speed level decides
_speed = None       # what set_speed was given; None = the default level
_broken = False     # a worker died: carry on in this process


def cores():
    """Processors this program may use."""
    return hardware.detect().logical


def speed():
    """The speed level in use: minimum, low, medium, high or maximum."""
    return _speed or hardware.DEFAULT


def set_speed(name):
    """Choose a speed level (see hardware.py); None or a name not known gives the default."""
    global _speed
    _speed = name if name in hardware.LEVELS else None


def automatic():
    """The workers of the speed level on this computer."""
    return hardware.workers_for(speed(), hardware.detect())


def memory_note():
    """What to tell about the free memory and the speed level; empty when an exact number of
    workers was asked for, or when there is nothing to say."""
    if _requested is not None or os.environ.get(ENVIRONMENT, "").strip():
        return ""
    return hardware.memory_note(speed(), hardware.detect())


def _setting():
    """What decides the number of workers, to tell when it was changed."""
    return _requested, os.environ.get(ENVIRONMENT, "").strip(), speed()


def workers():
    """How many worker processes will be used; 1 means none, all work done in this process. An
    exact number, set by set_workers or in the environment, is used as it is, up to the most
    that can be waited on; otherwise the speed level decides."""
    if _broken or multiprocessing.parent_process() is not None:  # a worker starts no workers
        return 1
    if _requested is not None:
        return _requested
    text = os.environ.get(ENVIRONMENT, "").strip()
    if text.isdigit() and int(text) > 0:
        return min(int(text), hardware.CEILING)
    return automatic()


def set_workers(count):
    """Use exactly count worker processes: 1 for none. 0 or None goes back to the speed level.
    Takes effect for the work submitted from now on; work already started is let finish."""
    global _requested
    _requested = None if not count else max(1, min(int(count), hardware.CEILING))


def _call(blob):
    function, arguments = pickle.loads(blob)
    return function(*arguments)


# Each worker is a whole process doing numpy on small arrays, so numpy's own helper threads would
# only get in the way of the other workers. The workers start with these in their environment.
_ONE_THREAD = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")


def _executor():
    """The pool, made when first wanted; one of another size is replaced, its work let finish."""
    global _pool, _size, _made_for
    with _lock:
        if _pool is not None and _made_for != _setting():  # the free memory may differ from a
            old, _pool = _pool, None                         # minute ago; that alone is no reason
            old.shutdown(wait=False)
        if _pool is None:
            for name in _ONE_THREAD:
                os.environ.setdefault(name, "1")
            _size = workers()
            _pool = ProcessPoolExecutor(_size, mp_context=multiprocessing.get_context("spawn"))
            _made_for = _setting()
        return _pool


def shutdown():
    """Stop the workers: work not yet started is dropped, work running is let finish."""
    global _pool
    with _lock:
        pool, _pool = _pool, None
    if pool is not None:
        pool.shutdown(wait=True, cancel_futures=True)


atexit.register(shutdown)


class _Here:
    """Work that is done in this process, when its result is asked for."""

    def __init__(self, function, arguments):
        self.function, self.arguments, self._done, self._value = function, arguments, False, None

    def result(self):
        if not self._done:
            self._value, self._done = self.function(*self.arguments), True
            self.function = self.arguments = None
        return self._value

    def cancel(self):
        return False


class _There(_Here):
    """Work sent to a worker. If the workers die, it is done in this process after all."""

    def __init__(self, function, arguments, future):
        super().__init__(function, arguments)
        self.future = future

    def result(self):
        if not self._done:
            try:
                self._value, self._done = self.future.result(), True
                self.function = self.arguments = None
            except BrokenProcessPool:  # killed from outside, or out of memory
                _lost()
                return super().result()
        return self._value

    def cancel(self):
        return self.future.cancel()


def _lost():
    global _broken, _pool
    _broken = True
    with _lock:
        pool, _pool = _pool, None
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)


def submit(function, *arguments):
    """Start function(*arguments), which must be a function of a module, and its arguments
    picklable; anything else is simply done here. Returns an object whose result() is what the
    function returns, or raises what it raised."""
    if workers() < 2:
        return _Here(function, arguments)
    try:
        blob = pickle.dumps((function, arguments), pickle.HIGHEST_PROTOCOL)
    except Exception:  # something that cannot be sent: not a reason to fail
        return _Here(function, arguments)
    try:
        return _There(function, arguments, _executor().submit(_call, blob))
    except (BrokenProcessPool, RuntimeError, OSError):  # shut down meanwhile, or cannot start
        _lost()
        return _Here(function, arguments)


def here(function, *arguments):
    """Like submit, but always done in this process: for work with nothing to run beside."""
    return _Here(function, arguments)


def abandon(pending):
    """Drop the work in pending (objects from submit) that has not started."""
    for item in pending:
        item.cancel()


def run_all(function, argument_sets, each=None):
    """function(*arguments) for each of argument_sets, all started together; the results in order.
    each(index, result) is called as the results are collected, in order. If one raises or each
    does, the work not yet started is dropped."""
    pending = [submit(function, *arguments) for arguments in argument_sets]
    out = []
    try:
        for index, item in enumerate(pending):
            out.append(item.result())
            if each:
                each(index, out[-1])
    except BaseException:
        abandon(pending)
        raise
    return out
