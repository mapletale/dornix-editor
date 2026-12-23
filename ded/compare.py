"""Comparing two texts side by side: finding the differences and the screen for them."""

import bisect
import curses
import re
from difflib import SequenceMatcher

from .i18n import _
from .keys import BUTTON5, read_mouse
from .textutil import cells_from, col_to_x, display_width, wrap_points
from .ui import clip_left, hot_match

SAME, CHANGED, LEFT, RIGHT = "=", "|", "<", ">"
SMALL = 4000000         # lines x lines that difflib may compare exactly
PAIRING = 2500          # the same for matching similar lines inside one changed part
PAIRING_CHARS = 1000000
_TOKEN = re.compile(r"\w+|\s+|.", re.S)


def _blocks(a, b, a0, a1, b0, b1):
    """Equal runs (i, j, length) of a[a0:a1] and b[b0:b1], in order.

    Lines that occur once in both texts are matched first and cut the work into small
    pieces, so long texts with few differences take no longer than reading them."""
    out = []
    todo = [(a0, a1, b0, b1)]
    while todo:
        a0, a1, b0, b1 = todo.pop()
        if a1 is None:                      # a run that was already found
            out.append((a0, b0, b1))
            continue
        i, j = a0, b0
        while i < a1 and j < b1 and a[i] == b[j]:
            i += 1
            j += 1
        if i > a0:
            out.append((a0, b0, i - a0))
        n = 0
        while a1 - n > i and b1 - n > j and a[a1 - n - 1] == b[b1 - n - 1]:
            n += 1
        if n:
            todo.append((a1 - n, None, b1 - n, n))
            a1, b1 = a1 - n, b1 - n
        if i >= a1 or j >= b1:
            continue
        anchors = [] if (a1 - i) * (b1 - j) <= SMALL else _anchors(a, b, i, a1, j, b1)
        if not anchors:
            exact = (a1 - i) * (b1 - j) <= SMALL
            m = SequenceMatcher(None, a[i:a1], b[j:b1], autojunk=not exact)
            out.extend((i + x, j + y, k) for x, y, k in m.get_matching_blocks() if k)
            continue
        parts = []
        for x, y in anchors + [(a1, b1)]:
            parts.append((i, x, j, y))
            i, j = x, y
        todo.extend(reversed(parts))
    return out


def _anchors(a, b, a0, a1, b0, b1):
    """Pairs of lines that occur exactly once on both sides, the longest chain that
    keeps the order in both."""
    def once(lines, lo, hi):
        seen = {}
        for i in range(lo, hi):
            seen[lines[i]] = -1 if lines[i] in seen else i
        return seen

    left, right = once(a, a0, a1), once(b, b0, b1)
    pairs = [(i, right[s]) for s, i in left.items() if i >= 0 and right.get(s, -1) >= 0]
    pairs.sort()
    tails, ends, back = [], [], []
    for k, (_i, j) in enumerate(pairs):
        at = bisect.bisect_left(tails, j)
        tails[at:at + 1] = [j]
        ends[at:at + 1] = [k]
        back.append(ends[at - 1] if at else -1)
    out = []
    k = ends[-1] if ends else -1
    while k >= 0:
        out.append(pairs[k])
        k = back[k]
    return out[::-1]


def _similar(x, y):
    x, y = x.strip(), y.strip()
    if x == y:
        return 1.0
    if not x or not y:
        return 0.0
    if len(x) + len(y) > 400:       # a paragraph: by words
        x, y = x.split(), y.split()
        if len(x) + len(y) > 2000:
            return 0.0
    m = SequenceMatcher(None, x, y, autojunk=False)
    if m.real_quick_ratio() < 0.5 or m.quick_ratio() < 0.5:
        return 0.0
    r = m.ratio()
    return r if r >= 0.5 else 0.0


