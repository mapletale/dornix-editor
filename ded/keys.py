"""Reading keys from curses and turning them into readable names.

Names: 'a', 'Я' (printable characters), 'Enter', 'Tab', 'Backspace', 'Esc',
'C-s', 'M-x', 'F1', 'S-F7', 'C-Left', 'M-S-Up', 'Mouse', 'Resize',
('Paste', text) for pasting from the terminal (bracketed paste).
"""

import curses
import os
import re
import sys
from collections import deque

from .textutil import to_latin

_BASE = {
    curses.KEY_UP: "Up", curses.KEY_DOWN: "Down", curses.KEY_LEFT: "Left",
    curses.KEY_RIGHT: "Right", curses.KEY_HOME: "Home", curses.KEY_END: "End",
    curses.KEY_PPAGE: "PgUp", curses.KEY_NPAGE: "PgDn", curses.KEY_IC: "Ins",
    curses.KEY_DC: "Del", curses.KEY_BACKSPACE: "Backspace", curses.KEY_ENTER: "Enter",
    curses.KEY_BTAB: "S-Tab", curses.KEY_SR: "S-Up", curses.KEY_SF: "S-Down",
    curses.KEY_SLEFT: "S-Left", curses.KEY_SRIGHT: "S-Right", curses.KEY_SHOME: "S-Home",
    curses.KEY_SEND: "S-End", curses.KEY_SPREVIOUS: "S-PgUp", curses.KEY_SNEXT: "S-PgDn",
    curses.KEY_SDC: "S-Del", curses.KEY_SIC: "S-Ins", curses.KEY_RESIZE: "Resize",
    curses.KEY_MOUSE: "Mouse", curses.KEY_A1: "Home", curses.KEY_C1: "End",
    curses.KEY_A3: "PgUp", curses.KEY_C3: "PgDn", curses.KEY_FIND: "Home",
    curses.KEY_SELECT: "End", curses.KEY_B2: "Center",
}
for _n in range(1, 13):
    _BASE[curses.KEY_F0 + _n] = "F%d" % _n
    _BASE[curses.KEY_F0 + _n + 12] = "S-F%d" % _n
    _BASE[curses.KEY_F0 + _n + 24] = "C-F%d" % _n
    _BASE[curses.KEY_F0 + _n + 36] = "C-S-F%d" % _n
    _BASE[curses.KEY_F0 + _n + 48] = "M-F%d" % _n

# PDCurses (the windows-curses package) returns key combinations as its own codes, see PDCurses/curses.h
if sys.platform == "win32":
    for _n in range(1, 13):           # Shift +12, Ctrl +24, Alt +36
        _BASE[curses.KEY_F0 + _n + 36] = "M-F%d" % _n
        _BASE.pop(curses.KEY_F0 + _n + 48, None)
    for _i in range(10):
        _BASE[0x197 + _i] = "M-%d" % _i
    for _i in range(26):
        _BASE[0x1a1 + _i] = "M-" + chr(97 + _i)
    _BASE.update({
        0x1bb: "C-Left", 0x1bc: "C-Right", 0x1bd: "C-PgUp", 0x1be: "C-PgDn",
        0x1bf: "C-Home", 0x1c0: "C-End", 0x1cb: "Enter", 0x1dd: "C-Ins", 0x1de: "M-Del",
        0x1df: "M-Ins", 0x1e0: "C-Up", 0x1e1: "C-Down", 0x1e2: "C-Tab", 0x1e3: "M-Tab",
        0x1e4: "M--", 0x1e5: "M-=", 0x1e6: "M-Home", 0x1e7: "M-PgUp", 0x1e8: "M-PgDn",
        0x1e9: "M-End", 0x1ea: "M-Up", 0x1eb: "M-Down", 0x1ec: "M-Right", 0x1ed: "M-Left",
        0x1ee: "M-Enter", 0x1ef: "Esc", 0x1f0: "M-`", 0x1f1: "M-[", 0x1f2: "M-]",
        0x1f3: "M-;", 0x1f4: "M-'", 0x1f5: "M-,", 0x1f6: "M-.", 0x1f7: "M-/",
        0x1f8: "M-Backspace", 0x1f9: "C-Backspace", 0x20f: "C-Del", 0x210: "M-\\",
        0x211: "C-Enter", 0x212: "Enter", 0x217: "S-Up", 0x218: "S-Down", 0x219: "S-Ins",
        0x21a: "S-Del", 0x223: "S-Up", 0x224: "S-Down",
        0x1ca: "/", 0x1cf: "*", 0x1d0: "-", 0x1d1: "+", 0x213: "/", 0x214: "*",
        0x215: "+", 0x216: "-",
    })


