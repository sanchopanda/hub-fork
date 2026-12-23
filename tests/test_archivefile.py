"""An archive kept compressed (core/archivefile.py) reads under its name as the plain one does: the
journal's readers get the same events, the size of the content and the archive's time; a damaged one is an OSError."""
import tests  # noqa: F401 — do not see the machine's settings
import ast
import gzip
import json
import os
import tempfile
import unittest
from unittest import mock

import platforms
from core import archivefile, journal


def ev(seq, kind="note", entity=None, data=None):
    return {"seq": seq, "ts": 1000.0 + seq, "src": "host", "type": kind, "entity": entity, "data": data or {}}


def lines(events):
    return "".join(json.dumps(e, separators=(",", ":")) + "\n" for e in events).encode()


def gzip_file(path, keep=False):
    """path -> path.gz (the content, the time, the access), the plain one removed unless keep."""
    st = os.stat(path)
    with open(path, "rb") as f:
        data = f.read()
    with open(path + ".gz", "wb") as out:
        with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=6, mtime=0) as g:
            g.write(data)
    os.chmod(path + ".gz", st.st_mode & 0o7777)
    os.utime(path + ".gz", ns=(st.st_atime_ns, st.st_mtime_ns))   # portable: the time the test set with utime, copied
    if not keep:
        os.remove(path)


