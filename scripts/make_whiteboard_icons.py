"""Draw the Whiteboard home-screen icons (no Pillow needed). Run:
    python scripts/make_whiteboard_icons.py app/static/icons

A dark tile with a board on it holding three coloured job rows. The test
copy's icons have a yellow board so the two are easy to tell apart."""
import struct, sys, zlib
from pathlib import Path

OUT = Path(sys.argv[1])
BG = (0x1B, 0x24, 0x30)
ROWS = [(0x7C, 0x3A, 0xED), (0x3B, 0x6F, 0xD9), (0x16, 0x9A, 0x5A)]
LINE = (0xB8, 0xC0, 0xC8)

def rrect(x, y, x0, y0, x1, y1, r):
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    cx = min(max(x, x0 + r), x1 - r); cy = min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r

def color_at(x, y, board):
    # coordinates on a 512 grid; maskable-safe (inside the middle 80% circle)
    if rrect(x, y, 112, 136, 400, 376, 26):
        for i, c in enumerate(ROWS):
            top = 168 + i * 64
            if rrect(x, y, 140, top, 228, top + 36, 10):
                return c
            if rrect(x, y, 246, top + 10, 372 - i * 30, top + 26, 8):
                return LINE
        return board
    return BG

def render(size, board, zoom=1.0, ss=3):
    rows = []
    scale = 512 / size
    for py in range(size):
        row = bytearray([0])
        for px in range(size):
            acc = [0, 0, 0]
            for sy in range(ss):
                for sx in range(ss):
                    x = (px + (sx + .5) / ss) * scale; y = (py + (sy + .5) / ss) * scale
                    c = color_at(256 + (x - 256) / zoom, 256 + (y - 256) / zoom, board)
                    acc[0] += c[0]; acc[1] += c[1]; acc[2] += c[2]
            n = ss * ss
            row += bytes((acc[0] // n, acc[1] // n, acc[2] // n))
        rows.append(bytes(row))
    raw = b"".join(rows)
    def chunk(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))

for env, board in (("", (0xFF, 0xFF, 0xFF)), ("test-", (0xFF, 0xE0, 0x7A))):
    # "any" icons fill the tile; the maskable one keeps Android's safe margin.
    for size, name, zoom in ((192, "icon-192", 1.4), (512, "icon-512", 1.4), (512, "icon-maskable-512", 1.0),
                             (180, "apple-touch-icon", 1.4), (32, "favicon-32", 1.6)):
        (OUT / f"{env}{name}.png").write_bytes(render(size, board, zoom))
        print("wrote", f"{env}{name}.png")
