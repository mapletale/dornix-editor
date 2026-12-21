"""End-to-end checks: a real ded process in a pseudo-terminal, the screen parsed by pyte.

Windows has no pseudo-terminal, so these tests are skipped there.
"""

import os
import select
import struct
import sys
import time

import pytest

pyte = pytest.importorskip("pyte")
if sys.platform == "win32":
    pytest.skip("no pty on Windows", allow_module_level=True)

import fcntl  # noqa: E402
import pty  # noqa: E402
import termios  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

F2, F10 = "\x1bOQ", "\x1b[21~"
ESC, ENTER, DOWN, UP, HOME, END = "\x1b", "\r", "\x1b[B", "\x1b[A", "\x1b[H", "\x1b[F"
ALT_X = "\x1bx"


class Term:
    def __init__(self, tmp_path, args, rows=24, cols=80, lang="en", term="xterm-256color", cfg=None):
        self.rows, self.cols = rows, cols
        cfgdir = tmp_path / "cfg" / "ded"
        cfgdir.mkdir(parents=True, exist_ok=True)
        conf = {"language": lang, "restore_session": False}
        conf.update(cfg or {})
        import json
        (cfgdir / "config.json").write_text(json.dumps(conf), encoding="utf-8")
        env = dict(os.environ, TERM=term, LANG="C.UTF-8", LC_ALL="C.UTF-8",
                   XDG_CONFIG_HOME=str(tmp_path / "cfg"), XDG_STATE_HOME=str(tmp_path / "state"),
                   XDG_DATA_HOME=str(tmp_path / "data"), PYTHONPATH=ROOT, DED_DEBUG="1",
                   ESCDELAY="25")
        env.pop("WAYLAND_DISPLAY", None)
        env.pop("DISPLAY", None)
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(str(tmp_path))
            os.execve(sys.executable, [sys.executable, "-m", "ded"] + [str(a) for a in args], env)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        self.screen = pyte.Screen(cols, rows)
        self.stream = pyte.ByteStream(self.screen)
        self.exited = None
        self.pump(1.5)

    def pump(self, t=0.25):
        end = time.time() + t
        while time.time() < end:
            r, _w, _x = select.select([self.fd], [], [], 0.02)
            if r:
                try:
                    data = os.read(self.fd, 65536)
                except OSError:
                    break
                if not data:
                    break
                self.stream.feed(data)
        if self.exited is None:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.exited = status

    def keys(self, *seq, wait=0.25):
        for s in seq:
            os.write(self.fd, s.encode("utf-8"))
            self.pump(wait)
        return self

    def text(self):
        return "\n".join(line.rstrip() for line in self.screen.display)

    def wait_for(self, needle, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            if needle in self.text():
                return True
            self.pump(0.1)
        raise AssertionError("%r not on screen:\n%s" % (needle, self.text()))

    def alive(self):
        self.pump(0.05)
        return self.exited is None

    def quit(self):
        if self.exited is None:
            self.keys(ALT_X, wait=0.2)
            end = time.time() + 5           # slow machines: wait for exit or the question
            while self.exited is None and "Save changes" not in self.text() and time.time() < end:
                self.pump(0.1)
            if self.exited is None and "Save changes" in self.text():
                self.keys("n", wait=0.2)
        end = time.time() + 5
        while self.exited is None and time.time() < end:
            self.pump(0.1)
        if self.exited is None:
            os.kill(self.pid, 9)
            os.waitpid(self.pid, 0)
            raise AssertionError("ded did not exit:\n" + self.text())
        os.close(self.fd)
        assert os.WIFEXITED(self.exited) and os.WEXITSTATUS(self.exited) == 0, self.exited


@pytest.fixture
def term(tmp_path):
    made = []

    def start(*args, **kw):
        t = Term(tmp_path, list(args), **kw)
        made.append(t)
        return t
    yield start
    for t in made:
        if t.exited is None:
            try:
                os.kill(t.pid, 9)
                os.waitpid(t.pid, 0)
            except OSError:
                pass


def test_start_type_save_quit(term, tmp_path):
    f = tmp_path / "a.txt"
    t = term(f)
    t.wait_for("a.txt")
    t.keys("Привет, мир! ", "日本語 ", "ü")
    t.wait_for("Привет, мир!")
    t.keys(F2)
    t.wait_for("Saved")
    t.quit()
    assert f.read_text(encoding="utf-8") == "Привет, мир! 日本語 ü"


@pytest.mark.parametrize("lang,title", [("en", "File"), ("ru", "Файл"), ("fr", "Fichier")])
def test_every_menu_opens(term, tmp_path, lang, title):
    t = term(tmp_path / "m.txt", lang=lang)
    t.wait_for(title)
    t.keys(F10)
    for _i in range(9):
        t.keys("\x1b[C")          # right through all the menus
        assert t.alive()
    t.keys(ESC, ESC)
    t.quit()


def test_cp1251_roundtrip(term, tmp_path):
    f = tmp_path / "w.txt"
    f.write_bytes("Строка в Windows-1251\r\nвторая\r\n".encode("cp1251"))
    t = term(f)
    t.wait_for("Строка в Windows-1251")
    t.keys(END, " ok", F2)
    t.wait_for("Saved")
    t.quit()
    assert f.read_bytes() == "Строка в Windows-1251 ok\r\nвторая\r\n".encode("cp1251")


def test_autocorrect_and_calc(term, tmp_path):
    f = tmp_path / "c.txt"
    t = term(f)
    t.keys('teh "end" -- ok. next', ENTER, "12*3+4 =", "\x1b=")
    t.wait_for("12*3+4 = 40")
    t.keys(F2)
    t.wait_for("Saved")
    t.quit()
    assert f.read_text(encoding="utf-8") == "The “end” — ok. Next\n12*3+4 = 40"


def test_hex_view_of_binary_file(term, tmp_path):
    f = tmp_path / "b.bin"
    f.write_bytes(bytes(range(256)))
    t = term(f)
    t.wait_for("binary")
    t.keys("h")
    t.wait_for("00000010  10 11 12")
    t.keys(ESC)
    t.quit()


def test_log_file_gets_timestamp(term, tmp_path):
    f = tmp_path / "log.txt"
    f.write_text(".LOG\nentry\n", encoding="utf-8")
    t = term(f)
    t.wait_for(time.strftime("%d.%m.%Y"))
    t.keys(F2)
    t.quit()
    assert f.read_text(encoding="utf-8").startswith(".LOG\nentry\n")


@pytest.mark.parametrize("size", [(12, 40), (16, 60), (6, 20), (50, 200)])
def test_small_and_large_screens(term, tmp_path, size):
    rows, cols = size
    t = term(tmp_path / "s.txt", rows=rows, cols=cols, cfg={"ruler": True, "word_wrap": True})
    t.keys("text " * 30, F10, DOWN, DOWN, ESC, ESC, "\x1bt", ESC)
    assert t.alive()
    t.quit()


@pytest.mark.parametrize("termname", ["xterm", "vt100", "linux", "screen-256color", "tmux-256color"])
def test_terminal_types(term, tmp_path, termname):
    t = term(tmp_path / "t.txt", term=termname)
    t.keys("Ёлка", F10, ESC, ESC)
    t.wait_for("Ёлка")
    t.quit()


def test_show_invisible_characters(term, tmp_path):
    f = tmp_path / "inv.txt"
    f.write_text("a\u00a0b\u200bc\td\nend\n", encoding="utf-8")
    t = term(f)
    t.wait_for("end")
    assert "a\u00a0b\u2666c" in t.text() or "a b\u2666c" in t.text()   # zero-width always marked
    t.keys("\x1b[19;5~")                      # Ctrl+F8
    t.wait_for("a\u00b0b\u2666c\u2192")
    t.wait_for("end\u00b6")
    t.wait_for("U+0061")
    t.keys("\x1b[19;5~")
    t.wait_for("Invisible characters: hidden")
    assert "\u00b6" not in t.text()
    t.quit()


@pytest.mark.parametrize("theme", ["modern", "lexicon", "light"])
def test_no_cells_in_terminal_default_color(term, tmp_path, theme):
    """Every cell is painted in the theme's colors, also after menus open and close."""
    f = tmp_path / "c.txt"
    f.write_text("hello\tworld\n" * 40, encoding="utf-8")
    t = term(f, cfg={"theme": theme})
    t.wait_for("hello")

    def holes():
        return [(y, x) for y in range(t.screen.lines) for x in range(t.screen.columns)
                if t.screen.buffer[y][x].bg == "default" and not t.screen.buffer[y][x].reverse]

    assert not holes()
    t.keys(F10)
    for _i in range(9):
        t.keys("\x1b[C", wait=0.1)
        assert not holes(), (holes()[:5], t.text())
    t.keys(ESC, ESC, "\x14", ESC, "\x1b[1;5R", ESC)       # symbol table, hex view
    assert not holes(), (holes()[:5], t.text())
    t.quit()


def test_styled_letters_and_no_bold(term, tmp_path):
    f = tmp_path / "chat.txt"
    f.write_text("\U0001d5ea\U0001d5f5\U0001d5ee\U0001d601 you need\nplain\n", encoding="utf-8")
    t = term(f, cfg={"theme": "lexicon"})
    t.wait_for("What you need")                # styled letters shown as ordinary ones
    assert not any(ch.bold for row in t.screen.buffer.values() for ch in row.values())
    t.quit()
