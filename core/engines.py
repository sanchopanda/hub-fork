"""The engines the hub drives and how a session's model choice is written: provider, model and effort.

Fork stage 2. This is the one place of the core that knows the names of the engines (claude, codex, agy, opencode).
The rest of the core asks `caps(provider)` for what an engine can do and `provider_of(model)` for who a session runs on;
it does not compare the engine's name (docs/fork/warm-sessions-research.md §5).

A choice is three fields — `provider`, `model`, `effort` — and travels as a model string with the provider in front of
it, as before: `opus` (claude has no prefix), `codex/<id>`, `agy/<id>`, `opencode/<provider>/<id>`. Old strings written
by the extensions of the personal hub (`claude-agy-gemini-4-hydrogen-high`, `claude-deepseek`…) are read as the choice they
meant (`parse`), so an old journal replays as it is. No I/O here: pure functions over strings and a table of data.
"""
from collections import namedtuple

PROVIDERS = ("claude", "codex", "agy", "opencode")
DEFAULT_PROVIDER = "claude"
NAMES = {"claude": "Claude", "codex": "Codex", "agy": "Antigravity", "opencode": "OpenCode"}   # as the owner reads them


def setup_native(cfg):
    """The native default selected by first-run setup, not an interpretation of older hub.json files."""
    selected = (cfg or {}).get("setup_provider")
    return selected if selected in ("agy", "opencode") else ""


def setup_waiting(cfg):
    return (cfg or {}).get("setup_provider") == "pending"


def setup_needs_claude(cfg):
    """Old configurations keep the existing release update contract."""
    return (cfg or {}).get("setup_provider") in (None, "claude")


Choice = namedtuple("Choice", "provider model effort")
EMPTY = Choice("", "", "")   # nothing chosen: the session inherits (from whoever raised it, then the hub)

Capabilities = namedtuple("Capabilities", "limits_source resume model_change steer deny_style mcp_style hooks efforts "
                                          "shared_server prewarm recap reports_input")
# Data only. limits_source: where the engine's limits come from; resume: how a conversation is continued; model_change:
# what a change of model inside the engine costs; steer: whether a message can join a running turn; deny_style: how
# bans are put; mcp_style: how MCP servers are attached; hooks: how the core's hooks are called; efforts: the levels
# the page may offer (a model may have fewer: the catalog says); shared_server: one daemon of the engine for all its
# sessions (else a process per session); prewarm: what starting early may do without spending tokens; recap: whether
# the core asks the host for a recap after a big turn ("host": made beside the session, which stays free) or not
# ("none"). Claude Code's /recap is "none": a local command that holds its input queue while its own full model call
# over the conversation lasts, so a message typed meanwhile started no turn for minutes, or until a reload.
# reports_input: whether the host reports each input a running turn has read (a turn.started with its mark), so the core
# knows what a mid-turn insertion reached; Claude Code does not always, agy and OpenCode take nothing mid-turn.
CAPS = {
    "claude": Capabilities(limits_source="claude-usage", resume="flag", model_change="restart-resume", steer=True,
                           deny_style="disallowed-tools", mcp_style="config-file", hooks="settings",
                           efforts=("low", "medium", "high", "xhigh", "max"), shared_server=False, prewarm="resume",
                           recap="none", reports_input=False),
    "codex": Capabilities(limits_source="rate-limits", resume="thread", model_change="per-turn", steer=True,
                          deny_style="rules", mcp_style="thread-config", hooks="app-server",
                          efforts=("low", "medium", "high", "xhigh", "max", "ultra"), shared_server=False,
                          prewarm="resume", recap="host", reports_input=True),
    "agy": Capabilities(limits_source="usage-command", resume="conversation", model_change="restart-resume",
                        steer=False, deny_style="pre-tool-hook", mcp_style="add-dir", hooks="pre-tool",
                        efforts=("low", "medium", "high"), shared_server=False, prewarm="resume", recap="none",
                        reports_input=False),
    "opencode": Capabilities(limits_source="token-spend", resume="session-id", model_change="per-message", steer=False,
                             deny_style="permissions", mcp_style="unsupported", hooks="none", efforts=(),
                             shared_server=True, prewarm="server", recap="none", reports_input=False),
}

# the providers whose model strings the core's older gate (catalog.known_model) judges; a string of any other provider is
# accepted by the core and refused, if at all, by the command that sets it (the hub knows which engines it has) or the host
GATED = ("claude", "codex")

