"""Version 0.7.1: bugs found while looking at the whole editor again."""

import codecs
import curses
import json
import os
import random
import re
import sys
import time

import pytest

from ded import autocorrect, books, calc, calcpad, config, hexview, syntax, textutil
from ded.app import App, _Area
from ded.buffer import Buffer, write_private
from ded.document import Document
import ded.keys as keys_module
from ded.keys import KeyReader


def doc(text, *cursor):
    d = Document()
    d.buf.set_text(text)
    if cursor:
        d.set_cursor(*cursor)
    return d


# ---------------------------------------------------------------- bookmarks and undo
def test_bookmarks_follow_moved_and_sorted_lines():
    d = doc("a\nb\nc\nd", 2, 0)
    d.buf.marks = {2}
    d.move_lines(-1)
    assert d.lines == ["a", "c", "b", "d"] and d.buf.marks == {1}
    d.undo()
    assert d.buf.marks == {2}
    d.redo()
    assert d.buf.marks == {1}
    d = doc("c\na\nb")
    d.buf.marks = {0}
    d.sort_lines()
    assert d.lines == ["a", "b", "c"] and d.buf.marks == {2}


def test_undo_brings_back_the_bookmark_of_a_deleted_line():
    d = doc("a\nb\nc", 1, 0)
    d.buf.marks = {1, 2}
    d.delete_line()
    d.undo()
    assert d.buf.marks == {1, 2}


def test_undo_keeps_bookmarks_set_later():
    d = doc("a\nb\nc", 0, 0)
    d.type_char("x")
    d.buf.marks.add(2)
    d.undo()
    assert d.buf.marks == {2}


def test_change_of_case_keeps_bookmarks():
    d = doc("a\nb\nc")
    d.buf.marks = {1}
    d.select_all()
    d.change_case("upper")
    assert d.buf.text() == "A\nB\nC" and d.buf.marks == {1}


def test_set_text_touches_only_what_differs():
    rnd = random.Random(7)

    def text():
        return "\n".join(rnd.choice(["a", "b", "", "cc"]) for _i in range(rnd.randint(1, 7)))
    for _i in range(3000):
        a, b = text(), text()
        d = doc(a, rnd.randint(0, 6), 1)
        marks = d.buf.marks = {r for r in range(len(d.lines)) if rnd.random() < 0.3}
        d.set_text(b)
        assert d.buf.text() == b
        assert all(0 <= m < len(d.lines) for m in d.buf.marks)
        d.undo()
        assert d.buf.text() == a and d.buf.marks == marks
    d = doc("1\n2\n3\n4", 3, 0)
    d.buf.marks = {3}
    d.set_text("0\n1\n2\n3\n4")
    assert d.r == 4 and d.buf.marks == {4}


# ---------------------------------------------------------------- editing
def test_undo_of_a_folded_heading_shows_its_text():
    d = doc("text\nmore\nend")
    d.insert_text("# H\n")
    d.set_cursor(0, 0)
    assert d.toggle_fold() == "folded"
    d.undo()
    assert d.lines[0] == "text" and not any(d.hidden)


def test_tab_over_a_selection_stops_at_a_tab_stop():
    d = doc("abcdef", 0, 1)
    d.start_sel()
    d.set_cursor(0, 3)
    d.tab()
    assert d.lines == ["a   def"]


def test_title_case_with_an_apostrophe():
    d = doc("don't stop")
    d.select_all()
    d.change_case("title")
    assert d.lines == ["Don't Stop"]


# ---------------------------------------------------------------- replacing
def test_replacement_with_a_line_break_reaches_every_line():
    d = doc("a b\na c\na d")
    assert d.replace_all(re.compile("a"), "x\\na", regex=True) == 3
    assert d.lines == ["x", "a b", "x", "a c", "x", "a d"]


def test_replace_in_block_leaves_the_rest_of_its_lines():
    d = doc("a a\na a\na a", 0, 2)
    d.start_sel()
    d.set_cursor(2, 1)
    assert d.replace_all(re.compile("a"), "b", in_selection=True) == 4
    assert d.lines == ["a b", "b b", "b a"]


class Asking(App):
    def __init__(self, d):
        self._d = d

    doc = property(lambda self: self._d)


@pytest.mark.parametrize("block", [False, True, "column"])
def test_replace_one_by_one_gives_the_same_as_all_at_once(block):
    rnd = random.Random(3)
    for _i in range(1500):
        text = "\n".join("".join(rnd.choice("aab ") for _c in range(rnd.randint(0, 6)))
                         for _r in range(rnd.randint(2, 5)))
        pat = re.compile(rnd.choice(["a", "aa", "b", "ab|b"]))
        repl = rnd.choice(["", "a", "aaa", "x", "a\\nb", "\\na", "x\\n\\ny"])
        ends = [(0, rnd.randint(0, 6)), (rnd.randint(1, 4), rnd.randint(0, 6))]
        both = []
        for way in (0, 1):
            d = doc(text)
            if block:
                d.set_cursor(*ends[0])
                d.start_sel(column=block == "column")
                d.set_cursor(*ends[1])
            else:
                d.set_cursor(0, 0)
            if block and not d.has_sel():
                d.select_all()
            if way:
                n = d.replace_all(pat, repl, True, bool(block))
            else:
                area = _Area(d) if block else None
                d.clear_sel()
                if area:
                    d.set_cursor(*area.start)
                app, start, n = Asking(d), d.cursor, 0
                if app._next_match(pat, area):
                    n = app._replace_rest(pat, repl, True, start, False, area)
            both.append((d.buf.text(), n))
        assert both[0] == both[1], (text, pat, repl, ends)


