"""Text buffer: lines, edits with undo/redo, loading and saving."""

import codecs
import errno
import os
import stat
import tempfile
import time

from . import crypt, encodings
from .i18n import _
from .textutil import note_edit

MERGEABLE = {"type", "space", "backspace", "delete", "draw"}
UNDO_LIMIT = 5000
# the folder does not let us create or swap files, but the file itself may still be writable
NO_REPLACE = {errno.EACCES, errno.EPERM, errno.EBUSY, errno.EXDEV, errno.EROFS}
# the disk (a network one, usually) does not know the command that waits for the data
NO_SYNC = {getattr(errno, n, None) for n in ("EINVAL", "ENOSYS", "ENOTSUP", "EOPNOTSUPP")}


class Group:
    __slots__ = ("id", "kind", "ops", "before", "after", "closed", "time", "marks0", "marks1")

    def __init__(self, gid, kind, before):
        self.id = gid
        self.kind = kind
        self.ops = []
        self.before = before
        self.after = before
        self.closed = False
        self.time = time.monotonic()
        self.marks0 = self.marks1 = None    # bookmarks before and after


class Buffer:
    def __init__(self, path=None):
        self.lines = [""]
        self.path = path
        self.encoding = "utf-8"
        self.eol = "\n"
        self.readonly = False
        self.undo_stack = []
        self.redo_stack = []
        self._next_id = 1
        self._cur = None
        self._pending = ("edit", (0, 0))
        self.saved_id = 0
        self._oldest_id = 0     # state before the first group still in the undo history
        self.stamp = None       # stamp() of the file when it was read or saved; None: no file
        self.lossy = False      # the file has bytes that this encoding cannot write back
        self.disk_encoding = None   # how the file on the disk is encoded
        self.forced = False     # that was chosen by the person, not guessed
        self.backup_error = None    # why the last save could not make the copy "file~"
        self.marks = set()      # bookmarks (line numbers)
        self._marks0 = frozenset()
        self.big_endian = False # UTF-16 with the high byte first
        self.mixed_eol = False  # the file had mixed line endings
        self.spots = []         # places of the latest edits [line, column] (Shift+F5)
        self.edits = 0          # edit counter
        self.filter = None      # lineview.Filter while only some lines are shown
        self.folds = None       # lineview.Folds while there are folded sections
        self.lock = None        # crypt.Lock: the file is saved encrypted with a password
        self.disk_lock = None   # the lock of the file as it is on the disk now

    # ---------------------------------------------------------- state
    @property
    def state_id(self):
        return self.undo_stack[-1].id if self.undo_stack else self._oldest_id

    @property
    def modified(self):
        return self.state_id != self.saved_id

    @property
    def name(self):
        return os.path.basename(self.path) if self.path else _("Untitled")

    def __len__(self):
        return len(self.lines)

    # ---------------------------------------------------------- undo
    def begin(self, kind, cursor):
        """Start (or continue) a group of edits."""
        g = self.undo_stack[-1] if self.undo_stack else None
        if (g is not None and not g.closed and g.kind == kind and kind in MERGEABLE
                and g.after == cursor and time.monotonic() - g.time < 3.0):
            self._cur = g
            return
        if g is not None:
            g.closed = True
        self._cur = None
        self._pending = (kind, cursor)
        self._marks0 = frozenset(self.marks)

    def end(self, cursor):
        if self._cur is not None:
            self._cur.after = cursor
            self._cur.marks1 = frozenset(self.marks)
            self._cur.time = time.monotonic()

    def close_group(self):
        if self.undo_stack:
            self.undo_stack[-1].closed = True
        self._cur = None

    def _record(self, op):
        if self._cur is None:
            kind, cursor = self._pending
            g = Group(self._next_id, kind, cursor)
            g.marks0 = self._marks0
            self._next_id += 1
            self.undo_stack.append(g)
            if len(self.undo_stack) > UNDO_LIMIT:
                self._oldest_id = self.undo_stack.pop(0).id
            self.redo_stack.clear()
            self._cur = g
        self._cur.ops.append(op)
        self.edits += 1

    def undo(self):
        self.close_group()
        if not self.undo_stack:
            return None
        g = self.undo_stack.pop()
        exact = self.marks == g.marks1      # not if bookmarks were changed since
        for kind, r, c, text in reversed(g.ops):
            if kind == "i":
                r2, c2 = self._end_pos(r, c, text)
                self._delete(r, c, r2, c2)
            else:
                self._insert(r, c, text)
        if exact:
            self.marks = set(g.marks0)
        self.redo_stack.append(g)
        return g.before

    def redo(self):
        self.close_group()
        if not self.redo_stack:
            return None
        g = self.redo_stack.pop()
        exact = self.marks == g.marks0
        for kind, r, c, text in g.ops:
            if kind == "i":
                self._insert(r, c, text)
            else:
                r2, c2 = self._end_pos(r, c, text)
                self._delete(r, c, r2, c2)
        if exact and g.marks1 is not None:
            self.marks = set(g.marks1)
        g.closed = True
        self.undo_stack.append(g)
        return g.after

    # ---------------------------------------------------------- edits
    @staticmethod
    def _end_pos(r, c, text):
        parts = text.split("\n")
        if len(parts) == 1:
            return r, c + len(text)
        return r + len(parts) - 1, len(parts[-1])

    def _insert(self, r, c, text):
        line = self.lines[r]
        parts = text.split("\n")
        if len(parts) == 1:
            new = self.lines[r] = line[:c] + text + line[c:]
            if len(new) > 256:
                note_edit(line, new, text)
            return r, c + len(text)
        for view in (self.filter, self.folds):
            if view is not None:
                view.insert(r, len(parts) - 1, c == 0 and bool(line))
        if self.marks:
            k = len(parts) - 1
            self.marks = {m + k if (m > r or (m == r and c == 0 and line)) else m for m in self.marks}
        if self.spots:
            k = len(parts) - 1
            for sp in self.spots:
                if sp[0] > r or (sp[0] == r and sp[1] >= c):
                    sp[0] += k
        head, tail = line[:c], line[c:]
        new = [head + parts[0]] + parts[1:-1] + [parts[-1] + tail]
        self.lines[r:r + 1] = new
        return r + len(parts) - 1, len(parts[-1])

    def _delete(self, r1, c1, r2, c2):
        if r1 == r2:
            line = self.lines[r1]
            text = line[c1:c2]
            new = self.lines[r1] = line[:c1] + line[c2:]
            if len(new) > 256:
                note_edit(line, new)
            return text
        text = self.get_text(r1, c1, r2, c2)
        if self.filter is not None or self.folds is not None:
            keep = None
            if c1 == c2 == 0:
                keep = "last"
            elif c1 == len(self.lines[r1]) and c2 == len(self.lines[r2]):
                keep = "first"
            for view in (self.filter, self.folds):
                if view is not None:
                    view.delete(r1, r2, keep)
        self.lines[r1:r2 + 1] = [self.lines[r1][:c1] + self.lines[r2][c2:]]
        if self.marks:
            k = r2 - r1
            self.marks = {m - k if m > r2 else (r1 if m > r1 else m) for m in self.marks}
        if self.spots:
            k = r2 - r1
            for sp in self.spots:
                if sp[0] > r2:
                    sp[0] -= k
                elif sp[0] > r1:
                    sp[0], sp[1] = r1, c1
        return text

    def insert(self, r, c, text):
        """Insert text; return the position after it."""
        if not text:
            return r, c
        self._record(("i", r, c, text))
        return self._insert(r, c, text)

    def delete(self, r1, c1, r2, c2):
        """Delete a range; return the deleted text."""
        if (r1, c1) > (r2, c2):
            r1, c1, r2, c2 = r2, c2, r1, c1
        if (r1, c1) == (r2, c2):
            return ""
        text = self._delete(r1, c1, r2, c2)
        self._record(("d", r1, c1, text))
        return text

    def replace(self, r1, c1, r2, c2, text):
        self.delete(r1, c1, r2, c2)
        return self.insert(r1, c1, text)

    def get_text(self, r1, c1, r2, c2):
        if (r1, c1) > (r2, c2):
            r1, c1, r2, c2 = r2, c2, r1, c1
        if r1 == r2:
            return self.lines[r1][c1:c2]
        out = [self.lines[r1][c1:]]
        out.extend(self.lines[r1 + 1:r2])
        out.append(self.lines[r2][:c2])
        return "\n".join(out)

    def text(self):
        return "\n".join(self.lines)

    def set_text(self, text):
        """Replace the whole content (without undo history)."""
        self.lines = text.split("\n")
        self.marks = set()
        self.spots = []
        self.filter = self.folds = None
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._cur = None
        self.saved_id = self._oldest_id = 0

    # ---------------------------------------------------------- files
    def load(self, path, codec=None, unlock=None):
        """unlock(data) turns an encrypted file into (data, crypt.Lock) or raises CryptError;
        without it the file is read as it is. codec: a name, or guess(data) that returns one."""
        with open(path, "rb") as f:
            # before reading: a change made in the meantime must be noticed later
            mark = _stamp(os.fstat(f.fileno()))
            data = f.read()
        lock = None
        if unlock is not None and crypt.is_encrypted(data):
            data, lock = unlock(data)
        guess = codec if callable(codec) else None
        self.set_data(data, guess(data) if guess else codec)
        self.forced = codec is not None and guess is None
        self.lock = self.disk_lock = lock
        self.path = path
        self.readonly = not os.access(path, os.W_OK)
        self.stamp = mark

    def set_data(self, data, codec=None):
        """Take the content of a file: find out its encoding and line endings."""
        text, codec = encodings.decode(data, codec)
        self.lossy = not encodings.lossless(data, text, codec)
        crlf = text.count("\r\n")
        lf = text.count("\n") - crlf
        cr = text.count("\r") - crlf
        if crlf and crlf >= lf and crlf >= cr:
            self.eol = "\r\n"
        elif cr > lf:
            self.eol = "\r"
        else:
            self.eol = "\n"
        # lone \r characters that are not line ends stay in the text as they are (shown as ^M),
        # so a LF file with stray CRs is saved byte for byte
        self.mixed_eol = False
        if self.eol == "\r\n":
            self.mixed_eol = lf > 0
            text = text.replace("\r\n", "\n")
        elif self.eol == "\r":
            self.mixed_eol = lf > 0 or crlf > 0
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.encoding = self.disk_encoding = codec
        self.big_endian = data.startswith(codecs.BOM_UTF16_BE)
        self.set_text(text)

    def encode(self, codec=None):
        """Encode the text; raises UnicodeEncodeError."""
        # bytes that could not be decoded are written back as they were
        codec = codec or self.encoding
        text, errors = self.eol.join(self.lines), encodings.errors_for(codec)
        if codec == "utf-16" and self.big_endian:
            return codecs.BOM_UTF16_BE + text.encode("utf-16-be", errors)
        return text.encode(codec, errors)

    def save(self, path=None, backup=False, before_overwrite=None):
        """before_overwrite: see store()."""
        path = path or self.path
        data = self.encode()
        if self.lock is not None:
            data = self.lock.seal(data)
            if path == self.path and self.disk_lock is not self.lock:
                backup = False      # the old file is open text or has another password
        real = os.path.realpath(path)
        self.backup_error = None
        if backup and os.path.isfile(real):
            try:
                with open(real, "rb") as src:
                    # a copy of a private file must be private too
                    write_private(real + "~", src.read(), os.fstat(src.fileno()).st_mode & 0o777)
            except OSError as e:
                self.backup_error = e.strerror or str(e)
        store(real, data, before_overwrite)
        self.path = path
        self.disk_lock = self.lock
        self.forced = self.forced or self.encoding != self.disk_encoding
        self.disk_encoding = self.encoding
        self.readonly = self.lossy = False
        self.close_group()
        self.saved_id = self.state_id
        self.stamp = stamp(real)


