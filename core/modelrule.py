"""Executor model and effort by kind of work (owner decision 2026-10-13: sessions name the kind, the model comes from settings).
A session that brings up an executor names only the kind — `--work normal|risky`; the model/effort pair is taken by the core from
`executors.<kind>` in hub.json (Settings → Main → Advanced → Executors). Empty — the flag is not passed, and claude uses the model of
its endpoint (for people with custom models behind their own address the opus alias may not be found). A session without --work is
refused with the rule (agent-dev run 2026-10-13: without a refusal, whoever did not read the help never learns the rule)."""
import os
import re
import time

from core import catalog, engines
from core.catalog import EFFORTS

MODELS = list(catalog.MODELS)
MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")   # a Codex model name (also core/codexcli: model/list)
# kind, how it is labelled, when it applies; risky goes first and with "even a precise edit" (a point edit of a live
# session's permissions used to be counted as simple work). A reader gets them through the catalog (rule: risky_when)
LABELS = [
    ("risky", "risky work", "prod, money, clients, access, deleting data, architecture, editing instructions, "
                            "a non-obvious bug, long autonomous work, even an exact edit in them"),
    ("normal", "everything else", "the hub and the sessions' rules are checked on Opus with effort medium"),
]


def codex_only(cfg):
    """Codex (experimental): the hub is entirely on Codex (hub.json "host": "codex") — executor pairs are
    Codex ones: a model is codex/<model> or empty (the hub's Codex model, "codex.model"); Claude names do not apply."""
    return (cfg or {}).get("host") == "codex"


def model_ok(model, cfg):
    """Whether a pair may name this model on this hub (empty too: no model given)."""
    if model == "":
        return True
    if codex_only(cfg):
        return isinstance(model, str) and model.startswith("codex/") and bool(MODEL_ID.match(model[6:]))
    return catalog.known_model(model, catalog.codex_host(cfg))


def codex_listed(state_dir=None, fresh=False):
    """The ids of the hub's Codex models in Codex's order (model/list as core/codexcli keeps it for the page); [] — not
    read yet. fresh: also whether the list is younger than a codex update may make it (codexcli.MODELS_MAX_AGE)."""
    from core import codexcli
    if state_dir is None:
        from core.daemon import default_state_dir
        state_dir = default_state_dir()
    listed, ts = codexcli.models(state_dir)
    ids = [m["id"] for m in listed or []]
    return (ids, bool(ts) and time.time() - ts < codexcli.MODELS_MAX_AGE) if fresh else ids


# the Codex family for risky work, as opus is on Claude: model/list calls Astra "Frontier intelligence for the most
# demanding work", Sol (Codex's default) the workhorse; not its smaller variants
DEEP, SMALL = "astra", {"mini", "nano", "lite", "small"}


def deep(ids):
    """The first listed model of the DEEP family, or None."""
    return next((i for i in ids if DEEP in (w := set(i.lower().split("-"))) and not w & SMALL), None)


def _provider_examples(provider, cache_kind, state_dir):
    """Up to three cached `<provider>/<id>` examples from disk, or "" when no cache exists (never runs a subprocess)."""
    if not state_dir or not cache_kind:
        return ""
    if cache_kind == "codexcli":
        ids = codex_listed(state_dir)
    else:
        from core import enginecatalog
        listed, _ = enginecatalog._cached(state_dir, provider)
        ids = [m["id"] for m in (listed or []) if isinstance(m, dict) and m.get("id")]
    return ", ".join(f"{provider}/{i}" for i in ids[:3]) if ids else ""


def claude_names(state_dir):
    """The Claude models a command may name, for its refusals: as Claude Code lists them, else the standard aliases."""
    from core import enginecatalog
    return [m["id"] for m in enginecatalog.claude_models(state_dir)[0]]