# ---------------------------------------------------------------- files
def test_utf16_big_endian_is_saved_as_it_was(tmp_path):
    p = tmp_path / "u.txt"
    raw = codecs.BOM_UTF16_BE + "привет\n".encode("utf-16-be") + b"\xd8\x00"     # and half a pair
    p.write_bytes(raw)
    b = Buffer()
    b.load(str(p))
    assert b.lines[0] == "привет"
    b.save()
    assert p.read_bytes() == raw


def test_utf16_text_is_not_binary(tmp_path):
    p = tmp_path / "u.txt"
    p.write_bytes("hello\n".encode("utf-16"))
    assert not hexview.is_binary(str(p))
    p.write_bytes(codecs.BOM_UTF16_LE + b"\0\0\0\0\1\2")
    assert hexview.is_binary(str(p))


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_copies_of_a_private_file_are_private(tmp_path):
    p = tmp_path / "secret"
    p.write_text("1\n")
    p.chmod(0o600)
    b = Buffer()
    b.load(str(p))
    b.save(backup=True)
    assert (tmp_path / "secret~").stat().st_mode & 0o777 == 0o600
    write_private(str(tmp_path / "copy"), b"x")
    assert (tmp_path / "copy").stat().st_mode & 0o777 == 0o600


def test_broken_settings_are_reported_and_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "config_dir", lambda: str(tmp_path))
    assert config.problem("config.json") is None
    p = tmp_path / "config.json"
    p.write_text('{"tab_width": 8,}')
    assert config.problem("config.json")
    config.save_config(dict(config.DEFAULTS))
    assert json.loads(p.read_text())["tab_width"] == 4
    assert (tmp_path / "config.json.bad").read_text() == '{"tab_width": 8,}'


def test_damaged_search_history(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "config_dir", lambda: str(tmp_path))
    (tmp_path / "state.json").write_text('{"history": {"find": 5}}')
    st = config.State()
    assert st.get_history("find") == []
    st.add_history("find", "x")
    assert st.get_history("find") == ["x"]


def test_encrypted_or_odd_archive_is_a_book_error(monkeypatch):
    def locked(_z):
        raise RuntimeError("password required")
    monkeypatch.setattr(books, "load_docx", locked)
    import io
    import zipfile
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("a", "b")
    with pytest.raises(books.BookError):
        books.load("x.docx", data=f.getvalue())


def test_html_without_the_end_of_head():
    b = books.load("x.html", data=b"<html><head><title>T</title><body><p>hello</p></body></html>")
    assert b.chapters[0].blocks == [("p", "hello")]


# ---------------------------------------------------------------- typing and showing
@pytest.mark.parametrize("path,prose", [
    (None, True), ("a.txt", True), ("README", True), ("letter of 12.05", True), ("tool.rb", False),
    ("data.csv", False), ("/tmp/crontab.x1/crontab", False), (".vimrc", False), ("/etc/motd", False)])
def test_autocorrect_only_in_text_for_people(path, prose):
    assert syntax.is_prose(path) is prose


def test_autocorrect_leaves_ie_alone():
    ac = autocorrect.AutoCorrect()
    d = doc("")
    for ch in "see i.e. that i am":
        ch = ac.capitalize(d, ch)
        d.type_char(ch)
        ac.after_type(d, ch)
    assert d.lines == ["See i.e. that I am"]


def test_autocorrect_to_nothing():
    ac = autocorrect.AutoCorrect(extra={"um": ""})
    d = doc("Um", 0, 2)
    assert ac.fix_word(d, 2) and d.lines == [""]


def test_control_characters_are_shown_as_marks():
    assert [c[3] for c in textutil.cells("a\u009bb", 4)] == ["a", "\u2666", "b"]


def test_wrapping_a_long_line_of_wide_characters_is_fast():
    line = "\t слово 漢字" * 4000
    t = time.monotonic()
    starts = textutil.wrap_points(line, 80, 4)
    assert time.monotonic() - t < 2
    x = [textutil.col_to_x(line, s, 4) for s in starts[:50]]
    assert all(b - a <= 80 for a, b in zip(x, x[1:]))


# ---------------------------------------------------------------- calculator
@pytest.mark.parametrize("expr,res", [
    ("05+3", 8), ("0.05*100", 5), ("(5+5)%", 0.1), ("100/(5)%", 2000), ("sqrt(16)%", 0.04),
    ("1.0001^20000", 1.0001 ** 20000), ("round(12.345, 1)", 12.3), ("1^999999", 1)])
