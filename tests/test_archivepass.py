"""The compression of old journal archives (core/archivefile.compress, core/archivepass.py, `hub journal compress |
decompress`): a .gz appears only after it reads back as the archive byte for byte, the plain file goes only after it;
the newest archives and the last days stay plain; off by default; the way back makes every archive plain again."""
import tests  # noqa: F401 — do not see the machine's settings
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

import platforms
from core import archivefile, archivepass, catalog, journal, journalcli
from core.daemon import Hub
from tests.test_snapshot import NullHost

OLD = time.time() - 30 * 86400
OWNER = {"channel": "cli", "owner": True}


def ev(seq, kind="note"):
    return {"seq": seq, "ts": 1000.0 + seq, "src": "host", "type": kind, "entity": None,
            "data": {"text": "the same words again " * 20}}


class Pass(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="archivepass-")
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.folder = os.path.join(self.dir, journal.ARCHIVE)
        os.makedirs(self.folder)
        self.paths = [self.archive(10 * i + 1, 10 * i + 10, OLD + i) for i in range(7)]
        cfg = tempfile.mkdtemp(prefix="archivepass-cfg-")
        self.addCleanup(platforms.current.rmtree, cfg)
        patcher = mock.patch.dict(os.environ, {"HUB_CONFIG": os.path.join(cfg, "hub.json")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def archive(self, first, last, when):
        path = os.path.join(self.folder, f"journal-{first}-{last}.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for seq in range(first, last + 1):
                f.write(json.dumps(ev(seq), separators=(",", ":")) + "\n")
        os.utime(path, (when, when))
        return path

    def content(self, path):
        with archivefile.open_archive(path) as f:
            return f.read()

    def test_compress_keeps_the_bytes_the_time_and_the_access_and_removes_the_plain_file(self):
        path = self.paths[0]
        os.chmod(path, 0o600)
        before, st = self.content(path), os.stat(path)
        freed = archivefile.compress(path)
        self.assertGreater(freed, 0)
        self.assertFalse(os.path.exists(path))
        gz = os.stat(path + ".gz")
        self.assertEqual(gz.st_mtime_ns, st.st_mtime_ns)   # portable: copied from the archive with os.utime
        if os.name == "posix":
            self.assertEqual(gz.st_mode & 0o777, 0o600)
        self.assertEqual(self.content(path), before)
        self.assertEqual(archivefile.size(path), len(before))
        self.assertEqual([n for n in os.listdir(self.folder) if n.endswith(".tmp")], [])

    def test_decompress_gives_the_same_file_back(self):
        path = self.paths[0]
        before = self.content(path)
        archivefile.compress(path)
        self.assertGreater(archivefile.decompress(path), 0)
        self.assertFalse(os.path.exists(path + ".gz"))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertIsNone(archivefile.decompress(path))   # plain: nothing to do

    def test_an_archive_that_does_not_compress_stays_plain_and_is_not_tried_again(self):
        path = self.paths[0]
        with open(path, "wb") as f:
            f.write(os.urandom(200_000))
        os.utime(path, (OLD, OLD))
        self.assertIsNone(archivefile.compress(path))
        self.assertTrue(os.path.exists(path))
        self.assertFalse(os.path.exists(path + ".gz"))
        archivepass.run(self.dir)
        self.assertNotIn(path, archivepass.due(self.dir))   # in the skip list now

    def test_an_archive_rewritten_while_it_was_compressed_is_left_as_the_other_writer_made_it(self):
        path, real = self.paths[0], archivefile._write_gz

        def meanwhile(tmp, chunks):   # scrub rewrites the archive while the compression reads it
            got = real(tmp, chunks)
            with open(path, "ab") as f:
                f.write(json.dumps(ev(99), separators=(",", ":")).encode() + b"\n")
            return got
        with mock.patch("core.archivefile._write_gz", meanwhile):
            with self.assertRaises(archivefile.Changed):
                archivefile.compress(path)
        self.assertFalse(os.path.exists(path + ".gz"))
        self.assertEqual(journal.read(path)[-1]["seq"], 99)

    def test_a_held_plain_file_is_left_next_to_its_gz_and_settled_later(self):
        path = self.paths[0]
        before = self.content(path)
        with mock.patch("core.archivefile.os.unlink", side_effect=PermissionError("held")):
            archivefile.compress(path)
        self.assertTrue(os.path.exists(path) and os.path.exists(path + ".gz"))
        self.assertEqual(self.content(path), before)   # readers take the plain one
        self.assertEqual(journal.archives(self.dir).count(path), 1)
        self.assertTrue(archivefile.settle(path))
        self.assertFalse(os.path.exists(path))

    def test_the_newest_archives_and_the_last_days_stay_plain(self):
        fresh = self.archive(71, 80, time.time() - 86400)
        due = archivepass.due(self.dir, days=7)
        self.assertEqual(due, self.paths[:4])   # the newest four (three old ones and the fresh one) are never due
        self.assertNotIn(fresh, due)
        self.assertEqual(archivepass.due(self.dir, days=60), [])

    def test_a_pass_compresses_the_due_archives_and_a_repeat_finds_nothing(self):
        plain = {p: self.content(p) for p in self.paths}
        got = archivepass.run(self.dir)
        self.assertEqual(got["done"], 3)
        self.assertGreater(got["freed"], 0)
        for p in self.paths[:3]:
            self.assertTrue(archivefile.compressed(p))
        for p in self.paths[3:]:
            self.assertFalse(archivefile.compressed(p))
        self.assertEqual({p: self.content(p) for p in self.paths}, plain)
        self.assertEqual(archivepass.run(self.dir)["done"], 0)

    def test_a_pass_stops_when_the_disk_has_less_room_than_an_archive_needs(self):
        full = mock.Mock(free=archivepass.SPARE)
        with mock.patch("core.archivepass.shutil.disk_usage", return_value=full):
            got = archivepass.run(self.dir, say=lambda line: None)
        self.assertEqual((got["done"], got["stopped"]), (0, "space"))
        self.assertFalse(any(archivefile.compressed(p) for p in self.paths))

    def test_a_pass_stops_after_three_plain_files_it_could_not_remove(self):
        extra = [self.archive(100 + 10 * i, 109 + 10 * i, OLD + 10 + i) for i in range(3)]
        lines = []
        with mock.patch("core.archivefile.os.unlink", side_effect=PermissionError("held")):
            got = archivepass.run(self.dir, say=lines.append)
        self.assertEqual((got["held"], got["stopped"]), (archivepass.PAIRS, "held"))
        self.assertTrue(lines)
        self.assertTrue(extra)

    def test_one_pass_at_a_time(self):
        with platforms.current.exclusive(os.path.join(self.dir, archivepass.LOCK)):
            self.assertIsNone(archivepass.run(self.dir))

    def test_a_writer_s_temporary_file_of_a_cut_pass_is_removed_after_an_hour(self):
        old = os.path.join(self.folder, ".journal-1-10.jsonl.gz.compress.123.x.tmp")
        new = os.path.join(self.folder, ".journal-11-20.jsonl.gz.compress.124.y.tmp")
        for p, when in ((old, time.time() - 2 * archivepass.STALE), (new, time.time())):
            open(p, "w").close()
            os.utime(p, (when, when))
        archivepass.run(self.dir)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(new))

    def test_off_by_default_the_background_pass_does_nothing(self):
        archivepass.main(self.dir)
        self.assertFalse(any(archivefile.compressed(p) for p in self.paths))
        self.assertEqual(catalog.DEFAULTS["journal"]["compress"], False)

    def test_on_the_background_pass_compresses_and_the_rotation_starts_it(self):
        with open(os.environ["HUB_CONFIG"], "w", encoding="utf-8") as f:
            json.dump({"journal": {"compress": True}}, f)
        with redirect_stdout(io.StringIO()):
            archivepass.main(self.dir)
        self.assertTrue(archivefile.compressed(self.paths[0]))
        with mock.patch.object(journal, "rotate", return_value="archived"), \
                mock.patch.object(archivepass, "start") as start:
            self.assertEqual(archivepass.rotate(self.dir, {}, {"compress": False}), "archived")
            start.assert_not_called()
            archivepass.rotate(self.dir, {}, {"compress": True})
            start.assert_called_once_with(self.dir)

    def test_the_command_counts_turns_on_compresses_and_the_way_back_turns_off(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(journalcli.main(["compress"], self.dir, owner_or_hub=False), 0)
        self.assertFalse(any(archivefile.compressed(p) for p in self.paths))
        self.assertIn("3", out.getvalue())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(journalcli.main(["compress", "--apply"], self.dir, owner_or_hub=True), 0)
        self.assertTrue(all(archivefile.compressed(p) for p in self.paths[:3]))
        self.assertIs(archivepass.settings(self.dir).get("compress"), True)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(journalcli.main(["decompress", "--apply"], self.dir, owner_or_hub=True), 0)
        self.assertFalse(any(archivefile.compressed(p) for p in self.paths))
        self.assertIs(archivepass.settings(self.dir).get("compress"), False)

    def test_any_session_compresses_and_decompresses_compact_stays_the_owners(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(journalcli.main(["compress", "--apply"], self.dir, owner_or_hub=False), 0)
        self.assertTrue(all(archivefile.compressed(p) for p in self.paths[:3]))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(journalcli.main(["decompress", "--apply"], self.dir, owner_or_hub=False), 0)
        self.assertFalse(any(archivefile.compressed(p) for p in self.paths))
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(journalcli.main(["compact"], self.dir, owner_or_hub=False), 1)


class HubRotation(Pass):
    """hubd's own rotation: with the default settings not one archive file changes and no process starts."""

    def rotate(self, journal_settings=None):
        hub = Hub(self.dir, NullHost(), registry_dir=self.dir)
        if journal_settings is not None:
            hub.config = {**hub.config, "journal": journal_settings}
        hub.record("message.received", None, {"to": "a", "text": "grown", **OWNER})
        hub.rotate_bytes, hub.carried = 1, 0
        with mock.patch.object(archivepass.subprocess, "Popen") as popen, redirect_stdout(io.StringIO()):
            hub.rotate_if_big()
        self.assertEqual(len(journal.archives(self.dir)), len(self.paths) + 1)   # it did rotate
        return popen

    def files(self):
        return {p: (os.stat(p).st_ino, os.stat(p).st_size, os.stat(p).st_mtime_ns) for p in self.paths}   # portable: the same files before and after, ino and size catch a rewrite too

    def test_by_default_a_rotation_changes_no_archive_and_starts_no_process(self):
        before = self.files()
        popen = self.rotate()
        popen.assert_not_called()
        self.assertEqual(self.files(), before)
        self.assertEqual([n for n in os.listdir(self.folder) if n.endswith((".gz", ".tmp"))], [])

    def test_with_the_setting_on_a_rotation_starts_the_pass(self):
        popen = self.rotate({"compress": True})
        popen.assert_called_once()
        self.assertIn("archivepass", popen.call_args.args[0][-1])


for _name in [n for n in dir(Pass) if n.startswith("test_")]:   # HubRotation takes the helpers, not the cases
    setattr(HubRotation, _name, None)


if __name__ == "__main__":
    unittest.main()
