"""What the computer has, and the speed levels worked out from it.

Nothing here knows about the rest of ClusterDuck. The arithmetic takes a Machine, so any
computer can be tried: see tests/test_hardware.py.

A speed level is a number of worker processes, which fly and draw side by side (see parallel.py):

    minimum  one: everything in one process, the computer stays free for other things
    low      a quarter of the physical cores
    medium   half of them
    high     all but one of them, which is left for the window and the rest of the computer;
             at least two where the computer has four processors or more
    maximum  every processor the program may use

A hyper-threaded pair counts as one physical core, because two threads on one core gain little on
numerical work, but maximum uses both.

The levels on offer depend on the cores alone, so they do not change with what else is running.
The free memory is looked at when work starts: minimum, low, medium and high are held to the
workers that fit in half of it, and say so; maximum is what was asked for, every processor, and
only warns that the computer may slow down.
"""

from __future__ import annotations

import ctypes
import math
import os
import subprocess
import sys
import time
from dataclasses import dataclass

LEVELS = ("minimum", "low", "medium", "high", "maximum")
DEFAULT = "high"
CEILING = 61  # Windows cannot wait on more processes than this at once
# What one worker needs. A 7-worker study of 1,500 runs with its charts peaked at about 120 MB a
# worker (the main process at about 360 MB); the budget is twice that, for bigger designs.
WORKER_BYTES = 256 * 2**20
SHARE = 0.5  # of the free memory the workers may use between them


@dataclass(frozen=True)
class Machine:
    logical: int          # processors the program may use (not what the computer has, if limited)
    physical: int         # of those, counting a hyper-threaded pair once
    memory: int | None = None  # bytes free for new work; None where it cannot be told


@dataclass(frozen=True)
class Level:
    name: str
    workers: int


# --- what the computer has -----------------------------------------------------------------

def _windows():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _windows_affinity():
    """Processors this process may run on, or 0 if that cannot be told."""
    try:
        kernel = _windows()
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.GetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                                                  ctypes.POINTER(ctypes.c_size_t)]
        process, system = ctypes.c_size_t(), ctypes.c_size_t()
        if kernel.GetProcessAffinityMask(kernel.GetCurrentProcess(), ctypes.byref(process),
                                         ctypes.byref(system)):
            return bin(process.value).count("1")
    except (AttributeError, OSError):
        pass
    return 0


