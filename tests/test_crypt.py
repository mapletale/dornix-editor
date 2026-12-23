"""Password-protected files: the format, the buffer and what stays on the disk."""

import hashlib
import json
import os
import pathlib
import types
import zipfile
import zlib

import pytest

from ded import config, crypt, syntax
from ded.app import App
from ded.buffer import Buffer

if not crypt.available():
    pytest.skip("the cryptography library is not installed", allow_module_level=True)

KIT = pathlib.Path(__file__).parent / "data" / "age-testkit.zip"
SECRET = "Тайный текст\nвторая строка\n"
PW = "верный пароль"


@pytest.fixture(autouse=True)
def cheap(monkeypatch, request):
    """The real work factor takes half a second for every password."""
    if "real_work" not in request.keywords:
        monkeypatch.setattr(crypt, "WORK", 10)


def sealed(text=SECRET, password=PW):
    return crypt.Lock(password).seal(text.encode("utf-8"))


# ---------------------------------------------------------------- the format
def _vectors():
    with zipfile.ZipFile(KIT) as z:
        return z.namelist()


@pytest.mark.parametrize("name", _vectors())
def test_official_age_vectors(name):
    """https://github.com/C2SP/CCTV/tree/main/age without the files for key types ded does not have."""
    with zipfile.ZipFile(KIT) as z:
        info, _x, data = z.read(name).partition(b"\n\n")
    info = dict(line.split(": ", 1) for line in info.decode().split("\n"))
    if info.get("compressed") == "zlib":
        data = zlib.decompress(data)
    plain = None
    try:
        if "passphrase" in info:
            plain = crypt.unlock(data, info["passphrase"])[0]
        else:                       # made for a key: check everything but the key exchange
            head = crypt.Header(data)
            if info["expect"] == "no match":
                return
            key = bytes.fromhex(info["file key"])
            head.verify(key)
            plain = crypt.open_payload(key, head.data[head.payload:])
        result = "success"
    except crypt.CryptError as e:
        result = e.kind
        plain = getattr(e, "plain", None)
    allowed = {"success": {"success"}, "payload failure": {"damaged"}, "HMAC failure": {"format"},
               "no match": {"password", "recipient"}, "armor failure": {"format"},
               "header failure": {"format", "version", "work"}}[info["expect"]]
    if name in ("stream_no_nonce", "stream_short_nonce"):
        allowed = {"damaged"}       # the same refusal, reported as a file that was cut off
    assert result in allowed
    # when the end of the file is missing, ded also offers the last whole piece it could check
    if "payload" in info and name not in ("stream_no_final", "stream_no_final_two_chunks"):
        assert hashlib.sha256(plain or b"").hexdigest() == info["payload"]


@pytest.mark.parametrize("size", [0, 1, crypt.CHUNK - 1, crypt.CHUNK, crypt.CHUNK + 1, 3 * crypt.CHUNK])
@pytest.mark.parametrize("armored", [False, True])
def test_round_trip(size, armored):
    text = os.urandom(size)
    data = crypt.Lock(PW, armored=armored).seal(text)
    assert crypt.is_encrypted(data)
    plain, lock = crypt.unlock(data, PW)
    assert plain == text and lock.armored == armored


def test_every_save_has_a_new_key_and_salt():
    lock = crypt.Lock(PW)
    heads = [crypt.Header(lock.seal(b"same")) for _i in range(3)]
    assert len({h.scrypt()[0] for h in heads}) == 3
    assert len({h.data[h.payload:] for h in heads}) == 3


def test_recovery_copy_never_repeats_the_encryption():
    lock = crypt.Lock(PW)
    a, b = lock.seal_copy(b"same"), lock.seal_copy(b"same")
    ha, hb = crypt.Header(a), crypt.Header(b)
    assert ha.signed == hb.signed and ha.data[ha.payload:] != hb.data[hb.payload:]
    assert crypt.Header(lock.seal(b"same")).signed != ha.signed     # the file never shares its key
    assert crypt.unlock(b, PW)[0] == b"same"


