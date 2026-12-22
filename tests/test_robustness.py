"""Data safety, damaged input and rare situations."""

import errno
import os
import time
import zipfile

import pytest

from ded import autocorrect, books, buffer, calc, config, export, reader, syntax
from ded.buffer import Buffer
from ded.document import Document


def doc(text, r=0, c=0):
    d = Document()
    d.buf.set_text(text)
    d.set_cursor(r, c)
    return d


# ---------------------------------------------------------------- undo and saving
def test_modified_after_undoing_past_the_limit(monkeypatch):
    monkeypatch.setattr(buffer, "UNDO_LIMIT", 3)
    d = Document()
    for ch in "abcdef":
        d.insert_text(ch)
        d.buf.close_group()
    while d.undo():
        pass
    assert d.lines == ["abc"]
    assert d.buf.modified           # the text is not what is on disk


def refuse(*_a, **_kw):
    raise PermissionError(errno.EACCES, "Permission denied")


@pytest.mark.parametrize("where", ["tempfile.mkstemp", "os.replace"])
def test_save_when_the_folder_is_protected(tmp_path, monkeypatch, where):
    f = tmp_path / "a.txt"
    f.write_text("a much longer old text\n", encoding="utf-8")
    b = Buffer()
    b.load(str(f))
    b.lines = ["new"]
    module, name = where.split(".")
    monkeypatch.setattr(getattr(buffer, module), name, refuse)
    b.save()
    assert f.read_bytes() == b"new"
    assert os.listdir(str(tmp_path)) == ["a.txt"]       # no temporary files left


def test_failed_write_keeps_the_old_file(tmp_path, monkeypatch):
    f = tmp_path / "a.txt"
    f.write_text("old", encoding="utf-8")
    b = Buffer()
    b.load(str(f))
    b.lines = ["new"]

    def full(_fd):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(buffer.os, "fsync", full)
    with pytest.raises(OSError):
        b.save()
    assert f.read_bytes() == b"old"
    assert os.listdir(str(tmp_path)) == ["a.txt"]


# ---------------------------------------------------------------- editing
def test_box_reaches_past_the_end_of_a_short_line():
    d = doc("one two\nabcdefghij\nab")
    d.start_sel(column=True)
    d.move_vert(2)
    d.move_virtual(8)
    assert d.draw_box()
    assert d.lines == ["┌───────┐", "│bcdefgh│j", "└───────┘"]


def test_box_is_straight_across_tabs():
    d = doc("\tx\nabcdefgh")
    d.start_sel(column=True)
    d.move_vert(1)
    d.move_virtual(6)
    assert d.draw_box()
    assert d.lines[1] == "└─────┘h"


def test_replace_sees_text_after_the_match():
    d = doc("foobar foo")
    pat = d.make_pattern("foo(?=bar)", regex=True)
    assert d.find(pat)
    assert d.replace_current(pat, "X", regex=True)
    assert d.lines == ["Xbar foo"]


@pytest.mark.parametrize("column", [False, True])
def test_selection_size(column):
    d = doc("one\ntwo words\n\nend", 0, 1)
    d.start_sel(column=column)
    d.move_vert(3)
    d.move_virtual(1)
    text = d.sel_text()[0]
    assert d.sel_size() == (4, len(text))


# ---------------------------------------------------------------- calculator, highlighting
@pytest.mark.parametrize("expr", ["9^9999", "(9^4000)^9999", "9^4000*9^4000"])
def test_huge_powers_are_refused(expr):
    with pytest.raises(calc.CalcError):
        calc.fmt(calc.evaluate(expr)[0])


def test_calculator_never_warns(recwarn):
    for expr in ("5 (3)", "3and 4"):
        with pytest.raises(calc.CalcError):
            calc.evaluate(expr)
    assert not recwarn.list


@pytest.mark.parametrize("lang", sorted(syntax.LANGS))
def test_highlighting_long_blank_line_is_fast(lang):
    start = time.monotonic()
    syntax.highlight(" " * 4900 + "(", lang)
    assert time.monotonic() - start < 2


