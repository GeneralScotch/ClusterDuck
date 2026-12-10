"""Worker processes: the same answers as one process, and no harm when work cannot be sent.  Run with:
python -m unittest discover tests

Each comparison flies or draws the same thing with one worker (everything here, as before) and with
several, and wants every number and every byte of the answer to agree.
"""

import math
import os
import subprocess
import sys
import tempfile
import time
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

CONFIG = tempfile.TemporaryDirectory()
os.environ["CLUSTERDUCK_CONFIG_DIR"] = CONFIG.name

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

from clusterduck import cli, hardware, ohduck, parallel, report  # noqa: E402
from clusterduck.gui import jobs  # noqa: E402
from clusterduck.montecarlo import (Settings, breakdown, run_study, start_sweep,  # noqa: E402
                                    sweep)
from clusterduck.motors import load_library, resolve_motors  # noqa: E402
from clusterduck.ork import load_rocket  # noqa: E402
from clusterduck.vehicle import Vehicle  # noqa: E402

DEMO = os.path.join(ROOT, "examples", "demo_cluster.ork")
CURVE = os.path.join(ROOT, "examples", "demo_D12_approx.eng")


def demo_vehicle():
    rocket = load_rocket(DEMO)
    return Vehicle(rocket, resolve_motors(rocket.slots, load_library([CURVE], []), rocket.warnings))


def same(a, b, path=""):
    """Whether two answers made of arrays, dicts, lists and numbers agree exactly, NaN with NaN."""
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k], f"{path}/{k}") for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(same(x, y, path) for x, y in zip(a, b))
    if isinstance(a, np.ndarray):
        return a.shape == b.shape and np.array_equal(a, b, equal_nan=a.dtype.kind == "f")
    return a == b


class WithWorkers(unittest.TestCase):
    def tearDown(self):
        parallel.set_workers(None)
        parallel.set_speed(None)


def tearDownModule():
    parallel.shutdown()


class Pool(WithWorkers):
    def test_one_worker_means_this_process(self):
        parallel.set_workers(1)
        self.assertEqual(parallel.workers(), 1)
        self.assertEqual(parallel.submit(os.getpid).result(), os.getpid())

    def test_work_runs_in_other_processes_and_comes_back_in_order(self):
        parallel.set_workers(2)
        jobs_ = [parallel.submit(math.factorial, n) for n in range(5, 15)]
        self.assertEqual([j.result() for j in jobs_], [math.factorial(n) for n in range(5, 15)])
        self.assertNotEqual(parallel.submit(os.getpid).result(), os.getpid())

    def test_an_error_in_a_worker_is_the_error_asked_for(self):
        parallel.set_workers(2)
        with self.assertRaises(ValueError):
            parallel.submit(int, "not a number").result()

    def test_what_cannot_be_sent_is_done_here(self):
        parallel.set_workers(2)
        job = parallel.submit(lambda n: n + 1, 41)  # a lambda cannot be pickled
        self.assertEqual(job.result(), 42)

    def test_lone_work_that_is_waited_for_is_not_sent(self):
        parallel.set_workers(4)
        self.assertEqual(parallel.here(os.getpid).result(), os.getpid())

    def test_run_all_keeps_the_order_and_reports_each_result(self):
        parallel.set_workers(2)
        seen = []
        out = parallel.run_all(math.factorial, [(n,) for n in range(3, 9)],
                               lambda i, value: seen.append((i, value)))
        self.assertEqual(out, [math.factorial(n) for n in range(3, 9)])
        self.assertEqual(seen, list(enumerate(out)))

    def test_the_number_comes_from_the_setting_the_environment_or_the_speed(self):
        parallel.set_workers(None)
        old = os.environ.pop(parallel.ENVIRONMENT, None)
        try:
            self.assertEqual(parallel.workers(), parallel.automatic())
            os.environ[parallel.ENVIRONMENT] = "3"
            self.assertEqual(parallel.workers(), 3)
            parallel.set_workers(2)
            self.assertEqual(parallel.workers(), 2)
            parallel.set_workers(10**6)
            self.assertEqual(parallel.workers(), hardware.CEILING)
        finally:
            os.environ.pop(parallel.ENVIRONMENT, None)
            if old is not None:
                os.environ[parallel.ENVIRONMENT] = old
        self.assertGreaterEqual(parallel.automatic(), 1)
        self.assertLessEqual(parallel.automatic(), hardware.CEILING)

    def test_a_worker_does_not_start_workers_of_its_own(self):
        parallel.set_workers(2)
        self.assertEqual(parallel.submit(parallel.workers).result(), 1)

    def test_the_workers_are_asked_for_one_thread_each(self):
        parallel.set_workers(2)
        parallel.submit(os.getpid).result()
        for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
            self.assertIn(name, os.environ)


