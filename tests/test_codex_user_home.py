"""Codex in the person's own folder (hub.json `codex.home`): their sign-in and history, but of MCP servers only what the
hub granted, none of their user hooks, nothing written into their settings and no sign-out of their account. With a fake
codex (tests/fakes/fake_codex.py) whose hooks/list and config/read answer as 0.179.0 did (probes of 2026-12-24, without
a model): the person's servers and the project's are in config/read, their hooks are of source "user", the core's hook of
the command line is of source "sessionFlags"."""
import tests  # noqa: F401 — do not see the machine's settings (~/.config/hub-core), see tests/__init__.py
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

import platforms

from core import codexcli, codexmodel, journal, reducer, spool
from core.daemon import Hub
from hosts import codex_rules, codex_user
from hosts.codex import CodexHost

FAKE_CODEX = os.path.join(os.path.dirname(__file__), "fakes", "fake_codex.py")
THEIR_KEY = "/home/u/.codex/hooks.json:stop:0:0"
OWNER = {"channel": "cli", "owner": True}


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def rollout(home, thread, lines=("one",), day="2026/12/01"):
    path = os.path.join(home, "sessions", *day.split("/"), f"rollout-2026-12-01T10-00-00-{thread}.jsonl")
    write(path, "".join(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user",
                                                                      "content": [{"text": t}]}}) + "\n" for t in lines))
    return path


class Stand(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="hubcxu-")
        self.addCleanup(platforms.current.rmtree, self.state)
        self.user = os.path.join(self.state, "person", "codex")
        self.own = os.path.join(self.state, "codex-home")
        self.calls = os.path.join(self.state, "calls")
        self.argv = os.path.join(self.state, "argv")
        self.theirs = {"config.toml": 'model = "x"\n[mcp_servers.docs]\ncommand = "x"\n',
                       "hooks.json": '{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "theirs"}]}]}}',
                       "AGENTS.md": "mine\n", "auth.json": '{"tokens": 1}'}
        for name, text in self.theirs.items():
            write(os.path.join(self.user, name), text)
        cfg = os.path.join(self.state, "hub.json")
        write(cfg, json.dumps({"codex": {"home": self.user}}))
        patch = mock.patch.dict(os.environ, {"HUB_CONFIG": cfg})
        patch.start()
        self.addCleanup(patch.stop)

    def untouched(self):
        for name, text in self.theirs.items():
            self.assertEqual(read(os.path.join(self.user, name)).decode(), text, name)


class Settings(Stand):
    def test_the_persons_folder_only_when_asked(self):
        self.assertEqual(codexcli.home_of(self.state), self.user)
        for cfg, want in (({}, None), ({"codex": {"home": ""}}, None), ({"codex": {"home": self.own}}, None),
                          ({"codex": {"home": "relative"}}, None),
                          ({"codex": {"home": "user"}}, os.path.normpath(os.path.expanduser("~/.codex")))):
            self.assertEqual(codexcli.user_home(self.state, cfg), want, cfg)

    def test_the_hub_never_signs_the_person_out(self):
        with self.assertRaises(RuntimeError):
            codexcli.logout_home(self.state)
        codexcli.drop_sign_in(self.state)
        self.untouched()

    def test_the_core_model_and_take_work_in_their_folder(self):
        self.assertEqual(codexmodel.env(self.state, {"CODEX_HOME": "/elsewhere"})["CODEX_HOME"], self.user)
        write(os.path.join(self.state, "sessions", "a", "codex-threads.json"), json.dumps({"s-a": "thr-1"}))
        flags = ["-c", "hub=1"]
        with mock.patch("hosts.codex_user.command_flags", return_value=flags):
            cmd, env = codexmodel.take_command(self.state, "a", "s-a", base={}, codex="codex", cwd=self.state)
        self.assertEqual((cmd[:4], cmd[-1]), (["codex", "resume", *flags], "thr-1"))
        self.assertEqual((env["CODEX_HOME"], env["HUB_ON_CODEX"]), (self.user, "1"))   # the session's bans hold


