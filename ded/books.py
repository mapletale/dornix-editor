"""Reading books: FB2, FB2.ZIP, EPUB, DOCX, ODT, HTML, Markdown and plain text.

Every format is turned into the same simple model, so the reader shows all of them
the same way. Pictures, styles and fonts are dropped on purpose; what is kept is
the structure a reader needs: chapters, headings, paragraphs, verse, quotes and
scene breaks.

    Book(title, author, chapters=[Chapter(title, blocks=[(kind, text), ...])])

Block kinds:
    "h"   heading inside a chapter (section or subtitle), centered
    "p"   paragraph
    "v"   verse or preformatted line, kept as a line
    "q"   quoted paragraph (epigraph, citation), indented
    "a"   attribution (author of an epigraph), right aligned
    "gap" one empty line (between stanzas)
    "sep" scene break, drawn as * * *

The module does not depend on curses and only uses the standard library.
"""

import html
import os
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from urllib.parse import unquote

from . import encodings

BOOK_EXTS = (".fb2", ".fb2.zip", ".epub", ".docx", ".odt")       # always opened for reading
TEXT_EXTS = (".txt", ".text", ".md", ".markdown", ".htm", ".html", ".xhtml")


class BookError(Exception):
    pass


class Chapter:
    def __init__(self, title=None, blocks=None):
        self.title = title
        self.blocks = blocks if blocks is not None else []

    def __repr__(self):
        return "Chapter(%r, %d blocks)" % (self.title, len(self.blocks))


class Book:
    def __init__(self, title="", author="", chapters=None, fmt=""):
        self.title = title
        self.author = author
        self.chapters = chapters if chapters is not None else []
        self.fmt = fmt

    def __repr__(self):
        return "Book(%r, %r, %d chapters)" % (self.title, self.author, len(self.chapters))


def is_book_path(path):
    p = path.lower()
    return any(p.endswith(e) for e in BOOK_EXTS)


def can_read(path):
    p = path.lower()
    return any(p.endswith(e) for e in BOOK_EXTS + TEXT_EXTS)


# ---------------------------------------------------------------- text cleanup
_INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff"), None)
_WS = re.compile(r"[ \t\r\n\f\v\u2028\u2029]+")
_SEP = re.compile(r"^[\s*\-=_~#.\u2022\u00b7\u2013\u2014\u2042\u2234\u2235\u25cf\u25cb\u2731]{3,}$|^\*\s*\*$")


def clean(text):
    """One paragraph of text: invisible characters removed, white space collapsed."""
    return _WS.sub(" ", text.translate(_INVISIBLE)).strip()


def is_separator(text):
    t = text.strip()
    return bool(t) and len(t) <= 40 and bool(_SEP.match(t)) and not t.strip(".")  == ""


def _add(blocks, kind, text):
    """Append a block, skipping empty text and repeated gaps or breaks."""
    if kind in ("gap", "sep"):
        if blocks and blocks[-1][0] in ("gap", "sep"):
            if kind == "sep":
                blocks[-1] = ("sep", "")
            return
        if blocks:
            blocks.append((kind, ""))
        return
    text = clean(text) if kind != "v" else text.translate(_INVISIBLE).rstrip()
    if kind == "v":
        text = text.replace("\t", "    ")
        if not text.strip():
            return _add(blocks, "gap", "")
    if not text:
        return
    if kind in ("p", "q") and is_separator(text):
        return _add(blocks, "sep", "")
    blocks.append((kind, text))


def _finish(book):
    """Drop empty chapters and trailing gaps; give untitled books a name."""
    out = []
    for ch in book.chapters:
        while ch.blocks and ch.blocks[-1][0] in ("gap", "sep"):
            ch.blocks.pop()
        while ch.blocks and ch.blocks[0][0] in ("gap", "sep"):
            ch.blocks.pop(0)
        if ch.blocks or ch.title:
            out.append(ch)
    book.chapters = out
    book.title = clean(book.title or "")
    book.author = clean(book.author or "")
    return book


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


# ---------------------------------------------------------------- loading
def load(path, data=None, codec=None):
    """Read a book from a file (or from its bytes). Raises BookError."""
    if data is None:
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError as e:
            raise BookError(str(e))
    name = os.path.basename(path or "")
    low = name.lower()
    if low.endswith((".epub", ".docx", ".odt", ".fb2.zip")) and data[:2] != b"PK":
        raise BookError("the file is damaged or is not really %s" % low.rsplit(".", 1)[-1].upper())
    try:
        if data[:2] == b"PK" and not low.endswith((".docx", ".odt")):
            with zipfile.ZipFile(_bytes_io(data)) as z:
                names = z.namelist()
                if "META-INF/container.xml" in names or low.endswith(".epub"):
                    book = load_epub(z)
                else:
                    fb2 = [n for n in names if n.lower().endswith(".fb2")]
                    if not fb2:
                        raise BookError("no book inside the archive")
                    book = load_fb2(z.read(fb2[0]))
        elif low.endswith(".docx"):
            with zipfile.ZipFile(_bytes_io(data)) as z:
                book = load_docx(z)
        elif low.endswith(".odt"):
            with zipfile.ZipFile(_bytes_io(data)) as z:
                book = load_odt(z)
        elif low.endswith(".fb2") or b"<FictionBook" in data[:2000]:
            book = load_fb2(data)
        else:
            text, _c = encodings.decode(data, codec)
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            if low.endswith((".htm", ".html", ".xhtml")):
                book = load_html(text)
            elif low.endswith((".md", ".markdown")):
                book = load_markdown(text)
            else:
                book = load_text(text)
    except BookError:
        raise
    except (zipfile.BadZipFile, ET.ParseError, KeyError, ValueError, LookupError) as e:
        raise BookError(str(e))
    if not book.title:
        book.title = re.sub(r"\.(fb2\.zip|[^.]+)$", "", name, flags=re.I)
    book = _finish(book)
    if not any(ch.blocks for ch in book.chapters):
        raise BookError("no text found")
    return book


