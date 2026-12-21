"""Файлы в разных кодировках открываются правильно и сохраняются байт в байт."""


import pytest

from ded.buffer import Buffer

RU = "Съешь же ещё этих мягких французских булок, да выпей чаю. «Ёлки» — №5"
RU_PLAIN = "Съешь же ещё этих мягких французских булок, да выпей чаю. Ёлки, ЖЭКи и ящик!"
FR = "Où est le café? L'été dernier, naïve Zoë a mangé une crème brûlée à Noël."
EN = "Plain ASCII text, nothing special here."

CASES = [
    ("utf-8", RU + " " + FR), ("utf-8-sig", RU), ("cp1251", RU), ("koi8_r", RU_PLAIN),
    ("cp866", RU_PLAIN), ("utf-16", RU + FR), ("cp1251", RU_PLAIN), ("cp1252", FR), ("utf-8", EN), ("utf-8", ""),
]


@pytest.mark.parametrize("codec,text", CASES)
@pytest.mark.parametrize("eol", ["\n", "\r\n", "\r"])
@pytest.mark.parametrize("final", [True, False])
def test_detect_and_roundtrip(tmp_path, codec, text, eol, final):
    body = eol.join([text, text[::-1], "", text]) + (eol if final else "")
    data = body.encode(codec)
    p = tmp_path / "f.txt"
    p.write_bytes(data)
    b = Buffer()
    b.load(str(p))
    if text and text != EN:
        assert b.encoding == codec, (codec, b.encoding)
        assert b.lines[0] == text
    b.save(str(p))
    assert p.read_bytes() == data


def test_broken_utf8_is_kept_byte_for_byte(tmp_path):
    good = ("Привет, мир! " * 50).encode("utf-8")
    data = good + b"\xff\xfe bad \x80 bytes " + good
    p = tmp_path / "b.txt"
    p.write_bytes(data)
    b = Buffer()
    b.load(str(p))
    assert b.encoding == "utf-8"
    assert b.lines[0].startswith("Привет")
    b.save(str(p))
    assert p.read_bytes() == data


@pytest.mark.parametrize("codec", ["utf-8", "cp1251", "koi8_r", "cp866", "latin-1"])
def test_any_bytes_survive_forced_codec(tmp_path, codec):
    data = bytes(range(256)) * 3
    p = tmp_path / "x.bin"
    p.write_bytes(data)
    b = Buffer()
    b.load(str(p), codec)
    b.save(str(p))
    assert p.read_bytes() == data


def test_random_bytes_roundtrip(tmp_path):
    import random
    rnd = random.Random(5)
    for i in range(200):
        data = bytes(rnd.choice(b"\xd0\xd1\x80\x81\xb0\xbf\xc0\xe0\xff\x00\r\n az\xe9\xf1")
                     for _ in range(rnd.randint(0, 300)))
        p = tmp_path / ("r%d" % i)
        p.write_bytes(data)
        b = Buffer()
        b.load(str(p))
        b.save(str(p))
        out = p.read_bytes()
        if b.mixed_eol:     # разные концы строк приводятся к одному - это сообщается
            norm = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            assert out.replace(b"\r\n", b"\n").replace(b"\r", b"\n") == norm
        else:
            assert out == data, (i, b.encoding, data)


def test_ui_never_gets_lone_surrogates():
    from ded.ui import clip
    text, w = clip("ab\udcffcd", 10)
    assert text == "ab?cd" and w == 5
    text.encode("utf-8")
