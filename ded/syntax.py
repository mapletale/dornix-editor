"""Simple line-by-line syntax highlighting with regular expressions."""

import os
import re
from functools import lru_cache

# roles: kw keywords, type built-ins, str strings, com comments,
# num numbers, key keys/attributes, tag tags/sections/headings, op special (decorators, variables)

_NUM = r"\b(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|\d[\d_]*\.?\d*(?:[eE][+-]?\d+)?)\b"
_DQ = r'"(?:[^"\\]|\\.)*"?'
_SQ = r"'(?:[^'\\]|\\.)*'?"


def _words(ws):
    return r"\b(?:" + "|".join(ws.split()) + r")\b"


LANGS = {
    "python": [
        ("com", r"#.*"),
        ("str", r'[rRbBfFuU]{0,2}(?:"""|\'\'\')(?:.*?(?:"""|\'\'\')|.*)'),
        ("str", r"[rRbBfFuU]{0,2}" + _DQ), ("str", r"[rRbBfFuU]{0,2}" + _SQ),
        ("op", r"@[\w.]+"),
        ("kw", _words("False None True and as assert async await break class continue def del elif else "
                      "except finally for from global if import in is lambda nonlocal not or pass raise "
                      "return try while with yield match case")),
        ("type", _words("self cls int str float bool list dict set tuple bytes object type len print range "
                        "open super isinstance enumerate zip map filter sorted min max sum abs any all "
                        "Exception ValueError TypeError KeyError IndexError OSError")),
        ("num", _NUM),
    ],
    "shell": [
        ("com", r"(?:^|(?<=\s))#.*"),
        ("str", _DQ), ("str", _SQ),
        ("op", r"\$\{[^}]*\}|\$\w+|\$[@*#?$!0-9]"),
        ("kw", _words("if then else elif fi for while until do done case esac in function return "
                      "local export readonly unset shift break continue exit source alias select time")),
        ("type", _words("echo printf cd ls cat grep sed awk test read set eval exec trap mkdir rm cp mv "
                        "chmod chown find xargs sudo")),
        ("num", _NUM),
    ],
    "c": [
        ("com", r"//.*|/\*.*?(?:\*/|$)"),
        ("tag", r"^\s*#\s*\w+.*"),
        ("str", _DQ), ("str", r"'(?:[^'\\]|\\.)*'"), ("str", r"`[^`]*`?"),
        ("kw", _words("if else for while do switch case default break continue return goto struct union enum "
                      "typedef static extern const volatile inline sizeof class public private protected "
                      "virtual override namespace using template typename new delete this throw try catch "
                      "finally import package export function var let const async await yield interface "
                      "implements extends func go defer chan select range fn impl trait mut pub use mod "
                      "match loop where crate super self Self true false null nullptr None nil undefined")),
        ("type", _words("void int char short long float double bool unsigned signed auto size_t uint8_t "
                        "int32_t int64_t uint32_t uint64_t string String byte rune error u8 u16 u32 u64 "
                        "i8 i16 i32 i64 f32 f64 usize isize str Vec Option Result boolean number any")),
        ("num", _NUM),
    ],
    "json": [
        ("key", r'"(?:[^"\\]|\\.)*"(?=\s*:)'),
        ("str", _DQ),
        ("kw", _words("true false null")),
        ("num", r"-?" + _NUM),
    ],
    "ini": [
        ("com", r"^\s*[#;].*"),
        ("tag", r"^\s*\[[^\]]*\]"),
        ("key", r"^\s*(?=\S)[\w.\-\"' ]+?(?=\s*[=:])"),
        ("str", _DQ), ("str", _SQ),
        ("kw", _words("true false yes no on off null")),
        ("num", _NUM),
    ],
    "yaml": [
        ("com", r"(?:^|(?<=\s))#.*"),
        ("tag", r"^---.*|^\.\.\..*"),
        ("key", r"^\s*(?=\S)(?:-\s*(?=\S))?[\w.\-\"' ]+?(?=:(?:\s|$))"),
        ("str", _DQ), ("str", _SQ),
        ("kw", _words("true false yes no on off null")),
        ("op", r"[&*][\w-]+"),
        ("num", _NUM),
    ],
    "markdown": [
        ("tag", r"^\s{0,3}#{1,6}\s.*"),
        ("com", r"^\s{0,3}>.*"),
        ("str", r"`[^`]+`|^\s*```.*"),
        ("kw", r"\*\*[^*]+\*\*|__[^_]+__"),
        ("type", r"(?<![\w*])\*[^*\s][^*]*\*(?!\w)|(?<![\w_])_[^_\s][^_]*_(?!\w)"),
        ("key", r"\[[^\]]*\]\([^)]*\)|<https?://[^>]+>"),
        ("op", r"^\s*(?:[-*+]|\d+[.)])\s"),
    ],
    "html": [
        ("com", r"<!--.*?(?:-->|$)"),
        ("tag", r"</?[\w:-]+|/?>"),
        ("key", r"\b[\w:-]+(?==)"),
        ("str", _DQ), ("str", _SQ),
        ("op", r"&\w+;|&#\d+;"),
    ],
    "sql": [
        ("com", r"--.*|/\*.*?(?:\*/|$)"),
        ("str", _SQ), ("str", _DQ),
        ("kw", r"(?i)\b(?:select|from|where|insert|into|values|update|set|delete|create|table|drop|alter|"
               r"index|view|join|left|right|inner|outer|on|and|or|not|null|is|in|as|order|by|group|having|"
               r"limit|offset|union|all|distinct|primary|key|foreign|references|default|begin|commit|"
               r"rollback|case|when|then|else|end|exists|like|between)\b"),
        ("type", r"(?i)\b(?:int|integer|bigint|text|varchar|char|boolean|date|timestamp|real|float|"
                 r"double|numeric|serial|blob)\b"),
        ("num", _NUM),
    ],
}

