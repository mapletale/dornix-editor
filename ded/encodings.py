"""Detecting and converting encodings (UTF-8, CP1251, KOI8-R, CP866 ...)."""

import codecs
import re

# (python codec, display name)
ENCODINGS = [
    ("utf-8", "UTF-8"),
    ("utf-8-sig", "UTF-8 with BOM"),
    ("cp1251", "Windows-1251"),
    ("koi8_r", "KOI8-R"),
    ("cp866", "CP866 (DOS)"),
    ("utf-16", "UTF-16"),
    ("iso8859_5", "ISO-8859-5"),
    ("cp1252", "Windows-1252"),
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
    "cp1252": "CP1252",
    "latin-1": "Latin-1",
}


def short_name(codec):
    return _SHORT.get(codec, codec.upper())


def display_name(codec):
    from .i18n import _
    return _(_NAMES.get(codec, codec))


def normalize(name):
    """Turn a user-supplied encoding name into a codec name."""
    n = name.strip().lower().replace("_", "-")
    aliases = {
        "utf8": "utf-8", "utf-8": "utf-8", "utf-8-bom": "utf-8-sig", "utf-8-sig": "utf-8-sig",
        "cp1251": "cp1251", "windows-1251": "cp1251", "win1251": "cp1251", "1251": "cp1251",
        "koi8-r": "koi8_r", "koi8r": "koi8_r", "koi8": "koi8_r",
        "cp866": "cp866", "866": "cp866", "dos": "cp866", "ibm866": "cp866",
        "utf-16": "utf-16", "utf16": "utf-16",
        "iso-8859-5": "iso8859_5", "latin-1": "latin-1", "latin1": "latin-1",
        "cp1252": "cp1252", "windows-1252": "cp1252", "1252": "cp1252",
    }
    if n in aliases:
        return aliases[n]
    codecs.lookup(n)  # raises LookupError if there is no such codec
    return n


_FREQ = "оеаинтсрвлкмдпуяыьгзбчйхжшюцщэфъё"
_FREQ_SET = set(_FREQ)


_UTF8_SEQ = re.compile(rb"[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3}")
_WORD = re.compile(r"[^\W\d_]+")
_LATIN_ACC = set("àâäáãåçéèêëíìîïñóòôöõúùûüýÿœæßÀÂÄÁÃÅÇÉÈÊËÍÌÎÏÑÓÒÔÖÕÚÙÛÜÝŸŒÆ")


def _score(text):
    """How much the text looks like real text: Cyrillic letters in Cyrillic words,
    accented Latin letters in Latin words. Mixed alphabets in one word are bad."""
    s = 0
    for m in _WORD.finditer(text):
        w = m.group()
        if w.isascii():
            continue
        cyr = sum(1 for ch in w if "\u0400" <= ch <= "\u04ff")
        lat = sum(1 for ch in w if ch < "\u0250" and ch.isalpha())
        if cyr and lat:
            s -= 6 * min(cyr, lat)
        elif lat:
            s += sum(2 for ch in w if ch in _LATIN_ACC) - sum(4 for ch in w if not ch.isascii()
                                                              and ch not in _LATIN_ACC)
        else:
            s += _cyr_score(w)
    for ch in text:
        if ch < "\x80" or ch.isalpha():
            continue
        if ch in "«»—–№“”„’‘…€":
            s += 1
        else:
            s -= 4
    return s


def _cyr_score(w):
    s = 0
    for ch in w:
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
    """Return the codec name for the bytes data."""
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
    # almost UTF-8 with a couple of broken bytes is still UTF-8
    good = len(_UTF8_SEQ.findall(sample))
    bad = sum(1 for ch in sample.decode("utf-8", "surrogateescape") if "\udc80" <= ch <= "\udcff")
    if good >= 8 and bad * 20 <= good:
        return "utf-8"
    best, best_score = None, None
    for codec in ("cp1251", "koi8_r", "cp866", "cp1252"):
        try:
            text = sample.decode(codec)
        except UnicodeDecodeError:
            continue
        sc = _score(text)
        if best_score is None or sc > best_score:
            best, best_score = codec, sc
    return best or "latin-1"


def detect_again(data, old):
    """The codec of a file that was read as old and has been changed by another program."""
    if data.startswith((codecs.BOM_UTF8, codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return detect(data)
    if old == "utf-8-sig":
        old = "utf-8"           # the BOM is gone
    now = detect(data)
    if data.isascii() and not old.startswith("utf-16"):
        return old
    # between the 8-bit ones a guess may be wrong, and the old codec was right
    return now if old.startswith("utf") or now.startswith("utf") else old


def errors_for(codec):
    """The error handler that loses nothing: UTF-16 may hold halves of character pairs."""
    return "surrogatepass" if codec.startswith("utf-16") else "surrogateescape"


def decode(data, codec=None):
    """Decode bytes; return (text, codec)."""
    if codec is None:
        codec = detect(data)
    # unreadable bytes are kept as "surrogates" and written back unchanged on save
    try:
        return data.decode(codec, errors_for(codec)), codec
    except UnicodeDecodeError:      # utf-16 and the like do not support surrogateescape
        return data.decode(codec, errors="replace"), codec


# every byte that these cannot read is kept by the error handler and written back
_SAFE = {"utf-8", "utf-8-sig", "cp1251", "koi8_r", "cp866", "iso8859_5", "cp1252", "latin-1"}


def lossless(data, text, codec):
    """Would saving the text write the same bytes again (not counting a BOM)?"""
    if codec in _SAFE:
        return True
    if codec == "utf-16" and data.startswith(codecs.BOM_UTF16_BE):
        codec, data = "utf-16-be", data[2:]
    try:
        again = text.encode(codec, errors_for(codec))
    except (UnicodeError, LookupError):
        return False
    if again == data:
        return True
    return codec == "utf-16" and again[2:] == data
