"""Export text to HTML, RTF, DOCX, PDF, and printing."""

import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from xml.sax.saxutils import escape

MONO = "Consolas, 'DejaVu Sans Mono', 'Courier New', monospace"


# characters XML does not allow, and halves of undecodable bytes
_NOT_XML = re.compile("[\x00-\x08\x0b-\x1f\ufffe\uffff]")
_BROKEN = re.compile("[\ud800-\udfff]")


def _encodable(text):
    """Bytes that could not be decoded are kept in the text as surrogates; show them as U+FFFD."""
    return _BROKEN.sub("\ufffd", text)


def to_html(text, title="Document"):
    return ("<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\">\n<title>%s</title>\n"
            "<style>body{margin:2em;background:#fff;color:#111}"
            "pre{font-family:%s;font-size:11pt;line-height:1.25;white-space:pre-wrap}</style>\n"
            "</head><body><pre>%s</pre></body></html>\n" % (html.escape(_encodable(title)), MONO,
                                                              html.escape(_encodable(text))))


def to_rtf(text):
    out = [r"{\rtf1\ansi\ansicpg1252\uc1\deff0{\fonttbl{\f0\fmodern Courier New;}}\f0\fs20 "]
    for i, line in enumerate(_encodable(text).split("\n")):
        if i:
            out.append("\\par\n")
        for ch in line:
            o = ord(ch)
            if ch in "\\{}":
                out.append("\\" + ch)
            elif ch == "\t":
                out.append("\\tab ")
            elif o < 128:
                out.append(ch)
            else:
                if o > 0xFFFF:
                    ch16 = ch.encode("utf-16-be")
                    for j in range(0, len(ch16), 2):
                        u = int.from_bytes(ch16[j:j + 2], "big")
                        out.append("\\u%d?" % (u - 65536 if u > 32767 else u))
                else:
                    out.append("\\u%d?" % (o - 65536 if o > 32767 else o))
    out.append("}")
    return "".join(out)


_CT = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
       '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
       '<Default Extension="xml" ContentType="application/xml"/>'
       '<Override PartName="/word/document.xml" '
       'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
       '</Types>')
_RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
         'relationships/officeDocument" Target="word/document.xml"/></Relationships>')


def to_docx(text, path):
    text = _NOT_XML.sub("", _encodable(text))
    paras = []
    rpr = ('<w:rPr><w:rFonts w:ascii="Courier New" w:hAnsi="Courier New" w:cs="Courier New"/>'
           '<w:sz w:val="20"/></w:rPr>')
    for line in text.split("\n"):
        runs = []
        for i, part in enumerate(line.split("\t")):
            if i:
                runs.append("<w:r>%s<w:tab/></w:r>" % rpr)
            if part:
                runs.append('<w:r>%s<w:t xml:space="preserve">%s</w:t></w:r>' % (rpr, escape(part)))
        paras.append('<w:p><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr>%s</w:p>'
                     % "".join(runs))
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           '<w:body>%s<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
           '<w:pgMar w:top="1134" w:right="850" w:bottom="1134" w:left="1134" w:header="708" '
           'w:footer="708" w:gutter="0"/></w:sectPr></w:body></w:document>' % "".join(paras))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/document.xml", doc)


def office_binary():
    for name in ("soffice", "libreoffice", "lowriter"):
        p = shutil.which(name)
        if p:
            return p
    for p in ("/Applications/LibreOffice.app/Contents/MacOS/soffice",
              r"C:\Program Files\LibreOffice\program\soffice.exe"):
        if os.path.exists(p):
            return p
    return None


def to_pdf(text, path):
    """PDF via LibreOffice (if installed). Raises RuntimeError."""
    office = office_binary()
    if not office:
        raise RuntimeError("office")
    tmp = tempfile.mkdtemp(prefix="ded-pdf-")
    try:
        name = os.path.splitext(os.path.basename(path))[0] or "document"
        src = os.path.join(tmp, name + ".docx")
        to_docx(text, src)
        r = subprocess.run([office, "--headless", "--convert-to", "pdf", "--outdir", tmp, src],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        out = os.path.join(tmp, name + ".pdf")
        if r.returncode != 0 or not os.path.exists(out):
            raise RuntimeError("convert")
        shutil.move(out, path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def printers():
    """List of printers (CUPS) or []."""
    if not shutil.which("lpstat"):
        return []
    try:
        out = subprocess.run(["lpstat", "-e"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=5).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return []
    return [l.strip() for l in out.splitlines() if l.strip()]


def print_text(text, printer=None, copies=1):
    """Send text to the printer. Raises RuntimeError with a reason code."""
    data = text.encode("utf-8", "replace")
    if sys.platform == "win32":
        fd, tmp = tempfile.mkstemp(suffix=".txt")
        with os.fdopen(fd, "wb") as f:
            f.write(b"\xef\xbb\xbf" + data)
        os.startfile(tmp, "print")  # noqa - Windows only
        return
    if shutil.which("lp"):
        cmd = ["lp", "-n", str(copies)]
        if printer:
            cmd += ["-d", printer]
    elif shutil.which("lpr"):
        cmd = ["lpr", "-#", str(copies)]
        if printer:
            cmd += ["-P", printer]
    else:
        raise RuntimeError("noprint")
    r = subprocess.run(cmd, input=data, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip() or "lp")
