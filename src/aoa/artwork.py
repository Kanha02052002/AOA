"""The mark: a sun while a session runs, a crescent moon otherwise."""

from __future__ import annotations

import math
import struct

AWAKE, IDLE = (0xF2, 0xA9, 0x3B), (0x8F, 0xA3, 0xB8)


def covers(x: float, y: float, awake: bool) -> bool:
    """Whether a point of the unit square centred on 0 is part of the mark."""
    r = math.hypot(x, y)
    if not awake:
        return r <= 0.42 and math.hypot(x - 0.17, y + 0.12) > 0.34
    if r <= 0.23:
        return True
    if not 0.31 <= r <= 0.47:
        return False
    step = math.pi / 4
    angle = math.atan2(y, x)
    return abs(r * math.sin(angle - round(angle / step) * step)) <= 0.04


def bgra(size: int, awake: bool, samples: int = 4) -> bytes:
    """Top-down pixels with premultiplied alpha, as a Windows icon wants."""
    red, green, blue = AWAKE if awake else IDLE
    out, grid = bytearray(), size * samples
    for row in range(size):
        for column in range(size):
            hits = sum(
                covers((column * samples + i + 0.5) / grid - 0.5, (row * samples + j + 0.5) / grid - 0.5, awake)
                for i in range(samples)
                for j in range(samples)
            )
            alpha = 255 * hits // samples**2
            out += bytes((blue * alpha // 255, green * alpha // 255, red * alpha // 255, alpha))
    return bytes(out)


def rgba(size: int, awake: bool) -> bytes:
    """The same pixels as other image formats want them: not premultiplied."""
    out, pixels = bytearray(), bgra(size, awake)
    for at in range(0, len(pixels), 4):
        alpha = pixels[at + 3]
        out += bytes((*(AWAKE if awake else IDLE), alpha) if alpha else 4)
    return bytes(out)


def ico() -> bytes:
    """The awake mark as a Windows icon file, for shortcuts."""
    sizes, images = (16, 24, 32, 48, 64), []
    for size in sizes:
        pixels, rows = rgba(size, True), []
        for y in reversed(range(size)):  # Bottom up.
            for x in range(size):
                red, green, blue, alpha = pixels[(y * size + x) * 4 :][:4]
                rows.append(bytes((blue, green, red, alpha)))
        mask = bytes((size + 31) // 32 * 4 * size)
        images.append(struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0) + b"".join(rows) + mask)
    out, offset = struct.pack("<HHH", 0, 1, len(sizes)), 6 + 16 * len(sizes)
    for size, image in zip(sizes, images):
        out += struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(image), offset)
        offset += len(image)
    return out + b"".join(images)


if __name__ == "__main__":
    from pathlib import Path

    Path(__file__).with_name("assets").joinpath("aoa.ico").write_bytes(ico())
