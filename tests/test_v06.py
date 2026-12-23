"""Version 0.6: line filter, folding, deleted text, comparing, calculator window."""

import random
import string

import pytest

from ded import calcpad, compare, config, lineview, outline
from ded.document import Document
from ded.trash import Trash


def doc(text, lang=None):
    d = Document()
    d.buf.set_text(text)
    d.lang = lang
    return d


def shown(d):
    hid = d.hidden
    return [s for r, s in enumerate(d.lines) if hid is None or not hid[r]]


def only(d, word, **kw):
    return d.set_filter(d.make_pattern(word), **kw)


FRUIT = "apple 1\npear 2\npear 3\napple 4\nplum 5\napple 6"
MD = "# Title\nintro\n## One\na\nb\n## Two\nc\n### Deep\nd\n# End\ne"


# ---------------------------------------------------------------- filter
def test_filter_shows_lines_with_a_word_and_back():
    d = doc(FRUIT)
    d.set_cursor(1, 0)
    assert only(d, "apple") == 3
    assert shown(d) == ["apple 1", "apple 4", "apple 6"]
    assert d.r == 3                         # the nearest line that is still shown
    d.move_vert(1)
    assert d.r == 5
    d.move_doc_start()
    d.move_end()
    d.move_right()
    assert d.cursor == (3, 0)
    d.show_all()
    assert len(shown(d)) == 6


def test_filter_without_the_word_and_nothing_found():
    d = doc(FRUIT)
    assert only(d, "apple", without=True) == 3
    assert shown(d) == ["pear 2", "pear 3", "plum 5"]
    d.show_all()
    assert only(d, "melon") == 0
    assert d.hidden is None


def test_deleting_everything_shown_leaves_the_hidden_lines():
    d = doc(FRUIT)
    only(d, "apple")
    d.select_all()
    assert d.sel_text()[0] == "apple 1\napple 4\napple 6"
    d.backspace()
    d.show_all()
    assert [s for s in d.lines if s] == ["pear 2", "pear 3", "plum 5"]
    d.undo()
    assert "\n".join(d.lines) == FRUIT


def test_block_over_hidden_lines_keeps_the_ends():
    d = doc(FRUIT)
    only(d, "apple")
    d.anchor = (0, 5)
    d.set_cursor(5, 5)
    d.delete()
    assert d.lines == ["apple", "pear 2", "pear 3", "plum 5", " 6"]
    assert d.cursor == (0, 5)


def test_commands_leave_hidden_lines_alone():
    d = doc(FRUIT)
    only(d, "apple")
    assert d.replace_all(d.make_pattern("p"), "b") == 6
    d.select_all()
    d.change_case("upper")
    d.select_all()
    d.indent(1)
    d.clear_sel()
    d.set_cursor(3, 0)
    d.delete_line()
    d.show_all()
    assert d.lines == ["    ABBLE 1", "pear 2", "pear 3", "plum 5", "    ABBLE 6"]


def test_backspace_does_not_join_with_a_hidden_line():
    d = doc(FRUIT)
    only(d, "apple")
    d.set_cursor(3, 0)
    d.backspace()
    assert d.blocked and "\n".join(d.lines) == FRUIT
    d.set_cursor(3, 7)
    d.delete()
    assert d.blocked and "\n".join(d.lines) == FRUIT


def test_new_lines_and_search_with_the_filter_on():
    d = doc(FRUIT)
    only(d, "apple")
    d.set_cursor(3, 7)
    d.newline()
    d.insert_text("new")
    assert shown(d) == ["apple 1", "apple 4", "new", "apple 6"]
    assert not d.find(d.make_pattern("plum"))
    d.goto_line(2)
    d.reveal()                              # a jump shows the line it lands on
    assert "pear 2" in shown(d)


def test_deleting_very_many_shown_lines():
    n = 5000
    d = doc("\n".join("%s %d" % ("ab"[i % 2], i) for i in range(n)))
    only(d, "a")
    d.select_all()
    d.delete_line()
    assert len(d.hidden) == len(d.lines)
    d.show_all()
    assert d.lines == ["b %d" % i for i in range(1, n, 2)]
    d.undo()
    assert len(d.lines) == n


