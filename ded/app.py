"""Главный модуль: окно редактора, меню, обработка клавиш."""

import argparse
import curses
import locale
import os
import sys
import time

from . import __version__, boxdraw, clipboard, config, encodings
from .buffer import Buffer
from .document import Document, Settings
from .helptext import help_text
from .i18n import _, N_, LANGUAGES, set_language, get_language
from .keys import KeyReader
from .textutil import cells, x_to_col, display_width
from .themes import Palette, THEMES, THEME_ORDER
from .ui import UI, clip, clip_left, hot_match, parse_hot, _BUTTON5

MOVE_KEYS = {"Left", "Right", "Up", "Down", "Home", "End", "PgUp", "PgDn"}
DRAW_STYLES = [(1, N_("single ─")), (2, N_("double ═")), (0, N_("eraser"))]

SYMBOLS = (
    "─│┌┐└┘├┤┬┴┼═║╔╗╚╝╠╣╦╩╬╒╓╕╖╘╙╛╜╞╟╡╢╤╥╧╨╪╫"
    "╭╮╰╯░▒▓█▀▄▌▐■□▪▫▲►▼◄△▷▽◁●○◆◇◊"
    "«»„“”‘’—–…№§¶†‡•·°±×÷≈≠≤≥∞√∑∏∫∂∆∇∈∉∩∪⊂⊃"
    "←↑→↓↔↕⇐⇑⇒⇓⇔©®™€₽$£¥¢¤µ½¼¾²³¹‰ ✓✔✗✘★☆♠♣♥♦♪♫☺☻☼♂♀⌂"
    "αβγδεζηθικλμνξοπρστυφχψωΔΘΛΞΠΣΦΨΩ"
)


def _ensure_utf8_locale():
    """Включить локаль с UTF-8, чтобы ввод и вывод кириллицы работали без кракозябр."""
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    enc = (locale.getlocale(locale.LC_CTYPE)[1] or locale.getpreferredencoding(False) or "").lower()
    if "utf" in enc.replace("-", ""):
        return
    for name in ("C.UTF-8", "C.utf8", "en_US.UTF-8", "ru_RU.UTF-8", "UTF-8"):
        try:
            locale.setlocale(locale.LC_CTYPE, name)
            os.environ["LC_CTYPE"] = name
            return
        except locale.Error:
            continue


class Pane:
    def __init__(self, doc):
        self.doc = doc
        self.top = doc.top
        self.left = doc.left
        self.y = 0
        self.h = 0
        self.text_x = 0
        self.text_w = 0


