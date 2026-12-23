"""The compression pass over the journal archives (core/archivefile.py keeps one file; this module picks which and when).

Off by default (`"journal": {"compress": true}` in hub.json, or `hub journal compress --apply`, turns it on). Then after
every rotation hubd starts a separate process (below the hub, it yields to it) that compresses the archives older than
`journal.compress_after_days` (7 by default), the oldest first, one at a time; the first pass after it is turned on
compresses the whole old archive the same way. Never the NEWEST archives: readers go on in the newest by its file and
offset, compaction rewrites the one before it, hubd reads the newest four at start for the owner's decisions.

A pass stops at a full disk (it needs the archive's size and SPARE free before each file: a file that does not compress
keeps the reserve), and when PAIRS plain files could not be removed (Windows: readers hold them) — a next rotation goes
on. An archive whose .gz came out no smaller stays plain and is not tried again (SKIP, by name). One pass at a time.
"""
import os
import shutil
import subprocess
import sys
import time

from core import archivefile

NEWEST = 4            # the newest archives never compressed (see the docstring)
DAYS = 7              # journal.compress_after_days by default
SPARE = 64 << 20      # free space beyond an archive's size before it is compressed
PAIRS = 3             # plain files left next to their .gz in one pass — the pass stops
SKIP = ".compress-skip"   # in the archive folder: names whose .gz came out no smaller
LOCK = "journal-compress.lock"
STALE = 3600          # a writer's temporary file older than this is of a pass that was cut off
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def settings(state_dir):
    """The journal section of the hub's settings (hub.json): {} when there is none or it cannot be read."""
    from core import catalog
    try:
        cfg = catalog.load_config(state_dir)
    except (OSError, ValueError):
        return {}
    got = cfg.get("journal")
    return got if isinstance(got, dict) else {}


def days_of(journal_settings):
    """journal.compress_after_days, a whole number of days from 0; anything else — DAYS."""
    n = journal_settings.get("compress_after_days")
    return n if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= 3650 else DAYS


def _skipped(folder):
    try:
        with open(os.path.join(folder, SKIP), encoding="utf-8") as f:
            return {line.strip() for line in f if line.strip()}
    except OSError:
        return set()


def _skip(folder, path):
    with open(os.path.join(folder, SKIP), "a", encoding="utf-8") as f:
        f.write(os.path.basename(path) + "\n")


def due(state_dir, days=DAYS, now=None):
    """The plain archives to compress: older than days by their time, not one of the NEWEST, not skipped; oldest first."""
    from core import journal
    folder = os.path.join(state_dir, journal.ARCHIVE)
    cut = (time.time() if now is None else now) - days * 86400
    skip = _skipped(folder)
    out = []
    for path in journal.archives(state_dir)[:-NEWEST]:
        try:
            if os.path.basename(path) not in skip and not archivefile.compressed(path) and archivefile.mtime(path) < cut:
                out.append(path)
        except OSError:
            continue
    return out


def compressed(state_dir):
    """The archives kept compressed now (the way back: decompress)."""
    from core import journal
    return [p for p in journal.archives(state_dir) if os.path.exists(p + archivefile.GZ)]


def _clean(folder, now):
    """A writer's temporary files (.<archive>.<writer>.<pid>.<random>.tmp) older than STALE: of a pass cut off."""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        if name.startswith(".journal-") and name.endswith(".tmp"):
            path = os.path.join(folder, name)
            try:
                if os.path.getmtime(path) < now - STALE:
                    os.remove(path)
            except OSError:
                pass


def run(state_dir, days=DAYS, say=lambda line: None, now=None):
    """One pass: the due archives compressed one by one. -> {"done", "freed", "held", "left", "stopped"}; None — another
    pass holds the lock. say(line) — what to tell (a stop, a failure)."""
    import platforms
    from core import journal
    folder = os.path.join(state_dir, journal.ARCHIVE)
    try:
        with platforms.current.exclusive(os.path.join(state_dir, LOCK), timeout=0):
            return _pass(folder, due(state_dir, days, now), say, time.time() if now is None else now)
    except TimeoutError:
        return None


