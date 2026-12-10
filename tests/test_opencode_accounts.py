"""OpenCode's providers: which of them are connected (their models are shown) and what is left on their accounts
(core/opencodeaccounts.py). No request leaves the test: the HTTP asks are fakes."""
import tests  # noqa: F401 — keep the machine's settings out, see tests/__init__.py
import json
import os
import tempfile
import unittest
from unittest import mock

from core import opencodeaccounts as oa
from platforms import current

KEY_DS = "ds-" + "k" * 30
KEY_OR = "or-" + "k" * 30
MODELS = [{"id": i, "label": i, "efforts": []} for i in (
    "opencode/big-pickle", "openrouter/a/b", "openrouter/c/d", "deepseek/deepseek-v4-pro", "lmstudio/qwen", "google/gemini", "github-copilot/gpt")]
AUTH_LIST = ("\x1b[90m┌\x1b[0m  Credentials ~/.local/share/opencode/auth.json\n│\n●  DeepSeek \x1b[90mapi\x1b[0m\n│\n●  OpenRouter \x1b[90mapi\x1b[0m\n│\n"
             "└  2 credentials\n\n┌  Environment\n│\n●  GitHub Copilot \x1b[90mGH_TOKEN\x1b[0m\n│\n└  1 environment variable\n")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="oc-accounts-")
        self.addCleanup(current.rmtree, self.dir)
        self.auth = os.path.join(self.dir, "auth.json")
        self.config = os.path.join(self.dir, "opencode.json")
        env = mock.patch.dict(os.environ, {"HUB_OPENCODE_AUTH": self.auth, "HUB_OPENCODE_CONFIG": self.config})
        env.start()
        self.addCleanup(env.stop)

    def write(self, auth=None, config=None):
        if auth is not None:
            with open(self.auth, "w", encoding="utf-8") as f:
                json.dump(auth, f)
        if config is not None:
            with open(self.config, "w", encoding="utf-8") as f:
                json.dump(config, f)


def ids(models):
    return [m["id"] for m in models]


class Connected(Fixture):
    def test_only_the_providers_with_a_sign_in_the_free_ones_and_the_servers_that_answer_are_shown(self):
        self.write({"deepseek": {"type": "api", "key": KEY_DS}, "openrouter": {"type": "api", "key": KEY_OR}},
                   {"provider": {"lmstudio": {"options": {"baseURL": "http://192.0.2.7:1234"}}}})
        asked = []
        up = lambda url: asked.append(url) or True
        got = oa.only_connected(MODELS, run=lambda cmd: (1, ""), probe=up)
        self.assertEqual(ids(got), ["opencode/big-pickle", "openrouter/a/b", "openrouter/c/d", "deepseek/deepseek-v4-pro", "lmstudio/qwen"])
        self.assertEqual(asked, ["http://192.0.2.7:1234"])
        down = oa.only_connected(MODELS, run=lambda cmd: (1, ""), probe=lambda url: False)
        self.assertEqual(ids(down), ["opencode/big-pickle", "openrouter/a/b", "openrouter/c/d", "deepseek/deepseek-v4-pro"])

    def test_a_sign_in_by_oauth_counts_too(self):
        self.write({"google": {"type": "oauth", "refresh": "r", "access": "a", "expires": 1}})
        got = oa.only_connected(MODELS, run=lambda cmd: (1, ""), probe=lambda url: False)
        self.assertIn("google/gemini", ids(got))
        self.assertNotIn("deepseek/deepseek-v4-pro", ids(got))

    def test_a_provider_from_the_environment_is_found_by_opencodes_own_list(self):
        self.write({})
        got = oa.only_connected(MODELS, run=lambda cmd: (0, AUTH_LIST), probe=lambda url: False)
        self.assertIn("github-copilot/gpt", ids(got))   # "GitHub Copilot" is github-copilot
        self.assertIn("deepseek/deepseek-v4-pro", ids(got))   # the list names it too
        self.assertNotIn("google/gemini", ids(got))

    def test_a_server_that_answers_with_an_error_page_is_still_up(self):
        import http.server
        import threading

        class Page(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(401)
                self.end_headers()

            def log_message(self, *a):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Page)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertTrue(oa.answers(f"http://127.0.0.1:{server.server_address[1]}"))   # an error page is an answer
        free = http.server.HTTPServer(("127.0.0.1", 0), Page)
        port = free.server_address[1]
        free.server_close()
        self.assertFalse(oa.answers(f"http://127.0.0.1:{port}"))                       # nobody listens
        self.assertFalse(oa.answers("not a url"))

    def test_nothing_connected_leaves_the_list_as_it_is(self):
        self.write({})
        got = oa.only_connected([m for m in MODELS if m["id"].startswith("google/")], run=lambda cmd: (1, ""), probe=lambda url: False)
        self.assertEqual(ids(got), ["google/gemini"])   # an empty list would hide the models of a machine that has only an unreadable sign-in file

    def test_an_unreadable_sign_in_file_does_not_break_it(self):
        with open(self.auth, "w") as f:
            f.write("{ not json")
        got = oa.only_connected(MODELS, run=lambda cmd: (1, ""), probe=lambda url: False)
        self.assertEqual(ids(got), ["opencode/big-pickle"])


