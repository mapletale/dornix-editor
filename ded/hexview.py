"""Hex view of files (like F3 in Norton/Far). Read only."""

import codecs
import os
import re

from .i18n import _
from .textutil import latin_key


class Source:
    """Bytes from a file (read in chunks, the file may be huge) or from memory."""

    def __init__(self, path=None, data=None):
        self.path = path
        self.data = data
        self.f = open(path, "rb") if path is not None else None
        self.size = os.fstat(self.f.fileno()).st_size if self.f else len(data)

    def read(self, off, n):
        if self.f is None:
            return self.data[off:off + n]
        self.f.seek(off)
        return self.f.read(n)

    def close(self):
        if self.f:
            self.f.close()

    def find(self, needle, start):
        """Offset of the first occurrence of needle from start, or -1."""
        if not needle:
            return -1
        if self.f is None:
            return self.data.find(needle, start)
        chunk = 1 << 20
        off = start
        while off < self.size:
            block = self.read(off, chunk + len(needle) - 1)
            i = block.find(needle)
            if i >= 0:
                return off + i
            off += chunk
        return -1


def parse_needle(text):
    """Parse "DE AD BE EF" or "0xDEADBEEF" into bytes; anything else is UTF-8 text."""
    t = text.strip()
    h = t[2:] if t.lower().startswith("0x") else t
    if re.fullmatch(r"(?:[0-9a-fA-F]{2}\s*)+", h) and (" " in h or t.lower().startswith("0x")):
        return bytes.fromhex(re.sub(r"\s+", "", h))
    return text.encode("utf-8", "surrogateescape")


def parse_offset(text, size):
    t = text.strip().lower().replace(" ", "")
    if not t:
        return None
    try:
        if t.startswith("0x"):
            v = int(t[2:], 16)
        elif t.endswith("h"):
            v = int(t[:-1], 16)
        elif re.fullmatch(r"\d+", t):
            v = int(t)
        else:
            v = int(t, 16)
    except ValueError:
        return None
    return max(0, min(v, max(0, size - 1)))


def ascii_char(b):
    return chr(b) if 32 <= b < 127 else "."


def format_row(off, data, width):
    """Dump line: offset, bytes, text."""
    hx = []
    for i in range(width):
        if i and i % 8 == 0:
            hx.append("")
        hx.append("%02X" % data[i] if i < len(data) else "  ")
    return "%08X  %s  %s" % (off, " ".join(hx), "".join(ascii_char(b) for b in data))


def is_binary(path, probe=8192):
    try:
        with open(path, "rb") as f:
            head = f.read(probe)
    except OSError:
        return False
    if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = head[:len(head) // 2 * 2].decode("utf-16", "ignore")
        return "\0" in text             # zero bytes are normal in UTF-16, zero characters are not
    return b"\0" in head


class HexView:
    def __init__(self, ui, title, source):
        self.ui = ui
        self.title = title
        self.src = source
        self.top = 0          # offset of the first line
        self.hl = None        # (start, length) of the highlighted match
        self.needle = None

    def _width(self, W):
        return 16 if W >= 80 else 8

    def run(self):
        ui = self.ui
        try:
            while True:
                H, W = ui.size()
                bw = self._width(W)
                rows = max(1, H - 4)
                self.top -= self.top % bw
                last = max(0, (self.src.size - 1) // bw * bw - (rows - 1) * bw)
                self.top = max(0, min(self.top, last))
                self.draw(H, W, bw, rows)
                k = latin_key(ui.read_key())
                if k in ("Esc", "F3", "F10", "q", "Q", "F4"):
                    return
                if k == "Up":
                    self.top -= bw
                elif k == "Down":
                    self.top += bw
                elif k == "PgUp":
                    self.top -= bw * (rows - 1)
                elif k in ("PgDn", " "):
                    self.top += bw * (rows - 1)
                elif k in ("Home", "C-Home"):
                    self.top = 0
                elif k in ("End", "C-End"):
                    self.top = last
                elif k in ("F5", "C-g", "g"):
                    v = ui.prompt(_("Go to offset"), _("&Offset (hex 0x1F0 or decimal):"), "", width=50)
                    off = parse_offset(v or "", self.src.size)
                    if v and off is None:
                        ui.message(_("Go to offset"), _("There is no such offset: %s") % v, error=True)
                    if off is not None:
                        self.top = off
                        self.hl = (off, 1)
                elif k in ("F7", "C-f", "/"):
                    v = ui.prompt(_("Find"), _("&Text or hex bytes (DE AD BE EF):"),
                                  "", width=56)
                    if v:
                        self.needle = parse_needle(v)
                        self._find(self.top if self.hl is None else self.hl[0] + 1, bw)
                elif k in ("S-F7", "n") and self.needle:
                    self._find((self.hl[0] + 1) if self.hl else self.top, bw)
                elif k == "Mouse":
                    import curses
                    from .keys import BUTTON5, read_mouse
                    try:
                        _id, _mx, _my, _z, bs = read_mouse()
                    except curses.error:
                        continue
                    if bs & curses.BUTTON4_PRESSED:
                        self.top -= bw * 3
                    elif bs & BUTTON5:
                        self.top += bw * 3
        finally:
            self.src.close()

    def _find(self, start, bw):
        i = self.src.find(self.needle, start)
        if i < 0 and start > 0:
            i = self.src.find(self.needle, 0)
        if i < 0:
            self.ui.message(_("Find"), _("Not found"))
            return
        self.hl = (i, len(self.needle))
        self.top = i - i % bw - bw * 2

    def draw(self, H, W, bw, rows):
        ui = self.ui
        pal = ui.pal
        ui.background()
        y, x, h, w = 1, 0, H - 2, W
        ui.frame(y, x, h, w, "%s - %s" % (self.title, _("%d bytes") % self.src.size))
        text_attr = pal["dialog"]
        hi = pal["match"]
        data = self.src.read(self.top, bw * rows)
        for i in range(rows):
            off = self.top + i * bw
            chunk = data[i * bw:(i + 1) * bw]
            yy = y + 1 + i
            ui.fill(yy, x + 1, w - 2, text_attr)
            if not chunk:
                continue
            row = format_row(off, chunk, bw)
            ui.put(yy, x + 2, row, text_attr, w - 4)
            if self.hl:
                h0, hn = self.hl
                for j in range(len(chunk)):
                    o = off + j
                    if h0 <= o < h0 + hn:
                        hx = x + 2 + 10 + j * 3 + (j // 8)
                        ax = x + 2 + 10 + bw * 3 + (bw // 8 - 1) + 1 + j
                        if hx + 2 < w - 1:
                            ui.put(yy, hx, "%02X" % chunk[j], hi)
                        if ax < w - 1:
                            ui.put(yy, ax, ascii_char(chunk[j]), hi)
        pos = min(self.top + bw * rows, self.src.size)
        pct = 100 if not self.src.size else pos * 100 // self.src.size
        info = " %08X  %d%%  F5 %s  F7 %s  Esc " % (self.top, pct, _("Goto"), _("Search"))
        ui.put(y + h - 1, x + 2, info, pal["dialog_title"], w - 4)
        ui.refresh()
