"""`hub project …` and `hub direction move` (fork stage 5): the commands over the project facts. The core decides; this only reads
the words, asks for the facts (`put`) and prints. `put` is the CLI's own (bin/hub): it waits for the core and prints a refusal."""
import json
import os
import re

from core import engines, i18n, projects


class Bad(Exception):
    pass


def _opts(words, values=(), switches=(), repeat=()):
    """(positional words, {flag: value}, {flag: [values]}). values: `--flag value`; switches: a bare `--flag`; repeat: `--flag value`
    that may come more than once."""
    pos, one, many = [], {}, {}
    i = 0
    while i < len(words):
        w = words[i]
        if w in values or w in repeat:
            if i + 1 >= len(words):
                raise Bad(i18n.t("cli.project.need_value", flag=w))
            if w in repeat:
                many.setdefault(w, []).append(words[i + 1])
            else:
                one[w] = words[i + 1]
            i += 2
        elif w in switches:
            one[w] = True
            i += 1
        elif w.startswith("--"):
            raise Bad(i18n.t("cli.project.bad_flag", flag=w))
        else:
            pos.append(w)
            i += 1
    return pos, one, many


def legacy(cfg):
    """The records of hub.json `projects` ({name: {"path", "about"}}) as [(slug, name, [path])]; a name that is no slug is
    turned into one (lowercase, anything else a hyphen) and skipped if it still is not."""
    out = []
    for name, rec in sorted(((cfg or {}).get("projects") or {}).items()):
        if not isinstance(rec, dict) or not rec.get("path"):
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")
        if projects.slug_problem(slug) is None:
            out.append((slug, str(name), [str(rec["path"])]))
    return out


def line(p, st):
    n = len(projects.directions(st, p["slug"]))
    pick = engines.label(p.get("model") or "", p.get("effort") or "") or i18n.t("cli.project.no_model")
    return i18n.t("cli.project.line", slug=p["slug"].ljust(22), name=p["name"], n=n, model=pick,
                  archived=i18n.t("cli.project.archived") if p.get("archived") else "")


def model_form(text):
    """The model as the core takes it (a bare listed Codex id becomes codex/<id>: bin/hub codex_model); set by bin/hub."""
    return MODEL_FORM(text)


def _same(text):
    return text


MODEL_FORM = _same


def main(rest, st, put, cfg=None, state_dir=None, say=print):
    """Run `hub project <rest>`; returns the exit code."""
    sub, args = (rest[0], rest[1:]) if rest else ("list", [])
    try:
        if sub in ("list", "show", "rules", "import"):
            return _read(sub, args, st, put, cfg, state_dir, say)
        if sub == "new":
            pos, one, many = _opts(args, values=("--name",), repeat=("--repo",))
            if len(pos) != 1:
                raise Bad(i18n.t("cli.project.usage_new"))
            repos = [os.path.abspath(os.path.expanduser(r)) for r in many.get("--repo", [])]
            return _done(put("project.created", None, {"slug": pos[0], **({"name": one["--name"]} if "--name" in one else {}),
                                                       **({"repos": repos} if repos else {})}))
        if sub == "model":
            # `hub project model <slug> <provider>/<model> [--effort L] [--pinned keep|move]`: the project's default and the cascade
            pos, one, _ = _opts(args, values=("--effort", "--pinned"))
            if len(pos) != 2 or one.get("--pinned") not in (None, "keep", "move"):
                raise Bad(i18n.t("cli.project.usage_model"))
            return _done(put("project.switch_requested", None, {
                "slug": pos[0], "model": model_form(pos[1]), **({"effort": one["--effort"]} if "--effort" in one else {}),
                **({"decisions": {"*": one["--pinned"]}} if "--pinned" in one else {})}))
        if sub == "rename" and len(args) >= 2:
            return _done(put("project.renamed", None, {"slug": args[0], "name": " ".join(args[1:])}))
        if sub in ("archive", "unarchive") and len(args) == 1:
            return _done(put(f"project.{sub}d", None, {"slug": args[0]}))
        raise Bad(i18n.t("cli.project.usage"))
    except Bad as e:
        say(str(e))
        return 2


def _done(ok):
    """`put` answers True when the core took the fact (or has it in the mailbox), False when it refused: the exit code."""
    return 0 if ok else 1


def _read(sub, args, st, put, cfg, state_dir, say):
    table = st.get("projects") or {}
    if sub == "list":
        pos, one, _ = _opts(args, switches=("--all", "--json"))
        rows = [p for p in table.values() if one.get("--all") or not p.get("archived")]
        if one.get("--json"):
            say(json.dumps(projects_tree(st), ensure_ascii=False, indent=1))
            return 0
        for p in rows:
            say(line(p, st))
        tree, loose = projects.tree(st)
        if loose:
            say(i18n.t("cli.project.loose", names=", ".join(loose)))
        if not rows and not loose:
            say(i18n.t("cli.project.none"))
        return 0
    if sub == "import":
        done, skipped = 0, 0
        for slug, name, repos in legacy(cfg):
            if slug in table:
                skipped += 1
                continue
            if put("project.created", None, {"slug": slug, "name": name, "repos": repos}):
                done += 1
        say(i18n.t("cli.project.imported", done=done, skipped=skipped))
        return 0
    pos, _, _ = _opts(args)
    if len(pos) != 1:
        raise Bad(i18n.t("cli.project.usage"))
    p = table.get(pos[0])
    if not p:
        raise Bad(i18n.t("cli.project.unknown", slug=pos[0]))
    if sub == "rules":
        path = projects.rules_path(state_dir, p["slug"])
        say(i18n.t("cli.project.rules", path=path, size=os.path.getsize(path) if os.path.isfile(path) else 0))
        return 0
    say(line(p, st))
    for r in p.get("repos") or []:
        say(i18n.t("cli.project.repo", path=r))
    for n in projects.directions(st, p["slug"]):
        sess = st["sessions"][n]
        say(i18n.t("cli.project.direction", name=n, slug=sess.get("backlog"), state=sess.get("state")))
    return 0


def projects_tree(st):
    tree, loose = projects.tree(st)
    return {"projects": tree, "without_project": loose}


def move(args, put):
    """`hub direction move <slug> --project <slug>|--none` -> exit code."""
    try:
        pos, one, _ = _opts(args, values=("--project",), switches=("--none",))
        if len(pos) != 1 or ("--project" in one) == ("--none" in one):
            raise Bad(i18n.t("cli.project.usage_move"))
    except Bad as e:
        print(str(e))
        return 2
    return _done(put("direction.moved", None, {"direction": pos[0], "project": one.get("--project")}))
