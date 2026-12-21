"""Spell checking with Hunspell dictionaries (via spylls, a pure Python port).

Dictionaries installed on the system (LibreOffice, hunspell) are tried first, then
the dictionaries bundled with the package (ru, en, fr).
"""

import gzip
import os
import re
import shutil
import sys
import threading
import time
from functools import lru_cache

WORD_RE = re.compile(r"[^\W\d_]+(?:['’\-][^\W\d_]+)*")
_CYR = re.compile(r"[а-яёА-ЯЁ]")
_LAT = re.compile(r"[a-zA-Zà-ÿÀ-ß]")

SYSTEM_NAMES = {"ru": ["ru_RU", "ru"], "en": ["en_US", "en_GB", "en"], "fr": ["fr_FR", "fr"]}
SYSTEM_DIRS = ["/usr/share/hunspell", "/usr/share/myspell", "/usr/share/myspell/dicts",
               "/usr/local/share/hunspell", "/opt/homebrew/share/hunspell", "/Library/Spelling",
               os.path.expanduser("~/Library/Spelling"), "/usr/lib/libreoffice/share/extensions"]


def _data_dir():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "ded", "dict")


def find_dictionary(lang):
    """Path to a dictionary without extension (…/ru_RU) or None."""
    for d in SYSTEM_DIRS:
        for name in SYSTEM_NAMES.get(lang, [lang]):
            base = os.path.join(d, name)
            if os.path.exists(base + ".dic") and os.path.exists(base + ".aff"):
                return base
    # bundled dictionary: unpack it once
    pkg = os.path.join(os.path.dirname(__file__), "dicts")
    if not os.path.exists(os.path.join(pkg, lang + ".dic.gz")):
        return None
    out = os.path.join(_data_dir(), lang)
    try:
        os.makedirs(os.path.dirname(out), exist_ok=True)
        for ext in (".aff", ".dic"):
            target = out + ext
            src = os.path.join(pkg, lang + ext + ".gz")
            if not os.path.exists(target) or os.path.getmtime(target) < os.path.getmtime(src):
                with gzip.open(src, "rb") as fi, open(target + ".tmp", "wb") as fo:
                    shutil.copyfileobj(fi, fo)
                os.replace(target + ".tmp", target)
    except OSError:
        return None
    return out


class Speller:
    def __init__(self, langs=("en", "ru"), user_dict=None):
        self.langs = list(langs)
        self.user_dict = user_dict
        self.dicts = {}
        self.ready = False
        self.error = None
        self.words = set()      # personal dictionary
        self.ignored = set()    # "ignore all" in this session
        self.version = 0
        self._load_user()
        self._thread = threading.Thread(target=self._load, daemon=True)
        self._thread.start()

    def _load_user(self):
        if self.user_dict and os.path.exists(self.user_dict):
            try:
                with open(self.user_dict, encoding="utf-8") as f:
                    self.words = {w.strip().lower() for w in f if w.strip()}
            except OSError:
                pass

    def _load(self):
        try:
            from spylls.hunspell import Dictionary
        except ImportError:
            self.error = "spylls"
            return
        for lang in self.langs:
            base = find_dictionary(lang)
            if not base:
                continue
            try:
                self.dicts[lang] = Dictionary.from_files(base)
            except Exception:  # a damaged dictionary must not crash the editor
                continue
        if not self.dicts:
            self.error = "nodict"
        self.ready = True
        self.version += 1

    def wait(self, timeout=10):
        self._thread.join(timeout)
        return self.ready

    def _dicts_for(self, word):
        if _CYR.search(word):
            return [d for k, d in self.dicts.items() if k == "ru"]
        if _LAT.search(word):
            return [d for k, d in self.dicts.items() if k != "ru"]
        return []

    def check(self, word):
        """True if the word is correct (or cannot be checked)."""
        if not self.ready:
            return True
        return _check_cached(self, word, self.version)

    def _check(self, word):
        if len(word) < 2 or word.isupper() or any(ch.isdigit() for ch in word):
            return True
        low = word.lower()
        if low in self.words or low in self.ignored:
            return True
        if _CYR.search(word) and _LAT.search(word):
            return True
        ds = self._dicts_for(word)
        if not ds:
            return True
        w = word.replace("’", "'")
        for d in ds:
            try:
                if d.lookup(w):
                    return True
            except Exception:
                return True
        # hyphenated words: correct if all parts are correct
        if "-" in w:
            return all(self._check(p) for p in w.split("-") if p)
        return False

    def suggest(self, word, limit=8, timeout=2.0):
        out = []
        start = time.monotonic()
        for d in self._dicts_for(word):
            try:
                for s in d.suggest(word):
                    if s not in out:
                        out.append(s)
                    if len(out) >= limit or time.monotonic() - start > timeout:
                        break
            except Exception:
                continue
        return out[:limit]

    def errors(self, line):
        """Tuple of (start, end) of misspelled words in a line."""
        if not self.ready or not self.dicts:
            return ()
        return _errors_cached(self, line, self.version)

    def add(self, word):
        low = word.lower()
        self.words.add(low)
        self.version += 1
        if self.user_dict:
            try:
                os.makedirs(os.path.dirname(self.user_dict), exist_ok=True)
                with open(self.user_dict, "a", encoding="utf-8") as f:
                    f.write(low + "\n")
            except OSError:
                pass

    def ignore(self, word):
        self.ignored.add(word.lower())
        self.version += 1


@lru_cache(maxsize=50000)
def _check_cached(sp, word, version):
    return sp._check(word)


@lru_cache(maxsize=4096)
def _errors_cached(sp, line, version):
    out = []
    for m in WORD_RE.finditer(line):
        if not sp.check(m.group()):
            out.append((m.start(), m.end()))
    return tuple(out)
