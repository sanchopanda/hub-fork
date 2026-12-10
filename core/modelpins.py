"""Pinned models: the models the owner keeps at the top of a provider's list (the model window and the menu under the
input field). A hub setting, not a browser's: every tab and every restart shows the same. `hub.json` holds
`"model_pins": {"<provider>": ["<model id>", …]}` — in the order they were pinned. Only the owner's page changes it
(modules/web/server.py, /api/engines/pin); the snapshot carries the sanitized value (`model_pins`)."""
import re

PROVIDERS = ("claude", "codex", "agy", "opencode")
MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\[\]@+-]{0,119}$")   # an id as the engines list it ("deepseek/deepseek-v4-pro", "opus[1m]")
MAX = 50   # per provider: a pin list is a short list, not a second catalog


def read(cfg):
    """{provider: [id, …]} from the settings; anything that is not a known provider or a well-formed id is skipped, a repeat counts once."""
    raw = (cfg or {}).get("model_pins")
    out = {}
    for provider in PROVIDERS:
        ids = raw.get(provider) if isinstance(raw, dict) else None
        seen = []
        for m in ids if isinstance(ids, list) else []:
            if isinstance(m, str) and MODEL.match(m) and m not in seen:
                seen.append(m)
        if seen:
            out[provider] = seen[:MAX]
    return out


def put(cfg, provider, model, on):
    """Pin (on) or unpin a model; a new pin goes to the end of its provider's pins. Returns (pins of the provider, problem):
    the problem is a short code (`provider`, `model`, `limit`) and nothing has changed."""
    if provider not in PROVIDERS:
        return None, "provider"
    if not isinstance(model, str) or not MODEL.match(model):
        return None, "model"
    pins = read(cfg).get(provider, [])
    if on and model not in pins:
        if len(pins) >= MAX:
            return None, "limit"
        pins.append(model)
    elif not on:
        pins = [m for m in pins if m != model]
    store = cfg.get("model_pins") if isinstance(cfg.get("model_pins"), dict) else {}
    store = {**store, provider: pins}
    if not pins:
        store.pop(provider)
    if store:
        cfg["model_pins"] = store
    else:
        cfg.pop("model_pins", None)
    return pins, None


def order(listed, pins):
    """The rows of a list with the pinned ones first, in the order they were pinned, then the rest as they were.
    `listed` — rows with an `id`; a pin of a model the list lacks is not shown. Returns (pinned rows, other rows)."""
    by = {m["id"]: m for m in listed}
    first = [by[i] for i in pins if i in by]
    return first, [m for m in listed if m["id"] not in set(pins)]