class ArchiveFile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="archivefile-")
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.path = os.path.join(self.dir, "journal-1-3.jsonl")
        self.data = lines([ev(1), ev(2), ev(3)])
        with open(self.path, "wb") as f:
            f.write(self.data)
        os.utime(self.path, (1_700_000_000, 1_700_000_000))

    def test_a_plain_archive_opens_as_before(self):
        with archivefile.open_archive(self.path) as f:
            self.assertEqual(f.read(), self.data)
        self.assertEqual(archivefile.size(self.path), len(self.data))
        self.assertEqual(archivefile.disk(self.path), self.path)

    def test_a_compressed_archive_reads_under_its_name_with_its_size_and_time(self):
        gzip_file(self.path)
        self.assertFalse(os.path.exists(self.path))
        self.assertTrue(archivefile.exists(self.path))
        with archivefile.open_archive(self.path) as f:
            self.assertEqual(list(f), self.data.splitlines(keepends=True))
            self.assertEqual(archivefile.stat_of(f).st_size, len(self.data))
        st = archivefile.stat(self.path)
        self.assertEqual(st.st_size, len(self.data))
        self.assertEqual(int(st.st_mtime), 1_700_000_000)   # portable: set by os.utime in setUp, whole seconds
        self.assertEqual(archivefile.mtime(self.path), st.st_mtime)   # portable: the same file read twice
        self.assertEqual(archivefile.disk(self.path), self.path + ".gz")
        self.assertEqual(archivefile.disk_size(self.path), os.path.getsize(self.path + ".gz"))
        self.assertLess(archivefile.disk_size(self.path), len(self.data) + 64)

    def test_with_both_files_the_plain_one_is_read(self):
        gzip_file(self.path, keep=True)
        with archivefile.open_archive(self.path) as f:
            self.assertEqual(f.name, self.path)

    def test_a_name_moved_to_gz_between_the_listing_and_the_opening_is_found(self):
        """The listing saw the plain file; the compression replaced it before the reader opened it."""
        listed = journal.archives(self.dir) or [self.path]
        real = open
        gzip_file(self.path, keep=True)

        def gone_once(path, *a, **kw):   # the plain file goes right when the reader opens it
            if path == self.path and os.path.exists(self.path):
                os.remove(self.path)
            return real(path, *a, **kw)
        with mock.patch("builtins.open", gone_once):
            with archivefile.open_archive(listed[0]) as f:
                self.assertEqual(f.read(), self.data)

    def test_a_name_moved_back_to_plain_between_the_two_tries_is_found(self):
        """A decompression put the plain file back and removed the .gz between the two tries."""
        gzip_file(self.path)
        real = open
        tries = []

        def moved(path, *a, **kw):
            tries.append(path)
            if path == self.path + ".gz" and not os.path.exists(self.path):
                with real(self.path, "wb") as out:
                    out.write(self.data)
                os.remove(self.path + ".gz")
            return real(path, *a, **kw)
        with mock.patch("builtins.open", moved):
            with archivefile.open_archive(self.path) as f:
                self.assertEqual(f.read(), self.data)
        self.assertEqual(tries[-1], self.path)

    def test_a_gone_archive_is_file_not_found(self):
        os.remove(self.path)
        with self.assertRaises(FileNotFoundError):
            archivefile.open_archive(self.path)
        with self.assertRaises(FileNotFoundError):
            archivefile.size(self.path)
        self.assertFalse(archivefile.exists(self.path))
        self.assertEqual(archivefile.disk_size(self.path), 0)

    def test_a_damaged_gz_is_an_os_error(self):
        gzip_file(self.path)
        with open(self.path + ".gz", "rb") as f:
            whole = f.read()
        for name, broken in (("cut short", whole[:len(whole) // 2] + whole[-8:]),
                             ("crc", whole[:-8] + b"\0\0\0\0" + whole[-4:]),
                             ("header", b"XX" + whole[2:])):
            with self.subTest(name), open(self.path + ".gz", "wb") as out:
                out.write(broken)
            with self.subTest(name), self.assertRaises(archivefile.Damaged):
                with archivefile.open_archive(self.path) as f:
                    f.read()
            self.assertTrue(issubclass(archivefile.Damaged, OSError))

    def test_a_gz_too_short_for_a_trailer_is_damaged(self):
        with open(self.path + ".gz", "wb") as out:
            out.write(b"\x1f\x8b")
        os.remove(self.path)
        with self.assertRaises(archivefile.Damaged):
            archivefile.open_archive(self.path)


class JournalReaders(unittest.TestCase):
    """The journal's own archive readers on a compressed archive give what they give on the plain one."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="archivefile-journal-")
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.arch = os.path.join(self.dir, journal.ARCHIVE)
        os.makedirs(self.arch)
        first = [ev(1), ev(2, "question.asked", "s", {"id": "q2"}), ev(3)]
        snap = {"seq": 3, "ts": 1003.0, "src": "core", "type": "core.snapshot", "entity": None,
                "data": {"why": "rotate", "archive": "journal-1-3.jsonl", "state": {}}}
        second = [snap, ev(4, "question.withdrawn", "s", {"id": "q2"}), ev(5)]
        self.a1, self.a2 = os.path.join(self.arch, "journal-1-3.jsonl"), os.path.join(self.arch, "journal-3-5.jsonl")
        for path, events in ((self.a1, first), (self.a2, second)):
            with open(path, "wb") as f:
                f.write(lines(events))
        with open(os.path.join(self.dir, "journal.jsonl"), "wb") as f:
            f.write(lines([ev(6), ev(7)]))

    def answers(self):
        return {"archives": journal.archives(self.dir), "read": journal.read(self.a1),
                "events_at": journal.events_at(self.dir, [2, 4, 7]),
                "closing": journal.closing_of(self.dir, 2, None), "before": journal.before(self.a2)}

    def test_the_same_answers_with_the_archives_compressed(self):
        plain = self.answers()
        gzip_file(self.a1)
        gzip_file(self.a2)
        self.assertEqual(sorted(os.listdir(self.arch)), ["journal-1-3.jsonl.gz", "journal-3-5.jsonl.gz"])
        self.assertEqual(self.answers(), plain)
        self.assertEqual(plain["before"], self.a1)
        self.assertEqual(plain["closing"]["seq"], 4)

    def test_an_archive_with_both_files_is_listed_once(self):
        gzip_file(self.a1, keep=True)
        self.assertEqual(journal.archives(self.dir), [self.a1, self.a2])

    def test_a_backfill_finds_a_compressed_archive(self):
        with open(os.path.join(self.dir, "journal.jsonl"), "wb") as f:
            f.write(lines([{"seq": 5, "ts": 1005.0, "src": "core", "type": "core.snapshot", "entity": None,
                            "data": {"why": "rotate-start", "archive": "journal-3-5.jsonl", "state": {}}}]))
        gzip_file(self.a2)
        self.assertTrue(journal.needs_backfill(self.dir))


class Writers(unittest.TestCase):
    """Every replacement is checked before it is made; a plain file and a .gz under one name are settled, never guessed."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="archivefile-writers-")
        self.addCleanup(platforms.current.rmtree, self.dir)
        os.makedirs(os.path.join(self.dir, journal.ARCHIVE))
        self.path = os.path.join(self.dir, journal.ARCHIVE, "journal-1-3.jsonl")
        self.data = lines([ev(1), ev(2), ev(3)])
        with open(self.path, "wb") as f:
            f.write(self.data)

    def test_a_pair_holding_the_same_bytes_keeps_the_gz(self):
        gzip_file(self.path, keep=True)
        self.assertTrue(archivefile.settle(self.path))
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.path))), ["journal-1-3.jsonl.gz"])

    def test_a_gz_that_is_not_the_plain_file_is_set_aside_and_the_plain_one_stays(self):
        gzip_file(self.path, keep=True)
        with open(self.path, "ab") as f:
            f.write(lines([ev(4)]))
        self.assertTrue(archivefile.settle(self.path))
        names = sorted(os.listdir(os.path.dirname(self.path)))
        self.assertEqual(names[0], "journal-1-3.jsonl")
        self.assertTrue(names[1].startswith("journal-1-3.jsonl.gz" + archivefile.CONFLICT))
        self.assertEqual(journal.archives(self.dir), [self.path])   # the one set aside is no archive
        self.assertEqual(len(journal.read(self.path)), 4)

    def test_a_held_plain_file_leaves_the_pair_for_the_next_try(self):
        gzip_file(self.path, keep=True)
        with mock.patch("core.archivefile.os.unlink", side_effect=PermissionError("held")):
            self.assertFalse(archivefile.settle(self.path))
        self.assertTrue(os.path.exists(self.path) and os.path.exists(self.path + ".gz"))
        self.assertTrue(archivefile.settle(self.path))

    def test_a_reader_holding_the_plain_file_while_it_is_compressed_loses_nothing(self):
        # a real open handle, not a patched unlink: Windows refuses to remove the file (the pair waits), POSIX removes
        # it under the reader; either way the archive reads whole, and the next settle leaves only the .gz
        with open(self.path, "rb") as held:
            self.assertIsNotNone(archivefile.compress(self.path))
            self.assertEqual(held.read(), self.data)
            self.assertEqual([e["seq"] for e in journal.read(self.path)], [1, 2, 3])
        self.assertTrue(archivefile.settle(self.path))
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.path))), ["journal-1-3.jsonl.gz"])
        self.assertEqual([e["seq"] for e in journal.read(self.path)], [1, 2, 3])

    def test_rewrite_replaces_the_gz_with_what_was_written_keeping_its_time(self):
        os.utime(self.path, (1_700_000_000, 1_700_000_000))
        gzip_file(self.path)
        archivefile.rewrite(self.path, [lines([ev(1)]), lines([ev(3)])])
        self.assertEqual([e["seq"] for e in journal.read(self.path)], [1, 3])
        self.assertEqual(int(archivefile.mtime(self.path)), 1_700_000_000)   # portable: set by os.utime above
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.path)) if n.endswith(".tmp")], [])

    def test_rewrite_leaves_a_gz_another_writer_replaced_meanwhile(self):
        gzip_file(self.path)

        def chunks():   # another writer replaces the .gz while this one writes
            yield lines([ev(1)])
            gzip_file_from(self.path, lines([ev(9)]))
        with self.assertRaises(archivefile.Changed):
            archivefile.rewrite(self.path, chunks())
        self.assertEqual([e["seq"] for e in journal.read(self.path)], [9])
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.path)) if n.endswith(".tmp")], [])

    def test_rewrite_refuses_a_file_that_does_not_read_back_as_written(self):
        gzip_file(self.path)
        with mock.patch("core.archivefile._content", return_value=("0" * 64, 1)):
            with self.assertRaises(archivefile.Damaged):
                archivefile.rewrite(self.path, [lines([ev(1)])])
        self.assertEqual([e["seq"] for e in journal.read(self.path)], [1, 2, 3])


