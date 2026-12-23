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


# --- writing: every replacement of an archive file is checked before it is made, under one lock ---

LEVEL = 6
CONFLICT = ".conflict-"   # a .gz that is not the plain file next to it: set aside under this name, never removed


class Changed(OSError):
    """The archive file changed while it was being rewritten (another writer replaced it): left as that one made it."""


def replacing(path):
    """The lock under which every writer replaces an archive file (compact, `hub journal scrub`, compression): one check
    that the file is still the one read and its replacement are one step."""
    import platforms
    return platforms.current.exclusive(os.path.join(os.path.dirname(os.path.dirname(path)), "archive.lock"))


def _temp(target, writer):
    """A temporary file of this writer next to target: .<name>.<writer>.<pid>.<random>.tmp, closed, its path."""
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), prefix=f".{os.path.basename(target)}.{writer}.{os.getpid()}.",
                               suffix=".tmp")
    os.close(fd)
    return tmp


def _write_gz(tmp, chunks):
    """chunks (bytes) into tmp as one gzip stream (no time, no name in the header) -> (sha256 of the content, its size)."""
    import hashlib
    digest, n = hashlib.sha256(), 0
    with open(tmp, "wb") as raw:
        with gzip.GzipFile(filename="", fileobj=raw, mode="wb", compresslevel=LEVEL, mtime=0) as out:
            for chunk in chunks:
                digest.update(chunk)
                n += len(chunk)
                out.write(chunk)
        raw.flush()
        _sync(raw.fileno())
    return digest.hexdigest(), n


def _content(path_on_disk, gz):
    """sha256 and size of what a file holds: a .gz decompressed (gz), else as is."""
    import hashlib
    digest, n = hashlib.sha256(), 0
    with open(path_on_disk, "rb") as raw:
        f = _Reader(_Raw(path_on_disk, raw), BUFFER) if gz else raw
        while chunk := f.read(BUFFER):
            digest.update(chunk)
            n += len(chunk)
    return digest.hexdigest(), n


def _sync(fd):
    import platforms
    platforms.current.sync(fd)


def _sync_dir(folder):
    import platforms
    platforms.current.sync_dir(folder)


def _replace(src, dst):
    import platforms
    platforms.current.replace(src, dst)


def _drop(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def rewrite(path, chunks, backup_dir=None, expect=None):
    """The archive kept compressed (path.gz) replaced by a new .gz of chunks (bytes made while reading the old one): written
    next to it, decompressed and checked against what was written (sha256, size), given the old one's access and time,
    and put in place under the lock — while the old .gz is still the file it was (expect — its os.stat taken before the
    caller read it, else now). backup_dir — the old .gz is hard-linked there first. Changed: the old one was replaced
    meanwhile, left as the other writer made it."""
    gz = _gz(path)
    st = expect or os.stat(gz)
    tmp = _temp(gz, "rewrite")
    try:
        want = _write_gz(tmp, chunks)
        if want[1] >= LIMIT:
            raise OSError(f"{os.path.basename(path)}: {want[1]} bytes — too big for gzip's size field")
        if _content(tmp, True) != want:
            raise Damaged(f"{os.path.basename(path)}: the new file does not read back as written")
        os.chmod(tmp, st.st_mode & 0o7777)
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))   # readers take an archive's time as the time of its events
        with replacing(path):
            now = os.stat(gz)
            if (now.st_ino, now.st_size, now.st_mtime_ns) != (st.st_ino, st.st_size, st.st_mtime_ns):
                raise Changed(f"{os.path.basename(path)}: changed while it was rewritten")
            if backup_dir:
                import platforms
                platforms.current.makedirs_private(backup_dir)
                os.link(gz, os.path.join(backup_dir, os.path.basename(gz)))
            _replace(tmp, gz)
            tmp = None
    finally:
        if tmp:
            _drop(tmp)
    _sync_dir(os.path.dirname(gz))


