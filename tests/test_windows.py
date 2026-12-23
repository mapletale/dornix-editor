"""Checks in a real Windows console (ConPTY via pywinpty). Skipped on other systems."""

import os
import subprocess
import sys
import threading
import time

import pytest

if sys.platform != "win32":
    pytest.skip("Windows only", allow_module_level=True)
winpty = pytest.importorskip("winpty")
pyte = pytest.importorskip("pyte")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class WinTerm:
    def __init__(self, tmp_path, args, rows=25, cols=90):
        env = dict(os.environ, APPDATA=str(tmp_path / "appdata"),
                   LOCALAPPDATA=str(tmp_path / "local"), PYTHONPATH=ROOT,
                   PYTHONIOENCODING="utf-8", DED_DEBUG="1")
        cmd = [sys.executable, "-m", "ded"] + [str(a) for a in args]
        self.p = winpty.PtyProcess.spawn(cmd, dimensions=(rows, cols), env=env, cwd=str(tmp_path))
        self.screen = pyte.Screen(cols, rows)
        self.stream = pyte.Stream(self.screen)
        self.lock = threading.Lock()
        self.raw = []
        self.t = threading.Thread(target=self._reader, daemon=True)
        self.t.start()
        time.sleep(3)

    def _reader(self):
        while True:
            try:
                data = self.p.read(65536)
            except (EOFError, OSError):
                return
            if not data:
                time.sleep(0.01)
                continue
            with self.lock:
                self.raw.append(data)
                self.stream.feed(data)

    def keys(self, *seq, wait=0.5):
        for s in seq:
            self.p.write(s)
            time.sleep(wait)

    def text(self):
        with self.lock:
            return "\n".join(l.rstrip() for l in self.screen.display)

    def wait_for(self, needle, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if needle in self.text():
                return
            time.sleep(0.1)
        raise AssertionError("%r not on screen:\n%s\n--- raw tail:\n%r"
                             % (needle, self.text(), "".join(self.raw)[-2000:]))

    def close(self):
        try:
            if self.p.isalive():
                self.p.terminate(force=True)
        except PermissionError:         # it is ending already
            end = time.time() + 10
            while self.p.isalive() and time.time() < end:
                time.sleep(0.1)
            if self.p.isalive():
                raise


@pytest.fixture
def wterm(tmp_path):
    made = []

    def start(*args, **kw):
        t = WinTerm(tmp_path, list(args), **kw)
        made.append(t)
        return t
    yield start
    for t in made:
        t.close()


def test_windows_console_session(wterm, tmp_path):
    f = tmp_path / "w.txt"
    f.write_bytes("Строка\r\nline two\r\n".encode("cp1251"))
    t = wterm(f)
    t.wait_for("File")
    t.wait_for("Строка")
    t.keys("\x1b[F", " Привет", wait=0.5)          # End, then Russian text
    t.wait_for("Строка Привет")
    t.keys("\x1bOQ")                               # F2
    t.wait_for("Saved")
    t.keys("\x1b[21~")                             # F10: menu
    t.wait_for("New")
    t.keys("\x1b", "\x1b")
    t.keys("\x1bx")                                # Alt+X
    end = time.time() + 10
    while t.p.isalive() and time.time() < end:
        time.sleep(0.2)
    assert not t.p.isalive(), t.text()
    assert f.read_bytes() == "Строка Привет\r\nline two\r\n".encode("cp1251")


def test_windows_features(wterm, tmp_path):
    f = tmp_path / "f.txt"
    t = wterm(f)
    t.wait_for("File")
    t.keys("beautiful bea", "\x1b[1;3C")          # Alt+→: word completion
    t.wait_for("Beautiful beautiful")
    t.keys("\r12*3+4 =", "\x1b[20;5~")            # Ctrl+F9: calculator
    t.wait_for("12*3+4 = 40")
    t.keys("\r", 'teh "x" -- ok', "\x13")         # AutoCorrect, Ctrl+S
    t.wait_for("Saved")
    saved = f.read_text(encoding="utf-8", errors="backslashreplace")
    print("=== saved:", ascii(saved))
    assert "the “x” — ok" in saved, ascii(saved)
    t.wait_for("“x” — ok")
    t.keys("\x1b[1;2D" * 2, "\x03", "\x1b[F", "\x16")   # Shift+left x2, Ctrl+C, End, Ctrl+V
    t.wait_for("“x” — okok")
    t.keys("\x1b[21~")                            # F10
    t.wait_for("New")
    print("=== Windows: menu\n" + t.text())
    t.keys("\x1b", "\x1b", "\x1b[1;5R")           # Ctrl+F3 - hex
    t.wait_for("00000000")
    print("=== Windows: hex view\n" + t.text())
    t.keys("\x1b", "\x1bx", "n", wait=1)
    end = time.time() + 10
    while t.p.isalive() and time.time() < end:
        time.sleep(0.2)
    assert not t.p.isalive(), t.text()


def test_windows_russian_ui(wterm, tmp_path):
    (tmp_path / "appdata" / "ded").mkdir(parents=True)
    (tmp_path / "appdata" / "ded" / "config.json").write_text('{"language": "ru"}', encoding="utf-8")
    t = wterm(tmp_path / "r.txt")
    t.wait_for("Файл")
    t.keys("\x1b[21~", "\x1b[C")
    t.wait_for("Отменить")
    print("=== Windows: Russian menu\n" + t.text())
    t.keys("\x1b", "\x1b", "\x1bx")
    end = time.time() + 10
    while t.p.isalive() and time.time() < end:
        time.sleep(0.2)
    assert not t.p.isalive(), t.text()


def test_windows_glyphs(wterm, tmp_path):
    f = tmp_path / "g.txt"
    sample = "A—B “C” «D» ёЁ €… ─│┌ ■√ é日"
    f.write_text(sample + "\n", encoding="utf-8")
    t = wterm(f)
    t.wait_for("A")
    time.sleep(1)
    line = [l for l in t.text().split("\n") if "A" in l and "B" in l]
    print("=== glyphs:", ascii(line))
    t.keys("\x1b[F", "Z", wait=1)
    line2 = [l for l in t.text().split("\n") if "A" in l and "B" in l]
    print("=== glyphs after typing:", ascii(line2))
    t.close()
    assert line and sample[:10] in line[0], ascii(line)
    assert line2 and sample[:10] in line2[0], ascii(line2)


@pytest.mark.parametrize("how", ["typed_unicode", "autocorrect", "paste_file_then_type"])
def test_windows_glyph_paths(wterm, tmp_path, how):
    f = tmp_path / ("p_%s.txt" % how)
    if how == "paste_file_then_type":
        f.write_text("x\n", encoding="utf-8")
    t = wterm(f)
    t.wait_for("File")
    if how == "typed_unicode":
        t.keys("Q “q” — e")
    elif how == "autocorrect":
        t.keys('Q "q" -- e')
    else:
        t.keys("\x1b[F", " “q” — e")
    time.sleep(1.5)
    line = [l for l in t.text().split("\n") if "q" in l]
    raw = "".join(t.raw)
    print("=== path %s:" % how, ascii(line), "raw has FFFD:", "\ufffd" in raw,
          ascii(raw[raw.rfind("q") - 80: raw.rfind("q") + 60]))
    t.close()


def test_windows_invisible_characters(wterm, tmp_path):
    f = tmp_path / "inv.txt"
    f.write_text("a\u00a0b\u200bc\td\nend\n", encoding="utf-8")
    t = wterm(f)
    t.wait_for("end")
    t.keys("\x1b[19;5~", wait=1)                  # Ctrl+F8: show invisible characters
    print("=== invisible:", ascii(t.text().split("\n")[1:3]))
    t.wait_for("a\u00b0b\u2666c\u2192")
    t.wait_for("end\u00b6")
    t.close()


def test_windows_password(wterm, tmp_path):
    from ded import crypt
    if not crypt.available():
        pytest.skip("the cryptography library is not installed")
    f = tmp_path / "p.txt"
    f.write_bytes(crypt.Lock("пароль 1").seal("Секрет".encode("utf-8")))
    t = wterm(f)
    t.wait_for("Password")
    t.keys("пароль 1", "\r")
    t.wait_for("Секрет")
    t.keys("\x1b[F", " два", "\x13")              # End, text, Ctrl+S
    t.wait_for("Saved with a password")
    assert crypt.unlock(f.read_bytes(), "пароль 1")[0].decode("utf-8") == "Секрет два"


def test_windows_closed_console_keeps_unsaved_text(tmp_path):
    """The console goes away without a word to ded: Windows only calls the handler of
    _catch_windows_close(). Periodic copies are off, so nothing else can save the text."""
    f = tmp_path / "c.txt"
    f.write_text("start\n", encoding="utf-8")
    conf = tmp_path / "appdata" / "ded"
    conf.mkdir(parents=True)
    (conf / "config.json").write_text('{"autosave": false, "autocorrect": false}', encoding="utf-8")
    script = """if 1:
        import os, sys, threading, time, winpty
        p = winpty.PtyProcess.spawn([sys.executable, "-m", "ded", sys.argv[1]], dimensions=(25, 90))
        def drain():
            while True:
                try:
                    p.read(65536)
                except Exception:
                    return
        threading.Thread(target=drain, daemon=True).start()
        time.sleep(4)
        p.write("unsaved ")
        time.sleep(2)
        os._exit(0)
    """
    env = dict(os.environ, APPDATA=str(tmp_path / "appdata"), LOCALAPPDATA=str(tmp_path / "local"),
               PYTHONPATH=ROOT)
    subprocess.run([sys.executable, "-c", script, str(f)], env=env, cwd=str(tmp_path), timeout=60)
    copies = tmp_path / "local" / "ded" / "autosave"
    end = time.time() + 15
    while not list(copies.glob("*.txt")) and time.time() < end:
        time.sleep(0.2)
    assert [p.read_bytes() for p in copies.glob("*.txt")] == [b"unsaved start\n"]
    assert f.read_text(encoding="utf-8") == "start\n"
