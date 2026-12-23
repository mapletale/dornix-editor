"""End-to-end checks: a real ded process in a pseudo-terminal, the screen parsed by pyte.

Windows has no pseudo-terminal, so these tests are skipped there.
"""

import os
import select
import signal
import struct
import sys
import time

import pytest

pyte = pytest.importorskip("pyte")
if sys.platform == "win32":
    pytest.skip("no pty on Windows", allow_module_level=True)

import curses  # noqa: E402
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
                   XDG_DATA_HOME=str(tmp_path / "data"), TMPDIR=str(tmp_path / "tmp"), PYTHONPATH=ROOT, DED_DEBUG="1",
                   ESCDELAY="25")
        (tmp_path / "tmp").mkdir(exist_ok=True)     # the journal skips temporary files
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


def test_reading_mode(term, tmp_path):
    from test_books import FB2
    f = tmp_path / "book.fb2"
    f.write_bytes(FB2.encode("cp1251"))
    t = term(f, rows=30, cols=120)
    t.wait_for("Page 1-2 of")                       # opens as a book, two-page spread
    assert "Пушкин" in t.text() and "Повести" in t.text()
    t.keys("\x1b[C")                                # next spread
    t.wait_for("Page 3-4 of")
    t.keys("\t")                                    # contents
    t.wait_for("Contents")
    t.keys("Мет", "\r")                             # filter and jump to "Метель"
    t.wait_for("Текст & метели.")
    t.keys("/", "сноски", "\r")
    t.wait_for("Текст сноски.")
    page = [l for l in t.text().split("\n") if "Page" in l][0]
    t.keys(ESC)                                     # back to the editor
    t.wait_for("Untitled")
    t.keys("\x1bOR")                                # F3: open the same book again
    t.wait_for("Open file")
    t.keys(str(f), "\r")
    t.wait_for(page.split("%")[0].strip())          # the place is remembered
    t.keys(ESC)
    t.quit()


def test_read_text_file_as_book(term, tmp_path):
    f = tmp_path / "story.txt"
    f.write_bytes(("Глава 1\r\n\r\n" + "Длинный абзац текста книги. " * 40).encode("cp1251"))
    t = term(f, cols=80)
    t.wait_for("Глава 1")
    t.keys("\x1b[1;2R")                             # Shift+F3: read as a book
    t.wait_for("Page 1 of")
    t.keys("\x1b[C")
    t.wait_for("Длинный абзац")
    t.keys(ESC)
    t.quit()


def test_fast_typed_macro_keeps_all_keys(term, tmp_path):
    f = tmp_path / "m.txt"
    t = term(f, cfg={"autocorrect": False})
    t.keys("\x1bm")
    t.keys("abcdef\x1bm")                           # all in one go, as with key repeat
    t.wait_for("Macro recorded: 6 keys")
    t.keys("\x1bp", F2)
    t.wait_for("Saved")
    t.quit()
    assert f.read_text(encoding="utf-8") == "abcdefabcdef"


def test_soft_wrap_column_after_typing(term, tmp_path):
    f = tmp_path / "w.txt"
    f.write_text("0123456789\n" * 4, encoding="utf-8")
    t = term(f, cfg={"word_wrap": True, "autocorrect": False})
    t.keys(DOWN, "abcde", DOWN, "X", F2)            # X goes under the end of what was typed
    t.wait_for("Saved")
    t.quit()
    assert f.read_text(encoding="utf-8").split("\n")[2] == "01234X56789"


def test_replace_all_from_the_middle_goes_around_once(term, tmp_path):
    f = tmp_path / "r.txt"
    f.write_text("a a a a\na\n", encoding="utf-8")
    t = term(f, cfg={"autocorrect": False})
    t.keys("\x1b[C" * 3, "\x12", "a", "\t", "aa", ENTER)     # Ctrl+R from the middle of the line
    t.wait_for("How to replace?")
    t.keys("a")
    t.wait_for("Replace this occurrence?")
    t.keys("y", "a")
    t.wait_for("Replaced: 5")
    t.keys(F2)
    t.wait_for("Saved")
    t.quit()
    assert f.read_text(encoding="utf-8") == "aa aa aa aa\naa\n"


def test_enter_opens_the_file_picked_in_the_list(term, tmp_path):
    (tmp_path / "docs").mkdir()
    for name in ("report1.txt", "report2.txt"):
        (tmp_path / "docs" / name).write_text("text of " + name, encoding="utf-8")
    t = term(tmp_path / "docs" / "report1.txt")
    t.keys("\x1bOR", "rep", DOWN, ENTER)
    t.wait_for("text of report2.txt")
    t.quit()


