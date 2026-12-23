"""Main module: editor window, menus, key handling."""

import argparse
import bisect
import calendar
import curses
import errno
import getpass
import io
import itertools
import json
import locale
import os
import re
import shutil
import signal
import sys
import tempfile
import time

from . import (__version__, books, boxdraw, calc, clipboard, config, crypt, encodings, export, journal,
               recovery, syntax, sysinfo)
from .calcpad import CalcPad, fits as calcpad_fits
from .compare import CompareView
from .autocorrect import AutoCorrect, load_user_table, user_file as autocorrect_file
from .hexview import HexView, Source, is_binary
from .reader import Reader
from .buffer import Buffer, DamagedFile, stamp, store, write_private
from .document import Document, Settings
from .helptext import help_text
from .i18n import _, N_, LANGUAGES, set_language, get_language
from .keys import BUTTON5, KeyReader, read_mouse
from .textutil import cells_from, col_to_x, x_to_col, display_width, wrap_points, is_word
from .syntax import highlight
from .spell import Speller
from .themes import Palette, THEMES, THEME_ORDER
from .trash import Trash
from .ui import UI, clip, clip_left, hot_match, parse_hot

WINDOWS = sys.platform == "win32"
LONG_LINE = 5000        # longer lines: highlight and spell check only the visible part
MOVE_KEYS = {"Left", "Right", "Up", "Down", "Home", "End", "PgUp", "PgDn"}
DRAW_STYLES = [(1, N_("single ─")), (2, N_("double ═")), (0, N_("eraser"))]

SYMBOLS = (
    "─│┌┐└┘├┤┬┴┼═║╔╗╚╝╠╣╦╩╬╒╓╕╖╘╙╛╜╞╟╡╢╤╥╧╨╪╫"
    "╭╮╰╯░▒▓█▀▄▌▐■□▪▫▲►▼◄△▷▽◁●○◆◇◊"
    "«»„“”‘’—–…№§¶†‡•·°±×÷≈≠≤≥∞√∑∏∫∂∆∇∈∉∩∪⊂⊃"
    "←↑→↓↔↕⇐⇑⇒⇓⇔©®™€₽$£¥¢¤µ½¼¾²³¹‰ ✓✔✗✘★☆♠♣♥♦♪♫☺☻☼♂♀⌂"
    "αβγδεζηθικλμνξοπρστυφχψωΔΘΛΞΠΣΦΨΩ"
)


def _win_utf8_console():
    """Put the Windows console into the UTF-8 code page; otherwise some characters (“ ” — €)
    may be shown as question marks. Return the previous code pages."""
    if not WINDOWS:
        return None
    try:
        import ctypes
        k = ctypes.windll.kernel32
        old = (k.GetConsoleOutputCP(), k.GetConsoleCP())
        k.SetConsoleOutputCP(65001)
        k.SetConsoleCP(65001)
        return old
    except Exception:
        return None


def _win_restore_console(old):
    if old:
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleOutputCP(old[0])
            ctypes.windll.kernel32.SetConsoleCP(old[1])
        except Exception:
            pass