def incomplete_provider(model, state_dir=None, tr=None):
    """Refusal when a typed model names only a provider (or an empty/incomplete model after the slash), else None.
    Used by CLI commands and `/api/session/model` so `agy` or `opencode/` never writes a broken `<provider>/` into state."""
    from core import i18n
    bad = engines.missing_model(model)
    if not bad:
        return None
    t = tr or i18n.t
    text = str(model or "").strip()
    provider, form, cache_kind = bad
    form = form or ", ".join(claude_names(state_dir))
    examples = _provider_examples(provider, cache_kind, state_dir)
    if examples:
        return t("cli.model.provider_needs_model", model=text, provider=engines.NAMES[provider],
                 form=form, examples=examples)
    return t("cli.model.provider_needs_model_form", model=text, provider=engines.NAMES[provider], form=form)


def codex_name(model, cfg, state_dir=None, host=None, claude_route=None):
    """`hub session model`, `--model` on a hub with the Codex host -> (the model for the core, None) or (None, refusal).
    The host takes only codex/<id>: a bare id of a listed model gets the prefix (the help used to name only Claude's
    models, and a session that typed the bare id was refused). On a hub entirely on Codex a Claude name is refused too,
    the list read or not: the host would silently run the hub's model. codex/<id> not in a list older than
    codexcli.MODELS_MAX_AGE goes as typed (a codex update may have brought the model), and a bare one gets the prefix;
    a malformed one never. Until model/list is read — a bare id as typed, the core checks the form. A Claude hub — as
    typed. host: whether the hub has the Codex host (the core's mark codex.host; None — by hub.json and HUB_CODEX).
    claude_route: the recorded router's ability to route a Claude model to Claude, if known; this takes priority over
    the global host setting, which may still describe the previous configuration."""
    cfg = cfg or {}
    why = incomplete_provider(model, state_dir)
    if why:
        return None, why
    if model not in ("", "default") and engines.parse(model).provider not in engines.GATED:   # agy, opencode
        return engines.normalize(model)[0], None
    if not (catalog.codex_host(cfg) if host is None else host) or model in ("", "default"):
        return model, None
    own = (cfg.get("codex") or {}).get("model") if isinstance(cfg.get("codex"), dict) else None
    ids, fresh = codex_listed(state_dir, fresh=True)
    ids += [own] if isinstance(own, str) and MODEL_ID.match(own) and own not in ids else []
    bare = model[len("codex/"):] if model.startswith("codex/") else model
    if bare in ids:
        return f"codex/{bare}", None
    claude = catalog.known_model(model) and not model.startswith("codex/")
    mixed = not codex_only(cfg) if claude_route is None else claude_route
    if claude and mixed:   # the recorded router can send Claude choices to Claude
        return model, None
    formed = bool(MODEL_ID.match(bare))
    if not claude and formed and ids and not fresh:   # the list may predate the model: the host refuses what Codex lacks
        return f"codex/{bare}", None
    if not claude and not ids and (formed or not model.startswith("codex/")):   # nothing to compare with: the core decides
        return model, None
    from core import i18n
    examples = ", ".join([f"codex/{i}" for i in ids[:3]] or ["codex/<id>"])
    examples += f" (Claude: {', '.join(claude_names(state_dir))})" if mixed else ""
    return None, i18n.t("cli.model.codex_unknown", model=model, examples=examples)


def DEFAULTS(cfg=None, ids=None):   # noqa: N802 — read on every access: the hub environment may change
    """Default pairs: own endpoint (ANTHROPIC_BASE_URL, except the account gateway into the API) or model (ANTHROPIC_MODEL) — empty, otherwise normal sonnet/high, risky opus/medium
    (owner decision 2026-10-13). The environment is the same as that of the sessions' claude: its own plus the Claude Code settings env (catalog.user_env) —
    otherwise the page and the owner's terminal would compute by one, and the sessions by another (review 2026-10-13).
    A hub entirely on Codex: normal — the hub's Codex model with medium; risky — high on the deep family of its
    model/list (ids, read when not given), as opus on Claude: the hub's model is Codex's workhorse by default, and
    risky work got it too (18.11); none listed — the hub's model."""
    if codex_only(cfg):
        top = deep(codex_listed() if ids is None else ids)
        return {"normal": ("", "medium"), "risky": (f"codex/{top}" if top else "", "high")}
    env = {**os.environ, **catalog.user_env()}   # read here, never given to a program
    own = env.get("ANTHROPIC_BASE_URL") and not _gateway_to_api(env)
    if own or env.get("ANTHROPIC_MODEL"):   # the person's own model — leave it alone
        return {"normal": ("", ""), "risky": ("", "")}
    return {"normal": ("sonnet", "high"), "risky": ("opus", "medium")}


