"""Files protected by a password, in the open age format (https://age-encryption.org/v1).

Only the part of the format that works with passwords is here: ded opens what
"age -p" and "rage -p" write, and they open what ded writes. The algorithms themselves
(scrypt, ChaCha20-Poly1305) come from the "cryptography" library. This module knows nothing
about the screen; tests/test_crypt.py checks it against the official age test vectors.
"""

import base64
import binascii
import hashlib
import hmac
import re
import secrets
import threading
import unicodedata

from .i18n import _

try:
    import cryptography
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    VERSION = cryptography.__version__
except Exception:       # not installed, or a build that does not fit this system
    VERSION = None

MAGIC = b"age-encryption.org/"
V1 = MAGIC + b"v1\n"
ARMOR_BEGIN = b"-----BEGIN AGE ENCRYPTED FILE-----"
ARMOR_END = b"-----END AGE ENCRYPTED FILE-----"
SALT_LABEL = b"age-encryption.org/v1/scrypt"
# How hard it is to try one password: 2**WORK steps of scrypt, 256 MB of memory. It is written
# in every file, so it can be raised later: older files still open and get the new value when saved.
WORK = 18
MAX_WORK = 22           # the limit of the age program; a file cannot ask for more
CHUNK = 64 * 1024
TAG = 16


class CryptError(Exception):
    """kind: library, memory, format, version, recipient, work, password, damaged"""

    def __init__(self, kind, text):
        Exception.__init__(self, text)
        self.kind = kind


class Damaged(CryptError):
    """The password is right, but a part of the text is damaged or missing."""

    def __init__(self, plain):
        CryptError.__init__(self, "damaged", _("The file is damaged or cut off. Undamaged text at its start: %d bytes.")
                            % len(plain))
        self.plain = plain      # what comes before the damage
        self.lock = None


def _bad_format():
    return CryptError("format", _("The header of the encrypted file is damaged."))


def available():
    return VERSION is not None


def require():
    if not available():
        raise CryptError("library", _("Encryption needs the \"cryptography\" library. Install it with\n"
                                      "pipx inject dornix-editor cryptography\nor\npip install cryptography"))


# ---------------------------------------------------------------- recognizing
def is_encrypted(data):
    """Does the data start like an age file? A text that only mentions age does not."""
    if data.startswith(MAGIC):
        line, _nl, rest = data[:200].partition(b"\n")
        if line == V1[:-1]:
            return rest.startswith(b"->")
        return re.fullmatch(rb"v[0-9][!-~]*", line[len(MAGIC):]) is not None    # a later version
    return data[:4096].lstrip().startswith(ARMOR_BEGIN)


def is_encrypted_file(path):
    try:
        with open(path, "rb") as f:
            return is_encrypted(f.read(4096))
    except OSError:
        return False


# ---------------------------------------------------------------- text parts of the format
def _b64(data):
    return base64.b64encode(data).rstrip(b"=")


def _unb64(text):
    """Strict: only what _b64 would have written."""
    try:
        data = base64.b64decode(text + b"=" * (-len(text) % 4), validate=True)
    except (binascii.Error, ValueError):
        raise _bad_format()
    if _b64(data) != text:
        raise _bad_format()
    return data


def armor(data):
    text = base64.b64encode(data)
    lines = [text[i:i + 64] for i in range(0, len(text), 64)]
    return b"\n".join([ARMOR_BEGIN] + lines + [ARMOR_END, b""])


def dearmor(data):
    lines = data.strip(b" \t\r\n").replace(b"\r\n", b"\n").split(b"\n")
    body = lines[1:-1]
    if (lines[0] != ARMOR_BEGIN or lines[-1] != ARMOR_END or not body
            or any(len(x) != 64 for x in body[:-1]) or not 0 < len(body[-1]) <= 64):
        raise _bad_format()
    text = b"".join(body)
    try:
        out = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise _bad_format()
    if base64.b64encode(out) != text:
        raise _bad_format()
    return out