def _ensure_utf8_locale():
    """Enable a UTF-8 locale so that Cyrillic input and output are not garbled."""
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
        self.top_sub = 0
        self.rowmap = []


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
        self.trash = Trash()
        self.settings.trash = self.trash if self.cfg["trash"] else None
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
        self._drawn = False         # the screen shows what the last key did
        self._goal = None           # soft wrap: (document, cursor, column) kept by Up and Down
        self.bind = dict(BIND)
        self.bind.update({k: v for k, v in config.load_keys().items() if hasattr(self, "cmd_" + v)})
        self.speller = None
        self.recording = None
        self._rec_private = False   # something was typed into an encrypted file meanwhile
        self._macro = None          # such a macro: kept in memory, not in state.json
        self._rec_mark = 0
        self._start_locks = None    # passwords typed while the files are opened on start
        self.last_autosave = time.monotonic()
        self.copies = recovery.Copies()
        self._copy_time = 0         # how long the last recovery copies took
        self.find_results = []
        self.ring = []              # clipboard ring: [(text, is_column)]
        self.last_cmd = None
        self.prev_cmd = None
        self._comp = None           # word completion state
        self._back_i = None         # position in the list of edit spots (Shift+F5)
        self.ruler_y = None
        self.clip_lines = None      # this text was cut or copied as whole lines
        self.clip_part = None       # this one started in the middle of a line
        self.compared = None        # the text the last comparison was made with
        self.autocorrect = AutoCorrect(self.cfg["language"], load_user_table())
        self.menus = self._build_menus()

    # ================================================================ startup
    def run(self):
        _ensure_utf8_locale()
        os.environ.setdefault("ESCDELAY", "25")
        cp = _win_utf8_console()
        try:
            curses.wrapper(self._main)
        except SystemExit:
            raise
        except BaseException:       # KeyboardInterrupt too: "kill -INT" while ded is busy
            self._emergency_save()
            raise
        finally:
            self.copies.close()
            _win_restore_console(cp)
            try:
                self.state.save()
            except Exception:
                pass

    def _catch_hangup(self):
        """The terminal window was closed or the system shuts down: keep unsaved text."""
        def stop(num, _frame):
            signal.signal(num, signal.SIG_IGN)
            self._last_words()
            if num != signal.SIGTERM:
                os._exit(128 + num)     # no terminal any more, nothing to restore there
            raise SystemExit(128 + num)

        for name in ("SIGHUP", "SIGTERM"):
            num = getattr(signal, name, None)
            if num is not None and signal.getsignal(num) != signal.SIG_IGN:     # nohup ignores it
                signal.signal(num, stop)
        if WINDOWS:
            self._catch_windows_close()

    def _catch_windows_close(self):
        """Windows has no SIGHUP: it calls a function in a thread of its own, and ends the
        process when that returns."""
        import ctypes
        from ctypes import wintypes

        def closing(event):
            if event not in (2, 5, 6):      # the window is closed, log off, shutdown
                return False
            self._last_words()
            return True
        try:
            self._on_close = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)(closing)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(self._on_close, True)
        except Exception:
            pass

    def _last_words(self):
        """There is no way to ask anything any more: keep the unsaved text and the state."""
        self._emergency_save()
        try:
            for d in self.docs:
                self._remember(d)
            self.state.save()
        except Exception:
            pass

    def _emergency_save(self):
        """Keep every unsaved text, whatever happens. Copies in the state folder are offered on
        the next start; if that folder is of no use, look for another place."""
        kept, elsewhere, lost = 0, [], []
        for d in self.docs:
            try:
                if not self._unsaved(d):
                    continue
                self._write_copy(d)
                kept += 1
                continue
            except Exception:
                pass
            path = self._rescue(d)
            if path:
                elsewhere.append(path)
            else:
                lost.append(d.buf.name)
        out = []
        if kept:
            out.append(_("ded has stopped. Unsaved text is kept, start ded again to restore it."))
        if elsewhere:
            out.append(_("ded: crashed. Unsaved texts were written to:\n  ") + "\n  ".join(elsewhere))
        if lost:
            out.append(_("ded could not write the unsaved text anywhere: %s") % ", ".join(lost))
        if out:
            try:
                sys.stderr.write("\n".join(out) + "\n")
            except (OSError, ValueError):       # no terminal any more
                pass

    @staticmethod
    def _rescue(doc):
        """Write the text next to its file, to the home folder or to the temporary one."""
        buf = doc.buf
        try:
            data = recovery.pack(buf.text())
            if buf.lock is not None:
                data = buf.lock.seal_copy(data)
        except Exception:
            return None
        name = os.path.basename(buf.path) if buf.path else "ded-unnamed.txt"
        folders = [os.path.dirname(os.path.abspath(buf.path))] if buf.path else []
        for folder in folders + [os.path.expanduser("~"), tempfile.gettempdir()]:
            base = path = os.path.join(folder, name)
            n = 1
            while os.path.lexists(path + ".ded-recover"):       # from an earlier crash
                n += 1
                path = "%s-%d" % (base, n)
            try:
                write_private(path + ".ded-recover", data)
                return path + ".ded-recover"
            except Exception:
                pass
        return None

    def _main(self, scr):
        self.scr = scr
        self._catch_hangup()
        curses.raw()
        curses.noecho()
        scr.keypad(True)
        # Never shift text with the terminal's insert/delete character commands: many
        # terminals fill the gap they leave with the default background instead of the
        # theme color, which leaves stray cells of terminal color (seen next to menus).
        scr.idcok(False)
        scr.idlok(False)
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
        self.pal.apply(self.cfg["theme"], self.cfg["bold"])
        self.keys = KeyReader(scr)
        self.keys.app = self
        if self.cfg["spell_check"]:
            self._start_speller()
        self._setup_mouse()
        self._bracketed_paste(True)
        try:
            self._open_initial()
            self.loop()
        finally:
            self._bracketed_paste(False)
            self._set_cursor_shape(None)
            try:
                if not WINDOWS and not curses.tigetstr("rmcup"):
                    # terminal without an alternate screen (Linux console): do not leave the window behind
                    scr.erase()
                    scr.refresh()
            except curses.error:
                pass
            if self.cfg["mouse"]:
                self._tty_write("\x1b[?1002l")

    def _tty_write(self, s):
        if WINDOWS:
            return      # Windows console via PDCurses: no escape sequences needed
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
        """Cursor shape: block, blink_block, underline, bar, None (as the terminal had it)."""
        if shape == "terminal":
            shape = None
        if shape == self.cursor_shape:
            return
        self.cursor_shape = shape
        if WINDOWS:
            # PDCurses: curs_set(2) is a block, curs_set(1) an underline
            self.ui.cursor_vis = 2 if shape in ("block", "blink_block") else 1
            return
        if os.environ.get("TERM", "").startswith("linux"):
            # the Linux console has its own variant: ESC [ ? N c
            seq = {None: "\x1b[?0c", "block": "\x1b[?8c", "blink_block": "\x1b[?8c",
                   "underline": "\x1b[?2c", "bar": "\x1b[?2c"}[shape]
        else:
            seq = {None: "\x1b[0 q", "block": "\x1b[2 q", "blink_block": "\x1b[1 q",
                   "underline": "\x1b[4 q", "bar": "\x1b[6 q"}[shape]
        self._tty_write(seq)

    def _open_initial(self):
        self._start_locks = []
        try:
            self._open_files()
        finally:
            self._start_locks = None

    def _open_files(self):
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
            if getattr(self.args, "read", False) and os.path.isfile(f):
                self.read_book_file(f, self.args.encoding)
                continue
            d = self.open_path(f, self.args.encoding, quiet=True)
            if line and d is not None:
                d.goto_line(line)
        if not files and self.cfg["restore_session"]:
            self._restore_session()
        if not self.docs:
            self.new_doc()
        self._recover_untitled()
        self._recover_files()
        if goto:
            self.doc.goto_line(goto)
        for name in ("config.json", "keys.json"):
            if config.problem(name):
                self.message(_("There is a mistake in %s, it is not used") % name, error=True)
        if getattr(self.args, "diff", False) and len(self.docs) > 1:
            self.show_doc(self.docs[0])
            self._compare(self.docs[0], self.docs[1])

    # ================================================================ documents
    @property
    def pane(self):
        return self.panes[self.active]

    @property
    def doc(self):
        return self.panes[self.active].doc

    def _add_doc(self, doc):
        cur = self.doc if self.panes else None
        # replace an empty untitled document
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

    def open_path(self, path, codec=None, quiet=False, log=True, locks=(), restore=False):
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
            sealed = crypt.is_encrypted_file(path)
            if log and books.is_book_path(syntax.without_age(path) if sealed else path):
                self.read_book_file(path)
                return None
            if log and codec is None and not sealed and is_binary(path):
                if not self.docs:
                    self.new_doc()          # the dialog needs a background
                r = self.ui.confirm(_("Open"), _("\"%s\" looks like a binary file.") % os.path.basename(path),
                                    ((_("&Hex view"), "hex"), (_("As &text"), "text"),
                                     (_("&Cancel"), None)), cancel=None)
                if r is None:
                    self.message(_("Not opened: %s") % os.path.basename(path), error=True)
                    return None
                if r == "hex":
                    self.hex_view_file(path)
                    return None
            try:
                buf.load(path, codec, lambda data: self._unlock(data, buf.name, locks))
            except crypt.CryptError as e:
                r = self._cannot_decrypt(path, codec, e)
                if r != "text":
                    return r
                buf.load(path, codec)
            except (OSError, LookupError) as e:
                self.ui.message(_("Error"), _("Cannot open file:\n%s\n%s") % (path, e), error=True)
                return None
            msg = _("Opened: %s (%s)") % (buf.name, encodings.short_name(buf.encoding))
            if buf.mixed_eol:
                msg += "  " + _("Mixed line endings: will be saved as %s") % (
                    {"\r\n": "CRLF", "\r": "CR"}.get(buf.eol, "LF"))
            if buf.lossy:
                msg = _("Not all of it is %s, saving will ask") % encodings.short_name(buf.encoding)
        else:
            if codec:
                buf.encoding = codec
            msg = _("New file: %s") % buf.name
        d = Document(buf, self.settings)
        d.lang = syntax.detect(path, buf.lines[0] if buf.lines else "")
        bm = self.state.bookmarks.get(path)
        if isinstance(bm, list):
            buf.marks = {m for m in bm if isinstance(m, int) and 0 <= m < len(buf.lines)}
        pos = self.state.position(path)
        if pos:
            d.set_cursor(pos[0], pos[1])
            d.top = max(0, d.r - 5)
        self._add_doc(d)
        self.state.touch(path)
        self.message(msg, error=buf.lossy)
        self._offer_autosave(d, restore)
        if log and buf.lines and buf.lines[0].rstrip() == ".LOG" and buf.stamp is not None:
            self._log_stamp(d)
        return d

    def _log_stamp(self, d):
        """As in Notepad: a file starting with .LOG gets the date and time appended."""
        d.clear_sel()
        last = len(d.lines) - 1
        d.set_cursor(last, len(d.lines[last]))
        d.insert_text(("\n" if d.lines[last] else "") + self._now() + "\n", "paste")
        d.buf.close_group()

    def close_doc(self, doc=None):
        doc = doc or self.doc
        if not self._may_close(doc, _("Close")):
            return False
        self._remember(doc)
        self._drop_autosave(doc)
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

    def _may_close(self, doc, title):
        """Ask about unsaved text. False: the person has changed their mind."""
        if not self._unsaved(doc):
            return True
        text = _("Save changes to \"%s\"?") if doc.buf.modified else \
            _("\"%s\" is not on the disk any more.\nSave the text again?")
        r = self.ui.confirm(title, text % doc.buf.name,
                            ((_("&Yes"), "yes"), (_("&No"), "no"), (_("&Cancel"), None)), cancel=None)
        return r == "no" or r == "yes" and self.save_doc(doc)

    def _remember(self, doc):
        if doc.buf.path:
            path = os.path.abspath(doc.buf.path)
            self.state.touch(path, (doc.r, doc.c))
            if doc.buf.marks:
                self.state.bookmarks[path] = sorted(doc.buf.marks)
            else:
                self.state.bookmarks.pop(path, None)

    # ================================================================ saving
    def save_doc(self, doc=None, path=None, unprotect=False):
        """unprotect: the user has asked to write the encrypted file as open text."""
        doc = doc or self.doc
        buf = doc.buf
        if path is None and buf.path is None:
            return self.save_as(doc)
        target = path or buf.path
        if target == buf.path and self._changed_on_disk(buf) and not self.ui.confirm(
                _("File changed"), _("\"%s\" was changed by another program.\n"
                                     "Save anyway and replace those changes?") % buf.name,
                default=1, cancel=False):
            return self._not_saved(buf)
        if target == buf.path and buf.readonly and os.path.exists(target) \
                and not os.access(target, os.W_OK) and not self.ui.confirm(
                _("Write-protected file"), _("\"%s\" is write-protected.\nSave anyway?") % buf.name,
                default=1, cancel=False):
            return self._not_saved(buf)
        if target == buf.path and buf.lossy and not self.ui.confirm(
                _("Encoding"), _("\"%s\" has bytes that cannot be read as %s.\nSaving will change them for good. "
                                 "Save anyway?") % (buf.name, encodings.short_name(buf.disk_encoding)),
                default=1, cancel=False):
            return self._not_saved(buf)
        try:
            data = buf.encode()
        except UnicodeEncodeError as e:
            bad = e.object[e.start:e.end]
            r = self.ui.confirm(_("Encoding"),
                                _("Character \"%(ch)s\" cannot be written in %(enc)s.\nSave as UTF-8?")
                                % {"enc": encodings.short_name(buf.encoding), "ch": bad[:10]},
                                ((_("&Yes, UTF-8"), True), (_("&Cancel"), False)), cancel=False)
            if not r:
                return self._not_saved(buf)
            old, buf.encoding = buf.encoding, "utf-8"
            try:
                data = buf.encode()
            except UnicodeEncodeError:      # half of a character pair: only UTF-16 can hold it
                buf.encoding = old
                self.ui.message(_("Encoding"), _("The text has a broken character (half of a pair).\n"
                                                 "Choose UTF-16 in Save with encoding, or delete it."), error=True)
                return self._not_saved(buf)
        if buf.lock is None and not unprotect and not crypt.is_encrypted(data) \
                and crypt.is_encrypted_file(target) and not self.ui.confirm(
                _("Encrypted file"), _("\"%s\" is encrypted on the disk.\nReplace it with text that anyone can read?")
                % os.path.basename(target), default=1, cancel=False):
            return self._not_saved(buf)
        del data
        if buf.lock is not None and not buf.lock.ready:
            self._busy(_("Encrypting..."))
        try:
            buf.save(target, self.cfg["backup"], lambda: self._copy_before_overwriting(doc))
        except crypt.CryptError as e:
            self.msg = None
            self.ui.message(_("Write error"), _("The file was not saved.") + "\n" + str(e), error=True)
            return self._not_saved(buf)
        except OSError as e:
            text = _("Cannot save file:\n%s\n%s\n\nSave under another name?")
            if isinstance(e, DamagedFile):
                buf.saved_id = -1           # the text is only here now
                text = _("The disk has failed while writing, and the file is damaged now:\n%s\n%s\n\n"
                         "The text is safe in ded. Save it under another name?")
            r = self.ui.confirm(_("Write error"), text % (target, e.strerror or e), ((_("&Yes"), True), (_("&No"), False)), cancel=False)
            if r:
                return self.save_as(doc)
            return self._not_saved(buf)
        self.state.touch(target, (doc.r, doc.c))
        if self.cfg["journal"]:
            journal.add(target, self.cfg["journal_exclude"])
        self._drop_autosave(doc)
        if path:
            doc.lang = syntax.detect(target, buf.lines[0] if buf.lines else "")
        self.message((_("Saved: %s  (%d lines, %s)") if buf.lock is None else
                      _("Saved with a password: %s  (%d lines, %s)")) % (buf.name, len(buf.lines),
                                                      encodings.short_name(buf.encoding)))
        if buf.backup_error:
            self.message(_("Saved, but without a backup copy: %s") % buf.backup_error, error=True)
        if os.path.abspath(target) == os.path.abspath(config.keys_path()):
            self._reload_keys()
        elif os.path.abspath(target) == os.path.abspath(config.config_path()):
            self._reload_config()
        elif os.path.abspath(target) == os.path.abspath(autocorrect_file()):
            self.autocorrect = AutoCorrect(self.cfg["language"], load_user_table())
            self.message(_("AutoCorrect list applied"))
        return True

    def save_as(self, doc=None):
        doc = doc or self.doc
        d = os.path.dirname(doc.buf.path) if doc.buf.path else os.getcwd()
        name = os.path.basename(doc.buf.path) if doc.buf.path else ""
        path = self._new_file(_("Save as"), d, name, doc.buf.path)
        if not path:
            return self._not_saved(doc.buf)
        return self.save_doc(doc, path)

    def _not_saved(self, buf):
        """The person has asked to save, so say that it did not happen."""
        self.message(_("Not saved: %s") % buf.name, error=True)
        return False

    @staticmethod
    def _write_over(path, data):
        """Write an exported file or a block. The old file stays if this fails."""
        if os.path.exists(path) and not os.access(path, os.W_OK):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
        store(path, data)

    def _new_file(self, title, folder, name, own=None, source=None):
        """Ask for a file to write to. An existing file, except own, is replaced only after
        a clear yes; otherwise the name is asked for again. source: never this file."""
        note = None
        while True:
            path = self.ui.file_dialog(title, folder, name, must_exist=False, note=note)
            if path and source and os.path.realpath(path) == os.path.realpath(source):
                folder, name = os.path.split(path)
                note = _("This is the text itself, type another name")
                continue
            if not path or path == own or not os.path.exists(path) or self.ui.confirm(
                    title, _("File \"%s\" already exists.\nReplace it?") % os.path.basename(path),
                    ((_("&Yes"), True), (_("&No, another name"), False)), default=1, cancel=False):
                return path
            folder, name = os.path.split(path)
            note = _("Type another name, or Esc to cancel")

    # ================================================================ encrypted files
    def _busy(self, text):
        """Show a message before work that takes a noticeable time."""
        self.message(text)
        self.draw(show_cursor=False)
        self.ui.refresh()

    def _password_form(self, title, text, new=False):
        """Ask for a password. It never gets into a macro or into the history."""
        if not self.docs:
            self.new_doc()              # the dialog needs a background

        def note(values):
            pw = values["password"]
            if not pw:
                return ""
            if new and values["again"] and values["again"] != pw:
                return _("The passwords are different")
            if any(ord(ch) > 126 for ch in pw):     # typed in the wrong keyboard layout?
                return _("Characters: %d, not only Latin") % len(pw)
            return _("Characters: %d") % len(pw)

        fields = [{"type": "edit", "name": "password", "label": _("Password:"), "secret": "show"}]
        if new:
            fields.append({"type": "edit", "name": "again", "label": _("The same again:"), "secret": "show"})
        fields.append({"type": "check", "name": "show", "label": _("&Show the password"), "value": False})
        self.keys.stop()                # a macro must not type into this dialog
        self.keys.private = True
        try:
            return self.ui.form(title, fields, text=text, note=note)
        finally:
            self.keys.private = False

    def _unlock(self, data, name, locks=()):
        """Decrypt with one of the known locks or with a password typed now: (data, Lock)."""
        crypt.describe(data)            # a file that cannot be opened is reported before asking
        crypt.require()
        known = [k for k in locks if k is not None] + (self._start_locks or [])
        ask = _("\"%s\" is protected by a password.") % name
        text = ask
        while True:
            if known:
                attempt = known.pop(0).open
            else:
                r = self._password_form(_("Password"), text)
                if r is None:
                    raise crypt.CryptError("cancel", _("Not opened: %s") % name)
                if not r["password"]:
                    text = _("Type the password, or press Esc.") + "\n" + ask
                    continue
                text = _("Wrong password. Check the keyboard layout and Caps Lock.") + "\n" + ask

                def attempt(d, pw=r["password"]):
                    return crypt.unlock(d, pw)
            if self.panes:
                self._busy(_("Checking the password..."))
            try:
                plain, lock = attempt(data)
            except crypt.CryptError as e:
                if e.kind == "password":
                    continue
                raise
            finally:
                self.msg = None
            lock.prepare()
            if self._start_locks is not None:
                self._start_locks.insert(0, lock)
                del self._start_locks[3:]       # each one takes time to try
            return plain, lock

    def _load(self, buf, path, codec=None, locks=()):
        """Buffer.load() for any file; False if it is encrypted and was not opened."""
        try:
            buf.load(path, codec, lambda data: self._unlock(data, os.path.basename(path), locks))
        except crypt.CryptError as e:
            self._tell(path, e)
            return False
        return True

    def _tell(self, path, e):
        if e.kind == "cancel":
            self.message(str(e), error=True)
        else:
            self.ui.message(_("Encrypted file"), "%s\n%s" % (os.path.basename(path), e), error=True)

    def _cannot_decrypt(self, path, codec, e):
        """Opening an encrypted file has failed. Return a document with what could be saved,
        "text" to open the file as it is, or None."""
        name = os.path.basename(path)
        if e.kind == "cancel":
            self.message(str(e), error=True)
            return None
        if not self.docs:
            self.new_doc()
        if e.kind == "damaged" and e.plain:
            if not self.ui.confirm(_("Encrypted file"), "%s\n%s\n\n%s" % (name, e, _(
                    "Open the undamaged part as a new document? The file itself will not be changed.")),
                    cancel=False):
                self.message(_("Not opened: %s") % name, error=True)
                return None
            buf = Buffer()
            buf.set_data(e.plain, codec)
            buf.lock = e.lock           # still secret: saved with the same password
            buf.saved_id = -1
            d = Document(buf, self.settings)
            d.lang = syntax.detect(path, buf.lines[0])
            self._add_doc(d)
            self.message(_("Part of %s, save it as a new file") % name, error=True)
            return d
        r = self.ui.confirm(_("Encrypted file"), "%s\n%s" % (name, e),
                            ((_("&Hex view"), "hex"), (_("As &text"), "text"), (_("&Cancel"), None)),
                            default=2, cancel=None)
        if r == "hex":
            self.hex_view_file(path)
            return None
        if r is None:
            self.message(_("Not opened: %s") % name, error=True)
        return r

    def cmd_password(self):
        """Protect the file with a password, change the password or remove it."""
        d = self.doc
        try:
            crypt.require()
        except crypt.CryptError as e:
            self.ui.message(_("Encryption"), str(e), error=True)
            return
        if d.buf.lock is not None:
            i = self.ui.choose(_("Encrypted file"), [_("Change the password..."), _("Remove the password...")],
                               width=44, hint=d.buf.lock.about())
            if i is None:
                return
            if i == 1:
                return self._remove_password(d)
        self._set_password(d)

    def _set_password(self, d):
        b = d.buf
        old = b.lock
        about = _("The file is saved encrypted right away, and ded will ask for the password to open it.\n"
                  "If you forget the password, nobody can restore the text.")
        text = about
        while True:
            r = self._password_form(_("New password"), text, new=True)
            if r is None:
                return self._password_kept(old)
            pw = r["password"]
            if not pw:
                text = _("Type a password, or press Esc.") + "\n" + about
                continue
            if pw != r["again"]:
                text = _("The passwords are different, type them again.") + "\n" + about
                continue
            if len(pw) < 8 and not self.ui.confirm(
                    _("Short password"), _("A password this short can be guessed quickly."),
                    ((_("&Use it anyway"), True), (_("&Type another"), False)), cancel=False):
                text = _("Nothing has changed yet. Type a longer password.") + "\n" + about
                continue
            break
        b.lock = crypt.Lock(pw, old.work if old else 0, old.armored if old else False)
        try:
            done = self.save_doc(d)
        except BaseException:
            b.lock = old
            raise
        if not done:
            b.lock = old
            return self._password_kept(old)
        self._drop_old_copies(b.path, old is not None)

    def _password_kept(self, lock):
        """After a cancelled or failed change: what state is the file in?"""
        self.message(_("The file is NOT encrypted") if lock is None else
                     _("The old password stays"), error=True)

    def _remove_password(self, d):
        if not self.ui.confirm(_("Remove the password"),
                               _("The file will be saved as text that anyone can read. Continue?"),
                               default=1, cancel=False):
            return self._password_kept(d.buf.lock)
        lock, d.buf.lock = d.buf.lock, None
        try:
            done = self.save_doc(d, unprotect=True)
        except BaseException:
            d.buf.lock = lock
            raise
        if not done:
            d.buf.lock = lock
            self._password_kept(lock)
        else:
            self.message(_("Password removed, the file is open text"))

    def _drop_old_copies(self, path, changed):
        """Copies next to the file that can be read without the new password."""
        names = [os.path.realpath(path) + "~", path + ".ded-recover"]
        old = [n for n in names if os.path.isfile(n) and (changed or not crypt.is_encrypted_file(n))]
        if old and not self.ui.confirm(_("Old copies"),
                                       _("These copies do not need the new password:\n%s\nDelete them?")
                                       % "\n".join(os.path.basename(n) for n in old), cancel=False):
            self.message(_("NOT encrypted: old copy %s") % os.path.basename(old[0])
                         if not changed else _("Opens with the old password: %s")
                         % os.path.basename(old[0]), error=True)
        elif old:
            for n in old:
                try:
                    os.unlink(n)
                except OSError as e:
                    self.ui.message(_("Error"), "%s\n%s" % (n, e.strerror or e), error=True)

    def _may_leave(self, title):
        """Text of an encrypted file is about to be written somewhere else."""
        if self.doc.buf.lock is None or self.ui.confirm(
                title, _("The new file will not have a password. Continue?"), default=1, cancel=False):
            return True
        self.message(_("Nothing was written"), error=True)
        return False

    # ================================================================ messages
    def message(self, text, error=False):
        self.msg = (text, error)
        self.msg_time = time.monotonic()

    # ================================================================ drawing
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
        self.ruler_y = None
        if self.cfg["ruler"] and bottom - y > 2:
            self.ruler_y = y
            y += 1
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
        if not self.panes:
            self.new_doc()          # a dialog while the first file is being opened
        H, W = self.layout()
        self._drawn = True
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
        if self.ruler_y is not None:
            self.draw_ruler(W)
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
        # padding shrinks on a narrow screen; clock and name only if there is room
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
                            p["tab_mod"] if d is not self.doc else p["tab_active"])
            self.tab_x.append((x, x + n, d))
            x += n
            self.ui.put(y, x, "│", p["tabs"])
            x += 1
            if x >= W:
                break

    def draw_ruler(self, W):
        """Ruler: columns, tab stops (▼), right margin (◄), cursor column."""
        p = self.pal
        pane = self.pane
        d = pane.doc
        y = self.ruler_y
        tw = self.settings.tab_width
        self.ui.fill(y, 0, W, p["tabs"])
        left = 0 if self.cfg["word_wrap"] else pane.left
        margin = self.settings.right_margin
        out = []
        for i in range(pane.text_w):
            col = left + i
            pos = col + 1
            if col == margin:
                ch = "◄"
            elif pos % 10 == 0:
                ch = str(pos // 10 % 10)
            elif col and col % tw == 0:
                ch = "▼"
            elif pos % 5 == 0:
                ch = ":"
            else:
                ch = "."
            out.append(ch)
        self.ui.put(y, pane.text_x, "".join(out), p["tabs"], pane.text_w)
        cx = d.vx() - left
        if 0 <= cx < pane.text_w:
            self.ui.put(y, pane.text_x + cx, out[cx], p["status_acc"])

    def draw_divider(self, W):
        p = self.pal
        d = self.panes[1].doc
        self.ui.fill(self.divider_y, 0, W, p["status"])
        self.ui.put(self.divider_y, 1, "══ " + d.buf.name + " ", p["status"])

    # ---------------------------------------------------------------- soft wrap
    def _wp(self, pane, r):
        return wrap_points(pane.doc.lines[r], pane.text_w, self.settings.tab_width)

    def _seg_of(self, starts, c):
        return max(0, bisect.bisect_right(starts, c) - 1)

    def _scroll_to_cursor(self, pane):
        d = pane.doc
        h, w = pane.h, pane.text_w
        if self.cfg["word_wrap"]:
            pane.left = 0
            k = self._seg_of(self._wp(pane, d.r), d.c)
            if (d.r, k) < (pane.top, pane.top_sub):
                pane.top, pane.top_sub = d.r, k
                return
            rows = 0
            r, sub = pane.top, pane.top_sub
            while r < d.r and rows < h:
                rows += len(self._wp(pane, r)) - sub
                sub = 0
                r = d.next_row(r)
                if r is None:
                    r = d.r
            rows += k - sub
            if rows >= h:
                r, sub = d.r, k
                for _i in range(h - 1):
                    if sub > 0:
                        sub -= 1
                    elif d.prev_row(r) is not None:
                        r = d.prev_row(r)
                        sub = len(self._wp(pane, r)) - 1
                pane.top, pane.top_sub = r, sub
            return
        pane.top_sub = 0
        if d.r < pane.top:
            pane.top = d.r
        elif d.r >= pane.top + h:
            hid = d.hidden
            if hid is None:
                pane.top = d.r - h + 1
            elif hid.count(0, pane.top, d.r) >= h:
                pane.top = d.step_rows(d.r, 1 - h)
        cx = d.vx()
        if cx < pane.left:
            pane.left = max(0, cx - w // 4)
        elif cx >= pane.left + w:
            pane.left = cx - w + 1 + w // 4

    def _visual_rows(self, pane):
        """Screen rows of a pane: (line number, start, end, start x, is first)."""
        d = pane.doc
        n = len(d.lines)
        out = []
        r = pane.top
        if not self.cfg["word_wrap"]:
            while len(out) < pane.h and r is not None and r < n:
                out.append((r, 0, len(d.lines[r]), pane.left, True))
                r = d.next_row(r)
            return out
        tw = self.settings.tab_width
        sub = pane.top_sub
        while len(out) < pane.h and r is not None and r < n:
            line = d.lines[r]
            starts = self._wp(pane, r)
            if sub >= len(starts):
                sub = len(starts) - 1
            for k in range(sub, len(starts)):
                s0 = starts[k]
                e0 = starts[k + 1] if k + 1 < len(starts) else len(line)
                out.append((r, s0, e0, col_to_x(line, s0, tw), k == 0))
                if len(out) >= pane.h:
                    break
            sub = 0
            r = d.next_row(r)
        return out

    def draw_pane(self, pane, W, active):
        p = self.pal
        d = pane.doc
        tw = self.settings.tab_width
        n = len(d.lines)
        wrap = self.cfg["word_wrap"]
        marks = d.buf.marks
        if active:
            d.reveal()
        hid = d.hidden
        folds = d.buf.folds is not None and d.buf.filter is None
        gw = len(str(n)) + 2 if self.cfg["line_numbers"] else 0
        gw = max(gw, 5) if gw else (2 if marks or folds else 0)
        pane.text_x = gw
        pane.text_w = max(1, W - gw)
        if active and self.follow:
            self._scroll_to_cursor(pane)
        pane.top = max(0, min(pane.top, n - 1))
        if hid is not None and hid[pane.top]:
            above = d.prev_row(pane.top)
            pane.top = above if above is not None else d.next_row(pane.top) or 0
            pane.top_sub = 0
        show_ws = self.cfg["show_whitespace"]
        margin = None
        if not wrap and (self.cfg["show_margin"] or self.settings.auto_wrap):
            margin = self.settings.right_margin
        lang = d.lang if self.cfg["syntax"] else None
        spell = self.speller if (self.cfg["spell_check"] and self.speller and not d.lang) else None
        sel_stream = sel_col = None
        if d.has_sel():
            if d.colsel:
                sel_col = d.col_rect()
            else:
                sel_stream = d.sel_range()
        rows = self._visual_rows(pane)
        pane.rowmap = []
        cur = None
        vx = d.vx()
        for i in range(pane.h):
            y = pane.y + i
            if i >= len(rows):
                self.ui.fill(y, 0, W, p["text"])
                continue
            r, s0, e0, left, first = rows[i]
            pane.rowmap.append((r, s0, e0, left))
            right = left + pane.text_w
            line = d.lines[r]
            last_seg = e0 >= len(line)
            is_cur = active and r == d.r and self.cfg["highlight_line"] and not d.has_sel()
            base = p["curline"] if is_cur else p["text"]
            spec = p["special_cur"] if is_cur else p["special"]
            sfx = "_cur" if is_cur else ""
            if gw:
                if first:
                    num = (str(r + 1).rjust(gw - 1) + " ") if self.cfg["line_numbers"] else "  "
                else:
                    num = " " * gw
                self.ui.put(y, 0, num, p["linenum_cur"] if (active and r == d.r) else p["linenum"])
                if first and r in marks:
                    self.ui.put(y, 0, "\u25a0", p["linenum_cur"])
                if first and folds and d.folded(r):
                    self.ui.put(y, gw - 1, "►", p["linenum_cur"])
            s = e = -1
            eol_sel = False
            cx1 = cx2 = -1
            if sel_stream:
                (r1, c1), (r2, c2) = sel_stream
                if r1 <= r <= r2:
                    s = c1 if r == r1 else 0
                    e = c2 if r == r2 else len(line)
                    eol_sel = r < r2 and last_seg
            elif sel_col:
                r1, r2, x1, x2 = sel_col
                if r1 <= r <= r2:
                    cx1, cx2 = x1, x2
            # very long line: highlight and spell check only the visible piece
            start = s0
            if not wrap and left and len(line) > LONG_LINE:
                start = max(0, x_to_col(line, left, tw) - 1)
            hl_line, hl_off = line, 0
            if len(line) > LONG_LINE:
                a0 = max(0, start - 200)
                b0 = (e0 if wrap else x_to_col(line, right, tw)) + 200
                while a0 > 0 and not line[a0 - 1].isspace() and start - a0 < 400:
                    a0 -= 1
                hl_line, hl_off = line[a0:b0], a0
            spans = []
            if lang:
                spans = [(a + hl_off, b + hl_off, p["syn_" + role + sfx])
                         for a, b, role in highlight(hl_line, lang)]
            if spell:
                errs = spell.errors(hl_line)
                if errs:
                    err_attr = p["syn_err" + sfx]
                    spans = sorted(spans + [(a + hl_off, b + hl_off, err_attr) for a, b in errs])
            si = 0
            segs = []
            last_x = left
            x0 = col_to_x(line, start, tw) if (wrap or start) else 0
            eol_x = x0
            for idx, x, w, txt, special in cells_from(line, start, x0, tw, show_ws):
                if idx >= e0 and wrap:
                    eol_x = None
                    break
                eol_x = x + w
                if x + w <= left:
                    continue
                if x >= right:
                    eol_x = None
                    break
                if w == 0:
                    if segs:
                        segs[-1][0].append(txt)
                    continue
                if cx1 >= 0:
                    insel = cx1 <= x < cx2
                else:
                    insel = s <= idx < e
                if insel:
                    attr = p["sel"]
                elif special == "emph":
                    attr = p["syn_tag" + sfx]
                elif special:
                    attr = spec
                else:
                    attr = base
                    while si < len(spans) and spans[si][1] <= idx:
                        si += 1
                    if si < len(spans) and spans[si][0] <= idx:
                        attr = spans[si][2]
                        # spelling mistake on top of the syntax color
                        for a_, b_, at in spans[si + 1:si + 3]:
                            if a_ <= idx < b_:
                                attr = at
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
                if show_ws and last_seg and eol_x is not None and left <= eol_x < right:
                    self.ui.put(y, pane.text_x + eol_x - left, "\u00b6",
                                p["sel"] if eol_sel else spec)
            if folds and last_seg and d.folded(r) and last_x >= left:
                self.ui.put(y, min(rest_x + 1, W - 8), " +%d " % (d.unit_end(r) - r), p["tabs"])
            if active and r == d.r and (s0 <= d.c < e0 or (d.c == e0 and last_seg) or (not wrap)):
                if cur is None:
                    cx = pane.text_x + vx - left
                    cur = (y, min(cx, W - 1) if wrap else cx)
        if not active or cur is None:
            return None
        cy, cx = cur
        if pane.text_x <= cx < W:
            if self.draw_mode:
                try:
                    self.scr.chgat(cy, cx, 1, p["draw_cursor"])
                except curses.error:
                    pass
            return cur
        return None

    def draw_status(self, W):
        p = self.pal
        y = self.status_y
        d = self.doc
        b = d.buf
        self.ui.fill(y, 0, W, p["status"])
        parts = []   # (text, color, priority: higher is dropped first on a narrow screen)
        if self.draw_mode:
            parts.append((_(" BOX: %s ") % _(DRAW_STYLES[self.draw_style][1]), p["status_acc"], 1))
        if b.filter is not None:
            parts.append((_(" SHOWN: %d of %d ") % (b.filter.rows.count(0), len(d.lines)), p["status_acc"], 1))
        if d.has_sel():
            parts.append((_(" %s: %d ln %d ch ") % ((_("Column") if d.colsel else _("Block"),) + d.sel_size()),
                          p["status_hi"], 4))
        parts.append((_(" Ln %d/%d  Col %d ") % (d.r + 1, len(d.lines), d.vx() + 1), p["status_hi"], 0))
        if self.cfg["show_whitespace"] and d.c < len(d.lines[d.r]):
            parts.append((" U+%04X " % ord(d.lines[d.r][d.c]), p["status"], 3))
        parts.append((" " + encodings.short_name(b.encoding) + " ", p["status"], 3))
        if b.lock is not None:
            parts.append((_(" CRYPT "), p["status_acc"], 1))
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
        # left part: message or file name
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
             ("4", N_("Box"), "draw_mode"), ("5", N_("Date"), "insert_datetime"), ("6", N_("Window"), "next_doc"),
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

    # ================================================================ main loop
    def loop(self):
        while self.running:
            self.draw()
            k = self.keys.read(1000)
            if k is None:
                try:
                    self.on_idle()
                except Exception as e:  # nor because of a check nobody has asked for
                    self.message(_("Error: %s") % e, error=True)
                    if os.environ.get("DED_DEBUG"):
                        raise
                continue
            self._dispatch(k)
            # handle queued key presses without redrawing: fast under key repeat
            if self.keys.playing and self.keys.interrupted():
                self._stop_macro(_("Macro stopped"))
            for _i in range(200):
                if not self.running:
                    break
                k = self.keys.read(0)
                if k is None:
                    break
                self._dispatch(k)
            self.autosave(typing=True)

    def _dispatch(self, k):
        if self.recording is not None:
            self._rec_mark = len(self.recording) - 1    # where the keys of this command start
            self._rec_private = self._rec_private or self.doc.buf.lock is not None
        self.prev_cmd, self.last_cmd = self.last_cmd, None
        if self.msg and time.monotonic() - self.msg_time > 0.3:
            self.msg = None
        try:
            if k == "Mouse" and not self._drawn:
                self.draw()         # the click was made on what the screen should show by now
            self._drawn = False
            self.handle(k)
            self.doc.reveal()
            if self.doc.blocked:
                self.doc.blocked = False
                self.message(_("The next line is hidden by the filter"))
        except Exception as e:  # the editor must not crash because a command failed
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
        if base in MOVE_KEYS and k not in self.bind:
            return self._move(base, mods)
        cmd = self.bind.get(k)
        if cmd and self._available(cmd):
            return self.execute(cmd)
        if k.startswith("M-") and len(k) == 3:
            # Alt+letter opens a menu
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
            if self._autocorrect_on(d):
                ch = self.autocorrect.capitalize(d, k)
                d.type_char(ch)
                self.autocorrect.after_type(d, ch)
                return
            d.type_char(k)
            return
        if k == "Enter":
            return d.newline()
        if k == "Esc":
            if self.draw_mode:
                self.draw_mode = False
                return
            if d.buf.filter is not None and not d.has_sel():
                return self._filter_off()
            d.clear_sel()
            return
        self.message(_("Key %s is not assigned") % k)

    def _vmove(self, n):
        """Move up/down by screen rows in soft wrap mode."""
        d = self.doc
        pane = self.pane
        tw = self.settings.tab_width
        if self._goal is None or self._goal[:2] != (d, d.cursor):
            starts = self._wp(pane, d.r)
            k = self._seg_of(starts, d.c)
            want = d.cur_x() - col_to_x(d.line(), starts[k], tw)
        else:
            want = self._goal[2]
        step = 1 if n > 0 else -1
        for _i in range(abs(n)):
            starts = self._wp(pane, d.r)
            k = self._seg_of(starts, d.c)
            if step < 0:
                if k > 0:
                    r, k2 = d.r, k - 1
                elif d.prev_row(d.r) is not None:
                    r = d.prev_row(d.r)
                    k2 = len(self._wp(pane, r)) - 1
                else:
                    d.set_cursor(d.r, 0)
                    break
            else:
                if k + 1 < len(starts):
                    r, k2 = d.r, k + 1
                elif d.next_row(d.r) is not None:
                    r, k2 = d.next_row(d.r), 0
                else:
                    d.set_cursor(d.r, len(d.line()))
                    break
            line = d.lines[r]
            st = self._wp(pane, r)
            s0 = st[k2]
            e0 = st[k2 + 1] if k2 + 1 < len(st) else len(line)
            c = x_to_col(line, col_to_x(line, s0, tw) + want, tw)
            if k2 + 1 < len(st):
                c = min(c, e0 - 1 if e0 > s0 else e0)
            d.r, d.c = r, max(s0, min(c, e0))
        d.want_x = d.cur_x()
        self._goal = (d, d.cursor, want)

    def _move(self, base, mods):
        d = self.doc
        if base not in ("Up", "Down", "PgUp", "PgDn"):
            self._goal = None
        ctrl = "C" in mods
        shift = "S" in mods
        alt = "M" in mods
        name = ("C-" if ctrl else "") + base
        if shift:
            d.start_sel(column=alt)
        elif d.has_sel() and not d.colsel and base in ("Left", "Right") and not ctrl:
            # without Shift an arrow collapses the selection to its own side
            a, b = d.sel_range()
            d.clear_sel()
            d.set_cursor(*(a if base == "Left" else b))
            return
        else:
            d.clear_sel()
        page = max(1, self.pane.h - 1)
        if shift and alt:
            # column block: the cursor may go past the end of the line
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
        elif name in ("Up", "Down", "PgUp", "PgDn") and self.cfg["word_wrap"] and not alt:
            n = {"Up": -1, "Down": 1, "PgUp": -page, "PgDn": page}[name]
            self._vmove(n)
            return
        elif name == "Up":
            d.move_vert(-1)
        elif name == "Down":
            d.move_vert(1)
        elif name == "Home":
            d.move_home()
        elif name == "End":
            d.move_end()
        elif name == "PgUp":
            self.pane.top = d.step_rows(self.pane.top, -page)
            d.move_vert(-page)
        elif name == "PgDn":
            self.pane.top = d.step_rows(self.pane.top, page)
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

    # ================================================================ mouse
    def on_mouse(self):
        try:
            _id, mx, my, _z, bs = read_mouse()
        except curses.error:
            return
        pressed = bs & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED)
        if bs & curses.BUTTON4_PRESSED or bs & BUTTON5:
            pane = self._pane_at(my) or self.pane
            self._scroll(pane, -3 if bs & curses.BUTTON4_PRESSED else 3)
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
        if self.drag and not pressed and pane is not self.pane:
            # the mouse left the text with the button down: select on and scroll
            if bs & curses.BUTTON1_RELEASED:
                self.drag = False
            elif bs & curses.REPORT_MOUSE_POSITION:
                self._drag_outside(-1 if my < self.pane.y else 1)
            return
        if pane is None:
            return
        if pane is not self.pane and pressed:
            self.active = self.panes.index(pane)
        d = self.doc
        pane = self.pane
        row = my - pane.y
        if pane.rowmap and 0 <= row < len(pane.rowmap):
            r, s0, e0, left = pane.rowmap[row]
        elif pane.rowmap:
            r, s0, e0, left = pane.rowmap[-1]
            if row >= len(pane.rowmap):
                mx = 10 ** 6
        else:
            r, s0, e0, left = 0, 0, len(d.lines[0]), 0
        if pressed and mx < pane.text_x and row < len(pane.rowmap) and s0 == 0 and d.unfold(r):
            return          # a click on "►" beside the line opens the section
        x = max(0, left + mx - pane.text_x)
        c = x_to_col(d.lines[r], x, self.settings.tab_width)
        c = max(s0, min(c, e0))
        if self.cfg["word_wrap"] and c == e0 and e0 < len(d.lines[r]) and e0 > s0:
            c = e0 - 1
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

    def _drag_outside(self, step):
        d = self.doc
        if self.pane.rowmap:
            r, s0, e0, _left = self.pane.rowmap[0 if step < 0 else -1]
            d.set_cursor(r, s0 if step < 0 else e0)
        self._scroll(self.pane, step)
        if self.cfg["word_wrap"]:
            self._vmove(step)
        else:
            d.move_vert(step)
        self.follow = True

    def _scroll(self, pane, n):
        """Scroll a pane by n screen rows, leaving the cursor where it is."""
        d = pane.doc
        if not self.cfg["word_wrap"]:
            pane.top = d.step_rows(pane.top, n)
            return
        r, sub = min(pane.top, len(d.lines) - 1), pane.top_sub
        for _i in range(abs(n)):
            if n > 0:
                if sub + 1 < len(self._wp(pane, r)):
                    sub += 1
                elif d.next_row(r) is not None:
                    r, sub = d.next_row(r), 0
            elif sub > 0:
                sub = min(sub, len(self._wp(pane, r))) - 1
            elif d.prev_row(r) is not None:
                r = d.prev_row(r)
                sub = len(self._wp(pane, r)) - 1
        pane.top, pane.top_sub = r, sub

    def _pane_at(self, y):
        panes = self.panes if self.split else [self.pane]
        for p in panes:
            if p.y <= y < p.y + p.h:
                return p
        return None

    # ================================================================ menu
    def _available(self, cmd):
        """Is the command not switched off in Tools -> Switch features?"""
        cfg = getattr(self, "cfg", config.DEFAULTS)
        return all(cfg[key] for key, _label, cmds in FEATURES if cmd in cmds)

    def _build_menus(self):
        menus = []
        for title, items in self._all_menus():
            out = []
            for it in items:
                if it is None and (not out or out[-1] is None):
                    continue
                if it is None or self._available(it[2]):
                    out.append(it)
            if out[-1] is None:
                out.pop()
            menus.append((title, out))
        return menus

    def _all_menus(self):
        return [
            (_("&File"), [
                (_("&New"), "C-n", "new"), (_("&Open..."), "F3", "open"),
                (_("&Recent files..."), "", "recent"), (_("&Journal of files..."), "", "journal"), None,
                (_("Open &book..."), "", "open_book"), (_("Read as boo&k"), "S-F3", "read_book"), None,
                (_("&Save"), "F2", "save"), (_("Save &as..."), "S-F2", "save_as"),
                (_("Sa&ve all"), "", "save_all"), (_("Encr&ypt with password..."), "", "password"), None,
                (_("&Encoding for saving..."), "", "set_encoding"),
                (_("Re&load with encoding..."), "", "reload_encoding"),
                (_("Line en&dings (LF/CRLF)..."), "", "set_eol"), None,
                (_("&Insert file..."), "", "insert_file"), (_("&Write block to file..."), "", "write_block"),
                (_("S&tatistics"), "", "stats"), None,
                (_("Export (HT&ML, RTF, DOCX, PDF)..."), "", "export"), (_("&Print..."), "C-p", "print"), None,
                (_("&Close window"), "C-w", "close"), (_("E&xit"), "M-x", "quit"),
            ]),
            (_("&Edit"), [
                (_("&Undo"), "C-z", "undo"), (_("&Redo"), "C-y", "redo"), None,
                (_("Cu&t"), "C-x", "cut"), (_("&Copy"), "C-c", "copy"),
                (_("&Paste"), "C-v", "paste"), (_("Paste from &history..."), "M-Ins", "paste_ring"),
                (_("Select &all"), "C-a", "select_all"), None,
                (_("&Delete line"), "F8", "delete_line"), (_("Dup&licate line"), "C-d", "duplicate"),
                (_("Mo&ve line up"), "M-Up", "line_up"), (_("Move line do&wn"), "M-Down", "line_down"),
                (_("Delete to &end of line"), "C-e", "delete_eol"),
                (_("Deleted te&xt..."), "S-F8", "trash"), None,
                (_("Word completio&n"), "M-/", "complete_word"),
                (_("&Insert date and time"), "F5", "insert_datetime"), None,
                (_("&Symbol table..."), "C-t", "symbols"),
                (_("&Overwrite mode"), "Ins", "toggle_overwrite"),
            ]),
            (_("&Search"), [
                (_("&Find..."), "F7", "find"), (_("Find &next"), "S-F7", "find_next"),
                (_("Find &previous"), "M-F7", "find_prev"), (_("&Replace..."), "C-r", "replace"), None,
                (_("&Show only lines with..."), "C-u", "filter"), None,
                (_("&Go to line..."), "C-g", "goto"), (_("Back to last &edit"), "S-F5", "go_back"), (_("Matching &bracket"), "C-]", "match_bracket"),
            ]),
            (_("&Block"), [
                (_("Select &word"), "", "select_word"), (_("Select &line"), "", "select_line"),
                (_("&Column block"), "M-c", "toggle_column"), None,
                (_("Indent &right"), "Tab", "indent"), (_("Indent l&eft"), "S-Tab", "unindent"), None,
                (_("&UPPER CASE"), "M-u", "upper"), (_("l&ower case"), "M-l", "lower"),
                (_("&Title Case"), "", "title"),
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
                (_("&Spaces instead of Tab"), "", "toggle_expand"), None,
                (_("Convert st&yled letters to plain"), "", "plain_letters"), None,
                (_("Aut&oCorrect while typing"), "", "toggle_autocorrect"),
                (_("AutoCorrect &dictionary..."), "", "autocorrect_list"),
            ]),
            (_("&View"), [
                (_("Line &numbers"), "", "toggle_numbers"),
                (_("Highlight &current line"), "", "toggle_curline"),
                (_("Show &invisible characters"), "C-F8", "toggle_ws"),
                (_("B&old fonts"), "", "toggle_bold"),
                (_("Right margin &guide"), "", "toggle_margin"),
                (_("R&uler"), "", "toggle_ruler"),
                (_("&Function key bar"), "", "toggle_fkeys"), None,
                (_("&Draw frames"), "F4", "draw_mode"), None,
                (_("Color &theme..."), "", "theme"), (_("&Mouse"), "", "toggle_mouse"),
                (_("Cursor &shape..."), "", "cursor_shape"),
                (_("&Backup copies (file~)"), "", "toggle_backup"),
                (_("&Autosave copies"), "", "toggle_autosave"),
                (_("R&estore session on start"), "", "toggle_session"), None,
                (_("Word w&rap"), "M-z", "toggle_word_wrap"),
                (_("S&yntax highlighting"), "", "toggle_syntax"),
                (_("Synta&x language..."), "", "syntax_lang"), None,
                (_("Fold or o&pen section"), "M--", "toggle_fold"),
                (_("Fold or open e&very section"), "M-_", "fold_all"), None,
                (_("&Language..."), "", "language"),
            ]),
            (_("&Window"), [
                (_("&Next"), "F6", "next_doc"), (_("&Previous"), "S-F6", "prev_doc"),
                (_("&List of windows..."), "M-0", "window_list"), None,
                (_("&Split screen"), "C-\\", "split"), (_("&Other half"), "F12", "other_pane"), None,
                (_("&Compare two texts..."), "", "compare"),
            ]),
            (_("&Tools"), [
                (_("Check &spelling..."), "C-F7", "spell_check"),
                (_("Spell check as you &type"), "", "toggle_spell"),
                (_("Spelling &languages..."), "", "spell_languages"), None,
                (_("&Record macro / stop"), "M-m", "macro_record"),
                (_("&Play macro"), "M-p", "macro_play"),
                (_("Play macro &N times..."), "", "macro_play_n"), None,
                (_("&Find in all windows..."), "", "find_all"),
                (_("Last search res&ults..."), "", "find_results"), None,
                (_("Toggle &bookmark"), "C-F2", "toggle_bookmark"),
                (_("Ne&xt bookmark"), "M-PgDn", "next_bookmark"),
                (_("Pre&vious bookmark"), "M-PgUp", "prev_bookmark"),
                (_("Bookmark l&ist..."), "", "bookmark_list"),
                (_("Clear book&marks"), "", "clear_bookmarks"), None,
                (_("&Add up numbers in block"), "", "sum_block"),
                (_("&Calculator..."), "M-=", "calc"),
                (_("&Hex view"), "C-F3", "hex_view"),
                (_("Hex view of &other file..."), "", "hex_open"), None,
                (_("S&witch features on and off..."), "", "features"),
                (_("&Key bindings..."), "", "keybindings"),
                (_("Settings fil&e..."), "", "settings_file"),
            ]),
            (_("&Help"), [
                (_("&Keys"), "F1", "help"), (_("&About"), "", "about"),
            ]),
        ]

    def _menu_for_alt(self, ch):
        """Menu index for Alt+letter: the highlighted letter of the current language first, then English."""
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
            "toggle_ws": c["show_whitespace"], "toggle_bold": c["bold"], "toggle_margin": c["show_margin"],
            "toggle_fkeys": c["fkey_bar"], "toggle_mouse": c["mouse"],
            "toggle_backup": c["backup"],
            "toggle_wrap": s.auto_wrap, "toggle_indent": s.auto_indent,
            "toggle_expand": s.expand_tabs, "toggle_overwrite": self.doc.overwrite,
            "toggle_column": self.doc.colsel and self.doc.has_sel(),
            "draw_mode": self.draw_mode, "split": self.split,
            "toggle_word_wrap": c["word_wrap"], "toggle_syntax": c["syntax"],
            "toggle_spell": c["spell_check"], "toggle_session": c["restore_session"],
            "toggle_autosave": c["autosave"], "macro_record": self.recording is not None,
            "toggle_ruler": c["ruler"], "toggle_autocorrect": c["autocorrect"],
            "filter": self.doc.buf.filter is not None, "password": self.doc.buf.lock is not None,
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
            # drop-down menu
            rows = []
            for it in items:
                if it is None:
                    rows.append(None)
                    continue
                label, key, cmd = it
                if not key or self.bind.get(key) != cmd:
                    key = next((k for k, v in self.bind.items() if v == cmd), "")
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
            mtop = min(mtop, len(rows) - vis)       # the window may have become taller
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
                    _id, mx, my, _z, bs = read_mouse()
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
            elif isinstance(k, tuple):
                continue        # text pasted into the terminal while a menu is open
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

    # ================================================================ commands
    def execute(self, cmd):
        fn = getattr(self, "cmd_" + cmd, None)
        if fn is None:
            self.message(_("Unknown command: %s") % cmd, error=True)
            return
        self.last_cmd = cmd
        if cmd in NEED_ALL_LINES and self.doc.buf.filter is not None:
            self.message(_("Some lines are hidden. Show all lines first (Esc)"), error=True)
            return
        return fn()

    # --- file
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
        home = os.path.expanduser("~")
        paths = list(self.state.recent)
        items = ["~" + p[len(home):] if p.startswith(home + os.sep) else p for p in paths]
        if not items:
            self.message(_("No recent files"))
            return
        i = self.ui.choose(_("Recent files"), items, filterable=True)
        if i is not None:
            self.open_path(paths[i])

    def cmd_journal(self):
        """Files by the day they were saved on; Enter opens one again."""
        sel = 0
        while True:
            entries = journal.entries()
            if not entries:
                self.message(_("The journal is empty: files appear here when you save them"))
                return
            rows, full = self._journal_rows(entries)
            i = self.ui.choose(_("Journal of files"), rows, min(sel, len(entries) - 1), full=full,
                               hint=_("Enter - open   Del - clear   Type a date or a name"),
                               filterable=True, delete=True)
            if i is None:
                return
            if isinstance(i, tuple):
                sel = i[1]
                self._clear_journal(entries[sel][0])
                continue
            path = entries[i][3]
            if os.path.isfile(path):
                self.open_path(path)
            else:
                self.message(_("File not found: %s") % path, error=True)
            return

    def _journal_rows(self, entries):
        """Rows cut to the screen width, and the whole dates and paths to filter by."""
        width = self.ui.size()[1] - 8
        home = os.path.expanduser("~")
        days = _("Mo Tu We Th Fr Sa Su").split()
        exists = {p: os.path.isfile(p) for p in {e[3] for e in entries}}
        rows, full = [], []
        for day, first, last, path in entries:
            y, m, d = day.split("-")
            when = "%s.%s.%s" % (d, m, y)
            if width >= 60:
                try:
                    when += " " + days[calendar.weekday(int(y), int(m), int(d))]
                except ValueError:      # no such date, the line was edited by hand
                    pass
                when += "  " + (first if first == last else first + "-" + last).ljust(11)
            else:
                when = "%s.%s %s" % (d, m, last)
            gone = "" if exists[path] else "  " + _("(no file)")
            if path.startswith(home + os.sep):
                path = "~" + path[len(home):]
            full.append("%s.%s.%s  %s%s" % (d, m, y, path, gone))
            room = max(6, width - display_width(when) - 2 - display_width(gone))
            rows.append(when + "  " + clip_left(path, room) + gone)
        return rows, full

    def _clear_journal(self, day):
        r = self.ui.confirm(_("Clear the journal"), _("What should be deleted from the journal?\n"
                                                      "The files themselves stay."),
                            ((_("&Day %s") % ".".join(reversed(day.split("-"))), "day"), (_("&All"), "all"),
                             (_("&Cancel"), None)), default=2, cancel=None)
        if r is not None:
            self._delete_journal(day if r == "day" else None)

    def _delete_journal(self, day=None):
        try:
            journal.clear(day)
        except OSError as e:
            self.ui.message(_("Error"), _("Cannot clear the journal:\n%s") % (e.strerror or e), error=True)

    def cmd_save(self):
        self.save_doc()

    def cmd_save_as(self):
        self.save_as()

    def cmd_save_all(self):
        n = failed = 0
        cur = self.doc
        for d in self.docs:
            if self._unsaved(d):
                self.show_doc(d)
                if self.save_doc(d):
                    n += 1
                else:
                    failed += 1
        self.show_doc(cur)
        if failed:
            self.message(_("NOT saved: %d, saved: %d") % (failed, n), error=True)
        else:
            self.message(_("Files saved: %d") % n)

    def _choose_encoding(self, title, current):
        codes, items = map(list, zip(*encodings.ENCODINGS))
        sel = codes.index(current) if current in codes else 0
        i = self.ui.choose(title, items, sel)
        return None if i is None else codes[i]

    def cmd_set_encoding(self):
        c = self._choose_encoding(_("Save with encoding"), self.doc.buf.encoding)
        if c:
            if c != self.doc.buf.encoding:
                self.doc.buf.encoding = c
                self.doc.buf.saved_id = -1      # not saved in this encoding yet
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
                                              default=1, cancel=False):
            self.message(_("Not reloaded, your changes are kept"))
            return
        pos = self.doc.cursor
        if not self._load(b, b.path, c, [b.lock]):
            return
        self._drop_autosave(self.doc)
        self.doc.clear_sel()
        self.doc.set_cursor(*pos)
        if b.lossy:
            self.message(_("Not all of it is %s, saving will ask") % encodings.short_name(c), error=True)
        else:
            self.message(_("Reloaded as %s") % encodings.display_name(c))

    def cmd_set_eol(self):
        opts = [("\n", "LF - Unix, Linux, macOS"), ("\r\n", "CRLF - Windows, DOS"), ("\r", _("CR - classic Mac"))]
        cur = [o[0] for o in opts].index(self.doc.buf.eol)
        i = self.ui.choose(_("Line endings"), [o[1] for o in opts], cur)
        if i is not None and opts[i][0] != self.doc.buf.eol:
            self.doc.buf.eol = opts[i][0]
            # mark the document as modified
            self.doc.buf.saved_id = -1
            self.message(_("Line endings: %s") % opts[i][1].split(" ")[0])

    def cmd_insert_file(self):
        d = os.path.dirname(self.doc.buf.path) if self.doc.buf.path else os.getcwd()
        path = self.ui.file_dialog(_("Insert file"), d)
        if not path:
            return
        try:
            tmp = Buffer()
            if not self._load(tmp, path):
                return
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
        if not self._may_leave(_("Write block")):
            return
        d = os.path.dirname(self.doc.buf.path) if self.doc.buf.path else os.getcwd()
        path = self.ui.file_dialog(_("Write block to file"), d, must_exist=False)
        if not path:
            self.message(_("Nothing was written"), error=True)
            return
        mode = "w"
        if os.path.exists(path):
            r = self.ui.confirm(_("Write block"), _("File exists."),
                                ((_("&Replace"), "w"), (_("A&ppend"), "a"), (_("&Cancel"), None)),
                                default=2, cancel=None)
            if r is None:
                self.message(_("Nothing was written"), error=True)
                return
            mode = r
        try:
            if mode == "a":
                if not self._append(path, text):
                    self.message(_("Nothing was written"), error=True)
                    return
            else:
                codec = self.doc.buf.encoding
                self._write_over(path, text.replace("\n", self.doc.buf.eol).encode(
                    codec, encodings.errors_for(codec)))
            self.message(_("Block written to %s") % os.path.basename(path))
        except UnicodeEncodeError as e:
            self.ui.message(_("Error"), _("Nothing was written. The encoding of the file (%s) does not have "
                                          "the character \"%s\".") % (e.encoding, e.object[e.start]), error=True)
        except OSError as e:
            self.ui.message(_("Error"), str(e), error=True)

    def _append(self, path, text):
        """Add a block to the end of a file in the encoding, with the line endings and the
        password of that file."""
        buf = Buffer()
        if not self._load(buf, path):
            return False
        if buf.lossy:
            self.ui.message(_("Error"), _("This is not a text file, or its encoding is unknown."), error=True)
            return False
        if buf.readonly:
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
        last = len(buf.lines) - 1
        buf.insert(last, len(buf.lines[last]), ("\n" if buf.lines[last] else "") + text)
        buf.save()
        return True

    def cmd_stats(self):
        lines, words, chars = self.doc.stats()
        b = self.doc.buf
        try:
            size = len(b.encode())
        except UnicodeEncodeError:
            size = len(b.text().encode("utf-8", "surrogateescape"))
        about = "" if b.lock is None else "\n" + _("Encryption: %s") % b.lock.about()
        self.ui.message(_("Statistics"),
                        _("Lines: %d\nWords: %d\nCharacters: %d\nWithout spaces: %d\nSize: %d bytes\nEncoding: %s")
                        % (lines, words, chars, sum(1 for ch in b.text() if not ch.isspace()), size,
                           encodings.display_name(b.encoding)) + about)

    def cmd_close(self):
        self.close_doc()

    def cmd_quit(self):
        for d in list(self.docs):
            if self._unsaved(d):
                self.show_doc(d)
                self.draw()
                if not self._may_close(d, _("Exit")):
                    return
        for d in self.docs:
            self._remember(d)
            self._drop_autosave(d)
        files = [os.path.abspath(d.buf.path) for d in self.docs if d.buf.path]
        cur = self.doc.buf.path
        cur = os.path.abspath(cur) if cur else None
        self.state.session = {"files": files, "active": files.index(cur) if cur in files else 0}
        self.running = False

    # --- edit
    def cmd_undo(self):
        if not self.doc.undo():
            self.message(_("Nothing to undo"))

    def cmd_redo(self):
        if not self.doc.redo():
            self.message(_("Nothing to redo"))

    def cmd_copy(self):
        d = self.doc
        if not d.has_sel():
            # without a selection copy the current line
            text, col = self._unit_text(d), False
        else:
            text, col = d.sel_text()
            self._note_part(d)
        self._set_clip(text, col)
        self.message(_("Copied: %d chars") % len(text))

    def cmd_cut(self):
        d = self.doc
        if not d.has_sel():
            text = self._unit_text(d)
            self._set_clip(text, False)
            d.delete_line(trash=False)
            return
        text, col = d.sel_text()
        self._note_part(d)
        self._set_clip(text, col)
        d._begin("edit")
        d.delete_sel(trash=False)
        d._end()

    def _unit_text(self, d):
        """The current line, or the whole section if it is a folded heading."""
        text = "\n".join(d.lines[d.r:d.unit_end(d.r) + 1]) + "\n"
        self.clip_lines, self.clip_part = text, None
        return text

    def _note_part(self, d):
        """The end of a line with its line break is not a whole line, see cmd_paste."""
        self.clip_part = d.sel_text()[0] if d.sel_range()[0][1] else None

    def _set_clip(self, text, col):
        self.clip = (text, col)
        clipboard.copy(text)
        self._push_ring(text, col)

    def _push_ring(self, text, col):
        if not text:
            return
        self.ring = [e for e in self.ring if e != (text, col)]
        self.ring.insert(0, (text, col))
        del self.ring[RING_SIZE:]

    def cmd_paste_ring(self):
        sys_text = clipboard.paste()
        if sys_text and sys_text != self.clip[0]:
            self._push_ring(sys_text, False)
        if not self.ring:
            self.message(_("Clipboard is empty"))
            return
        items = []
        for i, (text, col) in enumerate(self.ring):
            one = text.replace("\t", " ").replace("\n", "¶")
            if len(one) > 70:
                one = one[:67] + "..."
            tag = _("[block] ") if col else ""
            items.append(tag + one)
        i = self.ui.choose(_("Clipboard history"), items, 0, hint=_("Enter - paste"), filterable=True)
        if i is None:
            return
        text, col = self.ring[i]
        self.clip = (text, col)
        clipboard.copy(text)
        self._push_ring(text, col)
        self.cmd_paste()

    def cmd_paste(self):
        text, col = self.clip
        sys_text = clipboard.paste()
        if sys_text is not None and sys_text != text and sys_text != "":
            text, col = sys_text, False
        if not text:
            self.message(_("Clipboard is empty"))
            return
        if not col and text.endswith("\n") and not self.doc.has_sel() and \
                (text == self.clip_lines or text.count("\n") == 1 and text != self.clip_part):
            self._paste_lines(text)
            return
        if col and self.doc.buf.filter is not None:
            self.message(_("Some lines are hidden. Show all lines first (Esc)"), error=True)
            return
        self.doc.paste(text, col)

    def _paste_lines(self, text):
        """Whole lines are pasted above the current one, as in classic editors."""
        d = self.doc
        c = d.c
        d._begin("paste")
        d.buf.insert(d.r, 0, text)
        d.set_cursor(d.r + text.count("\n"), c)
        d._end()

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
                    _id, mx, my, _z, bs = read_mouse()
                except curses.error:
                    continue
                r = my - y - 1
                c = (mx - x - 2) // 3
                if 0 <= r < rows and 0 <= c < cols and r * cols + c < len(chars):
                    if r * cols + c == sel and bs & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED):
                        self._sym_sel = sel
                        return chars[sel]
                    sel = r * cols + c

    # --- search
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

    def _add_history(self, key, value):
        """What is looked for in an encrypted file must not be written to state.json."""
        self.state.add_history(key, value, private=any(d.buf.lock is not None for d in self.docs))

    def cmd_find(self):
        r = self._ask_query(_("Find"), self._search_fields())
        if not r:
            return
        self.search.update(r)
        self._add_history("find", r["query"])
        self._find(self.search["backward"])

    def _ask_query(self, title, fields):
        r = self.ui.form(title, fields)
        if r and not r["query"]:
            self.message(_("Nothing typed, nothing to look for"), error=True)
            return None
        return r

    def _find(self, backward):
        if not self.search["query"]:
            return self.cmd_find()
        pat = self._pattern()
        if pat is None:
            return
        res = self.doc.find(pat, backward)
        if not res:
            # a macro that goes on without its match would edit the wrong place
            self._stop_macro(_("Not found: %s") % self.search["query"])
        elif res == "wrapped":
            self.message(_("Search wrapped from the %s") % (_("end") if backward else _("beginning")))

    def cmd_find_next(self):
        self._find(False)

    def cmd_find_prev(self):
        self._find(True)

    def cmd_replace(self):
        r = self._ask_query(_("Replace"), self._search_fields(True))
        if not r:
            return
        self.search.update(r)
        self._add_history("find", r["query"])
        self._add_history("replace", r["replace"])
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
            self._tell_replaced(n, r["query"])
            return
        count, seen = 0, False
        area = _Area(d) if in_sel else None
        d.clear_sel()
        if area:
            d.set_cursor(*area.start)
        start = d.cursor
        wrapped = False
        while True:
            res = self._next_match(pat, area)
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
            seen = True
            if ans is None:
                break
            if ans == "a":
                d.buf.close_group()
                count += self._replace_rest(pat, repl, regex, start, wrapped, area)
                break
            if ans == "y":
                d._begin("edit")
                start = self._replace_one(pat, repl, regex, start, area)
                d._end()
                count += 1
        d.clear_sel()
        self._tell_replaced(count, None if seen else r["query"])

    def _tell_replaced(self, n, query):
        if n or query is None:
            self.message(_("Replaced: %d") % n)
        else:
            self.message(_("Not found: %s") % query, error=True)

    def _next_match(self, pat, area):
        """Find the next match, only inside the block if there is one."""
        while True:
            res = self.doc.find(pat, False)
            if not area or not res:
                return res
            where = area.where(*self.doc.sel_range()) if res != "wrapped" else "after"
            if where == "inside":
                return res
            if where == "after":
                return False
            if where != "right":        # it started to the left of the block: look again from its edge
                self.doc.clear_sel()
                self.doc.set_cursor(*where)

    def _replace_one(self, pat, repl, regex, start, area=None):
        """Replace the selected match. Return where the search started, which moves
        when the text before it gets longer or shorter."""
        d = self.doc
        first = d.sel_range()[0]
        old, new = d.replace_match(pat, repl, regex)
        if area:
            area.replaced(old, new)
        if start <= first:
            return start
        if start[0] == old[0]:
            return new[0], new[1] + max(0, start[1] - old[1])
        return start[0] + new[0] - old[0], start[1]

    def _replace_rest(self, pat, repl, regex, start, wrapped, area=None):
        """Replace the selected match and all that follow, around the end of the text
        up to the place where the search started. All of it is one undo step."""
        d = self.doc
        n = 0
        d._begin("edit")
        while True:
            start = self._replace_one(pat, repl, regex, start, area)
            n += 1
            res = self._next_match(pat, area)
            if not res or (res == "wrapped" and wrapped):
                break
            wrapped = wrapped or res == "wrapped"
            if wrapped and d.sel_range()[0] >= start:
                break
        d._end()
        return n

    def cmd_goto(self):
        v, text = "", ""
        while True:
            v = self.ui.prompt(_("Go to"), _("Line number (1-%d), or \"line:column\":") % len(self.doc.lines),
                               v, text=text)
            if not v:
                return
            try:
                line, _x, col = v.partition(":")
                line, col = int(line), int(col) if _x else None
                break
            except ValueError:
                text = _("Invalid line number")
        self.doc.goto_line(line)
        if col is not None:
            self.doc.set_cursor(self.doc.r, col - 1)

    def cmd_match_bracket(self):
        if not self.doc.match_bracket():
            self.message(_("No matching bracket"))

    # --- block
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

    # --- format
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
        v, text = str(value), ""
        while True:
            v = self.ui.prompt(title, label, v, width=50, text=text)
            if v is None:
                return None
            try:
                n = int(v.strip())
            except ValueError:
                text = _("A number is required")
                continue
            if lo <= n <= hi:
                return n
            text = _("Allowed range: %d to %d") % (lo, hi)

    def cmd_set_margin(self):
        n = self._ask_int(_("Right margin"), _("Text width (right margin column):"),
                          self.settings.right_margin, 10, 1000)
        if n:
            self.settings.right_margin = n
            self.cfg["right_margin"] = n
            self._save_cfg()
            self.message("%s: %d" % (_("Right margin"), n))

    def cmd_set_tab(self):
        n = self._ask_int(_("Tabulation"), _("Tab width:"), self.settings.tab_width, 1, 16)
        if n:
            self.settings.tab_width = n
            self.cfg["tab_width"] = n
            self._save_cfg()
            self.message("%s %d" % (_("Tab width:"), n))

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

    # --- view
    def _toggle_cfg(self, key):
        self.cfg[key] = not self.cfg[key]
        self._save_cfg()

    def cmd_toggle_numbers(self):
        self._toggle_cfg("line_numbers")

    def cmd_toggle_curline(self):
        self._toggle_cfg("highlight_line")

    def cmd_toggle_ws(self):
        self._toggle_cfg("show_whitespace")
        self.message(_("Invisible characters: %s") % (_("shown") if self.cfg["show_whitespace"] else _("hidden")))

    def cmd_toggle_bold(self):
        self._toggle_cfg("bold")
        self.pal.apply(self.cfg["theme"], self.cfg["bold"])
        self.scr.clear()

    def cmd_plain_letters(self):
        n = self.doc.plain_letters()
        self.message(_("Styled letters converted: %d") % n if n else _("No styled letters found"))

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
            self.autocorrect.ui_lang = codes[i]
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
            self.pal.apply(names[i], self.cfg["bold"])
            self._save_cfg()

    def _save_cfg(self):
        config.save_config(self.cfg)

    # --- windows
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

    # --- help
    def cmd_help(self):
        self.ui.view_text(_("Help - keys (Esc - close)"), help_text(get_language()))

    # ================================================================ background tasks
    def on_idle(self):
        """Once a second while no key is pressed."""
        self._check_external()
        self.autosave()

    # --- autosave
    @property
    def RECOVER(self):
        """Esc must not throw away unsaved text: only a clear no deletes the copy."""
        return (_("&Yes"), True), (_("&No, delete"), False), (_("&Later"), None)

    @staticmethod
    def _unsaved(doc):
        """Would the text be lost if this window were gone? Also true for a text without changes
        whose file has been deleted meanwhile."""
        b = doc.buf
        if b.modified:
            return True
        return b.stamp is not None and stamp(b.path) is None and b.lines != [""]

    def autosave(self, typing=False):
        """Write recovery copies from time to time: after a pause sooner than while typing, and
        less often if the texts are so big that it takes a noticeable time."""
        start = time.monotonic()
        if not self.cfg["autosave"] or \
                start - self.last_autosave < max(15 if typing else 5, 30 * self._copy_time):
            return
        self._autosave_all()
        self.last_autosave = time.monotonic()
        self._copy_time = self.last_autosave - start

    def _autosave_all(self):
        for doc in self.docs:
            try:
                if self._unsaved(doc):
                    self._write_copy(doc)
            except Exception as e:      # say so every time: nothing protects the text now
                self.message(_("No recovery copy: %s") % (getattr(e, "strerror", None) or e), error=True)

    def _write_copy(self, doc):
        """Write the recovery copy, encrypted if the file is, unless the last one has all of it."""
        b = doc.buf
        # the edit counter too: typing on continues the same undo group
        version = (b.path, b.state_id, b.edits, b.lock is None, b.encoding, b.eol)
        if doc.copy is not None and doc.copied == version:
            return
        data = recovery.pack(b.text())
        if b.lock is not None:
            data = b.lock.seal_copy(data)
        about = {"path": b.path and os.path.abspath(b.path), "time": time.time(),
                 "encoding": b.encoding, "eol": b.eol}
        doc.copy = self.copies.write(doc.copy, b.path, data, b.lock is not None, about)
        doc.copied = version

    def _copy_before_overwriting(self, doc):
        try:
            self._write_copy(doc)
        except Exception:
            pass                        # the file is still put back if writing fails

    def _drop_autosave(self, doc):
        """The text is saved or was refused: its copy is not needed any more."""
        if doc.copy is not None:
            self.copies.drop(doc.copy)
        doc.copy = doc.copied = None

    def _read_copy(self, copy, name, lock=None):
        """(text, its lock or None, time) of a recovery copy; None if it stays closed."""
        try:
            path = copy.file()
            with open(path, "rb") as f:
                data = f.read()
            when = os.path.getmtime(path)
        except (OSError, TypeError):
            return None
        used = None
        if path.endswith(".age"):
            try:
                data, used = self._unlock(data, _("Unsaved copy of %s") % name, [lock])
            except crypt.CryptError as e:
                self.message(str(e), error=True)
                return None
        return recovery.unpack(data), used, when

    @staticmethod
    def _restore_format(buf, copy):
        """Encoding and line endings of a text that has no file on the disk."""
        about = copy.about()
        try:
            buf.encoding = encodings.normalize(about["encoding"])
        except (KeyError, LookupError, AttributeError):
            pass
        if about.get("eol") in ("\n", "\r\n", "\r"):
            buf.eol = about["eol"]

    def _offer_autosave(self, doc, restore=False):
        """If an unsaved copy of the file was left by a crash, offer it. restore: the person has
        agreed already."""
        key = recovery.key_of(doc.buf.path)
        for copy in self.copies.left(key):
            found = self._read_copy(copy, doc.buf.name, doc.buf.lock)
            if found is None:
                return                  # one that could not be read this time must not be lost
            text, lock, when = found
            if text == doc.buf.text():
                self.copies.drop(copy)
                continue
            if not restore:
                self.draw()
                r = self.ui.confirm(_("Recovery"), _("An unsaved copy of \"%s\" from %s was found.\nRestore it?")
                                    % (doc.buf.name, time.strftime("%d.%m.%Y %H:%M", time.localtime(when))),
                                    self.RECOVER, cancel=None, sudden=True)
                if r is None:
                    self.message(_("Kept, ded will ask again next time"))
                    return
                if not r:
                    self.copies.drop(copy)
                    self.message(_("The unsaved copy was deleted"))
                    continue
            doc.set_text(text)
            if doc.buf.lock is None:
                doc.buf.lock = lock
            if doc.buf.stamp is None:
                self._restore_format(doc.buf, copy)
            doc.copy = copy
            self.message(_("Restored unsaved changes (Ctrl+Z to undo)"))
            return
        if any(c.key == key and c.window != self.copies.window and self.copies.alive(c)
               for c in self.copies.all()):
            self.message(_("Another ded window has unsaved changes here"), error=True)

    def _recover_untitled(self):
        known = {recovery.key_of(d.buf.path) for d in self.docs}
        copies = [c for c in self.copies.all() if c.key not in known and not self.copies.alive(c)
                  and (c.key == recovery.UNTITLED or not c.about().get("path"))]
        if recovery.UNTITLED in known:
            copies = self.copies.left(recovery.UNTITLED) + copies
        if not copies:
            return
        self.draw()
        r = self.ui.confirm(_("Recovery"), _("Found %d unsaved untitled document(s) from the last session.\n"
                                             "Restore them?") % len(copies), self.RECOVER, cancel=None, sudden=True)
        if r is None:
            self.message(_("Kept, ded will ask again next time"))
            return
        if not r:
            for c in copies:
                self.copies.drop(c)
            self.message(_("The unsaved copies were deleted"))
            return
        for c in reversed(copies):
            found = self._read_copy(c, _("Untitled"))
            if found is None:
                continue
            text, lock, _when = found
            doc = Document(Buffer(), self.settings)
            doc.buf.lock = lock
            self._restore_format(doc.buf, c)
            doc.copy = c
            doc._begin("edit")
            doc.buf.insert(0, 0, text)
            doc._end()
            doc.set_cursor(0, 0)
            self.docs.append(doc)
            self.show_doc(doc)

    def _recover_files(self):
        """Unsaved changes of files that are not open now: without this nobody would hear of
        them until the file is opened again."""
        known = {recovery.key_of(d.buf.path) for d in self.docs}
        copies = {}
        for c in self.copies.all():
            path = c.about().get("path")
            if c.key != recovery.UNTITLED and c.key not in known and isinstance(path, str) \
                    and not self.copies.alive(c):
                copies.setdefault(path, []).append(c)
        if not copies:
            return
        names = [os.path.basename(p) for p in copies]
        if self.args.files:
            self.message(_("Unsaved copies of other files: %s") % ", ".join(names), error=True)
            return
        shown = names[:5] + (["..."] if len(names) > 5 else [])
        self.draw()
        r = self.ui.confirm(_("Recovery"), _("Unsaved changes were found in files that are not open:\n%s\n"
                                             "Open and restore them?") % "\n".join(shown),
                            self.RECOVER, cancel=None, sudden=True)
        if r is None:
            self.message(_("Kept, ded will ask again next time"))
        elif r:
            for path in copies:
                self.open_path(path, quiet=True, log=False, restore=True)
        else:
            for found in copies.values():
                for c in found:
                    self.copies.drop(c)
            self.message(_("The unsaved copies were deleted"))

    # --- session
    def _restore_session(self):
        sess = self.state.session or {}
        saved = sess.get("files")
        saved = saved if isinstance(saved, list) else []
        files = [f for f in saved if isinstance(f, str) and os.path.isfile(f)]
        opened = [f for f in files if self.open_path(f, quiet=True, log=False) is not None]
        if opened:
            act = sess.get("active", 0)
            active = saved[act] if isinstance(act, int) and 0 <= act < len(saved) else None
            for d in self.docs:
                if d.buf.path == active:
                    self.show_doc(d)
                    break
            self.message(_("Session restored: %d file(s)") % len(opened))

    # --- file changed outside
    @staticmethod
    def _changed_on_disk(buf):
        # buf.stamp is None: the file did not exist when it was opened here, now it does
        now = stamp(buf.path)
        return now is not None and now != buf.stamp

    def _check_external(self):
        panes = self.panes if self.split else [self.pane]
        for pane in panes:
            d = pane.doc
            b = d.buf
            if not b.path or b.stamp is None:
                continue
            now = stamp(b.path)
            if now is None:
                if not getattr(d, "_gone", False):
                    d._gone = True
                    self.message(_("File \"%s\" was deleted or moved on disk") % b.name, error=True)
                continue
            d._gone = False
            if now in (b.stamp, getattr(d, "_not_loaded", None)):
                continue
            before, b.stamp = b.stamp, now
            if b.modified:
                self.draw()
                if not self.ui.confirm(_("File changed"),
                                       _("\"%s\" was changed by another program.\n"
                                         "Reload it and lose your changes?") % b.name,
                                       ((_("&Reload"), True), (_("&Keep mine"), False)), default=1,
                                       cancel=False, sudden=True):
                    self.message(_("Your text is kept, F2 writes it"))
                    continue
            if self.reload_doc(d):
                self.message(_("Reloaded \"%s\": changed on disk") % b.name)
                if b.lock is not None and b.disk_lock is None:
                    self.message(_("No longer encrypted on the disk: %s") % b.name,
                                 error=True)
            else:           # do not ask again, but do not let saving replace it silently
                b.stamp, d._not_loaded = before, now

    def reload_doc(self, d):
        """Reload the file from disk without losing the undo history."""
        b = d.buf
        tmp = Buffer()
        try:
            codec = b.disk_encoding if b.forced else lambda data: encodings.detect_again(data, b.disk_encoding)
            tmp.load(b.path, codec, lambda data: self._unlock(data, b.name, [b.lock]))
        except crypt.CryptError as e:
            self._tell(b.path, e)
            return False
        except (OSError, LookupError):
            return False
        b.disk_lock = tmp.lock
        b.lock = tmp.lock or b.lock     # stays protected if another program has written open text
        d.clear_sel()
        d.set_text(tmp.text())
        b.eol, b.big_endian, b.mixed_eol = tmp.eol, tmp.big_endian, tmp.mixed_eol
        b.encoding = b.disk_encoding = tmp.encoding
        b.lossy = tmp.lossy
        b.close_group()
        b.saved_id = b.state_id
        b.stamp = tmp.stamp
        b.readonly = tmp.readonly
        return True

    # ================================================================ bookmarks
    def cmd_toggle_bookmark(self):
        m = self.doc.buf.marks
        r = self.doc.r
        if r in m:
            m.discard(r)
            self.message(_("Bookmark removed"))
        else:
            m.add(r)
            self.message(_("Bookmark set on line %d") % (r + 1))

    def _jump_bookmark(self, step):
        m = sorted(self.doc.buf.marks)
        if not m:
            self.message(_("No bookmarks (Ctrl+F2 sets one)"))
            return
        r = self.doc.r
        nxt = [x for x in m if x > r] if step > 0 else [x for x in m if x < r][::-1]
        target = nxt[0] if nxt else (m[0] if step > 0 else m[-1])
        self.doc.clear_sel()
        self.doc.set_cursor(target, 0)

    def cmd_next_bookmark(self):
        self._jump_bookmark(1)

    def cmd_prev_bookmark(self):
        self._jump_bookmark(-1)

    def cmd_bookmark_list(self):
        items, targets = [], []
        for d in self.docs:
            for r in sorted(d.buf.marks):
                if r < len(d.lines):
                    items.append("%s:%d  %s" % (d.buf.name, r + 1, d.lines[r].strip()[:60]))
                    targets.append((d, r))
        if not items:
            self.message(_("No bookmarks (Ctrl+F2 sets one)"))
            return
        i = self.ui.choose(_("Bookmarks"), items, filterable=True)
        if i is not None:
            d, r = targets[i]
            self.show_doc(d)
            d.clear_sel()
            d.set_cursor(r, 0)

    def cmd_clear_bookmarks(self):
        self.doc.buf.marks.clear()
        self.message(_("Bookmarks cleared"))

    # ================================================================ macros
    def cmd_macro_record(self):
        if self.recording is None:
            if self.keys.playing:
                return
            self.recording = []
            self._rec_private = False
            self.message(_("Recording macro... Alt+M stops"))
        else:
            keys = [k for k in self.recording[:max(0, self._rec_mark)]
                    if self.bind.get(k) not in ("macro_record", "macro_play", "macro_play_n")]
            self.recording = None
            self._macro = keys if self._rec_private else None
            if not self._rec_private:
                self.state.macro = [list(k) if isinstance(k, tuple) else k for k in keys]
            self.message(_("Macro recorded: %d keys (Alt+P plays)") % len(keys))

    def _macro_keys(self):
        if self._macro is not None:
            return self._macro
        return [tuple(k) if isinstance(k, list) else k for k in self.state.macro]

    def cmd_macro_play(self, times=1):
        if self.recording is not None:
            self.message(_("Stop recording first (Alt+M)"), error=True)
            return
        if self.keys.playing:
            return
        keys = self._macro_keys()
        if not keys:
            self.message(_("No macro recorded (Alt+M starts recording)"))
            return
        self.keys.play(keys * times)

    def _stop_macro(self, text):
        self.keys.stop()
        self.message(text, error=True)

    def cmd_macro_play_n(self):
        n = self._ask_int(_("Play macro"), _("How many times?"), 10, 1, 100000)
        if n:
            self.cmd_macro_play(n)

    # ================================================================ find in all windows
    def cmd_find_all(self):
        fields = [f for f in self._search_fields() if f["name"] != "backward"]
        r = self._ask_query(_("Find in all windows"), fields)
        if not r:
            return
        self.search.update(r)
        self._add_history("find", r["query"])
        pat = self._pattern()
        if pat is None:
            return
        found = ((d, ln, m.start(), m.end())
                 for d in self.docs for ln, line in enumerate(d.lines)
                 for m in pat.finditer(line) if m.end() > m.start())
        res = list(itertools.islice(found, FIND_ALL_LIMIT))
        if not res:
            self.message(_("Not found: %s") % r["query"], error=True)
            return
        self.find_results = res
        self._show_find_results()

    def _show_find_results(self):
        res = self.find_results
        items = ["%s:%d:%d  %s" % (d.buf.name, ln + 1, a + 1, d.lines[ln].strip()[:70]) if ln < len(d.lines)
                 else d.buf.name for d, ln, a, b in res]
        i = self.ui.choose(_("Found: %d") % len(res), items, filterable=True)
        if i is not None:
            d, ln, a, b = res[i]
            if d in self.docs and ln < len(d.lines):
                self.show_doc(d)
                d.anchor = (ln, min(a, len(d.lines[ln])))
                d.colsel = False
                d.set_cursor(ln, min(b, len(d.lines[ln])))

    def cmd_find_results(self):
        if not self.find_results:
            return self.cmd_find_all()
        self._show_find_results()

    # ================================================================ keys and settings
    def cmd_keybindings(self):
        path = config.keys_path()
        if not os.path.exists(path):
            cmds = sorted(n[4:] for n in dir(self) if n.startswith("cmd_"))
            data = {"_help": "Key: command. Keys look like C-s (Ctrl+S), M-x (Alt+X), S-F7 (Shift+F7), "
                             "C-M-Up. Save this file (F2) to apply. Available commands: " + ", ".join(cmds)}
            data.update(sorted(self.bind.items()))
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=1)
            except OSError as e:
                self.ui.message(_("Error"), str(e), error=True)
                return
        self.open_path(path)
        self.message(_("Edit the bindings and save (F2) to apply"))

    def _reload_keys(self):
        self.bind = dict(BIND)
        bad = []
        if self._broken("keys.json"):
            return
        for k, v in config.load_keys().items():
            if hasattr(self, "cmd_" + v):
                self.bind[k] = v
            else:
                bad.append(v)
        if bad:
            self.message(_("Unknown commands in key bindings: %s") % ", ".join(bad[:5]), error=True)
        else:
            self.message(_("Key bindings applied"))

    def _broken(self, name):
        """Say so if a settings file cannot be read, instead of quietly ignoring it."""
        e = config.problem(name)
        if e:
            self.ui.message(_("Error"), _("There is a mistake in the file, it was not applied:\n%s") % e, error=True)
        return bool(e)

    def cmd_settings_file(self):
        if not config.problem("config.json"):
            self._save_cfg()
        self.open_path(config.config_path())

    def _reload_config(self):
        if self._broken("config.json"):
            return
        new = config.load_config()
        langs = self.cfg["spell_languages"]
        self.cfg.update(new)
        if self.cfg["spell_languages"] != langs:
            self.speller = None
        if self.cfg["spell_check"]:
            self._start_speller()
        for k in ("tab_width", "expand_tabs", "auto_indent", "right_margin", "auto_wrap"):
            setattr(self.settings, k, self.cfg[k])
        self._apply_features()
        set_language(self.cfg["language"])
        self.autocorrect.ui_lang = self.cfg["language"]
        self.menus = self._build_menus()
        self.pal.apply(self.cfg["theme"], self.cfg["bold"])
        self._setup_mouse()
        self.message(_("Settings applied"))

    # ================================================================ view: wrap, highlighting
    def cmd_toggle_word_wrap(self):
        self._toggle_cfg("word_wrap")
        for p in self.panes:
            p.top_sub = 0
            p.left = 0
        self.message(_("Word wrap: %s") % (_("on") if self.cfg["word_wrap"] else _("off")))

    def cmd_toggle_syntax(self):
        self._toggle_cfg("syntax")

    def cmd_syntax_lang(self):
        langs = [None] + list(syntax.NAMES)
        items = [_("Plain text")] + [syntax.NAMES[l] for l in langs[1:]]
        cur = langs.index(self.doc.lang) if self.doc.lang in langs else 0
        i = self.ui.choose(_("Syntax"), items, cur)
        if i is not None:
            self.doc.lang = langs[i]
            self.doc.prose = langs[i] is None

    def cmd_toggle_session(self):
        self._toggle_cfg("restore_session")

    def cmd_toggle_autosave(self):
        self._toggle_cfg("autosave")

    # ================================================================ spelling
    def _start_speller(self):
        if self.speller is None:
            langs = [l for l in self.cfg["spell_languages"] if l in ("en", "ru", "fr")] or ["en"]
            self.speller = Speller(langs, os.path.join(config.config_dir(), "dictionary.txt"))

    def cmd_toggle_spell(self):
        self._toggle_cfg("spell_check")
        if self.cfg["spell_check"]:
            self._start_speller()
        self.message(_("Spell check as you type: %s") % (_("on") if self.cfg["spell_check"] else _("off")))

    def cmd_spell_languages(self):
        opts = [("en", "English"), ("ru", "Русский"), ("fr", "Français")]
        cur = self.cfg["spell_languages"]
        fields = [{"type": "check", "name": c, "label": "&" + n, "value": c in cur} for c, n in opts]
        r = self.ui.form(_("Spelling languages"), fields, width=40)
        if r is None:
            return
        langs = [c for c, _n in opts if r[c]]
        if not langs:
            self.message(_("No language chosen, nothing changed"), error=True)
            return
        self.cfg["spell_languages"] = langs
        self._save_cfg()
        self.message("%s: %s" % (_("Spelling languages"), ", ".join(n for c, n in opts if c in langs)))
        self.speller = None
        self._start_speller()

    def cmd_spell_check(self):
        """Walk through the mistakes from the cursor with suggestions, as in word processors."""
        self._start_speller()
        sp = self.speller
        if not sp.ready:
            self.message(_("Loading dictionaries..."))
            self.draw()
            sp.wait(30)
        if not sp.dicts:
            self.ui.message(_("Spelling"), _("No dictionaries could be loaded."), error=True)
            return
        d = self.doc
        r, c = d.sel_range()[1] if d.has_sel() else d.cursor
        n = len(d.lines)
        checked = 0
        while r < n:
            if d.buf.filter is not None and d.buf.filter.rows[r]:
                r, c = r + 1, 0
                continue
            errs = [e for e in sp.errors(d.lines[r]) if e[0] >= c]
            if not errs:
                r, c = r + 1, 0
                continue
            a, b = errs[0]
            word = d.lines[r][a:b]
            d.anchor = (r, a)
            d.colsel = False
            d.set_cursor(r, b)
            self.follow = True
            self.message(_("Looking for suggestions..."))
            self.draw()
            sugg = sp.suggest(word)
            items = sugg + ([""] if sugg else []) + [_("Skip"), _("Ignore all"), _("Add to dictionary"), _("Edit by hand"), _("Stop")]
            self.msg = None
            i = self.ui.choose(_("Not in dictionary: %s") % word, items)
            if i is None or i == len(items) - 1:
                return
            choice = items[i]
            if i < len(sugg):           # by number: a suggestion may read "Stop" or "Skip" too
                d._begin("edit")
                d.buf.replace(r, a, r, b, choice)
                d._end()
                d.clear_sel()
                d.set_cursor(r, a + len(choice))
                c = a + len(choice)
            elif choice == _("Ignore all"):
                sp.ignore(word)
                c = b
            elif choice == _("Add to dictionary"):
                sp.add(word)
                c = b
            elif choice == _("Edit by hand"):
                v = self.ui.prompt(_("Spelling"), _("Replace with:"), word)
                if v:
                    d._begin("edit")
                    d.buf.replace(r, a, r, b, v)
                    d._end()
                    c = a + len(v)
                else:
                    c = b
                d.clear_sel()
                d.set_cursor(r, c)
            else:
                c = b
            checked += 1
        d.clear_sel()
        self.message(_("Spell check complete"))

    # ================================================================ export and print
    def _export(self, ext, title):
        d = self.doc
        base = os.path.splitext(d.buf.path)[0] if d.buf.path else os.path.join(os.getcwd(), "document")
        start = os.path.dirname(base)
        if not self._may_leave(title):
            return
        name = os.path.basename(base) + ext
        if d.buf.path and name == os.path.basename(d.buf.path):
            name = os.path.basename(base) + "-export" + ext     # not over the text itself
        path = self._new_file(title, start, name, source=d.buf.path)
        if not path:
            self.message(_("Nothing was written"), error=True)
            return
        text = d.sel_text()[0] if d.has_sel() else d.buf.text()
        try:
            if ext == ".html":
                data = export.to_html(text, d.buf.name).encode("utf-8")
            elif ext == ".rtf":
                data = export.to_rtf(text).encode("ascii")
            elif ext == ".docx":
                out = io.BytesIO()
                export.to_docx(text, out)
                data = out.getvalue()
            else:
                self.message(_("Converting to PDF..."))
                self.draw()
                tmp = tempfile.mkdtemp(prefix="ded-pdf-")
                try:
                    out = os.path.join(tmp, "document.pdf")
                    export.to_pdf(text, out)
                    with open(out, "rb") as f:
                        data = f.read()
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
            self._write_over(path, data)
        except RuntimeError as e:
            if str(e) == "office":
                self.ui.message(_("Export"), _("PDF export needs LibreOffice (soffice).\n"
                                               "Export to DOCX or HTML and print it to PDF from there."),
                                error=True)
            else:
                self.ui.message(_("Export"), _("Conversion failed."), error=True)
            return
        except OSError as e:
            self.ui.message(_("Error"), str(e), error=True)
            return
        self.message(_("Exported: %s") % path)

    def cmd_export(self):
        opts = [("html", "HTML"), ("rtf", "RTF (Word, WordPad, LibreOffice)"), ("docx", "DOCX (Word)"),
                ("pdf", "PDF")]
        i = self.ui.choose(_("Export"), [n for _c, n in opts])
        if i is not None:
            self.execute("export_" + opts[i][0])

    def cmd_export_html(self):
        self._export(".html", _("Export to HTML"))

    def cmd_export_rtf(self):
        self._export(".rtf", _("Export to RTF"))

    def cmd_export_docx(self):
        self._export(".docx", _("Export to DOCX"))

    def cmd_export_pdf(self):
        self._export(".pdf", _("Export to PDF"))

    def cmd_print(self):
        d = self.doc
        text = d.sel_text()[0] if d.has_sel() else d.buf.text()
        prn = export.printers()
        printer = None
        if len(prn) > 1:
            i = self.ui.choose(_("Printer"), prn)
            if i is None:
                return
            printer = prn[i]
        what = _("selection") if d.has_sel() else ("\"%s\"" % d.buf.name)
        n = self._ask_int(_("Print"), _("Print %s. Copies:") % what, 1, 1, 999)
        if not n:
            return
        try:
            export.print_text(text, printer, n)
        except RuntimeError as e:
            msg = str(e)
            if msg == "noprint":
                msg = _("No print system found (lp/lpr). Export to PDF or DOCX instead.")
            self.ui.message(_("Print"), msg, error=True)
            return
        self.message(_("Sent to printer"))

    # ================================================================ 0.4: forgotten conveniences
    def _autocorrect_on(self, d):
        prose = syntax.is_prose(d.buf.path) if d.prose is None else d.prose
        return (self.cfg["autocorrect"] and d.lang is None and prose and not self.draw_mode
                and not d.colsel)

    def cmd_toggle_autocorrect(self):
        self._toggle_cfg("autocorrect")
        self.message(_("AutoCorrect: %s") % (_("on") if self.cfg["autocorrect"] else _("off")))

    def cmd_autocorrect_list(self):
        path = autocorrect_file()
        if not os.path.exists(path):
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write("# AutoCorrect: one replacement per line, \"wrong=right\".\n"
                            "# Save this file (F2) to apply.\n"
                            "teh=the\nсдесь=здесь\n")
            except OSError as e:
                self.ui.message(_("Error"), str(e), error=True)
                return
        self.open_path(path)
        self.message(_("Add \"wrong=right\" lines and save (F2) to apply"))

    def _now(self):
        fmt = self.cfg.get("date_format") or "%H:%M %d.%m.%Y"
        try:
            return time.strftime(fmt)
        except ValueError:
            return time.strftime("%H:%M %d.%m.%Y")

    def cmd_insert_datetime(self):
        self.doc.insert_text(self._now(), "paste")
        self.doc.buf.close_group()

    def cmd_go_back(self):
        """Shift+F5 as in Word: cycle through the places of the latest edits."""
        d = self.doc
        spots = [s for s in d.buf.spots if s[0] < len(d.lines)]
        if not spots:
            self.message(_("No edits yet"))
            return
        if self.prev_cmd == "go_back" and self._back_i is not None:
            i = self._back_i - 1
        else:
            i = len(spots) - 1
            if spots[i][0] == d.r and len(spots) > 1:
                i -= 1
        if i < 0:
            i = len(spots) - 1
        i = min(i, len(spots) - 1)
        self._back_i = i
        d.clear_sel()
        d.set_cursor(*spots[i])
        self.message(_("Edit location %d of %d") % (len(spots) - i, len(spots)))

    def cmd_sum_block(self):
        d = self.doc
        text = d.sel_text()[0] if d.has_sel() else d.line()
        nums = calc.numbers(text)
        if not nums:
            self.message(_("No numbers in the block"), error=True)
            return
        comma = "," in text and "." not in text
        total = sum(nums)
        avg = total / len(nums)
        q = max((-n.as_tuple().exponent for n in nums if n.as_tuple().exponent < 0), default=0)
        avg = round(avg, max(q, 2))
        res = calc.dec_fmt(total, comma)
        info = (_("Numbers: %d") % len(nums) + "\n" + _("Sum: %s") % res + "\n"
                + _("Average: %s") % calc.dec_fmt(avg, comma) + "\n"
                + _("Min: %s   Max: %s") % (calc.dec_fmt(min(nums), comma), calc.dec_fmt(max(nums), comma)))
        self._offer_result(_("Sum of numbers"), info, res)

    def _offer_result(self, title, info, res, sep=" "):
        r = self.ui.confirm(title, info, ((_("&Insert"), "ins"), (_("&Copy"), "copy"),
                                          (_("Clo&se"), None)), cancel=None)
        if r == "ins":
            d = self.doc
            if d.has_sel() and d.colsel:
                # the column total goes on a new line below the block, at the same column
                r1, r2, x1, _x2 = d.col_rect()
                d.clear_sel()
                d.set_cursor(r2, len(d.lines[r2]))
                d.insert_text("\n" + " " * x1 + res, "paste")
            elif d.has_sel():
                _a, b = d.sel_range()
                d.clear_sel()
                d.set_cursor(*b)
                d.insert_text(sep + res, "paste")
            else:
                d.insert_text(res, "paste")
            d.buf.close_group()
        elif r == "copy":
            self._set_clip(res, False)
            self.message(_("Copied: %s") % res)

    def cmd_calc(self):
        """Calculator: the selected expression, "expression =" before the cursor, or input."""
        d = self.doc
        if d.has_sel() and not d.colsel:
            expr = d.sel_text()[0]
            try:
                v, comma = calc.evaluate(expr)
                res = calc.fmt(v, comma)
            except calc.CalcError:
                self.message(_("Cannot calculate: %s") % expr.strip()[:40], error=True)
                return
            self._offer_result(_("Calculator"), "%s = %s" % (" ".join(expr.split()), res), res, " = ")
            return
        before = d.line()[:d.c]
        if before.rstrip().endswith("="):
            found = calc.eval_tail(before)
            if found:
                _e, v, comma = found
                try:
                    res = calc.fmt(v, comma)
                except calc.CalcError:
                    res = None
                if res is not None:
                    d.insert_text(("" if before.endswith(" ") else " ") + res, "paste")
                    d.buf.close_group()
                    return
        found = calc.eval_tail(before)
        expr = found[0] if found else ""
        if self.cfg["calc_buttons"] and calcpad_fits(self.ui):
            return self._calc_window(expr)
        while True:
            expr = self.ui.prompt(_("Calculator"), _("&Expression (+ - * / ^ %, sqrt, sin, pi...):"),
                                  expr, history=self.state.get_history("calc"))
            if not expr:
                return
            self._add_history("calc", expr)
            try:
                v, comma = calc.evaluate(expr)
                res = calc.fmt(v, comma)
                break
            except calc.CalcError:
                self.ui.message(_("Calculator"), _("Cannot calculate: %s") % expr, error=True)
        self._offer_result(_("Calculator"), "%s = %s" % (expr.strip(), res), res)

    def _calc_window(self, expr):
        pad = CalcPad(self.ui, expr, self.state.get_history("calc"))
        r = pad.run()
        for e in pad.used:
            self._add_history("calc", e)
        if r is None:
            return
        action, res = r
        if action == "copy":
            self._set_clip(res, False)
            self.message(_("Copied: %s") % res)
            return
        d = self.doc
        d.clear_sel()
        # "12*3" before the cursor was calculated as it is: "12*3 = 36"
        d.insert_text((" = " if expr and pad.calc.expr == expr else "") + res, "paste")
        d.buf.close_group()

    # ================================================================ 0.6: filter, sections, deleted text
    def cmd_filter(self):
        """Show only the lines with a word; a second press shows all lines again."""
        d = self.doc
        if d.buf.filter is not None:
            return self._filter_off()
        fields = [f for f in self._search_fields() if f["name"] != "backward"]
        fields.append({"type": "check", "name": "without", "label": _("Lines wi&thout it"), "value": False})
        r = self._ask_query(_("Show only lines with"), fields)
        if not r:
            return
        without = r.pop("without")
        self.search.update(r)
        self._add_history("find", r["query"])
        pat = self._pattern()
        if pat is None:
            return
        n = d.set_filter(pat, without)
        if not n:
            self.message(_("Not found: %s") % r["query"], error=True)
            return
        self.draw_mode = False
        self.message(_("Esc - show all lines"))

    def _filter_off(self):
        self.doc.show_all()
        self.message(_("All lines are shown"))

    def cmd_toggle_fold(self):
        res = self.doc.toggle_fold()
        if res is None:
            self.message(_("No section here: no heading and no indented lines"))
        elif res == "folded":
            self.message(_("Section folded. The same key opens it"))

    def cmd_fold_all(self):
        d = self.doc
        if d.buf.folds is not None:
            d.unfold_all()
            self.message(_("All sections are open"))
            return
        n = d.fold_all()
        self.message(_("Sections folded: %d") % n if n else _("No sections in this text"))

    def cmd_trash(self):
        """Put a deleted line or block back without undoing later edits."""
        items = self.trash.items
        if not items:
            self.message(_("Nothing was deleted yet"))
            return
        rows = []
        for e in items:
            where, start, n = Trash.label(e)
            rows.append("%s  %s%s" % (where, clip(start, 60)[0], _("  [%d lines]") % n if n > 1 else ""))
        i = self.ui.choose(_("Deleted text"), rows, hint=_("Enter - put back at the cursor"), filterable=True)
        if i is None:
            return
        text, kind, _where = items[i]
        d = self.doc
        if kind == "column" and d.buf.filter is not None:
            self.message(_("Some lines are hidden. Show all lines first (Esc)"), error=True)
            return
        d.clear_sel()
        d.buf.close_group()
        if kind == "lines":
            r = d.r
            self._paste_lines(text + "\n")
            d.set_cursor(r, 0)
        else:
            d.paste(text, kind == "column")
        d.buf.close_group()
        self.message(_("Put back. Ctrl+Z removes it again"))

    # ================================================================ comparing
    def cmd_compare(self):
        left = self.doc
        others = [d for d in self.docs if d is not left]
        right = None
        if others:
            sel = others.index(self.compared) if self.compared in others else 0
            i = self.ui.choose(_("Compare \"%s\" with") % clip(left.buf.name, 40)[0],
                               [d.buf.path or d.buf.name for d in others] + [_("Another file...")], sel)
            if i is None:
                return
            if i < len(others):
                right = others[i]
        if right is None:
            right = self._file_to_compare(left)
        if right is not None:
            self._compare(left, right)

    def _file_to_compare(self, left):
        path = self.ui.file_dialog(_("Compare with file"), os.path.dirname(left.buf.path or "") or None)
        if not path:
            return None
        buf = Buffer(path)
        try:
            if not self._load(buf, path):
                return None
        except (OSError, LookupError) as e:
            self.ui.message(_("Error"), _("Cannot open file:\n%s\n%s") % (path, e), error=True)
            return None
        return Document(buf, self.settings)

    def _compare(self, left, right):
        self.compared = right
        texts = (left.lines, right.lines)
        if left.lines == right.lines:
            self.ui.message(_("Compare"), _("The texts are the same."))
            return
        self.message(_("Comparing..."))
        self.draw(show_cursor=False)
        self.ui.refresh()
        self.msg = None
        names = [d.buf.path or d.buf.name for d in (left, right)]
        res = CompareView(self.ui, names, texts, self.settings.tab_width).run()
        self.scr.clear()
        if res is None:
            return
        side, line = res
        d = (left, right)[side]
        if d in self.docs:
            self.show_doc(d)
        else:
            d = self.open_path(d.buf.path, d.buf.encoding, log=False, locks=[d.buf.lock])
        if d is not None:
            d.goto_line(line + 1)

    # ================================================================ switching features
    def cmd_features(self):
        fields = [{"type": "check", "name": key, "label": _(label), "value": self.cfg[key]}
                  for key, label, _cmds in FEATURES]
        fields.append({"type": "check", "name": "calc_buttons", "label": _("Calculator with &buttons"),
                       "value": self.cfg["calc_buttons"]})
        r = self.ui.form(_("Features"), fields, width=56, hint=_("Space - on/off   Enter - OK   Esc - cancel"))
        if r is None:
            return
        was_on = self.cfg["journal"]
        self.cfg.update(r)
        self._apply_features()
        self.menus = self._build_menus()
        self._save_cfg()
        self.message(_("Settings applied"))
        if was_on and not self.cfg["journal"] and journal.entries():
            if self.ui.confirm(_("Journal of files"), _("The journal is switched off.\n"
                                                        "Delete what it has collected so far?"),
                               default=1, cancel=False):
                self._delete_journal()

    def _apply_features(self):
        """A feature that is switched off leaves no hidden lines and keeps no text."""
        self.settings.trash = self.trash if self.cfg["trash"] else None
        if not self.cfg["trash"]:
            self.trash.items.clear()
        for d in self.docs:
            if not self.cfg["filter"]:
                d.show_all()
            if not self.cfg["folding"]:
                d.unfold_all()

    def cmd_complete_word(self):
        """Complete a word from words in open documents (like Ctrl+N in Vim, Alt+/ in Emacs)."""
        d = self.doc
        comp = self._comp
        if (self.prev_cmd == "complete_word" and comp and comp["doc"] is d
                and d.cursor == comp["end"]):
            r, c0 = comp["start"]
            cands = comp["cands"]
            comp["i"] = (comp["i"] + 1) % (len(cands) + 1)
            word = cands[comp["i"]] if comp["i"] < len(cands) else comp["prefix"]
            d._begin("complete")
            d.buf.replace(r, c0, d.r, d.c, word)
            d.set_cursor(r, c0 + len(word))
            d._end()
            comp["end"] = d.cursor
            if comp["i"] < len(cands):
                self.message(_("Completion %d of %d") % (comp["i"] + 1, len(cands)))
            else:
                self.message(_("Back to the original"))
            return
        if d.has_sel():
            d.clear_sel()
        line = d.line()
        s = d.c
        while s > 0 and is_word(line[s - 1]):
            s -= 1
        prefix = line[s:d.c]
        if not prefix:
            self.message(_("Type the beginning of a word first"))
            return
        cands = self._completions(d, prefix)
        if not cands:
            self.message(_("No completions for \"%s\"") % prefix)
            self._comp = None
            return
        self._comp = {"doc": d, "start": (d.r, s), "prefix": prefix, "cands": cands, "i": -1,
                      "end": d.cursor}
        self.last_cmd = "complete_word"
        self.prev_cmd = "complete_word"
        self.cmd_complete_word()

    def _completions(self, d, prefix):
        """Words with this prefix: nearest to the cursor first, same case first.
        A word in another case is adapted to what was typed (Bea -> Beautiful)."""
        rx = re.compile(r"(?<!\w)" + re.escape(prefix) + r"\w+", re.IGNORECASE)
        found = []

        def scan(lines):
            for line in lines:
                for m in rx.finditer(line):
                    found.append(m.group(0))
                if len(found) >= 400:
                    return True
            return False

        r = d.r
        here = d.lines[r]
        found.extend(m.group(0) for m in reversed(list(rx.finditer(here[:d.c - len(prefix)]))))
        # nearest lines first: up, then down, then other windows
        if not scan(d.lines[r - 1::-1] if r else []):
            found.extend(m.group(0) for m in rx.finditer(here[d.c:]))
            if not scan(d.lines[r + 1:]):
                for other in self.docs:
                    if other is not d and scan(other.lines):
                        break
        same = [w for w in found if w.startswith(prefix)]

        def adapt(w):
            rest = w[len(prefix):]
            if prefix.isupper() and len(prefix) > 1:
                return prefix + rest.upper()
            if prefix.islower() and w.isupper():
                return prefix + rest.lower()
            return prefix + rest
        other = [adapt(w) for w in found if not w.startswith(prefix)]
        return list(dict.fromkeys(same + other))[:200]

    # ================================================================ reading mode
    def read_book_file(self, path, codec=None, data=None, name=None):
        if not self.docs:
            self.new_doc()                  # dialogs need a background
        if data is None and crypt.is_encrypted_file(path):
            try:
                with open(path, "rb") as f:
                    data = self._unlock(f.read(), os.path.basename(path))[0]
            except crypt.CryptError as e:
                return self._tell(path, e)
            except OSError as e:
                self.ui.message(_("Error"), _("Cannot open file:\n%s\n%s") % (path, e), error=True)
                return
            name = syntax.without_age(path)
        self.message(_("Opening the book..."))
        self.draw(show_cursor=False)
        self.ui.refresh()
        try:
            book = books.load(name or path, data=data, codec=codec)
        except books.BookError as e:
            self.msg = None
            self.ui.message(_("Reading mode"), _("Cannot open the book:\n%s\n%s") % (
                os.path.basename(name or path or ""), e), error=True)
            return
        self.msg = None
        key = os.path.abspath(path) if path else None
        pos = self.state.book_position(key) if key else None
        before = (self.cfg.get("reader_justify"), self.cfg.get("reader_width"), self.cfg.get("reader_pages"))
        pos = Reader(self.ui, book, pos, self.cfg).run()
        if key:
            self.state.set_book_position(key, pos)
            self.state.save()
        if before != (self.cfg.get("reader_justify"), self.cfg.get("reader_width"), self.cfg.get("reader_pages")):
            self._save_cfg()
        self.scr.clear()

    def cmd_open_book(self):
        p = self.ui.file_dialog(_("Open book"), os.path.dirname(self.doc.buf.path or "") or None)
        if p:
            self.read_book_file(p)

    def cmd_read_book(self):
        b = self.doc.buf
        if b.path and os.path.isfile(b.path) and not b.modified and b.lock is None:
            return self.read_book_file(b.path, b.encoding)
        text = "\n".join(self.doc.lines)
        name = syntax.without_age(b.name) if b.path else "untitled.txt"
        self.read_book_file(b.path, "utf-8", data=text.encode("utf-8", "surrogateescape"), name=name)

    def hex_view_file(self, path):
        try:
            src = Source(path=path)
        except OSError as e:
            self.ui.message(_("Error"), _("Cannot open file:\n%s\n%s") % (path, e), error=True)
            return
        HexView(self.ui, os.path.basename(path), src).run()

    def cmd_hex_view(self):
        d = self.doc
        b = d.buf
        if b.path and os.path.isfile(b.path) and not b.modified:
            return self.hex_view_file(b.path)
        try:
            data = b.encode()
        except UnicodeEncodeError:
            data = b.encode("utf-8")
        HexView(self.ui, b.name, Source(data=data)).run()

    def cmd_hex_open(self):
        p = self.ui.file_dialog(_("Hex view"), os.path.dirname(self.doc.buf.path or "") or None)
        if p:
            self.hex_view_file(p)

    def cmd_toggle_ruler(self):
        self._toggle_cfg("ruler")

    def cmd_about(self):
        rows = sysinfo.collect(self.scr)
        w = max(display_width(_(k)) for k, _v in rows) + 2
        lines = ["Dornix Editor (ded) %s" % __version__, "", _("System information:")]
        for k, v in rows:
            lines.append("  " + _(k).ljust(w) + v)
        lines += ["", _("Settings: %s") % config.config_dir()]
        self.ui.view_text(_("About Dornix Editor"), "\n".join(lines))

    def cmd_menu(self):
        self.run_menu(0)

    def cmd_newline(self):
        d = self.doc
        if self._autocorrect_on(d) and not d.has_sel():
            self.autocorrect.fix_word(d, d.c)
        d.newline()