def gzip_file_from(path, data):
    """path.gz replaced by a new file of data (another inode)."""
    tmp = path + ".other"
    with open(tmp, "wb") as out, gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as g:
        g.write(data)
    os.replace(tmp, path + ".gz")


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIRECT = {"open", "os.stat", "os.lstat", "os.path.getsize", "os.path.getmtime", "os.path.exists", "os.path.isfile"}


def _name(node):
    """a, a.b, a.b.c of a call's function; None for anything else."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.insert(0, node.attr)
        node = node.value
    return ".".join([node.id, *parts]) if isinstance(node, ast.Name) else None


def direct_reads(source):
    """[(line, call)] where a loop over journal.archives(...) / _journal_files(...) opens or looks at its archive path
    directly — not through core/archivefile, which finds the file whichever way it lies."""
    found = []
    for loop in ast.walk(ast.parse(source)):
        if not isinstance(loop, (ast.For, ast.comprehension)) or not isinstance(loop.target, ast.Name):
            continue
        listed = [_name(c.func) for c in ast.walk(loop.iter) if isinstance(c, ast.Call)]
        if not any(n and n.split(".")[-1] in ("archives", "_journal_files", "_journals") for n in listed):
            continue
        body = loop.body if isinstance(loop, ast.For) else []
        for node in (n for part in body for n in ast.walk(part)):
            if isinstance(node, ast.Call) and _name(node.func) in DIRECT and node.args \
                    and isinstance(node.args[0], ast.Name) and node.args[0].id == loop.target.id:
                found.append((node.lineno, _name(node.func)))
    return found


class Sentinel(unittest.TestCase):
    """A new reader of the archives that opens their paths directly would silently miss the compressed ones."""

    def test_no_loop_over_the_archives_opens_an_archive_path_directly(self):
        bad = []
        for folder in ("core", "modules", "bin", "embed"):
            for dirpath, _, files in os.walk(os.path.join(ROOT, folder)):
                for f in files:
                    path = os.path.join(dirpath, f)
                    if not (f.endswith(".py") or folder == "bin") or "/tests/" in path:
                        continue
                    try:
                        with open(path, encoding="utf-8") as src:
                            hits = direct_reads(src.read())
                    except (SyntaxError, UnicodeDecodeError, ValueError):
                        continue
                    bad += [f"{os.path.relpath(path, ROOT)}:{line} {call}" for line, call in hits]
        self.assertEqual(bad, [], "read archives through core/archivefile (open_archive, stat, size, mtime, exists)")

    def test_the_sentinel_sees_a_direct_read(self):
        src = "for p in journal.archives(d):\n    if os.path.getmtime(p) > 0:\n        open(p, 'rb')\n"
        self.assertEqual(direct_reads(src), [(2, "os.path.getmtime"), (3, "open")])


if __name__ == "__main__":
    unittest.main()