def own_endpoint(env):
    """The environment has an own ANTHROPIC_BASE_URL: not the hub's account gateway into the API — the test DEFAULTS
    makes inline (core/catalog.own_provider for the core's own model calls)."""
    return bool(env.get("ANTHROPIC_BASE_URL")) and not _gateway_to_api(env)


def _gateway_to_api(env):
    """ANTHROPIC_BASE_URL is the hub's account gateway (built-in or from a login module: the session environment is one,
    core/profiles through), and it sends to the Anthropic API: this is not the person's own endpoint (23.10: normal
    executors from sessions on the gateway went to the session's model). Recognised by the mark that through sets along
    with the address; an address from Claude Code settings that overrode the gateway address is the person's own."""
    from core import profiles
    on = (env.get("ANTHROPIC_BASE_URL") == os.environ.get("ANTHROPIC_BASE_URL") and
          profiles.SECRET_HEADER in os.environ.get("ANTHROPIC_CUSTOM_HEADERS", ""))
    return on and os.environ.get(profiles.UPSTREAM_ENV, "").rstrip("/") == profiles.UPSTREAM


def pair(work, cfg):
    """(model, effort) for a kind of work: as set in settings (empty is also an answer: do not pass), otherwise the default."""
    every = (cfg or {}).get("executors")
    own = every.get(work) if isinstance(every, dict) else None
    own = own if isinstance(own, dict) else {}
    model, effort = DEFAULTS(cfg)[work]
    if "model" in own and model_ok(own["model"], cfg):   # and the full claude-… id
        model = own["model"]
    if "effort" in own and (own["effort"] in EFFORTS or own["effort"] == ""):
        effort = own["effort"]
    return model, effort


def any_pairs(cfg):
    """Whether any agent has its own pair (`executors.agents` holds anything): without it nothing below is looked up."""
    every = (cfg or {}).get("executors")
    held = every.get("agents") if isinstance(every, dict) else None
    return bool(held) and isinstance(held, dict)


def own(raiser, cfg):
    """The pair of the executors of one agent: `executors.agents.<agent>` in hub.json, e.g. {"model": "opus", "effort":
    "high"}. It outranks the kind of work (an agent whose executors should always run on one pair). None: not set."""
    every = (cfg or {}).get("executors")
    agents = every.get("agents") if isinstance(every, dict) else None
    mine = agents.get(raiser) if isinstance(agents, dict) and raiser else None
    if not isinstance(mine, dict):
        return None
    model, effort = mine.get("model") or "", mine.get("effort") or ""
    model = model if model_ok(model, cfg) else ""
    effort = effort if effort in EFFORTS else ""
    return {**({"model": model} if model else {}), **({"effort": effort} if effort else {})} or None


LEVELS = {e for c in engines.CAPS.values() for e in c.efforts}


def clean_pairs(raw):
    """{"normal" | "risky": {model, effort}, "agents": {agent: {model, effort}}} with only what is named: an empty value,
    another type or a level no engine has is left out. Whether the hub knows the model is asked at the launch."""
    def one(p):
        p = p if isinstance(p, dict) else {}
        model, effort = p.get("model"), p.get("effort")
        return {**({"model": model} if isinstance(model, str) and model.strip() == model and 0 < len(model) <= 120 else {}),
                **({"effort": effort} if isinstance(effort, str) and effort in LEVELS else {})}
    raw = raw if isinstance(raw, dict) else {}
    agents = raw.get("agents") if isinstance(raw.get("agents"), dict) else {}
    out = {k: one(raw.get(k)) for k in ("normal", "risky")}
    out["agents"] = {a: got for a, p in agents.items() if isinstance(a, str) and (got := one(p))}
    return {k: v for k, v in out.items() if v}


