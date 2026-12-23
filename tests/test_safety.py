"""The text must survive: a killed process, a failing or full disk, a second window, odd files."""

import errno
import json
import os
import signal
import stat
import sys
import types

import pytest

from ded import app as app_module
from ded import buffer, config, crypt, encodings, export, keys, recovery
from ded.app import App
from ded.buffer import Buffer
from ded.document import Document

OLD, NEW, OLDER = b"old text\n" * 3000, b"new text\n" * 4000, b"older\n"
pytestmark = pytest.mark.filterwarnings("ignore:.*fork:DeprecationWarning")
posix = pytest.mark.skipif(sys.platform == "win32", reason="needs fork and signals")


@pytest.fixture(autouse=True)
def folders(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "config_dir", lambda: str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "state_dir", lambda: str(tmp_path / "state"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()


def changed(path):
    """A buffer with the file open and NEW typed into it."""
    b = Buffer()
    b.load(str(path))
    b.insert(0, 0, "x")
    b.lines = NEW.decode().split("\n")
    return b


def prepare(tmp_path, hard_link):
    f = tmp_path / "f.txt"
    f.write_bytes(OLD)
    (tmp_path / "f.txt~").write_bytes(OLDER)
    if hard_link:
        os.link(str(f), str(tmp_path / "second name"))
    return f


def save_with_copy(b):
    copies = recovery.Copies()
    b.save(backup=True, before_overwrite=lambda: copies.write(None, b.path, recovery.pack(b.text()), False, {}))


# ---------------------------------------------------------------- a killed process
def run_and_kill(step, job):
    """Run job in a new process and kill it (kill -9) at the given step, counted from the start.
    A step is the moment before or after any call that buffer.py or recovery.py makes to the
    system. True if it was killed."""
    pid = os.fork()
    if pid == 0:
        try:
            left = [step]
            files = {buffer.__file__, recovery.__file__}

            def count():
                left[0] -= 1
                if left[0] <= 0:
                    os.kill(os.getpid(), signal.SIGKILL)

            def trace(frame, event, _arg):
                if event in ("c_call", "c_return") and frame.f_code.co_filename in files:
                    count()

            class Slow:
                """Writes half of the data, so that the process can die between the halves."""

                def __init__(self, f):
                    self.f = f

                def __getattr__(self, name):
                    return getattr(self.f, name)

                def write(self, data):
                    half = len(data) // 2
                    self.f.write(data[:half])
                    self.f.flush()
                    count()
                    self.f.write(data[half:])

            write_all = buffer._write_all
            buffer._write_all = lambda f, data: write_all(Slow(f), data)
            sys.setprofile(trace)
            job()
            sys.setprofile(None)
        finally:
            os._exit(0)
    return os.WIFSIGNALED(os.waitpid(pid, 0)[1])


@posix
@pytest.mark.parametrize("hard_link", [False, True])
def test_killed_at_any_step_of_saving(tmp_path, hard_link):
    step = 0
    seen = set()
    while True:
        step += 1
        d = tmp_path / str(step)
        d.mkdir()
        config.state_dir = lambda d=d: str(d / "state")
        f = prepare(d, hard_link)
        b = changed(f)
        killed = run_and_kill(step, lambda: save_with_copy(b))
        now = f.read_bytes()
        seen.add(now)
        backup = (d / "f.txt~").read_bytes()
        assert backup in (OLDER, OLD), step
        if now not in (OLD, NEW):
            # only a file that cannot be swapped may be cut short, and then the text is in a copy
            assert hard_link and backup == OLD, step
            found = recovery.Copies().left(recovery.key_of(str(f)))
            assert [recovery.unpack(open(c.file(), "rb").read()).encode() for c in found] == [NEW], step
        if not killed:
            break
    assert now == NEW and step > 40 and {OLD, NEW} <= seen


@posix
def test_killed_at_any_step_of_a_recovery_copy(tmp_path):
    """There is always a complete copy: the previous one or the new one."""
    path = str(tmp_path / "f.txt")
    step = 0
    while True:
        step += 1
        config.state_dir = lambda step=step: str(tmp_path / ("state%d" % step))

        def job():
            copies = recovery.Copies()
            first = copies.write(None, path, b"first", False, {"path": path})
            os.close(ready[1])
            copies.write(first, path, b"second" * 9999, True, {"path": path})
        ready = os.pipe()
        killed = run_and_kill(step, job)
        os.close(ready[0])
        os.close(ready[1])
        found = recovery.Copies().left(recovery.key_of(path))
        texts = [open(c.file(), "rb").read() for c in found]
        assert all(t in (b"first", b"second" * 9999) for t in texts), step
        if not killed:
            break
    assert texts == [b"second" * 9999] and step > 40


# ---------------------------------------------------------------- a failing disk
CALLS = [(buffer.tempfile, "mkstemp"), (buffer.os, "fsync"), (buffer.os, "replace"), (buffer.os, "chmod"),
         (buffer.os, "fdopen"), (buffer, "_write_all"), (buffer.os, "unlink"), (buffer.os, "stat")]


@pytest.mark.parametrize("hard_link", [False, True])
@pytest.mark.parametrize("code", [errno.ENOSPC, errno.EIO, errno.EACCES, errno.EPERM, errno.EROFS, errno.EINVAL])
@pytest.mark.parametrize("module,name", CALLS, ids=[c[1] for c in CALLS])
def test_disk_fails_at_any_call(tmp_path, monkeypatch, module, name, code, hard_link):
    for nth in range(1, 9):
        d = tmp_path / str(nth)
        d.mkdir()
        f = prepare(d, hard_link)
        b = changed(f)
        real, left = getattr(module, name), [nth]

        def fail(*args, **kw):
            left[0] -= 1
            if left[0] == 0:
                raise OSError(code, os.strerror(code))
            return real(*args, **kw)
        with monkeypatch.context() as m:
            m.setattr(module, name, fail)
            try:
                b.save(backup=True)
                saved = True
            except OSError:
                saved = False
        assert f.read_bytes() == (NEW if saved else OLD), (nth, saved)
        assert b.modified != saved
        assert (d / "f.txt~").read_bytes() in (OLDER, OLD)
        assert b.text().encode() == NEW
        if left[0] > 0:
            break


@posix
@pytest.mark.parametrize("hard_link", [False, True])
def test_real_full_disk(tmp_path, hard_link):
    """The system refuses to write more than a certain size."""
    import resource
    f = prepare(tmp_path, hard_link)
    b = changed(f)
    pid = os.fork()
    if pid == 0:
        code = 9
        try:
            resource.setrlimit(resource.RLIMIT_FSIZE, (len(OLD) + 100, resource.RLIM_INFINITY))
            b.save()
            code = 1
        except OSError:
            code = 0
        finally:
            os._exit(code)
    assert os.waitpid(pid, 0)[1] == 0
    assert f.read_bytes() == OLD
    assert not list(tmp_path.glob(".ded-*"))


def test_data_reaches_the_disk_before_the_old_file_goes(tmp_path, monkeypatch):
    f = prepare(tmp_path, False)
    b = changed(f)
    log = []
    for name in ("fsync", "replace"):
        def note(*args, name=name, real=getattr(os, name)):
            log.append(name)
            return real(*args)
        monkeypatch.setattr(buffer.os, name, note)
    b.save()
    assert log[:2] == ["fsync", "replace"]
    if sys.platform != "win32":
        assert log == ["fsync", "replace", "fsync"]     # the folder too


def test_text_is_only_in_ded_after_a_double_failure(tmp_path, monkeypatch):
    f = prepare(tmp_path, True)
    b = changed(f)

    def broken(_f, _data):
        raise OSError(errno.EIO, "I/O error")
    monkeypatch.setattr(buffer, "_write_all", broken)
    with pytest.raises(buffer.DamagedFile):
        b.save()


# ---------------------------------------------------------------- odd disks and files
def test_file_with_two_names_stays_one_file(tmp_path):
    f = prepare(tmp_path, True)
    changed(f).save()
    assert (tmp_path / "second name").read_bytes() == NEW


@pytest.mark.parametrize("name,code", [("fsync", errno.EINVAL), ("chmod", errno.EPERM)])
def test_disk_that_does_not_know_a_command(tmp_path, monkeypatch, name, code):
    def refuse(*_a):
        raise OSError(code, os.strerror(code))
    f = prepare(tmp_path, False)
    b = changed(f)
    monkeypatch.setattr(buffer.os, name, refuse)
    b.save()
    assert f.read_bytes() == NEW


@posix
def test_only_ordinary_files_are_written(tmp_path):
    p = str(tmp_path / "pipe")
    os.mkfifo(p)
    b = Buffer()
    b.lines = ["text"]
    with pytest.raises(OSError):
        b.save(p)
    assert stat.S_ISFIFO(os.stat(p).st_mode)


def test_change_with_the_same_time_is_noticed(tmp_path):
    f = prepare(tmp_path, False)
    b = Buffer()
    b.load(str(f))
    t = os.stat(str(f)).st_mtime_ns
    f.write_bytes(b"another program")
    os.utime(str(f), ns=(t, t))
    assert App._changed_on_disk(b)


@pytest.mark.parametrize("data,codec", [(b"\xff\xfea\x00b", None), (b"abc", "utf-16"), (b"+AAAA!", "utf-7")])
def test_file_that_cannot_be_written_back_is_recognized(tmp_path, data, codec):
    f = tmp_path / "f"
    f.write_bytes(data)
    b = Buffer()
    b.load(str(f), codec)
    assert b.lossy


@pytest.mark.parametrize("old,data,now", [
    ("cp1251", "Привет".encode("utf-8"), "utf-8"), ("utf-8", "Привет, мир".encode("cp1251"), "cp1251"),
    ("cp866", "Привет".encode("cp866"), "cp866"), ("cp1251", b"abc", "cp1251"), ("utf-8-sig", b"abc", "utf-8"),
    ("utf-16", b"abc", "utf-8"), ("utf-8", b"\xff\xfea\x00", "utf-16")])
def test_encoding_changed_by_another_program(old, data, now):
    assert encodings.detect_again(data, old) == now


@pytest.mark.parametrize("command", [lambda d: d.format_all(), lambda d: d.format_all(True),
                                     lambda d: d.align("justify"), lambda d: d.align("left")])
def test_formatting_keeps_special_spaces(command):
    d = Document()
    d.s.right_margin = 20
    d.buf.set_text("\u00a010\u00a0000\u00a0руб. и\u2009тонкий  \u3000 пробел\u00a0")
    want = [ch for ch in d.buf.text() if ch != " "]
    command(d)
    assert [ch for ch in d.buf.text() if ch not in " \n"] == want


def test_emoji_typed_on_windows_is_one_character():
    class Window:
        queue = list("\ud83d\ude00z")

        def timeout(self, _t):
            pass

        def get_wch(self):
            return self.queue.pop(0)
    k = keys.KeyReader(Window())
    assert [k.read(0), k.read(0)] == ["\U0001f600", "z"]


# ---------------------------------------------------------------- recovery copies
class UI:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.shown = []

    def confirm(self, _title, text, *_a, **_kw):
        self.shown.append(text)
        return self.answers.pop(0)

    def message(self, _title, text, error=False):
        self.shown.append(text)

    def refresh(self):
        pass


@pytest.fixture
def window():
    made = []

    def start(*answers, files=()):
        a = App(types.SimpleNamespace(files=[str(f) for f in files], encoding=None))
        a.cfg["restore_session"] = False
        a.ui = UI(*answers)
        a.keys = types.SimpleNamespace(stop=lambda: None, private=False, playing=0)
        a.draw = lambda *_a, **_kw: None
        a._open_initial()
        made.append(a)
        return a
    yield start
    for a in made:
        a.copies.close()


def crash(a):
    a._emergency_save()
    a.copies.close()


def names(tmp_path, suffix=".txt"):
    return sorted(p.name for p in (tmp_path / "state" / "autosave").glob("*" + suffix))


def test_two_windows_with_one_file(window, tmp_path):
    f = prepare(tmp_path, False)
    one = window(files=[f])
    one.doc.insert_text("one ")
    one._autosave_all()
    mine = names(tmp_path)
    two = window(files=[f])             # asks nothing: the first window is alive
    assert "Another ded window" in two.msg[0]
    two.doc.insert_text("two ")
    two._autosave_all()
    assert len(names(tmp_path)) == 2
    two._drop_autosave(two.doc)
    assert names(tmp_path) == mine
    crash(one)
    assert window(True, files=[f]).doc.lines[0] == "one old text"


def test_two_windows_without_a_file(window, tmp_path):
    one = window()
    one.doc.insert_text("draft")
    one._autosave_all()
    window()
    crash(one)
    assert window(True).doc.lines == ["draft"]


def test_both_windows_crash(window, tmp_path):
    f = prepare(tmp_path, False)
    a, b = window(files=[f]), window(files=[f])
    a.doc.insert_text("a ")
    b.doc.insert_text("b ")
    crash(a)
    os.utime(os.path.join(recovery.folder(), names(tmp_path)[0]), (1, 1))
    crash(b)
    c = window(True, files=[f])
    assert c.doc.lines[0] == "b old text"
    assert c.save_doc()
    c.copies.close()
    assert window(True, files=[f]).doc.lines[0] == "a old text"     # the other one is still there


def test_copies_of_the_previous_version_are_found(window, tmp_path):
    f = prepare(tmp_path, False)
    d = tmp_path / "state" / "autosave"
    d.mkdir(parents=True)
    key = recovery.key_of(str(f))
    (d / (key + ".txt")).write_bytes(b"named \x98")
    (d / (key + ".json")).write_text(json.dumps({"path": str(f), "encoding": "utf-8"}))
    (d / "untitled-1-2.txt").write_bytes(b"without a name")
    a = window(True, True, files=[f])
    assert sorted(x.lines[0] for x in a.docs) == ["named \udc98", "without a name"]


def test_copy_of_a_file_that_is_not_open_is_offered(window, tmp_path):
    f = prepare(tmp_path, False)
    a = window(files=[f])
    a.doc.insert_text("unsaved ")
    crash(a)
    other = window(files=[tmp_path / "other.txt"])
    assert "f.txt" in other.msg[0]
    a = window(None)
    assert "f.txt" in a.ui.shown[0] and names(tmp_path)
    a = window(True)
    assert a.doc.buf.path == str(f) and a.doc.lines[0] == "unsaved old text" and a.doc.buf.modified


def test_save_as_leaves_no_copy_behind(window, tmp_path):
    a = window()
    a.doc.insert_text("draft")
    a._autosave_all()
    assert a.save_doc(path=str(tmp_path / "x.txt"))
    assert not names(tmp_path) and not names(tmp_path, ".json")


def test_new_document_keeps_encoding_and_line_ends(window, tmp_path):
    a = window()
    a.doc.insert_text("текст")
    a.doc.buf.encoding, a.doc.buf.eol = "cp1251", "\r\n"
    crash(a)
    b = window(True).doc.buf
    assert (b.encoding, b.eol) == ("cp1251", "\r\n")


def test_half_of_a_character_does_not_stop_the_copies(window, tmp_path):
    a = window()
    a.doc.insert_text("text \ud83d end")
    crash(a)
    assert window(True).doc.lines == ["text \ud83d end"]


def test_one_bad_document_does_not_take_the_others_along(window, monkeypatch):
    a = window()
    a.doc.insert_text("first")
    bad = a.doc
    a.new_doc().insert_text("second")
    write = App._write_copy

    def fail(self, doc):
        if doc is bad:
            raise MemoryError
        return write(self, doc)
    monkeypatch.setattr(App, "_write_copy", fail)
    monkeypatch.setattr(app_module.tempfile, "gettempdir", lambda: "/nowhere")
    crash(a)
    assert open(os.path.expanduser("~/ded-unnamed.txt.ded-recover")).read() == "first"
    monkeypatch.undo()


def test_crash_without_a_usable_state_folder(window, tmp_path, monkeypatch):
    f = prepare(tmp_path, False)
    a = window(files=[f])
    (tmp_path / "state").rename(tmp_path / "gone") if (tmp_path / "state").exists() else None
    (tmp_path / "state").write_text("not a folder")
    a.doc.insert_text("one ")
    a._autosave_all()
    assert "No recovery copy" in a.msg[0]       # and not silence
    a._emergency_save()
    a._emergency_save()
    assert sorted(p.name for p in tmp_path.glob("*.ded-recover")) == ["f.txt-2.ded-recover", "f.txt.ded-recover"]
    assert (tmp_path / "f.txt.ded-recover").read_text().startswith("one old")


def test_copies_are_written_while_typing_and_in_dialogs(window, tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(app_module.time, "monotonic", lambda: clock[0])
    a = window()
    a.last_autosave = clock[0]
    a.doc.insert_text("text")
    clock[0] += 6
    a.autosave(typing=True)
    assert not names(tmp_path)
    a.autosave()                    # a pause, or a dialog waits for an answer
    assert len(names(tmp_path)) == 1
    a.doc.insert_text(" more")
    clock[0] += 16
    a.autosave(typing=True)
    assert (tmp_path / "state" / "autosave" / names(tmp_path)[0]).read_text() == "text more"


# ---------------------------------------------------------------- the only copy is in ded
def test_deleted_file_is_not_closed_silently(window, tmp_path):
    f = prepare(tmp_path, False)
    a = window(None, "yes", files=[f])
    f.unlink()
    assert not a.close_doc()
    assert "not on the disk" in a.ui.shown[0]
    assert a.close_doc()
    assert f.read_bytes() == OLD
    a = window(files=[f])
    f.unlink()
    crash(a)
    assert names(tmp_path)


def test_saving_what_cannot_be_read_asks_first(window, tmp_path):
    f = tmp_path / "f.txt"
    data = b"\xff\xfe" + "текст".encode("utf-16-le") + b"x"
    f.write_bytes(data)
    a = window(False, True, files=[f])
    a.doc.insert_text("new ")
    assert not a.save_doc() and f.read_bytes() == data
    assert a.save_doc() and a.save_doc()        # agreed once, no more questions


def test_failed_backup_is_reported(window, tmp_path, monkeypatch):
    f = prepare(tmp_path, False)
    a = window(files=[f])
    a.cfg["backup"] = True
    a.doc.insert_text("x")

    def full(*_a, **_kw):
        raise OSError(errno.ENOSPC, "No space left")
    monkeypatch.setattr(buffer, "write_private", full)
    assert a.save_doc()
    assert "without a backup" in a.msg[0] and (tmp_path / "f.txt~").read_bytes() == OLDER


# ---------------------------------------------------------------- blocks and exported files
def block(a, path, *answers):
    a.ui.answers = list(answers)
    a.ui.file_dialog = lambda *_a, **_kw: str(path)
    a.doc.select_all()
    a.cmd_write_block()


def test_block_is_added_in_the_encoding_of_the_file(window, tmp_path):
    a = window()
    a.doc.insert_text("блок\nдва")
    f = tmp_path / "f.txt"
    f.write_bytes("Старый текст, строка".encode("cp1251") + b"\r\n")
    block(a, f, "a")
    assert f.read_bytes() == "Старый текст, строка\r\nблок\r\nдва".encode("cp1251")
    a.doc.insert_text("日本")
    old = f.read_bytes()
    block(a, f, "a")
    assert f.read_bytes() == old and "Nothing was written" in a.ui.shown[-1]


@pytest.mark.skipif(not crypt.available(), reason="needs the cryptography library")
def test_block_added_to_an_encrypted_file_stays_readable(window, tmp_path, monkeypatch):
    monkeypatch.setattr(crypt, "WORK", 4)
    f = tmp_path / "f.age"
    f.write_bytes(crypt.Lock("password").seal(b"secret\n"))
    a = window()
    a.doc.insert_text("block")
    a._password_form = lambda *_a, **_kw: {"password": "password"}
    block(a, f, "a")
    assert crypt.unlock(f.read_bytes(), "password")[0] == b"secret\nblock"


def test_full_disk_leaves_the_replaced_file(window, tmp_path, monkeypatch):
    f = prepare(tmp_path, False)
    a = window()
    a.doc.insert_text("block")

    def full(*_a):
        raise OSError(errno.ENOSPC, "No space left")
    monkeypatch.setattr(buffer, "_write_all", full)
    block(a, f, "w")
    assert f.read_bytes() == OLD
    monkeypatch.setattr(a, "_new_file", lambda *_a, **_kw: str(f))
    for ext in (".html", ".rtf", ".docx"):
        a._export(ext, "Export")
        assert f.read_bytes() == OLD


def test_export_never_replaces_the_text_itself(window, tmp_path):
    f = tmp_path / "page.html"
    f.write_text("<b>x</b>")
    a = window(files=[f])
    asked = []

    def dialog(_title, _folder, name, must_exist, note):
        asked.append((name, note))
        return str(f) if len(asked) == 1 else None
    a.ui.file_dialog = dialog
    a._export(".html", "Export")
    assert asked[0] == ("page-export.html", None) and "itself" in asked[1][1]
    assert f.read_text() == "<b>x</b>"


def test_export_writes_complete_files(window, tmp_path, monkeypatch):
    a = window()
    a.doc.insert_text("text")
    monkeypatch.setattr(export, "to_pdf", lambda _text, path: open(path, "wb").write(b"%PDF"))
    for ext, start in ((".html", b"<!DOCTYPE"), (".rtf", b"{\\rtf"), (".docx", b"PK"), (".pdf", b"%PDF")):
        f = tmp_path / ("out" + ext)
        monkeypatch.setattr(a, "_new_file", lambda *_a, **_kw: str(f))
        a._export(ext, "Export")
        assert f.read_bytes()[:len(start)].upper() == start.upper()