AGY_EFFORTS = ("low", "medium", "high", "xhigh")   # the suffix of an agy model id: `gemini-4-neon-high`
AGY_ALIASES = {"hydrogen": "gemini-4-hydrogen-high"}   # `claude-agy-hydrogen` of the old extension
# Old `claude-<name>` strings of the extensions that put another model behind Claude Code's address -> OpenCode ids.
LEGACY_OPENCODE = {
    "claude-deepseek": "deepseek/deepseek-v4-pro",
    "claude-kimi": "openrouter/~moonshotai/kimi-latest",
    "claude-qwen": "lmstudio/qwen/qwen3-coder-30b",
}


def caps(provider):
    """The capability passport of an engine; an unknown name is an error with the list of the known ones."""
    try:
        return CAPS[provider]
    except KeyError:
        raise KeyError(f"unknown provider {provider!r}: one of {', '.join(PROVIDERS)}") from None


def host_recap(provider):
    """Whether the core asks this engine's host for a recap after a big turn (CAPS.recap); an unknown name — no."""
    return getattr(CAPS.get(provider), "recap", None) == "host"


def reports_input(provider):
    """Whether this engine's host reports each input a running turn has read (CAPS.reports_input); an unknown name — no."""
    return bool(getattr(CAPS.get(provider), "reports_input", False))


def route_key(model, routing, liaison=False):
    """The host key for an explicit model (the bus liaison stays on the default host)."""
    provider = provider_of(model)
    if liaison or not provider:
        return routing["default"]
    return routing["alias"].get(provider, provider)


def route_choice(model, routing, liaison=False):
    """The model and host key of the next launch, including the available hub default."""
    if not model and not liaison and routing.get("model"):
        inherited = routing["model"]
        if route_key(inherited, routing) in routing["hosts"]:
            model = inherited
    return model, route_key(model, routing, liaison)


def selected_provider(st, sess):
    """The chosen engine, including an inherited router model, independently of the open process.

    An old journal without a recorded default keeps an empty choice for clients to interpret.
    """
    own = provider_of(sess.get("model"))
    if own:
        return own
    return routed_provider(st, sess)


def routed_provider(st, sess):
    """The provider of a spawn, including the router's aliases and inherited model."""
    routing = st.get("engine_routing")
    if routing:
        _, key = route_choice(sess.get("model"), routing, bool(sess.get("liaison")))
        return DEFAULT_PROVIDER if key == "stream" else key
    if (st.get("codex") or {}).get("whole"):
        provider = provider_of(sess.get("model"))
        return provider if provider in CUT_OWN else "codex"
    return ""


def next_provider(st, sess):
    """The engine the next launch of `sess` really goes to: the recorded router's (or a whole-Codex hub's) answer, otherwise
    the provider of its model, otherwise the default one."""
    return routed_provider(st, sess) or provider_of(sess.get("model")) or DEFAULT_PROVIDER


def queue_target(st, run, raiser, sleeper=None):
    """The model and actual host of a queued launch, using the same inheritance as session.requested."""
    sess = sleeper if sleeper is not None else {"model": run.get("model") or (raiser or {}).get("model")}
    model = sess.get("model") or ""
    routing = st.get("engine_routing")
    if routing:
        model, key = route_choice(model, routing, bool(sess.get("liaison")))
        return key if key != "stream" else DEFAULT_PROVIDER, model or ""
    return routed_provider(st, sess) or DEFAULT_PROVIDER, model


def queue_uses_budget(st, provider):
    """The existing budget follows the host whose limits feed the global budget."""
    return provider == ("codex" if (st.get("codex") or {}).get("whole") else DEFAULT_PROVIDER)


def queue_window_prefix(provider, model):
    return limit_group(provider, parse(model).model)


def queue_pool_exhausted(st, provider, now):
    if provider != "codex":
        return False
    codex = st.get("codex") or {}
    account = codex.get("account") or {}
    return bool((codex.get("pool") or {}).get("on") and any(
        ((account.get(key) or {}).get("until") or 0) > now for key in ("exhausted", "waiting")))


def queue_uses_board(st, provider):
    return not (provider == "codex" and ((st.get("codex") or {}).get("pool") or {}).get("on"))


def reported_provider(info):
    """Native hosts name themselves. The stream host reports a model without a host."""
    host = info.get("host")
    if host in PROVIDERS:
        return host
    return DEFAULT_PROVIDER if not host and info.get("model") else ""


def claude_route(st):
    """True/False when the recorded router can/cannot route a Claude choice to Claude, else unknown."""
    routing = st.get("engine_routing")
    if routing:
        key = route_key("opus", routing)
        return key in routing["hosts"] and key in ("stream", "claude")
    return False if (st.get("codex") or {}).get("whole") else None


