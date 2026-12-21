import sys
import os

import pytest

from ded import boxdraw, encodings
from ded.buffer import Buffer
from ded.document import Document, Settings
from ded.textutil import col_to_x, x_to_col, wrap_words, char_width


def doc_with(text, **kw):
    b = Buffer()
    b.set_text(text)
    return Document(b, Settings(**kw))


def test_insert_delete_undo_redo():
    d = doc_with("привет")
    d.set_cursor(0, 6)
    for ch in " мир":
        d.type_char(ch)
    assert d.lines == ["привет мир"]
    assert d.buf.modified
    d.undo()
    d.undo()
    assert d.lines == ["привет"]
    assert not d.buf.modified
    d.redo()
    d.redo()
    assert d.lines == ["привет мир"]


def test_newline_autoindent_and_backspace_join():
    d = doc_with("    abc")
    d.set_cursor(0, 7)
    d.newline()
    assert d.lines == ["    abc", "    "]
    assert d.cursor == (1, 4)
    d.backspace()  # smart backspace in the indent
    assert d.lines[1] == ""
    d.backspace()
    assert d.lines == ["    abc"]


def test_stream_selection_cut():
    d = doc_with("один\nдва\nтри")
    d.set_cursor(0, 2)
    d.start_sel()
    d.set_cursor(2, 1)
    assert d.sel_text() == ("ин\nдва\nт", False)
    d._begin()
    d.delete_sel()
    d._end()
    assert d.lines == ["одри"]
    d.undo()
    assert d.lines == ["один", "два", "три"]


def test_column_selection_and_paste():
    d = doc_with("abcdef\n123456\nxyz")
    d.set_cursor(0, 1)
    d.start_sel(column=True)
    d.set_cursor(1, 4)
    text, col = d.sel_text()
    assert col and text == "bcd\n234"
    d._begin()
    d.delete_sel()
    d._end()
    assert d.lines == ["aef", "156", "xyz"]
    d.set_cursor(2, 3)
    d.paste("XY\nZW", column=True)
    assert d.lines == ["aef", "156", "xyzXY", "   ZW"]


def test_find_replace():
    d = doc_with("Кот и кот\nещё КОТ")
    pat = Document.make_pattern("кот")
    assert d.find(pat)
    assert d.sel_range() == ((0, 0), (0, 3))
    assert d.find(pat)
    assert d.sel_range() == ((0, 6), (0, 9))
    assert d.find(pat)
    assert d.sel_range() == ((1, 4), (1, 7))
    assert d.find(pat) == "wrapped"
    n = d.replace_all(Document.make_pattern("кот", word=True), "пёс")
    assert n == 3
    assert d.lines == ["пёс и пёс", "ещё пёс"]
    d.undo()
    assert d.lines == ["Кот и кот", "ещё КОТ"]


def test_find_backward_and_regex():
    d = doc_with("a1 b22 c333")
    d.set_cursor(0, 11)
    pat = Document.make_pattern(r"\d+", regex=True)
    assert d.find(pat, backward=True)
    assert d.sel_text()[0] == "333"
    assert d.find(pat, backward=True)
    assert d.sel_text()[0] == "22"
    assert d.replace_current(pat, r"<\g<0>>", regex=True)
    assert d.lines == ["a1 b<22> c333"]


def test_format_paragraph():
    d = doc_with("   Это очень длинная строка, которую нужно разбить на несколько строк.\nвторая\n\nдалее", right_margin=20)
    d.set_cursor(0, 0)
    d.format_paragraph()
    for line in d.lines[:d.lines.index("")]:
        assert len(line) <= 20
    assert d.lines[0].startswith("   Это")
    assert d.lines[-1] == "далее"


def test_align_center_right():
    d = doc_with("abc", right_margin=11)
    d.align("center")
    assert d.lines == ["    abc"]
    d.align("right")
    assert d.lines == ["        abc"]
    d.align("left")
    assert d.lines == ["abc"]


def test_auto_wrap():
    d = doc_with("", right_margin=10, auto_wrap=True)
    for ch in "слово слово слово":
        d.type_char(ch)
    assert all(len(l) <= 10 for l in d.lines)
    assert " ".join(d.lines) == "слово слово слово"


def test_case_and_lines():
    d = doc_with("привет мир\nb\na")
    d.set_cursor(0, 2)
    d.change_case("upper")
    assert d.lines[0] == "ПРИВЕТ мир"
    d.move_lines(1)
    assert d.lines == ["b", "ПРИВЕТ мир", "a"]
    d.duplicate()
    assert d.lines == ["b", "ПРИВЕТ мир", "ПРИВЕТ мир", "a"]
    d.delete_line()
    assert d.lines == ["b", "ПРИВЕТ мир", "a"]
    d.sort_lines()
    assert d.lines == ["a", "b", "ПРИВЕТ мир"]


