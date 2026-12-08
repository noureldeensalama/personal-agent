"""The pairing QR (qr.py): a small stdlib QR encoder for `client_auth.py pair` (byte mode, level M, versions 1-10)."""
import zlib

import pytest

import qr


def test_reed_solomon_matches_the_spec_example():
    # ISO 18004 / thonky.com worked example: "HELLO WORLD" 1-M data codewords and their 10 EC codewords
    data = [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17]
    assert qr._rs_remainder(data, 10) == [196, 35, 39, 119, 235, 215, 231, 226, 93, 23]


def test_format_bits_for_level_m_mask_0():
    # level M (00) mask 0 -> 101010000010010 (the spec's table)
    assert qr._format_bits(0) == 0b101010000010010


def test_version_bits_for_version_7():
    assert qr._version_bits(7) == 0b000111110010010100


@pytest.mark.parametrize("n,version", [(10, 1), (14, 1), (15, 2), (84, 5), (106, 6), (107, 7), (122, 7), (123, 8),
                                        (180, 9), (213, 10)])
def test_smallest_version_that_holds_the_bytes(n, version):
    assert qr.version_for(n) == version


def test_too_long_is_refused():
    with pytest.raises(ValueError):
        qr.encode("x" * 214)


def _finder_ok(m, x, y):
    for dy in range(7):
        for dx in range(7):
            ring = max(abs(dx - 3), abs(dy - 3))
            if m[y + dy][x + dx] != (ring != 2):
                return False
    return True


def test_matrix_has_finders_timing_and_dark_module():
    link = "personalagent://pair?host=192.168.1.20&port=47810&code=" + "A" * 8
    m = qr.encode(link)
    size = len(m)
    assert size == 17 + 4 * qr.version_for(len(link.encode()))
    assert all(len(row) == size for row in m)
    assert _finder_ok(m, 0, 0) and _finder_ok(m, size - 7, 0) and _finder_ok(m, 0, size - 7)
    assert [m[6][x] for x in range(8, size - 8)] == [x % 2 == 0 for x in range(8, size - 8)]
    assert m[size - 8][8] is True                          # the always-dark module


def test_format_info_reads_back_as_level_m():
    m = qr.encode("personalagent://pair?host=192.168.1.21&port=47810&code=" + "B" * 8)
    bits = 0
    # the copy around the top-left finder: (8,0..5), (8,7), (8,8), (7,8), (5..0,8) -> bits 0..14
    cells = [(8, i) for i in range(6)] + [(8, 7), (8, 8), (7, 8)] + [(14 - i, 8) for i in range(9, 15)]
    for i, (x, y) in enumerate(cells):
        bits |= int(m[y][x]) << i
    raw = bits ^ 0x5412
    assert raw >> 13 == 0                                    # level M
    assert qr._format_bits(raw >> 10 & 7) == bits


def test_terminal_rendering_is_half_blocks_with_a_quiet_zone():
    m = qr.encode("personalagent://pair?host=192.168.1.22&code=C")
    lines = qr.terminal(m).splitlines()
    assert len(lines) == (len(m) + 8 + 1) // 2
    assert all("\x1b[" in line for line in lines)


def test_svg_and_png(tmp_path):
    m = qr.encode("personalagent://pair?host=192.168.1.22&code=C")
    svg = tmp_path / "pair.svg"
    qr.write(m, str(svg))
    assert svg.read_text().startswith("<svg") and "<path" in svg.read_text()
    png = tmp_path / "pair.png"
    qr.write(m, str(png), scale=4)
    data = png.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width = int.from_bytes(data[16:20], "big")
    assert width == (len(m) + 8) * 4
    idat = data[data.index(b"IDAT") + 4:]
    assert zlib.decompressobj().decompress(idat)                # a real zlib stream