def _windows_cores():
    """(physical cores, logical processors) of the whole computer, or None."""
    try:
        kernel = _windows()
        call = kernel.GetLogicalProcessorInformationEx
        call.argtypes = [ctypes.c_ulong, ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        size = ctypes.c_ulong(0)
        call(0, None, ctypes.byref(size))  # RelationProcessorCore; says how much room it needs
        if not size.value:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if not call(0, buffer, ctypes.byref(size)):
            return None
        data, offset, physical, logical = buffer.raw[:size.value], 0, 0, 0
        while offset + 8 <= len(data):
            relation = int.from_bytes(data[offset:offset + 4], "little")
            length = int.from_bytes(data[offset + 4:offset + 8], "little")
            if length < 8:
                return None
            if relation == 0:  # one physical core: flags, class, 20 reserved, group count, masks
                groups = int.from_bytes(data[offset + 30:offset + 32], "little")
                physical += 1
                for g in range(groups):
                    start = offset + 32 + 16 * g
                    logical += bin(int.from_bytes(data[start:start + 8], "little")).count("1")
            offset += length
        return (physical, logical) if physical and logical else None
    except (AttributeError, OSError):
        return None


def _cgroup_processors():
    """Processors a Linux container is limited to, or 0 for no limit."""
    try:
        with open("/sys/fs/cgroup/cpu.max", encoding="ascii") as handle:
            quota, period = handle.read().split()[:2]
        if quota != "max":
            return math.ceil(int(quota) / int(period))
    except (OSError, ValueError):
        pass
    try:
        with open("/sys/fs/cgroup/cpu/cpu.cfs_quota_us", encoding="ascii") as handle:
            quota = int(handle.read())
        with open("/sys/fs/cgroup/cpu/cpu.cfs_period_us", encoding="ascii") as handle:
            period = int(handle.read())
        if quota > 0 and period > 0:
            return math.ceil(quota / period)
    except (OSError, ValueError):
        pass
    return 0


def _usable():
    """Processors this program may use: those of the computer, less any limit put on it."""
    counts = [os.cpu_count() or 1]
    wanted = getattr(os, "process_cpu_count", None)  # Python 3.13 and later
    if wanted:
        counts.append(wanted() or 0)
    elif hasattr(os, "sched_getaffinity"):
        try:
            counts.append(len(os.sched_getaffinity(0)))
        except OSError:
            pass
    elif sys.platform == "win32":
        counts.append(_windows_affinity())
    if sys.platform.startswith("linux"):
        counts.append(_cgroup_processors())
    return max(1, min(c for c in counts if c > 0))


def _sysctl(name):
    try:
        out = subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, timeout=5)
        return int(out.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _physical(logical):
    """Physical cores among the logical processors the program may use."""
    try:
        if sys.platform == "win32":
            found = _windows_cores()
            ratio = found[0] / found[1] if found else 1.0
        elif sys.platform == "darwin":
            cores, threads = _sysctl("hw.physicalcpu"), _sysctl("hw.logicalcpu")
            ratio = cores / threads if cores and threads else 1.0
        elif sys.platform.startswith("linux") and hasattr(os, "sched_getaffinity"):
            pairs = set()
            for cpu in os.sched_getaffinity(0):
                path = f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list"
                with open(path, encoding="ascii") as handle:
                    pairs.add(handle.read().strip())
            return max(1, min(len(pairs), logical))
        else:
            ratio = 1.0
    except (OSError, ValueError, ZeroDivisionError):
        ratio = 1.0
    return max(1, min(logical, math.ceil(logical * ratio - 1e-9)))


class _Memory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                ("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
                ("page_total", ctypes.c_ulonglong), ("page_free", ctypes.c_ulonglong),
                ("virtual_total", ctypes.c_ulonglong), ("virtual_free", ctypes.c_ulonglong),
                ("extended", ctypes.c_ulonglong)]


def _free_memory():
    """Bytes of memory that new work can use without the computer starting to swap, or None."""
    try:
        if sys.platform == "win32":
            status = _Memory()
            status.length = ctypes.sizeof(status)
            if _windows().GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.free)
        elif sys.platform == "darwin":
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
            page = int(out.split("page size of")[1].split("bytes")[0])
            pages = 0
            for line in out.splitlines():
                if line.split(":")[0] in ("Pages free", "Pages inactive", "Pages speculative"):
                    pages += int(line.split(":")[1].strip().rstrip("."))
            return pages * page
        elif sys.platform.startswith("linux"):
            with open("/proc/meminfo", encoding="ascii") as handle:
                for line in handle:
                    if line.startswith("MemAvailable:"):
                        free = int(line.split()[1]) * 1024
                        break
                else:
                    return None
            try:  # a container may be allowed less than the computer has
                with open("/sys/fs/cgroup/memory.max", encoding="ascii") as handle:
                    limit = handle.read().strip()
                with open("/sys/fs/cgroup/memory.current", encoding="ascii") as handle:
                    used = int(handle.read())
                if limit != "max":
                    free = min(free, int(limit) - used)
            except (OSError, ValueError):
                pass
            return max(free, 0)
    except (AttributeError, OSError, ValueError, IndexError, subprocess.SubprocessError):
        pass
    return None


_cores = None
_memory = (0.0, None)


def detect():
    """This computer. The cores are looked at once; the free memory again after a minute."""
    global _cores, _memory
    if _cores is None:
        logical = _usable()
        _cores = (logical, _physical(logical))
    now = time.monotonic()
    if now - _memory[0] > 60 or _memory[0] == 0.0:
        _memory = (now, _free_memory())
    return Machine(_cores[0], _cores[1], _memory[1])


# --- the levels ------------------------------------------------------------------------------

# What a study keeps in memory grows with its runs: measured in December 2026, about 0.4 MB a
# run for an ascent-only study and about 0.8 MB a run once the descent is flown too, above
# about 200 MB for the program itself. A rough guide only: a long flight keeps more.
STUDY_BASE = 200 * 2**20
RUN_BYTES = 0.4 * 2**20
RUN_BYTES_DESCENT = 0.8 * 2**20


def study_memory(runs, descent=True):
    """Bytes a study of this many runs may need, roughly."""
    return int(STUDY_BASE + runs * (RUN_BYTES_DESCENT if descent else RUN_BYTES))


