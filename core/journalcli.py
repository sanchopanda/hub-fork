"""`hub journal compact | compress | decompress` — the archives of the journal (core/journal.compact_archives,
core/archivepass.py). Without --apply each only counts. compact stays the owner's and the hub's; compress and
decompress are any session's (they change how an archive is kept, not what it holds).

- compact [--apply] [--backup]: every archive but the newest without what rotation repeated.
- compress [--apply]: the plain archives older than journal.compress_after_days kept as gzip; --apply also turns
  journal.compress on, so every next rotation compresses what grows old.
- decompress [--apply]: every compressed archive plain again (the way back to a core that does not read .gz); --apply
  turns journal.compress off first and waits for a pass that is running.
"""
import os
import sys
import time

from core import archivefile, archivepass, catalog, i18n, journal

FLAGS = {"compact": {"--apply", "--backup"}, "compress": {"--apply"}, "decompress": {"--apply"}}


def main(rest, state_dir, owner_or_hub):
    """-> the exit code; owner_or_hub: the caller is the owner (a terminal) or the hub's session (compact asks)."""
    what, flags = rest[0], set(rest[1:])
    if not flags <= FLAGS[what]:
        print(f"hub journal {what} [{'] ['.join(sorted(FLAGS[what]))}]", file=sys.stderr)
        return 2
    if what == "compact" and not owner_or_hub:
        print(i18n.t("cli.compact.only_owner"), file=sys.stderr)
        return 1
    run = {"compact": compact, "compress": compress, "decompress": decompress}[what]
    return run(state_dir, "--apply" in flags, flags)


def compact(state_dir, apply, flags):
    """archives an earlier hub wrote whole (journal.compact_archives): only by this command, owner or hub."""
    backup, short = "--backup" in flags, []

    def no_space(path, need):   # the archive was skipped: the next run will take it again
        short.append(path)
        print(i18n.t("cli.scrub.no_space", name=os.path.basename(path), mb=need >> 20))

    def failed(path, error):
        short.append(path)
        print(i18n.t("cli.compact.failed", name=os.path.basename(path), error=error))
    backup_dir = os.path.join(state_dir, "backup", time.strftime("compact-%Y%m%d-%H%M%S")) if backup and apply else None
    if apply and not backup:   # the archives are rewritten in place: there is no way back
        print(i18n.t("cli.compact.no_backup"), file=sys.stderr)
    found = journal.compact_archives(state_dir, apply=apply, backup_dir=backup_dir, no_space=no_space, failed=failed)
    for path, before, after in found:
        print(i18n.t("cli.compact.archive", name=os.path.basename(path), before=before >> 20, after=after >> 20))
    before, after = sum(f[1] for f in found), sum(f[2] for f in found)
    if not found and not short:
        print(i18n.t("cli.compact.none"))
    elif not apply:
        print(i18n.t("cli.compact.found", before=before >> 20, after=after >> 20, free=(before - after) >> 20))
    elif found:
        print(i18n.t("cli.compact.done", count=len(found), free=(before - after) >> 20)
              + (" " + i18n.t("cli.compact.backup", path=backup_dir) if backup_dir else ""))
    return 1 if short else 0


def _set(state_dir, on):
    """journal.compress in hub.json (the other journal settings kept)."""
    with catalog.edit_settings(catalog.config_path(state_dir)) as raw:
        section = raw.get("journal") if isinstance(raw.get("journal"), dict) else {}
        raw["journal"] = {**section, "compress": on}


def compress(state_dir, apply, flags):
    days = archivepass.days_of(archivepass.settings(state_dir))
    if not apply:
        todo = archivepass.due(state_dir, days)
        if todo:
            print(i18n.t("cli.compress.found", count=len(todo), days=days,
                         mb=sum(os.path.getsize(p) for p in todo) >> 20))
        else:
            print(i18n.t("cli.compress.none", days=days))
        return 0
    _set(state_dir, True)
    print(i18n.t("cli.compress.on", days=days))
    got = archivepass.run(state_dir, days, say=print)
    if got is None:
        print(i18n.t("cli.compress.busy"))
        return 1
    if got["done"]:
        print(i18n.t("cli.compress.done", count=got["done"], mb=got["freed"] >> 20))
    elif not got["stopped"]:
        print(i18n.t("cli.compress.none", days=days))
    if got["stopped"]:
        print(i18n.t("cli.compress.stopped"))
        return 1
    return 0


def decompress(state_dir, apply, flags):
    paths = archivepass.compressed(state_dir)
    if not paths:
        print(i18n.t("cli.compress.decompress_none"))
        return 0
    if not apply:
        more = sum(archivefile.size(p) - archivefile.disk_size(p) for p in paths)
        print(i18n.t("cli.compress.decompress_found", count=len(paths), mb=more >> 20))
        return 0
    _set(state_dir, False)   # first: a rotation meanwhile must not compress them again
    print(i18n.t("cli.compress.off"))
    n, more = archivepass.decompress_all(state_dir, say=print)
    print(i18n.t("cli.compress.decompressed", count=n, mb=more >> 20))
    return 0 if n == len(paths) else 1
