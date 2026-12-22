"""Document: buffer + cursor + selection and all editing operations.

The module does not depend on curses, so it is easy to test.
"""

import itertools
import re

from . import boxdraw
from .buffer import Buffer
from .textutil import (char_width, col_to_x, x_to_col, word_left, word_right,
                       word_bounds, leading_ws, wrap_words, justify_words,
                       display_width, is_word, is_styled, plain_letter)


class Settings:
    def __init__(self, **kw):
        self.tab_width = 4
        self.expand_tabs = True
        self.auto_indent = True
        self.right_margin = 72
        self.auto_wrap = False
        self.__dict__.update(kw)


BRACKETS = {"(": ")", "[": "]", "{": "}", "<": ">", "«": "»"}
CLOSERS = {v: k for k, v in BRACKETS.items()}
SPOTS_LIMIT = 20


class Document:
    def __init__(self, buf=None, settings=None):
        self.buf = buf or Buffer()
        self.s = settings or Settings()
        self.r = 0
        self.c = 0
        self.want_x = 0
        self.anchor = None      # (r, c) where the selection starts
        self.anchor_x = 0       # screen column of the start (for the column block)
        self.colsel = False     # rectangular selection
        self.overwrite = False
        self.top = 0
        self.left = 0
        self._draw_mem = None
        self.lang = None        # syntax highlighting language

    # ================================================================ basics
    @property
    def lines(self):
        return self.buf.lines

    @property
    def cursor(self):
        return (self.r, self.c)

    def line(self, r=None):
        return self.buf.lines[self.r if r is None else r]

    def cur_x(self):
        return col_to_x(self.line(), self.c, self.s.tab_width)

    def set_cursor(self, r, c, keep_want=False):
        r = max(0, min(r, len(self.lines) - 1))
        c = max(0, min(c, len(self.lines[r])))
        self.r, self.c = r, c
        if not keep_want:
            self.want_x = self.cur_x()

    def _begin(self, kind="edit"):
        if self.anchor is not None and not self.has_sel():
            self.clear_sel()
        self.buf.begin(kind, self.cursor)
        self._edits0 = self.buf.edits

    def _end(self):
        n = len(self.lines)
        if self.r >= n or self.c > len(self.lines[self.r]):
            self.set_cursor(self.r, self.c)
        if self.anchor is not None:
            ar, ac = self.anchor
            ar = max(0, min(ar, n - 1))
            self.anchor = (ar, max(0, min(ac, len(self.lines[ar]))))
        self.buf.end(self.cursor)
        if self.buf.edits != getattr(self, "_edits0", self.buf.edits):
            self.remember_spot()

    def remember_spot(self):
        """Remember an edit spot; neighbouring lines merge into one spot."""
        spots = self.buf.spots
        if spots and abs(spots[-1][0] - self.r) <= 1:
            spots[-1][:] = [self.r, self.c]
        else:
            spots[:] = [s for s in spots if abs(s[0] - self.r) > 1]
            spots.append([self.r, self.c])
            del spots[:-SPOTS_LIMIT]

    # ================================================================ selection
    def has_sel(self):
        if self.anchor is None:
            return False
        if self.colsel:
            return self.anchor != self.cursor or self.anchor_x != self.vx()
        return self.anchor != self.cursor

    def clear_sel(self):
        self.anchor = None
        self.colsel = False

    def start_sel(self, column=False):
        if self.anchor is None or self.colsel != column:
            if self.anchor is None:
                self.anchor = self.cursor
                self.want_x = self.anchor_x = self.cur_x()
            elif column:
                self.anchor_x = col_to_x(self.lines[self.anchor[0]], self.anchor[1], self.s.tab_width)
                self.want_x = self.cur_x()
            self.colsel = column

    def vx(self):
        """Screen column of the cursor; in a column block it may be past the end of the line."""
        if self.colsel and self.anchor is not None:
            return max(self.want_x, self.cur_x())
        return self.cur_x()

    def move_virtual(self, dx=0, x=None):
        """Move the cursor by screen columns, past the end of the line (column block)."""
        self.want_x = max(0, self.want_x + dx) if x is None else max(0, x)
        self.c = x_to_col(self.line(), self.want_x, self.s.tab_width)

    def sel_range(self):
        a, b = self.anchor, self.cursor
        return (a, b) if a <= b else (b, a)

    def col_rect(self):
        """(r1, r2, x1, x2) of the rectangular selection."""
        ar, ac = self.anchor
        ax = self.anchor_x
        cx = self.vx()
        r1, r2 = sorted((ar, self.r))
        x1, x2 = sorted((ax, cx))
        return r1, r2, x1, x2

    def _cols_for_x(self, line, x1, x2):
        tw = self.s.tab_width
        return x_to_col(line, x1, tw), x_to_col(line, x2, tw)

    def sel_text(self):
        """Selection text: (text, is_rectangular)."""
        if not self.has_sel():
            return "", False
        if self.colsel:
            r1, r2, x1, x2 = self.col_rect()
            out = []
            for r in range(r1, r2 + 1):
                line = self.lines[r]
                c1, c2 = self._cols_for_x(line, x1, x2)
                piece = line[c1:c2]
                pad = (x2 - x1) - display_width(piece, self.s.tab_width)
                out.append(piece + " " * max(0, pad))
            return "\n".join(out), True
        (r1, c1), (r2, c2) = self.sel_range()
        return self.buf.get_text(r1, c1, r2, c2), False

    def sel_size(self):
        """(lines, characters) of the selection, without building the text: the status
        line asks on every key press, and the block may be the whole file."""
        if self.colsel:
            text = self.sel_text()[0]
            return text.count("\n") + 1, len(text)
        (r1, c1), (r2, c2) = self.sel_range()
        chars = sum(map(len, itertools.islice(self.lines, r1, r2))) + (r2 - r1) - c1 + c2
        return r2 - r1 + 1, chars

    def sel_lines(self):
        """Range of lines touched by the selection (or the current line)."""
        if not self.has_sel():
            return self.r, self.r
        (r1, _), (r2, c2) = self.sel_range()
        if r2 > r1 and c2 == 0 and not self.colsel:
            r2 -= 1
        return r1, r2

    def delete_sel(self):
        """Delete the selection (inside an already open undo group)."""
        if not self.has_sel():
            self.clear_sel()
            return False
        if self.colsel:
            r1, r2, x1, x2 = self.col_rect()
            first_c = None
            for r in range(r1, r2 + 1):
                line = self.lines[r]
                c1, c2 = self._cols_for_x(line, x1, x2)
                if first_c is None:
                    first_c = c1
                self.buf.delete(r, c1, r, c2)
            self.clear_sel()
            self.set_cursor(r1, first_c or 0)
            return True
        (r1, c1), (r2, c2) = self.sel_range()
        self.buf.delete(r1, c1, r2, c2)
        self.clear_sel()
        self.set_cursor(r1, c1)
        return True

    def select_all(self):
        self.anchor = (0, 0)
        self.colsel = False
        self.set_cursor(len(self.lines) - 1, len(self.lines[-1]))

    def select_word(self):
        s, e = word_bounds(self.line(), self.c)
        if s == e:
            return
        self.anchor = (self.r, s)
        self.colsel = False
        self.set_cursor(self.r, e)

    def select_line(self):
        self.anchor = (self.r, 0)
        self.colsel = False
        if self.r + 1 < len(self.lines):
            self.set_cursor(self.r + 1, 0)
        else:
            self.set_cursor(self.r, len(self.line()))

    # ================================================================ movement
    def _skip_zero_right(self):
        line = self.line()
        while self.c < len(line) and char_width(line[self.c]) == 0:
            self.c += 1

    def _skip_zero_left(self):
        line = self.line()
        while 0 < self.c < len(line) and char_width(line[self.c]) == 0:
            self.c -= 1

    def move_left(self):
        if self.c > 0:
            self.c -= 1
            self._skip_zero_left()
        elif self.r > 0:
            self.r -= 1
            self.c = len(self.line())
        self.want_x = self.cur_x()

    def move_right(self):
        if self.c < len(self.line()):
            self.c += 1
            self._skip_zero_right()
        elif self.r < len(self.lines) - 1:
            self.r += 1
            self.c = 0
        self.want_x = self.cur_x()

    def move_vert(self, n):
        r = max(0, min(self.r + n, len(self.lines) - 1))
        if r == self.r and n:
            # on the first/last line go to the start/end
            self.set_cursor(r, 0 if n < 0 else len(self.lines[r]))
            return
        self.r = r
        self.c = x_to_col(self.line(), self.want_x, self.s.tab_width)

    def move_home(self):
        ind = len(leading_ws(self.line()))
        self.c = 0 if self.c == ind else ind
        self.want_x = self.cur_x()

    def move_end(self):
        self.c = len(self.line())
        self.want_x = self.cur_x()

    def move_word_left(self):
        if self.c == 0 and self.r > 0:
            self.r -= 1
            self.c = len(self.line())
        else:
            self.c = word_left(self.line(), self.c)
        self.want_x = self.cur_x()

    def move_word_right(self):
        if self.c >= len(self.line()) and self.r < len(self.lines) - 1:
            self.r += 1
            self.c = 0
        else:
            self.c = word_right(self.line(), self.c)
        self.want_x = self.cur_x()

    def move_doc_start(self):
        self.set_cursor(0, 0)

    def move_doc_end(self):
        self.set_cursor(len(self.lines) - 1, len(self.lines[-1]))

    def move_para(self, d):
        r = self.r + d
        n = len(self.lines)
        while 0 <= r < n and not self.lines[r].strip():
            r += d
        while 0 <= r < n and self.lines[r].strip():
            r += d
        self.set_cursor(max(0, min(r, n - 1)), 0)

    def goto_line(self, n):
        self.clear_sel()
        self.set_cursor(n - 1, 0)

    def match_bracket(self):
        line = self.line()
        pos = None
        for c in (self.c, self.c - 1):
            if 0 <= c < len(line) and (line[c] in BRACKETS or line[c] in CLOSERS):
                pos = c
                break
        if pos is None:
            return False
        ch = line[pos]
        if ch in BRACKETS:
            other, step = BRACKETS[ch], 1
        else:
            other, step = CLOSERS[ch], -1
        depth = 0
        r, c = self.r, pos
        n = len(self.lines)
        while 0 <= r < n:
            text = self.lines[r]
            while 0 <= c < len(text):
                t = text[c]
                if t == ch:
                    depth += 1
                elif t == other:
                    depth -= 1
                    if depth == 0:
                        self.set_cursor(r, c)
                        return True
                c += step
            r += step
            if 0 <= r < n:
                c = 0 if step > 0 else len(self.lines[r]) - 1
        return False

    # ================================================================ input
    def insert_text(self, text, kind="paste"):
        self._begin(kind)
        self.delete_sel()
        self.r, self.c = self.buf.insert(self.r, self.c, text)
        self.want_x = self.cur_x()
        self._end()

    def type_char(self, ch):
        kind = "space" if ch in " \t" else "type"
        self._begin(kind)
        had_sel = self.delete_sel()
        line = self.line()
        if self.overwrite and not had_sel and self.c < len(line):
            self.buf.delete(self.r, self.c, self.r, self.c + 1)
        self.r, self.c = self.buf.insert(self.r, self.c, ch)
        if self.s.auto_wrap and ch not in " \t":
            self._auto_wrap()
        self.want_x = self.cur_x()
        self._end()

    def _auto_wrap(self):
        margin = self.s.right_margin
        tw = self.s.tab_width
        line = self.line()
        if display_width(line, tw) <= margin:
            return
        limit = x_to_col(line, margin, tw)
        b = line.rfind(" ", 0, limit + 1)
        ind = leading_ws(line)
        if b <= len(ind):
            return
        # remove all spaces at the break
        b0 = b
        while b0 > len(ind) and line[b0 - 1] == " ":
            b0 -= 1
        b1 = b + 1
        cur_off = self.c - b1
        self.buf.delete(self.r, b0, self.r, b1)
        self.buf.insert(self.r, b0, "\n" + ind)
        if cur_off >= 0:
            self.r += 1
            self.c = len(ind) + cur_off
        else:
            self.c = min(self.c, b0)

    def newline(self):
        self._begin("newline")
        self.delete_sel()
        ind = ""
        if self.s.auto_indent:
            ind = leading_ws(self.line())[: self.c]
        # remove trailing spaces before the break
        line = self.line()
        c0 = self.c
        while c0 > len(ind) and line[c0 - 1] in " \t" and c0 > 0:
            c0 -= 1
        if c0 < self.c and line[:c0].strip():
            self.buf.delete(self.r, c0, self.r, self.c)
            self.c = c0
        self.r, self.c = self.buf.insert(self.r, self.c, "\n" + ind)
        self.want_x = self.cur_x()
        self._end()

    def tab(self):
        if self.has_sel() and self.sel_lines()[0] != self.sel_lines()[1]:
            return self.indent(1)
        if self.s.expand_tabs:
            x = self.cur_x()
            n = self.s.tab_width - (x % self.s.tab_width)
            text = " " * n
        else:
            text = "\t"
        self._begin("space")
        self.delete_sel()
        self.r, self.c = self.buf.insert(self.r, self.c, text)
        self.want_x = self.cur_x()
        self._end()

    def backspace(self):
        self._begin("backspace")
        if self.delete_sel():
            pass
        elif self.c > 0:
            line = self.line()
            ind = leading_ws(line)
            c1 = self.c - 1
            if self.s.expand_tabs and self.c <= len(ind) and ind[: self.c].strip(" ") == "":
                # "smart" Backspace in the indent: back to the previous tab stop
                tw = self.s.tab_width
                x = self.c
                target = ((x - 1) // tw) * tw
                c1 = max(target, 0)
            else:
                while c1 > 0 and char_width(line[c1]) == 0:
                    c1 -= 1
            self.buf.delete(self.r, c1, self.r, self.c)
            self.c = c1
        elif self.r > 0:
            c = len(self.lines[self.r - 1])
            self.buf.delete(self.r - 1, c, self.r, 0)
            self.r, self.c = self.r - 1, c
        self.want_x = self.cur_x()
        self._end()

    def delete(self):
        self._begin("delete")
        if self.delete_sel():
            pass
        elif self.c < len(self.line()):
            line = self.line()
            c2 = self.c + 1
            while c2 < len(line) and char_width(line[c2]) == 0:
                c2 += 1
            self.buf.delete(self.r, self.c, self.r, c2)
        elif self.r < len(self.lines) - 1:
            self.buf.delete(self.r, self.c, self.r + 1, 0)
        self._end()

    def delete_word_left(self):
        self._begin("edit")
        if not self.delete_sel():
            if self.c == 0:
                self._end()
                return self.backspace()
            c1 = word_left(self.line(), self.c)
            self.buf.delete(self.r, c1, self.r, self.c)
            self.c = c1
        self.want_x = self.cur_x()
        self._end()

    def delete_word_right(self):
        self._begin("edit")
        if not self.delete_sel():
            if self.c >= len(self.line()):
                self._end()
                return self.delete()
            c2 = word_right(self.line(), self.c)
            self.buf.delete(self.r, self.c, self.r, c2)
        self._end()

    def delete_to_eol(self):
        self._begin("edit")
        self.clear_sel()
        self.buf.delete(self.r, self.c, self.r, len(self.line()))
        self._end()

    # ================================================================ lines
    def delete_line(self):
        self._begin("edit")
        r1, r2 = self.sel_lines()
        self.clear_sel()
        n = len(self.lines)
        if r2 < n - 1:
            text = self.buf.delete(r1, 0, r2 + 1, 0)
        elif r1 > 0:
            text = self.buf.delete(r1 - 1, len(self.lines[r1 - 1]), r2, len(self.lines[r2]))
            r1 -= 1
        else:
            text = self.buf.delete(0, 0, r2, len(self.lines[r2]))
        self.r = min(r1, len(self.lines) - 1)
        self.c = x_to_col(self.line(), self.want_x, self.s.tab_width)
        self._end()
        return text

    def duplicate(self):
        self._begin("edit")
        if self.has_sel() and not self.colsel:
            text, _ = self.sel_text()
            (r1, c1), (r2, c2) = self.sel_range()
            self.buf.insert(r2, c2, text)
            self._end()
            return
        r1, r2 = self.sel_lines()
        block = "\n".join(self.lines[r1:r2 + 1])
        self.buf.insert(r2, len(self.lines[r2]), "\n" + block)
        self.r += r2 - r1 + 1
        if self.anchor:
            self.anchor = (self.anchor[0] + r2 - r1 + 1, self.anchor[1])
        self._end()

    def move_lines(self, d):
        r1, r2 = self.sel_lines()
        if d < 0 and r1 == 0 or d > 0 and r2 >= len(self.lines) - 1:
            return
        self._begin("edit")
        block = self.lines[r1:r2 + 1]
        if d < 0:
            above = self.lines[r1 - 1]
            self.buf.delete(r1 - 1, 0, r2, len(self.lines[r2]))
            self.buf.insert(r1 - 1, 0, "\n".join(block + [above]))
        else:
            below = self.lines[r2 + 1]
            self.buf.delete(r1, 0, r2 + 1, len(self.lines[r2 + 1]))
            self.buf.insert(r1, 0, "\n".join([below] + block))
        self.r += d
        if self.anchor:
            self.anchor = (self.anchor[0] + d, self.anchor[1])
        self._end()

    def indent(self, d):
        r1, r2 = self.sel_lines()
        tw = self.s.tab_width
        unit = " " * tw if self.s.expand_tabs else "\t"
        self._begin("edit")
        for r in range(r1, r2 + 1):
            line = self.lines[r]
            if d > 0:
                if line.strip():
                    self.buf.insert(r, 0, unit)
                    self._shift_cols(r, 0, len(unit))
            else:
                if line.startswith("\t"):
                    n = 1
                else:
                    n = len(line) - len(line.lstrip(" "))
                    n = min(n, tw)
                if n:
                    self.buf.delete(r, 0, r, n)
                    self._shift_cols(r, 0, -n)
        self._end()

    def _shift_cols(self, r, c0, delta):
        if self.r == r and self.c >= c0:
            self.c = max(0, self.c + delta)
        if self.anchor and self.anchor[0] == r and self.anchor[1] >= c0:
            self.anchor = (r, max(0, self.anchor[1] + delta))

    def strip_trailing(self):
        self._begin("edit")
        count = 0
        for r, line in enumerate(self.lines):
            s = line.rstrip(" \t")
            if len(s) != len(line):
                self.buf.delete(r, len(s), r, len(line))
                count += 1
        self.c = min(self.c, len(self.line()))
        if self.anchor:
            ar, ac = self.anchor
            self.anchor = (ar, min(ac, len(self.lines[ar])))
        self._end()
        return count

    def plain_letters(self):
        """Replace styled letters (𝗯𝗼𝗹𝗱, 𝘪𝘵𝘢𝘭𝘪𝘤 ...) with ordinary ones in the selection
        or in the whole text. Each letter stays one character, so positions do not move.
        Return the number of letters changed."""
        if self.has_sel() and not self.colsel:
            (r1, c1), (r2, c2) = self.sel_range()
        else:
            r1, c1, r2, c2 = 0, 0, len(self.lines) - 1, len(self.lines[-1])
        self._begin("edit")
        count = 0
        for r in range(r1, r2 + 1):
            line = self.lines[r]
            a = c1 if r == r1 else 0
            b = c2 if r == r2 else len(line)
            part = line[a:b]
            if not any(is_styled(ch) for ch in part):
                continue
            new = "".join(plain_letter(ch) if is_styled(ch) else ch for ch in part)
            count += sum(1 for x, y in zip(part, new) if x != y)
            self.buf.replace(r, a, r, b, new)
        self._end()
        return count

    def sort_lines(self, reverse=False):
        r1, r2 = self.sel_lines()
        if r1 == r2:
            r1, r2 = 0, len(self.lines) - 1
            # do not sort the last empty line
            if r2 > 0 and self.lines[r2] == "":
                r2 -= 1
        block = sorted(self.lines[r1:r2 + 1], key=lambda s: s.casefold(), reverse=reverse)
        self._replace_lines(r1, r2, block)

    def _replace_lines(self, r1, r2, new_lines):
        self._begin("edit")
        self.buf.delete(r1, 0, r2, len(self.lines[r2]))
        self.buf.insert(r1, 0, "\n".join(new_lines))
        self.clear_sel()
        self.set_cursor(min(self.r, len(self.lines) - 1), self.c)
        self._end()

    # ================================================================ case
    def change_case(self, mode):
        if self.has_sel():
            if self.colsel:
                r1, r2, x1, x2 = self.col_rect()
                self._begin("edit")
                for r in range(r1, r2 + 1):
                    c1, c2 = self._cols_for_x(self.lines[r], x1, x2)
                    t = self.lines[r][c1:c2]
                    nt = _case(t, mode)
                    if nt != t:
                        self.buf.replace(r, c1, r, c2, nt)
                self._end()
                return
            (r1, c1), (r2, c2) = self.sel_range()
        else:
            s, e = word_bounds(self.line(), self.c)
            if s == e:
                return
            r1, c1, r2, c2 = self.r, s, self.r, e
        text = self.buf.get_text(r1, c1, r2, c2)
        new = _case(text, mode)
        if new == text:
            return
        self._begin("edit")
        self.buf.replace(r1, c1, r2, c2, new)
        self._end()

    # ================================================================ clipboard
    def paste(self, text, column=False):
        if not column:
            self.insert_text(text, "paste")
            return
        self._begin("paste")
        self.delete_sel()
        tw = self.s.tab_width
        x = self.cur_x()
        parts = text.split("\n")
        r0 = self.r
        for i, part in enumerate(parts):
            r = r0 + i
            if r >= len(self.lines):
                self.buf.insert(len(self.lines) - 1, len(self.lines[-1]), "\n")
            line = self.lines[r]
            w = display_width(line, tw)
            if w < x:
                self.buf.insert(r, len(line), " " * (x - w))
                line = self.lines[r]
            c = x_to_col(line, x, tw)
            self.buf.insert(r, c, part)
        self.set_cursor(r0, x_to_col(self.lines[r0], x, tw))
        self._end()

    # ================================================================ formatting
    def para_bounds(self, r):
        n = len(self.lines)
        while r < n and not self.lines[r].strip():
            r += 1
        if r >= n:
            return None
        r1 = r
        while r1 > 0 and self.lines[r1 - 1].strip():
            r1 -= 1
        r2 = r
        while r2 + 1 < n and self.lines[r2 + 1].strip():
            r2 += 1
        return r1, r2

    def _format_para(self, r1, r2, justify):
        lines = self.lines[r1:r2 + 1]
        first = leading_ws(lines[0])
        rest = leading_ws(lines[1]) if len(lines) > 1 else ""
        words = " ".join(lines).split()
        new = wrap_words(words, self.s.right_margin, first.replace("\t", " " * self.s.tab_width),
                         rest.replace("\t", " " * self.s.tab_width), justify)
        if new != lines:
            self.buf.delete(r1, 0, r2, len(self.lines[r2]))
            self.buf.insert(r1, 0, "\n".join(new))
        return r1 + len(new) - 1

    def format_paragraph(self, justify=False):
        """Reformat the paragraph under the cursor; the cursor moves to the next one."""
        self._begin("edit")
        if self.has_sel():
            a, b = self.sel_lines()
            self.clear_sel()
            r = a
            end = b
            while True:
                pb = self.para_bounds(r)
                if pb is None or pb[0] > end:
                    break
                old = pb[1] - pb[0]
                last = self._format_para(pb[0], pb[1], justify)
                end += (last - pb[0]) - old
                r = last + 1
            self.set_cursor(min(end + 1, len(self.lines) - 1), 0)
        else:
            pb = self.para_bounds(self.r)
            if pb is None:
                self._end()
                return
            last = self._format_para(pb[0], pb[1], justify)
            nr = last + 1
            while nr < len(self.lines) and not self.lines[nr].strip():
                nr += 1
            self.set_cursor(min(nr, len(self.lines) - 1), 0)
        self._end()

    def format_all(self, justify=False):
        self.select_all()
        self.format_paragraph(justify)
        self.clear_sel()

    def align(self, mode):
        """Align lines: left, center, right, justify."""
        r1, r2 = self.sel_lines()
        m = self.s.right_margin
        tw = self.s.tab_width
        self._begin("edit")
        for r in range(r1, r2 + 1):
            line = self.lines[r]
            text = line.strip()
            if not text:
                continue
            w = display_width(text, tw)
            if mode == "left":
                new = text
            elif mode == "center":
                new = " " * max(0, (m - w) // 2) + text
            elif mode == "right":
                new = " " * max(0, m - w) + text
            else:
                ind = leading_ws(line)
                new = justify_words(text.split(), m, ind)
            if new != line:
                self.buf.replace(r, 0, r, len(line), new)
        self.c = min(self.c, len(self.line()))
        self.anchor = None
        self._end()

    # ================================================================ search
    @staticmethod
    def make_pattern(query, case=False, word=False, regex=False):
        pat = query if regex else re.escape(query)
        if word:
            pat = r"(?<!\w)(?:" + pat + r")(?!\w)"
        return re.compile(pat, 0 if case else re.IGNORECASE)

    def find(self, pattern, backward=False, wrap=True):
        """Find and select the next match. Return True/'wrapped'/False."""
        n = len(self.lines)
        if backward:
            if self.has_sel():
                r, c = self.sel_range()[0]
            else:
                r, c = self.cursor
            for i in range(n + 1):
                rr = (r - i) % n
                if not wrap and r - i < 0:
                    break
                line = self.lines[rr]
                limit = c if i == 0 else len(line) + 1
                last = None
                for m in pattern.finditer(line):
                    if m.start() >= limit:
                        break
                    if m.end() > m.start():
                        last = m
                if last is not None:
                    self.anchor = (rr, last.end())
                    self.colsel = False
                    self.set_cursor(rr, last.start())
                    return "wrapped" if r - i < 0 else True
            return False
        if self.has_sel():
            r, c = self.sel_range()[1]
        else:
            r, c = self.cursor
        for i in range(n + 1):
            rr = (r + i) % n
            if not wrap and r + i >= n:
                break
            line = self.lines[rr]
            pos = c if i == 0 else 0
            while pos <= len(line):
                m = pattern.search(line, pos)
                if not m:
                    break
                if m.end() == m.start():
                    pos = m.end() + 1
                    continue
                if i == n and m.start() >= c:
                    break
                self.anchor = (rr, m.start())
                self.colsel = False
                self.set_cursor(rr, m.end())
                return "wrapped" if r + i >= n else True
            if i == n:
                break
        return False

    def selection_matches(self, pattern):
        if not self.has_sel() or self.colsel:
            return None
        (r1, c1), (r2, c2) = self.sel_range()
        if r1 != r2:
            return None
        # match against the whole line, so that lookahead sees the text after the selection
        m = pattern.match(self.lines[r1], c1)
        return m if m and m.end() == c2 else None

    def replace_current(self, pattern, repl, regex=False):
        """Replace the selection if it is a match, as one undo step."""
        if not self.selection_matches(pattern):
            return False
        self._begin("edit")
        self.replace_match(pattern, repl, regex)
        self._end()
        return True

    def replace_match(self, pattern, repl, regex=False):
        """Replace the selected match (inside an already open undo group). Return how much
        longer the line got."""
        m = self.selection_matches(pattern)
        new = m.expand(repl) if regex else repl
        (r, c1), (_r, c2) = self.sel_range()
        self.buf.replace(r, c1, r, c2, new)
        self.clear_sel()
        self.set_cursor(r, c1 + len(new))
        return len(new) - (c2 - c1)

    def replace_all(self, pattern, repl, regex=False, in_selection=False):
        if in_selection and self.has_sel():
            r1, r2 = self.sel_lines()
        else:
            r1, r2 = 0, len(self.lines) - 1
        count = 0
        self._begin("edit")
        for r in range(r1, r2 + 1):
            line = self.lines[r]
            new, k = pattern.subn(repl if regex else (lambda m: repl), line)
            if k and new != line:
                self.buf.replace(r, 0, r, len(line), new)
            count += k
        self.clear_sel()
        self.set_cursor(self.r, self.c)
        self._end()
        return count

    # ================================================================ drawing
    def draw_move(self, direction, style):
        """Move in drawing mode. style: 1/2 line, 0 eraser, None no drawing."""
        dr, dc = {boxdraw.UP: (-1, 0), boxdraw.DOWN: (1, 0),
                  boxdraw.LEFT: (0, -1), boxdraw.RIGHT: (0, 1)}[direction]
        r, c = self.r, self.c
        nr, nc = r + dr, c + dc
        if nr < 0 or nc < 0:
            return
        self.clear_sel()
        self._begin("draw")
        while nr >= len(self.lines):
            self.buf.insert(len(self.lines) - 1, len(self.lines[-1]), "\n")
        if style is not None:
            opp = boxdraw.OPPOSITE[direction]
            self._draw_cell(r, c, direction, style)
            self._draw_cell(nr, nc, opp, style)
        else:
            self._pad(nr, nc)
        self.r, self.c = nr, nc
        self.want_x = self.cur_x()
        self._end()

    def _pad(self, r, c):
        line = self.lines[r]
        if len(line) < c:
            self.buf.insert(r, len(line), " " * (c - len(line)))

    def _draw_cell(self, r, c, direction, style):
        self._pad(r, c + 1)
        old = self.lines[r][c]
        mem = self._draw_mem
        if mem and mem[0] == (r, c) and mem[1] == old:
            conns = list(mem[2])   # true connections of the line end
        else:
            conns = list(boxdraw.connections(old))
        conns[direction] = style
        if style == 0 and not any(conns):
            new = " "
        else:
            new = boxdraw.char_for(conns, style or 1)
        if new != old:
            self.buf.replace(r, c, r, c + 1, new)
        self._draw_mem = ((r, c), new, tuple(conns))

    def draw_box(self, style=1):
        """Draw a box around the rectangular selection."""
        if not self.has_sel():
            return False
        tw = self.s.tab_width
        if self.colsel:
            r1, r2, x1, x2 = self.col_rect()
        else:
            ar, ac = self.anchor
            r1, r2 = sorted((ar, self.r))
            x1, x2 = sorted((col_to_x(self.lines[ar], ac, tw), self.cur_x()))
        if r1 == r2 or x1 == x2:
            return False
        row, x = self.r, self.vx()
        self.clear_sel()
        self._begin("edit")
        for r in range(r1, r2 + 1):
            edge = r in (r1, r2)
            for cx in range(x1, x2 + 1) if edge else (x1, x2):
                side = cx in (x1, x2)
                missing = cx + 1 - display_width(self.lines[r], tw)
                if missing > 0:
                    self.buf.insert(r, len(self.lines[r]), " " * missing)
                c = x_to_col(self.lines[r], cx, tw)
                old = self.lines[r][c]
                conns = list(boxdraw.connections(old))
                if edge and cx > x1:
                    conns[boxdraw.LEFT] = style
                if edge and cx < x2:
                    conns[boxdraw.RIGHT] = style
                if side and r > r1:
                    conns[boxdraw.UP] = style
                if side and r < r2:
                    conns[boxdraw.DOWN] = style
                new = boxdraw.char_for(conns, style)
                if new != old:
                    self.buf.replace(r, c, r, c + 1, new)
        self.set_cursor(row, x_to_col(self.lines[row], x, tw))
        self._end()
        return True

    # ================================================================ undo
    def undo(self):
        pos = self.buf.undo()
        if pos is not None:
            self.clear_sel()
            self.set_cursor(*pos)
            return True
        return False

    def redo(self):
        pos = self.buf.redo()
        if pos is not None:
            self.clear_sel()
            self.set_cursor(*pos)
            return True
        return False

    def word_at_cursor(self):
        s, e = word_bounds(self.line(), self.c)
        return self.line()[s:e]

    def stats(self):
        text = self.buf.text()
        words = sum(1 for w in re.finditer(r"\w+", text))
        return len(self.lines), words, len(text)


def _case(text, mode):
    if mode == "upper":
        return text.upper()
    if mode == "lower":
        return text.lower()
    if mode == "title":
        out = []
        prev = False
        for ch in text:
            w = is_word(ch)
            out.append(ch.upper() if w and not prev else (ch.lower() if w else ch))
            prev = w
        return "".join(out)
    if mode == "sentence":
        out = []
        start = True
        for ch in text.lower():
            if start and ch.isalpha():
                out.append(ch.upper())
                start = False
            else:
                out.append(ch)
            if ch in ".!?":
                start = True
        return "".join(out)
    return text.swapcase()
