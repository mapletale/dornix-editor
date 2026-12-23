"""Text utilities: character width, columns, words, wrapping."""

import re
import unicodedata
from functools import lru_cache


@lru_cache(maxsize=65536)
def char_width(ch):
    """Width of a character in terminal cells (tabs not counted)."""
    o = ord(ch)
    if o < 32 or o == 127:
        return 2  # shown as ^X
    if o < 0x300:
        return 1    # also the control characters 80..9F, see special_glyph
    if unicodedata.combining(ch):
        return 0
    cat = unicodedata.category(ch)
    if cat == "Cn":
        return 1    # unassigned character: old Python versions disagree on its width
    if cat in ("Mn", "Me"):
        return 0
    if cat in ("Cf", "Zl", "Zp"):
        return 1    # invisible format character: always shown as a marker (see special_glyph)
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def ctrl_repr(ch):
    return "^" + chr(ord(ch) ^ 0x40)


# characters that surely take one cell: ASCII, Latin, Cyrillic, Greek,
# punctuation, arrows, math, line art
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
    """Edit of a long line: if the old one was "narrow" and narrow text was inserted,
    the new one is narrow too; no need to recheck millions of characters on every key."""
    if len(new) > 256 and _narrow_cache.get(old) and (
            not piece or piece.isascii() and piece.isprintable()
            or _NARROW_RE.fullmatch(piece) is not None):
        _remember_narrow(new, True)


def _simple(line):
    """Every character of the line takes exactly one cell (index == column)."""
    if line.isascii():
        return line.isprintable()
    if len(line) > 256:
        return _narrow_long(line)
    return _NARROW_RE.fullmatch(line) is not None


def col_to_x(line, col, tabw):
    """Character index -> screen column."""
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
    """Screen column -> index of the character covering that column."""
    if x <= 0:
        return 0
    if _simple(line):
        return min(x, len(line))
    cx = 0
    for i, ch in enumerate(line):
        w = tabw - (cx % tabw) if ch == "\t" else char_width(ch)
        if cx + w > x:
            # a zero-width character sticks to the previous one
            return i
        cx += w
    return len(line)


def display_width(s, tabw=8):
    return col_to_x(s, len(s), tabw)


def is_styled(ch):
    """A "styled" letter or digit from Mathematical Alphanumeric Symbols (U+1D400..U+1D7FF):
    𝗯𝗼𝗹𝗱, 𝘪𝘵𝘢𝘭𝘪𝘤, 𝒮𝒸𝓇𝒾𝓅𝓉 ... Chat apps and social networks use them as fake bold text.
    Most terminal fonts lack them, so the terminal borrows a glyph of another width
    from a fallback font and the letters overlap."""
    return "\U0001d400" <= ch <= "\U0001d7ff"


def plain_letter(ch):
    """The ordinary letter or digit behind a styled one (𝗔 -> A), or ch itself."""
    p = unicodedata.normalize("NFKC", ch)
    return p if len(p) == 1 else ch


@lru_cache(maxsize=4096)
def special_glyph(ch, show_ws):
    """How to draw an invisible non-ASCII character, or None to draw it as it is.

    Zero-width and direction-control characters (ZWSP, ZWJ, LRM/RLM, BOM, word joiner,
    soft hyphen, line/paragraph separators) are always drawn as a marker so they can be
    seen and deleted. With show_ws, unusual spaces (no-break space, thin space, ideographic
    space ...) are drawn as a degree sign, like Word does in its "show all" mode.
    """
    if is_styled(ch):
        return plain_letter(ch)
    cat = unicodedata.category(ch)
    if cat in ("Cc", "Cf", "Zl", "Zp"):     # Cc: a terminal could take U+009B for a command
        return "-" if ch == "\u00ad" else "\u2666"
    if show_ws and cat == "Zs":
        return "\u00b0" + " " * (char_width(ch) - 1)
    return None


def _cell(x, ch, tabw, show_ws):
    if ch == "\t":
        w = tabw - (x % tabw)
        return w, (("\u2192" + " " * (w - 1)) if show_ws else " " * w), show_ws
    if ch == " ":
        return 1, ("\u00b7" if show_ws else " "), show_ws
    o = ord(ch)
    if o < 32 or o == 127:
        return 2, ctrl_repr(ch), True
    w = char_width(ch)
    if o >= 0x80:
        g = special_glyph(ch, show_ws)
        if g is not None:
            return w, g, ("emph" if is_styled(ch) else True)
    return w, ch, False


def cells(line, tabw, show_ws=False):
    """Iterator of (index, x, width, text to draw, special)."""
    return cells_from(line, 0, 0, tabw, show_ws)


def cells_from(line, start, x0, tabw, show_ws=False):
    """Like cells(), but starting at character start whose screen column is x0."""
    x = x0
    for i in range(start, len(line)):
        ch = line[i]
        if " " < ch < "\x7f":
            yield i, x, 1, ch, False
            x += 1
            continue
        w, txt, special = _cell(x, ch, tabw, show_ws)
        yield i, x, w, txt, special
        x += w


@lru_cache(maxsize=8192)
def wrap_points(line, width, tabw):
    """Indexes where screen rows start when the line is wrapped at width (by words)."""
    width = max(2, width)
    if len(line) <= width and _simple(line):
        return (0,)
    if len(line) > 50000 and _simple(line):
        # huge line: cut exactly at the width, wrapping by words is too slow
        return tuple(range(0, len(line), width))
    starts = [0]
    seg_start = 0
    seg_x = 0
    last_space = -1
    space_x = 0             # column right after that space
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
            seg_x = x if new == i else space_x
            last_space = -1
            continue
        x += w
        if ch in " \t":
            last_space, space_x = i, x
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
    """Bounds of the word under the cursor (or an empty range)."""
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
    """Stretch words to the width."""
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
    """Split words into lines no wider than width."""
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


# JCUKEN <-> QWERTY layout mapping (by physical keys)
_RU = "ёйцукенгшщзхъфывапролджэячсмитьбю.ЁЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮ,"
_EN = "`qwertyuiop[]asdfghjkl;'zxcvbnm,./~QWERTYUIOP{}ASDFGHJKL:\"ZXCVBNM<>?"
RU2EN = dict(zip(_RU, _EN))
EN2RU = dict(zip(_EN, _RU))


def to_latin(ch):
    return RU2EN.get(ch, ch)


def to_cyrillic(ch):
    return EN2RU.get(ch, ch)


def latin_key(k):
    """A letter key in the Cyrillic layout as the Latin letter on the same key; "." is "/" there.
    For screens where letters are commands."""
    if isinstance(k, str) and len(k) == 1 and (k == "." or not k.isascii()):
        return to_latin(k)
    return k
