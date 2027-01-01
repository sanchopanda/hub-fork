"""How much of one text went out in others, word for word (core/busstate.py: a request whose words have gone to its hub
is not called unhandled). stdlib only."""
import re


def _find(text, said):
    return re.search(r"(?<!\w)" + re.escape(text) + r"(?!\w)", said)


def place(text, said):
    """Where text stands in said in whole words, the line breaks and the runs of spaces of both aside: [its start, its
    end, the length of said]; None — it does not stand there."""
    text, said = (" ".join((x or "").split()) for x in (text, said))
    found = _find(text, said) if text else None
    return [*found.span(), len(said)] if found else None


def places(text, said):
    """place of text in each of said ({a key: a text}) it stands in."""
    return {k: at for k, words in said.items() if (at := place(text, words))}


def _held(places):
    return {i for start, end, _ in places for i in range(start, end)}


def most(places):
    """Do these places of one text hold more than a half of it? What overlaps counts once."""
    return bool(places) and 2 * len(_held(places)) > places[0][2]


def went(out, mid, lost=None):
    """Did most of request mid's words go to its hub with these outgoing messages? Not when a part of them was sealed
    and then lost, and the others do not carry most of that part. lost — a message being lost right now: did they go
    before it was?"""
    gone, missing = [], []
    for o in out.values():
        at = (o.get("words_of") or {}).get(mid)
        if at and (o is lost or o.get("status") in ("signed", "handed", "delivered")):
            gone.append(at)
        elif at and o.get("signed"):
            missing.append(at)
    held = _held(gone)
    return most(gone) and (lost is not None or all(2 * len(_held([at]) & held) > at[1] - at[0] for at in missing))
