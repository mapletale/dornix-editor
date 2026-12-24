"""Random editing: nothing may disappear that the command was not asked to remove.

Every run uses the same seeds. For a longer search: DED_FUZZ=5000 python -m pytest tests/test_fuzz.py
"""

import os
import random
import re

import pytest

from ded import encodings
from ded.autocorrect import AutoCorrect
from ded.buffer import Buffer
from ded.document import Document, Settings
from ded.trash import Trash

ROUNDS = int(os.environ.get("DED_FUZZ", "0")) or 120
PIECES = ["", " ", "  ", "\t", "a", "слово", "два слова", "x\ty", "日本語", "e\u0301", "10\u00a0000", "\u2009", "\u3000",
          "# title", "## part", "─┼║", "(a[b]{c})", "ß", "ŉ", "İ", "\x0c", "\x85", "\u2028", "\r", "\udc98", "\ud83d",
          "\U0001f600", "\x00", "end.", "foo", "foobar", "-- x", "«q»"]


def random_line(rnd):
    return "".join(rnd.choice(PIECES) for _i in range(rnd.randrange(5)))


def random_text(rnd, lines=12):
    return "\n".join(random_line(rnd) for _i in range(rnd.randrange(1, lines)))


def move(rnd, d):
    if rnd.random() < 0.5:
        d.set_cursor(rnd.randrange(len(d.lines)), rnd.randrange(30))
    else:
        getattr(d, rnd.choice("move_left move_right move_home move_end move_word_left move_word_right "
                              "move_doc_start move_doc_end".split()))()


def select(rnd, d):
    d.clear_sel()
    move(rnd, d)
    d.reveal()
    d.start_sel(column=rnd.random() < 0.4)
    if d.colsel and rnd.random() < 0.5:
        d.move_vert(rnd.randrange(-3, 4))
        d.move_virtual(rnd.randrange(-5, 12))
    else:
        move(rnd, d)
        d.reveal()


def replace(rnd, d):
    pat = d.make_pattern(rnd.choice(["foo", "o", "(о)|(в)", r"\s+", "$", "x*"]), regex=True)
    d.replace_all(pat, rnd.choice(["", "o", "new\nline", r"\g<0>\g<0>"]), True, rnd.random() < 0.5)


# commands that only move text about or change spaces and tabs
KEEP = {
    "indent": lambda rnd, d: d.indent(rnd.choice([1, -1])),
    "format": lambda rnd, d: d.format_paragraph(rnd.random() < 0.5),
    "format_all": lambda rnd, d: d.format_all(rnd.random() < 0.5),
    "align": lambda rnd, d: d.align(rnd.choice(["left", "center", "right", "justify"])),
    "move_lines": lambda rnd, d: d.move_lines(rnd.choice([1, -1])),
    "sort": lambda rnd, d: d.sort_lines(rnd.random() < 0.5),
    "strip": lambda rnd, d: d.strip_trailing(),
}
CHANGE = {
    "type": lambda rnd, d: d.type_char(rnd.choice("aя .日")),
    "newline": lambda rnd, d: d.newline(),
    "backspace": lambda rnd, d: d.backspace(),
    "delete": lambda rnd, d: d.delete(),
    "tab": lambda rnd, d: d.tab(),
    "word_left": lambda rnd, d: d.delete_word_left(),
    "word_right": lambda rnd, d: d.delete_word_right(),
    "to_eol": lambda rnd, d: d.delete_to_eol(),
    "delete_line": lambda rnd, d: d.delete_line(),
    "duplicate": lambda rnd, d: d.duplicate(),
    "case": lambda rnd, d: d.change_case(rnd.choice(["upper", "lower", "title", "sentence", "swap"])),
    "plain": lambda rnd, d: d.plain_letters(),
    "paste": lambda rnd, d: d.paste(random_text(rnd, 4), d.buf.filter is None and rnd.random() < 0.4),
    "replace": replace,
    "box": lambda rnd, d: d.draw_box(rnd.choice([1, 2])),
    "draw": lambda rnd, d: d.draw_move(rnd.randrange(4), rnd.choice([0, 1, 2, None])),
    "set_text": lambda rnd, d: d.set_text(random_text(rnd)),
    "overwrite": lambda rnd, d: setattr(d, "overwrite", not d.overwrite),
    "bookmark": lambda rnd, d: d.buf.marks.add(d.r),
}
# the menu does not offer these while lines are hidden (NEED_ALL_LINES in app.py)
ALL_LINES = {"format", "format_all", "move_lines", "sort", "box", "draw"}


def make(rnd):
    s = Settings(expand_tabs=rnd.random() < 0.5, auto_wrap=rnd.random() < 0.3,
                 right_margin=rnd.choice([10, 30]), tab_width=rnd.choice([2, 4, 8]), trash=Trash())
    d = Document(Buffer(), s)
    d.buf.set_text(random_text(rnd))
    return d


def ink(text):
    """Everything except spaces, tabs and line ends, whatever the order."""
    return sorted(re.sub("[ \t\n]", "", text))


