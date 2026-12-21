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
    "reader_justify": False,
    "reader_width": 66,
    "reader_pages": "auto",
    "date_format": "%H:%M %d.%m.%Y",
}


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


def _load(name):
    try:
        with open(os.path.join(config_dir(), name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(name, data):
    d = config_dir()
    try:
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, os.path.join(d, name))
    except OSError:
        pass


def load_config():
    cfg = dict(DEFAULTS)
    data = _load("config.json")
    for k, v in data.items():
        if k in DEFAULTS and type(v) is type(DEFAULTS[k]):
            cfg[k] = v
    return cfg


def save_config(cfg):
    _save("config.json", cfg)


class State:
    MAX_RECENT = 20
    MAX_POS = 300

    def __init__(self):
        data = _load("state.json")
        self.recent = [p for p in data.get("recent", []) if isinstance(p, str)]
        self.positions = data.get("positions", {}) if isinstance(data.get("positions"), dict) else {}
        self.history = data.get("history", {}) if isinstance(data.get("history"), dict) else {}
        self.session = data.get("session") if isinstance(data.get("session"), dict) else {}
        self.bookmarks = data.get("bookmarks", {}) if isinstance(data.get("bookmarks"), dict) else {}
        self.macro = data.get("macro", []) if isinstance(data.get("macro"), list) else []
        self.books = data.get("books", {}) if isinstance(data.get("books"), dict) else {}

    def book_position(self, path):
        p = self.books.get(path)
        if isinstance(p, list) and len(p) == 2 and all(isinstance(x, int) for x in p):
            return p
        return None

    def set_book_position(self, path, pos):
        self.books.pop(path, None)
        self.books[path] = [int(pos[0]), int(pos[1])]
        while len(self.books) > self.MAX_POS:
            self.books.pop(next(iter(self.books)))

    def touch(self, path, pos=None):
        path = os.path.abspath(path)
        if path in self.recent:
            self.recent.remove(path)
        self.recent.insert(0, path)
        del self.recent[self.MAX_RECENT:]
        if pos is not None:
            self.positions.pop(path, None)
            self.positions[path] = list(pos)
            while len(self.positions) > self.MAX_POS:
                self.positions.pop(next(iter(self.positions)))

    def position(self, path):
        p = self.positions.get(os.path.abspath(path))
        if isinstance(p, list) and len(p) == 2:
            return p
        return None

    def add_history(self, key, value):
        if not value:
            return
        h = self.history.setdefault(key, [])
        if value in h:
            h.remove(value)
        h.insert(0, value)
        del h[30:]

    def get_history(self, key):
        return self.history.get(key, [])

    def save(self):
        _save("state.json", {"recent": self.recent, "positions": self.positions,
                             "history": self.history, "session": self.session,
                             "bookmarks": self.bookmarks, "macro": self.macro,
                             "books": self.books})
