"""Утилиты для работы с текстом: ширина символов, колонки, слова, перенос."""

import re
import unicodedata
from functools import lru_cache


@lru_cache(maxsize=65536)
def char_width(ch):
    """Ширина символа в ячейках терминала (без учёта табуляции)."""
    o = ord(ch)
    if o < 32 or o == 127:
        return 2  # показываем как ^X
    if o < 0x300:
        return 1
    if unicodedata.combining(ch):
        return 0
    cat = unicodedata.category(ch)
    if cat == "Cn":
        return 1    # неназначенный символ: старые версии Python считают по-разному
    if cat in ("Mn", "Me") or (cat == "Cf" and o != 0xAD):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def ctrl_repr(ch):
    return "^" + chr(ord(ch) ^ 0x40)


# символы, которые точно занимают одну ячейку: ASCII, латиница, кириллица, греческий,
# пунктуация, стрелки, математика, псевдографика
_NARROW_RE = re.compile("[\x20-\x7e\u00a0-\u02ff\u0370-\u0482\u048a-\u052f"
                        "\u1e00-\u1fbc\u2010-\u2027\u2030-\u205e\u20a0-\u20bf"
                        "\u2100-\u22ff\u2500-\u25fc]*")


_narrow_cache = {}


def _narrow_long(line):
    v = _narrow_cache.get(line)
    if v is None:
        v = _NARROW_RE.fullmatch(line) is not None
        _remember_narrow(line, v)
    return v


def _remember_narrow(line, v):
    if len(_narrow_cache) > 256:
        _narrow_cache.clear()
    _narrow_cache[line] = v


def note_edit(old, new, piece=""):
    """Правка длинной строки: если старая была «узкой» и вставлен узкий текст,
    новая тоже узкая - не перепроверяем миллионы символов на каждое нажатие."""
    if len(new) > 256 and _narrow_cache.get(old) and (
            not piece or piece.isascii() and piece.isprintable()
            or _NARROW_RE.fullmatch(piece) is not None):
        _remember_narrow(new, True)


def _simple(line):
    """Каждый символ строки занимает ровно одну ячейку (индекс == колонка)."""
    if line.isascii():
        return line.isprintable()
    if len(line) > 256:
        return _narrow_long(line)
    return _NARROW_RE.fullmatch(line) is not None


def col_to_x(line, col, tabw):
    """Индекс символа -> экранная колонка."""
    if _simple(line):
        return col
    x = 0
    for ch in line[:col]:
        if ch == "\t":
            x += tabw - (x % tabw)
        else:
            x += char_width(ch)
    return x


def x_to_col(line, x, tabw):
    """Экранная колонка -> индекс символа, покрывающего эту колонку."""
    if x <= 0:
        return 0
    if _simple(line):
        return min(x, len(line))
    cx = 0
    for i, ch in enumerate(line):
        w = tabw - (cx % tabw) if ch == "\t" else char_width(ch)
        if cx + w > x:
            # символ нулевой ширины прилипает к предыдущему
            return i
        cx += w
    return len(line)


def display_width(s, tabw=8):
    return col_to_x(s, len(s), tabw)


def cells(line, tabw, show_ws=False):
    """Итератор (индекс, x, ширина, текст для вывода, особый)."""
    x = 0
    for i, ch in enumerate(line):
        if ch == "\t":
            w = tabw - (x % tabw)
            txt = ("→" + " " * (w - 1)) if show_ws else " " * w
            yield i, x, w, txt, show_ws
        elif ch == " " and show_ws:
            w = 1
            yield i, x, 1, "·", True
        else:
            o = ord(ch)
            if o < 32 or o == 127:
                w = 2
                yield i, x, 2, ctrl_repr(ch), True
            else:
                w = char_width(ch)
                yield i, x, w, ch, False
        x += w


def cells_from(line, start, x0, tabw, show_ws=False):
    """Как cells(), но начиная с символа start, у которого экранная колонка x0."""
    x = x0
    for i in range(start, len(line)):
        ch = line[i]
        if ch == "\t":
            w = tabw - (x % tabw)
            yield i, x, w, (("→" + " " * (w - 1)) if show_ws else " " * w), show_ws
        elif ch == " " and show_ws:
            w = 1
            yield i, x, 1, "·", True
        else:
            o = ord(ch)
            if o < 32 or o == 127:
                w = 2
                yield i, x, 2, ctrl_repr(ch), True
            else:
                w = char_width(ch)
                yield i, x, w, ch, False
        x += w