def pairs_from(cfg):
    """The owner's executor pairs as hub.json names them — no defaults, no economy pair: what is not set is inherited. The
    core gets them as the owner.settings fact and applies them in launch()."""
    return clean_pairs((cfg or {}).get("executors"))


def _usable(st, model):
    """A model string of a pair the hub knows: Claude's and Codex's by the core's gate, the others by their form."""
    return not engines.missing_model(model) and (engines.parse(model).provider not in engines.GATED
                                                 or catalog.known_model(model, catalog.codex_state(st)))


def launch(st, run, raiser, levels=None):
    """What an executor's request adds to the model and level the owner named in it (run: model, effort, work):
    ({model, effort}, whether the setting gave any of it). The one place that chooses, for the command, a route and the
    queue. Field by field: the owner's word (already in run), the pair of the raiser's agent (executors.agents), the pair
    of the kind of work (no kind — normal), the choice of whoever raised it. A pair with a model of another provider than
    the executor's own (the named model's, else the raiser's) is passed over whole: the setting never changes the
    provider. levels: the levels the chosen model has, from its engine's list (the daemon's fact); None — not known, the
    engine's levels decide. Read when the executor rises: the raiser may have moved while the request waited."""
    out, named = {}, {k: run[k] for k in ("model", "effort") if run.get(k)}
    up = (st.get("sessions") or {}).get(raiser or "") or {}
    pairs = (st.get("owner") or {}).get("pairs") or {}
    if pairs:
        choice = engines.parse(named.get("model"))
        provider = choice.provider or engines.next_provider(st, up)
        kind = run.get("work") if run.get("work") in ("normal", "risky") else "normal"
        for p in ((pairs.get("agents") or {}).get(agent_of(st, raiser)), pairs.get(kind)):
            model, effort = (p or {}).get("model") or "", (p or {}).get("effort") or ""
            if model and (not _usable(st, model) or engines.provider_of(model) != provider):
                continue
            model, effort = engines.normalize(model, effort)
            if model and "model" not in named and "model" not in out:
                out["model"] = model
            if effort and effort in engines.caps(provider).efforts and (levels is None or effort in levels) \
                    and not (named.get("effort") or choice.effort or out.get("effort")):
                out["effort"] = effort
    own = bool(out)
    for k in ("model", "effort"):   # not named and not set: the choice of whoever raised it (design §8.4)
        if k not in named and k not in out and up.get(k):
            out[k] = up[k]
    return out, own and "model" not in named or bool(up.get("model_pair") and "model" not in named
                                                     and out.get("model") == up.get("model"))


def agent_of(st, name):
    """Whose executors the session `name` raises with hub task run — the key of own(): the session itself, or, when it
    is an executor (role executor without a backlog), the lead on top of its chain (raised_by up to an agent, a
    direction or the hub). The owner (name None) and an executor the owner raised are the hub's. A chain that breaks (a
    raiser gone or removed) or loops stops at `name` itself."""
    from core import minihub   # lazily: the pair rules do not pull the mini-hub module in for everyone who imports them
    sessions = (st or {}).get("sessions") or {}
    hub = next((n for n, x in sessions.items()   # as reducer._hub
                if x.get("kind") == "hub" and x.get("state") not in ("closed", "failed")), None)
    if not name:
        return hub
    seen, at = {name}, name
    while True:
        sess = sessions.get(at)
        if not minihub.runner(sess):
            return at
        up = sess.get("raised_by")
        if not up:
            return hub or name
        if up in seen or (sessions.get(up) or {}).get("state", "removed") == "removed":
            return name
        seen.add(up)
        at = up


