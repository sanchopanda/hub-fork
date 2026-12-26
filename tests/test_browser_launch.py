"""Mac reboot 02.10: the agent Chrome with the owner's profile took longer than 10–16 s to come up — the watchdog killed
its main process and started it again, over and over, leaving a pile of Chromes that nearly brought the system down.
Now a launch gets LAUNCH_GRACE, a second Chrome on the same profile is never started, and a hung one is killed whole."""
import tests  # noqa: F401 — ignore this machine's settings
import os
import socket
import sys
import tempfile
import unittest
from unittest import mock

import platforms
from modules.browser import browsers, run


class Proc:
    pid = 4242

    def __init__(self):
        self.alive = True

    def poll(self):
        return None if self.alive else 0


class SlowChrome(unittest.TestCase):
    def setUp(self):
        self.now, self.launched, self.killed, self.elsewhere = [0.0], [], [], [None]
        self.sup = run.Supervisor("/tmp/none", clock=lambda: self.now[0], probe=lambda url: None)
        self.sup.launch = lambda cfg, state_dir, name, b: self.launched.append(Proc()) or self.launched[-1]
        self.sup.kill_tree = lambda proc: self.killed.append(proc) or setattr(proc, "alive", False)
        self.sup.running = lambda profile: self.elsewhere[0]
        self.b = {"kind": "local", "url": "http://127.0.0.1:9", "port": 9, "risk": []}

    def at(self, t):
        self.now[0] = t
        return self.sup.check({}, "mac", self.b)

    def test_one_launch_while_chrome_starts_slowly(self):
        for t in (0, 5, 15, 30, 60, 100):
            self.assertEqual(self.at(t)["problem"], "starting")
        self.assertEqual(len(self.launched), 1)
        self.at(run.LAUNCH_GRACE + 1)                      # never answered — kill it whole and start once more
        self.assertEqual((len(self.killed), len(self.launched)), (1, 2))

    def test_chrome_left_from_before_is_not_doubled(self):
        self.elsewhere[0] = 777                             # a Chrome with this profile already exists (the hub's previous life)
        for t in (0, 30, run.LAUNCH_GRACE + 5):
            self.at(t)
        self.assertEqual(self.launched, [])
        self.assertIn("777", self.at(run.LAUNCH_GRACE + 10)["problem"])


class HeldProfile(unittest.TestCase):
    """On a loaded machine `ps` ran out of its time and CDP was silent: the supervisor took "cannot tell" for "not running"
    and started a second Chrome on the live one's profile. That one handed its start over (one more empty tab in the
    person's window) and left with code 0, which was logged as "Chrome died at start". The profile's own lock tells."""

    def setUp(self):
        self.now, self.launched, self.killed, self.held = [0.0], [], [], [True]
        state = tempfile.mkdtemp(prefix="held-")
        self.addCleanup(platforms.current.rmtree, state)
        for where, name, stub in ((run, "listed", lambda: None),
                                  (browsers, "profile_held", lambda profile: self.held[0])):
            patch = mock.patch.object(where, name, stub)
            patch.start()
            self.addCleanup(patch.stop)
        self.sup = run.Supervisor(state, clock=lambda: self.now[0], probe=lambda url: None)
        self.sup.launch = lambda cfg, state_dir, name, b: self.launched.append(Proc()) or self.launched[-1]
        self.sup.kill_tree = self.sup.kill_pid = self.killed.append
        self.sup.login_due = lambda name: True

    def at(self, t, start, headless=False):
        self.now[0] = t
        return self.sup.check({}, "own", {"kind": "local", "url": "http://127.0.0.1:9", "port": 9, "risk": [],
                                          "start": start, "headless": headless})

    def test_a_held_profile_gets_no_second_chrome_and_nothing_is_killed_without_a_pid(self):
        # pid 1 is a headless Chrome of this port (a container): the lock's bare yes must not be taken for that number
        self.sup.listed = lambda: [(1, "chrome --headless=new --remote-debugging-port=9 --user-data-dir=/other")]
        for start in ("always", "login", "demand"):
            for headless in (False, True):
                with self.subTest(start=start, headless=headless):
                    self.sup.started.clear()
                    self.assertEqual(self.at(0, start, headless)["problem"], "starting")
                    got = self.at(run.LAUNCH_GRACE + 1, start, headless)
                    self.assertEqual((got["up"], got["problem"]), (False, "does not answer over CDP"))
                    self.assertEqual((self.launched, self.killed), ([], []))

    def test_a_free_profile_is_started_when_the_processes_cannot_be_listed(self):
        self.held[0] = False
        for start in ("always", "login"):
            with self.subTest(start=start):
                self.sup.procs.clear(), self.sup.started.clear(), self.sup.backoff.clear(), self.launched.clear()
                self.at(0, start)
                self.assertEqual(len(self.launched), 1)

    def test_a_start_handed_over_to_the_live_chrome_is_no_failed_start_and_is_not_repeated(self):
        for start in ("always", "login", "demand"):
            with self.subTest(start=start):
                gone = Proc()
                gone.alive = False                          # it left with code 0
                self.sup.procs["own"], self.sup.started["own"] = gone, 0
                for t in (5, 70, 300):                      # past every pause between starts
                    self.at(t, start)
                self.assertEqual((self.sup.crashes, self.launched, self.killed), ({}, [], []))

    @unittest.skipUnless(sys.platform == "linux", "elsewhere a full queue refuses as a dead socket does")
    def test_a_hung_chrome_holds_its_profile_however_often_it_is_asked(self):
        # a Chrome that takes no connections keeps each look in its queue of a few: after the sixth the profile read as free
        with tempfile.TemporaryDirectory(prefix="s", dir="/tmp") as profile, socket.socket(socket.AF_UNIX) as chrome:
            chrome.bind(os.path.join(profile, "SingletonSocket"))
            chrome.listen(1)
            self.assertEqual([browsers.singleton_listens(profile) for _ in range(6)], [True] * 6)


if __name__ == "__main__":
    unittest.main()