def test_wrong_password():
    with pytest.raises(crypt.CryptError) as e:
        crypt.unlock(sealed(), "other")
    assert e.value.kind == "password"


def test_password_in_either_unicode_form():
    data = crypt.Lock("пароль й é").seal(b"x")
    import unicodedata
    assert crypt.unlock(data, unicodedata.normalize("NFD", "пароль й é"))[0] == b"x"


def test_every_changed_byte_is_noticed():
    data = sealed("short")
    for i in range(len(data)):
        bad = data[:i] + bytes([data[i] ^ 1]) + data[i + 1:]
        try:
            plain = crypt.unlock(bad, PW)[0] if crypt.is_encrypted(bad) else None
        except crypt.CryptError:
            continue
        assert plain is None, i


def test_cut_file_gives_back_its_start():
    text = os.urandom(5 * crypt.CHUNK)
    data = crypt.Lock(PW).seal(text)
    with pytest.raises(crypt.Damaged) as e:
        crypt.unlock(data[:-crypt.CHUNK * 2], PW)
    assert e.value.plain == text[:3 * crypt.CHUNK]
    assert e.value.lock is not None


def test_weak_file_is_strengthened_and_a_strong_one_stays(monkeypatch):
    old = sealed()
    monkeypatch.setattr(crypt, "WORK", 11)
    plain, lock = crypt.unlock(old, PW)
    new = lock.seal(plain)
    assert crypt.Header(new).scrypt()[1] == 11
    monkeypatch.setattr(crypt, "WORK", 10)
    plain, lock = crypt.unlock(new, PW)
    assert crypt.Header(lock.seal(plain)).scrypt()[1] == 11


@pytest.mark.real_work
def test_default_work_factor():
    head = crypt.Header(crypt.Lock(PW).seal(b"x"))
    assert head.scrypt()[1] == 18