# ---------------------------------------------------------------- writing files
def _stamp(st):
    return st.st_mtime_ns, st.st_size


def stamp(path):
    """Changes whenever the file does; None if there is no file."""
    try:
        return _stamp(os.stat(path))
    except OSError:
        return None


class DamagedFile(OSError):
    """Writing has failed, and the old content could not be put back."""


def store(path, data, before_overwrite=None):
    """Make data the content of a file. If this fails, the old content stays.

    Normally a new file is written and swapped in, so even a power cut leaves either the old or the
    new content. That is impossible for a file with a second name (hard link), in a folder that does
    not allow new files, and the like. Such a file is overwritten: before_overwrite() is called
    first and must put the text in a safe place.
    """
    real = os.path.realpath(path)
    try:
        old = os.stat(real)
    except OSError:
        old = None
    if old is not None and not stat.S_ISREG(old.st_mode):
        raise OSError(errno.EINVAL, _("This is not an ordinary file"))
    if old is not None and old.st_nlink > 1 or not _replace_file(real, data, old):
        if before_overwrite is not None:
            before_overwrite()
        _overwrite_file(real, data)


def _write_all(f, data):
    """Write and wait until the data has reached the disk."""
    f.write(data)
    f.flush()
    if os.fstat(f.fileno()).st_size != len(data):
        raise OSError(errno.EIO, os.strerror(errno.EIO))
    _sync(f.fileno())


