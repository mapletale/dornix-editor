"""Определение и преобразование кодировок (UTF-8, CP1251, KOI8-R, CP866 ...)."""

import codecs

# (кодек python, отображаемое имя)
ENCODINGS = [
    ("utf-8", "UTF-8"),
    ("utf-8-sig", "UTF-8 with BOM"),
    ("cp1251", "Windows-1251"),
    ("koi8_r", "KOI8-R"),
    ("cp866", "CP866 (DOS)"),
    ("utf-16", "UTF-16"),
    ("iso8859_5", "ISO-8859-5"),
    ("latin-1", "Latin-1"),
]
_NAMES = dict(ENCODINGS)
_SHORT = {
    "utf-8": "UTF-8",
    "utf-8-sig": "UTF-8+BOM",
    "cp1251": "CP1251",
    "koi8_r": "KOI8-R",
    "cp866": "CP866",
    "utf-16": "UTF-16",
    "iso8859_5": "ISO-8859-5",
    "latin-1": "Latin-1",
}


def short_name(codec):
    return _SHORT.get(codec, codec.upper())


def display_name(codec):
    from .i18n import _
    return _(_NAMES.get(codec, codec))


def normalize(name):
    """Привести пользовательское имя кодировки к имени кодека."""
    n = name.strip().lower().replace("_", "-")
    aliases = {
        "utf8": "utf-8", "utf-8": "utf-8", "utf-8-bom": "utf-8-sig", "utf-8-sig": "utf-8-sig",
        "cp1251": "cp1251", "windows-1251": "cp1251", "win1251": "cp1251", "1251": "cp1251",
        "koi8-r": "koi8_r", "koi8r": "koi8_r", "koi8": "koi8_r",
        "cp866": "cp866", "866": "cp866", "dos": "cp866", "ibm866": "cp866",
        "utf-16": "utf-16", "utf16": "utf-16",
        "iso-8859-5": "iso8859_5", "latin-1": "latin-1", "latin1": "latin-1",
    }
    if n in aliases:
        return aliases[n]
    codecs.lookup(n)  # бросит LookupError, если такой нет
    return n


_FREQ = "оеаинтсрвлкмдпуяыьгзбчйхжшюцщэфъё"
_FREQ_SET = set(_FREQ)


def _score(text):
    s = 0
    for ch in text:
        if ch < "\x80":
            continue
        low = ch.lower()
        if low in _FREQ_SET:
            s += 3 if ch == low else 1
        elif ch in "«»—–№“”„’‘…":
            s += 1
        else:
            s -= 4
    return s


def detect(data):
    """Вернуть имя кодека для байтов data."""
    if data.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if data.startswith(codecs.BOM_UTF16_LE) or data.startswith(codecs.BOM_UTF16_BE):
        return "utf-16"
    try:
        data.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    sample = data[:65536]
    best, best_score = None, None
    for codec in ("cp1251", "koi8_r", "cp866"):
        try:
            text = sample.decode(codec)
        except UnicodeDecodeError:
            continue
        sc = _score(text)
        if best_score is None or sc > best_score:
            best, best_score = codec, sc
    return best or "latin-1"


def decode(data, codec=None):
    """Декодировать байты; вернуть (текст, кодек)."""
    if codec is None:
        codec = detect(data)
    try:
        return data.decode(codec), codec
    except UnicodeDecodeError:
        if codec == "utf-8":
            return data.decode("utf-8", errors="replace"), codec
        return data.decode(codec, errors="replace"), codec