@lru_cache(maxsize=8192)
def wrap_points(line, width, tabw):
    """Индексы начала экранных строк при переносе строки по ширине width (по словам)."""
    width = max(2, width)
    if len(line) <= width and _simple(line):
        return (0,)
    if len(line) > 50000 and _simple(line):
        # гигантская строка: режем ровно по ширине, по словам слишком долго
        return tuple(range(0, len(line), width))
    starts = [0]
    seg_start = 0
    seg_x = 0
    last_space = -1
    x = 0
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\t":
            w = tabw - (x % tabw)
        else:
            o = ord(ch)
            w = 2 if (o < 32 or o == 127) else char_width(ch)
        if x + w - seg_x > width and i > seg_start:
            new = last_space + 1 if last_space >= seg_start else i
            if new <= seg_start:
                new = i
            starts.append(new)
            seg_start = new
            seg_x = col_to_x(line, new, tabw)
            last_space = -1
            continue
        if ch in " \t":
            last_space = i
        x += w
        i += 1
    return tuple(starts)


def is_word(ch):
    return ch.isalnum() or ch == "_"


def word_left(line, col):
    i = col
    while i > 0 and not is_word(line[i - 1]):
        i -= 1
    while i > 0 and is_word(line[i - 1]):
        i -= 1
    return i


def word_right(line, col):
    n = len(line)
    i = col
    while i < n and is_word(line[i]):
        i += 1
    while i < n and not is_word(line[i]):
        i += 1
    return i


def word_bounds(line, col):
    """Границы слова под курсором (или пустой диапазон)."""
    n = len(line)
    s = e = min(col, n)
    if s < n and is_word(line[s]) or s > 0 and is_word(line[s - 1]):
        while s > 0 and is_word(line[s - 1]):
            s -= 1
        while e < n and is_word(line[e]):
            e += 1
    return s, e


def leading_ws(line):
    return line[: len(line) - len(line.lstrip(" \t"))]


def justify_words(words, width, indent=""):
    """Растянуть слова по ширине."""
    if len(words) < 2:
        return indent + " ".join(words)
    total = sum(display_width(w) for w in words) + display_width(indent)
    gaps = len(words) - 1
    spaces = width - total
    if spaces < gaps:
        return indent + " ".join(words)
    base, extra = divmod(spaces, gaps)
    out = [indent]
    for i, w in enumerate(words):
        out.append(w)
        if i < gaps:
            out.append(" " * (base + (1 if i < extra else 0)))
    return "".join(out)


def wrap_words(words, width, first_indent="", rest_indent="", justify=False):
    """Разбить слова на строки шириной не более width."""
    lines = []
    cur = []
    indent = first_indent
    cur_w = display_width(indent)
    for w in words:
        ww = display_width(w)
        need = ww if not cur else ww + 1
        if cur and cur_w + need > width:
            lines.append((indent, cur))
            indent = rest_indent
            cur = [w]
            cur_w = display_width(indent) + ww
        else:
            cur.append(w)
            cur_w += need
    if cur or not lines:
        lines.append((indent, cur))
    out = []
    for i, (ind, ws) in enumerate(lines):
        if justify and i < len(lines) - 1:
            out.append(justify_words(ws, width, ind))
        else:
            out.append(ind + " ".join(ws))
    return out


# Соответствие раскладок ЙЦУКЕН <-> QWERTY (по физическим клавишам)
_RU = "ёйцукенгшщзхъфывапролджэячсмитьбю.ЁЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮ,"
_EN = "`qwertyuiop[]asdfghjkl;'zxcvbnm,./~QWERTYUIOP{}ASDFGHJKL:\"ZXCVBNM<>?"
RU2EN = dict(zip(_RU, _EN))
EN2RU = dict(zip(_EN, _RU))


def to_latin(ch):
    return RU2EN.get(ch, ch)


def to_cyrillic(ch):
    return EN2RU.get(ch, ch)
