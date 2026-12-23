"""Journal archives stored compressed: what a reader needs to read an archive whichever way it lies.

An archive keeps its name, journal-<first>-<last>.jsonl (journal.archives gives it, the parses next to it are named by
it, links and caches know it). On disk under that name lies either the plain file or <name>.gz: one gzip stream of the
same bytes, with the archive's time and access. Both at once only for a moment (between the publication of the .gz
and the removal of the plain one) or on Windows while a reader holds the plain one: a reader then takes the plain one
(the same bytes, cheaper to read), and the next writer settles the pair.

A reader never opens an archive path with open() or looks at it with os.stat / os.path.getsize / getmtime: the name
may lie on disk as .gz, or move there between the listing and the opening. open_archive, exists, stat, stat_of and
size here look for the file at the moment of the call. size is the size of the content (the caches next to an archive
are keyed by it): for a .gz it is the ISIZE field, the last 4 bytes of the stream, the size modulo 2**32 — an archive
of 2**32 bytes or more is never compressed.

A damaged .gz (cut short, a CRC error, a broken header) reads as Damaged, an OSError: the readers' `except OSError`
takes it as an unreadable archive.
"""
import gzip
import io
import os
import struct
import zlib

GZ = ".gz"
LIMIT = 1 << 32   # ISIZE keeps the size modulo 2**32: an archive this big or bigger stays plain
BUFFER = 1 << 20


class Damaged(OSError):
    """A compressed archive that cannot be read to its end: cut short, a CRC error, a broken header."""


def _gz(path):
    return path + GZ


def disk(path):
    """The file on disk for an archive name: the plain one, else the .gz, else the name itself (gone)."""
    if os.path.exists(path):
        return path
    gz = _gz(path)
    return gz if os.path.exists(gz) else path


def exists(path):
    """Is there an archive under this name (plain or .gz) — instead of os.path.exists."""
    return os.path.exists(path) or os.path.exists(_gz(path))


def compressed(path):
    """The archive lies on disk only as .gz (a plain one next to it is read first)."""
    return not os.path.exists(path) and os.path.exists(_gz(path))


class _Raw(io.RawIOBase):
    """A gzip stream as a raw file: a read error of the stream is Damaged, and fileno/fstat name the .gz itself."""

    def __init__(self, path, f):
        self.name, self._file = path, f
        self._gzip = gzip.GzipFile(fileobj=f, mode="rb")

    def readable(self):
        return True

    def seekable(self):
        return True

    def readinto(self, b):
        try:
            return self._gzip.readinto(b)
        except (EOFError, zlib.error, gzip.BadGzipFile, struct.error) as e:
            raise Damaged(f"{os.path.basename(self.name)}: {e}") from e

    def seek(self, offset, whence=io.SEEK_SET):
        try:
            return self._gzip.seek(offset, whence)
        except (EOFError, zlib.error, gzip.BadGzipFile, struct.error) as e:
            raise Damaged(f"{os.path.basename(self.name)}: {e}") from e

    def tell(self):
        return self._gzip.tell()

    def fileno(self):
        return self._file.fileno()

    def close(self):
        if not self.closed:
            try:
                self._gzip.close()
            finally:
                self._file.close()
        super().close()


class _Reader(io.BufferedReader):
    """The reader of a .gz: a buffered file like open(path, "rb"); size — the size of its content."""
    size = None


def open_archive(path):
    """A binary file of the archive for reading — open(path, "rb") of the plain one, else the .gz decompressed. The name is
    looked for now: the plain one, the .gz, and the plain one once more (a decompression may have put it back between the
    two tries). Line iteration, read(n), readline, a seek forward; a seek back of a .gz decompresses from the start."""
    gz, last = _gz(path), None
    for candidate in (path, gz, path):
        try:
            f = open(candidate, "rb")
        except FileNotFoundError as e:
            last = e
            continue
        if candidate == path:
            return f
        try:
            reader = _Reader(_Raw(candidate, f), BUFFER)
            reader.size = _isize(f)
            return reader
        except BaseException:
            f.close()
            raise
    raise last or FileNotFoundError(path)


def _isize(f):
    """The ISIZE field of an open gzip file (the size of the content modulo 2**32); the position is put back."""
    at = f.tell()
    try:
        end = f.seek(0, io.SEEK_END)
        if end < 18:   # a header (10) and a trailer (8) at least
            raise Damaged(f"{os.path.basename(getattr(f, 'name', ''))}: too short for gzip")
        f.seek(end - 4)
        return struct.unpack("<I", f.read(4))[0]
    finally:
        f.seek(at)


class _Stat:
    """os.stat of an archive with st_size the size of its content; every other field is the file's on disk."""

    def __init__(self, st, size):
        self._st, self.st_size = st, size

    def __getattr__(self, name):
        return getattr(self._st, name)


def stat(path):
    """As os.stat of the archive, st_size the size of its content (FileNotFoundError when it is gone)."""
    for candidate in (path, _gz(path), path):
        try:
            if candidate == path:
                return os.stat(path)
            with open(candidate, "rb") as f:
                return _Stat(os.fstat(f.fileno()), _isize(f))
        except FileNotFoundError as e:
            last = e
    raise last


def stat_of(f):
    """As os.fstat of an archive open_archive opened, st_size the size of its content: the version that was opened."""
    st = os.fstat(f.fileno())
    return _Stat(st, f.size) if isinstance(f, _Reader) else st


def size(path):
    """The size of the archive's content (FileNotFoundError when it is gone) — the key of the caches next to it."""
    return stat(path).st_size


def disk_size(path):
    """The space the archive takes on disk: the plain file, else the .gz; 0 when it is gone."""
    for candidate in (path, _gz(path)):
        try:
            return os.path.getsize(candidate)
        except OSError:
            continue
    return 0


def mtime(path):
    """The archive's time (the time of its events: a .gz keeps the archive's)."""
    return stat(path).st_mtime