def _bytes_io(data):
    import io
    return io.BytesIO(data)


# ---------------------------------------------------------------- FB2
_XML_ENC = re.compile(rb"""^\s*(?:\xef\xbb\xbf)?<\?xml[^>]*?encoding\s*=\s*["']([A-Za-z0-9_.:-]+)["']""")


def _xml_text(data):
    """Decode XML bytes ourselves: expat does not know windows-1251, koi8-r ..."""
    m = _XML_ENC.match(data[:200])
    codec = None
    if m:
        try:
            codec = encodings.normalize(m.group(1).decode("ascii"))
        except LookupError:
            codec = None
    if codec is None:
        codec = "utf-8"
    if codec not in ("utf-8", "utf-16", "utf-16-le", "utf-16-be"):
        # files that say windows-1251 but are really UTF-8 are common
        try:
            data.decode("utf-8")
            if re.search(rb"[\x80-\xff]", data):
                codec = "utf-8"
        except UnicodeDecodeError:
            pass
    try:
        text = data.decode(codec)
    except UnicodeDecodeError:
        text, _c = encodings.decode(data)
    text = text.lstrip("\ufeff")
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text, count=1)
    return text


def _parse_xml(data, text=None):
    if text is None:
        text = _xml_text(data)
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        return ET.fromstring(_repair_xml(text))


def _repair_xml(text):
    """Fix what careless book makers leave: HTML entities (&nbsp;), unknown
    entities and bare ampersands in links."""
    def ent(m):
        name = m.group(1)
        if name in ("amp", "lt", "gt", "quot", "apos") or name.startswith("#"):
            return m.group(0)
        u = html.unescape("&%s;" % name)
        return "" if u.startswith("&") else html.escape(u, quote=False)
    text = re.sub(r"&(#?\w+);", ent, text)
    return re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", "&amp;", text)


def load_fb2(data):
    text = _xml_text(data)
    try:
        root = _parse_xml(None, text)
    except ET.ParseError:
        return _fb2_as_html(text)
    book = Book(fmt="fb2")
    desc = _child(root, "description")
    ti = _child(desc, "title-info") if desc is not None else None
    if ti is not None:
        bt = _child(ti, "book-title")
        book.title = _plain(bt) if bt is not None else ""
        authors = []
        for a in _children(ti, "author"):
            parts = [_plain(_child(a, n)) for n in ("first-name", "middle-name", "last-name")
                     if _child(a, n) is not None]
            name = " ".join(p for p in parts if p) or _plain(_child(a, "nickname"))
            if name:
                authors.append(name)
        book.author = ", ".join(authors)
    bodies = _children(root, "body")
    notes = []
    for i, body in enumerate(bodies):
        name = (body.get("name") or "").lower()
        if i > 0 and name in ("notes", "comments", "footnotes"):
            notes.append(body)
            continue
        _fb2_body(body, book)
    for body in notes:
        title = _child(body, "title")
        ch = Chapter(_fb2_title(title) or ("Notes" if (body.get("name") or "").lower() == "notes"
                                           else "Comments"))
        for sec in _children(body, "section"):
            _fb2_section_flat(sec, ch.blocks, note=True)
        book.chapters.append(ch)
    return book


def _fb2_as_html(text):
    """Last resort for broken FB2 files: read them leniently, like HTML."""
    m = re.search(r"<book-title>(.*?)</book-title>", text, re.S)
    title = clean(re.sub(r"<[^>]+>", "", m.group(1))) if m else ""
    m = re.search(r"<author>(.*?)</author>", text, re.S)
    author = clean(re.sub(r"<[^>]+>", " ", m.group(1))) if m else ""
    text = re.sub(r"<description>.*?</description>|<binary[^>]*>.*?</binary>", "", text, flags=re.S)
    text = re.sub(r"<(/?)title>", r"<\1h2>", text)
    text = re.sub(r"<(/?)subtitle>", r"<\1h4>", text)
    text = re.sub(r"<(/?)(v|text-author)>", r"<\1p>", text)
    text = re.sub(r"<(/?)(stanza|epigraph|cite)>", r"<\1blockquote>", text)
    book = Book(title, author, fmt="fb2")
    book.chapters = _items_to_chapters(html_items(text), 2)
    return book


def _child(el, name):
    if el is None:
        return None
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _children(el, name):
    return [c for c in el if _local(c.tag) == name] if el is not None else []


