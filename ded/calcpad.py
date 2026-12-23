"""Calculator window with buttons, for the mouse and for the keyboard."""

import curses
import re

from . import calc, clipboard
from .i18n import _
from .keys import read_mouse
from .ui import clip_left

KEYS = [["C", "←", "%", "/"],
        ["7", "8", "9", "*"],
        ["4", "5", "6", "-"],
        ["1", "2", "3", "+"],
        ["0", ".", "±", "="]]
FLAT = [k for row in KEYS for k in row]
SHOWN = {"*": "×", "/": "÷"}
OPERATORS = "+-*/^%"
TILE_W, GAP = 7, 1
WIDTH = 4 * TILE_W + 3 * GAP + 6
_LAST_NUMBER = re.compile(r"(?:\(-((?:\d|[.,])+)\)|((?:\d|[.,])+))$")


class Calculator:
    """What the keys do, without the screen."""

    def __init__(self, expr=""):
        self.expr = expr
        self.done = False           # "=" was pressed: the answer is what counts now

    def result(self):
        """The answer as text, or None while the expression is not complete."""
        try:
            return calc.fmt(*calc.evaluate(self.expr))
        except calc.CalcError:
            return None

    def press(self, key):
        if key == "C":
            self.expr, self.done = "", False
        elif key == "←":
            if not self.done:
                self.expr = self.expr[:-1]
            self.done = False
        elif key == "=":
            self.done = self.result() is not None
            return self.done
        elif key == "±":
            self._continue()
            self._change_sign()
        else:
            if self.done and key in OPERATORS:
                self._continue()
                if key == "^" and self.expr.startswith("-"):
                    self.expr = "(%s)" % self.expr      # the answer is squared with its sign
            elif self.done:
                self.expr, self.done = "", False
            if key in ".,":
                key = self._point()
            if len(self.expr) < calc.MAX_EXPR:
                self.expr += key
        return True

    def _continue(self):
        if self.done:
            self.expr, self.done = self.result(), False

    def _point(self):
        """Keep to the decimal comma or point used so far."""
        if re.search(r"[a-z]\(", self.expr):
            return "."
        return "," if re.search(r"\d,\d", self.expr) else "."

    def _change_sign(self):
        e = self.expr
        m = _LAST_NUMBER.search(e)
        if not m:
            return
        if m.group(1):
            self.expr = e[:m.start()] + m.group(1)
        elif e[:m.start()] == "-":
            self.expr = m.group(2)
        elif m.start() == 0:
            self.expr = "-" + e
        else:
            self.expr = e[:m.start()] + "(-%s)" % m.group(2)


def fits(ui):
    H, W = ui.size()
    return H >= 14 and W >= WIDTH + 2