def test_failed_encryption_is_not_written(monkeypatch, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("old")
    b = Buffer()
    b.load(str(f))
    b.lock = crypt.Lock(PW)
    monkeypatch.setattr(crypt, "seal_payload", lambda key, plain: b"\0" * 40)
    with pytest.raises(crypt.CryptError):
        b.save()
    assert f.read_text() == "old"


def test_text_about_age_is_not_an_encrypted_file():
    assert not crypt.is_encrypted(b"age-encryption.org/v1 is a format\n")
    assert not crypt.is_encrypted(b"age-encryption.org/v1\nis a format\n")
    assert crypt.is_encrypted(b"age-encryption.org/v2\nanything\n")


def test_without_the_library(monkeypatch):
    data = sealed()
    monkeypatch.setattr(crypt, "VERSION", None)
    with pytest.raises(crypt.CryptError) as e:
        crypt.unlock(data, PW)
    assert e.value.kind == "library"
    assert crypt.is_encrypted(data) and "scrypt" in crypt.describe(data)


def test_lock_does_not_show_the_password():
    assert PW not in repr(crypt.Lock(PW))


def test_check(tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(sealed())
    assert crypt.check(str(f), lambda about: PW)[0]
    assert not crypt.check(str(f), lambda about: "no")[0]
    f.write_bytes(sealed()[:-1])
    assert not crypt.check(str(f), lambda about: PW)[0]
    f.write_text("open")
    assert crypt.check(str(f), None)[0]


def test_name_with_age_at_the_end():
    assert syntax.detect("a.py.age") == "python"
    assert syntax.is_prose("a.txt.age") and not syntax.is_prose("a.py.age")


# ---------------------------------------------------------------- the buffer
def unlock(data):
    return crypt.unlock(data, PW)


def test_buffer_keeps_encoding_and_line_ends(tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes("Строка один\r\nСтрока два\r\n".encode("cp1251"))
    b = Buffer()
    b.load(str(f))
    b.lock = crypt.Lock(PW)
    b.save()
    assert crypt.is_encrypted_file(str(f))
    b = Buffer()
    b.load(str(f), None, unlock)
    assert (b.encoding, b.eol, b.lines[0]) == ("cp1251", "\r\n", "Строка один")
    b.insert(0, 0, "+")
    b.save()
    assert unlock(f.read_bytes())[0] == "+Строка один\r\nСтрока два\r\n".encode("cp1251")


def test_backup_copy_is_never_open_text(tmp_path):
    f, copy = tmp_path / "a.txt", tmp_path / "a.txt~"
    f.write_text("open")
    b = Buffer()
    b.load(str(f))
    b.lock = crypt.Lock(PW)
    b.save(backup=True)
    assert not copy.exists()            # it would have been the open text
    b.save(backup=True)
    assert unlock(copy.read_bytes())[0] == b"open"
    b.lock = crypt.Lock("another password")
    copy.unlink()
    b.save(backup=True)
    assert not copy.exists()            # it would have opened with the old password


# ---------------------------------------------------------------- the editor
class FakeUI:
    def __init__(self, answers=()):
        self.answers = list(answers)
        self.shown = []

    def confirm(self, title, text, *args, **kw):
        self.shown.append(text)
        return self.answers.pop(0)

    def message(self, title, text, error=False):
        self.shown.append(text)

    def form(self, title, fields, **kw):
        self.shown.append(kw.get("text", ""))
        pw = self.answers.pop(0)
        return pw if pw is None else {"password": pw, "again": pw, "show": False}

    def refresh(self):
        pass


@pytest.fixture
def make(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "config_dir", lambda: str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "state_dir", lambda: str(tmp_path / "state"))

    def start(*answers):
        app = App(types.SimpleNamespace(files=[], encoding=None))
        app.ui = FakeUI(answers)
        app.keys = types.SimpleNamespace(stop=lambda: None, private=False, playing=0)
        app.draw = lambda *a, **kw: None
        app.new_doc()
        return app
    return start


def everything_on_disk(tmp_path):
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    locks = [p for p in files if p.parent.name == "running"]     # Windows does not let anybody read them
    assert not any(p.stat().st_size for p in locks)
    return b"\0".join(p.read_bytes() for p in files if p not in locks)


def test_no_open_text_anywhere(make, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text(SECRET, encoding="utf-8")
    app = make(PW)
    d = app.open_path(str(f))
    d.insert_text("черновик ", "paste")
    app._autosave_all()
    assert "черновик".encode() in everything_on_disk(tmp_path)
    app.cmd_password()
    d.insert_text("ещё ", "paste")
    app._add_history("find", "Тайный")
    app._autosave_all()
    app._emergency_save()
    app.state.save()
    raw = everything_on_disk(tmp_path)
    for word in ("Тайный", "черновик", "ещё", PW):
        assert word.encode() not in raw and json.dumps(word)[1:-1].encode() not in raw
    assert app.state.get_history("find") == ["Тайный"]
    copies = list((tmp_path / "state" / "autosave").glob("*.age"))
    assert len(copies) == 1 and unlock(copies[0].read_bytes())[0].decode().count("ещё") == 1
    # the same if that folder cannot be used
    path = app._rescue(d)
    assert unlock(open(path, "rb").read())[0].decode().count("ещё") == 1


def test_recovery_after_a_crash(make, tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(sealed())
    app = make(PW)
    app.open_path(str(f)).insert_text("не сохранено ", "paste")
    app._autosave_all()
    app.copies.close()
    app = make(PW, True)
    d = app.open_path(str(f))
    assert d.lines[0] == "не сохранено Тайный текст" and d.buf.lock is not None and d.buf.modified
    app.save_doc(d)
    assert unlock(f.read_bytes())[0].decode().startswith("не сохранено")
    assert not os.listdir(str(tmp_path / "state" / "autosave"))


def test_wrong_password_then_cancel(make, tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(sealed())
    app = make("bad", None)
    assert app.open_path(str(f)) is None
    assert "Wrong password" in app.ui.shown[1]
    assert len(app.docs) == 1 and app.doc.buf.path is None


def test_one_password_for_all_files_on_start(make, tmp_path):
    names = []
    for i in range(3):
        f = tmp_path / ("%d.txt" % i)
        f.write_bytes(sealed("text %d" % i))
        names.append(str(f))
    app = make(PW)
    app.args.files = names
    app._open_initial()
    assert [d.lines[0] for d in app.docs] == ["text 0", "text 1", "text 2"]
    assert len({id(d.buf.lock) for d in app.docs}) == 3
    assert app._start_locks is None


def test_change_and_remove_the_password(make, tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(sealed())
    (tmp_path / "a.txt~").write_bytes(sealed())
    app = make(PW, "new password", True, True)
    app.open_path(str(f))
    app.ui.choose = lambda *a, **kw: 0
    app.cmd_password()
    assert crypt.unlock(f.read_bytes(), "new password")[0].decode() == SECRET
    assert not (tmp_path / "a.txt~").exists()
    app.ui.choose = lambda *a, **kw: 1
    app.cmd_password()
    assert f.read_text(encoding="utf-8") == SECRET and app.doc.buf.lock is None


def test_failed_save_leaves_the_old_password(make, tmp_path, monkeypatch):
    f = tmp_path / "a.txt"
    f.write_text("open")
    app = make(PW)
    app.open_path(str(f))
    monkeypatch.setattr(app, "save_doc", lambda *a, **kw: False)
    app.cmd_password()
    assert app.doc.buf.lock is None and f.read_text() == "open"


def test_encrypted_file_is_not_replaced_by_open_text_silently(make, tmp_path):
    f, other = tmp_path / "a.txt", tmp_path / "b.txt"
    other.write_text("open")
    data = sealed()
    f.write_bytes(data)
    app = make(False)
    d = app.open_path(str(other))
    assert not app.save_doc(d, str(f))
    assert f.read_bytes() == data


def test_damaged_file_opens_in_part(make, tmp_path):
    f = tmp_path / "a.txt"
    data = crypt.Lock(PW).seal(b"line\n" * 40000)
    f.write_bytes(data[:-1000])
    app = make(PW, True)
    d = app.open_path(str(f))
    assert d.buf.path is None and d.buf.lock is not None and d.buf.modified
    assert len(d.buf.text()) == 3 * crypt.CHUNK
    assert f.read_bytes() == data[:-1000]
    # the part is kept after a crash too, encrypted
    app._autosave_all()
    app.copies.close()
    app = make(True, PW)
    app._recover_untitled()
    assert app.doc.buf.lock is not None and app.doc.lines[0] == "line"


def change(f, data):
    f.write_bytes(data)
    os.utime(str(f), (1, 1 + f.stat().st_mtime))


def test_file_changed_outside(make, tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(sealed())
    app = make(PW)
    d = app.open_path(str(f))
    change(f, sealed("same password"))
    app._check_external()
    assert d.lines == ["same password"]
    change(f, sealed("other password", "12345678"))
    app.ui.answers = [None]
    app._check_external()
    app._check_external()                       # asked only once
    assert d.lines == ["same password"]
    app.ui.answers = [False]
    assert not app.save_doc(d)                  # and saving asks before replacing it
    change(f, b"open now")
    app._check_external()
    assert d.lines == ["open now"] and d.buf.lock is not None
    assert app.save_doc(d) and unlock(f.read_bytes())[0] == b"open now"


def test_macro_with_secret_text_is_not_saved(make, tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(sealed())
    app = make(PW)
    app.open_path(str(f))
    app.cmd_macro_record()
    for k in "secret":
        app.recording.append(k)
        app._dispatch(k)
    app.recording.append("M-m")
    app._dispatch("M-m")
    assert app._macro_keys() == list("secret") and app.state.macro == []


def test_feature_can_be_switched_off(make):
    app = make()
    app.cfg["encryption"] = False
    assert not any(it and it[2] == "password" for _t, items in app._build_menus() for it in items)