EXT = {
    ".py": "python", ".pyw": "python", ".sh": "shell", ".bash": "shell", ".zsh": "shell",
    ".c": "c", ".h": "c", ".cpp": "c", ".hpp": "c", ".cc": "c", ".cs": "c", ".java": "c",
    ".js": "c", ".mjs": "c", ".ts": "c", ".tsx": "c", ".jsx": "c", ".go": "c", ".rs": "c",
    ".php": "c", ".kt": "c", ".swift": "c", ".css": "c", ".scss": "c",
    ".json": "json", ".ini": "ini", ".cfg": "ini", ".conf": "ini", ".toml": "ini",
    ".properties": "ini", ".desktop": "ini", ".service": "ini", ".env": "ini",
    ".yaml": "yaml", ".yml": "yaml", ".md": "markdown", ".markdown": "markdown",
    ".html": "html", ".htm": "html", ".xml": "html", ".svg": "html", ".vue": "html",
    ".sql": "sql",
}
NAMES = {"python": "Python", "shell": "Shell", "c": "C/C++/JS", "json": "JSON", "ini": "INI/TOML",
         "yaml": "YAML", "markdown": "Markdown", "html": "HTML/XML", "sql": "SQL"}

_COMPILED = {}


def _compiled(lang):
    rx = _COMPILED.get(lang)
    if rx is None:
        parts = []
        for i, (role, pat) in enumerate(LANGS[lang]):
            flags = ""
            if pat.startswith("(?i)"):
                pat, flags = pat[4:], "(?i:"
            parts.append("(?P<%s_%d>%s%s%s)" % (role, i, flags, pat, ")" if flags else ""))
        rx = re.compile("|".join(parts))
        _COMPILED[lang] = rx
    return rx


def without_age(path):
    """notes.txt.age is an encrypted notes.txt."""
    return path[:-4] if path.lower().endswith(".age") else path


def detect(path, first_line=""):
    if path:
        base = os.path.basename(without_age(path)).lower()
        if base in ("makefile", "dockerfile"):
            return "shell"
        if base.startswith(".") and base[1:] in ("bashrc", "profile", "zshrc", "bash_profile"):
            return "shell"
        ext = os.path.splitext(base)[1]
        if ext in EXT:
            return EXT[ext]
    if first_line.startswith("#!"):
        if "python" in first_line:
            return "python"
        if "sh" in first_line:
            return "shell"
    return None


# names without an extension that belong to programs, not to people
_NOT_PROSE = {"crontab", "fstab", "hosts", "sudoers", "passwd", "group", "authorized_keys", "known_hosts",
              "config", "vagrantfile", "jenkinsfile", "gemfile", "rakefile", "procfile", "cmakelists",
              "justfile", "gnumakefile"}


def is_prose(path):
    """May the file be text for people? AutoCorrect must not bend quotes in a program, a
    table or a settings file only because its type is not known here."""
    if not path:
        return True
    folder, base = os.path.split(os.path.splitdrive(os.path.abspath(without_age(path)))[1].replace("\\", "/"))
    stem, ext = os.path.splitext(base.lower())
    if re.fullmatch(r"\.(?=.*[a-z])[a-z0-9_+~-]{1,12}", ext):      # not "letter of 12.05"
        return ext in (".txt", ".text", ".log")
    return not (stem.startswith(".") or stem in _NOT_PROSE or folder == "/etc" or folder.startswith("/etc/"))


@lru_cache(maxsize=8192)
def highlight(line, lang):
    """Tuple of (start, end, role) for a line."""
    if not lang or not line or len(line) > 5000:
        return ()
    out = []
    for m in _compiled(lang).finditer(line):
        if m.end() > m.start():
            out.append((m.start(), m.end(), m.lastgroup.split("_")[0]))
    return tuple(out)