def _plain(el):
    """Text of an element with links to notes in brackets and pictures dropped."""
    if el is None:
        return ""
    out = []

    def walk(e):
        tag = _local(e.tag)
        if tag == "image":
            if e.tail:
                out.append(e.tail)
            return
        note = tag == "a" and (e.get("type") == "note" or
                               any(k.endswith("href") and str(v).startswith("#")
                                   for k, v in e.attrib.items()))
        text = "".join(e.itertext()) if note else None
        if note:
            t = clean(text)
            out.append(("[%s]" % t.strip("[]{}()*")) if t and len(t) <= 6 else text)
        else:
            if e.text:
                out.append(e.text)
            for c in e:
                walk(c)
        if e.tail:
            out.append(e.tail)

    if el.text:
        out.append(el.text)
    for c in el:
        walk(c)
    return clean("".join(out))


def _fb2_title(title):
    if title is None:
        return ""
    lines = [_plain(p) for p in title if _local(p.tag) == "p"]
    lines = [l for l in lines if l]
    if not lines:
        return _plain(title)
    return ". ".join(l.rstrip(".") for l in lines) if len(lines) > 1 else lines[0]


def _fb2_body(body, book):
    sections = _children(body, "section")
    title = _child(body, "title")
    intro = Chapter(None)
    for el in body:
        tag = _local(el.tag)
        if tag in ("title", "section", "image"):
            continue
        _fb2_block(el, intro.blocks)
    if title is not None and not book.chapters:
        # the body title usually repeats author and book name: shown on the title page
        pass
    elif title is not None:
        intro.title = _fb2_title(title)
    if intro.blocks or intro.title:
        book.chapters.append(intro)
    if not sections:
        return
    for sec in sections:
        ch = Chapter(_fb2_title(_child(sec, "title")) or None)
        for el in sec:
            tag = _local(el.tag)
            if tag == "title":
                continue
            if tag == "section":
                _fb2_section_flat(el, ch.blocks)
            else:
                _fb2_block(el, ch.blocks)
        book.chapters.append(ch)


def _fb2_section_flat(sec, blocks, note=False):
    title = _fb2_title(_child(sec, "title"))
    first = True
    for el in sec:
        tag = _local(el.tag)
        if tag == "title":
            if title and not note:
                _add(blocks, "h", title)
            continue
        if tag == "section":
            _fb2_section_flat(el, blocks, note)
            continue
        if note and first and title and tag == "p":
            # a note: "1. text of the note"
            _add(blocks, "p", "%s %s" % (title if title.endswith(".") else title + ".", _plain(el)))
            first = False
            continue
        first = False
        _fb2_block(el, blocks)
    if note and first and title:
        _add(blocks, "p", title)


def _fb2_block(el, blocks, quote=False):
    tag = _local(el.tag)
    if tag == "p":
        _add(blocks, "q" if quote else "p", _plain(el))
    elif tag == "subtitle":
        t = _plain(el)
        _add(blocks, "sep" if is_separator(t) else "h", t)
    elif tag == "empty-line":
        pass        # authors use it for spacing; the reader adds its own
    elif tag == "poem":
        _add(blocks, "gap", "")
        for c in el:
            ct = _local(c.tag)
            if ct == "title":
                _add(blocks, "h", _fb2_title(c))
            elif ct == "epigraph":
                _fb2_block(c, blocks)
            elif ct == "stanza":
                for v in c:
                    vt = _local(v.tag)
                    if vt == "v":
                        _add(blocks, "v", "    " + _plain(v))
                    elif vt in ("title", "subtitle"):
                        _add(blocks, "h", _plain(v))
                _add(blocks, "gap", "")
            elif ct == "text-author":
                _add(blocks, "a", _plain(c))
            elif ct == "date":
                _add(blocks, "a", _plain(c))
        _add(blocks, "gap", "")
    elif tag in ("epigraph", "cite", "annotation"):
        for c in el:
            ct = _local(c.tag)
            if ct == "text-author":
                _add(blocks, "a", _plain(c))
            else:
                _fb2_block(c, blocks, quote=True)
        _add(blocks, "gap", "")
    elif tag == "text-author":
        _add(blocks, "a", _plain(el))
    elif tag == "table":
        for tr in el:
            cells = [_plain(td) for td in tr]
            _add(blocks, "p", " | ".join(c for c in cells if c))
    elif tag == "image":
        return
    elif tag == "section":
        _fb2_section_flat(el, blocks)
    else:
        t = _plain(el)
        if t:
            _add(blocks, "q" if quote else "p", t)


# ---------------------------------------------------------------- HTML (EPUB, .html)
_BLOCK_TAGS = {"p", "div", "li", "dd", "dt", "blockquote", "section", "article", "aside",
               "header", "footer", "figure", "figcaption", "table", "tr", "td", "th", "ul",
               "ol", "dl", "body", "nav", "main", "center", "address", "caption", "hgroup",
               "h1", "h2", "h3", "h4", "h5", "h6", "pre", "hr", "tbody", "thead", "tfoot"}
_SKIP_TAGS = {"script", "style", "head", "title", "svg", "math", "object", "video", "audio",
              "iframe", "noscript", "template", "button", "select", "map", "canvas"}