class Host(Stand):
    def setUp(self):
        super().setUp()
        self.replies = os.path.join(self.state, "replies.json")
        core = codex_rules.hooks_json()["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.hooks = [{"key": "flags:pre_tool_use:0:0", "source": "sessionFlags", "command": core,
                       "trustStatus": "trusted"},
                      {"key": THEIR_KEY, "source": "user", "command": "theirs", "trustStatus": "trusted"}]
        self.servers = {"docs": {"command": "theirs", "env": {"TOKEN": "x"}}, "tracker": {"url": "https://x.test/mcp"},
                        "of.project": {"command": "p"}}
        self.reads = self.status = self.each = None
        self.grant = os.path.join(self.state, "grant.json")
        write(self.grant, json.dumps({"mcpServers": {"docs": {"command": "granted"}, "notes": {"command": "n"}}}))
        self.hub = None
        self.addCleanup(self.stop)

    def stop(self):
        if self.hub:
            self.hub.host.kill_server()
            time.sleep(0.2)

    def replies_file(self):
        read = [{"result": {"config": {"mcp_servers": x}}} for x in self.reads or [self.servers]]
        write(self.replies, json.dumps({
            "hooks/list": {"result": {"data": [{"hooks": self.hooks}]}},
            "config/read": read,
            "turn/interrupt": {"result": {}},
            **({"mcpServerStatus/list": self.status} if self.status else {}),
            **({"skills/list": self.each} if self.each else {})}))   # asked by every process, after its thread

    def start(self):
        self.replies_file()
        env = {"FAKE_TURN_S": "0.2", "FAKE_ARGV_DIR": self.argv, "FAKE_CODEX_CALLS": self.calls,
               "FAKE_CODEX_REPLIES": self.replies}
        self.host = CodexHost(self.state, codex=(sys.executable, FAKE_CODEX), env=env, all_sessions=True,
                              default_model="gpt-def", default_effort="low")
        self.hub = Hub(self.state, self.host, registry_dir=os.path.join(self.state, "registry"))
        self.host.tool_flags = lambda **kw: ["--mcp-config", self.grant]   # what the hub granted the session
        self.hub.start()

    def until(self, pred, timeout=10.0):
        end = time.time() + timeout
        while time.time() < end:
            self.hub.tick()
            if pred():
                return
            time.sleep(0.03)
        self.fail(f"did not wait; {self.hub.state['sessions']} {self.asked()}")

    def asked(self, method=None):
        try:
            with open(self.calls, encoding="utf-8") as f:
                got = [json.loads(x) for x in f]
        except OSError:
            return []
        return [c["params"] for c in got if c["method"] == method] if method else [c["method"] for c in got]

    def events(self, type):
        return [e for e in journal.read(self.hub.journal.path) if e["type"] == type]

    def session(self):
        spool.put(os.path.join(self.state, "spool"), "session.requested", "a", {"cwd": self.state, "session_id": "s-a"})

    def idle(self):
        return self.hub.state["sessions"].get("a", {}).get("state") == "idle"

    def say(self, text):
        before = set(self.hub.state["messages"])
        spool.put(os.path.join(self.state, "spool"), "message.received", None, {"to": "a", "text": text})
        self.until(lambda: set(self.hub.state["messages"]) - before)
        (mid,) = set(self.hub.state["messages"]) - before
        self.until(lambda: self.hub.state["messages"][mid]["state"] == "delivered" and self.idle())

    def isolated(self, params):
        config = params["config"]
        mcp = config["mcp_servers"]
        self.assertEqual({k for k, v in mcp.items() if v != {"enabled": False}}, {"hub_docs", "notes"})
        self.assertEqual({k for k, v in mcp.items() if v == {"enabled": False}}, set(self.servers))
        self.assertEqual(mcp["hub_docs"]["command"], "granted")
        self.assertNotIn("env", mcp["hub_docs"])   # nothing of the person's "docs" merged into the grant
        self.assertEqual(config["hooks"]["state"][THEIR_KEY], {"enabled": False})
        self.assertTrue(config["hooks"]["PreToolUse"])
        self.assertEqual(config["notify"], [])

    def test_a_thread_opens_with_only_the_grants_and_nothing_is_written(self):
        self.start()
        self.session()
        self.until(self.idle)
        self.say("hi")
        (params,) = self.asked("thread/start")
        self.isolated(params)
        asked = self.asked()
        self.assertLess(asked.index("config/read"), asked.index("thread/start"))
        self.assertEqual(self.asked("config/read")[0], {"cwd": self.state})
        (dump,) = [json.load(open(os.path.join(self.argv, n))) for n in os.listdir(self.argv) if n.startswith("codex-a-")]
        self.assertEqual((dump["env"]["CODEX_HOME"], dump["env"]["HUB_ON_CODEX"]), (self.user, "1"))
        self.assertIn("notify=[]", dump["argv"])
        self.assertFalse([a for a in dump["argv"] if a.startswith("mcp_servers")])
        self.untouched()
        self.assertFalse(os.path.exists(os.path.join(self.own, "config.toml")))

    def test_an_untrusted_core_hook_opens_no_thread(self):
        self.hooks[0]["trustStatus"] = "untrusted"
        self.start()
        self.session()
        self.until(lambda: self.hub.state["sessions"].get("a", {}).get("state") == "failed")
        self.assertEqual(self.asked("thread/start"), [])

    def test_a_run_without_a_thread_config_gets_the_same_things_switched_off(self):
        """The critic's `codex exec` and `hub take`'s `codex resume`: no config.toml of the hub carries its pins there."""
        self.start()
        env = {**os.environ, "CODEX_HOME": self.user, "FAKE_CODEX_REPLIES": self.replies}
        flags = codex_user.command_flags([sys.executable, FAKE_CODEX], env, self.state)
        given = [flags[i + 1] for i, f in enumerate(flags) if f == "-c"]
        self.assertLessEqual({"features.plugins=false", "features.remote_plugin=false", "features.apps=false",
                              "features.memories=false", "notify=[]"}, set(given))
        (off,) = [g for g in given if g.startswith("mcp_servers=")]
        self.assertEqual(off.count("enabled"), len(self.servers))
        self.assertTrue([g for g in given if g.startswith("hooks.state=") and json.dumps(THEIR_KEY) in g])

    def test_the_bus_liaison_gets_no_server_at_all_and_keeps_its_sandbox(self):
        self.start()
        self.assertEqual(self.host.spawn("liaison", "s-l", cwd=self.state, liaison=True), "spawned")
        self.until(lambda: self.asked("thread/start"))
        (params,) = self.asked("thread/start")
        self.assertEqual(params["config"]["mcp_servers"], {name: {"enabled": False} for name in self.servers})
        self.assertEqual((params["sandbox"], params["config"]["web_search"]), ("workspace-write", "disabled"))
        self.assertEqual(params["config"]["hooks"]["state"][THEIR_KEY], {"enabled": False})

    def starts(self, server):
        """Codex says a server starts, as 0.179.0 does."""
        proc = self.host.procs["a"]
        self.host.inbox.put(("a", {"method": "mcpServer/startupStatus/updated",
                                   "params": {"name": server, "status": "starting"}, "_popen": proc.popen}, time.time()))

    def ticks(self, seconds=1.0):
        end = time.time() + seconds
        while time.time() < end:
            self.hub.tick()
            time.sleep(0.03)

    def running(self):
        self.start()
        self.session()
        self.until(self.idle)
        self.say("hi")
        return self.host.procs["a"].popen.pid

    def test_a_server_added_since_the_launch_gives_the_session_a_new_process(self):
        with_late = {**self.servers, "late": {"command": "l"}}
        self.reads = [self.servers, with_late]   # config/read of a process: at its launch, then
        first = self.running()
        thread = self.host.procs["a"].thread
        self.servers, self.reads = with_late, None
        self.replies_file()                      # what the next process reads
        self.starts("late")
        self.until(lambda: self.host.procs.get("a") and self.host.procs["a"].popen.pid != first and self.idle()
                   and self.asked("thread/resume"))
        (changed,) = self.events("session.mcp_changed")
        self.assertEqual(changed["data"]["servers"], ["late"])
        params = self.asked("thread/resume")[-1]
        self.assertEqual(params["threadId"], thread)
        self.isolated(params)
        self.say("again")

    def test_a_server_that_starts_while_the_list_is_the_same_restarts_nothing(self):
        """A built-in one, a layer that config/read does not show, a later Codex that ignores the switch-off: a new
        process would start it too."""
        first = self.running()
        for server in ("tracker", "built_in"):
            self.starts(server)
        self.until(lambda: len(self.asked("config/read")) >= 3)   # the launch's and one per name
        self.say("again")
        self.assertEqual((self.events("session.mcp_changed"), self.host.procs["a"].popen.pid), ([], first))

    def test_the_same_server_does_not_restart_the_session_twice_in_a_row(self):
        """Every process reads the list without "late" at its launch and with it afterwards, and "late" starts in it."""
        self.reads = [self.servers, {**self.servers, "late": {"command": "l"}}]
        self.each = {"result": {"data": []}, "notes": [
            {"method": "mcpServer/startupStatus/updated", "params": {"name": "late", "status": "starting"}}]}
        self.start()
        self.session()
        self.until(lambda: self.events("session.mcp_changed") and len(self.asked("thread/resume")
                   + self.asked("thread/start")) >= 2 and len(self.asked("skills/list")) >= 2)
        self.ticks(1.5)
        self.assertEqual(len(self.events("session.mcp_changed")), 1)
        self.assertEqual(len(self.asked("thread/resume") + self.asked("thread/start")), 2)
        self.say("again")

    def test_an_ungranted_server_in_the_status_restarts_only_on_a_changed_list(self):
        self.status = {"result": {"data": [{"name": "built_in", "tools": {"x": {}}}]}}
        self.start()
        self.session()
        self.until(lambda: self.idle() and len(self.asked("config/read")) >= 2)
        self.say("hi")
        self.assertEqual(self.events("session.mcp_changed"), [])
        self.assertEqual(len(self.asked("thread/start")), 1)

    def test_history_of_the_hubs_folder_comes_along_at_resume(self):
        thread = "019f0000-0000-7000-8000-000000000001"
        old = rollout(self.own, thread)
        write(os.path.join(self.state, "sessions", "a", "codex-threads.json"), json.dumps({"s-a": thread}))
        self.start()
        self.assertEqual(self.host.spawn("a", "s-a", resume=True, cwd=self.state), "spawned")
        self.until(lambda: self.asked("thread/resume") or self.asked("thread/start"))
        self.assertEqual(self.asked("thread/start"), [])
        self.assertEqual(self.asked("thread/resume")[0]["threadId"], thread)
        new = os.path.join(self.user, os.path.relpath(old, self.own))
        self.assertEqual(read(new), read(old))


