"""Journal of saved files."""

import json
import multiprocessing
import os
import stat
import sys
import time

import pytest

from ded import config, journal

WINDOWS = sys.platform == "win32"


@pytest.fixture(autouse=True)
def own_dirs(tmp_path, monkeypatch):
    for name in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setattr(journal.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))


def at(y, m, d, hh, mm):
    return time.mktime((y, m, d, hh, mm, 0, 0, 0, -1))


def test_one_row_per_file_and_day(tmp_path):
    a, b = str(tmp_path / "a.txt"), str(tmp_path / "книга.txt")
    journal.add(a, now=at(2026, 11, 30, 23, 59))
    journal.add(a, now=at(2026, 12, 1, 9, 12))
    journal.add(b, now=at(2026, 12, 1, 10, 5))
    journal.add(a, now=at(2026, 12, 1, 11, 40))
    assert journal.entries() == [("2026-12-01", "09:12", "11:40", a), ("2026-12-01", "10:05", "10:05", b),
                                 ("2026-11-30", "23:59", "23:59", a)]


def test_what_is_not_recorded(tmp_path):
    private = tmp_path / "private"
    for p in (tmp_path / "tmp" / "x.txt", tmp_path / "repo" / ".git" / "COMMIT_EDITMSG",
              os.path.join(config.config_dir(), "config.json"), private / "deep" / "x.txt"):
        journal.add(str(p), [str(private), 5, ""])
    assert journal.entries() == []
    journal.add(str(tmp_path / "private2" / "x.txt"), [str(private)])
    journal.add(str(tmp_path / ".gitignore"))
    assert len(journal.entries()) == 2


def test_old_months_are_deleted(tmp_path):
    f = str(tmp_path / "a.txt")
    for y, m in ((2025, 11), (2025, 12), (2026, 12)):
        journal.add(f, now=at(y, m, 5, 12, 0))
    assert [e[0] for e in journal.entries()] == ["2026-12-05", "2025-12-05"]


def test_clear_a_day_or_everything(tmp_path):
    a, b = str(tmp_path / "a.txt"), str(tmp_path / "b.txt")
    for f, d in ((a, 1), (b, 1), (a, 2)):
        journal.add(f, now=at(2026, 12, d, 12, 0))
    journal.clear("2026-12-01")
    assert journal.entries() == [("2026-12-02", "12:00", "12:00", a)]
    journal.add(b, now=at(2026, 12, 3, 12, 0))
    journal.clear()
    assert journal.entries() == [] and os.listdir(journal.journal_dir()) == []


def test_damaged_lines_are_skipped(tmp_path):
    a, b = str(tmp_path / "a.txt"), str(tmp_path / "b.txt")
    journal.add(a, now=at(2026, 12, 1, 12, 0))
    name = os.path.join(journal.journal_dir(), "2026-12.jsonl")
    with open(name, "ab") as f:
        f.write(b'\xff\xfe\n[1]\n{"t": 5, "path": "x"}\n{"t": "2026-12-01T13:00:00", "pa')
    journal.add(b, now=at(2026, 12, 1, 14, 0))      # after a line cut short
    assert [e[3] for e in journal.entries()] == [b, a]


def test_failure_is_silent(tmp_path):
    os.makedirs(config.state_dir())
    with open(journal.journal_dir(), "w"):
        pass                                        # a file where the folder should be
    journal.add(str(tmp_path / "a.txt"))
    assert journal.entries() == []


@pytest.mark.skipif(WINDOWS, reason="POSIX permissions and names")
def test_private_and_any_file_name(tmp_path):
    name = str(tmp_path / os.fsdecode(b"caf\xe9.txt"))
    journal.add(name)
    d = journal.journal_dir()
    assert stat.S_IMODE(os.stat(d).st_mode) == 0o700
    assert [stat.S_IMODE(os.stat(os.path.join(d, n)).st_mode) for n in os.listdir(d)] == [0o600]
    assert journal.entries()[0][3] == name
    journal.clear("1999-01-01")
    assert journal.entries()[0][3] == name


def _write_many(path):
    for _i in range(200):
        journal.add(path)


@pytest.mark.skipif(WINDOWS or sys.platform == "darwin", reason="needs fork")
def test_several_windows_at_once(tmp_path):
    ctx = multiprocessing.get_context("fork")
    ps = [ctx.Process(target=_write_many, args=(str(tmp_path / ("%d.txt" % i)),)) for i in range(4)]
    for p in ps:
        p.start()
    for p in ps:
        p.join()
    d = journal.journal_dir()
    lines = [json.loads(x) for n in os.listdir(d) for x in open(os.path.join(d, n), encoding="utf-8")
             if x.strip()]          # an empty line between two writers is harmless
    assert len(lines) == 800
