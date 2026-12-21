"""Version 0.4 features: AutoCorrect, calculator, edit spots, hex view."""

from decimal import Decimal

import pytest

from ded import calc, hexview
from ded.autocorrect import AutoCorrect, load_user_table
from ded.document import Document


def typed(text, lang="en", doc=None):
    """Type text character by character, as the editor does."""
    d = doc or Document()
    ac = AutoCorrect(lang)
    for ch in text:
        if ch == "\n":
            ac.fix_word(d, d.c)
            d.newline()
            continue
        ch = ac.capitalize(d, ch)
        d.type_char(ch)
        ac.after_type(d, ch)
    return d


def text(d):
    return d.buf.text()


def test_dash_and_quotes_english():
    d = typed('she said "yes" -- and left - quickly')
    assert text(d) == "She said “yes” — and left — quickly"


def test_guillemets_in_russian_text():
    d = typed('он сказал "да" и ушёл')
    assert text(d) == "Он сказал «да» и ушёл"


def test_apostrophe():
    assert text(typed("it's 'ok'")) == "It’s ‘ok’"


def test_typos_and_case():
    d = typed("teh cat. Teh dog. TEH END ")
    assert text(d) == "The cat. The dog. THE END "
    assert text(typed("вобщем сдесь ")) == "В общем здесь "
    assert text(typed("so i went ")) == "So I went "


def test_typo_fixed_on_enter():
    assert text(typed("hello teh\nnext")) == "Hello the\nnext"


def test_sentence_capitalization_rules():
    assert text(typed("one. two! three? four")) == "One. Two! Three? Four"
    # abbreviations and initials do not start a sentence
    assert text(typed("see e.g. this, т.е. так. a. b. Pushkin")) == "See e.g. this, т.е. так. A. b. Pushkin"
    # a paragraph continued on the next line: no capital
    assert text(typed("first line\ncontinues here")) == "First line\ncontinues here"
    # after an empty line: a new paragraph
    assert text(typed("end.\n\nnew para")) == "End.\n\nNew para"


def test_undo_reverts_only_the_correction():
    d = typed("teh ")
    assert text(d) == "The "
    d.undo()
    assert text(d) == "Teh "
    d = typed('"')
    assert text(d) == "“"
    d.undo()
    assert text(d) == '"'


def test_user_table(tmp_path):
    f = tmp_path / "ac.txt"
    f.write_text("# comment\nбрб=буду через минуту\nomw\ton my way\n", encoding="utf-8")
    tab = load_user_table(str(f))
    assert tab == {"брб": "буду через минуту", "omw": "on my way"}
    d = Document()
    ac = AutoCorrect("ru", tab)
    for ch in "брб ":
        d.type_char(ch)
        ac.after_type(d, ch)
    assert text(d) == "буду через минуту "


@pytest.mark.parametrize("expr,res", [
    ("2+2*2", "6"), ("(1+2)^3", "27"), ("10/4", "2.5"), ("1,5*2", "3"), ("2,5/2", "1,25"),
    ("1 000 * 3", "3000"), ("200 + 15%", "200.15"), ("sqrt(16)", "4"), ("2×3÷4", "1.5"),
    ("0.1+0.2", "0.3"), ("round(pi, 2)", "3.14"),
])
def test_calc(expr, res):
    v, comma = calc.evaluate(expr)
    assert calc.fmt(v, comma) == res


@pytest.mark.parametrize("bad", ["", "import os", "__import__('os')", "1/0", "9**99999", "x+1", "open('f')"])
def test_calc_rejects(bad):
    with pytest.raises(calc.CalcError):
        calc.evaluate(bad)


def test_eval_tail():
    assert calc.eval_tail("Итого: 12*3 + 4 =")[1] == 40
    assert calc.eval_tail("цена 2,5*4 =")[0] == "2,5*4"
    assert calc.eval_tail("просто текст =") is None


def test_numbers_and_sum():
    nums = calc.numbers("  12,50\n   7\n -1 234,5\nитого x2 abc 3.25")
    assert nums == [Decimal("12.50"), Decimal("7"), Decimal("-1234.5"), Decimal("3.25")]
    assert calc.dec_fmt(sum(nums), True) == "-1211,75"
    assert calc.dec_fmt(Decimal("1.10") + Decimal("2.20")) == "3.30"


def test_edit_spots_follow_lines():
    d = Document()
    d.insert_text("\n".join("line %d" % i for i in range(30)))
    d.buf.close_group()
    d.set_cursor(5, 0)
    d.type_char("A")
    d.buf.close_group()
    d.set_cursor(20, 0)
    d.type_char("B")
    d.buf.close_group()
    spots = [s[0] for s in d.buf.spots]
    assert spots[-2:] == [5, 20]
    # inserting lines above shifts the remembered spots
    d.set_cursor(0, 0)
    d.insert_text("x\ny\n")
    d.buf.close_group()
    assert [s[0] for s in d.buf.spots][-3:] == [7, 22, 2]


def test_hex_helpers(tmp_path):
    row = hexview.format_row(0x10, b"Hi\x00\xff", 8)
    assert row.startswith("00000010  48 69 00 FF")
    assert row.endswith("Hi..")
    assert hexview.parse_needle("DE AD") == b"\xde\xad"
    assert hexview.parse_needle("0xCAFE") == b"\xca\xfe"
    assert hexview.parse_needle("abc") == b"abc"
    assert hexview.parse_offset("0x20", 100) == 32
    assert hexview.parse_offset("1000", 100) == 99
    p = tmp_path / "b.bin"
    p.write_bytes(b"\x00" * 3_000_000 + b"NEEDLE")
    assert hexview.is_binary(str(p))
    src = hexview.Source(path=str(p))
    assert src.find(b"NEEDLE", 0) == 3_000_000
    src.close()


def test_completion_adapts_case():
    from ded.app import App
    from ded.document import Document
    app = App.__new__(App)
    d = Document()
    d.insert_text("Beautiful beauty BEAST\nbea")
    app.docs = [d]
    assert App._completions(app, d, "bea") == ["beauty", "beautiful", "beast"]