class Restart(unittest.TestCase):
    """session.mcp_changed in the core: the new process comes when nothing is cut by it."""

    def setUp(self):
        self.st, self.seq, self.actions = reducer.empty(), 0, []
        self.ev("session.requested", "a", cwd="/w", session_id="s-a", **OWNER)
        self.ev("session.started", "a")
        self.st["sessions"]["a"]["has_history"] = True
        self.actions = []

    def ev(self, type, entity=None, **data):
        self.seq += 1
        self.st, acts, why = reducer.reduce(self.st, {"seq": self.seq, "ts": 1000 + self.seq, "type": type,
                                                      "entity": entity, "data": data})
        self.actions += acts
        return why

    def did(self):
        return [a["do"] for a in self.actions if a["do"] in ("type", "release", "spawn")]

    def typed(self, text="task"):
        self.ev("message.received", None, to="a", text=text, **OWNER)
        (mid,) = [k for k, m in self.st["messages"].items() if m["text"] == text]
        return mid

    def changed(self):
        self.ev("session.mcp_changed", "a", servers=["late"])

    def test_a_turn_under_way_is_not_cut(self):
        mid = self.typed()
        self.ev("turn.started", "a", marker=mid)
        self.actions = []
        self.changed()
        self.assertEqual(self.did(), [])
        self.ev("turn.result", "a", text="done", subtype="success")
        self.assertEqual(self.did(), ["release", "spawn"])

    def test_a_line_typed_and_not_yet_a_turn_is_neither_cut_nor_typed_again(self):
        mid = self.typed()
        self.actions = []
        self.changed()
        self.assertEqual((self.did(), self.st["messages"][mid]["state"]), ([], "typing"))
        self.ev("turn.started", "a", marker=mid)
        self.ev("turn.result", "a", text="done", subtype="success")
        self.assertEqual((self.did(), self.st["messages"][mid]["state"]), (["release", "spawn"], "delivered"))

    def test_background_work_is_not_cut_and_a_message_goes_to_the_new_process(self):
        self.ev("session.background", "a", tasks=[{"id": "b1", "kind": "bash", "title": "tools/test.py"}])
        self.actions = []
        self.changed()
        self.assertEqual(self.did(), [])
        mid = self.typed()
        self.assertEqual(self.did(), ["release", "spawn"])
        self.assertEqual(self.st["messages"][mid]["state"], "queued")