class App:
    def __init__(self, args):
        self.args = args
        self.cfg = config.load_config()
        self.state = config.State()
        self.settings = Settings(tab_width=self.cfg["tab_width"],
                                 expand_tabs=self.cfg["expand_tabs"],
                                 auto_indent=self.cfg["auto_indent"],
                                 right_margin=self.cfg["right_margin"],
                                 auto_wrap=self.cfg["auto_wrap"])
        self.docs = []
        self.panes = []
        self.active = 0
        self.pal = Palette()
        self.ui = UI(self)
        self.clip = ("", False)
        self.msg = None
        self.msg_time = 0
        self.search = {"query": "", "replace": "", "case": False, "word": False,
                       "regex": False, "backward": False}
        self.draw_mode = False
        self.draw_style = 0
        self.follow = True
        self.running = True
        self.split = False
        self.menu_x = []
        self.tab_x = []
        self.fkey_x = []
        self.drag = False
        self.last_click = (0, -1, -1)
        self.cursor_shape = None
        self.menus = self._build_menus()

    # ================================================================ запуск
    def run(self):
        _ensure_utf8_locale()
        os.environ.setdefault("ESCDELAY", "25")
        try:
            curses.wrapper(self._main)
        except Exception:
            self._emergency_save()
            raise
        finally:
            try:
                self.state.save()
            except Exception:
                pass

    def _emergency_save(self):
        saved = []
        for d in self.docs:
            if d.buf.modified:
                base = d.buf.path or os.path.join(os.path.expanduser("~"), "ded-unnamed.txt")
                path = base + ".ded-recover"
                try:
                    with open(path, "wb") as f:
                        f.write(d.buf.text().encode("utf-8"))
                    saved.append(path)
                except OSError:
                    pass
        if saved:
            sys.stderr.write(_("ded: crashed. Unsaved texts were written to:\n  ")
                             + "\n  ".join(saved) + "\n")

    def _main(self, scr):
        self.scr = scr
        curses.raw()
        curses.noecho()
        scr.keypad(True)
        try:
            curses.set_escdelay(25)
        except AttributeError:
            pass
        if curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors()
            except curses.error:
                pass
        self.pal.apply(self.cfg["theme"])
        self.keys = KeyReader(scr)
        self._setup_mouse()
        self._bracketed_paste(True)
        try:
            self._open_initial()
            self.loop()
        finally:
            self._bracketed_paste(False)
            self._set_cursor_shape(None)
            if self.cfg["mouse"]:
                self._tty_write("\x1b[?1002l")

    def _tty_write(self, s):
        try:
            sys.stdout.flush()
            os.write(sys.stdout.fileno(), s.encode("ascii"))
        except OSError:
            pass

    def _bracketed_paste(self, on):
        self._tty_write("\x1b[?2004h" if on else "\x1b[?2004l")

    def _setup_mouse(self):
        if self.cfg["mouse"]:
            curses.mousemask(curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION)
            curses.mouseinterval(0)
            self._tty_write("\x1b[?1002h")
        else:
            curses.mousemask(0)
            self._tty_write("\x1b[?1002l")

    CURSORS = [("block", N_("Block (steady)")), ("blink_block", N_("Block (blinking)")),
               ("underline", N_("Underline")), ("bar", N_("Vertical bar")),
               ("terminal", N_("Terminal default"))]

    def _set_cursor_shape(self, shape):
        """Форма курсора: block, blink_block, underline, bar, None (как было в терминале)."""
        if shape == "terminal":
            shape = None
        if shape == self.cursor_shape:
            return
        self.cursor_shape = shape
        if os.environ.get("TERM", "").startswith("linux"):
            # консоль Linux понимает свой вариант: ESC [ ? N c
            seq = {None: "\x1b[?0c", "block": "\x1b[?8c", "blink_block": "\x1b[?8c",
                   "underline": "\x1b[?2c", "bar": "\x1b[?2c"}[shape]
        else:
            seq = {None: "\x1b[0 q", "block": "\x1b[2 q", "blink_block": "\x1b[1 q",
                   "underline": "\x1b[4 q", "bar": "\x1b[6 q"}[shape]
        self._tty_write(seq)

    def _open_initial(self):
        goto = None
        files = []
        for a in self.args.files:
            if a.startswith("+") and a[1:].isdigit():
                goto = int(a[1:])
            else:
                files.append(a)
        for f in files:
            line = None
            if not os.path.exists(f) and ":" in f:
                base, _x, num = f.rpartition(":")
                if num.isdigit() and os.path.exists(base):
                    f, line = base, int(num)
            if os.path.isdir(f):
                path = self.ui.file_dialog(_("Open file"), f)
                if path:
                    self.open_path(path)
                continue
            self.open_path(f, self.args.encoding, quiet=True)
            if line:
                self.doc.goto_line(line)
        if not self.docs:
            self.new_doc()
        if goto:
            self.doc.goto_line(goto)

    # ================================================================ документы
    @property
    def pane(self):
        return self.panes[self.active]

    @property
    def doc(self):
        return self.panes[self.active].doc

    def _add_doc(self, doc):
        cur = self.doc if self.panes else None
        # заменяем пустой безымянный документ
        if cur is not None and cur.buf.path is None and not cur.buf.modified and \
                len(cur.lines) == 1 and cur.lines[0] == "":
            i = self.docs.index(cur)
            self.docs[i] = doc
            for p in self.panes:
                if p.doc is cur:
                    p.doc = doc
                    p.top = p.left = 0
        else:
            self.docs.append(doc)
            self.show_doc(doc)
        if not self.panes:
            self.panes = [Pane(doc)]
            self.active = 0

    def show_doc(self, doc):
        if not self.panes:
            self.panes = [Pane(doc)]
            return
        p = self.pane
        p.doc.top, p.doc.left = p.top, p.left
        p.doc = doc
        p.top, p.left = doc.top, doc.left
        self.follow = True

    def new_doc(self):
        d = Document(Buffer(), self.settings)
        self._add_doc(d)
        return d

    def open_path(self, path, codec=None, quiet=False):
        path = os.path.abspath(os.path.expanduser(path))
        for d in self.docs:
            if d.buf.path and os.path.abspath(d.buf.path) == path:
                self.show_doc(d)
                return d
        buf = Buffer(path)
        if os.path.exists(path):
            if os.path.isdir(path):
                p = self.ui.file_dialog(_("Open file"), path)
                return self.open_path(p) if p else None
            try:
                buf.load(path, codec)
            except (OSError, LookupError) as e:
                self.ui.message(_("Error"), _("Cannot open file:\n%s\n%s") % (path, e), error=True)
                return None
            msg = _("Opened: %s (%s)") % (buf.name, encodings.short_name(buf.encoding))
        else:
            if codec:
                buf.encoding = codec
            msg = _("New file: %s") % buf.name
        d = Document(buf, self.settings)
        pos = self.state.position(path)
        if pos:
            d.set_cursor(pos[0], pos[1])
            d.top = max(0, d.r - 5)
        self._add_doc(d)
        self.state.touch(path)
        self.message(msg)
        return d

    def close_doc(self, doc=None):
        doc = doc or self.doc
        if doc.buf.modified:
            r = self.ui.confirm(_("Close"), _("Save changes to \"%s\"?") % doc.buf.name,
                                ((_("&Yes"), "yes"), (_("&No"), "no"), (_("&Cancel"), None)), cancel=None)
            if r is None:
                return False
            if r == "yes" and not self.save_doc(doc):
                return False
        self._remember(doc)
        i = self.docs.index(doc)
        self.docs.remove(doc)
        if not self.docs:
            self.docs.append(Document(Buffer(), self.settings))
        repl = self.docs[min(i, len(self.docs) - 1)]
        for p in self.panes:
            if p.doc is doc:
                p.doc = repl
                p.top, p.left = repl.top, repl.left
        return True

    def _remember(self, doc):
        if doc.buf.path:
            self.state.touch(doc.buf.path, (doc.r, doc.c))

    # ================================================================ сохранение
    def save_doc(self, doc=None, path=None):
        doc = doc or self.doc
        buf = doc.buf
        if path is None and buf.path is None:
            return self.save_as(doc)
        target = path or buf.path
        try:
            buf.encode()
        except UnicodeEncodeError as e:
            bad = e.object[e.start:e.end]
            r = self.ui.confirm(_("Encoding"),
                                _("Character \"%(ch)s\" cannot be written in %(enc)s.\nSave as UTF-8?")
                                % {"enc": encodings.short_name(buf.encoding), "ch": bad[:10]},
                                ((_("&Yes, UTF-8"), True), (_("&Cancel"), False)), cancel=False)
            if not r:
                return False
            buf.encoding = "utf-8"
        try:
            buf.save(target, backup=self.cfg["backup"])
        except OSError as e:
            r = self.ui.confirm(_("Write error"), _("Cannot save file:\n%s\n%s\n\nSave under another name?")
                                % (target, e.strerror or e), ((_("&Yes"), True), (_("&No"), False)), cancel=False)
            if r:
                return self.save_as(doc)
            return False
        self.state.touch(target, (doc.r, doc.c))
        self.message(_("Saved: %s  (%d lines, %s)") % (buf.name, len(buf.lines),
                                                      encodings.short_name(buf.encoding)))
        return True

    def save_as(self, doc=None):
        doc = doc or self.doc
        d = os.path.dirname(doc.buf.path) if doc.buf.path else os.getcwd()
        name = os.path.basename(doc.buf.path) if doc.buf.path else ""
        path = self.ui.file_dialog(_("Save as"), d, name, must_exist=False)
        if not path:
            return False
        if os.path.exists(path) and path != doc.buf.path:
            if not self.ui.confirm(_("Save as"), _("File \"%s\" already exists.\nReplace it?")
                                   % os.path.basename(path), cancel=False):
                return False
        return self.save_doc(doc, path)

    # ================================================================ сообщения
    def message(self, text, error=False):
        self.msg = (text, error)
        self.msg_time = time.monotonic()

    # ================================================================ отрисовка
    def layout(self):
        H, W = self.scr.getmaxyx()
        y = 1
        self.tabs_y = None
        if len(self.docs) > 1:
            self.tabs_y = 1
            y = 2
        bottom = H - 1 - (1 if self.cfg["fkey_bar"] else 0)
        self.status_y = bottom
        self.fkey_y = H - 1 if self.cfg["fkey_bar"] else None
        total = max(1, bottom - y)
        if self.split and len(self.panes) == 2:
            h0 = max(1, (total - 1) // 2)
            self.panes[0].y, self.panes[0].h = y, h0
            self.divider_y = y + h0
            self.panes[1].y, self.panes[1].h = y + h0 + 1, max(1, total - h0 - 1)
        else:
            self.divider_y = None
            self.pane.y, self.pane.h = y, total
        return H, W

    def draw(self, show_cursor=True):
        scr = self.scr
        H, W = self.layout()
        if H < 4 or W < 20:
            scr.erase()
            self.ui.put(0, 0, _("Window too small"), 0)
            scr.refresh()
            return
        self.draw_menubar(W)
        if self.tabs_y is not None:
            self.draw_tabs(W)
        panes = self.panes if self.split else [self.pane]
        cur = None
        for p in panes:
            c = self.draw_pane(p, W, p is self.pane)
            if p is self.pane:
                cur = c
        if self.divider_y is not None:
            self.draw_divider(W)
        self.draw_status(W)
        if self.fkey_y is not None:
            self.draw_fkeys(W)
        if show_cursor:
            self._set_cursor_shape(self.cfg["cursor"])
            self.ui.refresh(cur)

    def draw_menubar(self, W):
        p = self.pal
        self.ui.fill(0, 0, W, p["menu"])
        titles = [parse_hot(t)[0] for t, _x in self.menus]
        total = sum(display_width(t) for t in titles)
        right = time.strftime("%H:%M")
        # отступы сжимаются на узком экране; часы и имя - только если есть место
        pad = 2 if total + 2 * len(titles) + 1 <= W - len(right) - 2 else 1
        show_clock = total + pad * len(titles) + 1 <= W - len(right) - 2
        x = 0 if pad == 1 else 1
        self.menu_x = []
        for title, _x in self.menus:
            text = parse_hot(title)[0]
            w = display_width(text) + pad
            if x + w > W:
                break
            self.ui.put_hot(0, x + pad // 2 + (pad == 1), title, p["menu"], p["menu_hot"])
            self.menu_x.append((x, x + w))
            x += w
        if show_clock:
            self.ui.put(0, W - len(right) - 1, right, p["menu"])
            if W - x > len(right) + 8:
                self.ui.put(0, W - len(right) - 6, "ded", p["menu_dis"])

    def draw_tabs(self, W):
        p = self.pal
        y = self.tabs_y
        self.ui.fill(y, 0, W, p["tabs"])
        items = []
        for i, d in enumerate(self.docs):
            label = " %s%s %s " % ("%d:" % (i + 1) if i < 9 else "", d.buf.name,
                                   "*" if d.buf.modified else "")
            items.append((label.rstrip() + " ", d))
        widths = [display_width(l) + 1 for l, _x in items]
        act = self.docs.index(self.doc) if self.doc in self.docs else 0
        start = 0
        while sum(widths[start:act + 1]) > W and start < act:
            start += 1
        x = 0
        self.tab_x = []
        for i in range(start, len(items)):
            label, d = items[i]
            a = p["tab_active"] if d is self.doc else p["tabs"]
            n = self.ui.put(y, x, label, a)
            if d.buf.modified:
                idx = label.rfind("*")
                self.ui.put(y, x + display_width(label[:idx]), "*",
                            p["tab_mod"] if d is not self.doc else p["tab_active"] | 0)
            self.tab_x.append((x, x + n, d))
            x += n
            self.ui.put(y, x, "│", p["tabs"])
            x += 1
            if x >= W:
                break

    def draw_divider(self, W):
        p = self.pal
        d = self.panes[1].doc
        self.ui.fill(self.divider_y, 0, W, p["status"])
        self.ui.put(self.divider_y, 1, "══ " + d.buf.name + " ", p["status"])

    def _scroll_to_cursor(self, pane):
        d = pane.doc
        h, w = pane.h, pane.text_w
        if d.r < pane.top:
            pane.top = d.r
        elif d.r >= pane.top + h:
            pane.top = d.r - h + 1
        cx = d.vx()
        if cx < pane.left:
            pane.left = max(0, cx - w // 4)
        elif cx >= pane.left + w:
            pane.left = cx - w + 1 + w // 4

    def draw_pane(self, pane, W, active):
        p = self.pal
        d = pane.doc
        tw = self.settings.tab_width
        n = len(d.lines)
        gw = len(str(n)) + 2 if self.cfg["line_numbers"] else 0
        gw = max(gw, 5) if gw else 0
        pane.text_x = gw
        pane.text_w = max(1, W - gw)
        if active and self.follow:
            self._scroll_to_cursor(pane)
        pane.top = max(0, min(pane.top, n - 1))
        show_ws = self.cfg["show_whitespace"]
        margin = self.settings.right_margin if (self.cfg["show_margin"] or self.settings.auto_wrap) else None
        # выделение
        sel_stream = sel_col = None
        if d.has_sel():
            if d.colsel:
                sel_col = d.col_rect()
            else:
                sel_stream = d.sel_range()
        left = pane.left
        right = left + pane.text_w
        for i in range(pane.h):
            r = pane.top + i
            y = pane.y + i
            if r >= n:
                self.ui.fill(y, 0, W, p["text"])
                continue
            is_cur = active and r == d.r and self.cfg["highlight_line"] and not d.has_sel()
            base = p["curline"] if is_cur else p["text"]
            spec = p["special_cur"] if is_cur else p["special"]
            if gw:
                num = str(r + 1).rjust(gw - 1) + " "
                self.ui.put(y, 0, num, p["linenum_cur"] if (active and r == d.r) else p["linenum"])
            line = d.lines[r]
            s = e = -1
            eol_sel = False
            cx1 = cx2 = -1
            if sel_stream:
                (r1, c1), (r2, c2) = sel_stream
                if r1 <= r <= r2:
                    s = c1 if r == r1 else 0
                    e = c2 if r == r2 else len(line)
                    eol_sel = r < r2
            elif sel_col:
                r1, r2, x1, x2 = sel_col
                if r1 <= r <= r2:
                    cx1, cx2 = x1, x2
            segs = []
            last_x = left
            for idx, x, w, txt, special in cells(line, tw, show_ws):
                if x + w <= left:
                    continue
                if x >= right:
                    break
                if w == 0:
                    if segs:
                        segs[-1][0].append(txt)
                    continue
                if cx1 >= 0:
                    insel = cx1 <= x < cx2
                else:
                    insel = s <= idx < e
                attr = p["sel"] if insel else (spec if special else base)
                if x < left:
                    txt = " " * (x + w - left)
                    w = x + w - left
                elif x + w > right:
                    txt = (txt if txt.isspace() else " " * w)[: right - x]
                    w = right - x
                if segs and segs[-1][1] == attr:
                    segs[-1][0].append(txt)
                    segs[-1][2] += w
                else:
                    segs.append([[txt], attr, w])
                last_x = max(last_x, x + w if x >= left else left + w)
            sx = pane.text_x
            for parts, attr, w in segs:
                self.ui.put(y, sx, "".join(parts), attr)
                sx += w
            # остаток строки
            rest_x = pane.text_x + (last_x - left)
            rest_w = W - rest_x
            if rest_w > 0:
                self.ui.fill(y, rest_x, rest_w, base)
                if eol_sel and last_x >= left:
                    self.ui.fill(y, rest_x, 1, p["sel"])
                if cx1 >= 0:
                    a1 = max(cx1, last_x)
                    if cx2 > a1:
                        sx1 = pane.text_x + a1 - left
                        self.ui.fill(y, sx1, min(cx2 - a1, W - sx1), p["sel"])
                if margin is not None and left <= margin < right and margin >= last_x:
                    self.ui.put(y, pane.text_x + margin - left, "│", p["margin"])
        if not active:
            return None
        cy = pane.y + d.r - pane.top
        cx = pane.text_x + d.vx() - pane.left
        if pane.y <= cy < pane.y + pane.h and pane.text_x <= cx < W:
            if self.draw_mode:
                try:
                    self.scr.chgat(cy, cx, 1, p["draw_cursor"])
                except curses.error:
                    pass
            return (cy, cx)
        return None

    def draw_status(self, W):
        p = self.pal
        y = self.status_y
        d = self.doc
        b = d.buf
        self.ui.fill(y, 0, W, p["status"])
        parts = []   # (текст, цвет, приоритет: чем больше, тем раньше убираем на узком экране)
        if self.draw_mode:
            parts.append((_(" BOX: %s ") % _(DRAW_STYLES[self.draw_style][1]), p["status_acc"], 1))
        if d.has_sel():
            text, _x = d.sel_text()
            nl = text.count("\n") + 1
            parts.append((_(" %s: %d ln %d ch ") % (_("Column") if d.colsel else _("Block"), nl, len(text)),
                          p["status_hi"], 4))
        parts.append((_(" Ln %d/%d  Col %d ") % (d.r + 1, len(d.lines), d.vx() + 1), p["status_hi"], 0))
        parts.append((" " + encodings.short_name(b.encoding) + " ", p["status"], 3))
        parts.append((" " + {"\n": "LF", "\r\n": "CRLF", "\r": "CR"}[b.eol] + " ", p["status"], 5))
        parts.append((_(" OVR ") if d.overwrite else _(" INS "), p["status"], 2))
        if self.settings.auto_wrap:
            parts.append((_(" WRAP "), p["status"], 6))
        while sum(display_width(t) for t, _a, _p in parts) > W - 12 and len(parts) > 1:
            worst = max(range(len(parts)), key=lambda i: parts[i][2])
            if parts[worst][2] == 0:
                break
            parts.pop(worst)
        parts = [(t, a_) for t, a_, _p in parts]
        rw = sum(display_width(t) for t, _x in parts)
        # левая часть: сообщение или имя файла
        lw = W - rw - 1
        if self.msg and lw > 5:
            text, err = self.msg
            self.ui.put(y, 1, clip(text, lw - 1)[0], p["status_mod"] if err else p["status_hi"])
        elif lw > 5:
            x = 1
            if b.modified:
                x += self.ui.put(y, x, _(" MOD "), p["status_mod"]) + 1
            if b.readonly:
                x += self.ui.put(y, x, _(" READ-ONLY "), p["status_mod"]) + 1
            name = b.path or _("Untitled")
            home = os.path.expanduser("~")
            if name.startswith(home + os.sep):
                name = "~" + name[len(home):]
            self.ui.put(y, x, clip_left(name, max(1, lw - x)), p["status"])
        x = W - rw
        for t, a in parts:
            x += self.ui.put(y, x, t, a)

    FKEYS = [("1", N_("Help"), "help"), ("2", N_("Save"), "save"), ("3", N_("Open"), "open"),
             ("4", N_("Box"), "draw_mode"), ("5", N_("Goto"), "goto"), ("6", N_("Window"), "next_doc"),
             ("7", N_("Search"), "find"), ("8", N_("DelLn"), "delete_line"), ("9", N_("Para"), "format_para"),
             ("10", N_("Menu"), "menu")]

    def draw_fkeys(self, W):
        p = self.pal
        y = self.fkey_y
        n = len(self.FKEYS)
        slot = W // n
        self.fkey_x = []
        self.ui.fill(y, 0, W, p["fkey_num"])
        for i, (num, label, cmd) in enumerate(self.FKEYS):
            x = i * slot
            w = slot if i < n - 1 else W - x
            self.ui.put(y, x, num, p["fkey_num"])
            self.ui.fill(y, x + len(num), w - len(num) - (1 if i < n - 1 else 0), p["fkey_label"])
            self.ui.put(y, x + len(num), _(label), p["fkey_label"], w - len(num) - 1)
            self.fkey_x.append((x, x + w, cmd))

    # ================================================================ цикл
    def loop(self):
        while self.running:
            self.draw()
            k = self.keys.read()
            if k is None:
                continue
            self._dispatch(k)
            # обрабатываем накопившиеся нажатия без перерисовки - быстро при автоповторе
            for _i in range(200):
                if not self.running:
                    break
                k = self.keys.read(0)
                if k is None:
                    break
                self._dispatch(k)

    def _dispatch(self, k):
        if self.msg and time.monotonic() - self.msg_time > 0.3:
            self.msg = None
        try:
            self.handle(k)
        except Exception as e:  # редактор не должен падать из-за ошибки команды
            self.message(_("Error: %s") % e, error=True)
            if os.environ.get("DED_DEBUG"):
                raise

    def handle(self, k):
        d = self.doc
        if isinstance(k, tuple):
            if k[0] == "Paste":
                self.follow = True
                d.insert_text(k[1], "paste")
            return
        if k == "Resize":
            try:
                curses.update_lines_cols()
            except AttributeError:
                pass
            return
        if k == "Mouse":
            return self.on_mouse()
        self.follow = True
        if self.draw_mode and self._handle_draw(k):
            return
        mods, base = _split_mods(k)
        if base in MOVE_KEYS and k not in BIND:
            return self._move(base, mods)
        cmd = BIND.get(k)
        if cmd:
            return self.execute(cmd)
        if k.startswith("M-") and len(k) == 3:
            # Alt+буква открывает меню
            i = self._menu_for_alt(k[2])
            if i is not None:
                return self.run_menu(i)
            if k[2].isdigit():
                n = int(k[2])
                if n == 0:
                    return self.execute("window_list")
                if n <= len(self.docs):
                    self.show_doc(self.docs[n - 1])
                return
        if len(k) == 1:
            if self.draw_mode:
                d.overwrite, ov = True, d.overwrite
                d.type_char(k)
                d.overwrite = ov
                return
            d.type_char(k)
            return
        if k == "Enter":
            return d.newline()
        if k == "Esc":
            if self.draw_mode:
                self.draw_mode = False
                return
            d.clear_sel()
            return
        self.message(_("Key %s is not assigned") % k)

    def _move(self, base, mods):
        d = self.doc
        ctrl = "C" in mods
        shift = "S" in mods
        alt = "M" in mods
        name = ("C-" if ctrl else "") + base
        if shift:
            d.start_sel(column=alt)
        elif d.has_sel() and base in ("Left", "Right") and not ctrl:
            # без Shift стрелка схлопывает выделение к своему краю
            a, b = d.sel_range()
            if not d.colsel:
                d.clear_sel()
                d.set_cursor(*(a if base == "Left" else b))
                return
            d.clear_sel()
        else:
            d.clear_sel()
        page = max(1, self.pane.h - 1)
        if shift and alt:
            # колонный блок: курсор может уходить за конец строки
            if name == "Left":
                return d.move_virtual(-1)
            if name == "Right":
                return d.move_virtual(1)
            if name == "Home":
                return d.move_virtual(x=0)
            if name == "End":
                return d.move_virtual(x=display_width(d.line(), self.settings.tab_width))
        if name == "Left":
            d.move_left()
        elif name == "Right":
            d.move_right()
        elif name == "Up":
            d.move_vert(-1)
        elif name == "Down":
            d.move_vert(1)
        elif name == "Home":
            d.move_home()
        elif name == "End":
            d.move_end()
        elif name == "PgUp":
            self.pane.top = max(0, self.pane.top - page)
            d.move_vert(-page)
        elif name == "PgDn":
            self.pane.top = min(max(0, len(d.lines) - 1), self.pane.top + page)
            d.move_vert(page)
        elif name == "C-Left":
            d.move_word_left()
        elif name == "C-Right":
            d.move_word_right()
        elif name in ("C-Home", "C-PgUp"):
            d.move_doc_start()
        elif name in ("C-End", "C-PgDn"):
            d.move_doc_end()
        elif name == "C-Up":
            d.move_para(-1)
        elif name == "C-Down":
            d.move_para(1)
        if shift and d.anchor == d.cursor and not d.colsel:
            d.anchor = d.cursor

    def _handle_draw(self, k):
        d = self.doc
        dirs = {"Up": boxdraw.UP, "Down": boxdraw.DOWN, "Left": boxdraw.LEFT, "Right": boxdraw.RIGHT}
        if k in dirs:
            d.draw_move(dirs[k], DRAW_STYLES[self.draw_style][0])
            return True
        if k.startswith("S-") and k[2:] in dirs:
            d.draw_move(dirs[k[2:]], None)
            return True
        if k == "Tab":
            self.draw_style = (self.draw_style + 1) % len(DRAW_STYLES)
            return True
        if k == "S-Tab":
            self.draw_style = (self.draw_style - 1) % len(DRAW_STYLES)
            return True
        if k in ("F4", "Esc"):
            self.draw_mode = False
            return True
        return False

    # ================================================================ мышь
    def on_mouse(self):
        try:
            _id, mx, my, _z, bs = curses.getmouse()
        except curses.error:
            return
        pressed = bs & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED)
        if bs & curses.BUTTON4_PRESSED or bs & _BUTTON5:
            pane = self._pane_at(my) or self.pane
            delta = -3 if bs & curses.BUTTON4_PRESSED else 3
            pane.top = max(0, min(len(pane.doc.lines) - 1, pane.top + delta))
            if pane is self.pane:
                self.follow = False
            return
        if my == 0 and pressed:
            for i, (a, b) in enumerate(self.menu_x):
                if a <= mx < b:
                    return self.run_menu(i)
            return
        if self.tabs_y is not None and my == self.tabs_y and pressed:
            for a, b, d in self.tab_x:
                if a <= mx < b:
                    self.show_doc(d)
            return
        if self.fkey_y is not None and my == self.fkey_y and pressed:
            for a, b, cmd in self.fkey_x:
                if a <= mx < b:
                    return self.execute(cmd)
            return
        pane = self._pane_at(my)
        if pane is None:
            if bs & curses.BUTTON1_RELEASED:
                self.drag = False
            return
        if pane is not self.pane and pressed:
            self.active = self.panes.index(pane)
        d = self.doc
        pane = self.pane
        r = min(len(d.lines) - 1, pane.top + my - pane.y)
        r = max(0, r)
        x = max(0, pane.left + mx - pane.text_x)
        c = x_to_col(d.lines[r], x, self.settings.tab_width)
        self.follow = True
        if pressed:
            now = time.monotonic()
            t0, lr, lc = self.last_click
            if now - t0 < 0.4 and (lr, lc) == (r, c):
                d.set_cursor(r, c)
                d.select_word()
                self.last_click = (0, -1, -1)
                self.drag = False
                return
            self.last_click = (now, r, c)
            if bs & curses.BUTTON_SHIFT:
                d.start_sel()
            else:
                d.clear_sel()
                d.anchor = (r, c)
            d.set_cursor(r, c)
            self.drag = True
        elif bs & curses.BUTTON1_DOUBLE_CLICKED:
            d.set_cursor(r, c)
            d.select_word()
        elif bs & curses.REPORT_MOUSE_POSITION and self.drag:
            if d.anchor is None:
                d.anchor = d.cursor
            d.set_cursor(r, c)
        elif bs & curses.BUTTON1_RELEASED:
            if self.drag:
                d.set_cursor(r, c)
            self.drag = False
            if d.anchor == d.cursor:
                d.clear_sel()

    def _pane_at(self, y):
        panes = self.panes if self.split else [self.pane]
        for p in panes:
            if p.y <= y < p.y + p.h:
                return p
        return None

    # ================================================================ меню
    def _build_menus(self):
        return [
            (_("&File"), [
                (_("&New"), "C-n", "new"), (_("&Open..."), "F3", "open"),
                (_("&Recent files..."), "", "recent"), None,
                (_("&Save"), "F2", "save"), (_("Save &as..."), "S-F2", "save_as"),
                (_("Sa&ve all"), "", "save_all"), None,
                (_("&Encoding for saving..."), "", "set_encoding"),
                (_("Re&load with encoding..."), "", "reload_encoding"),
                (_("Line en&dings (LF/CRLF)..."), "", "set_eol"), None,
                (_("&Insert file..."), "", "insert_file"), (_("&Write block to file..."), "", "write_block"),
                (_("S&tatistics"), "", "stats"), None,
                (_("&Close window"), "C-w", "close"), (_("E&xit"), "M-x", "quit"),
            ]),
            (_("&Edit"), [
                (_("&Undo"), "C-z", "undo"), (_("&Redo"), "C-y", "redo"), None,
                (_("Cu&t"), "C-x", "cut"), (_("&Copy"), "C-c", "copy"),
                (_("&Paste"), "C-v", "paste"), (_("Select &all"), "C-a", "select_all"), None,
                (_("&Delete line"), "F8", "delete_line"), (_("Dup&licate line"), "C-d", "duplicate"),
                (_("Mo&ve line up"), "M-Up", "line_up"), (_("Move line do&wn"), "M-Down", "line_down"),
                (_("Delete to &end of line"), "C-e", "delete_eol"), None,
                (_("&Symbol table..."), "C-t", "symbols"),
                (_("&Overwrite mode"), "Ins", "toggle_overwrite"),
            ]),
            (_("&Search"), [
                (_("&Find..."), "F7", "find"), (_("Find &next"), "S-F7", "find_next"),
                (_("Find &previous"), "M-F7", "find_prev"), (_("&Replace..."), "C-r", "replace"), None,
                (_("&Go to line..."), "F5", "goto"), (_("Matching &bracket"), "C-]", "match_bracket"),
            ]),
            (_("&Block"), [
                (_("Select &word"), "", "select_word"), (_("Select &line"), "", "select_line"),
                (_("&Column block"), "M-c", "toggle_column"), None,
                (_("Indent &right"), "Tab", "indent"), (_("Indent l&eft"), "S-Tab", "unindent"), None,
                (_("&UPPER CASE"), "M-u", "upper"), (_("l&ower case"), "M-l", "lower"),
                (_("&Title Case"), "M-t", "title"),
                (_("&Sentence case"), "", "sentence"), (_("to&GGLE cASE"), "", "swapcase"), None,
                (_("Sort li&nes"), "", "sort"), (_("Sort re&versed"), "", "sort_rev"),
                (_("Strip trailing s&paces"), "", "strip"), None,
                (_("&Box around block"), "C-b", "draw_box"),
                (_("Double-line bo&x"), "", "draw_box2"),
            ]),
            (_("F&ormat"), [
                (_("&Format paragraph"), "F9", "format_para"),
                (_("&Justify paragraph"), "S-F9", "format_para_justify"),
                (_("Format &all text"), "", "format_all"), None,
                (_("Align &left"), "", "align_left"), (_("Align &center"), "", "align_center"),
                (_("Align &right"), "", "align_right"), (_("Justify li&nes"), "", "align_justify"), None,
                (_("Right &margin..."), "", "set_margin"),
                (_("Auto &wrap while typing"), "", "toggle_wrap"),
                (_("Auto &indent"), "", "toggle_indent"),
                (_("&Tab width..."), "", "set_tab"),
                (_("&Spaces instead of Tab"), "", "toggle_expand"),
            ]),
            (_("&View"), [
                (_("Line &numbers"), "", "toggle_numbers"),
                (_("Highlight &current line"), "", "toggle_curline"),
                (_("Show &whitespace"), "", "toggle_ws"),
                (_("Right margin &guide"), "", "toggle_margin"),
                (_("&Function key bar"), "", "toggle_fkeys"), None,
                (_("&Draw frames"), "F4", "draw_mode"), None,
                (_("Color &theme..."), "", "theme"), (_("&Mouse"), "", "toggle_mouse"),
                (_("Cursor &shape..."), "", "cursor_shape"),
                (_("&Backup copies (file~)"), "", "toggle_backup"), None,
                (_("&Language..."), "", "language"),
            ]),
            (_("&Window"), [
                (_("&Next"), "F6", "next_doc"), (_("&Previous"), "S-F6", "prev_doc"),
                (_("&List of windows..."), "M-0", "window_list"), None,
                (_("&Split screen"), "C-\\", "split"), (_("&Other half"), "F12", "other_pane"),
            ]),
            (_("&Help"), [
                (_("&Keys"), "F1", "help"), (_("&About"), "", "about"),
            ]),
        ]

    def _menu_for_alt(self, ch):
        """Номер меню для Alt+буква: сначала подсвеченная буква текущего языка, затем английская."""
        for i, (title, _items) in enumerate(self.menus):
            t, hi = parse_hot(title)
            if hi >= 0 and hot_match(ch, t[hi]):
                return i
        if ch in MENU_ALT:
            return MENU_ALT.index(ch)
        return None

    def _checked(self, cmd):
        c = self.cfg
        s = self.settings
        return {
            "toggle_numbers": c["line_numbers"], "toggle_curline": c["highlight_line"],
            "toggle_ws": c["show_whitespace"], "toggle_margin": c["show_margin"],
            "toggle_fkeys": c["fkey_bar"], "toggle_mouse": c["mouse"],
            "toggle_backup": c["backup"],
            "toggle_wrap": s.auto_wrap, "toggle_indent": s.auto_indent,
            "toggle_expand": s.expand_tabs, "toggle_overwrite": self.doc.overwrite,
            "toggle_column": self.doc.colsel and self.doc.has_sel(),
            "draw_mode": self.draw_mode, "split": self.split,
        }.get(cmd)

    def run_menu(self, mi, item=None):
        sel = 0 if item is None else item
        mtop = 0
        while True:
            title, items = self.menus[mi]
            if len(items) + 3 > self.scr.getmaxyx()[0]:
                items = [it for it in items if it is not None]
            sel = min(sel, len(items) - 1)
            while items[sel] is None:
                sel = (sel + 1) % len(items)
            self.draw(show_cursor=False)
            p = self.pal
            a, b = self.menu_x[mi] if mi < len(self.menu_x) else (max(0, self.scr.getmaxyx()[1] - 12), self.scr.getmaxyx()[1])
            self.ui.fill(0, a, b - a, p["menu_sel"])
            self.ui.put_hot(0, a + 1, title, p["menu_sel"], p["menu_sel_hot"])
            # выпадающее меню
            rows = []
            for it in items:
                if it is None:
                    rows.append(None)
                    continue
                label, key, cmd = it
                rows.append((label, _key_label(key), cmd))
            lw = max(display_width(parse_hot(r[0])[0]) for r in rows if r) + 4
            kw = max((display_width(r[1]) for r in rows if r), default=0)
            H, W = self.scr.getmaxyx()
            w = min(lw + kw + 4, W)
            vis = max(1, min(len(rows), H - 3))
            if sel < mtop:
                mtop = sel
            if sel >= mtop + vis:
                mtop = sel - vis + 1
            h = vis + 2
            x = min(a, max(0, W - w - 2))
            y = 1
            self.ui.frame(y, x, h, w, attr=p["menu"], border_attr=p["menu"])
            if mtop > 0:
                self.ui.put(y, x + w - 3, "\u2191", p["menu_hot"])
            if mtop + vis < len(rows):
                self.ui.put(y + h - 1, x + w - 3, "\u2193", p["menu_hot"])
            for i in range(mtop, mtop + vis):
                r = rows[i]
                yy = y + 1 + i - mtop
                if r is None:
                    self.ui.put(yy, x, p.border[6] + "─" * (w - 2) + p.border[7], p["menu"])
                    continue
                label, key, cmd = r
                act = i == sel
                attr = p["menu_sel"] if act else p["menu"]
                hot = p["menu_sel_hot"] if act else p["menu_hot"]
                self.ui.fill(yy, x + 1, w - 2, attr)
                chk = self._checked(cmd)
                if chk is not None:
                    self.ui.put(yy, x + 1, "\u221a" if chk else " ", hot if chk else attr)
                self.ui.put_hot(yy, x + 3, label, attr, hot)
                if key:
                    self.ui.put(yy, x + w - 2 - display_width(key), key, attr)
            self.ui.refresh()
            k = self.ui.read_key()
            if k in ("Esc", "F10"):
                return
            if k == "Left":
                mi = (mi - 1) % len(self.menus)
                sel = mtop = 0
            elif k == "Right":
                mi = (mi + 1) % len(self.menus)
                sel = mtop = 0
            elif k == "Up":
                sel = (sel - 1) % len(items)
                while items[sel] is None:
                    sel = (sel - 1) % len(items)
            elif k == "Down":
                sel = (sel + 1) % len(items)
            elif k in ("Home", "PgUp"):
                sel = 0
            elif k in ("End", "PgDn"):
                sel = len(items) - 1
                while items[sel] is None:
                    sel -= 1
            elif k == "Enter":
                return self.execute(items[sel][2])
            elif k == "Mouse":
                try:
                    _id, mx, my, _z, bs = curses.getmouse()
                except curses.error:
                    continue
                click = bs & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED | curses.BUTTON1_RELEASED)
                if not click:
                    continue
                if my == 0:
                    for i, (a1, b1) in enumerate(self.menu_x):
                        if a1 <= mx < b1 and bs & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED):
                            if i == mi:
                                return
                            mi, sel = i, 0
                    continue
                if y + 1 <= my < y + 1 + vis and x <= mx < x + w:
                    i = my - y - 1 + mtop
                    if rows[i] is not None:
                        if bs & curses.BUTTON1_RELEASED or bs & curses.BUTTON1_CLICKED:
                            return self.execute(rows[i][2])
                        sel = i
                elif bs & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED):
                    return
            elif k.startswith("M-") and len(k) == 3 and self._menu_for_alt(k[2]) is not None:
                mi = self._menu_for_alt(k[2])
                sel = 0
            elif len(k) == 1:
                for i, it in enumerate(items):
                    if it is None:
                        continue
                    t, hi = parse_hot(it[0])
                    if hi >= 0 and hot_match(k, t[hi]):
                        return self.execute(it[2])

    # ================================================================ команды
    def execute(self, cmd):
        fn = getattr(self, "cmd_" + cmd, None)
        if fn is None:
            self.message(_("Unknown command: %s") % cmd, error=True)
            return
        return fn()

    # --- файл
    def cmd_new(self):
        d = Document(Buffer(), self.settings)
        self.docs.append(d)
        self.show_doc(d)

    def cmd_open(self):
        d = os.path.dirname(self.doc.buf.path) if self.doc.buf.path else os.getcwd()
        path = self.ui.file_dialog(_("Open file"), d)
        if path:
            self.open_path(path)

    def cmd_recent(self):
        items = []
        home = os.path.expanduser("~")
        paths = [p for p in self.state.recent]
        for pth in paths:
            show = "~" + pth[len(home):] if pth.startswith(home + os.sep) else pth
            items.append(show)
        if not items:
            self.message(_("No recent files"))
            return
        i = self.ui.choose(_("Recent files"), items, filterable=True)
        if i is not None:
            self.open_path(paths[i])

    def cmd_save(self):
        self.save_doc()

    def cmd_save_as(self):
        self.save_as()

    def cmd_save_all(self):
        n = 0
        for d in self.docs:
            if d.buf.modified:
                self.show_doc(d)
                if self.save_doc(d):
                    n += 1
        self.message(_("Files saved: %d") % n)

    def _choose_encoding(self, title, current):
        items = [name for _, name in encodings.ENCODINGS]
        codes = [c for c, _x in encodings.ENCODINGS]
        sel = codes.index(current) if current in codes else 0
        i = self.ui.choose(title, items, sel)
        return None if i is None else codes[i]

    def cmd_set_encoding(self):
        c = self._choose_encoding(_("Save with encoding"), self.doc.buf.encoding)
        if c:
            self.doc.buf.encoding = c
            self.message(_("Encoding for saving: %s (press F2)") % encodings.display_name(c))

    def cmd_reload_encoding(self):
        b = self.doc.buf
        if not b.path or not os.path.exists(b.path):
            self.message(_("The file is not saved on disk yet"), error=True)
            return
        c = self._choose_encoding(_("Reload with encoding"), b.encoding)
        if not c:
            return
        if b.modified and not self.ui.confirm(_("Reload"), _("Unsaved changes will be lost. Continue?"),
                                              cancel=False):
            return
        pos = self.doc.cursor
        b.load(b.path, c)
        self.doc.clear_sel()
        self.doc.set_cursor(*pos)
        self.message(_("Reloaded as %s") % encodings.display_name(c))

    def cmd_set_eol(self):
        opts = [("\n", "LF - Unix, Linux, macOS"), ("\r\n", "CRLF - Windows, DOS"), ("\r", _("CR - classic Mac"))]
        cur = [o[0] for o in opts].index(self.doc.buf.eol)
        i = self.ui.choose(_("Line endings"), [o[1] for o in opts], cur)
        if i is not None and opts[i][0] != self.doc.buf.eol:
            self.doc.buf.eol = opts[i][0]
            # отметить документ изменённым
            self.doc.buf.saved_id = -1
            self.message(_("Line endings: %s") % opts[i][1].split(" ")[0])

    def cmd_insert_file(self):
        d = os.path.dirname(self.doc.buf.path) if self.doc.buf.path else os.getcwd()
        path = self.ui.file_dialog(_("Insert file"), d)
        if not path:
            return
        try:
            tmp = Buffer()
            tmp.load(path)
        except OSError as e:
            self.ui.message(_("Error"), str(e), error=True)
            return
        self.doc.insert_text(tmp.text(), "paste")
        self.message(_("Inserted file %s") % os.path.basename(path))

    def cmd_write_block(self):
        text, _x = self.doc.sel_text()
        if not text:
            self.message(_("No block selected"), error=True)
            return
        d = os.path.dirname(self.doc.buf.path) if self.doc.buf.path else os.getcwd()
        path = self.ui.file_dialog(_("Write block to file"), d, must_exist=False)
        if not path:
            return
        mode = "w"
        if os.path.exists(path):
            r = self.ui.confirm(_("Write block"), _("File exists."),
                                ((_("&Replace"), "w"), (_("A&ppend"), "a"), (_("&Cancel"), None)), cancel=None)
            if r is None:
                return
            mode = r
        try:
            with open(path, mode, encoding=self.doc.buf.encoding, newline="") as f:
                f.write(text.replace("\n", self.doc.buf.eol))
            self.message(_("Block written to %s") % os.path.basename(path))
        except (OSError, UnicodeEncodeError) as e:
            self.ui.message(_("Error"), str(e), error=True)

    def cmd_stats(self):
        lines, words, chars = self.doc.stats()
        b = self.doc.buf
        try:
            size = len(b.encode())
        except UnicodeEncodeError:
            size = len(b.text().encode("utf-8"))
        self.ui.message(_("Statistics"),
                        _("Lines: %d\nWords: %d\nCharacters: %d\nWithout spaces: %d\nSize: %d bytes\nEncoding: %s")
                        % (lines, words, chars, sum(1 for ch in b.text() if not ch.isspace()), size,
                           encodings.display_name(b.encoding)))

    def cmd_close(self):
        self.close_doc()

    def cmd_quit(self):
        for d in list(self.docs):
            if d.buf.modified:
                self.show_doc(d)
                self.draw()
                r = self.ui.confirm(_("Exit"), _("Save changes to \"%s\"?") % d.buf.name,
                                    ((_("&Yes"), "yes"), (_("&No"), "no"), (_("&Cancel"), None)), cancel=None)
                if r is None:
                    return
                if r == "yes" and not self.save_doc(d):
                    return
        for d in self.docs:
            self._remember(d)
        self.running = False

    # --- правка
    def cmd_undo(self):
        if not self.doc.undo():
            self.message(_("Nothing to undo"))

    def cmd_redo(self):
        if not self.doc.redo():
            self.message(_("Nothing to redo"))

    def cmd_copy(self):
        d = self.doc
        if not d.has_sel():
            # без выделения копируем текущую строку
            text, col = d.line() + "\n", False
        else:
            text, col = d.sel_text()
        self.clip = (text, col)
        clipboard.copy(text)
        self.message(_("Copied: %d chars") % len(text))

    def cmd_cut(self):
        d = self.doc
        if not d.has_sel():
            text = d.line() + "\n"
            self.clip = (text, False)
            clipboard.copy(text)
            d.delete_line()
            return
        text, col = d.sel_text()
        self.clip = (text, col)
        clipboard.copy(text)
        d._begin("edit")
        d.delete_sel()
        d._end()

    def cmd_paste(self):
        text, col = self.clip
        sys_text = clipboard.paste()
        if sys_text is not None and sys_text != text and sys_text != "":
            text, col = sys_text, False
        if not text:
            self.message(_("Clipboard is empty"))
            return
        if not col and text.endswith("\n") and text.count("\n") == 1 and not self.doc.has_sel():
            # вставка целой строки - над текущей, как в классических редакторах
            d = self.doc
            d._begin("paste")
            d.buf.insert(d.r, 0, text)
            d.set_cursor(d.r + 1, d.c)
            d._end()
            return
        self.doc.paste(text, col)

    def cmd_select_all(self):
        self.doc.select_all()

    def cmd_delete_line(self):
        self.doc.delete_line()

    def cmd_duplicate(self):
        self.doc.duplicate()

    def cmd_line_up(self):
        self.doc.move_lines(-1)

    def cmd_line_down(self):
        self.doc.move_lines(1)

    def cmd_delete_eol(self):
        self.doc.delete_to_eol()

    def cmd_delete_word_left(self):
        self.doc.delete_word_left()

    def cmd_delete_word_right(self):
        self.doc.delete_word_right()

    def cmd_backspace(self):
        self.doc.backspace()

    def cmd_delete(self):
        self.doc.delete()

    def cmd_tab(self):
        self.doc.tab()

    def cmd_toggle_overwrite(self):
        self.doc.overwrite = not self.doc.overwrite

    def cmd_symbols(self):
        ch = self.symbol_table()
        if ch:
            self.doc.type_char(ch)

    def symbol_table(self):
        cols = 16
        chars = SYMBOLS
        rows = (len(chars) + cols - 1) // cols
        sel = getattr(self, "_sym_sel", 0)
        while True:
            self.draw(show_cursor=False)
            w = cols * 3 + 5
            h = rows + 4
            y, x, h, w = self.ui.centered_box(h, w)
            self.ui.frame(y, x, h, w, _("Symbol table"))
            for i, ch in enumerate(chars):
                r, c = divmod(i, cols)
                a = self.pal["list_sel"] if i == sel else self.pal["dialog"]
                self.ui.put(y + 1 + r, x + 2 + c * 3, " " + ch + " ", a)
            info = _("U+%04X  Enter - insert, Esc - close") % ord(chars[sel])
            self.ui.put(y + h - 2, x + 2, info, self.pal["dialog_hot"], w - 4)
            self.ui.refresh()
            k = self.ui.read_key()
            if k == "Esc":
                return None
            if k == "Enter":
                self._sym_sel = sel
                return chars[sel]
            if k == "Left":
                sel = (sel - 1) % len(chars)
            elif k == "Right":
                sel = (sel + 1) % len(chars)
            elif k == "Up":
                sel = (sel - cols) % len(chars)
            elif k == "Down":
                sel = (sel + cols) % len(chars)
            elif k == "Mouse":
                try:
                    _id, mx, my, _z, bs = curses.getmouse()
                except curses.error:
                    continue
                r = my - y - 1
                c = (mx - x - 2) // 3
                if 0 <= r < rows and 0 <= c < cols and r * cols + c < len(chars):
                    if r * cols + c == sel and bs & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED):
                        self._sym_sel = sel
                        return chars[sel]
                    sel = r * cols + c

    # --- поиск
    def _pattern(self):
        s = self.search
        try:
            return Document.make_pattern(s["query"], s["case"], s["word"], s["regex"])
        except Exception as e:
            self.ui.message(_("Error in expression"), str(e), error=True)
            return None

    def _search_fields(self, replace=False):
        s = self.search
        q = self.doc.sel_text()[0] if self.doc.has_sel() and "\n" not in self.doc.sel_text()[0] else ""
        if not q:
            q = s["query"] or self.doc.word_at_cursor()
        fields = [{"type": "edit", "name": "query", "label": _("Find:"), "value": q,
                   "history": self.state.get_history("find")}]
        if replace:
            fields.append({"type": "edit", "name": "replace", "label": _("Replace with:"),
                           "value": s["replace"], "history": self.state.get_history("replace")})
        fields += [
            {"type": "check", "name": "case", "label": _("&Match case"), "value": s["case"]},
            {"type": "check", "name": "word", "label": _("&Whole words only"), "value": s["word"]},
            {"type": "check", "name": "regex", "label": _("&Regular expressions"), "value": s["regex"]},
        ]
        if not replace:
            fields.append({"type": "check", "name": "backward", "label": _("Search &backward"),
                           "value": s["backward"]})
        return fields

    def cmd_find(self):
        r = self.ui.form(_("Find"), self._search_fields())
        if not r or not r["query"]:
            return
        self.search.update(r)
        self.state.add_history("find", r["query"])
        self._find(self.search["backward"])

    def _find(self, backward):
        if not self.search["query"]:
            return self.cmd_find()
        pat = self._pattern()
        if pat is None:
            return
        res = self.doc.find(pat, backward)
        if not res:
            self.message(_("Not found: %s") % self.search["query"], error=True)
        elif res == "wrapped":
            self.message(_("Search wrapped from the %s") % (_("end") if backward else _("beginning")))

    def cmd_find_next(self):
        self._find(False)

    def cmd_find_prev(self):
        self._find(True)

    def cmd_replace(self):
        r = self.ui.form(_("Replace"), self._search_fields(True))
        if not r or not r["query"]:
            return
        self.search.update(r)
        self.state.add_history("find", r["query"])
        self.state.add_history("replace", r["replace"])
        pat = self._pattern()
        if pat is None:
            return
        d = self.doc
        repl = r["replace"]
        regex = r["regex"]
        if regex:
            try:
                pat.sub(repl, "")
            except Exception as e:
                self.ui.message(_("Error in replacement"), str(e), error=True)
                return
        in_sel = d.has_sel() and d.sel_lines()[0] != d.sel_lines()[1]
        mode = self.ui.confirm(_("Replace"), _("How to replace?"),
                               ((_("&Ask each"), "ask"), (_("&All at once"), "all"), (_("&Cancel"), None)),
                               cancel=None)
        if mode is None:
            return
        if mode == "all":
            n = d.replace_all(pat, repl, regex, in_sel)
            self.message(_("Replaced: %d") % n)
            return
        count = 0
        d.clear_sel()
        start = d.cursor
        wrapped = False
        while True:
            res = d.find(pat, False)
            if not res:
                break
            if res == "wrapped":
                if wrapped:
                    break
                wrapped = True
            if wrapped and d.sel_range()[0] >= start:
                break
            self.follow = True
            ans = self.ui.confirm(_("Replace"), _("Replace this occurrence?"),
                                  ((_("&Yes"), "y"), (_("&No"), "n"), (_("&All"), "a"), (_("&Stop"), None)),
                                  cancel=None)
            if ans is None:
                break
            if ans == "a":
                d.buf.close_group()
                count += self._replace_rest(pat, repl, regex)
                break
            if ans == "y":
                d.replace_current(pat, repl, regex)
                count += 1
        d.clear_sel()
        self.message(_("Replaced: %d") % count)

    def _replace_rest(self, pat, repl, regex):
        d = self.doc
        n = 0
        d._begin("edit")
        while d.selection_matches(pat):
            m = d.selection_matches(pat)
            new = m.expand(repl) if regex else repl
            (r1, c1), (r2, c2) = d.sel_range()
            d.buf.replace(r1, c1, r2, c2, new)
            d.clear_sel()
            d.set_cursor(r1, c1 + len(new))
            n += 1
            res = d.find(pat, False, wrap=False)
            if not res:
                break
        d._end()
        return n

    def cmd_goto(self):
        v = self.ui.prompt(_("Go to"), _("Line number (1-%d), or \"line:column\":") % len(self.doc.lines),
                           "")
        if not v:
            return
        v = v.strip()
        try:
            if ":" in v:
                a, b = v.split(":", 1)
                self.doc.goto_line(int(a))
                self.doc.set_cursor(self.doc.r, int(b) - 1)
            else:
                self.doc.goto_line(int(v))
        except ValueError:
            self.message(_("Invalid line number"), error=True)

    def cmd_match_bracket(self):
        if not self.doc.match_bracket():
            self.message(_("No matching bracket"))

    # --- блок
    def cmd_select_word(self):
        self.doc.select_word()

    def cmd_select_line(self):
        self.doc.select_line()

    def cmd_toggle_column(self):
        d = self.doc
        if d.has_sel():
            d.start_sel(column=not d.colsel)
        else:
            self.message(_("Select a block (Shift+arrows), then Alt+C switches its type"))

    def cmd_indent(self):
        self.doc.indent(1)

    def cmd_unindent(self):
        self.doc.indent(-1)

    def cmd_upper(self):
        self.doc.change_case("upper")

    def cmd_lower(self):
        self.doc.change_case("lower")

    def cmd_title(self):
        self.doc.change_case("title")

    def cmd_sentence(self):
        self.doc.change_case("sentence")

    def cmd_swapcase(self):
        self.doc.change_case("swap")

    def cmd_sort(self):
        self.doc.sort_lines()

    def cmd_sort_rev(self):
        self.doc.sort_lines(True)

    def cmd_strip(self):
        n = self.doc.strip_trailing()
        self.message(_("Lines cleaned: %d") % n)

    def cmd_draw_box(self, style=1):
        d = self.doc
        if not d.has_sel():
            self.message(_("Select a rectangle (Alt+Shift+arrows) for the box"), error=True)
            return
        if not d.draw_box(style):
            self.message(_("Need a rectangle of at least 2x2"), error=True)

    def cmd_draw_box2(self):
        self.cmd_draw_box(2)

    # --- формат
    def cmd_format_para(self):
        self.doc.format_paragraph()

    def cmd_format_para_justify(self):
        self.doc.format_paragraph(justify=True)

    def cmd_format_all(self):
        r = self.ui.confirm(_("Format text"), _("Reformat all paragraphs to width %d?")
                            % self.settings.right_margin,
                            ((_("Align &left"), "l"), (_("&Justified"), "j"), (_("&Cancel"), None)), cancel=None)
        if r:
            pos = self.doc.cursor
            self.doc.format_all(r == "j")
            self.doc.set_cursor(*pos)

    def cmd_align_left(self):
        self.doc.align("left")

    def cmd_align_center(self):
        self.doc.align("center")

    def cmd_align_right(self):
        self.doc.align("right")

    def cmd_align_justify(self):
        self.doc.align("justify")

    def _ask_int(self, title, label, value, lo, hi):
        v = self.ui.prompt(title, label, str(value), width=50)
        if v is None:
            return None
        try:
            n = int(v.strip())
        except ValueError:
            self.message(_("A number is required"), error=True)
            return None
        if not lo <= n <= hi:
            self.message(_("Allowed range: %d to %d") % (lo, hi), error=True)
            return None
        return n

    def cmd_set_margin(self):
        n = self._ask_int(_("Right margin"), _("Text width (right margin column):"),
                          self.settings.right_margin, 10, 1000)
        if n:
            self.settings.right_margin = n
            self.cfg["right_margin"] = n
            self._save_cfg()

    def cmd_set_tab(self):
        n = self._ask_int(_("Tabulation"), _("Tab width:"), self.settings.tab_width, 1, 16)
        if n:
            self.settings.tab_width = n
            self.cfg["tab_width"] = n
            self._save_cfg()

    def _toggle_setting(self, attr, key, label):
        v = not getattr(self.settings, attr)
        setattr(self.settings, attr, v)
        self.cfg[key] = v
        self._save_cfg()
        self.message("%s: %s" % (label, _("on") if v else _("off")))

    def cmd_toggle_wrap(self):
        self._toggle_setting("auto_wrap", "auto_wrap", _("Auto wrap"))

    def cmd_toggle_indent(self):
        self._toggle_setting("auto_indent", "auto_indent", _("Auto indent"))

    def cmd_toggle_expand(self):
        self._toggle_setting("expand_tabs", "expand_tabs", _("Spaces instead of Tab"))

    # --- вид
    def _toggle_cfg(self, key):
        self.cfg[key] = not self.cfg[key]
        self._save_cfg()

    def cmd_toggle_numbers(self):
        self._toggle_cfg("line_numbers")

    def cmd_toggle_curline(self):
        self._toggle_cfg("highlight_line")

    def cmd_toggle_ws(self):
        self._toggle_cfg("show_whitespace")

    def cmd_toggle_margin(self):
        self._toggle_cfg("show_margin")

    def cmd_toggle_fkeys(self):
        self._toggle_cfg("fkey_bar")

    def cmd_toggle_backup(self):
        self._toggle_cfg("backup")
        self.message(_("Backup copies: %s") % (_("on") if self.cfg["backup"] else _("off")))

    def cmd_cursor_shape(self):
        keys = [k for k, _l in self.CURSORS]
        cur = keys.index(self.cfg["cursor"]) if self.cfg["cursor"] in keys else 0
        i = self.ui.choose(_("Cursor shape"), [_(l) for _k, l in self.CURSORS], cur)
        if i is not None:
            self.cfg["cursor"] = keys[i]
            self._save_cfg()

    def cmd_language(self):
        codes = [c for c, _n in LANGUAGES]
        cur = codes.index(get_language()) if get_language() in codes else 0
        i = self.ui.choose("Language / Язык / Langue", [n for _c, n in LANGUAGES], cur)
        if i is not None:
            self.cfg["language"] = codes[i]
            set_language(codes[i])
            self.menus = self._build_menus()
            self._save_cfg()

    def cmd_toggle_mouse(self):
        self._toggle_cfg("mouse")
        self._setup_mouse()
        self.message(_("Mouse %s") % (_("enabled") if self.cfg["mouse"] else
                                  _("disabled (you can select text with the terminal)")))

    def cmd_draw_mode(self):
        self.draw_mode = not self.draw_mode
        if self.draw_mode:
            self.doc.clear_sel()
            self.message(_("Drawing: arrows - line, Tab - pen, Shift+arrows - move only, Esc - exit"))

    def cmd_theme(self):
        names = THEME_ORDER
        items = [_(THEMES[n]["title"]) for n in names]
        cur = names.index(self.pal.name) if self.pal.name in names else 0
        i = self.ui.choose(_("Color theme"), items, cur)
        if i is not None:
            self.cfg["theme"] = names[i]
            self.pal.apply(names[i])
            self._save_cfg()

    def _save_cfg(self):
        config.save_config(self.cfg)

    # --- окна
    def cmd_next_doc(self):
        i = self.docs.index(self.doc) if self.doc in self.docs else 0
        self.show_doc(self.docs[(i + 1) % len(self.docs)])

    def cmd_prev_doc(self):
        i = self.docs.index(self.doc) if self.doc in self.docs else 0
        self.show_doc(self.docs[(i - 1) % len(self.docs)])

    def cmd_window_list(self):
        items = []
        for i, d in enumerate(self.docs):
            items.append("%2d  %s%s" % (i + 1, "* " if d.buf.modified else "  ",
                                         d.buf.path or d.buf.name))
        cur = self.docs.index(self.doc) if self.doc in self.docs else 0
        i = self.ui.choose(_("Windows"), items, cur)
        if i is not None:
            self.show_doc(self.docs[i])

    def cmd_split(self):
        if self.split:
            keep = self.pane
            self.panes = [keep]
            self.active = 0
            self.split = False
        else:
            other = self.doc
            if len(self.docs) > 1:
                i = self.docs.index(self.doc)
                other = self.docs[(i + 1) % len(self.docs)]
            p = Pane(other)
            if other is self.doc:
                p.top, p.left = self.pane.top, self.pane.left
            self.panes.append(p)
            self.split = True
            self.active = 1

    def cmd_other_pane(self):
        if self.split:
            self.active = 1 - self.active
        else:
            self.message(_("Screen is not split (Ctrl+\\)"))

    # --- справка
    def cmd_help(self):
        self.ui.view_text(_("Help - keys (Esc - close)"), help_text(get_language()))

    def cmd_about(self):
        self.ui.message(_("About"),
                        ("ded %s\n" + _("A console text editor in the spirit of Lexicon.") + "\n\n"
                         "Python %s, curses %s") % (__version__, sys.version.split()[0],
                                                  ".".join(map(str, curses.ncurses_version[:2]))
                                                  if hasattr(curses, "ncurses_version") else "?"))

    def cmd_menu(self):
        self.run_menu(0)

    def cmd_newline(self):
        self.doc.newline()


