"""The page asks the core for each engine's models (/api/engines) and sets a session's model with provider and level."""
import tests  # noqa: F401 — keep the machine's settings out, see tests/__init__.py
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from core import enginecatalog
from modules.web.server import Web
from platforms import current


def ask(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, json.dumps(body) if body is not None else None,
              {"Host": f"127.0.0.1:{port}", "X-Hub": "1", "Content-Type": "application/json"})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, json.loads(data or b"{}")


class Engines(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="web-engines-")
        self.addCleanup(current.rmtree, self.state)
        self.cfg = tempfile.mkdtemp(prefix="web-engines-cfg-")
        self.addCleanup(current.rmtree, self.cfg)
        env = mock.patch.dict(os.environ, {"HUB_CONFIG_DIR": self.cfg})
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

    def test_the_catalog_of_the_four_engines(self):
        fake = {"ok": True, "error": None, "age": 0, "models": [{"id": "m", "label": "M", "efforts": []}]}
        with mock.patch.object(enginecatalog, "read", lambda p, *a, **k: {"provider": p, **fake}):
            code, got = ask(self.port, "GET", "/api/engines")
        self.assertEqual(code, 200)
        self.assertEqual(sorted(got), ["agy", "claude", "codex", "opencode"])
        self.assertEqual(got["agy"]["efforts"], ["low", "medium", "high"])
        self.assertEqual(got["opencode"]["efforts"], [])
        self.assertEqual(got["claude"]["models"][0]["id"], "m")

    def test_each_engine_says_whether_it_is_installed(self):
        fake = {"ok": True, "error": None, "age": 0, "models": []}
        have = {"claude": True, "codex": False, "agy": True, "opencode": False}
        with mock.patch.object(enginecatalog, "read", lambda p, *a, **k: {"provider": p, **fake}), \
                mock.patch.object(enginecatalog, "installed", lambda p: have[p]):
            _, got = ask(self.port, "GET", "/api/engines")
        self.assertEqual({p: got[p]["installed"] for p in got}, have)

    def test_the_snapshot_says_which_engines_are_installed(self):
        from core import views
        have = {"claude": False, "codex": True, "agy": False, "opencode": False}
        with mock.patch.object(enginecatalog, "installed_map", lambda: have):
            self.assertEqual(views.Reader().snapshot()["engines_installed"], have)

    def test_a_failing_engine_says_why_and_the_others_are_there(self):
        def read(provider, *a, **k):
            if provider == "agy":
                return {"provider": provider, "ok": False, "error": "agy is not installed", "age": None, "models": []}
            return {"provider": provider, "ok": True, "error": None, "age": 0, "models": []}
        with mock.patch.object(enginecatalog, "read", read):
            _, got = ask(self.port, "GET", "/api/engines")
        self.assertFalse(got["agy"]["ok"])
        self.assertEqual(got["agy"]["error"], "agy is not installed")
        self.assertTrue(got["claude"]["ok"])


if __name__ == "__main__":
    unittest.main()
