"""Journal of saved files: which file was saved, on which day and at what time.

One text file per month in the state folder, one JSON object per line: {"t": local time, "path": path}.
Lines are only added at the end, so several ded windows can write at once.
Nothing about the text itself is stored.
"""

import json
import os
import re
import tempfile
import time

from . import config

KEEP_MONTHS = 12
_NAME = re.compile(r"\d{4}-\d{2}\.jsonl\Z")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


def journal_dir():
    return os.path.join(config.state_dir(), "journal")


def _files():
    """Month files, newest first."""
    try:
        return sorted((n for n in os.listdir(journal_dir()) if _NAME.match(n)), reverse=True)
    except OSError:
        return []


def _inside(path, folder):
    try:
        path, folder = (os.path.normcase(os.path.realpath(p)) for p in (path, folder))
        return os.path.commonpath([path, folder]) == folder
    except (OSError, ValueError):       # another drive
        return False


def skipped(path, exclude=()):
    """Temporary files, git messages, ded's own files and folders the user excluded."""
    if ".git" in path.replace("\\", "/").split("/")[:-1]:
        return True
    folders = [tempfile.gettempdir(), config.config_dir(), config.state_dir()]
    folders += [os.path.expanduser(p) for p in exclude if isinstance(p, str) and p.strip()]
    return any(_inside(path, d) for d in folders)


def add(path, exclude=(), now=None):
    """Note that a file was saved. A failure here must never disturb saving, so it is silent."""
    try:
        path = os.path.abspath(path)
        if skipped(path, exclude):
            return
        t = time.localtime(now)
        d = journal_dir()
        os.makedirs(d, mode=0o700, exist_ok=True)
        name = os.path.join(d, time.strftime("%Y-%m.jsonl", t))
        new = not os.path.exists(name)
        line = json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S", t), "path": path}, ensure_ascii=False)
        try:
            raw = line.encode("utf-8")
        except UnicodeEncodeError:      # a file name that is not UTF-8
            raw = json.dumps(json.loads(line)).encode("ascii")
        fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
        try:
            size = os.fstat(fd).st_size
            if size:
                os.lseek(fd, size - 1, os.SEEK_SET)
                if os.read(fd, 1) != b"\n":     # the last line was cut short by a full disk
                    raw = b"\n" + raw
            os.write(fd, raw + b"\n")
        finally:
            os.close(fd)
        if new:
            _drop_old(t)
    except (OSError, ValueError):
        pass


def _drop_old(t):
    oldest = "%04d-%02d.jsonl" % (t.tm_year - KEEP_MONTHS // 12, t.tm_mon)
    for n in _files():
        if n < oldest:
            os.unlink(os.path.join(journal_dir(), n))


def _parse(raw):
    """(time, path) or None for a damaged line."""
    try:
        e = json.loads(raw.decode("utf-8"))
        t, path = e["t"], e["path"]
        if _TIME.match(t) and isinstance(path, str) and path:
            return t, path
    except (ValueError, KeyError, TypeError):
        pass
    return None


def _read(name):
    with open(os.path.join(journal_dir(), name), "rb") as f:
        return [e for e in map(_parse, f.read().split(b"\n")) if e]


def entries():
    """One entry per file and day: (day, first time, last time, path), the latest first."""
    days = {}
    for name in _files():
        try:
            found = _read(name)
        except OSError:
            continue
        for t, path in found:
            key = (t[:10], path)
            first, last = days.get(key, (t, t))
            days[key] = (min(first, t), max(last, t))
    out = [(last, first, path) for (_day, path), (first, last) in days.items()]
    out.sort(key=lambda e: e[0], reverse=True)
    return [(last[:10], first[11:16], last[11:16], path) for last, first, path in out]


def clear(day=None):
    """Delete the journal, or only one day of it (YYYY-MM-DD). Raises OSError."""
    for name in _files():
        full = os.path.join(journal_dir(), name)
        if day is None:
            os.unlink(full)
        elif name.startswith(day[:7]):
            left = [e for e in _read(name) if e[0][:10] != day]
            if not left:
                os.unlink(full)
                continue
            fd, tmp = tempfile.mkstemp(dir=journal_dir())       # readable only by the owner
            with os.fdopen(fd, "wb") as f:
                for t, path in left:
                    f.write(json.dumps({"t": t, "path": path}).encode("ascii") + b"\n")
            os.replace(tmp, full)
