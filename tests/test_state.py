"""Settings and state shared by several ded windows."""

import os
import sys

import pytest

from ded import config


@pytest.fixture(autouse=True)
def own_dirs(tmp_path, monkeypatch):
    for name in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(tmp_path / name))


def path(name):
    return os.path.abspath(os.path.join(os.sep, "texts", name))


def test_two_windows_keep_each_others_files():
    first = config.State()
    first.touch(path("old.txt"), (1, 1))
    first.bookmarks[path("old.txt")] = [3]
    first.add_history("find", "old")
    first.save()
    a, b = config.State(), config.State()
    a.touch(path("a.txt"), (5, 0))
    a.set_book_position("book", (2, 7))
    a.add_history("find", "from a")
    a.bookmarks.pop(path("old.txt"))
    a.macro = ["x"]
    b.touch(path("b.txt"), (6, 0))
    b.add_history("find", "from b")
    a.save()
    b.save()
    b.save()                    # saving twice adds nothing
    s = config.State()
    assert s.recent == [path("b.txt"), path("a.txt"), path("old.txt")]
    assert (s.position(path("a.txt")), s.position(path("b.txt"))) == ([5, 0], [6, 0])
    assert s.book_position("book") == [2, 7]
    assert s.get_history("find") == ["from b", "from a", "old"]
    assert s.bookmarks == {}
    assert s.macro == ["x"]


def test_limits_hold_after_joining():
    a, b = config.State(), config.State()
    for i in range(config.State.MAX_RECENT):
        a.touch(path("a%d" % i), (0, 0))
        b.touch(path("b%d" % i), (0, 0))
    a.save()
    b.save()
    s = config.State()
    assert len(s.recent) == config.State.MAX_RECENT
    assert s.recent[0] == path("b%d" % (config.State.MAX_RECENT - 1))


def test_damaged_file_is_replaced():
    s = config.State()
    s.touch(path("a.txt"))
    s.save()
    with open(os.path.join(config.config_dir(), "state.json"), "w") as f:
        f.write("{broken")
    s.save()
    assert config.State().recent == [path("a.txt")]


@pytest.mark.skipif(sys.platform == "win32", reason="file names are always Unicode there")
def test_file_name_that_is_not_utf8():
    s = config.State()
    name = path(os.fsdecode(b"caf\xe9.txt"))
    s.touch(name, (4, 2))
    s.save()
    assert config.State().recent == [name]
    assert config.State().position(name) == [4, 2]


def test_file_used_again_is_forgotten_last():
    s = config.State()
    for i in range(config.State.MAX_POS):
        s.touch(path("%d" % i), (1, 0))
    s.save()
    s = config.State()
    s.touch(path("0"), (1, 0))
    s.touch(path("new"), (1, 0))
    s.save()
    s = config.State()
    assert s.position(path("0")) == [1, 0]
    assert s.position(path("1")) is None
