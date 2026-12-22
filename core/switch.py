"""Who a change of model reaches (fork stage 4, docs/superpowers/specs/2026-12-07-hub-fork-design.md §8.6).

When the owner changes the model of a session, the change goes down: to the executors it raised, to theirs, and so on. A
descendant the owner once gave a model himself is *pinned*: the owner is asked about it in the same window. The central hub
does not pass its change down. A session that finished its work keeps the model it had.

Pure functions of the state: no clock of their own, no I/O. The reducer applies the plan (`session.switch_requested`), the page
and the CLI show it before it is applied (`preview`)."""
from core import chain, engines, tools

# a session that has not finished its work: it may be asleep, but it is woken by a message or by whoever raised it
ACTIVE = ("starting", "idle", "busy", "dialog", "held", "parked", "asleep")
FINISHED = ("retired", "closed", "failed", "removed")   # an executor that handed over its task or was stopped; gone ones


def active(sess):
    return bool(sess) and sess.get("state") in ACTIVE


def members(st, name):
    """The sessions one level below `name`: the ones it raised. Stage 5 adds the directions of a project here."""
    return [n for n, s in (st.get("sessions") or {}).items() if s.get("raised_by") == name and n != name]


def descendants(st, name):
    """Every session below `name`, all levels, in the order of discovery. A loop in `raised_by` is walked once; the central
    hub (`kind: hub`) passes nothing down."""
    sessions = st.get("sessions") or {}
    if (sessions.get(name) or {}).get("kind") == "hub":
        return []
    out, seen, queue = [], {name}, [name]
    while queue:
        for child in members(st, queue.pop(0)):
            if child not in seen:
                seen.add(child)
                out.append(child)
                queue.append(child)
    return out


def exhausted(st, provider, now):
    """Whether the provider's limit is used up now: a window at 100% whose reset is still ahead (or not known)."""
    row = (st.get("provider_limits") or {}).get(provider) or {}
    for w in row.get("windows") or []:
        if (w.get("used") or 0) >= 0.999 and (w.get("resets") is None or w["resets"] > now):
            return True
    return False


def left(st, provider, now):
    """What is left of the provider's tightest window, 0…1; None when the board knows nothing (an engine billed by tokens
    has no window either)."""
    row = (st.get("provider_limits") or {}).get(provider) or {}
    shares = [1 - w["used"] for w in row.get("windows") or [] if w.get("used") is not None
              and (w.get("resets") is None or w["resets"] > now or w["used"] < 0.999)]
    return min(shares) if shares else None


def preset(st, provider, now):
    """The answer the window marks beforehand for a pinned descendant: keep it while its provider has a limit, move it when
    the limit is used up."""
    return "move" if exhausted(st, provider, now) else "keep"


def _classify(st, name, now, out):
    sess = (st.get("sessions") or {}).get(name) or {}
    if name in out["seen"]:
        return
    out["seen"].add(name)
    if not active(sess):
        out["finished"].append(name)
    elif sess.get("model_pin"):
        provider = engines.provider_of(sess.get("model") or "") or engines.DEFAULT_PROVIDER
        out["pinned"].append({"name": name, "provider": provider, "left": left(st, provider, now),
                              "preset": preset(st, provider, now)})
    else:
        out["moves"].append(name)


def plan_project(st, slug, now=0):
    """What a change of the project's model does: the same lists as `plan`, the roots being the project's directions (themselves
    asked when the owner chose their model, followers otherwise) and everything below them."""
    from core import projects
    out = {"moves": [], "pinned": [], "finished": [], "seen": set()}
    for root in projects.directions(st, slug):
        _classify(st, root, now, out)
        for name in descendants(st, root):
            _classify(st, name, now, out)
    return _with_own(st, {k: out[k] for k in ("moves", "pinned", "finished")})


def plan(st, root, now=0):
    """What a change at `root` does. {"moves": the active descendants that follow on their own; "pinned": [{"name",
    "provider", "left", "preset"}] the active ones with a choice of the owner's — he is asked; "finished": the ones that
    keep their model}. The root itself is not in the lists: the change is made on it."""
    sessions = st.get("sessions") or {}
    moves, pinned, finished = [], [], []
    for name in descendants(st, root):
        sess = sessions[name]
        if not active(sess):
            finished.append(name)
        elif sess.get("model_pin"):
            provider = engines.provider_of(sess.get("model") or "") or engines.DEFAULT_PROVIDER
            pinned.append({"name": name, "provider": provider, "left": left(st, provider, now),
                           "preset": preset(st, provider, now)})
        else:
            moves.append(name)
    return _with_own(st, {"moves": moves, "pinned": pinned, "finished": finished})


def _with_own(st, plan):
    """The plan plus "own": {name: provider} — the moving executors whose model came from the owner's setting for executors
    (`model_pair`, core/modelrule.launch). They move only to another provider: followers()."""
    own = {}
    for n in plan["moves"]:
        sess = st["sessions"][n]
        if sess.get("model_pair"):   # a row of the page's snapshot names its provider itself
            own[n] = sess.get("provider") or engines.selected_provider(st, sess) or engines.DEFAULT_PROVIDER
    return {**plan, **({"own": own} if own else {})}


def followers(plan, provider):
    """Who of the plan's moves takes a choice on `provider`: a change inside the provider does not touch an executor that
    runs on the owner's setting, a move to another one takes it along."""
    own = plan.get("own") or {}
    return [n for n in plan["moves"] if own.get(n) != provider]


def may_choose(st, data):
    """Whether a request to choose a model, a level or an executor's pair is the owner's word: it comes from one of his
    channels (the page, his terminal), or from a session in a turn that his own message began. Any other change from an
    agent is refused: it may recommend, the owner decides."""
    if tools.from_owner(data):
        return True
    return data.get("channel") == "session" and chain.live_word(st, data.get("sender"))

