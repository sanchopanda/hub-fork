"""The hand-over of work when a session changes provider (fork stage 4, design §8.6 rule 3).

Each engine keeps its own conversation (a Claude Code transcript, a Codex thread, an agy conversation, an OpenCode session), and
they cannot read each other's. When the owner changes a session's provider the hub's session and its feed stay; the new engine
gets a short account of what the others did: the recent turns whole, the older ones by their beginnings, and the place where a
cut turn stopped. Files are not copied: the engine sees the working folder itself.

The account is read from the journal (the owner's messages to the session and what the session said), not kept in the state:
a change of provider is rare, and the state must not grow with every turn. The block goes at the end of the first message that
reaches the new conversation (`attach`, called by the daemon when it types the message); the core then writes the fact
`session.handoff`, which closes the debt and tells the feed how many turns were handed over.
"""
import json
import os

LIMIT = 12000   # characters in the account
WHOLE = 8000    # of them, the last turns whole
ITEM = 2000     # one turn whole is not longer than this
HEAD = 160      # an older turn: its beginning only
SCAN = 1 << 20  # bytes of the journal read from its end at a time

WHO = {"owner": "Owner", "request": "Request", "session": "Assistant"}   # a request: another session's or the core's message


def summarize(items, limit=LIMIT):
    """[(who, text)] from the oldest to the newest -> one string of at most `limit` characters: the newest turns whole (up to
    WHOLE characters, each cut at ITEM), the older ones by their first HEAD characters; if it is still longer, the oldest
    lines go first."""
    lines, used, whole_from = [], 0, len(items)
    for i in range(len(items) - 1, -1, -1):
        who, text = items[i]
        cut = str(text).strip()
        cut = cut if len(cut) <= ITEM else cut[:ITEM] + "…"
        if used + len(cut) > WHOLE:
            break
        used += len(cut) + len(who) + 3
        whole_from = i
    for who, text in items[:whole_from]:
        head = " ".join(str(text).split())
        lines.append(f"{who}: {head[:HEAD]}{'…' if len(head) > HEAD else ''}")
    for who, text in items[whole_from:]:
        text = str(text).strip()
        lines.append(f"{who}: {text if len(text) <= ITEM else text[:ITEM] + '…'}")
    while len("\n".join(lines)) > limit and len(lines) > 1:
        lines.pop(0)
    got = "\n".join(lines)
    return got if len(got) <= limit else got[-limit:]


def _lines_from_end(path):
    """The journal's lines from the last to the first, read in pieces from the end."""
    try:
        f = open(path, "rb")
    except OSError:
        return
    with f:
        pos, tail = f.seek(0, os.SEEK_END), b""
        while pos > 0:
            step = min(SCAN, pos)
            pos -= step
            f.seek(pos)
            chunk = f.read(step) + tail
            parts = chunk.split(b"\n")
            tail = parts[0] if pos > 0 else b""
            for line in reversed(parts[1:] if pos > 0 else parts):
                if line.strip():
                    yield line


def collect(path, name, since=0.0, limit=LIMIT * 3):
    """What was said in session `name` after `since` (seconds): [(who, text)] from the oldest to the newest. Read from the end of
    the journal until about `limit` characters are found or the time is reached; archives are not read."""
    keys = (f'"to":{json.dumps(name)}'.encode(), f'"entity":{json.dumps(name)}'.encode())
    out, size = [], 0
    for line in _lines_from_end(path):
        if b'"message.received"' in line and keys[0] in line:
            who = "owner" if b'"owner":true' in line else "request"
            kind = "message"
        elif b'"session.said"' in line and keys[1] in line:
            who, kind = "session", "said"
        else:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("ts", 0) <= since:
            break
        data = ev.get("data") or {}
        text = str(data.get("text") or "").strip()
        if not text or (kind == "message" and data.get("to") != name) or (kind == "said" and ev.get("entity") != name):
            continue
        if kind == "message" and text.startswith("/"):
            continue   # a slash command (/effort, /compact, a skill) is no part of the conversation the other engine must read
        out.append((who, text))
        size += len(text)
        if size >= limit:
            break
    out.reverse()
    return [(WHO[who], text) for who, text in out]


HEAD_TEXT = ("<hub-handoff>\nThis session ran on {src} before; you ({dst}) did not see that conversation. What was said there "
             "(text only — code and files are in the working folder, read them yourself):\n\n{body}\n{cut}</hub-handoff>")
CUT_TEXT = "\nThe last turn was cut by a limit before it finished: continue it from where it stopped.\n"


def block(items, src, dst, cut=False):
    """The text that goes after the message: the account, or "" when there is nothing to hand over."""
    if not items:
        return ""
    return HEAD_TEXT.format(src=src or "another engine", dst=dst or "this engine", body=summarize(items),
                            cut=CUT_TEXT if cut else "")


def turns(items):
    """The number of the owner's and the session's turns the account holds (an owner message and the answers to it)."""
    return sum(1 for who, _ in items if who != WHO["session"]) or (1 if items else 0)


def attach(state, name, action, journal_path):
    """The `type` action with the hand-over block after its text, and the fact to write: (action, data of session.handoff) —
    or (action, None) when the session owes none or the message is a built-in command (no hook, the arguments are its own)."""
    sess = (state.get("sessions") or {}).get(name) or {}
    due = sess.get("owes_handoff")
    msg = (state.get("messages") or {}).get(action.get("message") or "") or {}
    if not due or msg.get("builtin"):
        return action, None
    items = collect(journal_path, name, due.get("since") or 0, LIMIT * 3)
    # the message being typed is already in the journal as said text; it is the thing the engine is about to read
    mid = action.get("message")
    if mid and items and msg.get("text") and items[-1][1] == str(msg["text"]).strip():
        items = items[:-1]
    text = block(items, due.get("from"), due.get("to"), cut=bool(sess.get("limit_cut") or due.get("cut")))
    data = {"from": due.get("from"), "to": due.get("to"), "turns": turns(items), "chars": len(text)}
    if not text:
        return action, data
    return {**action, "text": action["text"] + "\n\n" + text}, data
