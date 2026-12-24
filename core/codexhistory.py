"""Codex conversations between the hub's own folder and the person's (hub.json `codex.home`, core/codexcli.user_home):
a conversation is its rollout file, Codex builds its indexes from it (probe 2026-12-24, 0.179.0 and 0.180.0: resume by
the same id, the history sent, thread/list shows it, with a state database already there). Files are only copied (on
macOS as APFS clones: no space until one of them grows); no database is touched, and a file is replaced only by one
that begins with all of its bytes — a rollout only grows.

- bring(state_dir, thread, to) — before a session's spawn: the thread's file in the folder it starts in, newer from the
  other one — the switch of the setting carries the conversations both ways by itself;
- `python3 core/codexhistory.py <state folder>` — all of them at once, for the person's own `codex resume`:
  a dry run; --apply copies; --rollback [--apply] takes the copies out again (one continued since goes back first).

<state folder>/codex-history.json: the person's folder and the files this code put there."""
import glob
import json
import os
import shutil
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import codexcli  # noqa: E402

STORE = "codex-history.json"
FOLDERS = ("sessions", "archived_sessions")
CHUNK = 1 << 20


def load(state_dir):
    try:
        with open(os.path.join(state_dir, STORE), encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        got = {}
    got = got if isinstance(got, dict) else {}
    return {"user": got.get("user"), "files": got.get("files") if isinstance(got.get("files"), dict) else {}}


def _save(state_dir, record):
    path = os.path.join(state_dir, STORE)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(record, f)
    os.replace(tmp, path)


def find(home, thread):
    """The rollout files of a thread in a Codex folder, as paths inside it."""
    if not isinstance(thread, str) or not thread or any(c in thread for c in "/\\*?["):
        return []
    root = glob.escape(home)
    found = glob.glob(os.path.join(root, "sessions", "*", "*", "*", f"rollout-*-{thread}.jsonl")) \
        + glob.glob(os.path.join(root, "archived_sessions", f"rollout-*-{thread}.jsonl"))
    return sorted(os.path.relpath(p, home) for p in found)


def _all(home):
    out = []
    for folder in FOLDERS:
        for d, _, files in os.walk(os.path.join(home, folder)):
            out += [os.path.relpath(os.path.join(d, n), home) for n in files if n.startswith("rollout-")]
    return sorted(out)


def _begins(long, short, size):
    """The first `size` bytes of the two files are the same."""
    with open(long, "rb") as a, open(short, "rb") as b:
        while size > 0:
            x, y = a.read(min(CHUNK, size)), b.read(min(CHUNK, size))
            if x != y or not x:
                return False
            size -= len(x)
    return True


def _state(src, dst):
    """new — no dst; same; newer — src continues dst; older — dst continues src; diverged."""
    if not os.path.exists(dst):
        return "new"
    a, b = os.path.getsize(src), os.path.getsize(dst)
    if not _begins(src, dst, min(a, b)):
        return "diverged"
    return "same" if a == b else "newer" if a > b else "older"


def _copy(src, dst):
    os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
    tmp = f"{dst}.{os.getpid()}.tmp"
    try:
        cloned = sys.platform == "darwin" and subprocess.run(["/bin/cp", "-c", "-p", src, tmp],
                                                             capture_output=True).returncode == 0
        if not cloned:
            shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _same_store(a, b):
    """The two folders keep their threads in one place (a pool account's links, a shared folder)."""
    return os.path.realpath(os.path.join(a, "sessions")) == os.path.realpath(os.path.join(b, "sessions"))


def bring(state_dir, thread, to):
    """The thread's rollout in the folder `to` is the newest of the two folders'. Nothing happens on a hub that never
    used the person's folder. -> None, or why the conversation cannot be continued there."""
    user, record = codexcli.user_home(state_dir), load(state_dir)
    other_user = user or record["user"]
    if not other_user:
        return None
    own = codexcli.own_home(state_dir)
    into_user = not _same_store(to, own)
    if into_user and not user:
        return None
    source = own if into_user else other_user
    if _same_store(to, source):
        return None
    for rel in find(source, thread):
        src, dst = os.path.join(source, rel), os.path.join(to, rel)
        try:
            state = _state(src, dst)
            if state in ("new", "newer"):
                _copy(src, dst)
                record["user"] = other_user
                if into_user and state == "new":
                    record["files"][rel] = os.path.getsize(dst)
                _save(state_dir, record)
            elif state == "diverged":
                print(f"codex: the conversation {thread} went two ways in {source} and {to} — the one in {to} goes on",
                      file=sys.stderr, flush=True)
        except OSError as e:
            if not os.path.exists(dst):
                return f"the conversation cannot be copied to {to}: {e}"
            print(f"codex: the conversation {thread} stays as it is in {to}: {e}", file=sys.stderr, flush=True)
    return None


def plan(state_dir, user):
    """(state, path inside, bytes) of every rollout of the hub's own folder against the person's."""
    own = codexcli.own_home(state_dir)
    if _same_store(own, user):
        return []
    return [(_state(os.path.join(own, rel), os.path.join(user, rel)), rel, os.path.getsize(os.path.join(own, rel)))
            for rel in _all(own)]


def apply(state_dir, user):
    """Copy what is new or continued in the hub's folder; -> the files written."""
    own, record, done = codexcli.own_home(state_dir), load(state_dir), []
    record["user"] = user
    try:
        for state, rel, size in plan(state_dir, user):
            if state in ("new", "newer"):
                _copy(os.path.join(own, rel), os.path.join(user, rel))
                if state == "new":
                    record["files"][rel] = size
                done.append(rel)
    finally:
        _save(state_dir, record)
    return done


def rollback(state_dir, go):
    """The files this code added to the person's folder: (what, path inside) — "remove" (as copied), "return" (continued
    there: back to the hub's folder first), "keep" (went two ways: stays), "gone". go — do it."""
    own, record, out = codexcli.own_home(state_dir), load(state_dir), []
    user = record["user"]
    if not user:
        return out
    for rel in sorted(record["files"]):
        there, here = os.path.join(user, rel), os.path.join(own, rel)
        if not os.path.exists(there):
            what = "gone"
        else:
            state = _state(there, here)
            what = "remove" if state in ("same", "older") else "return" if state in ("new", "newer") else "keep"
        if go and what != "keep":
            if what == "return":
                _copy(there, here)
            if what in ("remove", "return"):
                os.remove(there)
            del record["files"][rel]
            _save(state_dir, record)
        out.append((what, rel))
    return out


def main(argv):
    flags = {a for a in argv if a.startswith("--")}
    rest = [a for a in argv if not a.startswith("--")]
    if len(rest) != 1 or flags - {"--apply", "--rollback"}:
        print("usage: codexhistory.py <state folder> [--rollback] [--apply]", file=sys.stderr)
        return 2
    state_dir, go = os.path.abspath(rest[0]), "--apply" in flags
    count = lambda rows: ", ".join(f"{k}: {sum(1 for r in rows if r[0] == k)}" for k in sorted({r[0] for r in rows})) or "-"  # noqa: E731
    if "--rollback" in flags:
        rows = rollback(state_dir, go)
        print(("done — " if go else "dry run — ") + count(rows))
        return 0
    user = codexcli.user_home(state_dir) or os.path.join(os.path.expanduser("~"), ".codex")
    rows = plan(state_dir, user)
    size = sum(r[2] for r in rows if r[0] in ("new", "newer"))
    print(f"{codexcli.own_home(state_dir)} -> {user}: {count(rows)}; to copy {size / 1e9:.2f} GB"
          + (" (clones on APFS)" if sys.platform == "darwin" else ""))
    for state, rel, _ in rows:
        if state == "diverged":
            print("  diverged, left as it is:", rel)
    if go:
        print(f"copied: {len(apply(state_dir, user))}")
    else:
        print("dry run; --apply copies")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
