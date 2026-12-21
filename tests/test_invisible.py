"""Invisible characters: no-break spaces, zero-width and direction marks, tabs, line ends."""

from ded.textutil import cells, cells_from, char_width, col_to_x, x_to_col, special_glyph

NBSP, ZWSP, ZWJ, LRM, SHY, BOM, IDEO = "\u00a0", "\u200b", "\u200d", "\u200e", "\u00ad", "\ufeff", "\u3000"


def drawn(line, show):
    return "".join(txt for _i, _x, _w, txt, _s in cells(line, 4, show))


def test_zero_width_format_chars_take_a_cell():
    for ch in (ZWSP, ZWJ, LRM, BOM, "\u2060", "\u202e", "\u2028"):
        assert char_width(ch) == 1, hex(ord(ch))
    assert char_width("\u0301") == 0          # combining accent still joins its letter


def test_zero_width_always_visible():
    line = "a" + ZWSP + "b" + LRM + "c" + SHY + "d"
    assert drawn(line, False) == "a\u2666b\u2666c-d"
    assert drawn(line, True) == "a\u2666b\u2666c-d"


def test_unusual_spaces_only_in_show_mode():
    line = "1" + NBSP + "000" + "\u202f" + "x" + IDEO + "y"
    assert drawn(line, False) == line
    assert drawn(line, True) == "1\u00b0000\u00b0x\u00b0 y"
    assert drawn("a b\tc", True) == "a\u00b7b\u2192c"
    assert drawn("ab\tc", True) == "ab\u2192 c"
    assert special_glyph("a", True) is None


def test_columns_match_drawing():
    line = "x\t" + NBSP + ZWSP + "日" + SHY + "\u0301" + "е" + LRM + "\tz"
    from ded.textutil import display_width
    for show in (False, True):
        for i, x, w, txt, _s in cells(line, 4, show):
            assert col_to_x(line, i, 4) == x
            if w:
                assert display_width(txt) == w, (repr(txt), w)
                assert x_to_col(line, x, 4) == i
        tail = list(cells_from(line, 3, col_to_x(line, 3, 4), 4, show))
        assert tail == [c for c in cells(line, 4, show) if c[0] >= 3]


def test_cursor_steps_onto_zero_width_char():
    from ded.document import Document
    from ded.buffer import Buffer
    b = Buffer()
    b.lines = ["a" + ZWSP + "b"]
    d = Document(b)
    d.move_right()
    assert d.c == 1
    d.delete()
    assert d.lines == ["ab"]