def _win_mods(name):
    """PDCurses reports only one modifier (Shift wins over all). Add the others
    by asking Windows which keys are held down now: Ctrl+Shift+arrow, Alt+Shift+arrow."""
    try:
        import ctypes
        ks = ctypes.windll.user32.GetAsyncKeyState
        ctrl = ks(0x11) & 0x8000
        alt = ks(0x12) & 0x8000
        shift = ks(0x10) & 0x8000
    except Exception:
        return name
    mods = set()
    base = name
    while len(base) > 2 and base[1] == "-" and base[0] in "CMS":
        mods.add(base[0])
        base = base[2:]
    if not mods or len(base) == 1:
        return name
    if ctrl:
        mods.add("C")
    if alt:
        mods.add("M")
    if shift:
        mods.add("S")
    return "".join(m + "-" for m in "CMS" if m in mods) + base


_EXT_NAMES = {"UP": "Up", "DN": "Down", "LFT": "Left", "RIT": "Right", "HOM": "Home",
              "END": "End", "PRV": "PgUp", "NXT": "PgDn", "DC": "Del", "IC": "Ins"}
_EXT_RE = re.compile(r"^k(UP|DN|LFT|RIT|HOM|END|PRV|NXT|DC|IC)(\d)$")
# xterm: modifier = 1 + (Shift=1, Alt=2, Ctrl=4)
_CSI_FINAL = {"A": "Up", "B": "Down", "C": "Right", "D": "Left", "H": "Home", "F": "End",
              "P": "F1", "Q": "F2", "R": "F3", "S": "F4"}
_CSI_TILDE = {"1": "Home", "2": "Ins", "3": "Del", "4": "End", "5": "PgUp", "6": "PgDn",
              "7": "Home", "8": "End", "11": "F1", "12": "F2", "13": "F3", "14": "F4",
              "15": "F5", "17": "F6", "18": "F7", "19": "F8", "20": "F9", "21": "F10",
              "23": "F11", "24": "F12"}


def mods_prefix(m):
    """Numeric xterm modifier -> prefix 'C-M-S-'."""
    m -= 1
    p = ""
    if m & 4:
        p += "C-"
    if m & 2:
        p += "M-"
    if m & 1:
        p += "S-"
    return p


def _int_key(k):
    name = _BASE.get(k)
    if name:
        if sys.platform == "win32" and name[:2] in ("S-", "C-", "M-"):
            return _win_mods(name)
        return name
    try:
        kn = curses.keyname(k).decode("ascii", "replace")
    except (ValueError, curses.error):
        return "Key%d" % k
    m = _EXT_RE.match(kn)
    if m:
        return mods_prefix(int(m.group(2))) + _EXT_NAMES[m.group(1)]
    return kn


def _char_key(ch):
    o = ord(ch)
    if ch in ("\n", "\r"):
        return "Enter"
    if ch == "\t":
        return "Tab"
    if o in (127, 8):
        return "Backspace"
    if o == 0:
        return "C-Space"
    if o < 32:
        if o == 0x1c:
            return "C-\\"
        if o == 0x1d:
            return "C-]"
        if o == 0x1e:
            return "C-^"
        if o == 0x1f:
            return "C-_"
        return "C-" + chr(o + 96)
    return ch


# ncurses with the old mouse interface (macOS) has no fifth button: the wheel turned down
# comes as "the mouse moved", the same as a drag
_OLD_MOUSE = curses.REPORT_MOUSE_POSITION == 0x8000000
BUTTON5 = getattr(curses, "BUTTON5_PRESSED", 0x200000)
_PRESSED = curses.BUTTON1_PRESSED | curses.BUTTON2_PRESSED | curses.BUTTON3_PRESSED
_RELEASED = curses.BUTTON1_RELEASED | curses.BUTTON2_RELEASED | curses.BUTTON3_RELEASED
_held = False       # a mouse button is down


def read_mouse():
    """curses.getmouse(), but the wheel turned down is BUTTON5 everywhere."""
    global _held
    i, x, y, z, state = curses.getmouse()
    if state & _RELEASED:
        _held = False
    elif state & _PRESSED:
        _held = True
    elif _OLD_MOUSE and state == curses.REPORT_MOUSE_POSITION and not _held:
        state = BUTTON5         # without a button the terminal does not report moving
    return i, x, y, z, state


