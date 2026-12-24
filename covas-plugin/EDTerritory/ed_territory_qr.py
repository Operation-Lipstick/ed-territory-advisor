"""A QR code from text, as rows of 0 and 1: byte mode, error correction M, versions 1 to 20 (up to 666 bytes).
Standard library only, so the pairing code needs no package. Checked against segno in the tests."""
from __future__ import annotations

EC = (0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26)       # per block, by version
BLOCKS = (0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16)

_EXP, _LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i], _LOG[_x] = _x, _i
    _x = (_x << 1) ^ (0x11D if _x & 0x80 else 0)
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _mul(a: int, b: int) -> int:
    return _EXP[_LOG[a] + _LOG[b]] if a and b else 0


def _ecc(data: list[int], n: int) -> list[int]:
    gen = [1]
    for i in range(n):
        gen = [a ^ b for a, b in zip(gen + [0], [0] + [_mul(g, _EXP[i]) for g in gen])]
    rest = [0] * n
    for d in data:
        f = d ^ rest[0]
        rest = [r ^ _mul(g, f) for r, g in zip(rest[1:] + [0], gen[1:])]
    return rest


def _raw(v: int) -> int:
    """Data and error correction bits a version holds."""
    n = (16 * v + 128) * v + 64
    if v >= 2:
        a = v // 7 + 2
        n -= (25 * a - 10) * a - 55
        if v >= 7:
            n -= 36
    return n


def _bits(value: int, poly: int, n: int) -> int:
    r = value
    for _ in range(n):
        r = (r << 1) ^ ((r >> (n - 1)) * poly)
    return value << n | r


MASKS = (lambda r, c: (r + c) % 2, lambda r, c: r % 2, lambda r, c: c % 3, lambda r, c: (r + c) % 3, lambda r, c: (r // 2 + c // 3) % 2,
         lambda r, c: r * c % 2 + r * c % 3, lambda r, c: (r * c % 2 + r * c % 3) % 2, lambda r, c: ((r + c) % 2 + r * c % 3) % 2)


def _penalty(m: list[list[int]]) -> int:
    n, score = len(m), 0
    for rows in (m, [list(c) for c in zip(*m)]):
        for row in rows:
            s = "".join(map(str, row))
            run = 1
            for a, b in zip(s, s[1:] + "x"):
                if a == b:
                    run += 1
                else:
                    score += run - 2 if run >= 5 else 0
                    run = 1
            for pat in ("10111010000", "00001011101"):
                k = s.find(pat)
                while k >= 0:
                    score += 40
                    k = s.find(pat, k + 1)
    score += 3 * sum(m[r][c] == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1] for r in range(n - 1) for c in range(n - 1))
    dark = sum(map(sum, m)) * 100 / (n * n)
    return score + int(abs(dark - 50) // 5) * 10


def matrix(text: str, mask: int | None = None) -> list[list[int]]:
    data = text.encode()
    v = next((k for k in range(1, 21) if _raw(k) // 8 - EC[k] * BLOCKS[k] >= len(data) + (2 if k < 10 else 3)), 0)
    if not v:
        raise ValueError("too long for a QR code")
    room = _raw(v) // 8 - EC[v] * BLOCKS[v]
    bits = "0100" + format(len(data), "08b" if v < 10 else "016b") + "".join(format(b, "08b") for b in data)
    bits += "0" * min(4, room * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    words = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    words += [(0xEC, 0x11)[i % 2] for i in range(room - len(words))]
    # split into blocks (the later ones one longer), then interleave data and error correction
    nb, short = BLOCKS[v], room // BLOCKS[v]
    longer, blocks, at = room % nb, [], 0
    for i in range(nb):
        k = short + (i >= nb - longer)
        blocks.append(words[at:at + k])
        at += k
    codes = [_ecc(b, EC[v]) for b in blocks]
    out = [b[i] for i in range(short + 1) for b in blocks if i < len(b)] + [c[i] for i in range(EC[v]) for c in codes]

    n = 17 + 4 * v
    m: list[list[int | None]] = [[None] * n for _ in range(n)]

    def square(r0: int, c0: int, rad: int) -> None:
        for r in range(r0 - rad, r0 + rad + 1):
            for c in range(c0 - rad, c0 + rad + 1):
                if 0 <= r < n and 0 <= c < n:
                    d = max(abs(r - r0), abs(c - c0))
                    m[r][c] = int(d not in ((2, 4) if rad == 4 else (1,)))
    for i in range(n):
        m[6][i] = m[i][6] = int(i % 2 == 0)
    for r, c in ((3, 3), (3, n - 4), (n - 4, 3)):
        square(r, c, 4)
    if v >= 2:
        k = v // 7 + 2
        step = (v * 4 + k * 2 + 1) // (k * 2 - 2) * 2
        pos = [6] + [n - 7 - i * step for i in range(k - 2, -1, -1)]
        for r in pos:
            for c in pos:
                if (r, c) not in ((6, 6), (6, n - 7), (n - 7, 6)):
                    square(r, c, 2)
    if v >= 7:
        f = _bits(v, 0x1F25, 12)
        for i in range(18):
            m[n - 11 + i % 3][i // 3] = m[i // 3][n - 11 + i % 3] = f >> i & 1

    def form(k: int, g: list) -> None:
        f = _bits(k, 0x537, 10) ^ 0x5412           # M is 00, then the mask
        b = [f >> i & 1 for i in range(15)]
        for i in range(6):
            g[i][8] = b[i]
        g[7][8], g[8][8], g[8][7] = b[6], b[7], b[8]
        for i in range(9, 15):
            g[8][14 - i] = b[i]
        for i in range(8):
            g[8][n - 1 - i] = b[i]
        for i in range(8, 15):
            g[n - 15 + i][8] = b[i]
        g[n - 8][8] = 1
    form(0, m)
    free = [[x is None for x in row] for row in m]
    stream = iter("".join(format(w, "08b") for w in out))
    c = n - 1
    up = True
    while c > 0:
        c -= c == 6
        for r in (range(n - 1, -1, -1) if up else range(n)):
            for cc in (c, c - 1):
                if free[r][cc]:
                    m[r][cc] = int(next(stream, "0"))
        up, c = not up, c - 2

    def masked(k: int) -> list[list[int]]:
        g = [[x ^ (free[r][cc] and MASKS[k](r, cc) == 0) for cc, x in enumerate(row)] for r, row in enumerate(m)]
        form(k, g)
        return [[int(x) for x in row] for row in g]
    return masked(mask) if mask is not None else min((masked(k) for k in range(8)), key=_penalty)


def rows(text: str) -> list[str]:
    return ["".join(map(str, r)) for r in matrix(text)]
