"""An isolated hub (the fork copy, HUB_ISOLATED=1) neither reads nor shows nor changes the machine's other hubs: not their
registry, not their ports and passwords, no "Hubs on this computer" on its page (owner's word 09.12: the fork shares nothing)."""
import tests  # noqa: F401 — keep the machine's settings out, see tests/__init__.py
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

import platforms
from core import instance, instancecli
from modules.web.server import Web


class Registry(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="isolated-"))
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.reg = os.path.join(self.dir, "hubs")
        os.makedirs(self.reg)
        state = os.path.join(self.dir, "state-other")
        os.makedirs(state)
        with open(os.path.join(self.reg, "other.json"), "w") as f:
            json.dump({"name": "other", "state": state, "config_dir": self.dir, "ports": {"web": 8790, "files": 8791}}, f)

    def test_a_normal_hub_reads_the_registry(self):
        self.assertEqual([e["name"] for e in instance.entries(self.reg)], ["other"])

    def test_an_isolated_hub_sees_nobody(self):
        with mock.patch.dict(os.environ, {"HUB_ISOLATED": "1"}):
            self.assertTrue(instance.isolated())
            self.assertEqual(instance.entries(self.reg), [])
            self.assertEqual(instance.entries(), [])
            self.assertEqual(instancecli.rows(), [])

    def test_an_isolated_hub_cannot_list_add_or_remove_the_others(self):
        for argv in (["list"], ["new", "x"], ["uninstall", "other", "--yes"]):
            err = io.StringIO()
            with mock.patch.dict(os.environ, {"HUB_ISOLATED": "1"}), mock.patch("sys.stderr", err):
                code = instancecli.main(argv, say=lambda *a: None)
            self.assertNotEqual(code, 0, argv)
            self.assertIn("isolated", err.getvalue(), argv)
        self.assertTrue(os.path.exists(os.path.join(self.reg, "other.json")))

    def test_the_variable_is_not_a_switch_for_anything_else(self):
        for value in ("", "0", "no"):
            with mock.patch.dict(os.environ, {"HUB_ISOLATED": value}):
                self.assertFalse(instance.isolated(), value)


class Page(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="isolated-web-")
        self.addCleanup(platforms.current.rmtree, self.state)
        env = mock.patch.dict(os.environ, {"HUB_ISOLATED": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.web = Web(self.state)
        self.web.decide_wait = 0
        self.server = self.web.serve(port=0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.web.stop.set)

    def ask(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, json.dumps(body) if body is not None else None,
                  {"Host": f"127.0.0.1:{self.port}", "X-Hub": "1", "Content-Type": "application/json"})
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_the_hubs_of_the_machine_are_not_on_the_page(self):
        self.assertEqual(self.ask("GET", "/api/instances"), 404)

    def test_nothing_of_them_can_be_changed_from_the_page(self):
        for body in ({"op": "password", "name": "personal", "password": "x"}, {"op": "remove", "name": "personal"},
                     {"op": "add", "name": "x"}):
            self.assertEqual(self.ask("POST", "/api/instances", body), 404, body)


if __name__ == "__main__":
    unittest.main()
