import zipfile

import pytest

from ded import export, syntax
from ded.buffer import Buffer
from ded.textutil import wrap_points, display_width


def test_wrap_points_words():
    line = "один два три четыре пять шесть"
    starts = wrap_points(line, 10, 4)
    rows = [line[a:b] for a, b in zip(starts, starts[1:] + (len(line),))]
    assert all(display_width(r.rstrip()) <= 10 for r in rows)
    assert "".join(rows) == line
    assert rows[0] == "один два "


def test_wrap_points_long_word_and_wide():
    assert wrap_points("x" * 25, 10, 4) == (0, 10, 20)
    starts = wrap_points("中" * 7, 4, 4)
    assert starts == (0, 2, 4, 6)
    assert wrap_points("short", 80, 4) == (0,)


def test_bookmarks_follow_edits():
    b = Buffer()
    b.set_text("a\nb\nc\nd")
    b.marks = {1, 3}
    b.insert(0, 0, "x\ny\n")       # two lines at the top
    assert b.marks == {3, 5}
    b.close_group()
    b.delete(0, 0, 2, 0)           # removed them
    assert b.marks == {1, 3}
    b.undo()
    assert b.marks == {3, 5}


def test_syntax_python_and_detect():
    spans = syntax.highlight('def f(): return "x"  # c', "python")
    roles = [r for _a, _b, r in spans]
    assert roles == ["kw", "kw", "str", "com"]
    assert syntax.detect("a/b.py") == "python"
    assert syntax.detect("x.txt") is None
    assert syntax.detect(None, "#!/bin/bash") == "shell"


def test_export_formats(tmp_path):
    text = "Привет <мир> & {rtf}\n┌─┐\tтаб"
    html = export.to_html(text, "t")
    assert "&lt;мир&gt; &amp;" in html
    rtf = export.to_rtf(text)
    assert "\\u1055?" in rtf and "\\{rtf\\}" in rtf
    p = tmp_path / "a.docx"
    export.to_docx(text, str(p))
    with zipfile.ZipFile(p) as z:
        doc = z.read("word/document.xml").decode("utf-8")
    assert "Привет &lt;мир&gt;" in doc and "<w:tab/>" in doc


def test_spell_bundled_dicts(tmp_path, monkeypatch):
    pytest.importorskip("spylls")
    from ded import spell
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(spell, "SYSTEM_DIRS", [])
    sp = spell.Speller(("en", "ru"), str(tmp_path / "user.txt"))
    assert sp.wait(60) and not sp.error
    line = "Привет, малоток! The quik fox."
    bad = [line[a:b] for a, b in sp.errors(line)]
    assert bad == ["малоток", "quik"]
    assert "молоток" in sp.suggest("малоток")
    sp.add("малоток")
    assert [line[a:b] for a, b in sp.errors(line)] == ["quik"]
    assert (tmp_path / "user.txt").read_text(encoding="utf-8").strip() == "малоток"
