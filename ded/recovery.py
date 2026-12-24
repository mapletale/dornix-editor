"""Recovery copies: unsaved text kept in the state folder until it is saved or refused.

Every window writes only its own copies. While a window is open it holds a lock on a small file
named after it; the system drops the lock when the process ends, however that happens. So another
window can tell the copy of a text that is being edited right now from one left by a crash.
Copies are never overwritten or deleted by a window that does not own them, unless the person
decides so.

The name of a copy is KEY@WINDOW-NUMBER.txt (.age if encrypted), with a .json file beside it that
says which file it belongs to. KEY depends on the path of the file. Versions before 0.8.2 wrote
KEY.txt and untitled-*.txt; those are read too.
"""

import errno
import hashlib
import json
import os
import secrets

from . import config
from .buffer import write_private

UNTITLED = "untitled"
KINDS = (".txt", ".age")


def folder():
    return os.path.join(config.state_dir(), "autosave")


def _locks():
    return os.path.join(config.state_dir(), "running")


def key_of(path):
    if not path:
        return UNTITLED
    return hashlib.sha1(os.path.abspath(path).encode("utf-8", "surrogateescape")).hexdigest()[:20]


def pack(text):
    """Any text as bytes, even with halves of character pairs in it."""
    return text.encode("utf-8", "surrogatepass")


def unpack(data):
    try:
        return data.decode("utf-8", "surrogatepass")
    except UnicodeDecodeError:          # written before 0.8.2
        return data.decode("utf-8", "surrogateescape")


def _try_lock(fd):
    """Lock an open file without waiting. False if another window holds it."""
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        # anything else means that this disk cannot lock: treat the window as closed
        return e.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK)
    return True


class Copy:
    """One recovery copy on the disk."""

    def __init__(self, base):
        self.base = base            # path without the extension
        name = os.path.basename(base)
        self.key, _at, owner = name.partition("@")
        self.window = owner.partition("-")[0]
        if not owner and name.startswith(UNTITLED):
            self.key = UNTITLED

    def file(self):
        """The file with the text (the newer one, if a crash has left two)."""
        found = [self.base + ext for ext in KINDS if os.path.exists(self.base + ext)]
        return max(found, key=os.path.getmtime) if found else None

    def about(self):
        """{"path", "encoding", "eol"} as far as known."""
        try:
            with open(self.base + ".json", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}


class Copies:
    def __init__(self):
        self.window = None
        self._fd = None
        self._count = 0

    # ---------------------------------------------------------- this window
    def _open(self):
        if self.window is not None:
            return
        os.makedirs(folder(), mode=0o700, exist_ok=True)
        os.makedirs(_locks(), mode=0o700, exist_ok=True)
        window = secrets.token_hex(6)
        self._fd = os.open(os.path.join(_locks(), window), os.O_RDWR | os.O_CREAT, 0o600)
        _try_lock(self._fd)
        self.window = window

    def close(self):
        """The window is closing. Copies that are left belong to nobody now."""
        if self.window is None:
            return
        os.close(self._fd)
        self._forget(self.window)
        self.window = self._fd = None

    def write(self, old, path, data, encrypted, about):
        """Write the text of a document. old: its previous copy or None. Return the new one."""
        self._open()
        os.makedirs(folder(), mode=0o700, exist_ok=True)
        key = key_of(path)
        copy = old
        if copy is None or copy.key != key or copy.window != self.window:
            self._count += 1
            copy = Copy(os.path.join(folder(), "%s@%s-%d" % (key, self.window, self._count)))
        ext, other = (".age", ".txt") if encrypted else (".txt", ".age")
        write_private(copy.base + ".json", json.dumps(about).encode("ascii"))
        write_private(copy.base + ext, data)
        if os.path.exists(copy.base + other):
            os.unlink(copy.base + other)
        if old is not None and old.base != copy.base:
            self.drop(old)
        return copy

    # ---------------------------------------------------------- all windows
    def alive(self, copy):
        """Is the window that writes this copy still open?"""
        if not copy.window:
            return False
        if copy.window == self.window:
            return True
        try:
            fd = os.open(os.path.join(_locks(), copy.window), os.O_RDWR)
        except FileNotFoundError:
            return False
        except OSError:
            return True             # it cannot be checked: do not touch the copy
        try:
            return not _try_lock(fd)
        finally:
            os.close(fd)

    def all(self):
        """Copies that hold a text, the newest first."""
        try:
            names = os.listdir(folder())
        except OSError:
            return []
        found = []
        for base in {os.path.join(folder(), n[:-4]) for n in names if n.endswith(KINDS)}:
            copy = Copy(base)
            try:
                found.append((os.path.getmtime(copy.file()), base, copy))
            except (OSError, TypeError):    # gone in the meantime
                pass
        return [c for _t, _b, c in sorted(found, key=lambda e: e[:2], reverse=True)]

    def left(self, key):
        """Copies of one file left by windows that are closed now, the newest first."""
        return [c for c in self.all() if c.key == key and not self.alive(c)]

    def drop(self, copy):
        for ext in KINDS + (".json",):
            try:
                os.unlink(copy.base + ext)
            except OSError:
                pass
        if copy.window and copy.window != self.window and not any(
                c.window == copy.window for c in self.all()):
            self._forget(copy.window)

    @staticmethod
    def _forget(window):
        try:
            os.unlink(os.path.join(_locks(), window))
        except OSError:
            pass
