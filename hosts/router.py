"""The engine router: one host for the core, one real host per engine behind it (fork stage 2).

It generalises what `hosts/codex.MuxHost` did for two engines. A session goes to the host of the provider its model names
(core/engines.provider_of); no model chosen — the default host. A change of provider is a new process on the other host
(each engine has its own conversation); the old process is stopped first, so a session never has two.

The router only forwards. What an engine can do is the engine's passport (core/engines.caps) and its host's own code:
nothing here asks which engine it is beyond the name that picks the host.
"""
from core import engines


class EngineMissing(RuntimeError):
    """A session's model names an engine this hub has no host for (not installed, not switched on): one refusal in the
    journal's host.error with the reason, not a launch of the wrong engine."""


class EngineRouter:
    kind = "stream"   # for the core — the same actions as stream-json
    codex_models = False   # set by a subclass (hosts/codex.MuxHost) whose half knows codex/… models

    def __init__(self, hosts, default, alias=None):
        """hosts: {key: host}; default: the key of the host for sessions without a model of their own; alias:
        {provider: key} where a host's key is not its provider's name (MuxHost keeps "stream" for claude)."""
        object.__setattr__(self, "hosts", dict(hosts))
        object.__setattr__(self, "default", default)
        object.__setattr__(self, "alias", dict(alias or {}))
        object.__setattr__(self, "where", {})   # session name -> the key of the host that has its process
        object.__setattr__(self, "held", [])    # lines read after the poll moment (stamped): to the next poll
        first = self.hosts[default]
        if isinstance(getattr(first, "env_missing", None), dict):   # one record for hubd (host.done without),
            for key, host in self.hosts.items():                      # whichever host launched it
                if host is not first:
                    host.env_missing = first.env_missing

    # --- the hub's wiring reaches every host -------------------------------------------------------------------------
    def __getattr__(self, attr):
        return getattr(self.hosts[self.default], attr)

    def __setattr__(self, attr, value):   # hubd plugs in modules, tool_flags, session_env — into all of them
        for host in self.hosts.values():
            setattr(host, attr, value)

    # --- who runs a session ------------------------------------------------------------------------------------------
    def hub_model(self):
        """The hub's own model (hub.json `model`): which engine a session with no model of its own runs on, and which model."""
        cfg = getattr(self.hosts[self.default], "hub_config", None)
        try:
            own = (cfg() or {}).get("model") if callable(cfg) else None
        except (OSError, ValueError, AttributeError):
            own = None
        return own if isinstance(own, str) else ""

    def key_for(self, model, liaison=False):
        """The key of the host a session with this model goes to; the bus liaison always goes to the default host. A
        provider with no host here is EngineMissing."""
        key = engines.route_key(model, self.routing(), liaison)
        if key not in self.hosts:
            raise EngineMissing(f"the model {model!r} runs on {engines.provider_of(model)}, which this hub has no host for "
                                f"(have: {', '.join(sorted(self.hosts))})")
        return key

    def routing(self):
        """The router's declarative inputs, also recorded by the core for grant decisions and replay."""
        return {"default": self.default, "alias": dict(self.alias), "hosts": sorted(self.hosts),
                "model": self.hub_model()}

    def host_of(self, name):
        return self.where.get(name)

    def _h(self, name):
        return self.hosts[self.where.get(name) or self.default]

    def prepare_codex(self, home):   # the Codex account pool's folders belong to the Codex host
        return self.hosts["codex"].prepare_codex(home)

    # --- the host's calls --------------------------------------------------------------------------------------------
    def spawn(self, name, session_id, **kw):
        model, to = engines.route_choice(kw.get("model"), self.routing(), bool(kw.get("liaison")))
        if model:
            kw["model"] = model
        if to not in self.hosts:
            self.key_for(model, bool(kw.get("liaison")))  # the named refusal
        was, old = self.where.get(name), self._h(name)
        proc = old.procs.get(name)
        if was and was != to and proc is not None and not proc.leaving:
            # a model change normally comes after release (the spawn waits for the exit, leaving); a live one is stopped here.
            # A leaving one finishes in its host's thread: its host.done release comes through stamped below
            old.kill(name)
            old.procs.pop(name, None)
        self.where[name] = to
        return self.hosts[to].spawn(name, session_id, **kw)

    def alive(self, name):
        return self._h(name).alive(name)

    def info(self, name):
        return self._h(name).info(name)

    def leaving(self, name, session_id=None):
        """A released process of this session on any host (daemon.wait_release reads it from the class)."""
        return any(h.leaving(name, session_id) for h in self.hosts.values())

    def liaison_settings(self):
        return self.hosts[self.default].liaison_settings()   # the liaison always goes to the default host (spawn above)

    def sessions(self):
        return [n for h in self.hosts.values() for n in h.sessions()]

    def stamped(self):
        """One poll moment for all: the default host is polled first, so its moment is the earlier one; lines the others
        read after it wait for the next poll — daemon.collect takes the mailbox hooks up to the moment, and a hook before a
        line must not come after it."""
        until, lines = self.hosts[self.default].stamped()
        more = [f for key, h in self.hosts.items() if key != self.default for f in h.stamped()[1]]
        lines = sorted(self.held + lines + more, key=lambda f: f[0])
        object.__setattr__(self, "held", [f for f in lines if f[0] > until])
        return until, [f for f in lines if f[0] <= until]

    def poll(self):
        return [f[1:] for f in self.stamped()[1]]

    def reap(self, pid, session_id):
        # each host knows only its own processes (claude: the session id in the command line, Codex: the tree marker)
        return any(h.reap(pid, session_id) for h in self.hosts.values())

    def resumable(self, name, sess):
        """Whether the session's next process continues its conversation here: as spawn routes (an engine with no host —
        not ours, None)."""
        try:
            model, key = engines.route_choice(sess.get("model"), self.routing(), bool(sess.get("liaison")))
            self.key_for(model, bool(sess.get("liaison")))
        except EngineMissing:
            return None
        resumable = getattr(self.hosts[key], "resumable", None)
        return resumable(name, sess) if resumable else None

    def shutdown(self, wait=8.0, final=False):
        for h in self.hosts.values():
            h.shutdown(wait, final)

    def kill_server(self):
        for h in self.hosts.values():
            h.kill_server()


for _do in ("type", "respond", "recap", "compact", "interrupt", "release", "kill", "end_tree", "mcp_status", "mcp_set",
            "mcp_reconnect", "mcp_login", "mcp_callback", "mcp_login_poll"):
    setattr(EngineRouter, _do, (lambda do: lambda self, name, *a, **kw: getattr(self._h(name), do)(name, *a, **kw))(_do))
