"""Generate the Quiet Vega Ledger avatar (512x512 PNG, standard library only).

The artwork is a quiet ledger page: deep teal field, ruled gold lines, and a
simple vega curve with a ledger tick. Written with a minimal PNG encoder so
the repository needs no imaging dependency to reproduce it.
"""

from __future__ import annotations

import math
from pathlib import Path
import struct
import zlib

SIZE = 512
BACKGROUND = (13, 42, 48)      # deep teal
RULE = (38, 84, 92)            # muted ledger rule
GOLD = (212, 175, 55)
CREAM = (240, 234, 214)


def pixel(x: int, y: int) -> tuple[int, int, int]:
    color = BACKGROUND
    # Ruled ledger lines every 64 pixels.
    if y % 64 == 0:
        color = RULE
    # A vertical margin line, like an account book.
    if x == 72:
        color = RULE
    # Vega bell curve centred in the frame, drawn thick in gold.
    centre, spread, peak = SIZE / 2, 92.0, 300.0
    curve_y = 392 - peak * math.exp(-((x - centre) ** 2) / (2 * spread**2))
    if abs(y - curve_y) < 5:
        color = GOLD
    # Baseline the curve sits on.
    if y == 392 and 72 <= x <= SIZE - 56:
        color = CREAM
    # Ledger ticks along the baseline.
    if y in range(392, 408) and x % 64 == 0 and x >= 72:
        color = CREAM
    # A single gold dot at the curve's peak: the quiet vega maximum.
    if (x - SIZE // 2) ** 2 + (y - 92) ** 2 <= 100:
        color = GOLD
    return color


def encode_png() -> bytes:
    raw = bytearray()
    for y in range(SIZE):
        raw.append(0)  # filter: none
        for x in range(SIZE):
            raw.extend(pixel(x, y))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )


def main() -> int:
    out = Path(__file__).resolve().parent / "avatar.png"
    out.write_bytes(encode_png())
    print(f"wrote {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