def test_calculator(expr, res):
    assert calc.evaluate(expr)[0] == pytest.approx(res)


@pytest.mark.parametrize("expr", ["round(5, -1000000000)", "9^99999", "9.9^99999", "5)%", "(" * 240 + "1"])
def test_calculator_refuses_quickly(expr):
    with pytest.raises(calc.CalcError):
        calc.evaluate(expr)


def test_calculator_squares_a_negative_answer():
    c = calcpad.Calculator("2-7")
    for k in "=^2":
        c.press(k)
    assert c.result() == "25"


# ---------------------------------------------------------------- macros
def test_macro_can_be_stopped():
    keys = KeyReader(None)
    keys.play(["a", "b", "c"])
    assert keys.read(0) == "a"
    keys._read = lambda timeout: "x"
    assert not keys.interrupted()           # waits until the macro ends
    assert [keys.read(0) for _i in range(3)] == ["b", "c", "x"] and not keys.playing
    keys.play(["a", "b"])
    keys._read = lambda timeout: "Esc"
    assert keys.interrupted()
    keys.stop()
    assert not keys.pending and not keys.playing


def test_removing_a_line_with_a_bookmark_on_disk_change(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("1\n2\n3\n")
    d = Document()
    d.buf.load(str(p))
    d.buf.marks = {2}
    p.write_text("0\n1\n2\n3\n")
    os.utime(str(p), (1, 1))
    assert App.reload_doc(None, d)
    assert d.lines[:2] == ["0", "1"] and d.buf.marks == {3} and not d.buf.modified


def test_replace_in_whole_lines_does_not_touch_the_next_one():
    d = doc("a\nb\nc", 0, 0)
    d.start_sel()
    d.set_cursor(2, 0)
    assert d.replace_all(re.compile("^"), "> ", regex=True, in_selection=True) == 2
    assert d.lines == ["> a", "> b", "c"]


def test_esc_just_before_a_resize_or_a_click():
    keys = KeyReader(None)
    for code, name in ((curses.KEY_RESIZE, "Resize"), (curses.KEY_MOUSE, "Mouse")):
        came = ["\x1b", code]
        keys._get = lambda timeout: came.pop(0) if came else None
        assert [keys.read(), keys.read()] == ["Esc", name]


def test_resize_that_curses_has_missed(monkeypatch):
    class Win:
        size, came = (10, 80), []

        def getmaxyx(self):
            return self.size

        def timeout(self, _ms):
            pass

        def get_wch(self):
            if not self.came:
                raise curses.error("no input")
            return self.came.pop(0)

    win = Win()

    def resizeterm(rows, cols):
        win.size = (rows, cols)
        win.came.append(curses.KEY_RESIZE)

    monkeypatch.delenv("LINES", raising=False)
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "__stdout__", open(os.devnull))
    monkeypatch.setattr(os, "get_terminal_size", lambda fd=1: os.terminal_size((80, 50)))
    monkeypatch.setattr(curses, "resizeterm", resizeterm, raising=False)
    keys = KeyReader(win)
    assert keys.read(0) is None and win.size == (10, 80)    # only when it is about to wait
    assert keys.read(1000) == "Resize" and win.size == (50, 80)
    assert keys.read(1000) is None
    win.size = (24, 80)         # curses insists on its own size: no endless redrawing
    assert keys.read(1000) is None


def test_wheel_down_with_the_old_mouse_interface(monkeypatch):
    move = curses.REPORT_MOUSE_POSITION
    came = [move, curses.BUTTON1_PRESSED, move, curses.BUTTON1_RELEASED, move]
    monkeypatch.setattr(keys_module, "_OLD_MOUSE", True)
    monkeypatch.setattr(keys_module, "_held", False)
    monkeypatch.setattr(curses, "getmouse", lambda: (0, 1, 2, 0, came.pop(0)))
    states = [keys_module.read_mouse()[4] for _i in range(5)]
    assert states == [keys_module.BUTTON5, curses.BUTTON1_PRESSED, move, curses.BUTTON1_RELEASED,
                      keys_module.BUTTON5]


@pytest.mark.parametrize("expr, answer", [
    ("200+10%", "220"), ("200-10%", "180"), ("200*10%", "20"), ("200/10%", "2000"),
    ("100+10%-10%", "99"), ("(100+100)+(5+5)%", "220"), ("19,99-15%", "16,9915"), ("-100+10%", "-110"),
    ("2*100+10%", "220"), ("200+2*10%", "200.2"), ("10%", "0.1"), ("10%+5%", "0.15"),
    ("10%%", "0.001"), ("sqrt(4)%", "0.02"), ("50+sqrt(16)%", "52"),
])
def test_percent_as_on_a_pocket_calculator(expr, answer):
    assert calc.fmt(*calc.evaluate(expr)) == answer