OPS = ["type", "space", "enter", "back", "del", "line", "sel_del", "indent", "unindent", "case",
       "replace", "strip", "dup", "wordl", "wordr", "eol", "paste_col_free", "align"]


def act(d, rnd, op):
    """One random editing command at a random visible place."""
    rows = [r for r in range(len(d.lines)) if not d.hidden or not d.hidden[r]]
    d.clear_sel()
    r = rnd.choice(rows)
    d.set_cursor(r, rnd.randint(0, len(d.lines[r])))
    if rnd.random() < 0.4 or op in ("sel_del", "case"):
        d.anchor = d.cursor
        r = rnd.choice(rows)
        d.set_cursor(r, rnd.randint(0, len(d.lines[r])))
        if rnd.random() < 0.2:
            d.anchor_x, d.colsel = d.anchor[1], True
            d.want_x = d.cur_x()
    {"type": lambda: d.type_char(rnd.choice("xyz")), "space": lambda: d.type_char(" "),
     "enter": d.newline, "back": d.backspace, "del": d.delete, "line": d.delete_line,
     "sel_del": d.delete, "indent": lambda: d.indent(1), "unindent": lambda: d.indent(-1),
     "case": lambda: d.change_case(rnd.choice(["upper", "lower", "title", "swap"])),
     "replace": lambda: d.replace_all(d.make_pattern("a"), "ab"), "strip": d.strip_trailing,
     "dup": d.duplicate, "wordl": d.delete_word_left, "wordr": d.delete_word_right,
     "eol": d.delete_to_eol, "paste_col_free": lambda: d.insert_text("p\nq\n"),
     "align": lambda: d.align("center")}[op]()


@pytest.mark.parametrize("seed", range(60))
def test_random_edits_never_touch_filtered_out_lines(seed):
    rnd = random.Random(seed)
    text = "\n".join("%s%d a%s" % (rnd.choice(["keep", "HIDE"]), i, " " * rnd.randint(0, 2))
                     for i in range(rnd.randint(2, 30))) + "\nkeep a"
    d = doc(text)
    only(d, "keep")
    hidden = [s for s in d.lines if s.startswith("HIDE")]
    for _i in range(40):
        act(d, rnd, rnd.choice(OPS))
        assert len(d.hidden) == len(d.lines)
        now = [s for r, s in enumerate(d.lines) if d.hidden[r]]
        assert now == hidden
        if len(shown(d)) == 0:
            break
        assert not d.hidden[d.r]
    while d.undo():
        assert len(d.hidden) == len(d.lines)
    assert d.buf.text() == text


# ---------------------------------------------------------------- folding
def test_fold_and_open_a_markdown_section():
    d = doc(MD, "markdown")
    d.set_cursor(4, 1)                      # inside "One"
    assert d.toggle_fold() == "folded"
    assert d.cursor == (2, 0)
    assert "a" not in shown(d) and "## Two" in shown(d)
    d.move_vert(1)
    assert d.line() == "## Two"
    d.move_vert(-1)
    assert d.toggle_fold() == "unfolded"
    assert d.hidden is None


def test_nested_sections_stay_folded_inside():
    d = doc(MD, "markdown")
    for r in (7, 5, 0):
        d.set_cursor(r, 0)
        d.toggle_fold()
    assert shown(d) == ["# Title", "# End", "e"]
    d.set_cursor(0, 0)
    d.toggle_fold()
    assert shown(d) == ["# Title", "intro", "## One", "a", "b", "## Two", "# End", "e"]
    d.set_cursor(8, 0)                      # a jump into a folded section opens it
    d.reveal()
    assert "d" in shown(d) and d.hidden is None


def test_fold_all_and_a_title_over_everything():
    d = doc(MD, "markdown")
    assert d.fold_all() == 5
    assert shown(d) == ["# Title", "# End"]
    d = doc("# Book\n## One\na\n## Two\nb", "markdown")
    d.fold_all()
    assert shown(d) == ["# Book", "## One", "## Two"]


