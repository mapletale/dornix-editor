"""Which lines of a text are hidden: the line filter and folded sections.

One byte per line, 0 = shown. Lines come and go in the middle of the text all the
time, and slices of a bytearray are moved, searched and counted at memory speed, so a
million lines cost nothing noticeable. The buffer reports every edit that adds or
removes lines (insert and delete below); the rest of the editor only reads "rows".
"""

import re

_LESS = [re.compile(b"[\\x00-\\x%02x]" % v) for v in range(256)]
_DOWN = bytes([0] + list(range(255)))        # every byte one lower
_UP = bytes(list(range(1, 256)) + [255])     # every byte one higher
MAX_DEPTH = 250


class Filter:
    """Only some lines are shown. Lines added while it is on are always shown."""

    def __init__(self, rows):
        self.rows = rows

    def insert(self, r, k, before):
        at = r if before else r + 1
        self.rows[at:at] = bytes(k)

    def delete(self, r1, r2, keep):
        """Lines r1..r2 became one. keep: "first" or "last" if only that line is left
        unchanged, None if it was glued together from both."""
        rows = self.rows
        left = {"first": rows[r1], "last": rows[r2]}.get(keep, min(rows[r1], rows[r2]))
        rows[r1:r2 + 1] = bytes([left])

    def reveal(self, r):
        self.rows[r] = 0


class Folds:
    """Folded sections, possibly one inside another. The byte is the number of folded
    sections around the line; a heading is a line followed by a deeper one."""

    def __init__(self, n):
        self.rows = bytearray(n)

    def insert(self, r, k, before):
        rows = self.rows
        if before:
            rows[r:r] = bytes([rows[r]]) * k
        else:
            self.unfold(r)                  # do not come between a heading and its text
            rows[r + 1:r + 1] = bytes([rows[r]]) * k

    def delete(self, r1, r2, keep):
        rows = self.rows
        if keep == "last":
            # the heading of a folded section goes away without its text: open the section,
            # or the text would stay hidden under whatever stands above
            while min(rows[r1:r2]) < rows[r2]:
                self.unfold(max(rows.rfind(v, r1, r2) for v in range(rows[r2])))
            rows[r1:r2] = b""
            return
        first = rows[r1]
        rows[r1:r2 + 1] = bytes([first])
        self._level(r1)

    def _run(self, r):
        """End (exclusive) of the lines after r that are deeper than r."""
        m = _LESS[self.rows[r]].search(self.rows, r + 1)
        return m.start() if m else len(self.rows)

    def _level(self, r):
        """Show whatever is hidden right under r."""
        while self.unfold(r):
            pass

    def folded(self, r):
        return r + 1 < len(self.rows) and self.rows[r + 1] > self.rows[r]

    def end(self, r):
        """Last line of the section folded under r (r itself if nothing is folded)."""
        return self._run(r) - 1 if self.folded(r) else r

    def fold(self, r, end):
        """Hide lines r+1..end."""
        rows = self.rows
        if end <= r or max(rows[r + 1:end + 1]) >= MAX_DEPTH:
            return False
        rows[r + 1:end + 1] = rows[r + 1:end + 1].translate(_UP)
        return True

    def unfold(self, r):
        """Open one level under r. Sections folded inside stay folded."""
        if not self.folded(r):
            return False
        e = self._run(r)
        self.rows[r + 1:e] = self.rows[r + 1:e].translate(_DOWN)
        return True

    def reveal(self, r):
        """Open every section around r."""
        rows = self.rows
        while rows[r]:
            head = max(rows.rfind(v, 0, r) for v in range(rows[r]))
            if head < 0:
                rows[:r + 1] = bytes(r + 1)
                break
            self.unfold(head)

    def any(self):
        return rows_hidden(self.rows) > 0


def rows_hidden(rows):
    return len(rows) - rows.count(0)
