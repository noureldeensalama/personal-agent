"""A small QR encoder for the iPhone pairing link: `client_auth.py pair` shows it in the terminal.

Stdlib only (nothing to install): byte mode, error correction level M, versions 1-10 (up to 213 bytes; a
pairing link is about 80). Follows ISO/IEC 18004; the layout steps are the well-known reference order (timing,
finders, alignment, format, version, data zigzag, the mask with the lowest penalty).

    encode(text) -> [[bool]]       rows of modules, True = dark
    terminal(matrix) -> str        half-block lines with explicit black/white colours (any terminal theme)
    render(matrix, "png") -> bytes  "svg" or "png" (zlib + struct)
    write(matrix, path)            .svg, else a PNG
"""
from __future__ import annotations

import struct
import zlib

# level M per version: (EC codewords per block, [(blocks, data codewords per block), ...])
_BLOCKS = {
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
    6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)]),
}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42],
          9: [6, 26, 46], 10: [6, 28, 50]}
_REMAINDER = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7, 7: 0, 8: 0, 9: 0, 10: 0}
_LEVEL_M = 0                     # the format field's two level bits (L=01, M=00, Q=11, H=10)
QUIET = 4


# ---- GF(256) and Reed-Solomon ------------------------------------------------------------------------------------
def _gf_mul(x: int, y: int) -> int:
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree: int) -> list:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data, degree: int) -> list:
    divisor = _rs_divisor(degree)
    result = [0] * degree
    for byte in data:
        factor = byte ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


# ---- BCH fields -------------------------------------------------------------------------------------------------
def _format_bits(mask: int) -> int:
    data = _LEVEL_M << 3 | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return (data << 10 | rem) ^ 0x5412


def _version_bits(version: int) -> int:
    rem = version
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return version << 12 | rem


# ---- capacity ---------------------------------------------------------------------------------------------------
def _data_codewords(version: int) -> int:
    return sum(n * size for n, size in _BLOCKS[version][1])


def _count_bits(version: int) -> int:
    return 8 if version < 10 else 16


def version_for(nbytes: int) -> int:
    for version in sorted(_BLOCKS):
        if 4 + _count_bits(version) + 8 * nbytes <= 8 * _data_codewords(version):
            return version
    raise ValueError(f"{nbytes} bytes is too long for a pairing QR (at most 213)")