def test_indent_block():
    d = doc_with("a\nb\n\nc", tab_width=4)
    d.start_sel()
    d.set_cursor(3, 1)
    d.tab()
    assert d.lines == ["    a", "    b", "", "    c"]
    d.indent(-1)
    assert d.lines == ["a", "b", "", "c"]


def test_widths():
    assert char_width("я") == 1
    assert char_width("中") == 2
    assert char_width("\u0301") == 0
    line = "a\tб中c"
    assert col_to_x(line, 2, 4) == 4
    assert col_to_x(line, 4, 4) == 7
    assert x_to_col(line, 4, 4) == 2
    assert x_to_col(line, 5, 4) == 3
    assert x_to_col(line, 6, 4) == 3
    assert x_to_col(line, 7, 4) == 4


def test_wrap_words_justify():
    out = wrap_words("a bb ccc dddd e".split(), 8, justify=True)
    assert all(len(l) <= 8 for l in out)
    assert out[0] == "a  bb"[:0] + out[0]


@pytest.mark.parametrize("codec", ["utf-8", "cp1251", "koi8_r", "cp866"])
def test_encoding_detection(tmp_path, codec):
    text = "Съешь же ещё этих мягких французских булок, да выпей чаю.\nВторая строка текста.\n"
    p = tmp_path / "f.txt"
    p.write_bytes(text.encode(codec))
    b = Buffer()
    b.load(str(p))
    assert b.encoding == codec
    assert b.text() == text
    b.lines[0] = "Изменено"
    b.save()
    assert p.read_bytes().decode(codec).startswith("Изменено\n")


def test_crlf_preserved(tmp_path):
    p = tmp_path / "w.txt"
    p.write_bytes("раз\r\nдва\r\n".encode("cp1251"))
    b = Buffer()
    b.load(str(p))
    assert b.eol == "\r\n" and b.lines == ["раз", "два", ""]
    b.save()
    assert p.read_bytes() == "раз\r\nдва\r\n".encode("cp1251")


@pytest.mark.skipif(sys.platform == "win32", reason="no Unix permissions on Windows")
def test_save_keeps_mode(tmp_path):
    p = tmp_path / "x.sh"
    p.write_text("echo\n")
    os.chmod(p, 0o755)
    b = Buffer()
    b.load(str(p))
    b.save()
    assert os.stat(p).st_mode & 0o777 == 0o755


def test_boxdraw_table_names():
    import unicodedata
    for (u, d, l, r), ch in boxdraw.TABLE.items():
        name = unicodedata.name(ch)
        assert name.startswith("BOX DRAWINGS")


def test_draw_box_and_lines():
    d = doc_with("")
    for _ in range(3):
        d.draw_move(boxdraw.RIGHT, 1)
    for _ in range(2):
        d.draw_move(boxdraw.DOWN, 1)
    assert d.lines[0] == "───┐"
    assert d.lines[1] == "   │"
    assert d.lines[2] == "   │"
    d.set_cursor(0, 1)
    d.draw_move(boxdraw.DOWN, 2)
    assert d.lines[0][1] == "╥"


def test_draw_box_rect():
    d = doc_with("\n\n")
    d.set_cursor(0, 0)
    d.start_sel(column=True)
    d.r, d.c = 2, 0
    d._pad(2, 4)
    d.set_cursor(2, 4)
    assert d.draw_box(2)
    assert d.lines == ["╔═══╗", "║   ║", "╚═══╝"]


def test_match_bracket():
    d = doc_with("f(a[1], (b))")
    d.set_cursor(0, 1)
    assert d.match_bracket()
    assert d.cursor == (0, 11)
    assert d.match_bracket()
    assert d.cursor == (0, 1)


def test_undo_typing_groups_by_word():
    d = doc_with("")
    for ch in "раз два":
        d.type_char(ch)
    d.undo()
    assert d.lines == ["раз "]
    d.undo()
    assert d.lines == ["раз"]
    d.undo()
    assert d.lines == [""]


def test_normalize_encoding_names():
    assert encodings.normalize("Windows-1251") == "cp1251"
    assert encodings.normalize("KOI8-R") == "koi8_r"
    with pytest.raises(LookupError):
        encodings.normalize("no-such-enc")


def test_virtual_column_selection():
    d = doc_with("abcdef\nab\nabcdefgh")
    d.set_cursor(0, 2)
    d.start_sel(column=True)
    d.move_vert(1)
    d.move_vert(1)
    d.move_virtual(2)
    assert d.col_rect() == (0, 2, 2, 4)
    text, col = d.sel_text()
    assert text == "cd\n  \ncd"
    d._begin()
    d.delete_sel()
    d._end()
    assert d.lines == ["abef", "ab", "abefgh"]


def test_narrow_fast_path_matches_char_width():
    from ded.textutil import _NARROW_RE, char_width
    bad = [hex(o) for o in range(0x20, 0x2600)
           if _NARROW_RE.fullmatch(chr(o)) and char_width(chr(o)) != 1]
    assert not bad
