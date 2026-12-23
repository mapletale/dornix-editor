"""Reading mode: a book laid out in pages, one page or a two-page spread.

layout() and paginate() do not depend on curses and are tested on their own.
The Reader class is the screen: it shows pages, turns them, and offers
the table of contents, search and "go to page". It never changes the file.
"""

import bisect
import time

from .i18n import _
from .textutil import display_width, char_width, latin_key

INDENT = "  "           # first line of a paragraph
QUOTE = 4               # indent of quotes and epigraphs
MIN_PAGE = 36           # narrowest page of a two-page spread
MAX_PAGE = 66           # widest page, for comfortable reading
TITLE_PAGE = -1         # chapter index of the title page


class Entry:
    """One line of the laid-out book."""
    __slots__ = ("text", "style", "ci", "bi", "brk", "x")

    def __init__(self, text, style, ci, bi, brk=False, x=0):
        self.text = text
        self.style = style      # text, head, quote, attr, blank, sep, title
        self.ci = ci            # chapter index (-1: title page)
        self.bi = bi            # block index in the chapter
        self.brk = brk          # starts a new page
        self.x = x              # column inside the page

    def __repr__(self):
        return "Entry(%r, %s, %d, %d%s)" % (self.text, self.style, self.ci, self.bi, ", brk" if self.brk else "")


# ---------------------------------------------------------------- wrapping
def _split_long(word, width):
    """Cut a word wider than the page into pieces."""
    out, cur, w = [], [], 0
    for ch in word:
        cw = char_width(ch)
        if cur and w + cw > width:
            out.append("".join(cur))
            cur, w = [], 0
        cur.append(ch)
        w += cw
    if cur:
        out.append("".join(cur))
    return out


def wrap(text, width, first="", rest=""):
    """Wrap text by words into [(indent, [words])] lines."""
    words = []
    for w in text.split():
        if display_width(w) > width - max(len(first), len(rest)):
            words.extend(_split_long(w, max(1, width - max(len(first), len(rest)))))
        else:
            words.append(w)
    lines = []
    cur, indent = [], first
    cur_w = len(indent)
    for w in words:
        ww = display_width(w)
        if cur and cur_w + 1 + ww > width:
            lines.append((indent, cur))
            cur, indent = [w], rest
            cur_w = len(indent) + ww
        else:
            cur_w += ww + (1 if cur else 0)
            cur.append(w)
    if cur:
        lines.append((indent, cur))
    return lines


def _justify(indent, words, width):
    if len(words) < 2:
        return indent + " ".join(words)
    total = len(indent) + sum(display_width(w) for w in words)
    gaps = len(words) - 1
    spaces = width - total
    if spaces < gaps or spaces > gaps * 4:      # too loose: better leave it ragged
        return indent + " ".join(words)
    base, extra = divmod(spaces, gaps)
    out = [indent]
    for i, w in enumerate(words):
        out.append(w)
        if i < gaps:
            out.append(" " * (base + (1 if i < extra else 0)))
    return "".join(out)


