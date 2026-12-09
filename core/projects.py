"""Projects (fork stage 5, design §8.5): a name, the repositories, a file of rules, a default model choice, an archive mark. A
direction is in a project or on its own; an executor belongs to whoever raised it (`raised_by`).

State lives in the core (`st["projects"]`, `st["direction_project"]`); only the rules file is on disk, `<state>/projects/<slug>/
rules.md`, written by the owner and read when a session of the project starts. The directions' folders do not move: a direction is
found by the session that leads it (`sess["backlog"] == slug`). Pure functions of the state, no I/O except `rules_text`."""
import os
import re

SLUG = re.compile(r"[a-z0-9][a-z0-9-]{1,39}")
RESERVED = ("archive", "import", "list", "model", "new", "none", "rename", "rules", "show", "unarchive")
RULES_MAX = 16000   # characters of the rules file that go into a session's instructions
RULES_HEAD = "The rules of the project {name} (from the owner, for every session of this project):\n"
NAME_MAX = 60
REPOS_MAX = 20


def slug_problem(slug):
    """Why the text is not a project slug, or None."""
    if not isinstance(slug, str) or not SLUG.fullmatch(slug):
        return "bad"
    return "reserved" if slug in RESERVED else None


def clean_repos(repos):
    """The repositories as a list of absolute-looking paths, in order, without repeats; anything else is dropped."""
    out = []
    for r in repos if isinstance(repos, list) else []:
        r = str(r).strip()
        if r and r not in out and len(out) < REPOS_MAX:
            out.append(r)
    return out


def get(st, slug):
    return (st.get("projects") or {}).get(slug)


def active(st):
    """Slugs of the projects that are not archived, in the order they were made."""
    return [s for s, p in (st.get("projects") or {}).items() if not p.get("archived")]


def of_direction(st, direction):
    """The project a direction (its slug) is in, or None."""
    return (st.get("direction_project") or {}).get(direction)


def of_session(st, name):
    """The project a session belongs to: its direction's, or — an executor — the project of whoever raised it, up the chain."""
    sessions = st.get("sessions") or {}
    seen, at = set(), name
    while at and at not in seen:
        seen.add(at)
        sess = sessions.get(at) or {}
        if sess.get("backlog") and of_direction(st, sess["backlog"]):
            return of_direction(st, sess["backlog"])
        at = sess.get("raised_by")
    return None


def directions(st, slug):
    """The sessions that lead the project's directions: [name] in the order of the state."""
    mine = {d for d, p in (st.get("direction_project") or {}).items() if p == slug}
    return [n for n, s in (st.get("sessions") or {}).items() if s.get("backlog") in mine and s.get("state") != "removed"]


def tree(st):
    """What the page draws: [{"slug","name","repos","model","effort","archived","directions":[names]}] and the sessions that lead a
    direction outside any project, "without a project"."""
    out = [{**{k: p.get(k) for k in ("slug", "name", "repos", "model", "effort", "archived")}, "directions": directions(st, s)}
           for s, p in (st.get("projects") or {}).items()]
    inside = {n for p in out for n in p["directions"]}
    loose = [n for n, s in (st.get("sessions") or {}).items() if s.get("backlog") and n not in inside and s.get("state") != "removed"]
    return out, loose


def rules_path(state_dir, slug):
    return os.path.join(state_dir, "projects", slug, "rules.md")


def rules_text(state_dir, slug):
    """The project's rules, cut at RULES_MAX; "" when there is no file."""
    try:
        with open(rules_path(state_dir, slug), encoding="utf-8") as f:
            return f.read(RULES_MAX + 1).strip()[:RULES_MAX]
    except OSError:
        return ""