class History(Stand):
    def test_apply_copies_and_rollback_keeps_what_went_on(self):
        from core import codexhistory
        a, b, c = (rollout(self.own, f"019f0000-0000-7000-8000-00000000000{n}") for n in (1, 2, 3))
        mine = rollout(self.user, "019f0000-0000-7000-8000-000000000009", lines=("theirs",))
        there = lambda path: os.path.join(self.user, os.path.relpath(path, self.own))  # noqa: E731
        dry = codexhistory.plan(self.state, self.user)
        self.assertFalse(os.path.exists(there(a)))
        self.assertEqual([row[0] for row in dry], ["new"] * 3)
        codexhistory.apply(self.state, self.user)
        codexhistory.apply(self.state, self.user)   # again: nothing changes
        self.assertEqual(read(there(a)), read(a))
        # b goes on in the person's folder, c in both, each its own way
        with open(there(b), "a", encoding="utf-8") as f:
            f.write("more\n")
        longer = read(there(b))
        for path, tail in ((there(c), "x\n"), (c, "y\n")):
            with open(path, "a", encoding="utf-8") as f:
                f.write(tail)
        codexhistory.rollback(self.state, go=True)
        self.assertFalse(os.path.exists(there(a)))
        self.assertFalse(os.path.exists(there(b)))
        self.assertEqual(read(b), longer)          # its turns came back
        self.assertTrue(os.path.exists(there(c)))  # diverged: both stay
        self.assertTrue(os.path.exists(mine))      # never the hub's
        self.untouched()


if __name__ == "__main__":
    unittest.main()