class Balances(Fixture):
    def setUp(self):
        super().setUp()
        self.write({"deepseek": {"type": "api", "key": KEY_DS}, "openrouter": {"type": "api", "key": KEY_OR},
                    "google": {"type": "oauth", "access": "a"}})
        oa.forget()
        self.addCleanup(oa.forget)
        self.sent = []

    def get(self, answers):
        def fake(url, key):
            self.sent.append((url, key))
            what = answers[url]
            if isinstance(what, Exception):
                raise what
            return what
        return fake

    DS = "https://api.deepseek.com/user/balance"
    OR = "https://openrouter.ai/api/v1/credits"

    def test_each_account_shows_what_is_left_and_the_key_goes_only_to_its_own_provider(self):
        got = oa.balances(self.dir, now=1000, get=self.get({
            self.DS: {"is_available": True, "balance_infos": [{"currency": "CNY", "total_balance": "110.50", "granted_balance": "0.00", "topped_up_balance": "110.50"}]},
            self.OR: {"data": {"total_credits": 20, "total_usage": 7.7}}}))
        self.assertEqual(got["deepseek"], {"ok": True, "label": "DeepSeek", "left": 110.5, "total": None, "currency": "CNY", "ts": 1000})
        self.assertEqual(got["openrouter"], {"ok": True, "label": "OpenRouter", "left": 12.3, "total": 20.0, "currency": "USD", "ts": 1000})
        self.assertNotIn("google", got)   # a provider with no balance API shows nothing
        self.assertEqual(sorted(self.sent), sorted([(self.DS, KEY_DS), (self.OR, KEY_OR)]))   # each key to its own host only

    def test_a_failure_is_no_data_not_zero(self):
        got = oa.balances(self.dir, now=1000, get=self.get({self.DS: OSError("down"), self.OR: {"data": {}}}))
        self.assertEqual(got["deepseek"]["ok"], False)
        self.assertNotIn("left", got["deepseek"])
        self.assertEqual(got["openrouter"]["ok"], False)

    def test_five_minutes_one_ask_and_the_cache_says_how_old_it_is(self):
        answers = {self.DS: {"balance_infos": [{"currency": "USD", "total_balance": "5.00"}]}, self.OR: {"data": {"total_credits": 1, "total_usage": 0}}}
        oa.balances(self.dir, now=1000, get=self.get(answers))
        oa.balances(self.dir, now=1000 + 299, get=self.get(answers))
        self.assertEqual(len(self.sent), 2)
        oa.balances(self.dir, now=1000 + 301, get=self.get(answers))
        self.assertEqual(len(self.sent), 4)

    def test_a_provider_without_a_key_has_no_balance_and_no_ask(self):
        self.write({"deepseek": {"type": "oauth", "access": "a"}})
        oa.forget()
        self.assertEqual(oa.balances(self.dir, now=1000, get=self.get({})), {})
        self.assertEqual(self.sent, [])

    def test_the_key_is_not_in_the_answer_or_the_error(self):
        got = oa.balances(self.dir, now=1000, get=self.get({self.DS: ValueError(f"bad {KEY_DS}"), self.OR: OSError(KEY_OR)}))
        self.assertNotIn(KEY_DS, json.dumps(got))
        self.assertNotIn(KEY_OR, json.dumps(got))

    def test_a_cheaper_key_that_cannot_read_credits_falls_back_to_its_own_limit(self):
        import urllib.error
        key = "https://openrouter.ai/api/v1/key"
        got = oa.balances(self.dir, now=1000, get=self.get({
            self.DS: {"balance_infos": []},
            self.OR: urllib.error.HTTPError(self.OR, 403, "no", {}, None),
            key: {"data": {"limit": 10, "limit_remaining": 4.25}}}))
        self.assertEqual((got["openrouter"]["left"], got["openrouter"]["total"]), (4.25, 10.0))
        self.assertEqual(got["deepseek"]["ok"], False)   # no balance in the answer — no data, not 0


class Snapshot(Fixture):
    def test_the_snapshot_carries_the_cached_balances_and_never_a_key(self):
        import http.client
        import threading
        from modules.web.server import Web
        self.write({"deepseek": {"type": "api", "key": KEY_DS}})
        state = tempfile.mkdtemp(prefix="oc-snap-")
        self.addCleanup(current.rmtree, state)
        web = Web(state)
        server = web.serve(port=0)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(web.stop.set)
        entry = {"ok": True, "label": "DeepSeek", "left": 110.5, "total": None, "currency": "CNY", "ts": 1}
        with mock.patch.object(oa, "peek", return_value={"deepseek": entry}):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", "/api/snapshot", headers={"Host": f"127.0.0.1:{port}", "X-Hub": "1"})
            body = c.getresponse().read().decode()
            c.close()
        self.assertEqual(json.loads(body)["opencode_balance"], {"deepseek": entry})
        self.assertNotIn(KEY_DS, body)


if __name__ == "__main__":
    unittest.main()
