import ast
import pathlib

import pytest

from ded import i18n
from ded.app import App, MENU_ALT
from ded.ui import parse_hot

SRC = pathlib.Path(__file__).resolve().parent.parent / "ded"


def _literals():
    found = set()
    for f in SRC.glob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in ("_", "N_") and node.args
                    and isinstance(node.args[0], ast.Constant)):
                found.add(node.args[0].value)
    return found


@pytest.mark.parametrize("lang", ["ru", "fr"])
def test_all_strings_translated(lang):
    table = i18n._TABLES[lang]
    missing = sorted(s for s in _literals() if s not in table)
    assert not missing


@pytest.mark.parametrize("lang", ["en", "ru", "fr"])
def test_menu_hotkeys_unique(lang):
    i18n.set_language(lang)
    try:
        app = App.__new__(App)
        menus = App._build_menus(app)
        tops = [parse_hot(t)[0][parse_hot(t)[1]].lower() for t, _x in menus]
        assert len(set(tops)) == len(tops), tops
        assert len(menus) == len(MENU_ALT)
        for title, items in menus:
            hots = []
            for it in items:
                if it is None:
                    continue
                text, hi = parse_hot(it[0])
                assert hi >= 0, it[0]
                hots.append(text[hi].lower())
            dup = {h for h in hots if hots.count(h) > 1}
            assert not dup, (lang, title, dup)
    finally:
        i18n.set_language("en")
