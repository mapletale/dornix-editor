"""Чтение клавиш из curses и приведение их к понятным именам.

Имена: 'a', 'Я' (печатные символы), 'Enter', 'Tab', 'Backspace', 'Esc',
'C-s', 'M-x', 'F1', 'S-F7', 'C-Left', 'M-S-Up', 'Mouse', 'Resize',
('Paste', текст) для вставки из терминала (bracketed paste).
"""

import curses
import re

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

_EXT_NAMES = {"UP": "Up", "DN": "Down", "LFT": "Left", "RIT": "Right", "HOM": "Home",
              "END": "End", "PRV": "PgUp", "NXT": "PgDn", "DC": "Del", "IC": "Ins"}
_EXT_RE = re.compile(r"^k(UP|DN|LFT|RIT|HOM|END|PRV|NXT|DC|IC)(\d)$")
# xterm: модификатор = 1 + (Shift=1, Alt=2, Ctrl=4)
_CSI_FINAL = {"A": "Up", "B": "Down", "C": "Right", "D": "Left", "H": "Home", "F": "End",
              "P": "F1", "Q": "F2", "R": "F3", "S": "F4"}
_CSI_TILDE = {"1": "Home", "2": "Ins", "3": "Del", "4": "End", "5": "PgUp", "6": "PgDn",
              "7": "Home", "8": "End", "11": "F1", "12": "F2", "13": "F3", "14": "F4",
              "15": "F5", "17": "F6", "18": "F7", "19": "F8", "20": "F9", "21": "F10",
              "23": "F11", "24": "F12"}


def mods_prefix(m):
    """Числовой модификатор xterm -> префикс 'C-M-S-'."""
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


class KeyReader:
    def __init__(self, win):
        self.win = win
        self.pending = []

    def _get(self, timeout):
        self.win.timeout(timeout)
        try:
            return self.win.get_wch()
        except curses.error:
            return None
        except KeyboardInterrupt:
            return "\x03"

    app = None
    playing = 0     # сколько клавиш макроса ещё в очереди

    def read(self, timeout=-1):
        """Прочитать одну клавишу. Вернуть имя, ('Paste', text) или None."""
        if self.pending:
            if self.playing:
                self.playing -= 1
            return self.pending.pop(0)
        k = self._read(timeout)
        rec = getattr(self.app, "recording", None)
        if rec is not None and k is not None and k not in ("Mouse", "Resize"):
            rec.append(k)
        return k

    def play(self, keys):
        self.pending.extend(keys)
        self.playing += len(keys)

    def _read(self, timeout):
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
            return name if name.startswith("M-") else "M-" + name
        if k == "\x1b":
            # два Esc подряд - это два нажатия (например, Esc и сразу Alt+X, пока
            # редактор был занят); второй возвращаем в очередь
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
            if ch.isalpha():
                ch = ch.lower() if ch.islower() or not ch.isupper() else "S-" + ch.lower()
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
            if "\x40" <= k <= "\x7e" and not (intro == "O" and False):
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
        while idle < 10:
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
        text = "".join(buf).replace("\r\n", "\n").replace("\r", "\n")
        return text
