"""Makes QR codes, so a phone can open Swarmer by pointing its camera at the screen.

It covers what an address needs and nothing more: bytes, sizes 1 to 6 and error correction level M (about 15% of the
code may be dirty or hidden). That is up to 106 characters.
"""
from __future__ import annotations

# size: (correction bytes per block, data bytes in each block), for level M
BLOCKS = {1: (10, [16]), 2: (16, [28]), 3: (26, [44]), 4: (18, [32, 32]), 5: (24, [43, 43]), 6: (16, [27, 27, 27, 27])}
MASKS = (lambda r, c: (r + c) % 2, lambda r, c: r % 2, lambda r, c: c % 3, lambda r, c: (r + c) % 3,
         lambda r, c: (r // 2 + c // 3) % 2, lambda r, c: r * c % 2 + r * c % 3, lambda r, c: (r * c % 2 + r * c % 3) % 2,
         lambda r, c: ((r + c) % 2 + r * c % 3) % 2)  # a square is flipped where this gives 0


def _times(a: int, b: int) -> int:
    """Multiply in the field of 256 numbers that QR codes use."""
    out = 0
    while b:
        if b & 1:
            out ^= a
        a = a << 1 ^ (0x11D if a & 0x80 else 0)
        b >>= 1
    return out


def _correction(data: list[int], count: int) -> list[int]:
    """The Reed-Solomon bytes that let a reader repair damage."""
    factors, root = [1], 1
    for _ in range(count):
        factors = [x ^ _times(y, root) for x, y in zip(factors + [0], [0] + factors)]
        root = _times(root, 2)
    rest = data + [0] * count
    for i in range(len(data)):
        lead = rest[i]
        for j, factor in enumerate(factors):
            rest[i + j] ^= _times(factor, lead)
    return rest[len(data):]


def _bits(text: bytes, size: int) -> list[int]:
    count, blocks = BLOCKS[size]
    room = sum(blocks)
    bits = "0100" + f"{len(text):08b}" + "".join(f"{b:08b}" for b in text)
    bits += "0" * min(4, room * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    data += [0xEC, 0x11] * room
    parts, at = [], 0
    for length in blocks:
        parts.append(data[at:at + length])
        at += length
    spare = [_correction(part, count) for part in parts]
    mixed = [b for row in zip(*parts) for b in row] + [b for row in zip(*spare) for b in row]
    return [b >> i & 1 for b in mixed for i in range(7, -1, -1)]


def _penalty(grid: list[list[bool]]) -> int:
    """How hard a pattern is to read. The mask with the lowest score is used."""
    n, score = len(grid), 0
    for lines in (grid, [list(column) for column in zip(*grid)]):
        for line in lines:
            text = "".join("1" if x else "0" for x in line)
            run = 1
            for a, b in zip(text, text[1:] + "x"):
                if a == b:
                    run += 1
                else:
                    score += run - 2 if run >= 5 else 0
                    run = 1
            score += 40 * sum(text.startswith(("10111010000", "00001011101"), i) for i in range(n - 10))
    score += 3 * sum(grid[r][c] == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]
                     for r in range(n - 1) for c in range(n - 1))
    dark = sum(map(sum, grid)) * 100 / (n * n)
    return score + 10 * int(abs(dark - 50) // 5)


def matrix(text: str) -> list[list[bool]]:
    """Rows of squares, True for dark. There is no quiet edge around it yet."""
    raw = text.encode()
    size = next((s for s, (_, blocks) in BLOCKS.items() if len(raw) + 2 <= sum(blocks)), None)
    if size is None:
        raise ValueError("too long for this kind of QR code")
    n = 17 + 4 * size
    grid: list[list[bool | None]] = [[None] * n for _ in range(n)]
    for top, left in ((0, 0), (0, n - 7), (n - 7, 0)):  # the three big corners, with a light edge
        for r in range(-1, 8):
            for c in range(-1, 8):
                if 0 <= top + r < n and 0 <= left + c < n:
                    grid[top + r][left + c] = max(abs(r - 3), abs(c - 3)) in (0, 1, 3)
    if size > 1:  # the small square in the fourth corner
        for r in range(-2, 3):
            for c in range(-2, 3):
                grid[n - 7 + r][n - 7 + c] = max(abs(r), abs(c)) != 1
    for i in range(8, n - 8):  # the dotted lines between the corners
        grid[6][i] = grid[i][6] = i % 2 == 0
    around = [(8, c) for c in (0, 1, 2, 3, 4, 5, 7, 8)] + [(r, 8) for r in (7, 5, 4, 3, 2, 1, 0)]
    second = [(r, 8) for r in range(n - 1, n - 8, -1)] + [(8, c) for c in range(n - 8, n)]
    for r, c in around + second:  # kept free for the mask number
        grid[r][c] = False
    grid[n - 8][8] = True

    free, column, up = [], n - 1, True
    while column > 0:  # two columns at a time, going up and then down, from the right
        column -= column == 6
        for r in range(n - 1, -1, -1) if up else range(n):
            free += [(r, c) for c in (column, column - 1) if grid[r][c] is None]
        column, up = column - 2, not up
    bits = _bits(raw, size)
    bits += [0] * (len(free) - len(bits))

    best = None
    for number, mask in enumerate(MASKS):
        tried = [list(row) for row in grid]
        for (r, c), bit in zip(free, bits):
            tried[r][c] = bool(bit) ^ (mask(r, c) == 0)
        rest = number << 10  # level M is 00, so only the mask number is left
        for shift in range(4, -1, -1):
            rest ^= 0x537 << shift if rest >> shift + 10 & 1 else 0
        note = (number << 10 | rest) ^ 0x5412
        for spots in (around, second):
            for i, (r, c) in enumerate(spots):
                tried[r][c] = bool(note >> 14 - i & 1)
        score = _penalty(tried)
        if best is None or score < best[0]:
            best = score, tried
    return best[1]


def svg(text: str) -> str:
    """A picture of the code: always black on white with a clear edge, because some cameras need that."""
    grid = matrix(text)
    full = len(grid) + 8
    path = "".join(f"M{c + 4} {r + 4}h1v1h-1z" for r, row in enumerate(grid) for c, dark in enumerate(row) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {full} {full}" shape-rendering="crispEdges">'
            f'<path fill="#fff" d="M0 0h{full}v{full}H0z"/><path d="{path}"/></svg>')