class _Area:
    """The block that "Ask each" replaces in; it moves and grows with the replacements."""

    def __init__(self, d):
        self.spans = d.sel_spans()
        self.last = max(self.spans)
        r = min(self.spans)
        self.start = r, self.spans[r][0]
        self.down = 0               # lines added so far
        self.line, self.right = None, 0     # how far the rest of this line has moved

    def where(self, a, b):
        """Is the match a..b "inside" the block, "after" it or to the "right" of it on the same
        line? If it starts to the left, return the place where the block starts there."""
        r = a[0] - self.down
        if r > self.last:
            return "after"
        dx = self.right if r == self.line else 0
        c1, c2 = self.spans[r]
        if a[1] < c1 + dx:
            return a[0], c1 + dx
        return "inside" if b[1] <= c2 + dx else "right"

    def replaced(self, old, new):
        r = old[0] - self.down
        self.right = (self.right if r == self.line else 0) + new[1] - old[1]
        self.line = r
        self.down += new[0] - old[0]


RING_SIZE = 20
FIND_ALL_LIMIT = 5000

# what can be switched off: (setting, name, its commands)
FEATURES = [
    ("filter", N_("&Show only lines with a word"), {"filter"}),
    ("trash", N_("List of &deleted text"), {"trash"}),
    ("folding", N_("&Folding of sections"), {"toggle_fold", "fold_all"}),
    ("compare", N_("&Comparing two texts"), {"compare"}),
    ("journal", N_("&Journal of files you save"), {"journal"}),
    ("encryption", N_("&Encryption with a password"), {"password"}),
]
# these commands move lines past each other or join them, so nothing may be hidden in between
NEED_ALL_LINES = {"line_up", "line_down", "sort", "sort_rev", "format_para", "format_para_justify",
                  "format_all", "draw_box", "draw_box2", "draw_mode", "toggle_fold", "fold_all"}