_VOID = {"br", "hr", "img", "image", "meta", "link", "input", "col", "area", "base", "wbr", "source"}


class _HTMLBlocks(HTMLParser):
    """HTML -> blocks. Headings are reported with their level so callers can
    split chapters; ids met in the text are kept to match table-of-contents links."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []         # (kind, text, level, ids)
        self.buf = []
        self.skip = 0
        self.quote = 0
        self.pre = 0
        self.head = 0           # heading level while inside <hN>
        self.ids = []
        self.sup = 0
        self.li_stack = []

    def _flush(self):
        text = "".join(self.buf)
        self.buf = []
        ids, self.ids = self.ids, []
        if self.pre:
            lines = text.split("\n")
            for l in lines:
                self.items.append(("v", l, 0, ids))
                ids = []
            return
        if self.head:
            t = clean(text.replace("\n", " "))
            if t:
                self.items.append(("h", t, self.head, ids))
            elif ids:
                self.items.append(("ids", "", 0, ids))
            return
        lines = [clean(l) for l in text.split("\n")]
        lines = [l for l in lines if l]
        if not lines:
            if ids:
                self.items.append(("ids", "", 0, ids))
            return
        kind = "q" if self.quote else "p"
        if len(lines) > 1:
            if self.items and self.items[-1][0] == "v":
                self.items.append(("gap", "", 0, []))
            for l in lines:
                self.items.append(("v", ("    " if self.quote else "  ") + l, 0, ids))
                ids = []
            self.items.append(("gap", "", 0, []))
        else:
            self.items.append((kind, lines[0], 0, ids))

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        a = dict(attrs)
        if self.skip:
            if tag in _SKIP_TAGS and tag not in _VOID:
                self.skip += 1
            return
        if tag in _SKIP_TAGS:
            self.skip = 1
            return
        if a.get("id"):
            self.ids.append(a["id"])
        if a.get("name") and tag == "a":
            self.ids.append(a["name"])
        if tag == "br":
            self.buf.append("\n")
            return
        if tag in ("img", "image"):
            return
        if tag == "hr":
            self._flush()
            self.items.append(("sep", "", 0, []))
            return
        if tag in _BLOCK_TAGS:
            self._flush()
            if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self.head = int(tag[1])
            elif tag == "blockquote":
                self.quote += 1
            elif tag == "pre":
                self.pre += 1
            elif tag in ("ul", "ol"):
                self.li_stack.append([tag, 0])
            elif tag == "li":
                if self.li_stack:
                    self.li_stack[-1][1] += 1
                    kind, n = self.li_stack[-1]
                    self.buf.append("%d. " % n if kind == "ol" else "\u2022 ")
                else:
                    self.buf.append("\u2022 ")
        elif tag == "sup":
            self.sup += 1
            self.buf.append("\x00")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.skip:
            if tag in _SKIP_TAGS:
                self.skip -= 1
            return
        if tag in _BLOCK_TAGS:
            self._flush()
            if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self.head = 0
            elif tag == "blockquote":
                self.quote = max(0, self.quote - 1)
            elif tag == "pre":
                self.pre = max(0, self.pre - 1)
            elif tag in ("ul", "ol") and self.li_stack:
                self.li_stack.pop()
        elif tag == "sup" and self.sup:
            self.sup -= 1
            self.buf.append("\x01")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_data(self, data):
        if self.skip:
            return
        if not self.pre:
            data = data.replace("\n", " ")
        self.buf.append(data)

    def close(self):
        super().close()
        self._flush()
        out = []
        for kind, text, level, ids in self.items:
            if "\x00" in text or "\x01" in text:
                # superscripts: footnote numbers become [1], other ones stay as they are
                text = re.sub(r"\x00\s*([^\x00\x01]{1,6}?)\s*\x01",
                              lambda m: "[%s]" % m.group(1).strip("[]()")
                              if re.fullmatch(r"[\[(]?\w{1,4}[\])]?", m.group(1).strip()) else m.group(1),
                              text)
                text = text.replace("\x00", "").replace("\x01", "")
            out.append((kind, text, level, ids))
        return out


def html_items(text):
    p = _HTMLBlocks()
    try:
        p.feed(text)
        return p.close()
    except Exception:               # a broken page must not stop the whole book
        return p.items


def _items_to_chapters(items, split_level, first_title=None, breaks=None):
    """Blocks from HTML -> chapters, starting a new one at headings of split_level or
    higher, or at ids listed in breaks (id -> chapter title)."""
    chapters = [Chapter(first_title)]
    for kind, text, level, ids in items:
        hit = None
        if breaks:
            for i in ids:
                if i in breaks:
                    hit = breaks[i]
                    break
        if hit is not None and (chapters[-1].blocks or chapters[-1].title not in (None, hit)):
            chapters.append(Chapter(hit))
        elif hit is not None:
            chapters[-1].title = hit
        if kind == "ids":
            continue
        if kind == "h":
            cur = chapters[-1]
            if not cur.blocks and cur.title and _same(text, cur.title):
                continue
            if level and level <= split_level and hit is None and (cur.blocks or not cur.title):
                if cur.blocks or cur.title:
                    chapters.append(Chapter(text))
                else:
                    cur.title = text
                continue
            if not cur.blocks and not cur.title and breaks is None:
                cur.title = text
                continue
            _add(cur.blocks, "h", text)
        else:
            _add(chapters[-1].blocks, kind, text)
    return chapters


def _same(a, b):
    k = lambda t: re.sub(r"\W+", "", t.casefold())
    return k(a) == k(b)


def _toc_level(items, breaks):
    """Heading level of the chapters the table of contents points at (0 if unknown)."""
    levels = []
    pending = False
    for kind, _t, level, ids in items:
        if any(i in breaks for i in ids):
            pending = True
        if kind == "h" and pending:
            levels.append(level)
            pending = False
        elif kind in ("p", "v", "q"):
            pending = False
    return min(levels) if levels else 0


def load_html(text):
    items = html_items(text)
    m = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
    book = Book(html.unescape(clean(m.group(1))) if m else "", fmt="html")
    levels = sorted({lv for k, _t, lv, _i in items if k == "h" and lv})
    split = levels[0] if levels else 1
    if len(levels) > 1 and sum(1 for k, _t, lv, _i in items if k == "h" and lv == split) == 1:
        split = levels[1]        # a single h1 is the book title
    book.chapters = _items_to_chapters(items, split)
    return book


# ---------------------------------------------------------------- EPUB
def load_epub(z):
    names = set(z.namelist())
    opf_path = None
    if "META-INF/container.xml" in names:
        cont = _parse_xml(z.read("META-INF/container.xml"))
        for el in cont.iter():
            if _local(el.tag) == "rootfile" and el.get("full-path"):
                opf_path = el.get("full-path")
                break
    if not opf_path:
        opfs = [n for n in names if n.lower().endswith(".opf")]
        if not opfs:
            raise BookError("not an EPUB: no package file")
        opf_path = opfs[0]
    base = posixpath.dirname(opf_path)
    opf = _parse_xml(z.read(opf_path))
    book = Book(fmt="epub")
    meta = _child(opf, "metadata")
    if meta is not None:
        for el in meta.iter():
            t = _local(el.tag)
            if t == "title" and not book.title:
                book.title = clean("".join(el.itertext()))
            elif t == "creator":
                c = clean("".join(el.itertext()))
                if c and c not in book.author:
                    book.author = (book.author + ", " + c) if book.author else c
    manifest = {}
    nav_href = ncx_href = None
    man = _child(opf, "manifest")
    for el in man if man is not None else []:
        if _local(el.tag) != "item":
            continue
        href = posixpath.normpath(posixpath.join(base, unquote(el.get("href", ""))))
        manifest[el.get("id")] = (href, el.get("media-type", ""))
        if "nav" in (el.get("properties") or "").split():
            nav_href = href
        if el.get("media-type") == "application/x-dtbncx+xml":
            ncx_href = href
    spine = _child(opf, "spine")
    if spine is not None and not ncx_href and spine.get("toc") in manifest:
        ncx_href = manifest[spine.get("toc")][0]
    order = []
    for el in spine if spine is not None else []:
        if _local(el.tag) == "itemref" and el.get("idref") in manifest:
            href, mt = manifest[el.get("idref")]
            if "html" in mt or href.lower().endswith((".html", ".htm", ".xhtml", ".xml")):
                order.append(href)
    toc = _epub_toc(z, nav_href, ncx_href)          # [(href, fragment, title)]
    by_file = {}
    for href, frag, title in toc:
        by_file.setdefault(href, []).append((frag, title))
    for href in order:
        try:
            raw = z.read(href)
        except KeyError:
            continue
        items = html_items(_xml_text(raw))
        entries = by_file.get(href, [])
        first_title = next((t for f, t in entries if not f), None)
        breaks = {f: t for f, t in entries if f} or None
        if first_title is None and breaks:
            # the file starts before the first listed anchor
            first_title = None
        level = _toc_level(items, breaks) if breaks else (0 if entries else 1)
        chs = _items_to_chapters(items, level, first_title, breaks)
        if chs and chs[0].title is None and book.chapters:
            # text that is not in the table of contents continues the previous chapter
            prev = book.chapters[-1]
            if chs[0].blocks:
                _add(prev.blocks, "gap", "")
                prev.blocks.extend(chs[0].blocks)
            chs = chs[1:]
        book.chapters.extend(chs)
    _drop_title_page(book)
    return book


def _drop_title_page(book):
    """A leading page that only repeats the title and author is shown by the reader anyway."""
    if not book.chapters:
        return
    ch = book.chapters[0]
    words = set(re.findall(r"\w+", (book.title + " " + book.author).lower()))
    texts = [t for _k, t in ch.blocks] + ([ch.title] if ch.title else [])
    if words and len(ch.blocks) <= 6 and texts and all(
            set(re.findall(r"\w+", t.lower())) <= words | {"by", "the", "a", "of"} for t in texts if t):
        book.chapters.pop(0)


def _epub_toc(z, nav_href, ncx_href):
    out = []

    def split(href, base):
        href = unquote(href or "")
        path, _h, frag = href.partition("#")
        full = posixpath.normpath(posixpath.join(posixpath.dirname(base), path)) if path else base
        return full, frag

    if nav_href:
        try:
            root = _parse_xml(z.read(nav_href))
            for nav in root.iter():
                if _local(nav.tag) != "nav":
                    continue
                typ = [v for k, v in nav.attrib.items() if k.endswith("type")]
                if typ and "toc" not in typ[0].split():
                    continue
                for a in nav.iter():
                    if _local(a.tag) == "a" and a.get("href"):
                        t = clean("".join(a.itertext()))
                        if t:
                            f, frag = split(a.get("href"), nav_href)
                            out.append((f, frag, t))
                if out:
                    return out
        except (KeyError, ET.ParseError):
            pass
    if ncx_href:
        try:
            root = _parse_xml(z.read(ncx_href))
            for np in root.iter():
                if _local(np.tag) != "navPoint":
                    continue
                label = _child(np, "navLabel")
                content = _child(np, "content")
                if label is None or content is None:
                    continue
                t = clean("".join(label.itertext()))
                if t:
                    f, frag = split(content.get("src"), ncx_href)
                    out.append((f, frag, t))
        except (KeyError, ET.ParseError):
            pass
    return out


# ---------------------------------------------------------------- DOCX
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def load_docx(z):
    doc = _parse_xml(z.read("word/document.xml"))
    styles = {}
    try:
        st = _parse_xml(z.read("word/styles.xml"))
        for s in st.iter(_W + "style"):
            sid = s.get(_W + "styleId")
            name = s.find(_W + "name")
            styles[sid] = (name.get(_W + "val") if name is not None else sid or "").lower()
    except KeyError:
        pass
    book = Book(fmt="docx")
    try:
        core = _parse_xml(z.read("docProps/core.xml"))
        for el in core:
            if _local(el.tag) == "title" and el.text:
                book.title = el.text
            elif _local(el.tag) == "creator" and el.text:
                book.author = el.text
    except (KeyError, ET.ParseError):
        pass
    body = doc.find(_W + "body")
    items = []
    for el in body if body is not None else []:
        t = _local(el.tag)
        if t == "p":
            items.extend(_docx_para(el, styles))
        elif t == "tbl":
            for tr in el.iter(_W + "tr"):
                cells = []
                for tc in tr.iter(_W + "tc"):
                    cells.append(" ".join(clean(_docx_text(p)) for p in tc.iter(_W + "p")).strip())
                line = " | ".join(c for c in cells if c)
                if line:
                    items.append(("p", line, 0, []))
    levels = sorted({lv for k, _t, lv, _i in items if k == "h"})
    split = levels[0] if levels else 1
    if levels and len(levels) > 1 and sum(1 for k, _t, lv, _i in items if k == "h" and lv == split) == 1:
        split = levels[1]
    book.chapters = _items_to_chapters(items, split)
    return book


def _docx_text(p):
    out = []
    for el in p.iter():
        t = _local(el.tag)
        if t == "t" and el.text:
            out.append(el.text)
        elif t == "tab":
            out.append(" ")
        elif t in ("br", "cr"):
            if el.get(_W + "type") not in ("page", "column"):
                out.append("\n")
        elif t == "noBreakHyphen":
            out.append("-")
    return "".join(out)


def _docx_para(p, styles):
    ppr = p.find(_W + "pPr")
    level = 0
    if ppr is not None:
        ps = ppr.find(_W + "pStyle")
        if ps is not None:
            sid = ps.get(_W + "val") or ""
            name = styles.get(sid, sid.lower())
            m = re.match(r"(?:heading|заголовок|titre|überschrift)\s*(\d)", name.replace("_", " "))
            if m:
                level = int(m.group(1))
            elif name in ("title", "название", "заголовок"):
                level = 1
        ol = ppr.find(_W + "outlineLvl")
        if not level and ol is not None:
            try:
                level = int(ol.get(_W + "val")) + 1
            except (TypeError, ValueError):
                pass
    text = _docx_text(p)
    if not text.strip():
        return []
    if level:
        return [("h", text.replace("\n", " "), level, [])]
    lines = [l for l in text.split("\n") if l.strip()]
    if len(lines) > 1:
        return [("v", "  " + clean(l), 0, []) for l in lines] + [("gap", "", 0, [])]
    return [("p", text, 0, [])]


# ---------------------------------------------------------------- ODT
_TEXT_NS = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"


def load_odt(z):
    root = _parse_xml(z.read("content.xml"))
    book = Book(fmt="odt")
    try:
        meta = _parse_xml(z.read("meta.xml"))
        for el in meta.iter():
            if _local(el.tag) == "title" and el.text:
                book.title = el.text
            elif _local(el.tag) == "initial-creator" and el.text and not book.author:
                book.author = el.text
    except (KeyError, ET.ParseError):
        pass
    items = []
    office_text = None
    for el in root.iter():
        if _local(el.tag) == "text" and el.tag.startswith("{urn:oasis:names:tc:opendocument:xmlns:office"):
            office_text = el
            break
    if office_text is None:
        raise BookError("no text in the document")
    _odt_walk(office_text, items)
    levels = sorted({lv for k, _t, lv, _i in items if k == "h"})
    split = levels[0] if levels else 1
    if levels and len(levels) > 1 and sum(1 for k, _t, lv, _i in items if k == "h" and lv == split) == 1:
        split = levels[1]
    book.chapters = _items_to_chapters(items, split)
    return book


def _odt_text(el):
    out = []

    def walk(e, top=False):
        t = _local(e.tag)
        if not top:
            if t in ("note-body", "frame", "annotation", "tracked-changes", "bookmark-ref"):
                if e.tail:
                    out.append(e.tail)
                return
            if t == "s":
                try:
                    out.append(" " * int(e.get("{%s}c" % _TEXT_NS, "1")))
                except ValueError:
                    out.append(" ")
            elif t == "tab":
                out.append(" ")
            elif t == "line-break":
                out.append("\n")
            elif t == "note-citation":
                out.append("[%s]" % "".join(e.itertext()).strip())
                if e.tail:
                    out.append(e.tail)
                return
        if e.text and t not in ("s", "tab", "line-break"):
            out.append(e.text)
        for c in e:
            walk(c)
        if not top and e.tail:
            out.append(e.tail)

    walk(el, True)
    return "".join(out)


def _odt_walk(el, items, quote=False):
    for c in el:
        t = _local(c.tag)
        if t == "h":
            try:
                lv = int(c.get("{%s}outline-level" % _TEXT_NS, "1"))
            except ValueError:
                lv = 1
            text = _odt_text(c).replace("\n", " ")
            if text.strip():
                items.append(("h", text, lv, []))
        elif t == "p":
            text = _odt_text(c)
            lines = [l for l in text.split("\n") if l.strip()]
            if len(lines) > 1:
                items.extend(("v", "  " + clean(l), 0, []) for l in lines)
                items.append(("gap", "", 0, []))
            elif lines:
                items.append(("q" if quote else "p", lines[0], 0, []))
        elif t in ("list", "list-item", "section", "table", "table-row", "table-cell",
                   "table-header-rows", "table-rows", "list-header"):
            if t == "table-row":
                cells = [clean(_odt_text(cell)) for cell in c if _local(cell.tag) == "table-cell"]
                line = " | ".join(x for x in cells if x)
                if line:
                    items.append(("p", line, 0, []))
            else:
                _odt_walk(c, items, quote)


# ---------------------------------------------------------------- plain text
_CHAPTER_RE = re.compile(
    r"^(?:(?:глава|часть|книга|том|раздел|пролог|эпилог|предисловие|послесловие|введение|"
    r"заключение|chapter|part|book|volume|prologue|epilogue|preface|foreword|introduction|"
    r"afterword|chapitre|partie|livre|prologue|épilogue|préface)\b.{0,60}"
    r"|[IVXLC]{1,7}\.?|\d{1,3}\.?|[IVXLC]{1,7}\.\s.{1,50}|\d{1,3}\.\s+[A-ZА-ЯЁ].{0,50})$",
    re.I)


def _is_heading(line):
    s = line.strip()
    if not s or len(s) > 70:
        return False
    if _CHAPTER_RE.match(s):
        return True
    letters = [c for c in s if c.isalpha()]
    # a short line in capitals on its own: "ВЫСТРЕЛ", "PART ONE"
    return len(letters) >= 3 and len(s) <= 50 and all(c.isupper() for c in letters) \
        and not s.endswith((",", ";"))


def _strip_gutenberg(lines):
    start = end = None
    for i, l in enumerate(lines):
        u = l.upper()
        if start is None and u.startswith("*** START OF") and "GUTENBERG" in u:
            start = i + 1
        elif u.startswith("*** END OF") and "GUTENBERG" in u:
            end = i
            break
    if start is not None:
        return lines[start:end]
    return lines


def join_lines(lines):
    """Join hard-wrapped lines; a word broken at a hyphen ("по-\nобыкновенному")
    is joined back without a space."""
    out = ""
    for l in lines:
        l = l.strip()
        if out.endswith("-") and len(out) > 1 and out[-2].isalpha() and l[:1].isalpha() and l[:1].islower():
            out += l
        else:
            out = (out + " " + l) if out else l
    return out


def load_text(text):
    lines = _strip_gutenberg(text.split("\n"))
    lines = [l.rstrip().expandtabs(4) for l in lines]
    book = Book(fmt="txt")
    nonblank = [l for l in lines if l.strip()]
    if not nonblank:
        book.chapters = [Chapter(None, [])]
        return book
    lens = sorted(len(l) for l in nonblank)
    wrapw = lens[int(len(lens) * 0.9)]
    long_share = sum(1 for n in lens if n >= 0.8 * wrapw) / len(lens)
    hard_wrapped = wrapw <= 110 and long_share >= 0.3 and len(nonblank) > 5
    indents = sum(1 for l in nonblank if l[:1] in (" ", "\t")) / len(nonblank)
    indent_paras = hard_wrapped and 0.03 <= indents <= 0.6
    chapters = [Chapter(None)]

    def blocks():
        return chapters[-1].blocks

    para = []

    def flush():
        if para:
            _add(blocks(), "p", join_lines(para))
            del para[:]

    # split into groups separated by blank lines
    groups, cur = [], []
    for l in lines:
        if l.strip():
            cur.append(l)
        elif cur:
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    for g in groups:
        if len(g) == 1 and _is_heading(g[0]):
            flush()
            t = clean(g[0])
            if chapters[-1].blocks:
                chapters.append(Chapter(t))
            elif chapters[-1].title:
                _add(blocks(), "h", t)          # "STORY" and then "Chapter I"
            else:
                chapters[-1].title = t
            continue
        if len(g) == 1 and is_separator(g[0]):
            flush()
            _add(blocks(), "sep", "")
            continue
        if not hard_wrapped:
            for l in g:
                if is_separator(l):
                    _add(blocks(), "sep", "")
                elif _is_heading(l) and len(g) > 1 and l is g[0]:
                    t = clean(l)
                    if chapters[-1].blocks or chapters[-1].title:
                        chapters.append(Chapter(t))
                    else:
                        chapters[-1].title = t
                else:
                    _add(blocks(), "p", l)
            continue
        # verse: several short lines
        if len(g) >= 2 and max(len(l) for l in g) < 0.7 * wrapw and not indent_paras:
            _add(blocks(), "gap", "")
            for l in g:
                _add(blocks(), "v", "    " + l.strip())
            _add(blocks(), "gap", "")
            continue
        for l in g:
            if indent_paras and l[:1] in (" ", "\t") and para:
                flush()
            para.append(l)
        flush()
    flush()
    book.chapters = chapters
    return book


# ---------------------------------------------------------------- Markdown
_MD_IMG = re.compile(r"!\[[^\]]*\]\([^)]*\)|!\[[^\]]*\]\[[^\]]*\]")
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)|\[([^\]]+)\]\[[^\]]*\]")
_MD_EMPH = [(re.compile(r"\*\*(.+?)\*\*"), r"\1"), (re.compile(r"__(.+?)__"), r"\1"),
            (re.compile(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])"), r"\1"),
            (re.compile(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])"), r"\1"),
            (re.compile(r"~~(.+?)~~"), r"\1"), (re.compile(r"`([^`]+)`"), r"\1")]


def _md_inline(s):
    s = _MD_IMG.sub("", s)
    s = _MD_LINK.sub(lambda m: m.group(1) or m.group(2), s)
    s = re.sub(r"<[^>]+>", "", s)
    for rx, rep in _MD_EMPH:
        s = rx.sub(rep, s)
    return html.unescape(s)


def load_markdown(text):
    lines = text.split("\n")
    items = []
    para = []
    quote = []
    fence = None

    def flush():
        if para:
            items.append(("p", _md_inline(" ".join(x.strip() for x in para)), 0, []))
            del para[:]
        if quote:
            items.append(("q", _md_inline(" ".join(quote)), 0, []))
            del quote[:]

    i = 0
    while i < len(lines):
        l = lines[i]
        s = l.strip()
        if fence:
            if s.startswith(fence):
                fence = None
                items.append(("gap", "", 0, []))
            else:
                items.append(("v", "    " + l.rstrip(), 0, []))
            i += 1
            continue
        if s.startswith("```") or s.startswith("~~~"):
            flush()
            fence = s[:3]
            items.append(("gap", "", 0, []))
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", s)
        if m:
            flush()
            items.append(("h", _md_inline(m.group(2)), len(m.group(1)), []))
            i += 1
            continue
        if para and i + 1 <= len(lines) and re.match(r"^(=+|-+)\s*$", s) and len(para) == 1:
            t = para.pop()
            flush()
            items.append(("h", _md_inline(t), 1 if s[0] == "=" else 2, []))
            i += 1
            continue
        if re.match(r"^([-*_])(\s*\1){2,}\s*$", s):
            flush()
            items.append(("sep", "", 0, []))
            i += 1
            continue
        if not s:
            flush()
            i += 1
            continue
        if s.startswith(">"):
            if para:
                flush()
            quote.append(s.lstrip(">").strip())
            i += 1
            continue
        m = re.match(r"^\s*([-*+]|\d{1,3}[.)])\s+(.*)$", l)
        if m:
            flush()
            mark = "\u2022" if m.group(1) in "-*+" else m.group(1)
            para.append("%s %s" % (mark, m.group(2)))
            i += 1
            continue
        if re.match(r"^\s*\|.*\|\s*$", l):
            flush()
            if not re.match(r"^\s*\|[\s:|-]+\|\s*$", l):
                cells = [c.strip() for c in s.strip("|").split("|")]
                items.append(("p", _md_inline(" | ".join(c for c in cells if c)), 0, []))
            i += 1
            continue
        if _MD_IMG.fullmatch(s):
            i += 1
            continue
        para.append(l)
        i += 1
    flush()
    book = Book(fmt="md")
    levels = sorted({lv for k, _t, lv, _i in items if k == "h"})
    split = levels[0] if levels else 1
    if len(levels) > 1 and sum(1 for k, _t, lv, _i in items if k == "h" and lv == split) == 1:
        book.title = next(t for k, t, lv, _i in items if k == "h" and lv == split)
        items = [it for it in items if not (it[0] == "h" and it[2] == split)]
        split = levels[1]
    book.chapters = _items_to_chapters(items, split)
    return book
