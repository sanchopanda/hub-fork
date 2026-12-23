"""A writer of a compressed archive dies (kill -9) or runs out of disk at any step: the archive still reads as it was,
with its time and access, and the next try leaves one file under its name (core/archivefile.py)."""
import tests  # noqa: F401 — do not see the machine's settings
import errno
import gzip
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

import platforms
from core import archivefile, archivepass, journal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WHEN = time.time() - 30 * 86400
CONTENT = b"".join(b'{"seq":%d,"type":"note","data":{"text":"the same words again"}}\n' % n for n in range(1, 4001))
NEW = CONTENT.replace(b"the same words again", b"other words this time")   # what a rewrite of a .gz makes

# a child process: patches one step of core/archivefile to die as kill -9 does (no finally, no cleanup), then runs it
CHILD = """
import gzip, os, signal, sys
from core import archivefile
path, work, step = sys.argv[1], sys.argv[2], sys.argv[3]
NEW = open(path + ".new", "rb").read() if work == "rewrite" else b""

def die():
    if hasattr(signal, "SIGKILL"):
        os.kill(os.getpid(), signal.SIGKILL)
    os._exit(137)

def before(obj, name):
    setattr(obj, name, lambda *a, **k: die())

def after(obj, name):
    real = getattr(obj, name)
    def run(*a, **k):
        real(*a, **k)
        die()
    setattr(obj, name, run)

if step == "mid-write":
    if work == "decompress":
        real = archivefile._chunks
        def half(f):
            it = real(f)
            yield next(it)[:1000]
            die()
        archivefile._chunks = half
    else:
        after(gzip.GzipFile, "write")
elif step == "written":
    before(archivefile, "_content")
elif step == "checked":
    before(os, "chmod")
elif step == "before-replace":
    before(archivefile, "_replace")
elif step == "after-replace":
    after(archivefile, "_replace")
elif step == "before-remove":
    before(os, "unlink")
elif step == "after-remove":
    after(os, "unlink")

if work == "rewrite":
    archivefile.rewrite(path, iter([NEW]))
else:
    getattr(archivefile, work)(path)
sys.exit(3)   # the step was never reached
"""


class Crash(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="archivecrash-")
        self.addCleanup(platforms.current.rmtree, self.dir)
        self.folder = os.path.join(self.dir, journal.ARCHIVE)
        os.makedirs(self.folder)
        self.path = os.path.join(self.folder, "journal-1-4000.jsonl")

    def make(self, work):
        with open(self.path, "wb") as f:
            f.write(CONTENT)
        os.chmod(self.path, 0o600)
        os.utime(self.path, (WHEN, WHEN))
        if work != "compress":
            archivefile.compress(self.path)
        if work == "rewrite":
            with open(self.path + ".new", "wb") as f:
                f.write(NEW)

    def die_at(self, work, step):
        env = {**os.environ, "PYTHONPATH": ROOT}
        done = subprocess.run([sys.executable, "-c", textwrap.dedent(CHILD), self.path, work, step], cwd=ROOT, env=env,
                              capture_output=True, timeout=60)
        self.assertNotIn(done.returncode, (0, 1, 3), done.stderr.decode(errors="replace"))   # it did die there

    def read(self):
        with archivefile.open_archive(self.path) as f:
            return f.read()

    def check(self, allowed):
        """Readable whole as one of allowed; time and access kept; after settling one file under the name."""
        got = self.read()
        self.assertIn(got, allowed)
        self.assertEqual(journal.archives(self.dir), [self.path])
        self.assertTrue(archivefile.settle(self.path))
        self.assertEqual(self.read(), got)
        here = [p for p in (self.path, self.path + ".gz") if os.path.exists(p)]
        self.assertEqual(len(here), 1)
        self.assertEqual([n for n in os.listdir(self.folder) if ".conflict-" in n], [])
        st = os.stat(here[0])
        self.assertLess(abs(st.st_mtime - WHEN), 1)   # portable: the time is set with os.utime, kept within a second
        if os.name == "posix":
            self.assertEqual(st.st_mode & 0o777, 0o600)

    def steps(self, work, steps, allowed):
        for step in steps:
            with self.subTest(step=step):
                for name in os.listdir(self.folder):
                    os.remove(os.path.join(self.folder, name))
                self.make(work)
                self.die_at(work, step)
                self.check(allowed)
                # what the dead writer left behind is taken by a later pass, the archive stays
                archivepass._clean(self.folder, time.time() + 2 * archivepass.STALE)
                self.assertEqual([n for n in os.listdir(self.folder) if n.endswith(".tmp")], [])
                self.assertIn(self.read(), allowed)

    def test_compress_killed_at_any_step(self):
        self.steps("compress", ("mid-write", "written", "checked", "before-replace", "after-replace", "before-remove",
                                "after-remove"), (CONTENT,))

    def test_decompress_killed_at_any_step(self):
        self.steps("decompress", ("mid-write", "written", "checked", "before-replace", "after-replace",
                                  "before-remove", "after-remove"), (CONTENT,))

    def test_a_rewrite_of_a_compressed_archive_killed_at_any_step(self):
        self.steps("rewrite", ("mid-write", "written", "checked", "before-replace", "after-replace"), (CONTENT, NEW))


class FullDisk(Crash):
    """No space left while writing, syncing or renaming: the error is raised, the archive is as it was, no file left."""

    def fail(self, work, run):
        full = OSError(errno.ENOSPC, "No space left on device")
        steps = {"sync": mock.patch.object(archivefile, "_sync", side_effect=full),
                 "rename": mock.patch.object(archivefile, "_replace", side_effect=full)}
        if work == "decompress":
            steps["write"] = mock.patch.object(archivefile, "_chunks", side_effect=full)
        else:
            steps["write"] = mock.patch.object(gzip.GzipFile, "write", side_effect=full)
        for step, patch in steps.items():
            with self.subTest(step=step):
                for name in os.listdir(self.folder):
                    os.remove(os.path.join(self.folder, name))
                self.make(work)
                before = sorted(os.listdir(self.folder))
                with patch, self.assertRaises(OSError) as caught:
                    run()
                self.assertEqual(caught.exception.errno, errno.ENOSPC)
                self.assertEqual(sorted(os.listdir(self.folder)), before)
                self.check((CONTENT,))

    def test_compress_on_a_full_disk(self):
        self.fail("compress", lambda: archivefile.compress(self.path))

    def test_decompress_on_a_full_disk(self):
        self.fail("decompress", lambda: archivefile.decompress(self.path))

    def test_a_rewrite_of_a_compressed_archive_on_a_full_disk(self):
        self.fail("rewrite", lambda: archivefile.rewrite(self.path, iter([NEW])))


for _name in [n for n in dir(Crash) if n.startswith("test_")]:   # FullDisk takes the helpers, not the cases
    setattr(FullDisk, _name, None)


if __name__ == "__main__":
    unittest.main()