def _rank(model, effort):
    """Price of a pair for comparison: model family, then effort; empty (endpoint model, Claude Code effort) — the most expensive."""
    m = str(model or "")
    family = next((i for i, f in enumerate(("haiku", "sonnet", "opus", "fable")) if f in m), 9)
    return family, EFFORTS.index(effort) if effort in EFFORTS else len(EFFORTS)


def economy(cfg, mine=None):
    """Limit-saving pair for `--work normal` (spec "mini-hub", §4; owner decision 2026-10-15) — {model, effort} or
    None: no downgrade. From "Settings → Main → Advanced → Executors" (executors.economy), sonnet/medium by default; own endpoint
    or model — empty (the sonnet alias may not exist there), only the queue. If the normal pair is already no more expensive, it stays.
    mine is the agent's own pair (own()): what it sets is the agent's choice and is not lowered, the rest is."""
    every = (cfg or {}).get("executors")
    own = every.get("economy") if isinstance(every, dict) else None
    own = own if isinstance(own, dict) else {}
    model, effort = ECONOMY(cfg)
    if "model" in own and model_ok(own["model"], cfg):
        model = own["model"]
    if "effort" in own and (own["effort"] in EFFORTS or own["effort"] == ""):
        effort = own["effort"]
    if not (model or effort) or _rank(model, effort) >= _rank(*pair("normal", cfg)):
        return None
    mine = mine or {}
    return {**({"model": model} if model and "model" not in mine else {}),
            **({"effort": effort} if effort and "effort" not in mine else {})} or None


def ECONOMY(cfg=None):   # noqa: N802 — like DEFAULTS: the hub environment may change
    """Default saving pair: own endpoint or model — empty (no downgrade), otherwise sonnet/medium. A hub entirely on
    Codex — empty: only what "Settings" name (the Claude pair does not apply there)."""
    return ("", "") if codex_only(cfg) or DEFAULTS()["normal"] == ("", "") else ("sonnet", "medium")


def pin(work, cfg, mine=None, task=None):
    """`--work` → the executor's model and effort (empty is not passed); an unknown kind — None. mine is the raiser's
    own pair (own()): what it sets replaces the kind's, and what it lacks (or has wrong) stays from the kind. Without
    --work the base is the pair the task already has (task: a risky task keeps its opus), else the kind the task has
    (its pair may be empty), `normal` if it has none."""
    if work is not None and work not in ("normal", "risky"):
        return None   # a typo is refused for an agent with its own pair too
    named = work is None and any((task or {}).get(k) for k in ("model", "effort"))
    had = (task or {}).get("work")
    had = had if had in ("normal", "risky") else None   # the kind a task was raised with, when --work is not given
    if work is None and not mine and (named or not had):
        return {} if named else None   # the task already names its pair: nothing to add; no pair and no kind: refused
    model, effort = ((task or {}).get("model") or "", (task or {}).get("effort") or "") if named else pair(work or had or "normal", cfg)
    model, effort = (mine or {}).get("model", model), (mine or {}).get("effort", effort)
    return {**({"model": model} if model else {}), **({"effort": effort} if effort else {})}


def rule(cfg, width=118):
    """The rule as one paragraph wrapped by words; risky goes first. In the reader's language (`hub task run` help and
    refusal: a session's process reads English, the owner's terminal his language)."""
    from core import i18n

    held = pairs_from(cfg)

    def show(work):   # only what the owner set: with nothing set the executor takes its raiser's choice (launch)
        return ", ".join((held.get(work) or {}).values()) or i18n.t("core.modelrule.same")
    text = i18n.t("core.modelrule.rule", risky=i18n.t("core.modelrule.risky_when"), risky_pair=show("risky"),
                  normal_pair=show("normal"))
    lines, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = ""
        line = f"{line} {word}" if line else word
    return "\n".join(lines + [line])