def test_folded_section_moves_copies_and_deletes_as_one_line():
    d = doc(MD, "markdown")
    d.set_cursor(2, 0)
    d.toggle_fold()
    d.set_cursor(5, 0)
    d.toggle_fold()
    d.move_lines(-1)
    assert shown(d) == ["# Title", "intro", "## Two", "## One", "# End", "e"]
    assert d.lines[2:9] == ["## Two", "c", "### Deep", "d", "## One", "a", "b"]
    d.move_lines(1)
    assert d.buf.text() == MD
    d.set_cursor(2, 0)
    d.duplicate()
    assert shown(d).count("## One") == 2 and "a" not in shown(d)
    d.set_cursor(2, 0)
    d.delete_line()
    assert d.buf.text() == MD
    while d.undo():
        d.reveal()
    assert d.buf.text() == MD


def test_enter_after_a_folded_heading_opens_it():
    d = doc(MD, "markdown")
    d.set_cursor(2, 0)
    d.toggle_fold()
    d.move_end()
    d.newline()
    assert d.hidden is None or not any(d.hidden)
    assert d.lines[2:5] == ["## One", "", "a"]


@pytest.mark.parametrize("seed", range(60))
def test_random_edits_with_folds(seed):
    rnd = random.Random(seed)
    text = "\n".join(rnd.choice(["# H", "## h", "### x", "text a", "  b  ", ""]) + str(i)
                     for i in range(rnd.randint(3, 30)))
    d = doc(text, "markdown")
    moves = OPS + ["fold", "all", "up", "down", "undo", "redo"]
    for _i in range(60):
        op = rnd.choice(moves)
        if op in OPS:
            act(d, rnd, op)
        else:
            d.clear_sel()
            {"fold": d.toggle_fold, "all": d.fold_all, "up": lambda: d.move_lines(-1),
             "down": lambda: d.move_lines(1), "undo": d.undo, "redo": d.redo}[op]()
        d.reveal()
        if d.hidden is not None:
            assert len(d.hidden) == len(d.lines)
            assert not d.hidden[d.r] and not d.hidden[0]
            steps = [b - a for a, b in zip(d.hidden, d.hidden[1:])]
            assert all(s <= 1 for s in steps) or op == "all" or max(d.hidden) < lineview.MAX_DEPTH
    while d.undo():
        pass
    assert d.buf.text() == text


def test_sections_of_prose_and_code():
    prose = "Preface text.\n\nГлава 1\n\nт\n\nГЛАВА 2. Дорога\n\nт\n\n1. milk\n2. eggs\n"
    assert [a for a, _b in outline.sections(prose.split("\n"))] == [2, 6]
    # a shopping list is not headings
    assert outline.headings("1. milk\n2. eggs\n3. tea".split("\n"), None) == []
    code = "def f(x):\n    if x:\n        return 1\n\n    return 2\n\ndef g():\n    pass".split("\n")
    assert outline.sections(code, "python") == [(0, 4), (1, 2), (6, 7)]
    assert outline.section_at(code, 2, "python") == (1, 2)
    assert outline.section_at(code, 4, "python") == (0, 4)
    fenced = "# A\n```\n# not a heading\n```\n# B\nx".split("\n")
    assert outline.headings(fenced, "markdown") == [(0, 1), (4, 1)]


@pytest.mark.parametrize("seed", range(20))
def test_section_at_agrees_with_all_sections(seed):
    rnd = random.Random(seed)
    lines = [" " * rnd.choice([0, 0, 2, 4, 8]) + rnd.choice(["", "x", "y z"]) for _i in range(40)]
    secs = outline.sections(lines, "python")
    for r in range(len(lines)):
        if lines[r].strip():
            inside = [s for s in secs if s[0] <= r <= s[1]]
            assert outline.section_at(lines, r, "python") == (max(inside) if inside else None)


# ---------------------------------------------------------------- deleted text
def test_deleted_text_is_kept_without_undoing_later_edits():
    d = doc("one\ntwo\nthree")
    d.s.trash = t = Trash()
    d.set_cursor(1, 0)
    d.delete_line()
    d.insert_text("later ")
    d.anchor = (0, 0)
    d.set_cursor(0, 2)
    d.delete()
    assert [e[:2] for e in t.items] == [("on", "block"), ("two", "lines")]
    assert Trash.label(t.items[1])[1:] == ("two", 1)
    assert d.lines == ["e", "later three"]
    d.set_cursor(0, 0)
    d.set_cursor(0, 1)
    d.anchor = (0, 0)
    d.delete_sel(trash=False)
    assert len(t.items) == 2