def settle(path):
    """Both the plain file and the .gz lie under the archive name (a writer died between publishing the .gz and removing
    the plain one, or Windows refused the removal): under the lock, the .gz holding exactly the plain bytes — the plain one
    goes; another .gz is set aside as <name>.gz.conflict-<time> (not an archive, not removed) and the plain one stays.
    -> True: one file lies under the name now (or none); False: the plain one could not be removed (held), the pair stays
    — a writer leaves this archive alone until a next try."""
    gz = _gz(path)
    if not (os.path.exists(path) and os.path.exists(gz)):
        return True
    with replacing(path):
        if not (os.path.exists(path) and os.path.exists(gz)):
            return True
        try:
            same = _content(gz, True) == _content(path, False)
        except Damaged:
            same = False
        if not same:
            import time
            aside = f"{gz}{CONFLICT}{time.strftime('%Y%m%d-%H%M%S')}"
            _replace(gz, aside)
            print(f"journal: {os.path.basename(gz)} is not the plain archive next to it — set aside as "
                  f"{os.path.basename(aside)}", flush=True)
            return True
        try:
            os.unlink(path)
        except PermissionError:   # Windows: a reader holds it — the pair waits for the next try
            return False
    _sync_dir(os.path.dirname(path))
    return True


def _chunks(f):
    while chunk := f.read(BUFFER):
        yield chunk


def compress(path):
    """The plain archive path kept compressed: path.gz written next to it, decompressed and checked byte for byte against
    the archive (sha256 and size), given its access and time, put in place under the lock while the archive is still the
    file that was read; then the plain one goes (Windows refusing — the pair waits: settle). -> bytes freed; None — the
    .gz came out no smaller than the archive (nothing is replaced, the archive stays plain). Changed: the archive was
    rewritten meanwhile (scrub, compact) — left as it is; OSError: an archive of 2**32 bytes or more, a .gz already
    there (settle first), the disk."""
    gz = _gz(path)
    st = os.stat(path)
    if st.st_size >= LIMIT:
        raise OSError(f"{os.path.basename(path)}: {st.st_size} bytes — too big for gzip's size field")
    tmp = _temp(gz, "compress")
    try:
        with open(path, "rb") as f:
            want = _write_gz(tmp, _chunks(f))
        size = os.path.getsize(tmp)
        if size >= st.st_size:
            return None
        if want[1] != st.st_size or _content(tmp, True) != want:
            raise Damaged(f"{os.path.basename(path)}: the .gz does not read back as the archive")
        os.chmod(tmp, st.st_mode & 0o7777)
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))   # readers take an archive's time as the time of its events
        with replacing(path):
            now = os.stat(path)
            if (now.st_ino, now.st_size, now.st_mtime_ns) != (st.st_ino, st.st_size, st.st_mtime_ns):
                raise Changed(f"{os.path.basename(path)}: changed while it was compressed")
            if os.path.exists(gz):
                raise OSError(f"{os.path.basename(gz)} is already there")
            _replace(tmp, gz)
            tmp = None
            _sync_dir(os.path.dirname(gz))   # the .gz is on disk before the plain one goes
            try:
                os.unlink(path)   # the same file that was read and checked (the lock, ino, size, time)
            except PermissionError:   # Windows: a reader holds it — the pair waits for the next settle
                pass
    finally:
        if tmp:
            _drop(tmp)
    _sync_dir(os.path.dirname(gz))
    return st.st_size - size


def decompress(path):
    """The archive kept compressed made plain again (the way back to a core that does not read .gz): path written next
    to it, checked against the .gz (sha256 and size of the content), given its access and time and put in place under
    the lock while the .gz is still the file that was read; then the .gz goes. -> bytes the plain file takes more; None
    — the archive is not compressed (nothing to do). Changed: the .gz was replaced meanwhile."""
    gz = _gz(path)
    if not settle(path):
        raise OSError(f"{os.path.basename(path)}: a plain file and a .gz, the plain one held")
    if not os.path.exists(gz):
        return None
    st = os.stat(gz)
    tmp = _temp(path, "decompress")
    try:
        import hashlib
        digest, n = hashlib.sha256(), 0
        with open_archive(path) as f, open(tmp, "wb") as out:
            for chunk in _chunks(f):
                digest.update(chunk)
                n += len(chunk)
                out.write(chunk)
            out.flush()
            _sync(out.fileno())
        if _content(tmp, False) != (digest.hexdigest(), n):
            raise Damaged(f"{os.path.basename(path)}: the plain file does not read back as the .gz")
        os.chmod(tmp, st.st_mode & 0o7777)
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        with replacing(path):
            now = os.stat(gz)
            if (now.st_ino, now.st_size, now.st_mtime_ns) != (st.st_ino, st.st_size, st.st_mtime_ns):
                raise Changed(f"{os.path.basename(path)}: changed while it was decompressed")
            _replace(tmp, path)
            tmp = None
            _sync_dir(os.path.dirname(path))
            os.unlink(gz)
    finally:
        if tmp:
            _drop(tmp)
    _sync_dir(os.path.dirname(path))
    return n - st.st_size