def _sync(fd):
    try:
        os.fsync(fd)
    except OSError as e:
        if e.errno not in NO_SYNC:
            raise
    try:                        # macOS: fsync alone leaves the data in the memory of the drive
        import fcntl
        fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
    except (ImportError, AttributeError, OSError):
        pass


def _sync_folder(folder):
    """Make a swapped file survive a power cut."""
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:             # Windows does not open folders
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _chmod(path, mode):
    try:
        os.chmod(path, mode)
    except OSError:             # a disk without permissions (FAT, some network ones)
        pass


def _replace_file(real, data, old, mode=None):
    """Write a temporary file next to the target and swap it in, so a crash cannot leave
    half a file. Return False if the folder does not allow it for an existing file."""
    folder = os.path.dirname(real) or "."
    try:
        fd, tmp = tempfile.mkstemp(prefix=".ded-", dir=folder)
    except OSError as e:
        if old is not None and e.errno in NO_REPLACE:
            return False
        raise
    try:
        with os.fdopen(fd, "wb") as f:
            _write_all(f, data)
        if mode is not None:
            _chmod(tmp, mode)
        elif old is not None:
            _keep_owner(tmp, old)
            _chmod(tmp, old.st_mode & 0o7777)
        else:
            umask = os.umask(0)
            os.umask(umask)
            _chmod(tmp, 0o666 & ~umask)
        try:
            os.replace(tmp, real)
        except OSError as e:
            if old is None or e.errno not in NO_REPLACE:
                raise
            os.unlink(tmp)
            return False
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _sync_folder(folder)
    return True


def _overwrite_file(real, data):
    """Write into the existing file; if this fails (a full disk), put the old content back."""
    with open(real, "r+b") as f:
        old = f.read()
    try:
        _rewrite(real, data)
    except OSError as e:
        try:
            _rewrite(real, old)
        except OSError:
            raise DamagedFile(e.errno, e.strerror)
        raise


def _rewrite(real, data):
    with open(real, "r+b") as f:
        f.truncate(len(data))
        _write_all(f, data)


def write_private(path, data, mode=0o600):
    """Write a file that is never readable by more people than mode allows. An older file
    of that name stays as it is until the new one is complete."""
    _replace_file(path, data, None, mode)


def _keep_owner(path, old):
    """Give the new file the owner of the old one, so "sudo ded file" does not take it over."""
    if not hasattr(os, "chown"):
        return
    new = os.stat(path)
    if (new.st_uid, new.st_gid) != (old.st_uid, old.st_gid):
        try:
            os.chown(path, old.st_uid, old.st_gid)
        except OSError:
            pass