MENU_ALT = ["f", "e", "s", "b", "o", "v", "w", "h"]

BIND = {
    "F1": "help", "F2": "save", "C-s": "save", "S-F2": "save_as", "F3": "open", "C-o": "open",
    "F4": "draw_mode", "F5": "goto", "C-g": "goto", "F6": "next_doc", "S-F6": "prev_doc",
    "F7": "find", "C-f": "find", "S-F7": "find_next", "C-l": "find_next", "M-F7": "find_prev",
    "C-r": "replace", "F8": "delete_line", "C-k": "delete_line", "F9": "format_para",
    "S-F9": "format_para_justify", "F10": "menu", "M-x": "quit", "C-q": "quit",
    "S-F10": "quit", "F12": "other_pane",
    "C-z": "undo", "C-y": "redo", "C-c": "copy", "C-Ins": "copy", "C-x": "cut", "S-Del": "cut",
    "C-v": "paste", "S-Ins": "paste", "C-a": "select_all", "C-d": "duplicate",
    "M-Up": "line_up", "M-Down": "line_down", "C-n": "new", "C-w": "close",
    "Ins": "toggle_overwrite", "C-]": "match_bracket", "C-\\": "split",
    "M-u": "upper", "M-l": "lower", "M-t": "title", "M-c": "toggle_column",
    "C-t": "symbols", "C-b": "draw_box", "C-Del": "delete_word_right", "M-Del": "delete_word_right",
    "M-Backspace": "delete_word_left", "C-Backspace": "delete_word_left", "C-h": "delete_word_left",
    "Backspace": "backspace", "Del": "delete", "Tab": "tab", "S-Tab": "unindent",
    "Enter": "newline", "C-e": "delete_eol",
}