def test_trash_is_limited_and_skips_blanks():
    t = Trash()
    t.add("  \n ", "lines", "a:1")
    assert not t.items
    for i in range(150):
        t.add("line %d" % i, "lines", "a:1")
    t.add("line 149", "lines", "a:2")
    assert len(t.items) == 100 and t.items[0][2] == "a:2"
    for i in range(3):
        t.add(str(i) * 4000000, "block", "a:1")
    assert len(t.items) == 1


# ---------------------------------------------------------------- comparing
def rebuild(rows, a, b):
    assert [r[1] for r in rows if r[1] is not None] == list(range(len(a)))
    assert [r[2] for r in rows if r[2] is not None] == list(range(len(b)))
    assert all(a[i] == b[j] for k, i, j in rows if k == compare.SAME)


@pytest.mark.parametrize("small", [compare.SMALL, 4])
@pytest.mark.parametrize("seed", range(40))
def test_comparison_is_complete(seed, small, monkeypatch):
    monkeypatch.setattr(compare, "SMALL", small)
    rnd = random.Random(seed)
    a = [rnd.choice(string.ascii_lowercase) * rnd.randint(0, 3) for _i in range(rnd.randint(1, 40))]
    b = [s for s in a if rnd.random() > 0.2]
    for _i in range(rnd.randint(0, 8)):
        b.insert(rnd.randint(0, len(b)), rnd.choice(["new", "", "aa"]))
    rows, starts = compare.compare(a, b)
    rebuild(rows, a, b)
    assert bool(starts) == (a != b)
    assert all(rows[s][0] != compare.SAME for s in starts)


def test_similar_lines_stand_opposite_each_other():
    a = ["same", "the quick brown fox", "end"]
    b = ["same", "inserted before", "the quick red fox", "end"]
    rows, starts = compare.compare(a, b)
    assert (compare.CHANGED, 1, 2) in rows and (compare.RIGHT, None, 1) in rows
    assert starts == [1]
    assert compare.inline(a[1], b[2]) == ([(10, 15)], [(10, 13)])


# ---------------------------------------------------------------- calculator window
def pressed(keys, expr=""):
    c = calcpad.Calculator(expr)
    for k in keys:
        c.press(k)
    return c


@pytest.mark.parametrize("keys,answer", [
    ("12*3+4=", "40"), ("12*3=+1=", "37"), ("12*3=5=", "5"), ("7±", "-7"), ("7±±", "7"),
    ("5-3±=", "8"), ("5-3±±=", "2"), ("2,5*2=", "5"), ("1,5+.5=", "2"), ("0.1+0.2=", "0.3"),
    ("99←/3=", "3"), ("5C8=", "8"), ("sqrt(9)=", "3"), ("6/3=±=", "-2"),
])
def test_calculator_keys(keys, answer):
    assert pressed(keys).result() == answer


def test_calculator_incomplete_expression():
    c = pressed("5+")
    assert c.result() is None and not c.press("=") and not c.done
    assert pressed("5/0").result() is None


# ---------------------------------------------------------------- switching off
def test_features_can_be_switched_off():
    from ded.app import App, FEATURES
    app = App.__new__(App)
    app.cfg = dict(config.DEFAULTS, journal=True)      # the journal is off by default
    cmds = {c for _k, _l, cs in FEATURES for c in cs}

    def in_menus():
        items = [it for _t, its in app._build_menus() for it in its]
        assert items
        return cmds & {it[2] for it in items if it}
    assert in_menus() == cmds
    for key, _label, _cmds in FEATURES:
        assert key in config.DEFAULTS
        app.cfg[key] = False
    assert in_menus() == set()
    for _title, items in app._build_menus():
        assert items[0] is not None and items[-1] is not None
        assert all(x is not None or y is not None for x, y in zip(items, items[1:]))
