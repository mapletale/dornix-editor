"""Settings and state (recent files, cursor positions)."""

import json
import os
import sys

DEFAULTS = {
    "theme": "modern",
    "tab_width": 4,
    "expand_tabs": True,
    "auto_indent": True,
    "right_margin": 72,
    "auto_wrap": False,
    "line_numbers": True,
    "highlight_line": True,
    "show_whitespace": False,
    "bold": False,
    "show_margin": False,
    "fkey_bar": True,
    "mouse": True,
    "backup": False,
    "cursor": "block",
    "word_wrap": False,
    "syntax": True,
    "spell_check": True,
    "spell_languages": ["en", "ru", "fr"],
    "restore_session": True,
    "autosave": True,
    "language": "en",
    "autocorrect": True,
    "ruler": False,
    "filter": True,
    "trash": True,
    "folding": True,
    "compare": True,
    "calc_buttons": True,
    "encryption": True,
    "journal": False,           # off until asked for: it records where the user works
    "journal_exclude": [],
    "reader_justify": False,
    "reader_width": 66,
    "reader_pages": "auto",
    "date_format": "%H:%M %d.%m.%Y",
}


# allowed numbers: a zero tab width typed into config.json must not stop the editor
LIMITS = {"tab_width": (1, 16), "right_margin": (10, 1000), "reader_width": (24, 120)}


def config_dir():
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "ded")


def state_dir():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "ded")


def keys_path():
    return os.path.join(config_dir(), "keys.json")


def config_path():
    return os.path.join(config_dir(), "config.json")


def load_keys():
    """User key bindings: {"C-s": "save", ...}."""
    data = _load("keys.json")
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)
            and not k.startswith("_")}


def problem(name):
    """What is wrong with a settings file that was edited by hand, or None."""
    try:
        with open(os.path.join(config_dir(), name), encoding="utf-8-sig") as f:
            data = json.load(f)
    except OSError:
        return None                 # no file: nothing is wrong
    except ValueError as e:
        return str(e)
    return None if isinstance(data, dict) else "{ }"


def _load(name):
    try:
        # utf-8-sig: Windows Notepad may add a BOM
        with open(os.path.join(config_dir(), name), encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(name, data):
    d = config_dir()
    try:
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, name + ".tmp")
        text = json.dumps(data, ensure_ascii=False, indent=1)
        try:
            raw = text.encode("utf-8")
        except UnicodeEncodeError:      # a file name that is not UTF-8
            raw = json.dumps(data, indent=1).encode("ascii")
        with open(tmp, "wb") as f:
            f.write(raw)
        os.replace(tmp, os.path.join(d, name))
    except OSError:
        pass


def load_config():
    cfg = dict(DEFAULTS)
    data = _load("config.json")
    for k, v in data.items():
        if k in DEFAULTS and type(v) is type(DEFAULTS[k]):
            if k in LIMITS:
                lo, hi = LIMITS[k]
                v = max(lo, min(v, hi))
            cfg[k] = v
    return cfg


def save_config(cfg):
    if problem("config.json"):      # do not throw away what the user wrote by hand
        try:
            os.replace(config_path(), config_path() + ".bad")
        except OSError:
            pass
    _save("config.json", cfg)


def _pair(p):
    """A saved [line, column] or [chapter, block], or None if it is damaged."""
    if isinstance(p, list) and len(p) == 2 and all(isinstance(x, int) for x in p):
        return p
    return None


class State:
    MAX_RECENT = 20
    MAX_POS = 300
    MAX_HISTORY = 30

    DICTS = ("positions", "bookmarks", "books")

    def __init__(self):
        self._private = {}          # history that is never written to disk
        self._read(_load("state.json"))

    def _read(self, data):
        def get(key, kind):
            value = data.get(key)
            return value if isinstance(value, kind) else kind()

        self.recent = [p for p in get("recent", list) if isinstance(p, str)]
        self.positions = get("positions", dict)
        self.history = get("history", dict)
        self.session = get("session", dict)
        self.bookmarks = get("bookmarks", dict)
        self.macro = get("macro", list)
        self.books = get("books", dict)
        # what was on disk and what this window added, to join with other windows on saving
        self._base = {k: dict(getattr(self, k)) for k in self.DICTS}
        self._base_session, self._base_macro = self.session, self.macro
        self._touched = []          # newest first
        self._added = {}            # history key: values, newest first

    def book_position(self, path):
        return _pair(self.books.get(path))

    def set_book_position(self, path, pos):
        self.books.pop(path, None)
        self.books[path] = [int(pos[0]), int(pos[1])]
        while len(self.books) > self.MAX_POS:
            self.books.pop(next(iter(self.books)))

    def touch(self, path, pos=None):
        path = os.path.abspath(path)
        for paths in (self.recent, self._touched):
            if path in paths:
                paths.remove(path)
            paths.insert(0, path)
        del self.recent[self.MAX_RECENT:]
        if pos is not None:
            self.positions.pop(path, None)
            self.positions[path] = list(pos)
            while len(self.positions) > self.MAX_POS:
                self.positions.pop(next(iter(self.positions)))

    def position(self, path):
        return _pair(self.positions.get(os.path.abspath(path)))

    def add_history(self, key, value, private=False):
        """private: remember it only until the editor is closed."""
        if not value:
            return
        if private:
            h = self._private.setdefault(key, [])
            if value in h:
                h.remove(value)
            h.insert(0, value)
            return
        for hist in (self.history, self._added):
            if not isinstance(hist.get(key), list):
                hist[key] = []
            h = hist[key]
            if value in h:
                h.remove(value)
            h.insert(0, value)
            del h[self.MAX_HISTORY:]

    def get_history(self, key):
        h = self.history.get(key)
        h = [v for v in h if isinstance(v, str)] if isinstance(h, list) else []
        mine = self._private.get(key, [])
        return mine + [v for v in h if v not in mine]

    def save(self):
        """Write the state, keeping what other ded windows saved in the meantime."""
        self._merge(_load("state.json"))
        _save("state.json", {"recent": self.recent, "positions": self.positions,
                             "history": self.history, "session": self.session,
                             "bookmarks": self.bookmarks, "macro": self.macro,
                             "books": self.books})

    def _merge(self, data):
        if not data:
            return                  # no file yet or a damaged one: write all we have
        mine = {k: getattr(self, k) for k in self.DICTS}
        base, touched, added = self._base, self._touched, self._added
        session = self.session if self.session is not self._base_session else None
        macro = self.macro if self.macro is not self._base_macro else None
        self._read(data)
        self.recent = (touched + [p for p in self.recent if p not in touched])[:self.MAX_RECENT]
        for name in self.DICTS:
            out = getattr(self, name)
            for key in base[name]:
                if key not in mine[name]:
                    out.pop(key, None)
            for key, value in mine[name].items():
                if key not in base[name] or base[name][key] is not value:     # set again
                    out.pop(key, None)
                    out[key] = value
            if name != "bookmarks":
                while len(out) > self.MAX_POS:
                    out.pop(next(iter(out)))
        for key, values in added.items():
            old = self.history.get(key)
            old = old if isinstance(old, list) else []
            self.history[key] = (values + [v for v in old if v not in values])[:self.MAX_HISTORY]
        if session is not None:
            self.session = session
        if macro is not None:
            self.macro = macro