def _codewords(data: bytes, version: int) -> list:
    bits = []

    def put(value, length):
        bits.extend((value >> i) & 1 for i in range(length - 1, -1, -1))
    put(0b0100, 4)
    put(len(data), _count_bits(version))
    for byte in data:
        put(byte, 8)
    capacity = 8 * _data_codewords(version)
    put(0, min(4, capacity - len(bits)))
    put(0, -len(bits) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(words) < capacity // 8:
        words.append(pad)
        pad ^= 0xEC ^ 0x11
    # split into blocks, add each block's EC, interleave
    ec_len, groups = _BLOCKS[version]
    blocks, at = [], 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(words[at:at + size])
            at += size
    out = []
    for i in range(max(len(b) for b in blocks)):
        out.extend(b[i] for b in blocks if i < len(b))
    eccs = [_rs_remainder(b, ec_len) for b in blocks]
    for i in range(ec_len):
        out.extend(e[i] for e in eccs)
    return out


# ---- the matrix -------------------------------------------------------------------------------------------------
class _Grid:
    def __init__(self, version: int):
        self.version = version
        self.size = 17 + 4 * version
        self.dark = [[False] * self.size for _ in range(self.size)]
        self.func = [[False] * self.size for _ in range(self.size)]

    def set(self, x, y, dark):
        self.dark[y][x] = bool(dark)
        self.func[y][x] = True

    def draw_functions(self):
        n = self.size
        for i in range(n):
            self.set(6, i, i % 2 == 0)
            self.set(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < n and 0 <= y < n:
                        self.set(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        pos = _ALIGN[self.version]
        last = len(pos) - 1
        for i, ay in enumerate(pos):
            for j, ax in enumerate(pos):
                if (i, j) in ((0, 0), (0, last), (last, 0)):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)
        self.draw_format(0)
        if self.version >= 7:
            bits = _version_bits(self.version)
            for i in range(18):
                bit = (bits >> i) & 1
                a, b = n - 11 + i % 3, i // 3
                self.set(a, b, bit)
                self.set(b, a, bit)

    def draw_format(self, mask):
        n = self.size
        bits = _format_bits(mask)
        bit = lambda i: (bits >> i) & 1                       # noqa: E731
        for i in range(6):
            self.set(8, i, bit(i))
        self.set(8, 7, bit(6))
        self.set(8, 8, bit(7))
        self.set(7, 8, bit(8))
        for i in range(9, 15):
            self.set(14 - i, 8, bit(i))
        for i in range(8):
            self.set(n - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set(8, n - 15 + i, bit(i))
        self.set(8, n - 8, True)

    def draw_data(self, words):
        n = self.size
        total = len(words) * 8 + _REMAINDER[self.version]
        i = 0
        right = n - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vert in range(n):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = n - 1 - vert if upward else vert
                    if not self.func[y][x] and i < total:
                        self.dark[y][x] = i < len(words) * 8 and bool((words[i >> 3] >> (7 - (i & 7))) & 1)
                        i += 1
            right -= 2

    def masked(self, mask):
        rule = _MASKS[mask]
        out = [row[:] for row in self.dark]
        for y in range(self.size):
            for x in range(self.size):
                if not self.func[y][x] and rule(x, y):
                    out[y][x] = not out[y][x]
        return out


_MASKS = (
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
)
_FINDER_LIKE = ([True, False, True, True, True, False, True, False, False, False, False],
                [False, False, False, False, True, False, True, True, True, False, True])


def _penalty(m) -> int:
    n = len(m)
    score = 0
    lines = [row for row in m] + [[m[y][x] for y in range(n)] for x in range(n)]
    for line in lines:
        run, prev = 0, None
        for cell in line:
            if cell == prev:
                run += 1
            else:
                score += run - 2 if run >= 5 else 0
                run, prev = 1, cell
        score += run - 2 if run >= 5 else 0
        for i in range(n - 10):
            if line[i:i + 11] in _FINDER_LIKE:
                score += 40
    for y in range(n - 1):
        for x in range(n - 1):
            if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                score += 3
    dark = sum(sum(row) for row in m)
    score += abs(dark * 20 - n * n * 10) // (n * n) * 10
    return score


def encode(text: str) -> list:
    """The QR for `text` (UTF-8 bytes) as rows of booleans, True = dark."""
    data = str(text).encode("utf-8")
    version = version_for(len(data))
    grid = _Grid(version)
    grid.draw_functions()
    grid.draw_data(_codewords(data, version))
    best = None
    for mask in range(8):
        grid.draw_format(mask)
        candidate = grid.masked(mask)
        score = _penalty(candidate)
        if best is None or score < best[0]:
            best = (score, mask)
    grid.draw_format(best[1])
    return grid.masked(best[1])


def _padded(m, quiet=QUIET):
    n = len(m) + 2 * quiet
    blank = [False] * n
    return [blank[:] for _ in range(quiet)] + [[False] * quiet + row + [False] * quiet for row in m] + \
        [blank[:] for _ in range(quiet)]


def terminal(m) -> str:
    """Two rows per line: '▀' with the top module as the foreground colour, the bottom one as the background. Black and
    white are set explicitly, so the code reads the same on a dark or a light terminal."""
    grid = _padded(m)
    if len(grid) % 2:
        grid.append([False] * len(grid[0]))
    colour = {True: 0, False: 7}
    lines = []
    for y in range(0, len(grid), 2):
        cells = [f"\x1b[3{colour[top]};4{colour[bottom]}m▀" for top, bottom in zip(grid[y], grid[y + 1])]
        lines.append("".join(cells) + "\x1b[0m")
    return "\n".join(lines)


def render(m, kind: str = "png", scale: int = 8) -> bytes:
    """The QR as SVG ("svg") or greyscale PNG bytes."""
    grid = _padded(m)
    n = len(grid)
    if kind == "svg":
        cells = "".join(f"M{x},{y}h1v1h-1z" for y, row in enumerate(grid) for x, dark in enumerate(row) if dark)
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n * scale}" '
                f'height="{n * scale}" shape-rendering="crispEdges"><rect width="{n}" height="{n}" fill="#fff"/>'
                f'<path d="{cells}" fill="#000"/></svg>\n').encode("utf-8")
    width = n * scale
    raw = bytearray()
    for row in grid:
        line = bytes(0 if dark else 255 for dark in row for _ in range(scale))
        for _ in range(scale):
            raw += b"\x00" + line

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, width, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def kind_of(path: str) -> str:
    return "svg" if str(path).lower().endswith(".svg") else "png"


def write(m, path: str, scale: int = 8) -> str:
    """The QR as an SVG (path ends .svg) or a greyscale PNG. -> the path."""
    with open(path, "wb") as handle:
        handle.write(render(m, kind_of(path), scale))
    return path
