"""Автозамена при наборе, как в Word: тире, «ёлочки», опечатки, заглавная буква.

Модуль не зависит от curses. Каждая замена - отдельный шаг отмены, поэтому
Ctrl+Z сразу после замены возвращает то, что было набрано.
"""

import os

from .textutil import is_word

TYPOS = {
    # English
    "teh": "the", "hte": "the", "adn": "and", "taht": "that", "wiht": "with",
    "recieve": "receive", "beleive": "believe", "seperate": "separate",
    "occured": "occurred", "untill": "until", "wich": "which", "becuase": "because",
    "definately": "definitely", "alot": "a lot", "accomodate": "accommodate",
    "thier": "their", "freind": "friend", "goverment": "government",
    "tommorow": "tomorrow", "tomorow": "tomorrow", "enviroment": "environment",
    "existance": "existence", "neccessary": "necessary", "necesary": "necessary",
    "publically": "publicly", "truely": "truly", "wierd": "weird",
    "dont": "don't", "doesnt": "doesn't", "didnt": "didn't", "isnt": "isn't",
    "wasnt": "wasn't", "couldnt": "couldn't", "shouldnt": "shouldn't",
    "wouldnt": "wouldn't", "havent": "haven't", "i": "I",
    # Русский
    "сдесь": "здесь", "извените": "извините", "вообщем": "в общем",
    "вобщем": "в общем", "впринципе": "в принципе", "зделать": "сделать",
    "зделал": "сделал", "чуствовать": "чувствовать", "чуство": "чувство",
    "учавствовать": "участвовать", "агенство": "агентство",
    "расчитать": "рассчитать", "будующий": "будущий", "будующем": "будущем",
    "тоесть": "то есть", "незнаю": "не знаю", "немогу": "не могу",
    "нехочу": "не хочу", "координально": "кардинально", "прийдти": "прийти",
    "подскользнуться": "поскользнуться", "экспрессо": "эспрессо",
    "щитаю": "считаю",
    # Français
    "parmis": "parmi", "malgrés": "malgré", "appeller": "appeler",
    "dévelopement": "développement",
}

# сокращения, после точки которых предложение не начинается
ABBREV = {"e.g", "i.e", "etc", "vs", "mr", "mrs", "ms", "dr", "st", "fig", "cf",
          "т.е", "т.д", "т.п", "т.к", "т.н", "г", "гг", "др", "см", "стр", "им", "ул",
          "д", "тыс", "млн", "млрд", "руб", "коп", "и.о", "пр", "проф", "акад",
          "m", "mme", "mlle", "p", "env", "cf"}

TRIGGERS = " .,;:!?)]}»"
_OPEN_CTX = " \t([{«„“‘-—–/"


def user_file():
    from .config import config_dir
    return os.path.join(config_dir(), "autocorrect.txt")


def load_user_table(path=None):
    """Строки «ошибка=исправление» (или через табуляцию) из autocorrect.txt."""
    table = {}
    try:
        with open(path or user_file(), encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                sep = "\t" if "\t" in line else "="
                if sep not in line:
                    continue
                a, b = line.split(sep, 1)
                a = a.strip()
                if a:
                    table[a.lower()] = b.strip()
    except OSError:
        pass
    return table


class AutoCorrect:
    def __init__(self, ui_lang="en", extra=None):
        self.ui_lang = ui_lang
        self.table = dict(TYPOS)
        if extra:
            self.table.update(extra)

    # ------------------------------------------------------------ правка
    @staticmethod
    def _replace(doc, c1, c2, text):
        """Заменить [c1, c2) в текущей строке отдельным шагом отмены."""
        r = doc.r
        doc.buf.close_group()
        doc._begin("autocorrect")
        doc.buf.replace(r, c1, r, c2, text)
        if doc.c >= c2:
            doc.c += len(text) - (c2 - c1)
        doc.want_x = doc.cur_x()
        doc._end()
        doc.buf.close_group()

    # ------------------------------------------------------------ язык
    def _cyrillic_context(self, doc):
        """Последняя буква перед курсором (в этой и двух предыдущих строках) кириллическая?"""
        r, c = doc.r, doc.c
        texts = [doc.lines[r][:c]] + [doc.lines[i] for i in range(r - 1, max(-1, r - 3), -1)]
        for t in texts:
            for ch in reversed(t):
                if ch.isalpha():
                    return "\u0400" <= ch <= "\u04ff"
        return self.ui_lang == "ru"

    def _guillemets(self, doc):
        return self._cyrillic_context(doc) or self.ui_lang == "fr"

    # ------------------------------------------------------------ события
    def capitalize(self, doc, ch):
        """Вернуть символ, который надо набрать: заглавный в начале предложения."""
        if not (ch.isalpha() and ch.islower()):
            return ch
        line = doc.line()
        c = doc.c
        before = line[:c]
        if c and is_word(line[c - 1]):
            return ch
        if not before.strip():
            if doc.r == 0:
                return ch.upper()
            prev = doc.lines[doc.r - 1].rstrip()
            if not prev or prev[-1] in ".!?":
                return ch.upper()
            return ch
        if not before[-1].isspace():
            return ch
        s = before.rstrip()
        if not s or s[-1] not in ".!?":
            return ch
        if s.endswith(".") and not s.endswith(".."):
            token = s[:-1].split()[-1] if s[:-1].split() else ""
            token = token.lstrip("([{«\"'“„")
            if token.lower() in ABBREV or (len(token) == 1 and token.isalpha()):
                return ch
        return ch.upper()

    def after_type(self, doc, ch):
        """Вызывается после набора символа ch (курсор стоит сразу за ним)."""
        c = doc.c
        line = doc.line()
        if c == 0 or line[c - 1] != ch:
            return
        if ch == '"':
            prev = line[c - 2] if c >= 2 else " "
            opening = prev in _OPEN_CTX
            if self._guillemets(doc):
                q = "«" if opening else "»"
            else:
                q = "“" if opening else "”"
            self._replace(doc, c - 1, c, q)
            return
        if ch == "'":
            prev = line[c - 2] if c >= 2 else " "
            q = "‘" if prev in _OPEN_CTX else "’"
            self._replace(doc, c - 1, c, q)
            return
        if ch in TRIGGERS:
            if ch == " " and self._dash(doc):
                return
            self.fix_word(doc, c - 1)

    def _dash(self, doc):
        line = doc.line()
        c = doc.c
        before = line[:c - 1]
        if before.endswith("--") and (len(before) == 2 or not before[-3] == "-"):
            self._replace(doc, c - 3, c - 1, "—")
            return True
        if before.endswith(" -") and len(before) >= 3 and not before[-3].isspace():
            self._replace(doc, c - 2, c - 1, "—")
            return True
        return False

    def fix_word(self, doc, end):
        """Исправить слово, заканчивающееся в колонке end текущей строки."""
        line = doc.line()
        s = end
        while s > 0 and is_word(line[s - 1]) and line[s - 1] != "_":
            s -= 1
        word = line[s:end]
        if not word or (s > 0 and line[s - 1] in "'’-/\\.@") or (end < len(line) and line[end] in "'’"):
            return False
        new = self.table.get(word.lower())
        if new is None or new == word:
            return False
        if word.lower() != "i":
            if word.isupper() and len(word) > 1:
                new = new.upper()
            elif word[0].isupper():
                new = new[0].upper() + new[1:]
        self._replace(doc, s, end, new)
        return True