def test_save_asks_when_the_file_changed_on_disk(term, tmp_path):
    f = tmp_path / "c.txt"
    f.write_text("one\n", encoding="utf-8")
    t = term(f, cfg={"autocorrect": False})
    t.keys("x")
    f.write_text("from another program\n", encoding="utf-8")
    os.utime(str(f), (1, 1))
    t.keys(F2, wait=0.1)
    t.wait_for("Save anyway")
    t.keys("n")
    assert f.read_text(encoding="utf-8") == "from another program\n"
    t.wait_for("Keep mine")
    t.keys("k", F2)
    t.wait_for("Saved")
    t.quit()
    assert f.read_text(encoding="utf-8") == "xone\n"


@pytest.mark.parametrize("sig", ["SIGHUP", "SIGTERM"])
def test_closed_terminal_window_keeps_unsaved_text(term, tmp_path, sig):
    f = tmp_path / "h.txt"
    f.write_text("start\n", encoding="utf-8")
    t = term(f, cfg={"autocorrect": False})
    t.keys("unsaved ")
    t.wait_for("unsaved start")
    os.kill(t.pid, getattr(signal, sig))
    end = time.time() + 5
    while t.exited is None and time.time() < end:
        t.pump(0.1)
    assert t.exited is not None
    assert f.read_text(encoding="utf-8") == "start\n"
    t = term(f, cfg={"autocorrect": False})
    t.wait_for("Restore it?")
    t.keys("y")
    t.wait_for("unsaved start")
    t.quit()


def test_paste_into_an_open_menu_is_ignored(term, tmp_path):
    t = term(tmp_path / "p.txt")
    t.keys(F10, "\x1b[200~pasted\x1b[201~", ESC, ESC)
    assert t.alive()                                # DED_DEBUG: an error would end the editor
    assert "pasted" not in t.text()
    t.quit()


# ---------------------------------------------------------------- 0.6
CTRL_U, ALT_MINUS, SHIFT_F8, ALT_EQ = "\x15", "\x1b-", "\x1b[19;2~", "\x1b="


def click(t, y, x):
    """Left button at screen cell (y, x), counted from 0, in the form this terminal uses."""
    curses.setupterm("xterm-256color", os.open(os.devnull, os.O_WRONLY))
    if (curses.tigetstr("kmous") or b"").endswith(b"<"):
        t.keys("\x1b[<0;%d;%dM\x1b[<0;%d;%dm" % (x + 1, y + 1, x + 1, y + 1))
    else:
        t.keys("\x1b[M" + chr(32) + chr(33 + x) + chr(33 + y) + "\x1b[M" + chr(35) + chr(33 + x) + chr(33 + y))


def at(t, needle):
    for y, line in enumerate(t.screen.display):
        if needle in line:
            return y, line.index(needle)
    raise AssertionError("%r not on screen:\n%s" % (needle, t.text()))


def test_filter_edit_and_show_all(term, tmp_path):
    f = tmp_path / "f.txt"
    f.write_text("apple 1\npear 2\napple 3\n", encoding="utf-8")
    t = term(f, cfg={"autocorrect": False, "spell_check": False})
    t.keys(CTRL_U)
    t.wait_for("Show only lines with")
    t.keys("apple", ENTER)
    t.wait_for("SHOWN: 2 of 4")
    assert "pear" not in t.text()
    t.keys(DOWN, "x")
    t.wait_for("xapple 3")
    t.keys("\x1b[1;3A")                              # Alt+Up would cross the hidden line
    t.wait_for("Some lines are hidden")
    t.keys(ESC)
    t.wait_for("pear 2")
    t.keys(F2)
    t.wait_for("Saved")
    t.quit()
    assert f.read_text(encoding="utf-8") == "apple 1\npear 2\nxapple 3\n"


def test_fold_by_key_and_open_by_mouse(term, tmp_path):
    f = tmp_path / "f.md"
    f.write_text("# One\ntext one\n# Two\ntext two\n", encoding="utf-8")
    t = term(f, cfg={"spell_check": False})
    t.keys(DOWN, ALT_MINUS)
    t.wait_for("+1")
    assert "text one" not in t.text() and "text two" in t.text()
    click(t, *at(t, "►"))
    t.wait_for("text one")
    t.keys("\x1b_")
    t.wait_for("Sections folded: 2")
    assert "text" not in t.text().split("Sections")[0]
    t.quit()


def test_deleted_line_comes_back(term, tmp_path):
    f = tmp_path / "f.txt"
    f.write_text("one\ntwo\nthree\n", encoding="utf-8")
    t = term(f, cfg={"autocorrect": False})
    t.keys("\x0b", "later ", SHIFT_F8)               # Ctrl+K, then edit
    t.wait_for("f.txt:1  one")
    t.keys(ENTER)
    t.wait_for("Put back")
    t.keys(F2)
    t.wait_for("Saved")
    t.quit()
    assert f.read_text(encoding="utf-8") == "one\nlater two\nthree\n"