class Header:
    """The readable start of the file: who can open it and how."""

    def __init__(self, data):
        self.armored = not data.startswith(MAGIC)
        if self.armored:
            data = dearmor(data)
        if not data.startswith(V1):
            if data.startswith(MAGIC):
                raise CryptError("version", _("The file is encrypted in a newer version of the age format. "
                                              "Update ded and try again."))
            raise _bad_format()
        self.data = data
        self.stanzas = []           # (arguments, body)
        pos = len(V1)
        while True:
            end = data.find(b"\n", pos)
            if end < 0:
                raise _bad_format()
            line = data[pos:end]
            if line.startswith(b"---"):
                break
            args = line.split(b" ")
            if args[0] != b"->" or len(args) < 2 or not all(re.fullmatch(rb"[!-~]+", a) for a in args):
                raise _bad_format()
            body = b""
            while True:
                pos = end + 1
                end = data.find(b"\n", pos)
                if end < 0 or end - pos > 64:
                    raise _bad_format()
                body += data[pos:end]
                if end - pos < 64:
                    break
            self.stanzas.append((args[1:], _unb64(body)))
            pos = end + 1
        if not self.stanzas or not line.startswith(b"--- ") or len(line) != 47:
            raise _bad_format()
        self.mac = _unb64(line[4:])
        self.signed = data[:pos + 3]
        self.payload = end + 1      # where the encrypted text starts

    def scrypt(self):
        """(salt, work factor, wrapped key) of a file protected by a password."""
        mine = [s for s in self.stanzas if s[0][0] == b"scrypt"]
        if not mine:
            raise CryptError("recipient", _("The file is encrypted for a key, not with a password. "
                                            "ded cannot open it, use the age program."))
        args, body = mine[0]
        if len(self.stanzas) != 1 or len(args) != 3 or not re.fullmatch(rb"[1-9][0-9]*", args[2]):
            raise _bad_format()
        salt = _unb64(args[1])
        if len(salt) != 16 or len(body) != 32:
            raise _bad_format()
        if len(args[2]) > 2 or int(args[2]) > MAX_WORK:
            raise CryptError("work", _("The file asks for too much memory to check the password."))
        return salt, int(args[2]), body

    def verify(self, key):
        if not hmac.compare_digest(_mac(key, self.signed), self.mac):
            raise _bad_format()