def test_yaml_and_ini_keys():
    assert (0, 6, "key") in syntax.highlight("- name: x", "yaml")
    assert (0, 6, "key") in syntax.highlight("  name: x", "yaml")
    assert (0, 6, "key") in syntax.highlight("  name = x", "ini")


# ---------------------------------------------------------------- damaged settings
@pytest.fixture
def cfgdir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "config_dir", lambda: str(tmp_path))
    return tmp_path


def test_config_with_wrong_values(cfgdir):
    f = cfgdir / "config.json"
    f.write_text("[1, 2]", encoding="utf-8")
    assert config.load_config() == config.DEFAULTS
    f.write_text('\ufeff{"tab_width": 0, "right_margin": -5, "theme": "light"}', encoding="utf-8")
    cfg = config.load_config()
    assert (cfg["tab_width"], cfg["right_margin"], cfg["theme"]) == (1, 10, "light")


def test_state_with_wrong_values(cfgdir):
    (cfgdir / "state.json").write_text('{"recent": null, "books": {"x": "y"}, "positions": 5}',
                                       encoding="utf-8")
    st = config.State()
    assert st.recent == [] and st.position("x") is None and st.book_position("x") is None


def test_autocorrect_list_in_another_encoding(tmp_path):
    f = tmp_path / "autocorrect.txt"
    f.write_bytes("abc=xyz\nсдесь=здесь\n".encode("cp1251"))
    assert autocorrect.load_user_table(str(f))["abc"] == "xyz"


# ---------------------------------------------------------------- export and books
def test_export_undecodable_and_control_characters(tmp_path):
    text = "a\x0cb\x1b\udc80"
    export.to_html(text).encode("utf-8")
    export.to_rtf(text).encode("ascii")
    f = tmp_path / "x.docx"
    export.to_docx(text, str(f))
    with zipfile.ZipFile(str(f)) as z:
        assert "ab\ufffd" in z.read("word/document.xml").decode("utf-8")
    assert books.load(str(f)).chapters[0].blocks == [("p", "ab\ufffd")]


@pytest.mark.parametrize("head", ['<script src="a.js"/>', "<title/>", '<style type="text/css"/>'])
def test_self_closed_tags_do_not_swallow_the_page(head):
    items = books.html_items("<html><head>%s</head><body><p>Text</p></body></html>" % head)
    assert [it[:2] for it in items] == [("p", "Text")]


class FakeUI:
    """The reader without a screen."""
    app = type("App", (), {"message": lambda self, *_a: None})()


def open_reader(pages, pos=None, needle=""):
    paras = [("p", "word " * (40 + i * 7 % 90) + (needle if i % 7 == 0 else "")) for i in range(80)]
    book = books.Book("T", "A", [books.Chapter("One", paras)])
    r = reader.Reader(FakeUI(), book, pos, {"reader_pages": pages})
    r._relayout(30, 120)
    return r


@pytest.mark.parametrize("pages", ["1", "2"])
def test_book_opens_where_it_was_closed(pages):
    step = int(pages)
    for page in range(0, len(open_reader(pages).pages), step):
        r = open_reader(pages)
        r.page = page
        r = open_reader(pages, r.position())
        # the place is a paragraph: a page inside one long paragraph opens where that begins
        inside = len({r._keys[i] for a, b in r.pages[page:page + step] for i in range(a, b)}) == 1
        assert r.page == page or inside
        first = r.page
        for _i in range(3):
            r = open_reader(pages, r.position())
        assert r.page == first          # and does not creep back every time


@pytest.mark.parametrize("pages", ["1", "2"])
def test_find_next_visits_every_match(pages):
    r = open_reader(pages, needle="needle")
    r.needle = "needle"
    want = sorted({pg - pg % int(pages) for pg in r._pages_with("needle")})
    seen = []
    for _i in want:
        r.find(ask=False)
        seen.append(r.page)
    assert sorted(seen) == want