class Studies(WithWorkers):
    @classmethod
    def setUpClass(cls):
        cls.vehicle = demo_vehicle()
        # three batches, descent flown: the longest part of the answer
        cls.settings = Settings(runs=17, batch=6, seed=7, descent=True, wind=3.0, turbulence=0.1,
                                fail_prob=0.02, delay_sigma=0.3)
        parallel.set_workers(1)
        cls.once = run_study(cls.vehicle, cls.settings)
        parallel.set_workers(None)

    def test_a_study_is_the_same_with_several_workers(self):
        parallel.set_workers(2)
        study = run_study(self.vehicle, self.settings)
        for part in ("times", "records", "info", "track_times", "track", "metrics"):
            self.assertTrue(same(getattr(study, part), getattr(self.once, part)), part)
        self.assertTrue(same(study.inputs.ignition, self.once.inputs.ignition))

    def test_progress_counts_the_runs_in_order(self):
        parallel.set_workers(2)
        seen = []
        run_study(self.vehicle, self.settings, lambda done, total: seen.append((done, total)))
        self.assertEqual(seen, [(6, 18), (12, 18), (18, 18)])

    def test_the_extra_studies_are_the_same_with_several_workers(self):
        settings = Settings(runs=12, batch=7, seed=3, ignition_sigma=0.04, fail_prob=0.05)
        parallel.set_workers(1)
        alone = breakdown(self.vehicle, settings, 10), sweep(self.vehicle, settings, [0.05], 10)
        parallel.set_workers(2)
        spread = breakdown(self.vehicle, settings, 10), sweep(self.vehicle, settings, [0.05], 10)
        for one, many in zip(alone, spread):
            self.assertEqual([k for k, _ in one], [k for k, _ in many])
            for (_, a), (_, b) in zip(one, many):
                self.assertTrue(same(a.metrics, b.metrics))
                self.assertTrue(same(a.records, b.records))

    def test_extra_studies_name_themselves_in_order_as_they_are_waited_for(self):
        settings = Settings(runs=6, batch=4, seed=2, ignition_sigma=0.04)
        parallel.set_workers(2)
        said = []
        start_sweep(self.vehicle, settings, [0.0, 0.1], 5).result(said.append)
        self.assertEqual(said, ["ignition scatter 0 ms", "ignition scatter 100 ms"])

    def test_a_failing_batch_fails_the_study(self):
        parallel.set_workers(2)
        bad = Settings(runs=6, batch=3, dt_burn=0.0004)  # steps must be at least 1 ms
        with self.assertRaises(ValueError):
            run_study(self.vehicle, bad)


class Search(WithWorkers):
    def test_the_records_of_several_cases_are_the_same_with_several_workers(self):
        path = os.path.join(ROOT, "examples", "dual_deploy_K1100T.ork")
        args = cli.build_parser().parse_args([path, "--wind=4", "--lat=52.66", "--lon=-1.52"])
        rocket, vehicle = cli.load_vehicle(args)
        settings = cli.flight_settings(args, rocket, vehicle, CONFIG.name)
        cases = ohduck.cases(vehicle)[:2]
        work = [ohduck.prepare(vehicle, settings, case, 25, None, tag=i)
                for i, case in enumerate(cases)]
        parallel.set_workers(1)
        alone = ohduck.fly_all(vehicle, work)
        parallel.set_workers(2)
        seen, announced = [], []
        spread = ohduck.fly_all(vehicle, work, lambda done, total: seen.append((done, total)),
                                announced.append)
        self.assertEqual(announced, [0, 1])
        self.assertEqual(seen[-1], (52, 52))
        self.assertEqual([d for d, _ in seen], sorted(d for d, _ in seen))
        for a, b in zip(alone, spread):
            self.assertEqual(a.bodies, b.bodies)
            self.assertTrue(same(a.data, b.data))