# ---------------------------------------------------------------- keys
def _hkdf(key, salt, info):
    """HKDF-SHA-256 with a result of 32 bytes."""
    prk = hmac.new(salt or bytes(32), key, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()


def _mac(key, signed):
    return hmac.new(_hkdf(key, b"", b"header"), signed, hashlib.sha256).digest()


# One at a time: every call takes up to a few hundred megabytes. Reentrant, because the text is
# also saved from a signal handler, which may interrupt a call in the same thread.
_one = threading.RLock()


def _wrap_key(password, salt, work):
    with _one:
        try:
            return Scrypt(salt=SALT_LABEL + salt, length=32, n=1 << work, r=8, p=1).derive(password)
        except MemoryError:
            raise CryptError("memory", _("Not enough memory to check the password: %d MB are needed.")
                             % ((1 << work) >> 10))


def _spellings(password):
    """The password as bytes. Accented letters can be typed as one or two characters:
    ded writes files with the first form and tries the second one when opening."""
    out = [unicodedata.normalize("NFC", password), password]
    return [p.encode("utf-8", "surrogateescape") for p in dict.fromkeys(out)]


def _new_header(password, work):
    """(header, file key), both used for one file only."""
    salt, key = secrets.token_bytes(16), secrets.token_bytes(16)
    body = ChaCha20Poly1305(_wrap_key(password, salt, work)).encrypt(bytes(12), key, None)
    signed = V1 + b"-> scrypt %s %d\n%s\n---" % (_b64(salt), work, _b64(body))
    return signed + b" " + _b64(_mac(key, signed)) + b"\n", key


# ---------------------------------------------------------------- the text
def _nonce(i, last):
    return i.to_bytes(11, "big") + (b"\x01" if last else b"\x00")


def seal_payload(key, plain):
    salt = secrets.token_bytes(16)
    aead = ChaCha20Poly1305(_hkdf(key, salt, b"payload"))
    count = max(1, (len(plain) + CHUNK - 1) // CHUNK)
    return salt + b"".join(aead.encrypt(_nonce(i, i == count - 1), plain[i * CHUNK:(i + 1) * CHUNK], None)
                           for i in range(count))


def open_payload(key, data):
    """Decrypt; every piece of 64 KB is checked. Raises Damaged with the text before the damage."""
    aead = ChaCha20Poly1305(_hkdf(key, data[:16], b"payload"))
    out = []
    size = CHUNK + TAG
    count = (len(data) - 16 + size - 1) // size
    if count < 1:
        raise Damaged(b"")
    for i in range(count):
        piece = data[16 + i * size:16 + (i + 1) * size]
        at_end = i == count - 1
        for last in (at_end, not at_end):
            try:
                plain = aead.decrypt(_nonce(i, last), piece, None)
                break
            except InvalidTag:
                pass
        else:
            raise Damaged(b"".join(out))
        if i and not plain:
            raise Damaged(b"".join(out))
        out.append(plain)
        if last != at_end:          # the end is missing, or something was added after it
            raise Damaged(b"".join(out))
    return b"".join(out)


class Lock:
    """The password of an open file.

    The format wants a new salt and a new key each time a file is written, and working them out
    takes about half a second on purpose. So the next header is prepared in the background, and
    saving does not have to wait for it.
    """

    def __init__(self, password, work=0, armored=False, proved=False):
        """password: text, or the bytes that have opened a file; work: at least this, if it is above WORK."""
        require()
        self._password = password if isinstance(password, bytes) else _spellings(password)[0]
        self.work = max(work, WORK)
        self.armored = armored
        self._proved = proved       # a file was opened with this password
        self._next = None           # (header, key)
        self._thread = None
        self._copy = None           # (header, key) of the recovery copy

    def __repr__(self):
        return "<Lock>"             # never show the password in an error report

    def prepare(self):
        if self._next is None and self._thread is None:
            self._thread = threading.Thread(target=self._work, daemon=True)
            self._thread.start()

    def _work(self):
        try:
            self._next = _new_header(self._password, self.work)
        except Exception:           # it will be tried again, and reported, when saving
            pass

    def _take(self):
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        made, self._next = self._next, None
        return made or _new_header(self._password, self.work)

    @property
    def ready(self):
        return self._next is not None

    def _write(self, made, plain):
        header, key = made
        payload = seal_payload(key, plain)
        # memory and processors fail too: read it back before the old file is replaced
        try:
            same = open_payload(key, payload) == plain
        except Damaged:
            same = False
        data = header + payload
        if same and not self._proved:
            same = unlock(data, self._password)[0] == plain
            self._proved = same
        if not same:
            raise CryptError("damaged", _("The encrypted text could not be read back, the file was not written."))
        return armor(data) if self.armored else data

    def seal(self, plain):
        """Bytes of a file to be saved."""
        data = self._write(self._take(), plain)
        self.prepare()
        return data

    def seal_copy(self, plain):
        """Bytes of the recovery copy. It is rewritten every few seconds, so it keeps its key
        while the file is open; the format changes the rest of the encryption each time."""
        if self._copy is None:
            self._copy = self._take()
            self.prepare()
        return self._write(self._copy, plain)

    def open(self, data):
        """unlock() with the same password."""
        return unlock(data, self._password)

    def about(self):
        return _about(self.armored, self.work)


def unlock(data, password):
    """(text as bytes, Lock). Raises CryptError; kind "password" means: ask again."""
    head = Header(data)
    salt, work, body = head.scrypt()
    require()
    for raw in [password] if isinstance(password, bytes) else _spellings(password):
        try:
            key = ChaCha20Poly1305(_wrap_key(raw, salt, work)).decrypt(bytes(12), body, None)
            break
        except InvalidTag:
            pass
    else:
        raise CryptError("password", _("Wrong password."))
    head.verify(key)
    lock = Lock(raw, work, head.armored, proved=True)
    try:
        return open_payload(key, head.data[head.payload:]), lock
    except Damaged as e:
        e.lock = lock
        raise


def describe(data):
    """What can be said about an encrypted file without the password."""
    head = Header(data)
    _salt, work, _body = head.scrypt()
    return _about(head.armored, work)


def _about(armored, work):
    return "age v1%s, scrypt 2^%d (%d MB)" % (", armor" if armored else "", work, (1 << work) >> 10)


def check(path, ask):
    """Check one file for "ded --check": (is it fine, what to print). ask() returns a password."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        return False, str(e.strerror or e)
    if not is_encrypted(data):
        return True, _("not encrypted")
    try:
        about = describe(data)
        require()
        plain = unlock(data, ask(about))[0]
    except CryptError as e:
        return False, "%s [%s]" % (e, e.kind)
    return True, _("OK, %d bytes of text (%s)") % (len(plain), about)
