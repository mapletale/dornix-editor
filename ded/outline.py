"""Sections of a text for folding.

Markdown and prose are divided by headings, code and outlines by indentation.
"""

import re

_MD = re.compile(r" {0,3}(#{1,6})(?:\s|$)")
_FENCE = re.compile(r" {0,3}(```|~~~)")
_NUMBER = r"(?:\d{1,3}|[IVXLC]{1,7})\b"
_VOLUME = re.compile(r"(?:книга|том|часть|book|volume|part|livre|tome|partie)\s+(?:%s.*|\w+)$" % _NUMBER, re.I)
_CHAPTER = re.compile(
    r"(?:(?:глава|раздел|chapter|section|chapitre)\s+(?:%s.*|\w+)"
    r"|(?:пролог|эпилог|предисловие|послесловие|введение|заключение|prologue|epilogue|preface|"
    r"foreword|introduction|afterword|conclusion|épilogue|préface)\W*)$" % _NUMBER, re.I)
_NUMBERED = re.compile(r"(\d{1,3}(?:\.\d{1,3})*)\.?\s+[^\W\d_].*$")
_ROMAN = re.compile(r"[IVXLC]{1,7}\.?$")
LONGEST = 70            # a heading fits on one line


def _prose_level(line, alone):
    """alone: an empty line follows. A number starts a heading only then, not in a list."""
    s = line.strip()
    if not s or len(s) > LONGEST or s[-1] in ",;":
        return 0
    if _VOLUME.match(s):
        return 1
    if _CHAPTER.match(s):
        return 2
    if alone and _ROMAN.match(s):
        return 3
    m = _NUMBERED.match(s) if alone else None
    if m:
        return 2 + m.group(1).count(".")
    if s.isupper() and sum(map(str.isalpha, s)) >= 3:
        return 2
    return 0


def headings(lines, lang):
    """[(line, level)] of a Markdown or plain text."""
    out = []
    fence = None
    blank = True            # headings of a plain text stand after an empty line
    prose = lang is None
    for r, line in enumerate(lines):
        if not line or line.isspace():
            blank = True
            continue
        if "#" in line or "`" in line or "~" in line:
            m = _FENCE.match(line)
            if m and fence in (None, m.group(1)):
                fence = None if fence else m.group(1)
            elif not fence:
                m = _MD.match(line)
                if m:
                    out.append((r, len(m.group(1))))
                    blank = False
                    continue
        if prose and blank and not fence and len(line) < 200:
            level = _prose_level(line, r + 1 < len(lines) and not lines[r + 1].strip())
            if level:
                out.append((r, level))
        blank = False
    return out


def _by_headings(heads, n):
    out = []
    open_ = []
    for r, level in heads:
        while open_ and open_[-1][1] >= level:
            out.append((open_.pop()[0], r - 1))
        open_.append((r, level))
    while open_:
        out.append((open_.pop()[0], n - 1))
    return [(a, b) for a, b in out if b > a]


def _indent(line, tab):
    body = line.lstrip()
    if not body:
        return -1
    ws = line[:len(line) - len(body)]
    return len(ws.expandtabs(tab)) if "\t" in ws else len(ws)


def _by_indent(lines, tab):
    out = []
    open_ = []
    last = -1               # last line that is not empty
    for r, line in enumerate(lines):
        x = _indent(line, tab)
        if x < 0:
            continue
        while open_ and open_[-1][1] >= x:
            start = open_.pop()[0]
            if last > start:
                out.append((start, last))
        open_.append((r, x))
        last = r
    for start, _x in open_:
        if last > start:
            out.append((start, last))
    return out


def _has_headings(lang):
    return lang in (None, "markdown")


def sections(lines, lang=None, tab=4):
    """All sections as (heading line, last line), also those inside other sections."""
    heads = headings(lines, lang) if _has_headings(lang) else []
    return sorted(_by_headings(heads, len(lines)) if heads else _by_indent(lines, tab))


def section_at(lines, r, lang=None, tab=4):
    """The innermost section with line r in it, or None."""
    heads = headings(lines, lang) if _has_headings(lang) else []
    if heads:
        best = None
        for a, b in _by_headings(heads, len(lines)):
            if a <= r <= b and (best is None or a > best[0]):
                best = (a, b)
        return best
    while r > 0 and _indent(lines[r], tab) < 0:
        r -= 1
    x = _indent(lines[r], tab)
    if x < 0:
        return None
    sec = _indent_section(lines, r, x, tab)
    while sec is None:
        r -= 1
        while r >= 0 and not 0 <= _indent(lines[r], tab) < x:
            r -= 1
        if r < 0:
            return None
        x = _indent(lines[r], tab)
        sec = _indent_section(lines, r, x, tab)
    return sec


def _indent_section(lines, r, x, tab):
    last = r
    for i in range(r + 1, len(lines)):
        y = _indent(lines[i], tab)
        if y < 0:
            continue
        if y <= x:
            break
        last = i
    return (r, last) if last > r else None


def fold_rows(secs, n):
    """Bytes for lineview.Folds with every section folded."""
    step = {}
    for a, b in secs:
        step[a + 1] = step.get(a + 1, 0) + 1
        step[b + 1] = step.get(b + 1, 0) - 1
    rows = bytearray()
    depth = 0
    for at in sorted(step):
        rows += bytes([min(depth, 200)]) * (at - len(rows))
        depth += step[at]
    rows += bytes(n - len(rows))
    return rows[:n]
