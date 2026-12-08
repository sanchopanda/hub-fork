"""The hub reads an engine's limits by its own command (agy usage) every few minutes, one read at a time, for showing."""
import tests  # noqa: F401 — don't see the machine's settings
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import platforms
from core import limitsboard
from core.daemon import Hub
from hosts.router import EngineRouter
from hosts.streamjson import StreamHost
from tests.test_limitsboard import AGY


REAL_RUN = subprocess.run


class Done:
    def __init__(self, out="", code=0):
        self.stdout, self.returncode = out, code


class Poll(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="limits-poll-")
        self.addCleanup(platforms.current.rmtree, self.state)
        self.calls = []

    def hub(self, with_agy=True):
        stream = StreamHost(self.state, claude=(sys.executable, "-c", "pass"))
        hosts = {"stream": stream, **({"agy": StreamHost(self.state, claude=(sys.executable, "-c", "pass"))} if with_agy else {})}
        hub = Hub(self.state, EngineRouter(hosts, "stream", alias={"claude": "stream"}),
                  registry_dir=os.path.join(self.state, "registry"))
        hub.start()
        self.addCleanup(hub.host.kill_server)
        return hub

    def until(self, hub, pred, timeout=10.0):
        end = time.time() + timeout
        while time.time() < end:
            hub.tick()
            if pred():
                return
            time.sleep(0.03)
        self.fail("not reached")

    def runner(self, out=AGY, code=0, gate=None, boom=None):
        def run(argv, *a, **kw):
            if argv[0] != "/x/agy":   # the hub's own git and the like: really run
                return REAL_RUN(argv, *a, **kw)
            self.calls.append(argv)
            if gate is not None:
                gate.wait(10)
            if boom:
                raise boom
            return Done(out, code)
        return run

    def board(self, hub):
        return (hub.state.get("provider_limits") or {}).get("agy") or {}

    def test_agy_windows_arrive_in_the_board(self):
        with mock.patch("core.enginecatalog.binary", return_value="/x/agy"), \
                mock.patch.object(subprocess, "run", self.runner()):
            hub = self.hub()
            self.until(hub, lambda: len(self.board(hub).get("windows") or []) == 4)
        self.assertEqual(self.calls[0], ["/x/agy", "usage"])

    def test_not_again_within_the_interval_and_not_in_parallel(self):
        gate = threading.Event()
        with mock.patch("core.enginecatalog.binary", return_value="/x/agy"), \
                mock.patch.object(subprocess, "run", self.runner(gate=gate)):
            hub = self.hub()
            for _ in range(40):   # the first read is held: no second one starts beside it
                hub.tick()
                time.sleep(0.02)
            gate.set()
            self.until(hub, lambda: self.board(hub).get("windows"))
            for _ in range(20):   # read: the interval holds the next one back
                hub.tick()
        self.assertEqual(len(self.calls), 1)

    def test_a_failing_read_is_one_line_and_the_old_windows_stay(self):
        with mock.patch("core.enginecatalog.binary", return_value="/x/agy"), \
                mock.patch.object(subprocess, "run", self.runner()):
            hub = self.hub()
            self.until(hub, lambda: len(self.board(hub).get("windows") or []) == 4)
        windows = self.board(hub)["windows"]
        with mock.patch("core.enginecatalog.binary", return_value="/x/agy"), \
                mock.patch.object(subprocess, "run", self.runner(code=1)):
            hub.limits_at.clear()
            self.until(hub, lambda: self.board(hub).get("error"))
        self.assertEqual(self.board(hub)["error"], "agy usage exited with 1")
        self.assertEqual(self.board(hub)["windows"], windows)

    def test_a_timeout_is_a_line_too(self):
        windows, error = limitsboard.poll("agy", run=self.runner(boom=subprocess.TimeoutExpired("agy", 40)))
        with mock.patch("core.enginecatalog.binary", return_value="/x/agy"):
            windows, error = limitsboard.poll("agy", run=self.runner(boom=subprocess.TimeoutExpired("agy", 40)))
        self.assertEqual((windows, error), ([], "agy usage did not answer in 40 s"))

    def test_an_empty_answer_says_why(self):
        with mock.patch("core.enginecatalog.binary", return_value="/x/agy"):
            windows, error = limitsboard.poll("agy", run=self.runner(out="Fetching...\n"))
        self.assertEqual(windows, [])
        self.assertIn("signed in", error)

    def test_no_binary_is_silence(self):
        with mock.patch("core.enginecatalog.binary", return_value=None):
            self.assertEqual(limitsboard.poll("agy"), (None, None))

    def test_a_hub_without_an_agy_host_never_asks(self):
        with mock.patch("core.enginecatalog.binary", return_value="/x/agy"), \
                mock.patch.object(subprocess, "run", self.runner()):
            hub = self.hub(with_agy=False)
            for _ in range(10):
                hub.tick()
                time.sleep(0.02)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