def sine_figure(formatter=None):
    fig, ax = plt.subplots(figsize=(6, 3))
    xs = np.linspace(0, 10, 400)
    ax.plot(xs, np.sin(xs), label="sine")
    ax.plot(xs, np.cos(xs), label="cosine")
    ax.legend()
    if formatter is not None:
        ax.xaxis.set_major_formatter(FuncFormatter(formatter))
    return fig


class Pictures(WithWorkers):
    def test_a_figure_drawn_by_a_worker_is_the_same_picture(self):
        parallel.set_workers(1)
        here = report._picture(sine_figure()).result()
        parallel.set_workers(2)
        there = report._picture(sine_figure()).result()
        self.assertEqual(here, there)
        self.assertTrue(here.startswith(b"\x89PNG"))

    def test_a_figure_that_cannot_be_sent_is_drawn_here(self):
        parallel.set_workers(1)
        here = report._picture(sine_figure(lambda v, _: f"{v:.1f}!")).result()
        parallel.set_workers(2)
        there = report._picture(sine_figure(lambda v, _: f"{v:.1f}!")).result()
        self.assertEqual(here, there)

    def test_a_figure_is_closed_either_way(self):
        for workers in (1, 2):
            parallel.set_workers(workers)
            before = len(plt.get_fignums())
            report._picture(sine_figure()).result()
            self.assertEqual(len(plt.get_fignums()), before)

    def test_a_worker_that_fails_to_draw_leaves_it_to_this_process(self):
        parallel.set_workers(2)
        picture = report._Picture(pickle_of(sine_figure()))
        picture.job = parallel.submit(int, "not a picture")  # the worker's job fails
        self.assertTrue(picture.result().startswith(b"\x89PNG"))

    def test_no_chart_formatter_stops_a_figure_being_sent(self):
        import pickle
        for name in ("_fraction_percent", "_bearing"):
            pickle.dumps(getattr(report, name))


def pickle_of(fig):
    import pickle
    blob = pickle.dumps(fig)
    plt.close(fig)
    return blob


class Command(WithWorkers):
    def test_the_option_is_blank_unless_given(self):
        self.assertIsNone(cli.build_parser().parse_args([]).workers)
        self.assertEqual(cli.build_parser().parse_args(["--workers", "2"]).workers, 2)

    def test_a_negative_number_is_refused(self):
        parser = cli.build_parser()
        with self.assertRaises(SystemExit):
            cli.validate(parser, parser.parse_args([DEMO, "--workers=-1"]))

    def test_the_window_passes_the_speed_on_only_when_it_is_not_the_default(self):
        form = jobs.default_form()
        self.assertNotIn("workers", form)  # an exact number is for scripts, not the window
        self.assertFalse([a for a in jobs.run_arguments(DEMO, [], form, "out")
                          if a.startswith("--speed=")])
        other = next(n for n in jobs.CHOICES["speed"]
                     if n != hardware.resolve(hardware.DEFAULT, jobs.MACHINE).name)
        form["speed"] = other
        arguments = jobs.run_arguments(DEMO, [], form, "out")
        self.assertIn(f"--speed={other}", arguments)
        self.assertEqual(jobs.parse_options(arguments).speed, other)


class Cancelling(unittest.TestCase):
    def test_cancel_stops_the_workers_of_a_run_too(self):
        code = ("import subprocess, sys, time\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
                "print(child.pid, flush=True)\n"
                "time.sleep(120)\n")
        parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
                                  start_new_session=os.name != "nt")
        child = int(parent.stdout.readline())
        try:
            jobs._end(parent)
            parent.wait(timeout=20)
            for _ in range(100):
                if not _alive(child):
                    break
                time.sleep(0.1)
            self.assertFalse(_alive(child), "the worker was left running")
        finally:
            if parent.poll() is None:
                parent.kill()
            parent.stdout.close()
            if _alive(child):
                _kill(child)


def _alive(pid):
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True,
                             text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _kill(pid):
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    else:
        os.kill(pid, 9)


if __name__ == "__main__":
    unittest.main()