def _pair(a, b, a0, a1, b0, b1):
    """Rows for a changed part: similar lines stand opposite each other."""
    n, m = a1 - a0, b1 - b0
    if not n or not m:
        return [(LEFT, i, None) for i in range(a0, a1)] + [(RIGHT, None, j) for j in range(b0, b1)]
    chars = n * sum(map(len, b[b0:b1])) + m * sum(map(len, a[a0:a1]))
    if n * m > PAIRING or chars > PAIRING_CHARS or n == m == 1:
        k = min(n, m)
        return ([(CHANGED, a0 + i, b0 + i) for i in range(k)]
                + [(LEFT, i, None) for i in range(a0 + k, a1)]
                + [(RIGHT, None, j) for j in range(b0 + k, b1)])
    sim = [[_similar(a[a0 + i], b[b0 + j]) for j in range(m)] for i in range(n)]
    best = [[0.0] * (m + 1) for _i in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1],
                             sim[i][j] + best[i + 1][j + 1] if sim[i][j] else 0.0)
    out = []
    i = j = 0
    while i < n and j < m:
        if sim[i][j] and best[i][j] == sim[i][j] + best[i + 1][j + 1]:
            out.append((CHANGED, a0 + i, b0 + j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            out.append((LEFT, a0 + i, None))
            i += 1
        else:
            out.append((RIGHT, None, b0 + j))
            j += 1
    out += [(LEFT, a0 + k, None) for k in range(i, n)]
    out += [(RIGHT, None, b0 + k) for k in range(j, m)]
    return out


def compare(a, b):
    """(rows, starts): rows (kind, line of a, line of b) and where each difference begins."""
    rows, starts = [], []
    i = j = 0
    for x, y, k in _blocks(a, b, 0, len(a), 0, len(b)) + [(len(a), len(b), 0)]:
        if x > i or y > j:
            starts.append(len(rows))
            rows += _pair(a, b, i, x, j, y)
        rows += [(SAME, x + n, y + n) for n in range(k)]
        i, j = x + k, y + k
    # runs that touch are one difference, not two
    starts = [s for s in starts if s == 0 or rows[s - 1][0] == SAME]
    return rows, starts


def inline(x, y):
    """What changed inside two similar lines: ([(start, end)] of x, the same of y)."""
    tx, ty = _TOKEN.findall(x), _TOKEN.findall(y)
    if len(tx) > 500 or len(ty) > 500:
        return [(0, len(x))], [(0, len(y))]
    m = SequenceMatcher(None, tx, ty, autojunk=False)
    out = ([], [])
    pos = [0, 0]
    for op, i1, i2, j1, j2 in m.get_opcodes():
        for side, part in ((0, tx[i1:i2]), (1, ty[j1:j2])):
            n = sum(map(len, part))
            if op != "equal" and n:
                out[side].append((pos[side], pos[side] + n))
            pos[side] += n
    return out


class CompareView:
    """Two texts side by side. Read only; Enter goes to the line in the editor."""

    def __init__(self, ui, names, texts, tab_width):
        self.ui = ui
        self.names = names
        self.texts = texts
        self.tab = tab_width
        self.rows, self.starts = compare(*texts)
        self.pos = (0, 0)       # first row on the screen: (row, part of a wrapped row)
        self.cur = 0            # number of the current difference
        self.side = 0
        self.spans = {}
        self.lw = 1
        self.body = 1

    def run(self):
        """Return (side, line number) to go to, or None."""
        ui = self.ui
        self._measure()
        self._show(0)
        ui.overlay, before = self._draw, ui.overlay
        try:
            while True:
                self._draw()
                ui.refresh()
                k = ui.read_key()
                if k in ("Esc", "F10") or hot_match(k, "q"):
                    return None
                if k == "Enter":
                    return self.side, self._line()
                if k == "Tab" or k == "S-Tab":
                    self.side = 1 - self.side
                elif k in ("Right", " ", "S-F7", "C-Down") or hot_match(k, "n"):
                    self._show(self.cur + 1)
                elif k in ("Left", "M-F7", "C-Up") or hot_match(k, "p"):
                    self._show(self.cur - 1)
                elif k == "Up":
                    self._scroll(-1)
                elif k == "Down":
                    self._scroll(1)
                elif k == "PgUp":
                    self._scroll(1 - self.body)
                elif k == "PgDn":
                    self._scroll(self.body - 1)
                elif k in ("Home", "C-Home"):
                    self.pos = (0, 0)
                    self._follow()
                elif k in ("End", "C-End"):
                    self.pos = (len(self.rows) - 1, 0)
                    self._scroll(1 - self.body)
                elif k == "Mouse":
                    try:
                        _id, mx, _my, _z, bs = read_mouse()
                    except curses.error:
                        continue
                    if bs & curses.BUTTON4_PRESSED:
                        self._scroll(-3)
                    elif bs & BUTTON5:
                        self._scroll(3)
                    elif bs & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED):
                        self.side = int(mx > ui.size()[1] // 2)
        finally:
            ui.overlay = before

    # ---------------------------------------------------------- position
    def _measure(self):
        H, W = self.ui.size()
        self.gw = len(str(max(map(len, self.texts)))) + 1
        if W < 50:
            self.gw = 0
        self.lw = max(4, (W - 3) // 2 - self.gw)
        self.body = max(1, H - 2)

    def _wrap(self, side, row):
        n = self.rows[row][1 + side]
        return (0,) if n is None else wrap_points(self.texts[side][n], self.lw, self.tab)

    def _height(self, row):
        return max(len(self._wrap(0, row)), len(self._wrap(1, row)))

    def _step(self, pos, n):
        """The position n screen lines away."""
        r, sub = pos
        while n < 0 and (r or sub):
            if sub:
                sub -= 1
            else:
                r -= 1
                sub = self._height(r) - 1
            n += 1
        while n > 0:
            if sub + 1 < self._height(r):
                sub += 1
            elif r + 1 < len(self.rows):
                r, sub = r + 1, 0
            else:
                break
            n -= 1
        return r, sub

    def _scroll(self, n):
        last = self._step((len(self.rows) - 1, self._height(len(self.rows) - 1) - 1), 1 - self.body)
        self.pos = min(self._step(self.pos, n), max(last, (0, 0)))
        self._follow()

    def _follow(self):
        """The current difference is the first one on the screen, if there is any there."""
        i = bisect.bisect_left(self.starts, self.pos[0])
        if i < len(self.starts) and self.starts[i] <= self._step(self.pos, self.body - 1)[0]:
            self.cur = i

    def _show(self, i):
        self.cur = max(0, min(i, len(self.starts) - 1))
        self.pos = self._step((self.starts[self.cur], 0), -min(3, self.body // 3))

    def _line(self):
        """Line number in the active text at the current difference, or at the top of the
        screen if the difference is not visible."""
        first, last = self.pos[0], self._step(self.pos, self.body - 1)[0]
        r = self.starts[self.cur]
        if not first <= r <= last:
            r = first
        for k in range(r, len(self.rows)):
            if self.rows[k][1 + self.side] is not None:
                return self.rows[k][1 + self.side]
        return len(self.texts[self.side]) - 1

    # ---------------------------------------------------------- drawing
    def _draw(self):
        ui, pal = self.ui, self.ui.pal
        H, W = ui.size()
        self._measure()
        self.pos = (min(self.pos[0], len(self.rows) - 1), 0) if \
            self.pos[1] >= self._height(self.pos[0]) else self.pos
        half = self.gw + self.lw
        ui.fill(0, 0, W, pal["menu"])
        for side, x in ((0, 0), (1, half + 3)):
            attr = pal["menu_sel"] if side == self.side else pal["menu"]
            ui.fill(0, x, half, attr)
            ui.put(0, x + 1, clip_left(self.names[side], half - 2), attr, half - 1)
        first = self.starts[self.cur]
        last = first
        while last + 1 < len(self.rows) and self.rows[last + 1][0] != SAME:
            last += 1
        r, sub = self.pos
        y = 1
        while y <= self.body:
            if r >= len(self.rows):
                ui.fill(y, 0, W, pal["text"])
                y += 1
                continue
            for k in range(sub, self._height(r)):
                if y > self.body:
                    break
                ui.fill(y, 0, W, pal["text"])
                self._draw_half(y, 0, 0, r, k)
                self._draw_half(y, half + 3, 1, r, k)
                kind = self.rows[r][0]
                ui.put(y, half, " %s " % ("│" if kind == SAME else kind),
                       pal["linenum"] if kind == SAME else
                       pal["status_acc"] if first <= r <= last else pal["status_hi"])
                y += 1
            r, sub = r + 1, 0
        ui.fill(H - 1, 0, W, pal["status"])
        info = _(" Difference %d of %d ") % (self.cur + 1, len(self.starts))
        n = ui.put(H - 1, 0, info, pal["status_acc"])
        hint = _("Right/Left - next/previous   Tab - side   Enter - edit here   Esc - close")
        if display_width(hint) > W - n - 2:
            hint = _("←→ go   Tab side   Enter edit   Esc close")
        ui.put(H - 1, n + 1, hint, pal["status"], W - n - 2)

    def _changes(self, side, row):
        if row not in self.spans:
            _kind, i, j = self.rows[row]
            self.spans[row] = inline(self.texts[0][i], self.texts[1][j])
        return self.spans[row][side]

    def _draw_half(self, y, x, side, row, k):
        ui, pal = self.ui, self.ui.pal
        kind = self.rows[row][0]
        n = self.rows[row][1 + side]
        if n is None:
            ui.fill(y, x, self.gw + self.lw, pal["margin"], "░")
            return
        starts = self._wrap(side, row)
        base = pal[{SAME: "text", CHANGED: "diff_chg", LEFT: "diff_del", RIGHT: "diff_add"}[kind]]
        if self.gw:
            ui.put(y, x, (str(n + 1) if k == 0 else "").rjust(self.gw - 1) + " ", pal["linenum"])
        x += self.gw
        ui.fill(y, x, self.lw, base)
        if k >= len(starts):
            return
        line = self.texts[side][n]
        a = starts[k]
        b = starts[k + 1] if k + 1 < len(starts) else len(line)
        spans = self._changes(side, row) if kind == CHANGED else ()
        x0 = col_to_x(line, a, self.tab)
        run, run_attr, run_x, end = [], base, x, x
        for idx, cx, _w, txt, _special in cells_from(line, a, x0, self.tab):
            if idx >= b or cx - x0 >= self.lw:
                break
            attr = pal["match"] if any(s <= idx < e for s, e in spans) else base
            if attr != run_attr:
                ui.put(y, run_x, "".join(run), run_attr, x + self.lw - run_x)
                run, run_attr, run_x = [], attr, x + cx - x0
            run.append(txt)
            end = x + self.lw
        if run:
            ui.put(y, run_x, "".join(run), run_attr, end - run_x)