MENU_ALT = ["f", "e", "s", "b", "o", "v", "w", "t", "h"]

BIND = {
    "F1": "help", "F2": "save", "C-s": "save", "S-F2": "save_as", "F3": "open", "C-o": "open",
    "F4": "draw_mode", "F5": "insert_datetime", "S-F5": "go_back", "C-g": "goto", "F6": "next_doc", "S-F6": "prev_doc",
    "F7": "find", "C-f": "find", "S-F7": "find_next", "C-l": "find_next", "M-F7": "find_prev",
    "C-r": "replace", "F8": "delete_line", "C-k": "delete_line", "F9": "format_para",
    "S-F9": "format_para_justify", "F10": "menu", "M-x": "quit", "C-q": "quit",
    "S-F10": "quit", "F12": "other_pane",
    "C-z": "undo", "C-y": "redo", "C-c": "copy", "C-Ins": "copy", "C-x": "cut", "S-Del": "cut",
    "C-v": "paste", "S-Ins": "paste", "C-a": "select_all", "C-d": "duplicate",
    "M-Up": "line_up", "M-Down": "line_down", "C-n": "new", "C-w": "close",
    "Ins": "toggle_overwrite", "C-]": "match_bracket", "C-\\": "split",
    "M-u": "upper", "M-l": "lower", "M-c": "toggle_column",
    "C-F2": "toggle_bookmark", "M-PgDn": "next_bookmark", "M-PgUp": "prev_bookmark",
    "M-m": "macro_record", "M-p": "macro_play", "C-F7": "spell_check", "C-p": "print",
    "M-z": "toggle_word_wrap",
    "C-t": "symbols", "C-b": "draw_box", "C-Del": "delete_word_right", "M-Del": "delete_word_right",
    "M-Backspace": "delete_word_left", "C-Backspace": "delete_word_left", "C-h": "delete_word_left",
    "Backspace": "backspace", "Del": "delete", "Tab": "tab", "S-Tab": "unindent",
    "Enter": "newline", "C-e": "delete_eol",
    "M-Ins": "paste_ring", "C-S-v": "paste_ring", "M-/": "complete_word", "C-Space": "complete_word",
    "M-=": "calc", "C-F9": "calc", "C-F8": "toggle_ws", "S-F3": "read_book", "M-Right": "complete_word", "C-F3": "hex_view",
    "C-u": "filter", "S-F8": "trash", "M--": "toggle_fold", "M-_": "fold_all",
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


def _check_files(paths):
    """ded --check: 0 if all the files can be read, 1 if not."""
    last = [""]

    def ask(about):
        text = _("Password (%s): ") % about if not last[0] else _("Password (%s), Enter - the same: ") % about
        last[0] = getpass.getpass(text) or last[0]
        return last[0]

    bad = 0
    for path in paths:
        print(path)
        ok, text = crypt.check(path, ask)
        print("  " + text)
        bad += not ok
    return 1 if bad else 0


def main(argv=None):
    set_language(config.load_config()["language"])
    ap = argparse.ArgumentParser(prog="ded", description=_("Dornix Editor (ded) - a fast console text editor."))
    ap.add_argument("files", nargs="*", help=_("files to open (+N or file:N jumps to a line)"))
    ap.add_argument("-e", "--encoding", help=_("file encoding (utf-8, cp1251, koi8-r, cp866 ...)"))
    ap.add_argument("-r", "--read", action="store_true",
                    help=_("open the files in reading mode (FB2, EPUB, DOCX, ODT, TXT, HTML, Markdown)"))
    ap.add_argument("-d", "--diff", action="store_true", help=_("compare two files side by side"))
    ap.add_argument("--check", action="store_true",
                    help=_("check encrypted files: ask for the password, read everything, change nothing"))
    ap.add_argument("-V", "--version", action="version", version="ded " + __version__)
    args = ap.parse_args(argv)
    if args.encoding:
        try:
            args.encoding = encodings.normalize(args.encoding)
        except LookupError:
            ap.error(_("unknown encoding: %s") % args.encoding)
    if args.diff and len(args.files) != 2:
        ap.error(_("--diff needs two files"))
    if args.check:
        if not args.files:
            ap.error(_("--check needs a file"))
        sys.exit(_check_files(args.files))
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        sys.stderr.write(_("ded: a terminal is required\n"))
        sys.exit(1)
    App(args).run()
    # everything is saved; skip freeing millions of lines one by one at exit
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