def mcp_style(st, sess):
    """The addressed MCP contract of the next launch, from the router's recorded inputs. Older journals lack
    these inputs; use their model and reported host, while the launch itself still checks its set."""
    routing = st.get("engine_routing")
    if routing:
        return caps(routed_provider(st, sess)).mcp_style
    provider = provider_of(sess.get("model"))
    if (st.get("codex") or {}).get("whole") and provider in ("", "claude"):
        provider = "codex"
    if not provider:
        host = (sess.get("info") or {}).get("host")
        provider = host if host in CAPS else DEFAULT_PROVIDER
    return caps(provider).mcp_style


def split_agy(model_id):
    """`gemini-4-neon-high` -> ("gemini-4-neon", "high"); xhigh is shown as high (it hangs more and costs more); an id
    without a level suffix (an orchestrator) -> (id, "")."""
    head, _, tail = str(model_id).rpartition("-")
    if head and tail in AGY_EFFORTS:
        return head, "high" if tail == "xhigh" else tail
    return str(model_id), ""


def agy_id(model, effort):
    """The id `agy --model` takes: the model and its level back together; a model with no levels goes as it is."""
    return f"{model}-{effort}" if model and effort else model


def parse(text):
    """Any model string — the new form or an old one — as a Choice. Empty: nothing chosen. A string no rule knows is
    Claude's (its models are `opus`, `sonnet`, a full `claude-…` id): the host refuses what the engine lacks."""
    text = str(text or "").strip()
    if not text or text == "default":
        return EMPTY
    for provider in ("codex", "agy", "opencode"):
        if text.startswith(provider + "/"):
            model = text[len(provider) + 1:]
            if provider == "agy":   # an id with its level: the page and the CLI may give either form
                model, effort = split_agy(model)
                return Choice(provider, model, effort)
            return Choice(provider, model, "")
    if text in PROVIDERS:   # a provider alone: its default model
        return Choice(text, "", "")
    if text in LEGACY_OPENCODE:
        return Choice("opencode", LEGACY_OPENCODE[text], "")
    if text == "claude-agy":
        return Choice("agy", "", "")
    if text.startswith("claude-agy-"):
        rest = text[len("claude-agy-"):]
        model, effort = split_agy(AGY_ALIASES.get(rest, rest))
        return Choice("agy", model, effort)
    return Choice(DEFAULT_PROVIDER, text, "")


def dump(choice):
    """The canonical model string of a Choice: Claude's name as it is, the others behind their provider. The effort is
    its own field and is not in the string."""
    provider, model = choice.provider or DEFAULT_PROVIDER, choice.model
    if not model:
        return "" if provider == DEFAULT_PROVIDER else provider + "/"
    return model if provider == DEFAULT_PROVIDER else f"{provider}/{model}"


def provider_of(text):
    """Who a model string runs on: its provider, "" when nothing is chosen (the hub's default decides)."""
    return parse(text).provider


def normalize(text, effort=""):
    """(canonical model string, effort) for any input. The effort carried by an old string (`…-high`) is used when none
    is given; an effort the provider does not have is dropped."""
    choice = parse(text)
    level = effort or choice.effort
    if choice.provider and level not in caps(choice.provider).efforts:
        level = ""
    return dump(choice._replace(effort=level)), level


def label(model, effort=""):
    """A choice as one line for people: `Codex · gpt-6.2-sol · high`; nothing chosen — an empty string."""
    choice = parse(model)
    if not choice.provider:
        return ""
    return " · ".join(x for x in (NAMES[choice.provider], choice.model, effort or choice.effort) if x)


# the engines whose limit cut the core recognizes by itself, from the words of a failed turn and the limits board (core/reducer.
# _provider_cut); Claude's and Codex's hosts say it in their own facts. The limit of an engine may be split into groups of models
# (agy: Gemini and Claude/GPT, each with its own windows): the group a model belongs to is the prefix of the board's window keys
CUT_OWN = ("agy", "opencode")


def limit_group(provider, model):
    """The group of the provider's limit windows a model counts against, "" when the limit is one for all its models."""
    if provider == "agy":
        return "gemini" if str(model).startswith("gemini") else "3p"
    return ""


def missing_model(text):
    """(provider, form, cache_kind) when a typed model names only a provider or omits a concrete model after the slash,
    else None. Pure string check: the caller reads cached examples by cache_kind ("codexcli", "enginecatalog", or "")."""
    text = str(text or "").strip()
    if text in ("", "default"):
        return None
    if text in ("claude", "claude/"):
        return ("claude", "", "")
    choice = parse(text)
    if choice.provider in ("codex", "agy") and not choice.model.strip():
        return (choice.provider, f"{choice.provider}/<id>", "codexcli" if choice.provider == "codex" else "enginecatalog")
    if choice.provider == "opencode":
        vendor, sep, mid = choice.model.partition("/")
        if not (vendor.strip() and sep and mid.strip()):
            return ("opencode", "opencode/<provider>/<id>", "enginecatalog")
    return None
