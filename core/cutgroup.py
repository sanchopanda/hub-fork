"""Sessions whose turns one provider limit cut: one window for the group (fork stage 4, design §8.6 rules 8–9).

The provider cuts the turn and the hub cannot prevent it. The core marks the turn (`limit_cut`: when it was cut, when the window
resets if the provider said) and this module groups the cut sessions by provider and window, so the owner is asked once for all of
them: continue on another provider that has room, or wait for the reset. Without his choice nothing changes: the cut turns wait for
the reset and continue on the same model (core/limitresume.py). Pure functions of the state and the time.
"""
from core import engines, switch

SAME_WINDOW = 60   # seconds: two resets this close are one window (the providers round differently)
CONTINUABLE = ("idle", "busy", "dialog", "starting", "parked", "retired", "asleep", "held")


def provider_of_cut(sess):
    """The provider whose limit cut the session's turn: named by the cut itself, else Claude's (the first cuts had no name)."""
    cut = sess.get("limit_cut") or {}
    return cut.get("provider") or cut.get("engine") or engines.DEFAULT_PROVIDER


def key_of(provider, resets):
    return f"{provider}:{int(resets) if isinstance(resets, (int, float)) and not isinstance(resets, bool) else 0}"


def cut_sessions(st):
    """[(name, provider, resets)] of the sessions with a turn cut by a limit that the owner has not decided yet."""
    out = []
    for name, sess in (st.get("sessions") or {}).items():
        cut = sess.get("limit_cut")
        if not isinstance(cut, dict) or cut.get("decided") or sess.get("state") not in CONTINUABLE:
            continue
        resets = cut.get("resets")
        out.append((name, provider_of_cut(sess), resets if isinstance(resets, (int, float)) and not isinstance(resets, bool) else None))
    return out


def groups(st, now=0):
    """The windows to show: [{"key", "provider", "resets", "sessions": [names], "options": [{"provider","left","pay"}]}], the
    oldest cut first. A group is the sessions cut on one provider with resets within SAME_WINDOW of each other (no known reset:
    all of that provider's unknown ones)."""
    rows = {}
    for name, provider, resets in sorted(cut_sessions(st), key=lambda r: ((st["sessions"][r[0]].get("limit_cut") or {}).get("ts") or 0, r[0])):
        found = next((g for g in rows.values() if g["provider"] == provider and (
            (g["resets"] is None and resets is None) or (g["resets"] is not None and resets is not None
                                                          and abs(g["resets"] - resets) <= SAME_WINDOW))), None)
        if found:
            found["sessions"].append(name)
            continue
        rows[key_of(provider, resets) + f"#{len(rows)}"] = {"provider": provider, "resets": resets, "sessions": [name]}
    out = []
    for g in rows.values():
        out.append({"key": key_of(g["provider"], g["resets"]), **g, "options": options(st, g["provider"], now)})
    return out


def options(st, provider, now=0):
    """The other providers the owner may move the group to: those whose limit is not used up. `left` is the share of the tightest
    window that is left (None: no data); `pay` — billed by tokens, there is no window (OpenCode)."""
    out = []
    for other in engines.PROVIDERS:
        if other == provider or switch.exhausted(st, other, now):
            continue
        out.append({"provider": other, "left": switch.left(st, other, now),
                    "pay": engines.caps(other).limits_source == "token-spend"})
    return out


def find(st, key, now=0):
    """The group with this key, or None (decided already, or it has gone)."""
    return next((g for g in groups(st, now) if g["key"] == key), None)