def _center(text, width):
    return max(0, (width - display_width(text)) // 2)


# ---------------------------------------------------------------- layout
def layout(book, width, justify=False):
    """The whole book as a list of Entry lines for pages of the given width."""
    width = max(10, width)
    out = []

    def blank(ci, bi):
        out.append(Entry("", "blank", ci, bi))

    # title page
    if book.author:
        for _i, ws in wrap(book.author, width):
            t = " ".join(ws)
            out.append(Entry(t, "quote", TITLE_PAGE, 0, x=_center(t, width)))
        blank(TITLE_PAGE, 0)
    for _i, ws in wrap(book.title or "", width):
        t = " ".join(ws)
        out.append(Entry(t, "title", TITLE_PAGE, 0, x=_center(t, width)))
    if out:
        out[0].brk = True

    for ci, ch in enumerate(book.chapters):
        start = len(out)
        if ch.title:
            for _i, ws in wrap(ch.title, width):
                t = " ".join(ws)
                out.append(Entry(t, "head", ci, -1, x=_center(t, width)))
            blank(ci, -1)
        elif ci > 0 and out and out[-1].style != "blank":
            blank(ci, -1)
        prev = None
        for bi, (kind, text) in enumerate(ch.blocks):
            if kind == "p":
                lines = wrap(text, width, INDENT, "")
                for j, (ind, ws) in enumerate(lines):
                    last = j == len(lines) - 1
                    t = _justify(ind, ws, width) if justify and not last else ind + " ".join(ws)
                    out.append(Entry(t, "text", ci, bi))
            elif kind == "q":
                if prev not in ("q", "a"):
                    blank(ci, bi)
                for ind, ws in wrap(text, width - QUOTE - 2):
                    out.append(Entry(" ".join(ws), "quote", ci, bi, x=QUOTE))
            elif kind == "a":
                for ind, ws in wrap(text, width - QUOTE):
                    t = " ".join(ws)
                    out.append(Entry(t, "attr", ci, bi, x=max(0, width - display_width(t))))
                blank(ci, bi)
            elif kind == "v":
                lead = len(text) - len(text.lstrip(" "))
                lead = min(lead, width // 3)
                for ind, ws in wrap(text.strip(), width - lead, "", "  "):
                    out.append(Entry(ind + " ".join(ws), "text", ci, bi, x=lead))
            elif kind == "h":
                if out and out[-1].style != "blank":
                    blank(ci, bi)
                for _i, ws in wrap(text, width - 4):
                    t = " ".join(ws)
                    out.append(Entry(t, "head", ci, bi, x=_center(t, width)))
                blank(ci, bi)
            elif kind == "gap":
                if out and out[-1].style != "blank":
                    blank(ci, bi)
            elif kind == "sep":
                if out and out[-1].style != "blank":
                    blank(ci, bi)
                out.append(Entry("*  *  *", "sep", ci, bi, x=_center("*  *  *", width)))
                blank(ci, bi)
            prev = kind
        # a chapter with a title starts a new page; untitled parts just continue
        if start < len(out) and (ch.title or ci == 0):
            out[start].brk = True
    while out and out[-1].style == "blank":
        out.pop()
    return out


def paginate(entries, height):
    """Split lines into pages: [(first, end)] index ranges.

    Chapters start on a new page, blank lines never start a page, and a heading
    is not left alone at the bottom of a page."""
    height = max(3, height)
    pages = []
    start = None
    used = 0
    i = 0
    n = len(entries)
    while i < n:
        e = entries[i]
        if e.brk and start is not None and used:
            pages.append((start, i))
            start, used = None, 0
        if start is None:
            if e.style == "blank":
                i += 1
                continue
            start = i
        if e.style == "head" and used:
            j = i
            while j < n and entries[j].style == "head":
                j += 1
            need = (j - i) + 3          # the heading, the blank line after it, two lines of text
            if used + need > height:
                pages.append((start, i))
                start, used = i, 0
        if used >= height:
            pages.append((start, i))
            start, used = None, 0
            continue
        used += 1
        i += 1
    if start is not None and used:
        pages.append((start, n))
    if not pages:
        pages.append((0, 0))
    # drop blank lines at the end of each page
    out = []
    for a, b in pages:
        while b > a and entries[b - 1].style == "blank":
            b -= 1
        out.append((a, b))
    return out


# ---------------------------------------------------------------- the screen
class Reader:
    def __init__(self, ui, book, position=None, cfg=None):
        self.ui = ui
        self.book = book
        self.cfg = cfg if cfg is not None else {}
        self.justify = bool(self.cfg.get("reader_justify", False))
        self.pagew = int(self.cfg.get("reader_width", MAX_PAGE) or MAX_PAGE)
        self.mode = self.cfg.get("reader_pages", "auto")      # auto, 1, 2
        self.pos = tuple(position) if position else (TITLE_PAGE, 0)
        self.page = 0
        self.two = False
        self.needle = None
        self._key = None
        self.entries = []
        self.pages = [(0, 0)]

    # ---------------------------------------------------------- geometry
    def _geometry(self, H, W):
        two = self.mode == "2" or (self.mode == "auto" and W >= 2 * MIN_PAGE + 14)
        if two and W < 2 * 20 + 6:
            two = False
        if two:
            pw = min(self.pagew, (W - 14) // 2)
        else:
            pw = min(self.pagew + 6, W - 6)
        ph = max(3, H - 4)
        return two, max(10, pw), ph

    def _relayout(self, H, W):
        two, pw, ph = self._geometry(H, W)
        key = (pw, ph, self.justify)
        if key != self._key:
            pos = self.position()
            self.entries = layout(self.book, pw, self.justify)
            self.pages = paginate(self.entries, ph)
            self._page_of = []
            for pi, (a, b) in enumerate(self.pages):
                while len(self._page_of) < b:
                    self._page_of.append(pi)
            while len(self._page_of) < len(self.entries):
                self._page_of.append(len(self.pages) - 1)
            self._keys = [(e.ci, e.bi) for e in self.entries]
            self._key = key
            self.page = self.page_for(pos)
        self.two = two
        self.pw, self.ph = pw, ph
        if two:
            self.page -= self.page % 2
        self.page = max(0, min(self.page, len(self.pages) - 1))

    def page_for(self, pos):
        """Index of the page that shows block pos = (chapter, block)."""
        if not self.entries:
            return 0
        i = bisect.bisect_left(self._keys, (pos[0], pos[1]))
        return self._page_of[min(i, len(self.entries) - 1)]

    def position(self):
        """(chapter, block) that stands for the pages on the screen: the first block that
        starts there. A block carried over from an earlier page would lead back to it."""
        if not self.entries:
            return self.pos
        last = len(self.pages) - 1
        a = self.pages[min(self.page, last)][0]
        b = self.pages[min(self.page + (1 if self.two else 0), last)][1]
        shown = [i for i in range(a, b) if self.entries[i].style != "blank"]
        if not shown:
            return self.pos
        i = next((i for i in shown if i == 0 or self._keys[i - 1] != self._keys[i]), shown[0])
        ci, bi = self._keys[i]
        return (ci, max(bi, 0))

    # ---------------------------------------------------------- loop
    def run(self):
        ui = self.ui
        old = getattr(ui, "overlay", None)
        ui.overlay = self.draw
        try:
            while True:
                H, W = ui.size()
                self._relayout(H, W)
                self.pos = self.position()
                self.draw()
                ui.refresh()
                k = latin_key(ui.read_key())
                step = 2 if self.two else 1
                last = len(self.pages) - 1
                if k in ("Esc", "q", "Q", "F10", "S-F3", "F3", "C-q", "M-x"):
                    return self.position()
                if k in ("Right", "PgDn", "Down", " ", "Enter", "n", "C-Right"):
                    if self.page + step <= last:
                        self.page += step
                elif k in ("Left", "PgUp", "Up", "Backspace", "p", "b", "C-Left"):
                    self.page = max(0, self.page - step)
                elif k in ("Home", "C-Home"):
                    self.page = 0
                elif k in ("End", "C-End"):
                    self.page = last
                elif k in ("Tab", "c", "C", "t", "F9"):
                    self.contents()
                elif k in ("g", "G", "C-g", "F5"):
                    self.goto()
                elif k in ("/", "F7", "C-f", "f"):
                    self.find(ask=True)
                elif k in ("S-F7", "N", "C-l") and self.needle:
                    self.find(ask=False)
                elif k in ("j", "J"):
                    self.justify = not self.justify
                    self.cfg["reader_justify"] = self.justify
                elif k in ("+", "="):
                    self.pagew = min(120, self.pagew + 4)
                    self.cfg["reader_width"] = self.pagew
                elif k in ("-", "_"):
                    self.pagew = max(24, self.pagew - 4)
                    self.cfg["reader_width"] = self.pagew
                elif k in ("1", "2", "0"):
                    self.mode = {"1": "1", "2": "2", "0": "auto"}[k]
                    self.cfg["reader_pages"] = self.mode
                elif k in ("F1", "h", "H", "?"):
                    self.help()
                elif k == "Mouse":
                    self._mouse()
        finally:
            ui.overlay = old

    def _mouse(self):
        import curses
        from .keys import BUTTON5, read_mouse
        try:
            _id, mx, _my, _z, bs = read_mouse()
        except curses.error:
            return
        step = 2 if self.two else 1
        if bs & curses.BUTTON4_PRESSED:
            self.page = max(0, self.page - step)
        elif bs & BUTTON5:
            self.page = min(len(self.pages) - 1, self.page + step)
        elif bs & (curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED):
            _H, W = self.ui.size()
            if mx < W // 3:
                self.page = max(0, self.page - step)
            elif mx > W * 2 // 3 and self.page + step < len(self.pages):
                self.page += step

    # ---------------------------------------------------------- commands
    def contents(self):
        items, targets = [], []
        cur = 0
        for ci, ch in enumerate(self.book.chapters):
            if not ch.title:
                continue
            pg = self.page_for((ci, -1))
            if pg <= self.page:
                cur = len(items)
            items.append((ch.title, pg + 1))
            targets.append(pg)
        if not items:
            self.ui.message(_("Contents"), _("This book has no chapters."))
            return
        _H, W = self.ui.size()
        tw = min(70, W - 16)
        rows = []
        for title, num in items:
            t = title if display_width(title) <= tw else title[:tw - 1] + "\u2026"
            rows.append(t + " " * max(1, tw - display_width(t) + 2) + str(num))
        i = self.ui.choose(_("Contents"), rows, cur,
                           hint=_("Enter - go to chapter, Esc - back"), filterable=True)
        if i is not None:
            self.page = targets[i]

    def goto(self):
        n = len(self.pages)
        v = self.ui.prompt(_("Go to page"), _("&Page (1-%d) or percent (50%%):") % n, "", width=50)
        if not v:
            return
        v = v.strip()
        try:
            if v.endswith("%"):
                p = int(float(v[:-1]) * (n - 1) / 100)
            else:
                p = int(v) - 1
        except (ValueError, OverflowError):
            self.ui.message(_("Go to page"), _("There is no such page: %s") % v, error=True)
            return
        self.page = max(0, min(n - 1, p))

    def find(self, ask=True):
        if ask:
            v = self.ui.prompt(_("Find"), _("&Text:"), self.needle or "", width=56)
            if not v:
                return
            self.needle = v
        # a new search looks at the pages on the screen too, "next" goes past them
        start = self.page if ask else self.page + (2 if self.two else 1)
        first = None
        for pg in self._pages_with(self.needle.casefold()):
            if pg >= start:
                self._show_page(pg)
                return
            if first is None:
                first = pg
        if first is not None:
            self._show_page(first)
            self.ui.app.message(_("Search wrapped to the start of the book"))
        else:
            self.ui.message(_("Find"), _("Not found: %s") % self.needle)

    def _pages_with(self, needle):
        """Pages where the text is found, in reading order."""
        for ci, ch in enumerate(self.book.chapters):
            for bi, (_k, text) in enumerate(ch.blocks):
                if needle not in text.casefold():
                    continue
                key = (ci, bi)
                lines = range(bisect.bisect_left(self._keys, key), bisect.bisect_right(self._keys, key))
                pages = [self._page_of[i] for i in lines if needle in self.entries[i].text.casefold()]
                # no single line has it: the match is broken between lines
                yield from sorted(set(pages)) or [self.page_for(key)]

    def _show_page(self, pg):
        self.page = pg - pg % 2 if self.two else pg

    def help(self):
        self.ui.message(_("Reading mode"), _(
            "Right, PgDn, Space - next page\n"
            "Left, PgUp, Backspace - previous page\n"
            "Home / End - start / end of the book\n"
            "Tab - contents, G - go to page, / - find, N - find next\n"
            "J - justify lines, + / - page width, 1 / 2 / 0 - one page, two pages, auto\n"
            "Esc or Q - close the book (the place is remembered)"))

    # ---------------------------------------------------------- drawing
    def draw(self):
        ui = self.ui
        p = ui.pal
        H, W = ui.size()
        if not self.entries:
            self._relayout(H, W)
        base = p["text"]
        for y in range(H):
            ui.fill(y, 0, W, base)
        # header: book and chapter
        ui.fill(0, 0, W, p["status"])
        a, b = self.pages[self.page]
        ci = next((e.ci for e in self.entries[a:b] if e.ci >= 0), -1)
        chap = self.book.chapters[ci].title if 0 <= ci < len(self.book.chapters) else ""
        if not chap and ci > 0:
            for c in range(ci, -1, -1):
                if self.book.chapters[c].title:
                    chap = self.book.chapters[c].title
                    break
        head = self.book.title
        if self.book.author:
            head = "%s - %s" % (self.book.author, head)
        if chap and chap != self.book.title:
            head += "  |  " + chap
        ui.put(0, 1, head, p["status_hi"], W - 2)
        # pages
        n = len(self.pages)
        if self.two:
            gap = 6
            left_x = max(1, (W - 2 * self.pw - gap) // 2)
            xs = [left_x, left_x + self.pw + gap]
            mid = left_x + self.pw + gap // 2
            for y in range(2, 2 + self.ph):
                ui.put(y, mid, "\u2502", p["margin"])
        else:
            xs = [max(1, (W - self.pw) // 2)]
        for k, x0 in enumerate(xs):
            pi = self.page + k
            if pi >= n:
                break
            self._draw_page(pi, x0)
            num = str(pi + 1)
            ui.put(H - 2, x0 + (self.pw - len(num)) // 2, num, p["linenum"])
        # status line
        pct = 100 if n <= 1 else self.page * 100 // (n - 1)
        shown = "%d-%d" % (self.page + 1, min(n, self.page + 2)) if self.two and self.page + 1 < n \
            else "%d" % (self.page + 1)
        left = _(" Page %s of %d  %d%% ") % (shown, n, pct)
        ui.fill(H - 1, 0, W, p["status"])
        ui.put(H - 1, 0, left, p["status_hi"], W)
        hint = _("<- -> turn  Tab contents  / find  G page  J justify  Esc close ")
        hx = display_width(left) + 2
        if W - hx > 10:
            ui.put(H - 1, max(hx, W - display_width(hint)), hint, p["status"], W - hx)
        if getattr(ui.app, "msg", None) and time.monotonic() - getattr(ui.app, "msg_time", 0) < 3:
            ui.put(H - 1, 0, " " + ui.app.msg[0] + " ", p["status_acc"], W)

    def _draw_page(self, pi, x0):
        ui = self.ui
        p = ui.pal
        a, b = self.pages[pi]
        lines = self.entries[a:b]
        y0 = 2
        if lines and lines[0].ci == TITLE_PAGE:
            y0 += max(0, (self.ph - len(lines)) // 3)
        styles = {"text": p["text"], "blank": p["text"], "head": p["syn_tag"],
                  "title": p["syn_tag"], "quote": p["text"], "attr": p["syn_com"],
                  "sep": p["syn_com"]}
        needle = self.needle.casefold() if self.needle else None
        for i, e in enumerate(lines):
            y = y0 + i
            if y >= 2 + self.ph:
                break
            ui.put(y, x0 + e.x, e.text, styles.get(e.style, p["text"]), self.pw - e.x)
            if needle and e.text:
                low = e.text.casefold()
                j = low.find(needle)
                while j >= 0 and len(low) == len(e.text):
                    ui.put(y, x0 + e.x + display_width(e.text[:j]), e.text[j:j + len(needle)],
                           p["match"])
                    j = low.find(needle, j + 1)