class CalcPad:
    def __init__(self, ui, expr="", history=()):
        self.ui = ui
        self.calc = Calculator(expr)
        self.history = list(history)
        self.hist = -1
        self.focus = None           # button chosen with the arrows
        self.lit = None             # button that was just pressed
        self.used = []              # expressions that were calculated
        self.error = False
        self.zones = []             # (y1, y2, x1, x2, key) for the mouse

    def run(self):
        """Return ("ins" or "copy", answer), or None if the window was closed."""
        ui = self.ui
        while True:
            self._draw()
            k = ui.read_key()
            self.error = False
            if isinstance(k, tuple) or k == "C-v":
                text = k[1] if isinstance(k, tuple) else clipboard.paste() or ""
                self.lit = None
                for ch in " ".join(text.split())[:calc.MAX_EXPR]:
                    self._key(ch)
                continue
            if k == "Esc" or k == "F10":
                return None
            if k == "Mouse":
                k = self._clicked()
                if k is None:
                    continue
                self.focus = None
            elif k in ("Left", "Right", "Up", "Down"):
                self._move(k)
                continue
            elif k in ("PgUp", "PgDn"):
                self._recall(1 if k == "PgUp" else -1)
                continue
            elif k == " " and self.focus is not None:
                k = FLAT[self.focus]
            elif k == "Enter":
                k = "=" if self.focus is None else FLAT[self.focus]
            elif k == "Backspace":
                k, self.focus = "←", None
            elif k == "Del":
                k, self.focus = "C", None
            elif len(k) == 1:
                self.focus = None
            action = {"Ins": "ins", "C-c": "copy", "C-Ins": "copy"}.get(k, k)
            if action in ("ins", "copy"):
                res = self.calc.result()
                if res is not None:
                    self._remember()
                    return action, res
                self.error = True
            elif action == "close":
                return None
            elif len(k) == 1:
                self._key(k)

    def _key(self, ch):
        ch = {"×": "*", "·": "*", "÷": "/", "−": "-"}.get(ch, ch)
        self.lit = FLAT.index(ch) if ch in FLAT else None
        if ch < " ":
            return
        if ch == "=":
            self.error = not self.calc.press("=")
            if not self.error:
                self._remember()
        else:
            self.hist = -1
            self.calc.press(ch)

    def _remember(self):
        e = self.calc.expr
        if e not in self.used:
            self.used.append(e)
        if e in self.history:
            self.history.remove(e)
        self.history.insert(0, e)

    def _recall(self, step):
        i = max(0, min(self.hist + step, len(self.history) - 1))
        if self.history:
            self.hist = i
            self.calc.expr, self.calc.done = self.history[i], False

    def _move(self, k):
        self.lit = None
        if self.focus is None:
            self.focus = FLAT.index("5")
            return
        r, c = divmod(self.focus, 4)
        dr, dc = {"Left": (0, -1), "Right": (0, 1), "Up": (-1, 0), "Down": (1, 0)}[k]
        self.focus = (r + dr) % 5 * 4 + (c + dc) % 4

    def _clicked(self):
        try:
            _id, mx, my, _z, bs = read_mouse()
        except curses.error:
            return None
        if bs & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED | curses.BUTTON1_DOUBLE_CLICKED):
            for y1, y2, x1, x2, key in self.zones:
                if y1 <= my < y2 and x1 <= mx < x2:
                    return key
        return None

    # ---------------------------------------------------------- drawing
    def _draw(self):
        ui, pal = self.ui, self.ui.pal
        H, _W = ui.size()
        tall = pal.tiles and H >= 23            # three screen lines for a button
        step = 3 if tall else 2 if H >= 19 else 1
        ui.background()
        y, x, h, w = ui.centered_box(5 * step + (7 if step == 1 else 6), WIDTH)
        ui.frame(y, x, h, w, _("Calculator"))
        self.zones = []
        self._draw_display(y + 1, x + 3, w - 6)
        top = y + 3 if tall else y + 4
        for i, key in enumerate(FLAT):
            r, c = divmod(i, 4)
            self._draw_button(top + r * step, x + 3 + c * (TILE_W + GAP), i, key, tall)
        self._draw_actions(y + h - 2, x + 3, w - 6)
        ui.refresh()

    def _draw_display(self, y, x, w):
        ui, pal = self.ui, self.ui.pal
        c = self.calc
        expr = c.expr.replace("**", "^").replace("*", "×").replace("/", "÷")
        res = c.result()
        small = expr + (" =" if c.done else "")
        ui.fill(y, x, w, pal["input"])
        ui.fill(y + 1, x, w, pal["input_focus"])
        small = clip_left(small, w - 2)
        ui.put(y, x + w - 1 - len(small), small, pal["input"])
        if self.error:
            big, attr = _("Cannot calculate"), pal["error"]
            ui.fill(y + 1, x, w, attr)
        else:
            big, attr = "= " + res if res is not None else "" if expr else "0", pal["input_focus"]
        big = clip_left(big, w - 2)
        ui.put(y + 1, x + w - 1 - len(big), big, attr)

    def _draw_button(self, y, x, i, key, tall):
        ui, pal = self.ui, self.ui.pal
        role = "calc_num" if key.isdigit() or key in ".±" else "calc_eq" if key == "=" else "calc_op"
        if i in (self.focus, self.lit):
            role = "button_sel"
        label = SHOWN.get(key, key)
        if tall:
            ui.put(y, x, "▄" * TILE_W, pal[role + "_edge"])
            ui.put(y + 1, x, label.center(TILE_W), pal[role])
            ui.put(y + 2, x, "▀" * TILE_W, pal[role + "_edge"])
            self.zones.append((y, y + 3, x, x + TILE_W, key))
        else:
            ui.put(y, x, "[" + label.center(TILE_W - 2) + "]", pal[role])
            self.zones.append((y, y + 1, x, x + TILE_W, key))

    def _draw_actions(self, y, x, w):
        ui, pal = self.ui, self.ui.pal
        names = [(_("Ins insert"), "ins"), (_("^C copy"), "copy"), (_("Esc close"), "close")]
        gap = max(1, (w - sum(len(n) for n, _k in names)) // 2)
        for name, key in names:
            n = ui.put(y, x, name, pal["dialog_hot"])
            self.zones.append((y, y + 1, x, x + n, key))
            x += n + gap