@pytest.mark.parametrize("size", [(24, 80), (16, 60), (24, 120)])
def test_compare_two_files(term, tmp_path, size):
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("same\nold words\nend\n", encoding="utf-8")
    b.write_text("same\nnew words\nend\nmore\n", encoding="utf-8")
    t = term("-d", a, b, rows=size[0], cols=size[1], cfg={"autocorrect": False})
    t.wait_for("Difference 1 of 2")
    assert "old words" in t.text() and "new words" in t.text()
    t.keys("\x1b[C")
    t.wait_for("Difference 2 of 2")
    t.keys("\x1b[D", "\t", ENTER)                    # edit the right side at the first difference
    t.wait_for("File")
    t.keys("X", F2)
    t.wait_for("Saved")
    t.quit()
    assert b.read_text(encoding="utf-8") == "same\nXnew words\nend\nmore\n"


def test_calculator_window_by_mouse(term, tmp_path):
    f = tmp_path / "c.txt"
    # loading the dictionaries keeps Python busy for a second, and curses merges the clicks
    # that arrive meanwhile
    t = term(f, cfg={"autocorrect": False, "spell_check": False})
    t.keys(ALT_EQ)
    t.wait_for("Esc close")                         # the last thing drawn
    for label, expr in (("  7  ", "= 7 "), ("  ×  ", " 7× "), ("  8  ", " 7×8 "), ("  =  ", "7×8 =")):
        y, x = at(t, label)
        click(t, y, x + 2)
        t.wait_for(expr)
    t.wait_for("= 56")
    click(t, *at(t, "Ins insert"))
    t.keys(F2)
    t.wait_for("Saved")
    t.quit()
    assert f.read_text(encoding="utf-8") == "56"


@pytest.mark.parametrize("size,termname", [((24, 80), "linux"), ((24, 80), "vt100"), ((16, 50), "xterm-256color"),
                                           ((10, 40), "xterm-256color")])
def test_calculator_on_other_screens(term, tmp_path, size, termname):
    t = term(tmp_path / "c.txt", rows=size[0], cols=size[1], term=termname)
    t.keys(ALT_EQ, "2", "+", "3", ENTER)
    t.wait_for("5")
    t.keys(ESC, ESC)
    t.quit()


def test_switched_off_feature_leaves_menu_and_key(term, tmp_path):
    t = term(tmp_path / "s.txt", cfg={"filter": False, "calc_buttons": False})
    t.keys(CTRL_U)
    t.wait_for("not assigned")
    t.keys("\x1bs")
    t.wait_for("Replace...")
    assert "Show only" not in t.text()
    t.keys(ESC, ALT_EQ)
    t.wait_for("Expression")
    t.keys(ESC)
    t.quit()


def test_journal_is_off_by_default(term, tmp_path):
    t = term(tmp_path / "s.txt")
    t.keys("text", F2)
    t.wait_for("Saved")
    t.keys("\x1bf")
    t.wait_for("Recent files")
    assert "Journal" not in t.text()
    t.keys(ESC)
    t.quit()
    assert not (tmp_path / "state" / "ded" / "journal").exists()


@pytest.mark.parametrize("size", [(24, 80), (12, 40)])
def test_journal_opens_a_file_again(term, tmp_path, size):
    a, b = tmp_path / "alpha.txt", tmp_path / "beta.txt"
    t = term(a, b, rows=size[0], cols=size[1], cfg={"journal": True})
    for _i in range(2):
        t.keys("text", F2)
        t.wait_for("Saved")
        t.keys("\x17")                      # Ctrl+W: close the window
    b.unlink()
    t.keys("\x1bf", "j")
    t.wait_for("alpha.txt")
    t.wait_for("(no file)")
    t.keys("beta", ENTER)
    t.wait_for("File not")
    assert not b.exists()
    t.keys("\x1bf", "j", "alph", ENTER)
    t.wait_for("Opened" if size[1] > 60 else "text")
    t.keys("\x1bf", "j", "\x1b[3~")
    t.wait_for("Everything")
    t.keys("e")
    t.wait_for("journal is empty" if size[1] > 60 else "journal")
    t.quit()


@pytest.mark.skipif(sys.platform == "darwin", reason="file names are always UTF-8 there")
def test_file_name_that_is_not_utf8(term, tmp_path):
    name = os.fsdecode(os.fsencode(str(tmp_path)) + b"/caf\xe9.txt")
    t = term(name, cfg={"journal": True})
    t.keys("text", F2)
    t.wait_for("Saved")
    t.keys("\x1bf", "j")
    t.wait_for("txt")
    t.keys(ESC)
    t.quit()
    assert os.path.exists(name)
    assert (tmp_path / "cfg" / "ded" / "state.json").exists()