def memory_warning(runs, descent, machine):
    """A sentence if a study of this many runs may need more memory than is free, else None."""
    if machine.memory is None:
        return None
    need = study_memory(runs, descent)
    if need <= 0.8 * machine.memory:
        return None
    return (f"{runs:,} runs may need about {need / 2**30:.1f} GB of memory, and only "
            f"{machine.memory / 2**30:.1f} GB is free. The computer may slow right down or "
            "the run may fail; fewer runs, or closing other programs, avoids that.")


def memory_limit(machine):
    """The most workers the free memory holds (at least 1); no limit where it cannot be told."""
    if machine.memory is None:
        return CEILING
    return max(1, int(machine.memory * SHARE // WORKER_BYTES))


def wanted(name, machine):
    """The workers of a level on the cores alone, whatever else is running: at least 1."""
    if name not in LEVELS:
        name = DEFAULT
    cores = max(1, machine.physical)
    number = {"minimum": 1,
              "low": math.floor(cores / 4 + 0.5),
              "medium": math.floor(cores / 2 + 0.5),
              "high": max(cores - 1, min(2, machine.logical // 2)),
              "maximum": machine.logical}[name]
    return max(1, min(number, machine.logical, CEILING))


def levels(machine):
    """The levels worth offering on a machine, lowest first, from its cores alone. Levels that
    come to the same number of workers, as on a computer with few cores, are offered once: as
    minimum where that is one worker, and otherwise by the highest of their names."""
    groups = {}
    for name in LEVELS:
        groups.setdefault(wanted(name, machine), []).append(name)
    return tuple(Level("minimum" if number == 1 else names[-1], number)
                 for number, names in sorted(groups.items()))


def resolve(name, machine):
    """The offered level that a name comes to on a machine: one that was left out because another
    came to the same number gives that one, and an unknown name gives the default's."""
    number = wanted(name, machine)
    return next(level for level in levels(machine) if level.workers == number)


def workers_for(name, machine):
    """The worker processes to start for a level, now: the level's number, held to what the free
    memory holds, except for maximum, which is every processor. At least 1."""
    level = resolve(name, machine)
    if level.name == "maximum":
        return level.workers
    return max(1, min(level.workers, memory_limit(machine)))


def memory_note(name, machine):
    """A sentence where the free memory holds a level back, or where maximum asks for more than
    it holds; empty when there is nothing to say."""
    level = resolve(name, machine)
    limit = memory_limit(machine)
    if machine.memory is None or level.workers == 1 or limit >= level.workers:
        return ""
    free = f"{machine.memory / 2**30:.1f} GB"
    if level.name == "maximum":
        return (f"Only {free} of memory is free, enough for about {limit} workers, so "
                f"{level.workers} may slow the computer down.")
    return (f"Only {free} of memory is free, enough for {limit} workers, so {limit} fly at once "
            f"instead of the {level.workers} of {level.name}.")


def label(level, machine):
    """What a level means here, for the window and the log: '7 of 8 cores'."""
    unit = "cores" if machine.logical == machine.physical else "threads"
    if level.workers == 1:
        return "1 process: nothing else is slowed down"
    return f"{level.workers} of {machine.logical} {unit}"


def describe(machine):
    """What was found and what each level comes to, as lines for the screen."""
    memory = "not known" if machine.memory is None else f"{machine.memory / 2**30:.1f} GB free"
    threads = ("" if machine.logical == machine.physical
               else f" on {machine.physical} physical cores")
    lines = [f"  Processors the program may use: {machine.logical}{threads}",
             f"  Memory: {memory}; each worker is allowed about {WORKER_BYTES // 2**20} MB, "
             f"so {memory_limit(machine)} workers fit in {int(SHARE * 100)} % of it",
             "  Speed levels (worker processes that fly and draw side by side):"]
    default = resolve(DEFAULT, machine)
    for level in levels(machine):
        marks = ["the default"] if level == default else []
        if level.name == "maximum" and memory_note(level.name, machine):
            marks.append("not held back, but more than the free memory holds")
        elif workers_for(level.name, machine) < level.workers:
            marks.append(f"held to {workers_for(level.name, machine)} for now by the free memory")
        mark = f"  ({'; '.join(marks)})" if marks else ""
        lines.append(f"    {level.name:<8} {label(level, machine)}{mark}")
    return "\n".join(lines)