class KeyReader:
    def __init__(self, win):
        self.win = win
        self.pending = deque()
        self._tty_size = None

    def _get(self, timeout):
        k = self._get_one(timeout)
        if isinstance(k, str) and "\ud800" <= k <= "\udbff":
            # Windows delivers an emoji as two halves; apart they could not be saved
            low = self._get_one(50)
            if isinstance(low, str) and "\udc00" <= low <= "\udfff":
                return (k + low).encode("utf-16-le", "surrogatepass").decode("utf-16-le")
            return low
        return k

    def _get_one(self, timeout):
        self.win.timeout(timeout)
        try:
            return self.win.get_wch()
        except curses.error:
            return None
        except KeyboardInterrupt:
            return "\x03"

    app = None
    playing = 0     # how many macro keys are still queued
    private = False # a password is being typed: keep it out of the macro

    def read(self, timeout=-1):
        """Read one key. Return a name, ('Paste', text) or None."""
        if self.pending:
            if self.playing:
                self.playing -= 1       # macro keys come first, see interrupted()
            return self.pending.popleft()
        k = self._read(timeout)
        rec = getattr(self.app, "recording", None)
        if rec is not None and not self.private and k is not None and k not in ("Mouse", "Resize"):
            rec.append(k)
        return k

    def stop(self):
        """Drop the macro keys that are still queued."""
        if self.playing:
            self.pending.clear()
            self.playing = 0

    def interrupted(self):
        """While a macro plays: did the user press Esc? Other keys wait for the end of it."""
        k = self._read(0)
        if k is not None and k != "Esc":
            self.pending.append(k)
        return k == "Esc"

    def play(self, keys):
        self.pending.extend(keys)
        self.playing += len(keys)

    def _check_size(self):
        """Resize the screen if curses has missed it.

        curses looks for a resize only while it draws or waits: one that came in between
        would stay unnoticed until the next key.
        """
        if sys.platform == "win32" or "LINES" in os.environ or "COLUMNS" in os.environ:
            return
        try:
            cols, rows = size = os.get_terminal_size(sys.__stdout__.fileno())
        except (OSError, ValueError, AttributeError):
            return
        if size == self._tty_size:
            return
        self._tty_size = size
        if rows > 0 and cols > 0 and (rows, cols) != self.win.getmaxyx():
            try:
                curses.resizeterm(rows, cols)       # the next key is KEY_RESIZE
            except curses.error:
                pass

    def _read(self, timeout):
        if timeout < 0 or timeout >= 1000:
            self._check_size()
        k = self._get(timeout)
        if k is None:
            return None
        if isinstance(k, int):
            return _int_key(k)
        if k != "\x1b":
            return _char_key(k)
        return self._escape()

    def _escape(self):
        k = self._get(30)
        if k is None:
            return "Esc"
        if isinstance(k, int):
            name = _int_key(k)
            if name in ("Resize", "Mouse"):     # not Alt+: Esc, and then something else happened
                self.pending.append(name)
                return "Esc"
            return name if name.startswith("M-") else "M-" + name
        if k == "\x1b":
            # two Esc in a row are two key presses (for example Esc and then Alt+X while
            # the editor was busy); push the second one back into the queue
            try:
                curses.unget_wch(k)
            except (curses.error, AttributeError):
                pass
            return "Esc"
        if k in "[O":
            seq = self._read_seq(k)
            if seq is not None:
                return seq
            return "M-" + to_latin(k)
        name = _char_key(k)
        if len(name) == 1:
            ch = to_latin(name)
            if ch.isupper():
                ch = "S-" + ch.lower()
            return "M-" + ch
        return "M-" + name

    def _read_seq(self, intro):
        chars = []
        while True:
            k = self._get(30)
            if k is None:
                break
            if isinstance(k, int):
                self.pending.append(_int_key(k))
                break
            chars.append(k)
            if "\x40" <= k <= "\x7e":
                break
            if len(chars) > 16:
                break
        if not chars:
            return None
        body = "".join(chars)
        if intro == "[" and body == "200~":
            return ("Paste", self._read_paste())
        final = body[-1]
        params = body[:-1]
        if intro == "O":
            return _CSI_FINAL.get(final, "Unknown")
        parts = params.split(";") if params else []
        mod = 1
        if len(parts) >= 2 and parts[1].isdigit():
            mod = int(parts[1])
        if final == "~" and parts:
            base = _CSI_TILDE.get(parts[0])
            if base:
                return mods_prefix(mod) + base
        elif final in _CSI_FINAL:
            return mods_prefix(mod) + _CSI_FINAL[final]
        elif final == "Z":
            return "S-Tab"
        return "Unknown"

    def _read_paste(self):
        buf = []
        end = "\x1b[201~"
        tail = ""
        idle = 0
        while idle < 60:         # over a slow connection a paste comes in pieces
            k = self._get(50)
            if k is None:
                idle += 1
                continue
            idle = 0
            if isinstance(k, int):
                name = _int_key(k)
                if name == "Enter":
                    buf.append("\n")
                continue
            buf.append(k)
            tail = (tail + k)[-len(end):]
            if tail == end:
                del buf[-len(end):]
                break
        return "".join(buf).replace("\r\n", "\n").replace("\r", "\n")