_KEY_NAMES = {"C-": "Ctrl+", "M-": "Alt+", "S-": "Shift+"}


def _key_label(k):
    if not k:
        return ""
    out = ""
    while len(k) > 2 and k[1] == "-" and k[0] in "CMS":
        out += _KEY_NAMES[k[:2]]
        k = k[2:]
    k = {"Up": "↑", "Down": "↓", "Left": "←", "Right": "→"}.get(k, k)
    return out + (k.upper() if len(k) == 1 else k)


def _split_mods(k):
    mods = set()
    while len(k) > 2 and k[1] == "-" and k[0] in "CMS":
        mods.add(k[0])
        k = k[2:]
    return mods, k


def main(argv=None):
    set_language(config.load_config()["language"])
    ap = argparse.ArgumentParser(prog="ded", description=_("A console text editor in the spirit of Lexicon."))
    ap.add_argument("files", nargs="*", help=_("files to open (+N or file:N jumps to a line)"))
    ap.add_argument("-e", "--encoding", help=_("file encoding (utf-8, cp1251, koi8-r, cp866 ...)"))
    ap.add_argument("-V", "--version", action="version", version="ded " + __version__)
    args = ap.parse_args(argv)
    if args.encoding:
        try:
            args.encoding = encodings.normalize(args.encoding)
        except LookupError:
            ap.error(_("unknown encoding: %s") % args.encoding)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        sys.stderr.write(_("ded: a terminal is required\n"))
        sys.exit(1)
    App(args).run()


if __name__ == "__main__":
    main()