@pytest.mark.parametrize("seed", range(ROUNDS))
def test_undo_and_redo_restore_every_state(seed):
    rnd = random.Random(seed)
    d = make(rnd)
    texts = [d.buf.text()]
    log = []
    for _i in range(40):
        if rnd.random() < 0.3:
            select(rnd, d)
        elif rnd.random() < 0.4:
            move(rnd, d)
        x = rnd.random()
        if x < 0.04 and d.buf.folds is None:
            log.append("filter")
            d.set_filter(re.compile(rnd.choice(["o", "а", "^$", "."])), rnd.random() < 0.3)
        elif x < 0.08:
            d.show_all()
        elif x < 0.12 and d.buf.filter is None:
            log.append("fold")
            d.fold_all()
        elif x < 0.16:
            d.unfold_all()
        name = rnd.choice(sorted({**KEEP, **CHANGE}))
        if (d.buf.filter is not None or d.buf.folds is not None) and name in ALL_LINES:
            continue
        log.append(name)
        d.reveal()              # as the editor does after every key
        before = d.buf.text()
        hidden = [ln for ln, h in zip(d.lines, d.buf.filter.rows) if h] if d.buf.filter is not None else []
        {**KEEP, **CHANGE}[name](rnd, d)
        after = d.buf.text()
        if name in KEEP:
            assert ink(before) == ink(after), log
        if hidden and name != "set_text":
            left = list(d.lines)
            for ln in hidden:
                assert ln in left, (log, ln)
                left.remove(ln)
        for view in (d.buf.filter, d.buf.folds):
            assert view is None or len(view.rows) == len(d.lines), log
        assert all("\n" not in ln for ln in d.lines), log
        assert 0 <= d.r < len(d.lines) and 0 <= d.c <= len(d.line()), log
        texts.append(after)
        if rnd.random() < 0.1:
            log.append("undo/redo")
            now = d.buf.text()
            n = sum(1 for _i in range(rnd.randrange(1, 4)) if d.undo())
            for _i in range(n):
                assert d.redo()
            assert d.buf.text() == now, log
    last = d.buf.text()
    seen = set(texts)
    while d.undo():
        assert d.buf.text() in seen, log
    assert d.buf.text() == texts[0], log
    while d.redo():
        assert d.buf.text() in seen, log
    assert d.buf.text() == last, log


@pytest.mark.parametrize("seed", range(ROUNDS))
def test_autocorrect_can_be_undone(seed):
    rnd = random.Random(seed)
    d = Document()
    d.buf.set_text(random_text(rnd, 4))
    first = d.buf.text()
    fix = AutoCorrect(rnd.choice(["en", "ru", "fr"]))
    for _i in range(40):
        if rnd.random() < 0.1:
            move(rnd, d)
        ch = fix.capitalize(d, rnd.choice(list('teh "--().,...1/2\'') + ["сдесь", "Привет"])[0])
        d.type_char(ch)
        fix.after_type(d, ch)
    last = d.buf.text()
    while d.undo():
        pass
    assert d.buf.text() == first
    while d.redo():
        pass
    assert d.buf.text() == last


@pytest.mark.parametrize("seed", range(ROUNDS))
def test_any_text_comes_back_from_the_disk(seed, tmp_path):
    """Edit, save, open: the same lines, or the encoding cannot hold them and nothing is written."""
    rnd = random.Random(seed)
    f = tmp_path / "f.txt"
    for _i in range(5):
        b = Buffer()
        b.encoding = rnd.choice([c for c, _n in encodings.ENCODINGS])
        b.eol = rnd.choice(["\n", "\r\n", "\r"])
        text = re.sub("[\r\udc98\ud83d]", "", random_text(rnd))    # those depend on the encoding
        b.lines = text.split("\n")
        b.path = str(f)
        f.write_bytes(b"old")
        try:
            b.save()
        except UnicodeEncodeError:
            assert f.read_bytes() == b"old"
            continue
        again = Buffer()
        again.load(str(f), b.encoding)
        assert again.lines == b.lines
        assert not again.lossy


@pytest.mark.parametrize("seed", range(ROUNDS))
def test_opening_and_saving_changes_no_byte(seed, tmp_path):
    """Any file at all: either it is written back exactly, or ded knows that it cannot."""
    rnd = random.Random(seed)
    f = tmp_path / "f.bin"
    kinds = [lambda: bytes(rnd.randrange(256) for _i in range(rnd.randrange(60))),
             lambda: random_text(rnd).encode("utf-8", "surrogatepass"),
             lambda: b"\xff\xfe" + random_text(rnd).encode("utf-16-le", "surrogatepass") + rnd.choice([b"", b"x"]),
             lambda: b"\xfe\xff" + random_text(rnd).encode("utf-16-be", "surrogatepass") + rnd.choice([b"", b"x"]),
             lambda: random_text(rnd).encode("cp1251", "ignore") + b"\x98"]
    for _i in range(10):
        data = rnd.choice(kinds)()
        f.write_bytes(data)
        b = Buffer()
        b.load(str(f), rnd.choice([None, None, "utf-16", "cp866", "shift_jis", "utf-7", "gb18030"]))
        if b.lossy or b.mixed_eol:
            continue
        b.save()
        out = f.read_bytes()
        assert out == data or out[2:] == data and b.encoding == "utf-16", (b.encoding, data)