def _pass(folder, todo, say, now):
    import platforms
    _clean(folder, now)
    got = {"done": 0, "freed": 0, "held": 0, "left": len(todo), "stopped": None}
    for path in todo:
        if not archivefile.settle(path) or os.path.exists(path) and os.path.exists(path + archivefile.GZ):
            got["held"] += 1
        elif not os.path.exists(path):   # settled: it was compressed already
            got["left"] -= 1
            continue
        elif shutil.disk_usage(folder).free < os.path.getsize(path) + SPARE:
            got["stopped"] = "space"
            say(f"journal: compression stopped — less free space than {os.path.basename(path)} needs "
                f"({(os.path.getsize(path) + SPARE) >> 20} MB)")
            break
        else:
            _one(folder, path, got, say)
        if got["held"] >= PAIRS:
            got["stopped"] = "held"
            say(f"journal: compression stopped — {got['held']} plain archives are held by readers")
            break
        platforms.current.give_way()
    return got


def _one(folder, path, got, say):
    """One archive compressed into got; a failure is told and the pass goes on."""
    try:
        freed = archivefile.compress(path)
    except archivefile.Changed:
        return
    except OSError as e:
        say(f"journal: archive {os.path.basename(path)} not compressed — {e}")
        return
    if freed is None:
        _skip(folder, path)
    else:
        got["done"] += 1
        got["freed"] += freed
        if os.path.exists(path):
            got["held"] += 1
    got["left"] -= 1


def decompress_all(state_dir, say=lambda line: None):
    """Every compressed archive made plain, under the pass lock (an ongoing pass finishes first). -> (count, bytes added);
    stops at a full disk (the content's size and SPARE free before each file)."""
    import platforms
    from core import journal
    folder = os.path.join(state_dir, journal.ARCHIVE)
    n = added = 0
    with platforms.current.exclusive(os.path.join(state_dir, LOCK)):
        for path in compressed(state_dir):
            need = archivefile.size(path) + SPARE
            if shutil.disk_usage(folder).free < need:
                say(f"journal: decompression stopped — {os.path.basename(path)} needs {need >> 20} MB free")
                break
            try:
                more = archivefile.decompress(path)
            except OSError as e:
                say(f"journal: archive {os.path.basename(path)} not decompressed — {e}")
                continue
            if more is not None:
                n, added = n + 1, added + more
    return n, added


def main(state_dir):
    """The background process hubd starts after a rotation: a pass, if journal.compress is on."""
    js = settings(state_dir)
    if js.get("compress") is not True:
        return
    got = run(state_dir, days_of(js), say=lambda line: print(line, flush=True))
    if got and got["done"]:
        print(f"journal: {got['done']} archives compressed, {got['freed'] >> 20} MB freed", flush=True)


def start(state_dir):
    """The pass in a separate process below the hub (it yields to it); its lines go where hubd's do (hub-up.log)."""
    import platforms
    code = (f"import platforms; platforms.current.give_way(); from core import archivepass; "
            f"archivepass.main({os.path.abspath(state_dir)!r})")
    env = {k: v for k, v in os.environ.items() if k not in ("HUB_SESSION", "HUB_EXTENSION", "HUB_MODULE")}
    env["PYTHONPATH"] = os.pathsep.join(p for p in (ROOT, os.environ.get("PYTHONPATH")) if p)
    try:
        subprocess.Popen(platforms.current.below_hub([sys.executable, "-c", code]), cwd=ROOT, env=env,
                         stdin=subprocess.DEVNULL, **platforms.current.background())
    except OSError as e:   # the pass waits for the next rotation
        print(f"journal: the compression pass did not start — {e}", flush=True)


def rotate(state_dir, state, journal_settings, **kw):
    """journal.rotate, then the compression pass in the background when journal.compress is on (hubd's rotation)."""
    from core import journal
    archived = journal.rotate(state_dir, state, **kw)
    if journal_settings.get("compress") is True:
        start(state_dir)
    return archived
