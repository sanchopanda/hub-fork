"""Pinned models: the store in the hub's settings (core/modelpins.py) and the page's endpoint (/api/engines/pin)."""
import tests  # noqa: F401 — keep the machine's settings out, see tests/__init__.py
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from core import catalog, modelpins
from modules.web.server import Web
from platforms import current


class Store(unittest.TestCase):
    def test_pins_keep_the_order_they_were_made_in(self):
        cfg = {}
        for m in ("deepseek/deepseek-v4-pro", "opencode/big-pickle", "kimi/k3"):
            modelpins.put(cfg, "opencode", m, True)
        self.assertEqual(modelpins.read(cfg)["opencode"], ["deepseek/deepseek-v4-pro", "opencode/big-pickle", "kimi/k3"])
        modelpins.put(cfg, "opencode", "opencode/big-pickle", False)
        self.assertEqual(modelpins.read(cfg)["opencode"], ["deepseek/deepseek-v4-pro", "kimi/k3"])

    def test_a_second_pin_of_the_same_model_changes_nothing_and_an_unpin_of_a_free_one_neither(self):
        cfg = {}
        modelpins.put(cfg, "agy", "gemini-4-neon", True)
        modelpins.put(cfg, "agy", "gemini-4-neon", True)
        modelpins.put(cfg, "agy", "other", False)
        self.assertEqual(cfg["model_pins"], {"agy": ["gemini-4-neon"]})

    def test_pins_are_per_provider_and_the_last_unpin_leaves_no_key(self):
        cfg = {"title": "Hub"}
        modelpins.put(cfg, "codex", "m", True)
        modelpins.put(cfg, "agy", "m", True)
        self.assertEqual(modelpins.read(cfg), {"codex": ["m"], "agy": ["m"]})
        modelpins.put(cfg, "codex", "m", False)
        modelpins.put(cfg, "agy", "m", False)
        self.assertEqual(cfg, {"title": "Hub"})

    def test_a_bad_provider_or_id_is_refused_and_the_settings_stay(self):
        cfg = {"model_pins": {"agy": ["a"]}}
        for provider, model, why in (("nope", "a", "provider"), ("agy", "", "model"), ("agy", "-x", "model"),
                                     ("agy", "a b", "model"), ("agy", 5, "model"), ("agy", "x" * 200, "model")):
            self.assertEqual(modelpins.put(cfg, provider, model, True), (None, why), (provider, model))
        self.assertEqual(cfg, {"model_pins": {"agy": ["a"]}})

    def test_the_list_has_a_limit(self):
        cfg = {}
        for i in range(modelpins.MAX):
            self.assertIsNone(modelpins.put(cfg, "opencode", f"m{i}", True)[1])
        self.assertEqual(modelpins.put(cfg, "opencode", "more", True), (None, "limit"))
        self.assertIsNone(modelpins.put(cfg, "opencode", "m0", True)[1])   # a pin that is already there is no new one

    def test_a_hand_edited_file_is_read_with_what_is_wrong_skipped(self):
        cfg = {"model_pins": {"agy": ["a", "a", 7, "b c", "b"], "nope": ["x"], "codex": "m", "opencode": []}}
        self.assertEqual(modelpins.read(cfg), {"agy": ["a", "b"]})
        self.assertEqual(modelpins.read({"model_pins": [1]}), {})
        self.assertEqual(modelpins.read(None), {})

    def test_order_puts_the_pinned_first_in_pin_order_and_skips_a_pin_the_list_lacks(self):
        rows = [{"id": i} for i in "abcd"]
        first, rest = modelpins.order(rows, ["c", "gone", "a"])
        self.assertEqual(([m["id"] for m in first], [m["id"] for m in rest]), (["c", "a"], ["b", "d"]))


def ask(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, json.dumps(body) if body is not None else None,
              {"Host": f"127.0.0.1:{port}", "X-Hub": "1", "Content-Type": "application/json"})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, json.loads(data or b"{}")


class Endpoint(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="model-pins-")
        self.addCleanup(current.rmtree, self.state)
        self.cfg = tempfile.mkdtemp(prefix="model-pins-cfg-")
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

    def saved(self):
        try:
            with open(catalog.config_path(self.state), encoding="utf-8") as f:
                return json.load(f).get("model_pins")
        except FileNotFoundError:
            return None

    def test_a_pin_is_kept_in_the_hub_settings_and_comes_back_in_the_snapshot(self):
        code, got = ask(self.port, "POST", "/api/engines/pin", {"provider": "opencode", "model": "deepseek/deepseek-v4-pro", "on": True})
        self.assertEqual((code, got["pins"]), (200, {"opencode": ["deepseek/deepseek-v4-pro"]}))
        self.assertEqual(self.saved(), {"opencode": ["deepseek/deepseek-v4-pro"]})
        self.assertEqual(ask(self.port, "GET", "/api/snapshot")[1]["model_pins"], {"opencode": ["deepseek/deepseek-v4-pro"]})
        code, got = ask(self.port, "POST", "/api/engines/pin", {"provider": "opencode", "model": "deepseek/deepseek-v4-pro", "on": False})
        self.assertEqual((code, got["pins"], self.saved()), (200, {}, None))

    def test_a_bad_request_is_refused(self):
        for body in ({"provider": "x", "model": "m", "on": True}, {"provider": "agy", "model": "a b", "on": True},
                     {"provider": "agy", "model": "m"}):
            self.assertEqual(ask(self.port, "POST", "/api/engines/pin", body)[0], 400, body)
        self.assertIsNone(self.saved())
